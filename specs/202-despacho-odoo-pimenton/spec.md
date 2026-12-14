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
- [x] `Donar uno` y cantidad 0 no salen.
- [x] Si `cliente` y `producto` de Ingreso guardan el id (`C1`, `ASH452`) en vez del nombre, el pedido sale igual.
- [ ] Revisar las columnas reales (abajo) antes de aplicar.
- [ ] Probar el Excel con **Probar** en Odoo antes de importar.

## Context

- La base es PostgreSQL, esquema `appsheet`. El repo ya lee `despacho_ingreso`, `despacho_cliente` y `despacho_cc` desde `despacho_controller.py`.
- Las pruebas se hicieron con tablas armadas desde el documento de contexto y desde el repo, no contra la base real. Antes de aplicar, correr:
  `SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema = 'appsheet' AND table_name LIKE 'despacho_%' ORDER BY table_name, ordinal_position;`
  Columnas que la vista supone: `despacho_calidad (id_calidad, calidad)`, `despacho_variedades (id_variedad, variedad)`, `despacho_productos (id, producto, calidad)`, `despacho_ingreso (numero_patente, nombre_chofer, rut, destino, fecha_cosecha, fecha_limpia, cajas, total_unidades, calidad, variedad, producto, cliente)`.
- `cliente` y `producto` de Ingreso son Ref en AppSheet. No está confirmado si guardan el nombre o el id, así que la vista cruza por los dos.
- `02` compara `despacho_productos.calidad` con `ADS124`…`ADS128`. Si la columna guarda el nombre, no actualiza filas y hay que cargar los ids a mano.
- Pendiente de negocio: Mercado Interno usa 35804 (Caja) o 27044 (Units). El borrador usa 35804.
- El nombre de la línea (`PIMENTON SUPERMERCADO` o `PIMENTON MERCADO INTERNO`) sale de la unidad: Units es supermercado y Caja es mercado interno.
- `despacho_cc` no tiene clave conocida para `ON CONFLICT`. `03` usa `NOT EXISTS` por código y por id de Odoo.
- Si se reenvía WhatsApp del mismo despacho, el Excel nuevo trae el mismo `id`. Importarlo actualiza el pedido en borrador en vez de duplicarlo.
- Con la app en Prototype, el bot crea el archivo en Drive igual. Un paso de correo quedaría limitado mientras la app no esté desplegada.
- Cereza (Donar Dos, órdenes de entrega) queda fuera.
