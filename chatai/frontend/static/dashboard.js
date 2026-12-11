// dashboard.js — Dashboard page logic

const fmtCLP = new Intl.NumberFormat('es-CL', {
  style: 'currency', currency: 'CLP', maximumFractionDigits: 0
});
const fmtNum = new Intl.NumberFormat('es-CL');

function esc(str) {
  return String(str ?? '')
    .replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function fmtDate(s) {
  if (!s) return '—';
  const [y, m, d] = s.split('-');
  return `${d}/${m}`;
}

function fmtDateFull(s) {
  if (!s) return '—';
  const [y, m, d] = s.split('-');
  return `${d}/${m}/${y}`;
}

function toISO(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

let chartDaily = null;
let chartTipo = null;

// ── Date filter setup ────────────────────────────────────────────────
// currentWeekRange() stays the last closed week for every other report.
// Here, when the bar only carries that default, the dashboard shows the
// running Wednesday–Tuesday week instead, without saving it for other pages.
function runningWeekRange(now) {
  const today = now instanceof Date ? now : new Date();
  const wed = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  while (wed.getDay() !== 3) wed.setDate(wed.getDate() - 1);
  const tue = new Date(wed);
  tue.setDate(wed.getDate() + 6);
  return { from: toISO(wed), to: toISO(tue) };
}

function userPickedDates(from, to) {
  if (!from || !to) return false;
  if (typeof currentWeekRange !== 'function') return true;
  const def = currentWeekRange();
  return !(from === def.from && to === def.to);
}

function initDateFilter() {
  const fromEl = document.getElementById('fil-from');
  const toEl = document.getElementById('fil-to');
  if (!fromEl || !toEl) return;
  if (userPickedDates(fromEl.value, toEl.value)) return;
  const w = runningWeekRange();
  window.globalFilterDatesLocal = true;
  fromEl.value = w.from;
  toEl.value = w.to;
  // Drop the default dates from the URL so the restore below keeps the running week.
  const params = new URLSearchParams(location.search);
  params.delete('fil-from');
  params.delete('fil-to');
  const qs = params.toString();
  history.replaceState(null, '', location.pathname + (qs ? '?' + qs : ''));
  if (typeof decorateNavLinks === 'function') decorateNavLinks();
}

// A date the user types is a real choice: it is saved like on other reports.
document.querySelectorAll('#fil-from, #fil-to').forEach(el => {
  el.addEventListener('change', () => {
    window.globalFilterDatesLocal = false;
    weekAnchor = null;
  });
  el.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      window.globalFilterDatesLocal = false;
      loadDashboard();
    }
  });
});

function filterValue(id) {
  const el = document.getElementById(id);
  return el ? el.value : '';
}

function getDateParams() {
  const params = new URLSearchParams();
  const from = filterValue('fil-from');
  const to = filterValue('fil-to');
  if (from && to) {
    params.set('fecha_inicio', from);
    params.set('fecha_termino', to);
  }
  if (filterValue('fil-empresa')) params.set('empresa', filterValue('fil-empresa'));
  if (filterValue('fil-contratista')) params.set('contratista', filterValue('fil-contratista'));
  return params.toString();
}

// ── Load dashboard data ──────────────────────────────────────────────
async function loadDashboard() {
  const week = loadWeek().catch(e => console.error('Dashboard week error:', e));
  try {
    const params = getDateParams();
    const url = '/api/dashboard' + (params ? '?' + params : '');
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    updateRangeLabels();
    renderKPIs(data);
    renderDailyChart(data.tarjas_daily);
    renderTipoChart(data.tarjas_period);
    renderTopContratistas(data.top_contratistas);
    renderTopLabores(data.top_labores);
    renderAlerts(data.sensor_alerts, data.sensors_by_source);
  } catch(e) {
    console.error('Dashboard load error:', e);
  }
  await week;
}

function updateRangeLabels() {
  const from = document.getElementById('fil-from').value;
  const to   = document.getElementById('fil-to').value;
  const label = `${fmtDateFull(from)} — ${fmtDateFull(to)}`;
  document.getElementById('badge-contratistas').textContent = label;
  document.getElementById('badge-labores').textContent = label;
  document.getElementById('chart-daily-title').textContent = 'Costo empresa';
}

// ── Running close week panel ─────────────────────────────────────────
// null = the week the bar points at; an ISO date = a week picked with the arrows.
let weekAnchor = null;

function shiftISO(iso, days) {
  const [y, m, d] = iso.split('-').map(Number);
  return toISO(new Date(y, m - 1, d + days));
}

function weekParams() {
  const params = new URLSearchParams();
  if (weekAnchor) {
    params.set('fecha', weekAnchor);
  } else if (!window.globalFilterDatesLocal && filterValue('fil-to')) {
    params.set('fecha', filterValue('fil-to'));
  }
  if (filterValue('fil-empresa')) params.set('empresa', filterValue('fil-empresa'));
  if (filterValue('fil-contratista')) params.set('contratista', filterValue('fil-contratista'));
  return params;
}

function reportLink(path, from, to, overrides) {
  const params = new URLSearchParams();
  const values = Object.assign({
    'fil-empresa': filterValue('fil-empresa'),
    'fil-contratista': filterValue('fil-contratista'),
  }, overrides || {});
  if (from && to) {
    params.set('fil-from', from);
    params.set('fil-to', to);
  }
  Object.entries(values).forEach(([k, v]) => { if (v) params.set(k, v); });
  return `${path}?${params.toString()}`;
}

function changeBadge(now, before) {
  if (!before) return '';
  const pct = (now - before) / before * 100;
  // Cost: going up is bad (red), going down is good (green).
  const cls = pct >= 0 ? 'cost-up' : 'cost-down';
  const arrow = pct >= 0 ? '↑' : '↓';
  return `<span class="${cls}">${arrow} ${Math.abs(pct).toFixed(1)}%</span>`;
}

let weekGen = 0;
let lastWeekData = null;
let calendarState = null;

// ── Contractor calendar ──────────────────────────────────────────────
// Alert prefs live in this browser: the switch and the muted contratistas.
const ALERT_PREFS_KEY = 'donar.dashboard.alertas';
const CAL_COLORS = ['#2563eb', '#16a34a', '#d97706', '#9333ea', '#0891b2',
  '#db2777', '#65a30d', '#dc2626', '#4f46e5', '#0d9488', '#ca8a04', '#7c3aed'];

function readAlertPrefs() {
  try {
    const data = JSON.parse(localStorage.getItem(ALERT_PREFS_KEY) || '{}');
    return { off: data.off === true, muted: Array.isArray(data.muted) ? data.muted : [] };
  } catch (_) {
    return { off: false, muted: [] };
  }
}

function writeAlertPrefs(prefs) {
  try { localStorage.setItem(ALERT_PREFS_KEY, JSON.stringify(prefs)); } catch (_) { /* private mode */ }
  if (lastWeekData) {
    renderCalendar(lastWeekData);
    renderWeekDays(lastWeekData);
  }
}

function renderCalendar(data) {
  const cal = data.calendario || { contratistas: [], dias: [] };
  const prefs = readAlertPrefs();
  const color = {};
  cal.contratistas.forEach((name, i) => { color[name] = CAL_COLORS[i % CAL_COLORS.length]; });

  const toggle = document.getElementById('cal-alerts-on');
  toggle.checked = !prefs.off;
  toggle.onchange = () => writeAlertPrefs({ ...readAlertPrefs(), off: !toggle.checked });

  document.getElementById('cal-legend').innerHTML = cal.contratistas.length
    ? cal.contratistas.map(n =>
      `<span><i class="cal-dot" style="background:${color[n]}"></i>${esc(n)}</span>`).join('')
    : '<span>Sin tarjas registradas en la semana</span>';

  const alertsFor = d => prefs.off ? [] : d.alertas.filter(n => !prefs.muted.includes(n));
  calendarState = { cal, color, alertsFor };

  const list = document.getElementById('cal-alerts');
  const items = [];
  cal.dias.forEach(d => alertsFor(d).forEach(n => items.push(`<li>
      <span class="cal-alert-date">⚠ ${fmtDateFull(d.fecha)}</span>
      <i class="cal-dot" style="background:${color[n]}"></i>
      ${esc(n)} trabajó en los 3 días anteriores y no tiene tarjas este día
      <button class="cal-mute" data-mute="${esc(n)}">Silenciar</button>
    </li>`)));
  const muted = prefs.off ? '' : prefs.muted.length
    ? `<li class="cal-muted">Silenciados: ${prefs.muted.map(n =>
      `${esc(n)}<button data-unmute="${esc(n)}">reactivar</button>`).join(' · ')}</li>` : '';
  list.innerHTML = prefs.off
    ? '<li class="cal-muted">Alertas apagadas</li>'
    : items.join('') + muted;
  list.querySelectorAll('[data-mute]').forEach(b => b.addEventListener('click', () => {
    const p = readAlertPrefs();
    if (!p.muted.includes(b.dataset.mute)) p.muted.push(b.dataset.mute);
    writeAlertPrefs(p);
  }));
  list.querySelectorAll('[data-unmute]').forEach(b => b.addEventListener('click', () => {
    const p = readAlertPrefs();
    writeAlertPrefs({ ...p, muted: p.muted.filter(n => n !== b.dataset.unmute) });
  }));
}


async function loadWeek() {
  const gen = ++weekGen;
  const qs = weekParams().toString();
  const res = await fetch('/api/dashboard/semana' + (qs ? '?' + qs : ''));
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  if (gen !== weekGen) return;
  lastWeekData = data;
  renderWeekNav(data);
  renderCalendar(data);
  renderWeek(data);
  renderCosecha(data);
}

function renderWeekNav(data) {
  const w = data.semana;
  document.getElementById('week-title').textContent =
    data.en_curso ? 'Semana de cierre en curso' : 'Semana de cierre';
  document.getElementById('week-next').disabled = !!data.en_curso || w.transcurridos < 7;
  document.getElementById('week-current').hidden = !weekAnchor;
  document.getElementById('week-pdf').setAttribute(
    'href', '/api/dashboard/semana/pdf?' + weekParams().toString(),
  );
}

function moveWeek(days) {
  if (!lastWeekData) return;
  weekAnchor = shiftISO(lastWeekData.semana.inicio, days);
  loadWeek().catch(e => console.error('Dashboard week error:', e));
}

document.getElementById('week-prev').addEventListener('click', () => moveWeek(-7));
document.getElementById('week-next').addEventListener('click', () => moveWeek(7));
document.getElementById('week-current').addEventListener('click', () => {
  weekAnchor = null;
  loadWeek().catch(e => console.error('Dashboard week error:', e));
});

function renderWeek(data) {
  const w = data.semana;
  const last = w.ultimo_dia;
  document.getElementById('week-range').textContent =
    `${fmtDateFull(w.inicio)} — ${fmtDateFull(w.termino)}`;

  document.getElementById('week-acumulado').textContent = fmtCLP.format(data.acumulado);
  document.getElementById('week-acumulado-sub').textContent = last
    ? `Miércoles ${fmtDateFull(w.inicio)} a ${fmtDateFull(last)} · día ${w.transcurridos} de 7`
    : 'La semana aún no empieza';

  document.getElementById('week-ventana').textContent = fmtCLP.format(data.anterior_misma_ventana);
  const change = changeBadge(data.acumulado, data.anterior_misma_ventana);
  document.getElementById('week-ventana-sub').innerHTML = w.anterior_ventana_termino
    ? `${fmtDateFull(w.anterior_inicio)} a ${fmtDateFull(w.anterior_ventana_termino)}` +
      (change ? ` · ${change} esta semana` : '')
    : '';

  document.getElementById('week-anterior').textContent = fmtCLP.format(data.anterior_total);
  document.getElementById('week-anterior-sub').textContent =
    `${fmtDateFull(w.anterior_inicio)} a ${fmtDateFull(w.anterior_termino)}`;

  const proj = document.getElementById('week-proyeccion');
  const projSub = document.getElementById('week-proyeccion-sub');
  if (data.proyeccion == null) {
    proj.textContent = '—';
    projSub.textContent = '';
  } else if (w.transcurridos >= 7) {
    proj.textContent = fmtCLP.format(data.proyeccion);
    projSub.textContent = 'Semana completa: es el total real';
  } else {
    proj.textContent = fmtCLP.format(data.proyeccion);
    projSub.innerHTML = 'Estimado con el ritmo de la semana anterior' +
      (data.anterior_total ? ` · ${changeBadge(data.proyeccion, data.anterior_total)} vs cerrada` : '');
  }

  renderOdooIssues(data.odoo_pendientes || []);

  renderWeekDays(data);

  const tbody = document.getElementById('week-campos');
  const detalle = document.getElementById('week-detalle-link');
  detalle.setAttribute('href', reportLink('/tarjas/detalle', w.inicio, last));
  if (!data.campos.length) {
    tbody.innerHTML = '<tr><td colspan="3" class="loading-cell">Sin tarjas registradas en la semana</td></tr>';
    return;
  }
  tbody.innerHTML = data.campos.map(c => {
    const campoHref = reportLink('/tarjas/detalle', w.inicio, last, { 'fil-empresa': c.campo });
    const head = `<tr class="week-campo-row">
      <td><a href="${esc(campoHref)}">${esc(c.campo)}</a></td>
      <td class="num">${fmtCLP.format(c.total)}</td>
      <td class="num week-delta">${changeBadge(c.total, c.anterior) || '—'}</td>
    </tr>`;
    const rows = c.contratistas.map(r => {
      const href = reportLink('/tarjas/detalle', w.inicio, last, {
        'fil-empresa': c.campo, 'fil-contratista': r.contratista,
      });
      return `<tr class="week-contratista-row">
        <td><a href="${esc(href)}">${esc(r.contratista)}</a></td>
        <td class="num">${fmtCLP.format(r.total)}</td>
        <td class="num week-delta">${changeBadge(r.total, r.anterior) || (r.anterior ? '' : 'Nuevo')}</td>
      </tr>`;
    }).join('');
    return head + rows;
  }).join('');
}

// Day cells: Costo Empresa, a dot per contratista with tarjas, and ⚠ alerts.
function renderWeekDays(data) {
  const { cal, color, alertsFor } = calendarState || { cal: { dias: [] }, color: {}, alertsFor: () => [] };
  document.getElementById('week-days').innerHTML = data.dias.map((d, i) => {
    const c = cal.dias[i] || { contratistas: [], alertas: [] };
    const cls = ['week-day'];
    if (d.futuro) cls.push('week-day--future');
    if (d.fecha === data.hoy) cls.push('week-day--today');
    const total = d.futuro ? '' : fmtCLP.format(d.total || 0);
    const dots = c.contratistas.map(n =>
      `<i class="cal-dot" title="${esc(n)}" style="background:${color[n]}"></i>`).join('');
    const alerts = alertsFor(c);
    const warn = alerts.length
      ? `<span class="cal-warn" title="${esc(alerts.join(', '))}">⚠ ${alerts.length}</span>` : '';
    const tag = d.futuro ? 'div' : 'a';
    const href = d.futuro ? '' : ` href="${esc(reportLink('/tarjas/detalle', d.fecha, d.fecha))}"`;
    return `<${tag} class="${cls.join(' ')}"${href}>
      <div class="week-day-label">Día ${d.dia} · ${esc(d.etiqueta)}</div>${warn}
      <div class="week-day-date">${fmtDateFull(d.fecha)}</div>
      <div class="week-day-total">${total}</div>
      ${c.faltan_datos ? '<span class="week-missing">Faltan datos</span>' : ''}
      <div class="cal-dots">${dots}</div>
    </${tag}>`;
  }).join('');
}

function renderOdooIssues(rows) {
  const box = document.getElementById('week-odoo');
  if (!rows.length) {
    box.hidden = true;
    return;
  }
  document.getElementById('week-odoo-rows').innerHTML = rows.map(r => `<tr>
      <td>${esc(r.campo)}</td>
      <td>${esc(r.contratista)}</td>
      <td>${esc(r.labor)}</td>
      <td>${esc(r.cc)}</td>
      <td><span class="cc-badge cc-badge-archived">${esc(r.motivo)}</span></td>
      <td class="num">${fmtNum.format(r.filas)}</td>
    </tr>`).join('');
  box.hidden = false;
}

function fmtPrecio(list) {
  if (!list || !list.length) return '—';
  return list.map(p => fmtCLP.format(p)).join(' / ');
}

function renderCosecha(data) {
  const strip = document.getElementById('cosecha-strip');
  const rows = data.cosecha || [];
  if (!rows.length) {
    strip.hidden = true;
    return;
  }
  const w = data.semana;
  document.getElementById('cosecha-link').setAttribute(
    'href', reportLink('/cosecha/detalle', w.inicio, w.ultimo_dia),
  );
  document.getElementById('cosecha-rows').innerHTML = rows.map(r => `<tr>
      <td style="font-weight:600">${esc(r.predio)}</td>
      <td class="num">${fmtNum.format(r.capachos)}</td>
      <td class="num">${fmtNum.format(r.personas)}</td>
      <td class="num">${r.capachos_persona_dia == null ? '—' : fmtNum.format(r.capachos_persona_dia)}</td>
      <td class="num" title="${r.precio_fecha ? 'Precio del ' + fmtDateFull(r.precio_fecha) : ''}">${fmtPrecio(r.precio_vigente)}</td>
      <td class="num">${fmtCLP.format(r.trato)}</td>
      <td class="num">${fmtCLP.format(r.piso)}</td>
    </tr>`).join('');
  strip.hidden = false;
}

// ── KPI Cards ────────────────────────────────────────────────────────
function renderKPIs(data) {
  const tp = data.tarjas_period;
  const s = data.sensors;

  document.getElementById('kpi-total-mes').textContent = fmtCLP.format(tp.total_periodo);

  const prev = tp.total_anterior || 0;
  if (prev > 0) {
    const pctChange = ((tp.total_periodo - prev) / prev * 100).toFixed(1);
    const cls = pctChange >= 0 ? 'cost-up' : 'cost-down';
    const arrow = pctChange >= 0 ? '↑' : '↓';
    document.getElementById('kpi-total-trend').innerHTML =
      `<span class="${cls}">${arrow} ${Math.abs(pctChange)}%</span> vs período anterior`;
  } else {
    document.getElementById('kpi-total-trend').textContent = 'Sin datos del período anterior';
  }

  document.getElementById('kpi-contratistas').textContent = tp.contratistas_activos;
  document.getElementById('kpi-contratistas-sub').textContent =
    `en ${tp.campos_activos} campo${tp.campos_activos !== 1 ? 's' : ''}`;

  document.getElementById('kpi-jornadas').textContent = fmtNum.format(tp.jornadas_periodo);
  document.getElementById('kpi-jornadas-sub').textContent =
    `${tp.labores_distintas} labores distintas`;

  const pctOnline = s.total > 0 ? Math.round(s.online / s.total * 100) : 0;
  document.getElementById('kpi-sensors').textContent = `${s.online} / ${s.total}`;
  document.getElementById('kpi-sensors-sub').textContent =
    s.offline > 0
      ? `${s.offline} offline · ${pctOnline}% operativo`
      : `${pctOnline}% operativo · ${s.campos} campos`;
}

// ── Daily payments chart ─────────────────────────────────────────────
function renderDailyChart(daily) {
  if (chartDaily) chartDaily.destroy();
  const ctx = document.getElementById('chart-daily').getContext('2d');
  chartDaily = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: daily.map(d => fmtDate(d.dia)),
      datasets: [{
        label: 'Costo empresa',
        data: daily.map(d => d.total),
        backgroundColor: '#3b82f6',
        borderRadius: 4,
        barPercentage: 0.7,
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: { label: c => fmtCLP.format(c.parsed.y) }
        }
      },
      scales: {
        y: {
          beginAtZero: true,
          ticks: {
            callback: v => v >= 1000000 ? `$${(v/1000000).toFixed(1)}M` : `$${(v/1000).toFixed(0)}K`,
            font: { size: 11 }
          },
          grid: { color: '#f1f5f9' }
        },
        x: {
          ticks: { font: { size: 11 } },
          grid: { display: false }
        }
      }
    }
  });
}

// ── Payment type doughnut ────────────────────────────────────────────
function renderTipoChart(tp) {
  if (chartTipo) chartTipo.destroy();
  const ctx = document.getElementById('chart-tipo').getContext('2d');
  chartTipo = new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels: ['A Trato', 'Al Día'],
      datasets: [{
        data: [tp.total_trato, tp.total_al_dia],
        backgroundColor: ['#3b82f6', '#22c55e'],
        borderWidth: 2,
      }]
    },
    options: {
      cutout: '65%',
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: 'bottom',
          labels: { font: { size: 12 }, boxWidth: 14, padding: 16 }
        },
        tooltip: {
          callbacks: { label: c => `${c.label}: ${fmtCLP.format(c.parsed)}` }
        }
      }
    }
  });
}

// ── Top contratistas table ───────────────────────────────────────────
function renderTopContratistas(rows) {
  const tbody = document.getElementById('tbl-contratistas');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="3" class="loading-cell">Sin datos</td></tr>';
    return;
  }
  const max = rows[0].total;
  tbody.innerHTML = rows.map(r => {
    const pct = max > 0 ? Math.round(r.total / max * 100) : 0;
    return `<tr>
      <td>
        <div style="font-weight:600">${esc(r.contratista)}</div>
        <div class="progress-bar-wrap"><div class="progress-bar" style="width:${pct}%"></div></div>
      </td>
      <td class="num">${fmtCLP.format(r.total)}</td>
    </tr>`;
  }).join('');
}

// ── Top labores table ────────────────────────────────────────────────
function renderTopLabores(rows) {
  const tbody = document.getElementById('tbl-labores');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="3" class="loading-cell">Sin datos</td></tr>';
    return;
  }
  tbody.innerHTML = rows.map(r =>
    `<tr>
      <td style="font-weight:600">${esc(r.labor)}</td>
      <td class="num">${fmtNum.format(r.jornadas)}</td>
      <td class="num">${fmtCLP.format(r.total)}</td>
    </tr>`
  ).join('');
}

// ── Sensor alerts ────────────────────────────────────────────────────
function renderAlerts(alerts, sources) {
  const container = document.getElementById('sensor-alerts');

  if (!alerts.length) {
    container.innerHTML = '<div class="alert-empty">Todos los sensores operativos</div>';
  } else {
    container.innerHTML = '<div class="alert-list">' + alerts.map(a => {
      const lastSeen = a.last_seen ? fmtDate(a.last_seen) : 'sin datos';
      return `<div class="alert-item">
        <div class="alert-dot"></div>
        <span class="alert-name">${esc(a.sensor_name)}</span>
        <span style="color:var(--text-muted);font-size:12px">${esc(a.field)} · ${esc(a.source)}</span>
        <span class="alert-meta">Último: ${lastSeen}</span>
      </div>`;
    }).join('') + '</div>';
  }

  const srcContainer = document.getElementById('sensor-sources');
  srcContainer.innerHTML = sources.map(s =>
    `<div class="source-badge">
      <div class="source-dot source-dot--${esc(s.source)}"></div>
      ${esc(s.source)}: ${s.online}/${s.total} online
    </div>`
  ).join('');
}

// ── Init ─────────────────────────────────────────────────────────────
(async function initDashboard() {
  if (window.globalFiltersReady) await window.globalFiltersReady;
  initDateFilter();
  autoTriggerFromURL([], loadDashboard);
})();
