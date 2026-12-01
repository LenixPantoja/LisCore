-- =============================================================================
-- 072 - Documentos: "Vigente desde" y configuración de firmas
-- =============================================================================
-- 1. doc_valid_from: fecha que se muestra en la cabecera del formato. Los
--    documentos existentes quedan sin fecha hasta que se les asigne una.
-- 2. doc_signatures: quiénes firman el documento y dónde va cada firma. Los
--    documentos existentes siguen con la firma del paciente al final.
--
-- Solo agrega columnas: no borra datos ni cambia los documentos ya firmados.
-- Requiere la 071. Seguro de correr varias veces.
-- Correr ANTES de desplegar o reiniciar el backend nuevo.
-- =============================================================================

BEGIN;

ALTER TABLE "Documents" ADD COLUMN IF NOT EXISTS doc_valid_from DATE NULL;

ALTER TABLE "Documents" ADD COLUMN IF NOT EXISTS doc_signatures JSONB NOT NULL
    DEFAULT '[{"role": "PATIENT", "label": "Firma del paciente", "fingerprint": true, "position": null}]'::jsonb;

COMMENT ON COLUMN "Documents".doc_valid_from IS
    'Fecha desde la que rige el documento. Cambiarla no aumenta la versión';
COMMENT ON COLUMN "Documents".doc_signatures IS
    'Firmantes: role, label, fingerprint (espacio de huella) y position (page, x, y como fracción de la página; null = al final)';
COMMENT ON COLUMN "Documents".doc_version IS
    'Aumenta cuando cambia lo que se firma (código, nombre, contenido, archivo o firmantes)';

COMMIT;

-- Verificación
SELECT doc_code, doc_name, doc_version, doc_valid_from, doc_signatures
FROM "Documents"
ORDER BY doc_code;
