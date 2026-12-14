-- =============================================================================
-- DESPACHO: producto y unidad de Odoo por calidad
--
-- BORRADOR: revisar antes de aplicar.
--
-- Los nombres de despacho_productos no coinciden con Odoo. Cada fila guarda
-- el id de product.product y el id de la unidad de medida de Odoo.
--   27045 "PIMENTON SUPERMERCADO "  → Units (1)
--   35804 "PIMENTON Mercado Interno" → Caja  (128), en uso desde dic-2026
-- Por confirmar: Mercado Interno puede seguir siendo 27044 (Units).
-- Solo se llenan filas vacías: un valor ya cargado a mano no se pisa.
-- La calidad se compara con el id de AppSheet (ADS124…). Si la columna
-- guarda el nombre, el UPDATE no toca filas: cargar los ids a mano.
-- =============================================================================

BEGIN;

ALTER TABLE appsheet.despacho_productos
    ADD COLUMN IF NOT EXISTS id_odoo_producto INTEGER,
    ADD COLUMN IF NOT EXISTS uom_odoo_id INTEGER;

UPDATE appsheet.despacho_productos
   SET id_odoo_producto = 27045,
       uom_odoo_id = 1
 WHERE calidad = 'ADS124'
   AND id_odoo_producto IS NULL;

UPDATE appsheet.despacho_productos
   SET id_odoo_producto = 35804,
       uom_odoo_id = 128
 WHERE calidad IN ('ADS125', 'ADS126', 'ADS127', 'ADS128')
   AND id_odoo_producto IS NULL;

COMMIT;
