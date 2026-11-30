-- id_maquina es la key de AppSheet y estaba repetido entre filas.
-- Las tarjas guardan el texto maquina, no el id, así que se puede
-- renombrar el id de las copias sin tocar los pagos.
-- tarjas_conductor_campo se llena con los predios donde cada conductor
-- ya trabajó como tractorista.

BEGIN;

DELETE FROM appsheet.tarjas_maquina AS sobra
WHERE btrim(coalesce(sobra.campo, '')) = ''
  AND COALESCE(sobra.habilitado, FALSE) = FALSE
  AND EXISTS (
        SELECT 1
          FROM appsheet.tarjas_maquina AS real
         WHERE real.ctid <> sobra.ctid
           AND upper(btrim(real.maquina)) = upper(btrim(sobra.maquina))
           AND btrim(coalesce(real.campo, '')) <> ''
      );

UPDATE appsheet.tarjas_maquina AS m
   SET id_maquina = n.nuevo
  FROM (
        SELECT ctid,
               substr(
                 md5(id_maquina || '|' || coalesce(maquina, '') || '|'
                     || coalesce(campo, '') || '|' || coalesce(patente, '')),
                 1, 16
               ) AS nuevo,
               row_number() OVER (
                 PARTITION BY id_maquina
                 ORDER BY habilitado DESC, maquina, campo NULLS LAST
               ) AS n
          FROM appsheet.tarjas_maquina
       ) AS n
 WHERE m.ctid = n.ctid
   AND n.n > 1;

ALTER TABLE appsheet.tarjas_maquina
    ALTER COLUMN id_maquina SET NOT NULL;

ALTER TABLE appsheet.tarjas_maquina
    DROP CONSTRAINT IF EXISTS tarjas_maquina_pkey;

ALTER TABLE appsheet.tarjas_maquina
    ADD CONSTRAINT tarjas_maquina_pkey PRIMARY KEY (id_maquina);

INSERT INTO appsheet.tarjas_conductor_campo (trabajador, id_campo)
SELECT DISTINCT btrim(p.trabajador), c.id_campo::text
  FROM appsheet.tarjas_pagos p
  JOIN appsheet.tarjas_campo c
    ON upper(btrim(c.nombre)) = upper(btrim(p.nombre_campo))
 WHERE lower(btrim(coalesce(p.tipo_pago, ''))) = 'tractorista'
   AND btrim(coalesce(p.trabajador, '')) <> ''
ON CONFLICT DO NOTHING;

COMMIT;
