from __future__ import annotations

from datetime import date, datetime

from app.models import Barangay, Incident, WeatherHistoryCache
from app.ml.city_weather import (
    aggregate_city_monthly_weather,
    backfill_city_weather,
    city_weather_coordinates,
)
from app.ml.config import TACLOBAN_CITY_CENTER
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


def test_city_monthly_weather_uses_only_fixed_city_center_and_aggregates_fields(
    db_session_factory,
):
    old_coordinates = [(11.23, 125.00), (11.30, 124.95)]
    city_center = TACLOBAN_CITY_CENTER
    values = [
        (date(2024, 6, 1), city_center, 30, 70, 0.5, 10),
        (date(2024, 6, 2), city_center, 34, 90, 0, 20),
    ]
    with db_session_factory() as db:
        db.add_all(
            WeatherHistoryCache(
                latitude=latitude,
                longitude=longitude,
                date=datetime.combine(day, datetime.min.time()),
                temp_max=temperature,
                humidity_mean=humidity,
                precipitation_sum=rainfall,
                wind_max=wind,
            )
            for day, (latitude, longitude), temperature, humidity, rainfall, wind in values
        )
        db.add_all(
            WeatherHistoryCache(
                latitude=latitude,
                longitude=longitude,
                date=datetime(2024, 6, 1),
                temp_max=50,
                humidity_mean=1,
                precipitation_sum=100,
                wind_max=100,
            )
            for latitude, longitude in old_coordinates
        )
        db.commit()

        monthly = aggregate_city_monthly_weather(
            db,
            date(2024, 6, 1),
            date(2024, 6, 2),
        )

    assert city_weather_coordinates() == [city_center]
    assert monthly == [
        {
            "year": 2024,
            "month": 6,
            "weather_days_covered": 2,
            "weather_days_expected": 2,
            "rainfall_total_mm": 0.5,
            "mean_temperature_max_c": 32.0,
            "mean_humidity_pct": 80.0,
            "maximum_wind_kmh": 20.0,
            "rainy_days": 0,
        }
    ]


def test_city_weather_backfill_uses_only_fixed_city_center(
    db_session_factory,
    monkeypatch,
):
    import app.ml.city_weather as city_weather

    old_coordinates = [(11.23, 125.00), (11.30, 124.95)]
    city_center = TACLOBAN_CITY_CENTER
    calls = []

    async def fake_fetch_dates(db, latitude, longitude, start_date, end_date):
        calls.append((latitude, longitude, start_date, end_date))
        return {}, 1, 0, 0

    monkeypatch.setattr(city_weather, "fetch_dates", fake_fetch_dates)
    with db_session_factory() as db:
        db.add_all(
            WeatherHistoryCache(
                latitude=latitude,
                longitude=longitude,
                date=datetime(2016, 1, 1),
                temp_max=30,
            )
            for latitude, longitude in old_coordinates
        )
        db.commit()
        summary = __import__("asyncio").run(
            backfill_city_weather(
                db,
                date(2016, 1, 1),
                date(2016, 1, 31),
            )
        )

    assert summary == {
        "coordinates": 1,
        "requests": 1,
        "missing_days": 0,
        "failed_chunks": 0,
    }
    assert calls == [
        (city_center[0], city_center[1], date(2016, 1, 1), date(2016, 1, 31))
    ]
