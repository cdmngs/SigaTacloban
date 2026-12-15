from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "db"
MIGRATION_NAME = re.compile(r"^\d+_[A-Za-z0-9_-]+\.sql$")
ADD_COLUMN = re.compile(
    r"^\s*ALTER\s+TABLE\s+`?([A-Za-z0-9_]+)`?\s+ADD\s+(?:COLUMN\s+)?`?([A-Za-z0-9_]+)`?",
    re.IGNORECASE,
)
load_dotenv(ROOT / ".env")


def database_url() -> str:
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and set it.")
    return value


def split_statements(sql: str) -> list[str]:
    # Migration files contain DDL only; semicolons inside string literals are not supported.
    return [statement.strip() for statement in sql.split(";") if statement.strip()]


def execute_migration_statement(connection: Connection, statement: str) -> None:
    add_column = ADD_COLUMN.match(statement)
    if add_column:
        table, column = add_column.groups()
        if inspect(connection).has_table(table):
            existing_columns = {
                item["name"] for item in inspect(connection).get_columns(table)
            }
            if column in existing_columns:
                print(f"Already present: {table}.{column}")
                return
    connection.exec_driver_sql(statement)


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
                    execute_migration_statement(connection, statement)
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
