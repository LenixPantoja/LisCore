"""
Consumo real de un contrato.

El consumo se calcula a partir de las órdenes, no del campo manual
co_value_consumed. Se suman los valores de tarifa de los estudios de las
órdenes que cumplen todo lo siguiente:
  - son de la empresa del contrato;
  - usan una de las tarifas vinculadas al contrato;
  - se crearon dentro de la vigencia de esa vinculación (si tiene fechas);
  - la orden y el estudio no están anulados.
Si una tarifa tiene filas repetidas para un mismo estudio, se toma un solo valor.
"""
from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_CONSUMPTION_SQL = text("""
    WITH tv AS (
        SELECT td_tariff_id, td_studie_id, MAX(td_value) AS value
        FROM "TariffsDetail"
        GROUP BY td_tariff_id, td_studie_id
    )
    SELECT COALESCE(SUM(tv.value), 0)          AS consumed,
           COUNT(DISTINCT o.o_id)              AS orders,
           COUNT(od.od_id)                     AS studies,
           COUNT(od.od_id) FILTER (WHERE tv.value IS NULL) AS studies_without_value
    FROM "Contracts" co
    JOIN "ContractsTariffs" ct ON ct.ct_contract_id = co.co_id
    JOIN "Orders" o
      ON o.o_tariff_id = ct.ct_tariff_id
     AND o.o_enterprise_id = co.co_enterprise_id
     AND COALESCE(o.o_cancelled, 0) = 0
     AND (ct.ct_start_date IS NULL OR o.o_created_at >= ct.ct_start_date)
     AND (ct.ct_end_date   IS NULL OR o.o_created_at <  ct.ct_end_date + 1)
    JOIN "OrdersDetails" od
      ON od.od_order_id = o.o_id
     AND COALESCE(od.od_cancelled, 0) = 0
    LEFT JOIN tv
      ON tv.td_tariff_id = o.o_tariff_id
     AND tv.td_studie_id = od.od_study_id
    WHERE co.co_id = :contract_id
""")


async def get_contract_consumption(db: AsyncSession, contract_id: int) -> dict:
    exists = (await db.execute(
        text('SELECT 1 FROM "Contracts" WHERE co_id = :id'), {"id": contract_id}
    )).first()
    if not exists:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contrato no encontrado.")

    row = (await db.execute(_CONSUMPTION_SQL, {"contract_id": contract_id})).mappings().first()
    return {
        "contract_id": contract_id,
        "consumed": float(row["consumed"] or 0),
        "orders": int(row["orders"] or 0),
        "studies": int(row["studies"] or 0),
        "studies_without_value": int(row["studies_without_value"] or 0),
    }
