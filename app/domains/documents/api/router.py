from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_permission
from app.domains.documents.api.schemas import (
    AnnulRequest,
    DeleteResponse,
    DocumentDetail,
    DocumentInput,
    DocumentPage,
    DocumentStatusUpdate,
    FieldAnswers,
    OrderDocument,
    SignRequest,
    StudyOption,
    VariableOption,
)
from app.domains.documents.application.use_cases import document_use_cases as documents
from app.domains.documents.application.use_cases import order_document_use_cases as order_documents
from app.domains.users.infrastructure.models import AppUser

router = APIRouter(redirect_slashes=False)
order_router = APIRouter(redirect_slashes=False)

_FIELD_MESSAGES = {
    "code": "Ingrese el código del documento (máximo 30 caracteres).",
    "name": "Ingrese el nombre del documento (entre 3 y 200 caracteres).",
    "content": "El contenido del documento es demasiado extenso.",
    "signatures": "Revise las firmas: cada una necesita su texto (máximo 60 caracteres) y una ubicación válida.",
    "valid_from": "Revise la fecha de vigencia del documento.",
}


def _parse_input(data: str = Form(..., description="Datos del documento en JSON")) -> DocumentInput:
    try:
        return DocumentInput.model_validate_json(data)
    except ValidationError as exc:
        loc = exc.errors()[0]["loc"]
        message = _FIELD_MESSAGES.get(loc[0] if loc else "", "Revise los datos del documento.")
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, message)


async def _read_file(file: Optional[UploadFile]) -> Optional[bytes]:
    if file is None:
        return None
    # Un byte de más basta para detectar que supera el máximo, sin cargarlo completo
    data = await file.read(documents.MAX_PDF_BYTES + 1)
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "El archivo está vacío.")
    return data


def _pdf_response(data: bytes) -> Response:
    return Response(data, media_type="application/pdf", headers={
        "Cache-Control": "no-store",
        "Content-Disposition": 'inline; filename="documento.pdf"',
    })


# ═════════ Maestro de documentos ═════════

@router.get("", response_model=DocumentPage, dependencies=[Depends(require_permission("Documents:List"))])
async def list_documents(
    skip: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=200),
    search: Optional[str] = Query(None, max_length=100),
    active: Optional[bool] = None,
    db: AsyncSession = Depends(get_db),
):
    return await documents.list_documents(db, skip, limit, search, active)


@router.get("/variables", response_model=List[VariableOption],
            dependencies=[Depends(require_permission("Documents:List"))])
async def list_variables():
    """Variables que se pueden usar en el contenido de un documento."""
    return documents.list_variables()


@router.get("/study-options", response_model=List[StudyOption],
            dependencies=[Depends(require_permission("Documents:List"))])
async def study_options(
    search: Optional[str] = Query(None, max_length=100),
    db: AsyncSession = Depends(get_db),
):
    """Estudios activos para asociar a un documento (máximo 50 por búsqueda)."""
    return await documents.search_studies(db, search)


@router.post("/preview", response_class=Response,
             dependencies=[Depends(require_permission("Documents:List"))])
async def preview_document(
    data: DocumentInput = Depends(_parse_input),
    file: Optional[UploadFile] = File(None),
    document_id: Optional[int] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """PDF con datos de ejemplo. No guarda nada."""
    return _pdf_response(await documents.preview_document(db, data, await _read_file(file), document_id))


@router.get("/{doc_id}", response_model=DocumentDetail,
            dependencies=[Depends(require_permission("Documents:List"))])
async def get_document(doc_id: int, db: AsyncSession = Depends(get_db)):
    return await documents.get_document(db, doc_id)


@router.post("", response_model=DocumentDetail, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_permission("Documents:Create"))])
async def create_document(
    data: DocumentInput = Depends(_parse_input),
    file: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db),
    user: AppUser = Depends(get_current_user),
):
    return await documents.save_document(
        db, data, await _read_file(file), file.filename if file else None, user.usr_id
    )


@router.put("/{doc_id}", response_model=DocumentDetail,
            dependencies=[Depends(require_permission("Documents:Update"))])
async def update_document(
    doc_id: int,
    data: DocumentInput = Depends(_parse_input),
    file: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db),
    user: AppUser = Depends(get_current_user),
):
    """Lo ya firmado no cambia. Si cambia lo que se firma, aumenta la versión."""
    return await documents.save_document(
        db, data, await _read_file(file), file.filename if file else None, user.usr_id, doc_id
    )


@router.patch("/{doc_id}/status", response_model=DocumentDetail,
              dependencies=[Depends(require_permission("Documents:Update"))])
async def update_status(
    doc_id: int,
    data: DocumentStatusUpdate,
    db: AsyncSession = Depends(get_db),
    user: AppUser = Depends(get_current_user),
):
    return await documents.set_active(db, doc_id, data.active, user.usr_id)


@router.delete("/{doc_id}", response_model=DeleteResponse,
               dependencies=[Depends(require_permission("Documents:Delete"))])
async def delete_document(doc_id: int, db: AsyncSession = Depends(get_db)):
    """Responde 409 si alguna orden tiene el documento, firmado o pendiente."""
    return await documents.delete_document(db, doc_id)


# ═════════ Documentos de la orden ═════════

@order_router.get("/{order_id}", response_model=List[OrderDocument],
                  dependencies=[Depends(require_permission("OrderDocuments:List"))])
async def list_order_documents(order_id: int, db: AsyncSession = Depends(get_db)):
    return await order_documents.list_order_documents(db, order_id)


@order_router.get("/{order_id}/{document_id}/pdf", response_class=Response,
                  dependencies=[Depends(require_permission("OrderDocuments:List"))])
async def get_order_document_pdf(order_id: int, document_id: int, db: AsyncSession = Depends(get_db)):
    """El PDF con la firma vigente; si está pendiente, la vista previa con los datos de la orden."""
    return _pdf_response(await order_documents.get_order_document_pdf(db, order_id, document_id))


@order_router.get("/{order_id}/signed/{record_id}/pdf", response_class=Response,
                  dependencies=[Depends(require_permission("OrderDocuments:List"))])
async def get_signed_pdf(order_id: int, record_id: int, db: AsyncSession = Depends(get_db)):
    """El PDF de una firma. Si está anulada, lleva la marca ANULADO y el motivo."""
    return _pdf_response(await order_documents.get_signed_pdf(db, order_id, record_id))


@order_router.post("/{order_id}/signed/annul", response_model=List[OrderDocument],
                   dependencies=[Depends(require_permission("OrderDocuments:Annul"))])
async def annul_signatures(
    order_id: int,
    data: AnnulRequest,
    db: AsyncSession = Depends(get_db),
    user: AppUser = Depends(get_current_user),
):
    """Anula firmas con justificación. Se conservan con su PDF y el documento se puede firmar de nuevo."""
    return await order_documents.annul_signatures(db, order_id, data, user)


@order_router.post("/{order_id}/{document_id}/preview", response_class=Response,
                   dependencies=[Depends(require_permission("OrderDocuments:List"))])
async def preview_order_document(
    order_id: int, document_id: int, data: FieldAnswers, db: AsyncSession = Depends(get_db)
):
    """Vista previa del documento pendiente con los campos diligenciados. No guarda nada."""
    return _pdf_response(await order_documents.preview_order_document(db, order_id, document_id, data.fields))


@order_router.post("/{order_id}/sign", response_model=List[OrderDocument],
                   dependencies=[Depends(require_permission("OrderDocuments:Sign"))])
async def sign_order_documents(
    order_id: int,
    data: SignRequest,
    db: AsyncSession = Depends(get_db),
    user: AppUser = Depends(get_current_user),
):
    """Firma el documento y, si usa firma compartida, los demás pendientes compartidos."""
    return await order_documents.sign_documents(db, order_id, data, user)
