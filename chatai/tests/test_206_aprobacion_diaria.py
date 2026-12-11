"""Daily tarjas approval over WhatsApp (issue #206). No database and no Whapi."""

import asyncio
import os
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services import daily_approval  # noqa: E402
from services.daily_approval import approval_messages  # noqa: E402
from services.daily_approval import approve  # noqa: E402
from services.daily_approval import day_status  # noqa: E402
from services.daily_approval import is_approval  # noqa: E402
from services.daily_approval import reply_text  # noqa: E402

ZUNIGA = "120363215306582641@g.us"
SQL = Path(__file__).resolve().parents[2] / "sql" / "intranet" / "10_tarjas_aprobacion_diaria.sql"


def _message(body="APROBADO", **extra):
    message = {
        "id": "msg-1",
        "from_me": False,
        "type": "text",
        "chat_id": ZUNIGA,
        "text": {"body": body},
        "from": "56911112222",
        "from_name": "Pedro",
    }
    message.update(extra)
    return {"messages": [message], "event": {"type": "messages", "event": "post"}}


@pytest.mark.parametrize("text", ["APROBADO", "aprobado", " Aprobado. ", "APROBADO!", "aprobado ✅"])
def test_approval_word_variants(text):
    assert is_approval(text)


@pytest.mark.parametrize("text", ["", "no aprobado", "APROBADO pero falta Luis", "aprobar", None])
def test_other_text_is_not_an_approval(text):
    assert not is_approval(text)


def test_only_group_text_from_others_counts():
    assert approval_messages(_message()) == [
        {"chat_id": ZUNIGA, "phone": "56911112222", "name": "Pedro", "id": "msg-1"}
    ]
    assert approval_messages(_message(from_me=True)) == []
    assert approval_messages(_message(chat_id="56911112222@s.whatsapp.net")) == []
    assert approval_messages(_message(type="image")) == []
    assert approval_messages(_message(body="hola")) == []
    assert approval_messages(None) == []


def test_day_status():
    assert day_status(0, "a", None) == "sin_tarjas"
    assert day_status(3, "a", None) == "por_aprobar"
    assert day_status(3, "a", "a") == "aprobado"
    assert day_status(4, "b", "a") == "cambio"


def test_reply_text():
    days = [date(2026, 12, 5), date(2026, 12, 6)]
    text = reply_text("Zúñiga", days, "Pedro")
    assert "sábado 5 de diciembre de 2026 y del domingo 6 de diciembre de 2026" in text
    assert "Aprobó Pedro" in text
    assert "encargado de campo" in text
    assert reply_text("Zúñiga", [], None) == "No hay tarjas pendientes de aprobar en Zúñiga."


class FakeCursor:
    def __init__(self, farm, sent_days, days):
        self.farm = farm
        self.sent_days = sent_days
        self.days = days
        self.upserts = []
        self._next = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        if "pg_advisory_xact_lock" in sql:
            self._next = None
        elif "FROM intranet.campos cam" in sql:
            self._next = self.farm
        elif "SELECT DISTINCT \"fecha_revisada\"" in sql:
            self._next = [(day,) for day in self.sent_days]
        elif "tarjas_huella_dia" in sql:
            self._next = self.days[params[1]]
        elif "INSERT INTO intranet.tarjas_aprobacion_diaria" in sql:
            self.upserts.append(params)
        else:
            raise AssertionError(sql)

    def fetchone(self):
        return self._next

    def fetchall(self):
        return self._next


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


def test_approve_skips_empty_and_unchanged_days_and_reapproves_a_change():
    d1, d2, d3, d4 = (date(2026, 12, n) for n in (7, 8, 9, 10))
    cur = FakeCursor(
        ("3", "Zúñiga"),
        [d1, d2, d3, d4],
        {
            d1: ("h1", 0, None),  # no tarjas
            d2: ("h2", 5, "h2"),  # already approved, same rows
            d3: ("h3-new", 5, "h3"),  # changed after approving
            d4: ("h4", 8, None),  # pending
        },
    )
    message = approval_messages(_message())[0]
    result = approve(FakeConn(cur), message, datetime(2026, 12, 11, 8, 30))
    assert result["fechas"] == [d3, d4]
    assert [row[1] for row in cur.upserts] == [d3, d4]
    assert cur.upserts[1][:5] == ("3", d4, "h4", 8, "56911112222")


def test_approve_ignores_a_group_without_daily_approval():
    cur = FakeCursor(None, [], {})
    message = approval_messages(_message())[0]
    assert approve(FakeConn(cur), message, datetime(2026, 12, 11, 8, 30)) is None
    assert cur.upserts == []


def test_webhook_secret(monkeypatch):
    from controllers import daily_approval_controller as ctrl

    monkeypatch.delenv("WHAPI_WEBHOOK_SECRET", raising=False)
    with pytest.raises(HTTPException) as missing:
        ctrl._check_secret("x")
    assert missing.value.status_code == 503
    monkeypatch.setenv("WHAPI_WEBHOOK_SECRET", "s" * 32)
    with pytest.raises(HTTPException) as wrong:
        ctrl._check_secret("t" * 32)
    assert wrong.value.status_code == 404
    ctrl._check_secret("s" * 32)


def test_webhook_ignores_other_messages_without_db(monkeypatch):
    from controllers import daily_approval_controller as ctrl

    monkeypatch.setenv("WHAPI_WEBHOOK_SECRET", "s" * 32)
    monkeypatch.setattr(ctrl, "get_connection", lambda: pytest.fail("no db for a non approval"))

    class Req:
        async def json(self):
            return _message(body="buenos días")

    assert asyncio.run(ctrl.whapi_webhook("s" * 32, Req())) == {"ok": True, "aprobados": 0}


def test_sql_keeps_approval_out_of_tarjas_pagos():
    text = SQL.read_text(encoding="utf-8")
    assert "aprobacion_diaria BOOLEAN NOT NULL DEFAULT FALSE" in text
    assert "ON CONFLICT (id_campo) DO NOTHING" in text
    assert "('gestion@empresasdonar.cl')" in text
    assert "ON CONFLICT (correo) DO NOTHING" in text
    assert "UPDATE appsheet.tarjas_pagos" not in text
    assert "ALTER TABLE appsheet.tarjas_pagos" not in text
    # Fingerprint ignores estado: the weekly close flips it to Aprobado.
    huella = text.split("tarjas_huella_dia")[1].split("$$;")[0]
    assert '"estado"' not in huella


def test_schema_file_is_applied_by_app_and_job():
    root = Path(__file__).resolve().parents[2]
    for path in (
        root / "chatai" / "backend" / "controllers" / "alertas_controller.py",
        root / "automations" / "alerta_tarjas" / "alerta_tarjas" / "state.py",
    ):
        assert "10_tarjas_aprobacion_diaria.sql" in path.read_text(encoding="utf-8")


def test_week_status_rejects_long_ranges():
    with pytest.raises(ValueError):
        daily_approval.week_status(None, date(2026, 12, 1), date(2027, 1, 15))


def test_close_note_lists_unapproved_days_by_farm():
    statuses = [
        {"id_campo": "3", "fecha": "2026-12-02", "estado": "aprobado"},
        {"id_campo": "3", "fecha": "2026-12-04", "estado": "cambio"},
        {"id_campo": "3", "fecha": "2026-12-03", "estado": "por_aprobar"},
        {"id_campo": "2", "fecha": "2026-12-03", "estado": "sin_tarjas"},
    ]
    pending = daily_approval.unapproved_by_farm(statuses)
    assert pending == {"3": [date(2026, 12, 3), date(2026, 12, 4)]}
    note = daily_approval.close_note(pending["3"])
    assert "jueves 3 de diciembre de 2026, viernes 4 de diciembre de 2026" in note
    assert "quedaron aprobados" in daily_approval.close_note([])


def test_wednesday_close_appends_the_note_only_when_approval_is_on(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "automations" / "alerta_reporte_contratistas"))
    from alerta_reporte_contratistas import cli as weekly
    from services.contractor_report_alert import Outbound

    batches = [Outbound("3", ZUNIGA, "Buenos días", (), True, "enviado"),
               Outbound("4", None, None, (), False, "sin_grupo")]

    class Conn:
        def rollback(self):
            pass

    monkeypatch.setattr(daily_approval, "approval_enabled", lambda conn: False)
    assert weekly._with_approval_note(Conn(), batches, date(2026, 12, 2), date(2026, 12, 8)) == batches

    monkeypatch.setattr(daily_approval, "approval_enabled", lambda conn: True)
    monkeypatch.setattr(
        daily_approval, "week_status",
        lambda conn, start, end: [{"id_campo": "3", "fecha": "2026-12-03", "estado": "por_aprobar"}],
    )
    out = weekly._with_approval_note(Conn(), batches, date(2026, 12, 2), date(2026, 12, 8))
    assert out[0].message.startswith("Buenos días\n\n⚠ Días sin aprobar")
    assert out[1] == batches[1]
