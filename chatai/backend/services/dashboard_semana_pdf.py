"""PDF of the dashboard close week panel (xhtml2pdf HTML).

Takes the same payload as GET /api/dashboard/semana. Money is already
Costo Empresa from tarjas_empresa; harvest stays piece rate and floor.
"""

from __future__ import annotations

from html import escape


def _clp(value) -> str:
    if value is None:
        return "—"
    return "$" + f"{round(float(value)):,}".replace(",", ".")


def _date(iso: str | None) -> str:
    if not iso:
        return "—"
    y, m, d = iso.split("-")
    return f"{d}/{m}/{y}"


def _change(now, before) -> str:
    if not before:
        return "—"
    pct = (float(now) - float(before)) / float(before) * 100
    # Helvetica in xhtml2pdf has no arrow glyphs: use the sign.
    arrow = "+" if pct >= 0 else "-"
    color = "#b91c1c" if pct >= 0 else "#16a34a"
    return f'<span style="color:{color}">{arrow}{abs(pct):.1f} %</span>'


def render(data: dict, empresa: str | None, contratista: str | None, logo_b64: str) -> str:
    w = data["semana"]
    title = "Semana de cierre en curso" if data.get("en_curso") else "Semana de cierre"
    filtros = []
    if empresa:
        filtros.append(f"<b>Empresa:</b> {escape(empresa)}")
    if contratista:
        filtros.append(f"<b>Contratista:</b> {escape(contratista)}")
    filtros_html = " · ".join(filtros) or "Todas las empresas y contratistas"

    cal_days = (data.get("calendario") or {}).get("dias") or []
    day_rows = []
    for i, d in enumerate(data["dias"]):
        cal = cal_days[i] if i < len(cal_days) else {}
        if d["futuro"]:
            total, nota = "", ""
        else:
            total = _clp(d["total"])
            notas = []
            if cal.get("faltan_datos"):
                notas.append("Faltan datos")
            if cal.get("alertas"):
                notas.append("Sin tarjas: " + ", ".join(cal["alertas"]))
            nota = escape(" · ".join(notas))
        contratistas = escape(", ".join(cal.get("contratistas") or []))
        day_rows.append(
            f"<tr><td>Día {d['dia']} · {escape(d['etiqueta'])}</td>"
            f"<td>{_date(d['fecha'])}</td><td class='num'>{total}</td>"
            f"<td>{contratistas}</td><td class='warn'>{nota}</td></tr>"
        )

    campo_rows = []
    for c in data.get("campos") or []:
        campo_rows.append(
            f"<tr class='campo'><td>{escape(c['campo'])}</td>"
            f"<td class='num'>{_clp(c['total'])}</td>"
            f"<td class='num'>{_change(c['total'], c.get('anterior'))}</td></tr>"
        )
        for r in c["contratistas"]:
            campo_rows.append(
                f"<tr><td class='sub'>{escape(r['contratista'])}</td>"
                f"<td class='num'>{_clp(r['total'])}</td>"
                f"<td class='num'>{_change(r['total'], r.get('anterior'))}</td></tr>"
            )
    if not campo_rows:
        campo_rows.append("<tr><td colspan='3'>Sin tarjas registradas en la semana</td></tr>")

    odoo = data.get("odoo_pendientes") or []
    odoo_html = ""
    if odoo:
        rows = "".join(
            f"<tr><td>{escape(r['campo'] or '')}</td><td>{escape(r['contratista'] or '')}</td>"
            f"<td>{escape(r['labor'] or '')}</td><td>{escape(str(r['cc'] or ''))}</td>"
            f"<td>{escape(r['motivo'])}</td><td class='num'>{r['filas']}</td></tr>"
            for r in odoo
        )
        odoo_html = f"""
        <h3 class="warn">Antes del cierre: líneas que no entrarían al export Odoo</h3>
        <table><tr><th>Campo</th><th>Contratista</th><th>Labor</th><th>CC</th>
        <th>Motivo</th><th class="num">Filas</th></tr>{rows}</table>"""

    cosecha = data.get("cosecha") or []
    cosecha_html = ""
    if cosecha:
        rows = "".join(
            f"<tr><td>{escape(r['predio'])}</td><td class='num'>{r['capachos']}</td>"
            f"<td class='num'>{r['personas']}</td>"
            f"<td class='num'>{r.get('capachos_persona_dia') or '—'}</td>"
            f"<td class='num'>{' / '.join(_clp(p) for p in r.get('precio_vigente') or []) or '—'}</td>"
            f"<td class='num'>{_clp(r['trato'])}</td><td class='num'>{_clp(r['piso'])}</td></tr>"
            for r in cosecha
        )
        cosecha_html = f"""
        <h3>Cosecha de la semana</h3>
        <table><tr><th>Campo</th><th class="num">Capachos</th><th class="num">Personas</th>
        <th class="num">Capachos por persona/día</th><th class="num">Precio vigente</th>
        <th class="num">Monto trato</th><th class="num">Piso</th></tr>{rows}</table>
        <p class="note">Montos de cosecha en CLP del trato y piso diario. No se suman al Costo empresa de tarjas.</p>"""

    proj = data.get("proyeccion")
    ultimo = w.get("ultimo_dia")
    return f"""<html><head><meta charset="utf-8"><style>
    @page {{ size: A4 landscape; margin: 1.2cm; }}
    body {{ font-family: Helvetica; font-size: 9pt; color: #1a1a1a; }}
    h1 {{ font-size: 15pt; margin: 0; }} h3 {{ font-size: 11pt; margin: 14px 0 4px; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th {{ text-align: left; font-size: 8pt; color: #6b5d4a; border-bottom: 1px solid #ccc; padding: 3px; }}
    td {{ padding: 3px; border-bottom: 1px solid #eee; }}
    .num {{ text-align: right; }} .campo td {{ font-weight: bold; background: #f5f3ef; }}
    .sub {{ padding-left: 14px; }} .warn {{ color: #b91c1c; }}
    .kpi td {{ border: none; vertical-align: top; }} .kv {{ font-size: 14pt; font-weight: bold; }}
    .note {{ font-size: 8pt; color: #6b5d4a; }}
    </style></head><body>
    <table class="kpi"><tr>
      <td><h1>{title}</h1>{_date(w['inicio'])} — {_date(w['termino'])}<br/>{filtros_html}</td>
      <td class="num"><img src="data:image/png;base64,{logo_b64}" width="110"/></td>
    </tr></table>
    <table class="kpi"><tr>
      <td>Costo empresa acumulado (registrado)<br/><span class="kv">{_clp(data['acumulado'])}</span><br/>
          {_date(w['inicio'])} a {_date(ultimo)} · día {w['transcurridos']} de 7</td>
      <td>Semana anterior, misma ventana<br/><span class="kv">{_clp(data['anterior_misma_ventana'])}</span><br/>
          {_change(data['acumulado'], data['anterior_misma_ventana'])} esta semana</td>
      <td>Semana cerrada anterior (7 días)<br/><span class="kv">{_clp(data['anterior_total'])}</span><br/>
          {_date(w['anterior_inicio'])} a {_date(w['anterior_termino'])}</td>
      <td>Proyección al martes<br/><span class="kv">{_clp(proj)}</span><br/>
          {_change(proj, data['anterior_total']) if proj is not None else ''} vs cerrada</td>
    </tr></table>
    <h3>Días</h3>
    <table><tr><th>Día</th><th>Fecha</th><th class="num">Costo empresa</th>
    <th>Contratistas con tarjas</th><th>Avisos</th></tr>{''.join(day_rows)}</table>
    <h3>Por campo y contratista</h3>
    <table><tr><th>Campo / contratista</th><th class="num">Costo empresa</th>
    <th class="num">vs semana anterior</th></tr>{''.join(campo_rows)}</table>
    <p class="note">Suma todas las tarjas registradas, aprobadas o no. Trato × 1,45; Al día × 1,50; otros × 1,0. Sin tractoristas.</p>
    {odoo_html}{cosecha_html}
    </body></html>"""
