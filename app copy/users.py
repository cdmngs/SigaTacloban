from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.db import get_db
from app.deps import require_permission
from app.models import User
from app.security import hash_password


router = APIRouter(prefix="/users", tags=["users"])

VALID_ROLES = {"admin", "prevention", "operations", "analyst"}


class UserCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    full_name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    role: str
    station_unit: str | None = Field(default=None, max_length=160)
    password: str = Field(min_length=12, max_length=128)
    is_active: bool = True
    email_alerts_enabled: bool = True


class UserUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    role: str | None = None
    station_unit: str | None = None
    is_active: bool | None = None
    email_alerts_enabled: bool | None = None


class PasswordReset(BaseModel):
    password: str = Field(min_length=12, max_length=128)


class UserResponse(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    station_unit: str | None
    is_active: bool
    email_alerts_enabled: bool
    last_login_at_utc: datetime | None

    model_config = ConfigDict(from_attributes=True)


def validate_role(role: str) -> str:
    normalized = role.strip().lower()
    if normalized not in VALID_ROLES:
        raise ValueError("Role must be admin, prevention, operations, or analyst.")
    return normalized


def forbid_last_active_admin(db: Session, user: User) -> None:
    if user.role != "admin" or user.is_active is False:
        return
    active_admin_count = db.scalar(
        select(func.count(User.id)).where(
            User.role == "admin",
            User.is_active.is_(True),
        )
    )
    if active_admin_count is not None and active_admin_count <= 1:
        raise RuntimeError("Cannot remove or deactivate the last active administrator.")


@router.get("", dependencies=[Depends(require_permission("manage_users"))])
def list_users(
    request: Request,
    db: Session = Depends(get_db),
    search: str = Query(default="", max_length=254),
    role: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    statement = select(User)
    if search.strip():
        pattern = f"%{search.strip().lower()}%"
        statement = statement.where(
            func.lower(User.full_name).like(pattern)
            | func.lower(User.email).like(pattern)
        )
    if role:
        try:
            role = validate_role(role)
        except ValueError as exc:
            from app.deps import error

            raise error("VALIDATION_ERROR", str(exc), 422)
        statement = statement.where(User.role == role)

    count_statement = select(func.count()).select_from(statement.subquery())
    total = db.scalar(count_statement) or 0
    users = db.scalars(
        statement.order_by(User.full_name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [UserResponse.model_validate(user) for user in users],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("", dependencies=[Depends(require_permission("manage_users"))])
def create_user(
    request: Request,
    payload: UserCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("manage_users")),
) -> UserResponse:
    normalized_email = str(payload.email).strip().lower()
    if db.scalar(select(User).where(func.lower(User.email) == normalized_email)):
        from app.deps import error

        raise error("EMAIL_EXISTS", "A user with this email already exists.", 409)
    try:
        role = validate_role(payload.role)
    except ValueError as exc:
        from app.deps import error

        raise error("VALIDATION_ERROR", str(exc), 422)

    user = User(
        full_name=payload.full_name,
        email=normalized_email,
        role=role,
        station_unit=payload.station_unit,
        password_hash=hash_password(payload.password),
        is_active=payload.is_active,
        email_alerts_enabled=payload.email_alerts_enabled,
    )
    db.add(user)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id if actor else None,
        action="user_created",
        entity_type="user",
        entity_id=str(user.id),
        detail={"email": normalized_email, "role": role},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.patch("/{user_id}", dependencies=[Depends(require_permission("manage_users"))])
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("manage_users")),
) -> UserResponse:
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        from app.deps import error

        raise error("USER_NOT_FOUND", "User not found.", 404)

    changes: dict[str, object] = {}
    if "full_name" in payload.model_fields_set and payload.full_name is not None:
        changes["full_name"] = payload.full_name
        user.full_name = payload.full_name
    if "role" in payload.model_fields_set and payload.role is not None:
        try:
            role = validate_role(payload.role)
        except ValueError as exc:
            from app.deps import error

            raise error("VALIDATION_ERROR", str(exc), 422)
        if user.id == actor.id and role != "admin":
            from app.deps import error

            raise error(
                "SELF_ADMIN_LOCKOUT",
                "You cannot demote your own administrator account.",
                409,
            )
        if role != "admin" and user.role == "admin" and user.is_active:
            try:
                forbid_last_active_admin(db, user)
            except RuntimeError as exc:
                from app.deps import error

                raise error("LAST_ACTIVE_ADMIN", str(exc), 409)
        changes["role"] = role
        user.role = role
    if "station_unit" in payload.model_fields_set:
        changes["station_unit"] = payload.station_unit
        user.station_unit = payload.station_unit
    if "is_active" in payload.model_fields_set and payload.is_active is not None:
        changes["is_active"] = payload.is_active
        if payload.is_active is False:
            if user.id == actor.id:
                from app.deps import error

                raise error(
                    "SELF_ADMIN_LOCKOUT",
                    "You cannot deactivate your own administrator account.",
                    409,
                )
            try:
                forbid_last_active_admin(db, user)
            except RuntimeError as exc:
                from app.deps import error

                raise error("LAST_ACTIVE_ADMIN", str(exc), 409)
        user.is_active = payload.is_active

    if (
        "email_alerts_enabled" in payload.model_fields_set
        and payload.email_alerts_enabled is not None
    ):
        changes["email_alerts_enabled"] = payload.email_alerts_enabled
        user.email_alerts_enabled = payload.email_alerts_enabled

    db.add(user)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id if actor else None,
        action="user_updated",
        entity_type="user",
        entity_id=str(user.id),
        detail=changes,
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


@router.post("/{user_id}/reset-password", dependencies=[Depends(require_permission("manage_users"))])
def reset_password(
    user_id: int,
    payload: PasswordReset,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("manage_users")),
) -> dict:
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        from app.deps import error

        raise error("USER_NOT_FOUND", "User not found.", 404)
    user.password_hash = hash_password(payload.password)
    db.add(user)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id if actor else None,
        action="password_reset",
        entity_type="user",
        entity_id=str(user.id),
        detail={},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return {"status": "password_reset"}


@router.post("/{user_id}/deactivate", dependencies=[Depends(require_permission("manage_users"))])
def deactivate_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("manage_users")),
) -> UserResponse:
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        from app.deps import error

        raise error("USER_NOT_FOUND", "User not found.", 404)
    if user.id == actor.id:
        from app.deps import error

        raise error(
            "SELF_ADMIN_LOCKOUT",
            "You cannot deactivate your own administrator account.",
            409,
        )
    try:
        forbid_last_active_admin(db, user)
    except RuntimeError as exc:
        from app.deps import error

        raise error("LAST_ACTIVE_ADMIN", str(exc), 409)

    user.is_active = False
    db.add(user)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id if actor else None,
        action="user_deactivated",
        entity_type="user",
        entity_id=str(user.id),
        detail={"is_active": False},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)
