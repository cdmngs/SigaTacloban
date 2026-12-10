from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.audit import utc_now
from app.config import DATABASE_URL
from app.models import AuditLog, User
from app.security import hash_password, verify_password


AUDIT_DETAIL = {"message": "bulk dev reset by script"}


def refuse_production(app_env: str | None, force: bool) -> None:
    if (app_env or "").strip().casefold() == "production" and not force:
        raise ValueError("APP_ENV is production; pass --force to override.")


def reset_passwords(
    session: Session,
    new_password: str,
    emails: Sequence[str] | None = None,
) -> list[User]:
    requested_emails = sorted({email.strip().casefold() for email in emails or ()})
    statement = select(User).order_by(User.id)
    if requested_emails:
        statement = statement.where(func.lower(User.email).in_(requested_emails))

    users = list(session.scalars(statement).all())
    if not users:
        raise ValueError("No matching users were found.")

    if requested_emails:
        found_emails = {user.email.casefold() for user in users}
        missing_emails = sorted(set(requested_emails) - found_emails)
        if missing_emails:
            raise ValueError(
                "No user found for: " + ", ".join(missing_emails)
            )

    now = utc_now()
    for user in users:
        user.password_hash = hash_password(new_password)
        user.updated_at_utc = now
        session.add(
            AuditLog(
                actor_user_id=None,
                action="password_reset",
                entity_type="user",
                entity_id=str(user.id),
                detail=dict(AUDIT_DETAIL),
                created_at_utc=now,
            )
        )

    session.commit()
    return users


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Reset local SigaTacloban user passwords."
    )
    parser.add_argument(
        "--password",
        help="New password. Prefer the NEW_PASSWORD environment variable instead.",
    )
    parser.add_argument(
        "--email",
        action="append",
        help="Reset only this email; repeat to select multiple users.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the confirmation prompt.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow the operation when APP_ENV is production.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        refuse_production(os.getenv("APP_ENV"), args.force)
    except ValueError as error:
        parser.error(str(error))

    new_password = args.password if args.password is not None else os.getenv("NEW_PASSWORD")
    if not new_password:
        parser.error("Set NEW_PASSWORD or provide --password.")
    if len(new_password) < 12:
        parser.error("The new password must be at least 12 characters.")
    if not DATABASE_URL:
        parser.error("DATABASE_URL is not configured.")

    if not args.yes and input("Type YES to reset the selected passwords: ") != "YES":
        print("Password reset cancelled.", file=sys.stderr)
        return 1

    engine = None
    try:
        engine = create_engine(DATABASE_URL, pool_pre_ping=True)
        with Session(engine) as session:
            users = reset_passwords(session, new_password, args.email)
            results = [
                (user.email, verify_password(user.password_hash, new_password))
                for user in users
            ]
    except ValueError as error:
        print(f"Password reset failed: {error}", file=sys.stderr)
        return 1
    except SQLAlchemyError as error:
        print(
            f"Password reset failed ({type(error).__name__}).",
            file=sys.stderr,
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()

    emails = ", ".join(email for email, _passed in results)
    noun = "user" if len(results) == 1 else "users"
    print(f"Updated {len(results)} {noun}: {emails}")
    passed = True
    for email, verified in results:
        print(f"{'PASS' if verified else 'FAIL'} {email}")
        passed = passed and verified
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
