"""Postgres for tarjas liquidations. Callers own the transaction."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from pathlib import Path

from psycopg2 import errors

from tarjas_empresa import not_tractorista_sql

from services.contractor_report_alert import fold_name
from services.contractor_report_alert import match_farm
from services.contractor_report_store import load_farms

_SCHEMA_NAME = "10_liquidaciones.sql"

STATUS_DRAFT = "borrador"
STATUS_PENDING = "pendiente"
STATUS_SENT = "enviado"
STATUS_FIELD = "aprobado_campo"
STATUS_APPROVED = "aprobado"
LEVEL_FIELD = "campo"
LEVEL_GENERAL = "general"
KIND_TARJAS = "tarjas"
KIND_TRACTORISTA = "tractorista"
KIND_LABEL = {
    KIND_TARJAS: "Tarjas",
    KIND_TRACTORISTA: "Tractoristas",
}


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


def contractors_with_tarjas(
    conn, start: date, end: date, kind: str = KIND_TARJAS
) -> list[dict]:
    """Contractors who had tarjas in the range. Kind picks labores or tractoristas."""
    farms = load_farms(conn)
    kind_sql = (
        "LOWER(TRIM(tipo_pago)) = 'tractorista'"
        if kind == KIND_TRACTORISTA
        else not_tractorista_sql()
    )
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT "nombre_campo",
                   "contratista",
                   COUNT(*)::int AS row_count,
                   COUNT(*) FILTER (WHERE "estado" = 'Aprobado')::int AS approved_count
            FROM appsheet.tarjas_pagos
            WHERE "fecha"::date BETWEEN %s AND %s
              AND {kind_sql}
              AND btrim(coalesce("contratista", '')) <> ''
              AND btrim(coalesce("nombre_campo", '')) <> ''
            GROUP BY "nombre_campo", "contratista"
            ORDER BY "nombre_campo", "contratista"
            """,
            (start, end),
        )
        rows = cur.fetchall()
    found = []
    for empresa, contractor, row_count, approved_count in rows:
        farm = match_farm(empresa, farms)
        if farm is None:
            continue
        name = (contractor or "").strip()
        field = (empresa or "").strip()
        if not name or not field:
            continue
        found.append(
            {
                "farm_id": farm.farm_id,
                "farm_name": farm.name,
                "empresa": field,
                "contractor": name,
                "row_count": int(row_count),
                "approved_count": int(approved_count),
                "has_group": bool(farm.group_id),
            }
        )
    found.sort(
        key=lambda item: (
            item["farm_id"],
            fold_name(item["contractor"]),
            item["contractor"],
        )
    )
    return found


def find_by_period(conn, kind: str, start: date, end: date) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id", "tipo", "fecha_inicio", "fecha_termino", "creado_en", "creado_por"
            FROM intranet.liquidacion
            WHERE "tipo" = %s
              AND "fecha_inicio" = %s
              AND "fecha_termino" = %s
            """,
            (kind, start, end),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return _liquidation_row(row)


def refresh_row_counts(conn, liquidation_id: str, kind: str, start: date, end: date) -> None:
    """Keep stored tarja counts aligned with the current period."""
    kind_sql = (
        "LOWER(TRIM(tipo_pago)) = 'tractorista'"
        if kind == KIND_TRACTORISTA
        else not_tractorista_sql()
    )
    with conn.cursor() as cur:
        cur.execute(
            f"""
            UPDATE intranet.liquidacion_contratista c
            SET "filas" = COALESCE(src.row_count, 0),
                "filas_aprobadas" = COALESCE(src.approved_count, 0)
            FROM intranet.liquidacion_contratista current
            LEFT JOIN (
                SELECT btrim("nombre_campo") AS empresa,
                       btrim("contratista") AS contratista,
                       COUNT(*)::int AS row_count,
                       COUNT(*) FILTER (WHERE "estado" = 'Aprobado')::int AS approved_count
                FROM appsheet.tarjas_pagos
                WHERE "fecha"::date BETWEEN %s AND %s
                  AND {kind_sql}
                  AND btrim(coalesce("contratista", '')) <> ''
                  AND btrim(coalesce("nombre_campo", '')) <> ''
                GROUP BY 1, 2
            ) src
              ON btrim(current."empresa") = src.empresa
             AND btrim(current."contratista") = src.contratista
            WHERE c."id" = current."id"
              AND c."liquidacion_id" = %s
            """,
            (start, end, liquidation_id),
        )


def load_liquidation(conn, liquidation_id: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id", "tipo", "fecha_inicio", "fecha_termino", "creado_en", "creado_por"
            FROM intranet.liquidacion
            WHERE "id" = %s
            """,
            (liquidation_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    item = _liquidation_row(row)
    refresh_row_counts(
        conn, liquidation_id, item["kind"], item["start_date"], item["end_date"]
    )
    item["contractors"] = load_contractors(conn, liquidation_id)
    return item


def load_history(conn) -> list[dict]:
    """One liquidation per week or month."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT l."id", l."tipo", l."fecha_inicio", l."fecha_termino",
                   l."creado_en", l."creado_por",
                   COUNT(c."id")::int,
                   COUNT(DISTINCT c."empresa")::int,
                   COUNT(*) FILTER (WHERE c."estado" = %s)::int,
                   COUNT(*) FILTER (WHERE c."estado" = %s)::int,
                   COUNT(*) FILTER (WHERE c."estado" = %s)::int,
                   COUNT(*) FILTER (WHERE c."estado" = %s)::int,
                   COUNT(*) FILTER (WHERE c."estado" = %s)::int,
                   COALESCE(SUM(c."envios"), 0)::int
            FROM intranet.liquidacion l
            JOIN intranet.liquidacion_contratista c
              ON c."liquidacion_id" = l."id"
            GROUP BY l."id", l."tipo", l."fecha_inicio", l."fecha_termino",
                     l."creado_en", l."creado_por"
            ORDER BY l."fecha_termino" DESC, l."fecha_inicio" DESC
            """,
            (
                STATUS_DRAFT,
                STATUS_PENDING,
                STATUS_SENT,
                STATUS_FIELD,
                STATUS_APPROVED,
            ),
        )
        rows = cur.fetchall()
    return [_week_history_row(row) for row in rows]


def load_contractor_liquidation(conn, liquidation_id: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c."id", l."id", l."tipo", l."fecha_inicio", l."fecha_termino",
                   l."creado_en", l."creado_por",
                   c."id_campo", c."empresa", c."contratista",
                   c."filas", c."filas_aprobadas", c."estado",
                   c."enviado_en", c."aprobado_campo_en", c."aprobado_campo_por",
                   c."aprobado_en", c."aprobado_por"
            FROM intranet.liquidacion_contratista c
            JOIN intranet.liquidacion l
              ON l."id" = c."liquidacion_id"
            WHERE c."id" = %s
            """,
            (liquidation_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return _history_row(row)


def load_contractors(conn, liquidation_id: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id", "id_campo", "empresa", "contratista",
                   "filas", "filas_aprobadas", "estado",
                   "enviado_en", "aprobado_campo_en", "aprobado_campo_por",
                   "aprobado_en", "aprobado_por", "envios", "huella"
            FROM intranet.liquidacion_contratista
            WHERE "liquidacion_id" = %s
            ORDER BY "empresa", "contratista"
            """,
            (liquidation_id,),
        )
        rows = cur.fetchall()
    return [_contractor_row(row) for row in rows]


def create_liquidation(
    conn,
    *,
    kind: str,
    start: date,
    end: date,
    created_by: str,
    created_at: datetime,
    contractors: list[dict],
) -> dict:
    existing = find_by_period(conn, kind, start, end)
    if existing is not None:
        loaded = load_liquidation(conn, existing["id"])
        loaded["created"] = False
        return loaded
    liquidation_id = str(uuid.uuid4())
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO intranet.liquidacion (
                    "id", "tipo", "fecha_inicio", "fecha_termino", "creado_en", "creado_por"
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (liquidation_id, kind, start, end, created_at, created_by),
            )
            for item in contractors:
                cur.execute(
                    """
                    INSERT INTO intranet.liquidacion_contratista (
                        "id", "liquidacion_id", "id_campo", "empresa", "contratista",
                        "filas", "filas_aprobadas", "estado"
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(uuid.uuid4()),
                        liquidation_id,
                        item["farm_id"],
                        item["empresa"],
                        item["contractor"],
                        item["row_count"],
                        item["approved_count"],
                        STATUS_DRAFT,
                    ),
                )
    except errors.UniqueViolation:
        conn.rollback()
        existing = find_by_period(conn, kind, start, end)
        if existing is None:
            raise
        loaded = load_liquidation(conn, existing["id"])
        loaded["created"] = False
        return loaded
    loaded = load_liquidation(conn, liquidation_id)
    loaded["created"] = True
    return loaded


def mark_sent(
    conn,
    liquidation_id: str,
    picks: list[tuple[str, str]],
    sent_at: datetime,
    fingerprints: dict[tuple[str, str], str] | None = None,
) -> int:
    if not picks:
        return 0
    known = fingerprints or {}
    updated = 0
    with conn.cursor() as cur:
        for farm_id, contractor in picks:
            digest = known.get((farm_id, contractor))
            cur.execute(
                """
                UPDATE intranet.liquidacion_contratista
                SET "estado" = CASE
                        WHEN "estado" = %s THEN %s
                        ELSE "estado"
                    END,
                    "enviado_en" = %s,
                    "envios" = COALESCE("envios", 0) + 1,
                    "huella" = COALESCE(%s, "huella")
                WHERE "liquidacion_id" = %s
                  AND "id_campo" = %s
                  AND "contratista" = %s
                  AND "estado" <> %s
                """,
                (
                    STATUS_PENDING,
                    STATUS_SENT,
                    sent_at,
                    digest,
                    liquidation_id,
                    farm_id,
                    contractor,
                    STATUS_DRAFT,
                ),
            )
            updated += cur.rowcount
    return updated


def seed_fingerprints(
    conn,
    liquidation_id: str,
    fingerprints: dict[tuple[str, str], str],
) -> None:
    """Keep the current PDF as the baseline when a send has no stored hash."""
    with conn.cursor() as cur:
        for (farm_id, contractor), digest in fingerprints.items():
            if not digest:
                continue
            cur.execute(
                """
                UPDATE intranet.liquidacion_contratista
                SET "huella" = %s
                WHERE "liquidacion_id" = %s
                  AND "id_campo" = %s
                  AND "contratista" = %s
                  AND "enviado_en" IS NOT NULL
                  AND ("huella" IS NULL OR btrim("huella") = '')
                """,
                (digest, liquidation_id, farm_id, contractor),
            )


def set_approved(
    conn,
    liquidation_id: str,
    farm_id: str,
    contractor: str,
    *,
    approved: bool,
    approved_by: str,
    approved_at: datetime,
    level: str = LEVEL_FIELD,
) -> dict | None:
    if level not in (LEVEL_FIELD, LEVEL_GENERAL):
        raise ValueError("level")
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "estado"
            FROM intranet.liquidacion_contratista
            WHERE "liquidacion_id" = %s
              AND "id_campo" = %s
              AND "contratista" = %s
            """,
            (liquidation_id, farm_id, contractor),
        )
        row = cur.fetchone()
        if row is None:
            return None
        current = row[0]
        if level == LEVEL_FIELD:
            _set_field_approval(
                cur,
                liquidation_id,
                farm_id,
                contractor,
                current,
                approved=approved,
                approved_by=approved_by,
                approved_at=approved_at,
            )
        else:
            _set_general_approval(
                cur,
                liquidation_id,
                farm_id,
                contractor,
                current,
                approved=approved,
                approved_by=approved_by,
                approved_at=approved_at,
            )
    contractors = load_contractors(conn, liquidation_id)
    for item in contractors:
        if item["farm_id"] == farm_id and item["contractor"] == contractor:
            return item
    return None


def _set_field_approval(
    cur,
    liquidation_id: str,
    farm_id: str,
    contractor: str,
    current: str,
    *,
    approved: bool,
    approved_by: str,
    approved_at: datetime,
) -> None:
    if approved:
        if current not in (STATUS_SENT, STATUS_FIELD, STATUS_APPROVED):
            raise ValueError("pending")
        if current == STATUS_SENT:
            cur.execute(
                """
                UPDATE intranet.liquidacion_contratista
                SET "estado" = %s,
                    "aprobado_campo_en" = %s,
                    "aprobado_campo_por" = %s
                WHERE "liquidacion_id" = %s
                  AND "id_campo" = %s
                  AND "contratista" = %s
                """,
                (
                    STATUS_FIELD,
                    approved_at,
                    approved_by,
                    liquidation_id,
                    farm_id,
                    contractor,
                ),
            )
        return
    if current == STATUS_APPROVED:
        raise ValueError("general")
    if current != STATUS_FIELD:
        raise ValueError("pending")
    cur.execute(
        """
        UPDATE intranet.liquidacion_contratista
        SET "estado" = %s,
            "aprobado_campo_en" = NULL,
            "aprobado_campo_por" = NULL
        WHERE "liquidacion_id" = %s
          AND "id_campo" = %s
          AND "contratista" = %s
        """,
        (STATUS_SENT, liquidation_id, farm_id, contractor),
    )


def _set_general_approval(
    cur,
    liquidation_id: str,
    farm_id: str,
    contractor: str,
    current: str,
    *,
    approved: bool,
    approved_by: str,
    approved_at: datetime,
) -> None:
    if approved:
        if current not in (STATUS_FIELD, STATUS_APPROVED):
            raise ValueError("campo")
        cur.execute(
            """
            UPDATE intranet.liquidacion_contratista
            SET "estado" = %s,
                "aprobado_en" = %s,
                "aprobado_por" = %s
            WHERE "liquidacion_id" = %s
              AND "id_campo" = %s
              AND "contratista" = %s
            """,
            (
                STATUS_APPROVED,
                approved_at,
                approved_by,
                liquidation_id,
                farm_id,
                contractor,
            ),
        )
        return
    if current != STATUS_APPROVED:
        raise ValueError("campo")
    cur.execute(
        """
        UPDATE intranet.liquidacion_contratista
        SET "estado" = %s,
            "aprobado_en" = NULL,
            "aprobado_por" = NULL
        WHERE "liquidacion_id" = %s
          AND "id_campo" = %s
          AND "contratista" = %s
        """,
        (STATUS_FIELD, liquidation_id, farm_id, contractor),
    )


def confirm_draft(conn, liquidation_id: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE intranet.liquidacion_contratista
            SET "estado" = %s
            WHERE "liquidacion_id" = %s
              AND "estado" = %s
            """,
            (STATUS_PENDING, liquidation_id, STATUS_DRAFT),
        )
        return cur.rowcount


def sent_fingerprint_state(
    conn, start: date, end: date
) -> dict[tuple[str, str], tuple[str, object]]:
    """Fingerprint and send time stored for each contractor in this period."""
    from services.contractor_report_alert import ALERT_ID

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_campo", "contratista", "huella", "enviado_en"
            FROM intranet.reporte_huella
            WHERE "alerta_id" = %s
              AND "fecha_inicio" = %s
              AND "fecha_termino" = %s
            """,
            (ALERT_ID, start, end),
        )
        rows = cur.fetchall()
    return {
        (str(row[0]), (row[1] or "").strip()): (row[2] or "", row[3])
        for row in rows
    }


def sent_fingerprints(conn, start: date, end: date) -> set[tuple[str, str]]:
    return set(sent_fingerprint_state(conn, start, end))


def delete_liquidation(conn, liquidation_id: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM intranet.liquidacion
            WHERE "id" = %s
            """,
            (liquidation_id,),
        )


def _liquidation_row(row) -> dict:
    return {
        "id": row[0],
        "kind": row[1],
        "start_date": row[2],
        "end_date": row[3],
        "created_at": row[4],
        "created_by": row[5],
    }


def _contractor_row(row) -> dict:
    return {
        "id": row[0],
        "farm_id": row[1],
        "empresa": row[2],
        "contractor": row[3],
        "row_count": int(row[4]),
        "approved_count": int(row[5]),
        "status": row[6],
        "sent_at": row[7],
        "field_approved_at": row[8],
        "field_approved_by": row[9],
        "approved_at": row[10],
        "approved_by": row[11],
        "send_count": int(row[12] or 0),
        "fingerprint": row[13] or "",
    }


def _history_row(row) -> dict:
    return {
        "id": row[0],
        "week_id": row[1],
        "kind": row[2],
        "start_date": row[3],
        "end_date": row[4],
        "created_at": row[5],
        "created_by": row[6],
        "farm_id": row[7],
        "empresa": row[8],
        "contractor": row[9],
        "row_count": int(row[10]),
        "approved_count": int(row[11]),
        "status": row[12],
        "sent_at": row[13],
        "field_approved_at": row[14],
        "field_approved_by": row[15],
        "approved_at": row[16],
        "approved_by": row[17],
    }


def _week_history_row(row) -> dict:
    draft_count = int(row[8])
    pending_count = int(row[9])
    sent_count = int(row[10])
    field_count = int(row[11])
    approved_count = int(row[12])
    contractor_count = int(row[6])
    if draft_count:
        status = STATUS_DRAFT
    elif approved_count == contractor_count and contractor_count:
        status = STATUS_APPROVED
    else:
        status = "en_proceso"
    return {
        "id": row[0],
        "kind": row[1],
        "start_date": row[2],
        "end_date": row[3],
        "created_at": row[4],
        "created_by": row[5],
        "contractor_count": contractor_count,
        "farm_count": int(row[7]),
        "draft_count": draft_count,
        "pending_count": pending_count,
        "sent_count": sent_count,
        "field_count": field_count,
        "approved_count": approved_count,
        "open_count": contractor_count - approved_count,
        "send_total": int(row[13] or 0),
        "status": status,
    }
