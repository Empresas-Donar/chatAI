-- =============================================================================
-- TARJAS: La fecha del bono es la que ingresa el usuario
--
-- mes se guardaba recortado al día 1 y el pago quedaba en el último día del
-- mes. Ahora mes y tarjas_pagos.fecha conservan el día ingresado. Si en una
-- edición el día no cambia, la fecha del pago se mantiene (los de Zúñiga
-- dejados el 8/12/2026 no vuelven al día 1).
-- =============================================================================

CREATE OR REPLACE FUNCTION appsheet.fanout_bono_mensual_insert()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_id_resumen TEXT;
    v_tractorista BOOLEAN;
    v_mes_inicio DATE;
BEGIN
    NEW.nombre_campo := appsheet.resolve_bono_nombre_campo(NEW.nombre_campo, NEW.id_cc);
    v_mes_inicio := date_trunc('month', NEW.mes)::date;
    v_id_resumen := substr(md5(random()::text || clock_timestamp()::text), 1, 8);
    SELECT EXISTS (
        SELECT 1
          FROM appsheet.tarjas_esquema_tractorista e
         WHERE e.trabajador = NEW.trabajador
           AND e.desde <= (v_mes_inicio + INTERVAL '1 month - 1 day')::date
           AND (e.hasta IS NULL OR e.hasta >= v_mes_inicio)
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
        to_char(NEW.mes, 'MM/DD/YYYY') || ' 00:00:00',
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

CREATE OR REPLACE FUNCTION appsheet.fanout_bono_mensual_update()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_tractorista BOOLEAN;
    v_mes_inicio DATE;
BEGIN
    NEW.nombre_campo := appsheet.resolve_bono_nombre_campo(NEW.nombre_campo, NEW.id_cc);
    v_mes_inicio := date_trunc('month', NEW.mes)::date;
    SELECT EXISTS (
        SELECT 1
          FROM appsheet.tarjas_esquema_tractorista e
         WHERE e.trabajador = NEW.trabajador
           AND e.desde <= (v_mes_inicio + INTERVAL '1 month - 1 day')::date
           AND (e.hasta IS NULL OR e.hasta >= v_mes_inicio)
    ) INTO v_tractorista;

    IF NEW.id_resumen_pagos IS NOT NULL THEN
        UPDATE appsheet.tarjas_pagos
        SET fecha          = CASE
                WHEN OLD.mes IS DISTINCT FROM NEW.mes
                THEN to_char(NEW.mes, 'MM/DD/YYYY') || ' 00:00:00'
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
