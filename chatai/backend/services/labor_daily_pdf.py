"""Three-page PDF per contractor, same layout as the Looker report.

Page 1: yesterday cards and the labor tables (Al Día, A Trato).
Page 2: Total Trabajador per worker over the last seven days.
Page 3: Horas Extra per worker over the last seven days.
"""

from __future__ import annotations

import io
from datetime import date
from html import escape

from services.export_filename import export_filename
from services.labor_daily_report import PAY_AL_DIA
from services.labor_daily_report import PAY_TRATO
from services.labor_daily_report import clp
from services.labor_daily_report import day_cards
from services.labor_daily_report import format_ui_date
from services.labor_daily_report import history_window
from services.labor_daily_report import hours
from services.labor_daily_report import labor_table
from services.labor_daily_report import pivot

BAND = "#F19E38"
HEADER = "#FF8F00"

_CSS = f"""
@page {{ size: a4 landscape; margin: 1.2cm 1.2cm 1.2cm 1.2cm; }}
body {{ font-family: Helvetica, Arial, sans-serif; color: #000; font-size: 9pt; }}
.band {{ background-color: {BAND}; padding: 6px 10px; }}
.band td {{ vertical-align: middle; }}
.band .who {{ text-align: right; font-size: 10pt; font-weight: bold; }}
h1 {{ font-size: 17pt; margin: 10px 0 2px 0; }}
.sub {{ font-size: 10pt; margin: 0 0 8px 0; }}
h2 {{ font-size: 12pt; margin: 12px 0 4px 0; }}
table.data {{ width: 100%; border-collapse: collapse; }}
table.data th {{ background-color: {HEADER}; color: #000; font-size: 8.5pt;
                 padding: 4px; border: 0.5px solid #d8a25a; text-align: left; }}
table.data td {{ font-size: 8pt; padding: 3px 4px; border: 0.5px solid #e2e2e2; }}
table.data td.num, table.data th.num {{ text-align: right; }}
table.data tr.total td {{ font-weight: bold; background-color: #fbe7cc; }}
table.cards td.card {{ border: 0.5px solid #d8a25a; text-align: center; padding: 0; }}
table.cards .label {{ background-color: {HEADER}; font-size: 9pt; font-weight: bold; padding: 4px; }}
table.cards .value {{ font-size: 20pt; font-weight: bold; padding: 6px; }}
.empty {{ color: #555; font-style: italic; margin: 4px 0 8px 0; }}
.page-break {{ page-break-before: always; }}
"""


def _logo_tag() -> str:
    try:
        from controllers.tarjas.tarjas_controller import _logo_b64

        data = _logo_b64()
    except Exception:
        data = ""
    if not data:
        return "<b>Empresas Donar</b>"
    return f'<img src="data:image/png;base64,{data}" height="32" />'


def _band(contractor: str, farm_name: str) -> str:
    return (
        '<table class="band" width="100%"><tr>'
        f"<td>{_logo_tag()}</td>"
        f'<td class="who">{escape(contractor)} · {escape(farm_name)}</td>'
        "</tr></table>"
    )


def _cards_html(cards: dict) -> str:
    items = (
        ("Promedio Pago", clp(cards["average_pay"])),
        ("Trabajadores a trato", str(cards["workers_trato"])),
        ("Trabajadores Al Día", str(cards["workers_al_dia"])),
    )
    cells = "".join(
        f'<td class="card" width="33%"><div class="label">{escape(label)}</div>'
        f'<div class="value">{escape(value)}</div></td>'
        for label, value in items
    )
    return f'<table class="cards" width="100%" cellspacing="6"><tr>{cells}</tr></table>'


def _labor_html(title: str, table: list[dict]) -> str:
    head = f"<h2>{escape(title)}</h2>"
    if not table:
        return head + '<p class="empty">Sin tarjas aprobadas de este tipo.</p>'
    rows = "".join(
        "<tr>"
        f"<td>{escape(item['labor'])}</td>"
        f"<td>{escape(item['cc'])}</td>"
        f'<td class="num">{clp(item["total_trabajador"])}</td>'
        f'<td class="num">{clp(item["total_contratista"])}</td>'
        f'<td class="num">{clp(item["total_a_pagar"])}</td>'
        "</tr>"
        for item in table
    )
    return (
        head
        + '<table class="data" repeat="1"><thead><tr>'
        "<th>Nombre Labor</th><th>CC</th>"
        '<th class="num">Total Trabajador</th>'
        '<th class="num">Total Contratista</th>'
        '<th class="num">Total a Pagar</th>'
        f"</tr></thead><tbody>{rows}</tbody></table>"
    )


def _pivot_html(title: str, data: dict, fmt, empty: str) -> str:
    head = f"<h2>{escape(title)}</h2>"
    if not data["rows"]:
        return head + f'<p class="empty">{escape(empty)}</p>'
    day_heads = "".join(f'<th class="num">{day.strftime("%d/%m")}</th>' for day in data["days"])
    body = []
    for line in data["rows"]:
        cells = "".join(
            f'<td class="num">{fmt(value) if value else ""}</td>' for value in line["values"]
        )
        body.append(
            f"<tr><td>{escape(line['worker'])}</td>{cells}"
            f'<td class="num"><b>{fmt(line["total"])}</b></td></tr>'
        )
    totals = "".join(f'<td class="num">{fmt(value)}</td>' for value in data["column_totals"])
    body.append(
        f'<tr class="total"><td>Total general</td>{totals}'
        f'<td class="num">{fmt(data["total"])}</td></tr>'
    )
    return (
        head
        + '<table class="data" repeat="1"><thead><tr><th width="30%">Trabajador</th>'
        f'{day_heads}<th class="num">Total</th></tr></thead>'
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def build_html(rows: list[dict], contractor: str, farm_name: str, day: date) -> str:
    start, end = history_window(day)
    window = f"{format_ui_date(start)} al {format_ui_date(end)}"
    band = _band(contractor, farm_name)
    page_one = (
        band
        + f"<h1>Labores de Contratistas {escape(farm_name)}</h1>"
        + f'<p class="sub">Día de Ayer: {format_ui_date(day)} · Solo tarjas aprobadas</p>'
        + _cards_html(day_cards(rows, day))
        + _labor_html('Resumen por Labor, promedio "Al Día"', labor_table(rows, day, PAY_AL_DIA))
        + _labor_html('Resumen por Labor, promedio "A Trato"', labor_table(rows, day, PAY_TRATO))
    )
    page_two = (
        band
        + f"<h1>Resumen por Trabajador</h1><p class=\"sub\">Total Trabajador, {window}</p>"
        + _pivot_html(
            "Total Trabajador por día",
            pivot(rows, start, end, "total_trabajado"),
            clp,
            "Sin tarjas aprobadas en los últimos 7 días.",
        )
    )
    page_three = (
        band
        + f"<h1>Horas Extra por Trabajador</h1><p class=\"sub\">{window}</p>"
        + _pivot_html(
            "Horas Extras por día",
            pivot(rows, start, end, "horas_extras"),
            hours,
            "Sin horas extra en los últimos 7 días.",
        )
    )
    body = '<div class="page-break"></div>'.join((page_one, page_two, page_three))
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        f"<style>{_CSS}</style></head><body>{body}</body></html>"
    )


def render_pdf(rows: list[dict], contractor: str, farm_name: str, day: date) -> bytes:
    from xhtml2pdf import pisa

    buf = io.BytesIO()
    pisa.CreatePDF(io.StringIO(build_html(rows, contractor, farm_name, day)), dest=buf)
    data = buf.getvalue()
    if not data.startswith(b"%PDF"):
        raise RuntimeError("labor pdf renderer returned no document")
    return data


def pdf_filename(contractor: str, farm_name: str, day: date) -> str:
    """Isla de Maipo(HERBI ML SPA) 20-12-2026.pdf"""
    return export_filename(farm_name, contractor, day.isoformat(), day.isoformat(), "pdf")
