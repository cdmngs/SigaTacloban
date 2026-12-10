from __future__ import annotations

from collections.abc import Callable

import jwt
from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import COOKIE_NAME, PERMISSIONS
from app.db import get_db
from app.models import User
from app.security import decode_access_token


def error(code: str, message: str, status_code: int) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message}},
    )


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    session: str | None = Cookie(default=None, alias=COOKIE_NAME),
) -> User:
    token = session
    if not token:
        raise error("NOT_AUTHENTICATED", "Authentication required.", status.HTTP_401_UNAUTHORIZED)
    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError, RuntimeError):
        raise error("NOT_AUTHENTICATED", "Authentication required.", status.HTTP_401_UNAUTHORIZED)

    user = db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise error("NOT_AUTHENTICATED", "Authentication required.", status.HTTP_401_UNAUTHORIZED)
    return user


def require_permission(permission: str) -> Callable:
    allowed_roles = PERMISSIONS.get(permission)
    if allowed_roles is None:
        raise RuntimeError(f"Unknown permission: {permission}")

    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise error(
                "FORBIDDEN",
                "You do not have permission to perform this action.",
                status.HTTP_403_FORBIDDEN,
            )
        return user

    return dependency
