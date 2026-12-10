from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

ACCOUNTS = (
    ("admin@bfp.gov.ph", "admin"),
    ("analyst@bfp.gov.ph", "analyst"),
    ("operations@bfp.gov.ph", "operations"),
    ("prevention@bfp.gov.ph", "prevention"),
)


def database_url() -> str:
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("DATABASE_URL is not set.")
    return value


def seeded_accounts(connection) -> list[dict[str, object]]:
    rows = connection.execute(
        text(
            """
            SELECT id, email, role, password_hash
            FROM users
            WHERE email IN (:admin, :analyst, :operations, :prevention)
            ORDER BY email
            """
        ),
        {
            "admin": ACCOUNTS[0][0],
            "analyst": ACCOUNTS[1][0],
            "operations": ACCOUNTS[2][0],
            "prevention": ACCOUNTS[3][0],
        },
    ).mappings().all()
    by_email = {row["email"]: row for row in rows}
    if set(by_email) != {email for email, _role in ACCOUNTS}:
        raise RuntimeError("Expected all four seeded accounts; no changes were made.")
    for email, role in ACCOUNTS:
        if by_email[email]["role"] != role:
            raise RuntimeError(
                f"Seeded account role mismatch for {email}; no changes were made."
            )
    return [dict(by_email[email]) for email, _role in ACCOUNTS]


def print_targets(accounts: list[dict[str, object]]) -> None:
    print("Accounts selected for password rehash (no other user fields will change):")
    for account in accounts:
        print(f"  id={account['id']}  {account['email']}  role={account['role']}")


def rehash(apply: bool) -> int:
    from app.security import hash_password, verify_password

    password = os.getenv("SEED_USER_PASSWORD", "")
    if len(password) < 12:
        raise RuntimeError("SEED_USER_PASSWORD must be set to at least 12 characters.")

    engine = create_engine(database_url(), pool_pre_ping=True)
    prefixes: list[tuple[str, str]] = []
    updated_emails: set[str] = set()
    updated_count = 0
    try:
        with engine.begin() as connection:
            accounts = seeded_accounts(connection)
            print_targets(accounts)
            if not apply:
                print("Dry run only. Re-run with --apply to update these four hashes.")
                return 0

            seen_hashes: set[str] = set()
            for account in accounts:
                password_hash = str(account["password_hash"] or "")
                already_valid = (
                    password_hash.startswith("$argon2id$")
                    and verify_password(password_hash, password)
                    and password_hash not in seen_hashes
                )
                if not already_valid:
                    password_hash = hash_password(password)
                    if not verify_password(password_hash, password):
                        raise RuntimeError("Hash self-verification failed; transaction rolled back.")
                    result = connection.execute(
                        text(
                            """
                            UPDATE users
                            SET password_hash = :password_hash,
                                updated_at_utc = UTC_TIMESTAMP(6)
                            WHERE id = :id AND email = :email AND role = :role
                            """
                        ),
                        {
                            "password_hash": password_hash,
                            "id": account["id"],
                            "email": account["email"],
                            "role": account["role"],
                        },
                    )
                    if result.rowcount != 1:
                        raise RuntimeError(
                            f"Expected exactly one updated row for {account['email']}."
                        )
                    updated_count += 1
                    updated_emails.add(str(account["email"]))
                seen_hashes.add(password_hash)

            stored_hashes = connection.execute(
                text(
                    """
                    SELECT email, password_hash
                    FROM users
                    WHERE email IN (:admin, :analyst, :operations, :prevention)
                    """
                ),
                {
                    "admin": ACCOUNTS[0][0],
                    "analyst": ACCOUNTS[1][0],
                    "operations": ACCOUNTS[2][0],
                    "prevention": ACCOUNTS[3][0],
                },
            ).mappings().all()
            stored_by_email = {row["email"]: row["password_hash"] for row in stored_hashes}
            if set(stored_by_email) != {email for email, _role in ACCOUNTS}:
                raise RuntimeError("Could not verify all updated password hashes.")
            if len(set(stored_by_email.values())) != 4:
                raise RuntimeError("Hash salts are not unique; transaction rolled back.")
            for email, _role in ACCOUNTS:
                password_hash = stored_by_email[email]
                if not verify_password(password_hash, password):
                    raise RuntimeError(
                        f"Stored password hash verification failed for {email}."
                    )
                prefixes.append((email, password_hash[:7]))
    finally:
        engine.dispose()
    if apply:
        for email, prefix in prefixes:
            status = "updated" if email in updated_emails else "already valid"
            print(f"  {status} {email}: {prefix}")
        print(
            f"Updated {updated_count} password hash(es); all four verify and are distinct."
        )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Rehash the four managed SigaTacloban user passwords."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply the password hash updates; without this flag, perform a dry run.",
    )
    args = parser.parse_args()
    try:
        raise SystemExit(rehash(apply=args.apply))
    except (OSError, ValueError, RuntimeError, SQLAlchemyError) as error:
        print(f"Password rehash failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
