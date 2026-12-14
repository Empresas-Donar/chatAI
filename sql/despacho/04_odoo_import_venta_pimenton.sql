-- =============================================================================
-- DESPACHO: pedidos de venta de pimentón para importar en Odoo (sale.order)
--
-- BORRADOR: revisar antes de aplicar. Requiere 01 y 02.
--
-- Una fila de despacho_ingreso es un producto despachado. Un pedido agrupa
-- fecha del despacho + cliente + patente. Cada pedido tiene sus líneas de
-- producto y al final una línea de nota con chofer, RUT, patente, fecha de
-- cosecha y destino.
--
-- Las columnas de cabecera (order_id, partner_id, date_order,
-- client_order_ref, warehouse_id) van solo en la primera fila de cada
-- pedido: si se repiten, Odoo crea otro pedido. pedido_id va en todas para
-- filtrar desde AppSheet.
--
-- estado_linea = 'OK' o el motivo. estado_pedido = 'OK' solo si todas sus
-- líneas lo están. Un pedido que no está OK no se exporta (la plantilla y
-- el bot filtran por estado_pedido).
--
-- Sin precio: Odoo usa la lista de precios del cliente.
--
-- Donar Uno no es cliente: queda fuera cualquier cliente cuyo nombre o
-- nombre_odoo contenga "donar uno" (ej. "Agrícola Donar Uno Spa.").
--
-- fecha_cosecha es TEXT: se lee ISO (YYYY-MM-DD) o MM/DD/YYYY, como guarda
-- AppSheet, y sale DD/MM/YYYY.
--
-- cliente y producto de Ingreso son Ref en AppSheet: el cruce acepta el
-- nombre o el id (cliente_id, id_producto ASH…).
-- =============================================================================

CREATE OR REPLACE VIEW appsheet.odoo_import_venta_pimenton AS
WITH base AS (
    SELECT
        i.id_conteo,
        i.fecha_limpia::timestamp                                     AS fecha_despacho,
        cl.cliente_id,
        NULLIF(TRIM(cl.nombre_odoo), '')                              AS nombre_odoo,
        UPPER(REGEXP_REPLACE(COALESCE(i.numero_patente, ''), '[^A-Za-z0-9]', '', 'g')) AS patente,
        i.nombre_chofer,
        i.rut,
        i.destino,
        CASE
            WHEN i.fecha_cosecha ~ '^\d{4}-\d{2}-\d{2}'
                THEN TO_CHAR(LEFT(i.fecha_cosecha, 10)::date, 'DD/MM/YYYY')
            WHEN i.fecha_cosecha ~ '^\d{1,2}/\d{1,2}/\d{4}'
                THEN TO_CHAR(TO_DATE(SPLIT_PART(i.fecha_cosecha, ' ', 1), 'MM/DD/YYYY'), 'DD/MM/YYYY')
            ELSE i.fecha_cosecha
        END                                                           AS fecha_cosecha,
        dp.id_odoo_producto,
        dp.uom_odoo_id,
        CASE WHEN dp.uom_odoo_id = 128 THEN i.cajas ELSE i.total_unidades END AS cantidad,
        SPLIT_PART(TRIM(cal.calidad), ' ', 1)                         AS calidad,
        REGEXP_REPLACE(TRIM(v.variedad), 'S$', '')                    AS color,
        CASE
            WHEN TRIM(cc.id_odoo) ~ '^[0-9]+$'
                THEN '{"' || TRIM(cc.id_odoo) || '": 100}'
            WHEN TRIM(cc.id_odoo) ~ '^\{\s*"[0-9]+"\s*:\s*100(\.0+)?\s*\}$'
                THEN TRIM(cc.id_odoo)
        END                                                           AS analytic_distribution
      FROM appsheet.despacho_ingreso i
      LEFT JOIN appsheet.despacho_cliente cl
        ON TRIM(i.cliente) IN (TRIM(cl.cliente), TRIM(cl.cliente_id))
      LEFT JOIN appsheet.despacho_cc cc
        ON TRIM(i.producto) IN (TRIM(cc.producto), TRIM(cc.id_producto))
      LEFT JOIN appsheet.despacho_calidad cal
        ON i.calidad IN (cal.id_calidad, cal.calidad)
      LEFT JOIN appsheet.despacho_variedades v
        ON i.variedad IN (v.id_variedad, v.variedad)
      JOIN LATERAL (
            SELECT p.id_odoo_producto, p.uom_odoo_id
              FROM appsheet.despacho_productos p
             WHERE p.calidad = i.calidad
               AND p.producto ILIKE 'PIMENTON%'
             ORDER BY p.id_odoo_producto IS NULL, p.id
             LIMIT 1
      ) dp ON TRUE
     WHERE NULLIF(TRIM(i.cliente), '') IS NOT NULL
       AND COALESCE(cl.cliente, i.cliente) NOT ILIKE '%donar uno%'
       AND COALESCE(cl.nombre_odoo, '') NOT ILIKE '%donar uno%'
       AND i.fecha_limpia IS NOT NULL
),
lineas AS (
    SELECT
        b.*,
        'appsheet_venta_' || TO_CHAR(b.fecha_despacho, 'YYYYMMDD')
            || '_' || COALESCE(b.cliente_id::text, 'sin_cliente')
            || '_' || COALESCE(NULLIF(b.patente, ''), 'sin_patente')  AS pedido_id,
        CASE
            WHEN b.nombre_odoo IS NULL           THEN 'Cliente sin nombre_odoo'
            WHEN b.id_odoo_producto IS NULL      THEN 'Calidad sin producto Odoo'
            WHEN b.uom_odoo_id IS NULL           THEN 'Calidad sin unidad Odoo'
            WHEN b.analytic_distribution IS NULL THEN '⚠ Incompleta'
            WHEN b.patente = ''                  THEN 'Sin patente'
            ELSE 'OK'
        END                                                           AS estado_linea
      FROM base b
     WHERE COALESCE(b.cantidad, 0) > 0
),
filas AS (
    SELECT
        l.pedido_id,
        l.id_conteo,
        l.fecha_despacho,
        l.nombre_odoo,
        l.patente,
        l.estado_linea,
        1                                                             AS tipo_fila,
        'appsheet_venta_linea_' || l.id_conteo                        AS line_id,
        NULL::text                                                    AS display_type,
        l.id_odoo_producto                                            AS product_id,
        CASE WHEN l.uom_odoo_id = 1 THEN 'PIMENTON SUPERMERCADO' ELSE 'PIMENTON MERCADO INTERNO' END
            || E'\nCOLOR: ' || COALESCE(l.color, '')
            || E'\nCALIDAD: ' || COALESCE(l.calidad, '')              AS line_name,
        l.cantidad                                                    AS product_uom_qty,
        l.uom_odoo_id                                                 AS product_uom_id,
        l.analytic_distribution
      FROM lineas l
    UNION ALL
    (SELECT DISTINCT ON (l.pedido_id)
        l.pedido_id,
        NULL,
        l.fecha_despacho,
        l.nombre_odoo,
        l.patente,
        'OK',
        2,
        'appsheet_venta_nota_' || l.pedido_id,
        'line_note',
        NULL,
        'Chofer: ' || COALESCE(l.nombre_chofer, '')
            || ' / RUT: ' || COALESCE(l.rut, '')
            || ' / Patente: ' || l.patente
            || ' / FECHA COSECHA ' || COALESCE(l.fecha_cosecha, '')
            || ' / "FRUTA DE ZONA LIBRE DE LA MOSCA DE LA FRUTA"'
            || ' / DESDE TALAGANTE A ' || COALESCE(l.destino, ''),
        NULL,
        NULL,
        NULL
      FROM lineas l
     ORDER BY l.pedido_id, l.id_conteo)
),
ordenadas AS (
    SELECT
        f.*,
        ROW_NUMBER() OVER (PARTITION BY f.pedido_id ORDER BY f.tipo_fila, f.id_conteo) AS orden_linea,
        MIN(f.fecha_despacho) OVER (PARTITION BY f.pedido_id)        AS fecha_pedido,
        CASE WHEN BOOL_AND(f.estado_linea = 'OK') OVER (PARTITION BY f.pedido_id)
             THEN 'OK' ELSE 'Incompleto' END                          AS estado_pedido
      FROM filas f
)
SELECT
    o.line_id                                                         AS fila_id,
    o.pedido_id,
    o.id_conteo,
    DENSE_RANK() OVER (ORDER BY o.fecha_pedido, o.pedido_id)          AS orden_pedido,
    o.orden_linea,
    o.estado_linea,
    o.estado_pedido,
    CASE WHEN o.orden_linea = 1 THEN o.pedido_id END                  AS order_id,
    CASE WHEN o.orden_linea = 1 THEN o.nombre_odoo END                AS partner_id,
    CASE WHEN o.orden_linea = 1 THEN TO_CHAR(o.fecha_despacho, 'YYYY-MM-DD HH24:MI:SS') END AS date_order,
    CASE WHEN o.orden_linea = 1 THEN o.patente END                    AS client_order_ref,
    CASE WHEN o.orden_linea = 1 THEN 2 END                            AS warehouse_id,
    o.line_id,
    o.display_type,
    o.product_id,
    o.line_name,
    o.product_uom_qty,
    o.product_uom_id,
    o.analytic_distribution
  FROM ordenadas o;
