"""
test_despacho_intranet.py
-------------------------
Intranet despacho v2 pages and catalog APIs.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env", override=True)

from auth import _SESSION_COOKIE, _signer  # noqa: E402
from main import app  # noqa: E402
from services.despacho_v2 import _is_harvest_cc, parse_iso_date  # noqa: E402


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def _login(client: TestClient) -> None:
    token = _signer().dumps("gestion@empresasdonar.cl")
    client.cookies.set(_SESSION_COOKIE, token)


def test_harvest_cc_keeps_sale_centers_and_skips_seedbeds():
    assert _is_harvest_cc("MT-25/26 PIM.ROJO", "585")
    assert _is_harvest_cc("MT PIM.ROJO TEMP 26-27", "616")
    assert _is_harvest_cc("BUNCHING ALMÁCIGO 2026-2027", "639")
    assert _is_harvest_cc("1.3 LECHUGA ESCAROLA", "581")
    assert not _is_harvest_cc("BUNCHING SEMILLERO 2026-2027", "615")
    assert not _is_harvest_cc("Proyecto Pimentones", "K0133")


def test_parse_iso_date_rejects_display_format():
    assert parse_iso_date("2026-12-20").isoformat() == "2026-12-20"
    try:
        parse_iso_date("20/12/2026")
    except ValueError:
        return
    raise AssertionError("display dates must be rejected")


def test_catalog_apis_return_live_rows(client):
    _login(client)
    productos = client.get("/api/despacho/v2/productos")
    assert productos.status_code == 200
    rows = productos.json()["productos"]
    assert len(rows) >= 69
    assert any(row["nombre"].startswith("581-LECHUGA") for row in rows)

    choferes = client.get("/api/despacho/v2/choferes")
    assert choferes.status_code == 200
    assert len(choferes.json()["choferes"]) >= 24

    vehiculos = client.get("/api/despacho/v2/vehiculos")
    assert vehiculos.status_code == 200
    assert len(vehiculos.json()["vehiculos"]) >= 31

    precios = client.get("/api/despacho/v2/precios")
    assert precios.status_code == 200
    payload = precios.json()
    assert payload["productos"]
    assert payload["calidades"]
    assert payload["formas"]


def test_create_prices_for_several_products_and_clients(client):
    _login(client)
    catalog = client.get("/api/despacho/v2/precios").json()
    productos = [row["producto_id"] for row in catalog["productos"][:2]]
    clientes = [row["cliente_id"] for row in catalog["clientes"][:2]]
    created = client.post(
        "/api/despacho/v2/precios",
        json={
            "producto_ids": productos,
            "cliente_ids": ["", clientes[0], clientes[1]],
            "calidad_id": catalog["calidades"][0]["calidad_id"],
            "forma_venta_id": catalog["formas"][0]["forma_venta_id"],
            "precio": 1111,
            "fecha": "2099-01-01",
        },
    )
    assert created.status_code == 200
    ids = created.json()["precio_ids"]
    assert len(ids) == 6
    try:
        rows = client.get("/api/despacho/v2/precios").json()["precios"]
        matched = [row for row in rows if row["precio_id"] in ids]
        assert len(matched) == 6
        assert {row["producto_id"] for row in matched} == set(productos)
    finally:
        for precio_id in ids:
            client.delete("/api/despacho/v2/precios/" + precio_id)


def test_registros_include_today_dispatch(client):
    _login(client)
    response = client.get("/api/despacho/v2/registros?from=2026-12-01&to=2026-12-31")
    assert response.status_code == 200
    rows = response.json()["registros"]
    assert rows
    detail = client.get("/api/despacho/v2/registros/" + rows[0]["despacho_id"])
    assert detail.status_code == 200
    body = detail.json()
    assert body["pedidos"]
    assert body["campo"]

    export = client.get("/api/despacho/v2/registros/" + rows[0]["despacho_id"] + "/odoo")
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]
    text = export.content.decode("utf-8-sig")
    assert "partner_id" in text
    assert "order_line/product_id" in text
    assert "Donar uno" in text
    assert "733" in text or "735" in text


def test_catalog_writes_require_utilities(client):
    outsider = TestClient(app, follow_redirects=False)
    outsider.cookies.set(_SESSION_COOKIE, _signer().dumps("lector@example.com"))
    created = outsider.post(
        "/api/despacho/v2/precios",
        json={
            "producto_ids": ["x"],
            "cliente_ids": [""],
            "calidad_id": "x",
            "forma_venta_id": "x",
            "precio": 1,
            "fecha": "2099-01-01",
        },
    )
    assert created.status_code == 403
    synced = outsider.post("/api/despacho/v2/productos/sync")
    assert synced.status_code == 403
    deleted = outsider.delete("/api/despacho/v2/choferes/missing")
    assert deleted.status_code == 403
