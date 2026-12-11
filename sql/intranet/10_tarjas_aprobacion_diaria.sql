-- Aprobación diaria de tarjas por WhatsApp (issue #206).
--
-- A las 08:00 el grupo del campo recibe el resumen del día anterior. Cualquier
-- integrante responde APROBADO y queda una fila en tarjas_aprobacion_diaria.
-- Desde ahí solo el encargado de campo cambia esas tarjas en AppSheet.
--
-- La aprobación no vive en appsheet.tarjas_pagos: no toca "estado" y AppSheet
-- no la pisa. El Aprobado semanal de AppSheet sigue en el cierre del miércoles.
-- La semilla no pisa una edición posterior (ON CONFLICT DO NOTHING).

CREATE SCHEMA IF NOT EXISTS intranet;

-- Apagado por defecto: hasta que el administrador lo prenda, las 08:00 siguen
-- avisando solo cuando el campo no tiene tarjas.
ALTER TABLE intranet.alerta
    ADD COLUMN IF NOT EXISTS aprobacion_diaria BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS intranet.encargado_campo (
    id_campo TEXT PRIMARY KEY,
    correo   TEXT NOT NULL,
    CONSTRAINT intranet_encargado_campo_correo_chk CHECK (btrim(correo) <> '')
);

COMMENT ON TABLE intranet.encargado_campo IS
    'Correo AppSheet del encargado de cada campo. Solo él cambia tarjas de un día aprobado.';

INSERT INTO intranet.encargado_campo (id_campo, correo) VALUES
    ('1', 'operacionesislademaipo@empresasdonar.cl'),  -- Talagante: mismo encargado de Isla
    ('2', 'operacionesislademaipo@empresasdonar.cl'),
    ('3', 'operacioneszuniga@empresasdonar.cl'),
    ('4', 'mgonzalez@kontrolag.cl')
ON CONFLICT (id_campo) DO NOTHING;

CREATE TABLE IF NOT EXISTS intranet.tarjas_aprobacion_diaria (
    id_campo              TEXT NOT NULL,
    fecha                 DATE NOT NULL,
    huella                TEXT NOT NULL,
    filas                 INTEGER NOT NULL,
    aprobado_por_telefono TEXT NOT NULL,
    aprobado_por_nombre   TEXT,
    id_mensaje            TEXT,
    -- Hora de pared de America/Santiago, sin zona. No es UTC.
    aprobado_en           TIMESTAMP NOT NULL,
    PRIMARY KEY (id_campo, fecha),
    CONSTRAINT intranet_tarjas_aprobacion_filas_chk CHECK (filas > 0)
);

COMMENT ON TABLE intranet.tarjas_aprobacion_diaria IS
    'Visto bueno diario del campo por WhatsApp. Contratistas y tractoristas juntos. No es el Aprobado de AppSheet.';

-- Huella de las tarjas de un campo y día. Si cambia después de aprobar, el día
-- queda "cambió después de aprobar". No incluye "estado": el cierre semanal lo
-- cambia a Aprobado y eso no es un cambio de valores.
CREATE OR REPLACE FUNCTION intranet.tarjas_huella_dia(p_campo TEXT, p_fecha DATE)
RETURNS TEXT
LANGUAGE sql
STABLE
AS $$
    SELECT md5(coalesce(string_agg(
        concat_ws('|',
            p."id_Resumen", p."trabajador", p."contratista", p."tipo_pago",
            p."labor", p."cuartel_cc", p."maquina",
            p."horas_trabajadas"::text, p."numero_personas"::text,
            p."total_trabajado"::text
        ),
        E'\n' ORDER BY p."id_Resumen"
    ), ''))
    FROM appsheet.tarjas_pagos p
    WHERE p."fecha"::date = p_fecha
      AND upper(btrim(unaccent(coalesce(p."nombre_campo", ''))))
        = upper(btrim(unaccent(coalesce(p_campo, ''))))
$$;

-- Tabla de solo lectura para AppSheet. Una fila por campo y día aprobado.
-- correo_encargado vacío = el campo no tiene encargado y nadie queda bloqueado.
CREATE OR REPLACE VIEW appsheet.tarjas_dia_aprobado AS
SELECT a."id_campo" || '|' || to_char(a."fecha", 'YYYY-MM-DD') AS id,
       c."nombre" AS nombre_campo,
       a."fecha",
       a."aprobado_en",
       a."aprobado_por_nombre",
       e."correo" AS correo_encargado
FROM intranet.tarjas_aprobacion_diaria a
JOIN appsheet.tarjas_campo c
  ON c."id_campo"::text = a."id_campo"
LEFT JOIN intranet.encargado_campo e
  ON e."id_campo" = a."id_campo";

-- Celular del encargado para escalar (56912345678). Vacío = el aviso va al
-- grupo del campo dirigido al encargado.
ALTER TABLE intranet.encargado_campo
    ADD COLUMN IF NOT EXISTS telefono TEXT;

-- Recordatorio de las 12:00 y escalamiento al encargado. Uno por campo, día y tipo.
CREATE TABLE IF NOT EXISTS intranet.tarjas_aprobacion_aviso (
    id_campo   TEXT NOT NULL,
    fecha      DATE NOT NULL,
    tipo       TEXT NOT NULL,
    destino    TEXT,
    mensaje    TEXT,
    -- Hora de pared de America/Santiago, sin zona. No es UTC.
    enviado_en TIMESTAMP NOT NULL,
    PRIMARY KEY (id_campo, fecha, tipo),
    CONSTRAINT intranet_tarjas_aprobacion_aviso_tipo_chk
        CHECK (tipo IN ('recordatorio', 'escalado'))
);

COMMENT ON TABLE intranet.tarjas_aprobacion_aviso IS
    'Recordatorio (mismo día, 12:00) y escalamiento al encargado (día siguiente) de un día sin aprobar.';

-- Correos que pueden editar cualquier día aprobado de cualquier campo,
-- además del encargado del campo.
CREATE TABLE IF NOT EXISTS intranet.tarjas_editor_aprobado (
    correo TEXT PRIMARY KEY,
    CONSTRAINT intranet_tarjas_editor_aprobado_correo_chk CHECK (btrim(correo) <> '')
);

INSERT INTO intranet.tarjas_editor_aprobado (correo) VALUES
    ('gestion@empresasdonar.cl'),
    ('bedomax@gmail.com')
ON CONFLICT (correo) DO NOTHING;

-- Tabla de solo lectura para AppSheet, clave correo.
CREATE OR REPLACE VIEW appsheet.tarjas_editor_aprobado AS
SELECT lower(btrim(e."correo")) AS correo
FROM intranet.tarjas_editor_aprobado e;
