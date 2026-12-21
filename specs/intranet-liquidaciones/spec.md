# Spec: Liquidaciones de tarjas

**Branch:** `intranet-hub-modulos`

## Qué

El cierre vive en Liquidaciones, dentro de Tarjas. La entrada es el historial. Cada semana o mes es una liquidación: en un mes de tarjas hay unas cuatro.

Crear liquidación:

1. Se elige Tarjas o Tractoristas.
2. Se eligen las fechas. Tarjas parte en la última semana miércoles–martes ya cerrada. Tractoristas parte en el último mes calendario ya cerrado.
3. El sistema lista los contratistas que tuvieron tarjas de ese tipo en esas fechas.
4. Al crear, la liquidación queda en Borrador. Se confirma y pasa a Pendiente.
5. La supervisora envía el PDF de cada contratista al campo. Se puede volver a pedir cuando hay una actualización o una revisión.
6. El jefe de campo revisa y aprueba. Después aprueba el jefe general de campo.
7. Con las dos aprobaciones se generan la orden de facturación y la orden de compra. Tractoristas genera la orden de compra tractorista.

El historial agrupa las semanas por mes. Cada línea muestra, por semana, cuántos contratistas hubo, cuántos campos, y si el proceso está en Borrador, En proceso o Terminado. Al abrir la semana se ve cada campo y cuántas órdenes siguen en proceso, para no perder de vista qué campo falta por aprobar.

Alertas queda solo para el aviso diario de registro. El envío semanal de PDF a los campos vive en Liquidaciones. El home de Tarjas es el dashboard. El catálogo de reportes queda en `/tarjas/reportes` para consultas puntuales.

## Criterios de aceptación

- `/tarjas/liquidaciones` muestra el historial agrupado por mes, con una línea por semana, y el botón Crear liquidación. No muestra la barra de filtros globales.
- Cada semana se puede eliminar, con confirmación. Al eliminar se borra el seguimiento de esa semana y se puede crear de nuevo. Eliminar queda como opción secundaria en el menú de tres puntos, en el historial y en la semana.
- Cada línea del historial indica contratistas, campos y si está en Borrador, En proceso o Terminado.
- Al abrir una liquidación se agrupa por campo y se ve cuántas órdenes de esa semana siguen en proceso.
- Cada contratista ocupa una fila con columnas fijas: selección, contratista, estado, envío, aprobación y órdenes. Envío muestra Vista previa y Solicitar o Reenviar.
- Al crear, la liquidación queda en Borrador. Confirmar el borrador la pasa a Pendiente. En borrador no se envía el PDF.
- El menú izquierdo de Tarjas incluye Liquidaciones.
- Crear liquidación lista contratistas con tarjas del rango, no solo las aprobadas. El tipo incluye Tarjas y Tractoristas.
- Un mismo tipo y rango no crea una segunda liquidación: abre la existente.
- Solicitar aprobación abre un modal con el texto de WhatsApp y el PDF, en el mismo orden en que llegan.
- En la semana se pueden seleccionar varios contratistas y solicitar aprobación juntos. El modal muestra cómo llega el mensaje y permite ver el PDF de cada uno.
- Vista previa es la opción secundaria de cada contratista. Muestra el mismo mensaje y el PDF, sin enviar.
- En ese modal se puede editar el mensaje de ese envío. El PDF llega después del texto.
- En ese modal se puede escribir un celular chileno y enviar una prueba. La prueba llega a ese teléfono y queda registrada en la liquidación.
- El envío al campo y la prueba registran la fecha de envío y pasan la liquidación a Esperando jefe de campo.
- Si un reenvío o una prueba falla, solo quedan registrados los contratistas cuyo envío cambió en ese intento. Un envío parcial de tractoristas registra a quienes sí recibieron el PDF.
- Crear, confirmar, enviar, aprobar y eliminar una liquidación exige el mismo permiso que Configuración.
- Cada contratista muestra cuántos envíos se hicieron. Si el PDF cambió después del último envío, la fila avisa que hay actualización.
- Mientras se envía, el modal muestra un loading. Al terminar dice si el mensaje salió o muestra el error.
- El envío al campo pide confirmación. Tarjas usa el PDF de contratista ya existente. Tractoristas usa el PDF de detalle tractorista.
- El PDF se puede volver a enviar por WhatsApp después del primer envío, también si ya está aprobado.
- El check del jefe de campo solo se habilita después del primer envío.
- El check del jefe general solo se habilita después de la aprobación del jefe de campo.
- Cada contratista tiene el botón Órdenes. Se habilita cuando están las dos aprobaciones.
- Órdenes abre un panel lateral ancho con Orden de facturación, Orden de compra y Descarga Odoo. Tractoristas solo muestra Orden de compra y Descarga Odoo.
- El panel muestra la vista previa del PDF y permite descargarlo.
- La orden de facturación indica la razón social Donar a la que hay que facturar. Sale de la ficha del contratista para ese campo. Si todavía no está asignada, usa Donar Uno en Talagante y Donar Dos en Isla de Maipo y Zúñiga.
- En el panel de Órdenes, la orden de facturación y la orden de compra dejan elegir Agricola Donar Uno SpA o Agricola Donar Dos SpA. Al elegir, el PDF se actualiza y la empresa queda guardada para ese contratista y campo. La orden de compra muestra esa razón social en el encabezado y en la línea Empresa Donar.
- Descarga Odoo abre un modal con las líneas del archivo. Si está todo bien, se puede descargar el Excel.
- Las fechas de UI siguen en `DD/MM/YYYY`.
- Costo Empresa no cambia.

## Fuera de alcance

- Enviar WhatsApp de prueba durante el desarrollo, salvo que la persona lo pida desde el modal.
