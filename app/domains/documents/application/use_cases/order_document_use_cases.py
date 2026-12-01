"""
Documentos de la orden: cuáles le corresponden, cómo se ven y cómo se firman.

Pendientes: documentos activos que exigen los estudios vigentes de la orden. No se
guardan, se calculan; así aplican sin importar cómo entró la orden o si se le
agregaron estudios después.
Firmados: registros de "OrderDocuments" con su PDF en MinIO. No cambian aunque el
documento se edite o se inactive, o el estudio se anule.
Anulados: firmas que se dejaron sin efecto con una justificación. Se conservan con su
PDF y el documento vuelve a quedar pendiente, si la orden aún lo exige.
"""
import asyncio
import hashlib
import logging
import re
import time
import uuid
from typing import Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.documents.api.schemas import AnnulRequest, FieldAnswer, SignRequest
from app.domains.documents.application.use_cases.document_use_cases import (
    ACTIVE_ORDER_STUDY,
    load_document_file,
    read_signatures,
    remove_files_quietly,
    storage_error,
)
from app.domains.documents.infrastructure.pdf_builder import (
    Capture,
    DocumentData,
    InvalidImage,
    Signature,
    SignatureField,
    build_pdf,
    decode_image,
    long_date,
    mark_annulled,
)
from app.domains.documents.infrastructure.rich_text import FormField, field_key, form_fields
from app.domains.traces.constants import OPERATION_ANNUL_ORDER_DOCUMENT, OPERATION_SIGN_ORDER_DOCUMENT
from app.domains.traces.models import AppTrace
from app.domains.users.infrastructure.models import AppUser
from utils import minio_client
from utils.timezone import get_bogota_now

logger = logging.getLogger(__name__)

# Espacio propio para el bloqueo por orden (evita firmas y anulaciones simultáneas)
_SIGN_LOCK = 71001

MIN_ANNUL_REASON = 10

_LOGO: dict = {"data": None, "at": None}
_LOGO_SECONDS = 300


async def load_logo() -> Optional[bytes]:
    """Logo configurado para el laboratorio. Si no está disponible, se omite."""
    now = time.monotonic()
    if _LOGO["at"] is None or now - _LOGO["at"] > _LOGO_SECONDS:
        _LOGO["data"] = await asyncio.to_thread(minio_client.download_resource, settings.PORTAL_LOGO_OBJECT)
        _LOGO["at"] = now
    return _LOGO["data"]


async def _get_order(db: AsyncSession, order_id: int):
    order = (await db.execute(text("""
        SELECT o.o_id, o.o_number, o.o_age,
               (COALESCE(o.o_cancelled, 0) <> 0 OR COALESCE(o.o_order_state, 1) = 7) AS cancelled,
               concat_ws(' ', NULLIF(p.pt_firts_name, ''), NULLIF(p.pt_middle_name, ''),
                              NULLIF(p.pt_last_name, ''), NULLIF(p.pt_second_last_name, '')) AS patient,
               p."pt_Number_document" AS document, p.pt_date_of_birth AS birth,
               dt.dt_name AS document_type, m.med_name AS medic, e.en_name AS enterprise
        FROM "Orders" o
        JOIN "Patients" p ON p.pt_id = o.o_his_id
        LEFT JOIN "DocumentsTypes" dt ON dt.dt_id = p."pt_Document_Type_id"
        LEFT JOIN "Medics" m ON m.med_id = o.o_medic_id
        LEFT JOIN "Enterprises" e ON e.en_id = o.o_enterprise_id
        WHERE o.o_id = :id
    """), {"id": order_id})).mappings().first()
    if not order:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "La orden no existe.")
    return order


async def _get_pending(db: AsyncSession, order_id: int) -> List[dict]:
    """Documentos activos que exige la orden y no tienen una firma vigente."""
    rows = (await db.execute(text(f"""
        SELECT d.doc_id, d.doc_code, d.doc_name, d.doc_version, d.doc_source, d.doc_content, d.doc_file,
               d.doc_valid_from, d.doc_signatures,
               d.doc_shared_signature, string_agg(DISTINCT s.name, ', ' ORDER BY s.name) AS studies
        FROM "Orders" o
        JOIN "OrdersDetails" od ON od.od_order_id = o.o_id
        JOIN "DocumentStudies" ds ON ds.ds_study_id = od.od_study_id
        JOIN "Documents" d ON d.doc_id = ds.ds_document_id AND d.doc_active
        JOIN "StudiesLab" s ON s.id = od.od_study_id
        WHERE o.o_id = :id AND {ACTIVE_ORDER_STUDY}
          AND NOT EXISTS (SELECT 1 FROM "OrderDocuments" x
                          WHERE x.odoc_order_id = o.o_id AND x.odoc_document_id = d.doc_id
                            AND x.odoc_annulled_at IS NULL)
        GROUP BY d.doc_id
        ORDER BY d.doc_name, d.doc_id
    """), {"id": order_id})).mappings().all()
    return [{**r, "doc_signatures": read_signatures(r["doc_signatures"])} for r in rows]


def _values(order, studies: str) -> Dict[str, str]:
    return {
        "paciente": order["patient"],
        "tipo_documento": order["document_type"],
        "documento": order["document"],
        "fecha_nacimiento": order["birth"].strftime("%d/%m/%Y") if order["birth"] else "",
        "edad": order["o_age"],
        "orden": order["o_number"],
        "estudios": studies,
        "medico": order["medic"],
        "empresa": order["enterprise"],
        "fecha": get_bogota_now().strftime("%d/%m/%Y"),
        "fecha_larga": long_date(get_bogota_now()),
    }


def _fields(doc: dict) -> List[FormField]:
    return form_fields(doc["doc_content"] or "") if doc["doc_source"] == "EDITOR" else []


def _answers(fields: List[FieldAnswer]) -> Dict[str, str]:
    return {field_key(f.name): f.value for f in fields if f.value}


async def _document_data(doc: dict, answers: Dict[str, str]) -> DocumentData:
    return DocumentData(
        code=doc["doc_code"], name=doc["doc_name"], version=doc["doc_version"],
        source=doc["doc_source"], content=doc["doc_content"], valid_from=doc["doc_valid_from"],
        signatures=[SignatureField.from_config(s) for s in doc["doc_signatures"]],
        file=await load_document_file(doc["doc_file"]) if doc["doc_source"] == "PDF" else None,
        answers=answers,
    )


async def list_order_documents(db: AsyncSession, order_id: int) -> List[dict]:
    order = await _get_order(db, order_id)
    signed = (await db.execute(text("""
        SELECT x.odoc_id AS id, x.odoc_document_id AS document_id, x.odoc_document_code AS code,
               x.odoc_document_name AS name, x.odoc_document_version AS version,
               x.odoc_signed_at AS signed_at,
               NULLIF(concat_ws(' ', u.usr_first_name, u.usr_last_name), '') AS signed_by,
               x.odoc_signature_group AS signature_group,
               count(*) OVER (PARTITION BY x.odoc_signature_group) > 1 AS shared_signature,
               x.odoc_annulled_at IS NOT NULL AS annulled, x.odoc_annulled_at AS annulled_at,
               NULLIF(concat_ws(' ', a.usr_first_name, a.usr_last_name), '') AS annulled_by,
               x.odoc_annul_reason AS annul_reason
        FROM "OrderDocuments" x
        LEFT JOIN "AppUsers" u ON u.usr_id = x.odoc_signed_by
        LEFT JOIN "AppUsers" a ON a.usr_id = x.odoc_annulled_by
        WHERE x.odoc_order_id = :id
        ORDER BY x.odoc_annulled_at DESC
    """), {"id": order_id})).mappings().all()
    items = [{**row, "signed": True} for row in signed]
    # A una orden anulada no se le piden firmas, pero sus firmados siguen disponibles
    if not order["cancelled"]:
        items += [{
            "document_id": d["doc_id"], "code": d["doc_code"], "name": d["doc_name"],
            "version": d["doc_version"], "shared_signature": d["doc_shared_signature"],
            "signed": False, "signed_at": None, "signed_by": None, "signers": d["doc_signatures"],
            "fields": [{"name": f.name, "required": f.required} for f in _fields(d)],
        } for d in await _get_pending(db, order_id)]
    # Las anuladas van al final, de la más reciente a la más antigua
    annulled = [i for i in items if i.get("annulled")]
    current = [i for i in items if not i.get("annulled")]
    return sorted(current, key=lambda i: (i["name"].lower(), i["document_id"])) + annulled


async def get_order_document_pdf(db: AsyncSession, order_id: int, document_id: int) -> bytes:
    """El PDF con la firma vigente; si está pendiente, la vista previa con los datos de la orden."""
    record_id = (await db.execute(text("""
        SELECT odoc_id FROM "OrderDocuments"
        WHERE odoc_order_id = :order AND odoc_document_id = :doc AND odoc_annulled_at IS NULL
    """), {"order": order_id, "doc": document_id})).scalar()
    if record_id:
        return await get_signed_pdf(db, order_id, record_id)
    return await preview_order_document(db, order_id, document_id, [])


async def get_signed_pdf(db: AsyncSession, order_id: int, record_id: int) -> bytes:
    """El PDF tal como se firmó. Si la firma está anulada, es una copia con la marca ANULADO."""
    signed = (await db.execute(text("""
        SELECT x.odoc_file, x.odoc_sha256, x.odoc_annulled_at AS annulled_at, x.odoc_annul_reason AS reason,
               NULLIF(concat_ws(' ', a.usr_first_name, a.usr_last_name), '') AS annulled_by
        FROM "OrderDocuments" x
        LEFT JOIN "AppUsers" a ON a.usr_id = x.odoc_annulled_by
        WHERE x.odoc_order_id = :order AND x.odoc_id = :id
    """), {"order": order_id, "id": record_id})).mappings().first()
    if not signed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El documento firmado no existe en esta orden.")
    data = await load_document_file(signed["odoc_file"])
    if hashlib.sha256(data).hexdigest() != signed["odoc_sha256"]:
        logger.error("El archivo firmado %s no coincide con el registrado", signed["odoc_file"])
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "El archivo no coincide con el documento que se firmó. Comuníquese con el administrador.",
        )
    if not signed["annulled_at"]:
        return data
    detail = f"Firma anulada el {signed['annulled_at'].strftime('%d/%m/%Y a las %H:%M')}"
    if signed["annulled_by"]:
        detail += f" por {signed['annulled_by'].strip()}"
    return await asyncio.to_thread(mark_annulled, data, f"{detail}. Motivo: {signed['reason']}")


async def annul_signatures(db: AsyncSession, order_id: int, data: AnnulRequest, user: AppUser) -> List[dict]:
    """
    Deja sin efecto las firmas indicadas, todas o ninguna. No borra nada: el registro y
    el PDF se conservan, y el documento se puede firmar de nuevo.
    """
    if len(data.reason) < MIN_ANNUL_REASON:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Escriba la justificación de la anulación (mínimo {MIN_ANNUL_REASON} caracteres).",
        )
    ids = sorted(set(data.ids))
    user_id = user.usr_id
    await db.execute(text("SELECT pg_advisory_xact_lock(:ns, :id)"), {"ns": _SIGN_LOCK, "id": order_id})
    try:
        rows = (await db.execute(text("""
            UPDATE "OrderDocuments"
            SET odoc_annulled_at = :at, odoc_annulled_by = :user, odoc_annul_reason = :reason
            WHERE odoc_order_id = :order AND odoc_id = ANY(:ids) AND odoc_annulled_at IS NULL
            RETURNING odoc_document_code AS code, odoc_document_name AS name,
                      odoc_document_version AS version, odoc_signed_at AS signed_at
        """), {
            "at": get_bogota_now(), "user": user_id, "reason": data.reason, "order": order_id, "ids": ids,
        })).mappings().all()
        if len(rows) != len(ids):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Los documentos de la orden cambiaron y no se anuló ninguna firma. Revise la lista e intente de nuevo.",
            )
        for row in rows:
            db.add(AppTrace(
                usr_id=user_id, order_id=order_id,
                operation_type=OPERATION_ANNUL_ORDER_DOCUMENT,
                operation_description="Anulación de firma de documento",
                notes=f"{row['code']} - {row['name']} (versión {row['version']}), "
                      f"firmado el {row['signed_at'].strftime('%d/%m/%Y a las %H:%M')}. Motivo: {data.reason}",
            ))
        await db.flush()
        result = await list_order_documents(db, order_id)
    except Exception:
        await db.rollback()
        raise
    await db.commit()
    return result


async def preview_order_document(
    db: AsyncSession, order_id: int, document_id: int, fields: List[FieldAnswer]
) -> bytes:
    """El documento pendiente con los datos de la orden y los campos diligenciados, sin firmar."""
    order = await _get_order(db, order_id)
    doc = next((d for d in await _get_pending(db, order_id) if d["doc_id"] == document_id), None)
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El documento ya no corresponde a esta orden.")
    data = await _document_data(doc, _answers(fields))
    return await asyncio.to_thread(build_pdf, data, _values(order, doc["studies"]), None, await load_logo())


def _object_name(order_number: str, doc: dict) -> str:
    def safe(value: str) -> str:
        return re.sub(r"[^A-Za-z0-9-]+", "-", value or "").strip("-") or "sin-codigo"

    # El identificador único evita sobrescribir archivos, aunque varias bases usen el mismo MinIO
    return f"ordenes/{safe(order_number)}/{safe(doc['doc_code'])}_v{doc['doc_version']}_{uuid.uuid4().hex}.pdf"


async def sign_documents(db: AsyncSession, order_id: int, data: SignRequest, user: AppUser) -> List[dict]:
    """
    Firma el documento abierto. Si usa firma compartida, las mismas firmas se aplican a
    los demás pendientes de la orden que también la usan: cada persona firma una vez y
    su firma va en los documentos que la piden. Se firman todos o ninguno.
    """
    captures: Dict[str, Capture] = {}
    try:
        for item in data.signatures:
            capture = Capture(
                await asyncio.to_thread(decode_image, item.signature_base64),
                await asyncio.to_thread(decode_image, item.fingerprint_base64),
                item.name if item.role != "PATIENT" else None,
            )
            if capture.signature or capture.fingerprint:
                captures[item.role] = capture
    except InvalidImage as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{exc} Capture la firma o la huella de nuevo.")

    user_id = user.usr_id
    user_name = " ".join(v for v in (user.usr_first_name, user.usr_last_name) if v) or user.usr_login

    await db.execute(text("SELECT pg_advisory_xact_lock(:ns, :id)"), {"ns": _SIGN_LOCK, "id": order_id})
    order = await _get_order(db, order_id)
    if order["cancelled"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "La orden está anulada y no se puede firmar.")

    pending = await _get_pending(db, order_id)
    main = next((d for d in pending if d["doc_id"] == data.document_id), None)
    if not main:
        raise HTTPException(status.HTTP_409_CONFLICT, "El documento ya fue firmado o ya no corresponde a esta orden.")
    targets = [d for d in pending if d["doc_shared_signature"]] if main["doc_shared_signature"] else [main]

    # Solo se firma lo que se mostró: mismos documentos y mismas versiones
    shown = {(d.document_id, d.version) for d in data.documents}
    if shown != {(d["doc_id"], d["doc_version"]) for d in targets}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Los documentos de la orden cambiaron mientras se tomaba la firma. Ábralos de nuevo, revíselos y firme.",
        )

    # Deben firmar todas las personas que piden los documentos
    signers = {s["role"]: s["label"] for d in targets for s in d["doc_signatures"]}
    for role, label in signers.items():
        if role not in captures:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Falta capturar: {label}.")
        if role != "PATIENT" and not captures[role].name:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Ingrese el nombre de quien firma: {label}.")

    answers = _answers(data.fields)
    for item in (f for d in targets for f in _fields(d)):
        if item.required and field_key(item.name) not in answers:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Falta diligenciar: {item.name}.")

    def mark_for(doc: dict) -> Signature:
        roles = [s["role"] for s in doc["doc_signatures"]]
        return Signature(signed_at, user_name, {role: captures[role] for role in roles})

    signed_at = get_bogota_now()
    logo = await load_logo()
    group = uuid.uuid4()

    # 1. Se generan todos los PDF antes de subir el primero
    files = []
    for doc in targets:
        pdf = await asyncio.to_thread(
            build_pdf, await _document_data(doc, answers), _values(order, doc["studies"]), mark_for(doc), logo
        )
        files.append((doc, _object_name(order["o_number"], doc), pdf))

    # 2. Se suben y se registran; si algo falla, no queda ninguno firmado
    attempted: List[str] = []
    try:
        for doc, object_name, pdf in files:
            attempted.append(object_name)
            try:
                await asyncio.to_thread(minio_client.upload_document, pdf, object_name)
            except Exception:
                logger.exception("No se pudo subir el documento firmado %s", object_name)
                raise storage_error("guardar los documentos firmados (ninguno quedó firmado)")
            await db.execute(text("""
                INSERT INTO "OrderDocuments" (odoc_order_id, odoc_document_id, odoc_document_code,
                    odoc_document_name, odoc_document_version, odoc_file, odoc_sha256,
                    odoc_signature_group, odoc_signed_by, odoc_signed_at)
                VALUES (:order, :doc, :code, :name, :version, :file, :sha, :grp, :user, :at)
            """), {
                "order": order_id, "doc": doc["doc_id"], "code": doc["doc_code"],
                "name": doc["doc_name"], "version": doc["doc_version"], "file": object_name,
                "sha": hashlib.sha256(pdf).hexdigest(), "grp": group,
                "user": user_id, "at": signed_at,
            })
            db.add(AppTrace(
                usr_id=user_id, order_id=order_id,
                operation_type=OPERATION_SIGN_ORDER_DOCUMENT,
                operation_description="Firma de documento de la orden",
                notes=f"{doc['doc_code']} - {doc['doc_name']} (versión {doc['doc_version']})"
                      + ". " + "; ".join(
                          s["label"] + (f": {captures[s['role']].name}" if captures[s["role"]].name else "")
                          for s in doc["doc_signatures"])
                      + (f". Firma compartida en {len(targets)} documentos" if len(targets) > 1 else ""),
            ))
        await db.flush()
        result = await list_order_documents(db, order_id)
    except IntegrityError:
        await db.rollback()
        await remove_files_quietly(attempted)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Los documentos de la orden cambiaron mientras se tomaba la firma. Ábralos de nuevo, revíselos y firme.",
        )
    except Exception:
        await db.rollback()
        await remove_files_quietly(attempted)
        raise
    # Fuera del bloque a propósito: si la conexión se corta al confirmar no se sabe si
    # quedó guardado, y borrar los archivos podría dejar firmas sin su PDF
    await db.commit()
    return result
