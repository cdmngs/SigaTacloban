from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime
from ipaddress import ip_address

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import utc_now, write_audit
from app.config import (
    COOKIE_NAME,
    COOKIE_SECURE,
    JWT_ACCESS_TOKEN_MINUTES,
    LOGIN_MAX_FAILURES,
    LOGIN_WINDOW_SECONDS,
)
from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.security import create_access_token, verify_password


router = APIRouter(prefix="/auth", tags=["auth"])

login_failures: dict[tuple[str, str], list[float]] = defaultdict(list)


class LoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    email: EmailStr
    password: str


class UserResponse(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    station_unit: str | None
    is_active: bool
    last_login_at_utc: datetime | None

    model_config = ConfigDict(from_attributes=True)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    candidate = forwarded.split(",", 1)[0].strip() if forwarded else request.client.host
    try:
        return str(ip_address(candidate))
    except ValueError:
        return "unknown"


def failure_key(email: str, ip: str) -> tuple[str, str]:
    return email.strip().lower(), ip


def too_many_failures(key: tuple[str, str]) -> bool:
    cutoff = time.monotonic() - LOGIN_WINDOW_SECONDS
    attempts = [attempt for attempt in login_failures[key] if attempt >= cutoff]
    login_failures[key] = attempts
    return len(attempts) >= LOGIN_MAX_FAILURES


def record_failure(key: tuple[str, str]) -> None:
    login_failures[key].append(time.monotonic())


def clear_failures(key: tuple[str, str]) -> None:
    login_failures.pop(key, None)


def generic_login_error() -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={
            "error": {
                "code": "INVALID_CREDENTIALS",
                "message": "Email or password is incorrect.",
            }
        },
    )


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Response:
    ip = client_ip(request)
    key = failure_key(str(payload.email), ip)
    if too_many_failures(key):
        write_audit(
            db,
            actor_user_id=None,
            action="login_rate_limited",
            entity_type="auth",
            detail={"email": str(payload.email).lower()},
            ip_address=ip,
        )
        db.commit()
        return JSONResponse(
            status_code=429,
            content={
                "error": {
                    "code": "LOGIN_RATE_LIMITED",
                    "message": "Too many failed login attempts. Try again later.",
                }
            },
        )

    normalized_email = str(payload.email).strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))
    valid = (
        user is not None
        and user.is_active
        and verify_password(user.password_hash, payload.password)
    )
    if not valid:
        record_failure(key)
        write_audit(
            db,
            actor_user_id=user.id if user is not None else None,
            action="failed_login",
            entity_type="auth",
            detail={"email": normalized_email},
            ip_address=ip,
        )
        db.commit()
        return generic_login_error()

    clear_failures(key)
    user.last_login_at_utc = utc_now()
    db.add(user)
    write_audit(
        db,
        actor_user_id=user.id,
        action="login",
        entity_type="auth",
        entity_id=str(user.id),
        detail={"email": normalized_email},
        ip_address=ip,
    )
    db.commit()

    token = create_access_token(user.id, user.role)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=JWT_ACCESS_TOKEN_MINUTES * 60,
        path="/",
    )
    return UserResponse.model_validate(user)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    write_audit(
        db,
        actor_user_id=user.id,
        action="logout",
        entity_type="auth",
        entity_id=str(user.id),
        detail={"email": user.email},
        ip_address=client_ip(request),
    )
    db.commit()
    response.delete_cookie(
        key=COOKIE_NAME,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        path="/",
    )
    response.status_code = 204
    return response


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(user)
