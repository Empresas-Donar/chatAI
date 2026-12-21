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
    assert 'href="/tarjas/dashboard"' in body
    assert 'href="/despacho"' in body
    assert 'href="/sensores"' in body
    assert "En construcción" not in body
    assert "Chat IA" in body
    assert 'id="nav-module-select"' in body
    assert 'value="/tarjas/dashboard"' in body
    assert 'value="/despacho"' in body
    assert 'value="/sensores"' in body
    assert "Catálogo de Reportes" not in body
    assert "Utilidades" not in body


def test_hub_shows_config_for_donar_email(client):
    _login(client, "gestion@empresasdonar.cl")
    response = client.get("/")
    assert response.status_code == 200
    assert 'href="/configuracion"' in response.text
    assert 'value="/configuracion"' in response.text
    assert "Configuración" in response.text


def test_tarjas_home_redirects_to_dashboard(client):
    _login(client)
    response = client.get("/tarjas")
    assert response.status_code == 302
    assert response.headers["location"] == "/tarjas/dashboard"


def test_legacy_tarjas_pages_redirect_under_tarjas(client):
    _login(client)
    cases = {
        "/dashboard?fil-empresa=ISLA+DE+MAIPO": "/tarjas/dashboard?fil-empresa=ISLA+DE+MAIPO",
        "/reportes": "/tarjas/pdf",
        "/cosecha/detalle": "/tarjas/cosecha/detalle",
        "/cosecha/trazabilidad": "/tarjas/cosecha/trazabilidad",
        "/odoo/tarjas": "/tarjas/odoo/compra",
        "/odoo/tarjas-tractorista": "/tarjas/odoo/tractorista",
        "/odoo/facturacion": "/tarjas/odoo/facturacion",
    }
    for old, new in cases.items():
        response = client.get(old)
        assert response.status_code == 302, old
        assert response.headers["location"] == new, old


def test_tarjas_dashboard_page_lives_under_tarjas(client):
    _login(client)
    response = client.get("/tarjas/dashboard")
    assert response.status_code == 200
    assert 'href="/tarjas/dashboard"' in response.text
    assert 'id="global-filter-bar"' in response.text
    assert 'value="/tarjas/dashboard" selected' in response.text or 'value="/tarjas/dashboard"  selected' in response.text


def test_tarjas_landing_lists_reports(client):
    _login(client)
    response = client.get("/tarjas/reportes")
    assert response.status_code == 200
    body = response.text
    assert "Reportes de Tarjas" in body
    catalog = body.split('hub-page--module', 1)[1]
    assert 'href="/tarjas/detalle"' in catalog
    assert 'href="/tarjas/cosecha/detalle"' in catalog
    assert 'href="/tarjas/pdf"' in catalog
    assert "Reportes PDF" in catalog
    assert "<h2>Cierre</h2>" not in catalog
    assert "<h2>Odoo</h2>" not in catalog
    assert "<h2>Otros</h2>" not in catalog
    assert 'href="/tarjas/odoo/compra"' not in catalog
    assert 'href="/tarjas/liquidaciones"' not in catalog
    assert 'href="/tarjas/calendario"' not in catalog
    assert 'id="global-filter-bar"' not in body
    assert 'class="side-nav"' in body
    assert 'href="/tarjas/odoo/facturacion"' in body
    assert ">Liquidaciones<" in body
    assert ">Alertas<" in body
    assert ">Contratistas<" in body
    assert ">Calendario<" in body
    assert 'href="/utilidades/contratistas"' in body
    assert 'href="/tarjas/calendario"' in body
    assert 'href="/tarjas/reportes"' in body
    assert 'href="/tarjas/dashboard"' in body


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


def test_despacho_landing_lists_module_pages(client):
    _login(client)
    response = client.get("/despacho")
    assert response.status_code == 200
    body = response.text
    assert "En construcción" not in body
    assert 'href="/despacho/registros"' in body
    assert 'href="/despacho/productos"' in body
    assert 'href="/despacho/precios"' in body
    assert 'href="/despacho/choferes"' in body
    assert 'href="/despacho/vehiculos"' in body
    assert 'id="global-filter-bar"' not in body
    assert 'class="side-nav"' in body
    side = body.split('class="side-nav"', 1)[1].split("</aside>", 1)[0]
    assert ">Registros<" in side
    assert ">Precios<" in side
    assert ">Productos<" in side
    assert ">Choferes<" in side
    assert ">Vehículos<" in side


def test_existing_tarjas_report_keeps_filters(client):
    _login(client)
    response = client.get("/tarjas/detalle")
    assert response.status_code == 200
    assert 'id="global-filter-bar"' in response.text
    assert 'id="nav-module-select"' in response.text
    assert (
        'value="/tarjas/dashboard" selected' in response.text
        or 'value="/tarjas/dashboard"  selected' in response.text
    )
    assert 'class="side-nav"' in response.text
    assert 'href="/tarjas/reportes"' in response.text
    assert ">Reportes<" in response.text
    assert ">Liquidaciones<" in response.text
    assert ">Alertas<" in response.text
    assert ">Contratistas<" in response.text
    assert ">Calendario<" in response.text
    assert ">Odoo<" in response.text
    assert 'href="/tarjas/odoo/compra"' in response.text
    assert 'href="/utilidades/alertas"' in response.text
    assert 'href="/utilidades/contratistas"' in response.text
    assert 'href="/tarjas/calendario"' in response.text
    side = response.text.split('class="side-nav"', 1)[1].split("</aside>", 1)[0]
    assert "Detalle operacional" in side
    assert 'href="/tarjas/detalle"' in side
    assert 'href="/tarjas/general"' in side
    assert 'href="/tarjas/detalle-tractorista"' in side
    assert 'href="/tarjas/cosecha/detalle"' in side
    assert 'href="/tarjas/pdf"' in side
    assert 'side-nav-fold--reports" open' in side
    assert 'href="/tarjas/detalle" class="side-nav-link active"' in side


def test_field_records_do_not_open_the_reports_fold(client):
    _login(client)
    response = client.get("/tarjas/registros-campo")
    assert response.status_code == 200
    side = response.text.split('class="side-nav"', 1)[1].split("</aside>", 1)[0]
    assert 'side-nav-fold--reports" open' not in side
    assert 'href="/tarjas/detalle" class="side-nav-link active"' not in side


def test_main_registers_controllers_in_module_order():
    main = (Path(__file__).parent.parent / "backend" / "main.py").read_text(
        encoding="utf-8"
    )
    order = [
        "controllers.hub.hub_controller",
        "controllers.tarjas.dashboard_controller",
        "controllers.tarjas.liquidation_controller",
        "controllers.despacho.despacho_intranet_controller",
        "controllers.sensors.sensors_controller",
        "controllers.config.contratistas_controller",
        "controllers.chat.chat_controller",
    ]
    positions = [main.index(name) for name in order]
    assert positions == sorted(positions)


def test_alertas_stays_inside_tarjas(client):
    _login(client)
    response = client.get("/utilidades/alertas")
    assert response.status_code == 200
    body = response.text
    assert 'class="side-nav"' in body
    assert ">Alertas<" in body
    assert 'value="/tarjas/dashboard" selected' in body or 'value="/tarjas/dashboard"  selected' in body
    assert 'id="global-filter-bar"' not in body
    side = body.split('class="side-nav"', 1)[1].split("</aside>", 1)[0]
    assert 'href="/utilidades/alertas"' in side
    assert "side-nav-link active" in side


def test_calendario_stays_inside_tarjas(client):
    _login(client)
    response = client.get("/tarjas/calendario")
    assert response.status_code == 200
    body = response.text
    assert 'class="side-nav"' in body
    assert ">Calendario<" in body
    assert 'value="/tarjas/dashboard" selected' in body or 'value="/tarjas/dashboard"  selected' in body
    side = body.split('class="side-nav"', 1)[1].split("</aside>", 1)[0]
    assert 'href="/tarjas/calendario"' in side
    assert 'href="/tarjas/calendario" class="side-nav-link active"' in side
    assert 'href="/tarjas" class="side-nav-link active"' not in side


def test_contratistas_stays_inside_tarjas(client):
    _login(client)
    response = client.get("/utilidades/contratistas")
    assert response.status_code == 200
    body = response.text
    assert 'class="side-nav"' in body
    assert ">Contratistas<" in body
    assert 'value="/tarjas/dashboard" selected' in body or 'value="/tarjas/dashboard"  selected' in body
    assert 'id="global-filter-bar"' not in body
    assert "Facturar en" in body or 'id="ct-empresas"' in body
    assert 'id="ct-side"' in body
    assert "Nuevo contratista" in body
    side = body.split('class="side-nav"', 1)[1].split("</aside>", 1)[0]
    assert 'href="/utilidades/contratistas"' in side
    assert "side-nav-link active" in side


def test_existing_despacho_bookmark_still_works(client):
    _login(client)
    response = client.get("/despacho/resumen")
    assert response.status_code == 200
    assert 'id="global-filter-bar"' in response.text
    assert 'class="side-nav"' in response.text
    assert 'href="/despacho/registros"' in response.text


def test_despacho_intranet_pages_skip_global_filters(client):
    _login(client)
    for path in (
        "/despacho/registros",
        "/despacho/productos",
        "/despacho/precios",
        "/despacho/choferes",
        "/despacho/vehiculos",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        body = response.text
        assert 'id="global-filter-bar"' not in body
        assert 'class="side-nav"' in body
        assert 'value="/despacho" selected' in body or 'value="/despacho"  selected' in body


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
        / "auth"
        / "google_auth_controller.py"
    )
    text = source.read_text(encoding="utf-8")
    assert 'RedirectResponse(url="/", status_code=302)' in text
    assert 'RedirectResponse(url="/chat"' not in text


def test_set_session_helper_still_signs_cookie():
    response = RedirectResponse(url="/", status_code=302)
    set_session(response, "gestion@empresasdonar.cl")
    assert _SESSION_COOKIE in response.headers.get("set-cookie", "")
