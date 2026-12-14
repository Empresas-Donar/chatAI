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
  const listToggle = document.getElementById('al-contratista');
  const listToggleText = document.getElementById('al-contratista-text');
  const CONTRACTOR_TAG = '{contratista}';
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
    const listed = (latest.contratistas || {})[farmName] ||
      '• (se calcula al guardar: quién tenía tarjas en los 3 días anteriores y ayer no)';
    const text = (templateEl.value || '')
      .split('{fecha}').join('\u0000')
      .split('{campo}').join(farmName)
      .split('{contratista}').join(listed);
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
    latest.contratistas = data.contratistas_ayer || {};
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
    templateEl.value = data.alerta.mensaje || '';
    syncListToggle();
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
    latest.contratistas = data.contratistas_ayer || {};
    renderPreview();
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
      body: JSON.stringify({ activo: activo.checked, mensaje: templateEl.value }),
    });
    if (!alertRes.ok) {
      statusEl.textContent = '';
      showError(await readError(alertRes));
      setBusy(false);
      return;
    }
    const savedAlert = await alertRes.json();
    templateEl.value = savedAlert.mensaje || '';
    syncListToggle();
    setActivo(!!savedAlert.activo);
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
    reloadHistory();
  }

  // The switch only edits the saved text: on adds {contratista}, off removes it.
  function syncListToggle() {
    const on = (templateEl.value || '').includes(CONTRACTOR_TAG);
    listToggle.checked = on;
    listToggleText.textContent = on ? 'Listado de contratistas activado' : 'Listado de contratistas apagado';
  }

  listToggle.addEventListener('change', function () {
    let text = templateEl.value || '';
    if (listToggle.checked && !text.includes(CONTRACTOR_TAG)) {
      text = text.replace(/\s+$/, '') + '\n' + CONTRACTOR_TAG;
    } else if (!listToggle.checked) {
      text = text.replace(/\n?[ \t]*\{contratista\}[ \t]*/g, '').replace(/\s+$/, '');
    }
    templateEl.value = text;
    syncListToggle();
    renderPreview();
  });

  templateEl.addEventListener('input', function () {
    syncListToggle();
    renderPreview();
  });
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

  load().catch(function () {
    statusEl.textContent = '';
    showError('No se pudo cargar la alerta.');
  });
})();
