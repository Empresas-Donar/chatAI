"""Postgres for the weekly contractor report. Callers own the transaction."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from pathlib import Path

from services.contractor_report_alert import ALERT_ID
from services.contractor_report_alert import FARM_GROUP_ALERT_ID
from services.contractor_report_alert import FARM_IDS
from services.contractor_report_alert import Farm
from services.contractor_report_alert import compose_document_fingerprint
from services.contractor_report_alert import fold_name
from services.contractor_report_alert import status_against_send

_SCHEMA_NAME = "09_alerta_reporte_contratistas.sql"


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
            SELECT "id", "activo", to_char("hora", 'HH24:MI') AS hora,
                   "mensaje", "grupo_prueba_id", "grupo_prueba_nombre",
                   "fecha_inicio", "fecha_termino",
                   "dia_envio", "dias_antes"
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (ALERT_ID,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "active": bool(row[1]),
        "send_time": row[2] or "",
        "message": row[3] or "",
        "trial_group_id": row[4] or "",
        "trial_group_name": row[5] or "",
        "start_date": row[6],
        "end_date": row[7],
        "send_weekday": int(row[8]) if row[8] is not None else 2,
        "days_before": int(row[9]) if row[9] is not None else 7,
    }


def save_settings(
    conn,
    *,
    active: bool,
    send_time: str,
    message: str,
    start_date: date,
    end_date: date,
    send_weekday: int,
    days_before: int,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE intranet.alerta
            SET "activo" = %s,
                "hora" = %s,
                "mensaje" = %s,
                "fecha_inicio" = %s,
                "fecha_termino" = %s,
                "dia_envio" = %s,
                "dias_antes" = %s
            WHERE "id" = %s
            """,
            (
                active,
                send_time,
                message,
                start_date,
                end_date,
                send_weekday,
                days_before,
                ALERT_ID,
            ),
        )
        if cur.rowcount != 1:
            raise LookupError(ALERT_ID)


def load_farms(conn) -> list[Farm]:
    """Farms 1..4. The WhatsApp group is the one already stored for the 08:00 alert."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c."id_campo"::text,
                   c."nombre",
                   cam."id_grupo_whapi"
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
    for farm_id, name, group_id in rows:
        farms.append(
            Farm(
                farm_id=str(farm_id),
                name=name or "",
                group_id=(group_id or "").strip() or None,
            )
        )
    return farms


def load_blocked_groups(conn) -> set[str]:
    """Every id_grupo_whapi on intranet.campos. The trial send refuses them."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_grupo_whapi"
            FROM intranet.campos
            WHERE btrim(coalesce("id_grupo_whapi", '')) <> ''
            """
        )
        return {row[0].strip() for row in cur.fetchall() if row[0] and str(row[0]).strip()}


def load_catalog(conn) -> list[dict]:
    """One row per contractor name on farms 1..4. Duplicates stay; the roster folds them."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_campo"::text, "nombre"
            FROM appsheet.tarjas_contratistas
            WHERE "id_campo"::text = ANY(%s)
            ORDER BY "id_campo"::text, "nombre"
            """,
            (list(FARM_IDS),),
        )
        rows = cur.fetchall()
    return [
        {"farm_id": str(row[0]), "contractor": (row[1] or "").strip()}
        for row in rows
        if row[1] and str(row[1]).strip()
    ]


def cosecha_contractors(conn, start: date, end: date, farms) -> list[dict]:
    """Legal names with capachos that week, one list per farm."""
    from services.cosecha_pago import capachos_por_contratista

    found: list[dict] = []
    with conn.cursor() as cur:
        for farm in farms:
            counts = capachos_por_contratista(
                cur, start.isoformat(), end.isoformat(), farm.name
            )
            for name, capachos in counts.items():
                text = (name or "").strip()
                if text and int(capachos) > 0:
                    found.append(
                        {
                            "empresa": farm.name,
                            "contractor": text,
                            "capachos": int(capachos),
                        }
                    )
    return found


def contractor_counts(conn, start: date, end: date) -> list[dict]:
    """Approved contractor tarjas in the week. Tractorista rows stay out."""
    from services.contractor_report_pdf import detalle_where

    where, params = detalle_where(start, end)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT nombre_campo AS empresa,
                   contratista AS contractor,
                   COUNT(*)::int AS row_count
            FROM appsheet.tarjas_pagos
            {where}
              AND btrim(coalesce(contratista, '')) <> ''
              AND btrim(coalesce(nombre_campo, '')) <> ''
            GROUP BY nombre_campo, contratista
            ORDER BY nombre_campo, contratista
            """,
            params,
        )
        rows = cur.fetchall()
    return [
        {"empresa": row[0], "contractor": row[1], "row_count": int(row[2])}
        for row in rows
    ]


def _fingerprint_key(empresa: str | None, contractor: str | None) -> tuple[str, str]:
    return fold_name(empresa), fold_name(contractor)


def load_current_fingerprints(conn, start: date, end: date, farms) -> dict[tuple[str, str], str]:
    """Hash of each contractor PDF for this week, keyed by farm and contractor."""
    from services.contractor_report_pdf import detalle_where
    from services.cosecha_pago import document_totals

    where, params = detalle_where(start, end)
    bodies: dict[tuple[str, str], str] = {}
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT nombre_campo,
                   contratista,
                   md5(string_agg(
                       concat_ws('|',
                           "id_Resumen",
                           COALESCE(fecha::date::text, ''),
                           COALESCE(trabajador, ''),
                           COALESCE(labor, ''),
                           COALESCE(tipo_pago, ''),
                           COALESCE(cuartel_cc::text, ''),
                           COALESCE(horas_trabajadas::text, ''),
                           COALESCE(horas_extras::text, ''),
                           COALESCE(rendimiento::text, ''),
                           COALESCE(total_trabajado::text, ''),
                           COALESCE(total_contratista::text, '')
                       ),
                       E'\\n' ORDER BY "id_Resumen"
                   )) AS body
            FROM appsheet.tarjas_pagos
            {where}
              AND btrim(coalesce(contratista, '')) <> ''
              AND btrim(coalesce(nombre_campo, '')) <> ''
            GROUP BY nombre_campo, contratista
            """,
            params,
        )
        for empresa, contractor, body in cur.fetchall():
            key = _fingerprint_key(empresa, contractor)
            piece = body or ""
            bodies[key] = piece if key not in bodies else bodies[key] + "\n" + piece
        harvest: dict[tuple[str, str], tuple[int, int, int]] = {}
        for farm in farms:
            for name, totals in document_totals(
                cur, start.isoformat(), end.isoformat(), farm.name
            ).items():
                key = _fingerprint_key(farm.name, name)
                previous = harvest.get(key, (0, 0, 0))
                harvest[key] = (
                    previous[0] + totals[0],
                    previous[1] + totals[1],
                    previous[2] + totals[2],
                )
    keys = set(bodies) | set(harvest)
    found: dict[tuple[str, str], str] = {}
    for key in keys:
        capachos, trato, piso = harvest.get(key, (0, 0, 0))
        body = bodies.get(key, "")
        if not body and not capachos and not trato and not piso:
            continue
        found[key] = compose_document_fingerprint(body, capachos, trato, piso)
    return found


def load_sent_fingerprints(conn, start: date, end: date) -> dict[tuple[str, str], str]:
    """Last fingerprint stored for a group send of this week."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_campo", "contratista", "huella"
            FROM intranet.reporte_huella
            WHERE "alerta_id" = %s
              AND "fecha_inicio" = %s
              AND "fecha_termino" = %s
            """,
            (ALERT_ID, start, end),
        )
        rows = cur.fetchall()
    return {(row[0], (row[1] or "").strip()): row[2] for row in rows if row[1]}


def load_sent_names(conn, start: date, end: date) -> dict[str, set[str]]:
    """Contractors named on a successful group send for this week."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_campo", "contratistas"
            FROM intranet.reporte_envio
            WHERE "alerta_id" = %s
              AND "fecha_inicio" = %s
              AND "fecha_termino" = %s
              AND "enviado"
              AND "motivo" = 'enviado'
              AND "id_campo" <> 'prueba'
            """,
            (ALERT_ID, start, end),
        )
        rows = cur.fetchall()
    found: dict[str, set[str]] = {}
    for farm_id, text in rows:
        names = {part.strip() for part in (text or "").split(", ") if part.strip()}
        if not names:
            continue
        found.setdefault(farm_id, set()).update(names)
    return found


def document_statuses(conn, start: date, end: date, files) -> dict[tuple[str, str], str | None]:
    """actualizado, sin_cambios, or nothing when that PDF has never gone to a group."""
    farms = load_farms(conn)
    current = load_current_fingerprints(conn, start, end, farms)
    previous = load_sent_fingerprints(conn, start, end)
    sent_folded = {
        farm_id: {fold_name(name) for name in names}
        for farm_id, names in load_sent_names(conn, start, end).items()
    }
    statuses: dict[tuple[str, str], str | None] = {}
    seed: dict[str, dict[str, str]] = {}
    for item in files:
        name = (item.contractor or "").strip()
        key = _fingerprint_key(item.empresa or item.farm_name, name)
        digest = current.get(key)
        saved = previous.get((item.farm_id, name))
        was_sent = fold_name(name) in sent_folded.get(item.farm_id, set())
        status, store = status_against_send(digest, saved, was_sent)
        statuses[(item.farm_id, item.contractor)] = status
        if store and digest:
            seed.setdefault(item.farm_id, {})[name] = digest
    if seed:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("America/Santiago"))
        for farm_id, known in seed.items():
            remember_documents(
                conn,
                farm_id=farm_id,
                contractors=list(known),
                start=start,
                end=end,
                sent_at=now,
                known=known,
            )
    return statuses


def remember_documents(
    conn,
    *,
    farm_id: str,
    contractors: list[str],
    start: date,
    end: date,
    sent_at: datetime,
    known: dict[str, str] | None = None,
) -> None:
    """Store the fingerprint of each PDF that reached a farm group."""
    wanted = {(name or "").strip() for name in contractors if name and name.strip()}
    if not wanted:
        return
    if known is None:
        farms = load_farms(conn)
        current = load_current_fingerprints(conn, start, end, farms)
        farm = next((item for item in farms if item.farm_id == farm_id), None)
        empresa = farm.name if farm else ""
        known = {
            name: current[_fingerprint_key(empresa, name)]
            for name in wanted
            if _fingerprint_key(empresa, name) in current
        }
    with conn.cursor() as cur:
        for name in sorted(wanted):
            digest = known.get(name)
            if not digest:
                continue
            cur.execute(
                """
                INSERT INTO intranet.reporte_huella (
                    "id", "alerta_id", "id_campo", "contratista",
                    "fecha_inicio", "fecha_termino", "huella", "enviado_en"
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s,
                    %s AT TIME ZONE 'America/Santiago'
                )
                ON CONFLICT ON CONSTRAINT reporte_huella_semana_uk DO UPDATE
                SET "huella" = EXCLUDED."huella",
                    "enviado_en" = EXCLUDED."enviado_en"
                """,
                (
                    str(uuid.uuid4()),
                    ALERT_ID,
                    farm_id,
                    name,
                    start,
                    end,
                    digest,
                    sent_at,
                ),
            )


def already_sent(conn, farm_id: str, start: date, end: date) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM intranet.reporte_envio
                WHERE "alerta_id" = %s
                  AND "id_campo" = %s
                  AND "fecha_inicio" = %s
                  AND "fecha_termino" = %s
                  AND "motivo" = 'enviado'
                  AND "enviado"
            )
            """,
            (ALERT_ID, farm_id, start, end),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def lock_send(conn, farm_id: str, start: date, end: date) -> None:
    token = f"{ALERT_ID}:{farm_id}:{start.isoformat()}:{end.isoformat()}"
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (token,))


def insert_envio(
    conn,
    *,
    farm_id: str,
    start: date,
    end: date,
    sent: bool,
    reason: str,
    group_id: str | None,
    message: str | None,
    contractors: str | None,
    reviewed_at: datetime,
    sent_at: datetime | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO intranet.reporte_envio (
                "id", "alerta_id", "id_campo", "fecha_inicio", "fecha_termino",
                "enviado", "motivo", "id_grupo_whapi", "mensaje", "contratistas",
                "revisado_en", "enviado_en"
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s AT TIME ZONE 'America/Santiago',
                CASE
                    WHEN %s IS NULL THEN NULL
                    ELSE %s AT TIME ZONE 'America/Santiago'
                END
            )
            """,
            (
                str(uuid.uuid4()),
                ALERT_ID,
                farm_id,
                start,
                end,
                sent,
                reason,
                group_id,
                message,
                contractors,
                reviewed_at,
                sent_at,
                sent_at,
            ),
        )


def load_history(conn, limit: int = 20) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "id_campo", "fecha_inicio", "fecha_termino", "enviado",
                   "motivo", "mensaje", "revisado_en"
            FROM intranet.reporte_envio
            WHERE "alerta_id" = %s
            ORDER BY "revisado_en" DESC
            LIMIT %s
            """,
            (ALERT_ID, limit),
        )
        rows = cur.fetchall()
    history = []
    for row in rows:
        reviewed = row[6]
        history.append(
            {
                "farm_id": row[0],
                "start_date": row[1],
                "end_date": row[2],
                "sent": bool(row[3]),
                "reason": row[4],
                "message": (row[5] or "")[:300],
                "reviewed_at": reviewed,
            }
        )
    return history
