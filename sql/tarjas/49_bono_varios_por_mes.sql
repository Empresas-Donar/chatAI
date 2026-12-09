-- =============================================================================
-- TARJAS: Varios bonos mensuales del mismo trabajador en el mismo mes
--
-- La UNIQUE (trabajador, mes) rechazaba el segundo bono, y el trigger de
-- insert (versión en producción) devolvía NULL: si el mes ya tenía un bono
-- pendiente lo pisaba, y si estaba aprobado lo dejaba afuera. Cada fila
-- vuelve a copiarse sola a tarjas_pagos: labor 'Bono mensual', tipo Bono (o
-- Tractorista si está en el esquema), fecha = último día del mes, monto en
-- total_trabajado y total_pagar. Editar o borrar un bono toca solo su fila
-- espejo (id_resumen_pagos).
-- =============================================================================

ALTER TABLE appsheet.tarjas_bono_mensual
    DROP CONSTRAINT IF EXISTS uq_tarjas_bono_mensual_trabajador_mes;

CREATE OR REPLACE FUNCTION appsheet.fanout_bono_mensual_insert()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_id_resumen TEXT;
    v_tractorista BOOLEAN;
BEGIN
    NEW.mes := date_trunc('month', NEW.mes)::date;
    NEW.nombre_campo := appsheet.resolve_bono_nombre_campo(NEW.nombre_campo, NEW.id_cc);
    v_id_resumen := substr(md5(random()::text || clock_timestamp()::text), 1, 8);
    SELECT EXISTS (
        SELECT 1
          FROM appsheet.tarjas_esquema_tractorista e
         WHERE e.trabajador = NEW.trabajador
           AND e.desde <= (NEW.mes + INTERVAL '1 month - 1 day')::date
           AND (e.hasta IS NULL OR e.hasta >= NEW.mes)
    ) INTO v_tractorista;

    INSERT INTO appsheet.tarjas_pagos (
        "id_Resumen",
        fecha,
        nombre_campo,
        cuartel_cc,
        labor,
        contratista,
        trabajador,
        rut_trabajador,
        tipo_pago,
        valor_jornada,
        valor_trato,
        base_trato,
        rendimiento,
        horas_extras,
        total_tractor,
        horas_trabajadas,
        total_hora_extra,
        total_jornada,
        total_trato,
        total_trabajado,
        contratista_jornada,
        contratista_trato,
        total_contratista,
        total_pagar,
        estado
    ) VALUES (
        v_id_resumen,
        to_char((NEW.mes + INTERVAL '1 month - 1 day')::date, 'MM/DD/YYYY') || ' 00:00:00',
        NEW.nombre_campo,
        NEW.id_cc,
        'Bono mensual',
        NEW.contratista,
        NEW.trabajador,
        NEW.rut_trabajador,
        CASE WHEN v_tractorista THEN 'Tractorista' ELSE 'Bono' END,
        0,
        0,
        0,
        0,
        0,
        CASE WHEN v_tractorista THEN NEW.monto ELSE 0 END,
        0,
        0,
        0,
        0,
        NEW.monto,
        0,
        0,
        0,
        NEW.monto,
        COALESCE(NEW.estado, 'Pendiente')
    );

    NEW.id_resumen_pagos := v_id_resumen;
    RETURN NEW;
END;
$$;
