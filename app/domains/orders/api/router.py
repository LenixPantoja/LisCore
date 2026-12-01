from datetime import date
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional

from app.core.database import get_db
from app.core.dependencies import require_permission, get_current_user
from app.domains.users.infrastructure.models import AppUser
from app.domains.orders.api.schemas import (
    OrderCreate, OrderUpdate, OrderResponse, OrderPaginatedResponse,
    NextOrderNumberResponse, OrderDetailsPaginatedResponse, OrderFullDetailsResponse,
    OrderCreatedResponse, OrderEditRequest, OrderEditResponse,
    GraficoEvolutivoResponse, CancelStudiesRequest, CancelStudiesResponse,
    OrderFilterRequest, OrderFilterPaginatedResponse,
)
from app.domains.orders.application.use_cases import order_use_cases as use_cases

router = APIRouter()


def _parse_int_list(raw: Optional[list[str]]) -> Optional[list[int]]:
    """
    Convierte valores de query param a una lista de int, aceptando tanto
    lista separada por comas (?param=1,2,3) como el parámetro repetido
    (?param=1&param=2), o una mezcla de ambos.
    """
    if not raw:
        return None
    ids: list[int] = []
    for item in raw:
        for piece in item.split(","):
            piece = piece.strip()
            if not piece:
                continue
            try:
                ids.append(int(piece))
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Valor inválido '{piece}': se esperaba una lista de IDs numéricos.",
                )
    return ids or None

@router.post("/", response_model=OrderCreatedResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(require_permission("Orders:Create"))])
async def create(data: OrderCreate, db: AsyncSession = Depends(get_db),
                 current_user: AppUser = Depends(get_current_user)):
    return await use_cases.create_order(db, data.model_dump(), note_author_id=current_user.usr_id)

@router.get("/", response_model=OrderPaginatedResponse,
            dependencies=[Depends(require_permission("Orders:List"))])
async def list_all(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    order_number: Optional[str] = None,
    patient_document: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    order_state: Optional[int] = None,
    search: Optional[str] = None,
    headquarter_id: Optional[int] = Query(None, description="Filtra por la sede en la que se ingresó la orden"),
    db: AsyncSession = Depends(get_db)
):
    return await use_cases.list_orders(
        db,
        skip,
        limit,
        order_number=order_number,
        patient_document=patient_document,
        start_date=start_date,
        end_date=end_date,
        order_state=order_state,
        search=search,
        headquarter_id=headquarter_id,
    )

@router.get("/next-number", response_model=NextOrderNumberResponse,
            dependencies=[Depends(require_permission("Orders:GetNextNumber"))])
async def get_next_order_number(db: AsyncSession = Depends(get_db)):
    """
    Get the next order number (last order ID + 1).

    Informative endpoint only - does not create an order.
    """
    return await use_cases.get_next_order_number(db)

@router.get("/grafico-evolutivo/patient/{patient_id}/test/{test_id}", response_model=GraficoEvolutivoResponse,
            dependencies=[Depends(require_permission("Orders:GetEvolutionChart"))])
async def get_grafico_evolutivo(
    patient_id: int,
    test_id: int,
    db: AsyncSession = Depends(get_db),
):
    """
    Histórico evolutivo de resultados de un examen para un paciente.
    """
    return await use_cases.get_grafico_evolutivo(db, patient_id, test_id)


@router.get("/{id}", response_model=OrderResponse,
            dependencies=[Depends(require_permission("Orders:GetOne"))])
async def get_one(id: int, db: AsyncSession = Depends(get_db)):
    return await use_cases.get_order_by_id(db, id)

@router.patch("/{id}", response_model=OrderResponse,
              dependencies=[Depends(require_permission("Orders:Update"))])
async def update(id: int, data: OrderUpdate, db: AsyncSession = Depends(get_db)):
    return await use_cases.update_order(db, id, data.model_dump(exclude_unset=True))

@router.put("/{id}", response_model=OrderEditResponse, status_code=status.HTTP_200_OK,
            dependencies=[Depends(require_permission("Orders:Edit"))])
async def edit(
    id: int,
    data: OrderEditRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
):
    """
    Edita campos de una orden y/o agrega nuevos estudios.
    """
    return await use_cases.edit_order(
        db, id, data.model_dump(exclude_unset=True), current_user.usr_id
    )


@router.post("/{id}/cancel-studies", response_model=CancelStudiesResponse, status_code=status.HTTP_200_OK,
             dependencies=[Depends(require_permission("Orders:CancelStudies"))])
async def cancel_studies(
    id: int,
    data: CancelStudiesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
):
    """
    Anula uno o varios estudios de una orden y lo registra en la traza de la orden.
    """
    result = await use_cases.cancel_order_studies(
        db, id, data.study_ids,
        usr_id=current_user.usr_id,
        justification=data.justification,
    )
    return CancelStudiesResponse(
        success=True,
        o_id=id,
        cancelled_detail_ids=result["cancelled_detail_ids"],
        order_cancelled=result["order_cancelled"],
        message=(
            "Todos los estudios anulados. Orden cancelada."
            if result["order_cancelled"]
            else f"{len(result['cancelled_detail_ids'])} estudio(s) anulado(s)."
        ),
    )

@router.get("/by-number/{o_number}/details", response_model=OrderDetailsPaginatedResponse,
            dependencies=[Depends(require_permission("Orders:GetDetails"))])
async def get_order_details_paginated(
    o_number: str,
    skip_labs: int = Query(0, ge=0),
    limit_labs: int = Query(100, ge=1, le=500),
    skip_tests: int = Query(0, ge=0),
    limit_tests: int = Query(100, ge=1, le=500),
    l_state: Optional[int] = Query(None, description="Filtrar analitos por estado de laboratorio (0=Sin Resultados, 1=Pendiente, 2=Con Resultados, 3=Validada, 4=Laboratorio Impreso, 5=Descartado)"),
    work_group_id: Optional[list[str]] = Query(None, description="Filtrar analitos por uno o varios grupos de trabajo del estudio. Acepta lista separada por comas (?work_group_id=1,2,3) y/o el parámetro repetido (?work_group_id=1&work_group_id=2)."),
    db: AsyncSession = Depends(get_db)
):
    """
    Get an order by number with its paginated laboratories and tests.
    """
    work_group_ids = _parse_int_list(work_group_id)
    return await use_cases.get_order_details_paginated_by_number(
        db, o_number, skip_labs, limit_labs, skip_tests, limit_tests,
        l_state=l_state, work_group_ids=work_group_ids,
    )

@router.get("/{id}/full", response_model=OrderFullDetailsResponse,
            dependencies=[Depends(require_permission("Orders:GetFullDetails"))])
async def get_full_order_by_id(id: int, db: AsyncSession = Depends(get_db)):
    """
    Get full details of an order including all non-paginated children arrays.
    """
    return await use_cases.get_full_order_details_by_id(db, id)

@router.post("/filter", response_model=OrderFilterPaginatedResponse,
             dependencies=[Depends(require_permission("Orders:List"))])
async def filter_orders(data: OrderFilterRequest, db: AsyncSession = Depends(get_db)):
    """
    Filtra órdenes por múltiples criterios:
    - Rango de fecha/hora (start_date, end_date sobre o_created_at). Acepta
      solo fecha ("2026-07-28") o fecha y hora en formato de 12 horas
      ("07/28/2026 02:30 PM"). Si end_date viene sin hora, incluye todo ese día.
    - Estados de la orden (1=Ingresada, 2=Pendiente, 3=Con Resultados, 4=Validada, 5=Impresa, 6=Cerrada, 7=Anulada)
    - Grupos de trabajo (lista de IDs de Work_groups)
    - Estudios (lista de IDs de StudiesLab)
    - Sedes (lista de IDs de sede, Order.o_headquarter_id)
    - urgent: true = solo urgentes, false = solo normales, sin valor = todas
    - skip / limit: Paginación (limit por defecto 100, máximo 500).

    Retorna un resultado paginado (total, skip, limit, items), donde cada
    item trae: o_id, o_number, pt_name, pt_number_document.
    """
    return await use_cases.filter_orders(
        db,
        start_date=data.start_date,
        end_date=data.end_date,
        order_states=data.order_states,
        work_group_ids=data.work_group_ids,
        study_ids=data.study_ids,
        headquarter_ids=data.headquarter_ids,
        sort_by_headquarter=data.sort_by_headquarter,
        search=data.search,
        urgent=data.urgent,
        skip=data.skip,
        limit=data.limit,
    )


# ── Notas de la orden (bacteriólogo / laboratorio) ──────────────────────────
# Solo requieren sesión: quien valida resultados debe poder dejar y leer notas.
from pydantic import BaseModel, Field as _Field
from app.domains.orders.infrastructure import order_notes as _order_notes


class OrderNoteCreate(BaseModel):
    text: str = _Field(..., min_length=1, max_length=_order_notes.MAX_LEN)


@router.get("/{id}/notes", status_code=status.HTTP_200_OK)
async def list_order_notes(id: int, db: AsyncSession = Depends(get_db),
                           current_user: AppUser = Depends(get_current_user)):
    """Nota de ingreso + notas del laboratorio, cada una con su autor."""
    return await _order_notes.list_notes(db, id, current_user.usr_id)


@router.post("/{id}/notes", status_code=status.HTTP_201_CREATED)
async def add_order_note(id: int, data: OrderNoteCreate, db: AsyncSession = Depends(get_db),
                         current_user: AppUser = Depends(get_current_user)):
    return await _order_notes.add_note(db, id, current_user.usr_id, data.text)


@router.put("/{id}/notes/{note_id}", status_code=status.HTTP_200_OK)
async def update_order_note(id: int, note_id: int, data: OrderNoteCreate, db: AsyncSession = Depends(get_db),
                            current_user: AppUser = Depends(get_current_user)):
    """Solo el autor puede modificar su nota (queda la traza con el texto anterior)."""
    return await _order_notes.update_note(db, id, note_id, current_user.usr_id, data.text)


@router.delete("/{id}/notes/{note_id}", status_code=status.HTTP_200_OK)
async def delete_order_note(id: int, note_id: int, db: AsyncSession = Depends(get_db),
                            current_user: AppUser = Depends(get_current_user)):
    """Solo el autor puede borrar su nota. La nota de ingreso no se borra desde aquí."""
    return await _order_notes.delete_note(db, id, note_id, current_user.usr_id)
