// purchase_orders.js — Purchase Order page logic

const fmtCLP = new Intl.NumberFormat('es-CL', { style: 'currency', currency: 'CLP', maximumFractionDigits: 0 });
const fmtPct = v => (v != null ? Number(v).toFixed(1) + '%' : '–');

function fmtDate(s) {
  if (!s) return '–';
  const [y, m, d] = s.split('-');
  return `${d}/${m}/${y}`;
}

function esc(str) {
  return String(str)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function cosechaDetalleHtml(detalle, adicional) {
  const lines = [];
  const piso = Number(detalle?.piso) || 0;
  if (piso) lines.push(`piso ${fmtCLP.format(piso)}`);
  const precios = detalle?.precios || {};
  for (const price of Object.keys(precios).sort((a, b) => Number(a) - Number(b))) {
    const qty = Number(precios[price]) || 0;
    if (qty) lines.push(`${qty} × ${fmtCLP.format(Number(price))}`);
  }
  const extra = Number(adicional) || 0;
  if (extra) lines.push(`adicional ${fmtCLP.format(extra)}`);
  if (!lines.length) return '';
  return `<span class="cosecha-detail">${lines.map(esc).join('<br>')}</span>`;
}

const PAYMENT_TYPE_LABELS = { 'trato': 'A Trato', 'Al dia': 'Al Día' };
const PAYMENT_TYPE_BADGE  = { 'trato': 'badge-trato', 'Al dia': 'badge-aldia' };

let chartInstance = null;
let _lastParams = null;

// ── Load filter dropdowns ────────────────────────────────────────────────
async function loadFilters() {
  if (window.globalFiltersReady) await window.globalFiltersReady;
}

function globalVal(id) {
  return document.getElementById(id)?.value || '';
}

// ── Generate ─────────────────────────────────────────────────────────────
async function generate() {
  const contractor = globalVal('fil-contratista');
  const company    = globalVal('fil-empresa');
  const dateFrom   = globalVal('fil-from');
  const dateTo     = globalVal('fil-to');

  hideError();
  document.getElementById('oc-document').style.display = 'none';
  document.getElementById('empty-box').classList.add('hidden');

  if (!contractor || !company || !dateFrom || !dateTo) {
    showError('Seleccione contratista, empresa y rango de fechas.');
    return;
  }
  if (dateFrom > dateTo) {
    showError('La fecha de inicio no puede ser posterior a la fecha de término.');
    return;
  }

  const btn = document.getElementById('btn-generate');
  btn.disabled = true;
  btn.textContent = 'Generando…';
  if (typeof showReportLoading === 'function') showReportLoading();

  try {
    const params = new URLSearchParams({
      contratista: contractor,
      empresa: company,
      fecha_inicio: dateFrom,
      fecha_termino: dateTo,
    });
    _lastParams = params.toString();
    const res = await fetch('/api/purchase-orders?' + params);
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(body.detail || res.statusText);
    }
    const data = await res.json();
    const { header, rows, cosecha } = data;
    const cosechaLines = cosecha?.lines || [];

    if ((!header || !rows.length) && !cosechaLines.length) {
      document.getElementById('empty-box').classList.remove('hidden');
      return;
    }

    renderDocument(header, rows, cosecha);
    fillBillCompanies(data.companies || header?.companies, data.company_id || header?.company_id);
    if (typeof syncFiltersToURL === 'function') syncFiltersToURL(FILTER_IDS);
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

// ── Render document ──────────────────────────────────────────────────────
function renderDocument(h, rows, cosecha) {
  const cosechaTotal = Number(cosecha?.total_empresa ?? cosecha?.total) || 0;
  const pagar = (Number(h.total) || 0) + cosechaTotal;
  document.getElementById('doc-company').textContent    = h.legal_name || h.company;
  const farm = document.getElementById('doc-farm');
  if (farm) farm.textContent = h.company || '';
  document.getElementById('doc-contractor').textContent = h.contractor;
  const billTo = document.getElementById('doc-bill-to');
  if (billTo) billTo.textContent = h.legal_name || 'Sin asignar';
  document.getElementById('doc-week').textContent =
    `Semana desde ${fmtDate(h.date_from)} al ${fmtDate(h.date_to)}`;
  document.getElementById('doc-date-from').textContent = fmtDate(h.date_from);
  document.getElementById('doc-date-to').textContent   = fmtDate(h.date_to);
  document.getElementById('doc-grand-total').textContent = fmtCLP.format(pagar);

  document.getElementById('doc-glosa').textContent =
    `SERVICIOS DE LABORES AGRÍCOLAS SEMANA DEL ${fmtDate(h.date_from)} AL ${fmtDate(h.date_to)}`;

  const trato = (Number(h.total_trato) || 0) + (Number(cosecha?.pago_trato_empresa ?? cosecha?.pago_trato) || 0);
  const alDia = (Number(h.total_al_dia) || 0) + (Number(cosecha?.pago_al_dia_empresa ?? cosecha?.pago_al_dia) || 0);
  document.getElementById('doc-total-trato').textContent = fmtCLP.format(trato);
  document.getElementById('doc-total-aldia').textContent = fmtCLP.format(alDia);
  document.getElementById('doc-total').textContent       = fmtCLP.format(pagar);

  renderChart(pagar ? trato / pagar * 100 : 0, pagar ? alDia / pagar * 100 : 0);

  const grand = rows.reduce((s, r) => s + (Number(r.total_labor) || 0), 0) + cosechaTotal;
  const tbody = document.getElementById('doc-tbody');
  tbody.innerHTML = '';
  for (const row of rows) {
    const tipo     = row.tipo_pago || '';
    const label    = PAYMENT_TYPE_LABELS[tipo] || tipo;
    const badgeCls = PAYMENT_TYPE_BADGE[tipo]  || 'badge-aldia';
    const amount   = Number(row.total_labor) || 0;
    const pctVal   = grand > 0
      ? amount / grand * 100
      : (row.pct_pago != null ? row.pct_pago : null);

    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span class="badge ${badgeCls}">${esc(label)}</span></td>
      <td>${esc(String(row['CC'] ?? ''))}</td>
      <td>${esc(row['Nombre CC'] || '—')}</td>
      <td>${esc(row['Nombre Labor'] ?? '')}</td>
      <td class="num">${row.jornadas ?? ''}</td>
      <td class="num">${fmtCLP.format(row.total_unitario ?? 0)}</td>
      <td class="num">${fmtCLP.format(amount)}</td>
      <td class="num">${fmtPct(pctVal)}</td>
    `;
    tbody.appendChild(tr);
  }
  for (const line of cosecha?.lines || []) {
    const amount = Number(line.total_labor) || 0;
    const pctVal = grand > 0 ? amount / grand * 100 : null;
    const tipo = line.tipo_pago || (line.al_dia ? 'Al dia' : 'trato');
    const label = PAYMENT_TYPE_LABELS[tipo] || tipo;
    const badgeCls = PAYMENT_TYPE_BADGE[tipo] || 'badge-aldia';
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span class="badge ${badgeCls}">${esc(label)}</span></td>
      <td>${esc(line.CC || line.cc || '')}</td>
      <td>${esc(line['Nombre CC'] || line.cultivo || line.cuartel || '—')}</td>
      <td>${esc(line['Nombre Labor'] || line.labor || '')}${cosechaDetalleHtml(line.detalle, line.adicional)}</td>
      <td class="num">${line.jornadas != null ? line.jornadas : '—'}</td>
      <td class="num">${line.total_unitario != null ? fmtCLP.format(line.total_unitario) : '—'}</td>
      <td class="num">${fmtCLP.format(amount)}</td>
      <td class="num">${fmtPct(pctVal)}</td>
    `;
    tbody.appendChild(tr);
  }

  document.getElementById('oc-document').style.display = 'block';
  const btnExport = document.getElementById('btn-odoo-export');
  btnExport.disabled = false;
}

function renderChart(pctTrato, pctAlDia) {
  if (chartInstance) { chartInstance.destroy(); chartInstance = null; }
  chartInstance = new Chart(
    document.getElementById('doc-chart').getContext('2d'),
    {
      type: 'doughnut',
      data: {
        labels: ['A Trato', 'Al Día'],
        datasets: [{
          data: [pctTrato ?? 0, pctAlDia ?? 0],
          backgroundColor: ['#3b82f6', '#22c55e'],
          borderWidth: 2,
        }]
      },
      options: {
        cutout: '60%',
        plugins: {
          legend: { position: 'right', labels: { font: { size: 11 }, boxWidth: 12 } },
          tooltip: { callbacks: { label: c => `${c.label}: ${Number(c.parsed).toFixed(1)}%` } },
        },
      }
    }
  );
}

// ── Utils ────────────────────────────────────────────────────────────────
function showError(msg) {
  const el = document.getElementById('error-box');
  el.textContent = msg;
  el.classList.remove('hidden');
}
function hideError() {
  document.getElementById('error-box').classList.add('hidden');
}

// ── CC Sync Modal ────────────────────────────────────────────────────────

const ccModal = {
  overlay:      () => document.getElementById('cc-sync-modal'),
  loading:      () => document.getElementById('cc-modal-loading'),
  content:      () => document.getElementById('cc-modal-content'),
  error:        () => document.getElementById('cc-modal-error'),
  lastSync:     () => document.getElementById('cc-last-sync'),
  archivedAlert:() => document.getElementById('cc-archived-alert'),
  exclCountMsg: () => document.getElementById('cc-excluded-count-msg'),
  bqAlert:      () => document.getElementById('cc-bq-unavail-alert'),
  rowsCount:    () => document.getElementById('cc-rows-count'),
  exclCount:    () => document.getElementById('cc-excluded-count'),
  exclChip:     () => document.getElementById('cc-excluded-chip'),
  previewTbody: () => document.getElementById('cc-preview-tbody'),
  previewTfoot: () => document.getElementById('cc-preview-tfoot'),
  btnSync:      () => document.getElementById('btn-cc-do-sync'),
  btnProceed:   () => document.getElementById('btn-cc-proceed'),
};

function formatSyncDate(isoStr) {
  if (!isoStr) return 'Nunca';
  try {
    const d = new Date(isoStr + 'Z');
    const diff = Math.floor((Date.now() - d) / 60000);
    if (diff < 1)  return 'Hace un momento';
    if (diff < 60) return `Hace ${diff} minutos`;
    const h = Math.floor(diff / 60);
    if (h < 24)   return `Hace ${h} hora${h > 1 ? 's' : ''}`;
    const days = Math.floor(h / 24);
    return `Hace ${days} día${days > 1 ? 's' : ''} — ${d.toLocaleDateString('es-CL', { day:'numeric', month:'short', year:'numeric' })}`;
  } catch {
    return isoStr;
  }
}

async function loadExportPreview() {
  ccModal.loading().style.display = 'flex';
  ccModal.content().classList.add('hidden');
  ccModal.error().classList.add('hidden');

  try {
    const res = await fetch('/api/tarjas/export-preview?' + _lastParams, {
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    });
    if (res.status === 401) throw new Error('La sesión expiró. Recarga la página.');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    ccModal.lastSync().textContent = formatSyncDate(data.last_sync);

    const okRows   = data.rows     ?? [];
    const exclRows = data.excluded ?? [];
    const totalRows = okRows.length + exclRows.length;

    // Summary chips
    ccModal.rowsCount().textContent = okRows.length;
    ccModal.exclCount().textContent = exclRows.length;
    ccModal.exclChip().style.display = exclRows.length > 0 ? '' : 'none';

    // Alerts
    if (!data.bq_available) {
      ccModal.bqAlert().classList.remove('hidden');
      ccModal.archivedAlert().classList.add('hidden');
      ccModal.btnSync().disabled = true;
    } else {
      ccModal.bqAlert().classList.add('hidden');
      if (exclRows.length > 0) {
        ccModal.exclCountMsg().textContent = exclRows.length;
        ccModal.archivedAlert().classList.remove('hidden');
        ccModal.btnSync().disabled = false;
      } else {
        ccModal.archivedAlert().classList.add('hidden');
        ccModal.btnSync().disabled = true;
      }
    }

    // Render analytic_distribution highlighting archived IDs in red
    function renderAnalytic(raw, archivedIds) {
      if (!raw || raw === '–') return '–';
      const archived = new Set(archivedIds ?? []);
      try {
        const obj = JSON.parse(raw);
        return Object.entries(obj).map(([id, pct]) => {
          const val = `"${id}": ${Number(pct).toFixed(2)}`;
          return archived.has(id)
            ? `<span class="cc-id-error" title="CC archivado">${esc(val)}</span>`
            : esc(val);
        }).join(', ');
      } catch {
        return esc(raw);
      }
    }

    // Unified table: ok rows then excluded rows
    let totalQty = 0, totalAmt = 0;

    const okHtml = okRows.map(r => {
      totalQty += r.qty ?? 0;
      totalAmt += r.total ?? 0;
      return `<tr>
        <td>${esc(r.product_id ?? '–')}</td>
        <td class="num">${r.qty ?? 0}</td>
        <td class="cc-analytic">{${renderAnalytic(r.analytic_distribution, [])}}</td>
        <td class="num">${Number(r.price_unit ?? 0).toLocaleString('es-CL')}</td>
        <td><span class="cc-badge cc-badge-ok">OK</span></td>
      </tr>`;
    }).join('');

    const exclHtml = exclRows.map(r => `<tr class="cc-row-error">
      <td>${esc(r.product_id ?? '–')}</td>
      <td class="num">${r.qty ?? 0}</td>
      <td class="cc-analytic">{${renderAnalytic(r.analytic_distribution, r.archived_ids ?? [])}}</td>
      <td class="num">${Number(r.price_unit ?? 0).toLocaleString('es-CL')}</td>
      <td><span class="cc-badge cc-badge-archived" title="${esc(r.reason ?? '')}">⚠ Incompleta</span></td>
    </tr>`).join('');

    if (totalRows === 0) {
      ccModal.previewTbody().innerHTML = '<tr><td colspan="5" style="text-align:center;color:#94a3b8;padding:24px">Sin líneas para este período</td></tr>';
      ccModal.previewTfoot().innerHTML = '';
    } else {
      ccModal.previewTbody().innerHTML = okHtml + exclHtml;
      const totalClp = data.total_ok_clp ?? 0;
      const totalClpFmt = Math.round(totalClp).toLocaleString('es-CL');
      ccModal.previewTfoot().innerHTML = `<tr>
        <td><strong>Total exportable</strong></td>
        <td class="num">${totalQty}</td>
        <td></td>
        <td class="num"><strong>$${totalClpFmt}</strong></td>
        <td></td>
      </tr>`;
    }

    ccModal.loading().style.display = 'none';
    ccModal.content().classList.remove('hidden');
  } catch (e) {
    ccModal.loading().style.display = 'none';
    const el = ccModal.error();
    el.innerHTML = '<span class="cc-alert-icon">⚠️</span> Error al cargar vista previa: ' + esc(e.message);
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

// Sync now button
ccModal.btnSync().addEventListener('click', async () => {
  const btn = ccModal.btnSync();
  btn.disabled = true;
  btn.textContent = 'Sincronizando…';
  ccModal.error().classList.add('hidden');

  try {
    const res = await fetch('/api/tarjas/sync-cc', { method: 'POST' });
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(body.detail || res.statusText);
    }
    const data = await res.json();
    // Refresh preview after sync
    await loadExportPreview();
    if (data.fixed > 0) {
      const successEl = document.createElement('div');
      successEl.className = 'cc-alert cc-alert-success';
      successEl.innerHTML = `<span class="cc-alert-icon">✅</span><div>${data.message}</div>`;
      ccModal.content().insertBefore(successEl, ccModal.content().firstChild);
      setTimeout(() => successEl.remove(), 6000);
    }
  } catch (e) {
    const el = ccModal.error();
    el.textContent = '⚠️ Error en la sincronización: ' + e.message;
    el.classList.remove('hidden');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Sincronizar ahora';
  }
});

// Proceed with export
ccModal.btnProceed().addEventListener('click', async () => {
  closeCCModal();
  await doOdooExport();
});

// Close modal
document.getElementById('btn-cc-cancel').addEventListener('click', closeCCModal);
document.getElementById('btn-cc-modal-close').addEventListener('click', closeCCModal);
ccModal.overlay().addEventListener('click', e => {
  if (e.target === ccModal.overlay()) closeCCModal();
});

// ── Odoo export ──────────────────────────────────────────────────────────

async function doOdooExport() {
  if (!_lastParams) return;
  const btn = document.getElementById('btn-odoo-export');
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Generando archivo…';
  try {
    const res = await fetch('/api/purchase-orders/odoo-export?' + _lastParams);
    if (!res.ok) throw new Error('Error al generar el archivo');
    const excludedAmount = parseInt(res.headers.get('X-Excluded-Amount') || '0');
    const blob = await res.blob();
    const disposition = res.headers.get('Content-Disposition') || '';
    const match = disposition.match(/filename="?([^"]+)"?/);
    const filename = match ? match[1] : 'odoo-export.xlsx';
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    if (excludedAmount > 0) {
      const fmt = new Intl.NumberFormat('es-CL', { style: 'currency', currency: 'CLP', maximumFractionDigits: 0 });
      alert(`⚠️ Advertencia: ${fmt.format(excludedAmount)} fueron excluidos del archivo porque hay labores o centros de costo sin mapear en Odoo.`);
    }
  } catch (e) {
    alert('Error al exportar: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}

document.getElementById('btn-odoo-export').addEventListener('click', () => {
  if (!_lastParams) return;
  openCCModal();
});

function fillBillCompanies(companies, selected) {
  const select = document.getElementById('doc-bill-company');
  if (!select) return;
  select.innerHTML = (companies || []).map(item => {
    const id = String(item.company_id);
    return `<option value="${esc(id)}">${esc(item.nombre)}</option>`;
  }).join('');
  if (selected) select.value = String(selected);
}

async function saveBillCompany() {
  const select = document.getElementById('doc-bill-company');
  const contratista = globalVal('fil-contratista');
  const empresa = globalVal('fil-empresa');
  if (!select || !select.value || !contratista || !empresa) return;
  const chosen = (select.options[select.selectedIndex] || {}).textContent || '';
  const company = document.getElementById('doc-company');
  if (company) company.textContent = chosen;
  const billTo = document.getElementById('doc-bill-to');
  if (billTo) billTo.textContent = chosen || 'Sin asignar';
  try {
    const res = await fetch('/api/odoo/facturacion/empresa', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        contratista,
        empresa,
        company_id: Number(select.value),
      }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(typeof data.detail === 'string' ? data.detail : 'No se pudo guardar la empresa');
    }
  } catch (err) {
    showError(err.message);
  }
}

document.getElementById('btn-print-pdf').addEventListener('click', () => {
  if (!_lastParams) return;
  const params = new URLSearchParams(_lastParams);
  const company = document.getElementById('doc-bill-company');
  if (company && company.value) params.set('company_id', company.value);
  window.open('/api/purchase-orders/print-pdf?' + params, '_blank');
});

document.getElementById('doc-bill-company').addEventListener('change', saveBillCompany);

// ── URL filter sync ───────────────────────────────────────────────────────
const FILTER_IDS = ['fil-from', 'fil-to', 'fil-contratista', 'fil-empresa'];

// Sync URL when user generates a document (secondary listener on btn-generate)
document.getElementById('btn-generate').addEventListener('click', () => {
  if (globalVal('fil-contratista') && globalVal('fil-empresa')) {
    syncFiltersToURL(FILTER_IDS);
  }
});

// ── Init ─────────────────────────────────────────────────────────────────
loadFilters().then(() => {
  autoTriggerFromURL(FILTER_IDS, () => {
    if (!globalVal('fil-contratista') || !globalVal('fil-empresa') || !globalVal('fil-from') || !globalVal('fil-to')) return;
    return generate();
  });
});
