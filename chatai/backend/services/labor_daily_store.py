"""Postgres for the daily labor report per contractor. Callers own the transaction."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from pathlib import Path

from services.contractor_report_alert import FARM_IDS
from services.contractor_report_alert import Farm
from services.labor_daily_report import ALERT_ID
from services.labor_daily_report import FARM_GROUP_ALERT_ID
from services.labor_daily_report import REASON_HEADER
from services.labor_daily_report import REASON_NOTICE
from services.labor_daily_report import REASON_PDF
from services.labor_daily_report import WEEKDAY_COLUMNS
from services.labor_daily_report import FarmDays

_SCHEMA_NAME = "12_alerta_labores_diario.sql"

# Trato and Al día only. Tractorista, Bono and cosecha stay out.
PAY_TYPE_SQL = "LOWER(TRIM(tipo_pago)) IN ('trato', 'al dia', 'al día')"


def schema_path() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        path = parent / "sql" / "intranet" / _SCHEMA_NAME
        if path.is_file():
            return path
    return None


def ensure_schema(conn) -> None:
    path = schema_path()
    if path is None:
        return
    with conn.cursor() as cur:
        cur.execute(path.read_text(encoding="utf-8"))


def load_settings(conn) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "activo", to_char("hora", 'HH24:MI'), "mensaje",
                   "grupo_prueba_id", "grupo_prueba_nombre"
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (ALERT_ID,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "active": bool(row[0]),
        "send_time": row[1] or "",
        "message": row[2] or "",
        "trial_group_id": row[3] or "",
        "trial_group_name": row[4] or "",
    }


def save_settings(conn, *, active: bool, send_time: str, message: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE intranet.alerta
            SET "activo" = %s, "hora" = %s, "mensaje" = %s
            WHERE "id" = %s
            """,
            (active, send_time, message, ALERT_ID),
        )
        if cur.rowcount != 1:
            raise LookupError(ALERT_ID)


def load_farms(conn) -> list[FarmDays]:
    """Farms 1..4 with the group, Activo and work days stored for the 08:00 alert."""
    day_columns = ", ".join(f'cam."{name}"' for name in WEEKDAY_COLUMNS)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT c."id_campo"::text, c."nombre", cam."id_grupo_whapi",
                   COALESCE(cam."activo", FALSE), {day_columns}
            FROM appsheet.tarjas_campo c
            LEFT JOIN intranet.campos cam
              ON cam."id_campo" = c."id_campo"::text
             AND cam."alerta_id" = %s
            WHERE c."id_campo"::text = ANY(%s)
            ORDER BY c."id_campo"::text
            """,
            (FARM_GROUP_ALERT_ID, list(FARM_IDS)),
        )
        rows = cur.fetchall()
    farms = []
    for row in rows:
        farm = Farm(
            farm_id=str(row[0]),
            name=row[1] or "",
            group_id=(row[2] or "").strip() or None,
        )
        days = {name: bool(value) for name, value in zip(WEEKDAY_COLUMNS, row[4:])}
        farms.append(FarmDays(farm=farm, days=days, active=bool(row[3])))
    return farms


def load_blocked_groups(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_grupo_whapi"
            FROM intranet.campos
            WHERE btrim(coalesce("id_grupo_whapi", '')) <> ''
            """
        )
        return {row[0].strip() for row in cur.fetchall() if row[0] and str(row[0]).strip()}


def day_status(conn, day: date) -> list[dict]:
    """Per farm name and contractor: all rows and approved rows on the day."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT nombre_campo, contratista,
                   COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE estado = 'Aprobado') AS approved
            FROM appsheet.tarjas_pagos
            WHERE fecha::date = %s
              AND {PAY_TYPE_SQL}
              AND btrim(coalesce(contratista, '')) <> ''
            GROUP BY nombre_campo, contratista
            ORDER BY nombre_campo, contratista
            """,
            (day,),
        )
        rows = cur.fetchall()
    return [
        {"empresa": row[0], "contractor": row[1], "total": int(row[2]), "approved": int(row[3])}
        for row in rows
    ]


def report_rows(cur, contractor: str, empresa: str, start: date, end: date) -> list[dict]:
    """Approved Trato and Al día rows of one contractor and farm in the window."""
    cur.execute(
        f"""
        SELECT trabajador, rut_trabajador, labor, cuartel_cc, tipo_pago,
               fecha::date,
               COALESCE(total_trabajado, 0),
               COALESCE(total_contratista, 0),
               COALESCE(horas_extras, 0)
        FROM appsheet.tarjas_pagos
        WHERE fecha::date BETWEEN %s AND %s
          AND estado = 'Aprobado'
          AND {PAY_TYPE_SQL}
          AND contratista = %s
          AND nombre_campo = %s
        """,
        (start, end, contractor, empresa),
    )
    return [
        {
            "trabajador": row[0],
            "rut": row[1],
            "labor": row[2],
            "cc": row[3],
            "tipo_pago": row[4],
            "fecha": row[5],
            "total_trabajado": row[6],
            "total_contratista": row[7],
            "horas_extras": row[8],
        }
        for row in cur.fetchall()
    ]


def lock_farm_day(conn, farm_id: str, day: date) -> None:
    token = f"{ALERT_ID}:{farm_id}:{day.isoformat()}"
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (token,))


def sent_state(conn, farm_id: str, day: date) -> tuple[bool, set[str]]:
    """(header sent, contractors already sent) for a real send of that day."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "motivo", "contratista"
            FROM intranet.labores_envio
            WHERE "alerta_id" = %s
              AND "id_campo" = %s
              AND "fecha" = %s
              AND "motivo" IN (%s, %s, %s)
            """,
            (ALERT_ID, farm_id, day, REASON_HEADER, REASON_PDF, REASON_NOTICE),
        )
        rows = cur.fetchall()
    header = any(row[0] == REASON_HEADER for row in rows)
    done = {row[1] for row in rows if row[0] != REASON_HEADER and row[1]}
    return header, done


def already_noted(conn, farm_id: str, day: date, reason: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM intranet.labores_envio
                WHERE "alerta_id" = %s AND "id_campo" = %s
                  AND "fecha" = %s AND "motivo" = %s
            )
            """,
            (ALERT_ID, farm_id, day, reason),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def insert_envio(
    conn,
    *,
    farm_id: str,
    day: date,
    contractor: str | None,
    reason: str,
    group_id: str | None,
    message: str | None,
    reviewed_at: datetime,
    sent_at: datetime | None,
) -> None:
    """Times are Santiago wall clock, stored without zone."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO intranet.labores_envio (
                "id", "alerta_id", "id_campo", "fecha", "contratista", "motivo",
                "id_grupo_whapi", "mensaje", "revisado_en", "enviado_en"
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                ALERT_ID,
                farm_id,
                day,
                contractor,
                reason,
                group_id,
                (message or "")[:1000] or None,
                reviewed_at.replace(tzinfo=None),
                sent_at.replace(tzinfo=None) if sent_at else None,
            ),
        )


def load_history(conn, limit: int = 30) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_campo", "fecha", "contratista", "motivo", "mensaje", "revisado_en"
            FROM intranet.labores_envio
            WHERE "alerta_id" = %s
            ORDER BY "revisado_en" DESC
            LIMIT %s
            """,
            (ALERT_ID, limit),
        )
        rows = cur.fetchall()
    return [
        {
            "farm_id": row[0],
            "day": row[1],
            "contractor": row[2],
            "reason": row[3],
            "message": (row[4] or "")[:300],
            "reviewed_at": row[5],
        }
        for row in rows
    ]
