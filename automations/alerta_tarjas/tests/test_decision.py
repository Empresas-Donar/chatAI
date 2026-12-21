"""Decision rules for the tarjas registration alert. No database and no Whapi."""

from datetime import date
from pathlib import Path

import httpx
import pytest

from alerta_tarjas.decision import FARM_GROUP_IDS
from alerta_tarjas.decision import TRIAL_GROUP_ID
from alerta_tarjas.decision import WEEKDAYS
from alerta_tarjas.decision import Farm
from alerta_tarjas.decision import alert_message
from alerta_tarjas.decision import render_message
from alerta_tarjas.decision import dispatch_trial
from alerta_tarjas.decision import names_match
from alerta_tarjas.decision import plan
from alerta_tarjas.decision import pending_dates
from alerta_tarjas.decision import format_date
from alerta_tarjas.decision import trial_destination
from alerta_tarjas.decision import trial_message
from alerta_tarjas.state import TARJAS_EXISTS_SQL
from alerta_tarjas.whapi import WhapiConfigError
from alerta_tarjas.whapi import post_text

ISLA = "120363211224471586@g.us"
KONTROLAG = "120363319703806647@g.us"
YESTERDAY = date(2026, 12, 2)  # Wednesday
SATURDAY = date(2026, 11, 28)


def _days(**off):
    return {day: not off.get(day, False) for day in WEEKDAYS}


def _farm(farm_id, name, group_id, days, active=True):
    return Farm(farm_id, name, group_id, active, days)


def _isla():
    return _farm("2", "Isla de Maipo", ISLA, _days())


def _kontrolag():
    return _farm("4", "KONTROLAG", KONTROLAG, _days(sabado=True, domingo=True))


def _no(name, day):
    return False


def _never_sent(farm_id, day):
    return False


SAVED = "Alerta tarjas registro. Ayer {fecha} no hay tarjas registradas en {campo}."


def _message(farm_name, day):
    return SAVED.replace("{fecha}", format_date(day)).replace("{campo}", farm_name)


def test_admin_days_decide_when_the_saved_message_goes_out():
    """The checkboxes are the schedule. The saved text is the message."""
    sunday = date(2026, 12, 6)
    monday = date(2026, 12, 7)
    saturday = date(2026, 12, 5)
    friday = date(2026, 12, 4)
    field = _days(domingo=True)
    weekend_off = _days(sabado=True, domingo=True)
    sunday_on = _days()

    assert pending_dates(field, sunday) == []
    assert pending_dates(weekend_off, sunday) == []
    assert pending_dates(field, monday) == [saturday]
    assert pending_dates(weekend_off, monday) == [friday]
    assert pending_dates(sunday_on, sunday) == [saturday]
    assert pending_dates(sunday_on, monday) == [sunday]
    assert pending_dates(sunday_on, date(2026, 12, 2)) == [date(2026, 12, 1)]

    monday_ask = plan(
        [_farm("1", "TALAGANTE", ISLA, field)],
        yesterday=pending_dates(field, monday)[0],
        alert_active=True,
        has_rows=_no,
        already_sent=_never_sent,
        template=SAVED,
    )
    assert monday_ask[0].send is True
    assert monday_ask[0].message == _message("TALAGANTE", saturday)

    sunday_ask = plan(
        [_farm("1", "TALAGANTE", ISLA, sunday_on)],
        yesterday=pending_dates(sunday_on, sunday)[0],
        alert_active=True,
        has_rows=_no,
        already_sent=_never_sent,
        template=SAVED,
    )
    assert sunday_ask[0].send is True
    assert sunday_ask[0].message == _message("TALAGANTE", saturday)
    assert sunday_ask[0].message == (
        "Alerta tarjas registro. Ayer sábado 5 de diciembre de 2026 "
        "no hay tarjas registradas en TALAGANTE."
    )


def test_kontrolag_saturday_does_not_send():
    assert SATURDAY.weekday() == 5
    assert WEEKDAYS[5] == "sabado"

    def has_rows_fn(name, day):
        raise AssertionError("a day off does not look for tarjas")

    actions = plan(
        [_kontrolag()],
        yesterday=SATURDAY,
        alert_active=True,
        has_rows=has_rows_fn,
        already_sent=_never_sent,
    )
    assert len(actions) == 1
    assert actions[0].send is False
    assert actions[0].reason == "dia_apagado"
    assert actions[0].record is True


def test_workday_with_pagos_does_not_send():
    assert YESTERDAY.weekday() == 2

    def has_rows_fn(name, day):
        return names_match(name, "ISLA DE MAIPO")

    actions = plan(
        [_isla()],
        yesterday=YESTERDAY,
        alert_active=True,
        has_rows=has_rows_fn,
        already_sent=_never_sent,
    )
    assert actions[0].send is False
    assert actions[0].reason == "con_registro"
    assert actions[0].message is None


def test_workday_without_pagos_sends_once():
    sent = set()

    def already(farm_id, day):
        return (farm_id, day) in sent

    calls = []

    def send(to, body):
        calls.append((to, body))
        return 200, "{}"

    actions = plan(
        [_isla()],
        yesterday=YESTERDAY,
        alert_active=True,
        has_rows=_no,
        already_sent=already,
    )
    assert len(actions) == 1
    assert actions[0].send is True
    assert actions[0].reason == "enviado"
    assert actions[0].group_id == ISLA
    assert actions[0].group_id != TRIAL_GROUP_ID
    assert actions[0].message == alert_message("Isla de Maipo", YESTERDAY)
    for action in actions:
        if action.send:
            send(action.group_id, action.message)
    assert calls == [(ISLA, alert_message("Isla de Maipo", YESTERDAY))]

    sent.add(("2", YESTERDAY))
    again = plan(
        [_isla()],
        yesterday=YESTERDAY,
        alert_active=True,
        has_rows=_no,
        already_sent=already,
    )
    assert again[0].send is False
    assert again[0].record is False
    assert len(calls) == 1


def test_missing_group_does_not_call_http():
    def send(to, body):
        raise AssertionError(to)

    actions = plan(
        [_farm("2", "Isla de Maipo", None, _days())],
        yesterday=YESTERDAY,
        alert_active=True,
        has_rows=_no,
        already_sent=_never_sent,
    )
    assert actions[0].reason == "sin_grupo"
    assert actions[0].send is False
    for action in actions:
        if action.send:
            send(action.group_id, action.message)


def test_inactive_alert_does_not_send():
    actions = plan(
        [_isla(), _kontrolag()],
        yesterday=YESTERDAY,
        alert_active=False,
        has_rows=_no,
        already_sent=_never_sent,
    )
    assert actions == []


def test_trial_targets_only_the_failure_group():
    def explode(to, body):
        raise AssertionError(to)

    for farm in FARM_GROUP_IDS:
        with pytest.raises(ValueError):
            trial_destination(farm)
        with pytest.raises(ValueError):
            dispatch_trial(farm, date(2026, 12, 3), explode)

    seen = []

    def send(to, body):
        seen.append(to)
        return 200, '{"sent": true}'

    result = dispatch_trial(TRIAL_GROUP_ID, date(2026, 12, 3), send)
    assert seen == [TRIAL_GROUP_ID]
    assert result["sent"] is True
    assert result["reason"] == "prueba"
    assert result["exit"] == 0
    assert "Prueba de Alerta tarjas registro" in result["body"]
    assert "03/12/2026" in result["body"]


def test_trial_uses_the_saved_text_and_blocks_a_new_farm_group():
    fresh = "120363000000000099@g.us"
    seen = []

    def send(to, body):
        seen.append((to, body))
        return 200, "{}"

    rendered = "Ayer 02/12/2026 no hay tarjas registradas en Talagante."
    result = dispatch_trial(
        fresh,
        date(2026, 12, 3),
        send,
        body=rendered,
        blocked=set(),
    )
    assert result["to"] == fresh
    assert result["body"] == rendered
    assert seen == [(fresh, rendered)]
    with pytest.raises(ValueError):
        trial_destination(fresh, blocked={fresh})
    for farm in FARM_GROUP_IDS:
        assert farm not in result["body"]
        assert farm != result["to"]


def test_trial_http_error_is_not_a_send():
    result = dispatch_trial(
        TRIAL_GROUP_ID,
        date(2026, 12, 3),
        lambda to, body: (403, "refused"),
    )
    assert result["sent"] is False
    assert result["reason"] == "error"
    assert result["exit"] == 1
    assert result["to"] == TRIAL_GROUP_ID


def test_name_match_ignores_case_and_accents():
    assert names_match("Isla de Maipo", "ISLA DE MAIPO")
    assert names_match("Zuñiga", "ZUÑIGA")
    assert names_match("Zúñiga", "ZUNIGA")
    assert names_match("  Talagante  ", "talagante")
    assert not names_match("Isla de Maipo", "Talagante")
    assert not names_match("", "ZUÑIGA")
    assert not names_match(None, "ZUÑIGA")


def test_plan_uses_the_saved_template():
    actions = plan(
        [_isla()],
        yesterday=YESTERDAY,
        alert_active=True,
        has_rows=_no,
        already_sent=_never_sent,
        template="Ayer {fecha} falta la tarja de {campo}.",
    )
    assert actions[0].message == "Ayer miércoles 2 de diciembre de 2026 falta la tarja de Isla de Maipo."


def test_render_message_falls_back_when_the_template_is_blank():
    assert render_message("  ", "Zuñiga", YESTERDAY) == alert_message("Zuñiga", YESTERDAY)


def test_alert_message_uses_the_stored_name():
    assert alert_message("Isla de Maipo", YESTERDAY) == (
        "Alerta tarjas registro. Ayer miércoles 2 de diciembre de 2026 "
        "no hay tarjas registradas en Isla de Maipo. Por favor registrar la tarja."
    )


def test_trial_message_names_the_alert_and_the_chile_date():
    text = trial_message(date(2026, 12, 3))
    assert text.startswith("Prueba de Alerta tarjas registro. Fecha Chile ")
    assert "03/12/2026" in text


def test_tarjas_sql_folds_name_and_uses_the_date():
    sql = TARJAS_EXISTS_SQL.lower()
    assert "unaccent" in sql
    assert "btrim" in sql
    assert "upper" in sql
    assert 'fecha"::date' in sql or "fecha::date" in sql
    assert "tarjas_empresa" not in sql
    assert "1.45" not in sql
    assert "1.50" not in sql


def test_package_does_not_import_the_app_or_passwords():
    root = Path(__file__).resolve().parents[1] / "alerta_tarjas"
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        assert "import chatai" not in text
        assert "import core" not in text
        assert "tarjas_empresa" not in text
        assert "tarjas_usuarios" not in text
        assert "contraseña" not in text
        assert "contrasena" not in text


def test_web_trial_uses_the_saved_template_and_refuses_farms():
    repo = Path(__file__).resolve().parents[3]
    web = (repo / "chatai/backend/controllers/config/alertas_controller.py").read_text(encoding="utf-8")
    assert "def _render(" in web
    assert '"{mensaje}"' in web or '"mensaje"' in web
    assert TRIAL_GROUP_ID in web
    for farm in FARM_GROUP_IDS:
        assert farm in web
    assert "ux_intranet_alerta_envio_un_envio" in (
        repo / "sql/intranet/07_alerta_envio_unico.sql"
    ).read_text(encoding="utf-8")


def test_missing_token_does_not_post(monkeypatch):
    monkeypatch.delenv("WHAPI_TOKEN", raising=False)
    monkeypatch.setenv("WHAPI_URL", "https://gate.whapi.cloud")

    def handler(request):
        raise AssertionError(request.url)

    with pytest.raises(WhapiConfigError):
        post_text(
            TRIAL_GROUP_ID,
            "Prueba de Alerta tarjas registro. Fecha Chile 03/12/2026.",
            allow_farms=False,
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )


def test_trial_post_refuses_farm_groups_without_http(monkeypatch):
    monkeypatch.setenv("WHAPI_URL", "https://gate.whapi.cloud")
    monkeypatch.setenv("WHAPI_TOKEN", "test-token-not-real")

    def handler(request):
        raise AssertionError(request.url)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError):
        post_text("not-a-group", "hola", allow_farms=False, client=client)
    for farm in FARM_GROUP_IDS:
        with pytest.raises(ValueError):
            post_text(farm, "hola", allow_farms=False, client=client)


def test_post_text_sends_the_trial_payload(monkeypatch):
    monkeypatch.setenv("WHAPI_URL", "https://gate.whapi.cloud")
    monkeypatch.setenv("WHAPI_TOKEN", "test-token-not-real")
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.read().decode()
        return httpx.Response(200, json={"sent": True, "message": {"id": "abc"}})

    status, body = post_text(
        TRIAL_GROUP_ID,
        trial_message(date(2026, 12, 3)),
        allow_farms=False,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert status == 200
    assert seen["url"] == "https://gate.whapi.cloud/messages/text"
    assert seen["auth"] == "Bearer test-token-not-real"
    assert TRIAL_GROUP_ID in seen["body"]
    assert "Prueba de Alerta tarjas registro" in seen["body"]
    for farm in FARM_GROUP_IDS:
        assert farm not in seen["body"]
    assert '"sent":true' in body.replace(" ", "") or '"sent": true' in body
