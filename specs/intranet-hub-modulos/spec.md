# Spec: Hub de módulos de la intranet

**Branch:** `intranet-hub-modulos`

## Qué

Después del login, la intranet abre un recuadro para elegir módulo. El menú deja de concentrar todos los reportes, Odoo, sensores y utilidades en una sola barra.

Módulos:

- **Tarjas** (`/tarjas/dashboard`): el home del módulo es el dashboard. El catálogo de reportes queda en `/tarjas/reportes`. `/tarjas` redirige al dashboard.
- **Despacho** (`/despacho`): landing del módulo. El menú izquierdo abre Registros, Precios, Productos, Choferes y Vehículos. Las URLs viejas (`/despacho/resumen`, `/despacho/ordenes`, `/despacho/guia`) siguen respondiendo.
- **Sensores** (`/sensores`): inventario y estado diario.
- **Configuración** (`/configuracion`): listado de lo editable. Reemplaza el nombre Utilidades. Mismo acceso: cuentas `@empresasdonar.cl` o admin.

El Chat IA sigue en `/chat` y aparece como enlace secundario.

## Criterios de aceptación

- Login con Google redirige a `/`, no a `/chat`.
- `/` autenticado muestra las cuatro tarjetas. Configuración solo si `can_utilities`.
- El home de Tarjas es el dashboard. `/tarjas` redirige a `/tarjas/dashboard`.
- Las páginas del módulo viven bajo `/tarjas/`: dashboard, reportes, PDF, cosecha, Odoo, liquidaciones, calendario y notas. Las URLs viejas (`/dashboard`, `/reportes`, `/cosecha/*`, `/odoo/*`) redirigen conservando la query.
- `/tarjas/reportes` lista contratistas, tractoristas, cosecha y Reportes PDF. No muestra Cierre, Odoo ni Otros, ni la barra de filtros globales.
- Las páginas de reporte (`/tarjas/detalle`, `/tarjas/dashboard`, `/tarjas/odoo`, `/tarjas/cosecha`, `/tarjas/pdf`) conservan filtros globales, overlay y Costo Empresa.
- `/despacho` muestra el landing del módulo, con menú izquierdo y sin filtros globales de tarjas.
- `/despacho/registros` muestra la línea de tiempo y el detalle de cada despacho. Desde el detalle se genera el archivo CSV para importar el pedido en Odoo.
- `/despacho/productos` lista el catálogo y permite sincronizar con Odoo.
- `/despacho/precios` muestra la lista y permite crear, editar y borrar precios. Al crear se pueden marcar varios productos y varios clientes; el mismo monto, calidad, forma y fecha se guarda para cada combinación.
- `/despacho/choferes` permite alta, edición, baja e historial de despachos.
- `/despacho/vehiculos` muestra el historial de despachos de cada patente.
- `/configuracion` exige el mismo permiso que Utilidades.
- La barra dentro de un módulo muestra el select de módulo y Chat IA.
- Dentro de Tarjas, un menú izquierdo corto muestra Dashboard, Liquidaciones, Reportes, Calendario, Contratistas, Alertas y Odoo, con icono y agrupado en Cierre, Consulta y Odoo. Liquidaciones abre el historial del cierre. Reportes despliega un submenú con el catálogo y cada reporte de contratistas, tractoristas, cosecha y PDF, para cambiar de reporte sin volver al catálogo. Calendario abre `/tarjas/calendario`. Contratistas abre `/utilidades/contratistas` y solo aparece si `can_utilities`. La lista se busca y se filtra por actividad. Nuevo y Editar abren un panel lateral. En esa ficha se indica, por campo, si el contratista factura a Agricola Donar Uno SpA o a Agricola Donar Dos SpA. Alertas abre `/utilidades/alertas` y solo aparece si `can_utilities`. Odoo despliega orden de compra (`/tarjas/odoo/compra`), tractorista, facturación y nota de crédito. En pantallas angostas esos enlaces van en el menú hamburguesa.
- Fechas de UI siguen en `DD/MM/YYYY`.
- Los controllers HTTP quedan en paquetes por módulo, en el mismo orden del hub: `controllers/auth`, `controllers/hub`, `controllers/tarjas`, `controllers/despacho`, `controllers/sensors`, `controllers/config`, `controllers/chat`. `main.py` registra los routers en ese orden.
- El submenú Reportes se abre solo en el catálogo y en las páginas de reporte. Calendario, registros de campo y el resto de Tarjas lo dejan cerrado.

## Fuera de alcance

- No cambia fórmulas de Costo Empresa, export Odoo ni `analytic_distribution`.
- Los reportes viejos de despacho (`/despacho/resumen`, `/despacho/ordenes`, `/despacho/guia`) siguen iguales; el módulo nuevo vive en las vistas de `despacho_v2_*`.
