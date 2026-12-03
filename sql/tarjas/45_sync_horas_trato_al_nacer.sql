-- =============================================================================
-- TARJAS: la hora del trato se copia también cuando la fila nace
--
-- El sync anterior solo corría al editar la hora de la tarja. Si el pago a
-- trato nace en 9 h y la tarja ya dice 4,5, nadie vuelve a guardar la hora y
-- el reporte queda en jornada completa.
--
-- Tres nacimientos, siempre sin tocar el monto del trato:
--   1. Nace el pago y el vínculo con la tarja ya existe.
--   2. Nace el vínculo después del pago.
--   3. Nace la tarja después del pago y del vínculo.
-- Al día no se toca al nacer: ahí las horas recalculan el monto.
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
    -- En INSERT no hay OLD. En UPDATE, si la hora no cambió, no hay nada que copiar.
    IF TG_OP = 'UPDATE'
       AND NEW.horas_trabajadas IS NOT DISTINCT FROM OLD.horas_trabajadas THEN
        RETURN NEW;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        v_old := CASE
            WHEN REPLACE(TRIM(COALESCE(OLD.horas_trabajadas, '')), ',', '.')
                 ~ '^[+-]?[0-9]+(\.[0-9]+)?$'
            THEN REPLACE(TRIM(OLD.horas_trabajadas), ',', '.')::numeric
        END;
    END IF;
    v_new := CASE
        WHEN REPLACE(TRIM(COALESCE(NEW.horas_trabajadas, '')), ',', '.')
             ~ '^[+-]?[0-9]+(\.[0-9]+)?$'
        THEN REPLACE(TRIM(NEW.horas_trabajadas), ',', '.')::numeric
    END;
    IF v_new IS NULL THEN
        RETURN NEW;
    END IF;

    -- Al día: solo al editar, y solo si el pago todavía trae la hora anterior
    -- de la tarja, o la hora corrida por la coma (7,5 guardada como 75).
    -- Trato: la hora de la tarja manda, al editar y al nacer la tarja.
    UPDATE appsheet.tarjas_pagos p
       SET horas_trabajadas = v_new
      FROM appsheet.tarjas_det_supervisor d
     WHERE d.id_supervisor = NEW.id_supervisor
       AND p."id_Resumen" = d.id_detalle
       AND p.horas_trabajadas IS DISTINCT FROM v_new
       AND (
            lower(TRIM(COALESCE(p.tipo_pago, ''))) = 'trato'
            OR (
                TG_OP = 'UPDATE'
                AND lower(TRIM(COALESCE(p.tipo_pago, ''))) IN ('al dia', 'al día')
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

DROP TRIGGER IF EXISTS trg_sync_horas_supervisor_insert ON appsheet.tarjas_supervisor;

CREATE TRIGGER trg_sync_horas_supervisor_insert
AFTER INSERT ON appsheet.tarjas_supervisor
FOR EACH ROW
EXECUTE FUNCTION appsheet.sync_supervisor_hours_to_pagos();

COMMENT ON TRIGGER trg_sync_horas_supervisor_insert ON appsheet.tarjas_supervisor IS
'Al nacer la tarja, copia sus horas a los pagos a trato ya vinculados. No recalcula el monto.';

CREATE OR REPLACE FUNCTION appsheet.copy_trato_hours_on_pago_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE
    v_horas NUMERIC;
BEGIN
    IF pg_trigger_depth() > 1 THEN
        RETURN NEW;
    END IF;
    IF lower(TRIM(COALESCE(NEW.tipo_pago, ''))) <> 'trato' THEN
        RETURN NEW;
    END IF;

    SELECT CASE
               WHEN REPLACE(TRIM(COALESCE(s.horas_trabajadas, '')), ',', '.')
                    ~ '^[+-]?[0-9]+(\.[0-9]+)?$'
               THEN REPLACE(TRIM(s.horas_trabajadas), ',', '.')::numeric
           END
      INTO v_horas
      FROM appsheet.tarjas_det_supervisor d
      JOIN appsheet.tarjas_supervisor s
        ON s.id_supervisor = d.id_supervisor
     WHERE d.id_detalle = NEW."id_Resumen"
     LIMIT 1;

    IF v_horas IS NOT NULL AND NEW.horas_trabajadas IS DISTINCT FROM v_horas THEN
        NEW.horas_trabajadas := v_horas;
    END IF;
    RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS trg_copy_trato_hours_on_pago_insert ON appsheet.tarjas_pagos;

CREATE TRIGGER trg_copy_trato_hours_on_pago_insert
BEFORE INSERT ON appsheet.tarjas_pagos
FOR EACH ROW
EXECUTE FUNCTION appsheet.copy_trato_hours_on_pago_insert();

COMMENT ON TRIGGER trg_copy_trato_hours_on_pago_insert ON appsheet.tarjas_pagos IS
'Si el pago a trato nace con el vínculo ya creado, toma las horas de la tarja. No cambia el monto.';

CREATE OR REPLACE FUNCTION appsheet.copy_trato_hours_on_link_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
BEGIN
    IF pg_trigger_depth() > 1 THEN
        RETURN NEW;
    END IF;

    UPDATE appsheet.tarjas_pagos p
       SET horas_trabajadas = v.horas
      FROM (
          SELECT CASE
                     WHEN REPLACE(TRIM(COALESCE(s.horas_trabajadas, '')), ',', '.')
                          ~ '^[+-]?[0-9]+(\.[0-9]+)?$'
                     THEN REPLACE(TRIM(s.horas_trabajadas), ',', '.')::numeric
                 END AS horas
            FROM appsheet.tarjas_supervisor s
           WHERE s.id_supervisor = NEW.id_supervisor
      ) v
     WHERE p."id_Resumen" = NEW.id_detalle
       AND lower(TRIM(COALESCE(p.tipo_pago, ''))) = 'trato'
       AND v.horas IS NOT NULL
       AND p.horas_trabajadas IS DISTINCT FROM v.horas;
    RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS trg_copy_trato_hours_on_link_insert ON appsheet.tarjas_det_supervisor;

CREATE TRIGGER trg_copy_trato_hours_on_link_insert
AFTER INSERT ON appsheet.tarjas_det_supervisor
FOR EACH ROW
EXECUTE FUNCTION appsheet.copy_trato_hours_on_link_insert();

COMMENT ON TRIGGER trg_copy_trato_hours_on_link_insert ON appsheet.tarjas_det_supervisor IS
'Al nacer el vínculo, el pago a trato toma las horas de la tarja. No cambia el monto.';

COMMIT;
