-- Historial de liquidaciones de tarjas.
-- El período es la liquidación de la semana. Cada contratista avanza de
-- borrador a pendiente, enviado, aprobado por el jefe de campo y después
-- aprobado por el jefe general.
-- No agrega columnas a tablas de AppSheet.

CREATE SCHEMA IF NOT EXISTS intranet;

CREATE TABLE IF NOT EXISTS intranet.liquidacion (
    id TEXT PRIMARY KEY,
    tipo TEXT NOT NULL,
    fecha_inicio DATE NOT NULL,
    fecha_termino DATE NOT NULL,
    creado_en TIMESTAMP NOT NULL,
    creado_por TEXT NOT NULL,
    CONSTRAINT intranet_liquidacion_tipo_chk CHECK (tipo IN ('tarjas', 'tractorista')),
    CONSTRAINT intranet_liquidacion_periodo_uk UNIQUE (tipo, fecha_inicio, fecha_termino),
    CONSTRAINT intranet_liquidacion_fechas_chk CHECK (fecha_inicio <= fecha_termino)
);

CREATE INDEX IF NOT EXISTS ix_intranet_liquidacion_periodo
    ON intranet.liquidacion (fecha_termino DESC, fecha_inicio DESC);

COMMENT ON TABLE intranet.liquidacion IS
    'Una liquidación por semana o mes. El historial muestra un período por línea.';

CREATE TABLE IF NOT EXISTS intranet.liquidacion_contratista (
    id TEXT PRIMARY KEY,
    liquidacion_id TEXT NOT NULL REFERENCES intranet.liquidacion (id) ON DELETE CASCADE,
    id_campo TEXT NOT NULL,
    empresa TEXT NOT NULL,
    contratista TEXT NOT NULL,
    filas INTEGER NOT NULL,
    filas_aprobadas INTEGER NOT NULL,
    estado TEXT NOT NULL,
    enviado_en TIMESTAMP,
    aprobado_campo_en TIMESTAMP,
    aprobado_campo_por TEXT,
    aprobado_en TIMESTAMP,
    aprobado_por TEXT,
    CONSTRAINT intranet_liquidacion_contratista_estado_chk CHECK (
        estado IN ('borrador', 'pendiente', 'enviado', 'aprobado_campo', 'aprobado')
    ),
    CONSTRAINT intranet_liquidacion_contratista_filas_chk CHECK (
        filas >= 0 AND filas_aprobadas >= 0 AND filas_aprobadas <= filas
    ),
    CONSTRAINT intranet_liquidacion_contratista_uk UNIQUE (
        liquidacion_id, id_campo, contratista
    )
);

CREATE INDEX IF NOT EXISTS ix_intranet_liquidacion_contratista_liq
    ON intranet.liquidacion_contratista (liquidacion_id, empresa, contratista);

COMMENT ON TABLE intranet.liquidacion_contratista IS
    'Avance de un contratista en la liquidación. Primero aprueba el jefe de campo y después el jefe general.';

ALTER TABLE intranet.liquidacion DROP CONSTRAINT IF EXISTS intranet_liquidacion_tipo_chk;
ALTER TABLE intranet.liquidacion
    ADD CONSTRAINT intranet_liquidacion_tipo_chk CHECK (tipo IN ('tarjas', 'tractorista'));

ALTER TABLE intranet.liquidacion_contratista
    ADD COLUMN IF NOT EXISTS aprobado_campo_en TIMESTAMP;
ALTER TABLE intranet.liquidacion_contratista
    ADD COLUMN IF NOT EXISTS aprobado_campo_por TEXT;

ALTER TABLE intranet.liquidacion_contratista
    DROP CONSTRAINT IF EXISTS intranet_liquidacion_contratista_estado_chk;
ALTER TABLE intranet.liquidacion_contratista
    ADD CONSTRAINT intranet_liquidacion_contratista_estado_chk CHECK (
        estado IN ('borrador', 'pendiente', 'enviado', 'aprobado_campo', 'aprobado')
    );

ALTER TABLE intranet.liquidacion_contratista
    ADD COLUMN IF NOT EXISTS envios INTEGER NOT NULL DEFAULT 0;
ALTER TABLE intranet.liquidacion_contratista
    ADD COLUMN IF NOT EXISTS huella TEXT;

UPDATE intranet.liquidacion_contratista
SET "envios" = 1
WHERE "enviado_en" IS NOT NULL
  AND "envios" = 0;
