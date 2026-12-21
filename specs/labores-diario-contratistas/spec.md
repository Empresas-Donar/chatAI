# Labores de ayer por contratista, a los grupos de tarjas
# Path: specs/labores-diario-contratistas/spec.md
date: 2026-12-21

## What

Clon del reporte de Looker Studio «Labores de Contratistas Isla de Maipo», para todos los campos y todos los contratistas, armado con `appsheet.tarjas_pagos` en vez de la hoja Labor ISLA.

Cada día, a la hora guardada (11:30 de Chile por defecto, editable), cada grupo de tarjas de un campo recibe:

1. Un mensaje. La semilla es exactamente: `Buenos días, labores de ayer {fecha} en {campo} por contratista:`. `{fecha}` es ayer en DD/MM/YYYY y `{campo}` es el nombre del campo.
2. Un PDF por contratista con tarjas aprobadas ayer.
3. Para cada contratista que registró tarjas ayer y no tiene ninguna aprobada, el texto `<contratista> - Sin aprobación de ayer`.

Un contratista que no registró nada ayer no recibe nada: eso ya lo avisa la alerta de las 08:00.

Solo se envía si ayer estaba marcado como día de trabajo del campo en `intranet.campos` (las filas de `alerta-tarjas-registro`). Si no, queda `dia_apagado` en el historial.

Los grupos son los cuatro de `intranet.campos`: Tarjas Talagante, Tarjas Isla de Maipo, Tarjas Zuñiga y Tarjas Kontrolag.

## El PDF

Tres páginas, A4 horizontal, con la banda naranja `#F19E38`, el logo de Donar y los encabezados `#FF8F00`. Solo entran tarjas aprobadas, de tipo Trato o Al día. Tractorista, Bono y cosecha quedan fuera.

| Página | Contenido |
| --- | --- |
| 1 | Día de Ayer. Tarjetas: Promedio Pago (promedio de `total_trabajado` por registro), Trabajadores a trato y Trabajadores Al Día (personas distintas por RUT). Tablas por labor y CC, una Al Día y otra A Trato: promedio de Total Trabajador, Total Contratista y Total a Pagar, de mayor a menor Total Trabajador, hasta 100 filas |
| 2 | Total Trabajador por trabajador y día, últimos 7 días con ayer incluido, con totales por fila y columna, de mayor a menor |
| 3 | Horas extra por trabajador y día, mismos 7 días |

Montos de pago AppSheet: Total Trabajador = `total_trabajado`, Total Contratista = `total_contratista`, Total a Pagar = la suma. No es Costo Empresa: `tarjas_empresa.total_empresa()` no se usa ni se cambia.

El trabajador se muestra con nombre y RUT, como en la hoja Labor ISLA. Lo pidió el usuario.

Nombre del archivo: `Isla de Maipo(HERBI ML SPA) 20-12-2026.pdf` (`export_filename`).

## Diferencias con el reporte de Looker

- Fuente: `tarjas_pagos`, no la hoja Labor ISLA (sin registros desde el 27 de mayo de 2026).
- Todos los campos y contratistas, no solo HERBI ML SPA en Isla de Maipo.
- Las tarjetas de trabajadores cuentan personas distintas, no registros.
- «Ayer» se calcula en America/Santiago.
- El tipo de pago sale de `tipo_pago` (Trato / Al día). El filtro roto «Al Día» de Looker no se copia.
- Las páginas 1 y 2 de Looker repetían la misma tabla por trabajador con otro orden. Aquí la página 2 la muestra una vez, ordenada por total.

## Envío y reintentos

- Cada mensaje aceptado por Whapi deja una fila en `intranet.labores_envio` y se confirma de inmediato. Un reintento solo envía lo que falta: el encabezado una vez por campo y día, y cada contratista una vez (índices únicos parciales).
- El campo se bloquea con `pg_try_advisory_lock` mientras envía. Dos corridas a la vez no duplican.
- Si Whapi rechaza un mensaje, queda `error` y el campo se detiene. La siguiente corrida dentro de la media hora retoma desde ahí.
- La prueba va a un celular chileno o, sin celular, al grupo Alerta Fallos Automatizacion. Rechaza los grupos de los campos. Queda como `prueba` en el historial y no cuenta como envío real.

## Acceptance criteria

- [x] Con tarjas aprobadas ayer, el contratista recibe un PDF de tres páginas.
- [x] Con tarjas de ayer y ninguna aprobada, recibe `<contratista> - Sin aprobación de ayer`.
- [x] Sin tarjas ayer, no recibe nada.
- [x] Tractorista no entra al plan ni al PDF.
- [x] Un día no laboral del campo no envía y queda `dia_apagado`.
- [x] Una segunda corrida del mismo día no llama a Whapi.
- [x] La labor 3.5, CC 430, a trato con $35.000 y $12.250 da $47.250 de Total a Pagar.
- [x] El job solo envía entre la hora guardada y 30 minutos después.
- [x] La semilla parte apagada, a las 11:30, y no pisa una edición (`ON CONFLICT DO NOTHING`).
- [x] La prueba rechaza un grupo de campo como celular.

## Implemented

- `sql/intranet/12_alerta_labores_diario.sql`: fila `alerta-labores-diario` en `intranet.alerta` e historial `intranet.labores_envio`
- `chatai/backend/services/labor_daily_report.py`: reglas puras (día, horario, plan, tarjetas, tablas, pivotes)
- `chatai/backend/services/labor_daily_store.py`: lecturas y el insert del historial
- `chatai/backend/services/labor_daily_pdf.py`: HTML y PDF (xhtml2pdf)
- `chatai/backend/services/labor_daily_delivery.py`: envío real y prueba, con el cliente Whapi del reporte semanal
- `chatai/backend/controllers/config/labores_diario_controller.py`: API
- `chatai/frontend/templates/alertas.html` y `chatai/frontend/static/labores_diario.js`: sección «Labores de ayer por contratista» al final de Alertas tarjas
- `automations/alerta_labores_diario/`: job `python -m alerta_labores_diario run`, imagen y `deploy_job.sh`
- `.github/workflows/alerta_labores_diario_job.yml`: build y deploy del job al llegar a `main`

## Routes

- `GET /api/utilidades/labores-diario?fecha=DD/MM/YYYY`: configuración, plan del día (ayer por defecto) e historial
- `POST /api/utilidades/labores-diario`: activo, hora y mensaje
- `GET /api/utilidades/labores-diario/pdf?farm_id=&contractor=&fecha=`: PDF de un contratista
- `POST /api/utilidades/labores-diario/trial`: a un celular o al grupo de prueba
- `POST /api/utilidades/labores-diario/send`: a los grupos de los campos; no repite lo ya enviado

Permiso: `require_utilidades`, igual que Alertas.

## Pasos manuales después del merge

1. Abrir `/utilidades/alertas`, bajar a «Labores de ayer por contratista», revisar el día y abrir algunos PDF.
2. «Enviar prueba» con un celular.
3. Encender el interruptor y guardar.
4. Crear el Cloud Scheduler a mano: `0,30 * * * *`, `America/Santiago`, ubicación `southamerica-east1`, proyecto `integraciones-484915`, apuntando al Cloud Run Job `alerta-labores-diario` en `southamerica-west1`, igual que `alerta-reporte-contratistas`. Este cambio no lo crea.

## Tests

- `chatai/tests/test_labores_diario.py`: 20 tests sin base de datos ni HTTP.
- Se probó además contra un PostgreSQL local con tablas mínimas: el SQL se aplica dos veces sin error, el envío deja encabezado, PDF y aviso, Kontrolag en domingo queda `dia_apagado` y la segunda corrida no hace llamadas. Las rutas y la pantalla se revisaron con datos de prueba.
- No se llamó a Whapi. No se ejecutó el job ni se creó el scheduler.
