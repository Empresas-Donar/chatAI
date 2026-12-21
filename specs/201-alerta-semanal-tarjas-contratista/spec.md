# Reporte semanal de tarjas por contratista
# Path: specs/201-alerta-semanal-tarjas-contratista/spec.md
date: 2026-12-09

Closes #201

## Estado

La vista de Alertas ya no muestra este reporte. El envío semanal a los campos vive en Liquidaciones. El job `alerta-reporte-contratistas` queda retirado y no envía. El PDF, el mensaje y el historial siguen usándose desde la liquidación.

## What

Los miércoles, a la hora guardada (por defecto 11:30, hora de Chile), cada grupo de WhatsApp de un campo recibe un mensaje y un PDF por contratista que tuvo tarjas de contratista o cosecha en la semana miércoles–martes ya cerrada. Las tarjas de tractorista no entran.

Ejemplo: el miércoles 9 de diciembre de 2026 el rango es el 2 de diciembre de 2026 al 8 de diciembre de 2026.

El texto del grupo es el guardado en `intranet.alerta.mensaje`. La semilla es exactamente:

Buenos días, por favor revisar las tarjas enviamos por contratistas de {campo}:

`{campo}` se reemplaza por el nombre del campo de ese grupo. La semilla vieja, sin el token, se lee como esta frase. Un texto guardado distinto no se reescribe.

Después va un PDF por contratista. El archivo sale de `contractor_field_filename()` (`AGROSERVICIOS C Y G SPA (ZUÑIGA).pdf`). Los bytes los arma `render_bulk_pdf`, la misma función de `GET /api/reportes/bulk-pdf`. Las secciones son todas las casillas de Tarjas — Contratistas, en el orden de esa pantalla. No incluye las de Tarjas — Tractoristas. Cosecha va dentro de esos mismos reportes. Costo Empresa sigue en `tarjas_empresa.total_empresa()`.

Si no hay tarjas de contratista aprobadas ni cosecha, no se adjunta archivo. Una tarja solo de tractorista no alcanza.

## Acceptance criteria

- [x] El miércoles 9 dic 2026 resuelve `2026-12-02` .. `2026-12-08`. Un martes sigue en la semana cerrada anterior.
- [x] Un contratista sin filas no entra al envío.
- [x] La prueba rechaza los cuatro id de grupo de campo y no llama a Whapi.
- [x] La semilla no reescribe un mensaje ya guardado (`ON CONFLICT DO NOTHING`, sin `UPDATE`).
- [x] El id `alerta-reporte-contratistas` no empieza por `alerta-tarjas`. El job de las 08:00 no cambia.
- [x] El nombre del PDF de ejemplo coincide con `contractor_field_filename`.
- [x] La pantalla no usa `fil-empresa`, `fil-contratista`, `fil-from` ni `fil-to`. Las fechas de la pantalla son `DD/MM/YYYY`.

## Context

- No hay Alembic ni SQLAlchemy. La tabla nueva está en `sql/intranet/09_alerta_reporte_contratistas.sql`.
- Los grupos ya viven en `intranet.campos` de `alerta-tarjas-registro` (`id_campo` 1..4). Este reporte los lee. No copia días ni pisa esa alerta.
- El nombre del campo se cruza como la alerta de las 08:00: `id_campo` 1..4 y el nombre plegado (sin acentos, mayúsculas, bordes recortados). El PDF filtra `nombre_campo` tal como está en `tarjas_pagos`, porque el detalle compara igual.
- El paquete nuevo es `automations/alerta_reporte_contratistas/`. No entra en la imagen de las 08:00. `deploy.yml` sigue ignorando `automations/**`.
- El Cloud Scheduler no se crea en este cambio. Queda documentado: `30 11 * * 3`, `America/Santiago`, ubicación `southamerica-east1`, proyecto `integraciones-484915`. Llama al Cloud Run Job `alerta-reporte-contratistas` en `southamerica-west1`, igual que `harvest-quality-hourly` llama a su job. Esta sesión no ejecutó el job ni hizo POST a Whapi.
- La hora guardada manda en el proceso: solo corre el miércoles, desde esa hora y durante 20 minutos. Si el administrador cambia la hora, el scheduler hay que alinearlo a mano. El valor inicial es 11:30.
- Día de envío (cada miércoles) y días antes (7, sin contar ese día). El texto sale de la semana actual: el miércoles 9 de diciembre lleva las tarjas del miércoles 2 al martes 8.
- La prueba con número acepta solo un celular chileno (`569` y 8 dígitos). Rechaza grupos, `FARM_GROUP_IDS` y cualquier `id_grupo_whapi` de `intranet.campos`. Sin número, sigue yendo a `120363430827455202@g.us` (Alerta Fallos Automatizacion). El envío a los campos ignora el número.
- El historial es `intranet.reporte_envio`. No se amplía el `CHECK` de `intranet.alerta_envio`, así que la alerta de las 08:00 no cambia de motivos.

## Decisions

- El PDF no se redibuja. `render_detalle_pdf` llama a `render_bulk_pdf`, que también usa el botón Descargar PDF. El conteo de tarjas usa el mismo `WHERE` del detalle (aprobado, sin tractorista). Quien solo tiene cosecha igual se envía. Quien solo tiene tractorista no.
- El documento de Whapi es `POST {WHAPI_URL}/messages/document` con `media` en data URI, `filename` y `mime_type` `application/pdf`. El texto sigue siendo `POST /messages/text`. El token no se escribe en el log.
- Un grupo recibe un texto y después los PDF de sus contratistas. La prueba con número manda ese mismo paquete solo a ese teléfono. Sin número, junta los PDF en el grupo de prueba.
- Si el texto sale y un PDF falla, el historial queda en `error` y un reintento puede repetir el texto. El job tiene `max-retries=0`.
- La pantalla vive dentro de Alertas tarjas (`/utilidades/alertas`), admin, `base.html`, con `data-skip-auto-report`. No es un reporte de `/tarjas` ni un ítem aparte del menú.

## Implemented

- `sql/intranet/09_alerta_reporte_contratistas.sql` — fila `alerta-reporte-contratistas`, fechas en `intranet.alerta`, historial `intranet.reporte_envio`
- `chatai/backend/services/contractor_report_alert.py` — semana, cruce, prueba, mensaje
- `chatai/backend/services/contractor_report_pdf.py` — el mismo detalle operacional
- `chatai/backend/services/contractor_report_whapi.py` — texto y documento
- `chatai/backend/services/contractor_report_store.py` — lecturas y el insert del historial
- `chatai/backend/services/contractor_report_delivery.py` — un texto y después los PDF
- `chatai/backend/controllers/reporte_contratistas_controller.py` — API de administrador; la URL vieja redirige a Alertas tarjas
- `chatai/frontend/templates/alertas.html` y `chatai/frontend/static/reporte_contratistas.js` — sección «Reporte semanal por contratista»
- `automations/alerta_reporte_contratistas/` — comando `run`, imagen y `deploy_job.sh` (no crea el scheduler ni ejecuta el job)
- `.github/workflows/alerta_reporte_contratistas_job.yml` — build del job al llegar a `main`
- `chatai/Dockerfile` copia solo el SQL nuevo para que la pantalla pueda crearlo al partir

## Routes

- `GET /utilidades/alertas` — Alertas tarjas, con el reporte semanal al final
- `GET /utilidades/reporte-contratistas` — redirige a `/utilidades/alertas`
- `GET /api/utilidades/reporte-contratistas` — hora, fechas, mensaje, contratistas con filas e historial
- `POST /api/utilidades/reporte-contratistas` — guarda activo, hora, fechas y mensaje
- `POST /api/utilidades/reporte-contratistas/send` — envío manual de todos o de los elegidos, a los grupos de los campos
- `POST /api/utilidades/reporte-contratistas/trial` — el mismo paquete. Si viene `phone`, solo a ese celular. Si no, al grupo de prueba

Comando del job, desde la imagen:

- `python -m alerta_reporte_contratistas run`

No hay comando de prueba en el paquete. La prueba es solo el endpoint.

## Tests

- `chatai/tests/test_reporte_contratistas.py`: 19 passed, 0 failed, con `chatai/.venv/bin/python` (3.11).
- Cubren el 9 dic 2026, el martes anterior, los ejemplos de `currentWeekRange()`, el salto de filas vacías, el rechazo de los cuatro grupos, el mensaje que no se reescribe, el nombre `AGROSERVICIOS C Y G SPA (ZUÑIGA).pdf` y que el helper de documento no llama a HTTP si el destino es un campo.
- No se llamó a Whapi. No se ejecutó el job. No se creó el scheduler.
- Aislamiento de predios: no hay `farm_id` de otro tenant. El alcance es el campo de tarjas 1..4.

## Manual QA

- No se abrió la pantalla en el navegador: pide sesión de administrador y el arranque aplica el SQL. No se envió prueba ni envío real.
- El PDF de ejemplo en Descargas (no está en el repo) es Tarjas-Reporte Detalle Operacional, Empresa ZUÑIGA, Contratista AGROSERVICIOS C Y G SPA, Desde 02/12/2026 Hasta 08/12/2026. Es el layout que reutiliza `_build_detalle_html`.
- Para probar después, con un administrador: abrir `/utilidades/alertas`, bajar a «Reporte semanal por contratista», guardar 11:30 y un rango, y usar «Enviar prueba». En el cuadro va el celular. Tiene que llegar a ese teléfono y no a los grupos de los campos.
- «Enviar todos» y «Enviar seleccionados» escriben en los grupos de los campos. No usarlos para un ensayo.
- Falta crear a mano el Cloud Scheduler `30 11 * * 3` en `southamerica-east1`, `America/Santiago`, proyecto `integraciones-484915`, apuntando al job `alerta-reporte-contratistas` en `southamerica-west1`.
