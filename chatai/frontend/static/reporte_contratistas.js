(function () {
  const errorEl = document.getElementById('rpt-error');
  const statusEl = document.getElementById('rpt-status');
  const settingsEl = document.getElementById('rpt-settings');
  const messageCard = document.getElementById('rpt-message-card');
  const card = document.getElementById('rpt-card');
  const histCard = document.getElementById('rpt-hist-card');
  const body = document.getElementById('rpt-body');
  const hist = document.getElementById('rpt-hist');
  const countEl = document.getElementById('rpt-count');
  const emptyEl = document.getElementById('rpt-empty');
  const activeEl = document.getElementById('rpt-active');
  const activeText = document.getElementById('rpt-active-text');
  const switchEl = document.getElementById('rpt-switch');
  const timeEl = document.getElementById('rpt-time');
  const sendDayEl = document.getElementById('rpt-send-day');
  const daysBeforeEl = document.getElementById('rpt-days-before');
  const weekEl = document.getElementById('rpt-week');
  const rangeEl = document.getElementById('rpt-range');
  const messageEl = document.getElementById('rpt-message');
  const previewEl = document.getElementById('rpt-preview');
  const saveBtn = document.getElementById('rpt-save');
  const refreshBtn = document.getElementById('rpt-refresh');
  const sendBtn = document.getElementById('rpt-send');
  const trialBtn = document.getElementById('rpt-trial');

  let busy = false;
  const phoneKey = 'donar.trialPhone';
  const openFarms = {};
  const unmarked = {};
  let lastRows = [];
  const confirmEl = document.getElementById('rpt-confirm');
  const confirmTitle = document.getElementById('rpt-confirm-title');
  const confirmWhere = document.getElementById('rpt-confirm-where');
  const confirmList = document.getElementById('rpt-confirm-list');
  const confirmOk = document.getElementById('rpt-confirm-ok');
  const confirmCancel = document.getElementById('rpt-confirm-cancel');
  const confirmWarn = document.getElementById('rpt-confirm-warn');
  const phoneWrap = document.getElementById('rpt-confirm-phone-wrap');
  const phoneInput = document.getElementById('rpt-confirm-phone');
  const phoneError = document.getElementById('rpt-confirm-phone-error');
  const onlyDataEl = document.getElementById('rpt-only-data');

  function showError(text) {
    errorEl.hidden = !text;
    errorEl.textContent = text || '';
  }

  function setStatus(text) {
    statusEl.textContent = text || '';
  }

  async function readError(res) {
    try {
      const data = await res.json();
      if (typeof data.detail === 'string') return data.detail;
    } catch (err) {
      /* empty body */
    }
    return 'No se pudo completar';
  }

  function el(tag, text) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    return node;
  }

  function markKey(row) {
    return row.farm_id + '\n' + row.contractor;
  }

  function isMarked(row) {
    return !!row.will_send && !unmarked[markKey(row)];
  }

  function miles(value) {
    return Number(value || 0).toLocaleString('es-CL');
  }

  function selectedContractors() {
    const picks = [];
    body.querySelectorAll('input[data-contractor]:checked').forEach(function (input) {
      picks.push({
        farm_id: input.dataset.farmId,
        farm_name: input.dataset.farmName,
        contractor: input.dataset.contractor,
        tarjas: Number(input.dataset.tarjas || 0),
        capachos: Number(input.dataset.capachos || 0),
      });
    });
    return picks;
  }

  function refreshSendLabel() {
    const count = body.querySelectorAll('input[data-contractor]:checked').length;
    sendBtn.textContent = count === 1 ? 'Enviar 1 marcado' : 'Enviar ' + count + ' marcados';
    sendBtn.disabled = busy || count === 0;
    trialBtn.disabled = busy || count === 0;
  }

  function groupContractors(rows) {
    const groups = [];
    const index = {};
    rows.forEach(function (row) {
      const key = row.farm_id;
      if (!index[key]) {
        index[key] = {
          farm_id: key,
          name: row.empresa || row.farm_name || key,
          items: [],
        };
        groups.push(index[key]);
      }
      index[key].items.push(row);
    });
    return groups;
  }

  function hasData(row) {
    return (row.row_count || 0) > 0 || (row.capachos || 0) > 0 || !!row.has_cosecha;
  }

  function renderContractors(rows) {
    lastRows = rows;
    body.replaceChildren();
    const visible = onlyDataEl && onlyDataEl.checked ? rows.filter(hasData) : rows;
    const groups = groupContractors(visible);
    const count = visible.length;
    countEl.textContent = count + (count === 1 ? ' contratista' : ' contratistas');
    emptyEl.hidden = count !== 0;
    groups.forEach(function (group) {
      const sendable = group.items.filter(function (row) { return row.will_send; });
      const marked = sendable.filter(isMarked).length;
      const without = group.items.filter(function (row) { return !row.will_send; }).length;
      const tarjas = group.items.reduce(function (sum, row) { return sum + (row.row_count || 0); }, 0);
      const capachos = group.items.reduce(function (sum, row) { return sum + (row.capachos || 0); }, 0);
      const updates = group.items.filter(function (row) {
        return row.document_status === 'actualizado';
      }).length;
      const unchanged = group.items.filter(function (row) {
        return row.document_status === 'sin_cambios';
      }).length;
      const open = !!openFarms[group.farm_id];
      const farmRow = document.createElement('tr');
      farmRow.className = 'rpt-farm';
      const farmCell = document.createElement('td');
      farmCell.colSpan = 5;
      const line = document.createElement('div');
      line.className = 'rpt-farm-line';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.disabled = sendable.length === 0;
      box.checked = sendable.length > 0 && marked === sendable.length;
      box.indeterminate = marked > 0 && marked < sendable.length;
      box.title = 'Marcar los contratistas con tarjas o cosecha de este campo';
      box.addEventListener('click', function (event) { event.stopPropagation(); });
      box.addEventListener('change', function () {
        sendable.forEach(function (row) {
          unmarked[markKey(row)] = !box.checked;
        });
        renderContractors(rows);
      });
      const toggle = document.createElement('button');
      toggle.type = 'button';
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      toggle.textContent =
        (open ? '▾ ' : '▸ ') +
        group.name +
        ' · ' + marked + ' marcados · ' + without + ' no se envían · ' +
        miles(tarjas) + ' tarjas · ' + miles(capachos) + ' capachos' +
        (updates
          ? (' · ' + updates + (updates === 1 ? ' actualizado' : ' actualizados'))
          : (unchanged ? ' · sin cambios' : ''));
      toggle.addEventListener('click', function () {
        openFarms[group.farm_id] = !openFarms[group.farm_id];
        renderContractors(rows);
      });
      line.appendChild(box);
      line.appendChild(toggle);
      farmCell.appendChild(line);
      farmRow.appendChild(farmCell);
      body.appendChild(farmRow);
      group.items.forEach(function (row) {
        const tr = document.createElement('tr');
        tr.className = 'rpt-child';
        tr.dataset.parent = group.farm_id;
        tr.hidden = !open;
        tr.appendChild(el('td', ''));
        const nameCell = el('td');
        nameCell.appendChild(document.createTextNode(row.contractor));
        if (row.document_status === 'actualizado' || row.document_status === 'sin_cambios') {
          const badge = el('span', row.document_status === 'actualizado' ? 'Actualizado' : 'Sin cambios');
          badge.className = row.document_status === 'actualizado' ? 'rpt-update' : 'rpt-same';
          nameCell.appendChild(badge);
        }
        tr.appendChild(nameCell);
        tr.appendChild(el('td', miles(row.row_count)));
        tr.appendChild(el('td', row.capachos ? miles(row.capachos) : '—'));
        const cell = el('td');
        if (!row.row_count && !row.has_cosecha) {
          const skip = el('span', 'No se va a enviar');
          skip.className = 'rpt-skip';
          cell.appendChild(skip);
        } else if (!row.has_group) {
          cell.appendChild(el('span', 'Sin grupo'));
        } else {
            const label = document.createElement('label');
            label.className = 'rpt-send-label';
            const input = document.createElement('input');
            input.type = 'checkbox';
            input.checked = isMarked(row);
            input.dataset.farmId = row.farm_id;
            input.dataset.farmName = row.farm_name || row.empresa || '';
            input.dataset.contractor = row.contractor;
            input.dataset.tarjas = String(row.row_count || 0);
            input.dataset.capachos = String(row.capachos || 0);
            input.addEventListener('change', function () {
              unmarked[markKey(row)] = !input.checked;
              renderContractors(rows);
            });
            label.appendChild(input);
            label.appendChild(document.createTextNode('Enviar'));
            cell.appendChild(label);
        }
        tr.appendChild(cell);
        body.appendChild(tr);
      });
    });
    refreshSendLabel();
  }

  if (onlyDataEl) {
    onlyDataEl.addEventListener('change', function () {
      renderContractors(lastRows);
    });
  }

  function renderHistory(rows) {
    hist.replaceChildren();
    histCard.hidden = !rows.length;
    rows.forEach(function (row) {
      const tr = document.createElement('tr');
      tr.appendChild(el('td', row.reviewed_ui || ''));
      tr.appendChild(el('td', row.farm_id || ''));
      tr.appendChild(el('td', row.start_date_ui || ''));
      tr.appendChild(el('td', row.end_date_ui || ''));
      tr.appendChild(el('td', row.reason || ''));
      tr.appendChild(el('td', row.message || ''));
      hist.appendChild(tr);
    });
  }

  function setActive(on) {
    activeEl.checked = !!on;
    if (activeText) activeText.textContent = on ? 'Activada' : 'Apagada';
  }

  function applyView(data) {
    setActive(!!data.active);
    timeEl.value = data.send_time || '11:30';
    if (data.send_weekday != null) sendDayEl.value = String(data.send_weekday);
    if (data.days_before != null) daysBeforeEl.value = String(data.days_before);
    weekEl.textContent = data.sentence || '';
    if (rangeEl) {
      rangeEl.textContent = data.start_date_ui && data.end_date_ui
        ? ('Desde ' + data.start_date_ui + ' hasta ' + data.end_date_ui)
        : '';
    }
    messageEl.value = data.message || '';
    if (switchEl) switchEl.hidden = false;
    settingsEl.hidden = false;
    messageCard.hidden = false;
    card.hidden = false;
    renderContractors(data.contractors || []);
    renderMessagePreview();
    renderHistory(data.history || []);
    saveBtn.disabled = false;
    refreshBtn.disabled = false;
  }

  async function load(query) {
    showError('');
    setStatus('Cargando…');
    const url = query
      ? '/api/utilidades/reporte-contratistas?' + new URLSearchParams(query)
      : '/api/utilidades/reporte-contratistas';
    const res = await fetch(url);
    if (!res.ok) {
      setStatus('');
      showError(await readError(res));
      return;
    }
    applyView(await res.json());
    setStatus('');
  }

  function enableActions() {
    saveBtn.disabled = busy;
    refreshBtn.disabled = busy;
    refreshSendLabel();
  }

  function lock(on) {
    busy = on;
    enableActions();
  }

  activeEl.addEventListener('change', function () {
    const wanted = activeEl.checked;
    setActive(wanted);
    saveSettings().then(function (saved) {
      if (!saved) setActive(!wanted);
    });
  });

  function sampleFarm() {
    const row = (lastRows || []).find(function (item) { return item.farm_name || item.empresa; });
    return (row && (row.farm_name || row.empresa)) || 'Zúñiga';
  }

  function renderMessagePreview() {
    previewEl.textContent = (messageEl.value || '').split('{campo}').join(sampleFarm());
  }

  messageEl.addEventListener('input', renderMessagePreview);

  async function saveSettings() {
    lock(true);
    setStatus('Guardando…');
    showError('');
    try {
      const res = await fetch('/api/utilidades/reporte-contratistas', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          active: activeEl.checked,
          send_time: timeEl.value,
          message: messageEl.value,
          send_weekday: Number(sendDayEl.value),
          days_before: Number(daysBeforeEl.value),
        }),
      });
      if (!res.ok) {
        showError(await readError(res));
        setStatus('');
        return false;
      }
      applyView(await res.json());
      setStatus('Guardado');
      return true;
    } finally {
      lock(false);
    }
  }

  saveBtn.addEventListener('click', function () {
    saveSettings();
  });

  function ruleQuery() {
    const days = Number(daysBeforeEl.value);
    if (!Number.isInteger(days) || days < 1 || days > 31) {
      showError('Los días antes tienen que estar entre 1 y 31');
      return null;
    }
    return {
      send_weekday: sendDayEl.value,
      days_before: String(days),
    };
  }

  sendDayEl.addEventListener('change', function () {
    const query = ruleQuery();
    if (query) load(query);
  });

  daysBeforeEl.addEventListener('change', function () {
    const query = ruleQuery();
    if (query) load(query);
  });

  refreshBtn.addEventListener('click', function () {
    const query = ruleQuery();
    if (query) load(query);
  });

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
    if (!phoneError) return;
    phoneError.hidden = !text;
    phoneError.textContent = text || '';
  }

  function trialWhere() {
    const phone = phoneInput ? trialPhone(phoneInput.value) : '';
    const who = phone || 'tu teléfono';
    return 'Destino: ' + who + '. Es un WhatsApp real. No llega a los grupos de los campos.';
  }

  function confirmSend(mode, picks) {
    if (!confirmEl || !confirmOk || !confirmCancel || !confirmWarn) return Promise.resolve(false);
    if (confirmEl.parentElement !== document.body) document.body.appendChild(confirmEl);
    const trial = mode === 'trial';
    confirmTitle.textContent = trial
      ? 'Confirma el envío de prueba'
      : 'Confirma el envío a los grupos';
    confirmWarn.textContent = trial
      ? 'Alerta: la prueba también manda mensajes. Revisa la lista antes de continuar.'
      : 'Alerta: estos mensajes llegan a los grupos de producción. Revisa la lista antes de continuar.';
    confirmOk.textContent = trial ? 'Enviar prueba' : 'Enviar a los grupos';
    if (phoneWrap) phoneWrap.hidden = !trial;
    showPhoneError('');
    if (trial && phoneInput) {
      phoneInput.value = savedPhone();
      confirmWhere.textContent = trialWhere();
    } else {
      confirmWhere.textContent = 'Destino: los grupos de WhatsApp de los campos. Es producción. No se puede deshacer.';
    }
    confirmList.replaceChildren();
    picks.forEach(function (pick) {
      const li = document.createElement('li');
      li.textContent = (pick.farm_name || 'Campo') + ' — ' + pick.contractor
        + ' — ' + miles(pick.tarjas) + ' tarjas, ' + miles(pick.capachos) + ' capachos';
      confirmList.appendChild(li);
    });
    confirmEl.hidden = false;
    if (trial && phoneInput) phoneInput.focus();
    else confirmCancel.focus();
    return new Promise(function (resolve) {
      function finish(answer) {
        confirmEl.hidden = true;
        confirmOk.removeEventListener('click', onOk);
        confirmCancel.removeEventListener('click', onCancel);
        confirmEl.removeEventListener('click', onBackdrop);
        document.removeEventListener('keydown', onKey);
        if (phoneInput) {
          phoneInput.removeEventListener('input', onPhone);
          phoneInput.removeEventListener('keydown', onPhoneKey);
        }
        resolve(answer);
      }
      function onOk() {
        if (!trial) {
          finish(true);
          return;
        }
        const phone = trialPhone(phoneInput ? phoneInput.value : '');
        if (!phone) {
          showPhoneError('Escribe un celular chileno, por ejemplo 56912345678.');
          if (phoneInput) phoneInput.focus();
          return;
        }
        rememberPhone(phone);
        if (phoneInput) phoneInput.value = phone;
        confirmWhere.textContent = trialWhere();
        finish(phone);
      }
      function onCancel() { finish(false); }
      function onBackdrop(event) {
        if (event.target === confirmEl) finish(false);
      }
      function onKey(event) {
        if (event.key === 'Escape') finish(false);
      }
      function onPhone() {
        showPhoneError('');
        confirmWhere.textContent = trialWhere();
      }
      function onPhoneKey(event) {
        if (event.key === 'Enter') {
          event.preventDefault();
          onOk();
        }
      }
      confirmOk.addEventListener('click', onOk);
      confirmCancel.addEventListener('click', onCancel);
      confirmEl.addEventListener('click', onBackdrop);
      document.addEventListener('keydown', onKey);
      if (phoneInput) {
        phoneInput.addEventListener('input', onPhone);
        phoneInput.addEventListener('keydown', onPhoneKey);
      }
    });
  }

  async function postSend(url, payload, mode, picks) {
    const accepted = await confirmSend(mode, picks);
    if (!accepted) return;
    lock(true);
    setStatus('Enviando…');
    showError('');
    try {
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.assign({
          send_weekday: Number(sendDayEl.value),
          days_before: Number(daysBeforeEl.value),
        }, payload || {}, {
          contractors: (picks || []).map(function (pick) {
            return { farm_id: pick.farm_id, contractor: pick.contractor };
          }),
        }, mode === 'trial' ? { phone: accepted } : {})),
      });
      if (!res.ok) {
        showError(await readError(res));
        setStatus('');
        await load();
        return;
      }
      const data = await res.json();
      await load();
      setStatus('Listo: ' + data.files + ' PDF, ' + data.farms + ' envíos.');
    } finally {
      lock(false);
    }
  }

  sendBtn.addEventListener('click', function () {
    const picks = selectedContractors();
    if (!picks.length) {
      showError('Marca al menos un contratista con tarjas');
      return;
    }
    postSend(
      '/api/utilidades/reporte-contratistas/send',
      { contractors: picks },
      'send',
      picks
    );
  });

  trialBtn.addEventListener('click', function () {
    const picks = selectedContractors();
    if (!picks.length) {
      showError('Marca al menos un contratista con tarjas');
      return;
    }
    postSend(
      '/api/utilidades/reporte-contratistas/trial',
      { contractors: picks },
      'trial',
      picks
    );
  });

  load();
})();
