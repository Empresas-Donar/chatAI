"""
controllers/config/labores_diario_controller.py
-----------------------------------------------
Daily labor report per contractor, shown inside Alertas tarjas.

Routes:
  GET  /api/utilidades/labores-diario         → settings, plan for the day, history
  POST /api/utilidades/labores-diario         → active, time and message
  GET  /api/utilidades/labores-diario/pdf     → one contractor's PDF, inline
  POST /api/utilidades/labores-diario/trial   → to one Chilean mobile or the test group
  POST /api/utilidades/labores-diario/send    → to the farm groups (skips what was sent)

The day defaults to yesterday in America/Santiago.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from psycopg2 import errors
from pydantic import BaseModel

from auth import require_auth, require_utilidades
from db import get_connection
from services.contractor_report_alert import DateInputError
from services.contractor_report_alert import TrialPhoneError
from services.contractor_report_alert import format_hhmm
from services.contractor_report_alert import parse_hhmm
from services.contractor_report_alert import parse_user_date
from services.contractor_report_whapi import WhapiConfigError
from services.labor_daily_delivery import build_plans
from services.labor_daily_delivery import render_item
from services.labor_daily_delivery import send_day
from services.labor_daily_delivery import send_trial
from services.labor_daily_report import ALERT_ID
from services.labor_daily_report import DEFAULT_MESSAGE
from services.labor_daily_report import DEFAULT_SEND_TIME
from services.labor_daily_report import KIND_PDF
from services.labor_daily_report import format_ui_date
from services.labor_daily_report import compose_messages
from services.labor_daily_report import notice_text
from services.labor_daily_report import sends_on
from services.labor_daily_report import spoken_date
from services.labor_daily_pdf import pdf_filename
from services.labor_daily_report import report_day
from services.labor_daily_store import ensure_schema
from services.labor_daily_store import load_history
from services.labor_daily_store import load_settings
from services.labor_daily_store import save_settings
from services.labor_daily_store import sent_state

logger = logging.getLogger("controllers.labores_diario")

router = APIRouter(dependencies=[Depends(require_auth)])
SANTIAGO = ZoneInfo("America/Santiago")

_REASON_LABELS = {
    "encabezado": "Mensaje del grupo",
    "pdf": "PDF enviado",
    "aviso": "Aviso sin aprobación",
    "prueba": "Prueba",
    "sin_grupo": "Campo sin grupo",
    "dia_apagado": "Día no laboral",
    "error": "Error de Whapi",
}


def init() -> None:
    try:
        conn = get_connection()
    except Exception as exc:
        logger.warning("labor daily schema skipped: %s", exc.__class__.__name__)
        return
    try:
        ensure_schema(conn)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        logger.warning("labor daily schema failed: %s", exc.__class__.__name__)
    finally:
        conn.close()


class SettingsIn(BaseModel):
    active: bool
    send_time: str
    message: str


class SendIn(BaseModel):
    fecha: str | None = None
    farm_ids: list[str] | None = None
    phone: str | None = None


def _now() -> datetime:
    return datetime.now(SANTIAGO)


def _day(value: str | None) -> date:
    yesterday = report_day(_now().date())
    if not (value or "").strip():
        return yesterday
    try:
        day = parse_user_date(value)
    except DateInputError:
        raise HTTPException(status_code=422, detail="La fecha tiene que ser DD/MM/YYYY")
    if day > yesterday:
        raise HTTPException(status_code=422, detail="La fecha no puede ser hoy ni posterior")
    return day


def _run(fn):
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    try:
        result = fn(conn)
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    except WhapiConfigError:
        conn.rollback()
        raise HTTPException(status_code=503, detail="Falta WHAPI_TOKEN o WHAPI_URL. No se llamó a Whapi.")
    except (errors.UndefinedTable, errors.UndefinedColumn):
        conn.rollback()
        raise HTTPException(
            status_code=503, detail="Falta aplicar sql/intranet/12_alerta_labores_diario.sql"
        )
    except LookupError:
        conn.rollback()
        raise HTTPException(status_code=404, detail="La alerta no está creada")
    except TrialPhoneError:
        conn.rollback()
        raise HTTPException(
            status_code=422,
            detail="Escribe un celular chileno, por ejemplo 56912345678. La prueba no va a un grupo.",
        )
    except ValueError:
        conn.rollback()
        raise HTTPException(
            status_code=409,
            detail="La prueba solo puede ir a un celular o al grupo Alerta Fallos Automatizacion.",
        )
    except Exception:
        conn.rollback()
        logger.exception("labor daily report failed")
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    finally:
        conn.close()


def _settings(conn) -> dict:
    settings = load_settings(conn)
    if settings is None:
        raise HTTPException(status_code=404, detail="La alerta no está creada")
    return settings


def _farm_state(plan) -> str:
    if not plan.active:
        return "Campo apagado en la tabla Campos: no se envía"
    if not plan.worked:
        return "Día no laboral: no se envía"
    if not plan.group_id:
        return "Campo sin grupo"
    return ""


def _preview(plan, message_template: str, day: date, done: set[str], header_sent: bool) -> list[dict]:
    """What the group receives for the day, message by message."""
    if not sends_on(plan) or not plan.group_id:
        return []
    preview = []
    for message in compose_messages(plan, message_template, day):
        carried = [message.item.contractor] if message.item else []
        carried += [item.contractor for item in message.notices]
        filename = None
        if message.item:
            filename = pdf_filename(message.item.contractor, message.item.empresa or plan.farm_name, day)
        preview.append(
            {
                "kind": message.kind,
                "filename": filename,
                "text": message.text or "",
                "header": message.header,
                "notices": [notice_text(item.contractor) for item in message.notices],
                "sent": all(name in done for name in carried) and (header_sent or not message.header),
            }
        )
    return preview


def _view(conn, day: date) -> dict:
    settings = _settings(conn)
    farms = []
    for plan in build_plans(conn, day):
        header_sent, done = sent_state(conn, plan.farm_id, day)
        farms.append(
            {
                "farm_id": plan.farm_id,
                "farm_name": plan.farm_name,
                "has_group": bool(plan.group_id),
                "active": plan.active,
                "worked": plan.worked,
                "state": _farm_state(plan),
                "messages": _preview(plan, settings["message"], day, done, header_sent),
                "contractors": [
                    {
                        "contractor": item.contractor,
                        "kind": item.kind,
                        "sent": item.contractor in done,
                    }
                    for item in plan.items
                ],
            }
        )
    history = [
        {
            "farm_id": row["farm_id"],
            "day_ui": format_ui_date(row["day"]),
            "contractor": row["contractor"] or "",
            "reason": _REASON_LABELS.get(row["reason"], row["reason"]),
            "message": row["message"],
            "reviewed_ui": row["reviewed_at"].strftime("%d/%m/%Y %H:%M") if row["reviewed_at"] else "",
        }
        for row in load_history(conn)
    ]
    today = _now().date()
    return {
        "id": ALERT_ID,
        "active": settings["active"],
        "send_time": settings["send_time"] or DEFAULT_SEND_TIME,
        "message": settings["message"] or DEFAULT_MESSAGE,
        "today_spoken": spoken_date(today),
        "yesterday_spoken": spoken_date(report_day(today)),
        "day": day.isoformat(),
        "day_ui": format_ui_date(day),
        "day_spoken": spoken_date(day),
        "trial_group_name": settings["trial_group_name"] or "Alerta Fallos Automatizacion",
        "farms": farms,
        "history": history,
    }


@router.get("/api/utilidades/labores-diario")
async def get_labores_diario(fecha: str | None = Query(None), _user=Depends(require_utilidades)):
    day = _day(fecha)
    return _run(lambda conn: _view(conn, day))


@router.post("/api/utilidades/labores-diario")
async def save_labores_diario(body: SettingsIn, _user=Depends(require_utilidades)):
    try:
        send_time = format_hhmm(parse_hhmm(body.send_time))
    except ValueError:
        raise HTTPException(status_code=422, detail="La hora tiene que ser HH:MM")
    message = (body.message or "").replace("\r\n", "\n").strip()
    if not message:
        raise HTTPException(status_code=422, detail="El mensaje no puede quedar vacío")
    if len(message) > 500:
        raise HTTPException(status_code=422, detail="El mensaje supera 500 caracteres")
    day = report_day(_now().date())

    def write(conn):
        save_settings(conn, active=body.active, send_time=send_time, message=message)
        return _view(conn, day)

    return _run(write)


@router.get("/api/utilidades/labores-diario/pdf")
async def pdf_labores_diario(
    farm_id: str = Query(...),
    contractor: str = Query(...),
    fecha: str | None = Query(None),
    _user=Depends(require_utilidades),
):
    day = _day(fecha)

    def read(conn):
        for plan in build_plans(conn, day):
            if plan.farm_id != farm_id:
                continue
            for item in plan.items:
                if item.contractor == contractor and item.kind == KIND_PDF:
                    return render_item(conn, plan, item, day)
        raise HTTPException(status_code=404, detail="Ese contratista no tiene tarjas aprobadas ese día")

    filename, content = _run(read)
    safe = filename.encode("ascii", "replace").decode("ascii").replace('"', "")
    return Response(
        content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe}"'},
    )


@router.post("/api/utilidades/labores-diario/trial")
async def trial_labores_diario(body: SendIn, _user=Depends(require_utilidades)):
    """The day's package to the typed phone, or to the test group. Never a farm group."""
    day = _day(body.fecha)

    def write(conn):
        settings = _settings(conn)
        plans = build_plans(conn, day)
        if body.farm_ids:
            plans = [plan for plan in plans if plan.farm_id in set(body.farm_ids)]
        if not any(plan.items for plan in plans):
            raise HTTPException(status_code=422, detail="No hay tarjas de ese día para enviar")
        results = send_trial(conn, plans, day, settings["message"], _now(), phone=body.phone)
        return {"ok": all(item["status"] == "ok" for item in results), "farms": results}

    return _run(write)


@router.post("/api/utilidades/labores-diario/send")
async def send_labores_diario(body: SendIn, _user=Depends(require_utilidades)):
    """Real send to the farm groups. What the history already holds is not repeated."""
    day = _day(body.fecha)

    def write(conn):
        settings = _settings(conn)
        results = send_day(conn, day, settings["message"], _now(), farm_ids=body.farm_ids)
        return {"ok": all(item["status"] != "error" for item in results), "farms": results}

    return _run(write)
