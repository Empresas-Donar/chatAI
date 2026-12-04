-- Alerta de tarjas sin registro, por campo.
-- intranet.campos se une a appsheet.tarjas_campo por el mismo id.
-- No copia el nombre: la pantalla y el job leen appsheet.tarjas_campo.
-- No agrega columnas a tarjas_campo (un CSV de AppSheet las puede borrar).
-- La semilla no pisa una edición posterior (ON CONFLICT DO NOTHING).
-- El grupo de Kontrolag se usa por id. El nombre guardado trae un espacio
-- final y no se compara en el envío.
-- intranet.alerta_envio no reutiliza proceso_estado: ese motivo es solo
-- de calidad de cosecha. Cada revisión inserta. No se actualiza la fila anterior.

CREATE SCHEMA IF NOT EXISTS intranet;

CREATE TABLE IF NOT EXISTS intranet.campos (
    id_campo TEXT PRIMARY KEY,
    id_grupo_whapi TEXT,
    nombre_grupo TEXT,
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    lunes BOOLEAN NOT NULL DEFAULT TRUE,
    martes BOOLEAN NOT NULL DEFAULT TRUE,
    miercoles BOOLEAN NOT NULL DEFAULT TRUE,
    jueves BOOLEAN NOT NULL DEFAULT TRUE,
    viernes BOOLEAN NOT NULL DEFAULT TRUE,
    sabado BOOLEAN NOT NULL DEFAULT TRUE,
    domingo BOOLEAN NOT NULL DEFAULT TRUE
);

COMMENT ON TABLE intranet.campos IS
    'Días de trabajo y grupo de WhatsApp por campo. El nombre sale de appsheet.tarjas_campo.';

-- After 08 the key is (alerta_id, id_campo). This seed runs on every start,
-- before and after that change, and never overwrites an edit.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'intranet'
          AND table_name = 'campos'
          AND column_name = 'alerta_id'
    ) THEN
        INSERT INTO intranet.campos (
            alerta_id, id_campo, id_grupo_whapi, nombre_grupo, activo,
            lunes, martes, miercoles, jueves, viernes, sabado, domingo
        ) VALUES
            ('alerta-tarjas-registro', '1', '120363191644275295@g.us', 'Tarjas Talagante', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE),
            ('alerta-tarjas-registro', '2', '120363211224471586@g.us', 'Tarjas Isla de Maipo', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE),
            ('alerta-tarjas-registro', '3', '120363215306582641@g.us', 'Tarjas Zuñiga', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE),
            ('alerta-tarjas-registro', '4', '120363319703806647@g.us', 'Tarjas Kontrolag ', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, FALSE, FALSE)
        ON CONFLICT (alerta_id, id_campo) DO NOTHING;
    ELSE
        INSERT INTO intranet.campos (
            id_campo, id_grupo_whapi, nombre_grupo, activo,
            lunes, martes, miercoles, jueves, viernes, sabado, domingo
        ) VALUES
            ('1', '120363191644275295@g.us', 'Tarjas Talagante', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE),
            ('2', '120363211224471586@g.us', 'Tarjas Isla de Maipo', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE),
            ('3', '120363215306582641@g.us', 'Tarjas Zuñiga', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, TRUE, TRUE),
            ('4', '120363319703806647@g.us', 'Tarjas Kontrolag ', TRUE,
             TRUE, TRUE, TRUE, TRUE, TRUE, FALSE, FALSE)
        ON CONFLICT (id_campo) DO NOTHING;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS intranet.alerta (
    id TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    hora TIME NOT NULL DEFAULT '08:00',
    grupo_prueba_id TEXT NOT NULL,
    grupo_prueba_nombre TEXT NOT NULL,
    mensaje TEXT NOT NULL DEFAULT 'Alerta tarjas registro. Ayer {fecha} no hay tarjas registradas en {campo}. Por favor registrar la tarja.',
    CONSTRAINT intranet_alerta_id_chk CHECK (btrim(id) <> ''),
    CONSTRAINT intranet_alerta_nombre_chk CHECK (btrim(nombre) <> ''),
    CONSTRAINT intranet_alerta_mensaje_chk CHECK (btrim(mensaje) <> '')
);

COMMENT ON TABLE intranet.alerta IS
    'Proceso de alerta. La hora queda registrada; el scheduler es fijo a las 08:00.';

INSERT INTO intranet.alerta (
    id, nombre, activo, hora, grupo_prueba_id, grupo_prueba_nombre
) VALUES (
    'alerta-tarjas-registro',
    'Alerta tarjas registro',
    TRUE,
    '08:00',
    '120363430827455202@g.us',
    'Alerta Fallos Automatizacion'
)
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS intranet.alerta_envio (
    id TEXT PRIMARY KEY,
    alerta_id TEXT NOT NULL REFERENCES intranet.alerta (id),
    id_campo TEXT NOT NULL,
    fecha_revisada DATE NOT NULL,
    enviado BOOLEAN NOT NULL,
    motivo TEXT NOT NULL,
    id_grupo_whapi TEXT,
    mensaje TEXT,
    -- Hora de pared de America/Santiago, sin zona. No es UTC.
    revisado_en TIMESTAMP NOT NULL,
    enviado_en TIMESTAMP,
    CONSTRAINT intranet_alerta_envio_motivo_chk
        CHECK (motivo IN (
            'con_registro', 'enviado', 'sin_grupo', 'dia_apagado', 'prueba', 'error'
        )),
    CONSTRAINT intranet_alerta_envio_envio_chk
        CHECK (
            (enviado AND motivo IN ('enviado', 'prueba') AND enviado_en IS NOT NULL)
            OR (NOT enviado AND motivo IN (
                'con_registro', 'sin_grupo', 'dia_apagado', 'error'
            ) AND enviado_en IS NULL)
        )
);

CREATE INDEX IF NOT EXISTS ix_intranet_alerta_envio_alerta
    ON intranet.alerta_envio (alerta_id, revisado_en DESC);

CREATE INDEX IF NOT EXISTS ix_intranet_alerta_envio_ya_enviado
    ON intranet.alerta_envio (alerta_id, id_campo, fecha_revisada)
    WHERE enviado;

COMMENT ON TABLE intranet.alerta_envio IS
    'Historial de la alerta de tarjas. Una fila por campo y corrida. No se actualiza.';
