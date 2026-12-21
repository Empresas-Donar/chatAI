const Liquidaciones = (() => {
  let pendingSend = null;
  let confirmBound = false;
  let sending = false;

  function el(id) {
    return document.getElementById(id);
  }

  function showError(message) {
    const box = el('liq-error');
    if (!box) return;
    box.hidden = !message;
    box.textContent = message || '';
  }

  function setStatus(message) {
    const box = el('liq-status');
    if (box) box.textContent = message || '';
  }

  async function readJson(response) {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      throw new Error(typeof detail === 'string' ? detail : 'No se pudo completar la consulta');
    }
    return data;
  }

  function escapeHtml(value) {
    return String(value || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function ordersButton(item) {
    const ready = Boolean(item.general_approved);
    const wait = 'Disponible cuando aprueban el jefe de campo y el jefe general.';
    if (!ready) {
      return `<button type="button" class="btn btn-secondary btn-sm" disabled title="${wait}">Órdenes</button>`;
    }
    return `<button type="button" class="btn btn-secondary btn-sm liq-orders-open" data-farm="${escapeHtml(item.farm_id)}" data-contractor="${escapeHtml(item.contractor)}" data-empresa="${escapeHtml(item.empresa)}" data-kind="${escapeHtml(item.kind)}" data-from="${escapeHtml(item.start_date)}" data-to="${escapeHtml(item.end_date)}" data-from-ui="${escapeHtml(item.start_date_ui || '')}" data-to-ui="${escapeHtml(item.end_date_ui || '')}">Órdenes</button>`;
  }

  function countLabel(count, singular, plural) {
    return `${count} ${count === 1 ? singular : plural}`;
  }

  function openLabel(count) {
    if (!count) return 'Sin órdenes en proceso';
    return `${countLabel(count, 'orden', 'órdenes')} en proceso`;
  }

  function sendCountLabel(count) {
    return countLabel(count, 'envío', 'envíos');
  }

  const MONTHS = [
    'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
    'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre',
  ];

  function monthKey(item) {
    return String(item.end_date || '').slice(0, 7);
  }

  function monthLabel(key) {
    const [year, month] = String(key || '').split('-');
    const name = MONTHS[Number(month) - 1];
    if (!name || !year) return key;
    return `${name} ${year}`;
  }

  function timelineItem(item) {
    const confirmBtn = item.can_confirm
      ? `<button type="button" class="btn btn-primary btn-sm liq-confirm" data-id="${escapeHtml(item.id)}">Confirmar borrador</button>`
      : '';
    return `<li class="liq-timeline-item">
      <a class="liq-timeline-link" href="/tarjas/liquidaciones/${escapeHtml(item.id)}">
        <div class="liq-timeline-main">
          <strong>${escapeHtml(item.start_date_ui)} – ${escapeHtml(item.end_date_ui)}</strong>
          <span>${escapeHtml(item.kind_label || 'Tarjas')} · ${countLabel(item.contractor_count, 'contratista', 'contratistas')} · ${countLabel(item.farm_count, 'campo', 'campos')} · ${openLabel(item.open_count)}${item.send_total ? ` · ${sendCountLabel(item.send_total)}` : ''}</span>
        </div>
        <span class="liq-pill liq-pill--${escapeHtml(item.status)}">${escapeHtml(item.status_label)}</span>
      </a>
      ${confirmBtn}
      ${moreMenu(item)}
    </li>`;
  }

  function moreMenu(item) {
    const label = `${item.start_date_ui} – ${item.end_date_ui}`;
    return `<div class="liq-more">
      <button type="button" class="liq-more-btn" aria-label="Más acciones" aria-haspopup="menu" aria-expanded="false">
        <span aria-hidden="true">⋯</span>
      </button>
      <div class="liq-more-menu" hidden role="menu">
        <button type="button" class="liq-more-item liq-delete" role="menuitem" data-id="${escapeHtml(item.id)}" data-label="${escapeHtml(label)}">Eliminar liquidación</button>
      </div>
    </div>`;
  }

  function rowActions(item, weekId) {
    const previewBtn = item.can_preview
      ? `<button type="button" class="btn btn-secondary btn-sm liq-preview-open" data-id="${escapeHtml(weekId)}" data-farm="${escapeHtml(item.farm_id)}" data-contractor="${escapeHtml(item.contractor)}" data-empresa="${escapeHtml(item.empresa)}">Vista previa</button>`
      : '';
    const sendLabel = item.send_label || 'Solicitar aprobación';
    const sendText = sendLabel.indexOf('Volver') === 0 ? 'Reenviar' : 'Solicitar';
    const sendBtn = item.can_send
      ? `<button type="button" class="btn btn-primary btn-sm liq-send" title="${escapeHtml(sendLabel)}" data-id="${escapeHtml(weekId)}" data-farm="${escapeHtml(item.farm_id)}" data-contractor="${escapeHtml(item.contractor)}" data-empresa="${escapeHtml(item.empresa)}">${escapeHtml(sendText)}</button>`
      : '';
    const field = !item.can_confirm
      ? `<label class="liq-approve-label">
          <input class="liq-approve" type="checkbox" data-id="${escapeHtml(weekId)}" data-farm="${escapeHtml(item.farm_id)}" data-contractor="${escapeHtml(item.contractor)}" data-level="campo" ${item.field_approved ? 'checked' : ''} ${item.can_approve_field ? '' : 'disabled'} />
          Jefe de campo
        </label>`
      : '';
    const general = !item.can_confirm
      ? `<label class="liq-approve-label">
          <input class="liq-approve" type="checkbox" data-id="${escapeHtml(weekId)}" data-farm="${escapeHtml(item.farm_id)}" data-contractor="${escapeHtml(item.contractor)}" data-level="general" ${item.general_approved ? 'checked' : ''} ${item.can_approve_general ? '' : 'disabled'} />
          Jefe general
        </label>`
      : '';
    const orders = !item.can_confirm ? ordersButton(item) : '';
    return {
      send: `<div class="liq-row-send">${previewBtn}${sendBtn}</div>`,
      approve: `<div class="liq-row-approve">${field}${general}</div>`,
      orders: `<div class="liq-row-order">${orders}</div>`,
    };
  }

  function rowHtml(item, weekId, withActions) {
    const pill = item.status_label
      ? `<span class="liq-pill liq-row-status liq-pill--${escapeHtml(item.status)}">${escapeHtml(item.status_label)}</span>`
      : '';
    const sentBits = [];
    if (item.send_count) sentBits.push(sendCountLabel(item.send_count));
    if (item.sent_ui) sentBits.push(`Enviado ${item.sent_ui}`);
    const update = item.has_update
      ? '<span class="liq-pill liq-pill--update">Hay actualización</span>'
      : '';
    const pick = withActions && item.can_send
      ? `<label class="liq-pick-label">
          <input class="liq-pick" type="checkbox" data-id="${escapeHtml(weekId)}" data-farm="${escapeHtml(item.farm_id)}" data-contractor="${escapeHtml(item.contractor)}" data-empresa="${escapeHtml(item.empresa)}" />
        </label>`
      : (withActions ? '<span class="liq-pick-spacer"></span>' : '');
    const actions = withActions ? rowActions(item, weekId) : null;
    return `<div class="liq-row${withActions ? ' liq-row--work' : ''}">
      ${pick}
      <div class="liq-row-main">
        <strong>${escapeHtml(item.contractor)}</strong>
        <span>${item.approved_count} de ${item.row_count} tarjas${sentBits.length ? ` · ${sentBits.join(' · ')}` : ''}</span>
        ${update}
      </div>
      ${pill}
      ${actions ? `${actions.send}${actions.approve}${actions.orders}` : ''}
    </div>`;
  }

  function farmSections(items, weekId, withActions) {
    const farms = [];
    const byFarm = {};
    items.forEach(item => {
      const key = item.empresa;
      if (!byFarm[key]) {
        byFarm[key] = [];
        farms.push(key);
      }
      byFarm[key].push(item);
    });
    farms.sort((a, b) => a.localeCompare(b, 'es'));
    return farms.map(farm => {
      const rows = byFarm[farm];
      const openCount = rows.filter(item => item.status !== 'aprobado').length;
      const meta = withActions
        ? `<span>${countLabel(rows.length, 'contratista', 'contratistas')} · ${openLabel(openCount)}</span>`
        : '';
      const farmId = rows[0] && rows[0].farm_id;
      const farmPick = withActions && rows.some(item => item.can_send)
        ? `<label class="liq-pick-label">
            <input class="liq-pick-farm" type="checkbox" data-farm="${escapeHtml(farmId)}" />
            Todos
          </label>`
        : '';
      const head = withActions
        ? `<div class="liq-list-head" aria-hidden="true">
            <span></span>
            <span>Contratista</span>
            <span>Estado</span>
            <span>Envío</span>
            <span>Aprobación</span>
            <span>Órdenes</span>
          </div>`
        : '';
      return `<section class="liq-farm">
        <div class="liq-farm-head">
          ${farmPick}
          <h3>${escapeHtml(farm)}</h3>
          ${meta}
        </div>
        <div class="liq-list">${head}${rows.map(item => rowHtml(item, weekId, withActions)).join('')}</div>
      </section>`;
    }).join('');
  }

  function bindCardActions(host, reload) {
    host.querySelectorAll('.liq-preview-open').forEach(btn => {
      btn.addEventListener('click', () => openConfirm({
        id: btn.getAttribute('data-id'),
        farm_id: btn.getAttribute('data-farm'),
        contractor: btn.getAttribute('data-contractor'),
        empresa: btn.getAttribute('data-empresa'),
        previewOnly: true,
        reload,
      }));
    });
    host.querySelectorAll('.liq-send').forEach(btn => {
      btn.addEventListener('click', () => openConfirm({
        id: btn.getAttribute('data-id'),
        contractors: [{
          farm_id: btn.getAttribute('data-farm'),
          contractor: btn.getAttribute('data-contractor'),
          empresa: btn.getAttribute('data-empresa'),
        }],
        reload,
      }));
    });
    bindPicks(host, reload);
    host.querySelectorAll('.liq-orders-open').forEach(btn => {
      btn.addEventListener('click', () => openOrders({
        farm_id: btn.getAttribute('data-farm'),
        contractor: btn.getAttribute('data-contractor'),
        empresa: btn.getAttribute('data-empresa'),
        kind: btn.getAttribute('data-kind'),
        start_date: btn.getAttribute('data-from'),
        end_date: btn.getAttribute('data-to'),
        start_date_ui: btn.getAttribute('data-from-ui'),
        end_date_ui: btn.getAttribute('data-to-ui'),
      }));
    });
    host.querySelectorAll('.liq-approve').forEach(box => {
      box.addEventListener('change', () => approveOne(box, reload));
    });
    host.querySelectorAll('.liq-confirm').forEach(btn => {
      btn.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        confirmDraft(btn.getAttribute('data-id'), reload);
      });
    });
    host.querySelectorAll('.liq-more-btn').forEach(btn => {
      btn.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        toggleMore(btn);
      });
    });
    host.querySelectorAll('.liq-delete').forEach(btn => {
      btn.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        closeMoreMenus();
        openDelete({
          id: btn.getAttribute('data-id'),
          label: btn.getAttribute('data-label'),
          reload,
        });
      });
    });
  }

  let moreBound = false;

  function closeMoreMenus(except) {
    document.querySelectorAll('.liq-more').forEach(box => {
      if (box === except) return;
      const menu = box.querySelector('.liq-more-menu');
      const btn = box.querySelector('.liq-more-btn');
      if (menu) menu.hidden = true;
      if (btn) btn.setAttribute('aria-expanded', 'false');
    });
  }

  function toggleMore(btn) {
    const box = btn.closest('.liq-more');
    const menu = box && box.querySelector('.liq-more-menu');
    if (!box || !menu) return;
    const open = menu.hidden;
    closeMoreMenus(open ? box : null);
    menu.hidden = !open;
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  function bindMore() {
    if (moreBound) return;
    document.addEventListener('click', () => closeMoreMenus());
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') closeMoreMenus();
    });
    moreBound = true;
  }

  const phoneKey = 'donar.trialPhone';

  function savedPhone() {
    try {
      return localStorage.getItem(phoneKey) || '';
    } catch (err) {
      return '';
    }
  }

  function rememberPhone(phone) {
    try {
      localStorage.setItem(phoneKey, phone);
    } catch (err) {
      /* private mode */
    }
  }

  function trialPhone(raw) {
    const text = String(raw || '');
    if (text.indexOf('@') !== -1 || text.toLowerCase().indexOf('g.us') !== -1) return '';
    let digits = text.replace(/\D/g, '');
    if (digits.indexOf('00') === 0) digits = digits.slice(2);
    if (digits.length === 9 && digits.charAt(0) === '9') digits = '56' + digits;
    if (digits.length !== 11 || digits.slice(0, 3) !== '569') return '';
    return digits;
  }

  function showPhoneError(text) {
    const box = el('liq-confirm-phone-error');
    if (!box) return;
    box.hidden = !text;
    box.textContent = text || '';
  }

  function showSendError(text) {
    const box = el('liq-confirm-send-error');
    if (!box) return;
    box.hidden = !text;
    box.textContent = text || '';
  }

  function setSendBusy(busy, text, done) {
    sending = Boolean(busy);
    const state = el('liq-send-state');
    const label = el('liq-send-state-text');
    if (label && text) label.textContent = text;
    if (state) {
      state.hidden = !busy;
      state.classList.toggle('is-done', Boolean(done));
    }
    const card = state && state.closest('.liq-modal-card');
    if (card) card.classList.toggle('is-sending', Boolean(busy));
    ['liq-confirm-cancel', 'liq-confirm-trial', 'liq-confirm-ok', 'liq-preview-edit', 'liq-confirm-phone']
      .forEach(id => {
        const node = el(id);
        if (node) node.disabled = Boolean(busy);
      });
  }

  function bindConfirm() {
    if (confirmBound) return;
    const cancel = el('liq-confirm-cancel');
    const ok = el('liq-confirm-ok');
    const trial = el('liq-confirm-trial');
    if (cancel) cancel.addEventListener('click', closeConfirm);
    if (ok) ok.addEventListener('click', () => sendPending(false));
    if (trial) trial.addEventListener('click', () => sendPending(true));
    const edit = el('liq-preview-edit');
    if (edit) {
      edit.addEventListener('input', () => {
        if (pendingSend) pendingSend.dirty = true;
        paintPreviewMessage();
      });
    }
    confirmBound = true;
  }

  async function historyPage() {
    showError('');
    bindConfirm();
    bindDelete();
    bindMore();
    try {
      const data = await readJson(await fetch('/api/tarjas/liquidaciones'));
      const host = el('liq-history');
      const items = data.liquidations || [];
      if (!items.length) {
        setStatus('Todavía no hay liquidaciones.');
        host.hidden = true;
        return;
      }
      setStatus('');
      host.hidden = false;
      const months = [];
      const byMonth = {};
      items.forEach(item => {
        const key = monthKey(item);
        if (!byMonth[key]) {
          byMonth[key] = [];
          months.push(key);
        }
        byMonth[key].push(item);
      });
      host.innerHTML = months.map(key => `<section class="liq-month">
        <h2>${escapeHtml(monthLabel(key))}</h2>
        <ol class="liq-timeline">${byMonth[key].map(timelineItem).join('')}</ol>
      </section>`).join('');
      bindCardActions(host, historyPage);
    } catch (err) {
      setStatus('');
      showError(err.message);
    }
  }

  function isoDate(value) {
    const year = value.getFullYear();
    const month = String(value.getMonth() + 1).padStart(2, '0');
    const day = String(value.getDate()).padStart(2, '0');
    return `${year}-${month}-${day}`;
  }

  function lastClosedMonthRange(now) {
    const today = now || new Date();
    const firstThisMonth = new Date(today.getFullYear(), today.getMonth(), 1);
    const lastPrev = new Date(firstThisMonth.getTime() - 86400000);
    const firstPrev = new Date(lastPrev.getFullYear(), lastPrev.getMonth(), 1);
    return { from: isoDate(firstPrev), to: isoDate(lastPrev) };
  }

  function applyKindDates() {
    const kind = el('liq-kind').value;
    if (kind === 'tractorista') {
      const month = lastClosedMonthRange();
      el('liq-from').value = month.from;
      el('liq-to').value = month.to;
      return;
    }
    const week = typeof currentWeekRange === 'function' ? currentWeekRange() : null;
    if (week) {
      el('liq-from').value = week.from;
      el('liq-to').value = week.to;
    }
  }

  function createPage() {
    applyKindDates();
    el('liq-kind').addEventListener('change', applyKindDates);
    el('liq-preview').addEventListener('click', preview);
    el('liq-create').addEventListener('click', create);
  }

  async function preview() {
    showError('');
    setStatus('Buscando contratistas…');
    const start = el('liq-from').value;
    const end = el('liq-to').value;
    const kind = el('liq-kind').value;
    try {
      const params = new URLSearchParams({ start_date: start, end_date: end, kind });
      const data = await readJson(await fetch(`/api/tarjas/liquidaciones/contratistas?${params}`));
      const body = el('liq-preview-body');
      const contractors = data.contractors || [];
      el('liq-period').hidden = false;
      el('liq-period').textContent = `${data.start_date_ui} – ${data.end_date_ui}`;
      el('liq-preview-card').hidden = false;
      el('liq-preview-count').textContent = contractors.length
        ? `${contractors.length} contratistas tuvieron tarjas`
        : '';
      if (!contractors.length) {
        body.innerHTML = '<p class="liq-status">No hay contratistas con tarjas en esas fechas.</p>';
        el('liq-create-actions').hidden = true;
        setStatus('');
        return;
      }
      body.innerHTML = farmSections(contractors.map(item => ({
        ...item,
        kind_label: data.kind_label,
      })), null, false);
      el('liq-create-actions').hidden = false;
      const existing = el('liq-open-existing');
      if (data.existing_id) {
        existing.hidden = false;
        existing.href = `/tarjas/liquidaciones/${encodeURIComponent(data.existing_id)}`;
        el('liq-create').hidden = true;
        setStatus('Ya hay una liquidación para esas fechas.');
      } else {
        existing.hidden = true;
        el('liq-create').hidden = false;
        setStatus('Estos contratistas tuvieron tarjas.');
      }
    } catch (err) {
      setStatus('');
      showError(err.message);
    }
  }

  async function create() {
    showError('');
    setStatus('Creando liquidación…');
    try {
      const data = await readJson(await fetch('/api/tarjas/liquidaciones', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          kind: el('liq-kind').value,
          start_date: el('liq-from').value,
          end_date: el('liq-to').value,
        }),
      }));
      window.location.href = `/tarjas/liquidaciones/${encodeURIComponent(data.id)}`;
    } catch (err) {
      setStatus('');
      showError(err.message);
    }
  }

  function detailPage() {
    const host = document.querySelector('[data-liquidation-id]');
    const id = host && host.getAttribute('data-liquidation-id');
    bindConfirm();
    bindDelete();
    bindMore();
    bindOrders();
    loadDetail(id);
  }

  async function loadDetail(id) {
    showError('');
    try {
      const data = await readJson(await fetch(`/api/tarjas/liquidaciones/${encodeURIComponent(id)}`));
      renderDetail(data);
    } catch (err) {
      setStatus('');
      showError(err.message);
    }
  }

  function renderDetail(item) {
    el('liq-title').textContent = `${item.kind_label} · ${item.start_date_ui} – ${item.end_date_ui}`;
    const sendBit = item.send_total ? ` · ${sendCountLabel(item.send_total)}` : '';
    el('liq-lead').textContent = `${countLabel(item.contractor_count, 'contratista', 'contratistas')} · ${countLabel(item.farm_count, 'campo', 'campos')} · ${openLabel(item.open_count)}${sendBit}. Primero aprueba el jefe de campo. Después el jefe general. Con las dos aprobaciones se generan las órdenes.`;
    const banner = el('liq-update-banner');
    if (banner) {
      const updates = Number(item.update_count || 0);
      banner.hidden = !updates;
      if (updates === 1) {
        banner.textContent = 'Hay actualización en 1 contratista. El PDF cambió después del último envío.';
      } else if (updates > 1) {
        banner.textContent = `Hay actualización en ${updates} contratistas. El PDF cambió después del último envío.`;
      } else {
        banner.textContent = '';
      }
    }
    const host = el('liq-detail-card');
    host.hidden = false;
    const confirmBtn = item.can_confirm
      ? `<button type="button" class="btn btn-primary liq-confirm" data-id="${escapeHtml(item.id)}">Confirmar borrador</button>`
      : '';
    const deleteMenu = moreMenu(item);
    const contractors = (item.contractors || []).map(row => ({
      ...row,
      kind: item.kind,
      start_date: item.start_date,
      end_date: item.end_date,
      start_date_ui: item.start_date_ui,
      end_date_ui: item.end_date_ui,
    }));
    const canBulk = !item.can_confirm && contractors.some(row => row.can_send);
    const bulkBar = canBulk
      ? `<div class="liq-bulk">
          <label class="liq-pick-label">
            <input id="liq-pick-all" type="checkbox" />
            Seleccionar todos
          </label>
          <span id="liq-pick-count">Ninguno seleccionado</span>
          <button type="button" class="btn btn-primary" id="liq-send-selected" data-id="${escapeHtml(item.id)}" disabled>Solicitar aprobación</button>
        </div>`
      : '';
    const actions = `<div class="liq-toolbar">
      ${confirmBtn ? `<div class="liq-actions">${confirmBtn}</div>` : ''}
      ${bulkBar}
      ${deleteMenu}
    </div>`;
    host.innerHTML = `${actions}${farmSections(contractors, item.id, true)}`;
    setStatus(item.status_label || '');
    bindCardActions(host, () => loadDetail(item.id));
  }

  function selectedPicks(host) {
    return [...(host || document).querySelectorAll('.liq-pick:checked')].map(box => ({
      farm_id: box.getAttribute('data-farm'),
      contractor: box.getAttribute('data-contractor'),
      empresa: box.getAttribute('data-empresa'),
      id: box.getAttribute('data-id'),
    }));
  }

  function syncPicks(host) {
    const boxes = [...host.querySelectorAll('.liq-pick')];
    const selected = boxes.filter(box => box.checked);
    const all = el('liq-pick-all');
    if (all) {
      all.checked = boxes.length > 0 && selected.length === boxes.length;
      all.indeterminate = selected.length > 0 && selected.length < boxes.length;
    }
    host.querySelectorAll('.liq-pick-farm').forEach(farmBox => {
      const farmId = farmBox.getAttribute('data-farm');
      const farmBoxes = boxes.filter(box => box.getAttribute('data-farm') === farmId);
      const farmSelected = farmBoxes.filter(box => box.checked);
      farmBox.checked = farmBoxes.length > 0 && farmSelected.length === farmBoxes.length;
      farmBox.indeterminate = farmSelected.length > 0 && farmSelected.length < farmBoxes.length;
    });
    const count = el('liq-pick-count');
    if (count) {
      count.textContent = selected.length
        ? countLabel(selected.length, 'seleccionado', 'seleccionados')
        : 'Ninguno seleccionado';
    }
    const send = el('liq-send-selected');
    if (send) send.disabled = selected.length === 0;
  }

  function bindPicks(host, reload) {
    const all = host.querySelector('#liq-pick-all');
    if (all) {
      all.addEventListener('change', () => {
        host.querySelectorAll('.liq-pick').forEach(box => {
          box.checked = all.checked;
        });
        syncPicks(host);
      });
    }
    host.querySelectorAll('.liq-pick-farm').forEach(farmBox => {
      farmBox.addEventListener('change', () => {
        const farmId = farmBox.getAttribute('data-farm');
        host.querySelectorAll('.liq-pick').forEach(box => {
          if (box.getAttribute('data-farm') === farmId) box.checked = farmBox.checked;
        });
        syncPicks(host);
      });
    });
    host.querySelectorAll('.liq-pick').forEach(box => {
      box.addEventListener('change', () => syncPicks(host));
    });
    const send = host.querySelector('#liq-send-selected');
    if (send) {
      send.addEventListener('click', () => {
        const picks = selectedPicks(host);
        if (!picks.length) return;
        openConfirm({
          id: send.getAttribute('data-id'),
          contractors: picks,
          reload,
        });
      });
    }
    syncPicks(host);
  }

  function setPreviewOnly(previewOnly) {
    const title = el('liq-confirm-title');
    const edit = el('liq-preview-edit');
    const phone = el('liq-confirm-phone');
    const cancel = el('liq-confirm-cancel');
    if (title) title.textContent = previewOnly ? 'Vista previa' : 'Así llega el mensaje';
    if (edit) edit.readOnly = Boolean(previewOnly);
    if (phone && phone.closest('label')) phone.closest('label').hidden = Boolean(previewOnly);
    const warn = document.querySelector('#liq-confirm .liq-modal-warn');
    if (warn) warn.hidden = Boolean(previewOnly);
    if (el('liq-confirm-trial')) el('liq-confirm-trial').hidden = Boolean(previewOnly);
    if (el('liq-confirm-ok')) el('liq-confirm-ok').hidden = Boolean(previewOnly);
    if (cancel) cancel.textContent = previewOnly ? 'Cerrar' : 'Cancelar';
    document.querySelectorAll('#liq-confirm .liq-preview-hint').forEach(hint => {
      if (previewOnly) {
        if (!hint.dataset.sendHint) hint.dataset.sendHint = hint.textContent;
        hint.textContent = 'Así llega el mensaje. El PDF va después del texto.';
      } else if (hint.dataset.sendHint) {
        hint.textContent = hint.dataset.sendHint;
      }
    });
  }

  function previewMessage(data, edited) {
    const template = String(edited == null ? (data.message || '') : edited);
    if (pendingSend && pendingSend.dirty && template.indexOf('{campo}') !== -1) {
      const name = (data.farm_name || data.empresa || '').trim() || 'el campo';
      return template.replaceAll('{campo}', name);
    }
    if (pendingSend && pendingSend.contractors && pendingSend.contractors.length > 1 && !pendingSend.dirty) {
      return data.message || '';
    }
    return template;
  }

  function showPreview(index) {
    const previews = (pendingSend && pendingSend.previews) || [];
    const data = previews[index] || previews[0];
    if (!data) return;
    pendingSend.previewIndex = index;
    const edit = el('liq-preview-edit');
    const several = previews.length > 1;
    if (edit && !pendingSend.dirty) {
      edit.value = several ? (data.message_template || data.message || '') : (data.message || '');
    }
    paintPreviewMessage();
    el('liq-preview-filename').textContent = data.pdf_filename || 'PDF';
    el('liq-preview-pdf').href = data.pdf_url;
    el('liq-preview-frame').src = data.pdf_url;
    document.querySelectorAll('.liq-preview-pick').forEach(btn => {
      btn.classList.toggle('is-active', Number(btn.getAttribute('data-index')) === index);
    });
  }

  function paintPreviewMessage() {
    const previews = (pendingSend && pendingSend.previews) || [];
    const index = pendingSend ? pendingSend.previewIndex || 0 : 0;
    const data = previews[index] || previews[0];
    const edit = el('liq-preview-edit');
    const bubble = el('liq-preview-message');
    if (!bubble) return;
    if (!data) {
      bubble.textContent = edit ? edit.value : '';
      return;
    }
    const several = previews.length > 1;
    const edited = pendingSend && pendingSend.dirty && edit ? edit.value : null;
    bubble.textContent = several ? previewMessage(data, edited) : (edit ? edit.value : data.message || '');
  }

  function renderPreviewPicks(previews) {
    const host = el('liq-preview-picks');
    if (!host) return;
    if (previews.length < 2) {
      host.hidden = true;
      host.innerHTML = '';
      return;
    }
    host.hidden = false;
    host.innerHTML = previews.map((data, index) => (
      `<button type="button" class="liq-preview-pick${index === 0 ? ' is-active' : ''}" data-index="${index}">${escapeHtml(data.farm_name || data.empresa)} · ${escapeHtml(data.contractor)}</button>`
    )).join('');
    host.querySelectorAll('.liq-preview-pick').forEach(btn => {
      btn.addEventListener('click', () => showPreview(Number(btn.getAttribute('data-index'))));
    });
  }

  async function openConfirm(pick) {
    const contractors = pick.contractors || [{
      farm_id: pick.farm_id,
      contractor: pick.contractor,
      empresa: pick.empresa,
    }];
    const token = {};
    pendingSend = { ...pick, contractors, dirty: false, previews: [], previewIndex: 0, token };
    showError('');
    showPhoneError('');
    showSendError('');
    setSendBusy(false);
    setPreviewOnly(Boolean(pick.previewOnly));
    const phone = el('liq-confirm-phone');
    if (phone) phone.value = savedPhone();
    const several = contractors.length > 1;
    el('liq-confirm-where').textContent = several
      ? `Cargando ${countLabel(contractors.length, 'mensaje', 'mensajes')}…`
      : 'Cargando el mensaje…';
    el('liq-preview').hidden = true;
    const picks = el('liq-preview-picks');
    if (picks) {
      picks.hidden = true;
      picks.innerHTML = '';
    }
    el('liq-confirm').hidden = false;
    try {
      const previews = await Promise.all(contractors.map(async item => {
        const params = new URLSearchParams({
          farm_id: item.farm_id,
          contractor: item.contractor,
        });
        return readJson(await fetch(
          `/api/tarjas/liquidaciones/${encodeURIComponent(pick.id)}/mensaje?${params}`
        ));
      }));
      if (!pendingSend || pendingSend.token !== token) return;
      pendingSend.previews = previews;
      const data = previews[0];
      if (several) {
        el('liq-confirm-where').textContent = `${countLabel(previews.length, 'contratista', 'contratistas')}. Cada campo recibe el texto y después el PDF de cada contratista. Si el mensaje dice {campo}, cada campo recibe su nombre.`;
      } else {
        el('liq-confirm-where').textContent = `${data.farm_name} · ${data.contractor}. Primero llega el texto y después el PDF.`;
      }
      renderPreviewPicks(previews);
      showPreview(0);
      el('liq-preview').hidden = false;
    } catch (err) {
      el('liq-confirm-where').textContent = err.message;
    }
  }

  function closeConfirm() {
    if (sending) return;
    pendingSend = null;
    const frame = el('liq-preview-frame');
    if (frame) frame.src = 'about:blank';
    const picks = el('liq-preview-picks');
    if (picks) {
      picks.hidden = true;
      picks.innerHTML = '';
    }
    showSendError('');
    setSendBusy(false);
    setPreviewOnly(false);
    el('liq-confirm').hidden = true;
  }

  async function sendPending(trial) {
    const pick = pendingSend;
    if (!pick || sending) return;
    let phone = '';
    showSendError('');
    if (trial) {
      phone = trialPhone(el('liq-confirm-phone') && el('liq-confirm-phone').value);
      if (!phone) {
        showPhoneError('Escribe un celular chileno, por ejemplo 56912345678.');
        if (el('liq-confirm-phone')) el('liq-confirm-phone').focus();
        return;
      }
      rememberPhone(phone);
    }
    const several = (pick.contractors || []).length > 1;
    const rawMessage = ((el('liq-preview-edit') && el('liq-preview-edit').value) || '').trim();
    const message = several && !pick.dirty ? null : rawMessage;
    if (!several && !rawMessage) {
      showSendError('Escribe el mensaje antes de enviar.');
      return;
    }
    if (several && pick.dirty && !rawMessage) {
      showSendError('Escribe el mensaje antes de enviar.');
      return;
    }
    showError('');
    const busyText = trial
      ? 'Enviando prueba…'
      : (several ? 'Enviando mensajes…' : 'Enviando mensaje…');
    const doneText = trial
      ? 'Prueba enviada.'
      : (several ? 'Mensajes enviados.' : 'Mensaje enviado.');
    setSendBusy(true, busyText);
    setStatus(busyText);
    try {
      await readJson(await fetch(`/api/tarjas/liquidaciones/${encodeURIComponent(pick.id)}/enviar`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          contractors: (pick.contractors || []).map(item => ({
            farm_id: item.farm_id,
            contractor: item.contractor,
          })),
          trial: Boolean(trial),
          phone: trial ? phone : null,
          message,
        }),
      }));
      setSendBusy(true, doneText, true);
      setStatus(trial ? 'Prueba enviada y registrada.' : 'Envío registrado.');
      if (typeof pick.reload === 'function') await pick.reload();
      await new Promise(resolve => setTimeout(resolve, 900));
      sending = false;
      closeConfirm();
    } catch (err) {
      setSendBusy(false);
      setStatus('');
      showSendError(err.message);
      if (typeof pick.reload === 'function') await pick.reload();
    }
  }

  async function confirmDraft(id, reload) {
    showError('');
    setStatus('Confirmando borrador…');
    try {
      await readJson(await fetch(`/api/tarjas/liquidaciones/${encodeURIComponent(id)}/confirmar`, {
        method: 'POST',
      }));
      if (typeof reload === 'function') await reload();
    } catch (err) {
      setStatus('');
      showError(err.message);
    }
  }

  async function approveOne(box, reload) {
    showError('');
    try {
      await readJson(await fetch(`/api/tarjas/liquidaciones/${encodeURIComponent(box.getAttribute('data-id'))}/aprobar`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          farm_id: box.getAttribute('data-farm'),
          contractor: box.getAttribute('data-contractor'),
          approved: box.checked,
          level: box.getAttribute('data-level'),
        }),
      }));
      if (typeof reload === 'function') await reload();
    } catch (err) {
      box.checked = !box.checked;
      showError(err.message);
    }
  }

  let pendingDelete = null;
  let deleteBound = false;

  function bindDelete() {
    if (deleteBound) return;
    const cancel = el('liq-delete-cancel');
    const ok = el('liq-delete-ok');
    if (cancel) cancel.addEventListener('click', closeDelete);
    if (ok) ok.addEventListener('click', deletePending);
    deleteBound = true;
  }

  function openDelete(pick) {
    pendingDelete = pick;
    showError('');
    el('liq-delete-where').textContent = `Se elimina la liquidación ${pick.label || ''}. Después se puede crear de nuevo.`;
    el('liq-delete').hidden = false;
  }

  function closeDelete() {
    pendingDelete = null;
    const box = el('liq-delete');
    if (box) box.hidden = true;
  }

  async function deletePending() {
    const pick = pendingDelete;
    closeDelete();
    if (!pick) return;
    showError('');
    setStatus('Eliminando liquidación…');
    try {
      await readJson(await fetch(`/api/tarjas/liquidaciones/${encodeURIComponent(pick.id)}`, {
        method: 'DELETE',
      }));
      if (document.querySelector('[data-liquidation-id]')) {
        window.location.href = '/tarjas/liquidaciones';
        return;
      }
      if (typeof pick.reload === 'function') await pick.reload();
    } catch (err) {
      setStatus('');
      showError(err.message);
    }
  }

  let orderPick = null;
  let orderDoc = 'billing';
  let orderCompanyId = '';
  let ordersBound = false;

  function orderParams(pick) {
    if (pick.kind === 'tractorista') {
      return new URLSearchParams({
        contratista: pick.contractor,
        campo: pick.empresa,
        fecha_inicio: pick.start_date,
        fecha_termino: pick.end_date,
      });
    }
    return new URLSearchParams({
      contratista: pick.contractor,
      empresa: pick.empresa,
      fecha_inicio: pick.start_date,
      fecha_termino: pick.end_date,
    });
  }

  function orderPdfUrl(pick, doc) {
    const params = orderParams(pick);
    if (pick.kind === 'tractorista') return `/api/tarjas/tractorista/download-pdf?${params}`;
    if (orderCompanyId) params.set('company_id', orderCompanyId);
    params.set('t', String(Date.now()));
    if (doc === 'purchase') return `/api/purchase-orders/print-pdf?${params}`;
    return `/api/odoo/facturacion/pdf?${params}`;
  }

  function orderExportPreviewUrl(pick) {
    const params = orderParams(pick);
    if (pick.kind === 'tractorista') return `/api/tarjas/tractorista/export-preview?${params}`;
    return `/api/tarjas/export-preview?${params}`;
  }

  function orderExportUrl(pick) {
    const params = orderParams(pick);
    if (pick.kind === 'tractorista') return `/api/tarjas/tractorista/odoo-export?${params}`;
    return `/api/purchase-orders/odoo-export?${params}`;
  }

  function filenameFrom(response, fallback) {
    const disposition = response.headers.get('Content-Disposition') || '';
    const match = disposition.match(/filename="?([^"]+)"?/);
    return match ? match[1] : fallback;
  }

  async function downloadUrl(url, fallback) {
    const response = await fetch(url);
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      const detail = data.detail;
      throw new Error(typeof detail === 'string' ? detail : 'No se pudo descargar el archivo');
    }
    const blob = await response.blob();
    const href = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = href;
    link.download = filenameFrom(response, fallback);
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(href);
  }

  function fillOrderCompanies(companies, selected) {
    const select = el('liq-orders-company');
    if (!select) return;
    select.innerHTML = (companies || []).map(item => {
      const id = String(item.company_id);
      return `<option value="${escapeHtml(id)}">${escapeHtml(item.nombre)}</option>`;
    }).join('');
    if (selected) select.value = String(selected);
  }

  function showOrderBill(doc) {
    const box = el('liq-orders-bill');
    if (!box) return;
    box.hidden = !(orderPick && orderPick.kind !== 'tractorista' && (doc === 'billing' || doc === 'purchase'));
  }

  async function loadOrderCompany() {
    orderCompanyId = '';
    const hint = el('liq-orders-bill-hint');
    if (!orderPick || orderPick.kind === 'tractorista') return;
    const params = new URLSearchParams({
      contratista: orderPick.contractor,
      empresa: orderPick.empresa,
    });
    const data = await readJson(await fetch(`/api/odoo/facturacion/empresa?${params}`));
    orderCompanyId = data.company_id ? String(data.company_id) : '';
    fillOrderCompanies(data.companies, orderCompanyId);
    if (hint) {
      hint.textContent = data.configured
        ? 'El PDF se actualiza al cambiar la empresa. Queda guardada para este campo.'
        : 'Este contratista no tiene empresa asignada. Elige a quién facturar; el PDF se actualiza y queda guardado.';
    }
  }

  function setOrderDoc(doc) {
    if (!orderPick) return;
    orderDoc = doc;
    const billing = el('liq-orders-billing');
    const purchase = el('liq-orders-purchase');
    if (billing) billing.classList.toggle('is-active', doc === 'billing');
    if (purchase) purchase.classList.toggle('is-active', doc === 'purchase');
    const label = doc === 'purchase' ? 'Orden de compra' : 'Orden de facturación';
    if (el('liq-orders-doc')) el('liq-orders-doc').textContent = label;
    showOrderBill(doc);
    if (el('liq-orders-status')) {
      el('liq-orders-status').hidden = false;
      el('liq-orders-status').textContent = 'Cargando el PDF…';
    }
    const frame = el('liq-orders-frame');
    if (frame) frame.src = orderPdfUrl(orderPick, doc);
  }

  async function openOrders(pick) {
    orderPick = pick;
    const panel = el('liq-orders');
    if (!panel) return;
    if (el('liq-orders-farm')) el('liq-orders-farm').textContent = pick.empresa || '';
    if (el('liq-orders-title')) el('liq-orders-title').textContent = pick.contractor || 'Órdenes';
    if (el('liq-orders-period')) {
      el('liq-orders-period').textContent = `${pick.start_date_ui || ''} – ${pick.end_date_ui || ''}`;
    }
    const billing = el('liq-orders-billing');
    if (billing) billing.hidden = pick.kind === 'tractorista';
    panel.hidden = false;
    try {
      await loadOrderCompany();
    } catch (err) {
      showError(err.message);
    }
    setOrderDoc(pick.kind === 'tractorista' ? 'purchase' : 'billing');
  }

  function closeOrders() {
    orderPick = null;
    orderCompanyId = '';
    const panel = el('liq-orders');
    if (panel) panel.hidden = true;
    showOrderBill('');
    const frame = el('liq-orders-frame');
    if (frame) frame.src = 'about:blank';
  }

  async function saveOrderCompany() {
    const select = el('liq-orders-company');
    if (!orderPick || !select || !select.value) return;
    orderCompanyId = select.value;
    setOrderDoc(orderDoc);
    try {
      await readJson(await fetch('/api/odoo/facturacion/empresa', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          contratista: orderPick.contractor,
          empresa: orderPick.empresa,
          company_id: Number(select.value),
        }),
      }));
      const hint = el('liq-orders-bill-hint');
      if (hint) hint.textContent = 'El PDF se actualiza al cambiar la empresa. Queda guardada para este campo.';
    } catch (err) {
      showError(err.message);
    }
  }

  function closeOdoo() {
    const box = el('liq-odoo');
    if (box) box.hidden = true;
  }

  function renderOdooPreview(data) {
    const okRows = data.rows || [];
    const excluded = data.excluded || [];
    const body = el('liq-odoo-body');
    const wrap = el('liq-odoo-table-wrap');
    const ok = el('liq-odoo-ok');
    const warn = el('liq-odoo-warn');
    const download = el('liq-odoo-download');
    if (body) {
      body.innerHTML = okRows.concat(excluded).map(row => {
        const incomplete = Boolean(row.reason);
        return `<tr class="${incomplete ? 'is-incomplete' : ''}">
          <td>${escapeHtml(row.product_id || '–')}</td>
          <td>${escapeHtml(row.qty)}</td>
          <td>${escapeHtml(row.analytic_distribution || '–')}</td>
          <td>${escapeHtml(row.price_unit)}</td>
          <td>${incomplete ? 'Incompleta' : 'OK'}</td>
        </tr>`;
      }).join('') || '<tr><td colspan="5">Sin líneas para este período</td></tr>';
    }
    if (wrap) wrap.hidden = false;
    const ready = okRows.length > 0 && excluded.length === 0;
    if (ok) ok.hidden = !ready;
    if (warn) {
      warn.hidden = excluded.length === 0;
      warn.textContent = excluded.length
        ? `Hay ${excluded.length} ${excluded.length === 1 ? 'fila incompleta' : 'filas incompletas'}. El archivo se descarga sin ellas.`
        : '';
    }
    if (el('liq-odoo-where')) {
      el('liq-odoo-where').textContent = `${okRows.length} ${okRows.length === 1 ? 'línea completa' : 'líneas completas'}.`;
    }
    if (download) download.disabled = okRows.length === 0;
  }

  async function openOdoo() {
    if (!orderPick) return;
    const box = el('liq-odoo');
    if (!box) return;
    box.hidden = false;
    if (el('liq-odoo-ok')) el('liq-odoo-ok').hidden = true;
    if (el('liq-odoo-warn')) el('liq-odoo-warn').hidden = true;
    if (el('liq-odoo-error')) el('liq-odoo-error').hidden = true;
    if (el('liq-odoo-table-wrap')) el('liq-odoo-table-wrap').hidden = true;
    if (el('liq-odoo-download')) el('liq-odoo-download').disabled = true;
    if (el('liq-odoo-where')) el('liq-odoo-where').textContent = 'Revisando si el archivo está completo…';
    try {
      const data = await readJson(await fetch(orderExportPreviewUrl(orderPick)));
      renderOdooPreview(data);
    } catch (err) {
      if (el('liq-odoo-error')) {
        el('liq-odoo-error').hidden = false;
        el('liq-odoo-error').textContent = err.message;
      }
      if (el('liq-odoo-where')) el('liq-odoo-where').textContent = '';
    }
  }

  function bindOrders() {
    if (ordersBound) return;
    const close = el('liq-orders-close');
    const backdrop = el('liq-orders-backdrop');
    const billing = el('liq-orders-billing');
    const purchase = el('liq-orders-purchase');
    const downloadPdf = el('liq-orders-download');
    const odoo = el('liq-orders-odoo');
    const frame = el('liq-orders-frame');
    const company = el('liq-orders-company');
    if (close) close.addEventListener('click', closeOrders);
    if (backdrop) backdrop.addEventListener('click', closeOrders);
    if (billing) billing.addEventListener('click', () => setOrderDoc('billing'));
    if (purchase) purchase.addEventListener('click', () => setOrderDoc('purchase'));
    if (company) company.addEventListener('change', saveOrderCompany);
    if (downloadPdf) {
      downloadPdf.addEventListener('click', async () => {
        if (!orderPick) return;
        try {
          await downloadUrl(orderPdfUrl(orderPick, orderDoc), 'orden.pdf');
        } catch (err) {
          showError(err.message);
        }
      });
    }
    if (odoo) odoo.addEventListener('click', openOdoo);
    if (frame) {
      frame.addEventListener('load', () => {
        if (el('liq-orders-status')) el('liq-orders-status').hidden = true;
      });
    }
    if (el('liq-odoo-cancel')) el('liq-odoo-cancel').addEventListener('click', closeOdoo);
    if (el('liq-odoo-download')) {
      el('liq-odoo-download').addEventListener('click', async () => {
        if (!orderPick) return;
        try {
          await downloadUrl(orderExportUrl(orderPick), 'odoo.xlsx');
          closeOdoo();
        } catch (err) {
          if (el('liq-odoo-error')) {
            el('liq-odoo-error').hidden = false;
            el('liq-odoo-error').textContent = err.message;
          }
        }
      });
    }
    ordersBound = true;
  }

  return { historyPage, createPage, detailPage };
})();
