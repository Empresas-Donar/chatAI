"""Pure rules for the tarjas registration alert. No database and no HTTP."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

WEEKDAYS = (
    "lunes",
    "martes",
    "miercoles",
    "jueves",
    "viernes",
    "sabado",
    "domingo",
)

ALERT_ID = "alerta-tarjas-registro"

REASON_REGISTERED = "con_registro"
REASON_SENT = "enviado"
REASON_NO_GROUP = "sin_grupo"
REASON_DAY_OFF = "dia_apagado"
REASON_TRIAL = "prueba"
REASON_ERROR = "error"

# Production farm groups. The trial command must never message these.
FARM_GROUP_IDS = frozenset(
    {
        "120363191644275295@g.us",  # Talagante
        "120363211224471586@g.us",  # Isla de Maipo
        "120363215306582641@g.us",  # Zúñiga
        "120363319703806647@g.us",  # KONTROLAG
    }
)
TRIAL_GROUP_ID = "120363430827455202@g.us"


@dataclass(frozen=True)
class Farm:
    farm_id: str
    name: str
    group_id: str | None
    active: bool
    days: dict


@dataclass(frozen=True)
class Action:
    farm_id: str
    name: str
    send: bool
    reason: str | None
    record: bool
    group_id: str | None
    message: str | None


def fold_name(value: str | None) -> str:
    """btrim + upper, accents dropped. Same idea as unaccent() in SQL."""
    text = (value or "").strip()
    decomposed = unicodedata.normalize("NFD", text)
    without = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return without.upper()


def names_match(farm_name: str | None, payment_name: str | None) -> bool:
    left = fold_name(farm_name)
    right = fold_name(payment_name)
    return bool(left) and left == right


def weekday_on(days: dict, day: date) -> bool:
    return bool(days.get(WEEKDAYS[day.weekday()]))


def pending_dates(days: dict, today: date) -> list[date]:
    """Work days still due on a checked morning.

    The run only speaks on a day the admin left on. If the morning after a
    checked day is off, that check waits until the next checked morning.
    """
    if not weekday_on(days, today):
        return []
    pending: list[date] = []
    cursor = today - timedelta(days=1)
    for _ in range(14):
        alert_on = cursor + timedelta(days=1)
        if alert_on < today and weekday_on(days, alert_on):
            break
        if weekday_on(days, cursor):
            pending.append(cursor)
        cursor -= timedelta(days=1)
    pending.reverse()
    return pending


def decide(
    *,
    alert_active: bool,
    weekday_on: bool,
    has_rows: bool,
    group_id: str | None,
    already_sent: bool,
) -> Action:
    """Return value is filled by plan(). This only decides send, reason, and record."""
    blank = Action("", "", False, None, False, None, None)
    if not alert_active or already_sent:
        return blank
    if not weekday_on:
        return Action("", "", False, REASON_DAY_OFF, True, None, None)
    if has_rows:
        return Action("", "", False, REASON_REGISTERED, True, None, None)
    if not (group_id or "").strip():
        return Action("", "", False, REASON_NO_GROUP, True, None, None)
    return Action("", "", True, REASON_SENT, True, None, None)


DEFAULT_MESSAGE = (
    "Alerta tarjas registro. Ayer {fecha} no hay tarjas registradas en {campo}. "
    "Por favor registrar la tarja."
)

_WEEKDAY_ES = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)
_MONTH_ES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def format_date(day: date) -> str:
    """Weekday and date in words, so the message says which day it was."""
    return (
        f"{_WEEKDAY_ES[day.weekday()]} {day.day} de {_MONTH_ES[day.month - 1]} de {day.year}"
    )


def render_message(template: str | None, farm_name: str, yesterday: date) -> str:
    """{fecha} is yesterday as 'miércoles 2 de diciembre de 2026'. {campo} is the tarjas_campo name."""
    text = (template or "").strip() or DEFAULT_MESSAGE
    return text.replace("{fecha}", format_date(yesterday)).replace("{campo}", farm_name)


def alert_message(farm_name: str, yesterday: date) -> str:
    return render_message(None, farm_name, yesterday)


def trial_message(today: date) -> str:
    return (
        "Prueba de Alerta tarjas registro. Fecha Chile "
        f"{today.strftime('%d/%m/%Y')}. "
        "Este mensaje no va a los grupos de los campos."
    )


def trial_destination(group_id: str | None, blocked: set[str] | None = None) -> str:
    """Refuse every farm group. A new farm group is blocked when passed in.

    Without `blocked`, only the seeded failure group is accepted. With it,
    the configured test group may change as long as it is not a farm group.
    """
    target = (group_id or "").strip()
    banned = set(FARM_GROUP_IDS)
    if blocked:
        banned.update(item.strip() for item in blocked if item and item.strip())
    if not target or target in banned:
        raise ValueError("trial send only goes to the test group")
    if blocked is None and target != TRIAL_GROUP_ID:
        raise ValueError("trial send only goes to the test group")
    return target


def plan(
    farms: list[Farm],
    *,
    yesterday: date,
    alert_active: bool,
    has_rows,
    already_sent,
    template: str | None = None,
    summary=None,
) -> list[Action]:
    """One action per active farm. An inactive alert yields nothing to send or record.

    summary(farm_name, day) -> str turns on the daily approval: a day with
    tarjas also gets a message, the list to approve.
    """
    if not alert_active:
        return []
    actions: list[Action] = []
    for farm in farms:
        if not farm.active:
            continue
        group = (farm.group_id or "").strip() or None
        day_on = weekday_on(farm.days, yesterday)
        sent = bool(already_sent(farm.farm_id, yesterday))
        registered = False
        if day_on and not sent:
            registered = bool(has_rows(farm.name, yesterday))
        outcome = decide(
            alert_active=True,
            weekday_on=day_on,
            has_rows=registered,
            group_id=group,
            already_sent=sent,
        )
        message = render_message(template, farm.name, yesterday) if outcome.send else None
        if summary is not None and outcome.reason == REASON_REGISTERED:
            if group:
                outcome = Action("", "", True, REASON_SENT, True, None, None)
                message = summary(farm.name, yesterday)
            else:
                outcome = Action("", "", False, REASON_NO_GROUP, True, None, None)
        actions.append(
            Action(
                farm_id=farm.farm_id,
                name=farm.name,
                send=outcome.send,
                reason=outcome.reason,
                record=outcome.record,
                group_id=group,
                message=message,
            )
        )
    return actions


def accepted(status: int) -> bool:
    return 200 <= status < 300


def dispatch_trial(group_id: str | None, today: date, send, body: str | None = None, blocked: set[str] | None = None):
    """Call send once, and only after the destination is the trial group.

    send(to, body) -> (status, response). A non-2xx is not a successful send.
    `body` is the saved template already rendered. Without it, the fixed trial line is used.
    """
    target = trial_destination(group_id, blocked)
    body = body or trial_message(today)
    status, response = send(target, body)
    if not accepted(status):
        return {
            "to": target,
            "body": body,
            "status": status,
            "response": response,
            "sent": False,
            "reason": REASON_ERROR,
            "exit": 1,
        }
    return {
        "to": target,
        "body": body,
        "status": status,
        "response": response,
        "sent": True,
        "reason": REASON_TRIAL,
        "exit": 0,
    }


# Daily approval (issue #206). The summary replaces "no message" on a day with
# tarjas when intranet.alerta.aprobacion_diaria is on. Any estado counts.

LOOKBACK_DAYS = 3
APPROVAL_WORD = "APROBADO"
APPROVAL_FOOTER = (
    f"Para aprobar, cualquier integrante del grupo responde {APPROVAL_WORD}. "
    "Después solo el encargado de campo puede cambiar estas tarjas."
)
BLOCK_SEPARATOR = "\n\n———\n\n"


@dataclass(frozen=True)
class PaymentRow:
    contractor: str
    payment_type: str
    worker: str
    labor: str
    hours: float
    people: int
    machine: str


def is_tractor(payment_type: str | None) -> bool:
    return fold_name(payment_type) == "TRACTORISTA"


def row_key(row: PaymentRow) -> str:
    """Who a row belongs to. A tractorista is the person, a contractor is the company."""
    if is_tractor(row.payment_type):
        return (row.worker or row.contractor or "").strip()
    return (row.contractor or "").strip()


def summarize(rows: list[PaymentRow]) -> tuple[list[dict], list[dict]]:
    """Contractor lines and tractorista lines, by name. No amounts."""
    contractors: dict[str, dict] = {}
    tractors: dict[str, dict] = {}
    for row in rows:
        name = row_key(row)
        if not name:
            continue
        if is_tractor(row.payment_type):
            item = tractors.setdefault(name, {"name": name, "hours": 0.0, "machines": set()})
            item["hours"] += row.hours or 0
            if (row.machine or "").strip():
                item["machines"].add(row.machine.strip())
            continue
        item = contractors.setdefault(
            name, {"name": name, "workers": set(), "people": 0, "labors": set()}
        )
        if (row.worker or "").strip():
            item["workers"].add(fold_name(row.worker))
        else:
            item["people"] += row.people or 0
        if (row.labor or "").strip():
            item["labors"].add(row.labor.strip().upper())
    contractor_lines = [
        {
            "name": item["name"],
            "people": len(item["workers"]) + item["people"],
            "labors": sorted(item["labors"]),
        }
        for item in contractors.values()
    ]
    tractor_lines = [
        {"name": item["name"], "hours": item["hours"], "machines": sorted(item["machines"])}
        for item in tractors.values()
    ]
    contractor_lines.sort(key=lambda item: fold_name(item["name"]))
    tractor_lines.sort(key=lambda item: fold_name(item["name"]))
    return contractor_lines, tractor_lines


def missing(day_rows: list[PaymentRow], recent_rows: list[PaymentRow]) -> tuple[list[str], list[str]]:
    """Had tarjas in the LOOKBACK_DAYS before the day and none on it.

    Same rule as the week calendar of the dashboard. Contractors and
    tractoristas are checked apart.
    """
    present = {fold_name(row_key(row)) for row in day_rows}
    contractors: dict[str, str] = {}
    tractors: dict[str, str] = {}
    for row in recent_rows:
        name = row_key(row)
        folded = fold_name(name)
        if not folded or folded in present:
            continue
        bucket = tractors if is_tractor(row.payment_type) else contractors
        bucket.setdefault(folded, name)
    return (
        sorted(contractors.values(), key=fold_name),
        sorted(tractors.values(), key=fold_name),
    )


def _hours(value: float) -> str:
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def summary_message(
    farm_name: str,
    day: date,
    rows: list[PaymentRow],
    recent_rows: list[PaymentRow],
    footer: bool = True,
) -> str:
    """The 08:00 WhatsApp with the day's tarjas and the APROBADO ask."""
    contractors, tractors = summarize(rows)
    lost_contractors, lost_tractors = missing(rows, recent_rows)
    lines = [f"Tarjas del {format_date(day)}, {farm_name}"]
    if contractors:
        lines.append("")
        lines.append("Contratistas")
        for item in contractors:
            people = item["people"]
            text = f"• {item['name']}: {people} persona{'' if people == 1 else 's'}"
            if item["labors"]:
                text += " · " + ", ".join(item["labors"])
            lines.append(text)
    if tractors:
        lines.append("")
        lines.append("Tractoristas")
        for item in tractors:
            text = f"• {item['name']}: {_hours(item['hours'])} h"
            if item["machines"]:
                text += " · " + ", ".join(item["machines"])
            lines.append(text)
    if lost_contractors or lost_tractors:
        lines.append("")
        lines.append(f"⚠ Sin tarjas este día (tenían en los {LOOKBACK_DAYS} días anteriores)")
        for name in lost_contractors:
            lines.append(f"• {name}")
        for name in lost_tractors:
            lines.append(f"• {name} (tractorista)")
    if footer:
        lines.append("")
        lines.append(APPROVAL_FOOTER)
    return "\n".join(lines)


def combine_messages(blocks: list[str], approval: bool) -> str:
    """One WhatsApp per group and morning. Days in order, the APROBADO ask once."""
    text = BLOCK_SEPARATOR.join(block.strip() for block in blocks if block and block.strip())
    if approval:
        text += "\n\n" + APPROVAL_FOOTER
    return text


# 12:00 run. A day still pending on the morning it was sent gets a group
# reminder. A day still pending after that morning goes to the farm manager.
REMINDER = "recordatorio"
ESCALATION = "escalado"


@dataclass(frozen=True)
class PendingDay:
    day: date
    sent_on: date


def reminder_split(pending: list[PendingDay], today: date) -> tuple[list[date], list[date]]:
    """(remind the group, escalate to the manager), each sorted."""
    remind = sorted(item.day for item in pending if item.sent_on == today)
    escalate = sorted(item.day for item in pending if item.sent_on < today)
    return remind, escalate


def _days_text(days: list[date]) -> str:
    return " y del ".join(format_date(day) for day in days)


def reminder_message(farm_name: str, days: list[date]) -> str:
    return (
        f"Recordatorio: faltan aprobar las tarjas de {farm_name} del {_days_text(days)}. "
        f"Revisar el mensaje de las 08:00 y responder {APPROVAL_WORD}."
    )


def escalation_message(farm_name: str, days: list[date], to_group: bool) -> str:
    head = "Encargado de campo: " if to_group else ""
    return (
        f"{head}las tarjas de {farm_name} del {_days_text(days)} siguen sin aprobar "
        f"después de un día. Por favor revisarlas y que el grupo responda {APPROVAL_WORD}."
    )
