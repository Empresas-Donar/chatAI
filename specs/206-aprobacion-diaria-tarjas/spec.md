# Aprobación diaria de tarjas por WhatsApp (#206)

## Qué hace

1. A las 08:00 el job `alerta-tarjas-registro` sigue revisando cada campo. Con **Aprobación diaria** prendida en Utilidades → Alertas, un día con tarjas también recibe un mensaje: la lista de contratistas (personas y labores) y tractoristas (horas y máquina), sin montos. Al final, quién tenía tarjas en los 3 días anteriores y ese día no tiene (misma regla del calendario del dashboard, contratistas y tractoristas por separado).
2. Cualquier integrante del grupo responde `APROBADO` (sin importar mayúsculas, tildes o un punto final). Whapi manda ese mensaje a `POST /api/whapi/webhook/<secreto>`. Se aprueban todos los días de ese campo que recibieron mensaje en los últimos 7 días y siguen pendientes. El grupo recibe "Aprobadas las tarjas de … del …".
3. La aprobación queda en `intranet.tarjas_aprobacion_diaria` con la huella de las filas. No toca `tarjas_pagos.estado`: el Aprobado semanal de AppSheet sigue en el cierre del miércoles.
4. Si las filas cambian después de aprobar, el día queda `cambio`. Un nuevo `APROBADO` lo vuelve a aprobar.
5. `GET /api/tarjas/aprobacion-diaria?desde=YYYY-MM-DD&hasta=YYYY-MM-DD` devuelve por campo y día: `sin_tarjas`, `por_aprobar`, `aprobado` o `cambio`. Es lo que pinta el calendario de la semana (PR #205) cuando se una.

6. **Un solo mensaje por grupo.** Con el interruptor prendido, la alerta "no hay tarjas" (#197) y la lista para aprobar salen juntas: si el lunes revisa el sábado y el domingo, va un mensaje con los dos días y el pedido de APROBADO una sola vez.
7. **Recordatorio y escalamiento** (`python -m alerta_tarjas reminder`, 12:00). Un día enviado esa mañana que sigue sin aprobar recibe un recordatorio en el grupo. Si pasa otro día, se avisa al encargado: a su celular si `intranet.encargado_campo.telefono` tiene uno, si no al grupo dirigido al encargado. Cada aviso sale una vez por campo y día (`intranet.tarjas_aprobacion_aviso`).
8. **Quién aprobó.** Utilidades → Alertas muestra la tabla de la semana miércoles–martes: por campo y día, Aprobado con nombre y hora, Por aprobar, o Cambió después de aprobar. El calendario del dashboard (PR #205) usará la misma API.
9. **Cierre del miércoles.** El mensaje del PDF semanal (#201) agrega por campo "⚠ Días sin aprobar en el WhatsApp: …" o "Todos los días de la semana quedaron aprobados".

Con el interruptor apagado (por defecto) nada cambia: las 08:00 solo avisan cuando no hay tarjas y el webhook no aprueba nada.

## Encargados

`intranet.encargado_campo`:

| Campo | Encargado |
|---|---|
| 1 Talagante | operacionesislademaipo@empresasdonar.cl |
| 2 Isla de Maipo | operacionesislademaipo@empresasdonar.cl |
| 3 Zúñiga | operacioneszuniga@empresasdonar.cl |
| 4 KONTROLAG | mgonzalez@kontrolag.cl |

Además, en todos los campos: `gestion@empresasdonar.cl` e `bedomax@gmail.com` (`intranet.tarjas_editor_aprobado`).

## Bloqueo en AppSheet (se hace en el editor de AppSheet, no en este repositorio)

La base no sabe qué usuario de AppSheet edita, así que el bloqueo va en la app.

1. En la app de tarjas, Data → Tables → Add table → la misma fuente Postgres → `appsheet.tarjas_dia_aprobado`. Solo lectura. Clave `id`.
2. Agregar también `appsheet.tarjas_editor_aprobado` (solo lectura, clave `correo`). Son los correos que editan cualquier día aprobado: `gestion@empresasdonar.cl` e `bedomax@gmail.com`.
3. En `tarjas_pagos`, Behavior → acción de sistema **Edit** → "Only if this condition is true":

```
OR(
  ISBLANK(ANY(SELECT(tarjas_dia_aprobado[id],
    AND([nombre_campo] = [_THISROW].[nombre_campo], [fecha] = DATE([_THISROW].[fecha]))))),
  ISBLANK(ANY(SELECT(tarjas_dia_aprobado[correo_encargado],
    AND([nombre_campo] = [_THISROW].[nombre_campo], [fecha] = DATE([_THISROW].[fecha]))))),
  USEREMAIL() = ANY(SELECT(tarjas_dia_aprobado[correo_encargado],
    AND([nombre_campo] = [_THISROW].[nombre_campo], [fecha] = DATE([_THISROW].[fecha])))),
  IN(LOWER(USEREMAIL()), tarjas_editor_aprobado[correo])
)
```

4. La misma condición en la acción de sistema **Delete**. Vale para tractoristas porque son filas de `tarjas_pagos` con `tipo_pago = Tractorista`; si se registran desde otra vista o formulario, aplicar la misma condición ahí.

## Webhook de Whapi (después del deploy)

1. Cloud Run → servicio `chatai` (`southamerica-west1`) → Editar e implementar nueva revisión → Variables y secretos → `WHAPI_WEBHOOK_SECRET` = texto al azar de 40 caracteres o más (mínimo 24). Implementar.
2. panel.whapi.cloud → el canal que envía las alertas de las 08:00 → Settings (arriba a la derecha).
3. Webhooks → agregar, sin borrar los existentes: `https://intranet.empresasdonar.cl/api/whapi/webhook/<secreto>`.
4. Mode **Body**. Eventos: solo **messages → POST**.
5. **Check webhook** y guardar.
6. Prueba: escribir APROBADO en el grupo Alerta Fallos Automatizacion. No es un grupo de campo, así que no responde ni guarda nada; en los logs de Cloud Run tiene que verse la llamada con 200.

## Horario del recordatorio (no lo crea GitHub)

Cloud Scheduler `0 12 * * *` `America/Santiago`, mismo Cloud Run Job `alerta-tarjas-registro`, con argumentos `reminder` (override de args en la llamada `jobs:run`). Se crea con la configuración gcloud `donar`, igual que el de las 08:00.

## Fuera de este PR

- Pintar los estados en el calendario del dashboard: va en cuanto se una el PR #205.
- Domingos y feriados: siguen dependiendo de los días marcados por campo.
- Silenciar un contratista desde el WhatsApp (hoy el silencio del calendario vive en el navegador).
