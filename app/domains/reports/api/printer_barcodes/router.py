from typing import List

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.domains.reports.api.printer_barcodes.schemas import (
    BarcodeStickerRequest,
    BarcodeStickerResponse,
    LabelWorkGroup,
    OrderLabelRequest,
)
from app.domains.reports.application.use_cases.printer_barcodes import barcode_use_cases

router = APIRouter()


@router.post(
    "/printer-barcodes",
    response_model=BarcodeStickerResponse,
    status_code=status.HTTP_200_OK,
    summary="Generar stickers de código de barras para tubos",
    description=(
        "Dado el ID de una orden, genera un PDF con los stickers para marcar los tubos. "
        "Cada sticker incluye: nombre del paciente, número de documento, empresa, edad, "
        "grupo de trabajo, número de orden con sufijo, código de barras del tubo y "
        "las pruebas asociadas al área y tipo de muestra. Si se envía `study_ids` "
        "(opcional), solo se generan los stickers de los tubos donde se encuentran esos "
        "estudios, en vez de todos los tubos de la orden. Con `work_group_id`, cada sticker "
        "lleva solo ese grupo de trabajo y sus estudios sin anular. Con `include_preview` en "
        "false solo se devuelven los ZPL, sin el PDF."
    ),
    tags=["Reports - Barcodes"],
)
async def generate_barcode_stickers(
    request: BarcodeStickerRequest,
    db: AsyncSession = Depends(get_db),
):
    return await barcode_use_cases.generate_barcode_stickers(
        db, request.order_id, request.study_ids, request.work_group_id, request.include_preview
    )


@router.post(
    "/printer-barcodes/{order_id}/order-label",
    response_model=BarcodeStickerResponse,
    summary="Generar solo la etiqueta de la orden, sin las de muestras",
    tags=["Reports - Barcodes"],
    dependencies=[Depends(get_current_user)],
)
async def generate_order_label(order_id: int, request: OrderLabelRequest, db: AsyncSession = Depends(get_db)):
    return await barcode_use_cases.generate_barcode_stickers(
        db, order_id, include_preview=request.include_preview, order_label_only=True
    )


@router.get(
    "/printer-barcodes/{order_id}/work-groups",
    response_model=List[LabelWorkGroup],
    summary="Grupos de trabajo de la orden con etiquetas para imprimir",
    tags=["Reports - Barcodes"],
    dependencies=[Depends(get_current_user)],
)
async def list_label_work_groups(order_id: int, db: AsyncSession = Depends(get_db)):
    return await barcode_use_cases.list_label_work_groups(db, order_id)
