# Labores de ayer por contratista, a los grupos de tarjas
# Path: specs/labores-diario-contratistas/spec.md
date: 2026-12-21

## Contexto

Hoy el jefe de campo revisa las labores de los contratistas en el reporte de Looker Studio **«Labores de Contratistas Isla de Maipo»**. Ese reporte tiene tres problemas:

- **Sale vacío.** Lee la pestaña Pagos de la hoja Labor ISLA, que no recibe registros desde el **27/05/2026**.
- **Cubre un solo caso.** Tiene un filtro fijo para HERBI ML SPA en Isla de Maipo. No hay versión para los otros contratistas ni para Talagante, Zuñiga o Kontrolag.
- **Hay que ir a buscarlo.** Nadie recibe nada. El que no abre Looker no se entera de cuánto se pagó ayer ni de qué falta aprobar.

Este cambio reconstruye ese reporte con los datos que ya están en la intranet (`appsheet.tarjas_pagos`). Además lo **envía todos los días al grupo de WhatsApp de tarjas de cada campo**, con un PDF por contratista. Se apoya en lo que ya funciona: los grupos y los días de trabajo de `intranet.campos` (alerta de las 08:00) y el envío por Whapi del reporte semanal.

### Decisiones tomadas con el usuario

| Tema | Decisión |
| --- | --- |
| Frecuencia y formato | Diario, un PDF por contratista |
| Qué tarjas entran | Solo las **aprobadas** |
| Hora | **11:30** por defecto, editable, para dar tiempo a aprobar |
| Contratista con tarjas de ayer y ninguna aprobada | Recibe el texto `<contratista> - Sin aprobación de ayer` |
| Contratista sin tarjas ayer | No recibe nada (ya lo avisa la alerta de las 08:00) |
| Días | Solo si ayer fue día de trabajo del campo en `intranet.campos` |
| Grupos | Los 4 de tarjas que ya existen (Talagante, Isla de Maipo, Zuñiga, Kontrolag) |
| Montos | Pago AppSheet: Total Trabajador, Total Contratista y Total a Pagar. No es Costo Empresa |
| Datos personales | Nombre y RUT del trabajador, como en la hoja Labor ISLA |
| Alcance | Sin tractoristas, sin bonos, sin cosecha |
| PDF | 3 páginas, como Looker |
| Ejecución | Cloud Run Job cada media hora, configurable en Alertas |

## What

Clon del reporte de Looker Studio «Labores de Contratistas Isla de Maipo», para todos los campos y todos los contratistas, armado con `appsheet.tarjas_pagos` en vez de la hoja Labor ISLA.

Cada día, a la hora guardada (11:30 de Chile por defecto, editable), cada grupo de tarjas de un campo recibe:

1. El texto del grupo. La semilla es exactamente: `Buenos días, labores de ayer {fecha} en {campo} por contratista:`. `{fecha}` es ayer en DD/MM/YYYY y `{campo}` es el nombre del campo.
2. Un PDF por contratista con tarjas aprobadas ayer.
3. Para cada contratista que registró tarjas ayer y no tiene ninguna aprobada, la línea `<contratista> - Sin aprobación de ayer`.

### Menos spam: un mensaje por PDF y nada más

- El texto del grupo y todas las líneas «Sin aprobación de ayer» van como pie (`caption`) del primer PDF.
- Los demás PDF van sin texto.
- Si el campo no tiene ningún PDF, el texto y los avisos van juntos en un solo mensaje.
- Un campo sin contratistas con tarjas ese día no recibe nada.

Ejemplo del 21/12/2026: Isla de Maipo tiene dos contratistas con PDF y uno sin aprobación, y recibe 2 mensajes. Talagante solo tiene un aviso y recibe 1 texto. Zuñiga recibe 1 PDF con el texto como pie. Kontrolag, inactivo, no recibe nada.

Un contratista que no registró nada ayer no recibe nada: eso ya lo avisa la alerta de las 08:00.

La configuración vive en Alertas tarjas, debajo de «Alerta tarjas registro», y usa su tabla **Campos** (las filas de `alerta-tarjas-registro` en `intranet.campos`):

- Un campo con **Activo** desmarcado no recibe nada y no deja historial.
- Solo se envía si ayer estaba marcado como día de trabajo del campo. Si no, queda `dia_apagado` en el historial.
- El grupo es el de la columna Grupo.

Este reporte no tiene una tabla de campos propia.

Los grupos son los cuatro de `intranet.campos`: Tarjas Talagante, Tarjas Isla de Maipo, Tarjas Zuñiga y Tarjas Kontrolag.

## Casos de usuario

**1. Jefe de campo: revisar lo de ayer sin abrir nada.**
El lunes 21/12 a las 11:30 llega al grupo *Tarjas Isla de Maipo*:
> Buenos días, labores de ayer 20/12/2026 en Isla de Maipo por contratista:
> 📄 `Isla de Maipo(HERBI ML SPA) 20-12-2026.pdf`

Al abrir el PDF ve el Promedio Pago de ayer, cuántos trabajadores hubo a trato y al día, y qué se pagó en cada labor y CC (por ejemplo, labor 3.5, CC 430, a trato: $35.000 al trabajador, $12.250 al contratista, $47.250 en total).

**2. Contratista: ver lo que ganó cada trabajador en la semana.**
El cuadrillero de HERBI ML SPA ve en la página 2 a cada trabajador con nombre y RUT, lo ganado cada día del 14 al 20/12 y el total de la semana. Así puede comparar con su planilla antes de pagar. La página 3 muestra las horas extra de esos mismos días.

**3. Contratista que no tiene tarjas aprobadas.**
ISLACOR registró tarjas el 20/12, pero a las 11:30 ninguna está aprobada. El grupo recibe:
> ISLACOR - Sin aprobación de ayer

Quien aprueba sabe qué falta. ISLACOR no recibe un PDF vacío ni con datos sin aprobar.

**4. Contratista que no trabajó ayer.**
Un contratista sin tarjas el 20/12 no aparece en el envío. Si al campo le faltan tarjas, eso ya lo avisa la alerta de las 08:00.

**5. Día no laboral.**
Kontrolag tiene apagados sábado y domingo en Alertas. El lunes no llega nada por el domingo, y el historial queda como «Día no laboral». Los demás campos sí reciben el reporte.

**6. Administrador: probar antes de encender.**
En `/utilidades/alertas`, en la sección «Labores de ayer por contratista», el administrador:
- elige un día y ve, campo por campo, qué recibirá cada contratista (PDF o aviso);
- abre cualquier PDF;
- escribe su celular y pulsa «Enviar prueba». El paquete llega solo a su teléfono. Si en vez del celular pone el id de un grupo de campo, la prueba se rechaza;
- cambia la hora o el texto del mensaje (`{fecha}`, `{campo}`) y enciende el envío.

**7. Administrador: reenviar a mano sin duplicar.**
Si Whapi falló a mitad de envío, el historial lo marca como «Error de Whapi». Con «Enviar a los grupos» solo sale lo que faltó: el encabezado y los PDF que ya llegaron no se repiten.

**8. El job corre dos veces.**
El scheduler corre cada media hora y el job solo envía entre la hora guardada y 30 minutos después. Si dos corridas coinciden, el lock por campo y día y los índices únicos impiden mensajes duplicados.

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
- [x] Cada grupo recibe un mensaje por PDF. El texto y los avisos van como pie del primero; sin PDF, en un solo texto.
- [x] Un campo con Activo desmarcado en la tabla Campos no recibe nada.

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

- `chatai/tests/test_labores_diario.py`: 20 tests sin base de datos ni HTTP. Cubren los casos de usuario 1, 3, 5, 6, 7 y 8.
- Se probó además contra un PostgreSQL local con tablas mínimas: el SQL se aplica dos veces sin error, el envío deja encabezado, PDF y aviso, Kontrolag en domingo queda `dia_apagado` y la segunda corrida no hace llamadas. Las rutas y la pantalla se revisaron con datos de prueba.
- No se llamó a Whapi. No se ejecutó el job ni se creó el scheduler.

## Pendiente de la especificación original
La especificación abría dudas sobre la hoja Labor ISLA que este cambio no necesita resolver, porque ya no la usa:
- la tarifa de HERBI (35/35 o 50/45);
- dónde se registran las labores después del 27/05/2026.

Los montos salen de `total_trabajado` y `total_contratista` tal como quedan en las tarjas.

## Muestras

En `muestras/`, generadas con datos ficticios en un PostgreSQL local. La tabla Campos está como en producción al 22/12/2026: domingo apagado y Kontrolag inactivo. Los trabajadores y RUT son inventados.

- `1-pagina-alertas-completa.png`: la página Alertas tarjas completa, con la alerta de las 08:00 arriba y este reporte debajo.
- `2-labores-antes-de-enviar.png`: la sección para el 21/12/2026, con los mensajes que recibirá cada grupo.
- `3-labores-despues-de-enviar.png`: lo mismo después de «Enviar a los grupos» (con Whapi simulado), con el historial.
- `4-pdf-pagina-1.png`, `4-pdf-pagina-2.png` y `4-pdf-pagina-3.png`: las tres páginas del PDF de HERBI ML SPA.
- `5-herbi-isla-de-maipo-21-12-2026.pdf`: ese PDF.
