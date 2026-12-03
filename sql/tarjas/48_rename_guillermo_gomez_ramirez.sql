-- El contratista cargado como Guillermo Gomez / GUILLERMO GÓMEZ
-- se llama GUILLERMO GOMEZ RAMIREZ. El maestro, las fichas de tarjas
-- y el nombre guardado en la cosecha de Zúñiga quedan con ese texto.
-- Los escaneos se enlazan por id; el nombre copiado en cada capacho
-- se actualiza para que el selector y el detalle no partan la misma persona.

UPDATE intranet.contratistas
SET nombre = 'GUILLERMO GOMEZ RAMIREZ',
    updated_at = NOW()
WHERE id_intranet = '87b23986'
  AND lower(unaccent(btrim(nombre))) IN ('guillermo gomez', 'guillermo gomez ramirez');

UPDATE appsheet.tarjas_contratistas
SET nombre = 'GUILLERMO GOMEZ RAMIREZ'
WHERE id_intranet_contratistas = '87b23986'
  AND lower(unaccent(btrim(nombre))) IN ('guillermo gomez', 'guillermo gomez ramirez');

UPDATE appsheet.cosecha_zuniga_contratistas
SET contratistas = 'GUILLERMO GOMEZ RAMIREZ'
WHERE id_contratista = 'f2bf6c58'
  AND lower(unaccent(btrim(contratistas))) IN ('guillermo gomez', 'guillermo gomez ramirez');

UPDATE appsheet.cosecha_zuniga_escaneo
SET contratista = 'GUILLERMO GOMEZ RAMIREZ'
WHERE id_contratista = 'f2bf6c58'
  AND lower(unaccent(btrim(contratista))) IN ('guillermo gomez', 'guillermo gomez ramirez');
