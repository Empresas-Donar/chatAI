-- GUILLERMO GOMEZ RAMIREZ cosecha en Zúñiga desde el 30/11/2026.
-- Estaba cargado como Guillermo Gomez / GUILLERMO GÓMEZ. El catálogo de
-- tarjas solo lo tenía en KONTROLAG (id_campo 4), así que el desplegable
-- de ese predio no lo ofrecía. Se agrega la ficha de Zúñiga con la misma
-- jornada y los mismos porcentajes, enlazada al mismo maestro.

INSERT INTO appsheet.tarjas_contratistas (
  id_contratista,
  id_campo,
  nombre,
  tipo,
  valor_hora_extra,
  porcentaje_jornada,
  porcentaje_trato,
  valor_jornada,
  fijo_jornada,
  id_intranet_contratistas
)
SELECT
  'c3gomez1',
  3,
  nombre,
  tipo,
  valor_hora_extra,
  porcentaje_jornada,
  porcentaje_trato,
  valor_jornada,
  fijo_jornada,
  id_intranet_contratistas
FROM appsheet.tarjas_contratistas
WHERE id_contratista = '4a04bc44'
  AND NOT EXISTS (
    SELECT 1
    FROM appsheet.tarjas_contratistas z
    WHERE z.id_campo = 3
      AND z.id_intranet_contratistas = '87b23986'
  );
