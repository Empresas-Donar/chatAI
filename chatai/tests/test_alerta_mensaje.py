"""Rules for the tarjas alert message. No database and no WhatsApp."""

import sys
from datetime import date
from pathlib import Path

import pytest
from dotenv import load_dotenv
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=True)

from controllers.config.alertas_controller import _FARM_GROUP_IDS
from controllers.config.alertas_controller import _template_text
from controllers.config.alertas_controller import _trial_destination
from controllers.config.alertas_controller import _render


def test_render_fills_fecha_and_campo():
    text = _render("Ayer {fecha} no hay tarjas en {campo}.", "Talagante", date(2026, 12, 3))
    assert text == "Ayer jueves 3 de diciembre de 2026 no hay tarjas en Talagante."


def test_render_uses_the_default_when_blank():
    text = _render("  ", "Zuñiga", date(2026, 12, 2))
    assert "2 de diciembre de 2026" in text
    assert "Zuñiga" in text


def test_template_text_rejects_text_without_the_tokens():
    with pytest.raises(HTTPException) as raised:
        _template_text("Hay que registrar la tarja")
    assert raised.value.status_code == 422


def test_template_text_keeps_a_template_with_both_tokens():
    saved = _template_text("  Ayer {fecha} falta {campo}.  ")
    assert saved == "Ayer {fecha} falta {campo}."


def test_trial_refuses_a_farm_group_and_accepts_another():
    farm = next(iter(_FARM_GROUP_IDS))
    with pytest.raises(HTTPException):
        _trial_destination(farm, set())
    fresh = "120363000000000099@g.us"
    assert _trial_destination(fresh, set()) == fresh
    with pytest.raises(HTTPException):
        _trial_destination(fresh, {fresh})
