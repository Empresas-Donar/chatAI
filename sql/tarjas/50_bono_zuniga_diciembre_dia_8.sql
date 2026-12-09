-- =============================================================================
-- TARJAS: Bonos de Zúñiga de diciembre 2026 al 8/12
--
-- AppSheet guarda el mes. El trigger escribe la fecha del pago como el
-- último día (31/12/2026), así que no entran en la semana 2–8/12.
-- Estos 20 quedan el 8/12/2026. Si después se edita el bono y el mes no
-- cambia, la fecha del pago se conserva.
-- =============================================================================

UPDATE appsheet.tarjas_pagos p
SET fecha = '12/08/2026 00:00:00'
FROM appsheet.tarjas_bono_mensual b
WHERE p."id_Resumen" = b.id_resumen_pagos
  AND b.nombre_campo = 'ZUÑIGA'
  AND b.mes = DATE '2026-12-01'
  AND p.labor = 'Bono mensual'
  AND p.fecha::date = DATE '2026-12-31';

CREATE OR REPLACE FUNCTION appsheet.fanout_bono_mensual_update()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_tractorista BOOLEAN;
BEGIN
    NEW.mes := date_trunc('month', NEW.mes)::date;
    NEW.nombre_campo := appsheet.resolve_bono_nombre_campo(NEW.nombre_campo, NEW.id_cc);
    SELECT EXISTS (
        SELECT 1
          FROM appsheet.tarjas_esquema_tractorista e
         WHERE e.trabajador = NEW.trabajador
           AND e.desde <= (NEW.mes + INTERVAL '1 month - 1 day')::date
           AND (e.hasta IS NULL OR e.hasta >= NEW.mes)
    ) INTO v_tractorista;

    IF NEW.id_resumen_pagos IS NOT NULL THEN
        UPDATE appsheet.tarjas_pagos
        SET fecha          = CASE
                WHEN OLD.mes IS DISTINCT FROM NEW.mes
                THEN to_char((NEW.mes + INTERVAL '1 month - 1 day')::date, 'MM/DD/YYYY') || ' 00:00:00'
                ELSE fecha
            END,
            nombre_campo   = NEW.nombre_campo,
            cuartel_cc     = NEW.id_cc,
            contratista    = NEW.contratista,
            trabajador     = NEW.trabajador,
            rut_trabajador = NEW.rut_trabajador,
            tipo_pago       = CASE WHEN v_tractorista THEN 'Tractorista' ELSE 'Bono' END,
            total_tractor   = CASE WHEN v_tractorista THEN NEW.monto ELSE 0 END,
            total_trabajado = NEW.monto,
            total_pagar     = NEW.monto,
            estado          = CASE
                WHEN NEW.estado IS DISTINCT FROM OLD.estado
                THEN COALESCE(NEW.estado, estado)
                ELSE estado
            END
        WHERE "id_Resumen" = NEW.id_resumen_pagos;
    END IF;

    RETURN NEW;
END;
$$;
