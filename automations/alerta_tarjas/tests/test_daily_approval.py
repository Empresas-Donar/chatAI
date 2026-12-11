"""Daily approval summary (issue #206). No database and no Whapi."""

from datetime import date

from alerta_tarjas.decision import WEEKDAYS
from alerta_tarjas.decision import Farm
from alerta_tarjas.decision import PaymentRow
from alerta_tarjas.decision import missing
from alerta_tarjas.decision import plan
from alerta_tarjas.decision import summarize
from alerta_tarjas.decision import summary_message

ZUNIGA = "120363215306582641@g.us"
DAY = date(2026, 12, 10)  # Thursday


def _row(contractor, worker="", labor="PODA", payment_type="Trato", hours=0, people=0, machine=""):
    return PaymentRow(contractor, payment_type, worker, labor, hours, people, machine)


def _farm(group=ZUNIGA):
    return Farm("3", "Zúñiga", group, True, {day: True for day in WEEKDAYS})


def test_summary_counts_people_and_tractor_hours_without_amounts():
    rows = [
        _row("AGRO CYG", "Ana"),
        _row("AGRO CYG", "ana ", labor="amarra"),
        _row("AGRO CYG", "Luis"),
        _row("LOS ROBLES", "", people=5),
        _row("", "Juan Pérez", labor="Rastraje", payment_type="Tractorista", hours=4.5, machine="T12"),
        _row("", "Juan Pérez", labor="Rastraje", payment_type="tractorista ", hours=4, machine="T12"),
    ]
    contractors, tractors = summarize(rows)
    assert contractors == [
        {"name": "AGRO CYG", "people": 2, "labors": ["AMARRA", "PODA"]},
        {"name": "LOS ROBLES", "people": 5, "labors": ["PODA"]},
    ]
    assert tractors == [{"name": "Juan Pérez", "hours": 8.5, "machines": ["T12"]}]
    text = summary_message("Zúñiga", DAY, rows, [])
    assert text.startswith("Tarjas del jueves 10 de diciembre de 2026, Zúñiga")
    assert "• AGRO CYG: 2 personas · AMARRA, PODA" in text
    assert "• Juan Pérez: 8,5 h · T12" in text
    assert "APROBADO" in text
    assert "$" not in text


def test_missing_lists_who_had_tarjas_in_the_lookback_only():
    day = [_row("AGRO CYG", "Ana")]
    recent = [
        _row("agro cyg", "Ana"),
        _row("LOS ROBLES", "Pedro"),
        _row("", "Juan Pérez", payment_type="Tractorista", hours=8),
    ]
    assert missing(day, recent) == (["LOS ROBLES"], ["Juan Pérez"])
    text = summary_message("Zúñiga", DAY, day, recent)
    assert "• LOS ROBLES" in text
    assert "• Juan Pérez (tractorista)" in text


def test_plan_sends_the_summary_on_a_day_with_tarjas():
    actions = plan(
        [_farm()],
        yesterday=DAY,
        alert_active=True,
        has_rows=lambda name, day: True,
        already_sent=lambda farm_id, day: False,
        summary=lambda name, day: f"resumen {name}",
    )
    assert len(actions) == 1
    assert actions[0].send and actions[0].reason == "enviado"
    assert actions[0].message == "resumen Zúñiga"


def test_plan_without_daily_approval_stays_quiet_on_a_day_with_tarjas():
    actions = plan(
        [_farm()],
        yesterday=DAY,
        alert_active=True,
        has_rows=lambda name, day: True,
        already_sent=lambda farm_id, day: False,
    )
    assert not actions[0].send and actions[0].reason == "con_registro"


def test_plan_with_daily_approval_keeps_the_no_tarjas_message():
    actions = plan(
        [_farm()],
        yesterday=DAY,
        alert_active=True,
        has_rows=lambda name, day: False,
        already_sent=lambda farm_id, day: False,
        summary=lambda name, day: "resumen",
    )
    assert actions[0].send
    assert "no hay tarjas" in actions[0].message


def test_plan_summary_without_group_is_recorded_not_sent():
    actions = plan(
        [_farm(group=None)],
        yesterday=DAY,
        alert_active=True,
        has_rows=lambda name, day: True,
        already_sent=lambda farm_id, day: False,
        summary=lambda name, day: "resumen",
    )
    assert not actions[0].send and actions[0].reason == "sin_grupo"


from alerta_tarjas.decision import APPROVAL_FOOTER  # noqa: E402
from alerta_tarjas.decision import PendingDay  # noqa: E402
from alerta_tarjas.decision import combine_messages  # noqa: E402
from alerta_tarjas.decision import escalation_message  # noqa: E402
from alerta_tarjas.decision import reminder_message  # noqa: E402
from alerta_tarjas.decision import reminder_split  # noqa: E402


def test_one_message_per_group_with_the_ask_once():
    saturday = summary_message("Zúñiga", date(2026, 12, 5), [_row("AGRO CYG", "Ana")], [], footer=False)
    sunday = "Alerta tarjas registro. Ayer domingo 6 de diciembre de 2026 no hay tarjas registradas en Zúñiga."
    text = combine_messages([saturday, sunday], approval=True)
    assert text.index("sábado 5") < text.index("domingo 6")
    assert text.count("APROBADO") == 1
    assert text.endswith(APPROVAL_FOOTER)
    assert APPROVAL_FOOTER not in combine_messages([sunday], approval=False)


def test_summary_without_footer_has_no_ask():
    assert "APROBADO" not in summary_message("Zúñiga", DAY, [_row("AGRO CYG", "Ana")], [], footer=False)


def test_reminder_today_and_escalation_after_a_day():
    today = date(2026, 12, 11)
    pending = [
        PendingDay(date(2026, 12, 10), today),
        PendingDay(date(2026, 12, 9), date(2026, 12, 10)),
        PendingDay(date(2026, 12, 6), date(2026, 12, 8)),
    ]
    remind, escalate = reminder_split(pending, today)
    assert remind == [date(2026, 12, 10)]
    assert escalate == [date(2026, 12, 6), date(2026, 12, 9)]
    assert "jueves 10 de diciembre de 2026" in reminder_message("Zúñiga", remind)
    assert escalation_message("Zúñiga", escalate, True).startswith("Encargado de campo:")
    assert not escalation_message("Zúñiga", escalate, False).startswith("Encargado")


def test_reminder_is_a_known_command(monkeypatch):
    from alerta_tarjas import cli

    monkeypatch.setattr(cli, "execute_reminder", lambda: 0)
    assert cli.main(["reminder"]) == 0
    assert cli.main(["otra"]) == 2


class _Conn:
    def commit(self):
        pass

    def rollback(self):
        pass


def test_unified_run_sends_one_whatsapp_for_two_days(monkeypatch):
    from datetime import datetime

    from alerta_tarjas import cli

    saturday, sunday = date(2026, 12, 5), date(2026, 12, 6)
    sends, rows = [], []
    monkeypatch.setattr(cli, "tarjas_names", lambda conn, day: {"ZUNIGA"} if day == saturday else set())
    monkeypatch.setattr(
        cli, "payment_rows",
        lambda conn, start, end: {("ZUNIGA", saturday): [_row("AGRO CYG", "Ana")]},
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
    assert "AGRO CYG" in body and "domingo 6 de diciembre" in body
    assert body.count("APROBADO") == 1
    assert [(r["reviewed_on"], r["reason"], r["sent"]) for r in rows] == [
        (saturday, "enviado", True),
        (sunday, "enviado", True),
    ]
