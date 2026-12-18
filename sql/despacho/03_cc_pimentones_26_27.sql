-- =============================================================================
-- DESPACHO: centros de costo pimentones temporada 26/27
--
-- BORRADOR: revisar antes de aplicar.
--
-- Cuentas analíticas creadas en Odoo (Donar Uno, plan PIMENTONES 26/27).
-- id_odoo lleva el id interno de Odoo, no el código: el código 616 es el
-- id 733. En la temporada 25/26 los ids 616–626 eran otros CC.
-- Un CC no se inserta si ya hay un producto con ese código al inicio
-- (616-…) o con ese id en id_odoo. id_producto continúa la serie ASH.
-- =============================================================================

WITH base AS (
    SELECT COALESCE(MAX(SUBSTRING(id_producto FROM 4)::int), 0) AS n
      FROM appsheet.despacho_cc
     WHERE id_producto ~ '^ASH[0-9]+$'
),
nuevos (codigo, producto, id_odoo) AS (VALUES
    ('616', '616-MT-26/27 PIM.ROJO',      '733'),
    ('617', '617-MT-26/27 PIM.AMARILLO',  '745'),
    ('618', '618-AL1-26/27 PIM.AMARILLO', '735'),
    ('619', '619-AL1-26/27 PIM.ROJO',     '736'),
    ('620', '620-AL2-26/27 PIM.AMARILLO', '737'),
    ('621', '621-AL2-26/27 PIM.ROJO',     '738'),
    ('622', '622-AL3-26/27 PIM.AMARILLO', '739'),
    ('623', '623-AL3-26/27 PIM.ROJO',     '740'),
    ('624', '624-AL4-26/27 PIM.AMARILLO', '741'),
    ('625', '625-AL4-26/27 PIM.ROJO',     '742'),
    ('626', '626-AL5-26/27 PIM.ROJO',     '743'),
    ('627', '627-AL5-26/27 PIM.AMARILLO', '744'),
    ('628', '628-PM-26/27 PIM.AMARILLO',  '746'),
    ('629', '629-PM-26/27 PIM.MORADO',    '747'),
    ('630', '630-PM-26/27 PIM.NARANJO',   '748'),
    ('631', '631-PM-26/27 PIM.ROJO',      '749')
),
faltantes AS (
    SELECT nv.*, ROW_NUMBER() OVER (ORDER BY nv.codigo) AS orden
      FROM nuevos nv
     WHERE NOT EXISTS (
         SELECT 1
           FROM appsheet.despacho_cc c
          WHERE TRIM(c.producto) LIKE nv.codigo || '-%'
             OR c.id_odoo LIKE '%"' || nv.id_odoo || '"%'
     )
)
INSERT INTO appsheet.despacho_cc (id_producto, producto, id_odoo, created_at, updated_at)
SELECT 'ASH' || (base.n + f.orden),
       f.producto,
       '{"' || f.id_odoo || '": 100}',
       NOW(),
       NOW()
  FROM faltantes f
 CROSS JOIN base;
