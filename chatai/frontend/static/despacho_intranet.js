// Intranet despacho v2 screens. UI dates: DD/MM/YYYY.

const page = document.querySelector('.dv-page');
const pageName = page ? page.dataset.page : '';

function esc(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function fmtDate(iso) {
  const text = String(iso || '').slice(0, 10);
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (!match) return iso || 'Sin fecha';
  return `${match[3]}/${match[2]}/${match[1]}`;
}

function fmtMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return '—';
  return amount.toLocaleString('es-CL', {
    style: 'currency',
    currency: 'CLP',
    maximumFractionDigits: 0,
  });
}

function todayISO() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

function daysAgoISO(days) {
  const now = new Date();
  now.setDate(now.getDate() - days);
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

function showError(el, message) {
  if (!el) return;
  el.textContent = message || '';
  el.hidden = !message;
}

async function api(url, options) {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail;
    throw new Error(typeof detail === 'string' ? detail : 'No se pudo completar la operación');
  }
  return data;
}

function bindSide() {
  const side = document.getElementById('dv-side');
  if (!side) return;
  const close = () => {
    side.hidden = true;
    document.body.style.overflow = '';
    const odooBtn = document.getElementById('dv-odoo');
    if (odooBtn) odooBtn.hidden = true;
  };
  document.getElementById('dv-side-close')?.addEventListener('click', close);
  document.getElementById('dv-side-backdrop')?.addEventListener('click', close);
  document.getElementById('dv-cancel')?.addEventListener('click', close);
  return {
    open() {
      side.hidden = false;
      document.body.style.overflow = 'hidden';
    },
    close,
  };
}

function historyHtml(rows) {
  if (!rows.length) return '<p class="dv-status">Todavía no hay despachos.</p>';
  return rows.map(row => `
    <button type="button" class="dv-history-item" data-despacho="${esc(row.despacho_id)}">
      <strong>${esc(fmtDate(row.fecha))}</strong>
      · ${esc(row.campo || 'Sin campo')}
      · ${esc(row.chofer || 'Sin chofer')}
      · ${esc(row.patente || 'Sin patente')}
      · ${esc(row.pedidos)} pedido${row.pedidos === 1 ? '' : 's'}
    </button>
  `).join('');
}

async function bootRegistros() {
  const status = document.getElementById('dv-status');
  const errorEl = document.getElementById('dv-error');
  const timeline = document.getElementById('dv-timeline');
  const side = bindSide();
  const fromInput = document.getElementById('dv-from');
  const toInput = document.getElementById('dv-to');
  const campoSelect = document.getElementById('dv-campo');
  const odooBtn = document.getElementById('dv-odoo');
  let openDespachoId = null;
  let openDespachoDate = '';
  fromInput.value = daysAgoISO(30);
  toInput.value = todayISO();

  const campos = await api('/api/despacho/v2/campos');
  campoSelect.innerHTML = '<option value="">Todos</option>' + (campos.campos || []).map(campo =>
    `<option value="${esc(campo.id_campo)}">${esc(campo.nombre)}</option>`
  ).join('');

  async function openDetail(despachoId) {
    const item = await api('/api/despacho/v2/registros/' + encodeURIComponent(despachoId));
    openDespachoId = item.despacho_id;
    openDespachoDate = item.fecha;
    if (odooBtn) odooBtn.hidden = false;
    document.getElementById('dv-side-title').textContent = fmtDate(item.fecha);
    document.getElementById('dv-side-lead').textContent =
      `${item.campo || 'Sin campo'} · ${item.chofer || 'Sin chofer'} · ${item.patente || 'Sin patente'}`;
    const pedidos = item.pedidos || [];
    document.getElementById('dv-side-body').innerHTML = `
      <div class="dv-meta">
        <span>Chofer <strong>${esc(item.chofer || '—')}</strong></span>
        <span>RUT <strong>${esc(item.chofer_rut || '—')}</strong></span>
        <span>Patente <strong>${esc(item.patente || '—')}</strong></span>
        <span>Usuario <strong>${esc(item.usuario || '—')}</strong></span>
      </div>
      ${pedidos.length ? pedidos.map(pedido => `
        <section class="dv-pedido">
          <h3>${esc(pedido.cliente)}${pedido.destino ? ' · ' + esc(pedido.destino) : ''}</h3>
          <ul>
            ${(pedido.lineas || []).map(line => `
              <li>
                <span>${esc(line.producto)} · ${esc(line.calidad || 'Sin calidad')} · ${esc(line.forma_venta)}</span>
                <strong>${esc(line.cantidad)}${line.fecha_cosecha ? ' · cosecha ' + esc(fmtDate(line.fecha_cosecha)) : ''}</strong>
              </li>
            `).join('') || '<li>Sin productos</li>'}
          </ul>
        </section>
      `).join('') : '<p class="dv-status">Este despacho no tiene pedidos.</p>'}
    `;
    side.open();
  }

  async function load() {
    showError(errorEl, '');
    status.hidden = false;
    status.textContent = 'Cargando…';
    timeline.hidden = true;
    const params = new URLSearchParams();
    if (fromInput.value) params.set('from', fromInput.value);
    if (toInput.value) params.set('to', toInput.value);
    if (campoSelect.value) params.set('campo_id', campoSelect.value);
    try {
      const data = await api('/api/despacho/v2/registros?' + params);
      const rows = data.registros || [];
      if (!rows.length) {
        status.textContent = 'No hay despachos en este rango.';
        return;
      }
      const groups = [];
      rows.forEach(row => {
        const last = groups[groups.length - 1];
        if (!last || last.fecha !== row.fecha) groups.push({ fecha: row.fecha, rows: [row] });
        else last.rows.push(row);
      });
      timeline.innerHTML = groups.map(group => `
        <section class="dv-day">
          <div class="dv-day-head">
            <span class="dv-day-date">${esc(fmtDate(group.fecha))}</span>
            <span class="dv-day-count">${group.rows.length} despacho${group.rows.length === 1 ? '' : 's'}</span>
          </div>
          ${group.rows.map(row => `
            <button type="button" class="dv-card" data-id="${esc(row.despacho_id)}">
              <div class="dv-card-top">
                <p class="dv-card-title">${esc(row.campo || 'Sin campo')} · ${esc(row.patente || 'Sin patente')}</p>
                <span>${esc(row.pedidos)} pedido${row.pedidos === 1 ? '' : 's'} · ${esc(row.lineas)} línea${row.lineas === 1 ? '' : 's'}</span>
              </div>
              <div class="dv-meta">
                <span>Chofer <strong>${esc(row.chofer || '—')}</strong></span>
                <span>Usuario <strong>${esc(row.usuario || '—')}</strong></span>
              </div>
            </button>
          `).join('')}
        </section>
      `).join('');
      status.hidden = true;
      timeline.hidden = false;
    } catch (err) {
      status.hidden = true;
      showError(errorEl, err.message);
    }
  }

  document.getElementById('dv-reg-filters').addEventListener('submit', event => {
    event.preventDefault();
    load();
  });
  timeline.addEventListener('click', event => {
    const card = event.target.closest('[data-id]');
    if (card) openDetail(card.dataset.id).catch(err => showError(errorEl, err.message));
  });
  odooBtn?.addEventListener('click', async () => {
    if (!openDespachoId) return;
    showError(errorEl, '');
    odooBtn.disabled = true;
    odooBtn.textContent = 'Generando…';
    try {
      const res = await fetch(
        '/api/despacho/v2/registros/' + encodeURIComponent(openDespachoId) + '/odoo'
      );
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(typeof data.detail === 'string' ? data.detail : 'No se pudo generar el archivo Odoo');
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `odoo_despacho_${String(openDespachoDate).slice(0, 10)}_${openDespachoId}.csv`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
    } catch (err) {
      showError(errorEl, err.message);
    } finally {
      odooBtn.disabled = false;
      odooBtn.textContent = 'Generar archivo Odoo';
    }
  });
  await load();
}

async function bootProductos() {
  const status = document.getElementById('dv-status');
  const errorEl = document.getElementById('dv-error');
  const okEl = document.getElementById('dv-ok');
  const card = document.getElementById('dv-card');
  const body = document.getElementById('dv-body');
  const countEl = document.getElementById('dv-count');
  const search = document.getElementById('dv-search');
  const syncBtn = document.getElementById('dv-sync');
  const checkAll = document.getElementById('dv-check-all');
  const pickedEl = document.getElementById('dv-picked');
  const activateBtn = document.getElementById('dv-activate');
  const deactivateBtn = document.getElementById('dv-deactivate');
  const selectedIds = new Set();
  let productos = [];

  function visibleRows() {
    const query = search.value.trim().toLowerCase();
    return productos.filter(row => {
      const haystack = `${row.nombre || ''} ${row.odoo_id || ''}`.toLowerCase();
      return !query || haystack.includes(query);
    });
  }

  function refreshBatch() {
    const visible = visibleRows();
    const visibleIds = visible.map(row => row.producto_id);
    const markedVisible = visibleIds.filter(id => selectedIds.has(id)).length;
    pickedEl.textContent = `${selectedIds.size} marcado${selectedIds.size === 1 ? '' : 's'}`;
    activateBtn.disabled = selectedIds.size === 0;
    deactivateBtn.disabled = selectedIds.size === 0;
    checkAll.checked = visibleIds.length > 0 && markedVisible === visibleIds.length;
    checkAll.indeterminate = markedVisible > 0 && markedVisible < visibleIds.length;
  }

  function render() {
    const rows = visibleRows();
    card.hidden = rows.length === 0;
    countEl.textContent = String(rows.length);
    body.innerHTML = rows.map(row => {
      const active = row.activo !== false;
      return `
      <tr class="${active ? '' : 'dv-product-inactive'}" data-id="${esc(row.producto_id)}">
        <td class="dv-check"><input type="checkbox" data-pick="${esc(row.producto_id)}"${selectedIds.has(row.producto_id) ? ' checked' : ''} aria-label="Marcar ${esc(row.nombre)}" /></td>
        <td>${esc(row.nombre)}</td>
        <td>${esc(row.odoo_id || 'Sin centro')}</td>
        <td>${active ? 'Activo' : 'Inactivo'}</td>
        <td class="dv-row-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-toggle="${esc(row.producto_id)}" data-activo="${active ? '0' : '1'}">
            ${active ? 'Desactivar' : 'Activar'}
          </button>
        </td>
      </tr>
    `;
    }).join('');
    if (!productos.length) {
      status.hidden = false;
      status.textContent = 'Todavía no hay productos.';
    } else if (!rows.length) {
      status.hidden = false;
      status.textContent = 'Ningún producto coincide con la búsqueda.';
    } else {
      status.hidden = true;
    }
    refreshBatch();
  }

  async function load() {
    const data = await api('/api/despacho/v2/productos');
    productos = data.productos || [];
    const known = new Set(productos.map(row => row.producto_id));
    [...selectedIds].forEach(id => {
      if (!known.has(id)) selectedIds.delete(id);
    });
    render();
  }

  async function setSelectedActive(nextActive) {
    const ids = [...selectedIds];
    if (!ids.length) return;
    const question = nextActive
      ? `¿Activar ${ids.length} producto${ids.length === 1 ? '' : 's'}? Volverán a aparecer en la app de despachos.`
      : `¿Desactivar ${ids.length} producto${ids.length === 1 ? '' : 's'}? Dejarán de aparecer en la app de despachos.`;
    if (!window.confirm(question)) return;
    showError(errorEl, '');
    okEl.hidden = true;
    activateBtn.disabled = true;
    deactivateBtn.disabled = true;
    try {
      const result = await api('/api/despacho/v2/productos', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ producto_ids: ids, activo: nextActive }),
      });
      selectedIds.clear();
      okEl.hidden = false;
      okEl.textContent = nextActive
        ? `${result.updated} producto${result.updated === 1 ? '' : 's'} activado${result.updated === 1 ? '' : 's'}.`
        : `${result.updated} producto${result.updated === 1 ? '' : 's'} desactivado${result.updated === 1 ? '' : 's'}.`;
      await load();
    } catch (err) {
      refreshBatch();
      showError(errorEl, err.message);
    }
  }

  search.addEventListener('input', render);
  checkAll.addEventListener('change', () => {
    visibleRows().forEach(row => {
      if (checkAll.checked) selectedIds.add(row.producto_id);
      else selectedIds.delete(row.producto_id);
    });
    render();
  });
  body.addEventListener('change', event => {
    const input = event.target.closest('[data-pick]');
    if (!input) return;
    if (input.checked) selectedIds.add(input.dataset.pick);
    else selectedIds.delete(input.dataset.pick);
    refreshBatch();
  });
  activateBtn.addEventListener('click', () => setSelectedActive(true));
  deactivateBtn.addEventListener('click', () => setSelectedActive(false));
  body.addEventListener('click', async event => {
    const button = event.target.closest('[data-toggle]');
    if (!button) return;
    const productoId = button.dataset.toggle;
    const nextActive = button.dataset.activo === '1';
    const row = productos.find(item => item.producto_id === productoId);
    const label = row ? row.nombre : 'este producto';
    const question = nextActive
      ? `¿Activar ${label}? Volverá a aparecer en la app de despachos.`
      : `¿Desactivar ${label}? Dejará de aparecer en la app de despachos.`;
    if (!window.confirm(question)) return;
    showError(errorEl, '');
    okEl.hidden = true;
    button.disabled = true;
    try {
      await api('/api/despacho/v2/productos/' + encodeURIComponent(productoId), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ activo: nextActive }),
      });
      okEl.hidden = false;
      okEl.textContent = nextActive ? 'Producto activado.' : 'Producto desactivado.';
      await load();
    } catch (err) {
      button.disabled = false;
      showError(errorEl, err.message);
    }
  });
  syncBtn.addEventListener('click', async () => {
    showError(errorEl, '');
    okEl.hidden = true;
    syncBtn.disabled = true;
    syncBtn.textContent = 'Sincronizando…';
    try {
      const result = await api('/api/despacho/v2/productos/sync', { method: 'POST' });
      okEl.hidden = false;
      okEl.textContent = `Listo: ${result.created} nuevos, ${result.updated} actualizados, ${result.unchanged} sin cambio.`;
      await load();
    } catch (err) {
      showError(errorEl, err.message);
    } finally {
      syncBtn.disabled = false;
      syncBtn.textContent = 'Sincronizar con Odoo';
    }
  });

  try {
    await load();
  } catch (err) {
    status.hidden = true;
    showError(errorEl, err.message);
  }
}

async function bootPrecios() {
  const status = document.getElementById('dv-status');
  const errorEl = document.getElementById('dv-error');
  const formError = document.getElementById('dv-form-error');
  const card = document.getElementById('dv-card');
  const body = document.getElementById('dv-body');
  const countEl = document.getElementById('dv-count');
  const search = document.getElementById('dv-search');
  const side = bindSide();
  const deleteBtn = document.getElementById('dv-delete');
  let catalog = { precios: [], productos: [], calidades: [], formas: [], clientes: [] };
  let editingId = null;

  function fillSelect(id, rows, valueKey, labelKey, blank) {
    const select = document.getElementById(id);
    const options = blank ? [`<option value="">${blank}</option>`] : [];
    rows.forEach(row => {
      options.push(`<option value="${esc(row[valueKey])}">${esc(row[labelKey])}</option>`);
    });
    select.innerHTML = options.join('');
  }

  function activeProducts() {
    return (catalog.productos || []).filter(row => row.activo !== false);
  }

  function fillCatalogs(currentProductId) {
    const products = activeProducts();
    if (currentProductId && !products.some(row => row.producto_id === currentProductId)) {
      const current = (catalog.productos || []).find(row => row.producto_id === currentProductId);
      if (current) products.unshift(current);
    }
    fillSelect('dv-producto', products, 'producto_id', 'nombre');
    fillSelect('dv-calidad', catalog.calidades, 'calidad_id', 'nombre');
    fillSelect('dv-forma', catalog.formas, 'forma_venta_id', 'nombre');
    fillSelect('dv-cliente', catalog.clientes, 'cliente_id', 'nombre', 'Precio general');
  }

  const selectedProductIds = new Set();

  function checkedValues(listId) {
    return [...document.querySelectorAll(`#${listId} input[type="checkbox"]:checked`)]
      .map(input => input.value);
  }

  function refreshPickCounts() {
    const productos = selectedProductIds.size;
    const clientes = checkedValues('dv-cliente-list').length;
    document.getElementById('dv-producto-count').textContent =
      `${productos} marcado${productos === 1 ? '' : 's'}`;
    document.getElementById('dv-cliente-count').textContent =
      `${clientes} marcado${clientes === 1 ? '' : 's'}`;
  }

  function renderProductPicks() {
    const query = document.getElementById('dv-producto-filter').value.trim().toLowerCase();
    document.getElementById('dv-producto-list').innerHTML = activeProducts()
      .filter(row => !query || String(row.nombre || '').toLowerCase().includes(query))
      .map(row => `
        <label>
          <input type="checkbox" value="${esc(row.producto_id)}"${selectedProductIds.has(row.producto_id) ? ' checked' : ''} />
          ${esc(row.nombre)}
        </label>
      `).join('') || '<p class="dv-status">Ningún producto coincide.</p>';
    refreshPickCounts();
  }

  function renderClientPicks(selected) {
    const chosen = new Set(selected || ['']);
    const rows = [{ cliente_id: '', nombre: 'Precio general' }].concat(catalog.clientes);
    document.getElementById('dv-cliente-list').innerHTML = rows.map(row => `
      <label>
        <input type="checkbox" value="${esc(row.cliente_id)}"${chosen.has(row.cliente_id) ? ' checked' : ''} />
        ${esc(row.nombre)}
      </label>
    `).join('');
    refreshPickCounts();
  }

  function setPickMode(editing) {
    document.getElementById('dv-producto-single').hidden = !editing;
    document.getElementById('dv-cliente-single').hidden = !editing;
    document.getElementById('dv-producto-multi').hidden = editing;
    document.getElementById('dv-cliente-multi').hidden = editing;
  }

  function render() {
    const query = search.value.trim().toLowerCase();
    const rows = catalog.precios.filter(row => {
      const haystack = [row.producto, row.calidad, row.forma_venta, row.cliente || 'general']
        .join(' ').toLowerCase();
      return !query || haystack.includes(query);
    });
    card.hidden = rows.length === 0;
    countEl.textContent = String(rows.length);
    body.innerHTML = rows.map(row => `
      <tr data-id="${esc(row.precio_id)}">
        <td>${esc(row.producto)}</td>
        <td>${esc(row.calidad)}</td>
        <td>${esc(row.forma_venta)}</td>
        <td>${esc(row.cliente || 'General')}</td>
        <td>${esc(fmtDate(row.fecha))}</td>
        <td class="num dv-price">${esc(fmtMoney(row.precio))}</td>
        <td class="dv-row-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-edit="${esc(row.precio_id)}">Editar</button>
        </td>
      </tr>
    `).join('');
    if (!catalog.precios.length) {
      status.hidden = false;
      status.textContent = 'Todavía no hay precios. Crea el primero para que quede visible aquí.';
    } else if (!rows.length) {
      status.hidden = false;
      status.textContent = 'Ningún precio coincide con la búsqueda.';
    } else {
      status.hidden = true;
    }
  }

  function openForm(row) {
    editingId = row ? row.precio_id : null;
    fillCatalogs(row ? row.producto_id : null);
    setPickMode(Boolean(row));
    document.getElementById('dv-side-title').textContent = row ? 'Editar precio' : 'Nuevo precio';
    document.getElementById('dv-side-lead').textContent = row
      ? 'El monto queda visible en esta lista y lo usa el despacho.'
      : 'Marca uno o varios productos y uno o varios clientes. El mismo precio se guarda para cada combinación.';
    document.getElementById('dv-producto').value = row ? row.producto_id : (activeProducts()[0]?.producto_id || '');
    document.getElementById('dv-calidad').value = row ? row.calidad_id : (catalog.calidades[0]?.calidad_id || '');
    document.getElementById('dv-forma').value = row ? row.forma_venta_id : (catalog.formas[0]?.forma_venta_id || '');
    document.getElementById('dv-cliente').value = row ? (row.cliente_id || '') : '';
    document.getElementById('dv-precio').value = row ? row.precio : '';
    document.getElementById('dv-fecha').value = row ? String(row.fecha).slice(0, 10) : todayISO();
    document.getElementById('dv-producto-filter').value = '';
    selectedProductIds.clear();
    if (!row) {
      renderProductPicks();
      renderClientPicks(['']);
    }
    deleteBtn.hidden = !row;
    showError(formError, '');
    side.open();
    document.getElementById('dv-precio').focus();
  }

  async function load() {
    catalog = await api('/api/despacho/v2/precios');
    render();
  }

  document.getElementById('dv-new').addEventListener('click', () => openForm(null));
  search.addEventListener('input', render);
  document.getElementById('dv-producto-filter').addEventListener('input', renderProductPicks);
  document.getElementById('dv-producto-list').addEventListener('change', event => {
    const input = event.target;
    if (input.type !== 'checkbox') return;
    if (input.checked) selectedProductIds.add(input.value);
    else selectedProductIds.delete(input.value);
    refreshPickCounts();
  });
  document.getElementById('dv-cliente-list').addEventListener('change', refreshPickCounts);
  document.getElementById('dv-producto-all').addEventListener('click', () => {
    document.querySelectorAll('#dv-producto-list input[type="checkbox"]').forEach(input => {
      input.checked = true;
      selectedProductIds.add(input.value);
    });
    refreshPickCounts();
  });
  document.getElementById('dv-producto-none').addEventListener('click', () => {
    selectedProductIds.clear();
    document.querySelectorAll('#dv-producto-list input[type="checkbox"]').forEach(input => {
      input.checked = false;
    });
    refreshPickCounts();
  });
  document.getElementById('dv-cliente-all').addEventListener('click', () => {
    document.querySelectorAll('#dv-cliente-list input[type="checkbox"]').forEach(input => {
      input.checked = true;
    });
    refreshPickCounts();
  });
  document.getElementById('dv-cliente-none').addEventListener('click', () => {
    document.querySelectorAll('#dv-cliente-list input[type="checkbox"]').forEach(input => {
      input.checked = false;
    });
    refreshPickCounts();
  });
  body.addEventListener('click', event => {
    const edit = event.target.closest('[data-edit], tr[data-id]');
    if (!edit) return;
    const id = edit.dataset.edit || edit.dataset.id;
    const row = catalog.precios.find(item => item.precio_id === id);
    if (row) openForm(row);
  });
  document.getElementById('dv-form').addEventListener('submit', async event => {
    event.preventDefault();
    showError(formError, '');
    const payload = {
      calidad_id: document.getElementById('dv-calidad').value,
      forma_venta_id: document.getElementById('dv-forma').value,
      precio: document.getElementById('dv-precio').value,
      fecha: document.getElementById('dv-fecha').value,
    };
    try {
      if (editingId) {
        payload.producto_id = document.getElementById('dv-producto').value;
        payload.cliente_id = document.getElementById('dv-cliente').value;
        await api('/api/despacho/v2/precios/' + encodeURIComponent(editingId), {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
      } else {
        payload.producto_ids = [...selectedProductIds];
        payload.cliente_ids = checkedValues('dv-cliente-list');
        if (!payload.producto_ids.length) throw new Error('Marca al menos un producto');
        if (!payload.cliente_ids.length) throw new Error('Marca al menos un cliente o el precio general');
        await api('/api/despacho/v2/precios', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
      }
      side.close();
      await load();
    } catch (err) {
      showError(formError, err.message);
    }
  });
  deleteBtn.addEventListener('click', async () => {
    if (!editingId || !window.confirm('¿Borrar este precio?')) return;
    try {
      await api('/api/despacho/v2/precios/' + encodeURIComponent(editingId), { method: 'DELETE' });
      side.close();
      await load();
    } catch (err) {
      showError(formError, err.message);
    }
  });

  try {
    await load();
  } catch (err) {
    status.hidden = true;
    showError(errorEl, err.message);
  }
}

async function bootCatalog(kind) {
  const isDriver = kind === 'choferes';
  const status = document.getElementById('dv-status');
  const errorEl = document.getElementById('dv-error');
  const formError = document.getElementById('dv-form-error');
  const card = document.getElementById('dv-card');
  const body = document.getElementById('dv-body');
  const countEl = document.getElementById('dv-count');
  const search = document.getElementById('dv-search');
  const side = bindSide();
  const deleteBtn = document.getElementById('dv-delete');
  const historyBox = document.getElementById('dv-history');
  const historyBody = document.getElementById('dv-history-body');
  let rows = [];
  let editingId = null;

  function render() {
    const query = search.value.trim().toLowerCase();
    const visible = rows.filter(row => {
      const haystack = isDriver
        ? `${row.nombre || ''} ${row.rut || ''}`
        : `${row.patente || ''}`;
      return !query || haystack.toLowerCase().includes(query);
    });
    card.hidden = visible.length === 0;
    countEl.textContent = String(visible.length);
    body.innerHTML = visible.map(row => isDriver ? `
      <tr data-id="${esc(row.chofer_id)}">
        <td>${esc(row.nombre)}</td>
        <td>${esc(row.rut || '—')}</td>
        <td class="num">${esc(row.despachos)}</td>
        <td class="dv-row-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-edit="${esc(row.chofer_id)}">Editar</button>
        </td>
      </tr>
    ` : `
      <tr data-id="${esc(row.vehiculo_id)}">
        <td>${esc(row.patente)}</td>
        <td class="num">${esc(row.despachos)}</td>
        <td class="dv-row-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-edit="${esc(row.vehiculo_id)}">Ver</button>
        </td>
      </tr>
    `).join('');
    if (!rows.length) {
      status.hidden = false;
      status.textContent = isDriver ? 'Todavía no hay choferes.' : 'Todavía no hay vehículos.';
    } else if (!visible.length) {
      status.hidden = false;
      status.textContent = 'Ningún registro coincide con la búsqueda.';
    } else {
      status.hidden = true;
    }
  }

  async function loadHistory(id) {
    historyBox.hidden = false;
    historyBody.innerHTML = '<p class="dv-status">Cargando historial…</p>';
    const path = isDriver
      ? `/api/despacho/v2/choferes/${encodeURIComponent(id)}/historial`
      : `/api/despacho/v2/vehiculos/${encodeURIComponent(id)}/historial`;
    const data = await api(path);
    historyBody.innerHTML = historyHtml(data.registros || []);
  }

  function openForm(row) {
    editingId = row ? (isDriver ? row.chofer_id : row.vehiculo_id) : null;
    document.getElementById('dv-side-title').textContent = row
      ? (isDriver ? row.nombre : row.patente)
      : (isDriver ? 'Nuevo chofer' : 'Nuevo vehículo');
    if (isDriver) {
      document.getElementById('dv-nombre').value = row ? row.nombre : '';
      document.getElementById('dv-rut').value = row ? (row.rut || '') : '';
    } else {
      document.getElementById('dv-patente').value = row ? row.patente : '';
    }
    deleteBtn.hidden = !row;
    historyBox.hidden = !row;
    historyBody.innerHTML = '';
    showError(formError, '');
    side.open();
    if (row) loadHistory(editingId).catch(err => showError(formError, err.message));
  }

  async function load() {
    const data = await api(isDriver ? '/api/despacho/v2/choferes' : '/api/despacho/v2/vehiculos');
    rows = isDriver ? (data.choferes || []) : (data.vehiculos || []);
    render();
  }

  document.getElementById('dv-new').addEventListener('click', () => openForm(null));
  search.addEventListener('input', render);
  body.addEventListener('click', event => {
    const target = event.target.closest('[data-edit], tr[data-id]');
    if (!target) return;
    const id = target.dataset.edit || target.dataset.id;
    const row = rows.find(item => (isDriver ? item.chofer_id : item.vehiculo_id) === id);
    if (row) openForm(row);
  });
  document.getElementById('dv-form').addEventListener('submit', async event => {
    event.preventDefault();
    showError(formError, '');
    const payload = isDriver
      ? { nombre: document.getElementById('dv-nombre').value, rut: document.getElementById('dv-rut').value }
      : { patente: document.getElementById('dv-patente').value };
    const base = isDriver ? '/api/despacho/v2/choferes' : '/api/despacho/v2/vehiculos';
    try {
      if (editingId) {
        await api(base + '/' + encodeURIComponent(editingId), {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
      } else {
        await api(base, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
      }
      side.close();
      await load();
    } catch (err) {
      showError(formError, err.message);
    }
  });
  deleteBtn.addEventListener('click', async () => {
    if (!editingId) return;
    const label = isDriver ? 'este chofer' : 'este vehículo';
    if (!window.confirm(`¿Borrar ${label}?`)) return;
    const base = isDriver ? '/api/despacho/v2/choferes' : '/api/despacho/v2/vehiculos';
    try {
      await api(base + '/' + encodeURIComponent(editingId), { method: 'DELETE' });
      side.close();
      await load();
    } catch (err) {
      showError(formError, err.message);
    }
  });

  try {
    await load();
  } catch (err) {
    status.hidden = true;
    showError(errorEl, err.message);
  }
}

if (pageName === 'registros') bootRegistros().catch(err => showError(document.getElementById('dv-error'), err.message));
if (pageName === 'productos') bootProductos();
if (pageName === 'precios') bootPrecios();
if (pageName === 'choferes') bootCatalog('choferes');
if (pageName === 'vehiculos') bootCatalog('vehiculos');
