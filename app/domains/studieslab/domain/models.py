from sqlalchemy import Column, Integer, String, Boolean, ForeignKey
from sqlalchemy.orm import relationship
from app.core.database import Base


class StudiesTestDetail(Base):
    __tablename__ = "StudiesTestDetail"

    id = Column(Integer, primary_key=True, index=True)
    studies_id = Column(Integer, ForeignKey("StudiesLab.id"), index=True)
    tests_id = Column(Integer, ForeignKey("TestsLab.id"), index=True)
    work_group_id = Column(Integer, ForeignKey("Work_groups.wg_id"))
    order_print = Column(Integer)
    is_required = Column(Boolean, default=False)

    # Relaciones
    study = relationship("StudiesLab", back_populates="test_details")
    test = relationship("TestsLab", foreign_keys=[tests_id])
    work_group = relationship("WorkGroup", foreign_keys=[work_group_id])

    def __repr__(self):
        return f"<StudiesTestDetail(id={self.id}, study_id={self.studies_id}, test_id={self.tests_id})>"


class StudiesLab(Base):
    __tablename__ = "StudiesLab"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(255))
    cups_code = Column(String(500))
    name = Column(String(255))
    order_of_print = Column(Integer)
    referral_location_id = Column(Integer, ForeignKey("Referral_locations.id"), nullable=True)
    work_groups_id = Column(Integer, ForeignKey("Work_groups.wg_id"), nullable=True)
    external_lab_id = Column(Integer, ForeignKey("ExternalReferenceLaboratories.erl_id"), nullable=True)
    active = Column(Boolean, default=True)
    # Etiquetas a imprimir del tubo de este estudio (None = cantidad general)
    labels_to_print = Column(Integer, nullable=True)
    # Días para entregar el resultado (0 = el mismo día, None = sin compromiso definido)
    compromiso_entrega = Column(Integer, nullable=True)

    # Relaciones con Masters utilizando los modelos definidos anteriormente
    referral_location = relationship("ReferralLocation", foreign_keys=[referral_location_id])
    work_group = relationship("WorkGroup", foreign_keys=[work_groups_id])
    external_lab = relationship("ExternalReferenceLaboratory", foreign_keys=[external_lab_id])

    # Relación uno a muchos con el detalle de exámenes
    # Orden estable: order_print ASC, luego id ASC como desempate (evita reordenamientos tras UPDATE en PostgreSQL)
    test_details = relationship(
        "StudiesTestDetail",
        back_populates="study",
        cascade="all, delete-orphan",
        order_by=[StudiesTestDetail.order_print, StudiesTestDetail.id],
    )

    def __repr__(self):
        return f"<StudiesLab(id={self.id}, name='{self.name}', code='{self.code}')>"