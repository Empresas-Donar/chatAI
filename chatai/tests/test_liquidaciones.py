"""
test_liquidaciones.py
---------------------
Liquidation history, create flow, and digitador approval.
Does not send WhatsApp.
"""

import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env", override=True)

from auth import _SESSION_COOKIE, _signer  # noqa: E402
from db import get_connection  # noqa: E402
from main import app  # noqa: E402
from services.liquidation_store import delete_liquidation  # noqa: E402
from services.liquidation_store import ensure_schema  # noqa: E402
from services.liquidation_store import mark_sent  # noqa: E402

START = "2026-12-09"
END = "2026-12-15"


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def _login(client: TestClient) -> None:
    token = _signer().dumps("gestion@empresasdonar.cl")
    client.cookies.set(_SESSION_COOKIE, token)


def _cleanup(liquidation_id: str | None) -> None:
    if not liquidation_id:
        return
    conn = get_connection()
    try:
        ensure_schema(conn)
        delete_liquidation(conn, liquidation_id)
        conn.commit()
    finally:
        conn.close()


def test_liquidations_history_page(client):
    _login(client)
    response = client.get("/tarjas/liquidaciones")
    assert response.status_code == 200
    body = response.text
    assert "Liquidaciones" in body
    assert "Crear liquidación" in body
    assert "Cada semana es una línea" in body
    assert "qué falta aprobar" in body
    assert 'id="liq-history"' in body
    assert 'id="liq-confirm-phone"' in body
    assert "Así llega el mensaje" in body
    assert 'id="liq-preview-edit"' in body
    assert 'id="liq-send-state"' in body
    assert "Reporte semanal" not in body
    assert 'id="liq-delete"' in body
    assert "Vas a eliminar esta liquidación" in body
    assert 'id="global-filter-bar"' not in body
    assert ">Liquidaciones<" in body
    assert 'href="/tarjas/liquidaciones"' in body
    script = client.get("/static/liquidaciones.js")
    assert script.status_code == 200
    assert "Orden de facturación" in script.text
    assert "Orden de compra" in script.text
    assert "/api/odoo/facturacion/pdf?" in script.text
    assert "/api/odoo/facturacion/empresa" in script.text
    assert "/api/purchase-orders/print-pdf?" in script.text
    assert "/api/purchase-orders/odoo-export?" in script.text
    assert "Seleccionar todos" in script.text
    assert "liq-pick" in script.text
    assert "liq-send-selected" in script.text
    assert "liq-list-head" in script.text
    assert "liq-row--work" in script.text
    assert "Reenviar" in script.text
    assert "liq-more-btn" in script.text
    assert "Más acciones" in script.text
    assert "Eliminar liquidación" in script.text
    assert 'id="liq-preview-picks"' in body


def test_liquidation_create_page(client):
    _login(client)
    response = client.get("/tarjas/liquidaciones/nueva")
    assert response.status_code == 200
    body = response.text
    assert "Crear liquidación" in body
    assert 'id="liq-kind"' in body
    assert "Tarjas" in body
    assert "Tractoristas" in body
    assert 'id="liq-preview-body"' in body
    assert 'id="global-filter-bar"' not in body
    assert "currentWeekRange" in body or "global-filters.js" in body


def test_history_lists_one_liquidation_per_week(client):
    _login(client)
    created_id = None
    try:
        preview = client.get(
            "/api/tarjas/liquidaciones/contratistas",
            params={"start_date": START, "end_date": END, "kind": "tarjas"},
        )
        assert preview.status_code == 200
        existing_id = preview.json().get("existing_id")
        if not existing_id:
            created = client.post(
                "/api/tarjas/liquidaciones",
                json={"kind": "tarjas", "start_date": START, "end_date": END},
            )
            assert created.status_code == 200
            created_id = created.json()["id"]
        response = client.get("/api/tarjas/liquidaciones")
        assert response.status_code == 200
        liquidations = response.json()["liquidations"]
        assert liquidations
        first = liquidations[0]
        assert first["id"]
        assert first["start_date_ui"]
        assert first["contractor_count"] >= 1
        assert first["farm_count"] >= 1
        assert first["status_label"] in ("Borrador", "En proceso", "Terminado")
        assert "can_confirm" in first
        assert "contractor" not in first
        assert "contractors" not in first
        if first["status"] == "borrador":
            assert first["status_label"] == "Borrador"
            assert first["can_confirm"] is True
        week_id = existing_id or created_id or first["id"]
        detail = client.get(f"/api/tarjas/liquidaciones/{week_id}")
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["contractors"]
        assert payload["farm_count"] >= 1
        assert "open_count" in payload
        row = payload["contractors"][0]
        assert "can_approve_field" in row
        assert "can_approve_general" in row
        assert "can_preview" in row
        preview = client.get(
            f"/api/tarjas/liquidaciones/{week_id}/mensaje",
            params={"farm_id": row["farm_id"], "contractor": row["contractor"]},
        )
        assert preview.status_code == 200
        message = preview.json()
        assert message["message"]
        assert message["message_template"]
        assert "sent_ui" in row
        assert "send_count" in row
        assert "has_update" in row
        assert "send_total" in payload
        assert "update_count" in payload
        assert message["pdf_filename"].endswith(".pdf")
        assert row["contractor"] in message["pdf_filename"]
        assert message["pdf_url"].startswith("/api/tarjas/liquidaciones/")
        pdf = client.get(message["pdf_url"])
        assert pdf.status_code == 200
        assert pdf.content.startswith(b"%PDF")
        missing_phone = client.post(
            f"/api/tarjas/liquidaciones/{week_id}/enviar",
            json={
                "contractors": [
                    {
                        "farm_id": row["farm_id"],
                        "contractor": row["contractor"],
                    }
                ],
                "trial": True,
            },
        )
        assert missing_phone.status_code == 422
        bad_phone = client.post(
            f"/api/tarjas/liquidaciones/{week_id}/enviar",
            json={
                "contractors": [
                    {
                        "farm_id": row["farm_id"],
                        "contractor": row["contractor"],
                    }
                ],
                "trial": True,
                "phone": "123",
            },
        )
        assert bad_phone.status_code == 422
        long_message = client.post(
            f"/api/tarjas/liquidaciones/{week_id}/enviar",
            json={
                "contractors": [
                    {
                        "farm_id": row["farm_id"],
                        "contractor": row["contractor"],
                    }
                ],
                "trial": True,
                "phone": "56912345678",
                "message": "x" * 501,
            },
        )
        assert long_message.status_code == 422
    finally:
        _cleanup(created_id)


def test_preview_lists_contractors_with_tarjas(client):
    _login(client)
    response = client.get(
        "/api/tarjas/liquidaciones/contratistas",
        params={"start_date": START, "end_date": END, "kind": "tarjas"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["start_date_ui"] == "09/12/2026"
    assert data["end_date_ui"] == "15/12/2026"
    assert data["contractors"]
    names = {row["contractor"] for row in data["contractors"]}
    assert "HERBI" in names or any("HERBI" in name.upper() for name in names)
    for row in data["contractors"]:
        assert row["row_count"] > 0
        assert row["approved_count"] <= row["row_count"]


def test_create_approve_requires_send_then_history(client):
    _login(client)
    created_id = None
    try:
        preview = client.get(
            "/api/tarjas/liquidaciones/contratistas",
            params={"start_date": START, "end_date": END, "kind": "tarjas"},
        )
        assert preview.status_code == 200
        existing_id = preview.json().get("existing_id")
        created = client.post(
            "/api/tarjas/liquidaciones",
            json={"kind": "tarjas", "start_date": START, "end_date": END},
        )
        assert created.status_code == 200
        payload = created.json()
        created_id = (
            payload["id"] if payload.get("created") or not existing_id else None
        )
        if existing_id and not payload.get("created"):
            created_id = None
            pytest.skip("esa semana ya tiene una liquidación")
        contractor = payload["contractors"][0]
        assert contractor["status"] == "borrador"
        assert contractor["status_label"] == "Borrador"
        assert contractor["can_confirm"] is True
        assert contractor["can_send"] is False

        blocked_send = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/enviar",
            json={
                "contractors": [
                    {
                        "farm_id": contractor["farm_id"],
                        "contractor": contractor["contractor"],
                    }
                ]
            },
        )
        assert blocked_send.status_code == 409

        blocked = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/aprobar",
            json={
                "farm_id": contractor["farm_id"],
                "contractor": contractor["contractor"],
                "approved": True,
                "level": "campo",
            },
        )
        assert blocked.status_code == 409

        confirmed = client.post(f"/api/tarjas/liquidaciones/{payload['id']}/confirmar")
        assert confirmed.status_code == 200
        confirmed_row = next(
            item
            for item in confirmed.json()["contractors"]
            if item["contractor"] == contractor["contractor"]
            and item["farm_id"] == contractor["farm_id"]
        )
        assert confirmed_row["status"] == "pendiente"
        assert confirmed_row["can_send"] is True

        conn = get_connection()
        try:
            mark_sent(
                conn,
                payload["id"],
                [(contractor["farm_id"], contractor["contractor"])],
                datetime.now(),
            )
            conn.commit()
        finally:
            conn.close()

        blocked_general = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/aprobar",
            json={
                "farm_id": contractor["farm_id"],
                "contractor": contractor["contractor"],
                "approved": True,
                "level": "general",
            },
        )
        assert blocked_general.status_code == 409

        field = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/aprobar",
            json={
                "farm_id": contractor["farm_id"],
                "contractor": contractor["contractor"],
                "approved": True,
                "level": "campo",
            },
        )
        assert field.status_code == 200
        field_row = next(
            item
            for item in field.json()["contractors"]
            if item["contractor"] == contractor["contractor"]
            and item["farm_id"] == contractor["farm_id"]
        )
        assert field_row["status"] == "aprobado_campo"
        assert field_row["can_approve_general"] is True
        assert field_row["general_approved"] is False

        approved = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/aprobar",
            json={
                "farm_id": contractor["farm_id"],
                "contractor": contractor["contractor"],
                "approved": True,
                "level": "general",
            },
        )
        assert approved.status_code == 200
        row = next(
            item
            for item in approved.json()["contractors"]
            if item["contractor"] == contractor["contractor"]
            and item["farm_id"] == contractor["farm_id"]
        )
        assert row["status"] == "aprobado"
        assert row["status_label"] == "Aprobado"
        assert row["general_approved"] is True

        history = client.get("/api/tarjas/liquidaciones")
        assert history.status_code == 200
        liquidations = history.json()["liquidations"]
        match = next(item for item in liquidations if item["id"] == payload["id"])
        assert match["status"] in ("en_proceso", "aprobado")
        assert match["contractor_count"] >= 1

        detail = client.get(f"/tarjas/liquidaciones/{payload['id']}")
        assert detail.status_code == 200
        assert payload["id"] in detail.text
        assert 'id="liq-preview-edit"' in detail.text
        assert 'id="liq-send-state"' in detail.text
        assert 'id="liq-preview-picks"' in detail.text
        assert 'id="liq-orders"' in detail.text
        assert 'id="liq-orders-company"' in detail.text
        assert "Empresa Donar" in detail.text
        assert 'id="liq-odoo"' in detail.text
        assert "Descarga Odoo" in detail.text
        assert 'id="global-filter-bar"' not in detail.text
    finally:
        _cleanup(created_id)


def test_liquidation_writes_require_utilities():
    outsider = TestClient(app, follow_redirects=False)
    outsider.cookies.set(_SESSION_COOKIE, _signer().dumps("lector@example.com"))
    created = outsider.post(
        "/api/tarjas/liquidaciones",
        json={"kind": "tarjas", "start_date": START, "end_date": END},
    )
    assert created.status_code == 403
    sent = outsider.post(
        "/api/tarjas/liquidaciones/missing/enviar",
        json={"contractors": [{"farm_id": "1", "contractor": "X"}]},
    )
    assert sent.status_code == 403
    deleted = outsider.delete("/api/tarjas/liquidaciones/missing")
    assert deleted.status_code == 403


def test_failed_resend_marks_only_sends_changed_in_this_attempt():
    from controllers.tarjas.liquidation_controller import _newly_sent

    before = {("2", "HERBI"): ("old", "yesterday")}
    after = {("2", "HERBI"): ("old", "yesterday")}
    sendable = [{"farm_id": "2", "contractor": "HERBI"}]
    assert _newly_sent(before, after, sendable) == []

    after = {("2", "HERBI"): ("old", "today")}
    assert _newly_sent(before, after, sendable) == [("2", "HERBI")]


def test_mark_sent_allows_resend_without_changing_status():
    conn = get_connection()
    week_id = None
    farm_id = None
    contractor = None
    original = None
    saved = None
    try:
        ensure_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT "liquidacion_id", "id_campo", "contratista", "estado"
                FROM intranet.liquidacion_contratista
                WHERE "estado" IN ('pendiente', 'enviado', 'aprobado_campo', 'aprobado')
                ORDER BY "empresa", "contratista"
                LIMIT 1
                """
            )
            row = cur.fetchone()
        if row is None:
            pytest.skip("no hay liquidaciones")
        week_id, farm_id, contractor, original = row
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT "estado", "enviado_en", "envios", "huella",
                       "aprobado_campo_en", "aprobado_campo_por",
                       "aprobado_en", "aprobado_por"
                FROM intranet.liquidacion_contratista
                WHERE "liquidacion_id" = %s
                  AND "id_campo" = %s
                  AND "contratista" = %s
                """,
                (week_id, farm_id, contractor),
            )
            saved = cur.fetchone()
        first = mark_sent(conn, week_id, [(farm_id, contractor)], datetime.now())
        second = mark_sent(conn, week_id, [(farm_id, contractor)], datetime.now())
        conn.commit()
        assert first == 1
        assert second == 1
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT "estado", "envios"
                FROM intranet.liquidacion_contratista
                WHERE "liquidacion_id" = %s
                  AND "id_campo" = %s
                  AND "contratista" = %s
                """,
                (week_id, farm_id, contractor),
            )
            status, send_count = cur.fetchone()
        assert status in ("enviado", "aprobado_campo", "aprobado")
        assert send_count == int(saved[2] or 0) + 2
    finally:
        if week_id and saved:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE intranet.liquidacion_contratista
                    SET "estado" = %s,
                        "enviado_en" = %s,
                        "envios" = %s,
                        "huella" = %s,
                        "aprobado_campo_en" = %s,
                        "aprobado_campo_por" = %s,
                        "aprobado_en" = %s,
                        "aprobado_por" = %s
                    WHERE "liquidacion_id" = %s
                      AND "id_campo" = %s
                      AND "contratista" = %s
                    """,
                    (
                        saved[0],
                        saved[1],
                        saved[2],
                        saved[3],
                        saved[4],
                        saved[5],
                        saved[6],
                        saved[7],
                        week_id,
                        farm_id,
                        contractor,
                    ),
                )
            conn.commit()
        conn.close()


def test_delete_missing_liquidation(client):
    _login(client)
    response = client.delete("/api/tarjas/liquidaciones/no-existe")
    assert response.status_code == 404


def test_preview_lists_tractorista_contractors(client):
    _login(client)
    response = client.get(
        "/api/tarjas/liquidaciones/contratistas",
        params={
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
            "kind": "tractorista",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["kind"] == "tractorista"
    assert data["kind_label"] == "Tractoristas"
    assert data["start_date_ui"] == "01/11/2026"
    assert data["end_date_ui"] == "30/11/2026"
    assert data["contractors"]
    for row in data["contractors"]:
        assert row["row_count"] > 0


def test_create_tractorista_month_then_history(client):
    _login(client)
    created_id = None
    try:
        preview = client.get(
            "/api/tarjas/liquidaciones/contratistas",
            params={
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
                "kind": "tractorista",
            },
        )
        assert preview.status_code == 200
        existing_id = preview.json().get("existing_id")
        created = client.post(
            "/api/tarjas/liquidaciones",
            json={
                "kind": "tractorista",
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
            },
        )
        assert created.status_code == 200
        payload = created.json()
        created_id = (
            payload["id"] if payload.get("created") or not existing_id else None
        )
        if existing_id and not payload.get("created"):
            created_id = None
            pytest.skip("ese mes ya tiene una liquidación de tractoristas")
        assert payload["kind"] == "tractorista"
        assert payload["contractors"][0]["status"] == "borrador"
        history = client.get("/api/tarjas/liquidaciones")
        assert history.status_code == 200
        match = next(
            item
            for item in history.json()["liquidations"]
            if item["kind"] == "tractorista" and item["id"] == payload["id"]
        )
        assert match["kind_label"] == "Tractoristas"
        assert match["status"] == "borrador"
        assert match["status_label"] == "Borrador"
        assert match["can_confirm"] is True
        assert match["contractor_count"] >= 1
        assert match["farm_count"] >= 1
        contractor = payload["contractors"][0]
        blocked_send = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/enviar",
            json={
                "contractors": [
                    {
                        "farm_id": contractor["farm_id"],
                        "contractor": contractor["contractor"],
                    }
                ]
            },
        )
        assert blocked_send.status_code == 409
        confirmed = client.post(f"/api/tarjas/liquidaciones/{payload['id']}/confirmar")
        assert confirmed.status_code == 200
        assert confirmed.json()["contractors"][0]["status"] == "pendiente"

        conn = get_connection()
        try:
            mark_sent(
                conn,
                payload["id"],
                [(contractor["farm_id"], contractor["contractor"])],
                datetime.now(),
            )
            conn.commit()
        finally:
            conn.close()

        blocked_general = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/aprobar",
            json={
                "farm_id": contractor["farm_id"],
                "contractor": contractor["contractor"],
                "approved": True,
                "level": "general",
            },
        )
        assert blocked_general.status_code == 409

        field = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/aprobar",
            json={
                "farm_id": contractor["farm_id"],
                "contractor": contractor["contractor"],
                "approved": True,
                "level": "campo",
            },
        )
        assert field.status_code == 200
        field_row = next(
            item
            for item in field.json()["contractors"]
            if item["contractor"] == contractor["contractor"]
            and item["farm_id"] == contractor["farm_id"]
        )
        assert field_row["status"] == "aprobado_campo"
        assert field.json()["status"] == "en_proceso"

        approved = client.post(
            f"/api/tarjas/liquidaciones/{payload['id']}/aprobar",
            json={
                "farm_id": contractor["farm_id"],
                "contractor": contractor["contractor"],
                "approved": True,
                "level": "general",
            },
        )
        assert approved.status_code == 200
        approved_row = next(
            item
            for item in approved.json()["contractors"]
            if item["contractor"] == contractor["contractor"]
            and item["farm_id"] == contractor["farm_id"]
        )
        assert approved_row["status"] == "aprobado"
        assert approved_row["general_approved"] is True

        deleted = client.delete(f"/api/tarjas/liquidaciones/{payload['id']}")
        assert deleted.status_code == 200
        assert deleted.json()["ok"] is True
        missing = client.get(f"/api/tarjas/liquidaciones/{payload['id']}")
        assert missing.status_code == 404
        created_id = None
    finally:
        _cleanup(created_id)


def test_load_refreshes_approved_counts_from_current_tarjas():
    from datetime import date

    from services.liquidation_store import contractors_with_tarjas
    from services.liquidation_store import find_by_period
    from services.liquidation_store import load_liquidation

    start = date(2026, 12, 9)
    end = date(2026, 12, 15)
    conn = get_connection()
    try:
        ensure_schema(conn)
        live = [
            row
            for row in contractors_with_tarjas(conn, start, end, "tarjas")
            if row["approved_count"] > 0
        ]
        assert live
        existing = find_by_period(conn, "tarjas", start, end)
        if existing is None:
            pytest.skip("esa semana no tiene liquidación para refrescar")
        week = load_liquidation(conn, existing["id"])
        target = next(
            row
            for row in week["contractors"]
            if row["farm_id"] == live[0]["farm_id"]
            and row["contractor"] == live[0]["contractor"]
        )
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE intranet.liquidacion_contratista
                SET "filas_aprobadas" = 0
                WHERE "liquidacion_id" = %s
                  AND "id_campo" = %s
                  AND "contratista" = %s
                """,
                (existing["id"], target["farm_id"], target["contractor"]),
            )
        refreshed = load_liquidation(conn, existing["id"])
        restored = next(
            row
            for row in refreshed["contractors"]
            if row["farm_id"] == target["farm_id"]
            and row["contractor"] == target["contractor"]
        )
        assert restored["approved_count"] == live[0]["approved_count"]
        assert restored["approved_count"] > 0
    finally:
        conn.rollback()
        conn.close()


def test_create_returns_the_existing_week_after_a_unique_conflict(monkeypatch):
    from datetime import date, datetime

    from services import liquidation_store

    start = date(2026, 12, 9)
    end = date(2026, 12, 15)
    conn = get_connection()
    try:
        ensure_schema(conn)
        existing = liquidation_store.find_by_period(conn, "tarjas", start, end)
        if existing is None:
            pytest.skip("esa semana no tiene liquidación para el conflicto")
        real_find = liquidation_store.find_by_period
        calls = {"n": 0}

        def hide_first(conn, kind, start, end):
            calls["n"] += 1
            if calls["n"] == 1:
                return None
            return real_find(conn, kind, start, end)

        monkeypatch.setattr(liquidation_store, "find_by_period", hide_first)
        contractors = liquidation_store.contractors_with_tarjas(
            conn, start, end, "tarjas"
        )
        loaded = liquidation_store.create_liquidation(
            conn,
            kind="tarjas",
            start=start,
            end=end,
            created_by="test",
            created_at=datetime(2026, 12, 21, 0, 0),
            contractors=contractors,
        )
        assert loaded["id"] == existing["id"]
        assert loaded["created"] is False
    finally:
        conn.rollback()
        conn.close()


def test_contratistas_schema_dir_finds_intranet_sql():
    from controllers.config.contratistas_controller import _SQL_DIR

    assert (_SQL_DIR / "10_liquidaciones.sql").is_file()
    assert (_SQL_DIR / "11_contratista_empresa.sql").is_file()
