"""Wednesday job: detalle PDFs to each farm group. No trial command."""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("alerta_reporte_contratistas")
SANTIAGO = ZoneInfo("America/Santiago")
_JOB_SQL = (
    "05_alerta_tarjas.sql",
    "06_alerta_mensaje.sql",
    "07_alerta_envio_unico.sql",
    "08_alerta_campos.sql",
    "09_alerta_reporte_contratistas.sql",
    "10_tarjas_aprobacion_diaria.sql",
)


def _prepare_path() -> None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        backend = parent / "chatai" / "backend"
        marker = backend / "services" / "contractor_report_alert.py"
        if marker.is_file():
            backend_s = str(backend)
            root_s = str(parent)
            if backend_s not in sys.path:
                sys.path.insert(0, backend_s)
            if root_s not in sys.path:
                sys.path.insert(0, root_s)
            return
    raise RuntimeError("chatai backend is not on the image")


def _schema_files() -> list[Path]:
    here = Path(__file__).resolve()
    for parent in here.parents:
        folder = parent / "sql" / "intranet"
        if (folder / _JOB_SQL[0]).is_file():
            return [folder / name for name in _JOB_SQL if (folder / name).is_file()]
    return []


def _load_env() -> None:
    here = Path(__file__).resolve()
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for parent in here.parents:
        for relative in (Path(".env"), Path("chatai") / ".env"):
            path = parent / relative
            if path.is_file():
                load_dotenv(path)


def connect():
    _load_env()
    import psycopg2

    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        return psycopg2.connect(database_url)
    host = os.environ["DB_HOST"]
    kwargs = dict(
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
    if host.startswith("/"):
        return psycopg2.connect(host=host, **kwargs)
    return psycopg2.connect(
        host=host,
        port=int(os.environ.get("DB_PORT", "5432")),
        **kwargs,
    )


def _ensure_job_schema(conn) -> None:
    paths = _schema_files()
    if not paths:
        log.error("intranet SQL is not on the image")
        return
    with conn.cursor() as cur:
        for path in paths:
            cur.execute(path.read_text(encoding="utf-8"))


def _now() -> datetime:
    return datetime.now(SANTIAGO)


def _with_approval_note(conn, batches, start, end):
    """Daily approval on (#206): the close message says which days stayed unapproved."""
    from dataclasses import replace

    from services import daily_approval

    try:
        if not daily_approval.approval_enabled(conn):
            return batches
        pending = daily_approval.unapproved_by_farm(daily_approval.week_status(conn, start, end))
    except Exception:
        conn.rollback()
        log.exception("approval status skipped")
        return batches
    out = []
    for batch in batches:
        if batch.send and batch.message:
            note = daily_approval.close_note(pending.get(batch.farm_id, []))
            batch = replace(batch, message=f"{batch.message}\n\n{note}")
        out.append(batch)
    return out


def execute_run() -> int:
    _prepare_path()
    from services.contractor_report_alert import ALERT_ID
    from services.contractor_report_alert import DEFAULT_SEND_TIME
    from services.contractor_report_alert import FARM_GROUP_IDS
    from services.contractor_report_alert import REASON_NO_GROUP
    from services.contractor_report_alert import TRIAL_GROUP_ID
    from services.contractor_report_alert import apply_cosecha
    from services.contractor_report_alert import assign_files
    from services.contractor_report_alert import due_on_send_day
    from services.contractor_report_alert import parse_hhmm
    from services.contractor_report_alert import plan_batches
    from services.contractor_report_alert import preserve_message
    from services.contractor_report_alert import window_before
    from services.contractor_report_delivery import deliver_batch
    from services.contractor_report_delivery import guard_before_send
    from services.contractor_report_store import already_sent
    from services.contractor_report_store import contractor_counts
    from services.contractor_report_store import cosecha_contractors
    from services.contractor_report_store import insert_envio
    from services.contractor_report_store import remember_documents
    from services.contractor_report_store import load_blocked_groups
    from services.contractor_report_store import load_farms
    from services.contractor_report_store import load_settings
    from services.contractor_report_store import lock_send
    from services.contractor_report_whapi import WhapiConfigError

    now = _now()
    try:
        conn = connect()
    except KeyError:
        log.error("database settings are missing")
        return 1
    try:
        _ensure_job_schema(conn)
        conn.commit()
        settings = load_settings(conn)
        if settings is None:
            log.error("intranet.alerta row %s is missing", ALERT_ID)
            return 1
        if not settings["active"]:
            log.info("alert inactive")
            return 0
        stored = parse_hhmm(settings["send_time"] or DEFAULT_SEND_TIME)
        send_weekday = int(settings.get("send_weekday") or 2)
        days_before = int(settings.get("days_before") or 7)
        if not due_on_send_day(now.date(), now.time(), stored, send_weekday):
            log.info("outside the send window %s", settings["send_time"])
            return 0
        start, end = window_before(now.date(), days_before)
        log.info("closed week %s .. %s", start.isoformat(), end.isoformat())
        farms = load_farms(conn)
        counted = assign_files(contractor_counts(conn, start, end), farms)
        files = apply_cosecha(
            counted,
            cosecha_contractors(conn, start, end, farms),
            farms,
        )
        sent_ids = {farm.farm_id for farm in farms if already_sent(conn, farm.farm_id, start, end)}
        blocked = set(FARM_GROUP_IDS) | load_blocked_groups(conn)
        batches = plan_batches(
            mode="scheduled",
            files=files,
            message=preserve_message(settings["message"]),
            trial_group=TRIAL_GROUP_ID,
            blocked=blocked,
            already_sent=sent_ids,
        )
        if not batches:
            log.info("nothing to send")
            return 0
        batches = _with_approval_note(conn, batches, start, end)
        try:
            guard_before_send(batches, trial=False, blocked=blocked)
        except WhapiConfigError as exc:
            log.error("%s", exc)
            return 1
        failed = False
        for batch in batches:
            if batch.send:
                lock_send(conn, batch.farm_id, start, end)
                if already_sent(conn, batch.farm_id, start, end):
                    conn.commit()
                    log.info("farm %s already sent", batch.farm_id)
                    continue
            elif batch.reason != REASON_NO_GROUP:
                continue
            try:
                outcome = deliver_batch(
                    conn, batch, trial=False, blocked=blocked, start=start, end=end
                )
            except WhapiConfigError as exc:
                log.error("%s", exc)
                conn.rollback()
                return 1
            except Exception:
                log.exception("delivery failed farm=%s", batch.farm_id)
                outcome = {
                    "sent": False,
                    "reason": "error",
                    "group_id": batch.group_id,
                    "message": batch.message,
                    "files": 0,
                }
                failed = True
            names = ", ".join(item.contractor for item in batch.files)
            if len(names) > 500:
                names = names[:497] + "..."
            sent = bool(outcome["sent"])
            insert_envio(
                conn,
                farm_id=batch.farm_id,
                start=start,
                end=end,
                sent=sent,
                reason=outcome["reason"],
                group_id=outcome["group_id"],
                message=outcome["message"] if sent or outcome["reason"] == "error" else None,
                contractors=names or None,
                reviewed_at=now,
                sent_at=now if sent else None,
            )
            if outcome.get("sent_contractors"):
                remember_documents(
                    conn,
                    farm_id=batch.farm_id,
                    contractors=outcome["sent_contractors"],
                    start=start,
                    end=end,
                    sent_at=now,
                )
            conn.commit()
            if outcome["reason"] == "error":
                failed = True
            log.info("%s farm %s reason=%s files=%s", ALERT_ID, batch.farm_id, outcome["reason"], outcome["files"])
        return 1 if failed else 0
    except Exception:
        conn.rollback()
        log.exception("weekly contractor report failed")
        return 1
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    if args != ["run"]:
        print("usage: python -m alerta_reporte_contratistas run", file=sys.stderr)
        return 2
    try:
        return execute_run()
    except Exception:
        log.exception("weekly contractor report failed")
        return 1
