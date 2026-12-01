import uuid
from datetime import date, datetime
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, model_validator

# 2 MB de imagen en base64, con margen para el encabezado data:
_MAX_BASE64 = 2_900_000


SignerRole = Literal["PATIENT", "GUARDIAN", "PROFESSIONAL", "WITNESS"]


# ── Maestro ──

class SignaturePosition(BaseModel):
    """Esquina superior izquierda de la firma, como fracción de la página."""
    page: int = Field(1, ge=1, le=5000)
    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)


class SignatureConfig(BaseModel):
    role: SignerRole
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    fingerprint: bool = False
    position: Optional[SignaturePosition] = None


def _default_signatures() -> List[SignatureConfig]:
    return [SignatureConfig(role="PATIENT", label="Firma del paciente", fingerprint=True)]


class DocumentInput(BaseModel):
    """Datos del documento. Llegan como JSON en el campo `data` del formulario."""
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
    source: Literal["EDITOR", "PDF"] = "EDITOR"
    content: Optional[str] = Field(None, max_length=200_000)
    shared_signature: bool = True
    active: bool = True
    valid_from: Optional[date] = None
    study_ids: List[int] = Field(default_factory=list, max_length=5000)
    signatures: List[SignatureConfig] = Field(default_factory=_default_signatures, min_length=1, max_length=4)

    @model_validator(mode="after")
    def _check_signatures(self):
        if len({s.role for s in self.signatures}) != len(self.signatures):
            raise ValueError("Cada firmante se agrega una sola vez")
        if len({s.position is None for s in self.signatures}) > 1:
            raise ValueError("Todas las firmas usan la misma forma de ubicación")
        return self


class DocumentStatusUpdate(BaseModel):
    active: bool


class DocumentListItem(BaseModel):
    doc_id: int
    doc_code: str
    doc_name: str
    doc_source: str
    doc_shared_signature: bool
    doc_active: bool
    doc_version: int
    doc_updated_at: datetime
    studies_count: int
    signed_count: int


class DocumentPage(BaseModel):
    total: int
    items: List[DocumentListItem]


class StudyOption(BaseModel):
    id: int
    code: Optional[str] = None
    name: Optional[str] = None


class DocumentDetail(BaseModel):
    doc_id: int
    doc_code: str
    doc_name: str
    doc_source: str
    doc_content: Optional[str] = None
    doc_file_name: Optional[str] = None
    doc_shared_signature: bool
    doc_active: bool
    doc_version: int
    doc_valid_from: Optional[date] = None
    doc_signatures: List[SignatureConfig]
    studies: List[StudyOption]


class VariableOption(BaseModel):
    name: str
    description: str


class DeleteResponse(BaseModel):
    success: bool
    message: str


# ── Documentos de la orden ──

class Signer(BaseModel):
    role: SignerRole
    label: str
    fingerprint: bool


class FormFieldOption(BaseModel):
    """Campo del texto que se diligencia al firmar."""
    name: str
    required: bool


class OrderDocument(BaseModel):
    id: Optional[int] = None   # registro de la firma, vigente o anulada; None si está pendiente
    document_id: int
    code: str
    name: str
    version: int
    # Pendiente: usa firma compartida. Firmado: su firma se usó en varios documentos
    shared_signature: bool
    signed: bool
    signed_at: Optional[datetime] = None
    signed_by: Optional[str] = None
    signature_group: Optional[uuid.UUID] = None   # documentos firmados con la misma firma
    annulled: bool = False
    annulled_at: Optional[datetime] = None
    annulled_by: Optional[str] = None
    annul_reason: Optional[str] = None
    signers: List[Signer] = []   # quiénes deben firmar (solo pendientes)
    fields: List[FormFieldOption] = []   # campos por diligenciar (solo pendientes)


class AnnulRequest(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=200)   # registros de las firmas
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class FieldAnswer(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    value: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""


class FieldAnswers(BaseModel):
    fields: List[FieldAnswer] = Field(default_factory=list, max_length=1000)


class DocumentVersion(BaseModel):
    document_id: int
    version: int


class SignerCapture(BaseModel):
    role: SignerRole
    # Nombre y documento de quien firma; obligatorio si no es el paciente
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    signature_base64: Optional[str] = Field(None, max_length=_MAX_BASE64)
    fingerprint_base64: Optional[str] = Field(None, max_length=_MAX_BASE64)


class SignRequest(FieldAnswers):
    document_id: int
    # Documentos que se le mostraron al paciente y que quedarán firmados
    documents: List[DocumentVersion] = Field(min_length=1, max_length=200)
    signatures: List[SignerCapture] = Field(min_length=1, max_length=4)
