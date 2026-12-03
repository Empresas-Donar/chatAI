-- =============================================================================
-- TARJAS: la hora de la tarja también llega al pago a trato
--
-- trg_sync_horas_supervisor copiaba las horas del supervisor solo a Al día,
-- porque ahí el monto es valor_jornada × horas. En trato el monto es
-- rendimiento × valor_trato y no se recalcula. La media jornada (4,5 h) se
-- quedaba en la tarja y el pago aprobado seguía en 9 h.
--
-- En trato se acepta aunque el pago ya no coincida con la hora anterior de
-- la tarja (el caso 9 h contra 4,5 h). Al día conserva el filtro de siempre,
-- para no recalcular un día cuya tarifa ya venía dividida por diez.
--
-- Cierre 30/11/2026, HERBI ML SPA / TALAGANTE / CONTROL DE MALEZA MANUAL:
-- 22 filas de trato. Se devuelve la hora a 4,5. No se tocan los montos.
-- Otras semanas con el mismo desfase (agosto, 11–12/11) quedan como están.
-- =============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION appsheet.sync_supervisor_hours_to_pagos()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE
    v_old NUMERIC;
    v_new NUMERIC;
BEGIN
    IF pg_trigger_depth() > 1 THEN
        RETURN NEW;
    END IF;
    IF NEW.horas_trabajadas IS NOT DISTINCT FROM OLD.horas_trabajadas THEN
        RETURN NEW;
    END IF;

    v_old := CASE
        WHEN REPLACE(TRIM(COALESCE(OLD.horas_trabajadas, '')), ',', '.')
             ~ '^[+-]?[0-9]+(\.[0-9]+)?$'
        THEN REPLACE(TRIM(OLD.horas_trabajadas), ',', '.')::numeric
    END;
    v_new := CASE
        WHEN REPLACE(TRIM(COALESCE(NEW.horas_trabajadas, '')), ',', '.')
             ~ '^[+-]?[0-9]+(\.[0-9]+)?$'
        THEN REPLACE(TRIM(NEW.horas_trabajadas), ',', '.')::numeric
    END;
    IF v_new IS NULL THEN
        RETURN NEW;
    END IF;

    -- Al día: solo si el pago todavía trae la hora anterior de la tarja,
    -- o la hora corrida por la coma (7,5 guardada como 75) con tarifa real.
    -- Trato: la hora de la tarja manda, aunque el pago haya quedado en 9 h.
    -- El monto del trato no sale de las horas.
    UPDATE appsheet.tarjas_pagos p
       SET horas_trabajadas = v_new
      FROM appsheet.tarjas_det_supervisor d
     WHERE d.id_supervisor = NEW.id_supervisor
       AND p."id_Resumen" = d.id_detalle
       AND p.horas_trabajadas IS DISTINCT FROM v_new
       AND (
            lower(TRIM(COALESCE(p.tipo_pago, ''))) = 'trato'
            OR (
                lower(TRIM(COALESCE(p.tipo_pago, ''))) IN ('al dia', 'al día')
                AND (
                    p.horas_trabajadas IS NOT DISTINCT FROM v_old
                    OR (
                        v_old IS NOT NULL
                        AND p.horas_trabajadas = v_old * 10
                        AND COALESCE(p.valor_jornada, 0) >= 1000
                    )
                )
            )
       );
    RETURN NEW;
END;
$function$;

COMMENT ON TRIGGER trg_sync_horas_supervisor ON appsheet.tarjas_supervisor IS
'Copia las horas editadas en la tarja del supervisor a los pagos Al día y a trato. En Al día, trg_fix_total_jornada recalcula el monto. En trato el monto no cambia.';

UPDATE appsheet.tarjas_pagos p
   SET horas_trabajadas = 4.5
  FROM appsheet.tarjas_det_supervisor d
  JOIN appsheet.tarjas_supervisor s
    ON s.id_supervisor = d.id_supervisor
 WHERE p."id_Resumen" = d.id_detalle
   AND p.contratista = 'HERBI ML SPA'
   AND p.nombre_campo = 'TALAGANTE'
   AND p.labor = 'CONTROL DE MALEZA  MANUAL'
   AND lower(TRIM(COALESCE(p.tipo_pago, ''))) = 'trato'
   AND p.estado = 'Aprobado'
   AND p.fecha::date = DATE '2026-11-30'
   AND p.horas_trabajadas = 9
   AND REPLACE(TRIM(s.horas_trabajadas), ',', '.') IN ('4.5', '4.50');

COMMIT;
