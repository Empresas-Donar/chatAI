"""Issue 203: running Wednesday–Tuesday week on the dashboard; Chat IA under Utilidades.

Tarjas money is Costo Empresa (Trato × 1.45, Al día × 1.50, others × 1.0).
Harvest money is the piece rate and the daily floor, without those factors.

Run:
    cd chatai && pytest tests/test_203_dashboard_semana.py -v
"""

import asyncio
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import controllers.dashboard_controller as dash  # noqa: E402
from services import dashboard_semana as ds  # noqa: E402

D = datetime.date


# ── Week math ──────────────────────────────────────────────────────────

def test_friday_shows_wednesday_to_tuesday_with_three_elapsed_days():
    week = ds.close_week(D(2026, 12, 11), D(2026, 12, 11))
    assert week["inicio"] == D(2026, 12, 9)
    assert week["termino"] == D(2026, 12, 15)
    assert week["transcurridos"] == 3
    assert week["ultimo_dia"] == D(2026, 12, 11)
    assert week["anterior_inicio"] == D(2026, 12, 2)
    assert week["anterior_ventana_termino"] == D(2026, 12, 4)
    assert week["anterior_termino"] == D(2026, 12, 8)


def test_tuesday_has_all_seven_days():
    week = ds.close_week(D(2026, 12, 15), D(2026, 12, 15))
    assert week["inicio"] == D(2026, 12, 9)
    assert week["transcurridos"] == 7
    assert week["anterior_ventana_termino"] == week["anterior_termino"]


def test_wednesday_restarts_the_week():
    week = ds.close_week(D(2026, 12, 16), D(2026, 12, 16))
    assert week["inicio"] == D(2026, 12, 16)
    assert week["transcurridos"] == 1
    assert week["anterior_inicio"] == D(2026, 12, 9)


def test_past_week_is_full_and_future_week_is_empty():
    assert ds.close_week(D(2026, 9, 4), D(2026, 12, 10))["transcurridos"] == 7
    future = ds.close_week(D(2027, 1, 7), D(2026, 12, 10))
    assert future["transcurridos"] == 0
    assert future["ultimo_dia"] is None


def test_daily_columns_leave_future_days_empty():
    week = ds.close_week(D(2026, 12, 11), D(2026, 12, 11))
    cols = ds.daily_columns(week, [(D(2026, 12, 9), "Trato", 100000)])
    assert [c["dia"] for c in cols] == [1, 2, 3, 4, 5, 6, 7]
    assert cols[0]["etiqueta"] == "Mié" and cols[6]["etiqueta"] == "Mar"
    assert cols[0]["total"] == 145000.0
    assert cols[1]["total"] == 0.0
    assert all(c["futuro"] and c["total"] is None for c in cols[3:])


# ── Money ──────────────────────────────────────────────────────────────

def test_costo_empresa_factors_per_tipo():
    rows = [
        (D(2026, 12, 9), "Trato", 100000),
        (D(2026, 12, 10), "Al Día", 100000),
        (D(2026, 12, 11), "Bono", 100000),
    ]
    assert ds.window_total(rows, D(2026, 12, 9), D(2026, 12, 9)) == 145000.0
    assert ds.window_total(rows, D(2026, 12, 10), D(2026, 12, 10)) == 150000.0
    assert ds.window_total(rows, D(2026, 12, 11), D(2026, 12, 11)) == 100000.0
    assert ds.window_total(rows, D(2026, 12, 9), D(2026, 12, 11)) == 395000.0
    assert ds.window_total(rows, D(2026, 12, 9), None) == 0.0


def test_by_campo_nests_contratistas():
    rows = [
        ("ZUÑIGA", "PLP", "Trato", 100000),
        ("ZUÑIGA", "PLP", "Al Día", 100000),
        ("ZUÑIGA", "GOMEZ", "Al Día", 10000),
        ("BONHOMIA", "PLP", "Bono", 50000),
    ]
    previous = [("ZUÑIGA", "PLP", "Trato", 200000)]
    out = ds.by_campo(rows, previous)
    assert [c["campo"] for c in out] == ["ZUÑIGA", "BONHOMIA"]
    assert out[0]["total"] == 310000.0
    assert out[0]["anterior"] == 290000.0
    assert out[0]["contratistas"] == [
        {"contratista": "PLP", "total": 295000.0, "anterior": 290000.0},
        {"contratista": "GOMEZ", "total": 15000.0, "anterior": 0.0},
    ]
    assert out[1]["contratistas"] == [
        {"contratista": "PLP", "total": 50000.0, "anterior": 0.0}
    ]


def test_projection_uses_last_week_shape():
    # Last week: 100.000 by Thursday, 350.000 at close. This week 120.000 by Thursday.
    assert ds.projection(120000, 100000, 350000, 2) == 420000
    assert ds.projection(120000, 0, 0, 2) == 420000  # daily average × 7
    assert ds.projection(500000, 100000, 350000, 7) == 500000.0
    assert ds.projection(0, 0, 0, 0) is None


def test_odoo_issues_flags_unmapped_labor_and_bad_cc():
    from controllers.purchase_orders_controller import _analytic_export_json

    rows = [
        ("ZUÑIGA", "PLP", "PODA", "410", "1.1", '{"410": 100}', 3),
        ("ZUÑIGA", "PLP", "AMARRA X", "410", None, '{"410": 100}', 2),
        ("ZUÑIGA", "GOMEZ", "PODA", "411", "1.1", '{"411": null}', 1),
        ("ZUÑIGA", "GOMEZ", "RIEGO", "412", "1.2", None, 4),
        ("ZUÑIGA", "GOMEZ", "RIEGO", "413", "1.2", '{"413": 60, "414": 30}', 1),
    ]
    out = ds.odoo_issues(rows, _analytic_export_json)
    assert [(r["contratista"], r["labor"], r["motivo"]) for r in out] == [
        ("GOMEZ", "PODA", "CC incompleto o sin mapear"),
        ("GOMEZ", "RIEGO", "CC incompleto o sin mapear"),
        ("GOMEZ", "RIEGO", "CC incompleto o sin mapear"),
        ("PLP", "AMARRA X", "Labor sin mapear en Odoo"),
    ]


def test_cosecha_counts_floor_once_and_people_once():
    detalle = {"rows": [
        # query_detalle rows: one per person and day; the floor is already once per day.
        {"predio": "Zúñiga", "fecha": "2026-12-09", "trabajador": "Ana",
         "rut": "11.111.111-1", "capachos": 30, "precio": 1300, "trato": 39000, "piso": 15000},
        {"predio": "Zúñiga", "fecha": "2026-12-10", "trabajador": "Ana",
         "rut": "11111111-1", "capachos": 10, "precio": 1000, "trato": 10000, "piso": 15000},
        {"predio": "Zúñiga", "fecha": "2026-12-10", "trabajador": "Luis",
         "rut": "", "capachos": 5, "precio": 1000, "trato": 5000, "piso": 15000},
    ]}
    out = ds.cosecha_by_predio(detalle)
    assert out == [{
        "predio": "Zúñiga", "capachos": 45, "personas": 2,
        "trato": 54000, "piso": 45000,
        "capachos_persona_dia": 15.0,
        "precio_vigente": [1000], "precio_fecha": "2026-12-10",
    }]


def test_calendar_alerts_when_a_recent_contratista_stops():
    week = ds.close_week(D(2026, 12, 11), D(2026, 12, 11))  # Wed 9 .. Fri 11 elapsed
    rows = [
        (D(2026, 12, 6), "ROJAS"),   # Sunday before: 3 days before Wed 9
        (D(2026, 12, 8), "GOMEZ"),
        (D(2026, 12, 9), "PLP"),
        (D(2026, 12, 9), "GOMEZ"),
        (D(2026, 12, 10), "PLP"),
        (D(2026, 12, 11), "PLP"),
    ]
    cal = ds.calendar(week, rows)
    days = cal["dias"]
    assert days[0]["contratistas"] == ["GOMEZ", "PLP"]
    assert days[0]["alertas"] == ["ROJAS"]
    assert days[1]["alertas"] == ["GOMEZ"]   # Thu 10: GOMEZ worked Wed 9; ROJAS was 4 days ago
    assert days[1]["contratistas"] == ["PLP"]
    assert days[2]["alertas"] == ["GOMEZ"]   # Fri 11: GOMEZ worked Wed 9
    assert all(d["futuro"] and not d["alertas"] for d in days[3:])
    assert cal["contratistas"] == ["GOMEZ", "PLP", "ROJAS"]
    assert [d["faltan_datos"] for d in days] == [False] * 7


def test_calendar_flags_elapsed_days_without_tarjas():
    week = ds.close_week(D(2026, 12, 11), D(2026, 12, 11))
    cal = ds.calendar(week, [(D(2026, 12, 9), "PLP")])
    assert [d["faltan_datos"] for d in cal["dias"]] == [
        False, True, True, False, False, False, False,
    ]


def test_week_pdf_has_the_panel_numbers():
    from services import dashboard_semana_pdf

    week = ds.close_week(D(2026, 12, 11), D(2026, 12, 11))
    cal = ds.calendar(week, [(D(2026, 12, 9), "PLP")])
    data = {
        "en_curso": True,
        "semana": {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                   for k, v in week.items()},
        "dias": ds.daily_columns(week, [(D(2026, 12, 9), "Trato", 100000)]),
        "acumulado": 145000.0, "anterior_misma_ventana": 100000.0,
        "anterior_total": 300000.0, "proyeccion": 435000,
        "campos": ds.by_campo([("ZUÑIGA", "PLP <x>", "Trato", 100000)]),
        "odoo_pendientes": [], "cosecha": [], "calendario": cal,
    }
    html = dashboard_semana_pdf.render(data, "ZUÑIGA", None, "")
    assert "Semana de cierre en curso" in html
    assert "09/12/2026 — 15/12/2026" in html
    assert "$145.000" in html and "$435.000" in html
    assert "Faltan datos" in html
    assert "PLP &lt;x&gt;" in html and "PLP <x>" not in html
    assert "Cosecha de la semana" not in html


def test_no_scans_means_no_strip():
    assert ds.cosecha_by_predio({"rows": []}) == []
    assert ds.cosecha_by_predio({}) == []


# ── Endpoint ───────────────────────────────────────────────────────────

class _Cursor:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchall(self):
        return self.results.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Conn:
    def __init__(self, cur):
        self.cur = cur

    def cursor(self):
        return self.cur

    def close(self):
        pass


class _FixedNow(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.datetime(2026, 12, 11, 10, 0, tzinfo=tz)


def test_endpoint_compares_same_window_and_excludes_tractorista(monkeypatch):
    daily = [
        (D(2026, 12, 2), "Trato", 100000),   # prev Wed
        (D(2026, 12, 4), "Al Día", 100000),  # prev Fri
        (D(2026, 12, 7), "Bono", 100000),    # prev Mon, outside same window
        (D(2026, 12, 9), "Trato", 100000),
        (D(2026, 12, 11), "Al Día", 100000),
    ]
    campos = [("ZUÑIGA", "PLP", "Trato", 100000), ("ZUÑIGA", "PLP", "Al Día", 100000)]
    prev_campos = [("ZUÑIGA", "PLP", "Trato", 100000)]
    odoo = [("ZUÑIGA", "PLP", "AMARRA X", "410", None, '{"410": 100}', 2)]
    cal_rows = [(D(2026, 12, 8), "GOMEZ"), (D(2026, 12, 9), "PLP")]
    cur = _Cursor([daily, campos, prev_campos, odoo, cal_rows])
    monkeypatch.setattr(dash, "get_connection", lambda: _Conn(cur))
    monkeypatch.setattr(dash, "query_detalle", lambda *a, **k: {"rows": []})
    monkeypatch.setattr(dash.datetime, "datetime", _FixedNow)

    out = asyncio.run(dash.get_dashboard_week(fecha=None, empresa="ZUÑIGA", contratista=" "))

    assert out["en_curso"] is True
    assert out["semana"]["inicio"] == "2026-12-09"
    assert out["semana"]["ultimo_dia"] == "2026-12-11"
    assert out["acumulado"] == 295000.0
    assert out["anterior_misma_ventana"] == 295000.0
    assert out["anterior_total"] == 395000.0
    assert [d["total"] for d in out["dias"]] == [145000.0, 0.0, 150000.0, None, None, None, None]
    assert out["campos"][0]["total"] == 295000.0
    assert out["campos"][0]["anterior"] == 145000.0
    assert out["proyeccion"] == round(295000 * 395000 / 295000)
    assert out["odoo_pendientes"][0]["motivo"] == "Labor sin mapear en Odoo"
    assert out["cosecha"] == []
    assert out["calendario"]["dias"][0]["alertas"] == ["GOMEZ"]
    assert "estado" not in cur.calls[4][0]
    assert cur.calls[4][1][:2] == [D(2026, 12, 6), D(2026, 12, 11)]
    for sql, params in cur.calls:
        assert "LOWER(TRIM(tipo_pago)) = 'tractorista'" in sql
        assert "nombre_campo = %s" in sql
        assert "contratista = %s" not in sql
        assert "total_pagar" not in sql and "total_contratista" not in sql
        assert params[-1] == "ZUÑIGA"
    for sql, _ in cur.calls:
        assert "estado" not in sql  # every registered row, approved or not
    assert cur.calls[2][1][:2] == [D(2026, 12, 2), D(2026, 12, 4)]
    assert "tarjas_reporte_odoo" in cur.calls[3][0]


# ── Entry, menu and JS ─────────────────────────────────────────────────

def test_root_and_google_login_open_dashboard():
    main = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    assert 'RedirectResponse(url="/dashboard", status_code=302)' in main
    google = (ROOT / "backend" / "controllers" / "google_auth_controller.py").read_text(
        encoding="utf-8"
    )
    assert 'RedirectResponse(url="/chat"' not in google
    assert 'RedirectResponse(url="/dashboard", status_code=302)' in google


def test_chat_lives_under_utilidades():
    base = (ROOT / "frontend" / "templates" / "base.html").read_text(encoding="utf-8")
    menu = base[base.index("{% set nav_menu"):base.index("] %}")]
    utilidades = menu[menu.index('"label": "Utilidades"'):]
    assert '"admin_only": true' in utilidades
    assert '{ "href": "/chat",               "label": "Chat IA" }' in utilidades
    assert '"/chat/prompt-editor"' in utilidades
    assert menu.count('"href": "/chat"') == 1


def test_dashboard_has_no_presets_and_new_chart_title():
    html = (ROOT / "frontend" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    js = (ROOT / "frontend" / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert "preset-btn" not in html and "preset" not in js
    assert "Pagos diarios" not in html and "Pagos diarios" not in js
    assert ">Costo empresa</h3>" in html


def test_js_running_week_and_default_detection():
    js = (ROOT / "frontend" / "static" / "dashboard.js").read_text(encoding="utf-8")
    gf = (ROOT / "frontend" / "static" / "global-filters.js").read_text(encoding="utf-8")
    to_iso = js[js.index("function toISO"):js.index("let chartDaily")]
    running = js[js.index("function runningWeekRange"):js.index("function initDateFilter")]
    current = gf[gf.index("function _toLocalISO"):gf.index("function _readStored")]
    script = to_iso + current + running + """
const out = {
  fri: runningWeekRange(new Date(2026, 11, 11)),
  tue: runningWeekRange(new Date(2026, 11, 15)),
  wed: runningWeekRange(new Date(2026, 11, 16)),
};
process.stdout.write(JSON.stringify(out));
"""
    out = json.loads(subprocess.check_output(["node", "-e", script], text=True))
    assert out["fri"] == {"from": "2026-12-09", "to": "2026-12-15"}
    assert out["tue"] == {"from": "2026-12-09", "to": "2026-12-15"}
    assert out["wed"] == {"from": "2026-12-16", "to": "2026-12-22"}
    # The closed-week default is untouched.
    assert "getDay() !== 2" in gf
