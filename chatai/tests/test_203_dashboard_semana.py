"""Issue 203: running Wednesday–Tuesday week on the dashboard.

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

import controllers.tarjas.dashboard_controller as dash  # noqa: E402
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


def _isla_config(*, active=True, farm_active=True, sunday=False):
    days = [True, True, True, True, True, True, sunday]
    return {
        "activo": active,
        "campos": {"ISLA DE MAIPO": {"activo": farm_active, "dias": days}},
    }


def test_calendar_skips_a_day_off_in_alert_config():
    # Mon 21 Dec 2026: the running week is Wed 16 .. Tue 22, six elapsed days.
    week = ds.close_week(D(2026, 12, 21), D(2026, 12, 21))
    rows = [
        (D(2026, 12, 17), "HERBI ML SPA", "ISLA DE MAIPO"),
        (D(2026, 12, 18), "OTRO", "ISLA DE MAIPO"),
        (D(2026, 12, 19), "OTRO", "ISLA DE MAIPO"),
        (D(2026, 12, 21), "OTRO", "ISLA DE MAIPO"),
    ]
    cal = ds.calendar(week, rows, _isla_config())
    by_date = {d["fecha"]: d["alertas"] for d in cal["dias"]}
    assert by_date["2026-12-18"] == ["HERBI ML SPA"]  # Friday is a work day
    assert by_date["2026-12-19"] == ["HERBI ML SPA"]  # Saturday is a work day
    assert by_date["2026-12-20"] == []  # Sunday is off for Isla
    assert by_date["2026-12-21"] == []  # Thursday is outside the 3-day lookback


def test_calendar_skips_when_the_alert_or_the_farm_is_off():
    week = ds.close_week(D(2026, 12, 18), D(2026, 12, 18))
    rows = [
        (D(2026, 12, 17), "HERBI ML SPA", "ISLA DE MAIPO"),
        (D(2026, 12, 18), "OTRO", "ISLA DE MAIPO"),
    ]
    off = ds.calendar(week, rows, _isla_config(active=False))
    farm_off = ds.calendar(week, rows, _isla_config(farm_active=False))
    assert off["dias"][2]["alertas"] == []
    assert farm_off["dias"][2]["alertas"] == []
    on = ds.calendar(week, rows, _isla_config())
    assert on["dias"][2]["alertas"] == ["HERBI ML SPA"]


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
        "cosecha": [], "calendario": cal,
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
    cal_rows = [
        (D(2026, 12, 8), "GOMEZ", "ZUÑIGA"),
        (D(2026, 12, 9), "PLP", "ZUÑIGA"),
    ]
    alert_on = [(True,)]
    farm_days = [("ZUÑIGA", True, True, True, True, True, True, True, False)]
    cur = _Cursor([daily, campos, prev_campos, cal_rows, alert_on, farm_days])
    dash.dashboard_cache.clear()
    monkeypatch.setattr(dash, "_source_stamp", lambda: "stamp")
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
    assert "odoo_pendientes" not in out
    assert out["cosecha"] == []
    assert out["calendario"]["dias"][0]["alertas"] == ["GOMEZ"]
    assert "estado" not in cur.calls[3][0]
    assert cur.calls[3][1][:2] == [D(2026, 12, 6), D(2026, 12, 11)]
    pagos_calls = [(sql, params) for sql, params in cur.calls if "tarjas_pagos" in sql]
    for sql, params in pagos_calls:
        assert "LOWER(TRIM(tipo_pago)) = 'tractorista'" in sql
        assert "nombre_campo = %s" in sql
        assert "contratista = %s" not in sql
        assert "total_pagar" not in sql and "total_contratista" not in sql
        assert params[-1] == "ZUÑIGA"
    for sql, _ in pagos_calls:
        assert "estado" not in sql  # every registered row, approved or not
    assert any("intranet.alerta" in sql for sql, _ in cur.calls)
    assert any("intranet.campos" in sql for sql, _ in cur.calls)
    assert cur.calls[2][1][:2] == [D(2026, 12, 2), D(2026, 12, 4)]
    assert all("tarjas_reporte_odoo" not in sql for sql, _ in cur.calls)


# ── Entry, menu and JS ─────────────────────────────────────────────────

def test_root_and_google_login_open_hub():
    main = (ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    assert "hub.router" in main
    assert 'RedirectResponse(url="/dashboard", status_code=302)' not in main
    google = (ROOT / "backend" / "controllers" / "auth" / "google_auth_controller.py").read_text(
        encoding="utf-8"
    )
    assert 'RedirectResponse(url="/chat"' not in google
    assert 'RedirectResponse(url="/dashboard"' not in google
    assert 'RedirectResponse(url="/", status_code=302)' in google


def test_chat_stays_reachable_from_hub_nav():
    hub = (ROOT / "frontend" / "templates" / "hub.html").read_text(encoding="utf-8")
    base = (ROOT / "frontend" / "templates" / "base.html").read_text(encoding="utf-8")
    assert 'href="/chat"' in hub
    assert 'value="/chat"' in base
    assert '"/chat/prompt-editor"' in base
    assert '"label": "Utilidades"' not in base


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
    assert "donar.dashboard.payload" in js
    assert "DASH_CACHE_TTL_MS" not in js
    assert "America/Santiago" in js
    assert "metricsGen" in js
    assert "dash-refresh-error" in (
        ROOT / "frontend" / "templates" / "dashboard.html"
    ).read_text(encoding="utf-8")


def _week_cursor():
    daily = [
        (D(2026, 12, 2), "Trato", 100000),
        (D(2026, 12, 9), "Trato", 100000),
        (D(2026, 12, 11), "Al Día", 100000),
    ]
    campos = [("ZUÑIGA", "PLP", "Trato", 100000)]
    prev_campos = [("ZUÑIGA", "PLP", "Trato", 100000)]
    cal_rows = [(D(2026, 12, 9), "PLP", "ZUÑIGA")]
    alert_on = [(True,)]
    farm_days = [("ZUÑIGA", True, True, True, True, True, True, True, False)]
    return _Cursor([daily, campos, prev_campos, cal_rows, alert_on, farm_days])


def test_week_payload_cache_skips_a_second_query(monkeypatch):
    from services import dashboard_cache

    dashboard_cache.clear()
    opens = {"n": 0}
    stamp = {"value": "stamp-1"}

    def connect():
        opens["n"] += 1
        return _Conn(_week_cursor())

    monkeypatch.setattr(dash, "get_connection", connect)
    monkeypatch.setattr(dash, "_source_stamp", lambda: stamp["value"])
    monkeypatch.setattr(dash, "query_detalle", lambda *a, **k: {"rows": []})
    monkeypatch.setattr(dash.datetime, "datetime", _FixedNow)

    first = dash._week_payload(None, "ZUÑIGA", None)
    second = dash._week_payload(None, "ZUÑIGA", None)
    other = dash._week_payload(None, "ISLA DE MAIPO", None)
    assert first == second
    assert first["acumulado"] == 295000.0
    assert other["acumulado"] == 295000.0
    assert opens["n"] == 2

    stamp["value"] = "stamp-2"
    rebuilt = dash._week_payload(None, "ZUÑIGA", None)
    assert rebuilt["acumulado"] == 295000.0
    assert opens["n"] == 3
    dashboard_cache.clear()


class _FingerprintCursor:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return self.rows


def test_fingerprint_changes_when_write_counts_change():
    from services import dashboard_cache

    first = dashboard_cache.read_fingerprint(
        _FingerprintCursor([("appsheet", "tarjas_pagos", 4, 1, 0)])
    )
    second = dashboard_cache.read_fingerprint(
        _FingerprintCursor([("appsheet", "tarjas_pagos", 5, 1, 0)])
    )
    assert first != second
    assert "appsheet.tarjas_pagos:4:1:0" in first


class _MetricsCursor:
    def __init__(self):
        self.calls = 0
        self.description = []

    def execute(self, sql, params=None):
        self.calls += 1
        if "sensor_inventory" in sql:
            self.description = [("total",), ("online",), ("offline",), ("campos",)]
        elif "COUNT(DISTINCT contratista)" in sql:
            self.description = [
                ("contratistas_activos",),
                ("campos_activos",),
                ("labores_distintas",),
                ("jornadas_periodo",),
            ]
        else:
            self.description = [("tipo_pago",), ("total",)]

    def fetchone(self):
        if self.description and self.description[0][0] == "total":
            return (2, 1, 1, 1)
        return (1, 1, 1, 2)

    def fetchall(self):
        if self.calls == 4:
            return [(D(2026, 12, 9), "Trato", 100000)]
        if self.calls == 6:
            return [("AMARRA", "Trato", 100000, 2)]
        if self.calls == 5:
            return [("PLP", "Trato", 100000)]
        return [("Trato", 100000)]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_dashboard_metrics_cache_skips_a_second_query(monkeypatch):
    from services import dashboard_cache

    dashboard_cache.clear()
    opens = {"n": 0}
    stamp = {"value": "stamp-1"}

    def connect():
        opens["n"] += 1
        return _Conn(_MetricsCursor())

    monkeypatch.setattr(dash, "get_connection", connect)
    monkeypatch.setattr(dash, "_source_stamp", lambda: stamp["value"])
    monkeypatch.setattr(dash.datetime, "datetime", _FixedNow)

    first = asyncio.run(
        dash.get_dashboard_data(
            fecha_inicio="2026-12-09",
            fecha_termino="2026-12-15",
            empresa="ZUÑIGA",
            contratista=None,
        )
    )
    second = asyncio.run(
        dash.get_dashboard_data(
            fecha_inicio="2026-12-09",
            fecha_termino="2026-12-15",
            empresa="ZUÑIGA",
            contratista=None,
        )
    )
    assert first == second
    assert first["tarjas_period"]["total_periodo"] == 145000.0
    assert opens["n"] == 1

    stamp["value"] = "stamp-2"
    rebuilt = asyncio.run(
        dash.get_dashboard_data(
            fecha_inicio="2026-12-09",
            fecha_termino="2026-12-15",
            empresa="ZUÑIGA",
            contratista=None,
        )
    )
    assert rebuilt["tarjas_period"]["total_periodo"] == 145000.0
    assert opens["n"] == 2
    dashboard_cache.clear()
