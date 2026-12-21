"""Send the daily labor report: one text, then a PDF or a notice per contractor.

A real send writes one history row per message as soon as Whapi accepts it
and commits, so a retry only sends what is missing. A farm is held with a
session advisory lock while it sends. A trial goes to one phone or to the
test group and never to a farm group.
"""

from __future__ import annotations

import logging
from datetime import date, datetime

from services.contractor_report_alert import TRIAL_GROUP_ID
from services.contractor_report_alert import accepted
from services.contractor_report_alert import personal_destination
from services.contractor_report_alert import trial_destination
from services.contractor_report_whapi import post_document
from services.contractor_report_whapi import post_text
from services.contractor_report_whapi import require_config
from services.labor_daily_pdf import pdf_filename
from services.labor_daily_pdf import render_pdf
from services.labor_daily_report import KIND_PDF
from services.labor_daily_report import REASON_DAY_OFF
from services.labor_daily_report import REASON_ERROR
from services.labor_daily_report import REASON_HEADER
from services.labor_daily_report import REASON_NO_GROUP
from services.labor_daily_report import REASON_NOTICE
from services.labor_daily_report import REASON_PDF
from services.labor_daily_report import REASON_TRIAL
from services.labor_daily_report import FarmPlan
from services.labor_daily_report import history_window
from services.labor_daily_report import message_for_farm
from services.labor_daily_report import notice_text
from services.labor_daily_report import plan_farms
from services.labor_daily_store import already_noted
from services.labor_daily_store import day_status
from services.labor_daily_store import insert_envio
from services.labor_daily_store import load_blocked_groups
from services.labor_daily_store import load_farms
from services.labor_daily_store import report_rows
from services.labor_daily_store import sent_state

log = logging.getLogger("labor_daily_report")


def build_plans(conn, day: date) -> list[FarmPlan]:
    return plan_farms(day_status(conn, day), load_farms(conn), day)


def render_item(conn, plan: FarmPlan, item, day: date) -> tuple[str, bytes]:
    start, end = history_window(day)
    with conn.cursor() as cur:
        rows = report_rows(cur, item.contractor, item.empresa, start, end)
    place = item.empresa or plan.farm_name
    return pdf_filename(item.contractor, place, day), render_pdf(rows, item.contractor, place, day)


def _try_lock(conn, farm_id: str, day: date) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s))",
            (f"alerta-labores-diario:{farm_id}:{day.isoformat()}",),
        )
        row = cur.fetchone()
    return bool(row and row[0])


def _unlock(conn, farm_id: str, day: date) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_advisory_unlock(hashtext(%s))",
            (f"alerta-labores-diario:{farm_id}:{day.isoformat()}",),
        )


def _note(conn, plan: FarmPlan, day: date, now: datetime, reason: str, **extra) -> None:
    sent = reason in (REASON_HEADER, REASON_PDF, REASON_NOTICE, REASON_TRIAL)
    insert_envio(
        conn,
        farm_id=plan.farm_id,
        day=day,
        contractor=extra.get("contractor"),
        reason=reason,
        group_id=extra.get("group_id"),
        message=extra.get("message"),
        reviewed_at=now,
        sent_at=now if sent else None,
    )
    conn.commit()


def _send_item(conn, plan: FarmPlan, item, day: date, target: str, **kwargs) -> bool:
    if item.kind == KIND_PDF:
        filename, content = render_item(conn, plan, item, day)
        status, _ = post_document(target, filename, content, **kwargs)
        label = filename
    else:
        status, _ = post_text(target, notice_text(item.contractor), **kwargs)
        label = "notice"
    if not accepted(status):
        log.error("whapi status %s farm %s contractor item %s", status, plan.farm_id, label)
        return False
    log.info("sent %s farm %s", label, plan.farm_id)
    return True


def send_farm(conn, plan: FarmPlan, day: date, saved_message: str, now: datetime) -> dict:
    """Real send to the farm group. Skips what the history already holds."""
    result = {"farm_id": plan.farm_id, "farm_name": plan.farm_name, "sent": [], "status": "ok"}
    if not plan.worked:
        if plan.items and not already_noted(conn, plan.farm_id, day, REASON_DAY_OFF):
            _note(conn, plan, day, now, REASON_DAY_OFF)
        result["status"] = REASON_DAY_OFF
        return result
    if not plan.items:
        result["status"] = "sin_contratistas"
        return result
    if not plan.group_id:
        if not already_noted(conn, plan.farm_id, day, REASON_NO_GROUP):
            _note(conn, plan, day, now, REASON_NO_GROUP)
        result["status"] = REASON_NO_GROUP
        return result
    if not _try_lock(conn, plan.farm_id, day):
        result["status"] = "en_curso"
        return result
    try:
        header_sent, done = sent_state(conn, plan.farm_id, day)
        pending = [item for item in plan.items if item.contractor not in done]
        if not pending:
            result["status"] = "ya_enviado"
            return result
        kwargs = {"allow_farms": True}
        if not header_sent:
            header = message_for_farm(saved_message, plan.farm_name, day)
            status, _ = post_text(plan.group_id, header, **kwargs)
            if not accepted(status):
                _note(conn, plan, day, now, REASON_ERROR, group_id=plan.group_id, message=header)
                result["status"] = REASON_ERROR
                return result
            _note(conn, plan, day, now, REASON_HEADER, group_id=plan.group_id, message=header)
        for item in pending:
            reason = REASON_PDF if item.kind == KIND_PDF else REASON_NOTICE
            if not _send_item(conn, plan, item, day, plan.group_id, **kwargs):
                _note(
                    conn, plan, day, now, REASON_ERROR,
                    contractor=item.contractor, group_id=plan.group_id,
                )
                result["status"] = REASON_ERROR
                return result
            message = notice_text(item.contractor) if reason == REASON_NOTICE else None
            _note(
                conn, plan, day, now, reason,
                contractor=item.contractor, group_id=plan.group_id, message=message,
            )
            result["sent"].append(item.contractor)
        return result
    finally:
        _unlock(conn, plan.farm_id, day)
        conn.commit()


def send_trial(
    conn,
    plans: list[FarmPlan],
    day: date,
    saved_message: str,
    now: datetime,
    phone: str | None = None,
) -> list[dict]:
    """The same package to one phone, or to the test group. Farm groups are refused."""
    blocked = load_blocked_groups(conn)
    if (phone or "").strip():
        target = personal_destination(phone, blocked)
        kwargs = {"personal": True, "blocked": blocked}
    else:
        target = trial_destination(TRIAL_GROUP_ID, blocked)
        kwargs = {"blocked": blocked}
    require_config()
    results = []
    for plan in plans:
        if not plan.items:
            continue
        header = message_for_farm(saved_message, plan.farm_name, day)
        status, _ = post_text(target, header, **kwargs)
        sent = []
        ok = accepted(status)
        if ok:
            for item in plan.items:
                if not _send_item(conn, plan, item, day, target, **kwargs):
                    ok = False
                    break
                sent.append(item.contractor)
        summary = f"Prueba: {header} ({len(sent)} de {len(plan.items)} contratistas)"
        _note(conn, plan, day, now, REASON_TRIAL if ok else REASON_ERROR, message=summary)
        results.append(
            {
                "farm_id": plan.farm_id,
                "farm_name": plan.farm_name,
                "sent": sent,
                "status": "ok" if ok else REASON_ERROR,
            }
        )
    return results


def send_day(conn, day: date, saved_message: str, now: datetime, farm_ids=None) -> list[dict]:
    """Real send for every farm, or only the given ones."""
    plans = build_plans(conn, day)
    conn.commit()
    if any(plan.worked and plan.items and plan.group_id for plan in plans):
        require_config()
    wanted = set(farm_ids) if farm_ids else None
    results = []
    for plan in plans:
        if wanted is not None and plan.farm_id not in wanted:
            continue
        results.append(send_farm(conn, plan, day, saved_message, now))
    return results
