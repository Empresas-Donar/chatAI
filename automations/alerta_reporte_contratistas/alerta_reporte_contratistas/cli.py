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


def execute_run() -> int:
    log.info("weekly contractor alert retired; liquidaciones sends this package")
    return 0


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
