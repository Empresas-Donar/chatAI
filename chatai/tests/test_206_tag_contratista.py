"""{contratista} tag in the saved alert text (issue #206). No database and no Whapi."""

import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from controllers import alertas_controller as ctrl  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DAY = date(2026, 12, 10)
TAGGED = "Alerta tarjas registro. El {fecha} en {campo} no hay tarjas de:\n{contratista}"


def test_lines_match_the_job_rule():
    sys.path.insert(0, str(ROOT / "automations" / "alerta_tarjas"))
    from alerta_tarjas.decision import PaymentRow, contractor_list

    day = [("AGRO CYG", "Trato", "Ana"), ("KONTROLAG", "Tractorista", "Luis Soto")]
    recent = [
        ("agro cyg", "Trato", "Otro"),
        ("LOS ROBLES", "Al día", "Pedro"),
        ("KONTROLAG", "Tractorista", "Pedro Rojas"),
        ("", "tractorista ", "pedro rojas"),
    ]
    expected = contractor_list([PaymentRow(*r) for r in day], [PaymentRow(*r) for r in recent])
    assert ctrl._contractor_lines(day, recent) == expected == "• LOS ROBLES\n• Pedro Rojas (tractorista)"


def test_render_replaces_every_tag():
    text = ctrl._render(TAGGED, "Zúñiga", DAY, "• LOS ROBLES")
    assert text == (
        "Alerta tarjas registro. El jueves 10 de diciembre de 2026 en Zúñiga no hay tarjas de:\n"
        "• LOS ROBLES"
    )
    assert ctrl._render("Ayer {fecha} en {campo}.", "Zúñiga", DAY) == "Ayer jueves 10 de diciembre de 2026 en Zúñiga."


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params=None):
        assert "appsheet.tarjas_pagos" in sql
        assert params == (date(2026, 12, 7), DAY)

    def fetchall(self):
        return self.rows


def test_preview_and_trial_text_per_farm():
    rows = [
        ("ZUNIGA", DAY, "AGRO CYG", "Trato", "Ana"),
        ("ZUNIGA", date(2026, 12, 9), "LOS ROBLES", "Trato", "Pedro"),
        ("ISLA DE MAIPO", DAY, "AGRO CYG", "Trato", "Ana"),
        ("ISLA DE MAIPO", date(2026, 12, 8), "AGRO CYG", "Trato", "Ana"),
    ]
    out = ctrl._contractor_text(FakeCursor(rows), ["Zúñiga", "Isla de Maipo", "Talagante"], DAY)
    assert out["Zúñiga"] == "• LOS ROBLES"
    assert out["Isla de Maipo"].startswith("• (nadie falta")
    assert out["Talagante"] == "• Todo el campo"


def test_no_switch_or_column_left():
    for path in list((ROOT / "chatai" / "backend").rglob("*.py")) + list(
        (ROOT / "automations" / "alerta_tarjas").rglob("*.py")
    ):
        assert "\"por_contratista\"" not in path.read_text(encoding="utf-8"), path
    assert not (ROOT / "sql" / "intranet" / "10_alerta_tarjas_contratista.sql").exists()


def test_switch_only_edits_the_saved_text():
    js = (ROOT / "chatai" / "frontend" / "static" / "alertas.js").read_text(encoding="utf-8")
    html = (ROOT / "chatai" / "frontend" / "templates" / "alertas.html").read_text(encoding="utf-8")
    assert 'id="al-contratista"' in html
    assert "CONTRACTOR_TAG = '{contratista}'" in js
    # The PATCH body stays activo + mensaje: the switch has no column of its own.
    assert "body: JSON.stringify({ activo: activo.checked, mensaje: templateEl.value })" in js
