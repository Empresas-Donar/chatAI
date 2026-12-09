"""Send one text, then one detalle PDF per contractor. No HTTP when send is false."""

from __future__ import annotations

import logging

from services.contractor_report_alert import REASON_ERROR
from services.contractor_report_alert import REASON_NO_GROUP
from services.contractor_report_alert import REASON_NO_ROWS
from services.contractor_report_alert import TRIAL_GROUP_ID
from services.contractor_report_alert import Outbound
from services.contractor_report_alert import accepted
from services.contractor_report_alert import personal_destination
from services.contractor_report_alert import trial_destination
from services.contractor_report_pdf import render_detalle_pdf
from services.contractor_report_whapi import post_document
from services.contractor_report_whapi import post_text

log = logging.getLogger("contractor_report")


def _documents(conn, batch: Outbound, start, end) -> list[tuple[str, str, bytes]]:
    documents = []
    with conn.cursor() as cur:
        for item in batch.files:
            rendered = render_detalle_pdf(cur, start, end, item.contractor, item.empresa)
            if rendered is None:
                log.info("skip empty detalle farm=%s contractor=%s", item.farm_id, item.contractor)
                continue
            filename, content = rendered
            documents.append((item.contractor, filename, content))
    return documents


def deliver_batch(
    conn,
    batch: Outbound,
    *,
    trial: bool,
    blocked: set[str],
    start,
    end,
    phone: str | None = None,
) -> dict:
    """Render after the destination check. A trial goes to one phone or the test group."""
    if not trial:
        phone = None
    if not batch.send:
        return {
            "sent": False,
            "reason": batch.reason,
            "group_id": None,
            "message": None,
            "files": 0,
        }
    personal = False
    if trial and (phone or "").strip():
        target = personal_destination(phone, blocked)
        personal = True
    elif trial:
        target = trial_destination(TRIAL_GROUP_ID, blocked)
        if (batch.group_id or "").strip() != target:
            raise ValueError("trial send only goes to the test group")
    else:
        target = (batch.group_id or "").strip()
        if not target:
            return {
                "sent": False,
                "reason": REASON_NO_GROUP,
                "group_id": None,
                "message": None,
                "files": 0,
                "sent_contractors": [],
            }
    documents = _documents(conn, batch, start, end)
    if not documents:
        return {
            "sent": False,
            "reason": REASON_NO_ROWS,
            "group_id": None,
            "message": None,
            "files": 0,
            "sent_contractors": [],
        }
    status, _body = post_text(
        target,
        batch.message or "",
        allow_farms=not trial,
        blocked=blocked,
        personal=personal,
    )
    if not accepted(status):
        log.error("whapi text status %s farm %s", status, batch.farm_id)
        return {
            "sent": False,
            "reason": REASON_ERROR,
            "group_id": target,
            "message": batch.message,
            "files": 0,
            "sent_contractors": [],
        }
    sent_files = 0
    sent_contractors: list[str] = []
    for contractor, filename, content in documents:
        status, _body = post_document(
            target,
            filename,
            content,
            allow_farms=not trial,
            blocked=blocked,
            personal=personal,
        )
        if not accepted(status):
            log.error("whapi document status %s farm %s file %s", status, batch.farm_id, filename)
            return {
                "sent": False,
                "reason": REASON_ERROR,
                "group_id": target,
                "message": batch.message,
                "files": sent_files,
                "sent_contractors": sent_contractors,
            }
        sent_files += 1
        sent_contractors.append(contractor)
        log.info("sent %s farm %s", filename, batch.farm_id)
    return {
        "sent": True,
        "reason": batch.reason,
        "group_id": target,
        "message": batch.message,
        "files": sent_files,
        "sent_contractors": sent_contractors,
    }


def guard_before_send(
    batches: list[Outbound],
    *,
    trial: bool,
    blocked: set[str],
    phone: str | None = None,
) -> None:
    """Refuse a bad trial target and a missing token before any PDF or HTTP call."""
    if not trial:
        phone = None
    if not any(batch.send for batch in batches):
        return
    if trial and (phone or "").strip():
        personal_destination(phone, blocked)
    elif trial:
        trial_destination(TRIAL_GROUP_ID, blocked)
    from services.contractor_report_whapi import require_config

    require_config()
