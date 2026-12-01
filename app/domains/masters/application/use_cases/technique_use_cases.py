"""
Técnicas o métodos que se asignan a las pruebas. El reporte de resultados muestra
su nombre como método.
"""
import unicodedata
from typing import List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from utils.timezone import get_bogota_now

# Evita que dos usuarios creen la misma técnica al mismo tiempo
_TECHNIQUES_LOCK = 73001

_SELECT = """
    SELECT t.id, COALESCE(t.name, '') AS name, t.created_at, t.updated_at,
           (SELECT count(*) FROM "TestsLab" x WHERE x.technical_id = t.id) AS tests_count
    FROM "Techniques" t
"""


def _key(name: Optional[str]) -> str:
    """Para comparar nombres sin distinguir mayúsculas, tildes ni espacios de más."""
    plain = unicodedata.normalize("NFD", " ".join((name or "").split()).casefold())
    return "".join(c for c in plain if not unicodedata.combining(c))


async def list_techniques(db: AsyncSession) -> List[dict]:
    rows = (await db.execute(text(_SELECT))).mappings().all()
    return sorted((dict(r) for r in rows), key=lambda r: (_key(r["name"]), r["id"]))


async def _check_duplicate(db: AsyncSession, name: str, technique_id: Optional[int] = None) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _TECHNIQUES_LOCK})
    rows = (await db.execute(text('SELECT id, name FROM "Techniques"'))).mappings().all()
    existing = next((r for r in rows if r["id"] != technique_id and _key(r["name"]) == _key(name)), None)
    if existing:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Ya existe una técnica con ese nombre: {' '.join(existing['name'].split())}.")


async def _get(db: AsyncSession, technique_id: int) -> dict:
    return dict((await db.execute(text(_SELECT + " WHERE t.id = :id"), {"id": technique_id})).mappings().one())


async def create_technique(db: AsyncSession, name: str) -> dict:
    await _check_duplicate(db, name)
    technique_id = (await db.execute(text("""
        INSERT INTO "Techniques" (name, created_at, updated_at) VALUES (:name, :today, :today) RETURNING id
    """), {"name": name, "today": get_bogota_now().date()})).scalar_one()
    result = await _get(db, technique_id)
    await db.commit()
    return result


async def update_technique(db: AsyncSession, technique_id: int, name: str) -> dict:
    await _check_duplicate(db, name, technique_id)
    updated = (await db.execute(text("""
        UPDATE "Techniques" SET name = :name, updated_at = :today WHERE id = :id RETURNING id
    """), {"name": name, "today": get_bogota_now().date(), "id": technique_id})).scalar()
    if not updated:
        await db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "La técnica ya no existe. Actualice la lista.")
    result = await _get(db, technique_id)
    await db.commit()
    return result
