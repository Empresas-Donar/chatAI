"""Daily labor report per contractor: rules, PDF and send, without DB or HTTP."""

import os
import sys
from datetime import date, datetime, time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import services.labor_daily_delivery as delivery  # noqa: E402
from services.contractor_report_alert import FARM_GROUP_IDS  # noqa: E402
from services.contractor_report_alert import TRIAL_GROUP_ID  # noqa: E402
from services.contractor_report_alert import TrialPhoneError  # noqa: E402
from services.contractor_report_alert import Farm  # noqa: E402
from services.labor_daily_pdf import build_html  # noqa: E402
from services.labor_daily_pdf import pdf_filename  # noqa: E402
from services.labor_daily_pdf import render_pdf  # noqa: E402
from services.labor_daily_report import PAY_AL_DIA  # noqa: E402
from services.labor_daily_report import PAY_TRATO  # noqa: E402
from services.labor_daily_report import FarmDays  # noqa: E402
from services.labor_daily_report import FarmPlan  # noqa: E402
from services.labor_daily_report import Item  # noqa: E402
from services.labor_daily_report import clp  # noqa: E402
from services.labor_daily_report import compose_messages  # noqa: E402
from services.labor_daily_report import sends_on  # noqa: E402
from services.labor_daily_report import spoken_date  # noqa: E402
from services.labor_daily_report import day_cards  # noqa: E402
from services.labor_daily_report import due  # noqa: E402
from services.labor_daily_report import history_window  # noqa: E402
from services.labor_daily_report import hours  # noqa: E402
from services.labor_daily_report import labor_table  # noqa: E402
from services.labor_daily_report import message_for_farm  # noqa: E402
from services.labor_daily_report import notice_text  # noqa: E402
from services.labor_daily_report import pivot  # noqa: E402
from services.labor_daily_report import plan_farms  # noqa: E402
from services.labor_daily_report import report_day  # noqa: E402
from services.labor_daily_report import worked_on  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ALL_DAYS = {d: True for d in ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")}
WEEKDAYS_ONLY = {**ALL_DAYS, "sabado": False, "domingo": False}
DAY = date(2026, 5, 26)


def _row(worker, rut, labor, cc, tipo, day, trabajado, contratista, extras=0):
    return {
        "trabajador": worker,
        "rut": rut,
        "labor": labor,
        "cc": cc,
        "tipo_pago": tipo,
        "fecha": day,
        "total_trabajado": trabajado,
        "total_contratista": contratista,
        "horas_extras": extras,
    }


def _farms():
    return [
        FarmDays(Farm("2", "Isla de Maipo", "120363211224471586@g.us"), ALL_DAYS),
        FarmDays(Farm("4", "KONTROLAG", "120363319703806647@g.us"), WEEKDAYS_ONLY),
    ]


# --- dates and schedule ------------------------------------------------------


def test_report_day_is_yesterday_and_window_is_seven_days():
    assert report_day(date(2026, 5, 27)) == DAY
    assert history_window(DAY) == (date(2026, 5, 20), DAY)


def test_due_only_inside_the_half_hour_after_the_saved_time():
    saved = time(11, 30)
    assert not due(time(11, 29), saved)
    assert due(time(11, 30), saved)
    assert due(time(11, 59, 59), saved)
    assert not due(time(12, 0), saved)


def test_worked_on_reads_the_farm_days():
    saturday = date(2026, 12, 19)
    assert worked_on(ALL_DAYS, saturday)
    assert not worked_on(WEEKDAYS_ONLY, saturday)


# --- plan ------------------------------------------------------------------


def test_plan_gives_pdf_when_approved_and_notice_when_none_approved():
    status = [
        {"empresa": "ISLA DE MAIPO", "contractor": "HERBI ML SPA", "total": 13, "approved": 13},
        {"empresa": "Isla de Maipo", "contractor": "ISLACOR", "total": 4, "approved": 0},
        {"empresa": "Isla de Maipo", "contractor": "PARCIAL", "total": 5, "approved": 2},
        {"empresa": "Campo desconocido", "contractor": "OTRO", "total": 3, "approved": 3},
    ]
    plans = plan_farms(status, _farms(), DAY)
    isla = plans[0]
    assert isla.worked and isla.group_id
    assert [(item.contractor, item.kind) for item in isla.items] == [
        ("HERBI ML SPA", "pdf"),
        ("ISLACOR", "aviso"),
        ("PARCIAL", "pdf"),
    ]
    assert plans[1].items == ()


def test_plan_marks_a_day_off_farm():
    saturday = date(2026, 12, 19)
    status = [{"empresa": "KONTROLAG", "contractor": "X", "total": 1, "approved": 1}]
    plans = plan_farms(status, _farms(), saturday)
    assert plans[1].items and not plans[1].worked


def test_messages():
    assert message_for_farm(None, "Isla de Maipo", DAY) == (
        "Buenos días, labores de ayer 26/05/2026 en Isla de Maipo por contratista:"
    )
    assert message_for_farm("Hola {campo} {fecha}", "Zuñiga", DAY) == "Hola Zuñiga 26/05/2026"
    assert notice_text("HERBI ML SPA ") == "HERBI ML SPA - Sin aprobación de ayer"


# --- content -----------------------------------------------------------------


def _spec_rows():
    """Shaped like the spec check for HERBI on 26 May 2026."""
    rows = []
    for index in range(10):
        rows.append(_row(f"T{index}", f"1{index}.111.111-1", "3.5 Poda", "430", "Trato", DAY, 35000, 12250))
    for index in range(3):
        rows.append(_row(f"D{index}", f"2{index}.222.222-2", "8.1 Aseo y Ornato", "410", "Al día", DAY, 9000, 3150))
    # The same al-día worker twice on the day counts once.
    rows.append(_row("D0", "20.222.222-2", "8.1 Aseo y Ornato", "410", "Al día", DAY, 9000, 3150))
    rows.append(_row("T0", "10.111.111-1", "3.5 Poda", "430", "Trato", date(2026, 5, 20), 20000, 7000, 2))
    rows.append(_row("T0", "10.111.111-1", "3.5 Poda", "430", "Trato", date(2026, 5, 19), 99999, 0))
    return rows


def test_cards_count_distinct_workers_and_average_per_record():
    cards = day_cards(_spec_rows(), DAY)
    assert cards["workers_trato"] == 10
    assert cards["workers_al_dia"] == 3
    assert cards["average_pay"] == pytest.approx((10 * 35000 + 4 * 9000) / 14)


def test_labor_table_matches_the_spec_check():
    trato = labor_table(_spec_rows(), DAY, PAY_TRATO)
    assert trato == [
        {
            "labor": "3.5 Poda",
            "cc": "430",
            "total_trabajador": 35000,
            "total_contratista": 12250,
            "total_a_pagar": 47250,
        }
    ]
    assert labor_table(_spec_rows(), DAY, PAY_AL_DIA)[0]["total_a_pagar"] == 12150


def test_pivot_totals_skip_zero_workers_and_old_days():
    start, end = history_window(DAY)
    data = pivot(_spec_rows(), start, end, "total_trabajado")
    assert len(data["days"]) == 7
    assert data["rows"][0]["worker"] == "T0 (10.111.111-1)"
    assert data["rows"][0]["total"] == 55000
    assert data["total"] == 10 * 35000 + 4 * 9000 + 20000
    assert sum(data["column_totals"]) == data["total"]
    extras = pivot(_spec_rows(), start, end, "horas_extras")
    assert [line["worker"] for line in extras["rows"]] == ["T0 (10.111.111-1)"]
    assert extras["total"] == 2


def test_formats():
    assert clp(47250) == "$47.250"
    assert clp(29000.4) == "$29.000"
    assert hours(2) == "2"
    assert hours(1.5) == "1,5"


def test_pdf_has_three_pages_and_the_name_and_rut():
    html = build_html(_spec_rows(), "HERBI ML SPA", "Isla de Maipo", DAY)
    assert html.count('class="page-break"') == 2
    assert "Día de Ayer: 26/05/2026" in html
    assert "20/05/2026 al 26/05/2026" in html
    assert "T0 (10.111.111-1)" in html
    assert "#F19E38" in html and "#FF8F00" in html
    assert render_pdf(_spec_rows(), "HERBI ML SPA", "Isla de Maipo", DAY).startswith(b"%PDF")


def test_pdf_filename():
    assert pdf_filename("HERBI ML SPA", "Isla de Maipo", DAY) == "Isla de Maipo(HERBI ML SPA) 26-05-2026.pdf"


# --- send ------------------------------------------------------------------


class _Conn:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


@pytest.fixture
def fake_send(monkeypatch):
    calls = {"text": [], "document": [], "notes": [], "sent": (False, set())}

    def post_text(to, body, **kwargs):
        calls["text"].append((to, body, kwargs))
        return 201, ""

    def post_document(to, filename, content, **kwargs):
        calls["document"].append((to, filename, kwargs))
        return 201, ""

    def insert_envio(conn, **kwargs):
        calls["notes"].append(kwargs)

    monkeypatch.setattr(delivery, "post_text", post_text)
    monkeypatch.setattr(delivery, "post_document", post_document)
    monkeypatch.setattr(delivery, "insert_envio", insert_envio)
    monkeypatch.setattr(delivery, "sent_state", lambda conn, farm_id, day: calls["sent"])
    monkeypatch.setattr(delivery, "already_noted", lambda conn, farm_id, day, reason: False)
    monkeypatch.setattr(delivery, "_try_lock", lambda conn, farm_id, day: True)
    monkeypatch.setattr(delivery, "_unlock", lambda conn, farm_id, day: None)
    monkeypatch.setattr(
        delivery,
        "render_item",
        lambda conn, plan, item, day: (f"{item.contractor}.pdf", b"%PDF-1.4"),
    )
    monkeypatch.setattr(delivery, "load_blocked_groups", lambda conn: set(FARM_GROUP_IDS))
    monkeypatch.setattr(delivery, "require_config", lambda: ("https://whapi", "token"))
    return calls


def _plan(worked=True, group="120363211224471586@g.us"):
    return FarmPlan(
        farm_id="2",
        farm_name="Isla de Maipo",
        group_id=group,
        worked=worked,
        items=(
            Item("HERBI ML SPA", "Isla de Maipo", "pdf"),
            Item("ISLACOR", "Isla de Maipo", "aviso"),
        ),
    )


NOW = datetime(2026, 5, 27, 11, 30)


def _texts(calls):
    return [body for _to, body, _kw in calls["text"]]


def test_send_farm_puts_the_text_and_notices_under_the_first_pdf(fake_send):
    result = delivery.send_farm(_Conn(), _plan(), DAY, "", NOW)
    assert result["status"] == "ok"
    assert result["sent"] == ["HERBI ML SPA", "ISLACOR"]
    assert _texts(fake_send) == []
    [(to, name, kwargs)] = fake_send["document"]
    assert name == "HERBI ML SPA.pdf"
    assert kwargs["allow_farms"] is True
    assert kwargs["caption"] == (
        "Buenos días, labores de ayer 26/05/2026 en Isla de Maipo por contratista:\n\n"
        "ISLACOR - Sin aprobación de ayer"
    )
    assert [note["reason"] for note in fake_send["notes"]] == ["encabezado", "pdf", "aviso"]


def test_send_farm_skips_what_was_already_sent(fake_send):
    fake_send["sent"] = (True, {"HERBI ML SPA"})
    result = delivery.send_farm(_Conn(), _plan(), DAY, "", NOW)
    assert result["sent"] == ["ISLACOR"]
    assert fake_send["document"] == []
    assert _texts(fake_send) == ["ISLACOR - Sin aprobación de ayer"]
    fake_send["sent"] = (True, {"HERBI ML SPA", "ISLACOR"})
    assert delivery.send_farm(_Conn(), _plan(), DAY, "", NOW)["status"] == "ya_enviado"


def test_send_farm_day_off_inactive_and_no_group_make_no_http(fake_send):
    assert delivery.send_farm(_Conn(), _plan(worked=False), DAY, "", NOW)["status"] == "dia_apagado"
    assert delivery.send_farm(_Conn(), _plan(group=None), DAY, "", NOW)["status"] == "sin_grupo"
    inactive = FarmPlan("4", "KONTROLAG", "g@g.us", True, _plan().items, active=False)
    assert delivery.send_farm(_Conn(), inactive, DAY, "", NOW)["status"] == "campo_apagado"
    assert fake_send["text"] == [] and fake_send["document"] == []
    assert [note["reason"] for note in fake_send["notes"]] == ["dia_apagado", "sin_grupo"]


def test_send_farm_stops_at_the_first_rejected_message(fake_send, monkeypatch):
    monkeypatch.setattr(delivery, "post_document", lambda *args, **kwargs: (500, ""))
    result = delivery.send_farm(_Conn(), _plan(), DAY, "", NOW)
    assert result["status"] == "error"
    assert result["sent"] == []
    assert [note["reason"] for note in fake_send["notes"]] == ["error"]


def test_trial_goes_to_the_test_group_or_a_phone(fake_send):
    delivery.send_trial(_Conn(), [_plan()], DAY, "", NOW)
    assert {to for to, _n, _kw in fake_send["document"]} == {TRIAL_GROUP_ID}
    fake_send["document"].clear()
    delivery.send_trial(_Conn(), [_plan()], DAY, "", NOW, phone="+56 9 1234 5678")
    assert {to for to, _n, _kw in fake_send["document"]} == {"56912345678"}
    assert fake_send["notes"][-1]["reason"] == "prueba"


def test_trial_refuses_a_farm_group_as_phone(fake_send):
    with pytest.raises(TrialPhoneError):
        delivery.send_trial(_Conn(), [_plan()], DAY, "", NOW, phone="120363211224471586@g.us")


# --- fewest messages -------------------------------------------------------------


def _items(pdfs, notices):
    return tuple(Item(name, "Isla de Maipo", "pdf") for name in pdfs) + tuple(
        Item(name, "Isla de Maipo", "aviso") for name in notices
    )


def test_one_message_per_pdf_and_nothing_else():
    plan = FarmPlan("2", "Isla de Maipo", "g", True, _items(["A", "B", "C"], ["X", "Y"]))
    messages = compose_messages(plan, "", DAY)
    assert [m.kind for m in messages] == ["document"] * 3
    assert messages[0].header and messages[0].text.endswith(
        "X - Sin aprobación de ayer\nY - Sin aprobación de ayer"
    )
    assert [m.text for m in messages[1:]] == [None, None]


def test_only_notices_go_in_a_single_text():
    plan = FarmPlan("2", "Isla de Maipo", "g", True, _items([], ["X", "Y"]))
    [message] = compose_messages(plan, "", DAY)
    assert message.kind == "text"
    assert message.text.count("Sin aprobación de ayer") == 2


def test_no_contractors_no_messages():
    plan = FarmPlan("2", "Isla de Maipo", "g", True, ())
    assert compose_messages(plan, "", DAY) == []


def test_plan_keeps_the_campos_activo_flag():
    farms = [FarmDays(Farm("4", "KONTROLAG", "g"), ALL_DAYS, active=False)]
    status = [{"empresa": "KONTROLAG", "contractor": "X", "total": 1, "approved": 1}]
    [plan] = plan_farms(status, farms, DAY)
    assert not plan.active and not sends_on(plan)


def test_spoken_date():
    assert spoken_date(date(2026, 12, 21)) == "lunes 21 de diciembre de 2026"


# --- SQL and job ---------------------------------------------------------------


def test_seed_starts_off_at_1130_and_never_overwrites():
    sql = (ROOT / "sql" / "intranet" / "12_alerta_labores_diario.sql").read_text(encoding="utf-8")
    assert "'alerta-labores-diario'" in sql
    assert "FALSE,\n    '11:30'" in sql
    assert "ON CONFLICT (id) DO NOTHING" in sql
    assert "UPDATE" not in sql.upper().replace("DO UPDATE", "")


def test_job_does_nothing_outside_the_saved_half_hour(monkeypatch):
    sys.path.insert(0, str(ROOT / "automations" / "alerta_labores_diario"))
    from alerta_labores_diario import cli

    class _JobConn(_Conn):
        def close(self):
            pass

    sends = []
    monkeypatch.setattr(cli, "connect", lambda: _JobConn())
    monkeypatch.setattr(cli, "_ensure_job_schema", lambda conn: None)
    import services.labor_daily_store as store

    monkeypatch.setattr(
        store,
        "load_settings",
        lambda conn: {"active": True, "send_time": "11:30", "message": ""},
    )
    monkeypatch.setattr(delivery, "send_day", lambda *args, **kwargs: sends.append(args) or [])
    assert cli.execute_run(datetime(2026, 5, 27, 9, 0)) == 0
    assert sends == []
    assert cli.execute_run(datetime(2026, 5, 27, 11, 30)) == 0
    assert sends and sends[0][1] == DAY
