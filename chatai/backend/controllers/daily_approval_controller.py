"""
controllers/daily_approval_controller.py
----------------------------------------
Daily tarjas approval over WhatsApp (issue #206).

Routes:
  POST /api/whapi/webhook/{secret}      → Whapi calls it for each message (no login)
  GET  /api/tarjas/aprobacion-diaria    → status per farm and day, for the week view

The webhook only answers a group of intranet.campos whose alert has
aprobacion_diaria on. It does not store the text of any other message.
"""

import hmac
import logging
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from auth import require_auth
from db import get_connection
from services import daily_approval
from services.contractor_report_whapi import WhapiConfigError
from services.contractor_report_whapi import post_text

logger = logging.getLogger("controllers.daily_approval")

SANTIAGO = ZoneInfo("America/Santiago")

# No login: Whapi cannot sign in. The secret in the path is the only gate.
webhook_router = APIRouter()
router = APIRouter(dependencies=[Depends(require_auth)])


def _now() -> datetime:
    return datetime.now(SANTIAGO)


def _check_secret(secret: str) -> None:
    expected = (os.environ.get("WHAPI_WEBHOOK_SECRET") or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Falta WHAPI_WEBHOOK_SECRET")
    if len(expected) < 24 or not hmac.compare_digest(secret.encode(), expected.encode()):
        raise HTTPException(status_code=404, detail="Not Found")


@webhook_router.post("/api/whapi/webhook/{secret}")
async def whapi_webhook(secret: str, request: Request):
    _check_secret(secret)
    try:
        payload = await request.json()
    except Exception:
        return {"ok": True, "aprobados": 0}
    messages = daily_approval.approval_messages(payload)
    if not messages:
        return {"ok": True, "aprobados": 0}
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    replies = []
    try:
        for message in messages:
            result = daily_approval.approve(conn, message, _now())
            conn.commit()
            if result is None:
                continue
            logger.info(
                "daily approval farm=%s days=%s",
                result["id_campo"],
                [day.isoformat() for day in result["fechas"]],
            )
            replies.append((message["chat_id"], result["respuesta"]))
    except Exception:
        conn.rollback()
        logger.exception("daily approval failed")
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    finally:
        conn.close()
    for chat_id, text in replies:
        try:
            status, _body = post_text(chat_id, text, allow_farms=True)
            if not 200 <= status < 300:
                logger.error("whapi reply status %s", status)
        except WhapiConfigError as exc:
            logger.error("%s", exc)
        except Exception:
            logger.exception("whapi reply failed")
    return {"ok": True, "aprobados": len(replies)}


def _parse_day(value: str | None, field: str) -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{field} tiene que ser YYYY-MM-DD")


@router.get("/api/tarjas/aprobacion-diaria")
async def approval_status(desde: str = Query(...), hasta: str = Query(...)):
    start = _parse_day(desde, "desde")
    end = _parse_day(hasta, "hasta")
    if end < start:
        raise HTTPException(status_code=422, detail="hasta no puede ser antes de desde")
    if (end - start).days >= daily_approval.MAX_RANGE_DAYS:
        raise HTTPException(status_code=422, detail="El rango no puede superar 31 días")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    try:
        return {"dias": daily_approval.week_status(conn, start, end)}
    except Exception:
        conn.rollback()
        logger.exception("daily approval status failed")
        raise HTTPException(
            status_code=503,
            detail="Falta aplicar sql/intranet/10_tarjas_aprobacion_diaria.sql o falló la base",
        )
    finally:
        conn.close()
