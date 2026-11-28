"""
Sesión única por usuario.

Cada inicio de sesión genera un identificador de sesión (sid) que se guarda en
AppUsers.usr_session_id y viaja dentro del token. Si el usuario inicia sesión
en otro equipo, el sid guardado cambia y los tokens de la sesión anterior dejan
de ser válidos (401 con detalle SESSION_REPLACED): esa sesión se cierra.

Tolerante al esquema: mientras no exista la columna (script 070 sin correr)
todo funciona como antes, sin sesión única.
"""
import time
import uuid
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# El frontend reconoce este código para cerrar la sesión con un aviso propio
SESSION_REPLACED = "SESSION_REPLACED"

_READY: dict = {"ok": False, "checked_at": 0.0}
_RECHECK_SECONDS = 60.0


async def _column_ready(db: AsyncSession) -> bool:
    if _READY["ok"]:
        return True
    now = time.monotonic()
    if now - _READY["checked_at"] < _RECHECK_SECONDS:
        return False
    _READY["checked_at"] = now
    found = (await db.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'AppUsers' AND column_name = 'usr_session_id'"
    ))).first()
    _READY["ok"] = found is not None
    return _READY["ok"]


async def start_session(db: AsyncSession, user_id: int) -> Optional[str]:
    """Abre una sesión nueva para el usuario (cierra cualquier otra). Retorna el sid."""
    if not await _column_ready(db):
        return None
    sid = uuid.uuid4().hex
    await db.execute(
        text('UPDATE "AppUsers" SET usr_session_id = :sid WHERE usr_id = :uid'),
        {"sid": sid, "uid": user_id},
    )
    await db.commit()
    return sid


async def ensure_current_session(db: AsyncSession, user_id: int, sid: Optional[str]) -> None:
    """Rechaza el token si su sesión ya no es la sesión activa del usuario."""
    if not await _column_ready(db):
        return
    current = (await db.execute(
        text('SELECT usr_session_id FROM "AppUsers" WHERE usr_id = :uid'),
        {"uid": user_id},
    )).scalar()
    # Sin sesión registrada (aún no ha iniciado sesión desde el cambio): se permite
    if current and current != sid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=SESSION_REPLACED,
            headers={"WWW-Authenticate": "Bearer"},
        )


async def end_session(db: AsyncSession, user_id: int, sid: Optional[str]) -> None:
    """Cierre de sesión voluntario: libera la sesión si sigue siendo la activa."""
    if not sid or not await _column_ready(db):
        return
    await db.execute(
        text('UPDATE "AppUsers" SET usr_session_id = NULL WHERE usr_id = :uid AND usr_session_id = :sid'),
        {"uid": user_id, "sid": sid},
    )
    await db.commit()
