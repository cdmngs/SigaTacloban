from __future__ import annotations

import csv
import io
from pathlib import Path
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.importer import parse_csv
from app.main import app
from app.models import Barangay, ImportBatch, ImportError, Incident, User
from app.security import hash_password
from scripts import import_incidents as import_script


def import_client():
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
                full_name="Operations User",
                email="operations@bfp.gov.ph",
                role="operations",
                password_hash=hash_password("ValidPass123!"),
                is_active=True,
            )
        )
        for barangay_id, name in (
            (1, "Brgy. 56"),
            (2, "Brgy. 13"),
            (3, "Brgy. 44"),
            (4, "Brgy. 91"),
            (5, "Brgy. 96"),
        ):
            session.add(Barangay(id=barangay_id, name=name, city="Tacloban City"))
        csv_path = Path(__file__).resolve().parents[1] / "SigaTacloban_incidents_import.csv"
        if csv_path.is_file():
            with csv_path.open("r", encoding="utf-8-sig", newline="") as source:
                names = sorted({
                    row["barangay"].strip()
                    for row in csv.DictReader(source)
                    if row.get("barangay", "").strip()
                })
            existing_names = {"Brgy. 56", "Brgy. 13", "Brgy. 44", "Brgy. 91", "Brgy. 96"}
            next_id = 6
            for name in names:
                if name not in existing_names:
                    session.add(Barangay(id=next_id, name=name, city="Tacloban City"))
                    next_id += 1
        session.commit()

    client = TestClient(app, raise_server_exceptions=False)
    login = client.post(
        "/auth/login",
        json={"email": "operations@bfp.gov.ph", "password": "ValidPass123!"},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert login.status_code == 200
    return client, factory, engine


def csv_bytes(rows: list[dict[str, str]]) -> bytes:
    fieldnames = [
        "incident_id",
        "date",
        "time",
        "barangay",
        "fire_class",
        "severity",
        "cause",
        "response_time_min",
        "latitude",
        "longitude",
        "injured",
        "fatalities",
        "damage_php",
        "alarm_status",
        "location_text",
        "notes",
        "cause_is_mock",
        "response_is_mock",
        "coords_are_mock",
    ]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def test_dry_run_writes_nothing():
    client, factory, engine = import_client()
    try:
        content = csv_bytes(
            [
                {
                    "incident_id": "DRY-001",
                    "date": "2024-01-02",
                    "time": "10:00",
                    "barangay": "Brgy. 56",
                    "fire_class": "Residential",
                    "severity": "Low",
                    "cause": "Cooking",
                    "response_time_min": "5",
                    "latitude": "11.24",
                    "longitude": "125.00",
                    "injured": "0",
                    "fatalities": "0",
                    "damage_php": "0",
                    "alarm_status": "1st Alarm",
                    "notes": "",
                    "cause_is_mock": "0",
                    "response_is_mock": "0",
                    "coords_are_mock": "0",
                }
            ]
        )
        response = client.post(
            "/imports/incidents",
            params={"dry_run": "true"},
            files={"file": ("dry.csv", content, "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert response.status_code == 200
        assert response.json()["dry_run"] is True
        assert response.json()["inserted"] == 0
        assert response.json()["batch_id"] is None

        with factory() as session:
            assert session.scalar(select(Incident).where(Incident.incident_id == "DRY-001")) is None
            assert session.scalar(select(ImportBatch).limit(1)) is None
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_bfp_file_first_import_then_duplicates():
    client, factory, engine = import_client()
    try:
        csv_path = Path(__file__).resolve().parents[1] / "SigaTacloban_incidents_import.csv"
        content = csv_path.read_bytes()
        first = client.post(
            "/imports/incidents",
            files={"file": ("incidents_bfp_2016_2025.csv", content, "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert first.status_code == 200
        first_body = first.json()
        assert first_body["inserted"] == 168
        assert first_body["duplicates"] == 0
        assert first_body["rejected"] == 0

        second = client.post(
            "/imports/incidents",
            files={"file": ("incidents_bfp_2016_2025.csv", content, "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert second.status_code == 200
        second_body = second.json()
        assert second_body["inserted"] == 0
        assert second_body["duplicates"] == 168
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_bfp_import_matches_archive_statistics_monthly_chart_and_report():
    client, factory, engine = import_client()
    try:
        csv_path = Path(__file__).resolve().parents[1] / "SigaTacloban_incidents_import.csv"
        content = csv_path.read_bytes()
        imported = client.post(
            "/api/imports/incidents",
            files={"file": ("incidents_bfp_2016_2025.csv", content, "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert imported.status_code == 200
        assert imported.json()["inserted"] == 168
        assert imported.json()["rejected"] == 0

        archive_response = client.get("/api/incidents?page_size=200")
        assert archive_response.status_code == 200
        archive = archive_response.json()
        assert archive["total"] == 168
        incidents = archive["items"]
        year_2025 = [
            item
            for item in incidents
            if item["incident_datetime"] and item["incident_datetime"].startswith("2025-")
        ]
        assert len(year_2025) == 19

        selected = year_2025[0]
        incident_response = client.get(f"/api/incidents/{selected['incident_id']}")
        assert incident_response.status_code == 200
        assert incident_response.json()["incident_id"] == selected["incident_id"]

        barangay_stats = client.get("/api/stats/by-barangay").json()["items"]
        selected_barangay = selected["barangay"] or "Unknown"
        expected_barangay_count = sum(
            (item["barangay"] or "Unknown") == selected_barangay
            for item in incidents
        )
        assert {
            item["barangay"]: item["incident_count"] for item in barangay_stats
        }[selected_barangay] == expected_barangay_count

        overview = client.get("/api/stats/overview?year=2025").json()
        assert overview["total_incidents"] == len(year_2025)
        expected_damage = sum(
            (Decimal(str(item["damage_php"])) for item in year_2025),
            start=Decimal("0"),
        )
        expected_casualties = sum(
            item["injured"] + item["fatalities"] for item in year_2025
        )
        assert Decimal(overview["total_damage_php"]) == expected_damage
        assert overview["total_casualties"] == expected_casualties

        selected_month = selected["incident_datetime"][5:7]
        monthly_stats = client.get("/api/stats/monthly?year=2025").json()["items"]
        monthly_item = next(
            item for item in monthly_stats if f"{item['month']:02d}" == selected_month
        )
        expected_month_count = sum(
            item["incident_datetime"]
            and item["incident_datetime"].startswith(f"2025-{selected_month}-")
            for item in incidents
        )
        assert monthly_item["incident_count"] == expected_month_count

        with factory() as session:
            session.add(
                User(
                    full_name="Analyst User",
                    email="analyst@bfp.gov.ph",
                    role="analyst",
                    password_hash=hash_password("ValidPass123!"),
                    is_active=True,
                )
            )
            session.commit()

        analyst_login = client.post(
            "/auth/login",
            json={"email": "analyst@bfp.gov.ph", "password": "ValidPass123!"},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert analyst_login.status_code == 200
        report_response = client.post(
            "/api/reports",
            json={
                "title": "2025 incident verification",
                "dateStart": "2025-01-01",
                "dateEnd": "2025-12-31",
                "sections": ["executiveSummary", "incidentHistory", "trends"],
            },
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert report_response.status_code == 201
        report = report_response.json()
        snapshot = report["snapshot"]
        assert snapshot["summary"]["incidentCount"] == overview["total_incidents"]
        assert Decimal(snapshot["summary"]["totalDamagePhp"]) == Decimal(
            overview["total_damage_php"]
        )
        assert snapshot["summary"]["totalCasualties"] == overview["total_casualties"]
        assert selected["incident_id"] in {
            item["incidentId"] for item in snapshot["incidentHistory"]["items"]
        }
        assert {
            item["month"]: item["incidentCount"]
            for item in snapshot["trends"]["byMonth"]
        }[f"2025-{selected_month}"] == monthly_item["incident_count"]

        report_id = report["id"]
        first_pdf = client.get(f"/api/reports/{report_id}/pdf")
        second_pdf = client.get(f"/api/reports/{report_id}/pdf")
        assert first_pdf.status_code == second_pdf.status_code == 200
        assert first_pdf.content == second_pdf.content
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_duplicate_import_only_fills_a_blank_location_text():
    client, factory, engine = import_client()
    try:
        row = {
            "incident_id": "LOCATION-001",
            "date": "2024-01-02",
            "time": "10:00",
            "barangay": "Brgy. 56",
            "location_text": "",
        }
        first = client.post(
            "/imports/incidents",
            files={"file": ("location.csv", csv_bytes([row]), "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert first.status_code == 200
        assert first.json()["inserted"] == 1

        row["location_text"] = "Tacloban City Market"
        second = client.post(
            "/imports/incidents",
            files={"file": ("location.csv", csv_bytes([row]), "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert second.status_code == 200
        assert second.json()["inserted"] == 0
        assert second.json()["duplicates"] == 1
        assert second.json()["location_updates"] == 1

        row["location_text"] = "Replacement location"
        third = client.post(
            "/imports/incidents",
            files={"file": ("location.csv", csv_bytes([row]), "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert third.status_code == 200
        assert third.json()["location_updates"] == 0

        with factory() as session:
            incident = session.scalar(
                select(Incident).where(Incident.incident_id == "LOCATION-001")
            )
            assert incident.location_text == "Tacloban City Market"
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_cli_import_handles_repeated_ids_and_only_backfills_blank_location(
    db_session_factory,
    monkeypatch,
    tmp_path,
):
    with db_session_factory() as session:
        session.add(Barangay(id=1, name="Brgy. 56", city="Tacloban City"))
        session.commit()
    monkeypatch.setattr(import_script, "SessionLocal", db_session_factory)

    row = {
        "incident_id": "CLI-LOCATION-001",
        "date": "2024-01-02",
        "time": "10:00",
        "barangay": "Brgy. 56",
        "location_text": "",
    }
    source = tmp_path / "cli-import.csv"
    source.write_bytes(csv_bytes([row, {**row, "location_text": "Tacloban City Market"}]))
    first = import_script.run(source, dry_run=False)
    assert first["inserted"] == 1
    assert first["duplicates"] == 1
    assert first["location_updates"] == 1

    source.write_bytes(csv_bytes([{**row, "location_text": "Replacement location"}]))
    second = import_script.run(source, dry_run=False)
    assert second["inserted"] == 0
    assert second["location_updates"] == 0

    with db_session_factory() as session:
        incident = session.scalar(
            select(Incident).where(Incident.incident_id == "CLI-LOCATION-001")
        )
        assert incident.location_text == "Tacloban City Market"


def test_bad_rows_reject_but_good_rows_insert():
    client, factory, engine = import_client()
    try:
        content = csv_bytes(
            [
                {
                    "incident_id": "GOOD-001",
                    "date": "2024-01-02",
                    "time": "10:00",
                    "barangay": "Brgy. 56",
                    "fire_class": "Residential",
                    "severity": "Low",
                    "injured": "0",
                    "fatalities": "0",
                    "damage_php": "0",
                    "latitude": "11.24",
                    "longitude": "125.00",
                    "alarm_status": "1st Alarm",
                },
                {
                    "incident_id": "BAD-001",
                    "date": "2024-99-99",
                    "time": "10:00",
                    "barangay": "Unknown Place",
                    "fire_class": "Residential",
                    "injured": "-1",
                    "fatalities": "0",
                    "damage_php": "-5",
                    "latitude": "11.24",
                    "longitude": "",
                },
            ]
        )
        response = client.post(
            "/imports/incidents",
            files={"file": ("mixed.csv", content, "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["inserted"] == 1
        assert body["rejected"] >= 1
        assert body["batch_id"] is not None
        assert len(body["first_100_errors"]) >= 1

        with factory() as session:
            assert session.scalar(select(Incident).where(Incident.incident_id == "GOOD-001")) is not None
            assert session.scalar(select(Incident).where(Incident.incident_id == "BAD-001")) is None
            errors = session.scalars(
                select(ImportError).where(ImportError.import_batch_id == body["batch_id"])
            ).all()
            assert len(errors) >= 1
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_import_history_and_error_csv():
    client, factory, engine = import_client()
    try:
        content = csv_bytes(
            [
                {
                    "incident_id": "",
                    "date": "bad",
                    "time": "bad",
                    "barangay": "Unknown",
                    "injured": "-1",
                }
            ]
        )
        response = client.post(
            "/imports/incidents",
            files={"file": ("bad.csv", content, "text/csv")},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert response.status_code == 200
        batch_id = response.json()["batch_id"]

        history = client.get("/imports")
        assert history.status_code == 200
        assert len(history.json()["items"]) == 1
        assert history.json()["max_upload_bytes"] == 10 * 1024 * 1024
        assert history.json()["items"][0]["imported_by"] == "Operations User"

        errors = client.get(f"/imports/{batch_id}/errors.csv")
        assert errors.status_code == 200
        assert "error_code" in errors.text
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def test_parse_importer_null_vs_zero_and_mock_fields():
    csv_text = """incident_id,date,time,barangay,fire_class,severity,cause,response_time_min,latitude,longitude,injured,fatalities,damage_php,alarm_status,notes,cause_is_mock,response_is_mock,coords_are_mock
TEST-1,2024-01-02,10:00,Brgy. 56,Residential,Low,Unknown,10,11.24,125.00,0,0,0,1st Alarm,,1,1,1
TEST-2,2024-01-03,10:00,Brgy. 56,Residential,,,,,,,,,,1st Alarm,,,,,
"""
    valid, errors = parse_csv(
        csv_text,
        {"Brgy. 56": 1},
    )
    assert errors == []
    assert valid[0]["damage_php"] == 0
    assert valid[0]["injured"] == 0
    assert valid[0]["mock_fields"]["cause"] is True
    assert valid[0]["mock_fields"]["coordinates"] is True
    assert valid[1]["damage_php"] is None
