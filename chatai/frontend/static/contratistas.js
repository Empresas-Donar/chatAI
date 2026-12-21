// intranet contractor master. Does not write AppSheet catalogs.

const form = document.getElementById('ct-form');
const empty = document.getElementById('ct-empty');
const pageError = document.getElementById('ct-page-error');
const errorEl = document.getElementById('ct-error');
const saveBtn = document.getElementById('ct-save');
const cancelBtn = document.getElementById('ct-cancel');
const deleteBtn = document.getElementById('ct-delete');
const newBtn = document.getElementById('ct-new');
const card = document.getElementById('ct-card');
const body = document.getElementById('ct-body');
const countEl = document.getElementById('ct-count');
const cardTitle = document.getElementById('ct-card-title');
const empresasBox = document.getElementById('ct-empresas');
const searchInput = document.getElementById('ct-search');
const side = document.getElementById('ct-side');
const sideTitle = document.getElementById('ct-side-title');
const sideLead = document.getElementById('ct-side-lead');

let editingId = null;
let campos = [];
let empresasDonar = [];
let contractors = [];
let activityFrom = '';
let filter = 'all';

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function showError(el, message) {
  el.textContent = message || '';
  el.hidden = !message;
}

function companyName(companyId) {
  const found = empresasDonar.find(item => Number(item.company_id) === Number(companyId));
  return found ? found.nombre : '';
}

function shortCompany(name) {
  const text = String(name || '');
  if (text.includes('Uno')) return 'Donar Uno';
  if (text.includes('Dos')) return 'Donar Dos';
  return text || 'Sin asignar';
}

function companyOptions(selected) {
  const current = selected == null ? '' : String(selected);
  return ['<option value="">Sin asignar</option>']
    .concat(empresasDonar.map(item => {
      const id = String(item.company_id);
      return `<option value="${esc(id)}"${id === current ? ' selected' : ''}>${esc(item.nombre)}</option>`;
    }))
    .join('');
}

function renderEmpresas(saved) {
  const byCampo = {};
  (saved || []).forEach(item => {
    byCampo[String(item.id_campo)] = item.company_id;
  });
  empresasBox.innerHTML = campos.map(campo => {
    const selected = byCampo[campo.id_campo] ?? campo.company_id_default ?? '';
    return `<label>
      Facturar en ${esc(campo.nombre)}
      <select data-campo="${esc(campo.id_campo)}">${companyOptions(selected)}</select>
    </label>`;
  }).join('');
}

function payload() {
  return {
    nombre: document.getElementById('ct-nombre').value,
    nombre_corto: document.getElementById('ct-corto').value,
    rut: document.getElementById('ct-rut').value,
    activo: document.getElementById('ct-activo').value === '1',
    empresas: [...empresasBox.querySelectorAll('select[data-campo]')].map(select => ({
      id_campo: select.dataset.campo,
      company_id: select.value ? Number(select.value) : null,
    })),
  };
}

function billItems(row) {
  const saved = row.empresas || [];
  if (saved.length) {
    return saved.map(item => ({
      campo: item.campo,
      empresa: item.empresa,
      fallback: false,
    }));
  }
  return campos.map(campo => ({
    campo: campo.nombre,
    empresa: companyName(campo.company_id_default),
    fallback: true,
  }));
}

function billHtml(row) {
  const items = billItems(row);
  if (!items.length) return '<span class="ct-chip is-default">Sin asignar</span>';
  return `<div class="ct-chips">${items.map(item => `
    <span class="ct-chip${item.fallback ? ' is-default' : ''}" title="${item.fallback ? 'Predeterminado del campo' : 'Asignado en la ficha'}">
      ${esc(item.campo)} · ${esc(shortCompany(item.empresa))}
    </span>
  `).join('')}</div>`;
}

function resetForm() {
  editingId = null;
  form.reset();
  document.getElementById('ct-activo').value = '1';
  renderEmpresas([]);
  saveBtn.textContent = 'Guardar';
  deleteBtn.hidden = true;
  showError(errorEl, '');
}

function fillForm(row) {
  editingId = row.id_intranet;
  document.getElementById('ct-nombre').value = row.nombre || '';
  document.getElementById('ct-corto').value = row.nombre_corto || '';
  document.getElementById('ct-rut').value = row.rut || '';
  document.getElementById('ct-activo').value = row.activo ? '1' : '0';
  renderEmpresas(row.empresas || []);
  saveBtn.textContent = 'Guardar';
  deleteBtn.hidden = false;
  showError(errorEl, '');
}

function openPanel(row) {
  if (row) {
    fillForm(row);
    sideTitle.textContent = row.nombre;
    sideLead.textContent = 'Edita la ficha y a qué empresa Donar factura en cada campo.';
  } else {
    resetForm();
    sideTitle.textContent = 'Nuevo contratista';
    sideLead.textContent = 'Completa la ficha y a qué empresa Donar factura en cada campo.';
  }
  side.hidden = false;
  document.body.style.overflow = 'hidden';
  document.getElementById('ct-nombre').focus();
  markOpenRow();
}

function closePanel() {
  side.hidden = true;
  document.body.style.overflow = '';
  resetForm();
  markOpenRow();
}

function markOpenRow() {
  body.querySelectorAll('tr').forEach(tr => {
    tr.classList.toggle('is-open', Boolean(editingId) && tr.dataset.id === editingId);
  });
}

function matchesSearch(row, query) {
  if (!query) return true;
  const haystack = [row.nombre, row.nombre_corto, row.rut]
    .map(value => String(value || '').toLowerCase())
    .join(' ');
  return haystack.includes(query);
}

function visibleRows() {
  const query = searchInput.value.trim().toLowerCase();
  return contractors.filter(row => {
    if (filter === 'active' && !row.con_actividad) return false;
    if (filter === 'quiet' && row.con_actividad) return false;
    return matchesSearch(row, query);
  });
}

function rowHtml(row) {
  const meta = [row.nombre_corto, row.rut].filter(Boolean).join(' · ') || 'Sin nombre corto ni RUT';
  return `<tr data-id="${esc(row.id_intranet)}">
    <td>
      <div class="ct-name">
        <strong>${esc(row.nombre)}</strong>
        <span>${esc(meta)}</span>
      </div>
    </td>
    <td>${billHtml(row)}</td>
    <td><span class="ct-status ${row.activo ? 'is-on' : 'is-off'}">${row.activo ? 'Activo' : 'Inactivo'}</span></td>
    <td class="num">${row.enlaces_tarjas}</td>
    <td class="num">${row.enlaces_cosecha}</td>
    <td class="ct-row-actions">
      <button type="button" class="btn btn-secondary btn-sm" data-edit="${esc(row.id_intranet)}">Editar</button>
    </td>
  </tr>`;
}

function render() {
  const rows = visibleRows();
  const titles = {
    all: 'Contratistas',
    active: 'Con actividad el último mes',
    quiet: 'Sin actividad el último mes',
  };
  cardTitle.textContent = titles[filter];
  empty.hidden = contractors.length > 0 && rows.length > 0;
  if (!contractors.length) {
    empty.textContent = 'Todavía no hay contratistas en el maestro.';
  } else if (!rows.length) {
    empty.textContent = 'Ningún contratista coincide con la búsqueda.';
  }
  card.hidden = rows.length === 0;
  countEl.textContent = activityFrom && filter !== 'quiet'
    ? `${rows.length} · actividad desde el ${activityFrom}`
    : String(rows.length);
  body.innerHTML = rows.map(rowHtml).join('');
  markOpenRow();
}

async function load() {
  const res = await fetch('/api/contratistas');
  if (res.status === 403) {
    empty.hidden = false;
    empty.textContent = 'Solo un administrador puede ver este catálogo.';
    card.hidden = true;
    return;
  }
  if (!res.ok) {
    empty.hidden = false;
    empty.textContent = 'No se pudo cargar el catálogo.';
    card.hidden = true;
    return;
  }
  const data = await res.json();
  campos = data.campos || [];
  empresasDonar = data.empresas_donar || [];
  contractors = data.contratistas || [];
  activityFrom = data.actividad_desde || '';
  if (!side.hidden && !editingId) renderEmpresas([]);
  render();
}

async function remove(id) {
  const row = contractors.find(item => item.id_intranet === id);
  const name = row ? row.nombre : 'este contratista';
  if (!window.confirm(`¿Borrar ${name} del maestro? La fila de la app queda, y el enlace pasa a vacío.`)) return;
  showError(errorEl, '');
  const res = await fetch('/api/contratistas/' + encodeURIComponent(id), { method: 'DELETE' });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    showError(errorEl, data.detail || 'No se pudo borrar.');
    return;
  }
  closePanel();
  await load();
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  showError(errorEl, '');
  saveBtn.disabled = true;
  const creating = !editingId;
  const url = creating ? '/api/contratistas' : '/api/contratistas/' + encodeURIComponent(editingId);
  try {
    const res = await fetch(url, {
      method: creating ? 'POST' : 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload()),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showError(errorEl, data.detail || 'No se pudo guardar.');
      return;
    }
    closePanel();
    await load();
  } finally {
    saveBtn.disabled = false;
  }
});

newBtn.addEventListener('click', () => openPanel(null));
cancelBtn.addEventListener('click', closePanel);
document.getElementById('ct-side-close').addEventListener('click', closePanel);
document.getElementById('ct-side-backdrop').addEventListener('click', closePanel);
deleteBtn.addEventListener('click', () => {
  if (editingId) remove(editingId);
});
searchInput.addEventListener('input', render);
document.querySelectorAll('.ct-filter').forEach(btn => {
  btn.addEventListener('click', () => {
    filter = btn.dataset.filter;
    document.querySelectorAll('.ct-filter').forEach(item => {
      item.classList.toggle('is-active', item === btn);
    });
    render();
  });
});
body.addEventListener('click', event => {
  const editBtn = event.target.closest('[data-edit]');
  const rowEl = event.target.closest('tr[data-id]');
  const id = editBtn ? editBtn.dataset.edit : (rowEl ? rowEl.dataset.id : '');
  if (!id) return;
  const row = contractors.find(item => item.id_intranet === id);
  if (row) openPanel(row);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !side.hidden) closePanel();
});

renderEmpresas([]);
load();
