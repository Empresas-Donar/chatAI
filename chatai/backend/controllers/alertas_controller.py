"""
controllers/alertas_controller.py
---------------------------------
Admin page for the tarjas registration alert.

Routes:
  GET   /utilidades/alertas                         → page
  GET   /api/utilidades/alertas                     → campos, weekdays, history
  PATCH /api/utilidades/alertas                     → turn the alert on or off
  PATCH /api/utilidades/alertas/campos/{id_campo}   → one campo, not the others
  POST  /api/utilidades/alertas/prueba              → one Whapi message to the test group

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

from auth import require_admin, require_auth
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

# The prueba button refuses these. The cron is the only path that messages them.
_FARM_GROUP_IDS = frozenset(
    {
        "120363191644275295@g.us",
        "120363211224471586@g.us",
        "120363215306582641@g.us",
        "120363319703806647@g.us",
    }
)
_PRUEBA_GROUP_ID = "120363430827455202@g.us"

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
LEFT JOIN intranet.campos cam ON cam."id_campo" = c."id_campo"::text
ORDER BY c."id_campo"
"""

_ONE_SQL = _LIST_SQL.replace("ORDER BY c.\"id_campo\"", "") + " WHERE c.\"id_campo\"::text = %s"

_UPSERT_SQL = """
INSERT INTO intranet.campos (
    "id_campo", "id_grupo_whapi", "nombre_grupo", "activo",
    "lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ("id_campo") DO UPDATE SET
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


def _schema_file() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "sql" / "intranet" / "05_alerta_tarjas.sql"
        if candidate.is_file():
            return candidate
    return None


def _ensure_schema() -> None:
    path = _schema_file()
    if path is None:
        logger.warning("alerta tarjas SQL is not in this image")
        return
    try:
        conn = get_connection()
    except Exception as exc:
        logger.warning("alerta tarjas schema skipped: %s", exc.__class__.__name__)
        return
    try:
        with conn.cursor() as cur:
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


def _fmt_date(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%d/%m/%Y")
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


def _prueba_destination(group_id: str | None) -> str:
    target = (group_id or "").strip()
    if target in _FARM_GROUP_IDS or target != _PRUEBA_GROUP_ID:
        raise HTTPException(
            status_code=409,
            detail="La prueba solo puede ir al grupo Alerta Fallos Automatizacion.",
        )
    return target


def _prueba_message(hoy) -> str:
    return (
        "Prueba de Alerta tarjas registro. Fecha Chile "
        f"{hoy.strftime('%d/%m/%Y')}. "
        "Este mensaje no va a los grupos de los campos."
    )


def _redact(text: str, token: str) -> str:
    cleaned = text or ""
    if token:
        cleaned = cleaned.replace(token, "[redacted]")
    phone = (os.environ.get("WHAPI_PHONE") or "").strip()
    if phone:
        cleaned = cleaned.replace(phone, "[redacted]")
    return cleaned


def _insert_envio(cur, *, id_campo, fecha, enviado, motivo, grupo, mensaje, now):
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
            id_campo,
            fecha,
            enviado,
            motivo,
            grupo,
            mensaje,
            now,
            now if enviado else None,
            now if enviado else None,
        ),
    )


@router.get("/utilidades/alertas", response_class=HTMLResponse)
async def alertas_page(request: Request, _admin=Depends(require_admin)):
    return _templates.TemplateResponse(request, "alertas.html")


def _load(conn) -> dict:
    now = _now()
    with conn.cursor() as cur:
        cur.execute(_LIST_SQL)
        campos = [_campo_out(row) for row in _rows(cur)]
        cur.execute(
            """
            SELECT "id", "nombre", "activo", to_char("hora", 'HH24:MI') AS hora,
                   "grupo_prueba_nombre"
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (ALERTA_ID,),
        )
        alerta_rows = _rows(cur)
        cur.execute(
            """
            SELECT "id_campo",
                   to_char("fecha_revisada", 'DD/MM/YYYY') AS fecha,
                   "enviado",
                   "motivo",
                   to_char("revisado_en", 'DD/MM/YYYY HH24:MI') AS revisado_en,
                   "mensaje"
            FROM intranet.alerta_envio
            WHERE "alerta_id" = %s
            ORDER BY "revisado_en" DESC
            LIMIT 20
            """,
            (ALERTA_ID,),
        )
        envios = []
        for row in _rows(cur):
            envios.append(
                {
                    "id_campo": row["id_campo"],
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
        }
    return {
        "hoy": _fmt_date(now.date()),
        "ayer": _fmt_date(now.date() - timedelta(days=1)),
        "alerta": alerta,
        "campos": campos,
        "envios": envios,
    }


@router.get("/api/utilidades/alertas")
async def list_alertas(_admin=Depends(require_admin)):
    return _run(_load)


@router.patch("/api/utilidades/alertas")
async def update_alerta(body: AlertaIn, _admin=Depends(require_admin)):
    def write(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE intranet.alerta
                SET "activo" = %s
                WHERE "id" = %s
                """,
                (body.activo, ALERTA_ID),
            )
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="La alerta no está creada")
        return _load(conn)["alerta"]

    return _run(write)


@router.patch("/api/utilidades/alertas/campos/{id_campo}")
async def update_campo(id_campo: str, body: CampoIn, _admin=Depends(require_admin)):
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


def _send_prueba(conn) -> dict:
    url, token = _require_token()
    now = _now()
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT "grupo_prueba_id"
            FROM intranet.alerta
            WHERE "id" = %s
            """,
            (ALERTA_ID,),
        )
        row = cur.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="La alerta no está creada")
        target = _prueba_destination(row[0])
        body = _prueba_message(now.date())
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
            logger.error("whapi prueba request failed")
            _insert_envio(
                cur,
                id_campo="prueba",
                fecha=now.date(),
                enviado=False,
                motivo="error",
                grupo=target,
                mensaje=body,
                now=now,
            )
            return {
                "ok": False,
                "detail": "Whapi no respondió. No se marcó como enviado.",
            }
        status = response.status_code
        logger.info("whapi prueba status=%s", status)
        if status < 200 or status >= 300:
            _insert_envio(
                cur,
                id_campo="prueba",
                fecha=now.date(),
                enviado=False,
                motivo="error",
                grupo=target,
                mensaje=body,
                now=now,
            )
            return {
                "ok": False,
                "detail": f"Whapi respondió {status}. No se marcó como enviado.",
            }
        _insert_envio(
            cur,
            id_campo="prueba",
            fecha=now.date(),
            enviado=True,
            motivo="prueba",
            grupo=target,
            mensaje=body,
            now=now,
        )
    redacted = _redact(response.text, token)
    return {
        "ok": True,
        "status": status,
        "mensaje": body,
        "whapi": redacted[:500],
    }


@router.post("/api/utilidades/alertas/prueba")
async def enviar_prueba(_admin=Depends(require_admin)):
    _require_token()
    outcome = _run(_send_prueba)
    if not outcome["ok"]:
        raise HTTPException(status_code=502, detail=outcome["detail"])
    return outcome
