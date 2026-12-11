from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Barangay, Incident, User
from app.security import hash_password


def incident_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with factory() as session:
        for role in ("admin", "operations", "analyst"):
            session.add(
                User(
                    full_name=f"{role.title()} User",
                    email=f"{role}@bfp.gov.ph",
                    role=role,
                    password_hash=hash_password("ValidPass123!"),
                    is_active=True,
                )
            )
        session.add(Barangay(id=1, name="Brgy. 56", city="Tacloban City"))
        session.commit()

    client = TestClient(app, raise_server_exceptions=False)
    return client, factory, engine


def login(client: TestClient, role: str) -> None:
    response = client.post(
        "/auth/login",
        json={"email": f"{role}@bfp.gov.ph", "password": "ValidPass123!"},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert response.status_code == 200


def test_create_appears_in_filtered_list_and_severity_is_suggested():
    client, factory, engine = incident_client()
    try:
        login(client, "admin")
        response = client.post(
            "/incidents",
            json={
                "incident_id": "API-001",
                "incident_datetime": "2026-01-15T10:30:00+08:00",
                "barangay_id": 1,
                "fire_class": "Residential",
                "alarm_status": "2nd Alarm",
                "injured": 0,
                "fatalities": 0,
                "damage_php": 0,
            },
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["severity"] == "High"
        assert body["injured"] == 0
        assert body["damage_php"] == 0
        assert body["mock_fields"] == {}

        filtered = client.get(
            "/incidents",
            params={
                "q": "API-001",
                "barangay": "Brgy. 56",
                "damage_min": "0",
                "damage_max": "0",
                "severity": "High",
                "page": 1,
                "page_size": 200,
            },
        )
        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["incident_id"] == "API-001"
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_blank_damage_and_zero_damage_are_distinct():
    client, factory, engine = incident_client()
    try:
        login(client, "operations")
        zero = client.post(
            "/incidents",
            json={
                "incident_id": "ZERO-001",
                "incident_datetime": "2026-01-15T10:30:00+08:00",
                "barangay_id": 1,
                "fire_class": "Residential",
                "damage_php": 0,
            },
            headers={"X-Requested-With": "SigaTacloban"},
        )
        blank = client.post(
            "/incidents",
            json={
                "incident_id": "BLANK-001",
                "incident_datetime": "2026-01-16T10:30:00+08:00",
                "barangay_id": 1,
                "fire_class": "Residential",
                "damage_php": None,
            },
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert zero.status_code == 201
        assert blank.status_code == 201

        with factory() as session:
            records = {
                record.incident_id: record.damage_php
                for record in session.scalars(select(Incident)).all()
            }
        assert records["ZERO-001"] == 0
        assert records["BLANK-001"] is None

        patch = client.patch(
            "/incidents/BLANK-001",
            json={"damage_php": 0},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert patch.status_code == 200
        assert patch.json()["damage_php"] == 0

        clear = client.patch(
            "/incidents/BLANK-001",
            json={"damage_php": None},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert clear.status_code == 200
        assert clear.json()["damage_php"] is None
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_permissions_logged_out_and_validation():
    client, factory, engine = incident_client()
    try:
        logged_out = client.get("/incidents")
        assert logged_out.status_code == 401

        login(client, "analyst")
        denied = client.post(
            "/incidents",
            json={"incident_id": "DENIED-001", "damage_php": 0},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert denied.status_code == 403

        login(client, "admin")
        missing_longitude = client.post(
            "/incidents",
            json={
                "incident_id": "LOC-001",
                "latitude": 11.24,
                "longitude": None,
            },
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert missing_longitude.status_code == 422

        future = client.post(
            "/incidents",
            json={
                "incident_id": "FUTURE-001",
                "incident_datetime": (
                    datetime.now(timezone.utc) + timedelta(days=2)
                ).isoformat(),
            },
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert future.status_code == 422

        negative = client.post(
            "/incidents",
            json={"incident_id": "NEG-001", "injured": -1},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert negative.status_code == 422

        unknown_barangay = client.post(
            "/incidents",
            json={"incident_id": "BAR-999", "barangay_id": 999},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert unknown_barangay.status_code == 404
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_pagination_export_and_delete():
    client, factory, engine = incident_client()
    try:
        login(client, "operations")
        for number in range(3):
            response = client.post(
                "/incidents",
                json={
                    "incident_id": f"PAGE-{number}",
                    "incident_datetime": "2026-01-15T10:30:00+08:00",
                    "barangay_id": 1,
                    "fire_class": "Residential",
                },
                headers={"X-Requested-With": "SigaTacloban"},
            )
            assert response.status_code == 201

        page = client.get("/incidents", params={"page": 2, "page_size": 2})
        assert page.status_code == 200
        assert page.json()["total"] == 3
        assert page.json()["page"] == 2
        assert len(page.json()["items"]) == 1

        exported = client.get("/incidents/export.csv", params={"barangay": "Brgy. 56"})
        assert exported.status_code == 200
        assert "incident_id,date,time,barangay,location_text,fire_class" in exported.text
        assert "PAGE-0" in exported.text

        deleted = client.delete(
            "/incidents/PAGE-0",
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert deleted.status_code == 204
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()
