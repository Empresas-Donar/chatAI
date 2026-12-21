"""Contractor PDF for the weekly WhatsApp alert.

The bytes come from reports_controller.render_bulk_pdf, the same function
GET /api/reportes/bulk-pdf uses. The sections are every box under
Tarjas — Contratistas. Tractorista reports stay on the page and out of this file.
"""

from __future__ import annotations

from datetime import date

from services.export_filename import contractor_field_filename


def contractor_report_ids() -> tuple[str, ...]:
    from controllers.tarjas.reports_controller import contractor_report_ids as page_ids

    return page_ids()


def pdf_filename(contractor: str, empresa: str) -> str:
    return contractor_field_filename(contractor, empresa)


def detalle_where(start: date, end: date, contractor: str | None = None, empresa: str | None = None):
    """Approved contractor tarjas in the week. Tractorista rows stay out."""
    import controllers.tarjas.tarjas_controller as tarjas

    return tarjas._build_detalle_filters(
        start.isoformat(),
        end.isoformat(),
        contractor,
        empresa,
    )


def render_detalle_pdf(cur, start: date, end: date, contractor: str, empresa: str):
    """Return (filename, pdf bytes), or None when there is nothing to send.

    A contractor with only cosecha still gets the document. The document
    itself is render_bulk_pdf with the contractor report ids.
    """
    import controllers.tarjas.tarjas_controller as tarjas
    from controllers.tarjas.reports_controller import render_bulk_pdf

    start_s = start.isoformat()
    end_s = end.isoformat()
    where, params = tarjas._build_detalle_filters(start_s, end_s, contractor, empresa)
    rows = tarjas._query_detalle_rows(cur, where, params)
    cosecha = tarjas._cosecha_if_open(
        cur,
        start_s,
        end_s,
        contractor,
        empresa,
        blocked=False,
    )
    if not rows and not cosecha:
        return None
    data = render_bulk_pdf(cur, start_s, end_s, empresa, contractor, contractor_report_ids())
    return pdf_filename(contractor, empresa), data
