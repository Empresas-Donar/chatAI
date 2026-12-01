// tarjas_general_tractorista.js — General tractorista overview

const fmtCLP = new Intl.NumberFormat('es-CL', {
  style: 'currency', currency: 'CLP', maximumFractionDigits: 0
});
const fmtCLPDec = new Intl.NumberFormat('es-CL', {
  style: 'currency', currency: 'CLP', minimumFractionDigits: 2, maximumFractionDigits: 2
});

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function toISO(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

let chartInstance = null;

const CHART_COLORS = [
  '#3b82f6', '#f97316', '#8b5cf6', '#10b981', '#ef4444',
  '#06b6d4', '#f59e0b', '#ec4899', '#6366f1', '#14b8a6'
];

function initDates() {
  const fromEl = document.getElementById('fil-from');
  const toEl = document.getElementById('fil-to');
  if (fromEl && fromEl.value && toEl && toEl.value) return;
  if (typeof currentWeekRange !== 'function') return;
  const w = currentWeekRange();
  fromEl.value = w.from;
  toEl.value = w.to;
}

async function loadFilters() {
  try {
    const res = await fetch('/api/tarjas/general-tractorista/filters');
    const data = await res.json();
    fillSelect('fil-cc', data.centros_costo, 'Todos');
    fillSelect('fil-labor', data.labores, 'Todas');
    if (data.maquinas && data.maquinas.length) {
      fillSelect('fil-maquina', data.maquinas, 'Todas');
      document.getElementById('maquina-filter-wrap').style.display = '';
    }
  } catch (e) {
    console.error('Error loading filters:', e);
  }
}

function fillSelect(id, items, defaultLabel) {
  const sel = document.getElementById(id);
  if (!sel || !Array.isArray(items) || !items.length) return;
  fillSelectOptions(sel, items, defaultLabel);
}

async function queryData() {
  const from = document.getElementById('fil-from').value;
  const to   = document.getElementById('fil-to').value;
  if (!from || !to) return;

  const params = new URLSearchParams({ fecha_inicio: from, fecha_termino: to });
  const add = (key, id) => {
    const v = document.getElementById(id)?.value;
    if (v) params.append(key, v);
  };
  add('centro_costo', 'fil-cc');
  add('labor', 'fil-labor');
  add('maquina', 'fil-maquina');
  add('contratista', 'fil-contratista');
  add('empresa', 'fil-empresa');

  const btn = document.getElementById('btn-apply');
  btn.disabled = true;
  btn.textContent = 'Cargando…';
  let _hasData = false;

  try {
    const res = await fetch('/api/tarjas/general-tractorista?' + params);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    const hasData = data.labor_summary.length || data.person_ranking.length;
    if (!hasData) {
      hide('tables-section'); hide('chart-section');
      show('empty-state');
      return;
    }

    hide('empty-state');
    renderLaborTable(data.labor_summary);
    renderRanking(data.person_ranking);
    renderChart(data.chart_data);
    show('tables-section'); show('chart-section');
    _hasData = true;
  } catch (e) {
    console.error('Query error:', e);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Consultar';
    setDownloadEnabled(_hasData);
  }
}

function show(id) { document.getElementById(id).style.display = ''; }
function hide(id) { document.getElementById(id).style.display = 'none'; }

const TOTAL_NOTE = '<span class="tdt-desc-how">considera descuento de antigüedad (5 años)</span>';

function moneyTd(amount) {
  return `<td class="num">${fmtCLP.format(Number(amount || 0))}</td>`;
}

function renderLaborTable(rows) {
  document.getElementById('labor-tbody').innerHTML = rows.map(r => `<tr>
    <td class="cell-labor" title="${esc(r.labor)}">${esc(r.labor)}</td>
    <td class="num">${fmtCLPDec.format(r.avg_rate)}</td>
    ${moneyTd(r.subtotal)}
    ${moneyTd(r.total)}
  </tr>`).join('');
  const sub = rows.reduce((s, r) => s + Number(r.subtotal || 0), 0);
  const sum = rows.reduce((s, r) => s + Number(r.total || 0), 0);
  document.getElementById('labor-tfoot').innerHTML = `<tr>
    <td>Suma total${TOTAL_NOTE}</td><td></td>
    <td class="num">${fmtCLP.format(sub)}</td>
    <td class="num">${fmtCLP.format(sum)}</td>
  </tr>`;
}

function renderRanking(rows) {
  document.getElementById('ranking-tbody').innerHTML = rows.map(r => `<tr>
    <td class="cell-worker" title="${esc(r.trabajador)}">${esc(r.trabajador)}</td>
    <td class="cell-contractor" title="${esc(r.contratista)}">${esc(r.contratista)}</td>
    <td class="num">${fmtCLPDec.format(r.avg_rate)}</td>
    ${moneyTd(r.subtotal)}
    ${moneyTd(r.total)}
  </tr>`).join('');
  const sub = rows.reduce((s, r) => s + Number(r.subtotal || 0), 0);
  const sum = rows.reduce((s, r) => s + Number(r.total || 0), 0);
  document.getElementById('ranking-tfoot').innerHTML = `<tr>
    <td colspan="3">Suma total${TOTAL_NOTE}</td>
    <td class="num">${fmtCLP.format(sub)}</td>
    <td class="num">${fmtCLP.format(sum)}</td>
  </tr>`;
}

function renderChart(data) {
  if (chartInstance) chartInstance.destroy();
  if (!data.length) return;

  const labors   = [...new Set(data.map(d => d.labor))];
  const workers  = [...new Set(data.map(d => d.trabajador))];
  const lookup   = {};
  data.forEach(d => {
    if (!lookup[d.labor]) lookup[d.labor] = {};
    lookup[d.labor][d.trabajador] = d.avg_daily;
  });

  const datasets = workers.map((w, i) => ({
    label: w,
    data: labors.map(l => lookup[l]?.[w] ?? 0),
    backgroundColor: CHART_COLORS[i % CHART_COLORS.length],
    borderRadius: 3,
  }));

  const ctx = document.getElementById('chart-labor-cuadrilla').getContext('2d');
  chartInstance = new Chart(ctx, {
    type: 'bar',
    data: { labels: labors, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { position: 'top', labels: { font: { size: 12 }, boxWidth: 14, padding: 10 } },
        tooltip: { callbacks: { label: c => `${c.dataset.label}: ${fmtCLP.format(c.parsed.y)}` } }
      },
      scales: {
        x: { ticks: { font: { size: 11 }, maxRotation: 45 } },
        y: {
          beginAtZero: true,
          ticks: {
            callback: v => v >= 1000 ? (v / 1000).toFixed(0) + ' mil' : v,
            font: { size: 11 }
          }
        }
      }
    }
  });
}

function currentParams() {
  const p = new URLSearchParams({
    fecha_inicio: document.getElementById('fil-from').value,
    fecha_termino: document.getElementById('fil-to').value,
  });
  const add = (key, id) => { const v = document.getElementById(id)?.value; if (v) p.append(key, v); };
  add('centro_costo','fil-cc'); add('labor','fil-labor');
  add('maquina','fil-maquina'); add('contratista','fil-contratista');
  add('empresa','fil-empresa');
  return p;
}
function setDownloadEnabled(on) {
  document.getElementById('btn-excel').disabled = !on;
  document.getElementById('btn-pdf').disabled = !on;
}
function printWithHeader(title, filters) {
  const chips = Object.entries(filters)
    .filter(([,v]) => v)
    .map(([k,v]) => '<span class="ph-chip"><strong>' + esc(k) + ':</strong> ' + esc(v) + '</span>')
    .join('');
  const now = new Date().toLocaleDateString('es-CL', { day:'2-digit', month:'long', year:'numeric' });
  const html = '<div class="ph-top">'
    + '<img class="ph-logo" src="/static/img/donar_logo.png" alt="Empresas Donar" />'
    + '<div class="ph-title-block">'
    + '<h2>' + esc(title) + '</h2>'
    + '<p class="ph-subtitle">Generado el ' + now + '</p>'
    + '<p class="ph-subtitle">Cumple: el tractor tiene más de 5 años y por eso se descuenta el 10%.</p>'
    + '</div></div>'
    + '<div class="ph-filters">' + chips + '</div>';
  const el = document.getElementById('print-header');
  el.innerHTML = html;
  window.print();
  window.addEventListener('afterprint', function cleanup() {
    el.innerHTML = '';
    window.removeEventListener('afterprint', cleanup);
  });
}

// ── URL filter sync ───────────────────────────────────────────────────
const FILTER_IDS = ['fil-from', 'fil-to', 'fil-cc', 'fil-labor', 'fil-maquina', 'fil-contratista', 'fil-empresa'];

async function loadFiltersAndRestore() {
  if (window.globalFiltersReady) await window.globalFiltersReady;
  initDates();
  await loadFilters();
  autoTriggerFromURL(FILTER_IDS, queryData);
}

document.getElementById('btn-apply').addEventListener('click', () => {
  queryData().then(() => syncFiltersToURL(FILTER_IDS));
});
document.getElementById('btn-excel').addEventListener('click', () => {
  window.location.href = '/api/tarjas/general-tractorista/download-excel?' + currentParams();
});
document.getElementById('btn-pdf').addEventListener('click', () => {
  window.open('/api/tarjas/general-tractorista/download-pdf?' + currentParams(), '_blank');
});

document.querySelectorAll('#fil-from, #fil-to').forEach(el => {
  el.addEventListener('keydown', e => { if (e.key === 'Enter') queryData().then(() => syncFiltersToURL(FILTER_IDS)); });
});

bindPopstate(FILTER_IDS, queryData);

loadFiltersAndRestore();
