(function () {
  const API = '/api/utilidades/labores-diario';
  const section = document.getElementById('ld-section');
  const lead = document.getElementById('ld-lead');
  const activo = document.getElementById('ld-activo');
  const activoText = document.getElementById('ld-activo-text');
  const hora = document.getElementById('ld-hora');
  const template = document.getElementById('ld-template');
  const previewEl = document.getElementById('ld-preview');
  const saveBtn = document.getElementById('ld-save');
  const fecha = document.getElementById('ld-fecha');
  const verBtn = document.getElementById('ld-ver');
  const statusEl = document.getElementById('ld-status');
  const body = document.getElementById('ld-body');
  const phone = document.getElementById('ld-phone');
  const trialBtn = document.getElementById('ld-prueba');
  const sendBtn = document.getElementById('ld-enviar');
  const hist = document.getElementById('ld-hist');
  const histCard = document.getElementById('ld-hist-card');
  let latest = null;

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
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

  function headerFor(farm) {
    return (template.value.trim() || latest.message)
      .split('{campo}').join(farm.farm_name)
      .split('{fecha}').join(latest.day_ui);
  }

  // The caption as the group will read it, with the template being edited.
  function messageText(farm, message) {
    const parts = [];
    if (message.header) parts.push(headerFor(farm));
    if (message.notices.length) parts.push(message.notices.join('\n'));
    return parts.join('\n\n');
  }

  function bubble(farm, message) {
    const node = el('div', null, 'ld-msg' + (message.sent ? ' ld-msg-sent' : ''));
    if (message.kind === 'document') node.append(el('div', message.filename, 'ld-msg-file'));
    const text = messageText(farm, message);
    if (text) node.append(el('div', text, 'ld-msg-text'));
    return node;
  }

  function renderPreview() {
    previewEl.replaceChildren();
    const farm = (latest.farms || [])
      .filter((item) => item.messages.length)
      .sort((a, b) => b.contractors.length - a.contractors.length)[0];
    if (!farm) {
      const sample = { farm_name: 'Isla de Maipo' };
      previewEl.append(bubble(sample, { kind: 'text', header: true, notices: [], sent: false }));
      return;
    }
    previewEl.append(el('div', `${farm.farm_name}, ${latest.day_ui}:`, 'ld-muted'));
    farm.messages.forEach((message) => previewEl.append(bubble(farm, message)));
  }

  function farmStatus(farm) {
    if (farm.state) return farm.state;
    if (!farm.contractors.length) return 'Sin tarjas Trato o Al día ese día';
    if (farm.contractors.every((item) => item.sent)) return 'Enviado';
    if (farm.contractors.some((item) => item.sent)) return 'Enviado en parte';
    return `Pendiente · ${farm.messages.length} ${farm.messages.length === 1 ? 'mensaje' : 'mensajes'}`;
  }

  function contractorsCell(farm) {
    const cell = el('td');
    farm.contractors.forEach((item) => {
      const line = el('div');
      if (item.kind === 'pdf') {
        const link = el('a', item.contractor);
        const params = new URLSearchParams({ farm_id: farm.farm_id, contractor: item.contractor, fecha: latest.day });
        link.href = `${API}/pdf?${params}`;
        link.target = '_blank';
        link.rel = 'noopener';
        line.append(link, document.createTextNode(' · PDF'));
      } else {
        line.append(document.createTextNode(`${item.contractor} · sin aprobación`));
      }
      cell.append(line);
    });
    if (!farm.contractors.length) cell.append(el('span', '—', 'ld-muted'));
    return cell;
  }

  function renderTable() {
    body.replaceChildren();
    latest.farms.forEach((farm) => {
      const row = el('tr');
      row.append(el('td', farm.farm_name, 'ld-farm'));
      const chat = el('td');
      const box = el('div', null, 'ld-chat');
      farm.messages.forEach((message) => box.append(bubble(farm, message)));
      if (!farm.messages.length) box.append(el('span', 'Ninguno', 'ld-muted'));
      chat.append(box);
      row.append(chat, contractorsCell(farm), el('td', farmStatus(farm)));
      body.append(row);
    });
  }

  function render(data) {
    latest = data;
    section.hidden = false;
    lead.textContent = `Hoy ${data.today_spoken}. A las ${data.send_time} cada grupo recibe las tarjas aprobadas del ${data.yesterday_spoken}: un PDF por contratista. Usa la tabla Campos de arriba: solo campos activos, con día marcado y grupo.`;
    activo.checked = !!data.active;
    activoText.textContent = data.active ? 'Activada' : 'Apagada';
    hora.value = data.send_time;
    template.value = data.message;
    fecha.value = data.day_ui;
    renderPreview();
    renderTable();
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
    const day = latest ? latest.day : '';
    const data = await post('', {
      active: activo.checked,
      send_time: hora.value,
      message: template.value,
    }, 'Guardando…');
    if (!data) return;
    await load(day);
    statusEl.textContent = 'Guardado';
  });

  activo.addEventListener('change', () => {
    activoText.textContent = activo.checked ? 'Activada' : 'Apagada';
  });

  template.addEventListener('input', () => {
    if (!latest) return;
    renderPreview();
    renderTable();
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
