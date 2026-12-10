from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "db"
MIGRATION_NAME = re.compile(r"^\d+_[A-Za-z0-9_-]+\.sql$")
load_dotenv(ROOT / ".env")


def database_url() -> str:
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and set it.")
    return value


def split_statements(sql: str) -> list[str]:
    # Migration files contain DDL only; semicolons inside string literals are not supported.
    return [statement.strip() for statement in sql.split(";") if statement.strip()]


def run_migrations() -> None:
    engine = create_engine(database_url(), pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SET time_zone = '+00:00'")
            connection.commit()
            connection.exec_driver_sql(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename VARCHAR(255) NOT NULL,
                    checksum CHAR(64) NOT NULL,
                    applied_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
                    PRIMARY KEY (filename)
                ) ENGINE=InnoDB
                  DEFAULT CHARACTER SET=utf8mb4
                  COLLATE=utf8mb4_unicode_ci
                """
            )
            connection.commit()

            migration_files = sorted(
                (
                    path for path in MIGRATIONS_DIR.iterdir()
                    if path.is_file() and MIGRATION_NAME.fullmatch(path.name)
                ),
                key=lambda path: (int(path.name.split("_", 1)[0]), path.name),
            )
            if not migration_files:
                raise RuntimeError(f"No numbered SQL migrations found in {MIGRATIONS_DIR}.")

            for path in migration_files:
                sql = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                applied_checksum = connection.execute(
                    text("SELECT checksum FROM schema_migrations WHERE filename = :filename"),
                    {"filename": path.name},
                ).scalar_one_or_none()
                if applied_checksum:
                    if applied_checksum != checksum:
                        raise RuntimeError(
                            f"Applied migration {path.name} has changed. "
                            "Create a new numbered migration instead of editing it."
                        )
                    print(f"Already applied: {path.name}")
                    continue

                print(f"Applying: {path.name}")
                for statement in split_statements(sql):
                    connection.exec_driver_sql(statement)
                connection.execute(
                    text(
                        "INSERT INTO schema_migrations (filename, checksum) "
                        "VALUES (:filename, :checksum)"
                    ),
                    {"filename": path.name, "checksum": checksum},
                )
                connection.commit()
                print(f"Applied: {path.name}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        run_migrations()
    except (OSError, RuntimeError, SQLAlchemyError) as error:
        print(f"Migration failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
