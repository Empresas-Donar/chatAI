"""
controllers/tarjas/tarjas_controller.py
---------------------------------
HTTP layer for the Tarjas reports (replaces Looker Studio pages).

Routes:
  GET  /tarjas/general                  → General operational overview
  GET  /api/tarjas/general/filters      → Filter options (general)
  GET  /api/tarjas/general              → Aggregated data (labor summary, person ranking, chart)

  GET  /tarjas/detalle                  → Weekly detail page
  GET  /api/tarjas/detalle/filters      → Filter options (detalle)
  GET  /api/tarjas/detalle              → Detail data

  GET  /tarjas/detalle-tractorista       → Weekly tractorista detail (Looker)
  GET  /api/tarjas/detalle-tractorista/filters
  GET  /api/tarjas/detalle-tractorista   → Nested Looker pivot (fecha × trabajador × labor)
  PATCH /api/tarjas/detalle-tractorista/fila  → Update estado for contratista × fecha
  PATCH /api/tarjas/detalle-tractorista/celda → Update total_tractor for a pivot cell

  GET  /tarjas/contratista              → Contractor/worker pivot page
  GET  /api/tarjas/contratista/filters  → Filter options (contratista)
  GET  /api/tarjas/contratista          → Worker-level data for pivot table

  GET  /tarjas/contratista-tractorista       → Tractorista worker pivot (Looker)
  GET  /api/tarjas/contratista-tractorista/filters
  GET  /api/tarjas/contratista-tractorista   → Raw tarjas_pagos rows (tractorista only)

  GET  /tarjas/notas                    → Notas de crédito page (contractor payment report)
  GET  /api/tarjas/notas/filters        → Filter options (notas)
  GET  /api/tarjas/notas                → Report data

  GET  /tarjas/bono-mensual             → Bonos mensuales page
  GET  /api/tarjas/bono-mensual/filters → Filter options (bono mensual)
  GET  /api/tarjas/bono-mensual         → Report data (bonos mensuales del mes)

  GET  /tarjas/hora-ponderada-9h              → Hora ponderada 9h page (Labor x CC pivot)
  GET  /api/tarjas/hora-ponderada-9h/filters  → Filter options (hora ponderada 9h)
  GET  /api/tarjas/hora-ponderada-9h          → Report data, one row per Labor+CC+Fecha cell

  GET  /tarjas/registros-campo               → App field-record timeline (audit)
  GET  /api/tarjas/registros-campo/filters   → Distinct filter dropdowns
  GET  /api/tarjas/registros-campo           → Paginated raw tarjas_pagos rows
  PATCH /api/tarjas/registros-campo/{id}     → Edit mal-digitado fields (allowlisted)
  GET  /api/tarjas/registros-campo/download-excel

  GET  /tarjas/calendario                    → App monthly calendar of field records + plans
  GET  /api/tarjas/calendario                → Per-day registro counts + overlapping plans
  GET  /api/tarjas/calendario/planes         → Planificación overlapping a given day
"""

import base64
import datetime
import decimal
import io
import json
from pathlib import Path
import logging
import re

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from xhtml2pdf import pisa

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from psycopg2 import sql as psql

from auth import require_auth
from db import get_connection
from services.cosecha_pago import LABOR as COSECHA_LABOR
from services.cosecha_pago import TIPO as COSECHA_TIPO
from services.cosecha_pago import calendar_counts, contratistas_en_periodo, payable as cosecha_payable
from services.cosecha_rendimiento import fold as fold_name
from services.cosecha_rendimiento import rut_display, rut_key
from services.export_filename import content_disposition, export_filename
from tarjas_empresa import (
    annotate_detalle_resumen,
    annotate_detalle_rows,
    format_markup,
    format_pct,
    markup_pct,
    not_tractorista_sql,
    pago_kind,
    total_empresa,
)

logger = logging.getLogger("controllers.tarjas")

# Same document with a dash, a dot or an underscore stays one person.
# A different number stays a different row, so a parent and a child show apart.
_RUT_SQL = "regexp_replace(upper(COALESCE(rut_trabajador, '')), '[^0-9K]', '', 'g')"

router = APIRouter(dependencies=[Depends(require_auth)])

_templates: Jinja2Templates = None
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

_TRACTORISTA_PAGOS_SQL = "(LOWER(TRIM(tipo_pago)) = 'tractorista')"
_DETALLE_TRACT_ESTADOS = ("Pendiente", "Aprobado")
# A tractor 5 years old or older, counted from its start date, gets 10% off.
# The stored `cumple` flag is not the source: the date is.
_CUMPLE_MAQUINA_SQL = """
SELECT upper(btrim(maquina)) AS maquina,
       CASE
         WHEN min(fecha_partida) IS NOT NULL THEN
           CASE
             WHEN min(fecha_partida) <= (CURRENT_DATE - INTERVAL '5 years')::date
             THEN 'SI' ELSE 'NO'
           END
         WHEN min(partida_texto) IS NOT NULL THEN
           CASE
             WHEN min(partida_texto) <= (CURRENT_DATE - INTERVAL '5 years')::date
             THEN 'SI' ELSE 'NO'
           END
       END AS cumple
FROM (
  SELECT maquina,
         fecha_partida,
         COALESCE(
           CASE
             WHEN btrim(coalesce("año", '')) ~ '^\\d{2}/\\d{2}/\\d{4}$'
               THEN to_date(btrim("año"), 'DD/MM/YYYY')
             WHEN btrim(coalesce("año", '')) ~ '^\\d{4}$'
               THEN make_date(btrim("año")::int, 1, 1)
           END,
           CASE WHEN anio IS NOT NULL THEN make_date(anio, 1, 1) END
         ) AS partida_texto
  FROM appsheet.tarjas_maquina
  WHERE btrim(coalesce(maquina, '')) <> ''
) m
GROUP BY 1
"""


def _fmt_clp(v) -> str:
    try:
        return f"${int(float(v or 0)):,}".replace(",", ".")
    except Exception:
        return "-"


def _cosecha_detail_lines(capachos, trato, piso, precios=None) -> list[str]:
    """Small PDF lines: the floor, then capachos at each price."""
    lines = []
    piso_i = int(round(float(piso or 0)))
    if piso_i:
        lines.append(f"piso {_fmt_clp(piso_i)}")
    if precios:
        for price in sorted(precios, key=lambda item: float(item)):
            qty = int(precios[price] or 0)
            if qty:
                lines.append(f"{qty} × {_fmt_clp(price)}")
        return lines
    capachos_i = int(capachos or 0)
    trato_i = int(round(float(trato or 0)))
    if capachos_i and trato_i % capachos_i == 0:
        lines.append(f"{capachos_i} × {_fmt_clp(trato_i // capachos_i)}")
    elif capachos_i:
        lines.append(f"{capachos_i} cap. · {_fmt_clp(trato_i)}")
    return lines


def _fmt_qty(n) -> str:
    value = float(n or 0)
    if abs(value - round(value)) < 0.001:
        return str(int(round(value)))
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _pago_detail_lines(parts: list[dict]) -> list[str]:
    """Why a tarjas day adds up: hours × rate, extra hours, or units × price."""
    if not parts:
        return []
    by_rate: dict[int, dict] = {}
    extra_hours = 0.0
    extra_money = 0.0
    tratos: dict[int, dict] = {}
    trato_hours: list[float] = []
    for part in parts:
        tipo = str(part.get("tipo_pago") or "").strip().lower()
        horas = float(part.get("horas") or 0)
        extras = float(part.get("horas_extras") or 0)
        extra_pay = float(part.get("hora_extra") or 0)
        amount = float(part.get("total") or 0)
        rate = float(part.get("valor_jornada") or 0)
        trato_rate = float(part.get("valor_trato") or 0)
        rendimiento = float(part.get("rendimiento") or 0)
        is_day = "dia" in tipo or "día" in tipo
        if not is_day and rendimiento > 0 and trato_rate > 0:
            bucket = tratos.setdefault(int(round(trato_rate)), {"qty": 0.0, "rate": trato_rate})
            bucket["qty"] += rendimiento
            if horas > 0:
                trato_hours.append(horas)
            continue
        base = amount - extra_pay if extra_pay > 0 and amount + 0.5 >= extra_pay else amount
        if horas > 0 and base > 0.5:
            key = int(round(rate)) if rate else 0
            bucket = by_rate.setdefault(key, {"horas": 0.0, "base": 0.0, "rate": rate})
            bucket["horas"] += horas
            bucket["base"] += base
        if extras > 0 and extra_pay > 0:
            extra_hours += extras
            extra_money += extra_pay
    lines: list[str] = []
    for bucket in by_rate.values():
        shown = round(bucket["rate"])
        if shown > 0 and abs(bucket["horas"] * shown - bucket["base"]) <= 1:
            lines.append(f"{_fmt_qty(bucket['horas'])} h × {_fmt_clp(shown)}")
        else:
            lines.append(f"{_fmt_qty(bucket['horas'])} h · {_fmt_clp(round(bucket['base']))}")
    if extra_hours > 0 and extra_money > 0:
        lines.append(f"{_fmt_qty(extra_hours)} h extra {_fmt_clp(round(extra_money))}")
    for bucket in tratos.values():
        if bucket["qty"] > 0 and bucket["rate"] > 0:
            lines.append(f"{_fmt_qty(bucket['qty'])} × {_fmt_clp(round(bucket['rate']))}")
    # Two cuarteles of the same media jornada both carry 4.5 h. Print it once,
    # not 9 h, so the small line matches the tarja.
    shown_hours: list[float] = []
    for horas in trato_hours:
        if any(abs(horas - kept) < 0.001 for kept in shown_hours):
            continue
        shown_hours.append(horas)
    for horas in shown_hours:
        lines.append(f"{_fmt_qty(horas)} h")
    return lines


def _person_name_html(name: str, rut, *, bold: bool = False) -> str:
    shown = _escape_html(name or "")
    if bold:
        shown = f"<b>{shown}</b>"
    doc = rut_display(rut)
    if not doc:
        return shown
    return shown + '<br/><span class="person-rut">' + _escape_html(doc) + "</span>"


def _excel_person(name, rut) -> str:
    doc = rut_display(rut)
    who = name or ""
    return f"{who}\n{doc}" if doc else who


def _row_rut_key(row: dict) -> str:
    return row.get("rut_key") or rut_key(row.get("rut") or row.get("rut_trabajador"))


def _cosecha_detail_html(lines: list[str]) -> str:
    if not lines:
        return ""
    return '<br/><span class="cosecha-detail">' + "<br/>".join(lines) + "</span>"


# Detalle contratista marks a payment when it is strictly above this amount.
# The live value is appsheet.tarjas_configuracion.umbral_diario (row 'general');
# this default only applies before that row exists.
_UMBRAL_DIARIO_DEFAULT = 30000
_UMBRAL_HIGHLIGHT_STYLE = "background:#ffedd5;color:#c2410c;font-weight:bold;"


def _exceeds_umbral_diario(amount, umbral) -> bool:
    """True when a displayed payment is strictly above the configured cap."""
    try:
        return float(amount) > float(umbral)
    except (TypeError, ValueError):
        return False


def _read_umbral_diario(cur) -> int:
    cur.execute(
        """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = 'appsheet'
          AND table_name = 'tarjas_configuracion'
        """
    )
    if cur.fetchone() is None:
        return _UMBRAL_DIARIO_DEFAULT
    cur.execute(
        """
        SELECT "umbral_diario"
        FROM appsheet.tarjas_configuracion
        WHERE "id_configuracion" = 'general'
        """
    )
    row = cur.fetchone()
    if not row or row[0] is None:
        return _UMBRAL_DIARIO_DEFAULT
    value = int(row[0])
    if value < 0:
        return _UMBRAL_DIARIO_DEFAULT
    return value


def _umbral_diario(cur) -> int:
    """Daily/line cap for Detalle contratista, in CLP.

    Stored in appsheet.tarjas_configuracion so it can change without a code
    edit. A missing table, a bad value, or a failed read keeps the default.

    The read runs inside a savepoint. The bulk PDF and the contratista query
    share this cursor; a failed SELECT would otherwise abort the whole
    transaction and take the rest of the request down with it.
    """
    try:
        cur.execute("SAVEPOINT umbral_diario")
    except Exception:
        logger.warning("umbral_diario savepoint failed; using default", exc_info=True)
        return _UMBRAL_DIARIO_DEFAULT
    try:
        return _read_umbral_diario(cur)
    except Exception:
        logger.warning(
            "umbral_diario unreadable; using %s",
            _UMBRAL_DIARIO_DEFAULT,
            exc_info=True,
        )
        try:
            cur.execute("ROLLBACK TO SAVEPOINT umbral_diario")
        except Exception:
            logger.warning("umbral_diario savepoint rollback failed", exc_info=True)
        return _UMBRAL_DIARIO_DEFAULT
    finally:
        try:
            cur.execute("RELEASE SAVEPOINT umbral_diario")
        except Exception:
            logger.warning("umbral_diario savepoint release failed", exc_info=True)


def _marked_money_td(css_class: str, width_style: str, text: str, mark: bool) -> str:
    style = width_style
    if mark:
        style += ";" + _UMBRAL_HIGHLIGHT_STYLE
    return f'<td class="{css_class}" style="{style}">{text}</td>'


def _fmt_date_display(iso: str) -> str:
    try:
        d = datetime.date.fromisoformat(iso)
        months = [
            "ene",
            "feb",
            "mar",
            "abr",
            "may",
            "jun",
            "jul",
            "ago",
            "sep",
            "oct",
            "nov",
            "dic",
        ]
        return f"{d.day} {months[d.month - 1]} {d.year}"
    except Exception:
        return iso


def _fmt_date_slash(iso: str) -> str:
    """DD/MM/YYYY — the project's date-display convention (CLAUDE.md: "sin
    excepciones"). Used in PDF headers (_pdf_header's Desde/Hasta chips and
    resumen-persona's custom header); kept separate from _fmt_date_display()
    above, which uses a different "1 jul 2026" style already relied on for
    table body date cells across several PDFs."""
    try:
        d = datetime.date.fromisoformat(iso)
        return f"{d.day:02d}/{d.month:02d}/{d.year}"
    except Exception:
        return iso


def _empresa_to_campo(empresa: str | None) -> str | None:
    return empresa or None


def _get_empresas(
    cur, table: str = "appsheet.tarjas_pagos", extra_where: str = ""
) -> list[str]:
    """Return distinct nombre_campo values as empresa options."""
    where = f"WHERE nombre_campo IS NOT NULL {('AND ' + extra_where) if extra_where else ''}"
    cur.execute(
        f"SELECT DISTINCT nombre_campo FROM {table} {where} ORDER BY nombre_campo"
    )
    return [r[0] for r in cur.fetchall()]


def _resolve_maquina_column(cur):
    """Return appsheet.tarjas_pagos column for machine/tractor, if any."""
    cur.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'appsheet' AND table_name = 'tarjas_pagos'
          AND (
            lower(column_name) IN ('maquina', 'máquina')
            OR lower(column_name) LIKE '%maquin%'
          )
        ORDER BY CASE WHEN lower(column_name) = 'maquina' THEN 0 ELSE 1 END,
                 length(column_name)
        LIMIT 1
        """
    )
    r = cur.fetchone()
    return r[0] if r else None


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


# ===========================================================================
# PDF helpers
# ===========================================================================


def _logo_b64() -> str:
    """Return the Donar logo as a base64-encoded PNG, resized to max 200 px wide.

    The original PNG is 1288×539 px (~680 KB, ~907 KB base64). Embedding that
    full size into the HTML string fed to xhtml2pdf causes text-layout corruption
    in table cells (issue #12). Resizing to ≤200 px wide brings the base64 to
    ~29 KB, which xhtml2pdf handles correctly.
    """
    path = next(
        (
            parent / "frontend" / "static" / "img" / "donar_logo.png"
            for parent in Path(__file__).resolve().parents
            if (parent / "frontend" / "static" / "img" / "donar_logo.png").is_file()
        ),
        Path(__file__).resolve().parents[3]
        / "frontend"
        / "static"
        / "img"
        / "donar_logo.png",
    )
    try:
        from PIL import Image

        img = Image.open(path)
        max_w = 200
        w, h = img.size
        if w > max_w:
            img = img.resize((max_w, int(h * max_w / w)), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _summary_table_html(resumen: list[dict], total: float, jornadas) -> str:
    """Build the Resumen table HTML for the Detalle PDF — same columns
    as the on-screen td-summary-table: Tipo, Total trabajadores, Recargo,
    Costo Empresa, Jornadas, % of Total trabajadores. `total` is unused
    (kept for call-site arity); money and % never use total_pagar
    (issue #160)."""
    _ = total
    # A caller that already folded harvest has priced it with
    # total_empresa(). Annotating again would apply the factor twice.
    ready = bool(resumen) and all(
        "total_empresa" in row and "recargo" in row and "pct" in row
        for row in resumen
    )
    rows = list(resumen) if ready else annotate_detalle_resumen(resumen)
    total_trab = sum(float(r.get("total_trabajado") or 0) for r in rows)
    total_emp = sum(float(r.get("total_empresa") or 0) for r in rows)
    # Column widths are % of this table's own (now narrower-than-100%) box
    # — without them "Jornadas"/"%" stretched much wider than their short
    # values need, across the full page (issue #132).
    W = {
        "tipo": "width:18%",
        "trab": "width:18%",
        "recargo": "width:12%",
        "empresa": "width:20%",
        "jornadas": "width:16%",
        "pct": "width:16%",
    }
    rows_html = "".join(
        f'<tr><td style="{W["tipo"]}"><span class="{_tipo_pago_badge_class(r["tipo_pago"])}">'
        f'{_escape_html(_tipo_pago_label(r["tipo_pago"]))}</span></td>'
        f'<td class="num" style="{W["trab"]}">{_fmt_clp(r.get("total_trabajado"))}</td>'
        f'<td class="num" style="{W["recargo"]}">{r.get("recargo") or format_markup(r.get("recargo_pct"))}</td>'
        f'<td class="num" style="{W["empresa"]}">{_fmt_clp(r.get("total_empresa"))}</td>'
        f'<td class="num" style="{W["jornadas"]}">{r["jornadas"]}</td>'
        f'<td class="num" style="{W["pct"]}">{format_pct(r.get("pct"))}</td></tr>'
        for r in rows
    )
    return f"""
    <table class="summary-table" style="width:72%;table-layout:fixed">
      <thead><tr>
        <th style="{W["tipo"]}">Tipo de pago</th>
        <th class="num" style="{W["trab"]}">Total trabajadores</th>
        <th class="num" style="{W["recargo"]}">Recargo</th>
        <th class="num" style="{W["empresa"]}">Costo Empresa</th>
        <th class="num" style="{W["jornadas"]}">Jornadas</th>
        <th class="num" style="{W["pct"]}">%</th>
      </tr></thead>
      <tbody>{rows_html}</tbody>
      <tfoot><tr>
        <td style="{W["tipo"]}">Total</td>
        <td class="num" style="{W["trab"]}">{_fmt_clp(total_trab)}</td>
        <td class="num" style="{W["recargo"]}">—</td>
        <td class="num" style="{W["empresa"]}">{_fmt_clp(total_emp)}</td>
        <td class="num" style="{W["jornadas"]}">{jornadas}</td>
        <td class="num" style="{W["pct"]}">{format_pct(100.0 if total_trab > 0 else None)}</td>
      </tr></tfoot>
    </table>
    """


_PDF_CSS = """
@page { size: A4 landscape; margin: 12mm 10mm; }
body { font-family: Helvetica, Arial, sans-serif; font-size: 8pt; color: #111111; margin: 0; }
.ph { border-bottom: 1px solid #cccccc; padding: 6px 0 8px 0; margin-bottom: 6px; }
.ph h1 { font-size: 12pt; font-weight: bold; color: #111111; margin: 0 0 2px 0; }
.ph-sub { font-size: 7pt; color: #555555; margin: 0; }
.ph-chips { padding: 4px 0; margin-bottom: 8px; }
.chip { display: inline-block; border: 1px solid #aaaaaa; border-radius: 2px; padding: 1px 6px; font-size: 7pt; color: #333333; margin: 2px 3px 2px 0; }
.chip b { color: #111111; }
table { width: 100%; border-collapse: collapse; font-size: 7.5pt; }
th { background: #eeeeee; color: #111111; padding: 5px 6px; text-align: left; border: 1px solid #aaaaaa; font-weight: bold; }
th.num { text-align: right; }
td { padding: 3px 6px; border: 1px solid #cccccc; vertical-align: middle; }
tr:nth-child(even) td { background: #f7f7f7; }
tr.worker-first td { border-top: 1.5px solid #888888; }
.num { text-align: right; }
.total { text-align: right; font-weight: bold; border-left: 1.5px solid #888888; }
.section-title { font-size: 9pt; font-weight: bold; margin: 12px 0 5px 0; color: #111111; }
table.pivot-wide { table-layout: fixed; font-size: 6.5pt; }
table.pivot-wide th, table.pivot-wide td { padding: 3px 3px; overflow: hidden; }
.pdf-note { font-size: 7pt; font-style: italic; color: #666666; margin: 0 0 8px 0; }
.cosecha-detail { font-size: 6pt; font-weight: normal; line-height: 1.15; color: #64748b; }
.person-rut { font-size: 6pt; font-weight: normal; line-height: 1.15; color: #64748b; }
.pdf-summary { width: 100%; border-collapse: collapse; margin: 0 0 8px 0; }
.pdf-summary td { width: 33.33%; border: 1px solid #cccccc; background: #f7f7f7; padding: 6px 10px; font-size: 8pt; text-align: center; }
.pdf-summary b { display: block; font-size: 11pt; color: #111111; }
.summary-table { width: 100%; border-collapse: collapse; font-size: 7.5pt; margin-bottom: 4px; }
.summary-table th { background: #ea8c1e; color: #ffffff; padding: 6px 8px; text-align: left; border: 1px solid #ea8c1e; font-weight: bold; }
.summary-table th.num { text-align: right; }
.summary-table td { padding: 5px 6px; border: 1px solid #cccccc; }
.summary-table tbody tr:nth-child(even) td { background: #fdf3d0; }
.summary-table tfoot td { border-top: 1.5px solid #888888; font-weight: bold; }
.badge-trato { display: inline-block; padding: 2px 10px; border-radius: 4px; background: #dbeafe; color: #1d4ed8; font-weight: bold; }
.badge-aldia { display: inline-block; padding: 2px 10px; border-radius: 4px; background: #ffedd5; color: #c2410c; font-weight: bold; }
.badge-bono { display: inline-block; padding: 2px 10px; border-radius: 4px; background: #d1fae5; color: #065f46; font-weight: bold; }
table.detalle-table th { background: #1a1a1a; color: #f5d87a; padding: 6px 8px; text-align: left; border: 1px solid #1a1a1a; font-weight: bold; }
table.detalle-table th.num { text-align: right; }
table.detalle-table tbody tr:nth-child(even) td { background: #f0ebe1; }
table.detalle-table tfoot td { border-top: 1.5px solid #888888; font-weight: bold; background: #fdf3d0; }
table.detalle-tract-pivot { margin-top: 12px; }
table.detalle-tract-pivot th.th-group { background: #1F4E79; color: #ffffff; text-align: center; }
table.detalle-tract-pivot tfoot td { font-weight: bold; background: #e8eef4; }
"""

# Shown on tractorista screens, PDFs and the purchase order. Cumple is the
# tractor older than 5 years; that age is why the 10% discount applies.
_CUMPLE_NOTA = (
    "Cumple: el tractor tiene más de 5 años y por eso se descuenta el 10%."
)
# Short line that sits on every tractorista Total (screen, PDF, Excel).
_TOTAL_ANTIGUEDAD_NOTA = "considera descuento de antigüedad (5 años)"


def _cumple_pdf_note() -> str:
    return f'<p class="pdf-note">{_escape_html(_CUMPLE_NOTA)}</p>'


def _total_antiguedad_html() -> str:
    return (
        '<br><span style="font-size:6.5pt;font-weight:normal">'
        f"{_escape_html(_TOTAL_ANTIGUEDAD_NOTA)}</span>"
    )


def _excel_total_header() -> str:
    return f"Total\n{_TOTAL_ANTIGUEDAD_NOTA}"


def _excel_suma_label() -> str:
    return f"Suma total\n{_TOTAL_ANTIGUEDAD_NOTA}"


def _stamp_excel_total(ws, col: int, row: int = 1) -> None:
    cell = ws.cell(row, col, _excel_total_header())
    cell.alignment = Alignment(
        horizontal="center", vertical="center", wrap_text=True
    )
    ws.row_dimensions[row].height = 36
    letter = openpyxl.utils.get_column_letter(col)
    if (ws.column_dimensions[letter].width or 0) < 28:
        ws.column_dimensions[letter].width = 28


# A Detalle Contratistas day cell is a CLP amount such as $31.700.
# 3.5% of an A4 landscape page clips the last digit.
_CONTRATISTA_DATE_PCT = 5.5


# Beyond this many date columns, each column becomes too narrow for
# reportlab to lay out text without overlapping neighboring cells (the
# wide-pivot PDFs are meant for weekly/biweekly ranges, matching how these
# reports are actually used — not multi-month exports).
MAX_PIVOT_DATES = 45


def _check_pivot_date_range(
    dates: list[str], report_label: str, max_dates: int = MAX_PIVOT_DATES
) -> None:
    if len(dates) > max_dates:
        raise HTTPException(
            status_code=400,
            detail=(
                f"El rango de fechas es demasiado amplio para el PDF de "
                f"'{report_label}' ({len(dates)} días). Reduce el rango a "
                f"{max_dates} días o menos, o usa la descarga en Excel."
            ),
        )


def _pdf_title(report_name: str, contratista: str | None) -> str:
    """Build the PDF title as 'Tarjas-Reporte {report_name}-{Contratista}',
    matching the naming issue #54 asked for. The contratista suffix is
    omitted when the report isn't filtered to a single contratista."""
    title = f"Tarjas-Reporte {report_name}"
    if contratista:
        title += f"-{contratista.title()}"
    return title


def _escape_html(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _pivot_col_widths(
    fixed_pct: dict[str, float], n_dates: int, date_pct: float = 3.5
) -> dict[str, str]:
    """Compute inline width styles for a wide date-pivot PDF table so xhtml2pdf's
    table-layout:fixed always fits the page — without explicit widths, reportlab
    raises 'negative availWidth' once there are enough date columns to overflow
    the page (e.g. a single week already crashes it: 7 dates + 5 fixed columns).

    Each date column gets a fixed percent-of-page width (enough for a DD/MM
    header or a short money/hours value) instead of always stretching to
    fill 100% — a range with only a handful of dates renders as a narrower
    table instead of one stretched edge-to-edge with mostly empty columns
    (issue #132). `widths["table"]` carries the resulting overall table
    width; callers must apply it to the <table> tag itself, since the
    other returned widths are percentages OF THAT (possibly narrower)
    table width, not of the page. Once enough dates would overflow 100%,
    falls back to the old behavior: fixed columns keep their given %, the
    remainder is split evenly across dates, table stays full width.
    """
    fixed_total = sum(fixed_pct.values())
    natural_total = fixed_total + date_pct * n_dates
    if n_dates and natural_total <= 100.0:
        table_pct = natural_total
        scale = 100.0 / table_pct
        widths = {k: f"width:{v * scale}%" for k, v in fixed_pct.items()}
        widths["date"] = f"width:{date_pct * scale}%"
    else:
        table_pct = 100.0 if n_dates else fixed_total
        remaining = max(0.0, 100.0 - fixed_total)
        dpct = (remaining / n_dates) if n_dates else 0.0
        widths = {k: f"width:{v}%" for k, v in fixed_pct.items()}
        widths["date"] = f"width:{dpct}%"
    widths["table"] = f"width:{table_pct}%"
    return widths


def _pdf_header(
    title: str, fecha_inicio: str, fecha_termino: str, filters: dict
) -> str:
    now = datetime.date.today().strftime("%-d de %B de %Y")
    chips = ""
    for k, v in filters.items():
        if v:
            chips += f'<span class="chip"><b>{k}:</b> {v}</span> '
    logo = _logo_b64()
    logo_cell = (
        (
            f'<td style="border:none;width:90px;padding:4px 8px;background:#1e293b;vertical-align:middle">'
            f'<img src="data:image/png;base64,{logo}" style="width:80px;height:auto" /></td>'
        )
        if logo
        else ""
    )
    return f"""
    <table style="width:100%;border:none;margin-bottom:6px">
      <tr>
        {logo_cell}
        <td style="border:none;padding:0 0 0 10px;vertical-align:middle">
          <div class="ph">
            <h1>{title}</h1>
            <p class="ph-sub">Generado el {now}</p>
          </div>
        </td>
      </tr>
    </table>
    <div class="ph-chips">
      <span class="chip"><b>Desde:</b> {_fmt_date_slash(fecha_inicio)}</span>
      <span class="chip"><b>Hasta:</b> {_fmt_date_slash(fecha_termino)}</span>
      {chips}
    </div>
    """


def _render_pdf(html: str, filename: str) -> StreamingResponse:
    buf = io.BytesIO()
    pisa.CreatePDF(io.StringIO(html), dest=buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(filename, inline=True)},
    )


# ===========================================================================
# General operacional — Labor averages, person ranking, daily chart
# ===========================================================================


@router.get("/tarjas/general", response_class=HTMLResponse)
async def tarjas_general_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_general.html")


def _same_contractor(left, right) -> bool:
    """Herbi and HERBI ML SPA are one contractor. SPA alone is too short to glue names."""
    a, b = fold_name(left), fold_name(right)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 4 and f" {short} " in f" {long} "


def _merge_contratistas(tarjas_names, cosecha_names) -> list[str]:
    """One option per contractor. The tarjas legal name wins over the app label."""
    chosen = {}
    for name in tarjas_names:
        key = fold_name(name)
        if key and key not in chosen:
            chosen[key] = name
    for name in cosecha_names:
        key = fold_name(name)
        if not key or key in chosen:
            continue
        if any(_same_contractor(name, kept) for kept in chosen.values()):
            continue
        chosen[key] = name
    return [chosen[key] for key in sorted(chosen)]


def bar_options_for_period(cur, fecha_inicio, fecha_termino, empresa=None):
    """Contractors and campos with tarjas or Zúñiga harvest in the date range.

    Empresas are every campo with tarjas rows in the range. Contratistas are
    whoever worked in the chosen campo, including a crew that only scanned
    capachos. Tractorista rows stay included: the purchase order must still
    find them.
    """
    filters = [
        "contratista IS NOT NULL",
        "fecha::date BETWEEN %s AND %s",
    ]
    params = [fecha_inicio, fecha_termino]
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(empresa)
    cur.execute(
        "SELECT DISTINCT ON (unaccent(contratista)) contratista "
        "FROM appsheet.tarjas_pagos WHERE " + " AND ".join(filters) + " "
        "ORDER BY unaccent(contratista), contratista",
        params,
    )
    contratistas = _merge_contratistas(
        [row[0] for row in cur.fetchall()],
        contratistas_en_periodo(cur, fecha_inicio, fecha_termino, empresa),
    )

    cur.execute(
        """
        SELECT DISTINCT nombre_campo FROM appsheet.tarjas_pagos
        WHERE nombre_campo IS NOT NULL
          AND fecha::date BETWEEN %s AND %s
        ORDER BY nombre_campo
        """,
        (fecha_inicio, fecha_termino),
    )
    empresas = [row[0] for row in cur.fetchall()]
    return contratistas, empresas


@router.get("/api/tarjas/general/filters")
async def get_tarjas_general_filters(
    fecha_inicio: str = Query(None),
    fecha_termino: str = Query(None),
    empresa: str = Query(None),
):
    """Distinct values for the shared filter bar.

    With both dates, contratistas are whoever has tarjas or Zúñiga harvest
    in that range. An empresa further limits contratistas to that campo.
    """
    scoped = bool(fecha_inicio or fecha_termino or empresa)
    if scoped and (
        not fecha_inicio
        or not fecha_termino
        or not _DATE_RE.match(fecha_inicio)
        or not _DATE_RE.match(fecha_termino)
    ):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            centros_costo = _fetch_cc_filter_options(
                cur, extra_sql=not_tractorista_sql()
            )

            cur.execute(
                "SELECT DISTINCT tipo_pago FROM appsheet.tarjas_pagos "
                f"WHERE tipo_pago IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY tipo_pago"
            )
            tipos_pago = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT labor FROM appsheet.tarjas_pagos "
                f"WHERE labor IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY labor"
            )
            labores = [r[0] for r in cur.fetchall()]

            # Shared bar (fil-contratista / fil-empresa), also used by the
            # tractorista purchase order. A contractor who only has
            # tipo_pago Tractorista must stay selectable. Report queries
            # still exclude those rows via not_tractorista_sql().
            if scoped:
                contratistas, empresas = bar_options_for_period(
                    cur, fecha_inicio, fecha_termino, empresa or None
                )
            else:
                cur.execute(
                    "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                    "WHERE contratista IS NOT NULL "
                    "ORDER BY unaccent(contratista), contratista"
                )
                contratistas = [r[0] for r in cur.fetchall()]
                empresas = _get_empresas(cur, "appsheet.tarjas_pagos")
    finally:
        conn.close()

    return {
        "centros_costo": centros_costo,
        "tipos_pago": tipos_pago,
        "labores": labores,
        "contratistas": contratistas,
        "empresas": empresas,
    }


def _build_pagos_where(
    fecha_inicio,
    fecha_termino,
    centro_costo,
    tipo_pago,
    labor,
    alias="",
    contratista=None,
    nombre_campo=None,
):
    """Build WHERE clause + params for tarjas_pagos queries."""
    pfx = f"{alias}." if alias else ""
    filters = [
        f"{pfx}fecha::date BETWEEN %s AND %s",
        not_tractorista_sql(f"{pfx}tipo_pago"),
    ]
    params: list = [fecha_inicio, fecha_termino]
    if centro_costo:
        filters.append(f"{pfx}cuartel_cc = %s")
        params.append(centro_costo)
    if tipo_pago:
        filters.append(f"{pfx}tipo_pago = %s")
        params.append(tipo_pago)
    if labor:
        filters.append(f"{pfx}labor = %s")
        params.append(labor)
    if contratista:
        filters.append(f"{pfx}contratista = %s")
        params.append(contratista)
    if nombre_campo:
        filters.append(f"{pfx}nombre_campo = %s")
        params.append(nombre_campo)
    return "WHERE " + " AND ".join(filters), params


@router.get("/api/tarjas/general")
async def get_tarjas_general(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _build_pagos_where(
        fecha_inicio,
        fecha_termino,
        centro_costo,
        tipo_pago,
        labor,
        contratista=contratista,
        nombre_campo=_empresa_to_campo(empresa),
    )

    try:
        with conn.cursor() as cur:
            _horas_expr = "NULLIF(SUM(horas_trabajadas), 0)"
            _horas_sum  = "COALESCE(SUM(horas_trabajadas), 0)"
            # 1) Average earnings per labor
            cur.execute(
                f"""
                SELECT
                    labor,
                    ROUND(AVG(total_trabajado)::numeric, 0)                        AS promedio_diario,
                    ROUND(SUM(total_trabajado)::numeric / {_horas_expr}, 0)        AS ganancia_hora,
                    ROUND(({_horas_sum})::numeric, 1)                              AS total_horas,
                    COALESCE(SUM(total_trabajado), 0)                              AS total
                FROM appsheet.tarjas_pagos
                {where}
                GROUP BY labor
                ORDER BY total DESC
            """,
                params,
            )
            labor_summary = _rows_to_dicts(cur)

            # 2) Person ranking (top 6 earners)
            cur.execute(
                f"""
                SELECT
                    trabajador,
                    {_RUT_SQL} AS rut_key,
                    contratista,
                    ROUND(AVG(total_trabajado)::numeric, 0)                        AS promedio_diario,
                    ROUND(SUM(total_trabajado)::numeric / {_horas_expr}, 0)        AS ganancia_hora,
                    ROUND(({_horas_sum})::numeric, 1)                              AS total_horas,
                    COALESCE(SUM(total_trabajado), 0)                              AS total
                FROM appsheet.tarjas_pagos
                {where}
                GROUP BY trabajador, {_RUT_SQL}, contratista
                ORDER BY total DESC
                LIMIT 6
            """,
                params,
            )
            person_ranking = _rows_to_dicts(cur)

            # 3) Daily average by labor × cuadrilla (top 6 workers)
            p_where, p_params = _build_pagos_where(
                fecha_inicio,
                fecha_termino,
                centro_costo,
                tipo_pago,
                labor,
                alias="p",
                contratista=contratista,
                nombre_campo=_empresa_to_campo(empresa),
            )
            cur.execute(
                f"""
                WITH top_workers AS (
                    SELECT trabajador
                    FROM appsheet.tarjas_pagos
                    {where}
                    GROUP BY trabajador
                    ORDER BY SUM(total_trabajado) DESC
                    LIMIT 6
                )
                SELECT
                    p.labor,
                    p.trabajador,
                    ROUND(AVG(p.total_trabajado)::numeric, 2) AS avg_daily
                FROM appsheet.tarjas_pagos p
                JOIN top_workers tw ON tw.trabajador = p.trabajador
                {p_where}
                GROUP BY p.labor, p.trabajador
                ORDER BY p.labor, avg_daily DESC
            """,
                params + p_params,
            )
            chart_data = _rows_to_dicts(cur)
            cosecha = _cosecha_if_open(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                blocked=bool(centro_costo or labor or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)),
                tipo_pago=tipo_pago,
            )
    finally:
        conn.close()

    payload = {
        "labor_summary": labor_summary,
        "person_ranking": person_ranking,
        "chart_data": chart_data,
    }
    if cosecha:
        payload["cosecha"] = cosecha
    return payload


# ===========================================================================
# Detalle semanal
# ===========================================================================


@router.get("/tarjas/detalle", response_class=HTMLResponse)
async def tarjas_detail_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_detail.html")


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


@router.get("/api/tarjas/detalle/filters")
async def get_tarjas_filters():
    """Distinct values for each filter dropdown."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista "
                "FROM appsheet.tarjas_reporte "
                f"WHERE {not_tractorista_sql()} "
                "ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]

            cur.execute(
                f"""
                SELECT DISTINCT r."CC", cc.cultivo, cc.valor_odoo
                FROM appsheet.tarjas_reporte r
                LEFT JOIN appsheet.tarjas_cc cc ON cc.id_cc::text = r."CC"::text
                WHERE r."CC" IS NOT NULL
                  AND {not_tractorista_sql("r.tipo_pago")}
                ORDER BY r."CC"
                """
            )
            centros_costo = [
                {"id": str(code), "label": _cc_filter_label(code, cultivo, valor)}
                for code, cultivo, valor in cur.fetchall()
            ]

            cur.execute(
                'SELECT DISTINCT "Nombre Labor" FROM appsheet.tarjas_reporte '
                f"WHERE {not_tractorista_sql()} "
                'ORDER BY "Nombre Labor"'
            )
            labores = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT nombre_campo FROM appsheet.tarjas_reporte "
                f"WHERE {not_tractorista_sql()} "
                "ORDER BY nombre_campo"
            )
            campos = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur, "appsheet.tarjas_reporte", extra_where=not_tractorista_sql()
            )
    finally:
        conn.close()

    return {
        "contratistas": contratistas,
        "empresas": empresas,
        "centros_costo": centros_costo,
        "labores": labores,
        "campos": campos,
    }


def _build_detalle_filters(
    fecha_inicio,
    fecha_termino,
    contratista=None,
    empresa=None,
    centro_costo=None,
    tipo_pago=None,
    labor=None,
    campo=None,
):
    """WHERE for Detalle operacional on tarjas_pagos.

    Estado Aprobado, and Tractorista stays out. Costo por hora, Total
    unitario and % del pago are based on total_trabajado. Costo Empresa is
    total_trabajado × factor. The stored total_pagar column is not used
    for displayed money on this report.
    """
    filters = ["fecha::date BETWEEN %s AND %s", "estado = 'Aprobado'", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if labor:
        filters.append("labor = %s")
        params.append(labor)
    if campo:
        filters.append("nombre_campo = %s")
        params.append(campo)
    return "WHERE " + " AND ".join(filters), params


def _valor_odoo_cuartel_count(valor_odoo) -> int:
    """How many analytic CC keys are in tarjas_cc.valor_odoo (skip empty keys)."""
    if valor_odoo is None:
        return 0
    parsed = valor_odoo
    if isinstance(parsed, str):
        raw = parsed.strip()
        if not raw:
            return 0
        try:
            parsed = json.loads(raw)
        except ValueError:
            return 0
    if not isinstance(parsed, dict):
        return 0
    return sum(1 for k in parsed if k not in (None, ""))


def _nombre_cc_label(id_cc, cultivo, valor_odoo) -> str | None:
    """Detalle 'Nombre CC': real cultivo name, else '{code} (N cuarteles)'.

    Distribution models (800, 878, …) used to store the code in cultivo.
    After sync_cc overlays tarjas_cc_nombres, cultivo is CAMPO ZÚÑIGA.
    The N-cuarteles fallback only applies when cultivo is still the code.
    """
    code = "" if id_cc is None else str(id_cc).strip()
    name = "" if cultivo is None else str(cultivo).strip()
    if name and name != code:
        return name
    n = _valor_odoo_cuartel_count(valor_odoo)
    if n > 1 and code:
        return f"{code} ({n} cuarteles)"
    return name or None


def _cc_filter_label(id_cc, cultivo, valor_odoo) -> str:
    """Dropdown text: '800 — CAMPO ZÚÑIGA', else the bare code."""
    code = "" if id_cc is None else str(id_cc).strip()
    raw = "" if cultivo is None else str(cultivo).strip()
    if raw and raw != code:
        return f"{code} — {raw}"
    return code


def _apply_nombre_cc(rows, id_key: str, name_key: str, valor_key: str = "valor_odoo"):
    """Overwrite name_key with _nombre_cc_label and drop valor_odoo."""
    for r in rows:
        r[name_key] = _nombre_cc_label(
            r.get(id_key), r.get(name_key), r.pop(valor_key, None)
        )
    return rows


def _fetch_cc_filter_options(cur, extra_sql: str = "", params=()) -> list[dict]:
    """Distinct cuartel_cc values as {id, label} for filter dropdowns."""
    extra = f" AND {extra_sql}" if extra_sql else ""
    cur.execute(
        f"""
        SELECT DISTINCT tarjas_pagos.cuartel_cc, cc.cultivo, cc.valor_odoo
        FROM appsheet.tarjas_pagos
        LEFT JOIN appsheet.tarjas_cc cc
          ON cc.id_cc::text = tarjas_pagos.cuartel_cc::text
        WHERE tarjas_pagos.cuartel_cc IS NOT NULL{extra}
        ORDER BY tarjas_pagos.cuartel_cc
        """,
        params,
    )
    return [
        {"id": str(code), "label": _cc_filter_label(code, cultivo, valor)}
        for code, cultivo, valor in cur.fetchall()
    ]


def _attach_cc_nombres(cur, rows, id_key: str, name_key: str = "centro_costo_nombre"):
    """Look up tarjas_cc.cultivo for already-fetched rows (registros / calendario)."""
    codes = sorted(
        {
            str(r.get(id_key)).strip()
            for r in rows
            if r.get(id_key) not in (None, "")
        }
    )
    lookup: dict = {}
    if codes:
        cur.execute(
            """
            SELECT id_cc::text, cultivo, valor_odoo
            FROM appsheet.tarjas_cc
            WHERE id_cc::text = ANY(%s)
            """,
            (codes,),
        )
        lookup = {a: (b, c) for a, b, c in cur.fetchall()}
    for r in rows:
        code = str(r.get(id_key) or "").strip()
        cultivo, valor = lookup.get(code, (None, None))
        r[name_key] = _nombre_cc_label(code or None, cultivo, valor)
    return rows


def _lookup_nombre_cc(cur, id_cc) -> str | None:
    if not id_cc:
        return None
    cur.execute(
        "SELECT cultivo, valor_odoo FROM appsheet.tarjas_cc WHERE id_cc::text = %s",
        (str(id_cc),),
    )
    row = cur.fetchone()
    if not row:
        return None
    return _nombre_cc_label(id_cc, row[0], row[1])


def _query_detalle_rows(cur, where, params):
    cur.execute(
        f"""
        SELECT
            p.tipo_pago,
            p.labor                                                   AS labor,
            p.cuartel_cc                                              AS centro_costo,
            cc.cultivo                                                AS centro_costo_nombre,
            cc.valor_odoo                                             AS valor_odoo,
            COUNT(*)                                                  AS jornadas,
            SUM(p.horas_trabajadas)                                   AS horas_trabajadas,
            CASE WHEN COUNT(*) > 0
                 THEN ROUND((SUM(p.total_trabajado) / COUNT(*))::numeric, 2)
                 ELSE NULL END                                        AS total_unitario,
            SUM(p.total_pagar)                                        AS costo_total,
            SUM(p.total_trabajado)                                    AS total_trabajado,
            CASE WHEN SUM(p.horas_trabajadas) > 0
                 THEN ROUND((SUM(p.total_trabajado) / SUM(p.horas_trabajadas))::numeric, 0)
                 ELSE NULL END                                        AS costo_hora,
            ROUND(
                SUM(p.total_trabajado)::numeric
                / NULLIF(
                    SUM(SUM(p.total_trabajado)) FILTER (
                        WHERE p.tipo_pago IN ('trato', 'Al dia', 'Al día')
                    ) OVER (),
                    0
                  ) * 100,
                2
            )                                                         AS pct_pago,
            p.nombre_campo
        FROM appsheet.tarjas_pagos p
        LEFT JOIN appsheet.tarjas_cc cc ON cc.id_cc::text = p.cuartel_cc::text
        {where}
        GROUP BY p.tipo_pago, p.labor, p.cuartel_cc, cc.cultivo, cc.valor_odoo, p.nombre_campo
        ORDER BY p.tipo_pago DESC, p.labor, p.cuartel_cc
    """,
        params,
    )
    rows = annotate_detalle_rows(_rows_to_dicts(cur))
    return _apply_nombre_cc(rows, "centro_costo", "centro_costo_nombre")


def _query_detalle_resumen(cur, where, params):
    """Sum total_trabajado (and total_pagar for other callers) by tipo_pago.

    Resumen money / % / pie use total_trabajado and Costo Empresa
    (issue #160); total_pagar is not used for that table.
    """
    cur.execute(
        f"""
        SELECT tipo_pago,
               COALESCE(SUM(total_pagar), 0)     AS total_pagar,
               COALESCE(SUM(total_trabajado), 0) AS total_trabajado,
               COUNT(*)                          AS jornadas
        FROM appsheet.tarjas_pagos {where}
        GROUP BY tipo_pago ORDER BY tipo_pago
    """,
        params,
    )
    return _rows_to_dicts(cur)


# Mirrors the TIPO_LABELS / TIPO_CLASS maps in tarjas_detail.js so the PDF
# summary table and pie chart match the screen exactly, including the
# fallback for tipo_pago values outside "trato"/"Al dia" (e.g. "Tractorista",
# "Bono"): plain label, no badge class, orange slice.
_TIPO_PAGO_LABELS = {"trato": "Trato", "Al dia": "Al Día", "Al día": "Al Día", "Bono": "Bono", "bono": "Bono"}
_TIPO_PAGO_BADGE_CLASS = {
    "trato": "badge-trato",
    "Al dia": "badge-aldia",
    "Al día": "badge-aldia",
    "Bono": "badge-bono",
    "bono": "badge-bono",
}


def _tipo_pago_label(tipo_pago: str) -> str:
    return _TIPO_PAGO_LABELS.get(tipo_pago, tipo_pago)


def _tipo_pago_badge_class(tipo_pago: str) -> str:
    return _TIPO_PAGO_BADGE_CLASS.get(tipo_pago, "")


def _fold_tipo(tipo) -> str:
    return (tipo or "").casefold().replace("í", "i")


def _add_cosecha_into_tipo(resumen: list[dict], tipo: str, amount, jornadas) -> None:
    """Fold harvest worker pay into the matching row and add its Costo Empresa.

    total_trabajado stays the worker amount. total_empresa adds
    total_empresa(tipo, amount) on top of the tarjas bill, same as the OC.
    """
    if not amount:
        return
    billed = float(total_empresa(tipo, amount))
    recargo = markup_pct(tipo)
    wanted = _fold_tipo(tipo)
    row = next((item for item in resumen if _fold_tipo(item.get("tipo_pago")) == wanted), None)
    if row is None:
        resumen.append(
            {
                "tipo_pago": tipo,
                "total_pagar": amount,
                "total_trabajado": amount,
                "jornadas": jornadas,
                "total_empresa": billed,
                "recargo_pct": float(recargo),
                "recargo": format_markup(recargo),
                "es_cosecha": True,
            }
        )
        return
    row["total_trabajado"] = float(row.get("total_trabajado") or 0) + float(amount)
    row["total_pagar"] = float(row.get("total_pagar") or 0) + float(amount)
    row["total_empresa"] = float(row.get("total_empresa") or 0) + billed
    row["jornadas"] = (row.get("jornadas") or 0) + jornadas
    if recargo:
        row["recargo_pct"] = float(recargo)
        row["recargo"] = format_markup(recargo)


def _price_cosecha_detail_rows(rows: list[dict]) -> None:
    """Price each harvest detail row. The last row of a tipo absorbs rounding."""
    buckets: dict[str, list] = {}
    for row in rows:
        tipo = "al dia" if row.get("al_dia") else (row.get("tipo_pago") or "trato")
        buckets.setdefault(tipo, []).append(row)
    for tipo, group in buckets.items():
        base = sum(float(row.get("total_trabajado") or 0) for row in group)
        target = float(total_empresa(tipo, base)) if base else 0.0
        running = 0.0
        for index, row in enumerate(group):
            worker = float(row.get("total_trabajado") or 0)
            if index == len(group) - 1:
                billed = target - running
            else:
                billed = float(total_empresa(tipo, worker))
                running += billed
            row["total_empresa"] = billed
            row["adicional"] = billed - worker


def _append_cosecha_detalle(resumen: list[dict], rows: list[dict], cosecha: dict) -> None:
    """Fold harvest into the detalle. Capachos and the floor are trato.

    Worker pay stays in total_trabajado. Costo Empresa adds the contractor
    rate from total_empresa(), same as the other labores on this report.
    """
    _add_cosecha_into_tipo(
        resumen, "trato", cosecha.get("pago_trato") or 0, cosecha.get("jornadas_trato") or 0
    )
    _add_cosecha_into_tipo(
        resumen, "Al dia", cosecha.get("pago_al_dia") or 0, cosecha.get("jornadas_al_dia") or 0
    )
    grand = sum(float(row.get("total_trabajado") or 0) for row in resumen)
    for row in resumen:
        trab = float(row.get("total_trabajado") or 0)
        row["pct"] = round(trab / grand * 100, 2) if grand else None
    harvest_rows = []
    for line in cosecha["lines"]:
        harvest_rows.append(
            {
                "tipo_pago": line.get("tipo_pago") or COSECHA_TIPO,
                "labor": line.get("labor") or "COSECHA",
                "centro_costo": line.get("cc") or "",
                "centro_costo_nombre": line.get("cultivo") or "",
                "valor_odoo": line.get("valor_odoo"),
                "jornadas": line.get("jornadas"),
                "horas_trabajadas": None,
                "total_unitario": line.get("total_unitario"),
                "costo_total": line["total_labor"],
                "total_trabajado": line["total_trabajado"],
                "costo_hora": None,
                "nombre_campo": "ZUÑIGA",
                "total_empresa": line.get("total_trabajado"),
                "es_cosecha": True,
                "al_dia": bool(line.get("al_dia")),
                "detalle": line.get("detalle") or {},
            }
        )
    _price_cosecha_detail_rows(harvest_rows)
    _apply_nombre_cc(harvest_rows, "centro_costo", "centro_costo_nombre")
    rows.extend(harvest_rows)
    detail_grand = sum(float(row.get("total_trabajado") or 0) for row in rows)
    for row in rows:
        trab = float(row.get("total_trabajado") or 0)
        row["pct_pago"] = round(trab / detail_grand * 100, 2) if detail_grand else 0.0


def _cosecha_tipo_mode(tipo_pago):
    """Which harvest rows a tipo filter keeps. None means the filter excludes harvest."""
    if not tipo_pago:
        return "all"
    folded = tipo_pago.casefold().replace("í", "i")
    if folded in {"al dia", "cosecha · al dia"}:
        return "al_dia"
    if folded in {"trato", "cosecha"}:
        return "trato"
    return None


def _narrow_cosecha(cosecha, tipo_pago):
    if not cosecha:
        return None
    mode = _cosecha_tipo_mode(tipo_pago)
    if mode is None:
        return None
    if mode != "all":
        keep_daily = mode == "al_dia"
        cosecha["personas_dias"] = [
            row for row in cosecha["personas_dias"] if bool(row.get("al_dia")) == keep_daily
        ]
        cosecha["lines"] = [
            line for line in cosecha["lines"] if bool(line.get("al_dia")) == keep_daily
        ]
        cosecha["pago_al_dia"] = sum(
            row["a_pagar"] for row in cosecha["personas_dias"] if row.get("al_dia")
        )
        cosecha["pago_trato"] = sum(
            row["a_pagar"] for row in cosecha["personas_dias"] if not row.get("al_dia")
        )
        cosecha["jornadas_al_dia"] = sum(1 for row in cosecha["personas_dias"] if row.get("al_dia"))
        cosecha["jornadas_trato"] = sum(1 for row in cosecha["personas_dias"] if not row.get("al_dia"))
        cosecha["total"] = cosecha["pago_trato"] + cosecha["pago_al_dia"]
        cosecha["jornadas"] = cosecha["jornadas_trato"] + cosecha["jornadas_al_dia"]
    return cosecha if cosecha["total"] else None


def _cosecha_if_open(cur, fecha_inicio, fecha_termino, contratista, empresa, blocked, tipo_pago=None):
    if blocked:
        return None
    data = cosecha_payable(
        cur, fecha_inicio, fecha_termino, contratista or None, empresa or None
    )
    if not data["total"]:
        return None
    return _narrow_cosecha(data, tipo_pago)


@router.get("/api/tarjas/detalle")
async def get_tarjas_detail(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
    campo: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _build_detalle_filters(
        fecha_inicio,
        fecha_termino,
        contratista,
        empresa,
        centro_costo,
        tipo_pago,
        labor,
        campo,
    )

    try:
        with conn.cursor() as cur:
            resumen = annotate_detalle_resumen(
                _query_detalle_resumen(cur, where, params)
            )
            rows = _query_detalle_rows(cur, where, params)
            cosecha = _cosecha_if_open(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                blocked=bool(centro_costo or labor or campo or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)),
                tipo_pago=tipo_pago,
            )
    finally:
        conn.close()

    if cosecha:
        _append_cosecha_detalle(resumen, rows, cosecha)

    total_trabajado = sum(float(r["total_trabajado"] or 0) for r in resumen)
    total_empresa = sum(float(r["total_empresa"] or 0) for r in resumen)
    jornadas_general = sum(r["jornadas"] for r in resumen)

    return {
        "resumen": resumen,
        "total": total_trabajado,
        "total_trabajado": total_trabajado,
        "total_empresa": total_empresa,
        "jornadas": jornadas_general,
        "rows": rows,
        "count": len(rows),
    }


# ===========================================================================
# Detalle de la semana tractorista (Looker: Detalle tractorista)
# ===========================================================================


def _detalle_tractorista_where(
    fecha_inicio: str,
    fecha_termino: str,
    contratista: str | None = None,
    empresa: str | None = None,
    centro_costo: str | None = None,
    labor: str | None = None,
    campo: str | None = None,
) -> tuple[str, list]:
    """WHERE for Detalle tractorista on tarjas_pagos (all estados).

    tarjas_reporte hides Pendiente and sums total_pagar; tractorista money
    is total_tractor (issue #152).
    """
    filters = ["fecha::date BETWEEN %s AND %s", _TRACTORISTA_PAGOS_SQL]
    params: list = [fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if labor:
        filters.append("labor = %s")
        params.append(labor)
    if campo:
        filters.append("nombre_campo = %s")
        params.append(campo)
    return "WHERE " + " AND ".join(filters), params


def _fetch_detalle_tractorista_filter_options(cur, where: str, params: list) -> dict:
    """Distinct dropdown values for the current tractorista WHERE (one scan)."""
    cur.execute(
        f"""
        SELECT tarjas_pagos.contratista, tarjas_pagos.nombre_campo,
               tarjas_pagos.cuartel_cc, tarjas_pagos.labor,
               cc.cultivo, cc.valor_odoo
        FROM appsheet.tarjas_pagos
        LEFT JOIN appsheet.tarjas_cc cc
          ON cc.id_cc::text = tarjas_pagos.cuartel_cc::text
        {where}
        """,
        params,
    )
    contratistas, empresas, labores = set(), set(), set()
    centros: dict[str, str] = {}
    for contratista, campo, cc, labor, cultivo, valor in cur.fetchall():
        if contratista:
            contratistas.add(contratista)
        if campo:
            empresas.add(campo)
        if cc:
            code = str(cc)
            centros[code] = _cc_filter_label(cc, cultivo, valor)
        if labor:
            labores.add(labor)
    return {
        "contratistas": sorted(contratistas),
        "empresas": sorted(empresas),
        "centros_costo": [
            {"id": k, "label": centros[k]} for k in sorted(centros)
        ],
        "labores": sorted(labores),
    }


def _fetch_detalle_tractorista_rows(cur, where: str, params: list) -> list[dict]:
    """Raw (fecha, contratista, trabajador, labor, monto) cells for the
    Looker nested pivot. Shared by JSON, Excel and PDF (issues #152/#153).

    `monto` is what the report shows. When the tractor cumple, that tarja
    is already minus 10%. A row without máquina takes the tractor of that
    worker that day, when the day has only one.
    """
    cur.execute(
        f"""
        WITH catalogo AS (
            {_CUMPLE_MAQUINA_SQL}
        ),
        base AS (
            SELECT fecha, contratista, trabajador, labor, estado,
                   total_tractor, maquina, horas_trabajadas
            FROM appsheet.tarjas_pagos
            {where}
        ),
        dia AS (
            SELECT b.fecha::date AS fecha,
                   b.trabajador,
                   CASE
                     WHEN count(DISTINCT upper(btrim(b.maquina)))
                          FILTER (WHERE btrim(coalesce(b.maquina, '')) <> '') = 1
                     THEN max(c.cumple)
                   END AS cumple,
                   array_agg(DISTINCT btrim(b.maquina))
                     FILTER (WHERE btrim(coalesce(b.maquina, '')) <> '') AS tractores
            FROM base b
            LEFT JOIN catalogo c ON c.maquina = upper(btrim(b.maquina))
            GROUP BY b.fecha::date, b.trabajador
        )
        SELECT
            b.fecha::date::text AS fecha,
            b.contratista,
            b.trabajador,
            b.labor,
            COALESCE(SUM(
                CASE
                  WHEN coalesce(
                         c.cumple,
                         CASE
                           WHEN btrim(coalesce(b.maquina, '')) = '' THEN d.cumple
                         END
                       ) = 'SI'
                  THEN ROUND(COALESCE(b.total_tractor, 0)::numeric * 0.9)
                  ELSE COALESCE(b.total_tractor, 0)
                END
            ), 0) AS monto,
            COALESCE(SUM(COALESCE(b.total_tractor, 0)), 0) AS monto_bruto,
            COALESCE(SUM(
                CASE
                  WHEN coalesce(
                         c.cumple,
                         CASE
                           WHEN btrim(coalesce(b.maquina, '')) = '' THEN d.cumple
                         END
                       ) = 'SI'
                  THEN COALESCE(b.total_tractor, 0)
                  ELSE 0
                END
            ), 0) AS monto_base,
            COALESCE(SUM(
                CASE
                  WHEN lower(trim(coalesce(b.labor, ''))) LIKE '%%hora extra%%'
                  THEN COALESCE(b.horas_trabajadas, 0)
                  ELSE 0
                END
            ), 0) AS horas,
            BOOL_OR(
                coalesce(
                    c.cumple,
                    CASE
                      WHEN btrim(coalesce(b.maquina, '')) = '' THEN d.cumple
                    END
                ) = 'SI'
                AND COALESCE(b.total_tractor, 0) <> 0
            ) AS con_descuento,
            BOOL_AND(
                coalesce(
                    c.cumple,
                    CASE
                      WHEN btrim(coalesce(b.maquina, '')) = '' THEN d.cumple
                    END
                ) = 'SI'
                OR COALESCE(b.total_tractor, 0) = 0
            ) AS descuento_total,
            MIN(b.estado) AS estado,
            COUNT(DISTINCT b.estado) AS n_estados,
            COALESCE(
                array_agg(DISTINCT btrim(b.maquina))
                  FILTER (WHERE btrim(coalesce(b.maquina, '')) <> ''),
                max(d.tractores)
            ) AS tractores
        FROM base b
        LEFT JOIN catalogo c ON c.maquina = upper(btrim(b.maquina))
        LEFT JOIN dia d
          ON d.fecha = b.fecha::date
         AND d.trabajador IS NOT DISTINCT FROM b.trabajador
        GROUP BY b.fecha::date, b.contratista, b.trabajador, b.labor
        ORDER BY b.contratista, b.fecha::date, b.trabajador, b.labor
        """,
        params,
    )
    rows = _rows_to_dicts(cur)
    _stamp_detalle_carnet(cur, rows)
    return rows


def _stamp_detalle_carnet(cur, rows: list[dict]) -> None:
    """Carnet vigente that day. No ficha is charged as con carnet."""
    cur.execute(
        """
        SELECT trabajador, desde, hasta, carnet
        FROM appsheet.tarjas_esquema_tractorista
        """
    )
    esquemas = cur.fetchall()
    for row in rows:
        day = datetime.date.fromisoformat(row["fecha"]) if row.get("fecha") else None
        name = row.get("trabajador") or ""
        hits = [
            item for item in esquemas
            if item[0] == name and day is not None
            and item[1] <= day and (item[2] is None or item[2] >= day)
        ]
        if not hits:
            row["carnet"] = True
            continue
        vigente = max(hits, key=lambda item: item[1])
        row["carnet"] = bool(vigente[3])


def _carnet_etiqueta(flags: set[bool]) -> str:
    if flags == {True}:
        return "Con carnet"
    if flags == {False}:
        return "Sin carnet"
    if True in flags and False in flags:
        return "Carnet según el día"
    return ""


def _general_tractorista_where(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    centro_costo: str | None = None,
    labor: str | None = None,
    maquina: str | None = None,
    contratista: str | None = None,
    empresa: str | None = None,
) -> tuple[str, list]:
    """Same WHERE as the General tractorista screen — JSON, Excel and PDF."""
    filters = ["fecha::date BETWEEN %s AND %s", _TRACTORISTA_PAGOS_SQL]
    params: list = [fecha_inicio, fecha_termino]
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if labor:
        filters.append("labor = %s")
        params.append(labor)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    maq_col = _resolve_maquina_column(cur)
    if maq_col and isinstance(maquina, str) and maquina.strip():
        frag = psql.SQL("{} = %s").format(psql.Identifier(maq_col))
        filters.append(frag.as_string(cur.connection))
        params.append(maquina)
    return "WHERE " + " AND ".join(filters), params


def _resumen_persona_tractorista_where(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    trabajador: str | None = None,
    tipo_pago: str | None = None,
    maquina: str | None = None,
    contratista: str | None = None,
    empresa: str | None = None,
) -> tuple[str, list]:
    """Same WHERE as the Resumen tractorista screen — JSON, Excel and PDF."""
    filters = ["fecha::date BETWEEN %s AND %s", _TRACTORISTA_PAGOS_SQL]
    params: list = [fecha_inicio, fecha_termino]
    if trabajador:
        filters.append("trabajador = %s")
        params.append(trabajador)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    maq_col = _resolve_maquina_column(cur)
    if maq_col and isinstance(maquina, str) and maquina.strip():
        frag = psql.SQL("{} = %s").format(psql.Identifier(maq_col))
        filters.append(frag.as_string(cur.connection))
        params.append(maquina)
    return "WHERE " + " AND ".join(filters), params


def _tractorista_neto_source(where: str) -> str:
    """Tarjas in `where`, with the 10% already off when the tractor cumple.

    A row without máquina takes the tractor of that worker that day, when
    the day has only one. Same rule as Detalle tractorista.
    """
    return f"""
    (
      WITH catalogo AS (
        {_CUMPLE_MAQUINA_SQL}
      ),
      base AS (
        SELECT fecha, contratista, trabajador, labor, cuartel_cc,
               total_tractor, maquina, horas_trabajadas, horas_extras
        FROM appsheet.tarjas_pagos
        {where}
      ),
      dia AS (
        SELECT b.fecha::date AS fecha,
               b.trabajador,
               CASE
                 WHEN count(DISTINCT upper(btrim(b.maquina)))
                      FILTER (WHERE btrim(coalesce(b.maquina, '')) <> '') = 1
                 THEN max(c.cumple)
               END AS cumple
        FROM base b
        LEFT JOIN catalogo c ON c.maquina = upper(btrim(b.maquina))
        GROUP BY b.fecha::date, b.trabajador
      )
      SELECT
        b.fecha,
        b.contratista,
        b.trabajador,
        b.labor,
        b.cuartel_cc,
        b.maquina,
        b.horas_trabajadas,
        b.horas_extras,
        (
          coalesce(
            c.cumple,
            CASE
              WHEN btrim(coalesce(b.maquina, '')) = '' THEN d.cumple
            END
          ) = 'SI'
          AND COALESCE(b.total_tractor, 0) <> 0
        ) AS con_descuento,
        COALESCE(b.total_tractor, 0) AS monto_bruto,
        CASE
          WHEN coalesce(
                 c.cumple,
                 CASE
                   WHEN btrim(coalesce(b.maquina, '')) = '' THEN d.cumple
                 END
               ) = 'SI'
          THEN ROUND(COALESCE(b.total_tractor, 0)::numeric * 0.9)
          ELSE COALESCE(b.total_tractor, 0)
        END AS monto
      FROM base b
      LEFT JOIN catalogo c ON c.maquina = upper(btrim(b.maquina))
      LEFT JOIN dia d
        ON d.fecha = b.fecha::date
       AND d.trabajador IS NOT DISTINCT FROM b.trabajador
    )
    """


def _fetch_general_tractorista_tables(cur, where: str, params: list) -> tuple[list, list]:
    """Labor summary + person ranking. Amounts are net of the 10%."""
    source = _tractorista_neto_source(where)
    cur.execute(
        f"""
        SELECT
            labor,
            ROUND(AVG(monto)::numeric, 2) AS avg_rate,
            COALESCE(SUM(monto_bruto), 0) AS subtotal,
            COALESCE(SUM(monto), 0)       AS total,
            BOOL_OR(con_descuento)        AS con_descuento
        FROM {source} n
        GROUP BY labor
        ORDER BY total DESC
        """,
        params,
    )
    labor_summary = _rows_to_dicts(cur)
    cur.execute(
        f"""
        SELECT
            trabajador,
            contratista,
            ROUND(AVG(monto)::numeric, 2) AS avg_rate,
            COALESCE(SUM(monto_bruto), 0) AS subtotal,
            COALESCE(SUM(monto), 0)       AS total,
            BOOL_OR(con_descuento)        AS con_descuento
        FROM {source} n
        GROUP BY trabajador, contratista
        ORDER BY total DESC
        """,
        params,
    )
    return labor_summary, _rows_to_dicts(cur)


def _fetch_resumen_persona_tractorista_rows(cur, where: str, params: list) -> list[dict]:
    """Worker × contratista × máquina × horas × fecha cells. Shared by
    JSON, Excel and PDF (screen / standalone / bulk /reportes)."""
    source = _tractorista_neto_source(where)
    cur.execute(
        f"""
        SELECT trabajador, contratista, maquina,
               CASE
                   WHEN lower(trim(COALESCE(labor, ''))) LIKE '%%hora extra%%'
                   THEN horas_trabajadas
                   ELSE horas_extras
               END AS horas_extras,
               fecha::date::text AS fecha,
               COALESCE(SUM(monto), 0) AS total_tractor,
               COALESCE(SUM(monto_bruto), 0) AS subtotal,
               BOOL_OR(con_descuento) AS con_descuento
        FROM {source} n
        GROUP BY trabajador, contratista, maquina,
                 CASE
                     WHEN lower(trim(COALESCE(labor, ''))) LIKE '%%hora extra%%'
                     THEN horas_trabajadas
                     ELSE horas_extras
                 END,
                 fecha::date
        ORDER BY trabajador, contratista, maquina, fecha::date
        """,
        params,
    )
    return _rows_to_dicts(cur)


def _pivot_resumen_persona_tractorista(rows: list[dict]) -> tuple[list[str], list[dict]]:
    """Same grouping as the screen: trabajador+contratista, then máquina+horas."""
    dates = sorted({r["fecha"] for r in rows if r.get("fecha")})
    groups: dict[tuple, dict] = {}
    for r in rows:
        gkey = (r.get("trabajador") or "", r.get("contratista") or "")
        maq = r.get("maquina") if r.get("maquina") is not None else ""
        hextra = r.get("horas_extras") if r.get("horas_extras") is not None else ""
        rkey = (maq, hextra)
        if gkey not in groups:
            groups[gkey] = {
                "trabajador": gkey[0],
                "contratista": gkey[1],
                "rows": {},
                "grand": 0.0,
            }
        g = groups[gkey]
        if rkey not in g["rows"]:
            g["rows"][rkey] = {
                "maquina": maq,
                "horas_extras": hextra,
                "by_date": {},
                "descuento": {},
                "subtotal": 0.0,
                "total": 0.0,
            }
        amt = float(r.get("total_tractor") or 0)
        gross = r.get("subtotal")
        if gross is None:
            gross = amt
        entry = g["rows"][rkey]
        fecha = r["fecha"]
        entry["by_date"][fecha] = entry["by_date"].get(fecha, 0.0) + amt
        if r.get("con_descuento"):
            entry["descuento"][fecha] = True
        entry["subtotal"] += float(gross or 0)
        entry["total"] += amt
        g["grand"] += amt
    sorted_groups = sorted(groups.values(), key=lambda g: -g["grand"])
    for g in sorted_groups:
        g["row_list"] = list(g["rows"].values())
    return dates, sorted_groups


def _detalle_tract_col_key(trabajador: str, labor: str) -> str:
    return f"{trabajador}||{labor}"


def _tractor_patente(name: str) -> str:
    """Patente only. The brand after the dash is not shown."""
    text = (name or "").strip()
    plate, sep, _brand = text.partition("-")
    plate = plate.strip()
    if sep and re.fullmatch(r"[A-Za-z]{4}\d{2}", plate):
        return plate.upper()
    return text


def _tractores_texto(values) -> str:
    """Tractor patentes entered on the tarja, in a stable order."""
    if not values:
        return ""
    if isinstance(values, str):
        values = [values]
    seen = []
    for name in values:
        text = _tractor_patente(str(name or ""))
        if text and text not in seen:
            seen.append(text)
    return " · ".join(seen)


def _build_detalle_tractorista_pivots(rows: list[dict]) -> list[dict]:
    """One nested pivot block per contratista: fecha × (trabajador, labor).

    Only dates that appear in `rows` are included (no empty calendar days).
    Only labores that exist for that worker in the range become columns.
    Missing cells stay None so the UI/Excel/PDF can render them empty.
    """
    from collections import defaultdict

    by_contratista: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        name = r.get("contratista") or "(sin contratista)"
        by_contratista[name].append(r)

    pivots = []
    for contratista in sorted(by_contratista):
        crows = by_contratista[contratista]
        dates = sorted({r["fecha"] for r in crows if r.get("fecha")})
        worker_labores: dict[str, set[str]] = defaultdict(set)
        for r in crows:
            worker = r.get("trabajador") or "(sin nombre)"
            worker_labores[worker].add(r.get("labor") or "")

        carnet_flags: dict[str, set[bool]] = defaultdict(set)
        carnet_dia: dict[str, dict[str, str]] = defaultdict(dict)
        for r in crows:
            worker = r.get("trabajador") or "(sin nombre)"
            fecha = r.get("fecha")
            if not fecha:
                continue
            has = bool(r.get("carnet", True))
            carnet_flags[worker].add(has)
            carnet_dia[fecha][worker] = "Con carnet" if has else "Sin carnet"

        workers = []
        columns = []
        for worker in sorted(worker_labores):
            labores = sorted(worker_labores[worker])
            workers.append({
                "name": worker,
                "labores": labores,
                "carnet": _carnet_etiqueta(carnet_flags.get(worker, set())),
            })
            for labor in labores:
                columns.append(
                    {
                        "trabajador": worker,
                        "labor": labor,
                        "key": _detalle_tract_col_key(worker, labor),
                    }
                )

        keys = [c["key"] for c in columns]
        matrix = {d: {k: None for k in keys} for d in dates}
        bruto = {d: {} for d in dates}
        base = {d: {} for d in dates}
        horas = {d: {} for d in dates}
        descuento = {d: {} for d in dates}
        tractores = {d: {} for d in dates}
        for r in crows:
            fecha = r.get("fecha")
            if not fecha:
                continue
            worker = r.get("trabajador") or "(sin nombre)"
            labor = r.get("labor") or ""
            key = _detalle_tract_col_key(worker, labor)
            amount = float(r.get("monto") or 0)
            current = matrix[fecha].get(key)
            matrix[fecha][key] = amount if current is None else current + amount
            gross = r.get("monto_bruto")
            if gross is None:
                gross = amount
            bruto[fecha][key] = bruto[fecha].get(key, 0.0) + float(gross or 0)
            base[fecha][key] = base[fecha].get(key, 0.0) + float(r.get("monto_base") or 0)
            horas[fecha][key] = horas[fecha].get(key, 0.0) + float(r.get("horas") or 0)
            tractor = _tractores_texto(r.get("tractores"))
            if tractor:
                tractores[fecha][key] = tractor
            if r.get("con_descuento"):
                mark = "si" if r.get("descuento_total") else "parcial"
                previous = descuento[fecha].get(key)
                if previous and previous != mark:
                    mark = "parcial"
                descuento[fecha][key] = mark

        col_totals = {
            k: sum(matrix[d][k] or 0.0 for d in dates) for k in keys
        }
        date_totals = {
            d: sum(v or 0.0 for v in matrix[d].values()) for d in dates
        }
        date_subtotal = {
            d: sum(float(bruto[d].get(k) or 0) for k in keys) for d in dates
        }
        date_descuento = {}
        date_base = {}
        for d in dates:
            off = 0.0
            for k in keys:
                neto = matrix[d].get(k)
                if neto is None:
                    continue
                off += max(0.0, round(float(bruto[d].get(k) or 0) - neto))
            date_descuento[d] = off
            date_base[d] = sum(float(base[d].get(k) or 0) for k in keys)
        estados_by_date: dict[str, set[str]] = defaultdict(set)
        for r in crows:
            fecha = r.get("fecha")
            if not fecha:
                continue
            n_est = int(r.get("n_estados") or 1)
            est = (r.get("estado") or "").strip()
            if n_est > 1:
                estados_by_date[fecha].add("Mixto")
            elif est:
                estados_by_date[fecha].add(est)
        date_estados = {}
        for d in dates:
            found = estados_by_date.get(d) or set()
            if len(found) == 1:
                date_estados[d] = next(iter(found))
            elif len(found) > 1:
                date_estados[d] = "Mixto"
            else:
                date_estados[d] = "Pendiente"
        pivots.append(
            {
                "contratista": contratista,
                "dates": dates,
                "workers": workers,
                "columns": columns,
                "matrix": matrix,
                "bruto": bruto,
                "horas": horas,
                "descuento": descuento,
                "tractores": tractores,
                "carnet_dia": carnet_dia,
                "col_totals": col_totals,
                "date_totals": date_totals,
                "date_subtotal": date_subtotal,
                "subtotal_total": sum(date_subtotal.values()),
                "date_descuento": date_descuento,
                "date_base": date_base,
                "descuento_total": sum(date_descuento.values()),
                "base_total": sum(date_base.values()),
                "date_estados": date_estados,
                "grand_total": sum(col_totals.values()),
            }
        )
    return pivots


@router.get("/tarjas/detalle-tractorista", response_class=HTMLResponse)
async def tarjas_detalle_tractorista_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_detalle_tractorista.html")


@router.get("/tractoristas")
async def redirect_tractoristas_legacy():
    """Old menu URL → weekly tractorista detail."""
    return RedirectResponse(url="/tarjas/detalle-tractorista", status_code=302)


@router.get("/api/tarjas/detalle-tractorista/filters")
async def get_tarjas_detalle_tractorista_filters():
    """Filter options limited to Tractorista rows in tarjas_pagos."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            options = _fetch_detalle_tractorista_filter_options(
                cur, f"WHERE {_TRACTORISTA_PAGOS_SQL}", []
            )
    finally:
        conn.close()

    return options


@router.get("/api/tarjas/detalle-tractorista")
async def get_tarjas_detalle_tractorista(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    labor: str = Query(None),
    campo: str = Query(None),
):
    """Looker-style nested pivot: fecha × trabajador × labor, one block per
    contratista. Amounts are SUM(total_tractor), minus 10% where the tractor cumple."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _detalle_tractorista_where(
        fecha_inicio,
        fecha_termino,
        contratista=contratista,
        empresa=empresa,
        centro_costo=centro_costo,
        labor=labor,
        campo=campo,
    )

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*) AS jornadas
                FROM appsheet.tarjas_pagos
                {where}
                """,
                params,
            )
            jornadas = cur.fetchone()[0]
            rows = _fetch_detalle_tractorista_rows(cur, where, params)
            total = sum(float(r.get("monto") or 0) for r in rows)
            date_where, date_params = _detalle_tractorista_where(
                fecha_inicio, fecha_termino
            )
            filter_options = _fetch_detalle_tractorista_filter_options(
                cur, date_where, date_params
            )
    finally:
        conn.close()

    pivots = _build_detalle_tractorista_pivots(rows)
    return {
        "pivots": pivots,
        "total": float(total or 0),
        "jornadas": int(jornadas or 0),
        "count": len(rows),
        "filter_options": filter_options,
        "estados": list(_DETALLE_TRACT_ESTADOS),
    }


def _detalle_tract_name_clause(col: str, value: str | None, empty_label: str) -> tuple[str, list]:
    """Match a text column to the pivot's display name, including blanks."""
    label = (value or "").strip()
    if not label or label == empty_label:
        return f"({col} IS NULL OR TRIM({col}) = '')", []
    return f"{col} = %s", [label]


def _parse_clp_int(raw) -> int:
    """CLP integer: '$34.500', '34500' or 34500 → 34500."""
    if raw is None or str(raw).strip() == "":
        raise HTTPException(status_code=422, detail="Monto requerido")
    if isinstance(raw, bool):
        raise HTTPException(status_code=422, detail="Monto inválido")
    if isinstance(raw, (int, float, decimal.Decimal)):
        n = int(round(float(raw)))
        if n < 0:
            raise HTTPException(status_code=422, detail="El monto no puede ser negativo")
        return n
    digits = re.sub(r"[^\d]", "", str(raw))
    if not digits:
        raise HTTPException(status_code=422, detail="Monto inválido")
    return int(digits)


def _update_detalle_tractorista_estado(
    cur, contratista: str, fecha: str, estado: str
) -> int:
    """Set estado on every tractorista row for that contratista + date."""
    name_sql, name_params = _detalle_tract_name_clause(
        "contratista", contratista, "(sin contratista)"
    )
    cur.execute(
        f"""
        UPDATE appsheet.tarjas_pagos
        SET estado = %s
        WHERE {_TRACTORISTA_PAGOS_SQL}
          AND fecha::date = %s
          AND {name_sql}
        """,
        [estado, fecha, *name_params],
    )
    return cur.rowcount


def _update_detalle_tractorista_monto(
    cur,
    contratista: str,
    fecha: str,
    trabajador: str,
    labor: str,
    monto: int,
) -> int:
    """Set SUM(total_tractor) for one pivot cell. If several source rows
    exist, the amount goes on the first id_Resumen and the rest become 0."""
    cont_sql, cont_params = _detalle_tract_name_clause(
        "contratista", contratista, "(sin contratista)"
    )
    trab_sql, trab_params = _detalle_tract_name_clause(
        "trabajador", trabajador, "(sin nombre)"
    )
    labor_val = labor or ""
    cur.execute(
        f"""
        SELECT "id_Resumen"
        FROM appsheet.tarjas_pagos
        WHERE {_TRACTORISTA_PAGOS_SQL}
          AND fecha::date = %s
          AND {cont_sql}
          AND {trab_sql}
          AND COALESCE(labor, '') = %s
        ORDER BY "id_Resumen"
        """,
        [fecha, *cont_params, *trab_params, labor_val],
    )
    ids = [r[0] for r in cur.fetchall()]
    if not ids:
        raise HTTPException(status_code=404, detail="Celda sin registros")
    first, rest = ids[0], ids[1:]
    cur.execute(
        'UPDATE appsheet.tarjas_pagos SET total_tractor = %s WHERE "id_Resumen" = %s',
        [monto, first],
    )
    if rest:
        cur.execute(
            'UPDATE appsheet.tarjas_pagos SET total_tractor = 0 WHERE "id_Resumen" IN %s',
            [tuple(rest)],
        )
    return len(ids)


@router.patch("/api/tarjas/detalle-tractorista/fila")
async def patch_tarjas_detalle_tractorista_fila(payload: dict = Body(...)):
    """Update estado for every tractorista tarja on a contratista × fecha row."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="JSON requerido")
    fecha = payload.get("fecha") or ""
    if not _DATE_RE.match(str(fecha)):
        raise HTTPException(status_code=400, detail="fecha must be YYYY-MM-DD")
    estado = (payload.get("estado") or "").strip()
    if estado not in _DETALLE_TRACT_ESTADOS:
        raise HTTPException(
            status_code=422,
            detail=f"estado debe ser {' o '.join(_DETALLE_TRACT_ESTADOS)}",
        )
    contratista = payload.get("contratista")
    try:
        conn = get_connection()
    except Exception:
        logger.exception("detalle-tractorista fila: DB connect failed")
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn:
            with conn.cursor() as cur:
                n = _update_detalle_tractorista_estado(
                    cur, contratista, fecha, estado
                )
    finally:
        conn.close()
    if n == 0:
        raise HTTPException(status_code=404, detail="Fila sin registros")
    return {"ok": True, "updated": n, "estado": estado}


@router.patch("/api/tarjas/detalle-tractorista/celda")
async def patch_tarjas_detalle_tractorista_celda(payload: dict = Body(...)):
    """Update total_tractor for one trabajador × labor × fecha cell."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="JSON requerido")
    fecha = payload.get("fecha") or ""
    if not _DATE_RE.match(str(fecha)):
        raise HTTPException(status_code=400, detail="fecha must be YYYY-MM-DD")
    monto = _parse_clp_int(payload.get("total_tractor"))
    try:
        conn = get_connection()
    except Exception:
        logger.exception("detalle-tractorista celda: DB connect failed")
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn:
            with conn.cursor() as cur:
                n = _update_detalle_tractorista_monto(
                    cur,
                    payload.get("contratista"),
                    fecha,
                    payload.get("trabajador"),
                    payload.get("labor") or "",
                    monto,
                )
    finally:
        conn.close()
    return {"ok": True, "updated": n, "total_tractor": monto}


# ===========================================================================
# Detalle Contratista — Pivot by worker × date
# ===========================================================================


@router.get("/tarjas/contratista", response_class=HTMLResponse)
async def tarjas_contractor_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_contractor.html")


@router.get("/api/tarjas/contratista/filters")
async def get_tarjas_contractor_filters():
    """Distinct values for each filter dropdown (from tarjas_pagos directly)."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                f"WHERE contratista IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]

            centros_costo = _fetch_cc_filter_options(
                cur, extra_sql=not_tractorista_sql()
            )

            cur.execute(
                "SELECT DISTINCT labor FROM appsheet.tarjas_pagos "
                f"WHERE labor IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY labor"
            )
            labores = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT tipo_pago FROM appsheet.tarjas_pagos "
                f"WHERE tipo_pago IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY tipo_pago"
            )
            tipos_pago = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur, "appsheet.tarjas_pagos", extra_where=not_tractorista_sql()
            )
    finally:
        conn.close()

    return {
        "contratistas": contratistas,
        "empresas": empresas,
        "centros_costo": centros_costo,
        "labores": labores,
        "tipos_pago": tipos_pago,
    }


@router.get("/api/tarjas/contratista")
async def get_tarjas_contractor_data(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
):
    """Return raw tarjas_pagos rows for the pivot table."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]

    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if labor:
        filters.append("labor = %s")
        params.append(labor)

    where = "WHERE " + " AND ".join(filters)

    try:
        with conn.cursor() as cur:
            umbral = _umbral_diario(cur)
            cur.execute(
                f"SELECT *, fecha::date::text AS fecha "
                f"FROM appsheet.tarjas_pagos {where} "
                "ORDER BY contratista, labor, fecha::date",
                params,
            )
            cols = [d[0] for d in cur.description]
            rows = _rows_to_dicts(cur)
            cosecha = _cosecha_if_open(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                blocked=bool(centro_costo or labor or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)),
                tipo_pago=tipo_pago,
            )
    finally:
        conn.close()

    payload = {
        "columns": cols,
        "rows": rows,
        "count": len(rows),
        "umbral_diario": umbral,
    }
    if cosecha:
        payload["cosecha"] = cosecha
    return payload


# ===========================================================================
# Por persona Tractorista — Worker pivot (tractorista only, Looker)
# ===========================================================================


@router.get("/tarjas/contratista-tractorista", response_class=HTMLResponse)
async def tarjas_contractor_tractorista_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_contractor_tractorista.html")


@router.get("/api/tarjas/contratista-tractorista/filters")
async def get_tarjas_contractor_tractorista_filters():
    """Filter options from tarjas_pagos limited to Tractorista rows."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            maq_col = _resolve_maquina_column(cur)
            base_where = f" FROM appsheet.tarjas_pagos WHERE {_TRACTORISTA_PAGOS_SQL} "

            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista "
                + base_where
                + "AND contratista IS NOT NULL ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]

            centros_costo = _fetch_cc_filter_options(cur, extra_sql=_TRACTORISTA_PAGOS_SQL)

            cur.execute(
                "SELECT DISTINCT labor "
                + base_where
                + "AND labor IS NOT NULL ORDER BY labor"
            )
            labores = [r[0] for r in cur.fetchall()]

            maquinas = []
            if maq_col:
                cur.execute(
                    psql.SQL(
                        "SELECT DISTINCT {col} FROM appsheet.tarjas_pagos WHERE "
                        + _TRACTORISTA_PAGOS_SQL
                        + " AND {col} IS NOT NULL ORDER BY {col}"
                    ).format(col=psql.Identifier(maq_col))
                )
                maquinas = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur,
                "appsheet.tarjas_pagos",
                extra_where="LOWER(TRIM(tipo_pago)) = 'tractorista'",
            )
    finally:
        conn.close()

    return {
        "contratistas": contratistas,
        "empresas": empresas,
        "centros_costo": centros_costo,
        "labores": labores,
        "maquinas": maquinas,
        "maquina_column": maq_col,
    }


@router.get("/api/tarjas/contratista-tractorista")
async def get_tarjas_contractor_tractorista_data(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    labor: str = Query(None),
    maquina: str = Query(None),
):
    """Raw tarjas_pagos rows for the tractorista contractor pivot."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    filters = ["fecha::date BETWEEN %s AND %s", _TRACTORISTA_PAGOS_SQL]
    params: list = [fecha_inicio, fecha_termino]

    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if labor:
        filters.append("labor = %s")
        params.append(labor)

    try:
        with conn.cursor() as cur:
            maq_col = _resolve_maquina_column(cur)
            if maq_col and maquina is not None and maquina != "":
                frag = psql.SQL("{} = %s").format(psql.Identifier(maq_col))
                filters.append(frag.as_string(conn))
                params.append(maquina)

            where = "WHERE " + " AND ".join(filters)
            cur.execute(
                f"SELECT *, fecha::date::text AS fecha "
                f"FROM appsheet.tarjas_pagos {where} "
                "ORDER BY contratista, labor, fecha::date",
                params,
            )
            cols = [d[0] for d in cur.description]
            rows = _rows_to_dicts(cur)
    finally:
        conn.close()

    return {
        "columns": cols,
        "rows": rows,
        "count": len(rows),
    }


# ===========================================================================
# Resumen por persona operacional — Worker summary pivot (worker × date)
# ===========================================================================


@router.get("/tarjas/resumen-persona", response_class=HTMLResponse)
async def tarjas_resumen_persona_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_resumen_persona.html")


@router.get("/api/tarjas/resumen-persona/filters")
async def get_tarjas_resumen_persona_filters():
    """Distinct trabajador + tipo_pago + contratista for filter dropdowns."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT trabajador, COALESCE(SUM(total_trabajado), 0) AS total "
                "FROM appsheet.tarjas_pagos "
                f"WHERE trabajador IS NOT NULL AND {not_tractorista_sql()} "
                "GROUP BY trabajador ORDER BY total DESC"
            )
            trabajadores = _rows_to_dicts(cur)

            cur.execute(
                "SELECT DISTINCT tipo_pago FROM appsheet.tarjas_pagos "
                f"WHERE tipo_pago IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY tipo_pago"
            )
            tipos_pago = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                f"WHERE contratista IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur, "appsheet.tarjas_pagos", extra_where=not_tractorista_sql()
            )
    finally:
        conn.close()

    return {
        "trabajadores": trabajadores,
        "tipos_pago": tipos_pago,
        "contratistas": contratistas,
        "empresas": empresas,
    }


@router.get("/api/tarjas/resumen-persona")
async def get_tarjas_resumen_persona(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    """Return worker-level rows for the resumen pivot table."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]

    if trabajador:
        filters.append("trabajador = %s")
        params.append(trabajador)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))

    where = "WHERE " + " AND ".join(filters)

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT trabajador, {_RUT_SQL} AS rut_key, tipo_pago, fecha::date::text AS fecha, "
                f"COALESCE(SUM(total_trabajado), 0) AS total_trabajado "
                f"FROM appsheet.tarjas_pagos {where} "
                f"GROUP BY trabajador, {_RUT_SQL}, tipo_pago, fecha::date "
                "ORDER BY trabajador, tipo_pago, fecha::date",
                params,
            )
            rows = _rows_to_dicts(cur)
            cosecha = None
            if _cosecha_tipo_mode(tipo_pago) is not None:
                cosecha = _cosecha_if_open(
                    cur,
                    fecha_inicio,
                    fecha_termino,
                    contratista,
                    empresa,
                    blocked=False,
                    tipo_pago=tipo_pago,
                )
                if cosecha and trabajador:
                    wanted = trabajador.casefold()
                    cosecha["personas_dias"] = [
                        row
                        for row in cosecha["personas_dias"]
                        if (row["trabajador"] or "").casefold() == wanted
                    ]
                    cosecha["total"] = sum(row["a_pagar"] for row in cosecha["personas_dias"])
                    cosecha["jornadas"] = len(cosecha["personas_dias"])
                    if not cosecha["total"]:
                        cosecha = None
    finally:
        conn.close()

    payload = {
        "rows": rows,
        "count": len(rows),
    }
    if cosecha:
        payload["cosecha"] = cosecha
    return payload


@router.get("/api/tarjas/resumen-persona/download-excel")
async def download_tarjas_resumen_persona_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    """Descarga la tabla pivot resumen-persona como Excel."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if trabajador:
        filters.append("trabajador = %s")
        params.append(trabajador)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))

    where = "WHERE " + " AND ".join(filters)

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT trabajador, contratista, {_RUT_SQL} AS rut_key, tipo_pago, fecha::date::text AS fecha, "
                f"COALESCE(SUM(total_trabajado), 0) AS total_trabajado "
                f"FROM appsheet.tarjas_pagos {where} "
                f"GROUP BY trabajador, contratista, {_RUT_SQL}, tipo_pago, fecha::date "
                "ORDER BY trabajador, tipo_pago, fecha::date",
                params,
            )
            rows = _rows_to_dicts(cur)
            cosecha = None
            if _cosecha_tipo_mode(tipo_pago) is not None:
                cosecha = _cosecha_if_open(
                    cur,
                    fecha_inicio,
                    fecha_termino,
                    contratista,
                    empresa,
                    blocked=False,
                    tipo_pago=tipo_pago,
                )
    finally:
        conn.close()

    if cosecha:
        for person in cosecha["personas_dias"]:
            if trabajador and (person["trabajador"] or "").casefold() != trabajador.casefold():
                continue
            rows.append(
                {
                    "trabajador": person["trabajador"],
                    "rut_key": rut_key(person.get("rut")),
                    "contratista": person["contratista"],
                    # Keep harvest off the tarjas "trato" row. Same person and
                    # day can also have a labor payment.
                    "tipo_pago": COSECHA_TIPO,
                    "fecha": person["fecha"],
                    "total_trabajado": person["a_pagar"],
                }
            )

    # Build pivot: worker+tipo → date → total
    dates = sorted({r["fecha"] for r in rows})

    workers: dict = {}
    for r in rows:
        key = (r["trabajador"] or "", _row_rut_key(r), r["contratista"] or "", r["tipo_pago"] or "")
        if key not in workers:
            workers[key] = {"by_date": {}, "total": 0}
        workers[key]["by_date"][r["fecha"]] = workers[key]["by_date"].get(
            r["fecha"], 0
        ) + float(r["total_trabajado"] or 0)
        workers[key]["total"] += float(r["total_trabajado"] or 0)

    sorted_workers = sorted(workers.items(), key=lambda x: -x[1]["total"])

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Resumen por persona"

    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(bold=True, color="FFFFFF")
    total_fill = PatternFill("solid", fgColor="D6E4F0")
    money_fmt = "#,##0"

    # Header row
    headers = (
        ["Trabajador", "Contratista", "Tipo de pago"]
        + [datetime.date.fromisoformat(d).strftime("%d/%m/%Y") for d in dates]
        + ["Total"]
    )
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    # Data rows
    row_num = 2
    for (trab, rutk, cont, tipo), entry in sorted_workers:
        ws.cell(row=row_num, column=1, value=_excel_person(trab, rutk))
        ws.cell(row=row_num, column=2, value=cont)
        ws.cell(row=row_num, column=3, value=tipo)
        for col, d in enumerate(dates, 4):
            val = entry["by_date"].get(d, 0)
            c = ws.cell(row=row_num, column=col, value=val if val else None)
            c.number_format = money_fmt
        total_cell = ws.cell(row=row_num, column=4 + len(dates), value=entry["total"])
        total_cell.number_format = money_fmt
        total_cell.fill = total_fill
        total_cell.font = Font(bold=True)
        row_num += 1

    # Column widths
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 18
    for i in range(len(dates) + 1):
        col_letter = openpyxl.utils.get_column_letter(4 + i)
        ws.column_dimensions[col_letter].width = 14

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    filename = export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx")
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition(filename)},
    )


# ===========================================================================
# Resumen hora extra por persona — Worker hours pivot (worker × date)
# ===========================================================================


@router.get("/tarjas/resumen-horas", response_class=HTMLResponse)
async def tarjas_resumen_horas_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_resumen_horas.html")


@router.get("/api/tarjas/resumen-horas/filters")
async def get_tarjas_resumen_horas_filters():
    """Distinct trabajador + tipo_pago + contratista for the hours report."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT trabajador, COALESCE(SUM(horas_extras), 0)::numeric AS total "
                "FROM appsheet.tarjas_pagos "
                f"WHERE trabajador IS NOT NULL AND {not_tractorista_sql()} "
                "GROUP BY trabajador ORDER BY total DESC"
            )
            trabajadores = _rows_to_dicts(cur)

            cur.execute(
                "SELECT DISTINCT tipo_pago FROM appsheet.tarjas_pagos "
                f"WHERE tipo_pago IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY tipo_pago"
            )
            tipos_pago = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                f"WHERE contratista IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur, "appsheet.tarjas_pagos", extra_where=not_tractorista_sql()
            )
    finally:
        conn.close()

    return {
        "trabajadores": trabajadores,
        "tipos_pago": tipos_pago,
        "contratistas": contratistas,
        "empresas": empresas,
    }


@router.get("/api/tarjas/resumen-horas")
async def get_tarjas_resumen_horas(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    """Return worker hours grouped by date for the pivot table."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]

    if trabajador:
        filters.append("trabajador = %s")
        params.append(trabajador)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))

    where = "WHERE " + " AND ".join(filters)

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT trabajador, {_RUT_SQL} AS rut_key, tipo_pago, fecha::date::text AS fecha, "
                f"COALESCE(SUM(horas_extras), 0)::numeric AS horas_trabajadas, "
                f"COALESCE(SUM(total_hora_extra), 0)::numeric AS monto_hora_extra "
                f"FROM appsheet.tarjas_pagos {where} "
                f"GROUP BY trabajador, {_RUT_SQL}, tipo_pago, fecha::date "
                "ORDER BY trabajador, tipo_pago, fecha::date",
                params,
            )
            rows = _rows_to_dicts(cur)
    finally:
        conn.close()

    # Only show workers with a non-zero horas_extras total across the whole
    # period — a row-by-row filter would also drop the zero days of a
    # worker who did have overtime on other dates, which must stay visible.
    totals_by_worker: dict = {}
    for r in rows:
        totals_by_worker[r["trabajador"]] = totals_by_worker.get(
            r["trabajador"], 0
        ) + (r["horas_trabajadas"] or 0)
    rows = [r for r in rows if totals_by_worker.get(r["trabajador"], 0) > 0]

    return {
        "rows": rows,
        "count": len(rows),
        "resumen": {
            "total_horas": sum(float(r["horas_trabajadas"] or 0) for r in rows),
            "total_trabajadores": len({r["trabajador"] for r in rows}),
            "total_monto": sum(float(r["monto_hora_extra"] or 0) for r in rows),
        },
    }


# ===========================================================================
# Resumen por persona tractorista — Worker × date pivot (total_tractor)
# ===========================================================================


@router.get("/tarjas/resumen-persona-tractorista", response_class=HTMLResponse)
async def tarjas_resumen_persona_tractorista_page(request: Request):
    return _templates.TemplateResponse(
        request, "tarjas_resumen_persona_tractorista.html"
    )


@router.get("/api/tarjas/resumen-persona-tractorista/filters")
async def get_tarjas_resumen_persona_tractorista_filters():
    """Filter options for the tractorista worker pivot."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            maq_col = _resolve_maquina_column(cur)

            cur.execute(
                "SELECT trabajador, COALESCE(SUM(total_tractor), 0) AS total "
                "FROM appsheet.tarjas_pagos "
                f"WHERE {_TRACTORISTA_PAGOS_SQL} AND trabajador IS NOT NULL "
                "GROUP BY trabajador ORDER BY total DESC"
            )
            trabajadores = _rows_to_dicts(cur)

            cur.execute(
                "SELECT DISTINCT tipo_pago FROM appsheet.tarjas_pagos "
                f"WHERE {_TRACTORISTA_PAGOS_SQL} AND tipo_pago IS NOT NULL ORDER BY tipo_pago"
            )
            tipos_pago = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                f"WHERE {_TRACTORISTA_PAGOS_SQL} AND contratista IS NOT NULL ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]

            maquinas = []
            if maq_col:
                cur.execute(
                    psql.SQL(
                        "SELECT DISTINCT {col} FROM appsheet.tarjas_pagos WHERE "
                        + _TRACTORISTA_PAGOS_SQL
                        + " AND {col} IS NOT NULL ORDER BY {col}"
                    ).format(col=psql.Identifier(maq_col))
                )
                maquinas = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur,
                "appsheet.tarjas_pagos",
                extra_where="LOWER(TRIM(tipo_pago)) = 'tractorista'",
            )
    finally:
        conn.close()

    return {
        "trabajadores": trabajadores,
        "tipos_pago": tipos_pago,
        "contratistas": contratistas,
        "empresas": empresas,
        "maquinas": maquinas,
        "maquina_column": maq_col,
    }


@router.get("/api/tarjas/resumen-persona-tractorista")
async def get_tarjas_resumen_persona_tractorista(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    maquina: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    """Worker × date pivot rows using total_tractor (tractorista only)."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            where, params = _resumen_persona_tractorista_where(
                cur,
                fecha_inicio,
                fecha_termino,
                trabajador=trabajador,
                tipo_pago=tipo_pago,
                maquina=maquina,
                contratista=contratista,
                empresa=empresa,
            )
            rows = _fetch_resumen_persona_tractorista_rows(cur, where, params)
    finally:
        conn.close()

    return {
        "rows": rows,
        "count": len(rows),
    }


# ===========================================================================
# General Tractorista — Labor averages, person ranking, daily chart (tractorista only)
# ===========================================================================


@router.get("/tarjas/general-tractorista", response_class=HTMLResponse)
async def tarjas_general_tractorista_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_general_tractorista.html")


@router.get("/api/tarjas/general-tractorista/filters")
async def get_tarjas_general_tractorista_filters():
    """Distinct filter values for General Tractorista (tractorista rows only)."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            maq_col = _resolve_maquina_column(cur)
            base = f" FROM appsheet.tarjas_pagos WHERE {_TRACTORISTA_PAGOS_SQL} "

            centros_costo = _fetch_cc_filter_options(cur, extra_sql=_TRACTORISTA_PAGOS_SQL)

            cur.execute(
                "SELECT DISTINCT labor " + base + "AND labor IS NOT NULL ORDER BY labor"
            )
            labores = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista "
                + base
                + "AND contratista IS NOT NULL ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]

            maquinas = []
            if maq_col:
                cur.execute(
                    psql.SQL(
                        "SELECT DISTINCT {col} FROM appsheet.tarjas_pagos WHERE "
                        + _TRACTORISTA_PAGOS_SQL
                        + " AND {col} IS NOT NULL ORDER BY {col}"
                    ).format(col=psql.Identifier(maq_col))
                )
                maquinas = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur,
                "appsheet.tarjas_pagos",
                extra_where="LOWER(TRIM(tipo_pago)) = 'tractorista'",
            )
    finally:
        conn.close()

    return {
        "centros_costo": centros_costo,
        "labores": labores,
        "contratistas": contratistas,
        "empresas": empresas,
        "maquinas": maquinas,
        "maquina_column": maq_col,
    }


@router.get("/api/tarjas/general-tractorista")
async def get_tarjas_general_tractorista(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    centro_costo: str = Query(None),
    labor: str = Query(None),
    maquina: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            where, params = _general_tractorista_where(
                cur,
                fecha_inicio,
                fecha_termino,
                centro_costo=centro_costo,
                labor=labor,
                maquina=maquina,
                contratista=contratista,
                empresa=empresa,
            )
            labor_summary, person_ranking = _fetch_general_tractorista_tables(
                cur, where, params
            )

            source = _tractorista_neto_source(where)
            cur.execute(
                f"""
                WITH neto AS {source},
                top_workers AS (
                    SELECT trabajador
                    FROM neto
                    GROUP BY trabajador
                    ORDER BY SUM(monto) DESC
                    LIMIT 6
                )
                SELECT
                    n.labor,
                    n.trabajador,
                    ROUND(AVG(n.monto)::numeric, 2) AS avg_daily
                FROM neto n
                JOIN top_workers tw ON tw.trabajador = n.trabajador
                GROUP BY n.labor, n.trabajador
                ORDER BY n.labor, avg_daily DESC
            """,
                params,
            )
            chart_data = _rows_to_dicts(cur)
    finally:
        conn.close()

    return {
        "labor_summary": labor_summary,
        "person_ranking": person_ranking,
        "chart_data": chart_data,
    }


# ===========================================================================
# Excel download helpers
# ===========================================================================


def _excel_response(wb: "openpyxl.Workbook", filename: str) -> StreamingResponse:
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition(filename)},
    )


def _excel_header_style():
    from openpyxl.styles import Font, PatternFill, Alignment

    fill = PatternFill("solid", fgColor="1F4E79")
    font = Font(bold=True, color="FFFFFF")
    align = Alignment(horizontal="center")
    return fill, font, align


def _apply_header(ws, headers):
    fill, font, align = _excel_header_style()
    for col, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=col, value=h)
        c.fill = fill
        c.font = font
        c.alignment = align


@router.get("/api/tarjas/general/download-excel")
async def download_tarjas_general_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    where, params = _build_pagos_where(
        fecha_inicio,
        fecha_termino,
        centro_costo,
        tipo_pago,
        labor,
        contratista=contratista,
        nombre_campo=_empresa_to_campo(empresa),
    )
    try:
        _horas_expr = "NULLIF(SUM(horas_trabajadas), 0)"
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT trabajador, {_RUT_SQL} AS rut_key, contratista, labor, tipo_pago,
                       ROUND(AVG(total_trabajado)::numeric, 0)                  AS promedio_diario,
                       ROUND(SUM(total_trabajado)::numeric / {_horas_expr}, 0)  AS ganancia_hora,
                       ROUND(SUM(total_pagar)::numeric    / {_horas_expr}, 0)   AS costo_hora,
                       COALESCE(SUM(total_trabajado),0) AS total
                FROM appsheet.tarjas_pagos {where}
                GROUP BY trabajador, {_RUT_SQL}, contratista, labor, tipo_pago
                ORDER BY total DESC
            """,
                params,
            )
            rows = _rows_to_dicts(cur)
            cosecha = _cosecha_if_open(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                blocked=bool(
                    centro_costo
                    or labor
                    or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)
                ),
                tipo_pago=tipo_pago,
            )
    finally:
        conn.close()
    if cosecha:
        buckets: dict = {}
        for person in cosecha["personas_dias"]:
            labor_name = person.get("labor") or "Cosecha"
            key = (
                person["trabajador"],
                rut_key(person.get("rut")),
                person["contratista"],
                labor_name,
                person.get("tipo_pago") or "",
            )
            bucket = buckets.setdefault(key, {"total": 0.0, "days": 0})
            bucket["total"] += float(person["a_pagar"] or 0)
            bucket["days"] += 1
        for (trab, rutk, cont, labor_name, tipo), bucket in buckets.items():
            rows.append(
                {
                    "trabajador": trab,
                    "rut_key": rutk,
                    "contratista": cont,
                    "labor": labor_name,
                    "tipo_pago": tipo,
                    "promedio_diario": round(bucket["total"] / bucket["days"])
                    if bucket["days"]
                    else None,
                    "ganancia_hora": None,
                    "costo_hora": None,
                    "total": bucket["total"],
                }
            )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "General"
    _apply_header(
        ws,
        [
            "Trabajador",
            "Contratista",
            "Labor",
            "Tipo de pago",
            "Promedio diario",
            "Ganancia por hora",
            "Costo por hora",
            "Total",
        ],
    )
    money = "#,##0"
    for i, r in enumerate(rows, 2):
        ws.cell(i, 1, _excel_person(r["trabajador"], r.get("rut_key")))
        ws.cell(i, 2, r["contratista"])
        ws.cell(i, 3, r["labor"])
        ws.cell(i, 4, r["tipo_pago"])
        c5 = ws.cell(i, 5, float(r["promedio_diario"] or 0))
        c5.number_format = money
        c6 = ws.cell(
            i,
            6,
            float(r["ganancia_hora"] or 0) if r["ganancia_hora"] is not None else None,
        )
        c6.number_format = money
        c7 = ws.cell(
            i, 7, float(r["costo_hora"] or 0) if r["costo_hora"] is not None else None
        )
        c7.number_format = money
        c8 = ws.cell(i, 8, float(r["total"] or 0))
        c8.number_format = money
    for col, w in zip("ABCDEFGH", [28, 24, 28, 16, 14, 14, 14, 14]):
        ws.column_dimensions[col].width = w
    return _excel_response(wb, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx"))


@router.get("/api/tarjas/detalle/download-excel")
async def download_tarjas_detalle_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
    campo: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    where, params = _build_detalle_filters(
        fecha_inicio,
        fecha_termino,
        contratista,
        empresa,
        centro_costo,
        tipo_pago,
        labor,
        campo,
    )
    try:
        with conn.cursor() as cur:
            resumen = annotate_detalle_resumen(
                _query_detalle_resumen(cur, where, params)
            )
            rows = _query_detalle_rows(cur, where, params)
            cosecha = _cosecha_if_open(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                blocked=bool(
                    centro_costo
                    or labor
                    or campo
                    or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)
                ),
                tipo_pago=tipo_pago,
            )
            if cosecha:
                _append_cosecha_detalle(resumen, rows, cosecha)
    finally:
        conn.close()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Detalle"
    _apply_header(
        ws,
        [
            "Tipo de pago",
            "Labor",
            "CC",
            "Nombre CC",
            "Costo por hora",
            "Jornadas",
            "Total unitario",
            "Total trabajadores",
            "Costo Empresa",
            "% Tipo pago",
            "Campo",
        ],
    )
    money = "#,##0"
    for i, r in enumerate(rows, 2):
        ws.cell(i, 1, r["tipo_pago"])
        ws.cell(i, 2, r["labor"])
        ws.cell(i, 3, r["centro_costo"])
        ws.cell(i, 4, r["centro_costo_nombre"] or "—")
        c5 = ws.cell(
            i, 5, float(r["costo_hora"]) if r["costo_hora"] is not None else None
        )
        c5.number_format = money
        ws.cell(i, 6, r["jornadas"])
        c7 = ws.cell(i, 7, float(r["total_unitario"] or 0))
        c7.number_format = money
        c8 = ws.cell(i, 8, float(r["total_trabajado"] or 0))
        c8.number_format = money
        c9 = ws.cell(i, 9, float(r["total_empresa"] or 0))
        c9.number_format = money
        ws.cell(i, 10, float(r["pct_pago"] or 0))
        ws.cell(i, 11, r["nombre_campo"])
    last = len(rows) + 2
    ws.cell(last, 1, "Total")
    ws.cell(last, 6, sum(float(r["jornadas"] or 0) for r in rows))
    c8t = ws.cell(last, 8, sum(float(r.get("total_trabajado") or 0) for r in rows))
    c8t.number_format = money
    c9t = ws.cell(last, 9, sum(float(r["total_empresa"] or 0) for r in rows))
    c9t.number_format = money
    ws.cell(last, 10, 100 if any(float(r["costo_total"] or 0) for r in rows) else None)
    for col in range(1, 12):
        ws.cell(last, col).font = Font(bold=True)
    for col, w in zip("ABCDEFGHIJK", [14, 28, 10, 28, 14, 10, 14, 14, 16, 12, 20]):
        ws.column_dimensions[col].width = w
    return _excel_response(wb, export_filename(empresa or campo, contratista, fecha_inicio, fecha_termino, "xlsx"))


@router.get("/api/tarjas/contratista/download-excel")
async def download_tarjas_contratista_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if labor:
        filters.append("labor = %s")
        params.append(labor)
    where = "WHERE " + " AND ".join(filters)
    _horas_sum = "COALESCE(SUM(horas_trabajadas), 0)"
    try:
        with conn.cursor() as cur:
            umbral = _umbral_diario(cur)
            cur.execute(
                f"""
                SELECT trabajador, {_RUT_SQL} AS rut_key, contratista, labor, tipo_pago,
                       fecha::date::text AS fecha,
                       COALESCE(SUM(total_trabajado), 0) AS total,
                       {_horas_sum} AS horas
                FROM appsheet.tarjas_pagos {where}
                GROUP BY trabajador, {_RUT_SQL}, contratista, labor, tipo_pago, fecha::date
                ORDER BY contratista, trabajador, labor, fecha::date
                """,
                params,
            )
            rows = _rows_to_dicts(cur)
            cosecha = _cosecha_if_open(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                blocked=bool(
                    centro_costo
                    or labor
                    or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)
                ),
                tipo_pago=tipo_pago,
            )
    finally:
        conn.close()

    if cosecha:
        for person in cosecha["personas_dias"]:
            rows.append(
                {
                    "trabajador": person["trabajador"],
                    "rut_key": rut_key(person.get("rut")),
                    "contratista": person["contratista"],
                    "labor": person.get("labor") or "COSECHA",
                    "tipo_pago": person.get("tipo_pago") or "",
                    "fecha": person["fecha"],
                    "total": person["a_pagar"],
                    "horas": 0,
                }
            )

    # Build pivot in Python
    from collections import OrderedDict
    dates = sorted({r["fecha"] for r in rows})
    groups: dict = OrderedDict()
    for r in rows:
        key = (r["trabajador"], _row_rut_key(r), r["contratista"], r["labor"], r["tipo_pago"])
        if key not in groups:
            groups[key] = {"total_ganado": 0.0, "total_horas": 0.0, "by_date": {}}
        g = groups[key]
        g["total_ganado"] += float(r["total"] or 0)
        g["total_horas"] += float(r["horas"] or 0)
        g["by_date"][r["fecha"]] = float(r["total"] or 0)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Por contratista"
    fixed_headers = ["Trabajador", "Contratista", "Labor", "Tipo de pago", "Costo/hr"]
    date_headers = [d[5:] for d in dates]  # MM-DD
    _apply_header(ws, fixed_headers + date_headers + ["Total"])

    fill_hdr, font_hdr, align_hdr = _excel_header_style()
    total_col_idx = len(fixed_headers) + len(dates) + 1

    # Style total column header
    ws.cell(1, total_col_idx).fill = fill_hdr
    ws.cell(1, total_col_idx).font = font_hdr
    ws.cell(1, total_col_idx).alignment = align_hdr

    money = "#,##0"
    highlight_fill = PatternFill("solid", fgColor="FFEDD5")
    highlight_font = Font(bold=True, color="C2410C")
    for i, ((trabajador, rutk, cont, lab, tipo), g) in enumerate(groups.items(), 2):
        costo_hora = round(g["total_ganado"] / g["total_horas"]) if g["total_horas"] > 0 else None
        ws.cell(i, 1, _excel_person(trabajador, rutk))
        ws.cell(i, 2, cont)
        ws.cell(i, 3, lab)
        ws.cell(i, 4, tipo)
        c = ws.cell(i, 5, costo_hora)
        if costo_hora is not None:
            c.number_format = money
        for j, d in enumerate(dates, 6):
            val = g["by_date"].get(d)
            if val:
                dc = ws.cell(i, j, val)
                dc.number_format = money
                if _exceeds_umbral_diario(val, umbral):
                    dc.fill = highlight_fill
                    dc.font = highlight_font
        tc = ws.cell(i, total_col_idx, g["total_ganado"])
        tc.number_format = money
        if _exceeds_umbral_diario(g["total_ganado"], umbral):
            tc.fill = highlight_fill
            tc.font = highlight_font
        else:
            tc.font = Font(bold=True)

    fixed_widths = [28, 22, 28, 14, 12]
    date_widths = [10] * len(dates)
    for col_letter, w in zip(
        [chr(65 + i) for i in range(len(fixed_widths) + len(date_widths) + 1)],
        fixed_widths + date_widths + [12],
    ):
        ws.column_dimensions[col_letter].width = w

    return _excel_response(
        wb, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx")
    )


@router.get("/api/tarjas/detalle-tractorista/download-excel")
async def download_tarjas_detalle_tractorista_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    labor: str = Query(None),
    campo: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    where, params = _detalle_tractorista_where(
        fecha_inicio,
        fecha_termino,
        contratista=contratista,
        empresa=empresa,
        centro_costo=centro_costo,
        labor=labor,
        campo=campo,
    )
    try:
        with conn.cursor() as cur:
            rows = _fetch_detalle_tractorista_rows(cur, where, params)
    finally:
        conn.close()
    pivots = _build_detalle_tractorista_pivots(rows)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Detalle tractorista"
    row = 1
    for pivot in pivots:
        row = _write_detalle_tractorista_excel_pivot(ws, pivot, row)
    if not pivots:
        ws.cell(1, 1, "Sin resultados")
    return _excel_response(
        wb, export_filename(empresa or campo, contratista, fecha_inicio, fecha_termino, "xlsx")
    )


def _write_detalle_tractorista_excel_pivot(ws, pivot: dict, start_row: int) -> int:
    """Write one Looker nested pivot block. Returns the next free row."""
    from openpyxl.utils import get_column_letter

    fill, font, _align = _excel_header_style()
    wrap = Alignment(horizontal="center", vertical="center", wrap_text=True)
    n = len(pivot["columns"])
    if n == 0:
        return start_row
    sub_col = 2 + n
    total_col = 3 + n
    money = "$#,##0"

    def _paint(cell, value=None):
        if value is not None:
            cell.value = value
        cell.fill = fill
        cell.font = font
        cell.alignment = wrap

    _paint(ws.cell(start_row, 1), "Fecha")
    ws.merge_cells(
        start_row=start_row, start_column=2, end_row=start_row, end_column=1 + n
    )
    _paint(ws.cell(start_row, 2), pivot["contratista"])
    for col in range(3, 2 + n):
        _paint(ws.cell(start_row, col))
    _paint(ws.cell(start_row, sub_col), "Subtotal")
    _paint(ws.cell(start_row, total_col), _excel_total_header())

    ws.merge_cells(
        start_row=start_row, start_column=1, end_row=start_row + 2, end_column=1
    )
    ws.merge_cells(
        start_row=start_row,
        start_column=sub_col,
        end_row=start_row + 2,
        end_column=sub_col,
    )
    ws.merge_cells(
        start_row=start_row,
        start_column=total_col,
        end_row=start_row + 2,
        end_column=total_col,
    )

    col = 2
    for wk in pivot["workers"]:
        span = len(wk["labores"])
        end_col = col + span - 1
        if span > 1:
            ws.merge_cells(
                start_row=start_row + 1,
                start_column=col,
                end_row=start_row + 1,
                end_column=end_col,
            )
        titulo = wk["name"]
        if wk.get("carnet") == "Con carnet":
            titulo = f'{wk["name"]}\nCon carnet'
        _paint(ws.cell(start_row + 1, col), titulo)
        for i in range(span):
            _paint(ws.cell(start_row + 1, col + i))
        col += span

    for i, c in enumerate(pivot["columns"]):
        _paint(ws.cell(start_row + 2, 2 + i), c["labor"])

    for r in range(start_row, start_row + 3):
        _paint(ws.cell(r, 1))
        _paint(ws.cell(r, sub_col))
        _paint(ws.cell(r, total_col))

    right = Alignment(horizontal="right")
    bold = Font(bold=True)
    total_fill = PatternFill("solid", fgColor="E8EEF4")
    row = start_row + 3
    for fecha in pivot["dates"]:
        ws.cell(row, 1, _fmt_date_slash(fecha))
        for i, c in enumerate(pivot["columns"]):
            val = pivot["matrix"][fecha].get(c["key"])
            if val is not None:
                cell = ws.cell(row, 2 + i, int(round(val)))
                cell.number_format = money
                cell.alignment = right
        sub = (pivot.get("date_subtotal") or {}).get(fecha) or 0
        sub_cell = ws.cell(row, sub_col, int(round(sub)))
        sub_cell.number_format = money
        sub_cell.alignment = right
        tot = ws.cell(row, total_col, int(round(pivot["date_totals"][fecha])))
        tot.number_format = money
        tot.font = bold
        tot.alignment = right
        row += 1

    suma = ws.cell(row, 1, _excel_suma_label())
    suma.font = bold
    suma.alignment = Alignment(vertical="center", wrap_text=True)
    suma.fill = total_fill
    for i, c in enumerate(pivot["columns"]):
        cell = ws.cell(row, 2 + i, int(round(pivot["col_totals"][c["key"]])))
        cell.number_format = money
        cell.font = bold
        cell.fill = total_fill
        cell.alignment = right
    sub_foot = ws.cell(row, sub_col, int(round(pivot.get("subtotal_total") or 0)))
    sub_foot.number_format = money
    sub_foot.font = bold
    sub_foot.fill = total_fill
    sub_foot.alignment = right
    grand = ws.cell(row, total_col, int(round(pivot["grand_total"])))
    grand.number_format = money
    grand.font = bold
    grand.fill = total_fill
    grand.alignment = right

    ws.column_dimensions["A"].width = 14
    for i in range(n):
        ws.column_dimensions[get_column_letter(2 + i)].width = 16
    ws.column_dimensions[get_column_letter(sub_col)].width = 16
    ws.column_dimensions[get_column_letter(total_col)].width = 28
    return row + 2


def _detalle_tractorista_pivot_table_html(pivot: dict) -> str:
    """One nested pivot HTML table for the PDF (no rowspan — xhtml2pdf)."""
    n = len(pivot["columns"])
    if n == 0:
        return ""
    _check_pivot_date_range(pivot["columns"], "Detalle tractorista")
    w = _pivot_col_widths(
        {"fecha": 10, "subtotal": 12, "total": 12}, n, date_pct=6.0
    )
    contratista = _escape_html(pivot["contratista"])
    group = 'class="th-group" style="text-align:center;background:#1F4E79;color:#ffffff"'
    worker_ths = "".join(
        f'<th {group} colspan="{len(wk["labores"])}">{_escape_html(wk["name"])}'
        + ('<br><span style="font-size:6.5pt;font-weight:normal">Con carnet</span>' if wk.get("carnet") == "Con carnet" else "")
        + "</th>"
        for wk in pivot["workers"]
    )
    labor_ths = "".join(
        f'<th class="num" style="{w["date"]};background:#1F4E79;color:#ffffff">'
        f'{_escape_html(c["labor"])}</th>'
        for c in pivot["columns"]
    )

    def money(fecha: str, col: dict) -> str:
        v = pivot["matrix"][fecha].get(col["key"])
        if v is None:
            return ""
        return _fmt_clp(v)

    body = ""
    for d in pivot["dates"]:
        cells = "".join(
            f'<td class="num" style="{w["date"]}">{money(d, c)}</td>'
            for c in pivot["columns"]
        )
        body += (
            f'<tr><td style="{w["fecha"]}">{_fmt_date_slash(d)}</td>{cells}'
            f'<td class="num" style="{w["subtotal"]}">{_fmt_clp((pivot.get("date_subtotal") or {}).get(d) or 0)}</td>'
            f'<td class="num" style="{w["total"]}">{_fmt_clp(pivot["date_totals"][d])}</td></tr>'
        )
    foot = "".join(
        f'<td class="num" style="{w["date"]}">{_fmt_clp(pivot["col_totals"][c["key"]])}</td>'
        for c in pivot["columns"]
    )
    return f"""
    <table class="detalle-tract-pivot pivot-wide" style="{w['table']}">
      <thead>
        <tr>
          <th style="{w["fecha"]}"></th>
          <th {group} colspan="{n}">{contratista}</th>
          <th style="{w["subtotal"]}"></th>
          <th style="{w["total"]}"></th>
        </tr>
        <tr>
          <th style="{w["fecha"]}"></th>
          {worker_ths}
          <th style="{w["subtotal"]}"></th>
          <th style="{w["total"]}"></th>
        </tr>
        <tr>
          <th style="{w["fecha"]};background:#1F4E79;color:#ffffff">Fecha</th>
          {labor_ths}
          <th class="num" style="{w["subtotal"]};background:#1F4E79;color:#ffffff">Subtotal</th>
          <th class="num" style="{w["total"]};background:#1F4E79;color:#ffffff">Total{_total_antiguedad_html()}</th>
        </tr>
      </thead>
      <tbody>{body}</tbody>
      <tfoot>
        <tr>
          <td style="{w["fecha"]}">Suma total{_total_antiguedad_html()}</td>
          {foot}
          <td class="num" style="{w["subtotal"]}">{_fmt_clp(pivot.get("subtotal_total") or 0)}</td>
          <td class="num" style="{w["total"]}">{_fmt_clp(pivot["grand_total"])}</td>
        </tr>
      </tfoot>
    </table>
    """


def _build_detalle_tractorista_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    contratista: str | None = None,
    empresa: str | None = None,
    centro_costo: str | None = None,
    labor: str | None = None,
    campo: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical."""
    where, params = _detalle_tractorista_where(
        fecha_inicio,
        fecha_termino,
        contratista=contratista,
        empresa=empresa,
        centro_costo=centro_costo,
        labor=labor,
        campo=campo,
    )
    rows = _fetch_detalle_tractorista_rows(cur, where, params)
    pivots = _build_detalle_tractorista_pivots(rows)
    tables = (
        "".join(_detalle_tractorista_pivot_table_html(p) for p in pivots)
        or "<p>Sin resultados</p>"
    )
    header = _pdf_header(
        _pdf_title("Detalle Tractoristas", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "CC": centro_costo,
            "Labor": labor,
        },
    )
    return f"""
    {header}
    {_cumple_pdf_note()}
    {tables}
    """


@router.get("/api/tarjas/detalle-tractorista/download-pdf")
async def download_tarjas_detalle_tractorista_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    labor: str = Query(None),
    campo: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            body = _build_detalle_tractorista_html(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                centro_costo,
                labor,
                campo,
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(
        html, export_filename(empresa or campo, contratista, fecha_inicio, fecha_termino, "pdf")
    )


@router.get("/api/tarjas/general-tractorista/download-excel")
async def download_tarjas_general_tractorista_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    centro_costo: str = Query(None),
    labor: str = Query(None),
    maquina: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            where, params = _general_tractorista_where(
                cur,
                fecha_inicio,
                fecha_termino,
                centro_costo=centro_costo,
                labor=labor,
                maquina=maquina,
                contratista=contratista,
                empresa=empresa,
            )
            labor_summary, person_ranking = _fetch_general_tractorista_tables(
                cur, where, params
            )
    finally:
        conn.close()
    wb = openpyxl.Workbook()
    money = "#,##0"
    money2 = "#,##0.00"
    ws = wb.active
    ws.title = "Por labor"
    _apply_header(ws, ["Labor", "Promedio", "Subtotal", "Total"])
    _stamp_excel_total(ws, 4)
    for i, r in enumerate(labor_summary, 2):
        ws.cell(i, 1, r["labor"])
        c2 = ws.cell(i, 2, float(r["avg_rate"] or 0))
        c2.number_format = money2
        c3 = ws.cell(i, 3, float(r.get("subtotal") or 0))
        c3.number_format = money
        c4 = ws.cell(i, 4, float(r["total"] or 0))
        c4.number_format = money
    foot = 2 + len(labor_summary)
    ws.cell(foot, 1, _excel_suma_label()).alignment = Alignment(
        vertical="center", wrap_text=True
    )
    sub = ws.cell(foot, 3, sum(float(r.get("subtotal") or 0) for r in labor_summary))
    sub.number_format = money
    sub.font = Font(bold=True)
    tot = ws.cell(foot, 4, sum(float(r["total"] or 0) for r in labor_summary))
    tot.number_format = money
    tot.font = Font(bold=True)
    for col, w in zip("ABCD", [32, 14, 14, 28]):
        ws.column_dimensions[col].width = w

    ws2 = wb.create_sheet("Ranking")
    _apply_header(
        ws2, ["Trabajador", "Contratista", "Promedio", "Subtotal", "Total"]
    )
    _stamp_excel_total(ws2, 5)
    for i, r in enumerate(person_ranking, 2):
        ws2.cell(i, 1, r["trabajador"])
        ws2.cell(i, 2, r["contratista"])
        c3 = ws2.cell(i, 3, float(r["avg_rate"] or 0))
        c3.number_format = money2
        c4 = ws2.cell(i, 4, float(r.get("subtotal") or 0))
        c4.number_format = money
        c5 = ws2.cell(i, 5, float(r["total"] or 0))
        c5.number_format = money
    foot = 2 + len(person_ranking)
    ws2.cell(foot, 1, _excel_suma_label()).alignment = Alignment(
        vertical="center", wrap_text=True
    )
    sub = ws2.cell(foot, 4, sum(float(r.get("subtotal") or 0) for r in person_ranking))
    sub.number_format = money
    sub.font = Font(bold=True)
    tot = ws2.cell(foot, 5, sum(float(r["total"] or 0) for r in person_ranking))
    tot.number_format = money
    tot.font = Font(bold=True)
    for col, w in zip("ABCDE", [28, 28, 14, 14, 28]):
        ws2.column_dimensions[col].width = w
    return _excel_response(
        wb, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx")
    )


def _build_general_tractorista_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    centro_costo: str | None = None,
    labor: str | None = None,
    contratista: str | None = None,
    empresa: str | None = None,
    maquina: str | None = None,
) -> str:
    """Same two tables as the screen (labor + ranking). Shared by standalone
    PDF and bulk /reportes (issue #116)."""
    where, params = _general_tractorista_where(
        cur,
        fecha_inicio,
        fecha_termino,
        centro_costo=centro_costo,
        labor=labor,
        maquina=maquina,
        contratista=contratista,
        empresa=empresa,
    )
    labor_summary, person_ranking = _fetch_general_tractorista_tables(
        cur, where, params
    )

    def money(v, decimals=False):
        if v is None:
            return "—"
        if decimals:
            n = f"{float(v):,.2f}"
            return "$" + n.replace(",", "X").replace(".", ",").replace("X", ".")
        return _fmt_clp(v)

    labor_rows = "".join(
        f'<tr><td>{_escape_html(r["labor"] or "")}</td>'
        f'<td class="num">{money(r["avg_rate"], True)}</td>'
        f'<td class="num">{money(r.get("subtotal"))}</td>'
        f'<td class="total">{money(r["total"])}</td></tr>'
        for r in labor_summary
    )
    labor_sub = sum(float(r.get("subtotal") or 0) for r in labor_summary)
    labor_sum = sum(float(r["total"] or 0) for r in labor_summary)
    rank_rows = "".join(
        f'<tr><td>{_escape_html(r["trabajador"] or "")}</td>'
        f'<td>{_escape_html(r["contratista"] or "")}</td>'
        f'<td class="num">{money(r["avg_rate"], True)}</td>'
        f'<td class="num">{money(r.get("subtotal"))}</td>'
        f'<td class="total">{money(r["total"])}</td></tr>'
        for r in person_ranking
    )
    rank_sub = sum(float(r.get("subtotal") or 0) for r in person_ranking)
    rank_sum = sum(float(r["total"] or 0) for r in person_ranking)
    header = _pdf_header(
        _pdf_title("General Tractoristas", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "CC": centro_costo,
            "Labor": labor,
            "Máquina": maquina,
        },
    )
    return f"""
    {header}
    {_cumple_pdf_note()}
    <h2 style="font-size:12pt;margin:10px 0 6px">Ganancia promedio por labor</h2>
    <table style="width:85%;table-layout:fixed"><thead>
      <tr><th style="width:40%">Labor</th>
          <th class="num" style="width:20%">Promedio</th>
          <th class="num" style="width:20%">Subtotal</th>
          <th class="num" style="width:20%">Total{_total_antiguedad_html()}</th></tr>
    </thead><tbody>{labor_rows}</tbody>
    <tfoot><tr><td>Suma total{_total_antiguedad_html()}</td><td></td>
      <td class="num">{money(labor_sub)}</td>
      <td class="total">{money(labor_sum)}</td></tr></tfoot></table>
    <h2 style="font-size:12pt;margin:16px 0 6px">Ranking por persona</h2>
    <table style="width:100%;table-layout:fixed"><thead>
      <tr><th style="width:28%">Trabajador</th><th style="width:28%">Contratista</th>
          <th class="num" style="width:14%">Promedio</th>
          <th class="num" style="width:15%">Subtotal</th>
          <th class="num" style="width:15%">Total{_total_antiguedad_html()}</th></tr>
    </thead><tbody>{rank_rows}</tbody>
    <tfoot><tr><td colspan="3">Suma total{_total_antiguedad_html()}</td>
      <td class="num">{money(rank_sub)}</td>
      <td class="total">{money(rank_sum)}</td></tr></tfoot></table>
    """


@router.get("/api/tarjas/general-tractorista/download-pdf")
async def download_tarjas_general_tractorista_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    centro_costo: str = Query(None),
    labor: str = Query(None),
    maquina: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            body = _build_general_tractorista_html(
                cur,
                fecha_inicio,
                fecha_termino,
                centro_costo,
                labor,
                contratista,
                empresa,
                maquina,
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(
        html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf")
    )


@router.get("/api/tarjas/resumen-horas/download-excel")
async def download_tarjas_resumen_horas_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if trabajador:
        filters.append("trabajador = %s")
        params.append(trabajador)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    where = "WHERE " + " AND ".join(filters)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT trabajador, {_RUT_SQL} AS rut_key, contratista, tipo_pago, fecha::date::text AS fecha, "
                f"COALESCE(SUM(horas_extras), 0)::numeric AS horas "
                f"FROM appsheet.tarjas_pagos {where} "
                f"GROUP BY trabajador, {_RUT_SQL}, contratista, tipo_pago, fecha::date "
                "ORDER BY trabajador, tipo_pago, fecha::date",
                params,
            )
            rows = _rows_to_dicts(cur)
    finally:
        conn.close()
    # Build pivot: worker → tipo_pago → date → hours
    dates = sorted({r["fecha"] for r in rows})
    workers: dict = {}
    for r in rows:
        key = (r["trabajador"] or "", _row_rut_key(r), r["contratista"] or "", r["tipo_pago"] or "")
        if key not in workers:
            workers[key] = {"by_date": {}, "total": 0}
        workers[key]["by_date"][r["fecha"]] = workers[key]["by_date"].get(
            r["fecha"], 0
        ) + (r["horas"] or 0)
        workers[key]["total"] += r["horas"] or 0

    # Only keep workers whose horas_extras total for the whole period (across
    # every contratista/tipo_pago combination) is greater than zero.
    totals_by_worker: dict = {}
    for (trab, rutk, _cont, _tipo), entry in workers.items():
        ident = (trab, rutk)
        totals_by_worker[ident] = totals_by_worker.get(ident, 0) + entry["total"]
    workers = {
        k: v for k, v in workers.items() if totals_by_worker.get((k[0], k[1]), 0) > 0
    }

    sorted_workers = sorted(workers.items(), key=lambda x: -x[1]["total"])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Horas extra"
    headers = (
        ["Trabajador", "Contratista", "Tipo de pago"]
        + [datetime.date.fromisoformat(d).strftime("%d/%m/%Y") for d in dates]
        + ["Total"]
    )
    _apply_header(ws, headers)
    from openpyxl.styles import PatternFill, Font

    total_fill = PatternFill("solid", fgColor="D6E4F0")
    for row_num, ((trab, rutk, cont, tipo), entry) in enumerate(sorted_workers, 2):
        ws.cell(row_num, 1, _excel_person(trab, rutk))
        ws.cell(row_num, 2, cont)
        ws.cell(row_num, 3, tipo)
        for col, d in enumerate(dates, 4):
            v = entry["by_date"].get(d, 0)
            ws.cell(row_num, col, v if v else None)
        tc = ws.cell(row_num, 4 + len(dates), entry["total"])
        tc.fill = total_fill
        tc.font = Font(bold=True)
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 18
    for i in range(len(dates) + 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(4 + i)].width = 12
    return _excel_response(wb, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx"))


@router.get("/api/tarjas/resumen-persona-tractorista/download-excel")
async def download_tarjas_resumen_persona_tractorista_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    maquina: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            where, params = _resumen_persona_tractorista_where(
                cur,
                fecha_inicio,
                fecha_termino,
                trabajador=trabajador,
                tipo_pago=tipo_pago,
                maquina=maquina,
                contratista=contratista,
                empresa=empresa,
            )
            rows = _fetch_resumen_persona_tractorista_rows(cur, where, params)
    finally:
        conn.close()
    dates, groups = _pivot_resumen_persona_tractorista(rows)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Tractorista"
    headers = (
        ["Trabajador", "Contratista", "Máquina", "Horas extra"]
        + [datetime.date.fromisoformat(d).strftime("%d/%m/%Y") for d in dates]
        + ["Subtotal", _excel_total_header()]
    )
    _apply_header(ws, headers)
    _stamp_excel_total(ws, len(headers))
    total_fill = PatternFill("solid", fgColor="D6E4F0")
    money = "#,##0"
    date_totals = {d: 0.0 for d in dates}
    overall_sub = 0.0
    overall = 0.0
    sub_col = 5 + len(dates)
    tot_col = sub_col + 1
    row_num = 2
    for g in groups:
        for entry in g["row_list"]:
            ws.cell(row_num, 1, g["trabajador"])
            ws.cell(row_num, 2, g["contratista"] or None)
            ws.cell(row_num, 3, entry["maquina"] or None)
            ws.cell(row_num, 4, entry["horas_extras"] if entry["horas_extras"] != "" else None)
            for col, d in enumerate(dates, 5):
                v = entry["by_date"].get(d, 0)
                c = ws.cell(row_num, col, v if v else None)
                if v:
                    c.number_format = money
                    date_totals[d] += v
            sc = ws.cell(row_num, sub_col, entry.get("subtotal") or 0)
            sc.number_format = money
            sc.fill = total_fill
            sc.font = Font(bold=True)
            tc = ws.cell(row_num, tot_col, entry["total"])
            tc.number_format = money
            tc.fill = total_fill
            tc.font = Font(bold=True)
            overall_sub += float(entry.get("subtotal") or 0)
            overall += entry["total"]
            row_num += 1
    suma = ws.cell(row_num, 1, _excel_suma_label())
    suma.font = Font(bold=True)
    suma.alignment = Alignment(vertical="center", wrap_text=True)
    for col, d in enumerate(dates, 5):
        c = ws.cell(row_num, col, date_totals[d] if date_totals[d] else None)
        if date_totals[d]:
            c.number_format = money
        c.font = Font(bold=True)
        c.fill = total_fill
    sub = ws.cell(row_num, sub_col, overall_sub)
    sub.number_format = money
    sub.font = Font(bold=True)
    sub.fill = total_fill
    tot = ws.cell(row_num, tot_col, overall)
    tot.number_format = money
    tot.font = Font(bold=True)
    tot.fill = total_fill
    for col, w in zip("ABCD", [28, 24, 18, 14]):
        ws.column_dimensions[col].width = w
    for i in range(len(dates) + 2):
        ws.column_dimensions[openpyxl.utils.get_column_letter(5 + i)].width = 16
    ws.column_dimensions[openpyxl.utils.get_column_letter(tot_col)].width = 28
    return _excel_response(
        wb, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx")
    )


def _build_resumen_persona_tractorista_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    trabajador: str | None = None,
    tipo_pago: str | None = None,
    contratista: str | None = None,
    empresa: str | None = None,
    maquina: str | None = None,
) -> str:
    """Same pivot as the screen (Trabajador, Contratista, Máquina, Horas extra,
    dates DD/MM/YYYY, Subtotal, Total). Shared by standalone
    PDF and bulk /reportes."""
    where, params = _resumen_persona_tractorista_where(
        cur,
        fecha_inicio,
        fecha_termino,
        trabajador=trabajador,
        tipo_pago=tipo_pago,
        maquina=maquina,
        contratista=contratista,
        empresa=empresa,
    )
    rows = _fetch_resumen_persona_tractorista_rows(cur, where, params)
    dates, groups = _pivot_resumen_persona_tractorista(rows)
    _check_pivot_date_range(dates, "Resumen tractorista")
    w = _pivot_col_widths(
        {"worker": 14, "cont": 14, "maq": 9, "hextra": 7, "subtotal": 10, "total": 12},
        len(dates),
    )
    date_headers = "".join(
        f'<th class="num" style="{w["date"]}">{_fmt_date_slash(d)}</th>'
        for d in dates
    )
    date_totals = {d: 0.0 for d in dates}
    overall_sub = 0.0
    overall = 0.0
    rows_html = ""
    for g in groups:
        first = True
        for entry in g["row_list"]:
            cls = "worker-first" if first else ""
            first = False
            maq = _escape_html(str(entry["maquina"])) if entry["maquina"] not in ("", None) else "—"
            hextra = (
                _escape_html(str(entry["horas_extras"]))
                if entry["horas_extras"] not in ("", None)
                else "—"
            )
            rows_html += (
                f'<tr class="{cls}">'
                f'<td style="{w["worker"]}">{_escape_html(g["trabajador"])}</td>'
                f'<td style="{w["cont"]}">{_escape_html(g["contratista"]) or "—"}</td>'
                f'<td style="{w["maq"]}">{maq}</td>'
                f'<td style="{w["hextra"]}">{hextra}</td>'
            )
            for d in dates:
                v = entry["by_date"].get(d, 0)
                if v:
                    date_totals[d] += v
                    rows_html += (
                        f'<td class="num" style="{w["date"]}">{_fmt_clp(v)}</td>'
                    )
                else:
                    rows_html += f'<td class="num" style="{w["date"]}">0</td>'
            rows_html += (
                f'<td class="num" style="{w["subtotal"]}">{_fmt_clp(entry.get("subtotal") or 0)}</td>'
                f'<td class="total" style="{w["total"]}">{_fmt_clp(entry["total"])}</td></tr>'
            )
            overall_sub += float(entry.get("subtotal") or 0)
            overall += entry["total"]
    foot_dates = "".join(
        f'<td class="total" style="{w["date"]}">'
        f'{_fmt_clp(date_totals[d]) if date_totals[d] else ""}</td>'
        for d in dates
    )
    header = _pdf_header(
        _pdf_title("Resumen Tractorista", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "Trabajador": trabajador,
            "Máquina": maquina,
        },
    )
    return f"""
    {header}
    {_cumple_pdf_note()}
    <table class="pivot-wide" style="{w['table']}"><thead>
      <tr>
        <th style="{w['worker']}">Trabajador</th>
        <th style="{w['cont']}">Contratista</th>
        <th style="{w['maq']}">Máquina</th>
        <th style="{w['hextra']}">Horas extra</th>
        {date_headers}
        <th class="num" style="{w['subtotal']}">Subtotal</th>
        <th class="num" style="{w['total']}">Total{_total_antiguedad_html()}</th>
      </tr>
    </thead><tbody>{rows_html}</tbody>
    <tfoot><tr>
      <td colspan="4">Suma total{_total_antiguedad_html()}</td>
      {foot_dates}
      <td class="num" style="{w['subtotal']}">{_fmt_clp(overall_sub)}</td>
      <td class="total" style="{w['total']}">{_fmt_clp(overall)}</td>
    </tr></tfoot></table>
    """


@router.get("/api/tarjas/resumen-persona-tractorista/download-pdf")
async def download_tarjas_resumen_persona_tractorista_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    maquina: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            body = _build_resumen_persona_tractorista_html(
                cur,
                fecha_inicio,
                fecha_termino,
                trabajador=trabajador,
                tipo_pago=tipo_pago,
                contratista=contratista,
                empresa=empresa,
                maquina=maquina,
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(
        html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf")
    )


# ===========================================================================
# PDF download endpoints
# ===========================================================================



def _build_resumen_persona_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    trabajador: str | None = None,
    tipo_pago: str | None = None,
    contratista: str | None = None,
    empresa: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical."""
    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if trabajador:
        filters.append("trabajador = %s")
        params.append(trabajador)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    where = "WHERE " + " AND ".join(filters)
    cur.execute(
        f"SELECT trabajador, {_RUT_SQL} AS rut_key, tipo_pago, fecha::date::text AS fecha, "
        f"COALESCE(SUM(total_trabajado),0) AS total "
        f"FROM appsheet.tarjas_pagos {where} "
        f"GROUP BY trabajador, {_RUT_SQL}, tipo_pago, fecha::date ORDER BY trabajador, {_RUT_SQL}, tipo_pago, fecha::date",
        params,
    )
    rows = _rows_to_dicts(cur)
    if _cosecha_tipo_mode(tipo_pago) is not None:
        cosecha = _cosecha_if_open(
            cur,
            fecha_inicio,
            fecha_termino,
            contratista,
            empresa,
            blocked=False,
            tipo_pago=tipo_pago,
        )
        if cosecha and trabajador:
            wanted = trabajador.casefold()
            cosecha["personas_dias"] = [
                row
                for row in cosecha["personas_dias"]
                if (row["trabajador"] or "").casefold() == wanted
            ]
        if cosecha:
            for person in cosecha["personas_dias"]:
                rows.append(
                    {
                        "trabajador": person["trabajador"],
                        "rut_key": rut_key(person.get("rut")),
                        "tipo_pago": COSECHA_TIPO,
                        "fecha": person["fecha"],
                        "total": person["a_pagar"],
                        "cosecha_lineas": _cosecha_detail_lines(
                            person.get("capachos"),
                            person.get("trato"),
                            person.get("piso"),
                            person.get("precios"),
                        ),
                    }
                )

    dates = sorted({r["fecha"] for r in rows})
    workers: dict = {}
    for r in rows:
        k = (r["trabajador"] or "", _row_rut_key(r), r["tipo_pago"] or "")
        if k not in workers:
            workers[k] = {"by_date": {}, "detail": {}, "total": 0}
        workers[k]["by_date"][r["fecha"]] = workers[k]["by_date"].get(
            r["fecha"], 0
        ) + float(r["total"] or 0)
        workers[k]["total"] += float(r["total"] or 0)
        if r.get("cosecha_lineas"):
            workers[k]["detail"][r["fecha"]] = r["cosecha_lineas"]
    # Alphabetical by worker name, then document, keeping each person's
    # "Al día"/"trato" rows contiguous (issue #137).
    sorted_workers = sorted(
        workers.items(),
        key=lambda x: ((x[0][0] or "").lower(), x[0][1] or "", x[0][2] or ""),
    )

    # Per-date pivot (one column per date), matching the on-screen table
    # exactly (issue #134) — same _pivot_col_widths pattern already used by
    # Detalle Contratistas / Horas Extra / Hora Ponderada 9h.
    _check_pivot_date_range(dates, "Resumen por persona")
    w = _pivot_col_widths({"worker": 18, "tipo": 9, "total": 11}, len(dates))
    date_headers = "".join(
        f'<th class="num" style="{w["date"]}">'
        f'{datetime.date.fromisoformat(d).strftime("%d/%m")}</th>'
        for d in dates
    )
    rows_html = ""
    prev = None
    for (trab, rutk, tipo), entry in sorted_workers:
        ident = (trab, rutk)
        is_first = prev != ident
        prev = ident
        cls = "worker-first" if is_first else ""
        rows_html += (
            f'<tr class="{cls}">'
            f'<td style="{w["worker"]}">{_person_name_html(trab, rutk, bold=True) if is_first else ""}</td>'
            f'<td style="{w["tipo"]}">{tipo}</td>'
        )
        for d in dates:
            v = entry["by_date"].get(d, 0)
            detail = _cosecha_detail_html(entry["detail"].get(d))
            rows_html += (
                f'<td class="num" style="{w["date"]}">{(_fmt_clp(v) + detail) if v else "0"}</td>'
            )
        rows_html += f'<td class="total" style="{w["total"]}">{_fmt_clp(entry["total"])}</td></tr>'

    logo = _logo_b64()
    logo_html = f'<img src="data:image/png;base64,{logo}" style="width:80px;height:auto" />' if logo else ""
    title = _pdf_title("Resumen Por Persona", contratista)
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#1e293b;margin-bottom:12px">
      <tr>
        <td style="padding:10px 16px">{logo_html}</td>
        <td style="padding:10px 16px;color:#ffffff">
          <b style="font-size:14pt">{title}</b><br/>
          <span style="font-size:9pt">Desde: {_fmt_date_slash(fecha_inicio)} &nbsp; Hasta: {_fmt_date_slash(fecha_termino)}</span>
        </td>
      </tr>
    </table>
    <table class="pivot-wide" style="{w['table']}"><thead>
      <tr><th style="{w['worker']}">Trabajador</th><th style="{w['tipo']}">Tipo de pago</th>{date_headers}<th class="num" style="{w['total']}">Total</th></tr>
    </thead><tbody>{rows_html}</tbody></table>
    """


@router.get("/api/tarjas/resumen-persona/download-pdf")
async def download_tarjas_resumen_persona_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        with conn.cursor() as cur:
            body = _build_resumen_persona_html(
                cur, fecha_inicio, fecha_termino, trabajador, tipo_pago, contratista, empresa
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf"))


def _build_general_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    centro_costo: str | None = None,
    tipo_pago: str | None = None,
    labor: str | None = None,
    contratista: str | None = None,
    empresa: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical."""
    where, params = _build_pagos_where(
        fecha_inicio,
        fecha_termino,
        centro_costo,
        tipo_pago,
        labor,
        contratista=contratista,
        nombre_campo=_empresa_to_campo(empresa),
    )
    _horas_expr = "NULLIF(SUM(horas_trabajadas), 0)"
    _horas_sum = "COALESCE(SUM(horas_trabajadas), 0)"
    cur.execute(
        f"""
        SELECT labor,
               ROUND(AVG(total_trabajado)::numeric, 0)           AS promedio_diario,
               ROUND(SUM(total_trabajado)::numeric / {_horas_expr}, 0) AS ganancia_hora,
               ROUND(({_horas_sum})::numeric, 1)                 AS total_horas,
               COALESCE(SUM(total_trabajado), 0)                 AS total
        FROM appsheet.tarjas_pagos {where}
        GROUP BY labor ORDER BY total DESC
    """,
        params,
    )
    labor_rows = _rows_to_dicts(cur)
    cur.execute(
        f"""
        SELECT trabajador, {_RUT_SQL} AS rut_key, contratista,
               ROUND(AVG(total_trabajado)::numeric, 0)           AS promedio_diario,
               ROUND(SUM(total_trabajado)::numeric / {_horas_expr}, 0) AS ganancia_hora,
               ROUND(({_horas_sum})::numeric, 1)                 AS total_horas,
               COALESCE(SUM(total_trabajado), 0)                 AS total
        FROM appsheet.tarjas_pagos {where}
        GROUP BY trabajador, {_RUT_SQL}, contratista ORDER BY total DESC
    """,
        params,
    )
    ranking_rows = _rows_to_dicts(cur)
    cosecha = _cosecha_if_open(
        cur,
        fecha_inicio,
        fecha_termino,
        contratista,
        empresa,
        blocked=bool(
            centro_costo or labor or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)
        ),
        tipo_pago=tipo_pago,
    )
    if cosecha and cosecha.get("pago_trato"):
        jornadas = cosecha.get("jornadas_trato") or 0
        labor_rows.append(
            {
                "labor": "Cosecha",
                "promedio_diario": round(cosecha["pago_trato"] / jornadas) if jornadas else None,
                "ganancia_hora": None,
                "total_horas": None,
                "total": cosecha["pago_trato"],
            }
        )
    if cosecha and cosecha.get("pago_al_dia"):
        jornadas = cosecha.get("jornadas_al_dia") or 0
        labor_rows.append(
            {
                "labor": "Cosecha · Al día",
                "promedio_diario": round(cosecha["pago_al_dia"] / jornadas) if jornadas else None,
                "ganancia_hora": None,
                "total_horas": None,
                "total": cosecha["pago_al_dia"],
            }
        )

    fmtCLP = lambda v: f"${float(v):,.0f}".replace(",", ".") if v is not None else "—"
    fmtHrs = lambda v: f"{float(v):,.1f} h".replace(",", ".") if v else "—"

    # Explicit widths on narrower-than-100% tables — Labor/Trabajador/
    # Contratista keep enough room for long text, the money/hour columns
    # don't need nearly as much as auto-layout gave them (issue #132).
    LW = {"labor": "width:39%", "prom": "width:16%", "gan": "width:16%", "horas": "width:12%", "total": "width:17%"}
    RW = {
        "trab": "width:23%",
        "cont": "width:23%",
        "prom": "width:14%",
        "gan": "width:14%",
        "horas": "width:10%",
        "total": "width:16%",
    }
    labor_html = "".join(
        f'<tr><td style="{LW["labor"]}">{r["labor"]}</td>'
        f'<td class="num" style="{LW["prom"]}">{fmtCLP(r["promedio_diario"])}</td>'
        f'<td class="num" style="{LW["gan"]}">{fmtCLP(r["ganancia_hora"])}</td>'
        f'<td class="num" style="{LW["horas"]}">{fmtHrs(r["total_horas"])}</td>'
        f'<td class="total" style="{LW["total"]}">{fmtCLP(r["total"])}</td></tr>'
        for r in labor_rows
    )
    ranking_html = "".join(
        f'<tr><td style="{RW["trab"]}">{_person_name_html(r["trabajador"], r.get("rut_key"))}</td>'
        f'<td style="{RW["cont"]}">{r["contratista"]}</td>'
        f'<td class="num" style="{RW["prom"]}">{fmtCLP(r["promedio_diario"])}</td>'
        f'<td class="num" style="{RW["gan"]}">{fmtCLP(r["ganancia_hora"])}</td>'
        f'<td class="num" style="{RW["horas"]}">{fmtHrs(r["total_horas"])}</td>'
        f'<td class="total" style="{RW["total"]}">{fmtCLP(r["total"])}</td></tr>'
        for r in ranking_rows
    )
    header = _pdf_header(
        _pdf_title("General Operacional", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "CC": centro_costo,
            "Tipo de pago": tipo_pago,
            "Labor": labor,
        },
    )
    return f"""
    {header}
    <p class="section-title">Ganancia promedio por labor</p>
    <table style="width:80%;table-layout:fixed"><thead>
      <tr><th style="{LW["labor"]}">Labor</th><th class="num" style="{LW["prom"]}">Promedio diario</th>
      <th class="num" style="{LW["gan"]}">Ganancia por hora</th><th class="num" style="{LW["horas"]}">Horas</th>
      <th class="num" style="{LW["total"]}">Total</th></tr>
    </thead><tbody>{labor_html}</tbody></table>
    <p class="section-title">Ranking por persona</p>
    <table style="width:80%;table-layout:fixed"><thead>
      <tr><th style="{RW["trab"]}">Trabajador</th><th style="{RW["cont"]}">Contratista</th>
      <th class="num" style="{RW["prom"]}">Promedio diario</th>
      <th class="num" style="{RW["gan"]}">Ganancia por hora</th>
      <th class="num" style="{RW["horas"]}">Horas</th><th class="num" style="{RW["total"]}">Total</th></tr>
    </thead><tbody>{ranking_html}</tbody></table>
    """


@router.get("/api/tarjas/general/download-pdf")
async def download_tarjas_general_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        with conn.cursor() as cur:
            body = _build_general_html(
                cur,
                fecha_inicio,
                fecha_termino,
                centro_costo,
                tipo_pago,
                labor,
                contratista,
                empresa,
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf"))


def _build_detalle_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    contratista: str | None = None,
    centro_costo: str | None = None,
    tipo_pago: str | None = None,
    labor: str | None = None,
    campo: str | None = None,
    empresa: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical.
    """
    where, params = _build_detalle_filters(
        fecha_inicio,
        fecha_termino,
        contratista,
        empresa,
        centro_costo,
        tipo_pago,
        labor,
        campo,
    )
    resumen = annotate_detalle_resumen(_query_detalle_resumen(cur, where, params))
    rows = _query_detalle_rows(cur, where, params)
    cosecha = _cosecha_if_open(
        cur,
        fecha_inicio,
        fecha_termino,
        contratista,
        empresa,
        blocked=bool(
            centro_costo
            or labor
            or campo
            or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)
        ),
        tipo_pago=tipo_pago,
    )
    if cosecha:
        _append_cosecha_detalle(resumen, rows, cosecha)

    fmtCLP = lambda v: f"${float(v):,.0f}".replace(",", ".") if v else "—"
    fmtPct = lambda v: f"{float(v):.2f} %" if v is not None else "—"
    # Labor/Nombre CC hold free-text descriptions that can run long, so this
    # table keeps close to full width — but the numeric columns (Costo/hora,
    # Jornadas, Total, % pago) had much more room than their short values
    # ever need, before these explicit widths (issue #132).
    DW = {
        "tipo": "width:8%",
        "labor": "width:16%",
        "cc": "width:5%",
        "nombre_cc": "width:15%",
        "costo_hora": "width:9%",
        "jornadas": "width:7%",
        "total": "width:12%",
        "trab": "width:13%",
        "pct": "width:15%",
    }
    def _detalle_row(r) -> str:
        detail = ""
        if r.get("es_cosecha"):
            info = r.get("detalle") or {}
            detail = _cosecha_detail_html(
                _cosecha_detail_lines(0, 0, info.get("piso"), info.get("precios"))
            )
            if r.get("adicional"):
                detail += (
                    f'<br/><span class="cosecha-detail">adicional '
                    f'{_fmt_clp(r["adicional"])}</span>'
                )
        return (
            f'<tr><td style="{DW["tipo"]}"><span class="{_tipo_pago_badge_class(r["tipo_pago"])}">'
            f'{_escape_html(_tipo_pago_label(r["tipo_pago"]))}</span></td>'
            f'<td style="{DW["labor"]}">{r["labor"]}{detail}</td><td style="{DW["cc"]}">{r["centro_costo"]}</td>'
            f'<td style="{DW["nombre_cc"]}">{_escape_html(r["centro_costo_nombre"] or "—")}</td>'
            f'<td class="num" style="{DW["costo_hora"]}">{fmtCLP(r["costo_hora"])}</td>'
            f'<td class="num" style="{DW["jornadas"]}">{"—" if r.get("jornadas") is None else r["jornadas"]}</td>'
            f'<td class="num" style="{DW["trab"]}">{fmtCLP(r.get("total_trabajado"))}</td>'
            f'<td class="total" style="{DW["total"]}">{fmtCLP(r.get("total_empresa"))}</td>'
            f'<td class="num" style="{DW["pct"]}">{fmtPct(r["pct_pago"])}</td></tr>'
        )

    rows_html = "".join(_detalle_row(r) for r in rows)
    sum_jornadas = sum(float(r["jornadas"] or 0) for r in rows)
    sum_emp = sum(float(r.get("total_empresa") or 0) for r in rows)
    sum_trab = sum(float(r.get("total_trabajado") or 0) for r in rows)
    foot_pct = "100.00 %" if sum_trab > 0 else "—"
    foot_html = (
        f'<tr><td colspan="4"><strong>Total</strong></td>'
        f'<td class="num" style="{DW["costo_hora"]}"></td>'
        f'<td class="num" style="{DW["jornadas"]}"><strong>{int(sum_jornadas)}</strong></td>'
        f'<td class="num" style="{DW["trab"]}"><strong>{fmtCLP(sum_trab)}</strong></td>'
        f'<td class="total" style="{DW["total"]}"><strong>{fmtCLP(sum_emp)}</strong></td>'
        f'<td class="num" style="{DW["pct"]}"><strong>{foot_pct}</strong></td></tr>'
    )

    # Resumen — mismos datos y colores que la pantalla (issue #96): la
    # pantalla ya calculaba esto vía /api/tarjas/detalle, el PDF no lo
    # incluía. Sin gráfico (issue #122). Money/% over total_trabajado
    # and Total Empresa, never total_pagar (issue #160).
    summary_section = ""
    if resumen:
        jornadas_general = sum(r["jornadas"] or 0 for r in resumen)
        summary_html = _summary_table_html(resumen, 0, jornadas_general)
        summary_section = f"""
        <p class="section-title">Resumen</p>
        {summary_html}
        """

    header = _pdf_header(
        _pdf_title("Detalle Operacional", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "CC": centro_costo,
            "Tipo de pago": tipo_pago,
            "Labor": labor,
        },
    )
    return f"""
    {header}
    {summary_section}
    <p class="section-title">Detalle</p>
    <table class="detalle-table" style="table-layout:fixed"><thead>
      <tr><th style="{DW["tipo"]}">Tipo pago</th><th style="{DW["labor"]}">Labor</th>
      <th style="{DW["cc"]}">CC</th><th style="{DW["nombre_cc"]}">Nombre CC</th>
      <th class="num" style="{DW["costo_hora"]}">Costo/hora</th>
      <th class="num" style="{DW["jornadas"]}">Jornadas</th>
      <th class="num" style="{DW["trab"]}">Total trabajadores</th>
      <th class="num" style="{DW["total"]}">Costo Empresa</th>
      <th class="num" style="{DW["pct"]}">% pago</th></tr>
    </thead><tbody>{rows_html}</tbody><tfoot>{foot_html}</tfoot></table>
    """


@router.get("/api/tarjas/detalle/download-pdf")
async def download_tarjas_detalle_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
    campo: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        with conn.cursor() as cur:
            body = _build_detalle_html(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                centro_costo,
                tipo_pago,
                labor,
                campo,
                empresa,
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(html, export_filename(empresa or campo, contratista, fecha_inicio, fecha_termino, "pdf"))


def _build_contratista_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    contratista: str | None = None,
    centro_costo: str | None = None,
    tipo_pago: str | None = None,
    labor: str | None = None,
    empresa: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical."""
    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if labor:
        filters.append("labor = %s")
        params.append(labor)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    where = "WHERE " + " AND ".join(filters)
    cur.execute(
        f"""
        SELECT trabajador, {_RUT_SQL} AS rut_key, contratista, labor, tipo_pago,
               fecha::date::text AS fecha,
               COALESCE(total_trabajado, 0) AS total,
               COALESCE(horas_trabajadas, 0) AS horas,
               COALESCE(horas_extras, 0) AS horas_extras,
               COALESCE(total_hora_extra, 0) AS hora_extra,
               COALESCE(valor_jornada, 0) AS valor_jornada,
               COALESCE(valor_trato, 0) AS valor_trato,
               COALESCE(rendimiento, 0) AS rendimiento
        FROM appsheet.tarjas_pagos {where}
        ORDER BY contratista, trabajador, labor, fecha::date
        """,
        params,
    )
    rows = _rows_to_dicts(cur)
    cosecha = _cosecha_if_open(
        cur,
        fecha_inicio,
        fecha_termino,
        contratista,
        empresa,
        blocked=bool(
            centro_costo or labor or (tipo_pago and _cosecha_tipo_mode(tipo_pago) is None)
        ),
        tipo_pago=tipo_pago,
    )
    if cosecha:
        for person in cosecha["personas_dias"]:
            rows.append(
                {
                    "trabajador": person["trabajador"],
                    "rut_key": rut_key(person.get("rut")),
                    "contratista": person["contratista"],
                    "labor": person.get("labor") or "COSECHA",
                    "tipo_pago": person.get("tipo_pago") or "",
                    "fecha": person["fecha"],
                    "total": person["a_pagar"],
                    "horas": 0,
                    "cosecha_lineas": _cosecha_detail_lines(
                        person.get("capachos"),
                        person.get("trato"),
                        person.get("piso"),
                        person.get("precios"),
                    ),
                }
            )
    umbral = _umbral_diario(cur)

    def clp(v):
        return f"${float(v):,.0f}".replace(",", ".")

    # Same per-date pivot as download_tarjas_contratista_excel — one column
    # per date in the range, matching what the on-screen pivot table shows.
    from collections import OrderedDict

    dates = sorted({r["fecha"] for r in rows})
    _check_pivot_date_range(dates, "Detalle contratista")
    groups: "OrderedDict" = OrderedDict()
    for r in rows:
        key = (r["trabajador"], _row_rut_key(r), r["contratista"], r["labor"], r["tipo_pago"])
        if key not in groups:
            groups[key] = {
                "total_ganado": 0.0,
                "total_horas": 0.0,
                "by_date": {},
                "detail": {},
                "parts": {},
            }
        g = groups[key]
        g["total_ganado"] += float(r["total"] or 0)
        g["total_horas"] += float(r["horas"] or 0)
        g["by_date"][r["fecha"]] = g["by_date"].get(r["fecha"], 0) + float(r["total"] or 0)
        if r.get("cosecha_lineas"):
            g["detail"][r["fecha"]] = r["cosecha_lineas"]
        else:
            g["parts"].setdefault(r["fecha"], []).append(r)

    w = _pivot_col_widths(
        {"worker": 15, "labor": 17, "tipo": 7, "rate": 8, "total": 9},
        len(dates),
        date_pct=_CONTRATISTA_DATE_PCT,
    )
    date_headers = "".join(
        f'<th class="num" style="{w["date"]}">'
        f'{datetime.date.fromisoformat(d).strftime("%d/%m")}</th>'
        for d in dates
    )

    def money_td(css_class, width, amount, *, dash_if_empty=False, detail=None):
        if dash_if_empty and not amount:
            return f'<td class="{css_class}" style="{width}">-</td>'
        text = clp(amount) + _cosecha_detail_html(detail or [])
        return _marked_money_td(
            css_class,
            width,
            text,
            _exceeds_umbral_diario(amount, umbral),
        )

    rows_html = ""
    prev_worker = None
    for (trabajador, rutk, cont, labor_, tipo), g in groups.items():
        trabajador = trabajador or ""
        ident = (trabajador, rutk)
        is_new_worker = ident != prev_worker
        row_cls = "worker-first" if is_new_worker else ""
        worker_cell = _person_name_html(trabajador, rutk) if is_new_worker else ""
        prev_worker = ident
        costo_hora = (
            clp(round(g["total_ganado"] / g["total_horas"]))
            if g["total_horas"] > 0
            else "-"
        )
        date_cells = "".join(
            money_td(
                "num",
                w["date"],
                g["by_date"].get(d),
                dash_if_empty=True,
                detail=g["detail"].get(d) or _pago_detail_lines(g["parts"].get(d) or []),
            )
            for d in dates
        )
        rows_html += (
            f"<tr class='{row_cls}'>"
            f"<td style='{w['worker']}'>{worker_cell}</td>"
            f"<td style='{w['labor']}'>{labor_ or ''}</td>"
            f"<td style='{w['tipo']}'>{tipo or ''}</td>"
            f"<td class='num' style='{w['rate']}'>{costo_hora}</td>"
            f"{date_cells}"
            f"{money_td('total', w['total'], g['total_ganado'])}</tr>"
        )

    header = _pdf_header(
        _pdf_title("Detalle Contratistas", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "CC": centro_costo,
            "Tipo de pago": tipo_pago,
            "Labor": labor,
        },
    )
    return f"""
    {header}
    <p class="pdf-note">En naranja: montos sobre {_fmt_clp(umbral)}.</p>
    <table class="pivot-wide" style="{w['table']}"><thead>
      <tr>
        <th style="{w['worker']}">Trabajador</th>
        <th style="{w['labor']}">Labor</th>
        <th style="{w['tipo']}">Tipo</th>
        <th class="num" style="{w['rate']}">Costo/hr</th>
        {date_headers}
        <th class="num" style="{w['total']}">Total</th>
      </tr>
    </thead><tbody>{rows_html}</tbody></table>
    """


@router.get("/api/tarjas/contratista/download-pdf")
async def download_tarjas_contratista_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    centro_costo: str = Query(None),
    tipo_pago: str = Query(None),
    labor: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        with conn.cursor() as cur:
            body = _build_contratista_html(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                centro_costo,
                tipo_pago,
                labor,
                empresa,
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf"))


def _build_resumen_horas_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    trabajador: str | None = None,
    tipo_pago: str | None = None,
    contratista: str | None = None,
    empresa: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical."""
    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if trabajador:
        filters.append("trabajador = %s")
        params.append(trabajador)
    if tipo_pago:
        filters.append("tipo_pago = %s")
        params.append(tipo_pago)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    where = "WHERE " + " AND ".join(filters)
    cur.execute(
        f"SELECT trabajador, {_RUT_SQL} AS rut_key, tipo_pago, fecha::date::text AS fecha, "
        f"COALESCE(SUM(horas_extras), 0)::numeric AS horas, "
        f"COALESCE(SUM(total_hora_extra), 0)::numeric AS monto "
        f"FROM appsheet.tarjas_pagos {where} "
        f"GROUP BY trabajador, {_RUT_SQL}, tipo_pago, fecha::date ORDER BY trabajador, {_RUT_SQL}, tipo_pago, fecha::date",
        params,
    )
    rows = _rows_to_dicts(cur)

    dates = sorted({r["fecha"] for r in rows})
    workers: dict = {}
    for r in rows:
        k = (r["trabajador"] or "", _row_rut_key(r), r["tipo_pago"] or "")
        if k not in workers:
            workers[k] = {"by_date": {}, "total": 0, "monto": 0}
        workers[k]["by_date"][r["fecha"]] = workers[k]["by_date"].get(r["fecha"], 0) + (
            r["horas"] or 0
        )
        workers[k]["total"] += r["horas"] or 0
        workers[k]["monto"] += r["monto"] or 0

    # Only keep workers whose horas_extras total for the whole period (across
    # every tipo_pago) is greater than zero.
    totals_by_worker: dict = {}
    for (trab, rutk, _tipo), entry in workers.items():
        ident = (trab, rutk)
        totals_by_worker[ident] = totals_by_worker.get(ident, 0) + entry["total"]
    workers = {
        k: v for k, v in workers.items() if totals_by_worker.get((k[0], k[1]), 0) > 0
    }

    sorted_workers = sorted(workers.items(), key=lambda x: -x[1]["total"])

    resumen_horas = sum(e["total"] for _, e in sorted_workers)
    resumen_trabajadores = len({(k[0], k[1]) for k in workers})
    resumen_monto = sum(e["monto"] for _, e in sorted_workers)

    _check_pivot_date_range(dates, "Horas extra por persona")
    w = _pivot_col_widths({"worker": 16, "tipo": 7, "total": 7, "monto": 10}, len(dates))
    date_headers = "".join(
        f'<th class="num" style="{w["date"]}">'
        f'{datetime.date.fromisoformat(d).strftime("%d/%m")}</th>'
        for d in dates
    )
    rows_html = ""
    prev = None
    for (trab, rutk, tipo), entry in sorted_workers:
        ident = (trab, rutk)
        is_first = prev != ident
        prev = ident
        cls = "worker-first" if is_first else ""
        rows_html += (
            f'<tr class="{cls}">'
            f'<td style="{w["worker"]}">{_person_name_html(trab, rutk, bold=True) if is_first else ""}</td>'
            f'<td style="{w["tipo"]}">{tipo}</td>'
        )
        for d in dates:
            v = entry["by_date"].get(d, 0)
            rows_html += f'<td class="num" style="{w["date"]}">{v if v else ""}</td>'
        rows_html += (
            f'<td class="total" style="{w["total"]}">{entry["total"]}</td>'
            f'<td class="total" style="{w["monto"]}">{_fmt_clp(entry["monto"])}</td></tr>'
        )

    header = _pdf_header(
        _pdf_title("Horas Extra", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "Trabajador": trabajador,
            "Tipo de pago": tipo_pago,
        },
    )
    summary_html = (
        '<table class="pdf-summary"><tr>'
        f'<td>Total horas extra<b>{resumen_horas}</b></td>'
        f'<td>Trabajadores con horas extra<b>{resumen_trabajadores}</b></td>'
        f'<td>Total a pagar<b>{_fmt_clp(resumen_monto)}</b></td>'
        "</tr></table>"
    )
    return f"""
    {header}
    <p class="pdf-note">*Sólo se muestran aquellos trabajadores que cuentan con horas extras en el periodo especificado.</p>
    {summary_html}
    <table class="pivot-wide" style="{w['table']}"><thead>
      <tr><th style="{w['worker']}">Trabajador</th><th style="{w['tipo']}">Tipo de pago</th>{date_headers}<th class="num" style="{w['total']}">Total hrs</th><th class="num" style="{w['monto']}">Monto</th></tr>
    </thead><tbody>{rows_html}</tbody></table>
    """


@router.get("/api/tarjas/resumen-horas/download-pdf")
async def download_tarjas_resumen_horas_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    trabajador: str = Query(None),
    tipo_pago: str = Query(None),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        with conn.cursor() as cur:
            body = _build_resumen_horas_html(
                cur, fecha_inicio, fecha_termino, trabajador, tipo_pago, contratista, empresa
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}</style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf"))


# ===========================================================================
# Jornadas por trabajador — count of distinct work dates per worker
# ===========================================================================


def _jornadas_trabajador_rows(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    contratista: str | None = None,
    empresa: str | None = None,
) -> list[dict]:
    """Distinct work dates per worker.

    The bar sends the legal name. A harvest crew may only store the short
    name on the scan. The same match as Detalle trabajador counts those
    days. A date that also has a tarja counts once.
    """
    filters = ["fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    where = "WHERE " + " AND ".join(filters)
    cur.execute(
        f"SELECT trabajador, {_RUT_SQL} AS rut_key, contratista, fecha::date::text AS fecha "
        f"FROM appsheet.tarjas_pagos {where}",
        params,
    )
    dates: dict[tuple, set] = {}
    for row in _rows_to_dicts(cur):
        key = (row["trabajador"] or "", row["rut_key"] or "", row["contratista"] or "")
        dates.setdefault(key, set()).add(row["fecha"])

    cosecha = _cosecha_if_open(
        cur,
        fecha_inicio,
        fecha_termino,
        contratista,
        empresa,
        blocked=False,
    )
    if cosecha:
        for person in cosecha["personas_dias"]:
            key = (
                person["trabajador"] or "",
                rut_key(person.get("rut")),
                person.get("contratista") or "",
            )
            dates.setdefault(key, set()).add(person["fecha"])

    rows = [
        {
            "trabajador": worker,
            "rut_key": rut,
            "contratista": name,
            "jornadas": len(worked),
        }
        for (worker, rut, name), worked in dates.items()
    ]
    rows.sort(key=lambda row: (row["contratista"], row["trabajador"]))
    return rows


@router.get("/tarjas/jornadas-trabajador", response_class=HTMLResponse)
async def tarjas_jornadas_trabajador_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_jornadas_trabajador.html")


@router.get("/api/tarjas/jornadas-trabajador/filters")
async def get_tarjas_jornadas_trabajador_filters():
    """Distinct contratistas and empresas for filter dropdowns."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                f"WHERE contratista IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur, "appsheet.tarjas_pagos", extra_where=not_tractorista_sql()
            )
    finally:
        conn.close()

    return {"contratistas": contratistas, "empresas": empresas}


@router.get("/api/tarjas/jornadas-trabajador")
async def get_tarjas_jornadas_trabajador(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    """Return jornada count (distinct work dates) per worker for the given period.

    Tractorista days are counted on Detalle tractorista, not here.
    Harvest days count when the legal name or the short name matches.
    """
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            rows = _jornadas_trabajador_rows(
                cur, fecha_inicio, fecha_termino, contratista, empresa
            )
    finally:
        conn.close()

    return {"rows": rows, "count": len(rows)}


@router.get("/api/tarjas/jornadas-trabajador/download-excel")
async def download_tarjas_jornadas_trabajador_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    """Descarga el reporte de jornadas por trabajador como Excel."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            rows = _jornadas_trabajador_rows(
                cur, fecha_inicio, fecha_termino, contratista, empresa
            )
    finally:
        conn.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Jornadas por trabajador"

    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(bold=True, color="FFFFFF")
    total_fill = PatternFill("solid", fgColor="D6E4F0")

    headers = ["Trabajador", "Contratista", "Jornadas"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    total_jornadas = 0
    for row_num, r in enumerate(rows, 2):
        ws.cell(row=row_num, column=1, value=_excel_person(r["trabajador"], r.get("rut_key")))
        ws.cell(row=row_num, column=2, value=r["contratista"] or "")
        jornadas = int(r["jornadas"] or 0)
        ws.cell(row=row_num, column=3, value=jornadas)
        total_jornadas += jornadas

    # Total row
    total_row = len(rows) + 2
    total_cell = ws.cell(row=total_row, column=1, value="Suma total")
    total_cell.font = Font(bold=True)
    total_cell.fill = total_fill
    ws.cell(row=total_row, column=2, value="").fill = total_fill
    t = ws.cell(row=total_row, column=3, value=total_jornadas)
    t.font = Font(bold=True)
    t.fill = total_fill

    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 28
    ws.column_dimensions["C"].width = 14

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    filename = export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx")
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition(filename)},
    )


def _build_jornadas_trabajador_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    contratista: str | None = None,
    empresa: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical."""
    rows = _jornadas_trabajador_rows(
        cur, fecha_inicio, fecha_termino, contratista, empresa
    )

    total = sum(int(r["jornadas"] or 0) for r in rows)
    # Explicit widths (table-layout:fixed) on a narrower-than-100% table —
    # without them this 3-column table's auto layout collapsed "Contratista"
    # to near-zero width and overlapped its text (issue #132).
    W = {"trabajador": "width:47%", "contratista": "width:41%", "jornadas": "width:12%"}
    rows_html = "".join(
        f'<tr><td style="{W["trabajador"]}">{_person_name_html(r["trabajador"], r.get("rut_key"))}</td>'
        f'<td style="{W["contratista"]}">{r["contratista"] or ""}</td>'
        f'<td class="num" style="{W["jornadas"]}">{r["jornadas"] or 0}</td></tr>'
        for r in rows
    )
    rows_html += (
        f'<tr class="total-row"><td style="{W["trabajador"]}"><b>Suma total</b></td>'
        f'<td style="{W["contratista"]}"></td>'
        f'<td class="num" style="{W["jornadas"]}"><b>{total}</b></td></tr>'
    )

    header = _pdf_header(
        _pdf_title("Jornadas Por Trabajador", contratista),
        fecha_inicio,
        fecha_termino,
        {"Empresa": empresa, "Contratista": contratista},
    )
    return f"""
    {header}
    <table style="width:55%;table-layout:fixed"><thead>
      <tr><th style="{W["trabajador"]}">Trabajador</th><th style="{W["contratista"]}">Contratista</th><th class="num" style="{W["jornadas"]}">Jornadas</th></tr>
    </thead><tbody>{rows_html}</tbody></table>
    """


@router.get("/api/tarjas/jornadas-trabajador/download-pdf")
async def download_tarjas_jornadas_trabajador_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        with conn.cursor() as cur:
            body = _build_jornadas_trabajador_html(
                cur, fecha_inicio, fecha_termino, contratista, empresa
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}
    .total-row td {{ background:#D6E4F0; font-weight:bold; }}
    </style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf"))


# ===========================================================================
# Bonos mensuales — monthly bonus payments recorded in tarjas_pagos
# ===========================================================================

_MES_RE = re.compile(r"^\d{4}-\d{2}$")
_BONO_MENSUAL_LABOR = "Bono mensual"


def _mes_range(mes: str) -> tuple[str, str]:
    """First and last ISO day of a YYYY-MM month string."""
    year, month = (int(p) for p in mes.split("-"))
    first = datetime.date(year, month, 1)
    next_month = datetime.date(
        year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1
    )
    return first.isoformat(), (next_month - datetime.timedelta(days=1)).isoformat()


def _build_bono_mensual_filters(mes, contratista=None, empresa=None, campo=None):
    fecha_inicio, fecha_termino = _mes_range(mes)
    filters = ["labor = %s", "fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [_BONO_MENSUAL_LABOR, fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if campo:
        filters.append("nombre_campo = %s")
        params.append(campo)
    return "WHERE " + " AND ".join(filters), params


def _query_bono_mensual_rows(cur, where, params):
    cur.execute(
        f"""
        SELECT
            trabajador,
            rut_trabajador,
            contratista,
            nombre_campo,
            cuartel_cc AS cc,
            cc.cultivo AS nombre_cc,
            cc.valor_odoo AS valor_odoo,
            fecha::date AS fecha,
            total_pagar AS monto,
            estado
        FROM appsheet.tarjas_pagos
        LEFT JOIN appsheet.tarjas_cc cc
          ON cc.id_cc::text = tarjas_pagos.cuartel_cc::text
        {where}
        ORDER BY contratista, trabajador, fecha
        """,
        params,
    )
    return _apply_nombre_cc(_rows_to_dicts(cur), "cc", "nombre_cc")


@router.get("/tarjas/bono-mensual", response_class=HTMLResponse)
async def tarjas_bono_mensual_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_bono_mensual.html")


@router.get("/api/tarjas/bono-mensual/filters")
async def get_tarjas_bono_mensual_filters():
    """Distinct contratistas, empresas and campos among bonos mensuales."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                f"WHERE labor = %s AND contratista IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY unaccent(contratista), contratista",
                (_BONO_MENSUAL_LABOR,),
            )
            contratistas = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT nombre_campo FROM appsheet.tarjas_pagos "
                f"WHERE labor = %s AND nombre_campo IS NOT NULL AND {not_tractorista_sql()} "
                "ORDER BY nombre_campo",
                (_BONO_MENSUAL_LABOR,),
            )
            campos = [r[0] for r in cur.fetchall()]
            empresas = _get_empresas(
                cur,
                "appsheet.tarjas_pagos",
                extra_where=f"labor = 'Bono mensual' AND {not_tractorista_sql()}",
            )
    finally:
        conn.close()

    return {"contratistas": contratistas, "empresas": empresas, "campos": campos}


@router.get("/api/tarjas/bono-mensual")
async def get_tarjas_bono_mensual(
    mes: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    campo: str = Query(None),
):
    """Bonos mensuales registrados en tarjas_pagos para el mes seleccionado."""
    if not _MES_RE.match(mes):
        raise HTTPException(status_code=400, detail="mes must be YYYY-MM")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _build_bono_mensual_filters(mes, contratista, empresa, campo)
    try:
        with conn.cursor() as cur:
            rows = _query_bono_mensual_rows(cur, where, params)
    finally:
        conn.close()

    total = sum(float(r["monto"] or 0) for r in rows)
    return {"rows": rows, "count": len(rows), "total": total}


@router.get("/api/tarjas/bono-mensual/download-excel")
async def download_tarjas_bono_mensual_excel(
    mes: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    campo: str = Query(None),
):
    if not _MES_RE.match(mes):
        raise HTTPException(status_code=400, detail="mes must be YYYY-MM")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    where, params = _build_bono_mensual_filters(mes, contratista, empresa, campo)
    try:
        with conn.cursor() as cur:
            rows = _query_bono_mensual_rows(cur, where, params)
    finally:
        conn.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bonos mensuales"
    _apply_header(
        ws,
        [
            "Trabajador",
            "RUT",
            "Contratista",
            "Empresa/Campo",
            "CC",
            "Nombre CC",
            "Fecha",
            "Monto",
            "Estado",
        ],
    )
    money = "#,##0"
    total = 0.0
    for i, r in enumerate(rows, 2):
        ws.cell(i, 1, r["trabajador"])
        ws.cell(i, 2, r["rut_trabajador"])
        ws.cell(i, 3, r["contratista"])
        ws.cell(i, 4, r["nombre_campo"])
        ws.cell(i, 5, r["cc"])
        ws.cell(i, 6, r["nombre_cc"] or "—")
        ws.cell(i, 7, r["fecha"])
        monto = float(r["monto"] or 0)
        total += monto
        c = ws.cell(i, 8, monto)
        c.number_format = money
        ws.cell(i, 9, r["estado"])

    total_row = len(rows) + 2
    fill = PatternFill("solid", fgColor="D6E4F0")
    tcell = ws.cell(total_row, 1, "Suma total")
    tcell.font = Font(bold=True)
    for col in range(1, 10):
        ws.cell(total_row, col).fill = fill
    t = ws.cell(total_row, 8, total)
    t.font = Font(bold=True)
    t.number_format = money

    for col, w in zip("ABCDEFGHI", [26, 14, 28, 20, 10, 22, 12, 14, 14]):
        ws.column_dimensions[col].width = w

    return _excel_response(wb, export_filename(empresa or campo, contratista, mes, mes, "xlsx"))


def _build_bono_mensual_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    empresa: str | None = None,
    contratista: str | None = None,
    campo: str | None = None,
    mes: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical. The
    standalone page filters by a whole calendar month (mes=YYYY-MM,
    resolved to fecha_inicio/fecha_termino by the caller); the bulk PDF
    passes an arbitrary date range instead. `mes` is only used for the
    header's "Mes" chip, shown when the caller has one."""
    filters = ["labor = %s", "fecha::date BETWEEN %s AND %s", not_tractorista_sql()]
    params: list = [_BONO_MENSUAL_LABOR, fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if campo:
        filters.append("nombre_campo = %s")
        params.append(campo)
    where = "WHERE " + " AND ".join(filters)
    rows = _query_bono_mensual_rows(cur, where, params)

    total = sum(float(r["monto"] or 0) for r in rows)

    # Explicit per-column widths (sum to 100%). Without these, reportlab's
    # auto column-width algorithm collapses several columns to near-zero
    # width and overlaps their text once the table has this many columns —
    # reproduced with real data and confirmed fixed by declaring widths on
    # every <th>/<td>, including the footer row (see specs/117-*).
    W = {
        "trabajador": "width:14%",
        "rut": "width:10%",
        "contratista": "width:16%",
        "campo": "width:12%",
        "cc": "width:6%",
        "nombre_cc": "width:12%",
        "fecha": "width:8%",
        "monto": "width:11%",
        "estado": "width:11%",
    }
    rows_html = "".join(
        f'<tr><td style="{W["trabajador"]}">{_escape_html(r["trabajador"] or "")}</td>'
        f'<td style="{W["rut"]}">{_escape_html(r["rut_trabajador"] or "")}</td>'
        f'<td style="{W["contratista"]}">{_escape_html(r["contratista"] or "")}</td>'
        f'<td style="{W["campo"]}">{_escape_html(r["nombre_campo"] or "")}</td>'
        f'<td style="{W["cc"]}">{_escape_html(str(r["cc"] or ""))}</td>'
        f'<td style="{W["nombre_cc"]}">{_escape_html(r.get("nombre_cc") or "—")}</td>'
        f'<td style="{W["fecha"]}">{_fmt_date_display(str(r["fecha"]))}</td>'
        f'<td class="num" style="{W["monto"]}">{_fmt_clp(r["monto"])}</td>'
        f'<td style="{W["estado"]}">{_escape_html(r["estado"] or "")}</td></tr>'
        for r in rows
    )
    rows_html += (
        f'<tr class="total-row"><td style="{W["trabajador"]}"><b>Suma total</b></td>'
        f'<td style="{W["rut"]}"></td><td style="{W["contratista"]}"></td>'
        f'<td style="{W["campo"]}"></td><td style="{W["cc"]}"></td>'
        f'<td style="{W["nombre_cc"]}"></td><td style="{W["fecha"]}"></td>'
        f'<td class="num" style="{W["monto"]}"><b>{_fmt_clp(total)}</b></td>'
        f'<td style="{W["estado"]}"></td></tr>'
    )

    header = _pdf_header(
        _pdf_title("Bonos Mensuales", contratista),
        fecha_inicio,
        fecha_termino,
        {"Mes": mes, "Empresa": empresa, "Campo": campo, "Contratista": contratista},
    )
    return f"""
    {header}
    <table style="width:88%;table-layout:fixed"><thead>
      <tr><th style="{W["trabajador"]}">Trabajador</th><th style="{W["rut"]}">RUT</th>
      <th style="{W["contratista"]}">Contratista</th><th style="{W["campo"]}">Empresa/Campo</th>
      <th style="{W["cc"]}">CC</th><th style="{W["nombre_cc"]}">Nombre CC</th>
      <th style="{W["fecha"]}">Fecha</th>
      <th class="num" style="{W["monto"]}">Monto</th><th style="{W["estado"]}">Estado</th></tr>
    </thead><tbody>{rows_html}</tbody></table>
    """


@router.get("/api/tarjas/bono-mensual/download-pdf")
async def download_tarjas_bono_mensual_pdf(
    mes: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    campo: str = Query(None),
):
    if not _MES_RE.match(mes):
        raise HTTPException(status_code=400, detail="mes must be YYYY-MM")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    fecha_inicio, fecha_termino = _mes_range(mes)
    try:
        with conn.cursor() as cur:
            body = _build_bono_mensual_html(
                cur, fecha_inicio, fecha_termino, empresa, contratista, campo, mes
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}
    .total-row td {{ background:#D6E4F0; font-weight:bold; }}
    </style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(html, export_filename(empresa or campo, contratista, mes, mes, "pdf"))


# ===========================================================================
# Hora ponderada 9h — Labor x CC pivot, hourly rate projected to a 9h day
# ===========================================================================

# Any daily cell above this amount is highlighted on screen, Excel and PDF.
HORA_PONDERADA_HIGHLIGHT_THRESHOLD = 30000

# This pivot has 4 fixed columns (Labor/CC/Nombre CC/Total) plus large currency values
# (can run into the millions), so it needs wider date columns than the
# 2-fixed-column pivots elsewhere in this file. Capped at roughly a full
# calendar month of working days (verified legible up to 23 date columns at
# the widths below); wider ranges are redirected to Excel instead of a PDF
# that would be uncomfortably cramped.
MAX_PIVOT_DATES_HORA_PONDERADA = 23


def _build_hora_ponderada_filters(
    fecha_inicio,
    fecha_termino,
    contratista=None,
    empresa=None,
    centro_costo=None,
    labor=None,
):
    filters = ["fecha::date BETWEEN %s AND %s", f"NOT {_TRACTORISTA_PAGOS_SQL}"]
    params: list = [fecha_inicio, fecha_termino]
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if centro_costo:
        filters.append("cuartel_cc = %s")
        params.append(centro_costo)
    if labor:
        filters.append("labor = %s")
        params.append(labor)
    return "WHERE " + " AND ".join(filters), params


def _cosecha_labor_selected(labor) -> bool:
    """Empty labor keeps harvest. Any other labor is a tarjas labor."""
    return not labor or fold_name(labor) == fold_name(COSECHA_LABOR)


def _cosecha_hora_ponderada_rows(
    cur, fecha_inicio, fecha_termino, contratista, empresa, centro_costo
):
    """Harvest cells for the 9h pivot. Hours are the 9h jornada, not a clock."""
    data = cosecha_payable(
        cur, fecha_inicio, fecha_termino, contratista or None, empresa or None
    )
    wanted = str(centro_costo).strip() if centro_costo else ""
    rows = []
    for cell in data.get("celdas") or []:
        code = str(cell.get("centro_costo") or "")
        if wanted and code != wanted:
            continue
        rows.append(
            {
                "labor": cell.get("labor") or COSECHA_LABOR,
                "centro_costo": code,
                "centro_costo_nombre": cell.get("cultivo") or "",
                "valor_odoo": cell.get("valor_odoo"),
                "fecha": cell.get("fecha"),
                "total_trabajado": cell.get("total_trabajado") or 0,
                "horas_trabajadas": cell.get("horas_trabajadas") or 0,
            }
        )
    return _apply_nombre_cc(rows, "centro_costo", "centro_costo_nombre")


def _collapse_hora_ponderada_rows(rows):
    """One row per Labor+CC+Fecha. Harvest and a tarja of the same name add up."""
    merged = {}
    order = []
    for row in rows:
        key = (
            row.get("labor") or "",
            str(row.get("centro_costo") or ""),
            row.get("fecha") or "",
        )
        if key not in merged:
            merged[key] = row
            order.append(key)
            continue
        dest = merged[key]
        dest["total_trabajado"] = float(dest.get("total_trabajado") or 0) + float(
            row.get("total_trabajado") or 0
        )
        dest["horas_trabajadas"] = float(dest.get("horas_trabajadas") or 0) + float(
            row.get("horas_trabajadas") or 0
        )
    return [merged[key] for key in order]


def _load_hora_ponderada_rows(
    cur, fecha_inicio, fecha_termino, contratista, empresa, centro_costo, labor
):
    where, params = _build_hora_ponderada_filters(
        fecha_inicio, fecha_termino, contratista, empresa, centro_costo, labor
    )
    rows = list(_query_hora_ponderada_rows(cur, where, params))
    if _cosecha_labor_selected(labor):
        rows.extend(
            _cosecha_hora_ponderada_rows(
                cur, fecha_inicio, fecha_termino, contratista, empresa, centro_costo
            )
        )
    rows.sort(
        key=lambda row: (
            (row.get("labor") or "").casefold(),
            str(row.get("centro_costo") or ""),
            row.get("fecha") or "",
        )
    )
    return _collapse_hora_ponderada_rows(rows)


def _query_hora_ponderada_rows(cur, where, params):
    """One row per Labor+CC+Fecha cell — same costo_hora formula as Detalle
    Operacional (_query_detalle_rows: SUM(total_labor)/SUM(horas_trabajadas)),
    aggregated at the pivot's own cell granularity (Labor+CC+Fecha) instead of
    trabajador level, since this report's rows are Labor -> CC, not workers."""
    cur.execute(
        f"""
        SELECT
            labor,
            cuartel_cc                               AS centro_costo,
            cc.cultivo                               AS centro_costo_nombre,
            cc.valor_odoo                            AS valor_odoo,
            fecha::date::text                        AS fecha,
            COALESCE(SUM(total_trabajado), 0)        AS total_trabajado,
            COALESCE(SUM(horas_trabajadas), 0)       AS horas_trabajadas
        FROM appsheet.tarjas_pagos
        LEFT JOIN appsheet.tarjas_cc cc
          ON cc.id_cc::text = tarjas_pagos.cuartel_cc::text
        {where}
        GROUP BY labor, cuartel_cc, cc.cultivo, cc.valor_odoo, fecha::date
        ORDER BY labor, cuartel_cc, fecha::date
    """,
        params,
    )
    return _apply_nombre_cc(
        _rows_to_dicts(cur), "centro_costo", "centro_costo_nombre"
    )


def _hora_ponderada_9h(total_trabajado, horas_trabajadas) -> int | None:
    """hora_ponderada_9h = ROUND(costo_hora * 9, 0), costo_hora = total/horas.
    Returns None (rendered as '-') when horas_trabajadas is 0/NULL for the
    aggregate being projected."""
    if not horas_trabajadas:
        return None
    return round(total_trabajado / horas_trabajadas * 9)


@router.get("/tarjas/hora-ponderada-9h", response_class=HTMLResponse)
async def tarjas_hora_ponderada_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_hora_ponderada.html")


@router.get("/api/tarjas/hora-ponderada-9h/filters")
async def get_tarjas_hora_ponderada_filters():
    """Distinct values for each filter dropdown (from tarjas_pagos directly)."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                f"WHERE contratista IS NOT NULL AND NOT {_TRACTORISTA_PAGOS_SQL} "
                f"ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]

            centros_costo = _fetch_cc_filter_options(
                cur, extra_sql=f"NOT {_TRACTORISTA_PAGOS_SQL}"
            )

            cur.execute(
                f"SELECT DISTINCT labor FROM appsheet.tarjas_pagos "
                f"WHERE labor IS NOT NULL AND NOT {_TRACTORISTA_PAGOS_SQL} "
                f"ORDER BY labor"
            )
            labores = [r[0] for r in cur.fetchall()]
            if not any(fold_name(item) == fold_name(COSECHA_LABOR) for item in labores):
                labores.append(COSECHA_LABOR)
                labores.sort(key=str.casefold)
            cosecha_names = contratistas_en_periodo(cur, "2000-01-01", "2100-12-31")
            contratistas = _merge_contratistas(contratistas, cosecha_names)
            cur.execute(
                """
                SELECT DISTINCT cc.id_cc::text, cc.cultivo, cc.valor_odoo
                FROM appsheet.cosecha_zuniga_cuarteles cu
                JOIN appsheet.tarjas_cc cc
                  ON cc.id_campo = 3
                 AND cc.id_cc::text = (regexp_match(cu."nombre_cuartel", '(\\d{3})'))[1]
                WHERE cu."nombre_cuartel" IS NOT NULL
                UNION
                SELECT DISTINCT cc.id_cc::text, cc.cultivo, cc.valor_odoo
                FROM appsheet.cosecha_app_cuarteles cu
                JOIN appsheet.tarjas_cc cc
                  ON cc.id_campo = CASE cu.id_campo
                       WHEN 'isla-de-maipo' THEN 2
                       WHEN 'talagante' THEN 1
                     END
                 AND cc.id_cc::text = (regexp_match(cu.nombre_cuartel, '(\\d{3})'))[1]
                WHERE cu.nombre_cuartel IS NOT NULL
                """
            )
            known_cc = {item["id"] for item in centros_costo}
            for code, cultivo, valor in cur.fetchall():
                if str(code) in known_cc:
                    continue
                centros_costo.append(
                    {"id": str(code), "label": _cc_filter_label(code, cultivo, valor)}
                )
            centros_costo.sort(key=lambda item: item["id"])
            empresas = _get_empresas(
                cur, "appsheet.tarjas_pagos", extra_where=f"NOT {_TRACTORISTA_PAGOS_SQL}"
            )
    finally:
        conn.close()

    return {
        "contratistas": contratistas,
        "empresas": empresas,
        "centros_costo": centros_costo,
        "labores": labores,
    }


@router.get("/api/tarjas/hora-ponderada-9h")
async def get_tarjas_hora_ponderada_data(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    labor: str = Query(None),
):
    """One row per Labor+CC+Fecha cell; the client pivots them into a
    Labor -> CC row grouping with one column per date."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            rows = _load_hora_ponderada_rows(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                centro_costo,
                labor,
            )
    finally:
        conn.close()

    return {"rows": rows, "count": len(rows)}


@router.get("/api/tarjas/hora-ponderada-9h/download-excel")
async def download_tarjas_hora_ponderada_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    labor: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            rows = _load_hora_ponderada_rows(
                cur,
                fecha_inicio,
                fecha_termino,
                contratista,
                empresa,
                centro_costo,
                labor,
            )
    finally:
        conn.close()

    # Pivot in Python: rows = Labor -> CC, columns = one per date, cell =
    # hora_ponderada_9h for that Labor+CC+Fecha combo (mirrors the per-date
    # pivot built in download_tarjas_contratista_excel).
    from collections import OrderedDict
    from openpyxl.utils import get_column_letter

    dates = sorted({r["fecha"] for r in rows})
    groups: "OrderedDict" = OrderedDict()
    grand_total = 0.0
    grand_horas = 0.0
    for r in rows:
        key = (r["labor"], r["centro_costo"])
        if key not in groups:
            groups[key] = {
                "total_trabajado": 0.0,
                "total_horas": 0.0,
                "by_date": {},
                "nombre": r.get("centro_costo_nombre"),
            }
        g = groups[key]
        total = float(r["total_trabajado"] or 0)
        horas = float(r["horas_trabajadas"] or 0)
        g["total_trabajado"] += total
        g["total_horas"] += horas
        g["by_date"][r["fecha"]] = (total, horas)
        grand_total += total
        grand_horas += horas

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Hora ponderada 9h"
    fixed_headers = ["Labor", "CC", "Nombre CC"]
    date_headers = [d[5:] for d in dates]  # MM-DD
    _apply_header(ws, fixed_headers + date_headers + ["Hora ponderada 9h"])

    fill_hdr, font_hdr, align_hdr = _excel_header_style()
    total_col_idx = len(fixed_headers) + len(dates) + 1
    ws.cell(1, total_col_idx).fill = fill_hdr
    ws.cell(1, total_col_idx).font = font_hdr
    ws.cell(1, total_col_idx).alignment = align_hdr

    money = "#,##0"
    highlight_fill = PatternFill("solid", fgColor="FFEDD5")
    highlight_font = Font(bold=True, color="C2410C")
    for i, ((labor_, cc), g) in enumerate(groups.items(), 2):
        ws.cell(i, 1, labor_)
        ws.cell(i, 2, cc)
        ws.cell(i, 3, g.get("nombre") or "—")
        for j, d in enumerate(dates, 4):
            cell = g["by_date"].get(d)
            if cell:
                val = _hora_ponderada_9h(*cell)
                if val is not None:
                    dc = ws.cell(i, j, val)
                    dc.number_format = money
                    if val > HORA_PONDERADA_HIGHLIGHT_THRESHOLD:
                        dc.fill = highlight_fill
                        dc.font = highlight_font
        row_total = _hora_ponderada_9h(g["total_trabajado"], g["total_horas"])
        tc = ws.cell(i, total_col_idx, row_total)
        if row_total is not None:
            tc.number_format = money
        tc.font = Font(bold=True)

    # Footer: blended hora_ponderada_9h across ALL Labor+CC rows — NOT a sum
    # of the per-row projected values (see spec Decisions: summing an
    # hourly-rate projection across independent Labor/CC rows is not
    # economically meaningful; instead the same formula is recomputed over
    # the grand totals, same approach as the "Costo/hr" column elsewhere).
    footer_row = len(groups) + 2
    fill = PatternFill("solid", fgColor="D6E4F0")
    tcell = ws.cell(footer_row, 1, "Hora ponderada 9h global")
    tcell.font = Font(bold=True)
    for col in range(1, total_col_idx + 1):
        ws.cell(footer_row, col).fill = fill
    footer_val = _hora_ponderada_9h(grand_total, grand_horas)
    fcell = ws.cell(footer_row, total_col_idx, footer_val)
    fcell.font = Font(bold=True)
    if footer_val is not None:
        fcell.number_format = money

    fixed_widths = [28, 12, 28]
    date_widths = [10] * len(dates)
    for idx, w in enumerate(fixed_widths + date_widths + [18], start=1):
        ws.column_dimensions[get_column_letter(idx)].width = w

    return _excel_response(
        wb, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx")
    )


def _build_hora_ponderada_html(
    cur,
    fecha_inicio: str,
    fecha_termino: str,
    contratista: str | None = None,
    empresa: str | None = None,
    centro_costo: str | None = None,
    labor: str | None = None,
) -> str:
    """Shared by the standalone PDF endpoint and the bulk /reportes PDF
    (issue #116) — a single source of truth so both stay identical."""
    rows = _load_hora_ponderada_rows(
        cur, fecha_inicio, fecha_termino, contratista, empresa, centro_costo, labor
    )

    # Same per-date pivot as download_tarjas_hora_ponderada_excel — one
    # column per date, matching what the on-screen pivot table shows.
    from collections import OrderedDict

    dates = sorted({r["fecha"] for r in rows})
    _check_pivot_date_range(
        dates, "Hora ponderada 9h", MAX_PIVOT_DATES_HORA_PONDERADA
    )
    groups: "OrderedDict" = OrderedDict()
    grand_total = 0.0
    grand_horas = 0.0
    for r in rows:
        key = (r["labor"], r["centro_costo"])
        if key not in groups:
            groups[key] = {
                "total_trabajado": 0.0,
                "total_horas": 0.0,
                "by_date": {},
                "nombre": r.get("centro_costo_nombre"),
            }
        g = groups[key]
        total = float(r["total_trabajado"] or 0)
        horas = float(r["horas_trabajadas"] or 0)
        g["total_trabajado"] += total
        g["total_horas"] += horas
        g["by_date"][r["fecha"]] = (total, horas)
        grand_total += total
        grand_horas += horas

    # date_pct wider than the default (5 vs 3.5): this pivot's cells hold
    # money values up to 7 digits ($X.XXX.XXX), unlike the smaller hour/count
    # values in other pivots — narrower columns risk reproducing #108's
    # column-overlap bug.
    w = _pivot_col_widths(
        {"labor": 11, "cc": 6, "nombre_cc": 12, "total": 11},
        len(dates),
        date_pct=5.0,
    )
    date_headers = "".join(
        f'<th class="num" style="{w["date"]}">'
        f'{datetime.date.fromisoformat(d).strftime("%d/%m")}</th>'
        for d in dates
    )

    # Daily cells above HORA_PONDERADA_HIGHLIGHT_THRESHOLD get a highlighted
    # style, matching the on-screen pivot and the Excel export.
    _HIGHLIGHT_STYLE = "background:#ffedd5;color:#c2410c;font-weight:bold;"

    def cell_html(cell, style):
        v = _hora_ponderada_9h(*cell) if cell else None
        text = _fmt_clp(v) if v is not None else "-"
        cell_style = style + ";"
        if v is not None and v > HORA_PONDERADA_HIGHLIGHT_THRESHOLD:
            cell_style += _HIGHLIGHT_STYLE
        return f'<td class="num" style="{cell_style}">{text}</td>'

    rows_html = ""
    prev_labor = None
    for (labor_, cc), g in groups.items():
        labor_ = labor_ or ""
        is_new_labor = labor_ != prev_labor
        row_cls = "worker-first" if is_new_labor else ""
        labor_cell = labor_ if is_new_labor else ""
        prev_labor = labor_
        date_cells = "".join(
            cell_html(g["by_date"].get(d), w["date"]) for d in dates
        )
        row_total = _hora_ponderada_9h(g["total_trabajado"], g["total_horas"])
        rows_html += (
            f"<tr class='{row_cls}'>"
            f"<td style='{w['labor']}'>{_escape_html(labor_cell)}</td>"
            f"<td style='{w['cc']}'>{_escape_html(cc or '')}</td>"
            f"<td style='{w['nombre_cc']}'>{_escape_html(g.get('nombre') or '—')}</td>"
            f"{date_cells}"
            f"<td class='total' style='{w['total']}'>"
            f"{_fmt_clp(row_total) if row_total is not None else '-'}</td></tr>"
        )

    # Footer: same blended-rate approach as the Excel export (see Decisions).
    # Every cell here must carry the same inline width style as the rest of
    # the table's cells (w[...]) — xhtml2pdf's table-layout:fixed column-width
    # computation breaks for the WHOLE table (columns overlap/bleed into each
    # other) if even one row's cells omit it, which was the root cause of the
    # "everything overlaps" PDF bug.
    footer_val = _hora_ponderada_9h(grand_total, grand_horas)
    rows_html += (
        f"<tr class='total-row'><td style='{w['labor']}'><b>Hora ponderada 9h global</b></td>"
        f"<td style='{w['cc']}'></td>"
        f"<td style='{w['nombre_cc']}'></td>"
        + f'<td class="num" style="{w["date"]}"></td>' * len(dates)
        + f"<td class='total' style='{w['total']}'><b>"
        f"{_fmt_clp(footer_val) if footer_val is not None else '-'}</b></td></tr>"
    )

    header = _pdf_header(
        _pdf_title("Hora Ponderada 9h", contratista),
        fecha_inicio,
        fecha_termino,
        {
            "Empresa": empresa,
            "Contratista": contratista,
            "CC": centro_costo,
            "Labor": labor,
        },
    )
    return f"""
    {header}
    <p class="pdf-note">Cosecha no registra horas: cada persona y día cuenta como jornada de 9 horas, y la celda es el pago promedio de esa jornada.</p>
    <table class="pivot-wide" style="{w['table']}"><thead>
      <tr>
        <th style="{w['labor']}">Labor</th>
        <th style="{w['cc']}">CC</th>
        <th style="{w['nombre_cc']}">Nombre CC</th>
        {date_headers}
        <th class="num" style="{w['total']}">Hora ponderada 9h</th>
      </tr>
    </thead><tbody>{rows_html}</tbody></table>
    """


@router.get("/api/tarjas/hora-ponderada-9h/download-pdf")
async def download_tarjas_hora_ponderada_pdf(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    contratista: str = Query(None),
    empresa: str = Query(None),
    centro_costo: str = Query(None),
    labor: str = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        with conn.cursor() as cur:
            body = _build_hora_ponderada_html(
                cur, fecha_inicio, fecha_termino, contratista, empresa, centro_costo, labor
            )
    finally:
        conn.close()
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>{_PDF_CSS}
    .total-row td {{ background:#D6E4F0; font-weight:bold; }}
    </style></head><body>
    {body}
    </body></html>"""
    return _render_pdf(
        html, export_filename(empresa, contratista, fecha_inicio, fecha_termino, "pdf")
    )


# ===========================================================================
# Notas de crédito — contractor payment report (moved from despacho)
# ===========================================================================


@router.get("/tarjas/notas", response_class=HTMLResponse)
async def tarjas_notas_page(request: Request):
    return _templates.TemplateResponse(request, "despacho_notas.html")


@router.get("/api/tarjas/notas/filters")
async def get_tarjas_notas_filters():
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT nombre_campo FROM appsheet.tarjas_pagos "
                "WHERE nombre_campo IS NOT NULL AND estado = 'Aprobado' "
                f"AND {not_tractorista_sql()} ORDER BY nombre_campo"
            )
            campos = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                "WHERE contratista IS NOT NULL AND estado = 'Aprobado' "
                f"AND {not_tractorista_sql()} "
                "ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    return {"campos": campos, "contratistas": contratistas}


def _query_notas_lines(cur, where, params):
    """Nota de crédito lines billed as Costo Empresa (same as OC / Detalle)."""
    cur.execute(
        f"""
        SELECT
            tipo_pago,
            cuartel_cc AS cc,
            cc.cultivo AS nombre_cc,
            cc.valor_odoo AS valor_odoo,
            labor,
            COUNT(*) AS jornadas,
            COALESCE(SUM(total_trabajado), 0) AS total_trabajado
        FROM appsheet.tarjas_pagos
        LEFT JOIN appsheet.tarjas_cc cc
          ON cc.id_cc::text = tarjas_pagos.cuartel_cc::text
        {where}
        GROUP BY tipo_pago, cuartel_cc, cc.cultivo, cc.valor_odoo, labor
        ORDER BY
            CASE WHEN LOWER(TRIM(tipo_pago)) IN ('a trato','trato') THEN 0 ELSE 1 END,
            cuartel_cc, labor
        """,
        params,
    )
    rows = _apply_nombre_cc(_rows_to_dicts(cur), "cc", "nombre_cc")
    for r in rows:
        emp = float(total_empresa(r.get("tipo_pago"), r.get("total_trabajado")))
        jornadas = float(r.get("jornadas") or 0)
        r["total_pagar"] = emp
        r["total_unitario"] = round(emp / jornadas, 0) if jornadas else None
    return rows


def _cosecha_notas_rows(cur, fecha_inicio, fecha_termino, contratista, campo):
    """Harvest lines for the credit note, priced as Costo Empresa.

    The bar sends the legal name. The scan may only store the short name.
    Same lines as the purchase order.
    """
    from .purchase_orders_controller import cosecha_odoo_lines

    rows = []
    for line in cosecha_odoo_lines(
        cur, contratista, campo or None, fecha_inicio, fecha_termino
    ):
        if not line.get("total"):
            continue
        rows.append(
            {
                "tipo_pago": line.get("tipo_pago") or "trato",
                "cc": line.get("cc") or "",
                "nombre_cc": line.get("cultivo") or line.get("Nombre CC") or "",
                "valor_odoo": None,
                "labor": line.get("labor") or COSECHA_LABOR,
                "jornadas": line.get("jornadas"),
                "total_trabajado": line.get("total_trabajado") or 0,
                "total_pagar": float(line.get("total") or 0),
                "total_unitario": line.get("total_unitario"),
            }
        )
    return rows


def _load_notas(cur, fecha_inicio, fecha_termino, contratista, campo):
    """Credit-note lines and the farm label. Harvest days are included."""
    filters = [
        "fecha::date BETWEEN %s AND %s",
        "contratista = %s",
        "estado = 'Aprobado'",
        not_tractorista_sql(),
    ]
    params: list = [fecha_inicio, fecha_termino, contratista]
    if campo:
        filters.append("nombre_campo = %s")
        params.append(campo)
    where = "WHERE " + " AND ".join(filters)
    rows = _query_notas_lines(cur, where, params)
    cur.execute(
        f"""
        SELECT DISTINCT nombre_campo
        FROM appsheet.tarjas_pagos
        {where}
        AND nombre_campo IS NOT NULL
        ORDER BY nombre_campo
        """,
        params,
    )
    campos = [r[0] for r in cur.fetchall() if r[0]]
    nombre_campo = (
        campo
        or (campos[0] if len(campos) == 1 else " / ".join(campos) if campos else "")
    )
    rows.extend(
        _cosecha_notas_rows(cur, fecha_inicio, fecha_termino, contratista, campo)
    )
    return rows, nombre_campo


@router.get("/api/tarjas/notas")
async def get_tarjas_notas(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    campo: str = Query(None),
    contratista: str = Query(...),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            rows, nombre_campo = _load_notas(
                cur, fecha_inicio, fecha_termino, contratista, campo
            )
    finally:
        conn.close()

    total_trato = sum(
        r["total_pagar"]
        for r in rows
        if r["tipo_pago"] and r["tipo_pago"].lower().strip() in ("a trato", "trato")
    )
    total_aldia = sum(
        r["total_pagar"]
        for r in rows
        if r["tipo_pago"] and r["tipo_pago"].lower().strip() not in ("a trato", "trato")
    )
    total_general = total_trato + total_aldia

    return {
        "nombre_campo": nombre_campo,
        "contratista": contratista,
        "fecha_inicio": fecha_inicio,
        "fecha_termino": fecha_termino,
        "total_trato": total_trato,
        "total_aldia": total_aldia,
        "total_general": total_general,
        "rows": rows,
        "count": len(rows),
    }


@router.get("/api/tarjas/notas/odoo-export")
async def export_tarjas_notas_odoo(
    contratista: str = Query(...),
    campo: str = Query(...),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    nc_total: int = Query(
        None, description="Monto total NC para redistribución proporcional"
    ),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    # Auto-sync unmapped labores (same as purchase orders export)
    from .purchase_orders_controller import (
        _sync_labores,
        cosecha_odoo_lines,
        costo_empresa_odoo_lines,
        group_odoo_export_rows,
    )

    try:
        _sync_labores(conn, fecha_inicio, fecha_termino, contratista, campo)
    except Exception as exc:
        logger.warning(f"Labor auto-sync failed (non-fatal): {exc}")

    try:
        with conn.cursor() as cur:
            priced = costo_empresa_odoo_lines(
                cur, contratista, campo, fecha_inicio, fecha_termino
            )
            priced.extend(
                cosecha_odoo_lines(
                    cur, contratista, campo, fecha_inicio, fecha_termino
                )
            )
            rows, excluded_amount = group_odoo_export_rows(priced)
    finally:
        conn.close()

    # If nc_total provided, scale price_unit proportionally
    if nc_total and nc_total > 0 and rows:
        original_total = sum(
            float(qty or 0) * float(price or 0) for _, _, qty, _, price in rows
        )
        scale = nc_total / original_total if original_total else 1.0
        rows = [
            (
                partner,
                product,
                qty,
                analytic,
                round(float(price) * scale, 2) if price is not None else None,
            )
            for partner, product, qty, analytic, price in rows
        ]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Hoja1"

    headers = [
        "partner_id",
        "order_line/product_id",
        "order_line/product_qty",
        "order_line/analytic_distribution",
        "order_line/price_unit",
    ]
    ws.append(headers)

    for i, (partner_id, product_id, qty, analytic, price) in enumerate(rows):
        ws.append(
            [
                partner_id if i == 0 else None,
                product_id,
                float(qty) if qty is not None else None,
                analytic,
                float(price) if price is not None else None,
            ]
        )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = export_filename(campo, contratista, fecha_inicio, fecha_termino, "xlsx")
    response_headers = {
        "Content-Disposition": content_disposition(filename),
        "Access-Control-Expose-Headers": "X-Excluded-Amount",
    }
    if excluded_amount > 0:
        response_headers["X-Excluded-Amount"] = str(int(excluded_amount))

    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=response_headers,
    )


# ---------------------------------------------------------------------------
# Tractorista Odoo purchase order page + export
# GET /tarjas/odoo/tractorista  → HTML page (Orden de compra tractorista)
# GET /odoo/tarjas-tractorista  → redirect to /tarjas/odoo/tractorista
# GET /api/tarjas/tractorista/filters  → filter dropdowns
# GET /api/tarjas/tractorista/odoo-export  → Excel download
# ---------------------------------------------------------------------------


@router.get("/tarjas/odoo/tractorista", response_class=HTMLResponse)
async def odoo_tarjas_tractorista_page(request: Request):
    return _templates.TemplateResponse(request, "purchase_orders_tractorista.html")


@router.get("/odoo/tarjas-tractorista")
async def odoo_tarjas_tractorista_legacy(request: Request):
    query = request.url.query
    target = "/tarjas/odoo/tractorista"
    return RedirectResponse(url=f"{target}?{query}" if query else target, status_code=302)


@router.get("/api/tarjas/tractorista/filters")
async def get_tarjas_tractorista_filters():
    """Filter options for the Odoo tractorista purchase order page."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                "WHERE LOWER(TRIM(tipo_pago)) = 'tractorista' "
                "AND contratista IS NOT NULL ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]

            cur.execute(
                "SELECT DISTINCT nombre_campo FROM appsheet.tarjas_pagos "
                "WHERE LOWER(TRIM(tipo_pago)) = 'tractorista' "
                "AND nombre_campo IS NOT NULL ORDER BY nombre_campo"
            )
            campos = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    return {"contratistas": contratistas, "campos": campos}


@router.get("/api/tarjas/tractorista/export-preview")
async def get_tarjas_tractorista_export_preview(
    contratista: str = Query(...),
    campo: str = Query(...),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
):
    """Preview Odoo export rows for tractoristas: ok (mapped) vs excluded (sin mapeo / sin CC)."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    "order_line/product_id"             AS product_id,
                    "order_line/product_qty"            AS qty,
                    "order_line/analytic_distribution"  AS analytic,
                    "order_line/price_unit"             AS price_unit,
                    fecha::text                         AS fecha,
                    "Lineas del pedido/Código de Distribución Analítica/Código"::text AS cc,
                    "Lineas del pedido/Producto/Nombre" AS labor
                FROM appsheet.tarjas_reporte_odoo_tractorista
                WHERE "Vendedor"   = %s
                  AND nombre_campo = %s
                  AND fecha BETWEEN %s AND %s
                ORDER BY "order_line/product_id", fecha
                """,
                (contratista, campo, fecha_inicio, fecha_termino),
            )
            all_rows = cur.fetchall()
            net_where = (
                "WHERE fecha::date BETWEEN %s AND %s AND "
                + _TRACTORISTA_PAGOS_SQL
                + " AND contratista = %s AND nombre_campo = %s"
            )
            source = _tractorista_neto_source(net_where)
            cur.execute(
                f"""
                SELECT fecha::date::text, cuartel_cc::text, labor, SUM(monto)
                FROM {source} n
                GROUP BY fecha::date, cuartel_cc, labor
                """,
                (fecha_inicio, fecha_termino, contratista, campo),
            )
            net_by_line = {
                (fecha, cc, labor): float(monto or 0)
                for fecha, cc, labor, monto in cur.fetchall()
            }
    finally:
        conn.close()

    # product_id viene de tarjas_labores (labor='TRACTORISTA') — configurable sin tocar código
    try:
        conn2 = get_connection()
        with conn2.cursor() as cur2:
            cur2.execute(
                "SELECT codigo_labor FROM appsheet.tarjas_labores WHERE labor = 'TRACTORISTA' LIMIT 1"
            )
            r = cur2.fetchone()
            product_id_tractorista = r[0] if r else "ARRIET-002"
        conn2.close()
    except Exception:
        product_id_tractorista = "ARRIET-002"

    ok_rows, excl_rows = [], []
    for _product_id, qty, analytic, price_unit, fecha, cc, labor in all_rows:
        qty_f = float(qty or 0)
        net = net_by_line.get((str(fecha), str(cc) if cc is not None else None, labor))
        if net is not None and qty_f:
            price_f = round(net / qty_f, 2)
            total = net
        else:
            price_f = float(price_unit or 0)
            total = round(qty_f * price_f, 0)
        row = {
            "product_id": product_id_tractorista,
            "qty": qty_f,
            "analytic_distribution": analytic or "–",
            "price_unit": price_f,
            "total": total,
        }
        missing_cc = not analytic or '"": ' in (analytic or "")
        if missing_cc:
            row["reason"] = "Sin CC mapeado"
            excl_rows.append(row)
        else:
            ok_rows.append(row)

    return {
        "rows": ok_rows,
        "excluded": excl_rows,
        "contratista": contratista,
        "campo": campo,
        "fecha_inicio": fecha_inicio,
        "fecha_termino": fecha_termino,
    }


@router.get("/api/tarjas/tractorista/preview")
async def get_tarjas_tractorista_preview(
    contratista: str = Query(...),
    campo: str = Query(...),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
):
    """Preview rows from tarjas_reporte_odoo_tractorista for the given filters."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    t.fecha::text                                                  AS fecha,
                    t."Lineas del pedido/Código de Distribución Analítica/Código" AS cc,
                    cc.cultivo                                                     AS nombre_cc,
                    cc.valor_odoo                                                  AS valor_odoo,
                    t."Lineas del pedido/Producto/Nombre"                         AS labor,
                    SUM(t."order_line/product_qty")                               AS horas,
                    CASE WHEN SUM(t."order_line/product_qty") > 0
                         THEN ROUND(
                             SUM(t."order_line/product_qty" * t."order_line/price_unit")
                             / SUM(t."order_line/product_qty"), 2)
                         ELSE NULL END                                          AS precio_hora,
                    COALESCE(MAX(t."order_line/product_id"), '(sin mapeo)')       AS product_id
                FROM appsheet.tarjas_reporte_odoo_tractorista t
                LEFT JOIN appsheet.tarjas_cc cc
                  ON cc.id_cc::text = t."Lineas del pedido/Código de Distribución Analítica/Código"::text
                WHERE t."Vendedor"   = %s
                  AND t.nombre_campo = %s
                  AND t.fecha BETWEEN %s AND %s
                GROUP BY
                    t.fecha,
                    t."Lineas del pedido/Código de Distribución Analítica/Código",
                    cc.cultivo,
                    cc.valor_odoo,
                    t."Lineas del pedido/Producto/Nombre"
                ORDER BY t."Lineas del pedido/Código de Distribución Analítica/Código",
                         t.fecha, t."Lineas del pedido/Producto/Nombre"
                """,
                (contratista, campo, fecha_inicio, fecha_termino),
            )
            rows = cur.fetchall()
            net_where = (
                "WHERE fecha::date BETWEEN %s AND %s AND "
                + _TRACTORISTA_PAGOS_SQL
                + " AND contratista = %s AND nombre_campo = %s"
            )
            source = _tractorista_neto_source(net_where)
            cur.execute(
                f"""
                SELECT fecha::date::text,
                       cuartel_cc::text,
                       labor,
                       SUM(monto) AS monto,
                       SUM(monto_bruto) AS monto_bruto,
                       BOOL_OR(con_descuento) AS con_descuento
                FROM {source} n
                GROUP BY fecha::date, cuartel_cc, labor
                """,
                (fecha_inicio, fecha_termino, contratista, campo),
            )
            net_by_line = {
                (fecha, cc, labor): (float(monto or 0), bool(flag), float(bruto or 0))
                for fecha, cc, labor, monto, bruto, flag in cur.fetchall()
            }
    finally:
        conn.close()

    mapped = []
    total_horas = 0.0
    total_monto = 0.0
    for r in rows:
        horas = float(r[5]) if r[5] is not None else None
        net = net_by_line.get((str(r[0]), str(r[1]) if r[1] is not None else None, r[4]))
        if net is not None:
            total = net[0]
            flagged = net[1]
            subtotal = net[2]
            precio = round(total / horas, 2) if horas else None
        else:
            precio = float(r[6]) if r[6] is not None else None
            total = (float(r[5] or 0) * float(r[6] or 0)) if r[6] is not None else None
            subtotal = total
            flagged = False
        total_horas += float(r[5] or 0)
        total_monto += float(total or 0)
        mapped.append(
            {
                "fecha": r[0],
                "cc": r[1],
                "nombre_cc": _nombre_cc_label(r[1], r[2], r[3]),
                "labor": r[4],
                "horas": horas,
                "precio_hora": precio,
                "subtotal": subtotal,
                "total": total,
                "con_descuento": flagged and bool(total),
                "product_id": r[7],
            }
        )

    return {
        "rows": mapped,
        "total_horas": total_horas,
        "total_monto": total_monto,
        "contratista": contratista,
        "campo": campo,
        "fecha_inicio": fecha_inicio,
        "fecha_termino": fecha_termino,
    }


@router.get("/api/tarjas/tractorista/odoo-export")
async def export_tarjas_tractorista_odoo(
    contratista: str = Query(...),
    campo: str = Query(...),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT codigo_labor FROM appsheet.tarjas_labores WHERE labor = 'TRACTORISTA' LIMIT 1"
            )
            row = cur.fetchone()
            product_id_tractorista = row[0] if row else "ARRIET-002"

            cur.execute(
                """
                SELECT
                    "partner_id",
                    SUM("order_line/product_qty")               AS qty,
                    "order_line/analytic_distribution",
                    CASE WHEN SUM("order_line/product_qty") > 0
                         THEN ROUND(
                             SUM("order_line/product_qty" * "order_line/price_unit")
                             / SUM("order_line/product_qty"), 2)
                         ELSE NULL END                          AS price_unit
                FROM appsheet.tarjas_reporte_odoo_tractorista
                WHERE "Vendedor"   = %s
                  AND nombre_campo = %s
                  AND fecha BETWEEN %s AND %s
                  AND "order_line/analytic_distribution" IS NOT NULL
                  AND "order_line/analytic_distribution" NOT LIKE '%%"": %%'
                GROUP BY
                    "partner_id",
                    "order_line/analytic_distribution"
                ORDER BY "order_line/analytic_distribution"
                """,
                (contratista, campo, fecha_inicio, fecha_termino),
            )
            rows = cur.fetchall()
            net_where = (
                "WHERE fecha::date BETWEEN %s AND %s AND "
                + _TRACTORISTA_PAGOS_SQL
                + " AND contratista = %s AND nombre_campo = %s"
            )
            source = _tractorista_neto_source(net_where)
            cur.execute(
                f"""
                SELECT
                    (SELECT jsonb_object_agg(k, ROUND(v::numeric, 2))
                     FROM jsonb_each_text(cc.valor_odoo) AS t(k, v)
                     WHERE v IS NOT NULL AND v != '')::text AS analytic,
                    SUM(n.monto) AS net
                FROM {source} n
                JOIN appsheet.tarjas_cc cc
                  ON cc.id_cc::text = n.cuartel_cc::text
                GROUP BY 1
                """,
                (fecha_inicio, fecha_termino, contratista, campo),
            )
            net_by_analytic = {
                analytic: float(net or 0)
                for analytic, net in cur.fetchall()
                if analytic
            }
    finally:
        conn.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Hoja1"

    headers = [
        "partner_id",
        "order_line/product_id",
        "order_line/product_qty",
        "order_line/analytic_distribution",
        "order_line/price_unit",
    ]
    ws.append(headers)

    for i, (partner_id, qty, analytic, price) in enumerate(rows):
        qty_f = float(qty) if qty is not None else None
        price_f = float(price) if price is not None else None
        net = net_by_analytic.get(analytic)
        if net is not None and qty_f:
            price_f = round(net / qty_f, 2)
        ws.append(
            [
                partner_id if i == 0 else None,
                product_id_tractorista,
                qty_f,
                analytic,
                price_f,
            ]
        )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = export_filename(campo, contratista, fecha_inicio, fecha_termino, "xlsx")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition(filename)},
    )


def _fetch_tractorista_pivot_rows(
    conn,
    contratista: str,
    campo: str,
    fecha_inicio: str,
    fecha_termino: str,
    cc: str | None = None,
) -> list[dict]:
    """Raw (fecha, trabajador, labor, monto) rows behind every 'por operador'
    view of the tractorista purchase order — shared by the Excel download,
    the on-screen JSON preview, and the PDF pivot section, so the three never
    drift apart. `cc` optionally scopes it to a single centro de costo, to
    match a CC-filtered PDF."""
    filters = [
        "fecha::date BETWEEN %s AND %s",
        _TRACTORISTA_PAGOS_SQL,
        "contratista = %s",
        "nombre_campo = %s",
    ]
    params: list = [fecha_inicio, fecha_termino, contratista, campo]
    if cc:
        filters.append("cuartel_cc = %s")
        params.append(cc)
    where = "WHERE " + " AND ".join(filters)
    source = _tractorista_neto_source(where)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                fecha::date::text AS fecha,
                trabajador,
                labor,
                SUM(monto) AS monto,
                SUM(monto_bruto) AS monto_bruto,
                BOOL_OR(con_descuento) AS con_descuento
            FROM {source} n
            GROUP BY fecha::date, trabajador, labor
            ORDER BY fecha::date, trabajador, labor
            """,
            params,
        )
        return _rows_to_dicts(cur)


def _build_tractorista_pivot(rows: list[dict]) -> dict:
    """Pivot (fecha, trabajador, labor, monto) rows into fecha x
    "trabajador — labor", with row/column/grand totals. Dates stay as
    ISO strings (YYYY-MM-DD) — callers format for display."""

    def _col(r: dict) -> str:
        return f'{r["trabajador"] or "(sin nombre)"} — {r["labor"] or ""}'

    dates = sorted({r["fecha"] for r in rows})
    columns = sorted({_col(r) for r in rows})
    matrix = {d: {c: 0.0 for c in columns} for d in dates}
    descuento = {d: {c: False for c in columns} for d in dates}
    date_subtotal = {d: 0.0 for d in dates}
    for r in rows:
        col = _col(r)
        amount = float(r["monto"] or 0)
        gross = r.get("monto_bruto")
        if gross is None:
            gross = amount
        matrix[r["fecha"]][col] += amount
        date_subtotal[r["fecha"]] += float(gross or 0)
        if r.get("con_descuento") and amount:
            descuento[r["fecha"]][col] = True
    col_totals = {c: sum(matrix[d][c] for d in dates) for c in columns}
    date_totals = {d: sum(matrix[d].values()) for d in dates}
    grand_total = sum(col_totals.values())
    return {
        "dates": dates,
        "columns": columns,
        "matrix": matrix,
        "descuento": descuento,
        "col_totals": col_totals,
        "date_totals": date_totals,
        "date_subtotal": date_subtotal,
        "subtotal_total": sum(date_subtotal.values()),
        "grand_total": grand_total,
    }


@router.get("/api/tarjas/tractorista/pivot-preview")
async def preview_tarjas_tractorista_pivot(
    contratista: str = Query(...),
    campo: str = Query(...),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
):
    """JSON pivot (fecha x operador — labor) for the on-screen table rendered
    below the CC sections in the tractorista purchase order screen."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")
    try:
        rows = _fetch_tractorista_pivot_rows(conn, contratista, campo, fecha_inicio, fecha_termino)
    finally:
        conn.close()
    return _build_tractorista_pivot(rows)


@router.get("/api/tarjas/tractorista/pivot-excel")
async def pivot_tarjas_tractorista_excel(
    contratista: str = Query(...),
    campo: str = Query(...),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
):
    """Excel pivot: filas=fecha, columnas=trabajador — labor, valores=total_tractor."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")

    try:
        rows = _fetch_tractorista_pivot_rows(conn, contratista, campo, fecha_inicio, fecha_termino)
    finally:
        conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail="Sin datos para los filtros seleccionados")

    pivot = _build_tractorista_pivot(rows)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Por Operador"

    from openpyxl.styles import Font, PatternFill, Alignment
    header_fill = PatternFill("solid", fgColor="1E3A5F")
    total_fill  = PatternFill("solid", fgColor="E0E7FF")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    bold_font   = Font(bold=True)

    all_columns = pivot["columns"] + ["Subtotal", _excel_total_header()]

    # Header row
    ws.cell(1, 1, "Fecha").font = header_font
    ws.cell(1, 1).fill = header_fill
    ws.cell(1, 1).alignment = Alignment(horizontal="center")
    for col_idx, col_name in enumerate(all_columns, start=2):
        cell = ws.cell(1, col_idx, col_name)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        ws.column_dimensions[cell.column_letter].width = 22
    ws.row_dimensions[1].height = 36
    ws.column_dimensions[openpyxl.utils.get_column_letter(len(all_columns) + 1)].width = 28

    ws.column_dimensions["A"].width = 14
    ws.row_dimensions[1].height = 40

    # Data rows
    row_idx = 2
    for fecha in pivot["dates"]:
        fecha_fmt = datetime.date.fromisoformat(fecha).strftime("%d/%m/%Y")
        ws.cell(row_idx, 1, fecha_fmt)
        for col_idx, col_name in enumerate(pivot["columns"], start=2):
            value = int(pivot["matrix"][fecha][col_name])
            cell = ws.cell(row_idx, col_idx, value)
            cell.number_format = '$#,##0'
            cell.alignment = Alignment(horizontal="right")
        sub_cell = ws.cell(
            row_idx, len(pivot["columns"]) + 2, int(round(pivot["date_subtotal"][fecha]))
        )
        sub_cell.number_format = '$#,##0'
        sub_cell.alignment = Alignment(horizontal="right")
        sub_cell.fill = total_fill
        sub_cell.font = bold_font
        total_cell = ws.cell(row_idx, len(all_columns) + 1, int(pivot["date_totals"][fecha]))
        total_cell.number_format = '$#,##0'
        total_cell.alignment = Alignment(horizontal="right")
        total_cell.fill = total_fill
        total_cell.font = bold_font
        row_idx += 1

    # Totals row
    suma = ws.cell(row_idx, 1, _excel_suma_label())
    suma.font = bold_font
    suma.alignment = Alignment(vertical="center", wrap_text=True)
    suma.fill = total_fill
    for col_idx, col_name in enumerate(pivot["columns"], start=2):
        cell = ws.cell(row_idx, col_idx, int(pivot["col_totals"][col_name]))
        cell.number_format = '$#,##0'
        cell.alignment = Alignment(horizontal="right")
        cell.fill = total_fill
        cell.font = bold_font
    sub_grand = ws.cell(
        row_idx, len(pivot["columns"]) + 2, int(round(pivot.get("subtotal_total") or 0))
    )
    sub_grand.number_format = '$#,##0'
    sub_grand.alignment = Alignment(horizontal="right")
    sub_grand.fill = total_fill
    sub_grand.font = bold_font
    grand_cell = ws.cell(row_idx, len(all_columns) + 1, int(pivot["grand_total"]))
    grand_cell.number_format = '$#,##0'
    grand_cell.alignment = Alignment(horizontal="right")
    grand_cell.fill = total_fill
    grand_cell.font = bold_font

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = export_filename(campo, contratista, fecha_inicio, fecha_termino, "xlsx")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition(filename)},
    )


# Operator names are the pivot columns. The date-column helper gives each
# one 3.5% of the page, which is narrower than a single word, so xhtml2pdf
# stacks the header one or two letters per line. A column has to stay wide
# enough for a name; extra operators go on another table.
_OPERATOR_PIVOT_FECHA_PCT = 10.0
_OPERATOR_PIVOT_SUBTOTAL_PCT = 9.0
_OPERATOR_PIVOT_TOTAL_PCT = 9.0
_OPERATOR_PIVOT_MIN_COL_PCT = 12.0


def _tractorista_oc_money_html(fmt, amount, _flagged, style: str) -> str:
    """One purchase-order amount. The 10% lives in Subtotal / Total."""
    value = float(amount or 0)
    return f'<td class="num" style="{style}">{fmt(value)}</td>'


def _operator_pivot_header(column: str) -> str:
    """One word per line, so a surname stays whole inside the column."""
    name, sep, labor = column.partition(" — ")
    lines = name.split()
    if sep:
        lines.extend(labor.split())
    return "<br>".join(_escape_html(part) for part in lines)


def _operator_pivot_column_groups(columns: list[str]) -> list[list[str]]:
    remaining = (
        100.0
        - _OPERATOR_PIVOT_FECHA_PCT
        - _OPERATOR_PIVOT_SUBTOTAL_PCT
        - _OPERATOR_PIVOT_TOTAL_PCT
    )
    per_table = max(1, int(remaining // _OPERATOR_PIVOT_MIN_COL_PCT))
    if not columns:
        return []
    return [columns[i:i + per_table] for i in range(0, len(columns), per_table)]


def _operator_pivot_widths(n_columns: int) -> dict[str, str]:
    fixed = (
        _OPERATOR_PIVOT_FECHA_PCT
        + _OPERATOR_PIVOT_SUBTOTAL_PCT
        + _OPERATOR_PIVOT_TOTAL_PCT
    )
    op = (100.0 - fixed) / n_columns
    return {
        "fecha": f"width:{_OPERATOR_PIVOT_FECHA_PCT}%",
        "op": f"width:{op:.2f}%",
        "subtotal": f"width:{_OPERATOR_PIVOT_SUBTOTAL_PCT}%",
        "total": f"width:{_OPERATOR_PIVOT_TOTAL_PCT}%",
        "table": "width:100%",
    }


def _tractorista_operator_pivot_html(pivot: dict, fmt) -> str:
    """Fecha × operador tables for the purchase-order PDF. Each operator
    column keeps a readable width; surplus columns continue in the next table.
    The Total column is always the full day, repeated on every continuation."""
    if not pivot["dates"] or not pivot["columns"]:
        return ""
    groups = _operator_pivot_column_groups(pivot["columns"])
    parts: list[str] = []
    many = len(groups) > 1
    for idx, columns in enumerate(groups, start=1):
        widths = _operator_pivot_widths(len(columns))
        caption = (
            f'<div class="section-title">Tabla por operador ({idx} de {len(groups)})</div>'
            if many
            else ""
        )
        heads = "".join(
            f'<th class="op-h" style="{widths["op"]}">{_operator_pivot_header(c)}</th>'
            for c in columns
        )
        body = ""
        for d in pivot["dates"]:
            d_fmt = datetime.date.fromisoformat(d).strftime("%d/%m/%Y")
            cells = "".join(
                _tractorista_oc_money_html(
                    fmt, pivot["matrix"][d][c], pivot["descuento"][d][c], widths["op"]
                )
                for c in columns
            )
            body += (
                f'<tr><td style="{widths["fecha"]}">{d_fmt}</td>{cells}'
                f'<td class="num" style="{widths["subtotal"]}">{fmt(pivot["date_subtotal"][d])}</td>'
                f'<td class="num" style="{widths["total"]}">{fmt(pivot["date_totals"][d])}</td></tr>'
            )
        totals = "".join(
            f'<td class="num" style="{widths["op"]};font-weight:bold">{fmt(pivot["col_totals"][c])}</td>'
            for c in columns
        )
        parts.append(
            f"""{caption}
        <table class="data op-pivot" style="{widths["table"]};border-collapse:collapse;font-size:8pt;table-layout:fixed;margin-top:10px">
          <thead><tr>
            <th style="{widths["fecha"]}">Fecha</th>{heads}
            <th class="num" style="{widths["subtotal"]}">Subtotal</th>
            <th class="num" style="{widths["total"]}">Total{_total_antiguedad_html()}</th>
          </tr></thead>
          <tbody>{body}
            <tr style="background:#1e293b;color:#fff">
              <td style="{widths["fecha"]};font-weight:bold">TOTAL{_total_antiguedad_html()}</td>{totals}
              <td class="num" style="{widths["subtotal"]};font-weight:bold">{fmt(pivot.get("subtotal_total") or 0)}</td>
              <td class="num" style="{widths["total"]};font-weight:bold">{fmt(pivot["grand_total"])}</td>
            </tr>
          </tbody>
        </table>"""
        )
    return "".join(parts)


@router.get("/api/tarjas/tractorista/download-pdf")
async def download_tarjas_tractorista_pdf(
    contratista: str = Query(...),
    campo: str = Query(...),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    cc: str = Query(None),
):
    """PDF de detalle tractorista: agrupado por fecha → trabajador → labor. Opcionalmente filtrado por CC."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión")

    cc_name = None  # set inside the DB block
    try:
        with conn.cursor() as cur:
            filters = [
                "fecha::date BETWEEN %s AND %s",
                _TRACTORISTA_PAGOS_SQL,
                "contratista = %s",
                "nombre_campo = %s",
            ]
            params: list = [fecha_inicio, fecha_termino, contratista, campo]
            if cc:
                filters.append("cuartel_cc = %s")
                params.append(cc)
            where = "WHERE " + " AND ".join(filters)
            source = _tractorista_neto_source(where)
            cur.execute(
                f"""
                SELECT
                    fecha::date::text        AS fecha,
                    trabajador,
                    labor,
                    maquina,
                    SUM(horas_trabajadas)    AS horas,
                    SUM(monto)               AS monto,
                    SUM(monto_bruto)         AS subtotal,
                    BOOL_OR(con_descuento)   AS con_descuento
                FROM {source} n
                GROUP BY fecha::date, trabajador, labor, maquina, horas_trabajadas
                ORDER BY fecha::date, trabajador, labor, horas_trabajadas DESC
                """,
                params,
            )
            rows = _rows_to_dicts(cur)
            cc_name = _lookup_nombre_cc(cur, cc) if cc else None
        pivot_rows = _fetch_tractorista_pivot_rows(
            conn, contratista, campo, fecha_inicio, fecha_termino, cc=cc
        )
    finally:
        conn.close()

    fmt = lambda v: f"${int(v):,}".replace(",", ".")

    def fmt_horas(v) -> str:
        n = float(v or 0)
        if n == int(n):
            return str(int(n))
        return f"{n:.1f}".rstrip("0").replace(".", ",")

    # Group by date for subtotals
    from collections import defaultdict
    by_date: dict = defaultdict(list)
    for r in rows:
        by_date[r["fecha"]].append(r)

    rows_html = ""
    grand_subtotal = 0.0
    grand_total = 0.0
    for fecha, day_rows in sorted(by_date.items()):
        fecha_fmt = datetime.date.fromisoformat(fecha).strftime("%d/%m/%Y")
        for i, r in enumerate(day_rows):
            monto = float(r["monto"] or 0)
            bruto = r.get("subtotal")
            if bruto is None:
                bruto = monto
            bruto = float(bruto or 0)
            grand_subtotal += bruto
            grand_total += monto
            rows_html += (
                f'<tr>'
                f'<td style="width:9%">{"<b>" + fecha_fmt + "</b>" if i == 0 else ""}</td>'
                f'<td style="width:18%">{_escape_html(r["trabajador"] or "")}</td>'
                f'<td style="width:16%">{_escape_html(r["labor"] or "")}</td>'
                f'<td class="num" style="width:8%">{fmt_horas(r["horas"])}</td>'
                f'<td style="width:16%">{_escape_html(r["maquina"] or "–")}</td>'
                f'<td class="num" style="width:16%">{fmt(bruto)}</td>'
                f'{_tractorista_oc_money_html(fmt, monto, r.get("con_descuento"), "width:17%")}'
                f'</tr>'
            )

    rows_html += (
        f'<tr style="background:#1e293b;color:#fff">'
        f'<td colspan="5" style="text-align:right;font-weight:bold">TOTAL{_total_antiguedad_html()}</td>'
        f'<td class="num" style="width:16%;font-weight:bold">{fmt(grand_subtotal)}</td>'
        f'<td class="num" style="width:17%;font-weight:bold">{fmt(grand_total)}</td>'
        f'</tr>'
    )

    # Segunda tabla: pivote por operador (fecha x trabajador — labor), misma
    # fuente que el Excel "Tabla por operador" y el preview en pantalla.
    pivot = _build_tractorista_pivot(pivot_rows)
    if pivot["dates"]:
        _check_pivot_date_range(pivot["columns"], "Por operador")
    pivot_html = _tractorista_operator_pivot_html(pivot, fmt)

    logo = _logo_b64()
    logo_html = f'<img src="data:image/png;base64,{logo}" style="width:80px;height:auto" />' if logo else ""
    fi_fmt = datetime.date.fromisoformat(fecha_inicio).strftime("%d/%m/%Y")
    ft_fmt = datetime.date.fromisoformat(fecha_termino).strftime("%d/%m/%Y")
    if cc and cc_name:
        cc_line = f'<div class="sub">CC {cc} — {_escape_html(cc_name)}</div>'
    elif cc:
        cc_line = f'<div class="sub">CC {cc}</div>'
    else:
        cc_line = ""

    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>
      @page {{ size: A4 landscape; margin: 12mm 10mm; }}
      body {{ font-family: Helvetica, Arial, sans-serif; font-size: 8.5pt; color: #111; margin: 0; }}
      .hdr {{ width: 100%; border-collapse: collapse; background: #1e293b; margin-bottom: 12px; }}
      .hdr td {{ padding: 10px 14px; color: #fff; vertical-align: middle; }}
      .hdr .title {{ font-size: 13pt; font-weight: 800; }}
      .hdr .sub {{ font-size: 8.5pt; margin-top: 2px; opacity: .85; }}
      table.data {{ width: 100%; border-collapse: collapse; font-size: 8pt; table-layout: fixed; }}
      table.data th {{ background: #1e293b; color: #fff; padding: 5px 7px; text-align: left; word-wrap: break-word; }}
      table.data td {{ padding: 4px 7px; border-bottom: 1px solid #e2e8f0; vertical-align: top; word-wrap: break-word; }}
      table.data tr:nth-child(even) {{ background: #f8fafc; }}
      .num {{ text-align: right; }}
      .section-title {{ font-size: 10pt; font-weight: 800; margin: 4px 0 6px; }}
      table.op-pivot th {{ font-size: 7.5pt; padding: 4px 3px; text-align: center; vertical-align: bottom; }}
      table.op-pivot td {{ font-size: 8pt; padding: 3px 3px; }}
    </style>
    </head><body>
    <table class="hdr">
      <tr>
        <td style="width:100px">{logo_html}</td>
        <td>
          <div class="title">Detalle Tarjas Tractoristas</div>
          <div class="sub">{contratista} &mdash; {campo}</div>
          {cc_line}
          <div class="sub">{fi_fmt} al {ft_fmt}</div>
          <div class="sub">{_escape_html(_CUMPLE_NOTA)}</div>
        </td>
      </tr>
    </table>
    <table class="data">
      <thead><tr>
        <th style="width:9%">Fecha</th>
        <th style="width:18%">Trabajador</th>
        <th style="width:16%">Labor</th>
        <th class="num" style="width:8%">Horas</th>
        <th style="width:16%">Máquina</th>
        <th class="num" style="width:16%">Subtotal</th>
        <th class="num" style="width:17%">Total{_total_antiguedad_html()}</th>
      </tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
    {'<div class="section-title">Tabla por operador</div>' + pivot_html if pivot_html else ''}
    </body></html>"""

    filename = export_filename(campo, contratista, fecha_inicio, fecha_termino, "pdf")
    return _render_pdf(html, filename)


# ---------------------------------------------------------------------------
# Nota de crédito print-PDF  (opens in new tab, same layout as the web page)
# ---------------------------------------------------------------------------

_NOTA_PDF_CSS = """
@page { size: A4 landscape; margin: 12mm 14mm; }
body { font-family: Helvetica, Arial, sans-serif; font-size: 8pt; color: #111; margin: 0; }
.hdr-table { width: 100%; border-collapse: collapse; border: 1px solid #cbd5e1; margin-bottom: 10px; }
.hdr-logo  { width: 120px; padding: 8px 12px; vertical-align: middle; text-align: center;
             border-right: 1px solid #e2e8f0; background: #1e293b; }
.hdr-logo-img { width: 100px; height: auto; }
.hdr-mid   { padding: 10px 14px; vertical-align: top; }
.hdr-right { width: 190px; padding: 10px 14px; vertical-align: top; text-align: right;
             border-left: 1px solid #e2e8f0; }
.co-name   { font-size: 14pt; font-weight: 800; margin: 0 0 3px; }
.co-sub    { font-size: 9pt; font-weight: 600; margin: 0 0 2px; }
.co-week   { font-size: 7.5pt; color: #64748b; margin: 0; }
.dt-row    { margin-bottom: 5px; font-size: 8pt; }
.dt-label  { font-weight: 600; }
.dt-val    { background: #fef9c3; padding: 1px 7px; font-weight: 700; }
.grand-tot { font-size: 15pt; font-weight: 800; margin-top: 8px; }
.glosa-table { width: 100%; border-collapse: collapse; border: 1px solid #cbd5e1; margin-bottom: 10px; }
.glosa-title { background: #1e293b; color: white; text-align: center;
               padding: 6px; font-weight: 700; font-size: 8pt; letter-spacing: .5px; }
.glosa-body  { background: #fef08a; text-align: center; padding: 8px 12px;
               font-size: 8.5pt; font-weight: 700; color: #1e293b; }
.totals-row  { border-top: 2px solid #1e293b; }
.tot-cell    { text-align: center; padding: 8px 6px; width: 33%;
               border-right: 1px solid #e2e8f0; }
.tot-cell-hl { background: #fef08a; }
.tot-label   { font-size: 7pt; font-weight: 700; color: #64748b; text-transform: uppercase; }
.tot-value   { font-size: 13pt; font-weight: 800; color: #1e293b; margin-top: 2px; }
.detail-table { width: 100%; border-collapse: collapse; font-size: 7.5pt; margin-top: 8px; }
.detail-table thead tr { background: #1d4ed8; color: white; }
.detail-table thead th { padding: 6px 8px; text-align: left; font-weight: bold; }
.detail-table thead th.num { text-align: right; }
.detail-table tbody tr.even { background: #f8fafc; }
.detail-table tbody td { padding: 4px 8px; border-bottom: 1px solid #f1f5f9; }
.detail-table td.num { text-align: right; }
.badge-trato { color: #1d4ed8; font-weight: 700; }
.badge-aldia { color: #15803d; font-weight: 700; }
.badge-bono { color: #065f46; font-weight: 700; }
"""


@router.get("/api/tarjas/notas/print-pdf")
async def notas_print_pdf(
    contratista: str = Query(...),
    campo: str = Query(None),
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    nc_total: int = Query(None),
):
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    try:
        with conn.cursor() as cur:
            rows, nombre_campo = _load_notas(
                cur, fecha_inicio, fecha_termino, contratista, campo
            )
    finally:
        conn.close()

    if not rows:
        raise HTTPException(
            status_code=404, detail="Sin datos para los filtros indicados"
        )

    total_general = sum(float(r["total_pagar"] or 0) for r in rows)

    # Apply NC redistribution if requested (largest-remainder method)
    if nc_total and nc_total > 0 and total_general > 0:
        scale = nc_total / total_general
        exact = [float(r["total_pagar"] or 0) * scale for r in rows]
        floored = [int(v) for v in exact]
        remainder = nc_total - sum(floored)
        fracs = sorted(range(len(exact)), key=lambda i: -(exact[i] - floored[i]))
        for i in range(remainder):
            floored[fracs[i]] += 1
        for i, r in enumerate(rows):
            r["total_pagar"] = floored[i]
        total_general = nc_total

    total_trato = sum(
        float(r["total_pagar"] or 0)
        for r in rows
        if (r.get("tipo_pago") or "").lower().strip() in ("a trato", "trato")
    )
    total_aldia = total_general - total_trato

    d1 = _fmt_date_display(fecha_inicio)
    d2 = _fmt_date_display(fecha_termino)
    glosa = f"SERVICIOS DE LABORES AGRÍCOLAS {d1.upper()} AL {d2.upper()}"
    semana = f"Semana desde {d1} al {d2}"
    empresa_display = (
        f"AGRÍCOLA DONAR — {nombre_campo.upper()}" if nombre_campo else "AGRÍCOLA DONAR"
    )

    rows_html = ""
    for i, r in enumerate(rows):
        tipo = r.get("tipo_pago")
        tipo_norm = (tipo or "").lower().strip()
        if tipo_norm in ("trato", "a trato"):
            tipo_label, tipo_cls = "Trato", "badge-trato"
        elif tipo_norm == "bono":
            tipo_label, tipo_cls = "Bono", "badge-bono"
        else:
            tipo_label, tipo_cls = "Al día", "badge-aldia"
        even_cls = "even" if i % 2 == 0 else ""
        jornadas = r.get("jornadas")
        rows_html += f"""<tr class="{even_cls}">
          <td><span class="{tipo_cls}">{tipo_label}</span></td>
          <td>{r.get("cc") or ""}</td>
          <td>{_escape_html(r.get("nombre_cc") or "—")}</td>
          <td>{r.get("labor") or ""}</td>
          <td class="num">{int(jornadas) if jornadas is not None else "–"}</td>
          <td class="num">{_fmt_clp(r.get("total_unitario"))}</td>
          <td class="num">{_fmt_clp(r.get("total_pagar"))}</td>
        </tr>"""

    logo = _logo_b64()
    logo_html = (
        f'<img src="data:image/png;base64,{logo}" class="hdr-logo-img" />'
        if logo
        else "EMPRESAS DONAR"
    )

    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<title>Nota de Crédito — {contratista}</title>
<style>{_NOTA_PDF_CSS}</style>
</head><body>

<table class="hdr-table">
  <tr>
    <td class="hdr-logo">{logo_html}</td>
    <td class="hdr-mid">
      <p class="co-name">{empresa_display}</p>
      <p class="co-sub">Contratista: {contratista}</p>
      <p class="co-week">{semana}</p>
    </td>
    <td class="hdr-right">
      <p class="dt-row"><span class="dt-label">Fecha Inicio&nbsp;&nbsp;</span>
        <span class="dt-val">{d1}</span></p>
      <p class="dt-row"><span class="dt-label">Fecha Término&nbsp;&nbsp;</span>
        <span class="dt-val">{d2}</span></p>
      <p class="grand-tot">{_fmt_clp(total_general)}</p>
    </td>
  </tr>
</table>

<table class="glosa-table">
  <tr><td colspan="3" class="glosa-title">GLOSA</td></tr>
  <tr><td colspan="3" class="glosa-body">{glosa}</td></tr>
  <tr class="totals-row">
    <td class="tot-cell"><div class="tot-label">Total a Trato</div>
      <div class="tot-value">{_fmt_clp(total_trato)}</div></td>
    <td class="tot-cell"><div class="tot-label">Total Al Día</div>
      <div class="tot-value">{_fmt_clp(total_aldia)}</div></td>
    <td class="tot-cell tot-cell-hl"><div class="tot-label">Total a Pagar</div>
      <div class="tot-value">{_fmt_clp(total_general)}</div></td>
  </tr>
</table>

<table class="detail-table">
  <thead>
    <tr>
      <th>Tipo de Pago</th><th>CC</th><th>Nombre CC</th><th>Nombre Labor</th>
      <th class="num">Jornadas</th><th class="num">Precio Unitario</th>
      <th class="num">Total a Pagar</th>
    </tr>
  </thead>
  <tbody>{rows_html}</tbody>
</table>

</body></html>"""

    buf = io.BytesIO()
    pisa.CreatePDF(io.StringIO(html), dest=buf)
    buf.seek(0)
    filename = export_filename(campo, contratista, fecha_inicio, fecha_termino, "pdf")
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(filename, inline=True)},
    )


# ===========================================================================
# App → Registros de campo — audit timeline of tarjas_pagos (+ mal-digitado edits)
# ===========================================================================

_REGISTROS_CAMPO_KNOWN_ESTADOS = {"aprobado", "pendiente"}
_REGISTROS_CAMPO_EXCEL_MAX = 10000
_REGISTROS_CAMPO_COLUMNS = [
    "id_Resumen",
    "id_supervisor",
    "fecha",
    "fecha_iso",
    "nombre_campo",
    "cuartel_cc",
    "centro_costo_nombre",
    "labor",
    "contratista",
    "trabajador",
    "rut_trabajador",
    "tipo_pago",
    "valor_jornada",
    "valor_trato",
    "base_trato",
    "rendimiento",
    "horas_extras",
    "horas_trabajadas",
    "maquina",
    "total_tractor",
    "total_hora_extra",
    "total_jornada",
    "total_trato",
    "total_trabajado",
    "contratista_jornada",
    "contratista_trato",
    "total_contratista",
    "total_pagar",
    "total_empresa",
    "recargo",
    "recargo_pct",
    "estado",
    "id_tarja_supervisor",
    "id_labor",
]
_REGISTROS_CAMPO_SELECT = """
SELECT
  "id_Resumen",
  id_supervisor,
  fecha,
  fecha::date AS fecha_iso,
  nombre_campo,
  cuartel_cc,
  labor,
  contratista,
  trabajador,
  rut_trabajador,
  tipo_pago,
  valor_jornada,
  valor_trato,
  base_trato,
  rendimiento,
  horas_extras,
  horas_trabajadas,
  maquina,
  total_tractor,
  total_hora_extra,
  total_jornada,
  total_trato,
  total_trabajado,
  contratista_jornada,
  contratista_trato,
  total_contratista,
  total_pagar,
  estado,
  id_tarja_supervisor,
  id_labor
FROM appsheet.tarjas_pagos
"""


_REGISTROS_CAMPO_EDITABLE = frozenset(
    {
        "id_supervisor",
        "fecha",
        "nombre_campo",
        "cuartel_cc",
        "labor",
        "contratista",
        "trabajador",
        "rut_trabajador",
        "tipo_pago",
        "valor_jornada",
        "valor_trato",
        "base_trato",
        "rendimiento",
        "horas_extras",
        "horas_trabajadas",
        "maquina",
        "total_tractor",
        "total_hora_extra",
        "total_jornada",
        "total_trato",
        "total_trabajado",
        "contratista_jornada",
        "contratista_trato",
        "total_contratista",
        "total_pagar",
        "estado",
        "id_tarja_supervisor",
        "id_labor",
    }
)
_REGISTROS_CAMPO_NUMERIC = frozenset(
    {
        "valor_jornada",
        "valor_trato",
        "base_trato",
        "rendimiento",
        "horas_extras",
        "horas_trabajadas",
        "total_tractor",
        "total_hora_extra",
        "total_jornada",
        "total_trato",
        "total_trabajado",
        "contratista_jornada",
        "contratista_trato",
        "total_contratista",
        "total_pagar",
    }
)
_REGISTROS_CAMPO_ESTADOS = {"aprobado": "Aprobado", "pendiente": "Pendiente"}
# A day plus overtime on the same row is how the app records extra hours.
# A short RUT is not an incident. Real incidents are identical copies.
_MAL_DIGITADO_FLAGS = frozenset(
    {
        "double_space_name",
        "name_has_digits",
        "implausible_horas_extra",
        "implausible_hours",
    }
)
# Same heuristics as _registros_campo_flags / _is_mal_digitado, for GROUP BY.
_HORAS_NUM_SQL = (
    "CASE WHEN NULLIF(TRIM({col}::text), '') ~ '^[+-]?[0-9]+([.,][0-9]+)?$' "
    "THEN REPLACE(TRIM({col}::text), ',', '.')::numeric END"
)
_REGISTROS_CAMPO_MAL_SQL = (
    "("
    " (NULLIF(TRIM(trabajador), '') IS NOT NULL AND ("
    "   position('  ' in trabajador) > 0 OR trabajador ~ '[0-9]'"
    " ))"
    f" OR COALESCE({_HORAS_NUM_SQL.format(col='horas_extras')}, 0) > 8"
    f" OR COALESCE({_HORAS_NUM_SQL.format(col='horas_trabajadas')}, 0) > 14"
    ")"
)


def _is_blank(v) -> bool:
    if v is None:
        return True
    return str(v).strip() == ""


def _as_number(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, decimal.Decimal)):
        return float(v)
    s = str(v).strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _registros_campo_flags(row: dict) -> list[str]:
    """Heuristic QA flags for a raw field record. No DB writes."""
    flags: list[str] = []
    if _is_blank(row.get("labor")):
        flags.append("missing_labor")
    if _is_blank(row.get("nombre_campo")):
        flags.append("missing_campo")
    trabajador = row.get("trabajador")
    if _is_blank(trabajador):
        flags.append("missing_trabajador")
    else:
        name = str(trabajador)
        if "  " in name:
            flags.append("double_space_name")
        if re.search(r"\d", name):
            flags.append("name_has_digits")
    if _is_blank(row.get("estado")):
        flags.append("missing_estado")
    elif str(row["estado"]).strip().lower() not in _REGISTROS_CAMPO_KNOWN_ESTADOS:
        flags.append("unexpected_estado")
    if _is_blank(row.get("fecha")) or _is_blank(row.get("fecha_iso")):
        flags.append("invalid_fecha")
    if _is_blank(row.get("id_supervisor")):
        flags.append("missing_supervisor")
    horas = _as_number(row.get("horas_trabajadas"))
    extras = _as_number(row.get("horas_extras"))
    if extras is not None and extras > 8:
        flags.append("implausible_horas_extra")
    if horas is not None and horas > 14:
        flags.append("implausible_hours")
    return flags


def _is_mal_digitado(flags: list[str]) -> bool:
    return any(f in _MAL_DIGITADO_FLAGS for f in flags)


def _build_registros_campo_where(
    fecha_inicio: str,
    fecha_termino: str,
    empresa: str | None = None,
    labor: str | None = None,
    estado: str | None = None,
    contratista: str | None = None,
    supervisor: str | None = None,
) -> tuple[str, list]:
    filters = ["fecha::date BETWEEN %s AND %s"]
    params: list = [fecha_inicio, fecha_termino]
    if empresa:
        filters.append("nombre_campo = %s")
        params.append(_empresa_to_campo(empresa))
    if labor:
        filters.append("labor = %s")
        params.append(labor)
    if estado:
        filters.append("estado = %s")
        params.append(estado)
    if contratista:
        filters.append("contratista = %s")
        params.append(contratista)
    if supervisor:
        filters.append("id_supervisor = %s")
        params.append(supervisor)
    return "WHERE " + " AND ".join(filters), params


def _annotate_registros_campo(rows: list[dict]) -> list[dict]:
    rows = annotate_detalle_rows(rows)
    for row in rows:
        flags = _registros_campo_flags(row)
        row["flags"] = flags
        row["mal_digitado"] = _is_mal_digitado(flags)
        row["revisado"] = False
        recargo = markup_pct(row.get("tipo_pago"))
        row["recargo_pct"] = float(recargo)
        row["recargo"] = format_markup(recargo)
    return rows


def _attach_revisado(cur, rows: list[dict]) -> list[dict]:
    """A reviewed row stays out of the red mal-digitado mark."""
    ids = [r.get("id_Resumen") for r in rows if r.get("id_Resumen")]
    marked: set[str] = set()
    if ids:
        cur.execute(
            """
            SELECT id_resumen
            FROM appsheet.tarjas_pagos_revision
            WHERE revisado IS TRUE
              AND id_resumen = ANY(%s)
            """,
            (ids,),
        )
        marked = {row[0] for row in cur.fetchall()}
    for row in rows:
        ok = row.get("id_Resumen") in marked
        row["revisado"] = ok
        if ok:
            row["mal_digitado"] = False
    return rows


@router.get("/tarjas/registros-campo", response_class=HTMLResponse)
async def tarjas_registros_campo_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_registros_campo.html")


@router.get("/api/tarjas/registros-campo/filters")
async def get_tarjas_registros_campo_filters():
    """Distinct dropdown values for the field-record timeline."""
    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )
    try:
        with conn.cursor() as cur:
            empresas = _get_empresas(cur, "appsheet.tarjas_pagos")
            cur.execute(
                "SELECT DISTINCT labor FROM appsheet.tarjas_pagos "
                "WHERE labor IS NOT NULL AND TRIM(labor) <> '' ORDER BY labor"
            )
            labores = [r[0] for r in cur.fetchall()]
            cur.execute(
                "SELECT DISTINCT estado FROM appsheet.tarjas_pagos "
                "WHERE estado IS NOT NULL AND TRIM(estado) <> '' ORDER BY estado"
            )
            estados = [r[0] for r in cur.fetchall()]
            cur.execute(
                "SELECT DISTINCT ON (unaccent(contratista)) contratista FROM appsheet.tarjas_pagos "
                "WHERE contratista IS NOT NULL AND TRIM(contratista) <> '' "
                "ORDER BY unaccent(contratista), contratista"
            )
            contratistas = [r[0] for r in cur.fetchall()]
            cur.execute(
                "SELECT DISTINCT id_supervisor FROM appsheet.tarjas_pagos "
                "WHERE id_supervisor IS NOT NULL AND TRIM(id_supervisor) <> '' "
                "ORDER BY id_supervisor"
            )
            supervisores = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    return {
        "empresas": empresas,
        "labores": labores,
        "estados": estados,
        "contratistas": contratistas,
        "supervisores": supervisores,
    }


@router.get("/api/tarjas/registros-campo")
async def get_tarjas_registros_campo(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    empresa: str = Query(None),
    labor: str = Query(None),
    estado: str = Query(None),
    contratista: str = Query(None),
    supervisor: str = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Paginated chronological dump of raw appsheet.tarjas_pagos rows."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _build_registros_campo_where(
        fecha_inicio,
        fecha_termino,
        empresa=empresa,
        labor=labor,
        estado=estado,
        contratista=contratista,
        supervisor=supervisor,
    )
    page_params = params + [limit, offset]

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COUNT(*) FROM appsheet.tarjas_pagos {where}",
                params,
            )
            total = int(cur.fetchone()[0])
            cur.execute(
                f"{_REGISTROS_CAMPO_SELECT} {where} "
                'ORDER BY fecha::date DESC, "id_Resumen" DESC '
                "LIMIT %s OFFSET %s",
                page_params,
            )
            rows = _annotate_registros_campo(_rows_to_dicts(cur))
            _attach_cc_nombres(cur, rows, "cuartel_cc")
            _attach_revisado(cur, rows)
    finally:
        conn.close()

    return {
        "columns": _REGISTROS_CAMPO_COLUMNS,
        "rows": rows,
        "count": len(rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def _coerce_registro_campo_edit(col: str, raw):
    if col == "estado":
        key = str(raw or "").strip().lower()
        if key not in _REGISTROS_CAMPO_ESTADOS:
            raise HTTPException(
                status_code=422,
                detail="Estado debe ser Aprobado o Pendiente",
            )
        return _REGISTROS_CAMPO_ESTADOS[key]
    if col in _REGISTROS_CAMPO_NUMERIC:
        if raw is None or str(raw).strip() == "":
            return None
        n = _as_number(raw)
        if n is None:
            raise HTTPException(
                status_code=422, detail=f"Valor inválido para {col}"
            )
        if n == int(n):
            return str(int(n))
        return str(n)
    if raw is None:
        return ""
    return str(raw)


@router.patch("/api/tarjas/registros-campo/{id_resumen}")
async def patch_tarjas_registro_campo(
    id_resumen: str,
    payload: dict = Body(...),
):
    """Update allowlisted typo fields on a tarjas_pagos row."""
    if not id_resumen or not str(id_resumen).strip():
        raise HTTPException(status_code=400, detail="id_resumen is required")
    fields = payload.get("fields") if isinstance(payload, dict) else None
    if not isinstance(fields, dict) or not fields:
        raise HTTPException(status_code=422, detail="fields is required")
    unknown = [k for k in fields if k not in _REGISTROS_CAMPO_EDITABLE]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Campos no editables: {', '.join(unknown)}",
        )
    cols = [k for k in _REGISTROS_CAMPO_EDITABLE if k in fields]
    values = [_coerce_registro_campo_edit(k, fields[k]) for k in cols]

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    assign = psql.SQL(", ").join(
        psql.SQL("{} = %s").format(psql.Identifier(col)) for col in cols
    )
    update_sql = psql.SQL(
        "UPDATE appsheet.tarjas_pagos SET {} WHERE {} = %s RETURNING {}"
    ).format(assign, psql.Identifier("id_Resumen"), psql.Identifier("id_Resumen"))

    rows: list[dict] = []
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(update_sql, values + [id_resumen])
                updated = cur.fetchone()
                if updated is None:
                    raise HTTPException(
                        status_code=404, detail="Registro no encontrado"
                    )
                cur.execute(
                    f'{_REGISTROS_CAMPO_SELECT} WHERE "id_Resumen" = %s',
                    (id_resumen,),
                )
                rows = _annotate_registros_campo(_rows_to_dicts(cur))
                _attach_cc_nombres(cur, rows, "cuartel_cc")
                _attach_revisado(cur, rows)
    finally:
        conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail="Registro no encontrado")
    return {"row": rows[0]}


@router.delete("/api/tarjas/registros-campo/{id_resumen}")
async def delete_tarjas_registro_campo(id_resumen: str):
    """Remove one field record. id_Resumen is unique in tarjas_pagos."""
    if not id_resumen or not str(id_resumen).strip():
        raise HTTPException(status_code=400, detail="id_resumen is required")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    delete_sql = psql.SQL(
        "DELETE FROM appsheet.tarjas_pagos WHERE {} = %s"
    ).format(psql.Identifier("id_Resumen"))

    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(delete_sql, (id_resumen,))
                if cur.rowcount != 1:
                    raise HTTPException(
                        status_code=404, detail="Registro no encontrado"
                    )
                cur.execute(
                    "DELETE FROM appsheet.tarjas_pagos_revision WHERE id_resumen = %s",
                    (id_resumen,),
                )
    finally:
        conn.close()

    return {"deleted": id_resumen}


@router.patch("/api/tarjas/registros-campo/{id_resumen}/revision")
async def patch_tarjas_registro_campo_revision(
    id_resumen: str,
    payload: dict = Body(...),
):
    """Mark a field record as reviewed so a false mal-digitado stops showing red."""
    if not id_resumen or not str(id_resumen).strip():
        raise HTTPException(status_code=400, detail="id_resumen is required")
    revisado = payload.get("revisado") if isinstance(payload, dict) else None
    if not isinstance(revisado, bool):
        raise HTTPException(
            status_code=422, detail="revisado debe ser true o false"
        )

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    upsert_sql = """
        INSERT INTO appsheet.tarjas_pagos_revision (id_resumen, revisado, revisado_en)
        VALUES (%s, %s, now())
        ON CONFLICT (id_resumen) DO UPDATE
        SET revisado = EXCLUDED.revisado,
            revisado_en = now()
    """
    rows: list[dict] = []
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT 1 FROM appsheet.tarjas_pagos WHERE "id_Resumen" = %s',
                    (id_resumen,),
                )
                if cur.fetchone() is None:
                    raise HTTPException(
                        status_code=404, detail="Registro no encontrado"
                    )
                cur.execute(upsert_sql, (id_resumen, revisado))
                cur.execute(
                    f'{_REGISTROS_CAMPO_SELECT} WHERE "id_Resumen" = %s',
                    (id_resumen,),
                )
                rows = _annotate_registros_campo(_rows_to_dicts(cur))
                _attach_cc_nombres(cur, rows, "cuartel_cc")
                _attach_revisado(cur, rows)
    finally:
        conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail="Registro no encontrado")
    return {"row": rows[0]}


@router.get("/api/tarjas/registros-campo/download-excel")
async def download_tarjas_registros_campo_excel(
    fecha_inicio: str = Query(...),
    fecha_termino: str = Query(...),
    empresa: str = Query(None),
    labor: str = Query(None),
    estado: str = Query(None),
    contratista: str = Query(None),
    supervisor: str = Query(None),
):
    """Excel dump of the filtered field-record timeline (capped)."""
    if not _DATE_RE.match(fecha_inicio) or not _DATE_RE.match(fecha_termino):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _build_registros_campo_where(
        fecha_inicio,
        fecha_termino,
        empresa=empresa,
        labor=labor,
        estado=estado,
        contratista=contratista,
        supervisor=supervisor,
    )
    excel_params = params + [_REGISTROS_CAMPO_EXCEL_MAX]

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"{_REGISTROS_CAMPO_SELECT} {where} "
                'ORDER BY fecha::date DESC, "id_Resumen" DESC '
                "LIMIT %s",
                excel_params,
            )
            rows = _annotate_registros_campo(_rows_to_dicts(cur))
            _attach_cc_nombres(cur, rows, "cuartel_cc")
            _attach_revisado(cur, rows)
    finally:
        conn.close()

    headers = [
        ("fecha_iso", "Fecha"),
        ("estado", "Estado"),
        ("labor", "Labor"),
        ("id_supervisor", "Supervisor"),
        ("nombre_campo", "Campo"),
        ("cuartel_cc", "Cuartel / CC"),
        ("centro_costo_nombre", "Nombre CC"),
        ("trabajador", "Trabajador"),
        ("rut_trabajador", "RUT"),
        ("contratista", "Contratista"),
        ("tipo_pago", "Tipo de pago"),
        ("horas_trabajadas", "Horas trabajadas"),
        ("horas_extras", "Horas extras"),
        ("rendimiento", "Rendimiento"),
        ("maquina", "Máquina"),
        ("total_jornada", "Total jornada"),
        ("total_trato", "Total trato"),
        ("total_trabajado", "Total trabajado"),
        ("total_pagar", "Total a pagar"),
        ("total_tractor", "Total tractor"),
        ("id_Resumen", "ID resumen"),
        ("flags", "Alertas"),
    ]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Registros de campo"
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(bold=True, color="FFFFFF")
    warn_fill = PatternFill("solid", fgColor="FDE68A")

    for col, (_, label) in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row_num, r in enumerate(rows, 2):
        flags = r.get("flags") or []
        flagged = bool(flags) and not r.get("revisado")
        for col, (key, _) in enumerate(headers, 1):
            if key == "flags":
                value = ", ".join(flags)
            elif key == "fecha_iso":
                iso = str(r.get("fecha_iso") or "")[:10]
                try:
                    d = datetime.date.fromisoformat(iso)
                    value = d.strftime("%d/%m/%Y")
                except Exception:
                    value = iso or (r.get("fecha") or "")
            else:
                value = r.get(key)
                if value is None:
                    value = ""
            cell = ws.cell(row=row_num, column=col, value=value)
            if flagged:
                cell.fill = warn_fill

    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 28
    ws.column_dimensions["D"].width = 22
    ws.column_dimensions["E"].width = 18
    ws.column_dimensions["F"].width = 12
    ws.column_dimensions["G"].width = 28
    ws.column_dimensions["H"].width = 28
    ws.column_dimensions["J"].width = 28

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    filename = export_filename(empresa, contratista, fecha_inicio, fecha_termino, "xlsx")
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition(filename)},
    )


# ===========================================================================
# App → Calendario — monthly heatmap of tarjas_pagos + tarjas_plan_diario
# ===========================================================================

_PLAN_DIARIO_FROM = """
appsheet.tarjas_plan_diario p
LEFT JOIN appsheet.tarjas_contratistas c
  ON c.id_contratista = p.id_contratista
LEFT JOIN appsheet.tarjas_cc cc
  ON TRIM(cc.id_cc::text) = TRIM(p.id_cc)
LEFT JOIN appsheet.tarjas_campo campo
  ON campo.id_campo::text = TRIM(cc.id_campo::text)
LEFT JOIN appsheet.tarjas_trato t
  ON t.id_trato = p.id_trato
LEFT JOIN LATERAL (
  SELECT nombre
  FROM appsheet.tarjas_labor
  WHERE TRIM(id_labor::text) = TRIM(t.id_labor)
  ORDER BY nombre
  LIMIT 1
) l ON TRUE
"""

_PLAN_DIARIO_DATE_OK = (
    r"p.fecha_inicio ~ '^\d{4}-\d{2}-\d{2}' "
    r"AND (p.fecha_fin IS NULL OR TRIM(p.fecha_fin) = '' "
    r"OR p.fecha_fin ~ '^\d{4}-\d{2}-\d{2}')"
)

_PLAN_DIARIO_END = (
    "COALESCE(NULLIF(TRIM(p.fecha_fin), '')::date, p.fecha_inicio::date)"
)


def _month_to_date_range(mes: str) -> tuple[str, str]:
    year, month = int(mes[:4]), int(mes[5:7])
    start = datetime.date(year, month, 1)
    if month == 12:
        end = datetime.date(year, 12, 31)
    else:
        end = datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)
    return start.isoformat(), end.isoformat()


def _month_grid_range(mes: str) -> tuple[str, str]:
    """Monday of the first week through Sunday of the last week."""
    month_start, month_end = _month_to_date_range(mes)
    start = datetime.date.fromisoformat(month_start)
    end = datetime.date.fromisoformat(month_end)
    grid_start = start - datetime.timedelta(days=start.weekday())
    grid_end = end + datetime.timedelta(days=(6 - end.weekday()))
    return grid_start.isoformat(), grid_end.isoformat()


@router.get("/tarjas/calendario", response_class=HTMLResponse)
async def tarjas_calendario_page(request: Request):
    return _templates.TemplateResponse(request, "tarjas_calendario.html")


def _build_plan_diario_where(
    fecha_inicio: str,
    fecha_termino: str,
    empresa: str | None = None,
    labor: str | None = None,
    contratista: str | None = None,
) -> tuple[str, list]:
    """Range overlap: plan paints every day from fecha_inicio to fecha_fin.

    estado / supervisor apply only to tarjas_pagos, not to planificación.
    """
    filters = [
        _PLAN_DIARIO_DATE_OK,
        "p.fecha_inicio::date <= %s",
        f"{_PLAN_DIARIO_END} >= %s",
    ]
    params: list = [fecha_termino, fecha_inicio]
    if empresa:
        filters.append("campo.nombre = %s")
        params.append(_empresa_to_campo(empresa))
    if labor:
        filters.append(
            "LOWER(COALESCE(NULLIF(TRIM(p.labor_especifica), ''), "
            "l.nombre, '')) LIKE LOWER(%s)"
        )
        params.append(f"%{labor}%")
    if contratista:
        filters.append("c.nombre = %s")
        params.append(contratista)
    return "WHERE " + " AND ".join(filters), params


def _empty_calendar_day(fecha: str) -> dict:
    return {
        "fecha": fecha,
        "total": 0,
        "aprobado": 0,
        "pendiente": 0,
        "sospechosos": 0,
        "duplicadas": 0,
        "planes": 0,
        "capachos": 0,
        "bins": 0,
    }


def _fold_calendar_contratistas(rows) -> list[dict]:
    """Costo Empresa by contractor and tipo_pago for month follow-up."""
    by: dict[str, dict] = {}
    for nombre, tipo, trab, n in rows:
        key = (nombre or "").strip() or "Sin contratista"
        g = by.setdefault(
            key,
            {
                "contratista": key,
                "total_empresa": 0.0,
                "al_dia": 0.0,
                "trato": 0.0,
                "tractorista": 0.0,
                "otro": 0.0,
                "n": 0,
                "n_al_dia": 0,
                "n_trato": 0,
                "n_tractorista": 0,
                "n_otro": 0,
                "total_trabajado": 0.0,
            },
        )
        amt = float(total_empresa(tipo, trab))
        kind = pago_kind(tipo)
        g[kind] = float(g.get(kind) or 0) + amt
        g["total_empresa"] += amt
        g["total_trabajado"] += float(trab or 0)
        count = int(n or 0)
        g["n"] += count
        n_key = f"n_{kind}"
        g[n_key] = int(g.get(n_key) or 0) + count
    return sorted(
        by.values(),
        key=lambda r: (-r["total_empresa"], r["contratista"]),
    )


@router.get("/api/tarjas/calendario")
async def get_tarjas_calendario(
    mes: str = Query(..., description="YYYY-MM"),
    empresa: str = Query(None),
    labor: str = Query(None),
    estado: str = Query(None),
    contratista: str = Query(None),
    supervisor: str = Query(None),
):
    """Per-day registro counts plus overlapping planificación for the month."""
    if not _MONTH_RE.match(mes):
        raise HTTPException(status_code=400, detail="mes must be YYYY-MM")

    month_start, month_end = _month_to_date_range(mes)
    grid_start, grid_end = _month_grid_range(mes)

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _build_registros_campo_where(
        grid_start,
        grid_end,
        empresa=empresa,
        labor=labor,
        estado=estado,
        contratista=contratista,
        supervisor=supervisor,
    )
    plan_where, plan_params = _build_plan_diario_where(
        grid_start,
        grid_end,
        empresa=empresa,
        labor=labor,
        contratista=contratista,
    )
    plan_where_month, plan_params_month = _build_plan_diario_where(
        month_start,
        month_end,
        empresa=empresa,
        labor=labor,
        contratista=contratista,
    )

    by_fecha: dict[str, dict] = {}
    total = aprobado = pendiente = max_count = 0
    sospechosos_total = 0
    duplicadas_total = 0
    planes_total = 0
    contratistas: list[dict] = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                WITH base AS (
                  SELECT
                    fecha::date AS fecha,
                    LOWER(TRIM(estado)) AS estado_key,
                    (({_REGISTROS_CAMPO_MAL_SQL})
                      AND NOT COALESCE(rev.revisado, false)) AS mal,
                    lower(regexp_replace(trim(COALESCE(trabajador, '')), '\\s+', ' ', 'g')) AS k_trab,
                    lower(regexp_replace(trim(COALESCE(labor, '')), '\\s+', ' ', 'g')) AS k_labor,
                    lower(regexp_replace(trim(COALESCE(nombre_campo, '')), '\\s+', ' ', 'g')) AS k_campo,
                    lower(regexp_replace(trim(COALESCE(contratista, '')), '\\s+', ' ', 'g')) AS k_cont,
                    lower(regexp_replace(trim(COALESCE(cuartel_cc, '')), '\\s+', ' ', 'g')) AS k_cc,
                    lower(regexp_replace(trim(COALESCE(maquina, '')), '\\s+', ' ', 'g')) AS k_maq,
                    COALESCE(horas_trabajadas, 0) AS h_trab,
                    COALESCE(horas_extras, 0) AS h_extra,
                    COALESCE(rendimiento, 0) AS k_rend,
                    COALESCE(valor_trato, 0) AS k_trato
                  FROM appsheet.tarjas_pagos
                  LEFT JOIN appsheet.tarjas_pagos_revision rev
                    ON rev.id_resumen = "id_Resumen"
                  {where}
                ),
                marked AS (
                  SELECT *,
                    COUNT(*) OVER (
                      PARTITION BY fecha, k_trab, k_labor, k_campo, k_cont, k_cc,
                                   k_maq, h_trab, h_extra, k_rend, k_trato
                    ) AS copies
                  FROM base
                )
                SELECT
                  fecha::date::text AS fecha,
                  COUNT(*) AS total,
                  COUNT(*) FILTER (WHERE estado_key = 'aprobado') AS aprobado,
                  COUNT(*) FILTER (WHERE estado_key = 'pendiente') AS pendiente,
                  COUNT(*) FILTER (WHERE mal) AS sospechosos,
                  COUNT(*) FILTER (WHERE copies > 1) AS duplicadas
                FROM marked
                GROUP BY fecha::date
                ORDER BY fecha::date
                """,
                params,
            )
            for row in cur.fetchall():
                fecha = row[0]
                if not fecha:
                    continue
                day = _empty_calendar_day(fecha)
                day["total"] = int(row[1] or 0)
                day["aprobado"] = int(row[2] or 0)
                day["pendiente"] = int(row[3] or 0)
                day["sospechosos"] = int(row[4] or 0)
                day["duplicadas"] = int(row[5] or 0)
                by_fecha[day["fecha"]] = day
                if month_start <= fecha <= month_end:
                    total += day["total"]
                    aprobado += day["aprobado"]
                    pendiente += day["pendiente"]
                    sospechosos_total += day["sospechosos"]
                    duplicadas_total += day["duplicadas"]
                    if day["total"] > max_count:
                        max_count = day["total"]

            month_where, month_params = _build_registros_campo_where(
                month_start,
                month_end,
                empresa=empresa,
                labor=labor,
                estado=estado,
                contratista=contratista,
                supervisor=supervisor,
            )
            cur.execute(
                f"""
                SELECT contratista, tipo_pago,
                       COALESCE(SUM(total_trabajado), 0),
                       COUNT(*)
                FROM appsheet.tarjas_pagos
                {month_where}
                GROUP BY contratista, tipo_pago
                """,
                month_params,
            )
            contratistas = _fold_calendar_contratistas(cur.fetchall())

            try:
                cur.execute(
                    f"SELECT COUNT(DISTINCT p.id_plan) FROM {_PLAN_DIARIO_FROM} {plan_where_month}",
                    plan_params_month,
                )
                planes_total = int(cur.fetchone()[0] or 0)
                series_params = [grid_start, grid_end] + plan_params
                cur.execute(
                    f"""
                    SELECT gs.d::date::text AS fecha, COUNT(DISTINCT p.id_plan) AS planes
                    FROM {_PLAN_DIARIO_FROM}
                    CROSS JOIN LATERAL generate_series(
                      GREATEST(p.fecha_inicio::date, %s::date),
                      LEAST({_PLAN_DIARIO_END}, %s::date),
                      interval '1 day'
                    ) AS gs(d)
                    {plan_where}
                    GROUP BY gs.d
                    """,
                    series_params,
                )
                for row in cur.fetchall():
                    fecha = row[0]
                    if not fecha:
                        continue
                    if fecha not in by_fecha:
                        by_fecha[fecha] = _empty_calendar_day(fecha)
                    by_fecha[fecha]["planes"] = int(row[1] or 0)
            except Exception:
                logger.exception("Calendar plan overlay failed for mes=%s", mes)
                planes_total = 0

            capachos_total = 0
            bins_total = 0
            if not estado and not supervisor and _cosecha_labor_selected(labor):
                try:
                    harvest = calendar_counts(
                        cur,
                        grid_start,
                        grid_end,
                        month_start,
                        month_end,
                        contratista or None,
                        empresa or None,
                    )
                    capachos_total = harvest["capachos"]
                    bins_total = harvest["bins"]
                    for fecha, counts in harvest["days"].items():
                        if fecha not in by_fecha:
                            by_fecha[fecha] = _empty_calendar_day(fecha)
                        by_fecha[fecha]["capachos"] = counts["capachos"]
                        by_fecha[fecha]["bins"] = counts["bins"]
                except Exception:
                    logger.exception("Calendar harvest overlay failed for mes=%s", mes)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Calendar month query failed for mes=%s", mes)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        conn.close()

    days = sorted(by_fecha.values(), key=lambda d: d["fecha"])
    return {
        "mes": mes,
        "fecha_inicio": month_start,
        "fecha_termino": month_end,
        "grid_inicio": grid_start,
        "grid_termino": grid_end,
        "days": days,
        "total": total,
        "aprobado": aprobado,
        "pendiente": pendiente,
        "sospechosos": sospechosos_total,
        "duplicadas": duplicadas_total,
        "planes": planes_total,
        "capachos": capachos_total,
        "bins": bins_total,
        "max": max_count,
        "contratistas": contratistas,
    }


@router.get("/api/tarjas/calendario/planes")
async def get_tarjas_calendario_planes(
    fecha: str = Query(..., description="YYYY-MM-DD"),
    empresa: str = Query(None),
    labor: str = Query(None),
    contratista: str = Query(None),
):
    """Planificación overlapping a calendar day (AppSheet paints the full span)."""
    if not _DATE_RE.match(fecha):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD")

    try:
        conn = get_connection()
    except Exception:
        raise HTTPException(
            status_code=503, detail="Error de conexión a la base de datos"
        )

    where, params = _build_plan_diario_where(
        fecha,
        fecha,
        empresa=empresa,
        labor=labor,
        contratista=contratista,
    )

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                  p.id_plan,
                  COALESCE(
                    NULLIF(TRIM(p.labor_especifica), ''),
                    l.nombre
                  ) AS labor,
                  p.comentario,
                  p.numero_personas,
                  p.id_cc,
                  cc.cultivo,
                  campo.nombre AS nombre_campo,
                  c.nombre AS contratista,
                  p.fecha_inicio::date::text AS fecha_inicio,
                  {_PLAN_DIARIO_END}::text AS fecha_fin,
                  ({_PLAN_DIARIO_END} - p.fecha_inicio::date) + 1 AS dias
                FROM {_PLAN_DIARIO_FROM}
                {where}
                ORDER BY
                  COALESCE(NULLIF(TRIM(p.labor_especifica), ''), l.nombre, ''),
                  c.nombre NULLS LAST,
                  p.id_cc
                """,
                params,
            )
            rows = _rows_to_dicts(cur)
    finally:
        conn.close()

    for row in rows:
        dias = int(row.get("dias") or 1)
        row["dias"] = dias
        row["largo"] = dias >= 7
        row["cultivo"] = _nombre_cc_label(row.get("id_cc"), row.get("cultivo"), None)
        for key in ("fecha_inicio", "fecha_fin"):
            raw = row.get(key)
            row[key] = str(raw)[:10] if raw else None

    return {"fecha": fecha, "rows": rows, "count": len(rows)}

