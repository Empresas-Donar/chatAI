"""Pure rules for the daily labor report per contractor.

Clone of the Looker Studio report "Labores de Contratistas Isla de Maipo",
for every farm and every contractor, built from appsheet.tarjas_pagos.

No database and no HTTP. Money is the AppSheet worker pay:
Total Trabajador = total_trabajado, Total Contratista = total_contratista,
Total a Pagar = their sum. Costo Empresa (tarjas_empresa) is not shown here.
Only approved rows with tipo_pago Trato or Al día enter the document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from services.contractor_report_alert import Farm
from services.contractor_report_alert import fold_name
from services.contractor_report_alert import match_farm
from tarjas_empresa import pago_kind

ALERT_ID = "alerta-labores-diario"
# Read-only: the farm groups and work days stored for the 08:00 alert.
FARM_GROUP_ALERT_ID = "alerta-tarjas-registro"

DEFAULT_MESSAGE = "Buenos días, labores de ayer {fecha} en {campo} por contratista:"
NOTICE_MESSAGE = "{contratista} - Sin aprobación de ayer"
DEFAULT_SEND_TIME = "11:30"
SEND_WINDOW = timedelta(minutes=30)
HISTORY_DAYS = 7
LABOR_TABLE_LIMIT = 100

KIND_PDF = "pdf"
KIND_NOTICE = "aviso"

REASON_HEADER = "encabezado"
REASON_PDF = "pdf"
REASON_NOTICE = "aviso"
REASON_TRIAL = "prueba"
REASON_NO_GROUP = "sin_grupo"
REASON_DAY_OFF = "dia_apagado"
REASON_ERROR = "error"

WEEKDAY_COLUMNS = (
    "lunes",
    "martes",
    "miercoles",
    "jueves",
    "viernes",
    "sabado",
    "domingo",
)

PAY_AL_DIA = "al_dia"
PAY_TRATO = "trato"


@dataclass(frozen=True)
class FarmDays:
    farm: Farm
    days: dict
    active: bool = True


@dataclass(frozen=True)
class Item:
    contractor: str
    empresa: str
    kind: str


@dataclass(frozen=True)
class FarmPlan:
    farm_id: str
    farm_name: str
    group_id: str | None
    worked: bool
    items: tuple[Item, ...]
    active: bool = True


@dataclass(frozen=True)
class Message:
    """One WhatsApp message. A document carries the group text as its caption."""

    kind: str  # "document" or "text"
    text: str | None
    item: Item | None = None
    header: bool = False
    notices: tuple[Item, ...] = ()


def report_day(today: date) -> date:
    """The report always covers yesterday."""
    return today - timedelta(days=1)


def history_window(day: date) -> tuple[date, date]:
    """The seven days that end on the report day, both included."""
    return day - timedelta(days=HISTORY_DAYS - 1), day


def worked_on(days: dict, day: date) -> bool:
    return bool(days.get(WEEKDAY_COLUMNS[day.weekday()]))


def due(now: time, stored: time, window: timedelta = SEND_WINDOW) -> bool:
    """True from the stored time for the length of the window, same day."""
    start = datetime.combine(date(2000, 1, 1), stored)
    current = datetime.combine(date(2000, 1, 1), now.replace(second=0, microsecond=0))
    return start <= current < start + window


def format_ui_date(day: date) -> str:
    return day.strftime("%d/%m/%Y")


_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)


def spoken_date(day: date) -> str:
    """'lunes 21 de diciembre de 2026', as the 08:00 alert writes it."""
    return f"{_WEEKDAYS[day.weekday()]} {day.day} de {_MONTHS[day.month - 1]} de {day.year}"


def message_for_farm(saved: str | None, farm_name: str, day: date) -> str:
    text = (saved or "").strip() or DEFAULT_MESSAGE
    return text.replace("{campo}", farm_name.strip()).replace("{fecha}", format_ui_date(day))


def notice_text(contractor: str) -> str:
    return NOTICE_MESSAGE.replace("{contratista}", contractor.strip())


def plan_farms(
    status_rows: list[dict],
    farms: list[FarmDays],
    day: date,
) -> list[FarmPlan]:
    """One plan per farm for the report day.

    status_rows: one per (empresa, contractor) with rows that day, with the
    count of all rows and of approved rows. Approved rows give a PDF. Rows
    with none approved give the notice. A contractor without rows is not
    listed: the 08:00 alert already speaks for an empty day.
    """
    grouped: dict[str, list[Item]] = {entry.farm.farm_id: [] for entry in farms}
    plain = [entry.farm for entry in farms]
    for row in status_rows:
        farm = match_farm(row.get("empresa"), plain)
        contractor = (row.get("contractor") or "").strip()
        empresa = (row.get("empresa") or "").strip()
        if farm is None or not contractor or int(row.get("total") or 0) <= 0:
            continue
        kind = KIND_PDF if int(row.get("approved") or 0) > 0 else KIND_NOTICE
        grouped[farm.farm_id].append(Item(contractor=contractor, empresa=empresa, kind=kind))
    plans = []
    for entry in farms:
        items = sorted(grouped[entry.farm.farm_id], key=lambda item: fold_name(item.contractor))
        plans.append(
            FarmPlan(
                farm_id=entry.farm.farm_id,
                farm_name=entry.farm.name,
                group_id=(entry.farm.group_id or "").strip() or None,
                worked=worked_on(entry.days, day),
                items=tuple(items),
                active=entry.active,
            )
        )
    return plans


def compose_messages(
    plan: FarmPlan,
    saved_message: str | None,
    day: date,
    *,
    done: set[str] | frozenset[str] = frozenset(),
    header_sent: bool = False,
) -> list[Message]:
    """The fewest messages for one group: one per PDF, and nothing else.

    The group text and every "Sin aprobación de ayer" line ride as the caption
    of the first PDF. With no PDF they go together in a single text. A retry
    skips what was already sent (done, header_sent).
    """
    pdfs = [item for item in plan.items if item.kind == KIND_PDF and item.contractor not in done]
    notices = tuple(
        item for item in plan.items if item.kind == KIND_NOTICE and item.contractor not in done
    )
    parts = []
    if not header_sent and (pdfs or notices):
        parts.append(message_for_farm(saved_message, plan.farm_name, day))
    if notices:
        parts.append("\n".join(notice_text(item.contractor) for item in notices))
    caption = "\n\n".join(parts) or None
    header = not header_sent and caption is not None
    if not pdfs:
        if caption is None:
            return []
        return [Message(kind="text", text=caption, header=header, notices=notices)]
    messages = [
        Message(kind="document", text=caption, item=pdfs[0], header=header, notices=notices)
    ]
    messages.extend(Message(kind="document", text=None, item=item) for item in pdfs[1:])
    return messages


def sends_on(plan: FarmPlan) -> bool:
    """The farm is on in the Campos table and yesterday was a work day."""
    return plan.active and plan.worked


# ---------------------------------------------------------------------------
# Report content. Rows are dicts with: trabajador, rut, labor, cc, tipo_pago,
# fecha (date), total_trabajado, total_contratista, horas_extras.
# ---------------------------------------------------------------------------


def _num(value) -> float:
    if value is None or value == "":
        return 0.0
    return float(value)


def rut_key(value) -> str:
    return re.sub(r"[^0-9K]", "", str(value or "").upper())


def worker_key(row: dict) -> str:
    """RUT when present, else the folded name. Same person, one key."""
    return rut_key(row.get("rut")) or fold_name(row.get("trabajador"))


def worker_label(row: dict) -> str:
    name = (row.get("trabajador") or "").strip()
    rut = (row.get("rut") or "").strip()
    if name and rut:
        return f"{name} ({rut})"
    return name or rut


def day_cards(rows: list[dict], day: date) -> dict:
    """Promedio Pago per record, and distinct workers per pay type."""
    today_rows = [row for row in rows if row["fecha"] == day]
    totals = [_num(row.get("total_trabajado")) for row in today_rows]
    trato = {worker_key(row) for row in today_rows if pago_kind(row.get("tipo_pago")) == PAY_TRATO}
    al_dia = {worker_key(row) for row in today_rows if pago_kind(row.get("tipo_pago")) == PAY_AL_DIA}
    return {
        "average_pay": sum(totals) / len(totals) if totals else 0.0,
        "workers_trato": len(trato),
        "workers_al_dia": len(al_dia),
    }


def labor_table(rows: list[dict], day: date, pay: str) -> list[dict]:
    """Averages by labor and CC for one pay type, highest worker pay first."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        if row["fecha"] != day or pago_kind(row.get("tipo_pago")) != pay:
            continue
        key = ((row.get("labor") or "").strip(), str(row.get("cc") or "").strip())
        groups.setdefault(key, []).append(row)
    table = []
    for (labor, cc), members in groups.items():
        count = len(members)
        worker = sum(_num(row.get("total_trabajado")) for row in members) / count
        contractor = sum(_num(row.get("total_contratista")) for row in members) / count
        table.append(
            {
                "labor": labor,
                "cc": cc,
                "total_trabajador": worker,
                "total_contratista": contractor,
                "total_a_pagar": worker + contractor,
            }
        )
    table.sort(key=lambda item: (-item["total_trabajador"], item["labor"], item["cc"]))
    return table[:LABOR_TABLE_LIMIT]


def pivot(rows: list[dict], start: date, end: date, field: str) -> dict:
    """Workers in rows, days in columns, with row and column totals.

    Workers are sorted by their total, highest first, then by name.
    A worker whose total is zero over the window is left out.
    """
    days = []
    cursor = start
    while cursor <= end:
        days.append(cursor)
        cursor += timedelta(days=1)
    by_worker: dict[str, dict] = {}
    for row in rows:
        when = row["fecha"]
        if when < start or when > end:
            continue
        key = worker_key(row)
        entry = by_worker.setdefault(key, {"label": worker_label(row), "values": {}})
        entry["values"][when] = entry["values"].get(when, 0.0) + _num(row.get(field))
    lines = []
    for entry in by_worker.values():
        total = sum(entry["values"].values())
        if total == 0:
            continue
        lines.append(
            {
                "worker": entry["label"],
                "values": [entry["values"].get(day) for day in days],
                "total": total,
            }
        )
    lines.sort(key=lambda line: (-line["total"], fold_name(line["worker"])))
    column_totals = [sum(line["values"][index] or 0.0 for line in lines) for index in range(len(days))]
    return {
        "days": days,
        "rows": lines,
        "column_totals": column_totals,
        "total": sum(column_totals),
    }


def clp(value: float) -> str:
    """$35.000, rounded to the peso."""
    rounded = int(round(value or 0))
    sign = "-" if rounded < 0 else ""
    return f"{sign}${abs(rounded):,}".replace(",", ".")


def hours(value: float) -> str:
    text = f"{value:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return text[:-2] if text.endswith(",0") else text
