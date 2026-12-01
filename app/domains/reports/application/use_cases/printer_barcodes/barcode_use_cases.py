"""
Use case: generate barcode stickers for tubes in an order.

Logic:
  - Load order → patient, enterprise
  - Load SamplesOrder (tubes) for the order
  - Load StudiesLab ordered in the order (via OrdersDetail)
      Each study has: code, work_groups_id
      Each study's test_details → TestsLab.samples_type_id (which tube type)
  - For each tube (SamplesOrder):
      Find studies whose tests cover the tube's sample type (or any sample type
      that shares the same st_sufix, since SamplesOrder may be created with one
      st_id while studies reference another st_id with the same suffix).
      If a single work group → one sticker with full group name.
      If multiple work groups share the same sample type → ONE merged sticker:
        work_group_name = first 5 chars of each group joined with "-" (e.g. QUIMI-ESPEC)
        tests_line      = all study codes from all groups combined.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import List, Optional
import asyncio

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domains.orders.domain.models import Order, OrdersDetail
from app.domains.samples.domain.models import SamplesOrder, SampleType
from app.domains.studieslab.domain.models import StudiesLab, StudiesTestDetail
from app.domains.masters.domain.models import WorkGroup
from app.domains.Headquarters.domain.models import Headquarter
from app.domains.patients.domain.models import Patient
from app.domains.requests.domain.models import InboundOrder, InboundOrderDetail
from app.domains.reports.infrastructure.printer_barcodes.barcode_generator import (
    build_labels_result,
    build_order_label_zpl,
    build_zpl,
    pdf_to_base64,
)
from app.domains.barcodes.infrastructure.repository import (
    BarcodeRepository,
    LABEL_TYPE_MUESTRA,
    LABEL_TYPE_ORDEN,
)


async def _resolve_piso(db: AsyncSession, order: Order) -> str:
    """
    Resuelve el piso del paciente para el sticker:
    - Si la orden tiene registros en InboundOrdersDetails (viene del HIS),
      usa el io_Piso de su InboundOrder asociado.
    - Si no hay registros en InboundOrdersDetails, o el io_Piso está vacío,
      usa el nombre del servicio de la orden.
    """
    iod_result = await db.execute(
        select(InboundOrder.io_Piso)
        .join(InboundOrderDetail, InboundOrderDetail.iod_inboundOrder_id == InboundOrder.io_id)
        .where(InboundOrderDetail.iod_order_id == order.o_id)
        .limit(1)
    )
    piso = iod_result.scalars().first()
    if piso:
        return piso

    service = order.service
    return (getattr(service, "name", None) or "") if service else ""


async def _resolve_headquarter(db: AsyncSession, order: Order) -> tuple[str, str]:
    """
    Retorna (nombre de la sede, consecutivo de sede) para las etiquetas.

    El consecutivo tiene formato {prefix}-{o_hq_consecutive} (ej. UB1-125). Si
    la sede no tiene prefijo se usa solo el número; si la orden no tiene
    consecutivo de sede (órdenes antiguas o sin sede) es "".
    """
    name, prefix = "", ""
    if order.o_headquarter_id:
        result = await db.execute(
            select(Headquarter.name, Headquarter.prefix).where(Headquarter.id == order.o_headquarter_id)
        )
        row = result.first()
        if row:
            name = (row.name or "").strip()
            prefix = (row.prefix or "").strip()
    if order.o_hq_consecutive is None:
        return name, ""
    consecutive = f"{prefix}-{order.o_hq_consecutive}" if prefix else str(order.o_hq_consecutive)
    return name, consecutive


def _copies(value) -> int:
    """Cantidad de etiquetas configurada (0 si no hay o no es válida)."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return min(max(n, 0), 20)


def _order_date_str(order: Order) -> str:
    """Fecha de creación de la orden para la etiqueta (dd/mm/aaaa hh:mm AM/PM)."""
    if order.o_created_at:
        dt = order.o_created_at
        # AM/PM armado a mano: %p depende del locale del servidor
        return f"{dt.strftime('%d/%m/%Y %I:%M')} {'AM' if dt.hour < 12 else 'PM'}"
    if order.o_date:
        return order.o_date.strftime("%d/%m/%Y")
    return ""


@dataclass
class TubeLabel:
    """Un tubo de la orden con lo que va en su etiqueta."""
    sample_type: SampleType
    sufix: int
    groups: dict[int, dict[str, int]]   # grupo de trabajo -> {código del estudio: etiquetas configuradas}


@dataclass
class OrderLabels:
    tubes: List[TubeLabel]
    wg_map: dict[int, WorkGroup]
    active_codes: set[str]   # estudios sin anular

    def group_name(self, wg_id: int) -> str:
        wg = self.wg_map.get(wg_id)
        return (wg.wg_name or "").upper() if wg else f"GRUPO {wg_id}"

    def for_group(self, work_group_id: int) -> List[TubeLabel]:
        """Solo los tubos de un grupo, con sus estudios sin anular."""
        found = []
        for tube in self.tubes:
            codes = {
                code: copies for code, copies in tube.groups.get(work_group_id, {}).items()
                if code in self.active_codes
            }
            if codes:
                found.append(TubeLabel(tube.sample_type, tube.sufix, {work_group_id: codes}))
        return found


async def _load_order_labels(
    db: AsyncSession, order_id: int, study_ids: Optional[List[int]] = None
) -> OrderLabels:
    """
    Tubos de la orden con sus grupos de trabajo y estudios. De aquí salen tanto las
    etiquetas como la lista de grupos que se pueden imprimir.
    """
    # 2. Load tubes (SamplesOrder) with their sample type
    tubes_result = await db.execute(
        select(SamplesOrder)
        .filter(SamplesOrder.so_order_id == order_id)
        .options(selectinload(SamplesOrder.sample_type))
    )
    tubes: List[SamplesOrder] = tubes_result.scalars().all()

    if not tubes:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"La orden {order_id} no tiene tubos/muestras registradas.",
        )

    # 3. Load distinct study IDs in the order
    od_result = await db.execute(
        select(OrdersDetail.od_study_id, func.min(func.coalesce(OrdersDetail.od_cancelled, 0)))
        .filter(OrdersDetail.od_order_id == order_id)
        .group_by(OrdersDetail.od_study_id)
    )
    cancelled_by_study = {study_id: bool(cancelled) for study_id, cancelled in od_result.all()}
    order_study_ids: List[int] = list(cancelled_by_study)

    if not order_study_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"La orden {order_id} no tiene estudios registrados.",
        )

    if study_ids:
        missing = set(study_ids) - set(order_study_ids)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Los estudios {sorted(missing)} no pertenecen a la orden {order_id}.",
            )

    # 4. Load StudiesLab with test_details → TestsLab (for sample type lookup)
    studies_result = await db.execute(
        select(StudiesLab)
        .filter(StudiesLab.id.in_(order_study_ids))
        .options(
            selectinload(StudiesLab.test_details).selectinload(StudiesTestDetail.test),
            selectinload(StudiesLab.work_group),
        )
    )
    studies: List[StudiesLab] = studies_result.scalars().all()

    # 5. Collect work group IDs and build wg_map
    wg_ids = {s.work_groups_id for s in studies if s.work_groups_id}
    wg_map: dict[int, WorkGroup] = {}
    if wg_ids:
        wg_result = await db.execute(
            select(WorkGroup).filter(WorkGroup.wg_id.in_(wg_ids))
        )
        for wg in wg_result.scalars().all():
            wg_map[wg.wg_id] = wg

    # 5b. Build a mapping of st_sufix → all st_ids that share that suffix
    # This is needed because StudiesTestDetail references a specific samples_type_id (st_id),
    # but SamplesOrder may have been created with a different st_id that shares the same suffix.
    st_ids_in_tubes = {t.so_sample_type_id for t in tubes if t.so_sample_type_id}
    all_st_ids_in_db = set()
    for st_id in st_ids_in_tubes:
        all_st_ids_in_db.add(st_id)
    # Also collect any st_id referenced by studies
    for study in studies:
        for std in study.test_details:
            if std.test and std.test.samples_type_id is not None:
                all_st_ids_in_db.add(std.test.samples_type_id)

    # Load all SampleTypes involved to build suffix → [st_id] map
    st_suffix_map: dict[int, list[int]] = defaultdict(list)  # suffix → [st_id, ...]
    if all_st_ids_in_db:
        st_objects = await db.execute(
            select(SampleType).filter(SampleType.st_id.in_(all_st_ids_in_db))
        )
        for st_obj in st_objects.scalars().all():
            sfx = st_obj.st_sufix if st_obj.st_sufix is not None else st_obj.st_id
            st_suffix_map[sfx].append(st_obj.st_id)

    # 6. For each study, compute which sample type IDs it covers (from its tests)
    #    study_id → set of sample_type_ids (empty = all tube types)

    # sample_wg_studies[sample_type_id][wg_id] = {study_code: etiquetas configuradas}
    # La cantidad (StudiesLab / TestsLab.labels_to_print) es la mayor entre el
    # estudio y sus pruebas en ese tubo.
    sample_wg_studies: dict[int, dict[int, dict[str, int]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    active_codes: set[str] = set()

    # Sample type IDs covered by the requested study_ids (if any), used in step 8
    # to restrict which tubes get a sticker without losing the other tests that
    # share that same physical tube.
    requested_study_ids = set(study_ids) if study_ids else None
    study_target_st_ids: set[int] = set()

    # Estudios cuyo tipo de muestra ya no coincide con ningún tubo de la orden
    orphan_wg_studies: dict[int, dict[str, int]] = defaultdict(dict)
    orphan_requested = False

    for study in studies:
        wg_id = study.work_groups_id
        if not wg_id:
            continue
        code = (study.code or study.name or "").strip()
        if not code:
            continue

        # Determine which sample types this study covers (only from tests with print_barcode enabled)
        covered_st_ids: set[int] = set()
        study_copies = _copies(getattr(study, "labels_to_print", None))
        copies_by_st: dict[int, int] = {}
        for std in study.test_details:
            if std.test and std.test.print_barcode and std.test.samples_type_id is not None:
                sid = std.test.samples_type_id
                covered_st_ids.add(sid)
                copies_by_st[sid] = max(
                    copies_by_st.get(sid, 0), study_copies,
                    _copies(getattr(std.test, "labels_to_print", None)),
                )

        # If no test has print_barcode enabled, skip this study entirely
        if not covered_st_ids:
            continue

        if requested_study_ids is not None and study.id in requested_study_ids:
            study_target_st_ids |= covered_st_ids

        if not cancelled_by_study[study.id]:
            active_codes.add(code)

        for st_id in covered_st_ids:
            group = sample_wg_studies[st_id][wg_id]
            group[code] = max(group.get(code, 0), copies_by_st.get(st_id, 0))

        # Estudio sin tubo en la orden: el tipo de muestra de sus pruebas se cambió
        # en Definiciones después de crear la orden (el tubo se creó con el tipo
        # anterior). Se imprime en el tubo de la orden que quedó sin estudios.
        st_to_suffix = {sid: sfx for sfx, sids in st_suffix_map.items() for sid in sids}
        tube_suffixes = {
            (t.sample_type.st_sufix if t.sample_type.st_sufix is not None else t.sample_type.st_id)
            for t in tubes if t.sample_type
        }
        if not any(st_to_suffix.get(sid, sid) in tube_suffixes for sid in covered_st_ids):
            group = orphan_wg_studies[wg_id]
            group[code] = max(group.get(code, 0), *copies_by_st.values())
            if requested_study_ids is not None and study.id in requested_study_ids:
                orphan_requested = True

    if requested_study_ids is not None and not study_target_st_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Los estudios seleccionados no tienen pruebas con impresión de código de barras habilitada.",
        )

    # 7. One entry per tube, with the studies of every sample type sharing its suffix
    result: List[TubeLabel] = []
    for tube in tubes:
        st: SampleType | None = tube.sample_type
        if not st:
            continue
        sufix = st.st_sufix if st.st_sufix is not None else st.st_id

        # Find ALL st_ids that share this suffix, so we can aggregate studies
        # from all sample types that map to the same physical tube
        related_st_ids = st_suffix_map.get(sufix, [st.st_id])

        # If specific studies were requested, skip tubes that don't carry any of them —
        # but keep the full sticker content (all tests on that tube) for the ones that do.
        # Collect work-group studies from ALL sample type IDs with this suffix
        combined_wg_studies: dict[int, dict[str, int]] = defaultdict(dict)
        for st_id in related_st_ids:
            wg_data = sample_wg_studies.get(st_id, {})
            for wg_id, codes in wg_data.items():
                group = combined_wg_studies[wg_id]
                for c, copies in codes.items():
                    group[c] = max(group.get(c, 0), copies)

        # Tubo sin estudios + estudios sin tubo (tipo de muestra cambiado después
        # de crear la orden): esos estudios van en este tubo.
        uses_orphans = not combined_wg_studies and bool(orphan_wg_studies)
        if uses_orphans:
            for wg_id, codes in orphan_wg_studies.items():
                combined_wg_studies[wg_id].update(codes)

        if requested_study_ids is not None and not (
            (set(related_st_ids) & study_target_st_ids) or (uses_orphans and orphan_requested)
        ):
            continue

        if not combined_wg_studies:
            # No studies with print_barcode enabled for this tube → skip sticker
            continue

        # En el orden de impresión de los grupos
        groups = {
            wg_id: combined_wg_studies[wg_id]
            for wg_id in sorted(
                combined_wg_studies,
                key=lambda wid: (wg_map[wid].wg_order_of_print or 999) if wid in wg_map else 999,
            )
        }
        result.append(TubeLabel(st, sufix, groups))

    return OrderLabels(result, wg_map, active_codes)


async def list_label_work_groups(db: AsyncSession, order_id: int) -> List[dict]:
    """Grupos de trabajo con etiquetas para imprimir, con sus muestras y estudios sin anular."""
    labels = await _load_order_labels(db, order_id)
    items = []
    for wg_id in dict.fromkeys(wg_id for tube in labels.tubes for wg_id in tube.groups):
        tubes = labels.for_group(wg_id)
        if tubes:
            items.append({
                "id": wg_id,
                "name": labels.group_name(wg_id),
                "samples": list(dict.fromkeys((t.sample_type.st_name or "").upper() for t in tubes)),
                "studies": list(dict.fromkeys(code for t in tubes for code in t.groups[wg_id])),
            })

    def print_order(item: dict) -> tuple:
        wg = labels.wg_map.get(item["id"])
        return (wg.wg_order_of_print or 999) if wg else 999, item["name"]

    return sorted(items, key=print_order)


async def generate_barcode_stickers(
    db: AsyncSession,
    order_id: int,
    study_ids: Optional[List[int]] = None,
    work_group_id: Optional[int] = None,
    include_preview: bool = True,
    order_label_only: bool = False,
) -> dict:
    """
    Con `work_group_id`, cada etiqueta lleva solo ese grupo y sus estudios sin anular.
    Con `order_label_only`, solo va la etiqueta de la orden, sin las de muestras.
    Sin `include_preview` no se genera el PDF: las etiquetas no salen a Labelary.
    """
    # 1. Load order with patient, enterprise and service
    order_result = await db.execute(
        select(Order)
        .filter(Order.o_id == order_id)
        .options(
            selectinload(Order.patient).selectinload(Patient.document_type),
            selectinload(Order.enterprise),
            selectinload(Order.service),
        )
    )
    order = order_result.scalars().first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Orden con ID {order_id} no encontrada.",
        )

    # 2-7. Tubes with their work groups and studies (not needed for the order label)
    tubes: List[TubeLabel] = []
    if not order_label_only:
        order_labels = await _load_order_labels(db, order_id, study_ids)
        tubes = order_labels.tubes
    if work_group_id is not None and not order_label_only:
        tubes = order_labels.for_group(work_group_id)
        if not tubes:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Este grupo de trabajo ya no tiene etiquetas en la orden. Vuelva a abrir la lista.",
            )

    # Build patient header data
    patient = order.patient
    enterprise = order.enterprise

    patient_full_name = " ".join(filter(None, [
        getattr(patient, "pt_firts_name", None),
        getattr(patient, "pt_middle_name", None),
        getattr(patient, "pt_last_name", None),
        getattr(patient, "pt_second_last_name", None),
    ])).upper() if patient else "PACIENTE"

    identification = (
        getattr(patient, "pt_Number_document", "-") if patient else "-"
    )
    document_type_code = (
        (getattr(patient.document_type, "dt_code", None) or "") if patient and patient.document_type else ""
    )
    enterprise_name = (
        (getattr(enterprise, "en_description", None) or "").upper()
        if enterprise else "-"
    )
    piso = await _resolve_piso(db, order)
    hq_name, hq_consecutive = await _resolve_headquarter(db, order)

    age_str = "-"
    if patient and getattr(patient, "pt_date_of_birth", None):
        dob = patient.pt_date_of_birth
        today = date.today()
        delta_days = (today - dob).days

        if delta_days >= 365:
            # Adulto: calcular años cumplidos
            years = (
                today.year - dob.year
                - ((today.month, today.day) < (dob.month, dob.day))
            )
            age_str = f"{years} A"
        elif delta_days >= 30:
            # Meses cumplidos
            months = delta_days // 30
            age_str = f"{months} M"
        else:
            # Días de nacido
            age_str = f"{delta_days} D"

    # 8. Build sticker data list: one sticker per tube.
    #    If multiple work groups share the same sample type, they are merged into
    #    a single sticker with abbreviated names (max 5 chars each, joined with "-").
    stickers = []

    for tube in tubes:
        sample_type_name = (tube.sample_type.st_name or "").upper()
        sufix = tube.sufix
        barcode_value = f"{order.o_number}{sufix}"
        label_number = f"{order.o_number}-{sufix}"

        # Etiquetas configuradas para este tubo (0 = usar la cantidad general)
        tube_copies = max((n for codes in tube.groups.values() for n in codes.values()), default=0)
        sorted_wg_ids = list(tube.groups)

        if len(sorted_wg_ids) == 1:
            # Single work group → generate sticker with full name (no abbreviation)
            wg_id = sorted_wg_ids[0]
            wg_name = order_labels.group_name(wg_id)
            codes = tube.groups[wg_id]
            tests_line = "-" + "-".join(codes)

            stickers.append({
                "patient_full_name": patient_full_name,
                "identification": identification,
                "document_type": document_type_code,
                "enterprise_name": enterprise_name,
                "age_str": age_str,
                "work_group_name": wg_name,
                "barcode_value": barcode_value,
                "label_number": label_number,
                "tests_line": tests_line,
                "sample_type_name": sample_type_name,
                "piso": piso,
                "hq_consecutive": hq_consecutive,
                "copies": tube_copies,
            })
        else:
            # Multiple work groups share the same sample type → merge into one sticker.
            # Each work group name is truncated to 5 chars and joined with "-".
            wg_name_parts: list[str] = []
            all_codes: list[str] = []
            for wg_id in sorted_wg_ids:
                wg: WorkGroup | None = order_labels.wg_map.get(wg_id)
                wg_full_name = (wg.wg_name or "").upper() if wg else f"GRP{wg_id}"
                wg_name_parts.append(wg_full_name[:5])
                all_codes.extend(tube.groups[wg_id])

            combined_wg_name = "-".join(wg_name_parts)
            tests_line = "-" + "-".join(all_codes)

            stickers.append({
                "patient_full_name": patient_full_name,
                "identification": identification,
                "document_type": document_type_code,
                "enterprise_name": enterprise_name,
                "age_str": age_str,
                "work_group_name": combined_wg_name,
                "barcode_value": barcode_value,
                "label_number": label_number,
                "tests_line": tests_line,
                "sample_type_name": sample_type_name,
                "piso": piso,
                "hq_consecutive": hq_consecutive,
                "copies": tube_copies,
            })

    if not stickers and not order_label_only:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No se pudieron generar stickers. Verifique que los estudios "
                   "tengan pruebas y tipos de muestra configurados.",
        )

    # 9. Etiquetas a imprimir: stickers de muestras y, al final, la etiqueta
    #    de la orden (solo si su plantilla 'ORDEN' está activa y se imprime la
    #    orden completa: si se pidieron estudios o un grupo, solo van los de
    #    muestras). Cada una se repite según barcodes.number_labels_print; las
    #    de muestras, la mayor entre esa cantidad general y la configurada en
    #    los estudios/pruebas del tubo (labels_to_print).
    labels: List[tuple[str, int]] = []
    if not order_label_only:
        muestra_tpl = await BarcodeRepository.get_active(db, LABEL_TYPE_MUESTRA)
        labels = [
            (build_zpl(s, muestra_tpl.zpl), max(muestra_tpl.copies, s.get("copies", 0)))
            for s in stickers
        ]

    orden_tpl = (
        await BarcodeRepository.find_active(db, LABEL_TYPE_ORDEN)
        if order_label_only or (not study_ids and work_group_id is None) else None
    )
    if order_label_only and orden_tpl is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="La etiqueta de la orden no está activa. Comuníquese con el administrador del sistema.",
        )
    if orden_tpl is not None:
        order_label = build_order_label_zpl({
            "nombre_sede": hq_name,
            "numero_orden": order.o_number or "",
            "fecha_creacion_orden": _order_date_str(order),
            "consecutivo_sede": hq_consecutive,
            "nombres_paciente": patient_full_name,
            "tipodoc": document_type_code,
            "numero_documento": identification,
        }, orden_tpl.zpl)
        labels.append((order_label, orden_tpl.copies))

    # 10. Build PDF via Labelary (only if requested) and return
    if include_preview:
        pdf_bytes, zpl_list = await asyncio.to_thread(build_labels_result, labels)
    else:
        pdf_bytes, zpl_list = b"", [zpl for zpl, copies in labels for _ in range(copies)]
    b64 = pdf_to_base64(pdf_bytes)

    filename = f"stickers_{order.o_number}_{identification.replace(' ', '_')}.pdf"

    return {
        "filename": filename,
        "base64_pdf": b64,
        "order_number": order.o_number,
        "order_id": order_id,
        "total_stickers": len(zpl_list),
        "zpl_codes": zpl_list,
    }