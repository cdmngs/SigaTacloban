from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
MANILA = timezone(timedelta(hours=8), name="Asia/Manila")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Barangay, Incident, User
from app.security import hash_password


def make_client(records: list[Incident], barangays: list[Barangay] | None = None):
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
        session.add(
            User(
                full_name="Admin User",
                email="admin@bfp.gov.ph",
                role="admin",
                password_hash=hash_password("ValidPass123!"),
                is_active=True,
            )
        )
        for barangay in barangays or []:
            session.add(barangay)
        session.flush()
        for record in records:
            session.add(record)
        session.commit()

    client = TestClient(app, raise_server_exceptions=False)
    login = client.post(
        "/auth/login",
        json={"email": "admin@bfp.gov.ph", "password": "ValidPass123!"},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert login.status_code == 200
    return client, factory, engine


def utc(year: int, month: int, day: int, hour: int = 12) -> datetime:
    # The database contract stores UTC-naive DATETIME values.
    return datetime(year, month, day, hour, tzinfo=timezone.utc).replace(tzinfo=None)


def test_overview_nulls_and_damage_outlier_fixture():
    barangays = [Barangay(id=1, name="Brgy. 1", city="Tacloban City")]
    records = [
        Incident(
            incident_id="F-1",
            barangay_id=None,
            incident_datetime_utc=utc(2026, 1, 2),
            severity="Low",
            injured=None,
            fatalities=None,
            damage_php=None,
            mock_fields=["response_time_min"],
        ),
        Incident(
            incident_id="F-2",
            barangay_id=1,
            incident_datetime_utc=utc(2026, 2, 2),
            severity="High",
            injured=2,
            fatalities=0,
            damage_php=Decimal("200000000"),
            mock_fields=None,
        ),
        Incident(
            incident_id="F-3",
            barangay_id=1,
            incident_datetime_utc=utc(2025, 12, 2),
            severity="Moderate",
            injured=1,
            fatalities=None,
            damage_php=Decimal("50000"),
            mock_fields=None,
        ),
    ]
    client, factory, engine = make_client(records, barangays)
    try:
        response = client.get(
            "/stats/overview",
            params={
                "exclude_damage_outliers": "true",
                "damage_outlier_threshold_php": "100000000",
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total_incidents"] == 2
        assert body["injured"] is None
        assert body["fatalities"] is None
        assert body["total_casualties"] is None
        assert body["total_damage_php"] is None
        assert body["includes_mock_fields"] is True
        assert body["unknown_barangay_incidents"] == 1
        assert body["outlier_filter"]["excluded"] is True
        assert body["data_as_of"]
        assert "Unknown values" in body["note"]
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_monthly_yearly_and_hour_use_asia_manila_grouping():
    records = [
        Incident(
            incident_id="M-1",
            barangay_id=None,
            incident_datetime_utc=utc(2025, 12, 31, 16),
            mock_fields=None,
        ),
        Incident(
            incident_id="M-2",
            barangay_id=None,
            incident_datetime_utc=utc(2026, 1, 1, 16),
            mock_fields=None,
        ),
    ]
    client, factory, engine = make_client(records)
    try:
        monthly = client.get("/stats/monthly").json()["items"]
        assert monthly == [
            {"year": 2026, "month": 1, "incident_count": 2},
        ]
        yearly = client.get("/stats/yearly").json()["items"]
        assert yearly == [{"year": 2026, "incident_count": 2}]
        hourly = {
            item["hour"]: item["incident_count"]
            for item in client.get("/stats/by-hour").json()["items"]
        }
        assert hourly[0] == 2
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_import_acceptance_yearly_counts():
    csv_path = Path(__file__).resolve().parents[1] / "SigaTacloban_incidents_import.csv"
    records: list[Incident] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            local = datetime.strptime(
                f"{row['date']} {row['time']}",
                "%Y-%m-%d %H:%M",
            ).replace(tzinfo=MANILA)
            utc_value = local.astimezone(timezone.utc).replace(tzinfo=None)
            records.append(
                Incident(
                    incident_id=row["incident_id"],
                    barangay_id=None,
                    incident_datetime_utc=utc_value,
                    fire_class=row["fire_class"] or None,
                    severity=row["severity"] or None,
                    alarm_status=row["alarm_status"] or None,
                    cause=row["cause"] or None,
                    response_time_min=(
                        Decimal(row["response_time_min"])
                        if row["response_time_min"] else None
                    ),
                    injured=int(row["injured"]) if row["injured"] else None,
                    fatalities=int(row["fatalities"]) if row["fatalities"] else None,
                    damage_php=(
                        Decimal(row["damage_php"])
                        if row["damage_php"] else None
                    ),
                    mock_fields=[
                        key
                        for key, csv_key in (
                            ("cause", "cause_is_mock"),
                            ("response_time_min", "response_is_mock"),
                            ("coordinates", "coords_are_mock"),
                            ("weather", "weather_is_mock"),
                        )
                        if row.get(csv_key) == "1"
                    ],
                )
            )

    client, factory, engine = make_client(records)
    try:
        items = client.get("/stats/yearly").json()["items"]
        counts = [item["incident_count"] for item in items]
        assert counts == [15, 5, 30, 22, 15, 20, 10, 14, 18, 19]
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_baseline_risk_index_is_explainable_and_shrunk():
    barangays = [
        Barangay(
            id=1,
            name="Brgy. A",
            city="Tacloban City",
            psgc_code="083747001",
        ),
        Barangay(
            id=2,
            name="Brgy. B",
            city="Tacloban City",
            psgc_code="083747002",
        ),
    ]
    records = [
        Incident(
            incident_id="R-1",
            barangay_id=1,
            incident_datetime_utc=utc(2025, 1, 1),
            severity="High",
        ),
        Incident(
            incident_id="R-2",
            barangay_id=2,
            incident_datetime_utc=utc(2024, 1, 1),
            severity="Low",
        ),
    ]
    client, factory, engine = make_client(records, barangays)
    try:
        response = client.get("/stats/by-barangay")
        assert response.status_code == 200

        body = client.get("/risk/baseline", params={"years": 5}).json()
        assert body["analysis_window"]["years"] == 5
        assert body["items"]
        assert body["items"][0]["barangay"] == "Brgy. A"
        assert body["items"][0]["risk_index"] == 93.75
        assert body["items"][0]["components"]["severity_index"] == 75.0
        assert body["items"][0]["components"]["recent_index"] == 100.0
        assert 0 <= body["items"][1]["risk_index"] <= 100
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()
