-- Template del WhatsApp de la alerta de tarjas.
-- {fecha} es ayer en DD/MM/YYYY. {campo} es el nombre de tarjas_campo.
-- No pisa un texto que el usuario ya haya guardado.

ALTER TABLE intranet.alerta
    ADD COLUMN IF NOT EXISTS mensaje TEXT;

UPDATE intranet.alerta
SET mensaje = 'Alerta tarjas registro. Ayer {fecha} no hay tarjas registradas en {campo}. Por favor registrar la tarja.'
WHERE id = 'alerta-tarjas-registro'
  AND (mensaje IS NULL OR btrim(mensaje) = '');

ALTER TABLE intranet.alerta
    ALTER COLUMN mensaje SET DEFAULT 'Alerta tarjas registro. Ayer {fecha} no hay tarjas registradas en {campo}. Por favor registrar la tarja.';

ALTER TABLE intranet.alerta
    ALTER COLUMN mensaje SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'intranet_alerta_mensaje_chk'
    ) THEN
        ALTER TABLE intranet.alerta
            ADD CONSTRAINT intranet_alerta_mensaje_chk
            CHECK (btrim(mensaje) <> '');
    END IF;
END $$;
