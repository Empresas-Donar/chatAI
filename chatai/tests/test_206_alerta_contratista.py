"""Per contractor no-tarjas alert switch (issue #206). No database."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "sql" / "intranet" / "10_alerta_tarjas_contratista.sql"


def test_switch_is_off_by_default_and_touches_no_tarjas_table():
    text = SQL.read_text(encoding="utf-8")
    assert "por_contratista BOOLEAN NOT NULL DEFAULT FALSE" in text
    assert "appsheet." not in text


def test_schema_file_is_applied_by_app_and_job():
    for path in (
        ROOT / "chatai" / "backend" / "controllers" / "alertas_controller.py",
        ROOT / "automations" / "alerta_tarjas" / "alerta_tarjas" / "state.py",
        ROOT / "automations" / "alerta_tarjas" / "Dockerfile",
        ROOT / "chatai" / "Dockerfile",
    ):
        assert "10_alerta_tarjas_contratista.sql" in path.read_text(encoding="utf-8"), path


def test_no_daily_approval_left():
    for path in (ROOT / "chatai" / "backend").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "aprobacion_diaria" not in text, path
        assert "whapi/webhook" not in text, path
