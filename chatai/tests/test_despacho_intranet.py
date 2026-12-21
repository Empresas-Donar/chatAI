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
    assert all("activo" in row for row in rows)
    assert all(isinstance(row["activo"], bool) for row in rows)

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
    assert all("activo" in row for row in payload["productos"])
    assert payload["calidades"]
    assert payload["formas"]


def test_create_prices_for_several_products_and_clients(client):
    _login(client)
    catalog = client.get("/api/despacho/v2/precios").json()
    productos = [row["producto_id"] for row in catalog["productos"] if row.get("activo") is not False][:2]
    assert len(productos) == 2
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
    toggled = outsider.patch(
        "/api/despacho/v2/productos/missing",
        json={"activo": False},
    )
    assert toggled.status_code == 403
    batched = outsider.patch(
        "/api/despacho/v2/productos",
        json={"producto_ids": ["missing"], "activo": False},
    )
    assert batched.status_code == 403


def _restore_product(client: TestClient, producto_id: str) -> None:
    client.patch(
        "/api/despacho/v2/productos/" + producto_id,
        json={"activo": True},
    )


def test_toggle_product_active_keeps_intranet_row(client):
    _login(client)
    rows = client.get("/api/despacho/v2/productos").json()["productos"]
    target = next(row for row in rows if row["nombre"].startswith("581-LECHUGA"))
    producto_id = target["producto_id"]
    try:
        deactivated = client.patch(
            "/api/despacho/v2/productos/" + producto_id,
            json={"activo": False},
        )
        assert deactivated.status_code == 200
        assert deactivated.json()["activo"] is False
        listed = client.get("/api/despacho/v2/productos").json()["productos"]
        match = next(row for row in listed if row["producto_id"] == producto_id)
        assert match["activo"] is False
        assert match["nombre"] == target["nombre"]

        from db import get_connection

        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM appsheet.despacho_v2_productos
                    WHERE producto_id = %s AND activo = TRUE
                    """,
                    (producto_id,),
                )
                assert cur.fetchone()[0] == 0
                cur.execute(
                    """
                    UPDATE appsheet.despacho_v2_productos
                    SET odoo_data = odoo_data
                    WHERE producto_id = %s
                    """,
                    (producto_id,),
                )
                cur.execute(
                    "SELECT activo FROM appsheet.despacho_v2_productos WHERE producto_id = %s",
                    (producto_id,),
                )
                assert cur.fetchone()[0] is False
            conn.commit()
        finally:
            conn.close()
    finally:
        _restore_product(client, producto_id)
        restored = client.get("/api/despacho/v2/productos").json()["productos"]
        assert next(row for row in restored if row["producto_id"] == producto_id)["activo"] is True


def test_batch_toggle_products_updates_every_marked_row(client):
    _login(client)
    rows = client.get("/api/despacho/v2/productos").json()["productos"]
    picked = [row["producto_id"] for row in rows[:2]]
    try:
        deactivated = client.patch(
            "/api/despacho/v2/productos",
            json={"producto_ids": picked, "activo": False},
        )
        assert deactivated.status_code == 200
        assert deactivated.json()["updated"] == 2
        listed = client.get("/api/despacho/v2/productos").json()["productos"]
        assert all(
            next(row for row in listed if row["producto_id"] == producto_id)["activo"] is False
            for producto_id in picked
        )
        activated = client.patch(
            "/api/despacho/v2/productos",
            json={"producto_ids": picked, "activo": True},
        )
        assert activated.status_code == 200
        restored = client.get("/api/despacho/v2/productos").json()["productos"]
        assert all(
            next(row for row in restored if row["producto_id"] == producto_id)["activo"] is True
            for producto_id in picked
        )
    finally:
        for producto_id in picked:
            _restore_product(client, producto_id)


def test_toggle_product_rejects_bad_payload(client):
    _login(client)
    rows = client.get("/api/despacho/v2/productos").json()["productos"]
    producto_id = rows[0]["producto_id"]
    missing = client.patch(
        "/api/despacho/v2/productos/" + producto_id,
        json={},
    )
    assert missing.status_code == 422
    invalid = client.patch(
        "/api/despacho/v2/productos/" + producto_id,
        json={"activo": "no"},
    )
    assert invalid.status_code == 422
    unknown = client.patch(
        "/api/despacho/v2/productos/missing-product",
        json={"activo": False},
    )
    assert unknown.status_code == 404


def test_inactive_product_stays_on_prices_and_dispatch_detail(client):
    _login(client)
    catalog = client.get("/api/despacho/v2/precios").json()
    producto = catalog["productos"][0]
    producto_id = producto["producto_id"]
    created = client.post(
        "/api/despacho/v2/precios",
        json={
            "producto_ids": [producto_id],
            "cliente_ids": [""],
            "calidad_id": catalog["calidades"][0]["calidad_id"],
            "forma_venta_id": catalog["formas"][0]["forma_venta_id"],
            "precio": 2222,
            "fecha": "2099-02-02",
        },
    )
    assert created.status_code == 200
    precio_id = created.json()["precio_ids"][0]
    try:
        deactivated = client.patch(
            "/api/despacho/v2/productos/" + producto_id,
            json={"activo": False},
        )
        assert deactivated.status_code == 200

        blocked = client.post(
            "/api/despacho/v2/precios",
            json={
                "producto_ids": [producto_id],
                "cliente_ids": [""],
                "calidad_id": catalog["calidades"][0]["calidad_id"],
                "forma_venta_id": catalog["formas"][0]["forma_venta_id"],
                "precio": 3333,
                "fecha": "2099-02-03",
            },
        )
        assert blocked.status_code == 422

        prices = client.get("/api/despacho/v2/precios").json()
        assert any(row["precio_id"] == precio_id for row in prices["precios"])
        listed = next(row for row in prices["productos"] if row["producto_id"] == producto_id)
        assert listed["activo"] is False

        registros = client.get("/api/despacho/v2/registros?from=2026-12-01&to=2026-12-31").json()["registros"]
        assert registros
        detail = None
        product_name = None
        for registro in registros:
            body = client.get("/api/despacho/v2/registros/" + registro["despacho_id"]).json()
            for pedido in body.get("pedidos") or []:
                for line in pedido.get("lineas") or []:
                    if line.get("producto"):
                        detail = body
                        product_name = line["producto"]
                        break
                if detail:
                    break
            if detail:
                break
        assert detail and product_name

        from db import get_connection

        conn = get_connection()
        used_id = None
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT lp.producto_id, pr.nombre
                    FROM appsheet.despacho_v2_despacho_productos lp
                    JOIN appsheet.despacho_v2_productos pr ON pr.producto_id = lp.producto_id
                    JOIN appsheet.despacho_v2_pedidos p ON p.pedido_id = lp.pedido_id
                    WHERE p.despacho_id = %s
                    LIMIT 1
                    """,
                    (detail["despacho_id"],),
                )
                used = cur.fetchone()
                used_id = used[0]
                used_name = used[1]
        finally:
            conn.close()

        if used_id != producto_id:
            client.patch(
                "/api/despacho/v2/productos/" + used_id,
                json={"activo": False},
            )
        try:
            again = client.get("/api/despacho/v2/registros/" + detail["despacho_id"]).json()
            names = [
                line.get("producto")
                for pedido in again.get("pedidos") or []
                for line in pedido.get("lineas") or []
            ]
            assert used_name in names
        finally:
            if used_id != producto_id:
                _restore_product(client, used_id)
    finally:
        _restore_product(client, producto_id)
        client.delete("/api/despacho/v2/precios/" + precio_id)
