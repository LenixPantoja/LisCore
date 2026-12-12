-- =============================================================================
-- 074 - Compromiso de entrega por estudio
-- =============================================================================
-- "StudiesLab".compromiso_entrega: días que tarda la entrega del resultado.
--
--   0    = se entrega el mismo día
--   NULL = sin compromiso definido (así quedan los estudios existentes)
--
-- Solo agrega una columna vacía; no modifica ni borra datos existentes.
-- Seguro de correr varias veces.
-- IMPORTANTE: correr ANTES de reiniciar o desplegar el backend. Sin la columna
-- fallan todas las pantallas que consultan estudios (órdenes, laboratorio, etc.).
-- =============================================================================

BEGIN;

ALTER TABLE "StudiesLab" ADD COLUMN IF NOT EXISTS compromiso_entrega INTEGER NULL;

ALTER TABLE "StudiesLab" DROP CONSTRAINT IF EXISTS ck_studieslab_compromiso_entrega;
ALTER TABLE "StudiesLab" ADD CONSTRAINT ck_studieslab_compromiso_entrega
    CHECK (compromiso_entrega IS NULL OR compromiso_entrega BETWEEN 0 AND 365);

COMMENT ON COLUMN "StudiesLab".compromiso_entrega IS
    'Días para entregar el resultado (0 = el mismo día, NULL = sin compromiso definido)';

COMMIT;

-- Verificación
SELECT count(*) AS estudios, count(compromiso_entrega) AS con_compromiso
FROM "StudiesLab";
