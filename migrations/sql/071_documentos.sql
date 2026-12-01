-- =============================================================================
-- 071 - Documentos para firma (consentimientos y otros)
-- =============================================================================
-- 1. "Documents":        maestro de documentos. Cada uno se redacta en el sistema
--                        (EDITOR) o se carga como archivo PDF.
-- 2. "DocumentStudies":  estudios que exigen cada documento.
-- 3. "OrderDocuments":   documentos ya firmados de cada orden. El PDF firmado se
--                        guarda en MinIO; aquí queda su ubicación y su huella
--                        SHA-256. Los pendientes no se guardan: se calculan con
--                        los estudios vigentes de la orden.
-- 4. Permisos del módulo.
--
-- Solo crea tablas y permisos nuevos: no modifica ni borra datos existentes.
-- Seguro de correr varias veces. Correr ANTES de desplegar el backend nuevo.
-- =============================================================================

BEGIN;

-- 1. Maestro de documentos ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS "Documents" (
    doc_id               SERIAL PRIMARY KEY,
    doc_code             VARCHAR(30)  NOT NULL,
    doc_name             VARCHAR(200) NOT NULL,
    doc_source           VARCHAR(10)  NOT NULL DEFAULT 'EDITOR',
    doc_content          TEXT         NULL,   -- contenido (solo EDITOR)
    doc_file             VARCHAR(500) NULL,   -- objeto en MinIO (solo PDF)
    doc_file_name        VARCHAR(255) NULL,   -- nombre original del archivo
    doc_shared_signature BOOLEAN      NOT NULL DEFAULT TRUE,
    doc_active           BOOLEAN      NOT NULL DEFAULT TRUE,
    doc_version          INTEGER      NOT NULL DEFAULT 1,
    doc_created_by       INTEGER      NULL REFERENCES "AppUsers"(usr_id),
    doc_updated_by       INTEGER      NULL REFERENCES "AppUsers"(usr_id),
    doc_created_at       TIMESTAMP    NOT NULL DEFAULT (now() AT TIME ZONE 'America/Bogota'),
    doc_updated_at       TIMESTAMP    NOT NULL DEFAULT (now() AT TIME ZONE 'America/Bogota'),
    CONSTRAINT ck_documents_source CHECK (
        (doc_source = 'EDITOR' AND doc_content IS NOT NULL) OR
        (doc_source = 'PDF'    AND doc_file    IS NOT NULL)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_documents_code ON "Documents" (upper(doc_code));

COMMENT ON COLUMN "Documents".doc_shared_signature IS
    'TRUE: una sola firma sirve para todos los documentos compartidos de la orden. FALSE: se firma por separado';
COMMENT ON COLUMN "Documents".doc_version IS
    'Aumenta cuando cambia lo que el paciente firma (código, nombre, contenido o archivo)';

-- 2. Estudios de cada documento ------------------------------------------------------
CREATE TABLE IF NOT EXISTS "DocumentStudies" (
    ds_document_id INTEGER NOT NULL REFERENCES "Documents"(doc_id) ON DELETE CASCADE,
    ds_study_id    INTEGER NOT NULL REFERENCES "StudiesLab"(id),
    PRIMARY KEY (ds_document_id, ds_study_id)
);
CREATE INDEX IF NOT EXISTS ix_documentstudies_study ON "DocumentStudies" (ds_study_id);

-- 3. Documentos firmados de la orden ---------------------------------------------------
-- Sin borrado en cascada: un documento con firmas no se puede eliminar.
CREATE TABLE IF NOT EXISTS "OrderDocuments" (
    odoc_id               SERIAL PRIMARY KEY,
    odoc_order_id         INTEGER      NOT NULL REFERENCES "Orders"(o_id),
    odoc_document_id      INTEGER      NOT NULL REFERENCES "Documents"(doc_id),
    odoc_document_code    VARCHAR(30)  NOT NULL,   -- datos tal como se firmaron
    odoc_document_name    VARCHAR(200) NOT NULL,
    odoc_document_version INTEGER      NOT NULL,
    odoc_file             VARCHAR(500) NOT NULL,
    odoc_sha256           CHAR(64)     NOT NULL,
    odoc_signature_group  UUID         NOT NULL,   -- documentos firmados con la misma firma
    odoc_signed_by        INTEGER      NULL REFERENCES "AppUsers"(usr_id),  -- usuario que tomó la firma
    odoc_signed_at        TIMESTAMP    NOT NULL,
    CONSTRAINT uq_orderdocuments_order_document UNIQUE (odoc_order_id, odoc_document_id)
);
CREATE INDEX IF NOT EXISTS ix_orderdocuments_document ON "OrderDocuments" (odoc_document_id);

-- 4. Permisos ------------------------------------------------------------------------
INSERT INTO "Permissions" (p_name, p_description, p_module)
SELECT v.p_name, v.p_description, 'Documents'
FROM (VALUES
    ('Documents:List',      'Ver el maestro de documentos'),
    ('Documents:Create',    'Crear documentos'),
    ('Documents:Update',    'Editar, activar o inactivar documentos'),
    ('Documents:Delete',    'Eliminar documentos sin órdenes asociadas'),
    ('OrderDocuments:List', 'Ver los documentos de una orden'),
    ('OrderDocuments:Sign', 'Tomar la firma de los documentos de una orden')
) AS v(p_name, p_description)
WHERE NOT EXISTS (SELECT 1 FROM "Permissions" p WHERE p.p_name = v.p_name);

-- Asignación inicial:
--  - Maestro: ver      → roles que ven estudios
--  - Maestro: gestión  → roles que editan estudios
--  - En la orden       → roles que abren el detalle de la orden
INSERT INTO "RolPermissions" (rp_rol_id, rp_permission_id, rp_active)
SELECT DISTINCT rp.rp_rol_id, nuevo.p_id, TRUE
FROM "RolPermissions" rp
JOIN "Permissions" base  ON base.p_id = rp.rp_permission_id AND rp.rp_active
JOIN "Permissions" nuevo
  ON (base.p_name = 'StudiesLab:List'       AND nuevo.p_name = 'Documents:List')
  OR (base.p_name = 'StudiesLab:Update'     AND nuevo.p_name IN ('Documents:List', 'Documents:Create', 'Documents:Update', 'Documents:Delete'))
  OR (base.p_name = 'Orders:GetFullDetails' AND nuevo.p_name IN ('OrderDocuments:List', 'OrderDocuments:Sign'))
WHERE NOT EXISTS (SELECT 1 FROM "RolPermissions" x
                  WHERE x.rp_rol_id = rp.rp_rol_id AND x.rp_permission_id = nuevo.p_id);

COMMIT;

-- Verificación -------------------------------------------------------------------------
SELECT p.p_name, string_agg(r.r_name, ', ' ORDER BY r.r_id) AS roles
FROM "Permissions" p
LEFT JOIN "RolPermissions" rp ON rp.rp_permission_id = p.p_id AND rp.rp_active
LEFT JOIN "Rols" r ON r.r_id = rp.rp_rol_id
WHERE p.p_module = 'Documents'
GROUP BY p.p_name
ORDER BY p.p_name;
