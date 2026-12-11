from __future__ import annotations

import pytest
from sqlalchemy import select

from app.config import TACLOBAN_LATITUDE_BOUNDS, TACLOBAN_LONGITUDE_BOUNDS
from app.coverage import (
    calculate_coverage,
    estimated_response_minutes,
    haversine_distance_m,
)
from app.models import AuditLog, Barangay, Station


CSRF = {"X-Requested-With": "SigaTacloban"}


def login(client, role: str) -> None:
    response = client.post(
        "/auth/login",
        json={"email": f"{role}@bfp.gov.ph", "password": "ValidPass123!"},
        headers=CSRF,
    )
    assert response.status_code == 200


def square_boundary(latitude: float, longitude: float, delta: float = 0.0002) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [[
            [longitude - delta, latitude - delta],
            [longitude + delta, latitude - delta],
            [longitude + delta, latitude + delta],
            [longitude - delta, latitude + delta],
            [longitude - delta, latitude - delta],
        ]],
    }


def test_distance_and_response_minutes_use_straight_line_assumption():
    distance = haversine_distance_m(0, 0, 0, 1)

    assert distance == pytest.approx(111_195, rel=0.001)
    assert estimated_response_minutes(distance) == pytest.approx(397.1, rel=0.001)


def test_coverage_without_active_stations_is_explicitly_unavailable():
    area = Barangay(
        id=901,
        name="Central",
        boundary_geojson=square_boundary(11.25, 125.0),
    )

    result = calculate_coverage([area], [])

    assert result["available"] is False
    assert result["items"] == []
    assert result["summary"]["total_barangays"] == 1
    assert result["summary"]["covered_count"] is None
    assert result["summary"]["underserved_count"] is None
    assert result["summary"]["coverage_percent"] is None


def test_station_permissions_bounds_and_coverage_recalculation(
    seeded_client,
    db_session_factory,
):
    latitude = sum(TACLOBAN_LATITUDE_BOUNDS) / 2
    longitude = sum(TACLOBAN_LONGITUDE_BOUNDS) / 2
    with db_session_factory() as session:
        area = Barangay(
            name="Central",
            city="Tacloban City",
            boundary_geojson=square_boundary(latitude, longitude),
        )
        session.add(area)
        session.commit()
        barangay_id = area.id

    payload = {
        "name": "Central Fire Station",
        "station_code": "CENTRAL-01",
        "address": "Downtown",
        "barangay_id": barangay_id,
        "latitude": latitude,
        "longitude": longitude,
    }

    login(seeded_client, "operations")
    denied = seeded_client.post("/api/stations", json=payload, headers=CSRF)
    assert denied.status_code == 403

    login(seeded_client, "admin")
    outside = {**payload, "latitude": 11.0}
    rejected = seeded_client.post("/api/stations", json=outside, headers=CSRF)
    assert rejected.status_code == 422
    assert "Tacloban City" in rejected.text

    created = seeded_client.post("/api/stations", json=payload, headers=CSRF)
    assert created.status_code == 201
    station = created.json()["station"]
    assert station["operational"] is True
    assert station["address"] == "Downtown"

    duplicate = seeded_client.post(
        "/api/stations",
        json={**payload, "name": "Duplicate", "station_code": "central-01"},
        headers=CSRF,
    )
    assert duplicate.status_code == 409

    first_coverage = seeded_client.get("/api/coverage").json()
    first_item = first_coverage["items"][0]
    assert first_item["status"] == "covered"
    assert first_item["nearest_station"]["id"] == station["id"]
    assert first_item["estimated_response_minutes"] < 0.02

    moved = seeded_client.patch(
        f"/api/stations/{station['id']}",
        json={
            "latitude": TACLOBAN_LATITUDE_BOUNDS[1] - 0.001,
            "longitude": TACLOBAN_LONGITUDE_BOUNDS[1] - 0.001,
        },
        headers=CSRF,
    )
    assert moved.status_code == 200
    second_coverage = seeded_client.get("/api/coverage").json()
    second_item = second_coverage["items"][0]
    assert second_item["distance_m"] > first_item["distance_m"]
    assert second_item["status"] == "underserved"
    assert second_coverage["summary"]["underserved_count"] == 1

    deactivated = seeded_client.post(
        f"/api/stations/{station['id']}/deactivate",
        headers=CSRF,
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["station"]["operational"] is False
    after_deactivation = seeded_client.get("/api/coverage").json()
    assert after_deactivation["available"] is False
    assert after_deactivation["summary"]["covered_count"] is None

    with db_session_factory() as session:
        actions = session.scalars(
            select(AuditLog.action).where(
                AuditLog.entity_type == "station",
            )
        ).all()
    assert set(actions) == {
        "station_created",
        "station_updated",
        "station_deactivated",
    }


def test_prevention_can_manage_stations_but_analyst_cannot(seeded_client):
    login(seeded_client, "prevention")
    assert seeded_client.post(
        "/api/stations",
        json={
            "name": "Planning Station",
            "latitude": sum(TACLOBAN_LATITUDE_BOUNDS) / 2,
            "longitude": sum(TACLOBAN_LONGITUDE_BOUNDS) / 2,
        },
        headers=CSRF,
    ).status_code == 201

    login(seeded_client, "analyst")
    assert seeded_client.post(
        "/api/stations",
        json={
            "name": "Unauthorized Station",
            "latitude": sum(TACLOBAN_LATITUDE_BOUNDS) / 2,
            "longitude": sum(TACLOBAN_LONGITUDE_BOUNDS) / 2,
        },
        headers=CSRF,
    ).status_code == 403
