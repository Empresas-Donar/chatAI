-- =============================================================================
-- DESPACHO: marca de envío a Odoo en Ingreso
--
-- BORRADOR: revisar antes de aplicar.
--
-- La acción agrupada "Enviar WhatsApp y Odoo" de AppSheet escribe NOW() en
-- esta columna y después abre WhatsApp. El bot de AppSheet se dispara cuando
-- el valor cambia y crea el Excel de importación a Odoo.
-- Después de aplicar: Data → Ingreso → Regenerate structure en AppSheet.
-- =============================================================================

ALTER TABLE appsheet.despacho_ingreso
    ADD COLUMN IF NOT EXISTS fecha_envio_odoo TIMESTAMP;
