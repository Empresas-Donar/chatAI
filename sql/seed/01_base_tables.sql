-- LOCAL DEVELOPMENT ONLY. Never run against production.
-- Base tables that AppSheet created in production and that no other script of
-- this repository defines. Column names are the AppSheet ones.
-- Loaded once by scripts/seed_local.sh, before the triggers and views.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- Tarjas ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS appsheet.tarjas_pagos (
    "id_Resumen"          TEXT NOT NULL PRIMARY KEY,
    "id_tarja_supervisor" TEXT,
    "id_supervisor"       TEXT,
    "fecha"               TEXT, -- MM/DD/YYYY 00:00:00, as AppSheet writes it
    "nombre_campo"        TEXT,
    "cuartel_cc"          TEXT,
    "labor"               TEXT,
    "id_labor"            TEXT,
    "contratista"         TEXT,
    "trabajador"          TEXT,
    "rut_trabajador"      TEXT,
    "tipo_pago"           TEXT,
    "valor_jornada"       NUMERIC, -- per hour
    "valor_trato"         NUMERIC,
    "base_trato"          NUMERIC,
    "rendimiento"         NUMERIC,
    "horas_extras"        NUMERIC,
    "horas_trabajadas"    NUMERIC,
    "maquina"             TEXT,
    "total_tractor"       NUMERIC,
    "total_hora_extra"    NUMERIC,
    "total_jornada"       NUMERIC,
    "total_trato"         NUMERIC,
    "total_trabajado"     NUMERIC,
    "contratista_jornada" NUMERIC,
    "contratista_trato"   NUMERIC,
    "total_contratista"   NUMERIC,
    "total_pagar"         NUMERIC,
    "estado"              TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_labores (
    "id"           SERIAL PRIMARY KEY,
    "codigo_labor" TEXT NOT NULL,
    "labor"        TEXT NOT NULL,
    UNIQUE ("codigo_labor", "labor")
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_labor (
    "id_labor"                       TEXT NOT NULL PRIMARY KEY,
    "nombre"                         TEXT,
    "tipo"                           TEXT,
    "valor"                          NUMERIC,
    "valor_c_operador_lunes_viernes" TEXT,
    "valor_s_operador_lunes_viernes" TEXT,
    "valor_c_Operador_lunes_sabado"  TEXT,
    "valor_s_operador_lunes_sabado"  TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_campo (
    "id_campo" INTEGER NOT NULL PRIMARY KEY,
    "nombre"   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_cc (
    "id_cc"      TEXT NOT NULL PRIMARY KEY,
    "cultivo"    TEXT,
    "id_campo"   INTEGER,
    "valor_odoo" JSONB
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_contratistas (
    "id_contratista"           TEXT NOT NULL PRIMARY KEY,
    "id_campo"                 INTEGER,
    "nombre"                   TEXT,
    "tipo"                     TEXT,
    "valor_hora_extra"         NUMERIC,
    "valor_jornada"            NUMERIC,
    "porcentaje_jornada"       TEXT,
    "porcentaje_trato"         TEXT,
    "id_intranet_contratistas" TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_personal (
    "id_personal"       TEXT NOT NULL PRIMARY KEY,
    "id_contratista"    TEXT,
    "rut"               TEXT,
    "nombre"            TEXT,
    "licencia_clase_d"  TEXT,
    "certificado_sag"   TEXT,
    "id_sistema"        TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_maquina (
    "id_maquina"    TEXT NOT NULL PRIMARY KEY,
    "maquina"       TEXT,
    "modelo"        TEXT,
    "año"           TEXT,
    "anio"          INTEGER,
    "fecha_partida" DATE,
    "cumple"        TEXT,
    "color"         TEXT,
    "patente"       TEXT,
    "chasis"        TEXT,
    "tractorista"   TEXT,
    "campo"         TEXT,
    "habilitado"    BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_supervisor (
    "id_supervisor"    TEXT NOT NULL PRIMARY KEY,
    "fecha"            TEXT,
    "horas_trabajadas" TEXT,
    "maquina"          TEXT,
    "id_campo_tractor" TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_det_supervisor (
    "id_detalle"    TEXT NOT NULL PRIMARY KEY,
    "id_supervisor" TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_trato (
    "id_trato" TEXT NOT NULL PRIMARY KEY,
    "id_labor" TEXT,
    "valor"    NUMERIC
);

CREATE TABLE IF NOT EXISTS appsheet.tarjas_plan_diario (
    "id_plan"          TEXT NOT NULL PRIMARY KEY,
    "id_contratista"   TEXT,
    "id_cc"            TEXT,
    "id_trato"         TEXT,
    "labor_especifica" TEXT,
    "comentario"       TEXT,
    "numero_personas"  INTEGER,
    "fecha_inicio"     TEXT, -- YYYY-MM-DD
    "fecha_fin"        TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.sync_meta (
    "key"   TEXT PRIMARY KEY,
    "value" TEXT
);

-- Despacho -------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS appsheet.despacho_ingreso (
    "id_conteo"              TEXT NOT NULL PRIMARY KEY,
    "cliente"                TEXT,
    "productor"              TEXT,
    "producto"               TEXT,
    "variedad"               TEXT,
    "calidad"                TEXT,
    "destino"                TEXT,
    "nombre_chofer"          TEXT,
    "chofer"                 TEXT,
    "rut"                    TEXT,
    "patente"                TEXT,
    "numero_patente"         TEXT,
    "kg_brutos"              NUMERIC,
    "total_bins"             NUMERIC,
    "total_kg_liquidos"      NUMERIC,
    "total_kg_liquidos_bins" NUMERIC,
    "cantidad_de_pallet"     NUMERIC,
    "cajas"                  NUMERIC,
    "unidades_caja"          NUMERIC,
    "total_unidades"         NUMERIC,
    "mallas"                 NUMERIC,
    "plantas"                NUMERIC,
    "fecha_cosecha"          TEXT,
    "fecha_limpia"           TEXT  -- YYYY-MM-DD
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_cliente (
    "cliente_id"  TEXT NOT NULL PRIMARY KEY,
    "cliente"     TEXT,
    "nombre_odoo" TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_cc (
    "producto" TEXT NOT NULL PRIMARY KEY,
    "id_odoo"  TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_productos (
    "id"       TEXT NOT NULL PRIMARY KEY,
    "producto" TEXT,
    "calidad"  TEXT,
    "cc"       TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_guia (
    "id_guia"        TEXT NOT NULL PRIMARY KEY,
    "contacto"       TEXT,
    "producto"       TEXT,
    "cantidad"       NUMERIC,
    "chofer"         TEXT,
    "patente_camion" TEXT,
    "fecha"          TEXT,
    "descripcion"    TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_venta (
    "id_venta"     TEXT NOT NULL PRIMARY KEY,
    "cliente"      TEXT,
    "producto"     TEXT,
    "descripcion"  TEXT,
    "cantidad"     TEXT,
    "centro_costo" TEXT,
    "fecha"        TEXT -- MM/DD/YYYY 00:00:00
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_productos (
    "producto_id" TEXT NOT NULL PRIMARY KEY,
    "nombre"      TEXT NOT NULL,
    "odoo_data"   JSONB,
    "activo"      BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_clientes (
    "cliente_id" TEXT NOT NULL PRIMARY KEY,
    "nombre"     TEXT NOT NULL,
    "odoo_data"  JSONB
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_calidades (
    "calidad_id" TEXT NOT NULL PRIMARY KEY,
    "nombre"     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_formas_venta (
    "forma_venta_id" TEXT NOT NULL PRIMARY KEY,
    "nombre"         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_usuarios (
    "usuario_id" TEXT NOT NULL PRIMARY KEY,
    "nombre"     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_choferes (
    "chofer_id" TEXT NOT NULL PRIMARY KEY,
    "nombre"    TEXT NOT NULL,
    "rut"       TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_vehiculos (
    "vehiculo_id" TEXT NOT NULL PRIMARY KEY,
    "patente"     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_despachos (
    "despacho_id" TEXT NOT NULL PRIMARY KEY,
    "fecha"       DATE,
    "campo_id"    TEXT,
    "chofer_id"   TEXT,
    "vehiculo_id" TEXT,
    "usuario_id"  TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_pedidos (
    "pedido_id"   TEXT NOT NULL PRIMARY KEY,
    "despacho_id" TEXT,
    "cliente_id"  TEXT,
    "destino"     TEXT
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_despacho_productos (
    "despacho_productos_id" TEXT NOT NULL PRIMARY KEY,
    "pedido_id"             TEXT,
    "producto_id"           TEXT,
    "calidad_id"            TEXT,
    "forma_venta_id"        TEXT,
    "cantidad"              NUMERIC,
    "fecha_cosecha"         DATE
);

CREATE TABLE IF NOT EXISTS appsheet.despacho_v2_precios (
    "precio_id"      TEXT NOT NULL PRIMARY KEY,
    "producto_id"    TEXT NOT NULL,
    "calidad_id"     TEXT NOT NULL,
    "forma_venta_id" TEXT NOT NULL,
    "cliente_id"     TEXT,
    "precio"         NUMERIC NOT NULL,
    "fecha"          DATE NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_despacho_v2_precios_vigencia
    ON appsheet.despacho_v2_precios (
        "producto_id", "calidad_id", "forma_venta_id",
        (COALESCE("cliente_id", ''::text)), "fecha"
    );

-- Sensors and chat -----------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.sensor_inventory (
    id          SERIAL PRIMARY KEY,
    source      TEXT,
    field       TEXT,
    zone        TEXT,
    orchard     TEXT,
    sensor_id   TEXT UNIQUE,
    sensor_name TEXT,
    unit        TEXT,
    last_value  NUMERIC,
    last_seen   DATE,
    status      TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.status_system (
    id              SERIAL PRIMARY KEY,
    date            DATE NOT NULL,
    field           TEXT NOT NULL,
    status          TEXT,
    wc_executions   INTEGER,
    ubibot_channels INTEGER,
    temp_avg        NUMERIC,
    temp_min        NUMERIC,
    temp_max        NUMERIC,
    irrigation_mm   NUMERIC,
    notes           TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (date, field)
);

CREATE TABLE IF NOT EXISTS public.chat_history (
    id         SERIAL PRIMARY KEY,
    username   TEXT NOT NULL,
    role       TEXT NOT NULL,
    message    TEXT NOT NULL,
    traces     JSONB,
    charts     JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.chat_cache (
    id           SERIAL PRIMARY KEY,
    question_raw TEXT NOT NULL,
    embedding    vector,
    reply        TEXT NOT NULL,
    traces       JSONB,
    charts       JSONB,
    ttl_hours    INTEGER,
    expires_at   TIMESTAMPTZ,
    hit_count    INTEGER NOT NULL DEFAULT 0,
    last_hit_at  TIMESTAMPTZ
);
