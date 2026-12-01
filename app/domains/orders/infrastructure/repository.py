from typing import List, Optional, Tuple, Sequence
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from sqlalchemy.orm import selectinload, joinedload, contains_eager
from app.domains.orders.domain.models import Order, OrdersDetail
from datetime import date, datetime, timedelta

class OrderRepository:
    @staticmethod
    async def create(db: AsyncSession, data: dict) -> Order:
        new_order = Order(**data)
        db.add(new_order)
        return new_order

    @staticmethod
    async def get_paginated(
        db: AsyncSession,
        skip: int = 0,
        limit: int = 100,
        order_number: Optional[str] = None,
        patient_document: Optional[str] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        order_state: Optional[int] = None,
        search: Optional[str] = None,
        headquarter_id: Optional[int] = None,
    ) -> Tuple[Sequence[Order], int]:
        from sqlalchemy import or_
        from app.domains.patients.domain.models import Patient

        # 1. Base query con relaciones
        needs_patient_join = bool(patient_document or search)
        query = select(Order).options(
            selectinload(Order.patient),
            selectinload(Order.service),
            selectinload(Order.diagnosis),
            selectinload(Order.enterprise),
            selectinload(Order.schooling),
            selectinload(Order.tariff)
        )

        if needs_patient_join:
            query = query.join(Patient, Order.o_his_id == Patient.pt_id)

        # 2. search global: número de orden, autorización, documento o nombre del paciente
        if search:
            query = query.filter(
                or_(
                    Order.o_number.ilike(f"%{search}%"),
                    Order.o_autorizacion.ilike(f"%{search}%"),
                    Patient.pt_Number_document.ilike(f"%{search}%"),
                    Patient.pt_firts_name.ilike(f"%{search}%"),
                    Patient.pt_middle_name.ilike(f"%{search}%"),
                    Patient.pt_last_name.ilike(f"%{search}%"),
                    Patient.pt_second_last_name.ilike(f"%{search}%"),
                )
            )

        # 3. Filtros específicos por campo
        if order_number:
            query = query.filter(Order.o_number.ilike(f"%{order_number}%"))

        if patient_document:
            query = query.filter(Patient.pt_Number_document.ilike(f"%{patient_document}%"))

        # 4. Filtros de rango
        if start_date:
            query = query.filter(Order.o_date >= start_date)

        if end_date:
            query = query.filter(Order.o_date <= end_date)

        if order_state is not None:
            query = query.filter(Order.o_order_state == order_state)

        # Sede en la que se ingresó la orden
        if headquarter_id is not None:
            query = query.filter(Order.o_headquarter_id == headquarter_id)

        # 5. Conteo total
        count_stmt = select(func.count()).select_from(query.subquery())
        total = (await db.execute(count_stmt)).scalar() or 0

        # 6. Resultados paginados
        result = await db.execute(query.offset(skip).limit(limit).order_by(Order.o_id.desc()))
        return result.scalars().all(), total

    @staticmethod
    async def get_by_id(db: AsyncSession, o_id: int) -> Optional[Order]:
        from app.domains.enterprises.domain.models import Enterprise
        result = await db.execute(
            select(Order).filter(Order.o_id == o_id).options(
                selectinload(Order.patient),
                selectinload(Order.service),
                selectinload(Order.diagnosis),
                selectinload(Order.enterprise).selectinload(Enterprise.regimen),
                selectinload(Order.enterprise).selectinload(Enterprise.classification),
                selectinload(Order.enterprise).selectinload(Enterprise.document_type),
                selectinload(Order.enterprise).selectinload(Enterprise.city),
                selectinload(Order.enterprise).selectinload(Enterprise.liability_type),
                selectinload(Order.schooling),
                selectinload(Order.tariff),
                selectinload(Order.details).selectinload(OrdersDetail.study)
            )
        )
        return result.scalars().first()

    @staticmethod
    async def update(db: AsyncSession, o_id: int, update_data: dict) -> Optional[Order]:
        order = await db.get(Order, o_id)
        if order:
            for key, value in update_data.items():
                setattr(order, key, value)
            await db.commit()
            await db.refresh(order)
        return order

    @staticmethod
    def _state_filter(
        order_states: list[int],
        work_group_ids: Optional[list[int]],
        study_ids: Optional[list[int]],
    ):
        """
        Condición de estado del filtro de órdenes, evaluada por analito.

        Pendiente, Con Resultados y Validada se miran en los analitos de la orden
        (solo los del área/estudio si se filtra por ellos; nunca estudios anulados):
          - Pendiente (2): algún analito requerido sin resultado.
          - Con Resultados (3): algún analito con resultado sin validar (l_state 2).
          - Validada (4): todos los analitos requeridos validados o impresos.
        "Requerido" sigue order_state_logic: si el estudio no marca pruebas
        requeridas, cuentan todas; Descartado cuenta como resuelto.
        Ingresada, Impresa, Cerrada y Anulada siguen siendo el estado de la orden.
        Varios estados se combinan con O: la orden aparece si cumple cualquiera.
        """
        from sqlalchemy import and_, exists, not_
        from sqlalchemy.orm import aliased
        from app.domains.laboratories.domain.models import Laboratory
        from app.domains.studieslab.domain.models import StudiesLab, StudiesTestDetail
        from app.domains.orders.domain.constants import (
            ORDER_STATE_INGRESADA, ORDER_STATE_PENDIENTE, ORDER_STATE_CON_RESULTADOS, ORDER_STATE_VALIDADA,
        )
        from app.domains.orders.domain.order_state_logic import (
            LAB_STATES_WITH_RESULTS, LAB_STATES_VALIDATED_OR_BEYOND,
        )
        from app.domains.laboratories.domain.constants import LABORATORY_STATE_CON_RESULTADOS

        result_states = {ORDER_STATE_PENDIENTE, ORDER_STATE_CON_RESULTADOS, ORDER_STATE_VALIDADA}
        conditions = []
        order_level = [s for s in order_states if s not in result_states]
        if order_level:
            conditions.append(Order.o_order_state.in_(order_level))

        scoped = [s for s in order_states if s in result_states]
        if scoped:
            def area_labs(extra, required_only=True):
                """EXISTS de un analito del área/estudio en la orden que cumple `extra`."""
                lab, det, std = aliased(Laboratory), aliased(OrdersDetail), aliased(StudiesLab)
                req, lab2, req2 = aliased(StudiesTestDetail), aliased(Laboratory), aliased(StudiesTestDetail)
                is_required = exists().where(
                    req.studies_id == det.od_study_id, req.tests_id == lab.l_test_id, req.is_required.is_(True))
                study_has_required = exists().where(
                    lab2.l_order_detail_id == det.od_id,
                    req2.studies_id == det.od_study_id, req2.tests_id == lab2.l_test_id, req2.is_required.is_(True))
                conds = [
                    lab.l_order_detail_id == det.od_id,
                    det.od_order_id == Order.o_id,
                    det.od_cancelled == 0,
                    std.id == det.od_study_id,
                ]
                if required_only:
                    conds.append(or_(is_required, not_(study_has_required)))
                if work_group_ids:
                    conds.append(std.work_groups_id.in_(work_group_ids))
                if study_ids:
                    conds.append(std.id.in_(study_ids))
                if extra is not None:
                    conds.append(extra(lab))
                return exists().where(and_(*conds))

            has_labs = area_labs(None)
            missing_result = area_labs(lambda l: or_(l.l_state.is_(None), l.l_state.not_in(LAB_STATES_WITH_RESULTS)))
            not_validated = area_labs(lambda l: or_(l.l_state.is_(None), l.l_state.not_in(LAB_STATES_VALIDATED_OR_BEYOND)))

            # Cualquier analito (requerido o no) con resultado esperando validación
            awaiting_validation = area_labs(
                lambda l: l.l_state == LABORATORY_STATE_CON_RESULTADOS, required_only=False)

            by_state = {
                ORDER_STATE_PENDIENTE: missing_result,
                ORDER_STATE_CON_RESULTADOS: awaiting_validation,
                ORDER_STATE_VALIDADA: and_(has_labs, not_(not_validated)),
            }
            # Se incluye Ingresada: la interfaz de los equipos escribe resultados
            # directo en Laboratories sin actualizar o_order_state, así que una
            # orden con resultados del analizador puede seguir en 1.
            conditions.append(and_(
                Order.o_order_state.in_(result_states | {ORDER_STATE_INGRESADA}),
                or_(*(by_state[s] for s in scoped)),
            ))

        return or_(*conditions)

    @staticmethod
    async def get_filtered_orders(
        db: AsyncSession,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        order_states: Optional[list[int]] = None,
        work_group_ids: Optional[list[int]] = None,
        study_ids: Optional[list[int]] = None,
        headquarter_ids: Optional[list[int]] = None,
        sort_by_headquarter: bool = False,
        search: Optional[str] = None,
        urgent: Optional[bool] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> Tuple[Sequence[Order], int, int]:
        """
        Filtra órdenes por fecha/hora (o_created_at), estado, grupo de trabajo,
        estudios y sede. Retorna una lista plana de Order con patient cargado,
        paginada, junto con el total de urgentes y el de normales que coinciden
        con el filtro. Con `urgent`, la lista trae solo las urgentes
        (o_priority > 0: urgente y muy urgente) o solo las normales; los
        totales siempre son de ambas.
        La relación con OrdersDetail → StudiesLab se usa para filtrar por
        work_group_ids y study_ids. headquarter_ids filtra directo por
        Order.o_headquarter_id (sede en la que se ingresó la orden).
        """
        from app.domains.patients.domain.models import Patient
        from app.domains.studieslab.domain.models import StudiesLab

        query = select(Order).options(
            selectinload(Order.patient)
        )

        # Join con Patient siempre (para devolver pt_name)
        query = query.join(Patient, Order.o_his_id == Patient.pt_id)

        # Filtros de fecha/hora
        if start_date:
            query = query.filter(Order.o_created_at >= start_date)
        if end_date:
            # Si viene sin componente de hora (p.ej. solo "2026-07-28"), se
            # interpreta como "hasta el final de ese día" en vez de excluir
            # todo lo que no caiga exactamente a las 00:00:00.
            if end_date.time() == datetime.min.time():
                effective_end_date = end_date + timedelta(days=1)
                query = query.filter(Order.o_created_at < effective_end_date)
            else:
                query = query.filter(Order.o_created_at <= end_date)

        # Filtro de estados: Pendiente / Con Resultados / Validada se evalúan por
        # analito (del área/estudio si se filtra por ellos). Ver _state_filter.
        if order_states:
            query = query.filter(OrderRepository._state_filter(order_states, work_group_ids, study_ids))

        # Filtro de sede (columna directa en Order, sin JOIN)
        if headquarter_ids:
            query = query.filter(Order.o_headquarter_id.in_(headquarter_ids))

        # Búsqueda en todas las páginas: número de orden, documento o nombre del paciente
        if search and search.strip():
            term = f"%{search.strip()}%"
            query = query.filter(or_(
                Order.o_number.ilike(term),
                Patient.pt_Number_document.ilike(term),
                func.concat_ws(' ', Patient.pt_firts_name, Patient.pt_middle_name,
                               Patient.pt_last_name, Patient.pt_second_last_name).ilike(term),
            ))

        # Filtros de grupo de trabajo y/o estudio requieren JOIN con OrdersDetails → StudiesLab
        needs_detail_join = bool(work_group_ids or study_ids)
        if needs_detail_join:
            query = query.join(OrdersDetail, OrdersDetail.od_order_id == Order.o_id)
            query = query.join(StudiesLab, StudiesLab.id == OrdersDetail.od_study_id)

            if work_group_ids:
                query = query.filter(StudiesLab.work_groups_id.in_(work_group_ids))

            if study_ids:
                query = query.filter(StudiesLab.id.in_(study_ids))

            # Evitar duplicados cuando una orden tiene múltiples OrdersDetails
            query = query.distinct()

        # Conteo total antes de paginar
        matches = query.subquery()
        count_stmt = select(
            func.count(),
            func.count().filter(matches.c.o_priority > 0),
        ).select_from(matches)
        total, urgent_total = (await db.execute(count_stmt)).one()

        if urgent is not None:
            is_urgent = func.coalesce(Order.o_priority, 0) > 0
            query = query.filter(is_urgent if urgent else ~is_urgent)

        if sort_by_headquarter:
            # Agrupado por sede y, dentro de cada sede, del primer al último consecutivo
            query = query.order_by(
                Order.o_headquarter_id.asc().nulls_last(),
                Order.o_hq_consecutive.asc().nulls_last(),
                Order.o_id.asc(),
            )
        else:
            query = query.order_by(Order.o_id.desc())
        query = query.offset(skip).limit(limit)

        result = await db.execute(query)
        return list(result.scalars().all()), urgent_total, total - urgent_total

    @staticmethod
    async def cancel_studies(
        db: AsyncSession,
        o_id: int,
        study_ids: list[int],
    ) -> dict:
        """
        Cancels one or more studies from an order.

        For each cancelled study:
        - Sets od_cancelled = 1 on matching OrdersDetails rows via explicit UPDATE.
        - Deletes Laboratory records linked to those OrdersDetails.
        - Sets invd_value = 0 and invd_total = 0 on matching InvoicesDetail rows.

        If ALL studies of the order end up cancelled, sets Order.o_cancelled = 1
        and Order.o_order_state = ORDER_STATE_ANULADA.

        Returns a dict with cancelled_detail_ids and order_cancelled flag.
        """
        from sqlalchemy import update as sa_update, delete
        from app.domains.laboratories.domain.models import Laboratory
        from app.domains.billing.domain.models import InvoiceDetail
        from app.domains.requests.domain.models import InboundOrderDetail

        order = await db.get(Order, o_id)
        if not order:
            return {"cancelled_detail_ids": [], "order_cancelled": False, "not_found": True}

        # Fetch IDs of the details to cancel (only non-cancelled ones)
        to_cancel_result = await db.execute(
            select(OrdersDetail.od_id).where(
                OrdersDetail.od_order_id == o_id,
                OrdersDetail.od_study_id.in_(study_ids),
                OrdersDetail.od_cancelled == 0,
            )
        )
        cancelled_detail_ids: list[int] = list(to_cancel_result.scalars().all())

        if cancelled_detail_ids:
            # Mark as cancelled via explicit UPDATE
            await db.execute(
                sa_update(OrdersDetail)
                .where(OrdersDetail.od_id.in_(cancelled_detail_ids))
                .values(od_cancelled=1)
                .execution_options(synchronize_session="fetch")
            )

            # Desvincular cualquier InboundOrdersDetails que referencie (iod_laboratory_id)
            # los Laboratory que se van a borrar — si no, el DELETE falla por la FK
            # fk_InboundOrdersDetails_iod_laboratory_id_Laboratories_l_id.
            await db.execute(
                sa_update(InboundOrderDetail)
                .where(
                    InboundOrderDetail.iod_laboratory_id.in_(
                        select(Laboratory.l_id).where(Laboratory.l_order_detail_id.in_(cancelled_detail_ids))
                    )
                )
                .values(iod_laboratory_id=None)
                .execution_options(synchronize_session="fetch")
            )

            # Delete Laboratory records linked to cancelled OrdersDetails
            await db.execute(
                delete(Laboratory).where(
                    Laboratory.l_order_detail_id.in_(cancelled_detail_ids)
                )
            )

            # Zero-out InvoiceDetail values for cancelled studies
            await db.execute(
                sa_update(InvoiceDetail)
                .where(InvoiceDetail.invd_order_detail_id.in_(cancelled_detail_ids))
                .values(invd_value=0, invd_total=0)
                .execution_options(synchronize_session="fetch")
            )

        # Check if ALL details of the order are now cancelled
        remaining_result = await db.execute(
            select(func.count()).select_from(
                select(OrdersDetail.od_id)
                .where(
                    OrdersDetail.od_order_id == o_id,
                    OrdersDetail.od_cancelled == 0,
                )
                .subquery()
            )
        )
        remaining_active = remaining_result.scalar() or 0
        all_cancelled = remaining_active == 0

        order_update_values: dict = {"o_cancelled": 1 if all_cancelled else 0}
        if all_cancelled:
            from app.domains.orders.domain.constants import ORDER_STATE_ANULADA
            order_update_values["o_order_state"] = ORDER_STATE_ANULADA

        await db.execute(
            sa_update(Order)
            .where(Order.o_id == o_id)
            .values(**order_update_values)
            .execution_options(synchronize_session="fetch")
        )

        await db.commit()

        return {
            "cancelled_detail_ids": cancelled_detail_ids,
            "order_cancelled": all_cancelled,
            "not_found": False,
        }

    @staticmethod
    async def get_next_order_number(db: AsyncSession) -> str:
        """
        Generate next order number based on format DDMMYYCCCC.
        Ejemplo: 0504260001 (Día 05, Mes 04, Año 26, Consecutivo 0001)

        Logic:
        1. Get last order's o_number
        2. Extract date parts (DD, MM, YY) and sequence (CCCC)
        3. If date matches today, increment sequence
        4. If date differs, reset sequence to 0001 with today's date
        """
        # Get today's date parts
        today = date.today()
        today_dd = today.strftime("%d")
        today_mm = today.strftime("%m")
        today_yy = today.strftime("%y")

        # Get the last order number
        result = await db.execute(
            select(Order.o_number).order_by(Order.o_id.desc()).limit(1)
        )
        last_number = result.scalar()

        if last_number and len(last_number) == 10:
            try:
                # Extract parts from last order number
                last_dd = last_number[0:2]
                last_mm = last_number[2:4]
                last_yy = last_number[4:6]
                last_seq = int(last_number[6:10])

                # Check if date matches today
                if last_dd == today_dd and last_mm == today_mm and last_yy == today_yy:
                    # Same day, increment sequence
                    new_seq = str(last_seq + 1).zfill(4)
                else:
                    # Different day, reset sequence
                    new_seq = "0001"

                return f"{today_dd}{today_mm}{today_yy}{new_seq}"
            except (ValueError, IndexError):
                # Invalid format, start fresh with today's date
                return f"{today_dd}{today_mm}{today_yy}0001"
        else:
            # No orders exist, start with 0001
            return f"{today_dd}{today_mm}{today_yy}0001"

    @staticmethod
    async def get_patient_orders_paginated(
        db: AsyncSession, 
        search_query: str,
        skip: int = 0, 
        limit: int = 100
    ) -> Tuple[Sequence[Order], int]:
        from sqlalchemy import or_
        from app.domains.patients.domain.models import Patient
        
        # Base query joining Patient
        query = select(Order).join(Patient, Order.o_his_id == Patient.pt_id).filter(
            or_(
                Patient.pt_Number_document == search_query,
                Order.o_number.ilike(f"%{search_query}%")
            )
        ).options(
            selectinload(Order.patient)
        )
        
        count_stmt = select(func.count()).select_from(query.subquery())
        total = (await db.execute(count_stmt)).scalar() or 0
        
        result = await db.execute(query.offset(skip).limit(limit).order_by(Order.o_id.desc()))
        return result.scalars().all(), total

    @staticmethod
    async def get_order_by_number(db: AsyncSession, o_number: str) -> Optional[Order]:
        result = await db.execute(
            select(Order).filter(Order.o_number == o_number).options(
                joinedload(Order.patient),
                joinedload(Order.service),
                joinedload(Order.diagnosis),
                joinedload(Order.enterprise),
                joinedload(Order.schooling),
                joinedload(Order.tariff),
            )
        )
        return result.unique().scalars().first()

    @staticmethod
    async def get_laboratories_paginated(
        db: AsyncSession,
        o_id: int,
        skip: int = 0,
        limit: int = 100,
        l_state: Optional[int] = None,
        work_group_ids: Optional[list[int]] = None,
    ):
        from app.domains.laboratories.domain.models import Laboratory
        from app.domains.orders.domain.models import OrdersDetail
        from app.domains.studieslab.domain.models import StudiesLab, StudiesTestDetail
        from app.domains.testslabs.domain.models import TestsLab

        # Count (con los mismos filtros que la query principal)
        count_stmt = (
            select(func.count())
            .select_from(Laboratory)
            .join(OrdersDetail, OrdersDetail.od_id == Laboratory.l_order_detail_id)
            .join(StudiesLab, StudiesLab.id == OrdersDetail.od_study_id)
            .where(OrdersDetail.od_order_id == o_id)
        )
        if l_state is not None:
            count_stmt = count_stmt.where(Laboratory.l_state == l_state)
        if work_group_ids:
            count_stmt = count_stmt.where(StudiesLab.work_groups_id.in_(work_group_ids))
        total = (await db.execute(count_stmt)).scalar() or 0

        # Posición de cada prueba según la configuración del estudio. Si una
        # prueba está vinculada varias veces al estudio, su 1.ª copia en la
        # orden toma la 1.ª posición configurada, la 2.ª copia la 2.ª, etc.
        # (si no, todas las copias quedaban juntas en la primera posición).
        lab_pos = (
            select(
                Laboratory.l_id.label("l_id"),
                func.row_number().over(
                    partition_by=(Laboratory.l_order_detail_id, Laboratory.l_test_id),
                    order_by=Laboratory.l_id,
                ).label("n"),
            )
            .join(OrdersDetail, OrdersDetail.od_id == Laboratory.l_order_detail_id)
            .where(OrdersDetail.od_order_id == o_id)
            .subquery()
        )
        cfg_pos = (
            select(
                StudiesTestDetail.studies_id.label("studies_id"),
                StudiesTestDetail.tests_id.label("tests_id"),
                StudiesTestDetail.order_print.label("order_print"),
                StudiesTestDetail.id.label("detail_id"),
                func.row_number().over(
                    partition_by=(StudiesTestDetail.studies_id, StudiesTestDetail.tests_id),
                    order_by=(StudiesTestDetail.order_print.nulls_last(), StudiesTestDetail.id),
                ).label("n"),
            )
            .subquery()
        )

        # JOIN StudiesLab and the test position to apply ordering by order_of_print / order_print.
        # contains_eager reuses the explicit JOINs instead of issuing separate SELECTs.
        query = (
            select(Laboratory)
            .join(OrdersDetail, OrdersDetail.od_id == Laboratory.l_order_detail_id)
            .join(StudiesLab, StudiesLab.id == OrdersDetail.od_study_id)
            .join(lab_pos, lab_pos.c.l_id == Laboratory.l_id)
            .outerjoin(
                cfg_pos,
                (cfg_pos.c.studies_id == OrdersDetail.od_study_id)
                & (cfg_pos.c.tests_id == Laboratory.l_test_id)
                & (cfg_pos.c.n == lab_pos.c.n),
            )
            .where(OrdersDetail.od_order_id == o_id)
            .options(
                joinedload(Laboratory.test).selectinload(TestsLab.sample_type),
                joinedload(Laboratory.user_validation),
                selectinload(Laboratory.preliminaries),
                contains_eager(Laboratory.order_detail).contains_eager(OrdersDetail.study),
            )
        )
        if l_state is not None:
            query = query.where(Laboratory.l_state == l_state)
        if work_group_ids:
            query = query.where(StudiesLab.work_groups_id.in_(work_group_ids))

        result = await db.execute(
            query.order_by(
                # order_of_print casi siempre empata entre estudios (ej. todos en 0),
                # así que se agrupa explícitamente por estudio (od_study_id) para que
                # las pruebas de un mismo estudio queden siempre contiguas antes de
                # ordenarlas entre sí por order_print.
                StudiesLab.order_of_print.nulls_last(),
                OrdersDetail.od_study_id,
                OrdersDetail.od_id,
                cfg_pos.c.order_print.nulls_last(),
                # Empate en order_print (p. ej. varias en 0): mismo desempate que la
                # pantalla del estudio (id de la configuración), no el orden de creación.
                cfg_pos.c.detail_id.nulls_last(),
                Laboratory.l_id,
            )
            .offset(skip)
            .limit(limit)
        )
        return result.unique().scalars().all(), total

    @staticmethod
    async def get_tests_paginated(db: AsyncSession, o_id: int, skip: int = 0, limit: int = 100):
        from app.domains.testslabs.domain.models import TestsLab
        from app.domains.studieslab.domain.models import StudiesTestDetail
        from app.domains.orders.domain.models import OrdersDetail

        # Direct count with COUNT(DISTINCT) — avoids wrapping a DISTINCT subquery
        count_stmt = (
            select(func.count(func.distinct(TestsLab.id)))
            .select_from(TestsLab)
            .join(StudiesTestDetail, StudiesTestDetail.tests_id == TestsLab.id)
            .join(OrdersDetail, OrdersDetail.od_study_id == StudiesTestDetail.studies_id)
            .where(OrdersDetail.od_order_id == o_id)
        )
        total = (await db.execute(count_stmt)).scalar() or 0

        # GROUP BY primary key (PostgreSQL allows this) lets us aggregate order_print
        # and sort without DISTINCT conflicts.
        result = await db.execute(
            select(TestsLab)
            .join(StudiesTestDetail, StudiesTestDetail.tests_id == TestsLab.id)
            .join(OrdersDetail, OrdersDetail.od_study_id == StudiesTestDetail.studies_id)
            .where(OrdersDetail.od_order_id == o_id)
            .group_by(TestsLab.id)
            .options(selectinload(TestsLab.sample_type))
            .order_by(func.min(StudiesTestDetail.order_print).nulls_last(), TestsLab.id)
            .offset(skip)
            .limit(limit)
        )
        return result.scalars().all(), total

    @staticmethod
    async def get_samples_by_order_id(db: AsyncSession, o_id: int):
        from app.domains.samples.domain.models import SamplesOrder

        result = await db.execute(
            select(SamplesOrder)
            .filter(SamplesOrder.so_order_id == o_id)
            .options(joinedload(SamplesOrder.sample_type))
        )
        return result.unique().scalars().all()

    @staticmethod
    async def get_study_ids_for_tariff(db: AsyncSession, tariff_id: int) -> set[int]:
        """Retorna el conjunto de study IDs que pertenecen a una tarifa."""
        from app.domains.contractstariffs.domain.models import TariffDetail
        result = await db.execute(
            select(TariffDetail.td_studie_id).where(TariffDetail.td_tariff_id == tariff_id)
        )
        return {row[0] for row in result.fetchall()}

    @staticmethod
    async def get_existing_study_ids_for_order(db: AsyncSession, o_id: int) -> set[int]:
        """Retorna el conjunto de study IDs ya registrados en una orden."""
        result = await db.execute(
            select(OrdersDetail.od_study_id).where(OrdersDetail.od_order_id == o_id)
        )
        return {row[0] for row in result.fetchall()}