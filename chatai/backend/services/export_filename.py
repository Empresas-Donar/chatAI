"""Download names for every exported report: Campo(contratista) and the date."""

import re
import unicodedata
from urllib.parse import quote

_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_SPACES = re.compile(r"\s+")


def _clean(value) -> str:
    text = _UNSAFE.sub(" ", str(value or ""))
    return _SPACES.sub(" ", text).strip()


def _dmy(raw) -> str:
    text = str(raw or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        year, month, day = text[:10].split("-")
        return f"{day}-{month}-{year}"
    if len(text) >= 10 and text[2] in "/-" and text[5] in "/-":
        day, month, year = re.split(r"[/-]", text[:10])
        return f"{day}-{month}-{year}"
    if len(text) >= 7 and text[4] == "-" and text[5:7].isdigit():
        year, month = text[:7].split("-")
        return f"{month}-{year}"
    return ""


def contractor_field_filename(contratista, campo, ext: str = "pdf") -> str:
    """AGROSERVICIOS C Y G SPA (ZUÑIGA).pdf"""
    who = _clean(contratista)
    place = _clean(campo)
    if who and place:
        stem = f"{who} ({place})"
    else:
        stem = who or place or "reporte"
    suffix = ext if str(ext).startswith(".") else f".{ext}"
    return f"{stem}{suffix}"


def export_filename(campo, contratista, fecha_inicio, fecha_termino, ext: str) -> str:
    """Talagante(islacor) 18-11-2026 24-11-2026.pdf"""
    place = _clean(campo)
    who = _clean(contratista)
    if place and who:
        stem = f"{place}({who})"
    else:
        stem = place or who
    start = _dmy(fecha_inicio)
    end = _dmy(fecha_termino)
    if start and end and start != end:
        when = f"{start} {end}"
    else:
        when = start or end
    name = " ".join(part for part in (stem, when) if part) or "reporte"
    suffix = ext if str(ext).startswith(".") else f".{ext}"
    return f"{name}{suffix}"


def content_disposition(filename: str, inline: bool = False) -> str:
    kind = "inline" if inline else "attachment"
    folded = unicodedata.normalize("NFD", filename)
    ascii_name = "".join(ch for ch in folded if unicodedata.category(ch) != "Mn")
    ascii_name = ascii_name.replace('"', "")
    if not ascii_name.strip(" ."):
        ascii_name = "reporte" + filename[filename.rfind(".") :]
    return (
        f"{kind}; filename=\"{ascii_name}\"; "
        f"filename*=UTF-8''{quote(filename)}"
    )
