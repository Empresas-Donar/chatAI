"""Donar legal entities used on contractor billing."""

from __future__ import annotations

COMPANY_UNO = 2
COMPANY_DOS = 3

COMPANIES = {
    COMPANY_UNO: "Agricola Donar Uno SpA",
    COMPANY_DOS: "Agricola Donar Dos SpA",
}

# Default when the contractor form has not saved a company for that campo.
CAMPO_DEFAULT = {
    "1": COMPANY_UNO,
    "2": COMPANY_DOS,
    "3": COMPANY_DOS,
}


def company_name(company_id: int | None) -> str:
    if company_id is None:
        return ""
    return COMPANIES.get(int(company_id), "")


def fold_campo(value: str | None) -> str:
    text = " ".join((value or "").split()).upper()
    return (
        text.replace("Á", "A")
        .replace("É", "E")
        .replace("Í", "I")
        .replace("Ó", "O")
        .replace("Ú", "U")
        .replace("Ü", "U")
    )


def default_company_id(id_campo: str | None) -> int | None:
    return CAMPO_DEFAULT.get(str(id_campo or ""))


def list_companies() -> list[dict]:
    return [
        {"company_id": company_id, "nombre": nombre}
        for company_id, nombre in COMPANIES.items()
    ]


def list_campos(cur) -> list[dict]:
    cur.execute(
        """
        SELECT "id_campo"::text, "nombre"
        FROM appsheet.tarjas_campo
        WHERE "id_campo" IN (1, 2, 3)
        ORDER BY "id_campo"
        """
    )
    rows = []
    for id_campo, nombre in cur.fetchall():
        rows.append({
            "id_campo": str(id_campo),
            "nombre": nombre,
            "company_id_default": default_company_id(str(id_campo)),
        })
    return rows


def campo_id_for_name(cur, empresa: str) -> str | None:
    wanted = fold_campo(empresa)
    if not wanted:
        return None
    cur.execute('SELECT "id_campo"::text, "nombre" FROM appsheet.tarjas_campo')
    for id_campo, nombre in cur.fetchall():
        if fold_campo(nombre) == wanted:
            return str(id_campo)
    return None


def contractor_id_for_name(cur, contractor: str) -> str | None:
    name = " ".join((contractor or "").split())
    if not name:
        return None
    cur.execute(
        """
        SELECT c.id_intranet
        FROM intranet.contratistas c
        WHERE lower(unaccent(btrim(c.nombre))) = lower(unaccent(btrim(%s)))
        LIMIT 1
        """,
        (name,),
    )
    row = cur.fetchone()
    if row:
        return row[0]
    cur.execute(
        """
        SELECT t.id_intranet_contratistas
        FROM appsheet.tarjas_contratistas t
        WHERE t.id_intranet_contratistas IS NOT NULL
          AND lower(unaccent(btrim(t.nombre))) = lower(unaccent(btrim(%s)))
        LIMIT 1
        """,
        (name,),
    )
    row = cur.fetchone()
    return row[0] if row else None


def saved_company_id(cur, contractor_id: str, id_campo: str) -> int | None:
    cur.execute(
        """
        SELECT company_id
        FROM intranet.contratista_empresa
        WHERE id_intranet = %s AND id_campo = %s
        """,
        (contractor_id, id_campo),
    )
    row = cur.fetchone()
    return int(row[0]) if row else None


def billing_company(
    cur,
    contractor: str,
    empresa: str,
    company_id: int | None = None,
) -> dict:
    """Chosen company, else the saved contractor company, else the campo default."""
    id_campo = campo_id_for_name(cur, empresa)
    contractor_id = contractor_id_for_name(cur, contractor)
    source = ""
    chosen = None
    if company_id is not None:
        chosen = int(company_id)
        if chosen not in COMPANIES:
            chosen = None
        else:
            source = "elegida"
    if chosen is None and contractor_id and id_campo:
        chosen = saved_company_id(cur, contractor_id, id_campo)
        if chosen:
            source = "contratista"
    if chosen is None and id_campo:
        chosen = default_company_id(id_campo)
        if chosen:
            source = "campo"
    return {
        "company_id": chosen,
        "legal_name": company_name(chosen),
        "source": source,
        "id_campo": id_campo or "",
        "contractor_id": contractor_id or "",
        "configured": source == "contratista",
        "companies": list_companies(),
    }


def save_billing_company(cur, contractor: str, empresa: str, company_id: int) -> dict | None:
    """Save the Donar company for this contractor and campo."""
    if int(company_id) not in COMPANIES:
        return None
    id_campo = campo_id_for_name(cur, empresa)
    contractor_id = contractor_id_for_name(cur, contractor)
    if not id_campo or not contractor_id:
        return None
    cur.execute(
        """
        INSERT INTO intranet.contratista_empresa
          (id_intranet, id_campo, company_id, updated_at)
        VALUES (%s, %s, %s, NOW())
        ON CONFLICT (id_intranet, id_campo) DO UPDATE
        SET company_id = EXCLUDED.company_id,
            updated_at = NOW()
        """,
        (contractor_id, id_campo, int(company_id)),
    )
    return billing_company(cur, contractor, empresa)
