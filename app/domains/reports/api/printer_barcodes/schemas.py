from typing import List, Optional

from pydantic import BaseModel


class BarcodeStickerRequest(BaseModel):
    order_id: int
    study_ids: Optional[List[int]] = None
    work_group_id: Optional[int] = None   # solo las etiquetas de ese grupo de trabajo
    include_preview: bool = True          # False: solo ZPL, sin generar el PDF


class OrderLabelRequest(BaseModel):
    include_preview: bool = False


class LabelWorkGroup(BaseModel):
    """Grupo de trabajo de la orden con etiquetas para imprimir."""
    id: int
    name: str
    samples: List[str]
    studies: List[str]


class BarcodeStickerResponse(BaseModel):
    filename: str
    base64_pdf: str
    order_number: str
    order_id: int
    total_stickers: int
    zpl_codes: List[str]
