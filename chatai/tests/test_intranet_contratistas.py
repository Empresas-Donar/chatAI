"""Intranet contractor master: additive schema, apps stay unlinked."""

import os
import sys

import psycopg2
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"), interpolate=False)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from auth import _SESSION_COOKIE, _signer  # noqa: E402
from main import app  # noqa: E402


def _connect():
    return psycopg2.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", 5432)),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        connect_timeout=20,
    )


@pytest.fixture
def cur():
    conn = _connect()
    conn.autocommit = False
    cursor = conn.cursor()
    try:
        yield cursor
        conn.rollback()
    finally:
        cursor.close()
        conn.close()


def test_link_column_is_nullable_text_without_fk(cur):
    cur.execute("""
        SELECT table_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'appsheet'
          AND column_name = 'id_intranet_contratistas'
          AND table_name IN ('tarjas_contratistas', 'cosecha_zuniga_contratistas')
        ORDER BY table_name
    """)
    assert cur.fetchall() == [
        ("cosecha_zuniga_contratistas", "text", "YES"),
        ("tarjas_contratistas", "text", "YES"),
    ]
    cur.execute("""
        SELECT COUNT(*)
        FROM pg_constraint
        WHERE contype = 'f'
          AND conname IN (
            'tarjas_contratistas_id_intranet_fk',
            'cosecha_zuniga_contratistas_id_intranet_fk'
          )
    """)
    assert cur.fetchone()[0] == 0


def test_known_names_are_linked_and_cuadrillas_column_is_untouched(cur):
    cur.execute("""
        SELECT attnum, attname
        FROM pg_attribute
        WHERE attrelid = 'appsheet.cosecha_zuniga_contratistas'::regclass
          AND attname IN ('cuadrillas', 'id_intranet_contratistas')
          AND NOT attisdropped
        ORDER BY attnum
    """)
    names = [name for _, name in cur.fetchall()]
    assert names.index("cuadrillas") < names.index("id_intranet_contratistas")

    cur.execute("""
        SELECT z.contratistas, c.nombre
        FROM appsheet.cosecha_zuniga_contratistas z
        JOIN intranet.contratistas c ON c.id_intranet = z.id_intranet_contratistas
        ORDER BY z.contratistas
    """)
    linked = dict(cur.fetchall())
    assert linked["PLP"] == "SERVICIOS AGRICOLAS PLP SPA"
    assert linked["GUTIERREZ II"] == "SERVICIOS AGRICOLAS GUTIERREZ II SPA"

    cur.execute("""
        SELECT COUNT(*) FROM appsheet.tarjas_contratistas
        WHERE id_intranet_contratistas IS NULL
    """)
    assert cur.fetchone()[0] == 0


def test_contractor_company_is_saved_per_campo(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS intranet.contratista_empresa (
          id_intranet TEXT NOT NULL,
          id_campo    TEXT NOT NULL,
          company_id  INTEGER NOT NULL,
          updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
          PRIMARY KEY (id_intranet, id_campo)
        )
    """)
    cur.execute("""
        INSERT INTO intranet.contratistas (id_intranet, nombre, activo)
        VALUES ('test-empresa-campo', 'TEST CONTRATISTA EMPRESA', TRUE)
        ON CONFLICT (id_intranet) DO NOTHING
    """)
    cur.execute("""
        INSERT INTO intranet.contratista_empresa (id_intranet, id_campo, company_id)
        VALUES
          ('test-empresa-campo', '1', 2),
          ('test-empresa-campo', '2', 3)
        ON CONFLICT (id_intranet, id_campo) DO UPDATE
        SET company_id = EXCLUDED.company_id
    """)
    cur.execute("""
        SELECT id_campo, company_id
        FROM intranet.contratista_empresa
        WHERE id_intranet = 'test-empresa-campo'
        ORDER BY id_campo
    """)
    assert cur.fetchall() == [("1", 2), ("2", 3)]
    cur.connection.rollback()


def _login(client: TestClient) -> None:
    token = _signer().dumps("gestion@empresasdonar.cl")
    client.cookies.set(_SESSION_COOKIE, token)


def test_contractor_form_saves_donar_company_and_billing_uses_it():
    client = TestClient(app, follow_redirects=False)
    _login(client)
    listed = client.get("/api/contratistas")
    assert listed.status_code == 200, listed.text
    for item in listed.json()["contratistas"]:
        if item["nombre"] == "TEST CONTRATISTA EMPRESA":
            client.delete(f"/api/contratistas/{item['id_intranet']}")
    created = client.post("/api/contratistas", json={
        "nombre": "TEST CONTRATISTA EMPRESA",
        "empresas": [
            {"id_campo": "1", "company_id": 2},
            {"id_campo": "2", "company_id": 3},
        ],
    })
    assert created.status_code == 201, created.text
    contractor_id = created.json()["id_intranet"]
    try:
        listed = client.get("/api/contratistas")
        assert listed.status_code == 200
        row = next(
            item for item in listed.json()["contratistas"]
            if item["id_intranet"] == contractor_id
        )
        by_campo = {item["id_campo"]: item["company_id"] for item in row["empresas"]}
        assert by_campo == {"1": 2, "2": 3}

        billing = client.get("/api/odoo/facturacion/data", params={
            "contratista": "TEST CONTRATISTA EMPRESA",
            "empresa": "ISLA DE MAIPO",
            "fecha_inicio": "2026-12-09",
            "fecha_termino": "2026-12-15",
        })
        assert billing.status_code == 200
        assert billing.json()["legal_name"] == "Agricola Donar Dos SpA"

        talagante = client.get("/api/odoo/facturacion/data", params={
            "contratista": "TEST CONTRATISTA EMPRESA",
            "empresa": "TALAGANTE",
            "fecha_inicio": "2026-12-09",
            "fecha_termino": "2026-12-15",
        })
        assert talagante.status_code == 200
        assert talagante.json()["legal_name"] == "Agricola Donar Uno SpA"
    finally:
        deleted = client.delete(f"/api/contratistas/{contractor_id}")
        assert deleted.status_code == 200


def test_billing_pdf_can_choose_and_save_donar_company():
    client = TestClient(app, follow_redirects=False)
    _login(client)
    listed = client.get("/api/contratistas")
    assert listed.status_code == 200, listed.text
    for item in listed.json()["contratistas"]:
        if item["nombre"] == "TEST CONTRATISTA FACTURA":
            client.delete(f"/api/contratistas/{item['id_intranet']}")
    created = client.post("/api/contratistas", json={
        "nombre": "TEST CONTRATISTA FACTURA",
    })
    assert created.status_code == 201, created.text
    contractor_id = created.json()["id_intranet"]
    try:
        current = client.get("/api/odoo/facturacion/empresa", params={
            "contratista": "TEST CONTRATISTA FACTURA",
            "empresa": "ISLA DE MAIPO",
        })
        assert current.status_code == 200, current.text
        assert current.json()["configured"] is False
        assert current.json()["legal_name"] == "Agricola Donar Dos SpA"

        chosen = client.get("/api/odoo/facturacion/data", params={
            "contratista": "HERBI ML SPA",
            "empresa": "ISLA DE MAIPO",
            "fecha_inicio": "2026-12-09",
            "fecha_termino": "2026-12-15",
            "company_id": 2,
        })
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["legal_name"] == "Agricola Donar Uno SpA"

        purchase = client.get("/api/purchase-orders", params={
            "contratista": "HERBI ML SPA",
            "empresa": "ISLA DE MAIPO",
            "fecha_inicio": "2026-12-09",
            "fecha_termino": "2026-12-15",
            "company_id": 2,
        })
        assert purchase.status_code == 200, purchase.text
        assert purchase.json()["legal_name"] == "Agricola Donar Uno SpA"
        purchase_pdf = client.get("/api/purchase-orders/print-pdf", params={
            "contratista": "HERBI ML SPA",
            "empresa": "ISLA DE MAIPO",
            "fecha_inicio": "2026-12-09",
            "fecha_termino": "2026-12-15",
            "company_id": 2,
        })
        assert purchase_pdf.status_code == 200, purchase_pdf.text
        assert purchase_pdf.headers["content-type"].startswith("application/pdf")

        saved = client.put("/api/odoo/facturacion/empresa", json={
            "contratista": "TEST CONTRATISTA FACTURA",
            "empresa": "ISLA DE MAIPO",
            "company_id": 2,
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["legal_name"] == "Agricola Donar Uno SpA"
        assert saved.json()["configured"] is True

        again = client.get("/api/odoo/facturacion/empresa", params={
            "contratista": "TEST CONTRATISTA FACTURA",
            "empresa": "ISLA DE MAIPO",
        })
        assert again.status_code == 200
        assert again.json()["company_id"] == 2
        assert again.json()["configured"] is True

        outsider = TestClient(app, follow_redirects=False)
        outsider.cookies.set(_SESSION_COOKIE, _signer().dumps("lector@example.com"))
        denied = outsider.put("/api/odoo/facturacion/empresa", json={
            "contratista": "TEST CONTRATISTA FACTURA",
            "empresa": "ISLA DE MAIPO",
            "company_id": 3,
        })
        assert denied.status_code == 403
    finally:
        deleted = client.delete(f"/api/contratistas/{contractor_id}")
        assert deleted.status_code == 200


def test_delete_master_nulls_link_and_keeps_the_app_row(cur):
    cur.execute("""
        SELECT id_contratista, contratistas, cuadrillas, id_intranet_contratistas
        FROM appsheet.cosecha_zuniga_contratistas
        WHERE contratistas = 'PLP'
    """)
    local_id, nombre, cuadrillas, link = cur.fetchone()
    assert link

    cur.execute("DELETE FROM intranet.contratistas WHERE id_intranet = %s", (link,))
    cur.execute("""
        SELECT contratistas, cuadrillas, id_intranet_contratistas
        FROM appsheet.cosecha_zuniga_contratistas
        WHERE id_contratista = %s
    """, (local_id,))
    kept = cur.fetchone()
    assert kept == (nombre, cuadrillas, None)
    cur.connection.rollback()
