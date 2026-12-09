-- Reporte semanal de detalle operacional por contratista.
-- El id es alerta-reporte-contratistas. El job de las 08:00 no lo recorre.
-- La semilla no pisa hora, fechas ni mensaje (ON CONFLICT DO NOTHING).
-- No agrega columnas a tablas de AppSheet.

INSERT INTO intranet.alerta (
    id, nombre, activo, hora, grupo_prueba_id, grupo_prueba_nombre, mensaje
) VALUES (
    'alerta-reporte-contratistas',
    'Reporte semanal por contratista',
    TRUE,
    '11:30',
    '120363430827455202@g.us',
    'Alerta Fallos Automatizacion',
    'Buenos días, por favor revisar las tarjas enviamos por contratistas de {campo}:'
)
ON CONFLICT (id) DO NOTHING;

ALTER TABLE intranet.alerta
    ADD COLUMN IF NOT EXISTS fecha_inicio DATE;

ALTER TABLE intranet.alerta
    ADD COLUMN IF NOT EXISTS fecha_termino DATE;

COMMENT ON COLUMN intranet.alerta.fecha_inicio IS
    'Inicio calculado de la semana que se enviará. No se escribe a mano.';

COMMENT ON COLUMN intranet.alerta.fecha_termino IS
    'Término calculado de la semana que se enviará. No incluye el día de envío.';

ALTER TABLE intranet.alerta
    ADD COLUMN IF NOT EXISTS dia_envio SMALLINT DEFAULT 2;

ALTER TABLE intranet.alerta
    ADD COLUMN IF NOT EXISTS dias_antes INTEGER DEFAULT 7;

COMMENT ON COLUMN intranet.alerta.dia_envio IS
    'Día de envío. 0 es lunes y 2 es miércoles.';

COMMENT ON COLUMN intranet.alerta.dias_antes IS
    'Días de tarjas anteriores al envío. El día de envío no entra.';

CREATE TABLE IF NOT EXISTS intranet.reporte_envio (
    id TEXT PRIMARY KEY,
    alerta_id TEXT NOT NULL REFERENCES intranet.alerta (id),
    id_campo TEXT NOT NULL,
    fecha_inicio DATE NOT NULL,
    fecha_termino DATE NOT NULL,
    enviado BOOLEAN NOT NULL,
    motivo TEXT NOT NULL,
    id_grupo_whapi TEXT,
    mensaje TEXT,
    contratistas TEXT,
    revisado_en TIMESTAMP NOT NULL,
    enviado_en TIMESTAMP,
    CONSTRAINT intranet_reporte_envio_motivo_chk CHECK (
        motivo IN ('enviado', 'prueba', 'sin_grupo', 'sin_filas', 'error')
    ),
    CONSTRAINT intranet_reporte_envio_envio_chk CHECK (
        (
            enviado
            AND motivo IN ('enviado', 'prueba')
            AND enviado_en IS NOT NULL
        )
        OR (
            NOT enviado
            AND motivo IN ('sin_grupo', 'sin_filas', 'error')
            AND enviado_en IS NULL
        )
    )
);

CREATE INDEX IF NOT EXISTS ix_intranet_reporte_envio_alerta
    ON intranet.reporte_envio (alerta_id, revisado_en DESC);

CREATE INDEX IF NOT EXISTS ix_intranet_reporte_envio_semana
    ON intranet.reporte_envio (alerta_id, id_campo, fecha_inicio, fecha_termino);

COMMENT ON TABLE intranet.reporte_envio IS
    'Historial del reporte semanal por contratista. No es la alerta de las 08:00.';

CREATE TABLE IF NOT EXISTS intranet.reporte_huella (
    id TEXT PRIMARY KEY,
    alerta_id TEXT NOT NULL REFERENCES intranet.alerta (id),
    id_campo TEXT NOT NULL,
    contratista TEXT NOT NULL,
    fecha_inicio DATE NOT NULL,
    fecha_termino DATE NOT NULL,
    huella TEXT NOT NULL,
    enviado_en TIMESTAMP NOT NULL,
    CONSTRAINT reporte_huella_semana_uk UNIQUE (
        alerta_id, id_campo, contratista, fecha_inicio, fecha_termino
    )
);

COMMENT ON TABLE intranet.reporte_huella IS
    'Huella del último PDF enviado a los grupos, por contratista y semana.';
