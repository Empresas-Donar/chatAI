# Guillermo Gomez: ficha de tarjas solo en KONTROLAG y nombre incompleto
# Path: specs/195-gomez-ficha-zuniga/spec.md
date: 2026-12-03

Issue: https://github.com/Empresas-Donar/chatAI/issues/195

El SQL ya está aplicado en la base. Este PR solo versiona los scripts. No se vuelve a ejecutar.

## What

El contratista de cosecha en Zúñiga, desde el 30/11/2026, cuadrillas 24, 25, 26 y 27, estaba cargado como «Guillermo Gomez» / «GUILLERMO GÓMEZ». El nombre correcto es GUILLERMO GOMEZ RAMIREZ.

No tiene filas en `appsheet.tarjas_pagos`. El catálogo `appsheet.tarjas_contratistas` se filtra por `id_campo` en la app de tarjas, y la ficha solo existía en KONTROLAG (`id_campo` 4, `id_contratista` `4a04bc44`). Por eso el selector de tarjas de Zúñiga no lo ofrecía.

El desplegable de la barra (`/api/tarjas/general/filters` → `bar_options_for_period`) lista a quien tiene tarjas o cosecha en el período. Con empresa Zúñiga o Todas ya salía como Guillermo Gomez por los escaneos. No sale con empresa KONTROLAG, Isla o Talagante. La cosecha muestra el nombre de `cosecha_zuniga_contratistas` / `escaneo`.

Ids:

- `intranet.contratistas.id_intranet` = `87b23986`
- tarjas KONTROLAG (`id_campo` 4): `id_contratista` `4a04bc44`, ya existía
- tarjas Zúñiga (`id_campo` 3): `id_contratista` `c3gomez1`, se insertó porque el catálogo de tarjas solo lo tenía en KONTROLAG
- cosecha Zúñiga: `id_contratista` `f2bf6c58`

Tarifa copiada de la ficha existente: jornada 18000, al día 50,00 %, trato 45,00 %, hora extra 3400, fijo jornada 0, tipo Operacional.

## Acceptance

- [x] Existe la ficha de tarjas de Zúñiga `c3gomez1` (`id_campo` 3), copiada de `4a04bc44` y enlazada al maestro `87b23986`.
- [x] El maestro, las dos fichas de tarjas y `cosecha_zuniga_contratistas` quedaron en GUILLERMO GOMEZ RAMIREZ.
- [x] Los 7175 escaneos de `id_contratista` `f2bf6c58` quedaron con ese contratista.
- [x] `bar_options_for_period(2026-11-25, 2026-12-08, ZUÑIGA)` devuelve GUILLERMO GOMEZ RAMIREZ.
- [x] `filter_options` de cosecha para el mismo rango y ZUÑIGA también.
- [x] No se tocó `appsheet.tarjas_pagos`.

## Context

- Contratista de cosecha en Zúñiga desde el 30/11/2026. Cuadrillas 24, 25, 26 y 27.
- Barra: `bar_options_for_period` en `chatai/backend/controllers/tarjas_controller.py`, expuesta por `/api/tarjas/general/filters`. Lista quien tiene tarjas o cosecha en el período.
- Con empresa Zúñiga o Todas el nombre corto ya salía por los escaneos. Con KONTROLAG, Isla o Talagante no sale.
- La cosecha lee `cosecha_zuniga_contratistas.contratistas` y el texto `contratista` copiado en `cosecha_zuniga_escaneo`.
- `appsheet.tarjas_contratistas` se filtra por `id_campo`. Sin la ficha de Zúñiga, el selector de tarjas de ese predio no lo ofrecía.
- Scripts: `sql/tarjas/47_contratista_guillermo_gomez_zuniga.sql` y `sql/tarjas/48_rename_guillermo_gomez_ramirez.sql`.
- El SQL ya corrió contra la base. El PR no lo reejecuta.

## Decisions

Se registra una ficha nueva de tarjas en Zúñiga en vez de reutilizar la de KONTROLAG. El catálogo de tarjas se filtra por `id_campo`: la ficha `4a04bc44` es de KONTROLAG (`id_campo` 4) y el selector de Zúñiga (`id_campo` 3) no la muestra. `c3gomez1` copia jornada, porcentajes, hora extra, fijo y tipo de esa ficha, y queda enlazada al mismo maestro (`87b23986`). No hace falta una fila en `tarjas_pagos` para que el predio lo ofrezca.

Se renombra también el texto de los escaneos, no solo el catálogo. El capacho se enlaza por `id_contratista` `f2bf6c58`, pero cada fila guarda el nombre en `contratista`. Si el catálogo dice GUILLERMO GOMEZ RAMIREZ y el escaneo sigue en Guillermo Gomez, el selector y el detalle parten a la misma persona. El UPDATE de escaneos queda acotado a ese id y a las variantes Guillermo Gomez / GUILLERMO GOMEZ RAMIREZ.

No se toca `tarjas_pagos`: este contratista no tiene pagos de tarjas. La cosecha no usa los factores de `tarjas_empresa.py`.

## Implemented

- `sql/tarjas/47_contratista_guillermo_gomez_zuniga.sql` — inserta la ficha de Zúñiga `c3gomez1` copiando la de `4a04bc44`. Idempotente con `NOT EXISTS` por `id_campo` 3 y maestro `87b23986`. Ya ejecutado.
- `sql/tarjas/48_rename_guillermo_gomez_ramirez.sql` — deja en GUILLERMO GOMEZ RAMIREZ el maestro, las fichas de tarjas de ese maestro, el catálogo de cosecha `f2bf6c58` y el texto de sus escaneos. Ya ejecutado.

## Tests

No hay test nuevo. La verificación fue la consulta de los selectores, ya corrida contra la base:

- intranet, las dos fichas de tarjas y `cosecha_zuniga_contratistas` en GUILLERMO GOMEZ RAMIREZ
- 7175 escaneos de `f2bf6c58` con ese contratista
- `bar_options_for_period(2026-11-25, 2026-12-08, ZUÑIGA)` devuelve GUILLERMO GOMEZ RAMIREZ
- `filter_options` de cosecha para el mismo rango y ZUÑIGA también

Aislamiento entre predios: el nombre no se ofrece con empresa KONTROLAG, Isla o Talagante. La ficha nueva es solo `id_campo` 3.

## Manual QA

1. Recargar la barra. Empresa Zúñiga. Fechas que incluyan desde el 30/11/2026 (por ejemplo 25/11/2026–08/12/2026).
2. En tarjas, el contratista debe decir GUILLERMO GOMEZ RAMIREZ.
3. En cosecha, el mismo rango y Zúñiga, el contratista debe decir GUILLERMO GOMEZ RAMIREZ.
