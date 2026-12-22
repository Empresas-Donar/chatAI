# Caudal por tiempo de vuelta en la caseta de riego

> **Estado:** propuesta para revisión. Nada de esto está aplicado en la app ni en la planilla.

## Problema

En la App Riego (AppSheet), el registro **Caseta** guarda las presiones de los filtros, el *Valor inicial caudalímetro* (lectura del totalizador) y la intensidad de corriente. No guarda el caudal que entrega la bomba en ese momento. El regador no puede saber en terreno si la bomba rinde lo que debería.

## Propuesta

1. El regador cronometra **una vuelta de la aguja 0,1 del caudalímetro** y anota los segundos en un campo nuevo: **Tiempo vuelta 0,1 (s)**.
2. La app calcula **Caudal (m³/h) = 3600 / segundos**.
3. Compara ese caudal con el **caudal esperado de la bomba** del equipo (QR) escaneado, con una tolerancia (por defecto ±10 %).
4. Si el caudal se sale de la tolerancia, la app **alerta** en el mismo formulario, antes de guardar, y el registro queda marcado.

| Estado | Cuándo |
|---|---|
| `OK` | La desviación está dentro de la tolerancia |
| `BAJO` | El caudal está bajo lo esperado, fuera de la tolerancia (alerta) |
| `ALTO` | El caudal está sobre lo esperado, fuera de la tolerancia (alerta) |
| `SIN REFERENCIA` | El equipo no tiene caudal esperado cargado |

Ejemplo: bomba de 40 m³/h con tolerancia de 10 %.

| Vuelta | Caudal | Desviación | Estado |
|---|---|---|---|
| 90 s | 40,0 m³/h | 0 % | OK |
| 85 s | 42,4 m³/h | +5,9 % | OK |
| 120 s | 30,0 m³/h | −25 % | BAJO |
| 72 s | 50,0 m³/h | +25 % | ALTO |

**Confirmar la fórmula:** 3600 / t supone que una vuelta de la aguja 0,1 equivale a **1 m³** (diez marcas de 0,1 m³). Si en estos medidores una vuelta equivale a 0,1 m³, la fórmula es 360 / t.

## Fuente de datos

La app usa la planilla **BD-Riego** (Google Sheets), no PostgreSQL. Estado revisado el 18/12/2026:

- Hoja `Caseta de riego`, columnas A–L: `ID_medición`, `Fecha y hora`, `QR`, `Equipo`, `Sector regado`, tres presiones, `Valor inicial caudalímetro`, `Intensidad de la corriente`, `Usuario`, `Campo`.
- `Equipo` guarda el código QR de la caseta (`DONAR0498`, `DONAR0395`, `DONAR0244`, `DONAR0467`).
- `Equipos de riego` es el catálogo de válvulas por cuartel y cabezal. No es el equipo de la caseta y no tiene caudal.
- `Valores Teóricos` tiene los rangos de presión de válvulas y colas. Son rangos fijos; el caudal depende de cada bomba, por eso va en una hoja aparte.

## Cambios en la planilla BD-Riego

### Hoja nueva `Bombas caseta`

| Columna | Tipo AppSheet | Contenido |
|---|---|---|
| `Equipo` | Text, **key** | QR de la caseta, igual que `Caseta de riego`.`Equipo` |
| `Caudal esperado (m³/h)` | Decimal | Caudal nominal de la bomba (placa o diseño hidráulico) |
| `Tolerancia (%)` | Decimal | Por defecto 10 |

Una fila por cada equipo de caseta: DONAR0498, DONAR0395, DONAR0244 y DONAR0467. El encargado de riego entrega los caudales.

### Columnas nuevas en `Caseta de riego` (al final, M en adelante)

`Tiempo vuelta 0,1 (s)`, `Caudal (m³/h)`, `Caudal esperado (m³/h)`, `Tolerancia (%)`, `Desviación (%)`, `Estado caudal`.

Van como columnas reales para que el Reporte Riego y Looker las puedan leer.

## Cambios en AppSheet

Después de agregar las columnas: **Regenerate structure** de `Caseta de riego` y agregar la tabla `Bombas caseta`.

| Columna | Tipo | Configuración |
|---|---|---|
| `Tiempo vuelta 0,1 (s)` | Decimal | Editable. `Valid_If`: `OR(ISBLANK([_THIS]), [_THIS] > 0)`. Descripción: «Segundos que tarda una vuelta la aguja 0,1». Ubicarla después de `Valor inicial caudalímetro`. |
| `Caudal (m³/h)` | Decimal, 1 decimal | App formula: `IF(ISBLANK([Tiempo vuelta 0,1 (s)]), "", 3600.0 / [Tiempo vuelta 0,1 (s)])`. No editable. |
| `Caudal esperado (m³/h)` | Decimal | **Initial value**: `LOOKUP([Equipo], "Bombas caseta", "Equipo", "Caudal esperado (m³/h)")`. No editable, oculta en el formulario. |
| `Tolerancia (%)` | Decimal | **Initial value**: `LOOKUP([Equipo], "Bombas caseta", "Equipo", "Tolerancia (%)")`. No editable, oculta en el formulario. |
| `Desviación (%)` | Decimal, 1 decimal | App formula: `IF(OR(ISBLANK([Caudal (m³/h)]), ISBLANK([Caudal esperado (m³/h)])), "", ([Caudal (m³/h)] - [Caudal esperado (m³/h)]) / [Caudal esperado (m³/h)] * 100)` |
| `Estado caudal` | Text | App formula, abajo |

`Estado caudal`:

```
IFS(
  ISBLANK([Tiempo vuelta 0,1 (s)]), "",
  ISBLANK([Caudal esperado (m³/h)]), "SIN REFERENCIA",
  [Desviación (%)] < -[Tolerancia (%)], "BAJO",
  [Desviación (%)] > [Tolerancia (%)], "ALTO",
  TRUE, "OK"
)
```

Notas:

- **`3600.0`, no `3600`:** si los dos lados son enteros, AppSheet hace división entera (3600 / 85 = 42, no 42,35).
- El caudal esperado se congela con *Initial value*. Si después cambia la bomba o su caudal, los registros anteriores siguen comparados contra lo que había ese día.
- Las fórmulas corren en el celular, así que el caudal y el estado se ven **antes de sincronizar**, aunque no haya señal.

### Alerta

1. **En el formulario:** columna virtual `Aviso caudal`, tipo *Show* (Text). Contenido: `CONCATENATE("⚠ Caudal ", [Estado caudal], ": ", TEXT([Caudal (m³/h)]), " m³/h, esperado ", TEXT([Caudal esperado (m³/h)]), " m³/h. Revisa la bomba y avisa al encargado.")`. `Show_If`: `IN([Estado caudal], LIST("BAJO", "ALTO"))`. Ubicarla justo después de `Tiempo vuelta 0,1 (s)`.
2. **Regla de formato:** `Estado caudal` y `Caudal (m³/h)` en rojo cuando `IN([Estado caudal], LIST("BAJO", "ALTO"))`. Gris cuando es `SIN REFERENCIA`.
3. **Aviso al encargado (opcional):** Bot de AppSheet. Evento *Adds only* en `Caseta de riego` con condición `IN([Estado caudal], LIST("BAJO", "ALTO"))`. Tarea: correo al encargado de riego con equipo, campo, usuario, caudal medido y esperado.

## Capacitación

Agregar al Paso 6 de la guía *App Riego: guía de uso paso a paso*:

> Con un cronómetro, mide cuántos segundos tarda la aguja **0,1** del caudalímetro en dar una vuelta completa y anótalo en **Tiempo vuelta 0,1 (s)**. Si aparece el aviso rojo de caudal, revisa la bomba y avisa al encargado.

## Fuera de alcance

- Cambios en la plataforma web o en PostgreSQL: la App Riego no está migrada a PostgreSQL.
- Documentar estas columnas en el prompt del chat.
