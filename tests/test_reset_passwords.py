from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.db import Base
from app.models import AuditLog, User
from app.security import hash_password, verify_password
import scripts.reset_passwords as reset_script
from scripts.reset_passwords import AUDIT_DETAIL, refuse_production, reset_passwords


OLD_PASSWORD = "PreviouslyUsed123!"
NEW_PASSWORD = "LocalDevelopment456!"


def add_user(session, email: str) -> User:
    user = User(
        full_name=email.split("@", 1)[0],
        email=email,
        role="analyst",
        password_hash=hash_password(OLD_PASSWORD),
        is_active=True,
    )
    session.add(user)
    session.flush()
    return user


def test_reset_passwords_hashes_each_user_and_audits_without_secrets(
    db_session_factory,
):
    with db_session_factory() as session:
        users = [
            add_user(session, "one@bfp.gov.ph"),
            add_user(session, "two@bfp.gov.ph"),
        ]
        session.commit()
        old_updated_at = {user.id: user.updated_at_utc for user in users}

        updated = reset_passwords(session, NEW_PASSWORD)

        assert [user.email for user in updated] == [
            "one@bfp.gov.ph",
            "two@bfp.gov.ph",
        ]
        assert all(
            verify_password(user.password_hash, NEW_PASSWORD)
            for user in updated
        )
        assert all(
            not verify_password(user.password_hash, OLD_PASSWORD)
            for user in updated
        )
        assert len({user.password_hash for user in updated}) == 2
        assert all(user.updated_at_utc >= old_updated_at[user.id] for user in updated)

        audit_rows = session.scalars(
            select(AuditLog).where(AuditLog.action == "password_reset")
        ).all()
        assert len(audit_rows) == 2
        for entry in audit_rows:
            assert entry.detail == AUDIT_DETAIL
            audit_text = json.dumps(entry.detail)
            assert NEW_PASSWORD not in audit_text
            assert OLD_PASSWORD not in audit_text
            assert all(user.password_hash not in audit_text for user in updated)


def test_reset_passwords_can_target_repeatable_email_selection(db_session_factory):
    with db_session_factory() as session:
        first = add_user(session, "one@bfp.gov.ph")
        second = add_user(session, "two@bfp.gov.ph")
        first_id, second_id = first.id, second.id
        session.commit()

        updated = reset_passwords(
            session,
            NEW_PASSWORD,
            ["ONE@bfp.gov.ph"],
        )
        assert [user.email for user in updated] == ["one@bfp.gov.ph"]

        session.expire_all()
        first = session.get(User, first_id)
        second = session.get(User, second_id)
        assert verify_password(first.password_hash, NEW_PASSWORD)
        assert verify_password(second.password_hash, OLD_PASSWORD)
        assert session.scalar(
            select(AuditLog).where(AuditLog.action == "password_reset")
        ).entity_id == str(first_id)


def test_unknown_selected_email_fails_without_partial_updates(db_session_factory):
    with db_session_factory() as session:
        first = add_user(session, "one@bfp.gov.ph")
        session.commit()
        old_hash = first.password_hash

        with pytest.raises(ValueError, match="No user found"):
            reset_passwords(
                session,
                NEW_PASSWORD,
                ["one@bfp.gov.ph", "missing@bfp.gov.ph"],
            )

        session.rollback()
        session.expire_all()
        assert session.get(User, first.id).password_hash == old_hash
        assert session.scalar(
            select(AuditLog).where(AuditLog.action == "password_reset")
        ) is None


def test_production_environment_requires_force():
    with pytest.raises(ValueError, match="APP_ENV is production"):
        refuse_production("Production", force=False)
    refuse_production("production", force=True)
    refuse_production("development", force=False)


def test_cli_prints_only_user_emails_and_verification_results(
    tmp_path,
    monkeypatch,
    capsys,
):
    database_path = tmp_path / "reset-test.sqlite"
    database_url = URL.create("sqlite", database=str(database_path))
    engine = create_engine(database_url)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        add_user(session, "one@bfp.gov.ph")
        session.commit()
    engine.dispose()

    monkeypatch.setattr(reset_script, "DATABASE_URL", str(database_url))
    monkeypatch.setenv("APP_ENV", "development")
    result = reset_script.main(["--password", NEW_PASSWORD, "--yes"])
    output = capsys.readouterr().out

    assert result == 0
    assert output == (
        "Updated 1 user: one@bfp.gov.ph\n"
        "PASS one@bfp.gov.ph\n"
    )
    assert NEW_PASSWORD not in output
