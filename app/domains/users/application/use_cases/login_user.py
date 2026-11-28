from sqlalchemy.ext.asyncio import AsyncSession
from app.domains.users.infrastructure.repository import UserRepository
from fastapi import HTTPException, status
from app.core.security import verify_password, create_access_token, create_refresh_token
from app.core.config import settings
from datetime import timedelta

async def execute(user_repo: UserRepository, db: AsyncSession, login_data: dict):
    user = await user_repo.get_by_login(db, login_data["usr_login"])

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
        )

    if not verify_password(login_data["usr_password"], user.usr_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
        )

    if user.usr_is_Locked or not user.usr_is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is locked or inactive"
        )

    token_payload = {"sub": user.usr_login, "id": user.usr_id}

    # Sesión única: la sesión nueva reemplaza a cualquier otra abierta del usuario
    from app.core.single_session import start_session
    sid = await start_session(db, user.usr_id)
    if sid:
        token_payload["sid"] = sid

    access_token = create_access_token(
        data=token_payload,
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    refresh_token = create_refresh_token(data=token_payload)

    name_parts = [user.usr_first_name, user.usr_middle_name, user.usr_last_name, user.usr_second_last_name]
    full_name = " ".join(n for n in name_parts if n).strip()

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "usr_id": user.usr_id,
        "usr_login": user.usr_login,
        "usr_full_name": full_name,
        "usr_rol_name": user.role.r_name if user.role else None,
        "must_change_password": user.usr_must_change_password,
    }
