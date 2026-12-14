"""{contratista} tag in the saved alert text (issue #206). No database and no Whapi."""

from datetime import date, datetime

from alerta_tarjas.decision import WEEKDAYS
from alerta_tarjas.decision import Farm
from alerta_tarjas.decision import PaymentRow
from alerta_tarjas.decision import combine_messages
from alerta_tarjas.decision import contractor_list
from alerta_tarjas.decision import missing
from alerta_tarjas.decision import plan
from alerta_tarjas.decision import render_message

ZUNIGA = "120363215306582641@g.us"
DAY = date(2026, 12, 10)  # Thursday
TAGGED = "Alerta tarjas registro. El {fecha} en {campo} no hay tarjas de:\n{contratista}"
PLAIN = "Alerta tarjas registro. Ayer {fecha} no hay tarjas registradas en {campo}."


def _row(contractor, worker="", payment_type="Trato"):
    return PaymentRow(contractor, payment_type, worker)


def _farm(group=ZUNIGA):
    return Farm("3", "Zúñiga", group, True, {day: True for day in WEEKDAYS})


def test_missing_counts_contractors_by_company_and_tractoristas_by_person():
    day = [_row("AGRO CYG", "Ana"), _row("KONTROLAG", "Luis Soto", "Tractorista")]
    recent = [
        _row("agro cyg", "Otro"),
        _row("LOS ROBLES", "Pedro"),
        _row("KONTROLAG", "Pedro Rojas", "Tractorista"),
        _row("", "pedro rojas", "tractorista "),
    ]
    assert missing(day, recent) == (["LOS ROBLES"], ["Pedro Rojas"])
    assert contractor_list(day, recent) == "• LOS ROBLES\n• Pedro Rojas (tractorista)"
    assert contractor_list(day, day) == ""


def test_render_replaces_the_tag():
    text = render_message(TAGGED, "Zúñiga", DAY, "• LOS ROBLES")
    assert text == (
        "Alerta tarjas registro. El jueves 10 de diciembre de 2026 en Zúñiga no hay tarjas de:\n"
        "• LOS ROBLES"
    )


def _plan(template, has_rows, listed):
    return plan(
        [_farm()],
        yesterday=DAY,
        alert_active=True,
        has_rows=lambda name, day: has_rows,
        already_sent=lambda farm_id, day: False,
        template=template,
        contractors=lambda name, day: listed,
    )[0]


def test_tag_sends_the_list_on_a_day_with_tarjas():
    action = _plan(TAGGED, True, "• LOS ROBLES")
    assert action.send and action.reason == "enviado"
    assert action.message.endswith("no hay tarjas de:\n• LOS ROBLES")


def test_tag_with_nobody_missing_sends_nothing():
    action = _plan(TAGGED, True, "")
    assert not action.send and action.reason == "con_registro"


def test_tag_cannot_turn_off_the_empty_farm_alert():
    action = _plan(TAGGED, False, "")
    assert action.send
    assert action.message.endswith("no hay tarjas de:\n• Todo el campo")
    with_list = _plan(TAGGED, False, "• LOS ROBLES")
    assert with_list.message.endswith("• LOS ROBLES")


def test_without_the_tag_nothing_changes():
    assert _plan(PLAIN, True, "• LOS ROBLES").reason == "con_registro"
    action = _plan(PLAIN, False, "• LOS ROBLES")
    assert action.send and "LOS ROBLES" not in action.message


class _Conn:
    def commit(self):
        pass

    def rollback(self):
        pass


def test_one_whatsapp_for_two_days(monkeypatch):
    from alerta_tarjas import cli

    saturday, sunday = date(2026, 12, 5), date(2026, 12, 6)
    sends, rows = [], []
    monkeypatch.setattr(cli, "tarjas_names", lambda conn, day: {"ZUNIGA"} if day == saturday else set())
    monkeypatch.setattr(
        cli, "payment_rows",
        lambda conn, start, end: {
            ("ZUNIGA", saturday): [_row("AGRO CYG", "Ana")],
            ("ZUNIGA", date(2026, 12, 4)): [_row("AGRO CYG", "Ana"), _row("LOS ROBLES", "Pedro")],
        },
    )
    monkeypatch.setattr(cli, "already_sent", lambda *a: False)
    monkeypatch.setattr(cli, "already_noted", lambda *a: False)
    monkeypatch.setattr(cli, "lock_send", lambda *a: None)
    monkeypatch.setattr(cli, "insert_send", lambda conn, **kw: rows.append(kw))
    monkeypatch.setattr(cli, "post_text", lambda to, body, allow_farms: (sends.append((to, body)) or (200, "{}")))
    farm = _farm()
    alert = {"id": "alerta-tarjas-registro", "mensaje": TAGGED}
    failed = cli._run_unified(_Conn(), alert, {saturday: [farm], sunday: [farm]}, datetime(2026, 12, 7, 8))
    assert not failed
    assert len(sends) == 1
    to, body = sends[0]
    assert to == ZUNIGA
    assert body.index("sábado 5") < body.index("domingo 6")
    assert "• LOS ROBLES" in body and "• AGRO CYG" in body
    assert [(r["reviewed_on"], r["reason"], r["sent"]) for r in rows] == [
        (saturday, "enviado", True),
        (sunday, "enviado", True),
    ]


def test_combine_skips_empty_blocks():
    assert combine_messages(["a", "", "b"]) == "a\n\n———\n\nb"
