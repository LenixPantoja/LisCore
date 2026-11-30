"""
PDF de resultados para el portal (pacientes y empresas).

El portal no debe usar /api/v2/reports/laboratory-results: esa ruta autentica
contra AppUsers (personal del LIS), y el `id` de un token del portal es un
arp_user_id, no un usr_id. Además, no valida a quién pertenece la orden.

Aquí se valida la pertenencia de la orden y se reutiliza el mismo generador v2
(sólo estudios completamente validados).
"""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.app_results_page.domain.constants import ACCESS_TYPE_ENTERPRISE, ACCESS_TYPE_PATIENT
from app.domains.app_results_page.domain.models import AppResultsPage
from app.domains.orders.domain.constants import ORDER_STATE_ANULADA
from app.domains.orders.domain.models import Order
from app.domains.reports.application.use_cases import report_use_cases


async def generate_order_pdf(
    db: AsyncSession,
    arp_user: AppResultsPage,
    order_id: int,
    renderer_host: str,
) -> dict:
    if arp_user.arp_user_access_type == ACCESS_TYPE_PATIENT:
        owner_filter = Order.o_his_id == arp_user.arp_user_origin_id
    elif arp_user.arp_user_access_type == ACCESS_TYPE_ENTERPRISE:
        owner_filter = Order.o_enterprise_id == arp_user.arp_user_origin_id
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tipo de acceso no soportado.")

    allowed_order_id = (
        await db.execute(
            select(Order.o_id).where(
                Order.o_id == order_id,
                owner_filter,
                Order.o_order_state != ORDER_STATE_ANULADA,
            )
        )
    ).scalar_one_or_none()

    # Misma respuesta si no existe o si es ajena: no revelar órdenes de terceros.
    if allowed_order_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Orden no encontrada.")

    return await report_use_cases.generate_laboratory_report_v2(db, allowed_order_id, renderer_host)
