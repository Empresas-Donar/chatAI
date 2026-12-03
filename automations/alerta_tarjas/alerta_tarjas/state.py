"""Postgres for intranet.alerta and intranet.alerta_envio. Append-only history."""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

from alerta_tarjas.decision import ALERTA_ID
from alerta_tarjas.decision import WEEKDAYS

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


def schema_file() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "sql" / "intranet" / "05_alerta_tarjas.sql"
        if candidate.is_file():
            return candidate
    return None


def ensure_schema(conn) -> None:
    path = schema_file()
    if path is None:
        return
    with conn.cursor() as cur:
        cur.execute(path.read_text(encoding="utf-8"))
    conn.commit()


def load_alerta(conn) -> dict | None:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT "id", "nombre", "activo", "hora"::text AS hora,
                   "grupo_prueba_id", "grupo_prueba_nombre"
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (ALERTA_ID,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def load_campos(conn) -> list[dict]:
    """Active intranet.campos rows, with the name from tarjas_campo."""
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
            ORDER BY cam."id_campo"
            """
        )
        rows = cur.fetchall()
    return [dict(row) for row in rows]


def has_tarjas(conn, nombre: str, yesterday: date) -> bool:
    with conn.cursor() as cur:
        cur.execute(TARJAS_EXISTS_SQL, (yesterday, nombre))
        row = cur.fetchone()
    return bool(row and row[0])


def already_sent(conn, id_campo: str, yesterday: date) -> bool:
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
            (ALERTA_ID, id_campo, yesterday),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def insert_envio(
    conn,
    *,
    id_campo: str,
    fecha_revisada: date,
    enviado: bool,
    motivo: str,
    id_grupo_whapi: str | None,
    mensaje: str | None,
    revisado_en: datetime,
    enviado_en: datetime | None,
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
                ALERTA_ID,
                id_campo,
                fecha_revisada,
                enviado,
                motivo,
                id_grupo_whapi,
                mensaje,
                revisado_en,
                enviado_en,
                enviado_en,
            ),
        )
    return row_id
