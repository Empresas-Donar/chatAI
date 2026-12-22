-- Reporte diario de labores por contratista (clon de Labores de Contratistas
-- Isla de Maipo, Looker Studio), para todos los campos.
-- Lee appsheet.tarjas_pagos. No agrega columnas a tablas de AppSheet.
-- La semilla no pisa hora, mensaje ni el interruptor (ON CONFLICT DO NOTHING).
-- Parte apagada: se enciende en Alertas después de una prueba.
-- Los grupos y los días de trabajo son los de alerta-tarjas-registro en
-- intranet.campos. Este reporte no copia esas filas.

INSERT INTO intranet.alerta (
    id, nombre, activo, hora, grupo_prueba_id, grupo_prueba_nombre, mensaje
) VALUES (
    'alerta-labores-diario',
    'Labores de ayer por contratista',
    FALSE,
    '11:30',
    '120363430827455202@g.us',
    'Alerta Fallos Automatizacion',
    'Buenos días, labores de ayer {fecha} en {campo} por contratista:'
)
ON CONFLICT (id) DO NOTHING;

-- Una fila por contratista y envío. El texto del grupo queda con contratista NULL.
-- dia_apagado y sin_grupo también van con contratista NULL.
CREATE TABLE IF NOT EXISTS intranet.labores_envio (
    id TEXT PRIMARY KEY,
    alerta_id TEXT NOT NULL REFERENCES intranet.alerta (id),
    id_campo TEXT NOT NULL,
    fecha DATE NOT NULL,
    contratista TEXT,
    motivo TEXT NOT NULL,
    id_grupo_whapi TEXT,
    mensaje TEXT,
    -- Hora de pared de America/Santiago, sin zona. No es UTC.
    revisado_en TIMESTAMP NOT NULL,
    enviado_en TIMESTAMP,
    CONSTRAINT intranet_labores_envio_motivo_chk CHECK (
        motivo IN ('encabezado', 'pdf', 'aviso', 'prueba', 'sin_grupo', 'dia_apagado', 'error')
    ),
    CONSTRAINT intranet_labores_envio_envio_chk CHECK (
        (
            motivo IN ('encabezado', 'pdf', 'aviso', 'prueba')
            AND enviado_en IS NOT NULL
        )
        OR (
            motivo IN ('sin_grupo', 'dia_apagado', 'error')
            AND enviado_en IS NULL
        )
    )
);

CREATE INDEX IF NOT EXISTS ix_intranet_labores_envio_alerta
    ON intranet.labores_envio (alerta_id, revisado_en DESC);

-- Un envío real por campo, día y contratista. Una prueba puede repetirse.
CREATE UNIQUE INDEX IF NOT EXISTS ux_intranet_labores_envio_contratista
    ON intranet.labores_envio (alerta_id, id_campo, fecha, contratista)
    WHERE motivo IN ('pdf', 'aviso');

-- Un solo texto de encabezado por campo y día.
CREATE UNIQUE INDEX IF NOT EXISTS ux_intranet_labores_envio_encabezado
    ON intranet.labores_envio (alerta_id, id_campo, fecha)
    WHERE motivo = 'encabezado';

COMMENT ON TABLE intranet.labores_envio IS
    'Historial del reporte diario de labores por contratista. Cada envío inserta; no se actualiza.';
