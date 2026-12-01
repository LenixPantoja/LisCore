-- =============================================================================
-- 073 - Documentos: anular una firma con justificación y volver a firmar
-- =============================================================================
-- 1. "OrderDocuments": fecha, usuario y motivo de la anulación. La firma anulada
--    y su PDF se conservan; el documento vuelve a quedar pendiente.
-- 2. Una sola firma vigente por orden y documento. Antes la regla contaba todas
--    las firmas e impedía volver a firmar; ahora no cuenta las anuladas.
--
-- El permiso OrderDocuments:Annul lo crea utils/seed_permissions.py; después se
-- asigna a los roles que pueden anular firmas.
--
-- No borra ni modifica registros: las firmas existentes siguen vigentes.
-- Requiere la 071 y la 072. Seguro de correr varias veces.
-- Correr ANTES de desplegar o reiniciar el backend nuevo.
-- =============================================================================

BEGIN;

-- 1. Datos de la anulación -----------------------------------------------------------
ALTER TABLE "OrderDocuments" ADD COLUMN IF NOT EXISTS odoc_annulled_at  TIMESTAMP    NULL;
ALTER TABLE "OrderDocuments" ADD COLUMN IF NOT EXISTS odoc_annulled_by  INTEGER      NULL REFERENCES "AppUsers"(usr_id);
ALTER TABLE "OrderDocuments" ADD COLUMN IF NOT EXISTS odoc_annul_reason VARCHAR(500) NULL;

COMMENT ON COLUMN "OrderDocuments".odoc_annulled_at IS
    'Fecha en que se anuló la firma. NULL: firma vigente';

-- No se puede anular sin usuario ni motivo
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conname = 'ck_orderdocuments_annulled'
                     AND conrelid = '"OrderDocuments"'::regclass) THEN
        ALTER TABLE "OrderDocuments" ADD CONSTRAINT ck_orderdocuments_annulled CHECK (
            (odoc_annulled_at IS NULL AND odoc_annulled_by IS NULL AND odoc_annul_reason IS NULL) OR
            (odoc_annulled_at IS NOT NULL AND odoc_annulled_by IS NOT NULL
             AND odoc_annul_reason IS NOT NULL AND btrim(odoc_annul_reason) <> '')
        );
    END IF;
END $$;

-- 2. Una sola firma vigente por orden y documento ---------------------------------------
CREATE UNIQUE INDEX IF NOT EXISTS ux_orderdocuments_active
    ON "OrderDocuments" (odoc_order_id, odoc_document_id)
    WHERE odoc_annulled_at IS NULL;
-- Las consultas por orden usaban el índice de la regla anterior
CREATE INDEX IF NOT EXISTS ix_orderdocuments_order ON "OrderDocuments" (odoc_order_id);

ALTER TABLE "OrderDocuments" DROP CONSTRAINT IF EXISTS uq_orderdocuments_order_document;

COMMIT;

-- Verificación -------------------------------------------------------------------------
SELECT count(*) AS firmas, count(odoc_annulled_at) AS anuladas
FROM "OrderDocuments";
