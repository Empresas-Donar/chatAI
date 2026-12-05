"""run is the 08:00 cron. trial sends one message to the failure group."""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from psycopg2 import errors as pg_errors

from alerta_tarjas.decision import Campo
from alerta_tarjas.decision import WEEKDAYS
from alerta_tarjas.decision import accepted
from alerta_tarjas.decision import dispatch_trial
from alerta_tarjas.decision import plan
from alerta_tarjas.decision import fold_name
from alerta_tarjas.decision import render_message
from alerta_tarjas.state import already_noted
from alerta_tarjas.state import already_sent
from alerta_tarjas.state import connect
from alerta_tarjas.state import ensure_schema
from alerta_tarjas.state import insert_envio
from alerta_tarjas.state import load_alerta
from alerta_tarjas.state import load_alertas
from alerta_tarjas.state import load_campos
from alerta_tarjas.state import load_group_ids
from alerta_tarjas.state import lock_envio
from alerta_tarjas.state import tarjas_names
from alerta_tarjas.whapi import WhapiConfigError
from alerta_tarjas.whapi import post_text
from alerta_tarjas.whapi import redact

log = logging.getLogger("alerta_tarjas")
SANTIAGO = ZoneInfo("America/Santiago")


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    if args not in (["run"], ["trial"], ["prueba"]):
        print("usage: python -m alerta_tarjas run|trial", file=sys.stderr)
        return 2
    try:
        if args[0] in ("trial", "prueba"):
            return execute_trial()
        return execute_run()
    except WhapiConfigError as exc:
        log.error("%s", exc)
        return 1
    except Exception:
        log.exception("alerta tarjas failed")
        return 1


def _now() -> datetime:
    return datetime.now(SANTIAGO)


def _campos(rows: list[dict]) -> list[Campo]:
    campos = []
    for row in rows:
        dias = {day: bool(row[day]) for day in WEEKDAYS}
        nombre = row.get("nombre") or ""
        campos.append(
            Campo(
                id_campo=str(row["id_campo"]),
                nombre=nombre,
                id_grupo_whapi=row.get("id_grupo_whapi"),
                activo=bool(row["activo"]),
                dias=dias,
            )
        )
    return campos


def execute_run() -> int:
    now = _now()
    yesterday = now.date() - timedelta(days=1)
    conn = connect()
    try:
        ensure_schema(conn)
        alertas = load_alertas(conn)
        if not alertas:
            log.error("intranet.alerta has no rows")
            return 1
        active = [
            row
            for row in alertas
            if row["activo"] and str(row["id"]).startswith("alerta-tarjas")
        ]
        if not active:
            log.info("alerta inactive")
            return 0
        names = tarjas_names(conn, yesterday)
        failed = False
        for alerta in active:
            alerta_id = alerta["id"]
            actions = plan(
                _campos(load_campos(conn, alerta_id)),
                yesterday=yesterday,
                alerta_activa=True,
                has_tarjas=lambda nombre, day, found=names: fold_name(nombre) in found,
                already_sent=lambda id_campo, day, alerta_id=alerta_id: already_sent(
                    conn, alerta_id, id_campo, day
                ),
                template=alerta.get("mensaje"),
            )
            if _record(conn, alerta_id, actions, yesterday, now):
                failed = True
        return 1 if failed else 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _record(conn, alerta_id: str, actions, yesterday, now) -> bool:
    """Write one alert's actions. True when a WhatsApp send failed."""
    failed = False
    quiet = {"dia_apagado", "con_registro", "sin_grupo"}
    for action in actions:
        if not action.record:
            log.info("farm %s already sent for %s", action.id_campo, yesterday.isoformat())
            continue
        lock_envio(conn, alerta_id, action.id_campo, yesterday)
        if already_sent(conn, alerta_id, action.id_campo, yesterday):
            conn.commit()
            log.info("farm %s already sent for %s", action.id_campo, yesterday.isoformat())
            continue
        if action.motivo in quiet and already_noted(
            conn, alerta_id, action.id_campo, yesterday, action.motivo or ""
        ):
            conn.commit()
            continue
        motivo = action.motivo
        enviado = False
        enviado_en = None
        message = action.message
        grupo = action.group_id if action.send else None
        if action.send:
            try:
                status, _body = post_text(action.group_id or "", action.message or "", allow_farms=True)
            except WhapiConfigError:
                raise
            except Exception:
                log.exception("whapi failed for farm %s", action.id_campo)
                motivo = "error"
                failed = True
            else:
                if accepted(status):
                    enviado = True
                    motivo = "enviado"
                    enviado_en = now
                else:
                    log.error("whapi status %s for farm %s", status, action.id_campo)
                    motivo = "error"
                    failed = True
        try:
            insert_envio(
                conn,
                alerta_id=alerta_id,
                id_campo=action.id_campo,
                fecha_revisada=yesterday,
                enviado=enviado,
                motivo=motivo or "error",
                id_grupo_whapi=grupo if action.send else action.group_id,
                message=message if action.send else None,
                revisado_en=now,
                enviado_en=enviado_en,
            )
            conn.commit()
        except pg_errors.UniqueViolation:
            conn.rollback()
            log.info("farm %s send already recorded for %s", action.id_campo, yesterday.isoformat())
            continue
        log.info("%s farm %s reason=%s", alerta_id, action.id_campo, motivo)
    return failed


def execute_trial() -> int:
    """One live message to the trial group. Does not read the farm groups."""
    now = _now()
    conn = connect()
    try:
        ensure_schema(conn)
        alerta = load_alerta(conn)
        if alerta is None:
            log.error("intranet.alerta row alerta-tarjas-registro is missing")
            return 1
        group_id = alerta["grupo_prueba_id"]
        campos = load_campos(conn)
        nombre = next((row.get("nombre") or "" for row in campos if row.get("nombre")), "el campo")
        blocked = load_group_ids(conn)
        body = render_message(alerta.get("mensaje"), nombre, now.date() - timedelta(days=1))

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

        enviado = bool(result["enviado"])
        printed = redact(result["response"] or "")
        if len(printed) > 2000:
            printed = printed[:2000] + "...[truncated]"
        print(f"message={result['body']}")
        print(f"status={result['status']}")
        print(f"body={printed}")
        insert_envio(
            conn,
            alerta_id=alerta["id"],
            id_campo="prueba",
            fecha_revisada=now.date(),
            enviado=enviado,
            motivo=result["motivo"],
            id_grupo_whapi=result["to"],
            message=result["body"],
            revisado_en=now,
            enviado_en=now if enviado else None,
        )
        conn.commit()
        return int(result["exit"])
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
