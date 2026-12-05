# Alerta tarjas registro
# Path: specs/197-alerta-tarjas-registro/spec.md
date: 2026-12-03

Closes #197

## What

Si un campo debía trabajar ayer y nadie registró tarjas, a las 08:00
hora de Chile se envía un WhatsApp al grupo de ese campo. La revisión
es por campo: KONTROLAG no trabaja sábado ni domingo. No es Costo
Empresa y no usa `tarjas_empresa.py`.

El nombre del mensaje es el de `appsheet.tarjas_campo`, tal como está
guardado. No se inventa una persona.

## Acceptance criteria

- [x] Día apagado (KONTROLAG sábado) no envía.
- [x] Día de trabajo con pagos: motivo `con_registro`, sin envío.
- [x] Día de trabajo sin pagos y con grupo: un envío, motivo `enviado`; la segunda corrida no envía.
- [x] Sin grupo: motivo `sin_grupo`, sin HTTP.
- [x] `alerta.activo` falso: sin envíos.
- [x] `prueba` solo apunta al grupo de prueba y nunca a los cuatro grupos de campo.
- [x] El cruce de nombre ignora mayúsculas y acentos.
- [x] El comando de prueba no escribe a Talagante, Isla de Maipo, Zúñiga ni KONTROLAG.
- [x] Página de administrador `GET /utilidades/alertas` lista cada campo y guarda activo, días y grupo sin tocar los demás.
- [x] El botón «Enviar prueba» usa el token del entorno. Si falta, no llama a Whapi.

## Context

- Tablas nuevas en `sql/intranet/05_alerta_tarjas.sql`. No hay Alembic.
  `id_campo` es TEXT y coincide con `appsheet.tarjas_campo.id_campo`
  (`1` Talagante, `2` Isla de Maipo, `3` Zúñiga, `4` KONTROLAG).
  No se copia el nombre y no se agregan columnas a la tabla de AppSheet.
- La semilla usa `ON CONFLICT DO NOTHING`. KONTROLAG queda de lunes a
  viernes. Su nombre de grupo se guarda con el espacio final y el envío
  compara el id, no el nombre.
- El job vive en `automations/alerta_tarjas/`. No importa `chatai`, `core`
  ni `tarjas_empresa`. No entra en `chatai/Dockerfile`. `deploy.yml`
  ignora `automations/**`.
- El horario `0 8 * * *` `America/Santiago` lo crea la cuenta Donar, igual
  que calidad de cosecha. `deploy_job.sh` solo despliega el Cloud Run Job
  `alerta-tarjas-registro`. GitHub no crea el scheduler.
- El token de Whapi se lee de `WHAPI_TOKEN`. No se guarda en el repositorio.
- La pantalla está en Utilidades y exige administrador, como Tractores.
- `intranet.alerta_envio` no reutiliza `proceso_estado`. Cada revisión
  inserta. Si ya hay un `enviado` para esa alerta, campo y fecha, no se
  manda de nuevo.

## Decisions

- El cruce de tarjas es `fecha::date` y `upper(btrim(unaccent(nombre_campo)))`
  contra el nombre del campo. Cualquier estado cuenta. No hay factor 1,45
  ni 1,50.
- `{fecha}` sale con el día en texto: `miércoles 2 de diciembre de 2026`.
- La prueba manda el template guardado, ya con la fecha y el campo.
  No llama a Whapi si el destino es un grupo de campo (los cuatro de la
  semilla o cualquiera guardado en `intranet.campos`).
- Un día apagado, con tarjas o sin grupo inserta una sola fila por fecha.
  Un envío ya hecho no se repite: hay lock y un índice único de `enviado`.
- `intranet.campos` pertenece a una alerta (`alerta_id` + `id_campo`).
  El job recorre cada alerta activa `alerta-tarjas*` con sus propios campos
  y lee `tarjas_pagos` una sola vez.
- El cron vive en el paquete aparte porque la imagen de ChatAI no copia
  `automations/`. La imagen del job sí copia el SQL de `sql/intranet/`.
- El workflow de GitHub construye la imagen. Si faltan `WHAPI_TOKEN` o
  `WHAPI_URL` en los secretos, no actualiza el Cloud Run Job y no falla
  el workflow. Hoy esos secretos no están.

## Implemented

- `sql/intranet/05_alerta_tarjas.sql`, `06_alerta_mensaje.sql`, `07_alerta_envio_unico.sql`, `08_alerta_campos.sql`
- `automations/alerta_tarjas/` — comando `run`, comando `prueba`, imagen y `deploy_job.sh`
- `.github/workflows/alerta_tarjas_job.yml` — build del job; el scheduler queda afuera
- `chatai/backend/controllers/alertas_controller.py` — página y API de administrador
- `chatai/frontend/templates/alertas.html` y `chatai/frontend/static/alertas.js`
- Enlace «Alertas tarjas» en Utilidades

## Routes

- `GET /utilidades/alertas` — página de administrador
- `GET /api/utilidades/alertas` — campos, días, grupo y últimas revisiones
- `PATCH /api/utilidades/alertas` — prende o apaga la alerta
- `PATCH /api/utilidades/alertas/campos/{id_campo}` — guarda un campo, sin tocar los demás
- `POST /api/utilidades/alertas/trial` — un WhatsApp al grupo de prueba

Comandos, desde `automations/alerta_tarjas/`:

- `python -m alerta_tarjas run` — cron de las 08:00
- `python -m alerta_tarjas trial` — un mensaje al grupo de prueba (`prueba` sigue aceptado)

## Tests

- `automations/alerta_tarjas/tests/test_decision.py`: 19 passed, 0 failed.
  No usan Whapi ni la base. Cubren el sábado de KONTROLAG, el día con
  tarjas, el envío único, la falta de grupo, la alerta apagada, el destino
  de la prueba y el cruce sin acentos.
- Aislamiento de predios: no aplica. La alerta no tiene `farm_id` de otro
  tenant; el alcance es el campo de tarjas.

## Manual QA

- El script `sql/intranet/05_alerta_tarjas.sql` quedó aplicado en la base
  de ChatAI. Los cuatro campos están sembrados. KONTROLAG tiene sábado y
  domingo apagados.
- `python -m alerta_tarjas prueba` respondió HTTP 200. El mensaje fue al
  grupo `120363430827455202@g.us` y quedó en `intranet.alerta_envio` con
  motivo `prueba`. No se escribió a los cuatro grupos de campo.
- La pantalla local redirige al login de Google. La sesión de usuario y
  contraseña de este entorno no es administradora: `/utilidades/alertas`
  responde 403. No se pudo ver la grilla en el navegador. La consulta de
  la página, corrida aparte, devuelve Talagante, Isla de Maipo, Zúñiga y
  KONTROLAG.
- Cloud Scheduler no se creó. Falta el horario `0 8 * * *` en
  `America/Santiago`, con la configuración gcloud Donar, llamando al job
  `alerta-tarjas-registro`.
- Faltan los secretos `WHAPI_URL` y `WHAPI_TOKEN` (y, si se quieren en el
  job, `WHAPI_CHANNEL_ID` y `WHAPI_PHONE`) para que el workflow actualice
  el Cloud Run Job.
