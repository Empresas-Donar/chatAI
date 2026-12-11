(function () {
  const DAYS = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo'];
  const errorEl = document.getElementById('al-error');
  const statusEl = document.getElementById('al-status');
  const saveBtn = document.getElementById('al-save');
  const trialBtn = document.getElementById('al-prueba');
  const body = document.getElementById('al-body');
  const hist = document.getElementById('al-hist');
  const card = document.getElementById('al-card');
  const histCard = document.getElementById('al-hist-card');
  const form = document.getElementById('al-switch');
  const activo = document.getElementById('al-activo');
  const activoText = document.getElementById('al-activo-text');
  const approval = document.getElementById('al-aprobacion');
  const approvalText = document.getElementById('al-aprobacion-text');
  const messageForm = document.getElementById('al-mensaje');
  const templateEl = document.getElementById('al-template');
  const previewEl = document.getElementById('al-preview');
  let latest = { ayer: '', campos: [] };
  const count = document.getElementById('al-count');
  const lead = document.getElementById('al-lead');

  function showError(text) {
    errorEl.hidden = !text;
    errorEl.textContent = text || '';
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

  function checkbox(checked, field) {
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = !!checked;
    input.dataset.field = field;
    return input;
  }

  function textInput(value, field, className) {
    const input = document.createElement('input');
    input.type = 'text';
    input.value = value || '';
    input.dataset.field = field;
    input.className = className;
    input.autocomplete = 'off';
    return input;
  }

  function renderCampos(campos) {
    body.replaceChildren();
    count.textContent = campos.length + (campos.length === 1 ? ' campo' : ' campos');
    campos.forEach(function (farm) {
      const tr = document.createElement('tr');
      tr.dataset.id = farm.id_campo;
      const name = el('td');
      name.appendChild(el('div', farm.nombre || farm.id_campo));
      if (!farm.configurado) {
        name.appendChild(el('div', 'Sin configuración: no se alerta'));
        name.lastChild.className = 'al-note';
      }
      tr.appendChild(name);

      const activeCell = el('td');
      activeCell.className = 'al-day-cell';
      activeCell.appendChild(checkbox(farm.activo, 'activo'));
      tr.appendChild(activeCell);

      DAYS.forEach(function (day) {
        const cell = el('td');
        cell.className = 'al-day-cell';
        cell.appendChild(checkbox(farm[day], day));
        tr.appendChild(cell);
      });

      const groupCell = el('td');
      const groupInput = textInput(farm.id_grupo_whapi, 'grupo', 'al-grupo');
      groupInput.placeholder = '1203…@g.us';
      groupCell.appendChild(groupInput);
      tr.appendChild(groupCell);

      const nameCell = el('td');
      nameCell.appendChild(textInput(farm.nombre_grupo, 'nombre-grupo', 'al-nombre'));
      tr.appendChild(nameCell);
      body.appendChild(tr);
    });
    card.hidden = false;
  }

  function renderHistory(envios) {
    hist.replaceChildren();
    if (!envios.length) {
      const tr = document.createElement('tr');
      const td = el('td', 'Todavía no hay revisiones.');
      td.colSpan = 5;
      tr.appendChild(td);
      hist.appendChild(tr);
    } else {
      envios.forEach(function (row) {
        const tr = document.createElement('tr');
        tr.appendChild(el('td', row.revisado_en));
        tr.appendChild(el('td', row.campo || row.id_campo));
        tr.appendChild(el('td', row.fecha));
        tr.appendChild(el('td', row.motivo));
        tr.appendChild(el('td', row.mensaje || ''));
        hist.appendChild(tr);
      });
    }
    histCard.hidden = false;
  }

  function sampleCampo() {
    const named = (latest.campos || []).find(function (farm) { return farm.nombre; });
    return named ? named.nombre : 'Isla de Maipo';
  }

  function renderPreview() {
    const fecha = latest.ayer || 'viernes 4 de diciembre de 2026';
    const farmName = sampleCampo();
    const text = (templateEl.value || '')
      .split('{fecha}').join('\u0000')
      .split('{campo}').join(farmName);
    previewEl.replaceChildren();
    text.split('\u0000').forEach(function (part, index, parts) {
      previewEl.appendChild(document.createTextNode(part));
      if (index < parts.length - 1) {
        const day = document.createElement('strong');
        day.textContent = fecha;
        previewEl.appendChild(day);
      }
    });
  }

  function applyHeader(data) {
    latest.ayer = data.ayer || '';
    latest.campos = data.campos || [];
    lead.textContent = 'Hoy ' + data.hoy + '. La revisión de las ' +
      ((data.alerta && data.alerta.hora) || '08:00') +
      ' mira el ' + data.ayer + '. Solo avisa en un día marcado. Si el día siguiente está apagado, espera al próximo día marcado.';
    if (!data.alerta) {
      form.hidden = true;
      messageForm.hidden = true;
      return;
    }
    form.hidden = false;
    messageForm.hidden = false;
    setActivo(!!data.alerta.activo);
    setApproval(!!data.alerta.aprobacion_diaria);
    templateEl.value = data.alerta.mensaje || '';
    renderPreview();
  }

  async function load() {
    showError('');
    const res = await fetch('/api/utilidades/alertas');
    if (!res.ok) {
      statusEl.textContent = '';
      showError(await readError(res));
      return;
    }
    const data = await res.json();
    statusEl.textContent = '';
    applyHeader(data);
    renderCampos(data.campos || []);
    renderHistory(data.envios || []);
    saveBtn.disabled = false;
    trialBtn.disabled = false;
  }

  async function reloadHistory() {
    const res = await fetch('/api/utilidades/alertas');
    if (!res.ok) return;
    const data = await res.json();
    renderHistory(data.envios || []);
  }

  function value(tr, field) {
    const node = tr.querySelector('[data-field="' + field + '"]');
    if (!node) return '';
    if (node.type === 'checkbox') return node.checked;
    return node.value;
  }

  function campoPayload(tr) {
    const payload = {
      activo: value(tr, 'activo'),
      id_grupo_whapi: value(tr, 'grupo'),
      nombre_grupo: value(tr, 'nombre-grupo'),
    };
    DAYS.forEach(function (day) { payload[day] = value(tr, day); });
    return payload;
  }

  function setBusy(busy) {
    saveBtn.disabled = busy;
    trialBtn.disabled = busy;
  }

  async function saveAll() {
    setBusy(true);
    showError('');
    statusEl.textContent = 'Guardando…';
    const alertRes = await fetch('/api/utilidades/alertas', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        activo: activo.checked,
        mensaje: templateEl.value,
        aprobacion_diaria: approval.checked,
      }),
    });
    if (!alertRes.ok) {
      statusEl.textContent = '';
      showError(await readError(alertRes));
      setBusy(false);
      return;
    }
    const savedAlert = await alertRes.json();
    templateEl.value = savedAlert.mensaje || '';
    setActivo(!!savedAlert.activo);
    setApproval(!!savedAlert.aprobacion_diaria);
    renderPreview();

    const rows = Array.from(body.querySelectorAll('tr'));
    for (let i = 0; i < rows.length; i += 1) {
      const tr = rows[i];
      const res = await fetch('/api/utilidades/alertas/campos/' + encodeURIComponent(tr.dataset.id), {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(campoPayload(tr)),
      });
      if (!res.ok) {
        statusEl.textContent = '';
        showError(await readError(res));
        setBusy(false);
        return;
      }
      const saved = await res.json();
      const note = tr.querySelector('.al-note');
      if (note) note.remove();
      tr.querySelector('[data-field="grupo"]').value = saved.id_grupo_whapi || '';
      tr.querySelector('[data-field="nombre-grupo"]').value = saved.nombre_grupo || '';
    }
    statusEl.textContent = 'Guardado.';
    setBusy(false);
  }

  templateEl.addEventListener('input', renderPreview);
  saveBtn.addEventListener('click', function () {
    saveAll().catch(function () {
      statusEl.textContent = '';
      showError('No se pudo guardar.');
      setBusy(false);
    });
  });

  function setActivo(on) {
    activo.checked = !!on;
    activoText.textContent = on ? 'Activada' : 'Apagada';
  }

  activo.addEventListener('change', function () {
    setActivo(activo.checked);
  });

  function setApproval(on) {
    approval.checked = !!on;
    approvalText.textContent = on ? 'Aprobación diaria activada' : 'Aprobación diaria apagada';
  }

  approval.addEventListener('change', function () {
    setApproval(approval.checked);
  });

  trialBtn.addEventListener('click', async function () {
    setBusy(true);
    showError('');
    statusEl.textContent = 'Enviando prueba…';
    const res = await fetch('/api/utilidades/alertas/trial', { method: 'POST' });
    setBusy(false);
    if (!res.ok) {
      statusEl.textContent = '';
      showError(await readError(res));
      reloadHistory();
      return;
    }
    const data = await res.json();
    statusEl.textContent = 'Prueba enviada (' + data.status + '). ' + (data.mensaje || '');
    reloadHistory();
  });

  document.querySelectorAll('.al-tab').forEach(function (tab) {
    tab.addEventListener('click', function () {
      const panel = tab.dataset.panel;
      document.querySelectorAll('.al-tab').forEach(function (other) {
        const on = other === tab;
        other.classList.toggle('is-active', on);
        other.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      document.getElementById('al-panel-registro').hidden = panel !== 'registro';
      document.getElementById('al-panel-semanal').hidden = panel !== 'semanal';
    });
  });

  // Daily approval (#206): who approved each day of the running Wednesday–Tuesday week.
  const approvalLabels = {
    sin_tarjas: '—',
    por_aprobar: 'Por aprobar',
    aprobado: 'Aprobado',
    cambio: 'Cambió después de aprobar',
  };

  function isoDay(d) {
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' +
      String(d.getDate()).padStart(2, '0');
  }

  function uiDay(iso) {
    const parts = iso.split('-');
    return parts[2] + '/' + parts[1];
  }

  async function loadApprovals() {
    const card = document.getElementById('al-aprob-card');
    const today = new Date();
    const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
    start.setDate(start.getDate() - ((start.getDay() + 4) % 7));  // back to Wednesday
    const end = new Date(start);
    end.setDate(end.getDate() + 6);
    const res = await fetch('/api/tarjas/aprobacion-diaria?desde=' + isoDay(start) + '&hasta=' + isoDay(end));
    if (!res.ok) return;
    const data = await res.json();
    const days = [];
    const farms = [];
    const cells = {};
    (data.dias || []).forEach(function (row) {
      if (!days.includes(row.fecha)) days.push(row.fecha);
      if (!farms.some(function (f) { return f.id === row.id_campo; })) {
        farms.push({ id: row.id_campo, name: row.campo });
      }
      cells[row.id_campo + '|' + row.fecha] = row;
    });
    const head = document.getElementById('al-aprob-head');
    head.replaceChildren(el('th', 'Campo'));
    days.forEach(function (day) { head.appendChild(el('th', uiDay(day))); });
    const tbody = document.getElementById('al-aprob');
    tbody.replaceChildren();
    const todayIso = isoDay(today);
    farms.forEach(function (farm) {
      const tr = document.createElement('tr');
      tr.appendChild(el('td', farm.name || farm.id));
      days.forEach(function (day) {
        const row = cells[farm.id + '|' + day];
        let text = day >= todayIso ? '' : approvalLabels[row.estado] || row.estado;
        if (row.estado === 'aprobado' || row.estado === 'cambio') {
          text += ' · ' + (row.aprobado_por || 'sin nombre') + ' ' + (row.aprobado_en || '');
        }
        const td = el('td', text);
        td.className = 'al-aprob-' + row.estado;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    document.getElementById('al-aprob-range').textContent =
      uiDay(isoDay(start)) + ' al ' + uiDay(isoDay(end));
    card.hidden = farms.length === 0;
  }

  loadApprovals().catch(function () {});

  load().catch(function () {
    statusEl.textContent = '';
    showError('No se pudo cargar la alerta.');
  });
})();
