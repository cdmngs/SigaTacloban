from __future__ import annotations

import os

# Force isolated test settings even if a developer has database credentials in
# their process environment or local .env.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["JWT_SECRET_KEY"] = "siga-test-only-secret-not-for-deployment"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import AuditLog, User
from app.security import hash_password
from app.auth import login_failures


@pytest.fixture(autouse=True)
def reset_login_limiter():
    login_failures.clear()
    yield
    login_failures.clear()


@pytest.fixture
def db_session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def seeded_client(db_session_factory):
    factory = db_session_factory

    def override_get_db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    with factory() as session:
        for role in ("admin", "prevention", "operations", "analyst"):
            session.add(
                User(
                    full_name=f"{role.title()} User",
                    email=f"{role}@bfp.gov.ph",
                    role=role,
                    station_unit="BFP Tacloban",
                    password_hash=hash_password("ValidPass123!"),
                    is_active=True,
                )
            )
        session.commit()

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client

    app.dependency_overrides.clear()


def login(client: TestClient, role: str, password: str = "ValidPass123!") -> dict:
    return client.post(
        "/auth/login",
        json={"email": f"{role}@bfp.gov.ph", "password": password},
        headers={"X-Requested-With": "SigaTacloban"},
    )
