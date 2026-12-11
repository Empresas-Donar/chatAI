"""Daily tarjas approval over WhatsApp (issue #206).

The 08:00 job sends each farm group the list of yesterday's tarjas. Any group
member answers APROBADO. Whapi posts that message to the webhook, and this
module stores one row per farm and day in intranet.tarjas_aprobacion_diaria.

It does not touch appsheet.tarjas_pagos."estado". It is not Costo Empresa and
shows no amounts.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta

ALERT_ID = "alerta-tarjas-registro"
APPROVAL_WORD = "APROBADO"
# How far back an APROBADO still reaches a day that got its summary.
PENDING_DAYS = 7
MAX_RANGE_DAYS = 31

STATUS_NO_ROWS = "sin_tarjas"
STATUS_PENDING = "por_aprobar"
STATUS_APPROVED = "aprobado"
STATUS_CHANGED = "cambio"

_WEEKDAY_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MONTH_ES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
    "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)
_TRAILING = re.compile(r"[\s.!¡,;:✅👍]+$")


def format_date(day: date) -> str:
    return f"{_WEEKDAY_ES[day.weekday()]} {day.day} de {_MONTH_ES[day.month - 1]} de {day.year}"


def _fold(text: str | None) -> str:
    decomposed = unicodedata.normalize("NFD", (text or "").strip())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").upper()


def is_approval(text: str | None) -> bool:
    """APROBADO alone, any case, with or without accents or a trailing mark."""
    folded = _TRAILING.sub("", _fold(text))
    return folded == APPROVAL_WORD


def approval_messages(payload) -> list[dict]:
    """Group text messages that say APROBADO, from someone other than us."""
    if not isinstance(payload, dict):
        return []
    found = []
    for message in payload.get("messages") or []:
        if not isinstance(message, dict) or message.get("from_me"):
            continue
        if message.get("type") != "text":
            continue
        chat_id = str(message.get("chat_id") or "").strip()
        if not chat_id.endswith("@g.us"):
            continue
        body = (message.get("text") or {}).get("body") if isinstance(message.get("text"), dict) else None
        if not is_approval(body):
            continue
        phone = str(message.get("from") or "").strip()
        if not phone:
            continue
        found.append(
            {
                "chat_id": chat_id,
                "phone": phone,
                "name": (str(message.get("from_name") or "").strip() or None),
                "id": (str(message.get("id") or "").strip() or None),
            }
        )
    return found


def day_status(rows: int, current: str | None, approved: str | None) -> str:
    if approved and current and approved != current:
        return STATUS_CHANGED
    if approved:
        return STATUS_APPROVED
    if rows <= 0:
        return STATUS_NO_ROWS
    return STATUS_PENDING


def reply_text(farm_name: str, days: list[date], name: str | None) -> str:
    if not days:
        return f"No hay tarjas pendientes de aprobar en {farm_name}."
    listed = " y del ".join(format_date(day) for day in days)
    who = f" Aprobó {name}." if name else ""
    return (
        f"Aprobadas las tarjas de {farm_name} del {listed}.{who} "
        "Desde ahora solo el encargado de campo puede cambiarlas."
    )


_FARM_SQL = """
SELECT cam."id_campo", c."nombre"
FROM intranet.campos cam
JOIN appsheet.tarjas_campo c
  ON c."id_campo"::text = cam."id_campo"
JOIN intranet.alerta a
  ON a."id" = cam."alerta_id"
WHERE cam."alerta_id" = %s
  AND cam."activo"
  AND a."activo"
  AND a."aprobacion_diaria"
  AND btrim(cam."id_grupo_whapi") = %s
ORDER BY cam."id_campo"
LIMIT 1
"""

_SENT_DAYS_SQL = """
SELECT DISTINCT "fecha_revisada"
FROM intranet.alerta_envio
WHERE "alerta_id" = %s
  AND "id_campo" = %s
  AND "motivo" = 'enviado'
  AND "fecha_revisada" >= %s
ORDER BY "fecha_revisada"
"""

_DAY_SQL = """
SELECT intranet.tarjas_huella_dia(%s, %s),
       (SELECT count(*)
        FROM appsheet.tarjas_pagos p
        WHERE p."fecha"::date = %s
          AND upper(btrim(unaccent(coalesce(p."nombre_campo", ''))))
            = upper(btrim(unaccent(coalesce(%s, ''))))),
       (SELECT a."huella"
        FROM intranet.tarjas_aprobacion_diaria a
        WHERE a."id_campo" = %s AND a."fecha" = %s)
"""

_UPSERT_SQL = """
INSERT INTO intranet.tarjas_aprobacion_diaria (
    "id_campo", "fecha", "huella", "filas",
    "aprobado_por_telefono", "aprobado_por_nombre", "id_mensaje", "aprobado_en"
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s AT TIME ZONE 'America/Santiago')
ON CONFLICT ("id_campo", "fecha") DO UPDATE SET
    "huella" = EXCLUDED."huella",
    "filas" = EXCLUDED."filas",
    "aprobado_por_telefono" = EXCLUDED."aprobado_por_telefono",
    "aprobado_por_nombre" = EXCLUDED."aprobado_por_nombre",
    "id_mensaje" = EXCLUDED."id_mensaje",
    "aprobado_en" = EXCLUDED."aprobado_en"
"""


def approve(conn, message: dict, now: datetime) -> dict | None:
    """Approve every summarized day of that group still pending.

    None when the group is not a farm with daily approval on. A day already
    approved with the same rows is left as it is. A day whose rows changed
    after approving is approved again with the new fingerprint.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"aprobacion:{message['chat_id']}",))
        cur.execute(_FARM_SQL, (ALERT_ID, message["chat_id"]))
        farm = cur.fetchone()
        if farm is None:
            return None
        farm_id, farm_name = str(farm[0]), farm[1] or ""
        cur.execute(_SENT_DAYS_SQL, (ALERT_ID, farm_id, now.date() - timedelta(days=PENDING_DAYS)))
        days = [row[0] for row in cur.fetchall()]
        approved = []
        for day in days:
            cur.execute(_DAY_SQL, (farm_name, day, day, farm_name, farm_id, day))
            current, rows, stored = cur.fetchone()
            if not rows or stored == current:
                continue
            cur.execute(
                _UPSERT_SQL,
                (farm_id, day, current, rows, message["phone"], message["name"], message["id"], now),
            )
            approved.append(day)
    return {
        "id_campo": farm_id,
        "campo": farm_name,
        "fechas": approved,
        "respuesta": reply_text(farm_name, approved, message["name"]),
    }


_STATUS_SQL = """
WITH days AS (
    SELECT d::date AS fecha
    FROM generate_series(%s::date, %s::date, interval '1 day') d
),
farms AS (
    SELECT cam."id_campo", c."nombre"
    FROM intranet.campos cam
    JOIN appsheet.tarjas_campo c
      ON c."id_campo"::text = cam."id_campo"
    WHERE cam."alerta_id" = %s
      AND cam."activo"
)
SELECT f."id_campo",
       f."nombre",
       d."fecha",
       (SELECT count(*)
        FROM appsheet.tarjas_pagos p
        WHERE p."fecha"::date = d."fecha"
          AND upper(btrim(unaccent(coalesce(p."nombre_campo", ''))))
            = upper(btrim(unaccent(coalesce(f."nombre", ''))))) AS filas,
       intranet.tarjas_huella_dia(f."nombre", d."fecha") AS huella,
       a."huella" AS huella_aprobada,
       to_char(a."aprobado_en", 'DD/MM/YYYY HH24:MI') AS aprobado_en,
       a."aprobado_por_nombre"
FROM farms f
CROSS JOIN days d
LEFT JOIN intranet.tarjas_aprobacion_diaria a
  ON a."id_campo" = f."id_campo" AND a."fecha" = d."fecha"
ORDER BY f."id_campo", d."fecha"
"""


def week_status(conn, start: date, end: date) -> list[dict]:
    """One row per active farm and day: sin_tarjas, por_aprobar, aprobado or cambio."""
    if end < start:
        raise ValueError("end before start")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ValueError("range too long")
    with conn.cursor() as cur:
        cur.execute(_STATUS_SQL, (start, end, ALERT_ID))
        records = cur.fetchall()
    out = []
    for farm_id, farm_name, day, rows, current, stored, approved_at, approved_by in records:
        out.append(
            {
                "id_campo": str(farm_id),
                "campo": farm_name or "",
                "fecha": day.isoformat(),
                "filas": int(rows or 0),
                "estado": day_status(int(rows or 0), current, stored),
                "aprobado_en": approved_at,
                "aprobado_por": approved_by,
            }
        )
    return out


def approval_enabled(conn) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT coalesce("aprobacion_diaria", FALSE) FROM intranet.alerta WHERE "id" = %s',
            (ALERT_ID,),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def unapproved_by_farm(statuses: list[dict]) -> dict[str, list[date]]:
    """Days still pending or changed after approving, by farm id."""
    out: dict[str, list[date]] = {}
    for row in statuses:
        if row["estado"] in (STATUS_PENDING, STATUS_CHANGED):
            out.setdefault(row["id_campo"], []).append(date.fromisoformat(row["fecha"]))
    return {farm: sorted(days) for farm, days in out.items()}


def close_note(days: list[date]) -> str:
    """Line added to the Wednesday close message of one farm."""
    if not days:
        return "Todos los días de la semana quedaron aprobados en el WhatsApp."
    listed = ", ".join(format_date(day) for day in days)
    return f"⚠ Días sin aprobar en el WhatsApp: {listed}."
