"""Daily job: yesterday's labor PDF per contractor to each farm group.

Cloud Scheduler calls it every half hour. It sends only when the saved
time falls inside this half hour, and only what the history does not hold.
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("alerta_labores_diario")
SANTIAGO = ZoneInfo("America/Santiago")
_JOB_SQL = (
    "05_alerta_tarjas.sql",
    "06_alerta_mensaje.sql",
    "07_alerta_envio_unico.sql",
    "08_alerta_campos.sql",
    "12_alerta_labores_diario.sql",
)


def _prepare_path() -> None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        backend = parent / "chatai" / "backend"
        if (backend / "services" / "labor_daily_report.py").is_file():
            for path in (str(backend), str(parent)):
                if path not in sys.path:
                    sys.path.insert(0, path)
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
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    here = Path(__file__).resolve()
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
    return psycopg2.connect(host=host, port=int(os.environ.get("DB_PORT", "5432")), **kwargs)


def _ensure_job_schema(conn) -> None:
    paths = _schema_files()
    if not paths:
        log.error("intranet SQL is not on the image")
        return
    with conn.cursor() as cur:
        for path in paths:
            cur.execute(path.read_text(encoding="utf-8"))
    conn.commit()


def execute_run(now: datetime | None = None) -> int:
    _prepare_path()
    from services.contractor_report_alert import parse_hhmm
    from services.labor_daily_delivery import send_day
    from services.labor_daily_report import due
    from services.labor_daily_report import report_day
    from services.labor_daily_store import load_settings

    now = now or datetime.now(SANTIAGO)
    conn = connect()
    try:
        _ensure_job_schema(conn)
        settings = load_settings(conn)
        if settings is None:
            log.error("alerta-labores-diario is not seeded")
            return 1
        if not settings["active"]:
            log.info("daily labor report is off")
            return 0
        stored = parse_hhmm(settings["send_time"] or "11:30")
        if not due(now.time(), stored):
            log.info("not due: now %s, saved %s", now.strftime("%H:%M"), settings["send_time"])
            return 0
        day = report_day(now.date())
        results = send_day(conn, day, settings["message"], now)
        conn.commit()
        failed = False
        for result in results:
            log.info(
                "farm %s status=%s sent=%s",
                result["farm_id"],
                result["status"],
                len(result["sent"]),
            )
            failed = failed or result["status"] == "error"
        return 1 if failed else 0
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    if args != ["run"]:
        print("usage: python -m alerta_labores_diario run", file=sys.stderr)
        return 2
    try:
        return execute_run()
    except Exception:
        log.exception("daily labor report failed")
        return 1
