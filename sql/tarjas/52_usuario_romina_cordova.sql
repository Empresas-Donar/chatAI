-- =============================================================================
-- TARJAS: Alta de la supervisora Romina Cordova (Zúñiga)
--
-- Crea su usuario de login en la app AppSheet de tarjas.
--
-- appsheet.tarjas_usuarios no tiene PK ni índice único, así que no admite
-- ON CONFLICT. El script solo inserta si no existe ya un usuario con ese
-- nombre y no hace nada si se corre dos veces.
--
-- ID_campo sale de appsheet.tarjas_campo (Zúñiga) y no se escribe a mano.
-- rol usa el mismo texto que ya tienen los otros supervisores.
--
-- La contraseña no va en el repositorio. Se pasa al correr el script:
--   psql ... -v clave='XXXX' -f sql/tarjas/52_usuario_romina_cordova.sql
-- =============================================================================

\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    v_count INTEGER;
BEGIN
    SELECT COUNT(*) INTO v_count
      FROM appsheet.tarjas_campo c
     WHERE lower(translate(c.nombre, 'ñÑúÚ', 'nNuU')) LIKE '%zuniga%';
    IF v_count <> 1 THEN
        RAISE EXCEPTION 'Se esperaba 1 campo Zúñiga en tarjas_campo y hay %', v_count;
    END IF;
END $$;

INSERT INTO appsheet.tarjas_usuarios (id_usuario, "ID_campo", rol, usuario, "contraseña")
SELECT substr(md5(random()::text || clock_timestamp()::text), 1, 8),
       c.id_campo::integer,
       COALESCE(
           (SELECT u.rol
              FROM appsheet.tarjas_usuarios u
             WHERE lower(trim(u.rol)) = 'supervisor'
             GROUP BY u.rol
             ORDER BY COUNT(*) DESC
             LIMIT 1),
           'Supervisor'
       ),
       'Romina Cordova',
       :'clave'
  FROM appsheet.tarjas_campo c
 WHERE lower(translate(c.nombre, 'ñÑúÚ', 'nNuU')) LIKE '%zuniga%'
   AND NOT EXISTS (
       SELECT 1
         FROM appsheet.tarjas_usuarios u
        WHERE lower(trim(u.usuario)) = 'romina cordova'
   );

SELECT id_usuario, "ID_campo", rol, usuario
  FROM appsheet.tarjas_usuarios
 WHERE lower(trim(usuario)) = 'romina cordova';

COMMIT;
