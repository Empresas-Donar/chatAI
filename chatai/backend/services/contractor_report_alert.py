"""Pure rules for the weekly contractor detalle alert.

No database and no HTTP. The Wednesday job uses the closed
Wednesday–Tuesday week. Saved dates are only for a manual send.
Costo Empresa stays inside the existing detalle PDF.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

ALERT_ID = "alerta-reporte-contratistas"
FARM_IDS = ("1", "2", "3", "4")
# Read-only id of the rows that already store the farm WhatsApp groups.
FARM_GROUP_ALERT_ID = "alerta-tarjas-registro"

LEGACY_MESSAGE = (
    "Buenos días, por favor revisar las tarjas enviamos por contratistas:"
)
DEFAULT_MESSAGE = (
    "Buenos días, por favor revisar las tarjas enviamos por contratistas de {campo}:"
)
DEFAULT_SEND_TIME = "11:30"
TRIAL_GROUP_ID = "120363430827455202@g.us"
SEND_WINDOW = timedelta(minutes=30)

# Seeded production groups. The trial path refuses every one of these.
FARM_GROUP_IDS = frozenset(
    {
        "120363191644275295@g.us",
        "120363211224471586@g.us",
        "120363215306582641@g.us",
        "120363319703806647@g.us",
    }
)

REASON_SENT = "enviado"
REASON_TRIAL = "prueba"
REASON_NO_GROUP = "sin_grupo"
REASON_NO_ROWS = "sin_filas"
REASON_ERROR = "error"


class DateInputError(ValueError):
    """A date string was not DD/MM/YYYY or YYYY-MM-DD."""


class TrialPhoneError(ValueError):
    """The trial target is not a personal Chilean mobile."""


@dataclass(frozen=True)
class Farm:
    farm_id: str
    name: str
    group_id: str | None


@dataclass(frozen=True)
class ContractorFile:
    farm_id: str
    farm_name: str
    group_id: str | None
    contractor: str
    empresa: str
    row_count: int
    has_cosecha: bool = False
    capachos: int = 0


@dataclass(frozen=True)
class Outbound:
    farm_id: str
    group_id: str | None
    message: str | None
    files: tuple[ContractorFile, ...]
    send: bool
    reason: str


def fold_name(value: str | None) -> str:
    """btrim + upper, accents dropped. Same rule as the 08:00 alert."""
    text = (value or "").strip()
    decomposed = unicodedata.normalize("NFD", text)
    without = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return without.upper()


_WEEKDAYS = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)
_MONTHS = (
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
DEFAULT_SEND_WEEKDAY = 2
DEFAULT_DAYS_BEFORE = 7


def format_spoken_day(day: date) -> str:
    """'miércoles 9 de diciembre'. The year stays off the screen sentence."""
    return f"{_WEEKDAYS[day.weekday()]} {day.day} de {_MONTHS[day.month - 1]}"


def upcoming_send(today: date, send_weekday: int) -> date:
    """Today when it is the send weekday, otherwise the next one."""
    delta = (int(send_weekday) - today.weekday()) % 7
    return today + timedelta(days=delta)


def window_before(send_on: date, days_before: int) -> tuple[date, date]:
    """The days before the send day. The send day itself is not included."""
    end = send_on - timedelta(days=1)
    start = send_on - timedelta(days=int(days_before))
    return start, end


def preview_window(
    today: date,
    send_weekday: int = DEFAULT_SEND_WEEKDAY,
    days_before: int = DEFAULT_DAYS_BEFORE,
) -> tuple[date, date, date]:
    """Send day for this cycle, then the report start and end."""
    send_on = upcoming_send(today, send_weekday)
    start, end = window_before(send_on, days_before)
    return send_on, start, end


def send_sentence(send_on: date, start: date, end: date) -> str:
    return (
        f"Se enviará este mensaje el {format_spoken_day(send_on)} "
        f"con las tarjas del {format_spoken_day(start)} al {format_spoken_day(end)}."
    )


def closed_week(today: date) -> tuple[date, date]:
    """Last completed Wednesday–Tuesday, matching currentWeekRange().

    Walk back from yesterday to Tuesday. A Tuesday still returns the
    previous closed week. Wednesday 9 Dec 2026 is 2 Dec through 8 Dec.
    """
    cursor = today - timedelta(days=1)
    while cursor.weekday() != 1:
        cursor -= timedelta(days=1)
    end = cursor
    start = end - timedelta(days=6)
    return start, end


def scheduled_range(
    today: date,
    saved_start: date | None = None,
    saved_end: date | None = None,
    days_before: int = DEFAULT_DAYS_BEFORE,
) -> tuple[date, date]:
    """On the send day, the report is the days before that day."""
    _ = (saved_start, saved_end)
    return window_before(today, days_before)


def manual_range(
    today: date,
    saved_start: date | None,
    saved_end: date | None,
    days_before: int = DEFAULT_DAYS_BEFORE,
    send_weekday: int = DEFAULT_SEND_WEEKDAY,
) -> tuple[date, date]:
    """Manual and trial use the same window the sentence shows."""
    _ = (saved_start, saved_end)
    _send_on, start, end = preview_window(today, send_weekday, days_before)
    return start, end


def format_ui_date(day: date) -> str:
    return f"{day.day:02d}/{day.month:02d}/{day.year}"


def parse_user_date(value: str) -> date:
    text = (value or "").strip()
    try:
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            return date.fromisoformat(text)
        if len(text) == 10 and text[2] == "/" and text[5] == "/":
            day_s, month_s, year_s = text.split("/")
            return date(int(year_s), int(month_s), int(day_s))
    except ValueError:
        pass
    raise DateInputError(text)


def parse_hhmm(value: str) -> time:
    text = (value or "").strip()
    parts = text.split(":")
    if len(parts) < 2:
        raise ValueError(text)
    hour = int(parts[0])
    minute = int(parts[1])
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError(text)
    return time(hour, minute)


def format_hhmm(value: time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


def _half_hour_slot(today: date, now: time) -> datetime:
    """The :00 or :30 check this clock time belongs to."""
    minute = 0 if now.minute < 30 else 30
    return datetime.combine(today, time(now.hour, minute))


def due_on_send_day(
    today: date,
    now: time,
    stored: time,
    send_weekday: int = DEFAULT_SEND_WEEKDAY,
    window: timedelta = SEND_WINDOW,
) -> bool:
    """True for one half-hour check only.

    Scheduler wakes the job at :00 and :30. The saved minute belongs to
    the check that closes that half hour, and to no other check.
    """
    del window
    if today.weekday() != int(send_weekday):
        return False
    slot = _half_hour_slot(today, now)
    saved = datetime.combine(today, stored.replace(second=0, microsecond=0))
    return slot - SEND_WINDOW < saved <= slot


def due_on_wednesday(today: date, now: time, stored: time, window: timedelta = SEND_WINDOW) -> bool:
    """True only on Wednesday, for the one half-hour check that owns the stored minute."""
    return due_on_send_day(today, now, stored, DEFAULT_SEND_WEEKDAY, window)


def preserve_message(saved: str | None, seed: str = DEFAULT_MESSAGE) -> str:
    """Keep an admin edit. The seed fills only a blank value."""
    text = (saved or "").strip()
    if text:
        return text
    return seed


def display_message(saved: str | None) -> str:
    """The editor text. The first seed had no field token; show {campo} instead."""
    text = preserve_message(saved)
    if text == LEGACY_MESSAGE:
        return DEFAULT_MESSAGE
    return text


def message_for_farm(saved: str | None, farm_name: str | None) -> str:
    """Put the farm name where the template says {campo}."""
    text = display_message(saved)
    if "{campo}" not in text:
        return text
    name = (farm_name or "").strip() or "el campo"
    return text.replace("{campo}", name)


def compose_document_fingerprint(
    tarja_body: str,
    capachos: int,
    trato: int,
    piso: int,
) -> str:
    """Hash of the numbers the PDF shows. Same inputs always give the same hash."""
    text = "\n".join(
        [
            tarja_body or "",
            f"capachos|{int(capachos)}",
            f"trato|{int(trato)}",
            f"piso|{int(piso)}",
        ]
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def document_status(current: str | None, previous: str | None) -> str | None:
    """None until a group send exists. Then sin_cambios or actualizado."""
    if not previous or not current:
        return None
    if current == previous:
        return "sin_cambios"
    return "actualizado"


def status_against_send(
    current: str | None,
    previous: str | None,
    was_sent: bool,
) -> tuple[str | None, bool]:
    """Status for one PDF, and whether the current hash should become the baseline.

    A group send from before fingerprints existed has no stored hash. The
    first reading of that PDF is sin_cambios and is stored, so the next
    change can show actualizado.
    """
    if previous:
        return document_status(current, previous), False
    if was_sent and current:
        return "sin_cambios", True
    return None, False


def trial_destination(group_id: str | None, blocked: set[str] | None = None) -> str:
    """Accept only the trial group. Farm groups and any blocked id are refused."""
    target = (group_id or "").strip()
    banned = set(FARM_GROUP_IDS)
    if blocked:
        banned.update(item.strip() for item in blocked if item and item.strip())
    if target != TRIAL_GROUP_ID or target in banned:
        raise ValueError("trial send only goes to the test group")
    return target


def _banned_ids(blocked: set[str] | None) -> set[str]:
    banned = set(FARM_GROUP_IDS)
    if blocked:
        banned.update(item.strip() for item in blocked if item and item.strip())
    return banned


def personal_destination(phone: str | None, blocked: set[str] | None = None) -> str:
    """Chilean mobile for a trial send. Digits only, no plus. Groups are refused."""
    raw = phone or ""
    if "@" in raw or "g.us" in raw.lower():
        raise TrialPhoneError("trial phone cannot be a group")
    digits = "".join(ch for ch in raw if ch.isdigit())
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 9 and digits.startswith("9"):
        digits = "56" + digits
    if len(digits) != 11 or not digits.startswith("569"):
        raise TrialPhoneError("trial phone must be a Chilean mobile")
    for item in _banned_ids(blocked):
        bare = item.split("@", 1)[0]
        if digits == item or digits == bare:
            raise TrialPhoneError("trial phone cannot be a group")
    return digits


def match_farm(empresa: str | None, farms: list[Farm]) -> Farm | None:
    folded = fold_name(empresa)
    if not folded:
        return None
    for farm in farms:
        if fold_name(farm.name) == folded:
            return farm
    return None


def assign_files(counts: list[dict], farms: list[Farm]) -> list[ContractorFile]:
    """Attach each pagos empresa to a farm by folded name. Unknown names drop out."""
    files: list[ContractorFile] = []
    for row in counts:
        farm = match_farm(row.get("empresa"), farms)
        if farm is None:
            continue
        contractor = (row.get("contractor") or "").strip()
        empresa = (row.get("empresa") or "").strip()
        if not contractor or not empresa:
            continue
        files.append(
            ContractorFile(
                farm_id=farm.farm_id,
                farm_name=farm.name,
                group_id=(farm.group_id or "").strip() or None,
                contractor=contractor,
                empresa=empresa,
                row_count=int(row.get("row_count") or 0),
            )
        )
    files.sort(key=lambda item: (item.farm_id, item.contractor))
    return files


def roster_files(
    counts: list[dict],
    farms: list[Farm],
    catalog: list[dict],
) -> list[ContractorFile]:
    """Catalog contractors plus anyone who has tarjas. A zero count is not sent."""
    files = assign_files(counts, farms)
    seen = {(item.farm_id, fold_name(item.contractor)) for item in files}
    by_id = {farm.farm_id: farm for farm in farms}
    for row in catalog:
        farm = by_id.get(str(row.get("farm_id") or ""))
        if farm is None:
            continue
        name = (row.get("contractor") or "").strip()
        key = (farm.farm_id, fold_name(name))
        if not name or key in seen:
            continue
        seen.add(key)
        files.append(
            ContractorFile(
                farm_id=farm.farm_id,
                farm_name=farm.name,
                group_id=(farm.group_id or "").strip() or None,
                contractor=name,
                empresa=farm.name,
                row_count=0,
            )
        )
    files.sort(key=lambda item: (item.farm_id, fold_name(item.contractor), item.contractor))
    return files


def apply_cosecha(
    files: list[ContractorFile],
    names: list[dict],
    farms: list[Farm],
) -> list[ContractorFile]:
    """Flag harvest contractors and add anyone who only has capachos."""
    capachos_by: dict[tuple[str, str], int] = {}
    extras: list[tuple[Farm, str]] = []
    for row in names:
        farm = match_farm(row.get("empresa"), farms)
        contractor = (row.get("contractor") or "").strip()
        if farm is None or not contractor:
            continue
        key = (farm.farm_id, fold_name(contractor))
        capachos_by[key] = capachos_by.get(key, 0) + int(row.get("capachos") or 0)
        extras.append((farm, contractor))
    updated: list[ContractorFile] = []
    seen: set[tuple[str, str]] = set()
    for item in files:
        key = (item.farm_id, fold_name(item.contractor))
        seen.add(key)
        updated.append(
            replace(
                item,
                has_cosecha=key in capachos_by,
                capachos=capachos_by.get(key, 0),
            )
        )
    for farm, contractor in extras:
        key = (farm.farm_id, fold_name(contractor))
        if key in seen:
            continue
        seen.add(key)
        updated.append(
            ContractorFile(
                farm_id=farm.farm_id,
                farm_name=farm.name,
                group_id=(farm.group_id or "").strip() or None,
                contractor=contractor,
                empresa=farm.name,
                row_count=0,
                has_cosecha=True,
                capachos=capachos_by.get(key, 0),
            )
        )
    updated.sort(key=lambda item: (item.farm_id, fold_name(item.contractor), item.contractor))
    return updated


def select_files(
    files: list[ContractorFile],
    selected: list[tuple[str, str]] | None,
) -> list[ContractorFile]:
    """Drop contractors with no tarjas and no cosecha. None keeps the rest."""
    ready = [
        item
        for item in files
        if item.contractor.strip() and (item.row_count > 0 or item.has_cosecha)
    ]
    if selected is None:
        return ready
    wanted = {(farm_id, name.strip()) for farm_id, name in selected if name and name.strip()}
    return [item for item in ready if (item.farm_id, item.contractor) in wanted]


def _farm_label(files: tuple[ContractorFile, ...] | list[ContractorFile]) -> str:
    names: list[str] = []
    for item in files:
        name = (item.farm_name or item.empresa or "").strip()
        if name and name not in names:
            names.append(name)
    return ", ".join(names)


def plan_batches(
    *,
    mode: str,
    files: list[ContractorFile],
    message: str,
    trial_group: str,
    blocked: set[str],
    already_sent: set[str] | None = None,
    selected: list[tuple[str, str]] | None = None,
) -> list[Outbound]:
    """One text plus that farm's PDFs. Trial collapses everything onto the trial group."""
    if mode == "trial":
        target = trial_destination(trial_group, blocked)
        chosen = tuple(select_files(files, selected))
        if not chosen:
            return [
                Outbound(
                    farm_id="prueba",
                    group_id=None,
                    message=None,
                    files=(),
                    send=False,
                    reason=REASON_NO_ROWS,
                )
            ]
        return [
            Outbound(
                farm_id="prueba",
                group_id=target,
                message=message_for_farm(message, _farm_label(chosen)),
                files=chosen,
                send=True,
                reason=REASON_TRIAL,
            )
        ]
    if mode not in ("manual", "scheduled"):
        raise ValueError(mode)

    chosen = select_files(files, selected if mode == "manual" else None)
    by_farm: dict[str, list[ContractorFile]] = {}
    order: list[str] = []
    for item in chosen:
        if item.farm_id not in by_farm:
            order.append(item.farm_id)
            by_farm[item.farm_id] = []
        by_farm[item.farm_id].append(item)

    sent = already_sent or set()
    batches: list[Outbound] = []
    for farm_id in order:
        group = by_farm[farm_id]
        if mode == "scheduled" and farm_id in sent:
            continue
        group_id = group[0].group_id
        if not group_id:
            batches.append(
                Outbound(
                    farm_id=farm_id,
                    group_id=None,
                    message=None,
                    files=tuple(group),
                    send=False,
                    reason=REASON_NO_GROUP,
                )
            )
            continue
        batches.append(
            Outbound(
                farm_id=farm_id,
                group_id=group_id,
                message=message_for_farm(message, group[0].farm_name),
                files=tuple(group),
                send=True,
                reason=REASON_SENT,
            )
        )
    if mode == "manual" and not batches:
        return [
            Outbound(
                farm_id="manual",
                group_id=None,
                message=None,
                files=(),
                send=False,
                reason=REASON_NO_ROWS,
            )
        ]
    return batches


def accepted(status: int) -> bool:
    return 200 <= status < 300
