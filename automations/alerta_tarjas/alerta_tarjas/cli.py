"""run is the 08:00 cron. trial sends one message to the failure group."""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from psycopg2 import errors as pg_errors

from alerta_tarjas.decision import Farm
from alerta_tarjas.decision import WEEKDAYS
from alerta_tarjas.decision import REASON_ERROR
from alerta_tarjas.decision import REASON_SENT
from alerta_tarjas.decision import accepted
from alerta_tarjas.decision import dispatch_trial
from alerta_tarjas.decision import plan
from alerta_tarjas.decision import fold_name
from alerta_tarjas.decision import render_message
from alerta_tarjas.decision import pending_dates
from alerta_tarjas.decision import LOOKBACK_DAYS
from alerta_tarjas.decision import summary_message
from alerta_tarjas.decision import combine_messages
from alerta_tarjas.decision import ESCALATION
from alerta_tarjas.decision import REMINDER
from alerta_tarjas.decision import escalation_message
from alerta_tarjas.decision import reminder_message
from alerta_tarjas.decision import reminder_split
from alerta_tarjas.state import already_noted
from alerta_tarjas.state import already_sent
from alerta_tarjas.state import connect
from alerta_tarjas.state import ensure_schema
from alerta_tarjas.state import insert_send
from alerta_tarjas.state import load_alert
from alerta_tarjas.state import load_alerts
from alerta_tarjas.state import load_farms
from alerta_tarjas.state import load_group_ids
from alerta_tarjas.state import lock_send
from alerta_tarjas.state import payment_rows
from alerta_tarjas.state import insert_notice
from alerta_tarjas.state import manager_phone
from alerta_tarjas.state import pending_days
from alerta_tarjas.state import tarjas_names
from alerta_tarjas.whapi import WhapiConfigError
from alerta_tarjas.whapi import post_text
from alerta_tarjas.whapi import redact

log = logging.getLogger("alerta_tarjas")
SANTIAGO = ZoneInfo("America/Santiago")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    if args not in (["run"], ["trial"], ["prueba"], ["reminder"]):
        print("usage: python -m alerta_tarjas run|trial|reminder", file=sys.stderr)
        return 2
    try:
        if args[0] in ("trial", "prueba"):
            return execute_trial()
        if args[0] == "reminder":
            return execute_reminder()
        return execute_run()
    except WhapiConfigError as exc:
        log.error("%s", exc)
        return 1
    except Exception:
        log.exception("tarjas alert failed")
        return 1


def _now() -> datetime:
    return datetime.now(SANTIAGO)


def _farms(rows: list[dict]) -> list[Farm]:
    farms = []
    for row in rows:
        days = {day: bool(row[day]) for day in WEEKDAYS}
        name = row.get("nombre") or ""
        farms.append(
            Farm(
                farm_id=str(row["id_campo"]),
                name=name,
                group_id=row.get("id_grupo_whapi"),
                active=bool(row["activo"]),
                days=days,
            )
        )
    return farms


def execute_run() -> int:
    now = _now()
    conn = connect()
    try:
        ensure_schema(conn)
        alerts = load_alerts(conn)
        if not alerts:
            log.error("intranet.alerta has no rows")
            return 1
        active = [
            row
            for row in alerts
            if row["activo"] and str(row["id"]).startswith("alerta-tarjas")
        ]
        if not active:
            log.info("alert inactive")
            return 0
        failed = False
        today = now.date()
        for alert in active:
            alert_id = alert["id"]
            farms = _farms(load_farms(conn, alert_id))
            by_day: dict = {}
            for farm in farms:
                for reviewed_on in pending_dates(farm.days, today):
                    by_day.setdefault(reviewed_on, []).append(farm)
            if not by_day:
                log.info("%s has no checked send day today", alert_id)
                continue
            if alert.get("aprobacion_diaria"):
                if _run_unified(conn, alert, by_day, now):
                    failed = True
                continue
            for reviewed_on in sorted(by_day):
                names = tarjas_names(conn, reviewed_on)
                summary = None
                actions = plan(
                    by_day[reviewed_on],
                    yesterday=reviewed_on,
                    alert_active=True,
                    has_rows=lambda name, day, found=names: fold_name(name) in found,
                    already_sent=lambda farm_id, day, alert_id=alert_id: already_sent(
                        conn, alert_id, farm_id, day
                    ),
                    template=alert.get("mensaje"),
                    summary=summary,
                )
                if _record(conn, alert_id, actions, reviewed_on, now):
                    failed = True
        return 1 if failed else 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _summary_builder(conn, day):
    """summary(farm_name, day) for plan(). One read covers the day and the lookback."""
    rows = payment_rows(conn, day - timedelta(days=LOOKBACK_DAYS), day)

    def build(farm_name: str, reviewed_on) -> str:
        key = fold_name(farm_name)
        recent = []
        for back in range(1, LOOKBACK_DAYS + 1):
            recent.extend(rows.get((key, reviewed_on - timedelta(days=back)), []))
        return summary_message(
            farm_name, reviewed_on, rows.get((key, reviewed_on), []), recent, footer=False
        )

    return build


def _run_unified(conn, alert, by_day, now) -> bool:
    """Daily approval on: one WhatsApp per farm group with every pending day.

    The "no tarjas" text and the day's list go in the same message, and the
    APROBADO ask goes once at the end. Each day still gets its own row in
    alerta_envio, all with the same text. True when a send failed.
    """
    alert_id = alert["id"]
    per_farm: dict[str, list] = {}
    with_rows: set = set()
    for reviewed_on in sorted(by_day):
        names = tarjas_names(conn, reviewed_on)
        actions = plan(
            by_day[reviewed_on],
            yesterday=reviewed_on,
            alert_active=True,
            has_rows=lambda name, day, found=names: fold_name(name) in found,
            already_sent=lambda farm_id, day: already_sent(conn, alert_id, farm_id, day),
            template=alert.get("mensaje"),
            summary=_summary_builder(conn, reviewed_on),
        )
        for action in actions:
            per_farm.setdefault(action.farm_id, []).append((reviewed_on, action))
            if action.send and fold_name(action.name) in names:
                with_rows.add((action.farm_id, reviewed_on))
    failed = False
    quiet = {"dia_apagado", "con_registro", "sin_grupo"}
    for farm_id, items in per_farm.items():
        sendable = []
        for reviewed_on, action in items:
            if not action.record:
                continue
            lock_send(conn, alert_id, farm_id, reviewed_on)
            if already_sent(conn, alert_id, farm_id, reviewed_on):
                continue
            if not action.send:
                if action.reason in quiet and already_noted(
                    conn, alert_id, farm_id, reviewed_on, action.reason or ""
                ):
                    continue
                insert_send(
                    conn, alert_id=alert_id, farm_id=farm_id, reviewed_on=reviewed_on,
                    sent=False, reason=action.reason or REASON_ERROR, group_id=action.group_id,
                    message=None, reviewed_at=now, sent_at=None,
                )
                continue
            sendable.append((reviewed_on, action))
        if not sendable:
            conn.commit()
            continue
        group_id = sendable[0][1].group_id or ""
        approval = any((farm_id, day) in with_rows for day, _action in sendable)
        message = combine_messages([action.message or "" for _day, action in sendable], approval)
        reason = REASON_ERROR
        sent_at = None
        try:
            status, _body = post_text(group_id, message, allow_farms=True)
        except WhapiConfigError:
            raise
        except Exception:
            log.exception("whapi failed for farm %s", farm_id)
            failed = True
        else:
            if accepted(status):
                reason = REASON_SENT
                sent_at = now
            else:
                log.error("whapi status %s for farm %s", status, farm_id)
                failed = True
        try:
            for reviewed_on, _action in sendable:
                insert_send(
                    conn, alert_id=alert_id, farm_id=farm_id, reviewed_on=reviewed_on,
                    sent=sent_at is not None, reason=reason, group_id=group_id,
                    message=message, reviewed_at=now, sent_at=sent_at,
                )
            conn.commit()
        except pg_errors.UniqueViolation:
            conn.rollback()
            log.info("farm %s send already recorded", farm_id)
            continue
        log.info("%s farm %s days=%s reason=%s", alert_id, farm_id,
                 [day.isoformat() for day, _a in sendable], reason)
    return failed


def _record(conn, alert_id: str, actions, reviewed_on, now) -> bool:
    """Write one alert's actions. True when a WhatsApp send failed."""
    failed = False
    quiet = {"dia_apagado", "con_registro", "sin_grupo"}
    for action in actions:
        if not action.record:
            log.info("farm %s already sent for %s", action.farm_id, reviewed_on.isoformat())
            continue
        lock_send(conn, alert_id, action.farm_id, reviewed_on)
        if already_sent(conn, alert_id, action.farm_id, reviewed_on):
            conn.commit()
            log.info("farm %s already sent for %s", action.farm_id, reviewed_on.isoformat())
            continue
        if action.reason in quiet and already_noted(
            conn, alert_id, action.farm_id, reviewed_on, action.reason or ""
        ):
            conn.commit()
            continue
        reason = action.reason
        sent = False
        sent_at = None
        message = action.message
        group_id = action.group_id if action.send else None
        if action.send:
            try:
                status, _body = post_text(action.group_id or "", action.message or "", allow_farms=True)
            except WhapiConfigError:
                raise
            except Exception:
                log.exception("whapi failed for farm %s", action.farm_id)
                reason = REASON_ERROR
                failed = True
            else:
                if accepted(status):
                    sent = True
                    reason = REASON_SENT
                    sent_at = now
                else:
                    log.error("whapi status %s for farm %s", status, action.farm_id)
                    reason = REASON_ERROR
                    failed = True
        try:
            insert_send(
                conn,
                alert_id=alert_id,
                farm_id=action.farm_id,
                reviewed_on=reviewed_on,
                sent=sent,
                reason=reason or REASON_ERROR,
                group_id=group_id if action.send else action.group_id,
                message=message if action.send else None,
                reviewed_at=now,
                sent_at=sent_at,
            )
            conn.commit()
        except pg_errors.UniqueViolation:
            conn.rollback()
            log.info("farm %s send already recorded for %s", action.farm_id, reviewed_on.isoformat())
            continue
        log.info("%s farm %s reason=%s", alert_id, action.farm_id, reason)
    return failed


REMINDER_LOOKBACK_DAYS = 7


def execute_reminder() -> int:
    """12:00 run. Only with daily approval on.

    A day sent this morning and still pending: one reminder to the group.
    A day sent on an earlier morning and still pending: one notice to the
    farm manager's phone, or to the group addressed to the manager.
    """
    now = _now()
    today = now.date()
    conn = connect()
    try:
        ensure_schema(conn)
        alert = load_alert(conn)
        if alert is None or not alert["activo"] or not alert.get("aprobacion_diaria"):
            log.info("daily approval off")
            return 0
        failed = False
        since = today - timedelta(days=REMINDER_LOOKBACK_DAYS)
        for farm in _farms(load_farms(conn, alert["id"])):
            group = (farm.group_id or "").strip()
            if not group:
                continue
            due = pending_days(conn, alert["id"], farm.farm_id, farm.name, since, REMINDER)
            remind, _ = reminder_split(due, today)
            late = pending_days(conn, alert["id"], farm.farm_id, farm.name, since, ESCALATION)
            _, escalate = reminder_split(late, today)
            notices = []
            if remind:
                notices.append((REMINDER, group, remind, reminder_message(farm.name, remind)))
            if escalate:
                phone = manager_phone(conn, farm.farm_id)
                to = phone or group
                notices.append(
                    (ESCALATION, to, escalate, escalation_message(farm.name, escalate, phone is None))
                )
            for kind, to, days, text in notices:
                try:
                    status, _body = post_text(to, text, allow_farms=True)
                except WhapiConfigError:
                    raise
                except Exception:
                    log.exception("whapi %s failed for farm %s", kind, farm.farm_id)
                    failed = True
                    continue
                if not accepted(status):
                    log.error("whapi status %s for %s farm %s", status, kind, farm.farm_id)
                    failed = True
                    continue
                for day in days:
                    insert_notice(conn, farm_id=farm.farm_id, day=day, kind=kind, to=to, message=text, sent_at=now)
                conn.commit()
                log.info("%s farm %s days=%s", kind, farm.farm_id, [d.isoformat() for d in days])
        return 1 if failed else 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def execute_trial() -> int:
    """One live message to the trial group. Does not read the farm groups."""
    now = _now()
    conn = connect()
    try:
        ensure_schema(conn)
        alert = load_alert(conn)
        if alert is None:
            log.error("intranet.alerta row alerta-tarjas-registro is missing")
            return 1
        group_id = alert["grupo_prueba_id"]
        farms = load_farms(conn)
        farm_name = next((row.get("nombre") or "" for row in farms if row.get("nombre")), "el campo")
        blocked = load_group_ids(conn)
        body = render_message(alert.get("mensaje"), farm_name, now.date() - timedelta(days=1))

        def send(to: str, text: str):
            return post_text(to, text, allow_farms=False, blocked=blocked)

        try:
            result = dispatch_trial(group_id, now.date(), send, body=body, blocked=blocked)
        except ValueError:
            log.error("trial send refused the configured group")
            return 1
        except WhapiConfigError:
            raise
        except Exception:
            log.exception("trial whapi failed")
            return 1

        sent = bool(result["sent"])
        printed = redact(result["response"] or "")
        if len(printed) > 2000:
            printed = printed[:2000] + "...[truncated]"
        print(f"message={result['body']}")
        print(f"status={result['status']}")
        print(f"body={printed}")
        insert_send(
            conn,
            alert_id=alert["id"],
            farm_id="prueba",
            reviewed_on=now.date(),
            sent=sent,
            reason=result["reason"],
            group_id=result["to"],
            message=result["body"],
            reviewed_at=now,
            sent_at=now if sent else None,
        )
        conn.commit()
        return int(result["exit"])
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
