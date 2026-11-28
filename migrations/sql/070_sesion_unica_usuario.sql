-- =============================================================================
-- 070 - Sesión única por usuario
-- =============================================================================
-- Guarda el identificador de la sesión activa de cada usuario. Al iniciar
-- sesión en otro equipo o navegador, el valor cambia y la sesión anterior se
-- cierra automáticamente.
--
-- Solo agrega una columna vacía (NULL = sin sesión registrada). No modifica
-- datos existentes. Seguro de correr varias veces.
-- Mientras no se corra, el sistema funciona como antes (sin sesión única).
-- =============================================================================

BEGIN;

ALTER TABLE "AppUsers" ADD COLUMN IF NOT EXISTS usr_session_id VARCHAR(64) NULL;

COMMENT ON COLUMN "AppUsers".usr_session_id IS 'Sesión activa del usuario (cambia en cada inicio de sesión)';

COMMIT;

-- Verificación
SELECT count(*) AS usuarios, count(usr_session_id) AS con_sesion_registrada FROM "AppUsers";
