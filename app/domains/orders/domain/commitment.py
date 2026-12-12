"""
Fecha de compromiso: cuándo se deben entregar los resultados.

Es la fecha de creación de la orden más los días calendario de
StudiesLab.compromiso_entrega. No se guarda, se calcula; si cambian los días del
estudio, también cambia en las órdenes existentes.

La misma regla está en el reporte "Consulta a Planos" (migración 075) y, para
estimarla al crear o editar una orden, en el frontend (commitment-date.utils.ts).
"""
from datetime import date, timedelta
from typing import Dict, Optional

from app.domains.orders.domain.constants import ORDER_DETAIL_STATE_DESCARTADO


def study_commitment_dates(order) -> Dict[int, date]:
    """
    Fecha de compromiso de cada estudio: {study_id: fecha}. No incluye los estudios
    anulados, descartados o sin días definidos.
    """
    base: Optional[date] = order.o_created_at.date() if order.o_created_at else order.o_date
    if not base or order.o_cancelled:
        return {}
    return {
        detail.od_study_id: base + timedelta(days=detail.study.compromiso_entrega)
        for detail in order.details
        if not detail.od_cancelled
        and detail.od_state != ORDER_DETAIL_STATE_DESCARTADO
        and detail.study
        and detail.study.compromiso_entrega is not None
    }
