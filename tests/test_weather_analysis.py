from __future__ import annotations

from datetime import date, datetime

from app.models import Barangay, Incident
from app.ml.weather_analysis import (
    bootstrap_ci,
    control_days,
    fetch_dates,
    parse_archive_payload,
    permutation_pvalue,
    summarize_measure,
)
from tests.conftest import login


def test_synthetic_known_difference_and_no_difference():
    incident = [40.0, 41.0, 42.0, 43.0, 44.0]
    control = [30.0, 31.0, 32.0, 33.0, 34.0]
    lower, upper = bootstrap_ci(incident, control, resamples=500)
    assert lower > 0
    assert upper > 0
    p_value = permutation_pvalue(incident, control, resamples=500)
    assert p_value < 0.05

    result = summarize_measure("temperature", [31.0, 32.0], [31.0, 32.0])
    assert "no detectable difference" in result["verdict"]


def test_control_days_exclude_incident_and_three_day_windows():
    incident_dates = [date(2024, 6, 10), date(2024, 6, 20)]
    candidates = control_days(
        date(2024, 6, 10),
        incident_dates,
        date(2024, 12, 31),
        limit=100,
        seed=42,
    )
    assert date(2024, 6, 10) not in candidates
    assert date(2024, 6, 7) not in candidates
    assert date(2024, 6, 13) not in candidates
    assert date(2024, 6, 20) not in candidates
    assert date(2024, 6, 17) not in candidates
    assert date(2024, 6, 23) not in candidates


def test_missing_data_is_not_converted_to_zero():
    payload = {
        "daily": {
            "time": ["2024-06-10"],
            "temperature_2m_max": [None],
            "precipitation_sum": [None],
            "wind_speed_10m_max": [None],
            "relative_humidity_2m_mean": [None],
        }
    }
    assert parse_archive_payload(payload) == {}


def test_archive_single_object_and_array_shapes():
    daily = {
        "time": ["2024-06-10"],
        "temperature_2m_max": [34.0],
        "precipitation_sum": [0.5],
        "wind_speed_10m_max": [21.0],
        "hourly": {
            "time": ["2024-06-10T00:00", "2024-06-10T12:00"],
            "relative_humidity_2m": [70.0, 80.0],
        },
    }
    single = parse_archive_payload(daily)
    array = parse_archive_payload([daily])
    assert single == array
    assert single["2024-06-10"]["humidity_mean"] == 75.0
    assert single["2024-06-10"]["temp_max"] == 34.0


def test_weather_analysis_permission_and_gate(seeded_client):
    login(seeded_client, "analyst")
    denied_gate = seeded_client.post(
        "/api/ml/weather-analysis/run",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert denied_gate.status_code == 409

    login(seeded_client, "operations")
    denied = seeded_client.post(
        "/api/ml/weather-analysis/run",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert denied.status_code == 403


def test_cache_reuse(db_session_factory, monkeypatch):
    import app.ml.weather_analysis as weather_analysis

    async def upstream(latitude, longitude, start_date, end_date):
        return {
            "daily": {
                "time": [start_date.isoformat()],
                "temperature_2m_max": [33.0],
                "precipitation_sum": [0.5],
                "wind_speed_10m_max": [22.0],
            },
            "hourly": {
                "time": [f"{start_date.isoformat()}T00:00", f"{start_date.isoformat()}T12:00"],
                "relative_humidity_2m": [70.0, 80.0],
            },
        }

    monkeypatch.setattr(weather_analysis, "fetch_archive_payload", upstream)
    with db_session_factory() as db:
        values, requests, missing, chunks_failed = __import__("asyncio").run(fetch_dates(
            db,
            11.24,
            125.0,
            date(2024, 6, 10),
            date(2024, 6, 10),
        ))
        assert requests == 1
        assert missing == 0
        assert chunks_failed == 0
        assert values["2024-06-10"]["temp_max"] == 33.0

        values, requests, missing, chunks_failed = __import__("asyncio").run(fetch_dates(
            db,
            11.24,
            125.0,
            date(2024, 6, 10),
            date(2024, 6, 10),
        ))
        assert requests == 0
        assert missing == 0
        assert chunks_failed == 0
