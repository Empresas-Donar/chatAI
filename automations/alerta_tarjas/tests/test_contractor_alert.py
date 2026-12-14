"""Per contractor no-tarjas alert (issue #206). No database and no Whapi."""

from datetime import date, datetime

from alerta_tarjas.decision import WEEKDAYS
from alerta_tarjas.decision import Farm
from alerta_tarjas.decision import PaymentRow
from alerta_tarjas.decision import combine_messages
from alerta_tarjas.decision import missing
from alerta_tarjas.decision import missing_message
from alerta_tarjas.decision import plan

ZUNIGA = "120363215306582641@g.us"
DAY = date(2026, 12, 10)  # Thursday


def _row(contractor, worker="", payment_type="Trato"):
    return PaymentRow(contractor, payment_type, worker)


def _farm(group=ZUNIGA):
    return Farm("3", "Zúñiga", group, True, {day: True for day in WEEKDAYS})


def test_missing_lists_who_had_tarjas_in_the_lookback_only():
    day = [_row("AGRO CYG", "Ana")]
    recent = [
        _row("agro cyg", "Ana"),
        _row("LOS ROBLES", "Pedro"),
        _row("", "Juan Pérez", payment_type="Tractorista"),
        _row("", "juan perez", payment_type="tractorista "),
    ]
    assert missing(day, recent) == (["LOS ROBLES"], ["Juan Pérez"])


def test_tractorista_is_the_person_not_the_contractor():
    day = [_row("KONTROLAG", "Luis Soto", payment_type="Tractorista")]
    recent = [_row("KONTROLAG", "Juan Pérez", payment_type="Tractorista")]
    assert missing(day, recent) == ([], ["Juan Pérez"])


def test_message_names_each_one_without_amounts():
    text = missing_message(
        "Zúñiga",
        DAY,
        [_row("AGRO CYG", "Ana")],
        [_row("LOS ROBLES", "Pedro"), _row("", "Juan Pérez", payment_type="Tractorista")],
    )
    assert text.startswith("Alerta tarjas registro. El jueves 10 de diciembre de 2026 en Zúñiga")
    assert "• LOS ROBLES" in text
    assert "• Juan Pérez (tractorista)" in text
    assert "APROBADO" not in text
    assert "$" not in text


def test_no_message_when_everyone_registered():
    rows = [_row("AGRO CYG", "Ana")]
    assert missing_message("Zúñiga", DAY, rows, rows) is None


def _plan(has_rows, text, group=ZUNIGA):
    return plan(
        [_farm(group)],
        yesterday=DAY,
        alert_active=True,
        has_rows=lambda name, day: has_rows,
        already_sent=lambda farm_id, day: False,
        per_contractor=None if text is False else (lambda name, day: text),
    )


def test_plan_sends_when_a_contractor_stopped():
    actions = _plan(True, "faltan")
    assert actions[0].send and actions[0].reason == "enviado" and actions[0].message == "faltan"


def test_plan_stays_quiet_when_nobody_is_missing():
    actions = _plan(True, None)
    assert not actions[0].send and actions[0].reason == "con_registro"


def test_plan_without_the_switch_is_the_old_alert():
    assert _plan(True, False)[0].reason == "con_registro"
    assert "no hay tarjas" in _plan(False, False)[0].message


def test_plan_keeps_the_farm_message_when_the_day_is_empty():
    actions = _plan(False, "faltan")
    assert actions[0].send and "no hay tarjas" in actions[0].message


def test_plan_without_group_is_recorded_not_sent():
    actions = _plan(True, "faltan", group=None)
    assert not actions[0].send and actions[0].reason == "sin_grupo"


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
    alert = {"id": "alerta-tarjas-registro", "mensaje": None}
    failed = cli._run_unified(_Conn(), alert, {saturday: [farm], sunday: [farm]}, datetime(2026, 12, 7, 8))
    assert not failed
    assert len(sends) == 1
    to, body = sends[0]
    assert to == ZUNIGA
    assert "• LOS ROBLES" in body and "domingo 6 de diciembre" in body
    assert body.index("sábado 5") < body.index("domingo 6")
    assert [(r["reviewed_on"], r["reason"], r["sent"]) for r in rows] == [
        (saturday, "enviado", True),
        (sunday, "enviado", True),
    ]


def test_combine_skips_empty_blocks():
    assert combine_messages(["a", "", "b"]) == "a\n\n———\n\nb"


def test_reminder_command_is_gone():
    from alerta_tarjas import cli

    assert cli.main(["reminder"]) == 2
