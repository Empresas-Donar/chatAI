# Hora ponderada 9h: la media jornada de trato se lee como un pago de $38.000
# Path: specs/192-hora-ponderada-media-jornada/spec.md
date: 2026-12-03

Issue: https://github.com/Empresas-Donar/chatAI/issues/192

Aprobado el 2026-12-03: el trigger copia la hora de la tarja también al pago a trato, y las 22 filas de Herbi del 30/11 volvieron a 4,5 h. Los montos no se tocaron. La fórmula de la hora ponderada no cambia.

## What

Semana 25/11/2026–01/12/2026. PDF `reportes_2026-11-25_2026-12-01.pdf`. Contratista del PDF: AGRÍCOLA GERALDINA SAN MARTIN E.I.R.L, empresa TALAGANTE.

Carlos: el 30 en el reporte de 9 horas el promedio dice 38 mil; en el detalle nadie ganó más de 30; concluye que las horas de las tarjas no son las correctas.

Joaquín: así está tarjado, en la tarja sale 4,5. El error que encontró es Herbi: la tarja dice 4,5 (media jornada) y el reporte aprobado marca jornada completa. Él no puede corregirlo.

Remuneraciones: es un tema interno del reporte; el monto del contratista va a ser el mismo. Hay que actualizar el reporte antes de subirlo a Odoo.

Son dos cosas distintas.

1. **Dato, solo Herbi.** El 30/11, 22 filas de trato de CONTROL DE MALEZA MANUAL tienen `tarjas_supervisor.horas_trabajadas` = '4.5' y `tarjas_pagos.horas_trabajadas` = 9. El reporte lee la columna del pago. El monto no se recalculó: sigue siendo rendimiento × valor_trato.
2. **Reporte, que es lo que Carlos lee.** La celda de hora ponderada no es el pago del día. En Geraldina supervisor y pago ya coinciden en 4,5 h. La celda hace `total_trabajado / 4,5 × 9`, o sea el doble de lo cobrado en esa fila, y el resaltado de $30.000 se enciende. Nadie cobró $38.000.

Devolver las horas de Herbi a 4,5 no arregla el $38.000 de Geraldina. Lo replica: el CC 638 de Herbi pasaría a 21.280 / 4,5 × 9 = 42.560.

## Acceptance criteria

- [x] Quedan separadas la capa de datos (solo las 22 filas de trato de Herbi del 30/11) y la capa de reporte (qué significa la celda de 9 h).
- [x] El dato de Herbi quedó en `horas_trabajadas` = 4,5. No se tocaron `total_trabajado`, `total_contratista`, `total_pagar`, rendimiento ni `valor_trato`.
- [x] Esa corrección de horas no arregla el $38.000 de Geraldina: la proyección del CC 638 de Herbi pasa a 42.560.
- [x] La fórmula `total / horas × 9` no se cambió.
- [x] Las jornadas siguen siendo `COUNT(*)`.
- [x] El monto de la OC y del export Odoo no cambia por devolver las horas de Herbi.

## Cómo se calcula hoy

- `_hora_ponderada_9h` (`chatai/backend/controllers/tarjas_controller.py`) hace `round(total_trabajado / horas_trabajadas * 9)`. Devuelve vacío si las horas son 0 o nulas.
- `_query_hora_ponderada_rows` suma `total_trabajado` y `horas_trabajadas` de `appsheet.tarjas_pagos` por labor + CC + fecha. La celda no es el pago de una persona: es la proyección del grupo.
- Con 4,5 h, 9 / 4,5 = 2. La celda de esa fila es exactamente el doble de `total_trabajado`.
- Jornadas en el detalle operacional (`_query_detalle_rows`) y en la OC (`_purchase_order_lines`): `COUNT(*)` de filas, no horas/9. Una fila de 4,5 h cuenta como 1 jornada.
- Export Odoo (`costo_empresa_odoo_lines`): `qty` = jornadas (`COUNT`) y `price_unit` = costo empresa / jornadas. El total de la orden es `total_empresa(tipo_pago, total_trabajado)`: trato × 1,45, al día × 1,50. Nunca invertir. Fuente única: `chatai/backend/tarjas_empresa.py`. Las horas no entran en el monto.
- Umbral de resaltado: `HORA_PONDERADA_HIGHLIGHT_THRESHOLD = 30000`. El detalle contratista también marca en naranja un pago sobre $30.000. Son marcas distintas: una es la proyección a 9 h, la otra es el pago del día.

La fórmula está en el spec `specs/102-weighted-hourly-rate-9h` y tiene tests de paridad (`test_112_hora_ponderada_bulk_parity`). No se reescribe en este issue.

## Geraldina (el PDF, el $38.000)

CONTROL DE MALEZA MANUAL, trato, Aprobado, 30/11/2026. La tarja del supervisor y el pago tienen las mismas horas: 4,5. No es el desfase de Herbi.

Cinco personas, cada una con dos filas:

| CC | Rendimiento | valor_trato | total_trabajado | Horas | Proyección 9 h |
|---|---:|---:|---:|---:|---:|
| 633 | 950 | 20 | 19.000 | 4,5 | 19.000 / 4,5 × 9 = 38.000 |
| 638 | 720 | 11 | 7.920 | 4,5 | 7.920 / 4,5 × 9 = 15.840 |

Personas: Carla bejarano, CARLOS SALAZAR, ERIKA SANCHEZ, LERIANE MENDOZA, LORENA PARRA.

El detalle contratista suma las dos filas del día: 19.000 + 7.920 = 26.920. Nadie cobró 38.000 ni pasó de 30.000. El naranja del detalle no corresponde. El de la hora ponderada sí, porque 38.000 > 30.000, y eso es lo que Carlos está leyendo como si fuera un pago.

Las cinco filas del CC 633 son iguales, así que la celda del 30/11 también da 38.000: (5 × 19.000) / (5 × 4,5) × 9 = 95.000 / 22,5 × 9 = 38.000.

El 01/12 las mismas labores en CC 633 están a 9 h: 1.350 × 20 = 27.000, y la celda de 9 h coincide (27.000). Ahí la proyección y el pago de la fila son el mismo número.

Fila del PDF, CC 633: costo/hora $3.556, 8 jornadas, total trabajadores $176.000, costo empresa $255.200.

- Esas 8 jornadas son 5 medias (4,5 h el 30/11) + 3 completas (9 h el 01/12), contadas como 8 filas. `COUNT(*)`, no horas/9.
- Horas reales: 5 × 4,5 + 3 × 9 = 49,5.
- Total trabajadores: 5 × 19.000 + 3 × 27.000 = 176.000.
- Costo empresa trato: 176.000 × 1,45 = 255.200. Las horas no entran.
- Columna «Hora ponderada 9h» del PDF: 176.000 / 49,5 × 9 = 32.000. Mezcla el 30/11 y el 01/12. No es el 38.000 del día 30.

## Herbi (el error que Joaquín no puede corregir)

HERBI ML SPA, TALAGANTE, CONTROL DE MALEZA MANUAL, trato, Aprobado, 30/11/2026. 22 filas.

- `tarjas_supervisor.horas_trabajadas` = '4.5' (media jornada).
- `tarjas_pagos.horas_trabajadas` = 9. El reporte lee esta columna, así que la media jornada entra como jornada de 9 h.
- El monto no se recalculó. Sigue siendo trato por rendimiento.

| CC | Rendimiento | valor_trato | total_trabajado | Horas en el pago | Si las horas volvieran a 4,5 |
|---|---:|---:|---:|---:|---:|
| 638 | 1.064 | 20 | 21.280 | 9 | 21.280 / 4,5 × 9 = 42.560 |
| 632 | 675 | 11 | 7.425 | 9 | 7.425 / 4,5 × 9 = 14.850 |

Personas (cada una en los dos CC; 11 × 2 = 22 filas): CARLOS RODRIGUEZ, CLAUDIA JAICO, DIONILDA GUTIÉRREZ, FABIOLA VALLEJOS, JULIA MAYTA, LURDES GUTIÉRREZ CHAMBI, NICOL SEPULVEDA MICHEA, Noemí Sepúlveda, PAMELA SEPULVEDA MICHEA, ROXANA HERRERA, SARAI RODRIGUEZ.

Hoy, con 9 h en el pago, la celda de 9 h de cada CC coincide con el `total_trabajado` de esa fila (21.280 y 7.425). El detalle del día, sumando los dos CC, es 21.280 + 7.425 = 28.705, bajo $30.000. Corregir las horas enciende el mismo resaltado que Geraldina, en el CC 638, a 42.560.

También hay 4 filas de SERVICIOS AGRICOLAS ISLACOR LIMITDA, TALAGANTE, misma labor trato, supervisor y pago en 4,5, pago promedio ~15.113. Mismo patrón que Geraldina (las horas ya coinciden), no como Herbi. No se propone tocarlas.

Herbi al día de maleza el 01/12 sí está en 9 h en la tarja y en el pago (valor_jornada × 9). Eso no es el bug. No se toca.

## Context

- Semana de cierre miércoles–martes: 25/11/2026–01/12/2026. Empresa TALAGANTE.
- PDF: `/Users/bedomax/Downloads/reportes_2026-11-25_2026-12-01.pdf`.
- Diagnóstico ya verificado contra Postgres (`donar_prod`). No re-consultar si la base rechaza conexiones.
- Hora ponderada: `chatai/backend/controllers/tarjas_controller.py` (`_query_hora_ponderada_rows`, `_hora_ponderada_9h`, `HORA_PONDERADA_HIGHLIGHT_THRESHOLD`). Spec de la fórmula: `specs/102-weighted-hourly-rate-9h`. Paridad PDF: `specs/112-hora-ponderada-bulk-parity`, `chatai/tests/test_112_hora_ponderada_bulk_parity.py`.
- Jornadas y OC: `_query_detalle_rows` en el mismo controller; `_purchase_order_lines` y `costo_empresa_odoo_lines` en `chatai/backend/controllers/purchase_orders_controller.py`.
- Costo empresa: `chatai/backend/tarjas_empresa.py`. Trato × 1,45. Al día × 1,50. El total de Geraldina CC 633 ($255.200) ya cuadra con 176.000 × 1,45.
- El working tree de `main` está sucio. Este spec se escribe en la rama actual. No hay checkout ni pull.

## Decisions

Propuesta, todavía no implementada. No se elige cambiar la fórmula ni los montos. Hay que esperar a que el usuario apruebe.

### Capa 1 — dato, solo Herbi

Si se aprueba: devolver `tarjas_pagos.horas_trabajadas` de 9 a 4,5 en las 22 filas de trato del 30/11/2026, HERBI ML SPA, TALAGANTE, CONTROL DE MALEZA MANUAL, Aprobado, las 11 personas de arriba, CC 638 y CC 632.

No tocar `total_trabajado`, `total_contratista`, `total_pagar`, rendimiento ni `valor_trato`. El costo empresa no cambia. La OC no cambia de monto. El export Odoo no cambia de plata.

Esto alinea el pago con la tarja del supervisor, que es el error que Joaquín no puede corregir desde la app. No arregla el $38.000 de Geraldina. Lo replica: CC 638 pasa de mostrar 21.280 (porque hoy las horas dicen 9) a mostrar 42.560. Hay que decirlo antes de correr el UPDATE, no después.

No entra en esta capa:

- Geraldina. Supervisor y pago ya están en 4,5.
- Islacor. Las 4 filas ya están en 4,5 en supervisor y pago.
- Herbi al día del 01/12. Tarja y pago ya están en 9 h (valor_jornada × 9).

El UPDATE no se escribe ni se corre en este paso.

### Capa 2 — reporte, pregunta abierta

La celda de 9 h no es el pago del día. En Geraldina el pago del día por persona es 26.920 (19.000 + 7.920). La celda del CC 633 el 30/11 es 38.000 porque extrapola 4,5 h a 9 h. El detalle contratista suma los dos CC y por eso no muestra 38.000 ni pasa de 30.000. Antes de Odoo el monto de la orden ya está bien: no usa las horas.

La fórmula `total / horas × 9` está especificada y testeada. Este spec no la cambia. El usuario elige una de estas dos:

| Opción | Qué significa el $38.000 | Qué se haría |
|---|---|---|
| A. Seguir proyectando | Es correcto como proyección. No es un pago. 19.000 en 4,5 h, llevado a 9 h, es 38.000. | No cambiar la fórmula. Explicar la celda y no tratar el resaltado de $30.000 como «alguien cobró más de 30». El umbral compara la proyección, no el pago del día. |
| B. No extrapolar la media jornada | Una fila de 4,5 h no debería mostrarse como el doble. | Cambiar la fórmula. Eso es otro cambio, con tests de `specs/102` y `specs/112`, y no se diseña aquí. |

Recomendación: no cambiar la fórmula ni los montos hasta que el usuario apruebe. La opción A deja el reporte como está definido y explica el número que Carlos vio. La opción B es un cambio de especificación, no una corrección de un cálculo mal hecho.

### Opción rechazada — jornadas = horas/9

`COUNT(*)` cuenta cada fila de 4,5 h como 1 jornada. En Geraldina CC 633 el PDF dice 8 jornadas = 5 medias + 3 completas. Si las jornadas pasaran a horas/9, esas 49,5 h serían 5,5 jornadas. La cantidad que sube a Odoo cambiaría (`qty` del Excel) aunque el total de plata siguiera cuadrando, porque `price_unit` es costo empresa / jornadas. Remuneraciones dijo que el monto del contratista queda igual y que hay que actualizar el reporte antes de Odoo. La cantidad de jornadas sí entraría al Excel. No se propone este cambio.

## Implemented

- `sql/tarjas/44_sync_horas_supervisor_trato.sql` — `sync_supervisor_hours_to_pagos` copia la hora al pago a trato aunque no coincida con la hora anterior. Al día sigue con el filtro de la hora anterior o del ×10. El mismo script deja las 22 filas de Herbi del 30/11/2026 en 4,5 h. Quedaron en 99 h en total, $315.755 de pago y $142.087 de comisión, igual que antes.
- `sql/tarjas/45_sync_horas_trato_al_nacer.sql` — la hora del trato se copia también al nacer el pago, el vínculo o la tarja. Al día no se toca al nacer.
- `chatai/tests/test_167_sync_horas_supervisor.py` — el pago a trato en 9 h pasa a la hora de la tarja, al editarla y al nacer, y no mueve `total_trabajado` ni `total_contratista`.

## Tests

10 passed, 0 failed en `tests/test_167_sync_horas_supervisor.py`.

## Manual QA

1. En Herbi / Talagante / 30/11/2026, control de maleza manual a trato: las 22 filas quedan en 4,5 h. El pago sigue en $315.755 y la comisión en $142.087.
2. Volver a generar el reporte antes de Odoo. El total de la orden no cambia. La hora ponderada del CC 638 el 30/11 pasa a unos $42.560: es la proyección, no un pago nuevo.
3. Una tarja a trato nueva en 4,5 h no debe quedar en 9 h en el pago, ni al insertar el pago, ni al crear el vínculo, ni al crear la tarja.
