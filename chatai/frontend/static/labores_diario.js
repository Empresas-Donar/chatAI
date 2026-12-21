(function () {
  const API = '/api/utilidades/labores-diario';
  const section = document.getElementById('ld-section');
  const activo = document.getElementById('ld-activo');
  const activoText = document.getElementById('ld-activo-text');
  const hora = document.getElementById('ld-hora');
  const template = document.getElementById('ld-template');
  const saveBtn = document.getElementById('ld-save');
  const fecha = document.getElementById('ld-fecha');
  const verBtn = document.getElementById('ld-ver');
  const statusEl = document.getElementById('ld-status');
  const diaEl = document.getElementById('ld-dia');
  const body = document.getElementById('ld-body');
  const phone = document.getElementById('ld-phone');
  const trialBtn = document.getElementById('ld-prueba');
  const sendBtn = document.getElementById('ld-enviar');
  const hist = document.getElementById('ld-hist');
  const histCard = document.getElementById('ld-hist-card');
  let latest = null;

  function el(tag, text) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    return node;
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

  function setBusy(busy) {
    [saveBtn, verBtn, trialBtn, sendBtn].forEach((btn) => { btn.disabled = busy; });
  }

  function farmState(farm) {
    if (!farm.worked) return 'Día no laboral: no se envía';
    if (!farm.has_group) return 'Campo sin grupo';
    return '';
  }

  function render(data) {
    latest = data;
    section.hidden = false;
    activo.checked = !!data.active;
    activoText.textContent = data.active ? 'Activada' : 'Apagada';
    hora.value = data.send_time;
    template.value = data.message;
    fecha.value = data.day_ui;
    diaEl.textContent = data.day_ui;
    body.replaceChildren();
    let total = 0;
    data.farms.forEach((farm) => {
      if (!farm.contractors.length) return;
      const head = el('tr');
      const cell = el('td');
      cell.colSpan = 4;
      const strong = el('strong', farm.farm_name);
      cell.append(strong, document.createTextNode(` · «${farm.message}» `));
      const note = farmState(farm);
      if (note) cell.append(el('span', note));
      head.append(cell);
      body.append(head);
      farm.contractors.forEach((item) => {
        total += 1;
        const row = el('tr');
        row.append(el('td', ''), el('td', item.contractor));
        const what = el('td');
        if (item.kind === 'pdf') {
          const link = el('a', 'PDF');
          const params = new URLSearchParams({ farm_id: farm.farm_id, contractor: item.contractor, fecha: data.day });
          link.href = `${API}/pdf?${params}`;
          link.target = '_blank';
          link.rel = 'noopener';
          what.append(link);
        } else {
          what.textContent = `Aviso: ${item.notice}`;
        }
        row.append(what, el('td', item.sent ? 'Enviado' : (note || 'Pendiente')));
        body.append(row);
      });
    });
    if (!total) {
      const row = el('tr');
      const cell = el('td', 'Ningún contratista registró tarjas Trato o Al día ese día.');
      cell.colSpan = 4;
      row.append(cell);
      body.append(row);
    }
    hist.replaceChildren();
    const names = Object.fromEntries(data.farms.map((farm) => [farm.farm_id, farm.farm_name]));
    data.history.forEach((item) => {
      const row = el('tr');
      [item.reviewed_ui, names[item.farm_id] || item.farm_id, item.day_ui, item.contractor, item.reason, item.message]
        .forEach((value) => row.append(el('td', value || '')));
      hist.append(row);
    });
    histCard.hidden = !data.history.length;
    statusEl.textContent = '';
    setBusy(false);
  }

  async function load(day) {
    setBusy(true);
    statusEl.textContent = 'Cargando…';
    const url = day ? `${API}?fecha=${encodeURIComponent(day)}` : API;
    const res = await fetch(url);
    if (!res.ok) {
      statusEl.textContent = await readError(res);
      setBusy(false);
      return;
    }
    render(await res.json());
  }

  async function post(path, payload, working) {
    setBusy(true);
    statusEl.textContent = working;
    const res = await fetch(`${API}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      statusEl.textContent = await readError(res);
      setBusy(false);
      return null;
    }
    return res.json();
  }

  function summary(result) {
    const sent = result.farms.reduce((acc, farm) => acc + farm.sent.length, 0);
    const failed = result.farms.filter((farm) => farm.status === 'error').map((farm) => farm.farm_name);
    let text = `Enviados ${sent} contratistas.`;
    if (failed.length) text += ` Falló en ${failed.join(', ')}: quedó en el historial.`;
    return text;
  }

  saveBtn.addEventListener('click', async () => {
    const data = await post('', {
      active: activo.checked,
      send_time: hora.value,
      message: template.value,
    }, 'Guardando…');
    if (data) {
      render(data);
      statusEl.textContent = 'Guardado';
    }
  });

  activo.addEventListener('change', () => {
    activoText.textContent = activo.checked ? 'Activada' : 'Apagada';
  });

  verBtn.addEventListener('click', () => load(fecha.value.trim()));

  trialBtn.addEventListener('click', async () => {
    if (!latest) return;
    const result = await post('/trial', { fecha: latest.day, phone: phone.value.trim() || null }, 'Enviando prueba…');
    if (!result) return;
    await load(latest.day);
    statusEl.textContent = `Prueba: ${summary(result)}`;
  });

  sendBtn.addEventListener('click', async () => {
    if (!latest) return;
    const ok = window.confirm(
      `Se enviarán las labores del ${latest.day_ui} a los grupos de tarjas de los campos. Lo ya enviado no se repite. ¿Continuar?`
    );
    if (!ok) return;
    const result = await post('/send', { fecha: latest.day }, 'Enviando a los grupos…');
    if (!result) return;
    await load(latest.day);
    statusEl.textContent = summary(result);
  });

  load('');
})();
