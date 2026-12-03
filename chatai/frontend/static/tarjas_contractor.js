// tarjas_contractor.js — Contractor detail pivot table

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

function toISO(d) { return d.toISOString().slice(0, 10); }

function formatShortDate(isoStr) {
  if (!isoStr) return '—';
  const [y, m, d] = isoStr.slice(0, 10).split('-');
  return `${d}/${m}/${y}`;
}

function cosechaLineas(person) {
  const capachos = Number(person.capachos) || 0;
  const trato = Number(person.trato) || 0;
  const piso = Number(person.piso) || 0;
  const lines = [];
  if (piso) lines.push(`piso ${fmtCLP.format(piso)}`);
  const precios = person.precios || {};
  const prices = Object.keys(precios)
    .map(price => ({ price: Number(price), qty: Number(precios[price]) || 0 }))
    .filter(row => row.qty && row.price)
    .sort((a, b) => a.price - b.price);
  if (prices.length) {
    prices.forEach(row => lines.push(`${row.qty} × ${fmtCLP.format(row.price)}`));
    return lines;
  }
  if (capachos) {
    const unit = trato % capachos === 0 ? trato / capachos : null;
    lines.push(unit != null
      ? `${capachos} × ${fmtCLP.format(unit)}`
      : `${capachos} cap. · ${fmtCLP.format(trato)}`);
  }
  return lines;
}

function cosechaDetailHtml(lines) {
  if (!lines || !lines.length) return '';
  return `<span class="cosecha-detail">${lines.map(esc).join('<br>')}</span>`;
}

function fmtHours(n) {
  const value = Math.round(Number(n) * 100) / 100;
  if (!value) return '0';
  if (Math.abs(value - Math.round(value)) < 0.001) return String(Math.round(value));
  return value.toLocaleString('es-CL', { maximumFractionDigits: 2 });
}

function pagoDetailLines(parts) {
  if (!parts || !parts.length) return [];
  const byRate = new Map();
  let extraH = 0;
  let extraM = 0;
  const tratos = new Map();
  const tratoHours = [];
  parts.forEach(part => {
    const tipo = String(part.tipo || '').toLowerCase();
    const horas = Number(part.horas) || 0;
    const extras = Number(part.extras) || 0;
    const extraMoney = Number(part.extraMoney) || 0;
    const amount = Number(part.amount) || 0;
    const rate = Number(part.rate) || 0;
    const rendimiento = Number(part.rendimiento) || 0;
    const valorTrato = Number(part.valorTrato) || 0;
    const isDay = tipo.includes('dia') || tipo.includes('día');
    if (!isDay && rendimiento > 0 && valorTrato > 0) {
      const key = Math.round(valorTrato);
      const bucket = tratos.get(key) || { qty: 0, rate: valorTrato };
      bucket.qty += rendimiento;
      tratos.set(key, bucket);
      if (horas > 0) tratoHours.push(horas);
      return;
    }
    const base = extraMoney > 0 && amount + 0.5 >= extraMoney ? amount - extraMoney : amount;
    if (horas > 0 && base > 0.5) {
      const key = rate ? Math.round(rate) : 0;
      const bucket = byRate.get(key) || { horas: 0, base: 0, rate };
      bucket.horas += horas;
      bucket.base += base;
      byRate.set(key, bucket);
    }
    if (extras > 0 && extraMoney > 0) {
      extraH += extras;
      extraM += extraMoney;
    }
  });
  const lines = [];
  byRate.forEach(bucket => {
    const shown = Math.round(bucket.rate);
    if (shown > 0 && Math.abs(bucket.horas * shown - bucket.base) <= 1) {
      lines.push(`${fmtHours(bucket.horas)} h × ${fmtCLP.format(shown)}`);
    } else {
      lines.push(`${fmtHours(bucket.horas)} h · ${fmtCLP.format(bucket.base)}`);
    }
  });
  if (extraH > 0 && extraM > 0) {
    lines.push(`${fmtHours(extraH)} h extra ${fmtCLP.format(extraM)}`);
  }
  tratos.forEach(bucket => {
    if (bucket.qty > 0 && bucket.rate > 0) {
      lines.push(`${fmtHours(bucket.qty)} × ${fmtCLP.format(Math.round(bucket.rate))}`);
    }
  });
  // Same 4.5 h on two cuarteles is one media jornada, not 9 h.
  const shownHours = [];
  tratoHours.forEach(horas => {
    if (!shownHours.some(kept => Math.abs(kept - horas) < 0.001)) shownHours.push(horas);
  });
  shownHours.forEach(horas => lines.push(`${fmtHours(horas)} h`));
  return lines;
}

// Candidate column names for the worker field (AppSheet names vary)
const WORKER_CANDIDATES = [
  'trabajador', 'Trabajador', 'nombre_trabajador', 'Nombre_trabajador',
  'worker', 'nombre', 'Nombre'
];

function detectWorkerCol(cols) {
  for (const c of WORKER_CANDIDATES) {
    if (cols.includes(c)) return c;
  }
  return null;
}

// ── Init dates (current week) ─────────────────────────────────────────
function initDates() {
  const fromEl = document.getElementById('fil-from');
  const toEl = document.getElementById('fil-to');
  if (fromEl && fromEl.value && toEl && toEl.value) return;
  if (typeof currentWeekRange !== 'function') return;
  const w = currentWeekRange();
  fromEl.value = w.from;
  toEl.value = w.to;
}

// ── Load filter dropdowns ─────────────────────────────────────────────
async function loadFilters() {
  try {
    const res = await fetch('/api/tarjas/contratista/filters');
    const data = await res.json();
    fillSelect('fil-cc', data.centros_costo, 'Todos');
    fillSelect('fil-labor', data.labores, 'Todas');
    fillSelect('fil-tipo', data.tipos_pago, 'Todos');
  } catch (e) {
    console.error('Error loading filters:', e);
  }
}

function fillSelect(id, items, defaultLabel) {
  fillSelectOptions(document.getElementById(id), items || [], defaultLabel);
}

// ── Query & render ────────────────────────────────────────────────────
let _lastData = null;

async function queryData() {
  const from = document.getElementById('fil-from').value;
  const to   = document.getElementById('fil-to').value;
  if (!from || !to) return;

  const params = new URLSearchParams({ fecha_inicio: from, fecha_termino: to });

  const add = (key, id) => {
    const v = document.getElementById(id)?.value;
    if (v) params.append(key, v);
  };
  add('contratista', 'fil-contratista');
  add('empresa', 'fil-empresa');
  add('centro_costo', 'fil-cc');
  add('tipo_pago', 'fil-tipo');
  add('labor', 'fil-labor');

  const btn = document.getElementById('btn-apply');
  btn.disabled = true;
  btn.textContent = 'Cargando…';
  let _hasData = false;

  try {
    const res = await fetch('/api/tarjas/contratista?' + params);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      console.error('API error:', err);
      throw new Error(`HTTP ${res.status}`);
    }
    const data = await res.json();

    const cosechaRows = (data.cosecha?.personas_dias || []).map(person => ({
      trabajador: person.trabajador,
      rut_trabajador: person.rut || '',
      labor: person.labor || 'COSECHA',
      tipo_pago: person.tipo_pago || 'trato',
      fecha: person.fecha,
      total_trabajado: person.a_pagar,
      horas_trabajadas: 0,
      es_cosecha: true,
      cosecha_lineas: cosechaLineas(person),
      cuarteles: (person.cuarteles || []).join(', '),
    }));
    if (!data.rows.length && !cosechaRows.length) {
      _lastData = null;
      document.getElementById('pivot-section').style.display = 'none';
      document.getElementById('empty-state').style.display = 'block';
      return;
    }

    _lastData = data;
    document.getElementById('empty-state').style.display = 'none';
    renderPivot(data.columns, data.rows.concat(cosechaRows), data.umbral_diario);
    document.getElementById('pivot-section').style.display = '';
    _hasData = true;
  } catch (e) {
    console.error('Query error:', e);
  } finally {
    btn.disabled = false;
    btn.textContent = 'Consultar';
    setDownloadEnabled(_hasData);
  }
}

// ── Build & render the pivot table ────────────────────────────────────
function renderPivot(columns, rows, umbralDiario) {
  const umbral = Number(umbralDiario);
  const mark = (val) => Number.isFinite(umbral) && val > umbral;
  const note = document.getElementById('pivot-umbral');
  if (note) {
    if (Number.isFinite(umbral)) {
      note.hidden = false;
      note.textContent = `En naranja: montos sobre ${fmtCLP.format(umbral)}.`;
    } else {
      note.hidden = true;
    }
  }
  const mergeLabores = document.getElementById('chk-merge-labores')?.checked ?? false;
  const workerCol = detectWorkerCol(columns);
  if (!workerCol) {
    console.warn('Worker column not found. Available:', columns);
  }

  // Unique sorted dates
  const dateSet = new Set();
  rows.forEach(r => {
    const f = typeof r.fecha === 'string' ? r.fecha.slice(0, 10) : '';
    if (f) dateSet.add(f);
  });
  const dates = [...dateSet].sort();

  // Build groups — key includes labor/tipo only when NOT merging
  const groups = new Map();
  let globalMax = 0;

  rows.forEach(r => {
    const worker = workerCol ? (r[workerCol] ?? '(sin nombre)') : '(sin nombre)';
    const rut = r.rut_trabajador || r.rut || r.rut_key || '';
    const labor  = r.labor ?? '';
    const tipo   = r.tipo_pago ?? '';
    const ident = `${worker}\u0001${window.rutKey(rut)}`;
    const key    = mergeLabores ? ident : `${ident}||${labor}||${tipo}`;
    const fecha  = typeof r.fecha === 'string' ? r.fecha.slice(0, 10) : '';
    const value  = Number(r.total_trabajado) || 0;

    const horas = parseFloat(r.horas_trabajadas) || 0;

    if (!groups.has(key)) {
      groups.set(key, {
        worker, rut, labor, tipo, totalGanado: 0, totalHoras: 0, byDate: {}, detail: {}, parts: {},
      });
    }

    const g = groups.get(key);
    g.totalGanado += value;
    g.totalHoras  += horas;
    if (r.es_cosecha) {
      g.es_cosecha = true;
      g.cuarteles = r.cuarteles || '';
      if (fecha && r.cosecha_lineas && r.cosecha_lineas.length) g.detail[fecha] = r.cosecha_lineas;
    } else if (fecha) {
      if (!g.parts[fecha]) g.parts[fecha] = [];
      g.parts[fecha].push({
        tipo,
        horas,
        extras: parseFloat(r.horas_extras) || 0,
        extraMoney: parseFloat(r.total_hora_extra) || 0,
        amount: value,
        rate: parseFloat(r.valor_jornada) || 0,
        rendimiento: parseFloat(r.rendimiento) || 0,
        valorTrato: parseFloat(r.valor_trato) || 0,
      });
    }
    if (fecha) {
      g.byDate[fecha] = (g.byDate[fecha] || 0) + value;
      if (g.byDate[fecha] > globalMax) globalMax = g.byDate[fecha];
    }
  });

  // Sort groups by worker name then labor
  const sorted = [...groups.values()].sort((a, b) => {
    const cmp = a.worker.localeCompare(b.worker, 'es');
    return cmp !== 0 ? cmp : a.labor.localeCompare(b.labor, 'es');
  });

  // Render thead
  const thead = document.getElementById('pivot-thead');
  let hdr = `<tr>
    <th class="th-fixed">Trabajador</th>`;
  if (!mergeLabores) {
    hdr += `<th class="th-fixed">Labor</th>
    <th class="th-fixed">Tipo de pago</th>
    <th class="th-fixed" style="text-align:right">Costo/hr</th>`;
  }
  dates.forEach(d => {
    hdr += `<th class="th-date">${formatShortDate(d)}</th>`;
  });
  hdr += `<th class="th-fixed th-total">Total</th>`;
  hdr += '</tr>';
  thead.innerHTML = hdr;

  // Render tbody
  const tbody = document.getElementById('pivot-tbody');
  let html = '';
  let prevWorker = null;

  // Totals footer accumulators
  const colTotals = {};
  dates.forEach(d => { colTotals[d] = 0; });
  let grandTotal = 0;

  sorted.forEach(g => {
    const ident = `${g.worker}\u0001${window.rutKey(g.rut)}`;
    const isFirst = ident !== prevWorker;
    prevWorker = ident;

    const rowClass = isFirst ? 'worker-first' : '';
    const workerCell = isFirst ? window.personCell(g.worker, g.rut, esc) : '';

    const rowTotal = dates.reduce((sum, d) => sum + (g.byDate[d] || 0), 0);
    grandTotal += rowTotal;

    const tipoCls = g.tipo.toLowerCase() === 'trato' ? 'tc-tipo-trato'
      : g.es_cosecha ? 'tipo-cosecha'
      : (g.tipo.toLowerCase().includes('dia') || g.tipo.toLowerCase().includes('día'))
        ? 'tc-tipo-aldia' : '';

    html += `<tr class="${rowClass}">`;
    html += `<td class="cell-worker">${workerCell}</td>`;
    if (!mergeLabores) {
      html += `<td class="cell-labor" title="${esc(g.cuarteles || g.labor)}">${esc(g.labor)}${g.cuarteles ? ` · ${esc(g.cuarteles)}` : ''}</td>`;
      html += `<td><span class="${tipoCls}">${esc(g.tipo)}</span></td>`;
      const costoHora = g.totalHoras > 0 ? Math.round(g.totalGanado / g.totalHoras) : null;
      html += `<td class="cell-rate">${costoHora != null ? fmtCLPDec.format(costoHora) : '-'}</td>`;
    }

    dates.forEach(d => {
      const val = g.byDate[d];
      colTotals[d] += val || 0;
      if (val != null && val > 0) {
        const cls = mark(val) ? 'cell-value cell-highlight' : 'cell-value';
        const lines = (g.detail[d] && g.detail[d].length) ? g.detail[d] : pagoDetailLines(g.parts[d]);
        const note = lines.length ? ` title="${esc(lines.join(' · '))}"` : '';
        html += `<td class="${cls}"${note}>${fmtCLPDec.format(val)}${cosechaDetailHtml(lines)}</td>`;
      } else {
        html += `<td class="cell-value"><span class="cell-dash">-</span></td>`;
      }
    });

    const totalCls = mark(rowTotal) ? 'cell-total cell-highlight' : 'cell-total';
    html += `<td class="${totalCls}">${fmtCLP.format(rowTotal)}</td>`;
    html += '</tr>';
  });

  // Footer totals row
  const extraCols = mergeLabores ? 0 : 3;
  html += `<tr class="tc-totals-row">`;
  html += `<td class="cell-worker"><strong>Total</strong></td>`;
  for (let i = 0; i < extraCols; i++) html += `<td></td>`;
  dates.forEach(d => {
    const v = colTotals[d];
    html += `<td class="cell-value cell-total-foot">${v > 0 ? fmtCLP.format(v) : '<span class="cell-dash">-</span>'}</td>`;
  });
  html += `<td class="cell-total cell-total-foot"><strong>${fmtCLP.format(grandTotal)}</strong></td>`;
  html += '</tr>';

  tbody.innerHTML = html;
}

// ── Download helpers ──────────────────────────────────────────────────
function currentParams() {
  const p = new URLSearchParams({
    fecha_inicio: document.getElementById('fil-from').value,
    fecha_termino: document.getElementById('fil-to').value,
  });
  const add = (key, id) => { const v = document.getElementById(id)?.value; if (v) p.append(key, v); };
  add('contratista','fil-contratista');
  add('empresa','fil-empresa');
  add('centro_costo','fil-cc');
  add('tipo_pago','fil-tipo');
  add('labor','fil-labor');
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
const FILTER_IDS = ['fil-from', 'fil-to', 'fil-contratista', 'fil-empresa', 'fil-cc', 'fil-tipo', 'fil-labor'];

async function loadFiltersAndRestore() {
  if (window.globalFiltersReady) await window.globalFiltersReady;
  initDates();
  await loadFilters();
  autoTriggerFromURL(FILTER_IDS, queryData);
}

// ── Events ────────────────────────────────────────────────────────────
document.getElementById('btn-apply').addEventListener('click', () => {
  queryData().then(() => syncFiltersToURL(FILTER_IDS));
});

document.getElementById('chk-merge-labores').addEventListener('change', () => {
  if (_lastData) renderPivot(_lastData.columns, _lastData.rows, _lastData.umbral_diario);
});
document.getElementById('btn-excel').addEventListener('click', () => {
  window.location.href = '/api/tarjas/contratista/download-excel?' + currentParams();
});
document.getElementById('btn-pdf').addEventListener('click', () => {
  window.open('/api/tarjas/contratista/download-pdf?' + currentParams(), '_blank');
});

document.querySelectorAll('#fil-from, #fil-to').forEach(el => {
  el.addEventListener('keydown', e => { if (e.key === 'Enter') queryData().then(() => syncFiltersToURL(FILTER_IDS)); });
});

bindPopstate(FILTER_IDS, queryData);

// ── Init ──────────────────────────────────────────────────────────────
loadFiltersAndRestore();
