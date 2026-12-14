"""
controllers/alertas_controller.py
---------------------------------
Admin page for the tarjas registration alert.

Routes:
  GET   /utilidades/alertas                         → page
  GET   /api/utilidades/alertas                     → campos, weekdays, history
  PATCH /api/utilidades/alertas                     → turn the alert on or off
  PATCH /api/utilidades/alertas/campos/{id_campo}   → one farm row, not the others
  POST  /api/utilidades/alertas/trial               → one Whapi message to the trial group

The name comes from appsheet.tarjas_campo. intranet.campos stores the
weekday flags and the Whapi group. This is not Costo Empresa.
"""

import logging
import os
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from psycopg2 import errors
from pydantic import BaseModel

from auth import require_auth, require_utilidades
from db import get_connection

logger = logging.getLogger("controllers.alertas")

router = APIRouter(dependencies=[Depends(require_auth)])

_templates: Jinja2Templates = None

ALERTA_ID = "alerta-tarjas-registro"
SANTIAGO = ZoneInfo("America/Santiago")
WEEKDAYS = (
    "lunes",
    "martes",
    "miercoles",
    "jueves",
    "viernes",
    "sabado",
    "domingo",
)

# The trial button refuses these. The cron is the only path that messages them.
_FARM_GROUP_IDS = frozenset(
    {
        "120363191644275295@g.us",
        "120363211224471586@g.us",
        "120363215306582641@g.us",
        "120363319703806647@g.us",
    }
)
_TRIAL_GROUP_ID = "120363430827455202@g.us"
_DEFAULT_MESSAGE = (
    "Alerta tarjas registro. Ayer {fecha} no hay tarjas registradas en {campo}. "
    "Por favor registrar la tarja."
)

_ID_RE = re.compile(r"^[0-9]{1,12}$")
_GROUP_RE = re.compile(r"^[0-9]{6,30}@g\.us$")

_LIST_SQL = """
SELECT
  c."id_campo"::text AS id_campo,
  c."nombre",
  (cam."id_campo" IS NOT NULL) AS configurado,
  COALESCE(cam."activo", FALSE) AS activo,
  COALESCE(cam."lunes", FALSE) AS lunes,
  COALESCE(cam."martes", FALSE) AS martes,
  COALESCE(cam."miercoles", FALSE) AS miercoles,
  COALESCE(cam."jueves", FALSE) AS jueves,
  COALESCE(cam."viernes", FALSE) AS viernes,
  COALESCE(cam."sabado", FALSE) AS sabado,
  COALESCE(cam."domingo", FALSE) AS domingo,
  cam."id_grupo_whapi",
  cam."nombre_grupo"
FROM appsheet.tarjas_campo c
LEFT JOIN intranet.campos cam
  ON cam."id_campo" = c."id_campo"::text
 AND cam."alerta_id" = 'alerta-tarjas-registro'
ORDER BY c."id_campo"
"""

_ONE_SQL = _LIST_SQL.replace("ORDER BY c.\"id_campo\"", "") + " WHERE c.\"id_campo\"::text = %s"

_UPSERT_SQL = """
INSERT INTO intranet.campos (
    "alerta_id", "id_campo", "id_grupo_whapi", "nombre_grupo", "activo",
    "lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ("alerta_id", "id_campo") DO UPDATE SET
    "id_grupo_whapi" = EXCLUDED."id_grupo_whapi",
    "nombre_grupo" = EXCLUDED."nombre_grupo",
    "activo" = EXCLUDED."activo",
    "lunes" = EXCLUDED."lunes",
    "martes" = EXCLUDED."martes",
    "miercoles" = EXCLUDED."miercoles",
    "jueves" = EXCLUDED."jueves",
    "viernes" = EXCLUDED."viernes",
    "sabado" = EXCLUDED."sabado",
    "domingo" = EXCLUDED."domingo"
"""


def _schema_files() -> list[Path]:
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


def _ensure_schema() -> None:
    paths = _schema_files()
    if not paths:
        logger.warning("alerta tarjas SQL is not in this image")
        return
    try:
        conn = get_connection()
    except Exception as exc:
        logger.warning("alerta tarjas schema skipped: %s", exc.__class__.__name__)
        return
    try:
        with conn.cursor() as cur:
            for path in paths:
                cur.execute(path.read_text(encoding="utf-8"))
        conn.commit()
    except Exception as exc:
        logger.warning("alerta tarjas schema failed: %s", exc.__class__.__name__)
    finally:
        conn.close()


def init(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates
    _ensure_schema()


class AlertaIn(BaseModel):
    activo: bool
    mensaje: str | None = None


class CampoIn(BaseModel):
    activo: bool
    lunes: bool
    martes: bool
    miercoles: bool
    jueves: bool
    viernes: bool
    sabado: bool
    domingo: bool
    id_grupo_whapi: str | None = None
    nombre_grupo: str | None = None


def _now() -> datetime:
    return datetime.now(SANTIAGO)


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


def _fmt_date(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return (
            f"{_WEEKDAY_ES[value.weekday()]} {value.day} de "
            f"{_MONTH_ES[value.month - 1]} de {value.year}"
        )
    return str(value)


def _connect():
    try:
        return get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")


def _rows(cur) -> list[dict]:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, rec)) for rec in cur.fetchall()]


def _campo_out(row: dict) -> dict:
    out = {
        "id_campo": str(row["id_campo"]),
        "nombre": row.get("nombre") or "",
        "configurado": bool(row.get("configurado")),
        "activo": bool(row.get("activo")),
        "id_grupo_whapi": row.get("id_grupo_whapi") or "",
        "nombre_grupo": row.get("nombre_grupo") or "",
    }
    for day in WEEKDAYS:
        out[day] = bool(row.get(day))
    return out


def _run(fn):
    conn = _connect()
    try:
        result = fn(conn)
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    except errors.UndefinedTable:
        conn.rollback()
        raise HTTPException(
            status_code=503,
            detail="Falta aplicar sql/intranet/05_alerta_tarjas.sql",
        )
    except Exception:
        conn.rollback()
        logger.exception("alertas query failed")
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    finally:
        conn.close()


def _group_id(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _GROUP_RE.match(text):
        raise HTTPException(
            status_code=422,
            detail="El id de grupo tiene que ser el de WhatsApp, con @g.us",
        )
    return text


def _template_text(value: str | None) -> str:
    text = (value or "").replace("\r\n", "\n").strip()
    if not text:
        raise HTTPException(status_code=422, detail="El mensaje no puede quedar vacío")
    if len(text) > 500:
        raise HTTPException(status_code=422, detail="El mensaje supera 500 caracteres")
    if "{fecha}" not in text or "{campo}" not in text:
        raise HTTPException(
            status_code=422,
            detail="El mensaje tiene que incluir {fecha} y {campo}",
        )
    return text


def _group_name(value: str | None) -> str | None:
    text = (value or "").replace("\r", "").replace("\n", " ").strip()
    if not text:
        return None
    if len(text) > 120:
        raise HTTPException(status_code=422, detail="El nombre del grupo supera 120 caracteres")
    return text


def _require_token() -> tuple[str, str]:
    url = (os.environ.get("WHAPI_URL") or "").strip().rstrip("/")
    token = (os.environ.get("WHAPI_TOKEN") or "").strip()
    if not url or not token:
        raise HTTPException(
            status_code=503,
            detail="Falta WHAPI_TOKEN o WHAPI_URL. No se llamó a Whapi.",
        )
    return url, token


def _trial_destination(group_id: str | None, blocked: set[str]) -> str:
    target = (group_id or "").strip()
    banned = set(_FARM_GROUP_IDS) | {item.strip() for item in blocked if item and item.strip()}
    if not target or target in banned:
        raise HTTPException(
            status_code=409,
            detail="La prueba solo puede ir al grupo de prueba, no al de un campo.",
        )
    return target


def _render(template: str | None, farm_name: str, day, contractors: str = "") -> str:
    text = (template or "").strip() or _DEFAULT_MESSAGE
    return (
        text.replace("{fecha}", _fmt_date(day))
        .replace("{campo}", farm_name)
        .replace(_CONTRACTOR_TAG, contractors)
    )


# {contratista} (issue #206). Same rule as automations/alerta_tarjas
# contractor_list(): had tarjas in the 3 days before and none that day.
# A contractor counts by company, a tractorista by person. Any estado.
_CONTRACTOR_TAG = "{contratista}"
_LOOKBACK_DAYS = 3
_WHOLE_FARM = "• Todo el campo"
_NOBODY_MISSING = "• (nadie falta ese día: al grupo no se le envía)"


def _fold(value) -> str:
    import unicodedata

    text = unicodedata.normalize("NFD", (value or "").strip())
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn").upper()


def _contractor_lines(day_rows, recent_rows) -> str:
    """Rows are (contratista, tipo_pago, trabajador)."""
    def key(row):
        contractor, payment_type, worker = row
        if _fold(payment_type) == "TRACTORISTA":
            return (worker or contractor or "").strip(), True
        return (contractor or "").strip(), False

    present = {_fold(key(row)[0]) for row in day_rows}
    contractors: dict[str, str] = {}
    tractors: dict[str, str] = {}
    for row in recent_rows:
        name, tractor = key(row)
        folded = _fold(name)
        if not folded or folded in present:
            continue
        (tractors if tractor else contractors).setdefault(folded, name)
    lines = [f"• {name}" for name in sorted(contractors.values(), key=_fold)]
    lines.extend(f"• {name} (tractorista)" for name in sorted(tractors.values(), key=_fold))
    return "\n".join(lines)


def _contractor_text(cur, farm_names, day) -> dict:
    """{contratista} for each farm on that day, as the group would get it.

    A farm with tarjas and nobody missing gets the trial note, since the
    group would get nothing.
    """
    cur.execute(
        """
        SELECT DISTINCT upper(btrim(unaccent(coalesce("nombre_campo", '')))),
               "fecha"::date,
               coalesce("contratista", ''),
               coalesce("tipo_pago", ''),
               coalesce("trabajador", '')
        FROM appsheet.tarjas_pagos
        WHERE "fecha"::date BETWEEN %s AND %s
        """,
        (day - timedelta(days=_LOOKBACK_DAYS), day),
    )
    rows: dict = {}
    for farm, fecha, *rest in cur.fetchall():
        rows.setdefault((farm, fecha), []).append(tuple(rest))
    out = {}
    for name in farm_names:
        folded = _fold(name)
        today_rows = rows.get((folded, day), [])
        recent = []
        for back in range(1, _LOOKBACK_DAYS + 1):
            recent.extend(rows.get((folded, day - timedelta(days=back)), []))
        listed = _contractor_lines(today_rows, recent)
        if not listed:
            listed = _NOBODY_MISSING if today_rows else _WHOLE_FARM
        out[name] = listed
    return out


def _redact(text: str, token: str) -> str:
    cleaned = text or ""
    if token:
        cleaned = cleaned.replace(token, "[redacted]")
    phone = (os.environ.get("WHAPI_PHONE") or "").strip()
    if phone:
        cleaned = cleaned.replace(phone, "[redacted]")
    return cleaned


def _insert_envio(cur, *, farm_id, reviewed_on, sent, reason, group_id, message, now):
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
            str(uuid.uuid4()),
            ALERTA_ID,
            farm_id,
            reviewed_on,
            sent,
            reason,
            group_id,
            message,
            now,
            now if sent else None,
            now if sent else None,
        ),
    )


@router.get("/utilidades/alertas", response_class=HTMLResponse)
async def alertas_page(request: Request, _admin=Depends(require_utilidades)):
    return _templates.TemplateResponse(request, "alertas.html")


def _load(conn) -> dict:
    now = _now()
    with conn.cursor() as cur:
        cur.execute(_LIST_SQL)
        campos = [_campo_out(row) for row in _rows(cur)]
        cur.execute(
            """
            SELECT "id", "nombre", "activo", to_char("hora", 'HH24:MI') AS hora,
                   "grupo_prueba_nombre", "mensaje"
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (ALERTA_ID,),
        )
        alerta_rows = _rows(cur)
        cur.execute(
            """
            SELECT e."id_campo",
                   COALESCE(c."nombre", e."id_campo") AS campo,
                   to_char(e."fecha_revisada", 'DD/MM/YYYY') AS fecha,
                   e."enviado",
                   e."motivo",
                   to_char(e."revisado_en", 'DD/MM/YYYY HH24:MI') AS revisado_en,
                   e."mensaje"
            FROM intranet.alerta_envio e
            LEFT JOIN appsheet.tarjas_campo c
              ON c."id_campo"::text = e."id_campo"
            WHERE e."alerta_id" = %s
            ORDER BY e."revisado_en" DESC
            LIMIT 20
            """,
            (ALERTA_ID,),
        )
        envios = []
        for row in _rows(cur):
            envios.append(
                {
                    "id_campo": row["id_campo"],
                    "campo": row.get("campo") or row["id_campo"],
                    "fecha": row["fecha"] or "",
                    "enviado": bool(row["enviado"]),
                    "motivo": row["motivo"],
                    "revisado_en": row["revisado_en"] or "",
                    "mensaje": (row["mensaje"] or "")[:300],
                }
            )
    alerta = None
    if alerta_rows:
        row = alerta_rows[0]
        alerta = {
            "id": row["id"],
            "nombre": row["nombre"],
            "activo": bool(row["activo"]),
            "hora": row["hora"] or "08:00",
            "grupo_prueba_nombre": row["grupo_prueba_nombre"] or "",
            "mensaje": (row.get("mensaje") or "").strip() or _DEFAULT_MESSAGE,
        }
    contratistas = {}
    if alerta and _CONTRACTOR_TAG in alerta["mensaje"]:
        names = [farm["nombre"] for farm in campos if farm["nombre"]]
        with conn.cursor() as cur:
            contratistas = _contractor_text(cur, names, now.date() - timedelta(days=1))
    return {
        "hoy": _fmt_date(now.date()),
        "ayer": _fmt_date(now.date() - timedelta(days=1)),
        "contratistas_ayer": contratistas,
        "alerta": alerta,
        "campos": campos,
        "envios": envios,
    }


@router.get("/api/utilidades/alertas")
async def list_alertas(_admin=Depends(require_utilidades)):
    return _run(_load)


@router.patch("/api/utilidades/alertas")
async def update_alerta(body: AlertaIn, _admin=Depends(require_utilidades)):
    message = _template_text(body.mensaje) if body.mensaje is not None else None

    def write(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE intranet.alerta
                SET "activo" = %s,
                    "mensaje" = COALESCE(%s, "mensaje")
                WHERE "id" = %s
                """,
                (body.activo, message, ALERTA_ID),
            )
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="La alerta no está creada")
        return _load(conn)["alerta"]

    return _run(write)


@router.patch("/api/utilidades/alertas/campos/{id_campo}")
async def update_campo(id_campo: str, body: CampoIn, _admin=Depends(require_utilidades)):
    if not _ID_RE.match(id_campo):
        raise HTTPException(status_code=422, detail="El campo no existe")
    group = _group_id(body.id_grupo_whapi)
    nombre_grupo = _group_name(body.nombre_grupo)

    def write(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1
                FROM appsheet.tarjas_campo
                WHERE "id_campo"::text = %s
                """,
                (id_campo,),
            )
            if cur.fetchone() is None:
                raise HTTPException(status_code=404, detail="El campo no existe")
            # One id only. The other campos stay as they are.
            cur.execute(
                _UPSERT_SQL,
                (
                    ALERTA_ID,
                    id_campo,
                    group,
                    nombre_grupo,
                    body.activo,
                    body.lunes,
                    body.martes,
                    body.miercoles,
                    body.jueves,
                    body.viernes,
                    body.sabado,
                    body.domingo,
                ),
            )
            cur.execute(_ONE_SQL, (id_campo,))
            rows = _rows(cur)
        if not rows:
            raise HTTPException(status_code=404, detail="El campo no existe")
        return _campo_out(rows[0])

    return _run(write)


def _send_trial(conn) -> dict:
    url, token = _require_token()
    now = _now()
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "grupo_prueba_id", "mensaje"
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (ALERTA_ID,),
        )
        row = cur.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="La alerta no está creada")
        cur.execute(
            """
            SELECT "id_grupo_whapi"
            FROM intranet.campos
            WHERE btrim(coalesce("id_grupo_whapi", '')) <> ''
            """
        )
        blocked = {item[0].strip() for item in cur.fetchall() if item[0] and item[0].strip()}
        cur.execute(
            """
            SELECT c."nombre"
            FROM intranet.campos cam
            JOIN appsheet.tarjas_campo c ON c."id_campo"::text = cam."id_campo"
            WHERE cam."activo"
              AND cam."alerta_id" = %s
            ORDER BY cam."id_campo"
            LIMIT 1
            """,
            (ALERTA_ID,),
        )
        named = cur.fetchone()
        target = _trial_destination(row[0], blocked)
        farm_name = (named[0] if named else "") or "el campo"
        yesterday = now.date() - timedelta(days=1)
        listed = ""
        if _CONTRACTOR_TAG in (row[1] or ""):
            listed = _contractor_text(cur, [farm_name], yesterday)[farm_name]
        body = _render(row[1], farm_name, yesterday, listed)
        try:
            response = httpx.post(
                f"{url}/messages/text",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={"to": target, "body": body},
                timeout=30,
            )
        except httpx.HTTPError:
            logger.error("whapi trial request failed")
            _insert_envio(
                cur,
                farm_id="prueba",
                reviewed_on=now.date(),
                sent=False,
                reason="error",
                group_id=target,
                message=body,
                now=now,
            )
            return {
                "ok": False,
                "detail": "Whapi no respondió. No se marcó como enviado.",
            }
        status = response.status_code
        logger.info("whapi trial status=%s", status)
        if status < 200 or status >= 300:
            _insert_envio(
                cur,
                farm_id="prueba",
                reviewed_on=now.date(),
                sent=False,
                reason="error",
                group_id=target,
                message=body,
                now=now,
            )
            return {
                "ok": False,
                "detail": f"Whapi respondió {status}. No se marcó como enviado.",
            }
        _insert_envio(
            cur,
            farm_id="prueba",
            reviewed_on=now.date(),
            sent=True,
            reason="prueba",
            group_id=target,
            message=body,
            now=now,
        )
    redacted = _redact(response.text, token)
    return {
        "ok": True,
        "status": status,
        "mensaje": body,
        "whapi": redacted[:500],
    }


@router.post("/api/utilidades/alertas/trial")
async def send_trial(_admin=Depends(require_utilidades)):
    _require_token()
    outcome = _run(_send_trial)
    if not outcome["ok"]:
        raise HTTPException(status_code=502, detail=outcome["detail"])
    return outcome
