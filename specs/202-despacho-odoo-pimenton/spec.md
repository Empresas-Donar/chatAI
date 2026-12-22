# Pedido de venta de pimentón a Odoo desde el envío de WhatsApp
# Path: specs/202-despacho-odoo-pimenton/spec.md
date: 2026-12-14

Estado: **borrador**. Nada de esto está aplicado en la base ni en AppSheet.

## What

Al apretar el botón de WhatsApp en la app AppSheet "DESPACHOS", la app guarda la hora del envío y un bot crea un Excel en Drive. Ese Excel se importa en Odoo como pedido de venta (`sale.order`) de Agricola Donar Uno. La importación la hace una persona. Ningún proceso escribe en Odoo.

Un pedido agrupa las filas de Ingreso con la misma fecha de despacho, cliente y patente. Cada fila es una línea de producto con su color, calidad, cantidad y centro de costo. Al final va una línea de nota con chofer, RUT, patente, fecha de cosecha y destino.

Ejemplo: el 11/12/2026 el camión AB-CD 12 lleva a Dossetto 1.200 unidades de supermercado del CC 616-MT y 40 cajas de mercado interno. El Excel trae un pedido `appsheet_venta_20261211_C1_ABCD12` con dos líneas y una nota.

## Archivos

| Archivo | Qué hace |
|---|---|
| `sql/despacho/01_ingreso_fecha_envio_odoo.sql` | Agrega `fecha_envio_odoo` a `despacho_ingreso`. |
| `sql/despacho/02_productos_odoo.sql` | Agrega `id_odoo_producto` y `uom_odoo_id` a `despacho_productos` y los llena por calidad. |
| `sql/despacho/03_cc_pimentones_26_27.sql` | Inserta los 16 CC 616–631 (ids Odoo 733–749) en `despacho_cc` si faltan. |
| `sql/despacho/04_odoo_import_venta_pimenton.sql` | Vista `appsheet.odoo_import_venta_pimenton` con las filas del Excel. |
| `specs/202-despacho-odoo-pimenton/plantilla_odoo_venta_pimenton.xlsx` | Plantilla del bot de AppSheet. |

Los cuatro SQL se pueden correr más de una vez.

## Pasos en AppSheet (después de aplicar los SQL)

1. **Data → Ingreso → Regenerate structure.** `fecha_envio_odoo` entra como DateTime. Dejarla sin Show.
2. **Data → + → tabla `odoo_import_venta_pimenton`.** Solo lectura (sin Adds, Updates ni Deletes). Key: `fila_id`.
3. **Data → `despacho_productos` → Regenerate structure** para ver `id_odoo_producto` y `uom_odoo_id`.
4. **Actions → New action "Marcar envío Odoo"**: tabla Ingreso, *Data: set the values of some columns in this row*, `fecha_envio_odoo` = `NOW()`, Position *Hide*.
5. **Actions → New action "Enviar WhatsApp y Odoo"**: tabla Ingreso, *Grouped: execute a sequence of actions*: primero *Marcar envío Odoo*, después la acción actual de WhatsApp (*Enviar Pesaje*). Position *Prominent*. Ocultar el botón viejo de WhatsApp.
6. **Subir la plantilla** `plantilla_odoo_venta_pimenton.xlsx` a Drive y abrirla como Google Sheet.
7. **Automation → Bots → New bot**:
   - Event: *Data change*, tabla Ingreso, *Updates*.
   - Condition:
     `AND([_THISROW_BEFORE].[fecha_envio_odoo] <> [_THISROW_AFTER].[fecha_envio_odoo], LOOKUP([id_conteo], "odoo_import_venta_pimenton", "id_conteo", "estado_pedido") = "OK")`
   - Step: *Run a task → Create a new file*. Content type XLSX. Template: la hoja del paso 6. Folder: `/Odoo/Despachos/`. File name prefix: `<<LOOKUP([id_conteo], "odoo_import_venta_pimenton", "id_conteo", "pedido_id")>>`.

La fila 2 de la plantilla recorre la vista:

```
<<Start: ORDERBY(FILTER("odoo_import_venta_pimenton", AND([pedido_id] = LOOKUP([_THISROW].[id_conteo], "odoo_import_venta_pimenton", "id_conteo", "pedido_id"), [estado_pedido] = "OK")), [orden_linea])>>
```

## Reglas de la vista

- Solo pimentón: la calidad de la fila tiene un `despacho_productos` cuyo nombre empieza con `PIMENTON`.
- Fuera: cliente vacío, cliente `Donar uno`, cantidad 0 y fila sin `fecha_limpia`.
- Cantidad: `cajas` si la unidad Odoo es Caja (128). Si no, `total_unidades`.
- La cabecera (`order_id`, `partner_id`, `date_order`, `client_order_ref`, `warehouse_id` = 2) va solo en la primera fila de cada pedido.
- `analytic_distribution`: `{"733": 100}` pasa igual. `626` sin JSON pasa a `{"626": 100}`. Cualquier otro valor, como `{"": 100}`, `null` o una distribución en varios CC, deja la línea en `⚠ Incompleta`.
- `estado_pedido` = `OK` solo si todas las líneas están OK. Un pedido incompleto no genera archivo.
- Fecha de cosecha en la nota: `DD/MM/YYYY`.
- Sin precio: Odoo pone el de la lista de precios.

## Acceptance criteria

- [x] Con datos de prueba en PostgreSQL 16 local, los cuatro SQL corren dos veces sin error.
- [x] Un CC que ya existe con su código (`616-MT-26/27 PIM.VERDE ORIGEN ROJO`) no se vuelve a insertar. Los otros 15 siguen la serie ASH.
- [x] Un pedido con dos productos sale con cabecera en la fila 1, dos líneas y la nota al final.
- [x] `626` sale como `{"626": 100}`. Un cliente sin `nombre_odoo` deja el pedido `Incompleto`.
- [x] Un cliente con "donar uno" en el nombre (`Agrícola Donar Uno Spa.`) y la cantidad 0 no salen.
- [x] Si `cliente` y `producto` de Ingreso guardan el id (`C1`, `ASH452`) en vez del nombre, el pedido sale igual.
- [x] Columnas reales revisadas el 14/12/2026. La prueba local usa esos mismos tipos.
- [x] La fecha de cosecha `12/11/2026` (MM/DD/YYYY) sale `11/12/2026` en la nota.
- [ ] Confirmar qué guarda `despacho_productos.calidad` (paso 1 abajo).
- [ ] Decidir el producto de Mercado Interno.
- [ ] Probar el bot en AppSheet (pasos 4 a 7 abajo).
- [ ] Probar el Excel con **Probar** en Odoo antes de importar.

## Context

- La base es PostgreSQL, esquema `appsheet`. El repo ya lee `despacho_ingreso`, `despacho_cliente` y `despacho_cc` desde `despacho_controller.py`.
- Columnas revisadas en la base real el 14/12/2026: todas las que usa la vista existen. `fecha_cosecha` y `fecha_limpia` son TEXT. `despacho_productos.id` es INTEGER. `despacho_cc` tiene `created_at` y `updated_at`, y `03` los llena con `NOW()`.
- Las pruebas corrieron en un PostgreSQL 16 local con esos tipos, no contra la base real.
- Donar Uno no es cliente de sí misma. En el WhatsApp de ejemplo del 11/12/2026 el cliente es `Agrícola Donar Uno Spa.`: ese despacho no crea pedido.
- `cliente` y `producto` de Ingreso son Ref en AppSheet. No está confirmado si guardan el nombre o el id, así que la vista cruza por los dos.
- `02` compara `despacho_productos.calidad` con `ADS124`…`ADS128`. Si la columna guarda el nombre, no actualiza filas y hay que cargar los ids a mano.
- Pendiente de negocio: Mercado Interno usa 35804 (Caja) o 27044 (Units). El borrador usa 35804.
- El nombre de la línea (`PIMENTON SUPERMERCADO` o `PIMENTON MERCADO INTERNO`) sale de la unidad: Units es supermercado y Caja es mercado interno.
- `despacho_cc` no tiene clave conocida para `ON CONFLICT`. `03` usa `NOT EXISTS` por código y por id de Odoo.
- Si se reenvía WhatsApp del mismo despacho, el Excel nuevo trae el mismo `id`. Importarlo actualiza el pedido en borrador en vez de duplicarlo.
- Con la app en Prototype, el bot crea el archivo en Drive igual. Un paso de correo quedaría limitado mientras la app no esté desplegada.
- Cereza (Donar Dos, órdenes de entrega) queda fuera.

## Paso a paso para aplicar y probar

1. **Revisar la calidad en productos.** En PostgreSQL:
   `SELECT id, producto, calidad, cc FROM appsheet.despacho_productos ORDER BY id;`
   Si `calidad` muestra `ADS124`…, seguir. Si muestra el nombre (`PRIMERA SUPERMERCADO`), avisar antes de aplicar `02`.
2. **Aplicar los SQL en orden:** `01`, `02`, `03`, `04`. Revisar:
   `SELECT pedido_id, estado_linea, estado_pedido, partner_id, product_id, product_uom_qty, analytic_distribution FROM appsheet.odoo_import_venta_pimenton ORDER BY orden_pedido, orden_linea;`
   Las líneas que no están `OK` dicen el motivo en `estado_linea`.
3. **Configurar AppSheet** con los pasos de la sección "Pasos en AppSheet".
4. **Despacho de prueba.** En la app, crear un Ingreso con un cliente real (no Donar Uno), un CC 616–631, calidad PRIMERA SUPERMERCADO y cantidad mayor que 0. Guardar.
5. **Revisar la vista.** Con la consulta del paso 2, buscar el `id_conteo` del Ingreso nuevo. El pedido tiene que estar `OK`.
6. **Apretar "Enviar WhatsApp y Odoo".** Se abre WhatsApp con el mensaje de siempre. En AppSheet: **Automation → Monitor** (o *Manage → Monitor → Audit History*) muestra si el bot corrió.
7. **Revisar Drive** en `/Odoo/Despachos/`. Tiene que haber un archivo con el `pedido_id`.
   - Sin archivo: revisar la condición del bot en el Monitor. Si `estado_pedido` no llegó a `OK`, puede que AppSheet todavía no vea la fila nueva en la vista. Esperar un minuto y volver a enviar.
   - Archivo vacío: el bot leyó la vista antes de que tuviera la fila. Mismo arreglo.
8. **Probar en Odoo** (solo consulta, sin guardar): Ventas → Pedidos → ⚙ → Importar registros → cargar el archivo → **Probar**. Si da error, copiar el mensaje y no importar.
