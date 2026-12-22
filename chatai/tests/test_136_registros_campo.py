"""
Regression tests for issue #136: Tarjas App → Registros de campo timeline.

Verifies:
1. Page route /tarjas/registros-campo exists in the controller.
2. API routes exist (/api/tarjas/registros-campo and /filters).
3. Nav in base.html keeps leaf "Calendario" and hides "Registros de campo".
4. SQL uses parameterized fecha::date BETWEEN %s AND %s.
5. UI dates are DD/MM/YYYY.
6. Query is ordered newest-first.
7. Pagination params exist (limit/offset).

Run locally:
    cd /path/to/ChatAI
    python -m pytest chatai/tests/test_136_registros_campo.py -v
"""

import os
import re
import sys
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2 import sql as psql

load_dotenv(Path(__file__).parent.parent / ".env", interpolate=False)


sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

TARJAS_CTRL = (
    Path(__file__).parent.parent / "backend" / "controllers" / "tarjas" / "tarjas_controller.py"
)
BASE_HTML = (
    Path(__file__).parent.parent / "frontend" / "templates" / "base.html"
)
PAGE_HTML = (
    Path(__file__).parent.parent
    / "frontend"
    / "templates"
    / "tarjas_registros_campo.html"
)
PAGE_JS = (
    Path(__file__).parent.parent / "frontend" / "static" / "tarjas_registros_campo.js"
)


def _ctrl_source() -> str:
    return TARJAS_CTRL.read_text(encoding="utf-8")


def _base_html() -> str:
    return BASE_HTML.read_text(encoding="utf-8")


def _page_html() -> str:
    return PAGE_HTML.read_text(encoding="utf-8")


def _page_js() -> str:
    return PAGE_JS.read_text(encoding="utf-8")


def _registros_campo_ctrl_block() -> str:
    src = _ctrl_source()
    marker = "App → Registros de campo"
    idx = src.rfind(marker)
    assert idx != -1, "Missing registros-campo section in tarjas_controller.py"
    return src[idx:]


def test_136_page_route_exists():
    src = _ctrl_source()
    assert '@router.get("/tarjas/registros-campo"' in src
    assert "tarjas_registros_campo.html" in src


def test_136_api_routes_exist():
    src = _ctrl_source()
    assert '@router.get("/api/tarjas/registros-campo")' in src
    assert '@router.get("/api/tarjas/registros-campo/filters")' in src
    assert '@router.patch("/api/tarjas/registros-campo/{id_resumen}")' in src


def test_136_mal_digitado_patch_is_allowlisted():
    """Mal-digitado rows can be corrected via PATCH; only 4 columns, parameterized."""
    block = _registros_campo_ctrl_block()
    assert '@router.patch("/api/tarjas/registros-campo/{id_resumen}")' in block
    assert "_REGISTROS_CAMPO_EDITABLE" in block
    for col in ("trabajador", "rut_trabajador", "horas_trabajadas", "horas_extras"):
        assert f'"{col}"' in block or col in block
    assert "psql.Identifier" in block
    assert "UPDATE appsheet.tarjas_pagos SET" in block
    assert "Campos no editables" in block
    assert "payload.get(\"fields\")" in block
    assert "@router.post" not in block
    assert "@router.put" not in block
    assert re.search(r"INSERT INTO appsheet\.tarjas_pagos\b", block, re.I) is None
    assert "INSERT INTO appsheet.tarjas_pagos_revision" in block
    js_cal = CAL_JS.read_text(encoding="utf-8")
    assert "tcal-edit" in js_cal
    assert "Guardar corrección" in js_cal
    assert "method: 'PATCH'" in js_cal
    js_tl = _page_js()
    assert "trc-edit" in js_tl
    assert "Guardar corrección" in js_tl
    assert "method: 'PATCH'" in js_tl


def test_136_calendario_audit_flow_edit_and_delete():
    """Day panel shows who registered, approval state, duplicates, edit and delete."""
    block = _registros_campo_ctrl_block()
    assert '"estado"' in block
    assert "Estado debe ser Aprobado o Pendiente" in block
    assert '@router.delete("/api/tarjas/registros-campo/{id_resumen}")' in block
    assert "DELETE FROM appsheet.tarjas_pagos WHERE" in block
    assert "cur.rowcount != 1" in block
    assert "contraseña" not in block
    js = CAL_JS.read_text(encoding="utf-8")
    assert "Registró" in js
    assert "Aprobación" in js
    assert "dupKey" in js
    assert "row.maquina" in js
    assert "row.rendimiento" in js
    assert "row.valor_trato" in js
    assert "k_maq" in block
    assert "k_rend" in block
    assert "k_trato" in block
    assert "data-delete-rec" in js
    assert "method: 'DELETE'" in js
    start = js.index("async function deleteRegistro")
    end = js.index("async function saveRegistro")
    body = js[start:end]
    assert "¿Estás seguro de eliminar?" in body
    assert "openTarjaEditor" in js
    assert "Está bien" in js
    assert "tarjas_pagos_revision" in block
    assert "/revision" in js
    assert "is-warn" in js
    for col in ("labor", "fecha", "contratista", "nombre_campo", "tipo_pago", "id_supervisor"):
        assert f'"{col}"' in block
    assert "closeDayPanel" not in body
    assert "queryData({ quiet: true })" in body
    assert "panel.hidden = false" in body
    assert "heatClass" not in js
    assert "has-issue" in js
    html = CAL_HTML.read_text(encoding="utf-8")
    assert "fil-solo-duplicadas" in html


def test_136_excel_route_exists():
    src = _ctrl_source()
    assert '@router.get("/api/tarjas/registros-campo/download-excel")' in src


def test_136_nav_has_app_subgroup_and_leaf():
    html = _base_html()
    side = (
        Path(__file__).parent.parent
        / "frontend"
        / "templates"
        / "partials"
        / "tarjas_side_nav.html"
    ).read_text(encoding="utf-8")
    landing = (
        Path(__file__).parent.parent / "frontend" / "templates" / "tarjas_landing.html"
    ).read_text(encoding="utf-8")
    assert '"label": "Registros de campo"' not in html
    assert '"href": "/tarjas/registros-campo"' not in html
    assert 'href="/tarjas/registros-campo"' not in landing
    assert 'href="/tarjas/registros-campo"' not in side
    assert "Calendario" in side
    assert 'href="/tarjas/calendario"' in side


def test_136_sql_uses_parameterized_date_between():
    block = _registros_campo_ctrl_block()
    assert "fecha::date BETWEEN %s AND %s" in block
    assert re.search(r"BETWEEN\s+['\"]", block) is None
    assert re.search(
        r"fecha::date BETWEEN\s+[f]?['\"].*fecha_inicio",
        block,
    ) is None


def test_136_query_ordered_newest_first():
    block = _registros_campo_ctrl_block()
    assert "ORDER BY fecha::date DESC" in block


def test_136_pagination_params_exist():
    block = _registros_campo_ctrl_block()
    assert "limit" in block
    assert "offset" in block
    assert "LIMIT %s OFFSET %s" in block


def test_136_ui_dates_are_dd_mm_yyyy():
    js = _page_js()
    assert "DD/MM/YYYY" in js
    assert "${m[3]}/${m[2]}/${m[1]}" in js
    html = _page_html()
    assert 'lang="es-CL"' in _base_html() or 'lang="es-CL"' in html
    excel_block = _registros_campo_ctrl_block()
    assert "%d/%m/%Y" in excel_block


def test_136_template_and_js_exist():
    assert PAGE_HTML.exists()
    assert PAGE_JS.exists()
    html = _page_html()
    base = BASE_HTML.read_text(encoding="utf-8")
    assert "url-filters.js" in base
    assert "fil-from" in base
    assert "fil-to" in base
    assert "Sin resultados" in html
    js = _page_js()
    assert "syncFiltersToURL" in js
    assert "loadFiltersFromURL" in js or "autoTriggerFromURL" in js
    assert "bindPopstate" in js


def test_136_flags_are_computed_in_python():
    block = _registros_campo_ctrl_block()
    for flag in (
        "missing_labor",
        "missing_campo",
        "missing_trabajador",
        "missing_estado",
        "unexpected_estado",
        "invalid_fecha",
        "double_space_name",
        "implausible_horas_extra",
        "implausible_hours",
    ):
        assert flag in block
    assert "flags" in block


def test_136_source_is_tarjas_pagos():
    block = _registros_campo_ctrl_block()
    assert "appsheet.tarjas_pagos" in block


def test_136_flag_heuristics_unit():
    """Exec just the flag helpers so the test does not import xhtml2pdf."""
    src = _ctrl_source()
    start = src.index("_REGISTROS_CAMPO_KNOWN_ESTADOS")
    end = src.index("def _build_registros_campo_where")
    ns: dict = {"re": re, "decimal": __import__("decimal")}
    exec(src[start:end], ns)
    flags_fn = ns["_registros_campo_flags"]
    mal_fn = ns["_is_mal_digitado"]

    clean = {
        "labor": "PODA",
        "nombre_campo": "ZUÑIGA",
        "trabajador": "Ana",
        "estado": "Aprobado",
        "fecha": "08/24/2026 00:00:00",
        "fecha_iso": "2026-08-24",
        "id_supervisor": "Yasmin mejias",
    }
    assert flags_fn(clean) == []

    incomplete = {
        "labor": "  ",
        "nombre_campo": None,
        "trabajador": "",
        "estado": "Weird",
        "fecha": None,
        "fecha_iso": None,
        "id_supervisor": None,
    }
    flags = flags_fn(incomplete)
    assert "missing_labor" in flags
    assert "missing_campo" in flags
    assert "missing_trabajador" in flags
    assert "unexpected_estado" in flags
    assert "invalid_fecha" in flags
    assert "missing_supervisor" in flags

    typo = {
        **clean,
        "rut_trabajador": "6,67E+12",
        "trabajador": "Roseline  Marcelus",
        "horas_extras": 26,
        "horas_trabajadas": 9,
        "tipo_pago": "Al dia",
    }
    typo_flags = flags_fn(typo)
    assert "double_space_name" in typo_flags
    assert "implausible_horas_extra" in typo_flags
    assert mal_fn(typo_flags)

    extras_only = {
        **clean,
        "horas_trabajadas": 0,
        "horas_extras": 2,
        "tipo_pago": "Al dia",
    }
    assert flags_fn(extras_only) == []
    both = {
        **clean,
        "horas_trabajadas": 9,
        "horas_extras": 2,
        "tipo_pago": "Al dia",
        "rut_trabajador": "6,67E+12",
    }
    assert flags_fn(both) == []
    assert not mal_fn(flags_fn(both))
    assert flags_fn(clean) == []


CAL_HTML = (
    Path(__file__).parent.parent
    / "frontend"
    / "templates"
    / "tarjas_calendario.html"
)
CAL_JS = (
    Path(__file__).parent.parent / "frontend" / "static" / "tarjas_calendario.js"
)


def test_136_calendario_page_and_api_exist():
    src = _ctrl_source()
    assert '@router.get("/tarjas/calendario"' in src
    assert '@router.get("/api/tarjas/calendario")' in src
    assert '@router.get("/api/tarjas/calendario/planes")' in src
    assert "tarjas_calendario.html" in src
    assert CAL_HTML.exists()
    assert CAL_JS.exists()


def test_136_calendario_sql_is_parameterized_group_by_day():
    src = _ctrl_source()
    marker = "App → Calendario"
    idx = src.rfind(marker)
    assert idx != -1
    block = src[idx:]
    assert "_build_registros_campo_where" in block
    assert "GROUP BY fecha::date" in block
    assert "COUNT(*)" in block
    assert "sospechosos" in block
    assert "_REGISTROS_CAMPO_MAL_SQL" in block
    assert "_REGISTROS_CAMPO_SELECT" not in block
    assert "GROUP BY contratista, tipo_pago" in block
    assert "_fold_calendar_contratistas" in block
    assert "pago_kind" in block
    assert "SUM(total_pagar)" not in block
    # psycopg2 pyformat treats unescaped % as placeholders (IndexError).
    mal = _ctrl_source()
    start = mal.index("_REGISTROS_CAMPO_MAL_SQL")
    end = mal.index("def _is_blank")
    assert "LIKE '%" not in mal[start:end]
    assert "position('  ' in trabajador)" in mal[start:end]
    assert "params," in block
    assert "tarjas_plan_diario" in block
    assert "generate_series" in block
    assert "_build_plan_diario_where" in block
    assert "COUNT(DISTINCT p.id_plan)" in block
    assert "LIMIT 1" in block
    assert "tarjas_usuarios" not in block
    assert re.search(r"BETWEEN\s+['\"]", block) is None


def test_136_calendario_reuses_registros_filters():
    js = CAL_JS.read_text(encoding="utf-8")
    assert "/api/tarjas/registros-campo/filters" in js
    assert "'/tarjas/registros-campo?" not in js
    assert "/api/tarjas/calendario/planes" in js
    assert "dayPlanes" in js
    assert "planificados" in js
    assert "fmtValue" in js or "toLocaleString('es-CL')" in js
    assert "aplicados" in js
    assert "tcal-range" in js
    assert "tcal-harvest" in js
    assert "capachos" in js
    assert "day-panel" in js
    assert "mal digitado" in js.lower() or "mal_digitado" in js
    html = CAL_HTML.read_text(encoding="utf-8")
    base = _base_html()
    assert "fil-month" in html
    assert "fil-empresa" in base
    assert "url-filters.js" in base
    assert "day-panel" in html
    assert "fil-solo-sospechosos" in html
    assert "pan-fecha" in html
    assert "tab-usuarios" in html
    assert "tab-aplicados" in html
    assert "tab-planificados" in html
    assert "groupByUsuario" in js
    assert "id_supervisor" in js
    assert "data-user-toggle" in js
    assert "pan-empresa" not in html
    assert "tcal-panel-filters" not in html
    assert "toMonthValue(new Date())" in js
    assert "from.slice(0, 7)" not in js
    assert "id !== 'fil-month'" in js


def test_136_calendario_bills_costo_empresa_from_api():
    """Day panel totals Costo Empresa from the API; never 1.45/1.50 in JS."""
    js = CAL_JS.read_text(encoding="utf-8")
    assert "total_empresa" in js
    assert "fmtCLP" in js
    assert "A facturar" in js or "Costo Empresa" in js
    assert "precioTrabajador" in js
    assert "Donar · Costo Empresa" in js
    assert "Precio trabajador" in js
    assert "recargoLabel" in js
    assert "groupByContratista" in js
    assert "pagoKind" in js
    assert "renderMixBar" in js
    assert "monthContratistas" in js
    assert "data-contratista-toggle" in js
    assert "tcal-contractor-body" in js
    assert "tractorista" in js
    assert "Máquinas" in js
    assert "1.45" not in js
    assert "1.50" not in js
    billed = js[js.index("function costoEmpresa"):js.index("function recargoLabel")]
    assert "total_pagar" not in billed
    src = _ctrl_source()
    block = _registros_campo_ctrl_block()
    assert "annotate_detalle_rows" in block
    assert 'row["total_empresa"]' in src or "annotate_detalle_rows" in block
    assert '"total_empresa"' in block
    assert '"contratistas"' in src[src.index("App → Calendario") :]


def test_136_month_to_date_range():
    src = _ctrl_source()
    start = src.index("def _month_to_date_range")
    end = src.index("@router.get(\"/tarjas/calendario\"")
    ns: dict = {"datetime": __import__("datetime")}
    exec(src[start:end], ns)
    assert ns["_month_to_date_range"]("2026-08") == ("2026-08-01", "2026-08-31")
    assert ns["_month_to_date_range"]("2026-02") == ("2026-02-01", "2026-02-28")
    assert ns["_month_to_date_range"]("2024-02") == ("2024-02-01", "2024-02-29")
    assert ns["_month_to_date_range"]("2026-12") == ("2026-12-01", "2026-12-31")
    # Aug 2026: Sat 1 … Mon 31 → grid Mon 27 Jul … Sun 6 Sep
    assert ns["_month_grid_range"]("2026-08") == ("2026-07-27", "2026-09-06")
    assert ns["_month_grid_range"]("2026-09") == ("2026-08-31", "2026-10-04")


def test_136_plan_diario_where_is_range_overlap():
    src = _ctrl_source()
    start = src.index("def _build_plan_diario_where")
    end = src.index("@router.get(\"/api/tarjas/calendario\")")
    block = src[start:end]
    assert "p.fecha_inicio::date <= %s" in block
    assert ">= %s" in block
    assert "BETWEEN" not in block
    assert "campo.nombre = %s" in block
    assert "c.nombre = %s" in block
    assert "id_supervisor" not in block
    assert 'filters.append("estado' not in block
    assert "generate_series" in src[src.index("App → Calendario") :]


def _probe_conn():
    return psycopg2.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        connect_timeout=20,
    )


def test_136_delete_one_duplicate_then_rollback():
    """DELETE removes exactly one row. The transaction is rolled back.

    Production rows are not removed. A second connection confirms the probe
    ids never landed.
    """
    ids = ("cursor-delete-probe-a", "cursor-delete-probe-b")
    conn = _probe_conn()
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM appsheet.tarjas_pagos")
            before = cur.fetchone()[0]
            for id_resumen in ids:
                cur.execute(
                    """
                    INSERT INTO appsheet.tarjas_pagos (
                      "id_Resumen", id_supervisor, fecha, nombre_campo, cuartel_cc,
                      labor, contratista, trabajador, estado
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        id_resumen,
                        "Probe Supervisor",
                        "01/01/2099 00:00:00",
                        "PROBE CAMPO",
                        "PROBE-CC",
                        "PROBE LABOR",
                        "PROBE CONTRATISTA",
                        "Probe Trabajador",
                        "Aprobado",
                    ),
                )
            delete_sql = psql.SQL(
                "DELETE FROM appsheet.tarjas_pagos WHERE {} = %s"
            ).format(psql.Identifier("id_Resumen"))
            cur.execute(delete_sql, (ids[0],))
            assert cur.rowcount == 1
            cur.execute(
                'SELECT "id_Resumen" FROM appsheet.tarjas_pagos WHERE "id_Resumen" = ANY(%s)',
                (list(ids),),
            )
            left = {r[0] for r in cur.fetchall()}
            assert left == {ids[1]}
            cur.execute("SELECT COUNT(*) FROM appsheet.tarjas_pagos")
            assert cur.fetchone()[0] == before + 1
        conn.rollback()
    finally:
        conn.rollback()
        conn.close()

    check = _probe_conn()
    check.set_session(readonly=True, autocommit=True)
    try:
        with check.cursor() as cur:
            cur.execute(
                'SELECT COUNT(*) FROM appsheet.tarjas_pagos WHERE "id_Resumen" = ANY(%s)',
                (list(ids),),
            )
            assert cur.fetchone()[0] == 0
    finally:
        check.close()


def test_136_revision_mark_hides_mal_digitado_then_rollback():
    """A reviewed row drops out of the red count. Nothing is committed."""
    id_resumen = "cursor-revision-probe"
    conn = _probe_conn()
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS appsheet.tarjas_pagos_revision (
                    id_resumen TEXT NOT NULL PRIMARY KEY,
                    revisado BOOLEAN NOT NULL DEFAULT TRUE,
                    revisado_en TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            cur.execute(
                """
                INSERT INTO appsheet.tarjas_pagos (
                  "id_Resumen", id_supervisor, fecha, nombre_campo,
                  labor, contratista, trabajador, rut_trabajador, estado
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    id_resumen,
                    "Probe Supervisor",
                    "01/01/2099 00:00:00",
                    "PROBE CAMPO",
                    "PROBE LABOR",
                    "PROBE CONTRATISTA",
                    "Probe  Trabajador",
                    "1.2",
                    "Aprobado",
                ),
            )
            cur.execute(
                """
                INSERT INTO appsheet.tarjas_pagos_revision (id_resumen, revisado)
                VALUES (%s, TRUE)
                ON CONFLICT (id_resumen) DO UPDATE
                SET revisado = EXCLUDED.revisado, revisado_en = now()
                """,
                (id_resumen,),
            )
            cur.execute(
                """
                SELECT
                  (position('  ' in trabajador) > 0) AS mal,
                  COALESCE(rev.revisado, false) AS revisado
                FROM appsheet.tarjas_pagos
                LEFT JOIN appsheet.tarjas_pagos_revision rev
                  ON rev.id_resumen = "id_Resumen"
                WHERE "id_Resumen" = %s
                """,
                (id_resumen,),
            )
            mal, revisado = cur.fetchone()
            assert mal is True
            assert revisado is True
        conn.rollback()
    finally:
        conn.rollback()
        conn.close()

    check = _probe_conn()
    check.set_session(readonly=True, autocommit=True)
    try:
        with check.cursor() as cur:
            cur.execute(
                'SELECT COUNT(*) FROM appsheet.tarjas_pagos WHERE "id_Resumen" = %s',
                (id_resumen,),
            )
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT to_regclass('appsheet.tarjas_pagos_revision')")
            if cur.fetchone()[0]:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM appsheet.tarjas_pagos_revision
                    WHERE id_resumen = %s
                    """,
                    (id_resumen,),
                )
                assert cur.fetchone()[0] == 0
    finally:
        check.close()
