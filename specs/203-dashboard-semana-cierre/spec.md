# 203 — Dashboard semanal de tarjas y cosecha; Chat IA a Utilidades

Issue: #203. Este documento es el plan de implementación del PR.

## Corte 1 — Entrada y navegación

- `/` redirige a `/dashboard` (`chatai/backend/main.py`).
- El login Google exitoso termina en `/dashboard` (`google_auth_controller.py`).
- Chat IA sale del primer nivel del menú y queda en Utilidades, junto a
  "Prompt del sistema" (`base.html`). `/chat` y `/chat/prompt-editor` no cambian.
- Utilidades es solo admin: quien no lo ve deja de ver el chat en el menú.

## Corte 2 — Panel de la semana en curso (tarjas)

Endpoint nuevo `GET /api/dashboard/semana?fecha=YYYY-MM-DD&empresa=&contratista=`.

- La semana es miércoles a martes y contiene `fecha` (por defecto, hoy en
  `America/Santiago`). Día 1 = miércoles, día 7 = martes.
- Los días hasta hoy traen Costo empresa. Los días posteriores vienen vacíos (`null`).
- `acumulado`: Costo empresa de miércoles a hoy.
- `anterior_misma_ventana`: miércoles al mismo día de la semana anterior.
- `anterior_total`: los siete días de la semana anterior, como referencia.
- `campos`: total por `nombre_campo` y, dentro, por contratista.
- Suma todas las tarjas registradas (cualquier estado), decidido en el hilo el 10/12/2026 porque se aprueban una vez por semana. Además: 
  `not_tractorista_sql()`, `empresa` = `nombre_campo`, `contratista` exacto.
- Dinero: `fold_costo_empresa` (Trato × 1.45, Al día × 1.50, otros × 1.0).
  Nunca `total_pagar` ni `total_trabajado + total_contratista`.

En pantalla:

- Siete columnas con fecha `DD/MM/YYYY`; los días futuros se ven vacíos.
- KPI Costo empresa acumulado, comparación con la misma ventana y total de
  la semana cerrada anterior.
- Tabla campo → contratista. Cada fila abre `/tarjas/detalle` con la misma
  empresa, el contratista y `fil-from` = miércoles, `fil-to` = último día
  transcurrido (así el total cuadra con el detalle).
- El gráfico "Pagos diarios" pasa a llamarse "Costo empresa".
- Se quitan los presets 7 / 14 / 30 / 90.
- `/api/dashboard` también respeta `empresa` y `contratista` en sus bloques de tarjas.

### Fechas por defecto

`currentWeekRange()` no cambia. Al cargar el dashboard:

- Si la URL o `donar.globalFilterDates` traen fechas distintas de
  `currentWeekRange()`, se consideran elegidas por el usuario: el panel toma
  la semana miércoles–martes que contiene `fil-to`.
- Si no hay fechas, o son las de `currentWeekRange()` (lo que la barra guarda
  sola al abrir cualquier reporte), el dashboard propone la semana en curso en
  la barra sin guardarla en sessionStorage. El resto de reportes mantiene su default.

Límite conocido: si alguien elige a mano exactamente la última semana cerrada,
el dashboard igual propone la semana en curso.

## Corte 3 — Franja de cosecha

- Se calcula con `services/cosecha_rendimiento.query_detalle` (el mismo de
  `/cosecha/detalle`), con las fechas de la semana y los filtros de empresa y
  contratista. Cada predio se consulta con su propio SQL.
- Por predio: capachos, personas, monto trato y piso (una vez por persona y día).
- Sin escaneos en el rango (o empresa sin cosecha, como Bonhomía) la franja no aparece.
- Estos CLP no se suman al Costo empresa ni llevan factores.
- Enlace a `/cosecha/detalle` con los mismos filtros y fechas.

## Pruebas

- `tests/test_203_dashboard_semana.py`: cálculo de la semana (viernes,
  martes, miércoles), comparación misma ventana, factores 145.000 / 150.000 /
  100.000, agrupación campo → contratista, franja de cosecha (piso una vez por
  persona y día, sin franja si no hay escaneos), redirecciones y menú.

## Mejoras pedidas en el hilo (10/12/2026)

- **Proyección al martes:** acumulado × (total semana cerrada anterior / misma ventana anterior). Sin semana anterior, promedio diario × 7. El martes es el total real.
- **Antes del cierre (retirado 17/12/2026):** el bloque de líneas que no entrarían al export Odoo se quitó a pedido del usuario mientras la conexión con BigQuery presenta errores.
- **Campo y contratista vs semana anterior:** variación contra la misma ventana de la semana cerrada anterior.
- **Cosecha:** capachos por persona y día, y precio del trato del último día con escaneos.
- **Calendario por contratista** (dentro de las 7 casillas de la semana de cierre en curso): un punto de color por contratista con tarjas registradas ese día, en cualquier estado. Alerta ⚠ cuando un contratista tuvo tarjas en alguno de los 3 días anteriores y no tiene ese día, y ese día es de trabajo del campo según la configuración de Alertas (`intranet.alerta` activo, campo activo y el día de la semana marcado). Un domingo apagado en Isla no genera alerta. Si la alerta global o el campo están apagados, no hay alertas de asistencia. Las alertas se apagan con un interruptor o se silencian por contratista; la preferencia queda en el navegador (localStorage `donar.dashboard.alertas`).
- **Semanas anteriores:** flechas ‹ › en el panel para ver semanas cerradas (miércoles a martes) sin tocar la barra global; "Volver a la semana en curso" regresa.
- **Faltan datos:** un día ya transcurrido sin ninguna tarja registrada (cualquier estado) se marca en su casilla.
- **Exportar PDF:** `GET /api/dashboard/semana/pdf` con los mismos parámetros; mismo contenido del panel (KPI, días, campo → contratista, cosecha).
- **Caché:** `/api/dashboard` y `/api/dashboard/semana` guardan la respuesta por fecha, empresa, contratista y día en America/Santiago. El caché sigue vigente mientras no cambian las escrituras de tarjas, cosecha, sensores y la configuración de alertas. Vive en cada proceso. El PDF usa el mismo caché de la semana. El navegador guarda el último payload en `sessionStorage` (`donar.dashboard.payload`) junto con el día de Santiago, lo pinta al volver y vuelve a pedir al servidor. Una respuesta atrasada de un filtro anterior no pisa los KPI del filtro actual. Si la revalidación falla, la pantalla avisa que se muestran los últimos valores guardados. Si hubo cambios, la pantalla se actualiza. La primera carga sigue consultando la base.
