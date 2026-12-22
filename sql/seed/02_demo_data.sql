-- LOCAL DEVELOPMENT ONLY. Never run against production.
-- Fictitious demo data. No person, company, RUT or amount here is real.
--
-- Every row carries an id that starts with "seed-". Running this again replaces
-- those rows and moves the dates to the current day. Other rows are not touched.

BEGIN;

SET LOCAL TIME ZONE 'America/Santiago';

-- Stable pseudo-random number in [0, 1) for a key, so every run matches.
CREATE FUNCTION pg_temp.rnd(key TEXT) RETURNS NUMERIC LANGUAGE sql IMMUTABLE AS $$
    SELECT ('x' || substr(md5(key), 1, 6))::bit(24)::int / 16777216.0
$$;

CREATE FUNCTION pg_temp.appsheet_date(d DATE) RETURNS TEXT LANGUAGE sql IMMUTABLE AS $$
    SELECT to_char(d, 'MM/DD/YYYY') || ' 00:00:00'
$$;

-- Catalogs -------------------------------------------------------------------

INSERT INTO appsheet.tarjas_campo ("id_campo", "nombre") VALUES
    (1, 'TALAGANTE'), (2, 'ISLA DE MAIPO'), (3, 'ZUÑIGA'), (4, 'KONTROLAG')
ON CONFLICT ("id_campo") DO NOTHING;

INSERT INTO appsheet.tarjas_cc ("id_cc", "cultivo", "id_campo", "valor_odoo") VALUES
    ('210', 'CAMPO TALAGANTE', 1, '{"9001": 100}'),
    ('212', 'PEONIAS 2024', 1, '{"9002": 100}'),
    ('422', 'CEREZOS SWEET ARYANA 2023', 2, '{"9003": 100}'),
    ('424', 'CEREZOS SANTINA 2023', 2, '{"9004": 60, "9005": 40}'),
    ('431', 'CEREZOS LAPINS 2023', 2, '{"9005": 100}'),
    ('860', 'CIRUELOS ADULTOS', 3, '{"9006": 100}'),
    ('883', 'CEREZOS SANTINA 2014', 3, '{"9007": 100}'),
    ('884', 'CEREZOS LAPINS 2015', 3, '{"9008": 50, "9009": 50}'),
    ('K0001', 'KONTROLAG', 4, '{"9010": 100}')
ON CONFLICT ("id_cc") DO NOTHING;

INSERT INTO appsheet.tarjas_labores ("codigo_labor", "labor") VALUES
    ('2.1', 'AMARRA'),
    ('2.2', 'PODA DE VERANO'),
    ('3.1', 'RALEO'),
    ('4.1', 'CONTROL DE MALEZA MANUAL'),
    ('5.1', 'RIEGO'),
    ('6.10', 'Bono mensual'),
    ('7.1', 'Jornada tractor normal'),
    ('7.2', 'Hora extra tractor')
ON CONFLICT DO NOTHING;

INSERT INTO appsheet.tarjas_labor
    ("id_labor", "nombre", "tipo", "valor",
     "valor_c_operador_lunes_viernes", "valor_s_operador_lunes_viernes",
     "valor_c_Operador_lunes_sabado", "valor_s_operador_lunes_sabado")
VALUES
    ('seed-l1', 'AMARRA', 'Trato', 45, NULL, NULL, NULL, NULL),
    ('seed-l2', 'PODA DE VERANO', 'Al dia', 0, NULL, NULL, NULL, NULL),
    ('seed-l3', 'RALEO', 'Trato', 60, NULL, NULL, NULL, NULL),
    ('seed-t1', 'jornada tractor normal', 'Tractorista', 90000, '90000', '50000', '75000', '42000'),
    ('seed-t2', 'jornada tractor simple', 'Tractorista', 70000, '70000', '70000', '70000', '70000'),
    ('seed-t3', 'hora extra', 'Tractorista', 10000, NULL, NULL, NULL, NULL),
    ('seed-t4', 'labor extraordinaria', 'Tractorista', 100000, NULL, NULL, NULL, NULL),
    ('seed-t5', 'operario solo', 'Tractorista', 40000, '40000', '40000', '40000', '40000')
ON CONFLICT ("id_labor") DO NOTHING;

-- Contractors and workers ----------------------------------------------------

CREATE TEMP TABLE demo_contractor ON COMMIT DROP AS
SELECT * FROM (VALUES
    ('norte', 'CONTRATISTA DEMO NORTE',       1, 'TALAGANTE',     ARRAY['210', '212']),
    ('valle', 'CONTRATISTA DEMO VALLE',       2, 'ISLA DE MAIPO', ARRAY['422', '424', '431']),
    ('rio',   'CONTRATISTA DEMO RIO',         2, 'ISLA DE MAIPO', ARRAY['424', '431']),
    ('sur',   'CONTRATISTA DEMO SUR',         3, 'ZUÑIGA',        ARRAY['860', '883', '884']),
    ('sol',   'CONTRATISTA DEMO SOL',         3, 'ZUÑIGA',        ARRAY['883', '884']),
    ('konta', 'CONTRATISTA DEMO INVERNADERO', 4, 'KONTROLAG',     ARRAY['K0001'])
) AS v (code, name, campo_id, campo, ccs);

CREATE TEMP TABLE demo_worker ON COMMIT DROP AS
SELECT c.code, n AS num,
       (ARRAY['Ana', 'Bruno', 'Carla', 'Diego', 'Elena', 'Fabio'])[n]
           || ' ' || initcap(c.code) || ' Ficticio' AS name,
       -- 0.000.xxx-0 is deliberately not a valid RUT.
       '0.000.' || lpad((c.ord * 10 + n)::text, 3, '0') || '-0' AS rut
FROM (SELECT code, row_number() OVER (ORDER BY code) AS ord FROM demo_contractor) c
CROSS JOIN generate_series(1, 6) AS n;

INSERT INTO intranet.contratistas (id_intranet, nombre, nombre_corto, rut)
SELECT 'seed-' || code, name, initcap(code), '0.000.9' || lpad(campo_id::text, 2, '0') || '-0'
FROM demo_contractor
ON CONFLICT (id_intranet) DO NOTHING;

INSERT INTO appsheet.tarjas_contratistas
    ("id_contratista", "id_campo", "nombre", "tipo", "valor_hora_extra", "valor_jornada",
     "porcentaje_jornada", "porcentaje_trato", "id_intranet_contratistas")
SELECT 'seed-' || code, campo_id, name, 'Contratista', 5000, 36000, '50', '45', 'seed-' || code
FROM demo_contractor
ON CONFLICT ("id_contratista") DO NOTHING;

INSERT INTO appsheet.tarjas_personal
    ("id_personal", "id_contratista", "rut", "nombre", "licencia_clase_d", "certificado_sag")
SELECT 'seed-' || code || '-' || num, 'seed-' || code, rut, name, 'NO', 'NO'
FROM demo_worker
ON CONFLICT ("id_personal") DO NOTHING;

-- Tarjas: Monday to Saturday from two months ago up to today -------------------
-- The running week (Wednesday to Tuesday) stays "Pendiente", the rest is approved.

CREATE TEMP TABLE demo_day ON COMMIT DROP AS
SELECT d::date AS day,
       CASE WHEN d::date >= CURRENT_DATE - ((EXTRACT(ISODOW FROM CURRENT_DATE)::int + 4) % 7)
            THEN 'Pendiente' ELSE 'Aprobado' END AS status
FROM generate_series(
    date_trunc('month', CURRENT_DATE) - INTERVAL '2 months', CURRENT_DATE, INTERVAL '1 day'
) AS d
WHERE EXTRACT(ISODOW FROM d) < 7;

DELETE FROM appsheet.tarjas_bono_mensual WHERE "id_bono" LIKE 'seed-%';
DELETE FROM appsheet.tarjas_pagos WHERE "id_Resumen" LIKE 'seed-%';
DELETE FROM appsheet.tarjas_tractorista_registro WHERE id_resumen LIKE 'seed-%';

WITH shift AS (
    SELECT 'seed-' || w.code || '-' || w.num || '-' || to_char(d.day, 'YYYYMMDD') AS id,
           d.day, d.status, c.name AS contractor, c.campo, w.name AS worker, w.rut, c.ccs,
           w.code || w.num || d.day AS key,
           pg_temp.rnd('kind' || w.code || w.num || d.day) < 0.5 AS piecework
    FROM demo_worker w
    JOIN demo_contractor c USING (code)
    CROSS JOIN demo_day d
    WHERE pg_temp.rnd('works' || w.code || w.num || d.day) < 0.85
), measured AS (
    SELECT s.*,
           s.ccs[1 + floor(pg_temp.rnd('cc' || key) * array_length(s.ccs, 1))::int] AS cc,
           CASE WHEN piecework
                THEN (ARRAY['AMARRA', 'RALEO'])[1 + floor(pg_temp.rnd('labor' || key) * 2)::int]
                ELSE (ARRAY['PODA DE VERANO', 'CONTROL DE MALEZA MANUAL', 'RIEGO'])
                     [1 + floor(pg_temp.rnd('labor' || key) * 3)::int]
           END AS labor,
           CASE WHEN pg_temp.rnd('hours' || key) < 0.15 THEN 4.5 ELSE 9 END AS hours,
           CASE WHEN NOT piecework AND pg_temp.rnd('extra' || key) < 0.1 THEN 2 ELSE 0 END AS extra
    FROM shift s
), priced AS (
    SELECT m.*,
           CASE WHEN piecework THEN CASE labor WHEN 'AMARRA' THEN 45 ELSE 60 END ELSE 0 END AS unit_price,
           CASE WHEN piecework THEN round((400 + pg_temp.rnd('yield' || key) * 400) * hours / 9) ELSE 0 END AS yield,
           CASE WHEN piecework THEN 0 ELSE 4000 END AS hour_price
    FROM measured m
), totals AS (
    SELECT p.*,
           round(unit_price * yield) AS piece_total,
           round(hour_price * hours + extra * 5000) AS day_total
    FROM priced p
)
INSERT INTO appsheet.tarjas_pagos
    ("id_Resumen", "id_supervisor", "fecha", "nombre_campo", "cuartel_cc", "labor",
     "contratista", "trabajador", "rut_trabajador", "tipo_pago", "valor_jornada",
     "valor_trato", "base_trato", "rendimiento", "horas_extras", "horas_trabajadas",
     "total_tractor", "total_hora_extra", "total_jornada", "total_trato", "total_trabajado",
     "contratista_jornada", "contratista_trato", "total_contratista", "total_pagar", "estado")
SELECT id, 'Supervisor Demo ' || initcap(campo), pg_temp.appsheet_date(day), campo, cc, labor,
       contractor, worker, rut, CASE WHEN piecework THEN 'trato' ELSE 'Al dia' END, hour_price,
       unit_price, 0, yield, extra, hours,
       0, extra * 5000, day_total, piece_total, day_total + piece_total,
       round(day_total * 0.5), round(piece_total * 0.45),
       round(day_total * 0.5) + round(piece_total * 0.45),
       day_total + piece_total + round(day_total * 0.5) + round(piece_total * 0.45), status
FROM totals
ON CONFLICT ("id_Resumen") DO NOTHING;

INSERT INTO appsheet.tarjas_bono_mensual
    ("id_bono", "trabajador", "rut_trabajador", "contratista", "nombre_campo", "id_cc",
     "mes", "monto", "estado")
SELECT 'seed-' || w.code || '-' || m.n, w.name, w.rut, c.name, c.campo, c.ccs[1],
       CASE m.n WHEN 0 THEN CURRENT_DATE
                ELSE (date_trunc('month', CURRENT_DATE) - INTERVAL '1 day')::date END,
       50000 + 10000 * c.campo_id, CASE m.n WHEN 0 THEN 'Pendiente' ELSE 'Aprobado' END
FROM demo_worker w
JOIN demo_contractor c USING (code)
CROSS JOIN (VALUES (0), (1)) AS m (n)
WHERE w.num = 1
ON CONFLICT ("id_bono") DO NOTHING;

-- Tractors and drivers -------------------------------------------------------

INSERT INTO appsheet.tarjas_maquina
    ("id_maquina", "maquina", "modelo", "año", "anio", "fecha_partida", "cumple", "color",
     "patente", "chasis", "tractorista", "campo", "habilitado")
VALUES
    ('seed-m1', 'DEMO01-Tractor 75', 'Tractor Demo 75', '01/03/2022', 2022, '2022-03-01', 'SI', 'ROJO', 'DEMO01', 'CHASISDEMO0001', 'DEMO', '1', TRUE),
    ('seed-m2', 'DEMO02-Tractor 80', 'Tractor Demo 80', '01/06/2023', 2023, '2023-06-01', 'SI', 'AZUL', 'DEMO02', 'CHASISDEMO0002', 'DEMO', '2', TRUE),
    ('seed-m3', 'DEMO03-Tractor 65', 'Tractor Demo 65', '01/09/2024', 2024, '2024-09-01', 'SI', 'VERDE', 'DEMO03', 'CHASISDEMO0003', 'DEMO', '3', TRUE)
ON CONFLICT ("id_maquina") DO NOTHING;

INSERT INTO appsheet.tarjas_esquema_tractorista
    (id, trabajador, desde, esquema, con_operador, carnet)
VALUES
    ('seed-d1', 'Gina Tractor Ficticio', '2025-01-01', 'lun_vie', TRUE, TRUE),
    ('seed-d2', 'Hugo Tractor Ficticio', '2025-01-01', 'lun_sab', TRUE, FALSE),
    ('seed-d3', 'Ines Tractor Ficticio', '2025-01-01', 'lun_vie', FALSE, FALSE)
ON CONFLICT DO NOTHING;

INSERT INTO appsheet.tarjas_conductor_campo (trabajador, id_campo) VALUES
    ('Gina Tractor Ficticio', '1'),
    ('Hugo Tractor Ficticio', '2'),
    ('Ines Tractor Ficticio', '3')
ON CONFLICT DO NOTHING;

-- trg_costo_tractorista writes the amounts from the rates above.
INSERT INTO appsheet.tarjas_pagos
    ("id_Resumen", "id_supervisor", "fecha", "nombre_campo", "cuartel_cc", "labor",
     "contratista", "trabajador", "rut_trabajador", "tipo_pago", "horas_trabajadas",
     "horas_extras", "maquina", "total_trabajado", "total_contratista", "total_pagar", "estado")
SELECT 'seed-tractor-' || v.num || '-' || l.kind || '-' || to_char(d.day, 'YYYYMMDD'),
       'Supervisor Demo ' || initcap(v.campo), pg_temp.appsheet_date(d.day), v.campo, v.cc, l.labor,
       'TRACTORES DEMO', v.driver, '0.000.80' || v.num || '-0', 'Tractorista',
       CASE l.kind WHEN 'j' THEN v.hours ELSE 2 END, 0, v.machine, 0, 0, 0, d.status
FROM (VALUES
    (1, 'Gina Tractor Ficticio', 'TALAGANTE', '210', 'DEMO01-Tractor 75', 9),
    (2, 'Hugo Tractor Ficticio', 'ISLA DE MAIPO', '422', 'DEMO02-Tractor 80', 7.5),
    (3, 'Ines Tractor Ficticio', 'ZUÑIGA', '860', 'DEMO03-Tractor 65', 9)
) AS v (num, driver, campo, cc, machine, hours)
CROSS JOIN demo_day d
CROSS JOIN (VALUES ('j', 'Jornada tractor normal'), ('h', 'Hora extra tractor')) AS l (kind, labor)
WHERE pg_temp.rnd('tractor' || l.kind || v.num || d.day) < CASE l.kind WHEN 'j' THEN 0.8 ELSE 0.1 END
ON CONFLICT ("id_Resumen") DO NOTHING;

-- Daily plan (calendar) ------------------------------------------------------

DELETE FROM appsheet.tarjas_plan_diario WHERE "id_plan" LIKE 'seed-%';

INSERT INTO appsheet.tarjas_trato ("id_trato", "id_labor", "valor") VALUES
    ('seed-tr1', 'seed-l1', 45), ('seed-tr2', 'seed-l3', 60)
ON CONFLICT ("id_trato") DO NOTHING;

INSERT INTO appsheet.tarjas_plan_diario
    ("id_plan", "id_contratista", "id_cc", "id_trato", "comentario", "numero_personas",
     "fecha_inicio", "fecha_fin")
SELECT 'seed-' || code || '-' || n, 'seed-' || code, ccs[1], 'seed-tr' || (1 + n % 2),
       'Plan de prueba', 6,
       to_char(CURRENT_DATE + n * 7 - 7, 'YYYY-MM-DD'), to_char(CURRENT_DATE + n * 7 - 4, 'YYYY-MM-DD')
FROM demo_contractor CROSS JOIN generate_series(0, 2) AS n
ON CONFLICT ("id_plan") DO NOTHING;

-- Despacho -------------------------------------------------------------------

DELETE FROM appsheet.despacho_ingreso WHERE "id_conteo" LIKE 'seed-%';
DELETE FROM appsheet.despacho_guia WHERE "id_guia" LIKE 'seed-%';
DELETE FROM appsheet.despacho_venta WHERE "id_venta" LIKE 'seed-%';

INSERT INTO appsheet.despacho_cliente ("cliente_id", "cliente", "nombre_odoo") VALUES
    ('seed-1', 'CLIENTE DEMO A', 'Cliente Demo A SpA'),
    ('seed-2', 'CLIENTE DEMO B', 'Cliente Demo B Ltda'),
    ('seed-3', 'CLIENTE DEMO C', 'Cliente Demo C SA')
ON CONFLICT ("cliente_id") DO NOTHING;

INSERT INTO appsheet.despacho_cc ("producto", "id_odoo") VALUES
    ('TAL-25/26 PIMENTON ROJO DEMO', '{"9002": 100}'),
    ('TAL-25/26 PIMENTON VERDE DEMO', '{"9002": 100}'),
    ('CEREZA SANTINA DEMO', '{"9007": 100}')
ON CONFLICT ("producto") DO NOTHING;

INSERT INTO appsheet.despacho_productos ("id", "producto", "calidad", "cc") VALUES
    ('seed-1', 'TAL-25/26 PIMENTON ROJO DEMO', 'PRIMERA', '212'),
    ('seed-2', 'TAL-25/26 PIMENTON VERDE DEMO', 'SEGUNDA', '212'),
    ('seed-3', 'CEREZA SANTINA DEMO', 'EXPORTACION', '883')
ON CONFLICT ("id") DO NOTHING;

CREATE TEMP TABLE demo_trip ON COMMIT DROP AS
SELECT 'seed-' || to_char(d.day, 'YYYYMMDD') || '-' || n AS id, d.day, n,
       'CLIENTE DEMO ' || (ARRAY['A', 'B', 'C'])[1 + floor(pg_temp.rnd('client' || d.day || n) * 3)::int] AS client,
       1 + floor(pg_temp.rnd('product' || d.day || n) * 3)::int AS product,
       1 + floor(pg_temp.rnd('driver' || d.day || n) * 2)::int AS driver,
       20 + floor(pg_temp.rnd('boxes' || d.day || n) * 80)::int AS boxes
FROM demo_day d CROSS JOIN generate_series(1, 2) AS n
WHERE pg_temp.rnd('trip' || d.day || n) < 0.6;

INSERT INTO appsheet.despacho_ingreso
    ("id_conteo", "cliente", "productor", "producto", "variedad", "calidad", "destino",
     "nombre_chofer", "chofer", "rut", "patente", "numero_patente", "kg_brutos", "total_bins",
     "total_kg_liquidos", "total_kg_liquidos_bins", "cantidad_de_pallet", "cajas",
     "unidades_caja", "total_unidades", "mallas", "plantas", "fecha_cosecha", "fecha_limpia")
SELECT t.id, client, 'PRODUCTOR DEMO', p.producto, 'DEMO', p.calidad, 'DESTINO DEMO',
       'Chofer Demo ' || (ARRAY['Uno', 'Dos'])[driver], 'Chofer Demo ' || (ARRAY['Uno', 'Dos'])[driver],
       '0.000.70' || driver || '-0', 'DEMO1' || driver, 'DEMO1' || driver,
       boxes * 12, ceil(boxes / 20.0), boxes * 11, boxes * 11, ceil(boxes / 40.0), boxes,
       60, boxes * 60, 0, 0, to_char(day - 1, 'YYYY-MM-DD'), to_char(day, 'YYYY-MM-DD')
FROM demo_trip t JOIN appsheet.despacho_productos p ON p."id" = 'seed-' || t.product
ON CONFLICT ("id_conteo") DO NOTHING;

INSERT INTO appsheet.despacho_guia
    ("id_guia", "contacto", "producto", "cantidad", "chofer", "patente_camion", "fecha", "descripcion")
SELECT t.id, client, p.producto, boxes * 60, 'Chofer Demo ' || (ARRAY['Uno', 'Dos'])[driver],
       'DEMO1' || driver, to_char(day, 'YYYY-MM-DD'), 'Guía de prueba'
FROM demo_trip t JOIN appsheet.despacho_productos p ON p."id" = 'seed-' || t.product
ON CONFLICT ("id_guia") DO NOTHING;

INSERT INTO appsheet.despacho_venta
    ("id_venta", "cliente", "producto", "descripcion", "cantidad", "centro_costo", "fecha")
SELECT t.id, client, p.producto, 'Venta de prueba', (boxes * 60)::text, p.cc, pg_temp.appsheet_date(day)
FROM demo_trip t JOIN appsheet.despacho_productos p ON p."id" = 'seed-' || t.product
ON CONFLICT ("id_venta") DO NOTHING;

-- Despacho app (v2) ----------------------------------------------------------

INSERT INTO appsheet.despacho_v2_productos ("producto_id", "nombre", "odoo_data") VALUES
    ('seed-1', 'PIMENTON ROJO DEMO', '{}'),
    ('seed-2', 'PIMENTON VERDE DEMO', '{}'),
    ('seed-3', 'CEREZA SANTINA DEMO', '{}')
ON CONFLICT ("producto_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_clientes ("cliente_id", "nombre", "odoo_data") VALUES
    ('seed-A', 'CLIENTE DEMO A', '{"nombre_odoo": "Cliente Demo A SpA"}'),
    ('seed-B', 'CLIENTE DEMO B', '{"nombre_odoo": "Cliente Demo B Ltda"}'),
    ('seed-C', 'CLIENTE DEMO C', '{"nombre_odoo": "Cliente Demo C SA"}')
ON CONFLICT ("cliente_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_calidades ("calidad_id", "nombre")
VALUES ('seed-1', 'PRIMERA'), ('seed-2', 'SEGUNDA') ON CONFLICT ("calidad_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_formas_venta ("forma_venta_id", "nombre")
VALUES ('seed-1', 'UNIDAD'), ('seed-2', 'CAJA') ON CONFLICT ("forma_venta_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_usuarios ("usuario_id", "nombre")
VALUES ('seed-1', 'Usuario Demo') ON CONFLICT ("usuario_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_choferes ("chofer_id", "nombre", "rut")
VALUES ('seed-1', 'Chofer Demo Uno', NULL), ('seed-2', 'Chofer Demo Dos', NULL)
ON CONFLICT ("chofer_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_vehiculos ("vehiculo_id", "patente")
VALUES ('seed-1', 'DEMO11'), ('seed-2', 'DEMO12') ON CONFLICT ("vehiculo_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_precios
    ("precio_id", "producto_id", "calidad_id", "forma_venta_id", "precio", "fecha")
SELECT 'seed-' || p || '-' || q, 'seed-' || p, 'seed-' || q, 'seed-1', 150 - 40 * (q - 1) + 20 * p, '2025-01-01'
FROM generate_series(1, 3) AS p CROSS JOIN generate_series(1, 2) AS q
ON CONFLICT DO NOTHING;

DELETE FROM appsheet.despacho_v2_despacho_productos WHERE "despacho_productos_id" LIKE 'seed-%';
DELETE FROM appsheet.despacho_v2_pedidos WHERE "pedido_id" LIKE 'seed-%';
DELETE FROM appsheet.despacho_v2_despachos WHERE "despacho_id" LIKE 'seed-%';

INSERT INTO appsheet.despacho_v2_despachos
    ("despacho_id", "fecha", "campo_id", "chofer_id", "vehiculo_id", "usuario_id")
SELECT id, day, (ARRAY['1', '1', '3'])[product], 'seed-' || driver, 'seed-' || driver, 'seed-1'
FROM demo_trip ON CONFLICT ("despacho_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_pedidos ("pedido_id", "despacho_id", "cliente_id", "destino")
SELECT id, id, 'seed-' || right(client, 1), 'DESTINO DEMO'
FROM demo_trip ON CONFLICT ("pedido_id") DO NOTHING;

INSERT INTO appsheet.despacho_v2_despacho_productos
    ("despacho_productos_id", "pedido_id", "producto_id", "calidad_id", "forma_venta_id",
     "cantidad", "fecha_cosecha")
SELECT id, id, 'seed-' || product, 'seed-' || (1 + n % 2), 'seed-1', boxes * 60, day - 1
FROM demo_trip ON CONFLICT ("despacho_productos_id") DO NOTHING;

-- Cosecha: last 14 days ------------------------------------------------------
-- Crews 21 to 24 leave the low numbers free. The contractor trigger creates
-- them. The bin and the frozen price come from the registro/escaneo triggers.

INSERT INTO appsheet.cosecha_zuniga_contratistas
    (id_contratista, fecha_y_hora, contratistas, cuadrillas, id_intranet_contratistas)
VALUES
    ('seed-sur', now(), 'CONTRATISTA DEMO SUR', '21 , 22', 'seed-sur'),
    ('seed-sol', now(), 'CONTRATISTA DEMO SOL', '23', 'seed-sol')
ON CONFLICT (id_contratista) DO NOTHING;

INSERT INTO appsheet.cosecha_app_contratistas
    (id_contratista, fecha_y_hora, contratistas, cuadrillas, id_intranet_contratistas, id_campo)
VALUES
    ('seed-valle', now(), 'CONTRATISTA DEMO VALLE', '21', 'seed-valle', 'isla-de-maipo'),
    ('seed-rio', now(), 'CONTRATISTA DEMO RIO', '22', 'seed-rio', 'isla-de-maipo')
ON CONFLICT (id_contratista) DO NOTHING;

INSERT INTO appsheet.cosecha_zuniga_tratos
    (id_trato, fecha_inicio_vigencia, precio_capacho, piso_garantizado_diario)
VALUES ('seed-1', '2025-01-01', 1000, 15000) ON CONFLICT (id_trato) DO NOTHING;

INSERT INTO appsheet.cosecha_zuniga_tratos_cuarteles (id_trato_cuartel, id_trato, id_cuartel)
VALUES ('seed-1', 'seed-1', 'C04'), ('seed-2', 'seed-1', 'C05') ON CONFLICT DO NOTHING;

INSERT INTO appsheet.cosecha_app_tratos
    (id_trato, fecha_inicio_vigencia, precio_capacho, piso_garantizado_diario, id_campo)
VALUES ('seed-1', '2025-01-01', 700, 15000, 'isla-de-maipo') ON CONFLICT (id_trato) DO NOTHING;

INSERT INTO appsheet.cosecha_app_tratos_cuarteles (id_trato_cuartel, id_trato, id_cuartel)
VALUES ('seed-1', 'seed-1', 'C05'), ('seed-2', 'seed-1', 'C06') ON CONFLICT DO NOTHING;

DELETE FROM appsheet.cosecha_zuniga_escaneo WHERE id_escaneo LIKE 'seed-%';
DELETE FROM appsheet.cosecha_zuniga_registro WHERE id_registro LIKE 'seed-%';
DELETE FROM appsheet.cosecha_zuniga_bins WHERE id_bins LIKE 'seed-%';
DELETE FROM appsheet.cosecha_zuniga_qr WHERE id_qr LIKE 'seed-%';
DELETE FROM appsheet.cosecha_app_escaneo WHERE id_escaneo LIKE 'seed-%';
DELETE FROM appsheet.cosecha_app_registro WHERE id_registro LIKE 'seed-%';
DELETE FROM appsheet.cosecha_app_bins WHERE id_bins LIKE 'seed-%';
DELETE FROM appsheet.cosecha_app_qr WHERE id_qr LIKE 'seed-%';

CREATE TEMP TABLE demo_crew ON COMMIT DROP AS
SELECT 'zuniga' AS app, q.id_cuadrilla, q.cuadrilla, c.id_contratista, c.contratistas AS contractor,
       'C0' || (4 + q.cuadrilla % 2) AS id_cuartel
FROM appsheet.cosecha_zuniga_cuadrillas q
JOIN appsheet.cosecha_zuniga_contratistas c USING (id_contratista)
WHERE c.id_contratista LIKE 'seed-%'
UNION ALL
SELECT 'app', q.id_cuadrilla, q.cuadrilla, c.id_contratista, c.contratistas,
       'C0' || (5 + q.cuadrilla % 2)
FROM appsheet.cosecha_app_cuadrillas q
JOIN appsheet.cosecha_app_contratistas c USING (id_contratista)
WHERE c.id_contratista LIKE 'seed-%';

CREATE TEMP TABLE demo_picker ON COMMIT DROP AS
SELECT c.*, w.num, w.name, w.rut, 'seed-' || c.app || '-' || c.cuadrilla || '-' || w.num AS id_qr
FROM demo_crew c JOIN demo_worker w ON 'seed-' || w.code = c.id_contratista
-- A contractor with two crews splits its workers between them.
WHERE (SELECT count(*) FROM demo_crew o WHERE o.id_contratista = c.id_contratista) = 1
   OR w.num % 2 = c.cuadrilla % 2;

INSERT INTO appsheet.cosecha_zuniga_qr
    (id_qr, qr_trabajador, cuadrilla, trabajador, rut, id_cuadrilla, id_contratista)
SELECT id_qr, 'cos;' || id_qr, cuadrilla::text, name, rut, id_cuadrilla, id_contratista
FROM demo_picker WHERE app = 'zuniga';

INSERT INTO appsheet.cosecha_app_qr
    (id_qr, qr_trabajador, cuadrilla, trabajador, rut, id_cuadrilla, id_contratista, id_campo)
SELECT id_qr, 'cos;' || id_qr, cuadrilla::text, name, rut, id_cuadrilla, id_contratista, 'isla-de-maipo'
FROM demo_picker WHERE app = 'app';

-- One bin per crew and day.
CREATE TEMP TABLE demo_bin ON COMMIT DROP AS
SELECT c.*, d.day, 'seed-' || c.app || '-' || c.cuadrilla || '-' || to_char(d.day, 'YYYYMMDD') AS id,
       1000 + (row_number() OVER (ORDER BY c.app, d.day, c.cuadrilla))::int AS bin_number
FROM demo_crew c JOIN demo_day d ON d.day > CURRENT_DATE - 14;

INSERT INTO appsheet.cosecha_zuniga_registro
    (id_registro, fecha_y_hora, cuadrilla, id_contratista, id_cuartel, variedad, bins,
     nombre_cuartel_texto, id_cuadrilla, id_bins, cultivo)
SELECT b.id, b.day + TIME '08:00', b.cuadrilla, b.id_contratista, b.id_cuartel, q.variedad,
       b.bin_number, q.nombre_cuartel, b.id_cuadrilla, b.id, q.cultivo
FROM demo_bin b JOIN appsheet.cosecha_zuniga_cuarteles q USING (id_cuartel)
WHERE b.app = 'zuniga';

INSERT INTO appsheet.cosecha_app_registro
    (id_registro, fecha_y_hora, cuadrilla, id_contratista, id_cuartel, variedad, bins,
     nombre_cuartel_texto, id_cuadrilla, id_bins, cultivo, id_campo)
SELECT b.id, b.day + TIME '08:00', b.cuadrilla, b.id_contratista, b.id_cuartel, q.variedad,
       b.bin_number, q.nombre_cuartel, b.id_cuadrilla, b.id, q.cultivo, q.id_campo
FROM demo_bin b JOIN appsheet.cosecha_app_cuarteles q USING (id_cuartel)
WHERE b.app = 'app';

-- One row per capacho: 15 to 34 per person and day.
CREATE TEMP TABLE demo_scan ON COMMIT DROP AS
SELECT b.app, b.id || '-' || p.num || '-' || n AS id, b.id AS id_bin, b.day,
       b.day + TIME '08:15' + n * INTERVAL '14 minutes' AS scanned_at,
       b.id_cuartel, b.contractor, b.cuadrilla, b.id_cuadrilla, b.id_contratista,
       p.id_qr, p.name, p.rut
FROM demo_bin b
JOIN demo_picker p USING (id_cuadrilla)
CROSS JOIN LATERAL generate_series(1, 15 + floor(pg_temp.rnd(p.id_qr || b.day) * 20)::int) AS n;

INSERT INTO appsheet.cosecha_zuniga_escaneo
    (id_escaneo, codigo_qr, fecha, fecha_y_hora, cuartel, variedad, contratista, cuadrilla,
     trabajador, rut_trabajador, fecha_solo_dia, id_registro, id_qr, id_cuadrilla,
     id_contratista, id_bins)
SELECT s.id, 'cos;' || s.id_qr, s.day, s.scanned_at, s.id_cuartel, q.variedad, s.contractor,
       s.cuadrilla, s.name, s.rut, s.day, s.id_bin, s.id_qr, s.id_cuadrilla, s.id_contratista, s.id_bin
FROM demo_scan s JOIN appsheet.cosecha_zuniga_cuarteles q USING (id_cuartel)
WHERE s.app = 'zuniga';

INSERT INTO appsheet.cosecha_app_escaneo
    (id_escaneo, codigo_qr, fecha, fecha_y_hora, cuartel, variedad, contratista, cuadrilla,
     trabajador, rut_trabajador, fecha_solo_dia, id_registro, id_qr, id_cuadrilla,
     id_contratista, id_bins, id_campo)
SELECT s.id, 'cos;' || s.id_qr, s.day, s.scanned_at, s.id_cuartel, q.variedad, s.contractor,
       s.cuadrilla, s.name, s.rut, s.day, s.id_bin, s.id_qr, s.id_cuadrilla, s.id_contratista, s.id_bin,
       q.id_campo
FROM demo_scan s JOIN appsheet.cosecha_app_cuarteles q USING (id_cuartel)
WHERE s.app = 'app';

-- Sensors --------------------------------------------------------------------

INSERT INTO public.sensor_inventory
    (source, field, zone, orchard, sensor_id, sensor_name, unit, last_value, last_seen, status)
SELECT CASE WHEN n % 2 = 0 THEN 'wiseconn' ELSE 'ubibot' END, f.field, 'Zona ' || n, 'Cuartel Demo ' || n,
       'seed-' || f.num || '-' || n, 'Sensor Demo ' || n, CASE WHEN n % 2 = 0 THEN 'mm' ELSE '°C' END,
       round(10 + pg_temp.rnd(f.field || n) * 15, 1),
       CURRENT_DATE - CASE WHEN n = 4 THEN 10 ELSE 0 END, CASE WHEN n = 4 THEN 'offline' ELSE 'ok' END
FROM (VALUES (1, 'ISLA DE MAIPO'), (2, 'ZUÑIGA')) AS f (num, field) CROSS JOIN generate_series(1, 4) AS n
ON CONFLICT (sensor_id) DO UPDATE SET last_seen = EXCLUDED.last_seen, updated_at = now();

INSERT INTO public.status_system
    (date, field, status, wc_executions, ubibot_channels, temp_avg, temp_min, temp_max, irrigation_mm, notes)
SELECT d::date, f, 'ok', 4, 2, 20 + round(pg_temp.rnd(f || d) * 5, 1), 11, 31,
       round(pg_temp.rnd('mm' || f || d) * 8, 1), 'Dato de prueba'
FROM generate_series(CURRENT_DATE - 30, CURRENT_DATE, INTERVAL '1 day') AS d
CROSS JOIN unnest(ARRAY['ISLA DE MAIPO', 'ZUÑIGA']) AS f
ON CONFLICT (date, field) DO NOTHING;

COMMIT;
