"""
test_hub.py
-----------
Post-login hub, module landings, and login redirects.
"""

import sys
from pathlib import Path

import pytest
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env", override=True)

from auth import _SESSION_COOKIE, _signer, set_session  # noqa: E402
from main import app  # noqa: E402


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def _login(client: TestClient, email: str = "gestion@empresasdonar.cl") -> None:
    token = _signer().dumps(email)
    client.cookies.set(_SESSION_COOKIE, token)


def test_root_unauthenticated_redirects_to_login(client):
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login")


def test_root_renders_hub(client):
    _login(client)
    response = client.get("/")
    assert response.status_code == 200
    body = response.text
    assert "¿Qué quieres ver?" in body
    assert 'href="/tarjas"' in body
    assert 'href="/despacho"' in body
    assert 'href="/sensores"' in body
    assert "En construcción" in body
    assert "Chat IA" in body
    assert "Catálogo de Reportes" not in body
    assert "Utilidades" not in body


def test_hub_shows_config_for_donar_email(client):
    _login(client, "gestion@empresasdonar.cl")
    response = client.get("/")
    assert response.status_code == 200
    assert 'href="/configuracion"' in response.text
    assert "Configuración" in response.text


def test_tarjas_landing_lists_reports(client):
    _login(client)
    response = client.get("/tarjas")
    assert response.status_code == 200
    body = response.text
    assert "Reportes de Tarjas" in body
    assert 'href="/tarjas/detalle"' in body
    assert 'href="/cosecha/detalle"' in body
    assert 'href="/odoo/tarjas"' in body
    assert 'href="/dashboard"' in body
    assert 'href="/reportes"' in body
    assert 'id="global-filter-bar"' not in body


def test_sensors_landing(client):
    _login(client)
    response = client.get("/sensores")
    assert response.status_code == 200
    assert 'href="/sensors"' in response.text
    assert 'href="/sensors/status"' in response.text


def test_config_landing(client):
    _login(client)
    response = client.get("/configuracion")
    assert response.status_code == 200
    body = response.text
    assert "Configuración" in body
    assert 'href="/utilidades/roles"' in body
    assert 'href="/migrador"' in body
    assert "Utilidades" not in body


def test_despacho_construction_page(client):
    _login(client)
    response = client.get("/despacho")
    assert response.status_code == 200
    assert "En construcción" in response.text
    assert 'id="global-filter-bar"' not in response.text


def test_existing_tarjas_report_keeps_filters(client):
    _login(client)
    response = client.get("/tarjas/detalle")
    assert response.status_code == 200
    assert 'id="global-filter-bar"' in response.text
    assert "Inicio" in response.text


def test_existing_despacho_bookmark_still_works(client):
    _login(client)
    response = client.get("/despacho/resumen")
    assert response.status_code == 200
    assert 'id="global-filter-bar"' in response.text


def test_login_page_redirects_home_when_authenticated(client):
    _login(client)
    response = client.get("/login")
    assert response.status_code == 302
    assert response.headers["location"] == "/"


def test_google_success_redirects_to_hub():
    source = (
        Path(__file__).parent.parent
        / "backend"
        / "controllers"
        / "google_auth_controller.py"
    )
    text = source.read_text(encoding="utf-8")
    assert 'RedirectResponse(url="/", status_code=302)' in text
    assert 'RedirectResponse(url="/chat"' not in text


def test_set_session_helper_still_signs_cookie():
    response = RedirectResponse(url="/", status_code=302)
    set_session(response, "gestion@empresasdonar.cl")
    assert _SESSION_COOKIE in response.headers.get("set-cookie", "")
