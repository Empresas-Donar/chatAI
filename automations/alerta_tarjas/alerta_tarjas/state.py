"""Postgres for intranet.alerta and intranet.alerta_envio. Append-only history."""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

from alerta_tarjas.decision import ALERT_ID
from alerta_tarjas.decision import WEEKDAYS
from alerta_tarjas.decision import PaymentRow

ROOT = Path(__file__).resolve().parents[1]

# Any estado counts. This is not Costo Empresa: no factor and no total_pagar.
TARJAS_EXISTS_SQL = """
SELECT EXISTS (
    SELECT 1
    FROM appsheet.tarjas_pagos p
    WHERE p."fecha"::date = %s
      AND upper(btrim(unaccent(coalesce(p."nombre_campo", ''))))
        = upper(btrim(unaccent(coalesce(%s, ''))))
)
"""


def dotenv_paths(root: Path) -> list[Path]:
    """Local repo dotenv files. The Cloud Run image lives at /app and has none."""
    if len(root.parents) < 2:
        return []
    repo = root.parents[1]
    return [repo / ".env", repo / "chatai" / ".env"]


def _load_env() -> None:
    for path in dotenv_paths(ROOT):
        load_dotenv(path)


def connect():
    _load_env()
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        return psycopg2.connect(database_url)
    host = os.environ["DB_HOST"]
    kwargs = dict(
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
    if host.startswith("/"):
        return psycopg2.connect(host=host, **kwargs)
    return psycopg2.connect(
        host=host,
        port=int(os.environ.get("DB_PORT", 5432)),
        **kwargs,
    )


def schema_files() -> list[Path]:
    here = Path(__file__).resolve()
    names = (
        "05_alerta_tarjas.sql",
        "06_alerta_mensaje.sql",
        "07_alerta_envio_unico.sql",
        "08_alerta_campos.sql",
        "10_tarjas_aprobacion_diaria.sql",
    )
    for parent in here.parents:
        folder = parent / "sql" / "intranet"
        paths = [folder / name for name in names]
        if paths[0].is_file():
            return [path for path in paths if path.is_file()]
    return []


def schema_file() -> Path | None:
    files = schema_files()
    return files[0] if files else None


def ensure_schema(conn) -> None:
    paths = schema_files()
    if not paths:
        return
    with conn.cursor() as cur:
        for path in paths:
            cur.execute(path.read_text(encoding="utf-8"))
    conn.commit()


_ALERT_COLUMNS = """
    "id", "nombre", "activo", "hora"::text AS hora,
    "grupo_prueba_id", "grupo_prueba_nombre", "mensaje", "aprobacion_diaria"
"""


def load_alert(conn, alert_id: str = ALERT_ID) -> dict | None:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT {_ALERT_COLUMNS}
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (alert_id,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def load_alerts(conn) -> list[dict]:
    """Every alert row. The caller decides which active ones to run."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT {_ALERT_COLUMNS}
            FROM intranet.alerta
            ORDER BY "id"
            """
        )
        return [dict(row) for row in cur.fetchall()]


def load_farms(conn, alert_id: str = ALERT_ID) -> list[dict]:
    """Active farms of one alert, with the name from tarjas_campo."""
    columns = ", ".join(f'cam."{day}"' for day in WEEKDAYS)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT cam."id_campo",
                   c."nombre",
                   cam."id_grupo_whapi",
                   cam."activo",
                   {columns}
            FROM intranet.campos cam
            JOIN appsheet.tarjas_campo c
              ON c."id_campo"::text = cam."id_campo"
            WHERE cam."activo"
              AND cam."alerta_id" = %s
            ORDER BY cam."id_campo"
            """,
            (alert_id,),
        )
        rows = cur.fetchall()
    return [dict(row) for row in rows]


def load_group_ids(conn) -> set[str]:
    """Every farm group, including inactive ones. The trial send must not use them."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_grupo_whapi"
            FROM intranet.campos
            WHERE btrim(coalesce("id_grupo_whapi", '')) <> ''
            """
        )
        return {row[0].strip() for row in cur.fetchall() if row[0] and row[0].strip()}


def tarjas_names(conn, yesterday: date) -> set[str]:
    """One read of yesterday's pagos. Names are already folded."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT upper(btrim(unaccent(coalesce("nombre_campo", ''))))
            FROM appsheet.tarjas_pagos
            WHERE "fecha"::date = %s
            """,
            (yesterday,),
        )
        return {row[0] for row in cur.fetchall() if row[0]}


def has_registered_rows(conn, farm_name: str, yesterday: date) -> bool:
    with conn.cursor() as cur:
        cur.execute(TARJAS_EXISTS_SQL, (yesterday, farm_name))
        row = cur.fetchone()
    return bool(row and row[0])


def lock_send(conn, alert_id: str, farm_id: str, yesterday: date) -> None:
    """Hold until this transaction commits, so two runs cannot both send."""
    token = f"{alert_id}:{farm_id}:{yesterday.isoformat()}"
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (token,))


def already_noted(conn, alert_id: str, farm_id: str, yesterday: date, reason: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM intranet.alerta_envio
                WHERE "alerta_id" = %s
                  AND "id_campo" = %s
                  AND "fecha_revisada" = %s
                  AND "motivo" = %s
            )
            """,
            (alert_id, farm_id, yesterday, reason),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def already_sent(conn, alert_id: str, farm_id: str, yesterday: date) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM intranet.alerta_envio
                WHERE "alerta_id" = %s
                  AND "id_campo" = %s
                  AND "fecha_revisada" = %s
                  AND "enviado"
            )
            """,
            (alert_id, farm_id, yesterday),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def insert_send(
    conn,
    *,
    alert_id: str,
    farm_id: str,
    reviewed_on: date,
    sent: bool,
    reason: str,
    group_id: str | None,
    message: str | None,
    reviewed_at: datetime,
    sent_at: datetime | None,
) -> str:
    row_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO intranet.alerta_envio (
                "id", "alerta_id", "id_campo", "fecha_revisada", "enviado", "motivo",
                "id_grupo_whapi", "mensaje", "revisado_en", "enviado_en"
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s AT TIME ZONE 'America/Santiago',
                CASE
                    WHEN %s IS NULL THEN NULL
                    ELSE %s AT TIME ZONE 'America/Santiago'
                END
            )
            """,
            (
                row_id,
                alert_id,
                farm_id,
                reviewed_on,
                sent,
                reason,
                group_id,
                message,
                reviewed_at,
                sent_at,
                sent_at,
            ),
        )
    return row_id


def payment_rows(conn, start: date, end: date) -> dict[tuple[str, date], list[PaymentRow]]:
    """Rows from start to end, by (folded farm name, day). Any estado. No amounts."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT upper(btrim(unaccent(coalesce(p."nombre_campo", '')))),
                   p."fecha"::date,
                   coalesce(p."contratista", ''),
                   coalesce(p."tipo_pago", ''),
                   coalesce(p."trabajador", ''),
                   coalesce(p."labor", ''),
                   coalesce(p."horas_trabajadas", 0)::float8,
                   CASE
                       WHEN p."numero_personas"::text ~ '^\\s*[0-9]+([.,]0+)?\\s*$'
                       THEN round(replace(btrim(p."numero_personas"::text), ',', '.')::numeric)::int
                       ELSE 0
                   END,
                   coalesce(p."maquina"::text, '')
            FROM appsheet.tarjas_pagos p
            WHERE p."fecha"::date BETWEEN %s AND %s
            """,
            (start, end),
        )
        found: dict[tuple[str, date], list[PaymentRow]] = {}
        for farm, day, *rest in cur.fetchall():
            found.setdefault((farm, day), []).append(PaymentRow(*rest))
    return found


# 12:00 reminder (issue #206). A day is pending when its 08:00 message went
# out, it has tarjas, and it has no approval or its rows changed after one.
PENDING_SQL = """
WITH sent AS (
    SELECT e."fecha_revisada" AS fecha, min(e."enviado_en")::date AS sent_on
    FROM intranet.alerta_envio e
    WHERE e."alerta_id" = %s
      AND e."id_campo" = %s
      AND e."motivo" = 'enviado'
      AND e."fecha_revisada" >= %s
    GROUP BY e."fecha_revisada"
)
SELECT s.fecha, s.sent_on
FROM sent s
LEFT JOIN intranet.tarjas_aprobacion_diaria a
  ON a."id_campo" = %s AND a."fecha" = s.fecha
WHERE EXISTS (
        SELECT 1
        FROM appsheet.tarjas_pagos p
        WHERE p."fecha"::date = s.fecha
          AND upper(btrim(unaccent(coalesce(p."nombre_campo", ''))))
            = upper(btrim(unaccent(coalesce(%s, ''))))
      )
  AND (a."huella" IS NULL OR a."huella" <> intranet.tarjas_huella_dia(%s, s.fecha))
  AND NOT EXISTS (
        SELECT 1
        FROM intranet.tarjas_aprobacion_aviso v
        WHERE v."id_campo" = %s AND v."fecha" = s.fecha AND v."tipo" = %s
      )
ORDER BY s.fecha
"""


def pending_days(conn, alert_id: str, farm_id: str, farm_name: str, since: date, kind: str):
    """Pending days of one farm without a notice of that kind yet."""
    from alerta_tarjas.decision import PendingDay

    with conn.cursor() as cur:
        cur.execute(
            PENDING_SQL,
            (alert_id, farm_id, since, farm_id, farm_name, farm_name, farm_id, kind),
        )
        return [PendingDay(day, sent_on) for day, sent_on in cur.fetchall()]


def manager_phone(conn, farm_id: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT "telefono" FROM intranet.encargado_campo WHERE "id_campo" = %s',
            (farm_id,),
        )
        row = cur.fetchone()
    phone = (row[0] or "").strip() if row else ""
    return phone or None


def insert_notice(conn, *, farm_id: str, day: date, kind: str, to: str, message: str, sent_at: datetime) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO intranet.tarjas_aprobacion_aviso (
                "id_campo", "fecha", "tipo", "destino", "mensaje", "enviado_en"
            ) VALUES (%s, %s, %s, %s, %s, %s AT TIME ZONE 'America/Santiago')
            ON CONFLICT ("id_campo", "fecha", "tipo") DO NOTHING
            """,
            (farm_id, day, kind, to, message, sent_at),
        )
