"""Maestro de documentos para firma."""
import asyncio
import json
import logging
import uuid
from typing import List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.api.schemas import DocumentInput
from app.domains.documents.infrastructure.pdf_builder import (
    DocumentData,
    InvalidPdf,
    SignatureField,
    build_pdf,
    long_date,
    validate_pdf,
)
from app.domains.documents.infrastructure.rich_text import (
    MAX_FIELD_NAME,
    VARIABLES,
    has_text,
    invalid_fields,
    same_text,
    sanitize_html,
    unknown_variables,
)
from utils import minio_client
from utils.timezone import get_bogota_now

logger = logging.getLogger(__name__)

MAX_PDF_BYTES = 10 * 1024 * 1024

# Estudio vigente dentro de una orden vigente (7 = Anulada, 2 = Descartado)
ACTIVE_ORDER_STUDY = """
    COALESCE(o.o_cancelled, 0) = 0 AND COALESCE(o.o_order_state, 1) <> 7
    AND COALESCE(od.od_cancelled, 0) = 0 AND COALESCE(od.od_state, 0) <> 2
"""

SAMPLE_VALUES = {
    "paciente": "NOMBRE DEL PACIENTE",
    "tipo_documento": "Cédula de ciudadanía",
    "documento": "1000000000",
    "fecha_nacimiento": "01/01/1990",
    "edad": "36 años",
    "orden": "000000",
    "estudios": "ESTUDIO DE EJEMPLO",
    "medico": "NOMBRE DEL MÉDICO",
    "empresa": "NOMBRE DE LA EMPRESA",
}


def storage_error(action: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"No fue posible {action} en este momento. Intente de nuevo en unos minutos.",
    )


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)


def _duplicated_code(code: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, f"Ya existe un documento con el código {code}.")


def list_variables() -> List[dict]:
    return [{"name": name, "description": desc} for name, desc in VARIABLES.items()]


async def load_document_file(object_name: str) -> bytes:
    try:
        return await asyncio.to_thread(minio_client.download_document, object_name)
    except Exception:
        logger.exception("No se pudo descargar el documento %s", object_name)
        raise storage_error("abrir el documento")


async def remove_files_quietly(object_names: List[str]) -> None:
    """Limpia archivos que no quedaron asociados a ningún registro."""
    for name in object_names:
        try:
            await asyncio.to_thread(minio_client.remove_document, name)
        except Exception:
            logger.warning("No se pudo limpiar el archivo %s", name, exc_info=True)


async def _get_row(db: AsyncSession, doc_id: int, lock: bool = False):
    row = (await db.execute(
        text('SELECT * FROM "Documents" WHERE doc_id = :id' + (" FOR UPDATE" if lock else "")),
        {"id": doc_id},
    )).mappings().first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El documento no existe o fue eliminado.")
    return row


def read_signatures(value) -> List[dict]:
    """Configuración de firmas. El driver entrega las columnas JSONB como texto."""
    return json.loads(value) if isinstance(value, str) else value


def _signers(signatures: List[dict]) -> list:
    """Quiénes firman, sin importar dónde: moverlas no cambia lo que se firma."""
    return sorted((s["role"], s["label"], s["fingerprint"]) for s in signatures)


# ── Consultas ──

async def list_documents(
    db: AsyncSession, skip: int, limit: int, search: Optional[str], active: Optional[bool]
) -> dict:
    where, params = ["TRUE"], {"skip": skip, "limit": limit}
    if search and search.strip():
        where.append("(strpos(lower(d.doc_name), lower(:search)) > 0 OR strpos(lower(d.doc_code), lower(:search)) > 0)")
        params["search"] = search.strip()
    if active is not None:
        where.append("d.doc_active = :active")
        params["active"] = active
    condition = " AND ".join(where)

    total = (await db.execute(text(f'SELECT count(*) FROM "Documents" d WHERE {condition}'), params)).scalar()
    rows = (await db.execute(text(f"""
        SELECT d.doc_id, d.doc_code, d.doc_name, d.doc_source, d.doc_shared_signature, d.doc_active,
               d.doc_version, d.doc_updated_at,
               (SELECT count(*) FROM "DocumentStudies" ds WHERE ds.ds_document_id = d.doc_id) AS studies_count,
               (SELECT count(*) FROM "OrderDocuments" x
                WHERE x.odoc_document_id = d.doc_id AND x.odoc_annulled_at IS NULL) AS signed_count
        FROM "Documents" d
        WHERE {condition}
        ORDER BY d.doc_name, d.doc_id
        OFFSET :skip LIMIT :limit
    """), params)).mappings().all()
    return {"total": total or 0, "items": [dict(r) for r in rows]}


async def get_document(db: AsyncSession, doc_id: int) -> dict:
    row = await _get_row(db, doc_id)
    studies = (await db.execute(text("""
        SELECT s.id, s.code, s.name
        FROM "DocumentStudies" ds JOIN "StudiesLab" s ON s.id = ds.ds_study_id
        WHERE ds.ds_document_id = :id
        ORDER BY s.name
    """), {"id": doc_id})).mappings().all()
    # Se edita igual que sale en el PDF
    content = sanitize_html(row["doc_content"]) if row["doc_content"] else row["doc_content"]
    signatures = read_signatures(row["doc_signatures"])
    return {**row, "doc_content": content, "doc_signatures": signatures, "studies": [dict(s) for s in studies]}


async def search_studies(db: AsyncSession, search: Optional[str]) -> List[dict]:
    rows = (await db.execute(text("""
        SELECT id, code, name
        FROM "StudiesLab"
        WHERE COALESCE(active, TRUE)
          AND (:search = '' OR strpos(lower(COALESCE(name, '')), lower(:search)) > 0
                            OR strpos(lower(COALESCE(code, '')), lower(:search)) > 0)
        ORDER BY name
        LIMIT 50
    """), {"search": (search or "").strip()})).mappings().all()
    return [dict(r) for r in rows]


# ── Guardar ──

def _clean_content(data: DocumentInput) -> str:
    raw = data.content or ""
    if not has_text(raw):
        raise _invalid("Escriba el contenido del documento.")
    unknown = unknown_variables(raw)
    if unknown:
        names = ", ".join("{{" + v + "}}" for v in unknown)
        raise _invalid(f"El contenido usa variables que no existen: {names}. Use las de la lista.")
    broken = invalid_fields(raw)
    if broken:
        names = ", ".join(f"[[{name}]]" for name in broken)
        raise _invalid(
            f"Revise estos campos por diligenciar: {names}. Bórrelos e insértelos de nuevo con un nombre de "
            f"hasta {MAX_FIELD_NAME} caracteres. El formato debe aplicarse a todo el campo.")
    return sanitize_html(raw)


async def _check_file(file_data: bytes) -> None:
    if len(file_data) > MAX_PDF_BYTES:
        raise _invalid("El PDF supera el tamaño máximo de 10 MB.")
    try:
        await asyncio.to_thread(validate_pdf, file_data)
    except InvalidPdf as exc:
        raise _invalid(str(exc))


async def _upload_template(file_data: bytes) -> str:
    object_name = f"plantillas/{uuid.uuid4().hex}.pdf"
    try:
        return await asyncio.to_thread(minio_client.upload_document, file_data, object_name)
    except Exception:
        logger.exception("No se pudo subir el archivo del documento")
        raise storage_error("guardar el archivo")


async def _save_studies(db: AsyncSession, doc_id: int, study_ids: List[int]) -> None:
    ids = sorted(set(study_ids))
    found = (await db.execute(
        text('SELECT count(*) FROM "StudiesLab" WHERE id = ANY(:ids)'), {"ids": ids}
    )).scalar()
    if found != len(ids):
        raise _invalid("Alguno de los estudios seleccionados ya no existe. Revise la lista.")
    await db.execute(
        text('DELETE FROM "DocumentStudies" WHERE ds_document_id = :id AND NOT (ds_study_id = ANY(:ids))'),
        {"id": doc_id, "ids": ids},
    )
    await db.execute(text("""
        INSERT INTO "DocumentStudies" (ds_document_id, ds_study_id)
        SELECT :id, s.id FROM "StudiesLab" s WHERE s.id = ANY(:ids)
        ON CONFLICT DO NOTHING
    """), {"id": doc_id, "ids": ids})


async def save_document(
    db: AsyncSession,
    data: DocumentInput,
    file_data: Optional[bytes],
    file_name: Optional[str],
    user_id: int,
    doc_id: Optional[int] = None,
) -> dict:
    """Crea (sin doc_id) o actualiza un documento. Lo ya firmado no cambia."""
    current = await _get_row(db, doc_id, lock=True) if doc_id else None

    duplicated = (await db.execute(
        text('SELECT 1 FROM "Documents" WHERE upper(doc_code) = upper(:code) AND doc_id <> :id'),
        {"code": data.code, "id": doc_id or 0},
    )).first()
    if duplicated:
        raise _duplicated_code(data.code)

    signatures = [s.model_dump() for s in data.signatures]
    values = {
        "signatures": json.dumps(signatures),
        "code": data.code, "name": data.name, "source": data.source,
        "shared": data.shared_signature, "active": data.active, "valid_from": data.valid_from,
        "content": None, "file": None, "file_name": None,
        "user": user_id, "now": get_bogota_now(),
    }
    uploaded: List[str] = []
    if data.source == "EDITOR":
        values["content"] = _clean_content(data)
    elif file_data:
        await _check_file(file_data)
        values["file"] = await _upload_template(file_data)
        values["file_name"] = (file_name or "documento.pdf")[-255:]
        uploaded.append(values["file"])
    elif current and current["doc_file"]:
        values["file"], values["file_name"] = current["doc_file"], current["doc_file_name"]
    else:
        raise _invalid("Seleccione el archivo PDF del documento.")

    try:
        if current:
            # Cambiar solo renglones vacíos o espacios no cambia lo que se firma
            changed = any(
                current[f"doc_{key}"] != values[key] for key in ("code", "name", "source", "file")
            ) or not same_text(current["doc_content"] or "", values["content"] or "") \
                or _signers(read_signatures(current["doc_signatures"])) != _signers(signatures)
            await db.execute(text("""
                UPDATE "Documents"
                SET doc_code = :code, doc_name = :name, doc_source = :source, doc_content = :content,
                    doc_file = :file, doc_file_name = :file_name, doc_shared_signature = :shared,
                    doc_active = :active, doc_valid_from = :valid_from,
                    doc_signatures = CAST(:signatures AS jsonb), doc_version = doc_version + :bump,
                    doc_updated_by = :user, doc_updated_at = :now
                WHERE doc_id = :id
            """), {**values, "bump": 1 if changed else 0, "id": doc_id})
        else:
            doc_id = (await db.execute(text("""
                INSERT INTO "Documents" (doc_code, doc_name, doc_source, doc_content, doc_file, doc_file_name,
                                         doc_shared_signature, doc_active, doc_valid_from, doc_signatures, doc_created_by, doc_updated_by,
                                         doc_created_at, doc_updated_at)
                VALUES (:code, :name, :source, :content, :file, :file_name,
                        :shared, :active, :valid_from, CAST(:signatures AS jsonb), :user, :user, :now, :now)
                RETURNING doc_id
            """), values)).scalar_one()
        await _save_studies(db, doc_id, data.study_ids)
        # Se lee antes de confirmar: un fallo posterior no debe parecer un guardado fallido
        result = await get_document(db, doc_id)
    except IntegrityError:
        await db.rollback()
        await remove_files_quietly(uploaded)
        raise _duplicated_code(data.code)
    except Exception:
        await db.rollback()
        await remove_files_quietly(uploaded)
        raise
    await db.commit()
    return result


async def set_active(db: AsyncSession, doc_id: int, active: bool, user_id: int) -> dict:
    await _get_row(db, doc_id, lock=True)
    await db.execute(text("""
        UPDATE "Documents" SET doc_active = :active, doc_updated_by = :user, doc_updated_at = :now
        WHERE doc_id = :id
    """), {"active": active, "user": user_id, "now": get_bogota_now(), "id": doc_id})
    result = await get_document(db, doc_id)
    await db.commit()
    return result


# ── Eliminar ──

async def delete_document(db: AsyncSession, doc_id: int) -> dict:
    """Solo se elimina si ninguna orden lo tiene: ni firmado (aunque esté anulado) ni por sus estudios."""
    row = await _get_row(db, doc_id, lock=True)
    orders = (await db.execute(text(f"""
        SELECT count(*) FROM (
            SELECT odoc_order_id FROM "OrderDocuments" WHERE odoc_document_id = :id
            UNION
            SELECT o.o_id
            FROM "DocumentStudies" ds
            JOIN "OrdersDetails" od ON od.od_study_id = ds.ds_study_id
            JOIN "Orders" o ON o.o_id = od.od_order_id
            WHERE ds.ds_document_id = :id AND {ACTIVE_ORDER_STUDY}
        ) x
    """), {"id": doc_id})).scalar() or 0
    in_use = HTTPException(
        status.HTTP_409_CONFLICT,
        "El documento está asociado a "
        + (f"{orders} {'orden' if orders == 1 else 'órdenes'}" if orders else "una orden")
        + " y no se puede eliminar. Puede inactivarlo para que no se pida en las órdenes.",
    )
    if orders:
        raise in_use
    try:
        await db.execute(text('DELETE FROM "Documents" WHERE doc_id = :id'), {"id": doc_id})
        await db.commit()
    except IntegrityError:   # se firmó mientras se eliminaba
        await db.rollback()
        raise in_use
    if row["doc_file"]:
        await remove_files_quietly([row["doc_file"]])
    return {"success": True, "message": "Documento eliminado."}


# ── Vista previa ──

async def preview_document(
    db: AsyncSession, data: DocumentInput, file_data: Optional[bytes], doc_id: Optional[int]
) -> bytes:
    """PDF con datos de ejemplo, sin guardar nada."""
    from app.domains.documents.application.use_cases.order_document_use_cases import load_logo

    current = await _get_row(db, doc_id) if doc_id else None
    doc = DocumentData(data.code, data.name, current["doc_version"] if current else 1, data.source,
                       valid_from=data.valid_from,
                       signatures=[SignatureField.from_config(s.model_dump()) for s in data.signatures])
    if data.source == "EDITOR":
        doc.content = _clean_content(data)
    elif file_data:
        await _check_file(file_data)
        doc.file = file_data
    elif current and current["doc_file"]:
        doc.file = await load_document_file(current["doc_file"])
    else:
        raise _invalid("Seleccione el archivo PDF del documento.")
    now = get_bogota_now()
    values = {**SAMPLE_VALUES, "fecha": now.strftime("%d/%m/%Y"), "fecha_larga": long_date(now)}
    return await asyncio.to_thread(build_pdf, doc, values, None, await load_logo())
