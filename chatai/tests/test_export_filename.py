import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.export_filename import content_disposition, export_filename  # noqa: E402


def test_export_name_is_field_contractor_and_dates():
    assert (
        export_filename("Talagante", "islacor", "2026-11-18", "2026-11-24", "pdf")
        == "Talagante(islacor) 18-11-2026 24-11-2026.pdf"
    )


def test_export_name_uses_one_date_when_the_range_is_a_single_day():
    assert (
        export_filename("ZUÑIGA", "Herbi", "2026-11-25", "2026-11-25", ".xlsx")
        == "ZUÑIGA(Herbi) 25-11-2026.xlsx"
    )


def test_export_name_month_and_missing_contractor():
    assert export_filename("Talagante", None, "2026-11", "2026-11", "pdf") == (
        "Talagante 11-2026.pdf"
    )
    assert export_filename(None, "Herbi", "2026-11-18", "2026-11-24", "csv") == (
        "Herbi 18-11-2026 24-11-2026.csv"
    )


def test_content_disposition_keeps_the_accented_name():
    header = content_disposition("Zúñiga(Herbi) 18-11-2026.pdf", inline=True)
    assert header.startswith("inline;")
    assert 'filename="Zuniga(Herbi) 18-11-2026.pdf"' in header
    assert "filename*=UTF-8''Z%C3%BA%C3%B1iga" in header
