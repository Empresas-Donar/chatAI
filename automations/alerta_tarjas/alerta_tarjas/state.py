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


def schema_files() -> list[Path]:
    here = Path(__file__).resolve()
    names = (
        "05_alerta_tarjas.sql",
        "06_alerta_mensaje.sql",
        "07_alerta_envio_unico.sql",
        "08_alerta_campos.sql",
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


_ALERTA_COLUMNS = """
    "id", "nombre", "activo", "hora"::text AS hora,
    "grupo_prueba_id", "grupo_prueba_nombre", "mensaje"
"""


def load_alerta(conn, alerta_id: str = ALERTA_ID) -> dict | None:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT {_ALERTA_COLUMNS}
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (alerta_id,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def load_alertas(conn) -> list[dict]:
    """Every alert row. The caller decides which active ones to run."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT {_ALERTA_COLUMNS}
            FROM intranet.alerta
            ORDER BY "id"
            """
        )
        return [dict(row) for row in cur.fetchall()]


def load_campos(conn, alerta_id: str = ALERTA_ID) -> list[dict]:
    """Active campos of one alert, with the name from tarjas_campo."""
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
            (alerta_id,),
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


def has_tarjas(conn, nombre: str, yesterday: date) -> bool:
    with conn.cursor() as cur:
        cur.execute(TARJAS_EXISTS_SQL, (yesterday, nombre))
        row = cur.fetchone()
    return bool(row and row[0])


def lock_envio(conn, alerta_id: str, id_campo: str, yesterday: date) -> None:
    """Hold until this transaction commits, so two runs cannot both send."""
    token = f"{alerta_id}:{id_campo}:{yesterday.isoformat()}"
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (token,))


def already_noted(conn, alerta_id: str, id_campo: str, yesterday: date, motivo: str) -> bool:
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
            (alerta_id, id_campo, yesterday, motivo),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def already_sent(conn, alerta_id: str, id_campo: str, yesterday: date) -> bool:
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
            (alerta_id, id_campo, yesterday),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def insert_envio(
    conn,
    *,
    alerta_id: str,
    id_campo: str,
    fecha_revisada: date,
    enviado: bool,
    motivo: str,
    id_grupo_whapi: str | None,
    message: str | None,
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
                alerta_id,
                id_campo,
                fecha_revisada,
                enviado,
                motivo,
                id_grupo_whapi,
                message,
                revisado_en,
                enviado_en,
                enviado_en,
            ),
        )
    return row_id
