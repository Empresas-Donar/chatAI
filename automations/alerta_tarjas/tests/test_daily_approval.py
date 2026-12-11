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
