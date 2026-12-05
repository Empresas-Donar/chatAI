-- Cada alerta tiene sus propios campos. La de tarjas se queda con las filas actuales.
-- Un campo nuevo de otra alerta no comparte días ni grupo con esta.

ALTER TABLE intranet.campos
    ADD COLUMN IF NOT EXISTS alerta_id TEXT;

UPDATE intranet.campos
SET alerta_id = 'alerta-tarjas-registro'
WHERE alerta_id IS NULL OR btrim(alerta_id) = '';

ALTER TABLE intranet.campos
    ALTER COLUMN alerta_id SET DEFAULT 'alerta-tarjas-registro';

ALTER TABLE intranet.campos
    ALTER COLUMN alerta_id SET NOT NULL;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'intranet.campos'::regclass
          AND contype = 'p'
          AND conname = 'campos_pkey'
    ) THEN
        ALTER TABLE intranet.campos DROP CONSTRAINT campos_pkey;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'intranet.campos'::regclass
          AND contype = 'p'
    ) THEN
        ALTER TABLE intranet.campos
            ADD CONSTRAINT intranet_campos_pkey PRIMARY KEY (alerta_id, id_campo);
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'intranet_campos_alerta_fk'
    ) THEN
        ALTER TABLE intranet.campos
            ADD CONSTRAINT intranet_campos_alerta_fk
            FOREIGN KEY (alerta_id) REFERENCES intranet.alerta (id);
    END IF;
END $$;
