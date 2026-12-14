-- =============================================================================
-- TARJAS: Alta de la supervisora Romina Cordova (Zúñiga)
--
-- El login de la app es la columna usuario, con el mismo texto que el resto
-- de supervisores: nombre y apellido (Adelina Jorquera, Carmen Benvides).
-- No es un correo.
--
-- appsheet.tarjas_usuarios no tiene PK ni índice único, así que no admite
-- ON CONFLICT. Si Romina ya está en Zúñiga, no inserta otra fila. Si el
-- mismo nombre ya está en otro campo, el script se detiene.
--
-- ID_campo sale de appsheet.tarjas_campo (Zúñiga). El rol copia el texto
-- que ya tienen los supervisores de ese campo.
--
-- La contraseña no va en el repositorio. Se pasa al correr el script:
--   psql ... -v clave='XXXX' -f sql/tarjas/52_usuario_romina_cordova.sql
-- =============================================================================

\set ON_ERROR_STOP on

\if :{?clave}
\else
\echo Falta la clave. Correr: psql -v clave='XXXX' -f sql/tarjas/52_usuario_romina_cordova.sql
\quit 1
\endif

BEGIN;

-- psql no sustituye :'clave' dentro de DO $$ $$ . Se guarda en la transacción
-- y el bloque la lee. Si la transacción aborta, la clave no queda.
SELECT set_config('tarjas.clave', btrim(:'clave'), true);

DO $$
DECLARE
    field_count INTEGER;
    field_id INTEGER;
    role_name TEXT;
    existing_field INTEGER;
    same_name_count INTEGER;
    login_name TEXT := 'Romina Cordova';
    plain_password TEXT := current_setting('tarjas.clave');
BEGIN
    IF plain_password = '' THEN
        RAISE EXCEPTION 'La clave está vacía';
    END IF;

    SELECT COUNT(*) INTO field_count
      FROM appsheet.tarjas_campo c
     WHERE lower(translate(btrim(c.nombre), 'ñÑúÚ', 'nNuU')) LIKE '%zuniga%';
    IF field_count <> 1 THEN
        RAISE EXCEPTION 'Se esperaba 1 campo Zúñiga en tarjas_campo y hay %', field_count;
    END IF;

    SELECT c.id_campo INTO field_id
      FROM appsheet.tarjas_campo c
     WHERE lower(translate(btrim(c.nombre), 'ñÑúÚ', 'nNuU')) LIKE '%zuniga%';

    SELECT u.rol INTO role_name
      FROM appsheet.tarjas_usuarios u
     WHERE u."ID_campo" = field_id
       AND lower(btrim(u.rol)) = 'supervisor'
     GROUP BY u.rol
     ORDER BY COUNT(*) DESC
     LIMIT 1;
    IF role_name IS NULL THEN
        RAISE EXCEPTION 'Zúñiga no tiene un rol Supervisor para copiar';
    END IF;

    SELECT COUNT(*) INTO same_name_count
      FROM appsheet.tarjas_usuarios u
     WHERE lower(btrim(u.usuario)) = lower(login_name);
    IF same_name_count > 1 THEN
        RAISE EXCEPTION 'Hay % usuarios llamados %', same_name_count, login_name;
    END IF;

    IF same_name_count = 1 THEN
        SELECT u."ID_campo" INTO existing_field
          FROM appsheet.tarjas_usuarios u
         WHERE lower(btrim(u.usuario)) = lower(login_name);
        IF existing_field IS DISTINCT FROM field_id THEN
            RAISE EXCEPTION 'Romina Cordova ya existe en el campo %, no en Zúñiga', existing_field;
        END IF;
        RETURN;
    END IF;

    INSERT INTO appsheet.tarjas_usuarios (id_usuario, "ID_campo", rol, usuario, "contraseña")
    VALUES (
        substr(md5(random()::text || clock_timestamp()::text), 1, 8),
        field_id,
        role_name,
        login_name,
        plain_password
    );
END $$;

SELECT id_usuario, "ID_campo", rol, usuario
  FROM appsheet.tarjas_usuarios
 WHERE lower(btrim(usuario)) = 'romina cordova';

COMMIT;
