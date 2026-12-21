"""
controllers/config/reporte_contratistas_controller.py
----------------------------------------------
Weekly contractor detalle WhatsApp report, shown inside Alertas tarjas.

Routes:
  GET  /utilidades/reporte-contratistas   → /utilidades/alertas
  GET  /api/utilidades/reporte-contratistas
  POST /api/utilidades/reporte-contratistas
  POST /api/utilidades/reporte-contratistas/send
  POST /api/utilidades/reporte-contratistas/trial

The trial route posts to one Chilean mobile, or to the failure group when
no phone is sent. The send route posts to farm groups and ignores any phone.
"""

from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from psycopg2 import errors
from pydantic import BaseModel

from auth import require_auth, require_utilidades
from db import get_connection
from services.contractor_report_alert import ALERT_ID
from services.contractor_report_alert import DEFAULT_MESSAGE
from services.contractor_report_alert import FARM_GROUP_IDS
from services.contractor_report_alert import REASON_NO_GROUP
from services.contractor_report_alert import TRIAL_GROUP_ID
from services.contractor_report_alert import TrialPhoneError
from services.contractor_report_alert import apply_cosecha
from services.contractor_report_alert import roster_files
from services.contractor_report_alert import format_hhmm
from services.contractor_report_alert import format_ui_date
from services.contractor_report_alert import preview_window
from services.contractor_report_alert import send_sentence
from services.contractor_report_alert import parse_hhmm
from services.contractor_report_alert import plan_batches
from services.contractor_report_alert import display_message
from services.contractor_report_delivery import deliver_batch
from services.contractor_report_delivery import guard_before_send
from services.contractor_report_store import already_sent
from services.contractor_report_store import cosecha_contractors
from services.contractor_report_store import contractor_counts
from services.contractor_report_store import ensure_schema
from services.contractor_report_store import insert_envio
from services.contractor_report_store import load_blocked_groups
from services.contractor_report_store import load_catalog
from services.contractor_report_store import load_farms
from services.contractor_report_store import load_history
from services.contractor_report_store import document_statuses
from services.contractor_report_store import load_settings
from services.contractor_report_store import remember_documents
from services.contractor_report_store import lock_send
from services.contractor_report_store import save_settings
from services.contractor_report_whapi import WhapiConfigError

logger = logging.getLogger("controllers.reporte_contratistas")

router = APIRouter(dependencies=[Depends(require_auth)])

_templates: Jinja2Templates = None
SANTIAGO = ZoneInfo("America/Santiago")


def init(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates
    _ensure_schema()


def _ensure_schema() -> None:
    try:
        conn = get_connection()
    except Exception as exc:
        logger.warning("contractor report schema skipped: %s", exc.__class__.__name__)
        return
    try:
        ensure_schema(conn)
        conn.commit()
    except Exception as exc:
        logger.warning("contractor report schema failed: %s", exc.__class__.__name__)
    finally:
        conn.close()


class SettingsIn(BaseModel):
    active: bool
    send_time: str
    message: str
    send_weekday: int = 2
    days_before: int = 7


class ContractorPick(BaseModel):
    farm_id: str
    contractor: str


class SendIn(BaseModel):
    contractors: list[ContractorPick] | None = None
    send_weekday: int | None = None
    days_before: int | None = None
    phone: str | None = None


def _now() -> datetime:
    return datetime.now(SANTIAGO)


def _connect():
    try:
        return get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")


def _run(fn):
    conn = _connect()
    try:
        result = fn(conn)
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    except WhapiConfigError:
        conn.rollback()
        raise HTTPException(
            status_code=503,
            detail="Falta WHAPI_TOKEN o WHAPI_URL. No se llamó a Whapi.",
        )
    except errors.UndefinedTable:
        conn.rollback()
        raise HTTPException(
            status_code=503,
            detail="Falta aplicar sql/intranet/09_alerta_reporte_contratistas.sql",
        )
    except errors.UndefinedColumn:
        conn.rollback()
        raise HTTPException(
            status_code=503,
            detail="Falta aplicar sql/intranet/09_alerta_reporte_contratistas.sql",
        )
    except LookupError:
        conn.rollback()
        raise HTTPException(status_code=404, detail="La alerta no está creada")
    except TrialPhoneError:
        conn.rollback()
        raise HTTPException(
            status_code=422,
            detail=(
                "Escribe un celular chileno, por ejemplo 56912345678. "
                "La prueba no va a un grupo."
            ),
        )
    except ValueError:
        conn.rollback()
        raise HTTPException(
            status_code=409,
            detail="La prueba solo puede ir al grupo Alerta Fallos Automatizacion, no a un grupo de campo.",
        )
    except Exception:
        conn.rollback()
        logger.exception("contractor report query failed")
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    finally:
        conn.close()


def _send_time(value: str) -> str:
    try:
        parsed = parse_hhmm(value)
    except ValueError:
        raise HTTPException(status_code=422, detail="La hora tiene que ser HH:MM")
    return format_hhmm(parsed)


def _message(value: str) -> str:
    text = (value or "").replace("\r\n", "\n").strip()
    if not text:
        raise HTTPException(status_code=422, detail="El mensaje no puede quedar vacío")
    if len(text) > 500:
        raise HTTPException(status_code=422, detail="El mensaje supera 500 caracteres")
    return text


def _reviewed_ui(value) -> str:
    if value is None or not hasattr(value, "strftime"):
        return ""
    return value.strftime("%d/%m/%Y %H:%M")


def _blocked(conn) -> set[str]:
    return set(FARM_GROUP_IDS) | load_blocked_groups(conn)


def _files(conn, start, end):
    farms = load_farms(conn)
    listed = roster_files(
        contractor_counts(conn, start, end),
        farms,
        load_catalog(conn),
    )
    return apply_cosecha(listed, cosecha_contractors(conn, start, end, farms), farms)


def _checked_rule(send_weekday: int, days_before: int) -> tuple[int, int]:
    if send_weekday < 0 or send_weekday > 6:
        raise HTTPException(status_code=422, detail="El día de envío no es válido")
    if days_before < 1 or days_before > 31:
        raise HTTPException(status_code=422, detail="Los días antes tienen que estar entre 1 y 31")
    return send_weekday, days_before


def _rule(settings: dict, send_weekday: int | None, days_before: int | None) -> tuple[int, int]:
    weekday = settings["send_weekday"] if send_weekday is None else send_weekday
    days = settings["days_before"] if days_before is None else days_before
    return _checked_rule(int(weekday), int(days))


def _window(settings: dict, send_weekday: int | None = None, days_before: int | None = None):
    weekday, days = _rule(settings, send_weekday, days_before)
    send_on, start, end = preview_window(_now().date(), weekday, days)
    return weekday, days, send_on, start, end


def _view(conn, send_weekday: int | None, days_before: int | None) -> dict:
    settings = load_settings(conn)
    if settings is None:
        raise HTTPException(status_code=404, detail="La alerta no está creada")
    weekday, days, send_on, start, end = _window(settings, send_weekday, days_before)
    files = _files(conn, start, end)
    statuses = document_statuses(conn, start, end, files)
    history = []
    for row in load_history(conn):
        history.append(
            {
                "farm_id": row["farm_id"],
                "start_date_ui": format_ui_date(row["start_date"]),
                "end_date_ui": format_ui_date(row["end_date"]),
                "sent": row["sent"],
                "reason": row["reason"],
                "message": row["message"],
                "reviewed_ui": _reviewed_ui(row["reviewed_at"]),
            }
        )
    return {
        "id": ALERT_ID,
        "active": settings["active"],
        "send_time": settings["send_time"] or "11:30",
        "message": display_message(settings["message"]),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "start_date_ui": format_ui_date(start),
        "end_date_ui": format_ui_date(end),
        "send_weekday": weekday,
        "days_before": days,
        "sentence": send_sentence(send_on, start, end),
        "trial_group_name": settings["trial_group_name"] or "Alerta Fallos Automatizacion",
        "contractors": [
            {
                "farm_id": item.farm_id,
                "farm_name": item.farm_name,
                "empresa": item.empresa,
                "contractor": item.contractor,
                "row_count": item.row_count,
                "has_cosecha": item.has_cosecha,
                "capachos": item.capachos,
                "has_group": bool(item.group_id),
                "will_send": (item.row_count > 0 or item.has_cosecha) and bool(item.group_id),
                "document_status": statuses.get((item.farm_id, item.contractor)),
            }
            for item in files
        ],
        "history": history,
    }


def _picks(body: SendIn) -> list[tuple[str, str]] | None:
    if body.contractors is None:
        return None
    return [(item.farm_id, item.contractor) for item in body.contractors]


def _contractor_label(batch) -> str:
    names = [item.contractor for item in batch.files]
    text = ", ".join(names)
    if len(text) > 500:
        return text[:497] + "..."
    return text


def _dispatch(
    conn,
    *,
    start,
    end,
    mode: str,
    selected,
    trial: bool,
    phone: str | None = None,
    message: str | None = None,
) -> dict:
    if not trial:
        phone = None
    settings = load_settings(conn)
    if settings is None:
        raise HTTPException(status_code=404, detail="La alerta no está creada")
    blocked = _blocked(conn)
    sent_ids = set()
    if mode == "scheduled":
        sent_ids = {
            farm.farm_id
            for farm in load_farms(conn)
            if already_sent(conn, farm.farm_id, start, end)
        }
    custom = (message or "").strip()
    message = custom or display_message(settings["message"])
    batches = plan_batches(
        mode=mode,
        files=_files(conn, start, end),
        message=message,
        trial_group=TRIAL_GROUP_ID,
        blocked=blocked,
        already_sent=sent_ids,
        selected=selected,
    )
    try:
        guard_before_send(batches, trial=trial, blocked=blocked, phone=phone)
    except WhapiConfigError:
        raise
    except ValueError:
        raise HTTPException(
            status_code=409,
            detail="La prueba solo puede ir al grupo Alerta Fallos Automatizacion, no a un grupo de campo.",
        )
    if not any(batch.send for batch in batches):
        if any(batch.reason == REASON_NO_GROUP for batch in batches):
            now = _now()
            for batch in batches:
                if batch.reason != REASON_NO_GROUP:
                    continue
                insert_envio(
                    conn,
                    farm_id=batch.farm_id,
                    start=start,
                    end=end,
                    sent=False,
                    reason=batch.reason,
                    group_id=None,
                    message=None,
                    contractors=_contractor_label(batch) or None,
                    reviewed_at=now,
                    sent_at=None,
                )
            conn.commit()
            raise HTTPException(
                status_code=409,
                detail="Esos contratistas no tienen grupo de WhatsApp.",
            )
        raise HTTPException(
            status_code=409,
            detail="No hay contratistas con tarjas en esas fechas.",
        )
    now = _now()
    failed = 0
    sent_farms = 0
    sent_files = 0
    for batch in batches:
        if batch.send and not trial:
            lock_send(conn, batch.farm_id, start, end)
            if mode == "scheduled" and already_sent(conn, batch.farm_id, start, end):
                conn.commit()
                continue
        try:
            outcome = deliver_batch(
                conn,
                batch,
                trial=trial,
                blocked=blocked,
                start=start,
                end=end,
                phone=phone,
            )
        except WhapiConfigError:
            raise
        except TrialPhoneError:
            raise
        except ValueError:
            raise HTTPException(
                status_code=409,
                detail="La prueba solo puede ir al grupo Alerta Fallos Automatizacion, no a un grupo de campo.",
            )
        except Exception:
            logger.exception("contractor report delivery failed farm=%s", batch.farm_id)
            outcome = {
                "sent": False,
                "reason": "error",
                "group_id": None,
                "message": batch.message,
                "files": 0,
            }
        sent = bool(outcome["sent"])
        insert_envio(
            conn,
            farm_id=batch.farm_id,
            start=start,
            end=end,
            sent=sent,
            reason=outcome["reason"],
            group_id=outcome["group_id"] if sent or outcome["reason"] == "error" else batch.group_id,
            message=outcome["message"] if sent or outcome["reason"] == "error" else None,
            contractors=_contractor_label(batch) or None,
            reviewed_at=now,
            sent_at=now if sent else None,
        )
        if not trial and outcome.get("sent_contractors"):
            remember_documents(
                conn,
                farm_id=batch.farm_id,
                contractors=outcome["sent_contractors"],
                start=start,
                end=end,
                sent_at=now,
            )
        conn.commit()
        if sent:
            sent_farms += 1
            sent_files += int(outcome["files"])
        elif batch.send:
            failed += 1
        logger.info(
            "%s farm %s reason=%s files=%s",
            ALERT_ID,
            batch.farm_id,
            outcome["reason"],
            outcome["files"],
        )
    if failed:
        raise HTTPException(
            status_code=502,
            detail="Whapi no aceptó el envío completo. Lo registrado quedó en el historial.",
        )
    return {"ok": True, "farms": sent_farms, "files": sent_files}


@router.get("/utilidades/reporte-contratistas")
async def reporte_contratistas_page(_admin=Depends(require_utilidades)):
    return RedirectResponse("/utilidades/alertas", status_code=302)


@router.get("/api/utilidades/reporte-contratistas")
async def get_reporte_contratistas(
    send_weekday: int | None = Query(None),
    days_before: int | None = Query(None),
    _admin=Depends(require_utilidades),
):
    return _run(lambda conn: _view(conn, send_weekday, days_before))


@router.post("/api/utilidades/reporte-contratistas")
async def save_reporte_contratistas(body: SettingsIn, _admin=Depends(require_utilidades)):
    send_time = _send_time(body.send_time)
    message = _message(body.message)
    _checked_rule(body.send_weekday, body.days_before)

    def write(conn):
        settings = load_settings(conn)
        if settings is None:
            raise HTTPException(status_code=404, detail="La alerta no está creada")
        weekday, days, _send_on, start, end = _window(
            settings, body.send_weekday, body.days_before
        )
        save_settings(
            conn,
            active=body.active,
            send_time=send_time,
            message=message,
            start_date=start,
            end_date=end,
            send_weekday=weekday,
            days_before=days,
        )
        return _view(conn, None, None)

    return _run(write)


@router.post("/api/utilidades/reporte-contratistas/send")
async def send_reporte_contratistas(body: SendIn, _admin=Depends(require_utilidades)):
    """Manual send to farm groups. Do not call this while developing."""
    selected = _picks(body)
    if selected is not None and not selected:
        raise HTTPException(status_code=422, detail="Elige al menos un contratista")
    def write(conn):
        settings = load_settings(conn)
        if settings is None:
            raise HTTPException(status_code=404, detail="La alerta no está creada")
        _weekday, _days, _send_on, start, end = _window(
            settings, body.send_weekday, body.days_before
        )
        return _dispatch(
            conn,
            start=start,
            end=end,
            mode="manual",
            selected=selected,
            trial=False,
        )

    return _run(write)


@router.post("/api/utilidades/reporte-contratistas/trial")
async def trial_reporte_contratistas(body: SendIn, _admin=Depends(require_utilidades)):
    """Marked PDFs only, to the typed phone or the trial group."""
    selected = _picks(body)
    if selected is not None and not selected:
        raise HTTPException(status_code=422, detail="Elige al menos un contratista")

    def write(conn):
        settings = load_settings(conn)
        if settings is None:
            raise HTTPException(status_code=404, detail="La alerta no está creada")
        _weekday, _days, _send_on, start, end = _window(
            settings, body.send_weekday, body.days_before
        )
        return _dispatch(
            conn,
            start=start,
            end=end,
            mode="trial",
            selected=selected,
            trial=True,
            phone=body.phone,
        )

    return _run(write)
