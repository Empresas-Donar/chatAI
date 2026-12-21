"""
controllers/tarjas/dashboard_controller.py
------------------------------------
HTTP layer for the Dashboard page.

Routes:
  GET  /tarjas/dashboard    → Dashboard UI (Tarjas home)
  GET  /dashboard           → redirect to /tarjas/dashboard
  GET  /api/dashboard       → Aggregated metrics for all modules
  GET  /api/dashboard/semana → Running Wednesday–Tuesday close week
"""

import datetime
import decimal
import logging
import re
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from auth import require_auth
from db import get_connection
from controllers.tarjas.tarjas_controller import _logo_b64, _render_pdf
from services import dashboard_cache, dashboard_semana, dashboard_semana_pdf
from services.cosecha_rendimiento import fold, query_detalle
from tarjas_empresa import fold_costo_empresa, not_tractorista_sql

logger = logging.getLogger("controllers.dashboard")

router = APIRouter(dependencies=[Depends(require_auth)])

# Tarjas are approved once a week, at the Wednesday close. The dashboard
# follows the running week, so it counts every registered tarjas row (any
# estado). Detalle operacional, OC and Odoo stay on estado = 'Aprobado'.

SANTIAGO = ZoneInfo("America/Santiago")

_templates: Jinja2Templates = None


def init(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates


def _serialize(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return str(v)
    return v


def _rows_to_dicts(cur):
    cols = [d[0] for d in cur.description]
    return [{k: _serialize(v) for k, v in zip(cols, r)} for r in cur.fetchall()]


def _pagos_date_sql(fecha_inicio, fecha_termino):
    if fecha_inicio and fecha_termino:
        return "fecha::date BETWEEN %s AND %s", [fecha_inicio, fecha_termino]
    return (
        "fecha::date >= date_trunc('month', CURRENT_DATE)::date "
        "AND fecha::date < (date_trunc('month', CURRENT_DATE) + interval '1 month')::date",
        [],
    )


def _blank(value):
    text = (value or "").strip()
    return text or None


def _source_stamp() -> str:
    """Current write counts of the tables behind the dashboard."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            return dashboard_cache.read_fingerprint(cur)
    finally:
        conn.close()


_ALERT_ID = "alerta-tarjas-registro"


def _load_alert_config(cur) -> dict:
    """Saved registration-alert switch and per-farm work days."""
    cur.execute(
        """
        SELECT "activo"
        FROM intranet.alerta
        WHERE "id" = %s
        """,
        (_ALERT_ID,),
    )
    rows = cur.fetchall()
    active = bool(rows[0][0]) if rows else False
    cur.execute(
        """
        SELECT c."nombre",
               COALESCE(cam."activo", FALSE),
               COALESCE(cam."lunes", FALSE),
               COALESCE(cam."martes", FALSE),
               COALESCE(cam."miercoles", FALSE),
               COALESCE(cam."jueves", FALSE),
               COALESCE(cam."viernes", FALSE),
               COALESCE(cam."sabado", FALSE),
               COALESCE(cam."domingo", FALSE)
        FROM appsheet.tarjas_campo c
        LEFT JOIN intranet.campos cam
          ON cam."id_campo" = c."id_campo"::text
         AND cam."alerta_id" = %s
        """,
        (_ALERT_ID,),
    )
    farms = {}
    for name, farm_active, *days in cur.fetchall():
        farms[fold(name)] = {"activo": bool(farm_active), "dias": [bool(day) for day in days]}
    return {"activo": active, "campos": farms}


def _scope_sql(empresa, contratista):
    """Same empresa / contratista match as Detalle operacional."""
    filters, params = [], []
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(empresa)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    sql = "".join(f" AND {f}" for f in filters)
    return sql, params


def _fold_by_key(rows, key):
    """rows: (key, tipo_pago, total_trabajado, extra...). Return dict key -> costo."""
    grouped = {}
    extras = {}
    for r in rows:
        k, tipo, trab = r[0], r[1], r[2]
        grouped.setdefault(k, []).append((tipo, trab))
        if len(r) > 3:
            extras[k] = r[3]
    out = []
    for k, pairs in grouped.items():
        item = {key: k, "total": fold_costo_empresa(pairs)}
        if k in extras:
            item["jornadas"] = extras[k]
        out.append(item)
    return out


def _redirect_keep_query(request: Request, target: str) -> RedirectResponse:
    query = request.url.query
    return RedirectResponse(url=f"{target}?{query}" if query else target, status_code=302)


@router.get("/tarjas/dashboard", response_class=HTMLResponse)
async def dashboard_page(request: Request):
    return _templates.TemplateResponse(request, "dashboard.html")


@router.get("/dashboard")
async def dashboard_legacy(request: Request):
    return _redirect_keep_query(request, "/tarjas/dashboard")


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@router.get("/api/dashboard")
async def get_dashboard_data(
    fecha_inicio: str = Query(None),
    fecha_termino: str = Query(None),
    empresa: str = Query(None),
    contratista: str = Query(None),
):
    """Single endpoint that returns all dashboard metrics for a date range."""
    if fecha_inicio and not _DATE_RE.match(fecha_inicio):
        raise HTTPException(status_code=400, detail="fecha_inicio must be YYYY-MM-DD")
    if fecha_termino and not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="fecha_termino must be YYYY-MM-DD")

    cache_key = dashboard_cache.make_key(
        "metrics",
        fecha_inicio,
        fecha_termino,
        _blank(empresa),
        _blank(contratista),
        datetime.datetime.now(SANTIAGO).date().isoformat(),
    )
    try:
        stamp = _source_stamp()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    cached = dashboard_cache.get(cache_key, stamp)
    if cached is not None:
        return cached

    try:
        conn = get_connection()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")

    data = {}
    try:
        with conn.cursor() as cur:
            scope_sql, scope_params = _scope_sql(_blank(empresa), _blank(contratista))
            date_filter, date_params = _pagos_date_sql(fecha_inicio, fecha_termino)
            pagos_scope = (
                f"{date_filter} AND {not_tractorista_sql()}"
                f"{scope_sql}"
            )
            date_params = date_params + scope_params

            # ── Tarjas summary for selected range (Costo Empresa) ─────
            cur.execute(
                f"""
                SELECT
                    COUNT(DISTINCT contratista) AS contratistas_activos,
                    COUNT(DISTINCT nombre_campo) AS campos_activos,
                    COUNT(DISTINCT labor) AS labores_distintas,
                    COUNT(*) AS jornadas_periodo
                FROM appsheet.tarjas_pagos
                WHERE {pagos_scope}
                """,
                date_params,
            )
            counts = {k: _serialize(v) for k, v in zip(
                [d[0] for d in cur.description], cur.fetchone()
            )}
            cur.execute(
                f"""
                SELECT tipo_pago, COALESCE(SUM(total_trabajado), 0)
                FROM appsheet.tarjas_pagos
                WHERE {pagos_scope}
                GROUP BY tipo_pago
                """,
                date_params,
            )
            tipo_pairs = cur.fetchall()
            total_periodo = fold_costo_empresa(tipo_pairs)
            total_trato = fold_costo_empresa(
                [(t, a) for t, a in tipo_pairs if t == "trato"]
            )
            total_al_dia = total_periodo - total_trato
            data["tarjas_period"] = {
                **counts,
                "total_periodo": total_periodo,
                "total_trato": total_trato,
                "total_al_dia": total_al_dia,
            }

            # ── Previous equivalent period (for comparison) ───────────
            if fecha_inicio and fecha_termino:
                d0 = datetime.date.fromisoformat(fecha_inicio)
                d1 = datetime.date.fromisoformat(fecha_termino)
                span = (d1 - d0).days + 1
                prev_end = d0 - datetime.timedelta(days=1)
                prev_start = prev_end - datetime.timedelta(days=span - 1)
                prev_filter = "fecha::date BETWEEN %s AND %s"
                prev_params = [str(prev_start), str(prev_end)]
            else:
                prev_filter = (
                    "fecha::date >= (date_trunc('month', CURRENT_DATE) - interval '1 month')::date "
                    "AND fecha::date < date_trunc('month', CURRENT_DATE)::date"
                )
                prev_params = []

            cur.execute(
                f"""
                SELECT tipo_pago, COALESCE(SUM(total_trabajado), 0)
                FROM appsheet.tarjas_pagos
                WHERE {prev_filter} AND {not_tractorista_sql()}
                {scope_sql}
                GROUP BY tipo_pago
                """,
                prev_params + scope_params,
            )
            data["tarjas_period"]["total_anterior"] = fold_costo_empresa(
                cur.fetchall()
            )

            # ── Tarjas: daily totals within range ─────────────────────
            cur.execute(
                f"""
                SELECT fecha::date AS dia, tipo_pago,
                       COALESCE(SUM(total_trabajado), 0)
                FROM appsheet.tarjas_pagos
                WHERE {pagos_scope}
                GROUP BY fecha::date, tipo_pago
                ORDER BY dia
                """,
                date_params,
            )
            by_day = {}
            for dia, tipo, trab in cur.fetchall():
                key = str(dia)
                by_day.setdefault(key, []).append((tipo, trab))
            data["tarjas_daily"] = [
                {"dia": dia, "total": fold_costo_empresa(pairs)}
                for dia, pairs in by_day.items()
            ]

            # ── Tarjas: top 5 contractors in range ────────────────────
            cur.execute(
                f"""
                SELECT contratista, tipo_pago, COALESCE(SUM(total_trabajado), 0)
                FROM appsheet.tarjas_pagos
                WHERE {pagos_scope}
                GROUP BY contratista, tipo_pago
                """,
                date_params,
            )
            contractors = _fold_by_key(cur.fetchall(), "contratista")
            contractors.sort(key=lambda r: r["total"], reverse=True)
            data["top_contratistas"] = contractors[:5]

            # ── Tarjas: top 5 labores in range ────────────────────────
            cur.execute(
                f"""
                SELECT labor, tipo_pago, COALESCE(SUM(total_trabajado), 0),
                       COUNT(*) AS jornadas
                FROM appsheet.tarjas_pagos
                WHERE {pagos_scope}
                GROUP BY labor, tipo_pago
                """,
                date_params,
            )
            labor_pairs = {}
            labor_jornadas = {}
            for labor, tipo, trab, jornadas in cur.fetchall():
                labor_pairs.setdefault(labor, []).append((tipo, trab))
                labor_jornadas[labor] = labor_jornadas.get(labor, 0) + int(jornadas or 0)
            labores = [
                {
                    "labor": labor,
                    "jornadas": labor_jornadas[labor],
                    "total": fold_costo_empresa(pairs),
                }
                for labor, pairs in labor_pairs.items()
            ]
            labores.sort(key=lambda r: r["jornadas"], reverse=True)
            data["top_labores"] = labores[:5]

            # ── Sensors summary ───────────────────────────────────────
            cur.execute("""
                SELECT
                    COUNT(*)                                    AS total,
                    COUNT(*) FILTER (WHERE status = 'ok')      AS online,
                    COUNT(*) FILTER (WHERE status = 'offline') AS offline,
                    COUNT(DISTINCT field)                       AS campos
                FROM public.sensor_inventory
            """)
            row = cur.fetchone()
            cols = [d[0] for d in cur.description]
            data["sensors"] = {k: _serialize(v) for k, v in zip(cols, row)}

    finally:
        conn.close()

    dashboard_cache.put(cache_key, stamp, data)
    return data


@router.get("/api/dashboard/semana")
async def get_dashboard_week(
    fecha: str = Query(None),
    empresa: str = Query(None),
    contratista: str = Query(None),
):
    """Close week (Wednesday–Tuesday) that holds `fecha`, default today."""
    return _week_payload(fecha, empresa, contratista)


@router.get("/api/dashboard/semana/pdf")
async def get_dashboard_week_pdf(
    fecha: str = Query(None),
    empresa: str = Query(None),
    contratista: str = Query(None),
):
    """The same close week panel as a PDF."""
    data = _week_payload(fecha, empresa, contratista)
    html = dashboard_semana_pdf.render(
        data, _blank(empresa), _blank(contratista), _logo_b64()
    )
    filename = f"Semana de cierre {data['semana']['inicio']} a {data['semana']['termino']}.pdf"
    return _render_pdf(html, filename)


def _week_payload(fecha, empresa, contratista) -> dict:
    """Close week (Wednesday–Tuesday) that holds `fecha`, default today.

    Tarjas: Costo Empresa per day, the same elapsed window of the previous
    week, its full seven days, and campo → contratista. Harvest: capachos,
    people, piece rate and floor per predio, only when there are scans.
    """
    if fecha and not _DATE_RE.match(fecha):
        raise HTTPException(status_code=400, detail="fecha must be YYYY-MM-DD")
    today = datetime.datetime.now(SANTIAGO).date()
    anchor = datetime.date.fromisoformat(fecha) if fecha else today
    week = dashboard_semana.close_week(anchor, today)
    empresa = _blank(empresa)
    contratista = _blank(contratista)
    cache_key = dashboard_cache.make_key(
        "week",
        anchor.isoformat(),
        empresa,
        contratista,
        today.isoformat(),
    )
    try:
        stamp = _source_stamp()
    except Exception:
        logger.exception("dashboard week connection failed")
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")
    cached = dashboard_cache.get(cache_key, stamp)
    if cached is not None:
        return cached

    try:
        conn = get_connection()
    except Exception:
        logger.exception("dashboard week connection failed")
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")

    try:
        with conn.cursor() as cur:
            scope_sql, scope_params = _scope_sql(empresa, contratista)
            where = (
                "fecha::date BETWEEN %s AND %s "
                f"AND {not_tractorista_sql()}{scope_sql}"
            )
            cur.execute(
                f"""
                SELECT fecha::date, tipo_pago, COALESCE(SUM(total_trabajado), 0)
                FROM appsheet.tarjas_pagos
                WHERE {where}
                GROUP BY 1, 2
                """,
                [week["anterior_inicio"], week["termino"], *scope_params],
            )
            daily_rows = cur.fetchall()

            campos = []
            cosecha = []
            calendar_rows = []
            alert_config = {"activo": False, "campos": {}}
            if week["ultimo_dia"] is not None:
                cur.execute(
                    f"""
                    SELECT nombre_campo, contratista, tipo_pago,
                           COALESCE(SUM(total_trabajado), 0)
                    FROM appsheet.tarjas_pagos
                    WHERE {where}
                    GROUP BY 1, 2, 3
                    """,
                    [week["inicio"], week["ultimo_dia"], *scope_params],
                )
                current_rows = cur.fetchall()
                cur.execute(
                    f"""
                    SELECT nombre_campo, contratista, tipo_pago,
                           COALESCE(SUM(total_trabajado), 0)
                    FROM appsheet.tarjas_pagos
                    WHERE {where}
                    GROUP BY 1, 2, 3
                    """,
                    [week["anterior_inicio"], week["anterior_ventana_termino"], *scope_params],
                )
                campos = dashboard_semana.by_campo(current_rows, cur.fetchall())

                # Calendar: registration, any estado. Three days back feed the alert.
                cur.execute(
                    f"""
                    SELECT DISTINCT fecha::date, contratista, nombre_campo
                    FROM appsheet.tarjas_pagos
                    WHERE fecha::date BETWEEN %s AND %s
                      AND {not_tractorista_sql()}{scope_sql}
                    """,
                    [
                        week["inicio"] - datetime.timedelta(
                            days=dashboard_semana.ALERT_LOOKBACK_DAYS
                        ),
                        week["ultimo_dia"],
                        *scope_params,
                    ],
                )
                calendar_rows = cur.fetchall()
                try:
                    alert_config = _load_alert_config(cur)
                except Exception:
                    logger.exception("dashboard alert config failed")
                    conn.rollback()
                    alert_config = {"activo": False, "campos": {}}
                cosecha = dashboard_semana.cosecha_by_predio(
                    query_detalle(
                        cur,
                        week["inicio"].isoformat(),
                        week["ultimo_dia"].isoformat(),
                        empresa=empresa,
                        contratista=contratista,
                    )
                )
    finally:
        conn.close()

    current = [r for r in daily_rows if r[0] >= week["inicio"]]
    previous = [r for r in daily_rows if r[0] < week["inicio"]]
    acumulado = dashboard_semana.window_total(current, week["inicio"], week["ultimo_dia"])
    prev_window = dashboard_semana.window_total(
        previous, week["anterior_inicio"], week["anterior_ventana_termino"]
    )
    prev_total = dashboard_semana.window_total(
        previous, week["anterior_inicio"], week["anterior_termino"]
    )
    payload = {
        "en_curso": week["inicio"] <= today <= week["termino"],
        "semana": {
            k: (v.isoformat() if isinstance(v, datetime.date) else v)
            for k, v in week.items()
        },
        "hoy": today.isoformat(),
        "dias": dashboard_semana.daily_columns(week, current),
        "acumulado": acumulado,
        "anterior_misma_ventana": prev_window,
        "anterior_total": prev_total,
        "proyeccion": dashboard_semana.projection(
            acumulado, prev_window, prev_total, week["transcurridos"]
        ),
        "campos": campos,
        "calendario": dashboard_semana.calendar(week, calendar_rows, alert_config),
        "cosecha": cosecha,
    }
    dashboard_cache.put(cache_key, stamp, payload)
    return payload
