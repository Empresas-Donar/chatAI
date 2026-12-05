"""Pure rules for the tarjas registration alert. No database and no HTTP."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date

WEEKDAYS = (
    "lunes",
    "martes",
    "miercoles",
    "jueves",
    "viernes",
    "sabado",
    "domingo",
)

ALERTA_ID = "alerta-tarjas-registro"

MOTIVO_CON_REGISTRO = "con_registro"
MOTIVO_ENVIADO = "enviado"
MOTIVO_SIN_GRUPO = "sin_grupo"
MOTIVO_DIA_APAGADO = "dia_apagado"
MOTIVO_PRUEBA = "prueba"
MOTIVO_ERROR = "error"

# Production farm groups. The prueba command must never message these.
FARM_GROUP_IDS = frozenset(
    {
        "120363191644275295@g.us",  # Talagante
        "120363211224471586@g.us",  # Isla de Maipo
        "120363215306582641@g.us",  # Zúñiga
        "120363319703806647@g.us",  # KONTROLAG
    }
)
PRUEBA_GROUP_ID = "120363430827455202@g.us"


@dataclass(frozen=True)
class Campo:
    id_campo: str
    nombre: str
    id_grupo_whapi: str | None
    activo: bool
    dias: dict


@dataclass(frozen=True)
class Action:
    id_campo: str
    nombre: str
    send: bool
    motivo: str | None
    record: bool
    group_id: str | None
    message: str | None


def fold_name(value: str | None) -> str:
    """btrim + upper, accents dropped. Same idea as unaccent() in SQL."""
    text = (value or "").strip()
    decomposed = unicodedata.normalize("NFD", text)
    without = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return without.upper()


def names_match(campo_nombre: str | None, pago_nombre: str | None) -> bool:
    left = fold_name(campo_nombre)
    right = fold_name(pago_nombre)
    return bool(left) and left == right


def weekday_on(dias: dict, day: date) -> bool:
    return bool(dias.get(WEEKDAYS[day.weekday()]))


def decide(
    *,
    alerta_activa: bool,
    weekday_on: bool,
    has_tarjas: bool,
    group_id: str | None,
    already_sent: bool,
) -> Action:
    """Return value is filled by plan(). This only decides send/motivo/record."""
    blank = Action("", "", False, None, False, None, None)
    if not alerta_activa or already_sent:
        return blank
    if not weekday_on:
        return Action("", "", False, MOTIVO_DIA_APAGADO, True, None, None)
    if has_tarjas:
        return Action("", "", False, MOTIVO_CON_REGISTRO, True, None, None)
    if not (group_id or "").strip():
        return Action("", "", False, MOTIVO_SIN_GRUPO, True, None, None)
    return Action("", "", True, MOTIVO_ENVIADO, True, None, None)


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


def format_fecha(day: date) -> str:
    """Weekday and date in words, so the message says which day it was."""
    return (
        f"{_WEEKDAY_ES[day.weekday()]} {day.day} de {_MONTH_ES[day.month - 1]} de {day.year}"
    )


def render_message(template: str | None, nombre: str, yesterday: date) -> str:
    """{fecha} is yesterday as 'miércoles 2 de diciembre de 2026'. {campo} is the tarjas_campo name."""
    text = (template or "").strip() or DEFAULT_MESSAGE
    return text.replace("{fecha}", format_fecha(yesterday)).replace("{campo}", nombre)


def alert_message(nombre: str, yesterday: date) -> str:
    return render_message(None, nombre, yesterday)


def prueba_message(hoy: date) -> str:
    return (
        "Prueba de Alerta tarjas registro. Fecha Chile "
        f"{hoy.strftime('%d/%m/%Y')}. "
        "Este mensaje no va a los grupos de los campos."
    )


def prueba_destination(group_id: str | None, blocked: set[str] | None = None) -> str:
    """Refuse every farm group. A new campo's group is blocked when passed in.

    Without `blocked`, only the seeded failure group is accepted. With it,
    the configured test group may change as long as it is not a farm group.
    """
    target = (group_id or "").strip()
    banned = set(FARM_GROUP_IDS)
    if blocked:
        banned.update(item.strip() for item in blocked if item and item.strip())
    if not target or target in banned:
        raise ValueError("prueba only sends to the test group")
    if blocked is None and target != PRUEBA_GROUP_ID:
        raise ValueError("prueba only sends to the test group")
    return target


def plan(
    campos: list[Campo],
    *,
    yesterday: date,
    alerta_activa: bool,
    has_tarjas,
    already_sent,
    template: str | None = None,
) -> list[Action]:
    """One action per active campo. An inactive alert yields nothing to send or record."""
    if not alerta_activa:
        return []
    actions: list[Action] = []
    for campo in campos:
        if not campo.activo:
            continue
        group = (campo.id_grupo_whapi or "").strip() or None
        day_on = weekday_on(campo.dias, yesterday)
        sent = bool(already_sent(campo.id_campo, yesterday))
        registered = False
        if day_on and not sent:
            registered = bool(has_tarjas(campo.nombre, yesterday))
        outcome = decide(
            alerta_activa=True,
            weekday_on=day_on,
            has_tarjas=registered,
            group_id=group,
            already_sent=sent,
        )
        message = render_message(template, campo.nombre, yesterday) if outcome.send else None
        actions.append(
            Action(
                id_campo=campo.id_campo,
                nombre=campo.nombre,
                send=outcome.send,
                motivo=outcome.motivo,
                record=outcome.record,
                group_id=group,
                message=message,
            )
        )
    return actions


def accepted(status: int) -> bool:
    return 200 <= status < 300


def dispatch_prueba(group_id: str | None, hoy: date, send, body: str | None = None, blocked: set[str] | None = None):
    """Call send once, and only after the destination is the prueba group.

    send(to, body) -> (status, response). A non-2xx is not a successful send.
    `body` is the saved template already rendered. Without it, the fixed prueba line is used.
    """
    target = prueba_destination(group_id, blocked)
    body = body or prueba_message(hoy)
    status, response = send(target, body)
    if not accepted(status):
        return {
            "to": target,
            "body": body,
            "status": status,
            "response": response,
            "enviado": False,
            "motivo": MOTIVO_ERROR,
            "exit": 1,
        }
    return {
        "to": target,
        "body": body,
        "status": status,
        "response": response,
        "enviado": True,
        "motivo": MOTIVO_PRUEBA,
        "exit": 0,
    }
