"""Weekly contractor report: closed week, empty skip, trial block, saved text."""

import os
import sys
from datetime import date, time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.contractor_report_alert import ALERT_ID  # noqa: E402
from services.contractor_report_alert import DEFAULT_MESSAGE  # noqa: E402
from services.contractor_report_alert import FARM_GROUP_IDS  # noqa: E402
from services.contractor_report_alert import TRIAL_GROUP_ID  # noqa: E402
from services.contractor_report_alert import TrialPhoneError  # noqa: E402
from services.contractor_report_alert import ContractorFile  # noqa: E402
from services.contractor_report_alert import Farm  # noqa: E402
from services.contractor_report_alert import apply_cosecha  # noqa: E402
from services.contractor_report_alert import assign_files  # noqa: E402
from services.contractor_report_alert import closed_week  # noqa: E402
from services.contractor_report_alert import due_on_wednesday  # noqa: E402
from services.contractor_report_alert import format_ui_date  # noqa: E402
from services.contractor_report_alert import parse_user_date  # noqa: E402
from services.contractor_report_alert import manual_range  # noqa: E402
from services.contractor_report_alert import parse_hhmm  # noqa: E402
from services.contractor_report_alert import preview_window  # noqa: E402
from services.contractor_report_alert import send_sentence  # noqa: E402
from services.contractor_report_alert import plan_batches  # noqa: E402
from services.contractor_report_alert import preserve_message  # noqa: E402
from services.contractor_report_alert import roster_files  # noqa: E402
from services.contractor_report_alert import scheduled_range  # noqa: E402
from services.contractor_report_alert import select_files  # noqa: E402
from services.contractor_report_alert import personal_destination  # noqa: E402
from services.contractor_report_alert import compose_document_fingerprint  # noqa: E402
from services.contractor_report_alert import document_status  # noqa: E402
from services.contractor_report_alert import status_against_send  # noqa: E402
from services.contractor_report_alert import trial_destination  # noqa: E402
from services.contractor_report_pdf import pdf_filename  # noqa: E402
from services.contractor_report_whapi import WhapiConfigError  # noqa: E402
from services.contractor_report_whapi import post_document  # noqa: E402
from services.contractor_report_whapi import post_text  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SQL = REPO / "sql" / "intranet" / "09_alerta_reporte_contratistas.sql"
PAGE = REPO / "chatai" / "frontend" / "templates" / "alertas.html"
NAV = REPO / "chatai" / "frontend" / "templates" / "base.html"
PAGE_JS = REPO / "chatai" / "frontend" / "static" / "reporte_contratistas.js"
REGISTRATION_CLI = REPO / "automations" / "alerta_tarjas" / "alerta_tarjas" / "cli.py"
JOB_CLI = REPO / "automations" / "alerta_reporte_contratistas" / "alerta_reporte_contratistas" / "cli.py"


def _file(farm_id, contractor, row_count, group, empresa="ZUÑIGA"):
    return ContractorFile(
        farm_id=farm_id,
        farm_name=empresa,
        group_id=group,
        contractor=contractor,
        empresa=empresa,
        row_count=row_count,
    )


def test_wednesday_9_december_2026_is_2_through_8():
    start, end = closed_week(date(2026, 12, 9))
    assert start.isoformat() == "2026-12-02"
    assert end.isoformat() == "2026-12-08"
    assert start.strftime("%d/%m/%Y") == "02/12/2026"
    assert end.strftime("%d/%m/%Y") == "08/12/2026"
    assert start.weekday() == 2
    assert end.weekday() == 1
    assert (end - start).days == 6


def test_ui_dates_round_trip_as_day_month_year():
    assert format_ui_date(date(2026, 12, 2)) == "02/12/2026"
    assert format_ui_date(date(2026, 12, 8)) == "08/12/2026"
    assert parse_user_date("02/12/2026") == date(2026, 12, 2)
    assert parse_user_date("2026-12-08") == date(2026, 12, 8)
    with pytest.raises(Exception):
        parse_user_date("31/02/2026")


def test_tuesday_still_uses_the_previous_closed_week():
    start, end = closed_week(date(2026, 12, 8))
    assert start.isoformat() == "2026-11-25"
    assert end.isoformat() == "2026-12-01"
    assert end.weekday() == 1
    assert start.weekday() == 2


def test_closed_week_matches_current_week_range_examples():
    assert closed_week(date(2026, 9, 11)) == (date(2026, 9, 2), date(2026, 9, 8))
    assert closed_week(date(2026, 9, 16)) == (date(2026, 9, 9), date(2026, 9, 15))
    assert closed_week(date(2026, 9, 15)) == (date(2026, 9, 2), date(2026, 9, 8))


def test_range_is_not_monday_to_sunday():
    start, end = closed_week(date(2026, 12, 9))
    assert (start, end) != (date(2026, 12, 7), date(2026, 12, 13))
    assert (start, end) != (date(2026, 11, 30), date(2026, 12, 6))


def test_scheduled_range_ignores_saved_manual_dates():
    saved = (date(2026, 1, 1), date(2026, 1, 7))
    assert scheduled_range(date(2026, 12, 9), *saved) == (
        date(2026, 12, 2),
        date(2026, 12, 8),
    )
    assert manual_range(date(2026, 12, 9), *saved) == (
        date(2026, 12, 2),
        date(2026, 12, 8),
    )
    assert manual_range(date(2026, 12, 16), None, None) == (
        date(2026, 12, 9),
        date(2026, 12, 15),
    )


def test_sentence_uses_the_coming_send_day_and_excludes_it():
    send_on, start, end = preview_window(date(2026, 12, 9), 2, 7)
    assert (send_on, start, end) == (
        date(2026, 12, 9),
        date(2026, 12, 2),
        date(2026, 12, 8),
    )
    assert send_on not in (start, end)
    assert (send_on - start).days == 7
    assert send_sentence(send_on, start, end) == (
        "Se enviará este mensaje el miércoles 9 de diciembre "
        "con las tarjas del miércoles 2 de diciembre al martes 8 de diciembre."
    )
    coming, coming_start, coming_end = preview_window(date(2026, 12, 8), 2, 7)
    assert (coming, coming_start, coming_end) == (send_on, start, end)


def test_wednesday_window_follows_the_stored_time():
    stored = parse_hhmm("11:30")
    assert due_on_wednesday(date(2026, 12, 9), time(11, 30), stored)
    assert due_on_wednesday(date(2026, 12, 9), time(11, 59), stored)
    assert not due_on_wednesday(date(2026, 12, 9), time(12, 0), stored)
    assert not due_on_wednesday(date(2026, 12, 9), time(11, 29), stored)
    assert not due_on_wednesday(date(2026, 12, 9), time(8, 0), stored)
    assert not due_on_wednesday(date(2026, 12, 8), time(11, 30), stored)
    early = parse_hhmm("11:10")
    assert due_on_wednesday(date(2026, 12, 9), time(11, 30), early)
    assert not due_on_wednesday(date(2026, 12, 9), time(12, 0), early)
    late = parse_hhmm("11:40")
    assert not due_on_wednesday(date(2026, 12, 9), time(11, 30), late)
    assert due_on_wednesday(date(2026, 12, 9), time(12, 0), late)


def test_catalog_contractor_without_tarjas_is_listed_and_not_sent():
    farms = [Farm("3", "ZUÑIGA", "120363215306582641@g.us")]
    files = roster_files(
        [{"empresa": "ZUÑIGA", "contractor": "HERBI ML SPA", "row_count": 5}],
        farms,
        [
            {"farm_id": "3", "contractor": "HERBI ML SPA"},
            {"farm_id": "3", "contractor": "Herbi ML SPA"},
            {"farm_id": "3", "contractor": "AGRICOLA CATEJO SPA"},
        ],
    )
    by_name = {item.contractor: item.row_count for item in files}
    assert by_name["HERBI ML SPA"] == 5
    assert by_name["AGRICOLA CATEJO SPA"] == 0
    assert len(files) == 2
    assert [item.contractor for item in select_files(files, None)] == ["HERBI ML SPA"]


def test_skip_contractors_without_rows():
    files = [
        _file("3", "AGROSERVICIOS C Y G SPA", 4, "120363215306582641@g.us"),
        _file("3", "SIN FILAS", 0, "120363215306582641@g.us"),
    ]
    chosen = select_files(files, None)
    assert [item.contractor for item in chosen] == ["AGROSERVICIOS C Y G SPA"]
    assert select_files(files, [("3", "SIN FILAS")]) == []


def test_one_message_per_farm_skips_empty_files():
    zuniga = "120363215306582641@g.us"
    isla = "120363211224471586@g.us"
    files = [
        _file("3", "AGROSERVICIOS C Y G SPA", 4, zuniga),
        _file("3", "VACIO", 0, zuniga),
        _file("2", "OTRO", 2, isla, empresa="ISLA DE MAIPO"),
    ]
    batches = plan_batches(
        mode="manual",
        files=files,
        message=DEFAULT_MESSAGE,
        trial_group=TRIAL_GROUP_ID,
        blocked=set(FARM_GROUP_IDS),
    )
    assert len(batches) == 2
    assert all(batch.send for batch in batches)
    assert {batch.group_id for batch in batches} == {zuniga, isla}
    by_farm = {batch.farm_id: [item.contractor for item in batch.files] for batch in batches}
    assert by_farm["3"] == ["AGROSERVICIOS C Y G SPA"]
    assert by_farm["2"] == ["OTRO"]
    assert batches[0].message == "Buenos días, por favor revisar las tarjas enviamos por contratistas de ZUÑIGA:"
    assert batches[1].message == "Buenos días, por favor revisar las tarjas enviamos por contratistas de ISLA DE MAIPO:"


def test_farm_match_folds_accents():
    farms = [Farm("3", "Zúñiga", "120363215306582641@g.us")]
    files = assign_files(
        [
            {"empresa": "ZUÑIGA", "contractor": "AGROSERVICIOS C Y G SPA", "row_count": 4},
            {"empresa": "Otro predio", "contractor": "Nadie", "row_count": 2},
        ],
        farms,
    )
    assert len(files) == 1
    assert files[0].farm_id == "3"
    assert files[0].empresa == "ZUÑIGA"


def test_trial_destination_refuses_the_four_farm_groups():
    blocked = set(FARM_GROUP_IDS)
    assert len(FARM_GROUP_IDS) == 4
    for group_id in FARM_GROUP_IDS:
        with pytest.raises(ValueError):
            trial_destination(group_id, blocked)
    assert trial_destination(TRIAL_GROUP_ID, blocked) == TRIAL_GROUP_ID
    with pytest.raises(ValueError):
        trial_destination(TRIAL_GROUP_ID, blocked | {TRIAL_GROUP_ID})


def test_document_fingerprint_changes_when_the_numbers_change():
    same = compose_document_fingerprint("row-a", 10, 13000, 15000)
    assert same == compose_document_fingerprint("row-a", 10, 13000, 15000)
    assert same != compose_document_fingerprint("row-b", 10, 13000, 15000)
    assert same != compose_document_fingerprint("row-a", 11, 13000, 15000)
    assert same != compose_document_fingerprint("row-a", 10, 14000, 15000)
    assert document_status(same, None) is None
    assert document_status(None, same) is None
    assert document_status(same, same) == "sin_cambios"
    assert document_status(compose_document_fingerprint("row-b", 10, 0, 0), same) == "actualizado"
    assert status_against_send(same, None, False) == (None, False)
    assert status_against_send(same, None, True) == ("sin_cambios", True)
    assert status_against_send(None, None, True) == (None, False)
    assert status_against_send(same, same, True) == ("sin_cambios", False)
    changed = compose_document_fingerprint("row-b", 10, 0, 0)
    assert status_against_send(changed, same, True) == ("actualizado", False)
    sql = SQL.read_text(encoding="utf-8")
    assert "intranet.reporte_huella" in sql
    assert "reporte_huella_semana_uk" in sql
    assert "remember_documents" in JOB_CLI.read_text(encoding="utf-8")
    import inspect

    from controllers.reporte_contratistas_controller import _dispatch

    dispatch = inspect.getsource(_dispatch)
    assert "if not trial and outcome.get(\"sent_contractors\")" in dispatch
    assert "remember_documents(" in dispatch


def test_personal_destination_is_a_chilean_mobile():
    blocked = set(FARM_GROUP_IDS)
    assert personal_destination("9 8765 4321", blocked) == "56987654321"
    assert personal_destination("+56 9 8765 4321", blocked) == "56987654321"
    assert personal_destination("0056987654321", blocked) == "56987654321"
    for group_id in list(FARM_GROUP_IDS) + [TRIAL_GROUP_ID, "56287654321", ""]:
        with pytest.raises(TrialPhoneError):
            personal_destination(group_id, blocked)


def test_trial_plan_never_uses_a_farm_group():
    files = [
        _file("3", "AGROSERVICIOS C Y G SPA", 4, "120363215306582641@g.us"),
        _file("1", "TALAGANTE SPA", 1, "120363191644275295@g.us", empresa="TALAGANTE"),
    ]
    batches = plan_batches(
        mode="trial",
        files=files,
        message=DEFAULT_MESSAGE,
        trial_group=TRIAL_GROUP_ID,
        blocked=set(FARM_GROUP_IDS),
    )
    assert len(batches) == 1
    assert batches[0].group_id == TRIAL_GROUP_ID
    assert batches[0].group_id not in FARM_GROUP_IDS
    assert len(batches[0].files) == 2
    marked = plan_batches(
        mode="trial",
        files=files,
        message=DEFAULT_MESSAGE,
        trial_group=TRIAL_GROUP_ID,
        blocked=set(FARM_GROUP_IDS),
        selected=[("3", "AGROSERVICIOS C Y G SPA")],
    )
    assert [item.contractor for item in marked[0].files] == ["AGROSERVICIOS C Y G SPA"]
    assert marked[0].group_id == TRIAL_GROUP_ID
    with pytest.raises(ValueError):
        plan_batches(
            mode="trial",
            files=files,
            message=DEFAULT_MESSAGE,
            trial_group="120363215306582641@g.us",
            blocked=set(FARM_GROUP_IDS),
        )


def test_saved_message_template_is_not_rewritten():
    custom = "Texto guardado por el administrador"
    assert preserve_message(custom) == custom
    assert preserve_message("  ") == DEFAULT_MESSAGE
    assert preserve_message(None) == DEFAULT_MESSAGE
    batches = plan_batches(
        mode="manual",
        files=[_file("3", "AGROSERVICIOS C Y G SPA", 1, "120363215306582641@g.us")],
        message=preserve_message(custom),
        trial_group=TRIAL_GROUP_ID,
        blocked=set(FARM_GROUP_IDS),
    )
    assert batches[0].message == custom
    legacy = "Buenos días, por favor revisar las tarjas enviamos por contratistas:"
    upgraded = plan_batches(
        mode="manual",
        files=[_file("3", "AGROSERVICIOS C Y G SPA", 1, "120363215306582641@g.us")],
        message=legacy,
        trial_group=TRIAL_GROUP_ID,
        blocked=set(FARM_GROUP_IDS),
    )
    assert upgraded[0].message == (
        "Buenos días, por favor revisar las tarjas enviamos por contratistas de ZUÑIGA:"
    )
    sql = SQL.read_text(encoding="utf-8")
    assert DEFAULT_MESSAGE in sql
    assert "ON CONFLICT (id) DO NOTHING" in sql
    assert "UPDATE" not in sql.upper()
    assert "alerta-reporte-contratistas" in sql
    assert "alerta-tarjas" not in sql


def test_scheduled_send_keeps_capachos_without_tarjas():
    job = JOB_CLI.read_text(encoding="utf-8")
    assert "apply_cosecha(" in job
    assert "cosecha_contractors(" in job
    only_capachos = ContractorFile(
        farm_id="3",
        farm_name="ZUÑIGA",
        group_id="120363215306582641@g.us",
        contractor="GUILLERMO GOMEZ RAMIREZ",
        empresa="ZUÑIGA",
        row_count=0,
        has_cosecha=True,
        capachos=9504,
    )
    both = _file("3", "SERVICIOS AGRICOLAS PLP SPA", 117, "120363215306582641@g.us")
    batches = plan_batches(
        mode="scheduled",
        files=[only_capachos, both],
        message=DEFAULT_MESSAGE,
        trial_group=TRIAL_GROUP_ID,
        blocked=set(FARM_GROUP_IDS),
    )
    assert len(batches) == 1
    assert batches[0].send
    names = [item.contractor for item in batches[0].files]
    assert names == ["GUILLERMO GOMEZ RAMIREZ", "SERVICIOS AGRICOLAS PLP SPA"]


def test_alert_id_is_outside_the_registration_job():
    assert ALERT_ID == "alerta-reporte-contratistas"
    assert not ALERT_ID.startswith("alerta-tarjas")
    registration = REGISTRATION_CLI.read_text(encoding="utf-8")
    assert 'startswith("alerta-tarjas")' in registration
    job = JOB_CLI.read_text(encoding="utf-8")
    assert 'args != ["run"]' in job
    assert '"trial"' not in job
    assert "'trial'" not in job
    assert '"prueba"' not in job


def test_weekly_pdf_is_the_contractor_download_without_tractoristas():
    import inspect

    import controllers.reports_controller as reports
    import services.contractor_report_pdf as pdf

    where, _params = pdf.detalle_where(date(2026, 12, 2), date(2026, 12, 8))
    assert "fecha::date BETWEEN" in where
    assert "estado = 'Aprobado'" in where
    assert "tractorista" in where.lower()
    contractor_ids = [
        item["id"]
        for item in reports.AVAILABLE_REPORTS
        if item["category"] == "Tarjas — Contratistas"
    ]
    tractor_ids = [
        item["id"]
        for item in reports.AVAILABLE_REPORTS
        if item["category"] == "Tarjas — Tractoristas"
    ]
    assert pdf.contractor_report_ids() == tuple(contractor_ids)
    assert not set(pdf.contractor_report_ids()) & set(tractor_ids)
    assert "render_bulk_pdf(" in inspect.getsource(reports.bulk_pdf_download)
    assert "render_bulk_pdf(" in inspect.getsource(pdf.render_detalle_pdf)


def test_cosecha_only_contractor_is_sent_and_tractorista_only_is_not():
    farms = [Farm("3", "ZUÑIGA", "120363215306582641@g.us")]
    files = apply_cosecha(
        roster_files(
            [{"empresa": "ZUÑIGA", "contractor": "HERBI ML SPA", "row_count": 5}],
            farms,
            [{"farm_id": "3", "contractor": "AGRICOLA CATEJO SPA"}],
        ),
        [
            {"empresa": "ZUÑIGA", "contractor": "SERVICIOS AGRICOLAS PLP SPA", "capachos": 12179},
            {"empresa": "ZUÑIGA", "contractor": "HERBI ML SPA", "capachos": 40},
        ],
        farms,
    )
    by_name = {item.contractor: item for item in files}
    assert by_name["HERBI ML SPA"].row_count == 5
    assert by_name["HERBI ML SPA"].has_cosecha
    assert by_name["SERVICIOS AGRICOLAS PLP SPA"].row_count == 0
    assert by_name["SERVICIOS AGRICOLAS PLP SPA"].has_cosecha
    assert by_name["SERVICIOS AGRICOLAS PLP SPA"].capachos == 12179
    assert by_name["HERBI ML SPA"].capachos == 40
    assert by_name["AGRICOLA CATEJO SPA"].row_count == 0
    assert not by_name["AGRICOLA CATEJO SPA"].has_cosecha
    sent = [item.contractor for item in select_files(files, None)]
    assert sent == ["HERBI ML SPA", "SERVICIOS AGRICOLAS PLP SPA"]


def test_pdf_filename_matches_the_sample():
    assert pdf_filename("AGROSERVICIOS C Y G SPA", "ZUÑIGA") == (
        "AGROSERVICIOS C Y G SPA (ZUÑIGA).pdf"
    )


def test_page_lives_inside_alertas_tarjas():
    html = PAGE.read_text(encoding="utf-8")
    nav = NAV.read_text(encoding="utf-8")
    script = PAGE_JS.read_text(encoding="utf-8")
    for banned in ("fil-empresa", "fil-contratista", "fil-from", "fil-to"):
        assert banned not in html
        assert banned not in script
    assert 'extends "base.html"' in html
    assert "data-skip-auto-report" in html
    assert 'id="rpt-settings"' in html
    assert 'id="rpt-active"' in html
    assert 'id="al-panel-semanal"' in html
    assert 'id="rpt-send-day"' in html
    assert 'id="rpt-days-before"' in html
    assert 'id="rpt-week"' in html
    assert "Cada miércoles" in html
    assert "No incluye el día de envío" in html
    assert "Reporte semanal por contratista" in html
    assert "<th>Tarjas</th>" in html
    assert "<th>Capachos</th>" in html
    assert 'id="rpt-only-data" checked' in html
    assert "Mostrar los que tienen datos" in html
    assert "onlyDataEl.checked" in script
    assert 'id="rpt-confirm"' in html
    assert "window.confirm" not in script
    assert "Confirma el envío a los grupos" in script
    assert "Confirma el envío de prueba" in script
    assert "<th>Filas</th>" not in html
    assert 'id="rpt-from"' not in html
    assert "reporte_contratistas.js" in html
    assert "/utilidades/reporte-contratistas" not in nav
    assert 'id="rpt-confirm-phone"' in html
    assert "Tu WhatsApp" in html
    assert "donar.trialPhone" in script
    assert "document_status" in script
    assert "Actualizado" in script
    assert "Sin cambios" in script
    assert "actualizados" in script
    assert "56912345678" in script
    assert "No se va a enviar" in script
    assert "Enviar seleccionados" not in html
    assert 'id="rpt-send"' in html
    assert "Desde " in script
    assert "{campo} es el nombre del campo" in html
    assert "split('{campo}')" in script


def test_document_helper_refuses_farm_groups_without_http(monkeypatch):
    monkeypatch.setenv("WHAPI_URL", "https://example.invalid")
    monkeypatch.setenv("WHAPI_TOKEN", "test-token-not-real")

    class Sink:
        def post(self, *args, **kwargs):
            raise AssertionError("http")

    sink = Sink()
    blocked = set(FARM_GROUP_IDS)
    for group_id in FARM_GROUP_IDS:
        with pytest.raises(ValueError) as caught:
            post_text(group_id, DEFAULT_MESSAGE, allow_farms=False, blocked=blocked, client=sink)
        assert "test-token-not-real" not in str(caught.value)
        with pytest.raises(ValueError):
            post_document(
                group_id,
                "AGROSERVICIOS C Y G SPA (ZUÑIGA).pdf",
                b"%PDF",
                allow_farms=False,
                blocked=blocked,
                client=sink,
            )


def test_personal_phone_posts_digits_and_a_group_does_not(monkeypatch):
    monkeypatch.setenv("WHAPI_URL", "https://example.invalid")
    monkeypatch.setenv("WHAPI_TOKEN", "test-token-not-real")
    seen = {}

    class Sink:
        def post(self, endpoint, headers=None, json=None):
            seen["endpoint"] = endpoint
            seen["to"] = json["to"]

            class Response:
                status_code = 200
                text = ""

            return Response()

    status, _body = post_text(
        "+56 9 8765 4321",
        "hola",
        personal=True,
        blocked=set(FARM_GROUP_IDS),
        client=Sink(),
    )
    assert status == 200
    assert seen["to"] == "56987654321"
    assert seen["endpoint"].endswith("/messages/text")
    assert "test-token-not-real" not in seen["endpoint"]

    class Boom:
        def post(self, *args, **kwargs):
            raise AssertionError("http")

    for raw in (TRIAL_GROUP_ID, "120363215306582641@g.us", "56287654321", ""):
        with pytest.raises(TrialPhoneError):
            post_text(raw, "hola", personal=True, blocked=set(FARM_GROUP_IDS), client=Boom())
        with pytest.raises(TrialPhoneError):
            post_document(
                raw,
                "AGROSERVICIOS C Y G SPA (ZUÑIGA).pdf",
                b"%PDF",
                personal=True,
                blocked=set(FARM_GROUP_IDS),
                client=Boom(),
            )
    with pytest.raises(ValueError):
        post_text(
            "56987654321",
            "hola",
            allow_farms=False,
            blocked=set(FARM_GROUP_IDS),
            client=Boom(),
        )


def test_trial_route_uses_the_phone_and_the_farm_route_does_not():
    import inspect

    from controllers.reporte_contratistas_controller import send_reporte_contratistas
    from controllers.reporte_contratistas_controller import trial_reporte_contratistas
    from controllers.reporte_contratistas_controller import _dispatch

    assert "phone=body.phone" in inspect.getsource(trial_reporte_contratistas)
    assert "phone" not in inspect.getsource(send_reporte_contratistas)
    dispatch = inspect.getsource(_dispatch)
    assert "if not trial:" in dispatch
    assert "phone = None" in dispatch


def test_missing_token_does_not_post(monkeypatch):
    monkeypatch.delenv("WHAPI_TOKEN", raising=False)
    monkeypatch.delenv("WHAPI_URL", raising=False)

    class Sink:
        def post(self, *args, **kwargs):
            raise AssertionError("http")

    with pytest.raises(WhapiConfigError):
        post_text(
            TRIAL_GROUP_ID,
            DEFAULT_MESSAGE,
            allow_farms=False,
            blocked=set(FARM_GROUP_IDS),
            client=Sink(),
        )


def test_routes_are_registered():
    from controllers.reporte_contratistas_controller import router

    paths = {route.path for route in router.routes}
    assert "/utilidades/reporte-contratistas" in paths
    assert "/api/utilidades/reporte-contratistas" in paths
    assert "/api/utilidades/reporte-contratistas/send" in paths
    assert "/api/utilidades/reporte-contratistas/trial" in paths
