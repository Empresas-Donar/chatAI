"""
controllers/tarjas/liquidation_controller.py
-------------------------------------
Tarjas liquidation history and the weekly close flow.

Routes:
  GET  /tarjas/liquidaciones
  GET  /tarjas/liquidaciones/nueva
  GET  /tarjas/liquidaciones/{id}
  GET  /api/tarjas/liquidaciones
  GET  /api/tarjas/liquidaciones/contratistas
  POST /api/tarjas/liquidaciones
  GET  /api/tarjas/liquidaciones/{id}
  GET  /api/tarjas/liquidaciones/{id}/mensaje
  GET  /api/tarjas/liquidaciones/{id}/pdf
  POST /api/tarjas/liquidaciones/{id}/enviar
  POST /api/tarjas/liquidaciones/{id}/confirmar
  POST /api/tarjas/liquidaciones/{id}/aprobar
  DELETE /api/tarjas/liquidaciones/{id}
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.responses import Response
from fastapi.templating import Jinja2Templates
from psycopg2 import errors
from pydantic import BaseModel

from auth import require_auth, require_utilidades
from db import get_connection
from services.contractor_report_alert import format_ui_date
from services.contractor_report_alert import parse_user_date
from services.contractor_report_whapi import WhapiConfigError
from services.liquidation_store import KIND_LABEL
from services.liquidation_store import KIND_TARJAS
from services.liquidation_store import KIND_TRACTORISTA
from services.liquidation_store import LEVEL_FIELD
from services.liquidation_store import LEVEL_GENERAL
from services.liquidation_store import STATUS_APPROVED
from services.liquidation_store import STATUS_DRAFT
from services.liquidation_store import STATUS_FIELD
from services.liquidation_store import STATUS_PENDING
from services.liquidation_store import STATUS_SENT
from services.liquidation_store import confirm_draft
from services.liquidation_store import contractors_with_tarjas
from services.liquidation_store import create_liquidation
from services.liquidation_store import delete_liquidation
from services.liquidation_store import ensure_schema
from services.liquidation_store import find_by_period
from services.liquidation_store import load_contractor_liquidation
from services.liquidation_store import load_history
from services.liquidation_store import load_liquidation
from services.liquidation_store import mark_sent
from services.liquidation_store import seed_fingerprints
from services.liquidation_store import sent_fingerprint_state
from services.liquidation_store import set_approved

logger = logging.getLogger("controllers.liquidation")

router = APIRouter(dependencies=[Depends(require_auth)])

_templates: Jinja2Templates = None
SANTIAGO = ZoneInfo("America/Santiago")

STATUS_LABEL = {
    STATUS_DRAFT: "Borrador",
    STATUS_PENDING: "Pendiente",
    STATUS_SENT: "Esperando jefe de campo",
    STATUS_FIELD: "Esperando jefe general",
    STATUS_APPROVED: "Aprobado",
    "en_proceso": "En proceso",
}


def init(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates
    _ensure_schema()


def _ensure_schema() -> None:
    try:
        conn = get_connection()
    except Exception as exc:
        logger.warning("liquidation schema skipped: %s", exc.__class__.__name__)
        return
    try:
        ensure_schema(conn)
        conn.commit()
    except Exception as exc:
        logger.warning("liquidation schema failed: %s", exc.__class__.__name__)
    finally:
        conn.close()


class CreateIn(BaseModel):
    kind: str = KIND_TARJAS
    start_date: str
    end_date: str


class ContractorPick(BaseModel):
    farm_id: str
    contractor: str


class SendIn(BaseModel):
    contractors: list[ContractorPick]
    trial: bool = False
    phone: str | None = None
    message: str | None = None


class ApproveIn(BaseModel):
    farm_id: str
    contractor: str
    approved: bool = True
    level: str = LEVEL_FIELD


def _now() -> datetime:
    return datetime.now(SANTIAGO)


def _connect():
    try:
        return get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )


def _rollback(conn) -> None:
    try:
        conn.rollback()
    except Exception:
        logger.warning("liquidation rollback skipped")


def _run(fn):
    conn = _connect()
    try:
        result = fn(conn)
        conn.commit()
        return result
    except HTTPException:
        _rollback(conn)
        raise
    except errors.UndefinedTable:
        _rollback(conn)
        raise HTTPException(
            status_code=503,
            detail="Falta aplicar sql/intranet/10_liquidaciones.sql",
        )
    except Exception:
        _rollback(conn)
        logger.exception("liquidation query failed")
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    finally:
        try:
            conn.close()
        except Exception:
            logger.warning("liquidation connection close skipped")


def _parse_range(start_raw: str, end_raw: str) -> tuple[date, date]:
    try:
        start = parse_user_date(start_raw)
        end = parse_user_date(end_raw)
    except Exception:
        raise HTTPException(
            status_code=422, detail="Las fechas tienen que ser DD/MM/YYYY"
        )
    if start > end:
        raise HTTPException(
            status_code=422,
            detail="La fecha de inicio no puede ser posterior al término",
        )
    return start, end


def _kind(value: str) -> str:
    kind = (value or KIND_TARJAS).strip().lower()
    if kind not in (KIND_TARJAS, KIND_TRACTORISTA):
        raise HTTPException(
            status_code=422, detail="El tipo tiene que ser Tarjas o Tractoristas"
        )
    return kind


def _kind_label(kind: str) -> str:
    return KIND_LABEL.get(kind, kind)


def _pick_row(item: dict, farm_id: str, contractor: str) -> dict:
    for row in item.get("contractors") or []:
        if row["farm_id"] == farm_id and row["contractor"] == contractor:
            return row
    raise HTTPException(
        status_code=404, detail="Ese contratista no está en la liquidación"
    )


def _message_preview(conn, item: dict, farm_id: str, contractor: str) -> dict:
    from services.contractor_report_alert import message_for_farm
    from services.contractor_report_pdf import pdf_filename
    from services.contractor_report_store import load_farms
    from services.contractor_report_store import load_settings

    row = _pick_row(item, farm_id, contractor)
    farms = {farm.farm_id: farm for farm in load_farms(conn)}
    farm = farms.get(farm_id)
    farm_name = (farm.name if farm else "") or row["empresa"]
    start = item["start_date"]
    end = item["end_date"]
    if item["kind"] == KIND_TRACTORISTA:
        message = _tractorista_message(row, start, end)
        template = message
    else:
        from services.contractor_report_alert import display_message

        settings = load_settings(conn)
        saved = settings["message"] if settings else None
        template = display_message(saved)
        message = message_for_farm(saved, farm_name)
    filename = pdf_filename(row["contractor"], row["empresa"])
    query = (
        f"farm_id={quote(farm_id)}&contractor={quote(contractor)}"
    )
    return {
        "kind": item["kind"],
        "farm_id": farm_id,
        "farm_name": farm_name,
        "empresa": row["empresa"],
        "contractor": row["contractor"],
        "start_date_ui": format_ui_date(start),
        "end_date_ui": format_ui_date(end),
        "message": message,
        "message_template": template,
        "pdf_filename": filename,
        "pdf_url": f"/api/tarjas/liquidaciones/{item['id']}/pdf?{query}",
        "has_group": bool(farm and farm.group_id),
        "destination": farm_name,
    }


def _preview_pdf(conn, item: dict, farm_id: str, contractor: str) -> tuple[str, bytes]:
    from services.contractor_report_pdf import render_detalle_pdf

    row = _pick_row(item, farm_id, contractor)
    start = item["start_date"]
    end = item["end_date"]
    with conn.cursor() as cur:
        if item["kind"] == KIND_TRACTORISTA:
            rendered = _render_tractorista_pdf(
                cur, start, end, row["contractor"], row["empresa"]
            )
        else:
            rendered = render_detalle_pdf(
                cur, start, end, row["contractor"], row["empresa"]
            )
    if rendered is None:
        raise HTTPException(
            status_code=409,
            detail="Esos contratistas no tienen tarjas aprobadas para enviar.",
        )
    return rendered


def _document_fingerprints(conn, item: dict) -> dict[tuple[str, str], str]:
    """Hash of the PDF each contractor would receive now."""
    import hashlib

    from services.contractor_report_alert import fold_name
    from services.contractor_report_store import load_current_fingerprints
    from services.contractor_report_store import load_farms

    start = item["start_date"]
    end = item["end_date"]
    found: dict[tuple[str, str], str] = {}
    if item["kind"] == KIND_TRACTORISTA:
        import controllers.tarjas.tarjas_controller as tarjas

        with conn.cursor() as cur:
            for row in item.get("contractors") or []:
                html = tarjas._build_detalle_tractorista_html(
                    cur,
                    start.isoformat(),
                    end.isoformat(),
                    row["contractor"],
                    row["empresa"],
                )
                if html:
                    found[(row["farm_id"], row["contractor"])] = hashlib.sha256(
                        html.encode("utf-8")
                    ).hexdigest()
        return found
    farms = load_farms(conn)
    current = load_current_fingerprints(conn, start, end, farms)
    for row in item.get("contractors") or []:
        digest = current.get((fold_name(row["empresa"]), fold_name(row["contractor"])))
        if digest:
            found[(row["farm_id"], row["contractor"])] = digest
    return found


def _attach_updates(conn, item: dict) -> dict:
    current = _document_fingerprints(conn, item)
    missing = {}
    for row in item.get("contractors") or []:
        key = (row["farm_id"], row["contractor"])
        sent = int(row.get("send_count") or 0) > 0 or row.get("sent_at") is not None
        if sent and not (row.get("fingerprint") or "").strip() and current.get(key):
            missing[key] = current[key]
    if missing:
        seed_fingerprints(conn, item["id"], missing)
        for row in item.get("contractors") or []:
            key = (row["farm_id"], row["contractor"])
            if key in missing:
                row["fingerprint"] = missing[key]
    for row in item.get("contractors") or []:
        key = (row["farm_id"], row["contractor"])
        saved = (row.get("fingerprint") or "").strip()
        digest = current.get(key) or ""
        sent = int(row.get("send_count") or 0) > 0 or row.get("sent_at") is not None
        row["has_update"] = bool(sent and saved and digest and digest != saved)
        if sent and not int(row.get("send_count") or 0):
            row["send_count"] = 1
    return item


def _render_tractorista_pdf(cur, start: date, end: date, contractor: str, empresa: str):
    """Detalle tractorista PDF for one contractor and farm. None if there are no rows."""
    import io

    from xhtml2pdf import pisa

    import controllers.tarjas.tarjas_controller as tarjas
    from services.contractor_report_pdf import pdf_filename

    start_s = start.isoformat()
    end_s = end.isoformat()
    where, params = tarjas._detalle_tractorista_where(
        start_s, end_s, contractor, empresa
    )
    rows = tarjas._fetch_detalle_tractorista_rows(cur, where, params)
    if not rows:
        return None
    body = tarjas._build_detalle_tractorista_html(
        cur, start_s, end_s, contractor, empresa
    )
    html = (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        f"<style>{tarjas._PDF_CSS}</style></head><body>{body}</body></html>"
    )
    buf = io.BytesIO()
    pisa.CreatePDF(io.StringIO(html), dest=buf)
    return pdf_filename(contractor, empresa), buf.getvalue()


def _tractorista_message(row: dict, start: date, end: date) -> str:
    return (
        f"Liquidación tractoristas {row['empresa']} · {row['contractor']} · "
        f"{format_ui_date(start)} – {format_ui_date(end)}"
    )


def _send_tractorista(
    conn,
    item: dict,
    sendable: list[dict],
    *,
    trial: bool = False,
    phone: str | None = None,
    message: str | None = None,
    delivered: list[tuple[str, str]] | None = None,
) -> None:
    """Send detalle tractorista PDFs. A trial goes to one personal phone."""
    from services.contractor_report_alert import TrialPhoneError
    from services.contractor_report_alert import accepted
    from services.contractor_report_alert import personal_destination
    from services.contractor_report_store import load_blocked_groups
    from services.contractor_report_store import load_farms
    from services.contractor_report_whapi import post_document
    from services.contractor_report_whapi import post_text
    from services.contractor_report_whapi import require_config

    require_config()
    farms = {farm.farm_id: farm for farm in load_farms(conn)}
    blocked = load_blocked_groups(conn)
    start = item["start_date"]
    end = item["end_date"]
    personal = False
    trial_target = ""
    if trial:
        try:
            trial_target = personal_destination(phone, blocked)
        except TrialPhoneError:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Escribe un celular chileno, por ejemplo 56912345678. "
                    "La prueba no va a un grupo."
                ),
            )
        personal = True
    with conn.cursor() as cur:
        for row in sendable:
            farm = farms.get(row["farm_id"])
            group_id = (farm.group_id if farm else None) or ""
            if trial:
                target = trial_target
            else:
                target = group_id
            if not target:
                raise HTTPException(
                    status_code=409,
                    detail="Esos contratistas no tienen grupo de WhatsApp.",
                )
            rendered = _render_tractorista_pdf(
                cur, start, end, row["contractor"], row["empresa"]
            )
            if rendered is None:
                raise HTTPException(
                    status_code=409,
                    detail="Esos contratistas no tienen tarjas aprobadas para enviar.",
                )
            filename, content = rendered
            text = (message or "").strip() or _tractorista_message(row, start, end)
            status, _body = post_text(
                target,
                text,
                allow_farms=not trial,
                blocked=blocked,
                personal=personal,
            )
            if not accepted(status):
                raise HTTPException(
                    status_code=502,
                    detail="Whapi no aceptó el envío completo. Lo registrado quedó en el historial.",
                )
            status, _body = post_document(
                target,
                filename,
                content,
                allow_farms=not trial,
                blocked=blocked,
                personal=personal,
            )
            if not accepted(status):
                raise HTTPException(
                    status_code=502,
                    detail="Whapi no aceptó el envío completo. Lo registrado quedó en el historial.",
                )
            if delivered is not None:
                delivered.append((row["farm_id"], row["contractor"]))


def _newly_sent(before: dict, after: dict, sendable: list[dict]) -> list[tuple[str, str]]:
    """Contractors whose stored send changed during this attempt."""
    marked = []
    for row in sendable:
        key = (row["farm_id"], row["contractor"])
        if key in after and after.get(key) != before.get(key):
            marked.append(key)
    return marked


def _ui_dt(value) -> str:
    if value is None or not hasattr(value, "strftime"):
        return ""
    return value.strftime("%d/%m/%Y %H:%M")


def _contractor_view(item: dict) -> dict:
    status = item["status"]
    return {
        "id": item["id"],
        "farm_id": item["farm_id"],
        "empresa": item["empresa"],
        "contractor": item["contractor"],
        "row_count": item["row_count"],
        "approved_count": item["approved_count"],
        "status": status,
        "status_label": STATUS_LABEL.get(status, status),
        "sent_ui": _ui_dt(item.get("sent_at")),
        "send_count": int(item.get("send_count") or 0),
        "has_update": bool(item.get("has_update")),
        "field_approved_ui": _ui_dt(item.get("field_approved_at")),
        "approved_ui": _ui_dt(item.get("approved_at")),
        "approved_by": item.get("approved_by") or "",
        "can_preview": item["approved_count"] > 0,
        "can_send": item["approved_count"] > 0 and status != STATUS_DRAFT,
        "can_approve_field": status in (STATUS_SENT, STATUS_FIELD),
        "can_approve_general": status in (STATUS_FIELD, STATUS_APPROVED),
        "field_approved": status in (STATUS_FIELD, STATUS_APPROVED),
        "general_approved": status == STATUS_APPROVED,
        "can_confirm": status == STATUS_DRAFT,
        "send_label": (
            "Volver a solicitar aprobación"
            if status not in (STATUS_DRAFT, STATUS_PENDING)
            else "Solicitar aprobación"
        ),
    }


def _history_view(item: dict) -> dict:
    status = item["status"]
    start = item["start_date"]
    end = item["end_date"]
    label = "Terminado" if status == STATUS_APPROVED else STATUS_LABEL.get(status, status)
    return {
        "id": item["id"],
        "kind": item["kind"],
        "kind_label": _kind_label(item["kind"]),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "start_date_ui": format_ui_date(start),
        "end_date_ui": format_ui_date(end),
        "contractor_count": item["contractor_count"],
        "farm_count": item["farm_count"],
        "approved_count": item["approved_count"],
        "open_count": item["open_count"],
        "send_total": int(item.get("send_total") or 0),
        "status": status,
        "status_label": label,
        "can_confirm": status == STATUS_DRAFT,
    }


def _detail_view(conn, liquidation_id: str) -> dict | None:
    item = load_liquidation(conn, liquidation_id)
    if item is not None:
        return _liquidation_view(_attach_updates(conn, item))
    single = load_contractor_liquidation(conn, liquidation_id)
    if single is None:
        return None
    week = load_liquidation(conn, single["week_id"])
    if week is None:
        return None
    return _liquidation_view(_attach_updates(conn, week))


def _week_item(conn, liquidation_id: str) -> dict | None:
    item = load_liquidation(conn, liquidation_id)
    if item is not None:
        return item
    single = load_contractor_liquidation(conn, liquidation_id)
    if single is None:
        return None
    return load_liquidation(conn, single["week_id"])


def _liquidation_view(item: dict) -> dict:
    contractors = [_contractor_view(row) for row in item.get("contractors") or []]
    counts = {
        STATUS_DRAFT: 0,
        STATUS_PENDING: 0,
        STATUS_SENT: 0,
        STATUS_FIELD: 0,
        STATUS_APPROVED: 0,
    }
    farms = {row["empresa"] for row in contractors}
    for row in contractors:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    start = item["start_date"]
    end = item["end_date"]
    if counts[STATUS_DRAFT]:
        status = STATUS_DRAFT
    elif contractors and counts[STATUS_APPROVED] == len(contractors):
        status = STATUS_APPROVED
    else:
        status = "en_proceso"
    label = "Terminado" if status == STATUS_APPROVED else STATUS_LABEL.get(status, status)
    return {
        "id": item["id"],
        "kind": item["kind"],
        "kind_label": _kind_label(item["kind"]),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "start_date_ui": format_ui_date(start),
        "end_date_ui": format_ui_date(end),
        "created_ui": _ui_dt(item.get("created_at")),
        "created_by": item.get("created_by") or "",
        "created": bool(item.get("created", False)),
        "contractor_count": len(contractors),
        "farm_count": len(farms),
        "pending_count": counts[STATUS_PENDING],
        "sent_count": counts[STATUS_SENT],
        "field_count": counts[STATUS_FIELD],
        "approved_count": counts[STATUS_APPROVED],
        "open_count": len(contractors) - counts[STATUS_APPROVED],
        "send_total": sum(int(row.get("send_count") or 0) for row in contractors),
        "update_count": sum(1 for row in contractors if row.get("has_update")),
        "draft_count": counts[STATUS_DRAFT],
        "status": status,
        "status_label": label,
        "can_confirm": counts[STATUS_DRAFT] > 0,
        "contractors": contractors,
    }


def _preview_view(
    kind: str,
    start: date,
    end: date,
    contractors: list[dict],
    existing: dict | None,
) -> dict:
    return {
        "kind": kind,
        "kind_label": _kind_label(kind),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "start_date_ui": format_ui_date(start),
        "end_date_ui": format_ui_date(end),
        "existing_id": existing["id"] if existing else None,
        "contractors": [
            {
                "farm_id": item["farm_id"],
                "farm_name": item["farm_name"],
                "empresa": item["empresa"],
                "contractor": item["contractor"],
                "row_count": item["row_count"],
                "approved_count": item["approved_count"],
                "has_group": item["has_group"],
            }
            for item in contractors
        ],
    }


@router.get("/tarjas/liquidaciones", response_class=HTMLResponse)
async def liquidations_page(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "liquidaciones.html")


@router.get("/tarjas/liquidaciones/nueva", response_class=HTMLResponse)
async def liquidation_create_page(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "liquidacion_nueva.html")


@router.get("/tarjas/liquidaciones/{liquidation_id}", response_class=HTMLResponse)
async def liquidation_detail_page(
    request: Request,
    liquidation_id: str,
    _user=Depends(require_auth),
):
    return _templates.TemplateResponse(
        request,
        "liquidacion_detalle.html",
        {"liquidation_id": liquidation_id},
    )


@router.get("/api/tarjas/liquidaciones")
async def list_liquidations(_user=Depends(require_auth)):
    def read(conn):
        return {"liquidations": [_history_view(item) for item in load_history(conn)]}

    return _run(read)


@router.get("/api/tarjas/liquidaciones/contratistas")
async def preview_contractors(
    start_date: str = Query(...),
    end_date: str = Query(...),
    kind: str = Query(KIND_TARJAS),
    _user=Depends(require_auth),
):
    chosen = _kind(kind)
    start, end = _parse_range(start_date, end_date)

    def read(conn):
        contractors = contractors_with_tarjas(conn, start, end, chosen)
        existing = find_by_period(conn, chosen, start, end)
        return _preview_view(chosen, start, end, contractors, existing)

    return _run(read)


@router.post("/api/tarjas/liquidaciones")
async def create_liquidation_api(body: CreateIn, user=Depends(require_utilidades)):
    chosen = _kind(body.kind)
    start, end = _parse_range(body.start_date, body.end_date)

    def write(conn):
        contractors = contractors_with_tarjas(conn, start, end, chosen)
        if not contractors:
            raise HTTPException(
                status_code=409,
                detail="No hay contratistas con tarjas en esas fechas.",
            )
        created = create_liquidation(
            conn,
            kind=chosen,
            start=start,
            end=end,
            created_by=str(user or ""),
            created_at=_now().replace(tzinfo=None),
            contractors=contractors,
        )
        return _liquidation_view(created)

    return _run(write)


@router.get("/api/tarjas/liquidaciones/{liquidation_id}")
async def get_liquidation(liquidation_id: str, _user=Depends(require_auth)):
    def read(conn):
        view = _detail_view(conn, liquidation_id)
        if view is None:
            raise HTTPException(status_code=404, detail="Esa liquidación no existe")
        return view

    return _run(read)


@router.get("/api/tarjas/liquidaciones/{liquidation_id}/mensaje")
async def preview_liquidation_message(
    liquidation_id: str,
    farm_id: str = Query(...),
    contractor: str = Query(...),
    _user=Depends(require_auth),
):
    def read(conn):
        item = _week_item(conn, liquidation_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Esa liquidación no existe")
        return _message_preview(conn, item, farm_id, contractor)

    return _run(read)


@router.get("/api/tarjas/liquidaciones/{liquidation_id}/pdf")
async def preview_liquidation_pdf(
    liquidation_id: str,
    farm_id: str = Query(...),
    contractor: str = Query(...),
    _user=Depends(require_auth),
):
    conn = _connect()
    try:
        item = _week_item(conn, liquidation_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Esa liquidación no existe")
        filename, content = _preview_pdf(conn, item, farm_id, contractor)
        return Response(
            content=content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{filename}"',
            },
        )
    except HTTPException:
        raise
    except errors.UndefinedTable:
        raise HTTPException(
            status_code=503,
            detail="Falta aplicar sql/intranet/10_liquidaciones.sql",
        )
    except Exception:
        logger.exception("liquidation pdf preview failed")
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    finally:
        try:
            conn.close()
        except Exception:
            logger.warning("liquidation connection close skipped")


@router.post("/api/tarjas/liquidaciones/{liquidation_id}/enviar")
async def send_liquidation(
    liquidation_id: str,
    body: SendIn,
    _user=Depends(require_utilidades),
):
    """Send contractor PDFs. A trial goes to one phone. Both sends are registered."""
    if not body.contractors:
        raise HTTPException(status_code=422, detail="Elige al menos un contratista")
    trial = bool(body.trial)
    phone = (body.phone or "").strip() or None
    custom_message = (body.message or "").strip() or None
    if custom_message and len(custom_message) > 500:
        raise HTTPException(
            status_code=422, detail="El mensaje no puede pasar de 500 caracteres."
        )
    if trial and not phone:
        raise HTTPException(
            status_code=422,
            detail="Escribe un celular chileno, por ejemplo 56912345678.",
        )

    conn = _connect()
    try:
        if trial:
            from services.contractor_report_alert import TrialPhoneError
            from services.contractor_report_alert import personal_destination
            from services.contractor_report_store import load_blocked_groups

            try:
                phone = personal_destination(phone, load_blocked_groups(conn))
            except TrialPhoneError:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Escribe un celular chileno, por ejemplo 56912345678. "
                        "La prueba no va a un grupo."
                    ),
                )

        requested_id = liquidation_id
        item = _week_item(conn, requested_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Esa liquidación no existe")
        liquidation_id = item["id"]
        wanted = {(pick.farm_id, pick.contractor) for pick in body.contractors}
        sendable = []
        for row in item["contractors"]:
            key = (row["farm_id"], row["contractor"])
            if key not in wanted:
                continue
            if row["status"] == STATUS_DRAFT:
                raise HTTPException(
                    status_code=409,
                    detail="Primero confirma el borrador. Después se envía el PDF.",
                )
            if row["approved_count"] <= 0:
                continue
            sendable.append(row)
        if not sendable:
            raise HTTPException(
                status_code=409,
                detail="Esos contratistas no tienen tarjas aprobadas para enviar.",
            )
        selected = [(row["farm_id"], row["contractor"]) for row in sendable]
        before = sent_fingerprint_state(conn, item["start_date"], item["end_date"])
        delivered: list[tuple[str, str]] = []
        dispatch_error = None
        try:
            if item["kind"] == KIND_TRACTORISTA:
                _send_tractorista(
                    conn,
                    item,
                    sendable,
                    trial=trial,
                    phone=phone,
                    message=custom_message,
                    delivered=delivered,
                )
            else:
                from controllers.config.reporte_contratistas_controller import _dispatch
                from services.contractor_report_alert import TrialPhoneError

                try:
                    _dispatch(
                        conn,
                        start=item["start_date"],
                        end=item["end_date"],
                        mode="trial" if trial else "manual",
                        selected=selected,
                        trial=trial,
                        phone=phone if trial else None,
                        message=custom_message,
                    )
                except TrialPhoneError:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "Escribe un celular chileno, por ejemplo 56912345678. "
                            "La prueba no va a un grupo."
                        ),
                    )
        except HTTPException as exc:
            dispatch_error = exc
        except WhapiConfigError:
            _rollback(conn)
            raise HTTPException(
                status_code=503,
                detail="Falta WHAPI_TOKEN o WHAPI_URL. No se llamó a Whapi.",
            )
        if dispatch_error is None:
            marked = selected
        elif item["kind"] == KIND_TRACTORISTA:
            marked = delivered
        else:
            after = sent_fingerprint_state(conn, item["start_date"], item["end_date"])
            marked = _newly_sent(before, after, sendable)
        mark_sent(
            conn,
            liquidation_id,
            marked,
            _now().replace(tzinfo=None),
            _document_fingerprints(conn, item),
        )
        conn.commit()
        if dispatch_error is not None:
            raise dispatch_error
        return _detail_view(conn, requested_id)
    except HTTPException:
        _rollback(conn)
        raise
    except errors.UndefinedTable:
        _rollback(conn)
        raise HTTPException(
            status_code=503,
            detail="Falta aplicar sql/intranet/10_liquidaciones.sql",
        )
    except Exception:
        _rollback(conn)
        logger.exception("liquidation send failed")
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    finally:
        try:
            conn.close()
        except Exception:
            logger.warning("liquidation connection close skipped")


@router.post("/api/tarjas/liquidaciones/{liquidation_id}/confirmar")
async def confirm_liquidation(liquidation_id: str, _user=Depends(require_utilidades)):
    def write(conn):
        requested_id = liquidation_id
        item = _week_item(conn, requested_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Esa liquidación no existe")
        updated = confirm_draft(conn, item["id"])
        if updated <= 0:
            raise HTTPException(
                status_code=409, detail="Esa liquidación ya no está en borrador"
            )
        return _detail_view(conn, requested_id)

    return _run(write)


@router.post("/api/tarjas/liquidaciones/{liquidation_id}/aprobar")
async def approve_liquidation(
    liquidation_id: str,
    body: ApproveIn,
    user=Depends(require_utilidades),
):
    def write(conn):
        requested_id = liquidation_id
        item = _week_item(conn, requested_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Esa liquidación no existe")
        week_id = item["id"]
        if body.level not in (LEVEL_FIELD, LEVEL_GENERAL):
            raise HTTPException(
                status_code=409,
                detail="La aprobación tiene que ser del jefe de campo o del jefe general.",
            )
        try:
            updated = set_approved(
                conn,
                week_id,
                body.farm_id,
                body.contractor,
                approved=body.approved,
                approved_by=str(user or ""),
                approved_at=_now().replace(tzinfo=None),
                level=body.level,
            )
        except ValueError as exc:
            detail = "Primero hay que enviar el PDF. Después aprueba el jefe de campo."
            if str(exc) == "campo":
                detail = "Primero aprueba el jefe de campo. Después el jefe general."
            elif str(exc) == "general":
                detail = "Primero hay que quitar la aprobación del jefe general."
            elif str(exc) == "level":
                detail = "La aprobación tiene que ser del jefe de campo o del jefe general."
            raise HTTPException(status_code=409, detail=detail)
        if updated is None:
            raise HTTPException(
                status_code=404, detail="Ese contratista no está en la liquidación"
            )
        return _detail_view(conn, requested_id)

    return _run(write)


@router.delete("/api/tarjas/liquidaciones/{liquidation_id}")
async def remove_liquidation(liquidation_id: str, _user=Depends(require_utilidades)):
    def write(conn):
        item = _week_item(conn, liquidation_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Esa liquidación no existe")
        delete_liquidation(conn, item["id"])
        return {"ok": True, "id": item["id"]}

    return _run(write)
