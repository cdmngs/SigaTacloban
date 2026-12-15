from __future__ import annotations

from sqlalchemy import create_engine, text

from scripts.migrate import execute_migration_statement


def test_add_column_migration_is_idempotent_and_preserves_existing_rows():
    engine = create_engine("sqlite://")
    statement = (
        "ALTER TABLE users ADD COLUMN "
        "email_alerts_enabled INTEGER NOT NULL DEFAULT 1"
    )
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL)"
            )
            connection.exec_driver_sql(
                "INSERT INTO users (id, email) VALUES (1, 'existing@bfp.gov.ph')"
            )
            execute_migration_statement(connection, statement)
            execute_migration_statement(connection, statement)
            row = connection.execute(
                text("SELECT email, email_alerts_enabled FROM users WHERE id = 1")
            ).one()
        assert row.email == "existing@bfp.gov.ph"
        assert row.email_alerts_enabled == 1
    finally:
        engine.dispose()
