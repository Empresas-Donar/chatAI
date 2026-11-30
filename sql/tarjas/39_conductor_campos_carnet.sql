-- Conductores de tractor: varios campos y el documento del carnet.
-- El horario sigue en tarjas_esquema_tractorista. El campo y el archivo
-- son de la persona, no de cada vigencia.

CREATE TABLE IF NOT EXISTS appsheet.tarjas_conductor_campo (
    trabajador TEXT NOT NULL,
    id_campo   TEXT NOT NULL,
    PRIMARY KEY (trabajador, id_campo)
);

COMMENT ON TABLE appsheet.tarjas_conductor_campo IS
    'Campos en los que puede trabajar un conductor. Una persona puede estar en varios.';

CREATE TABLE IF NOT EXISTS appsheet.tarjas_conductor_carnet (
    trabajador     TEXT PRIMARY KEY,
    nombre_archivo TEXT NOT NULL,
    content_type   TEXT NOT NULL,
    archivo        BYTEA NOT NULL,
    subido_en      TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE appsheet.tarjas_conductor_carnet IS
    'PDF o foto del carnet de conducir. Se reemplaza al subir otro.';
