// purchase_orders_tractorista.js — Odoo purchase order page for tractoristas

const fmtCLP = new Intl.NumberFormat('es-CL', { style: 'currency', currency: 'CLP', maximumFractionDigits: 0 });
const fmtNum2 = new Intl.NumberFormat('es-CL', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function fmtDate(s) {
  if (!s) return '–';
  const [y, m, d] = s.split('-');
  return `${d}/${m}/${y}`;
}

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

const TOTAL_NOTE = '<span class="tdt-desc-how">considera descuento de antigüedad (5 años)</span>';

function moneyCell(amount) {
  return `<td class="num">${fmtCLP.format(Number(amount || 0))}</td>`;
}

let _lastParams = null;

// Empresa de la barra global es el campo (nombre_campo). El enlace
// ?fil-empresa=TALAGANTE no trae sel-campo; sin esto la orden no genera.
function campoActual() {
  const empresa = document.getElementById('fil-empresa')?.value || '';
  const sel = document.getElementById('sel-campo');
  if (empresa && sel) {
    if (![...sel.options].some(o => o.value === empresa)) {
      const opt = document.createElement('option');
      opt.value = empresa;
      opt.textContent = empresa;
      sel.appendChild(opt);
    }
    sel.value = empresa;
    return empresa;
  }
  return sel?.value || empresa;
}

// ── Load filter dropdowns ────────────────────────────────────────────────
async function loadFilters() {
  try {
    const res = await fetch('/api/tarjas/tractorista/filters');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const { campos } = await res.json();

    const selCampo = document.getElementById('sel-campo');
    if (!selCampo) return;
    const keep = document.getElementById('fil-empresa')?.value || selCampo.value;
    selCampo.innerHTML = '<option value="">Seleccione campo…</option>' +
      campos.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
    if (keep) selCampo.value = keep;
  } catch (err) {
    showError('Error cargando filtros: ' + err.message);
  }
}

// ── Helpers ───────────────────────────────────────────────────────────────
function showError(msg) {
  const box = document.getElementById('error-box');
  box.textContent = msg;
  box.classList.remove('hidden');
}

function hideError() {
  document.getElementById('error-box').classList.add('hidden');
}

// ── Generate button ───────────────────────────────────────────────────────
async function generate() {
  const contractor = document.getElementById('fil-contratista').value;
  const campo      = campoActual();
  const dateFrom   = document.getElementById('fil-from').value;
  const dateTo     = document.getElementById('fil-to').value;

  hideError();
  document.getElementById('oc-document').style.display = 'none';

  if (!contractor || !campo || !dateFrom || !dateTo) {
    showError('Seleccione contratista, empresa y rango de fechas.');
    return;
  }
  if (dateFrom > dateTo) {
    showError('La fecha de inicio no puede ser posterior a la fecha de término.');
    return;
  }

  if (typeof showReportLoading === 'function') showReportLoading();
  const btn = document.getElementById('btn-generate');
  btn.disabled = true;
  btn.textContent = 'Generando…';

  try {
    const params = new URLSearchParams({
      contratista:    contractor,
      campo:          campo,
      fecha_inicio:   dateFrom,
      fecha_termino:  dateTo,
    });
    _lastParams = params.toString();
    if (typeof syncFiltersToURL === 'function') syncFiltersToURL(['sel-campo']);

    const res = await fetch('/api/tarjas/tractorista/preview?' + params);
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(body.detail || res.statusText);
    }
    const data = await res.json();

    if (!data.rows.length) {
      document.getElementById('oc-document').style.display = 'block';
      document.getElementById('empty-state').classList.remove('hidden');
      document.getElementById('pivot-section').innerHTML = '';
      document.getElementById('btn-odoo-export').disabled = true;
      document.getElementById('btn-pdf').disabled = true;
      document.getElementById('btn-pivot').disabled = true;
      return;
    }

    renderDocument(data);
    await loadPivotTable();
  } catch (err) {
    showError('Error al generar: ' + err.message);
  } finally {
    if (typeof hideReportLoading === 'function') hideReportLoading();
    btn.disabled = false;
    btn.textContent = 'Generar orden';
  }
}

document.getElementById('btn-generate').addEventListener('click', () => {
  generate();
});

// ── Tabla por operador (misma data que el Excel "Tabla por operador") ────
async function loadPivotTable() {
  const container = document.getElementById('pivot-section');
  container.innerHTML = '';
  if (!_lastParams) return;
  try {
    const res = await fetch('/api/tarjas/tractorista/pivot-preview?' + _lastParams);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    renderPivotTable(data);
  } catch (err) {
    container.innerHTML = `<div class="error-box">Error al cargar tabla por operador: ${esc(err.message)}</div>`;
  }
}

function renderPivotTable(data) {
  const container = document.getElementById('pivot-section');
  if (!data.dates.length) {
    container.innerHTML = '';
    return;
  }

  const headCols = data.columns.map(c => `<th class="num">${esc(c)}</th>`).join('');
  const bodyRows = data.dates.map(d => {
    const cells = data.columns.map(c => moneyCell(data.matrix[d][c])).join('');
    return `<tr>
      <td>${fmtDate(d)}</td>${cells}
      <td class="num"><strong>${fmtCLP.format(data.date_subtotal?.[d] ?? 0)}</strong></td>
      <td class="num"><strong>${fmtCLP.format(data.date_totals[d] ?? 0)}</strong></td>
    </tr>`;
  }).join('');
  const totalsRow = data.columns.map(c => `<td class="num"><strong>${fmtCLP.format(data.col_totals[c] ?? 0)}</strong></td>`).join('');

  container.innerHTML = `
    <div class="cc-section">
      <div class="cc-section-header">
        <span class="cc-section-title">Tabla por operador</span>
        <div class="cc-section-total">${fmtCLP.format(data.grand_total ?? 0)}</div>
      </div>
      <div class="oc-table-wrap">
        <table class="oc-table">
          <thead><tr>
            <th>Fecha</th>${headCols}
            <th class="num">Subtotal</th>
            <th class="num">Total${TOTAL_NOTE}</th>
          </tr></thead>
          <tbody>${bodyRows}</tbody>
          <tfoot><tr>
            <td><strong>Suma total</strong>${TOTAL_NOTE}</td>${totalsRow}
            <td class="num"><strong>${fmtCLP.format(data.subtotal_total ?? 0)}</strong></td>
            <td class="num"><strong>${fmtCLP.format(data.grand_total ?? 0)}</strong></td>
          </tr></tfoot>
        </table>
      </div>
    </div>`;
}

// ── Render preview document ───────────────────────────────────────────────
function renderDocument(data) {
  document.getElementById('doc-contractor').textContent = data.contratista;
  document.getElementById('doc-campo').textContent      = data.campo;
  document.getElementById('doc-week').textContent       =
    `${fmtDate(data.fecha_inicio)} — ${fmtDate(data.fecha_termino)}`;
  document.getElementById('doc-date-from').textContent  = fmtDate(data.fecha_inicio);
  document.getElementById('doc-date-to').textContent    = fmtDate(data.fecha_termino);
  document.getElementById('doc-grand-total').textContent = fmtCLP.format(data.total_monto);

  // Group rows by CC
  const groups = [];
  let currentCC = null, currentGroup = null;
  for (const r of data.rows) {
    if (r.cc !== currentCC) {
      currentCC = r.cc;
      currentGroup = { cc: r.cc, nombre: r.nombre_cc || '', rows: [] };
      groups.push(currentGroup);
    }
    currentGroup.rows.push(r);
  }

  const container = document.getElementById('cc-sections');
  container.innerHTML = '';

  for (const g of groups) {
    const ccSubtotal = g.rows.reduce((s, r) => s + (r.subtotal ?? r.total ?? 0), 0);
    const ccTotal    = g.rows.reduce((s, r) => s + (r.total ?? 0), 0);
    const ccJornadas = g.rows.reduce((s, r) => s + (r.horas ?? 0), 0);

    let rowsHtml = g.rows.map(r => `<tr>
      <td>${fmtDate(r.fecha)}</td>
      <td>${esc(r.labor ?? '')}</td>
      <td class="num">${r.precio_hora != null ? fmtCLP.format(r.precio_hora) : '—'}</td>
      <td class="num">${r.horas != null ? fmtNum2.format(r.horas) : '—'}</td>
      ${r.subtotal != null ? moneyCell(r.subtotal) : '<td class="num">—</td>'}
      ${r.total != null ? moneyCell(r.total) : '<td class="num">—</td>'}
    </tr>`).join('');

    const section = document.createElement('div');
    section.className = 'cc-section';
    section.dataset.cc = g.cc;
    section.innerHTML = `
      <div class="cc-section-header">
        <span class="cc-section-title">CC ${esc(String(g.cc ?? ''))}${g.nombre ? ' — ' + esc(g.nombre) : ''}</span>
        <div class="cc-section-total">${fmtCLP.format(ccTotal)}</div>
      </div>
      <div class="oc-table-wrap">
        <table class="oc-table">
          <thead><tr>
            <th>Fecha</th>
            <th>Labor</th>
            <th class="num">Valor unitario</th>
            <th class="num">Cantidad</th>
            <th class="num">Subtotal</th>
            <th class="num">Total${TOTAL_NOTE}</th>
          </tr></thead>
          <tbody>${rowsHtml}</tbody>
          <tfoot><tr>
            <td colspan="2"><strong>Total CC ${esc(String(g.cc ?? ''))}${g.nombre ? ' — ' + esc(g.nombre) : ''}</strong>${TOTAL_NOTE}</td>
            <td></td>
            <td class="num"><strong>${fmtNum2.format(ccJornadas)}</strong></td>
            <td class="num"><strong>${fmtCLP.format(ccSubtotal)}</strong></td>
            <td class="num"><strong>${fmtCLP.format(ccTotal)}</strong></td>
          </tr></tfoot>
        </table>
      </div>`;
    container.appendChild(section);
  }

  document.getElementById('empty-state').classList.add('hidden');
  document.getElementById('btn-odoo-export').disabled = false;
  document.getElementById('btn-pdf').disabled = false;
  document.getElementById('btn-pivot').disabled = false;
  document.getElementById('oc-document').style.display = 'block';
}

// ── PDF (tabla plana, todos los CC) ──────────────────────────────────────
document.getElementById('btn-pdf').addEventListener('click', async () => {
  if (!_lastParams) return;
  const btn = document.getElementById('btn-pdf');
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Generando PDF…';
  try {
    const res = await fetch('/api/tarjas/tractorista/download-pdf?' + _lastParams);
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(body.detail || res.statusText);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = window.exportDownloadName(res.headers.get('Content-Disposition'), 'reporte.pdf');
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (e) {
    showError('Error al generar PDF: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
});

// ── Pivot Excel (tabla por operador × fecha) ──────────────────────────────
document.getElementById('btn-pivot').addEventListener('click', async () => {
  if (!_lastParams) return;
  const btn = document.getElementById('btn-pivot');
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Generando…';
  try {
    const res = await fetch('/api/tarjas/tractorista/pivot-excel?' + _lastParams);
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(body.detail || res.statusText);
    }
    const blob = await res.blob();
    const disposition = res.headers.get('Content-Disposition') || '';
    const filename = window.exportDownloadName(disposition, 'tractorista.xlsx');
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (e) {
    showError('Error al generar tabla: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
});

// ── Export modal ──────────────────────────────────────────────────────────
const ccModal = {
  overlay:      () => document.getElementById('cc-sync-modal'),
  loading:      () => document.getElementById('cc-modal-loading'),
  content:      () => document.getElementById('cc-modal-content'),
  error:        () => document.getElementById('cc-modal-error'),
  rowsCount:    () => document.getElementById('cc-rows-count'),
  exclCount:    () => document.getElementById('cc-excluded-count'),
  exclChip:     () => document.getElementById('cc-excluded-chip'),
  exclCountMsg: () => document.getElementById('cc-excluded-count-msg'),
  archivedAlert:() => document.getElementById('cc-archived-alert'),
  previewTbody: () => document.getElementById('cc-preview-tbody'),
  previewTfoot: () => document.getElementById('cc-preview-tfoot'),
};

async function loadExportPreview() {
  ccModal.loading().style.display = 'flex';
  ccModal.content().classList.add('hidden');
  ccModal.error().classList.add('hidden');
  try {
    const res = await fetch('/api/tarjas/tractorista/export-preview?' + _lastParams);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    const okRows   = data.rows     ?? [];
    const exclRows = data.excluded ?? [];

    ccModal.rowsCount().textContent = okRows.length;
    ccModal.exclCount().textContent = exclRows.length;
    ccModal.exclChip().style.display = exclRows.length > 0 ? '' : 'none';
    if (exclRows.length > 0) {
      ccModal.exclCountMsg().textContent = exclRows.length;
      ccModal.archivedAlert().classList.remove('hidden');
    } else {
      ccModal.archivedAlert().classList.add('hidden');
    }

    let totalQty = 0;
    const okHtml = okRows.map(r => {
      totalQty += r.qty ?? 0;
      return `<tr>
        <td>${esc(r.product_id ?? '–')}</td>
        <td class="num">${fmtNum2.format(r.qty ?? 0)}</td>
        <td class="cc-analytic">${esc(r.analytic_distribution ?? '–')}</td>
        <td class="num">${fmtCLP.format(r.price_unit ?? 0)}</td>
        <td><span class="cc-badge cc-badge-ok">OK</span></td>
      </tr>`;
    }).join('');
    const exclHtml = exclRows.map(r => `<tr class="cc-row-error">
      <td>${esc(r.product_id ?? '–')}</td>
      <td class="num">${fmtNum2.format(r.qty ?? 0)}</td>
      <td class="cc-analytic">${esc(r.analytic_distribution ?? '–')}</td>
      <td class="num">${fmtCLP.format(r.price_unit ?? 0)}</td>
      <td><span class="cc-badge cc-badge-archived" title="${esc(r.reason ?? '')}">⚠ Sin mapeo</span></td>
    </tr>`).join('');

    if (okRows.length + exclRows.length === 0) {
      ccModal.previewTbody().innerHTML = '<tr><td colspan="5" style="text-align:center;color:#94a3b8;padding:24px">Sin líneas para este período</td></tr>';
      ccModal.previewTfoot().innerHTML = '';
    } else {
      ccModal.previewTbody().innerHTML = okHtml + exclHtml;
      ccModal.previewTfoot().innerHTML = `<tr><td><strong>Total exportable</strong></td><td class="num">${fmtNum2.format(totalQty)}</td><td></td><td></td><td></td></tr>`;
    }

    ccModal.loading().style.display = 'none';
    ccModal.content().classList.remove('hidden');
  } catch (e) {
    ccModal.loading().style.display = 'none';
    const el = ccModal.error();
    el.innerHTML = '<span>⚠️</span> Error al cargar vista previa: ' + esc(e.message);
    el.classList.remove('hidden');
  }
}

function openCCModal() {
  ccModal.overlay().classList.remove('hidden');
  document.body.style.overflow = 'hidden';
  loadExportPreview();
}

function closeCCModal() {
  ccModal.overlay().classList.add('hidden');
  document.body.style.overflow = '';
}

document.getElementById('btn-odoo-export').addEventListener('click', () => {
  if (!_lastParams) return;
  openCCModal();
});

document.getElementById('btn-cc-cancel').addEventListener('click', closeCCModal);
document.getElementById('btn-cc-modal-close').addEventListener('click', closeCCModal);
ccModal.overlay().addEventListener('click', e => { if (e.target === ccModal.overlay()) closeCCModal(); });

document.getElementById('btn-cc-proceed').addEventListener('click', async () => {
  closeCCModal();
  const btn = document.getElementById('btn-odoo-export');
  btn.disabled = true;
  btn.textContent = 'Generando archivo…';
  try {
    const res = await fetch('/api/tarjas/tractorista/odoo-export?' + _lastParams);
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(body.detail || res.statusText);
    }
    const blob = await res.blob();
    const disposition = res.headers.get('Content-Disposition') || '';
    const filename = window.exportDownloadName(disposition, 'odoo.xlsx');
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    URL.revokeObjectURL(url);
  } catch (e) {
    showError('Error al exportar: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Exportar archivo Odoo';
  }
});


// ── Init ──────────────────────────────────────────────────────────────────
loadFilters().then(async () => {
  if (window.globalFiltersReady) await window.globalFiltersReady;
  autoTriggerFromURL(['sel-campo'], () => {
    const contractor = document.getElementById('fil-contratista')?.value;
    const campo = campoActual();
    const dateFrom = document.getElementById('fil-from')?.value;
    const dateTo = document.getElementById('fil-to')?.value;
    if (!contractor || !campo || !dateFrom || !dateTo) return;
    return generate();
  });
});
