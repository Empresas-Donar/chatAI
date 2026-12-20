# Spec: Hub de módulos de la intranet

**Branch:** `intranet-hub-modulos`

## Qué

Después del login, la intranet abre un recuadro para elegir módulo. El menú deja de concentrar todos los reportes, Odoo, sensores y utilidades en una sola barra.

Módulos:

- **Tarjas** (`/tarjas`): todos los reportes (contratistas, tractoristas, cosecha, dashboard, calendario, PDF y documentos Odoo de tarjas).
- **Despacho** (`/despacho`): pantalla **En construcción**. Las URLs viejas (`/despacho/resumen`, `/despacho/ordenes`, `/despacho/guia`) siguen respondiendo.
- **Sensores** (`/sensores`): inventario y estado diario.
- **Configuración** (`/configuracion`): listado de lo editable. Reemplaza el nombre Utilidades. Mismo acceso: cuentas `@empresasdonar.cl` o admin.

El Chat IA sigue en `/chat` y aparece como enlace secundario.

## Criterios de aceptación

- Login con Google redirige a `/`, no a `/chat`.
- `/` autenticado muestra las cuatro tarjetas. Configuración solo si `can_utilities`.
- `/tarjas` lista los reportes; no muestra la barra de filtros globales.
- Las páginas de reporte (`/tarjas/detalle`, `/dashboard`, `/odoo`, `/cosecha`, `/reportes`) conservan filtros globales, overlay y Costo Empresa.
- `/despacho` muestra En construcción y no muestra filtros globales.
- `/configuracion` exige el mismo permiso que Utilidades.
- La barra dentro de un módulo muestra Inicio, el módulo y Chat IA.
- Fechas de UI siguen en `DD/MM/YYYY`.

## Fuera de alcance

- No cambia fórmulas de Costo Empresa, export Odoo ni `analytic_distribution`.
- No rediseña los reportes de despacho; solo los saca del hub hasta reorganizarlos.
