from __future__ import annotations

import asyncio

import pytest

import app.weather as weather


@pytest.fixture(autouse=True)
def clear_weather_cache():
    weather._cache.clear()
    weather._cache_locks.clear()
    yield
    weather._cache.clear()
    weather._cache_locks.clear()


def test_archive_requests_get_longer_timeout_than_live_weather(monkeypatch):
    timeouts = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"ok": True}

    class AsyncClient:
        def __init__(self, timeout):
            timeouts.append(timeout)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, params):
            return Response()

    monkeypatch.setattr(weather.httpx, "AsyncClient", AsyncClient)
    asyncio.run(weather.fetch_upstream_json(weather.ARCHIVE_URL, {}))
    asyncio.run(weather.fetch_upstream_json(weather.FORECAST_URL, {}))

    assert timeouts == [
        weather.ARCHIVE_REQUEST_TIMEOUT_SECONDS,
        weather.REQUEST_TIMEOUT_SECONDS,
    ]


def test_current_weather_success(seeded_client, monkeypatch):
    async def upstream(url, params):
        assert params["latitude"] == "11.2444"
        assert params["longitude"] == "125.0039"
        assert params["timezone"] == "Asia/Manila"
        return {
            "current": {
                "time": "2026-11-21T20:30",
                "temperature_2m": 30.5,
                "apparent_temperature": 33.1,
                "relative_humidity_2m": 78,
                "precipitation": 1.2,
                "wind_speed_10m": 18.4,
                "wind_direction_10m": 45,
                "surface_pressure": 1008.2,
                "weather_code": 61,
            }
        }

    monkeypatch.setattr(weather, "fetch_upstream_json", upstream)
    from tests.conftest import login

    assert login(seeded_client, "analyst").status_code == 200
    response = seeded_client.get("/weather/current")
    assert response.status_code == 200
    body = response.json()
    assert body["temperatureC"] == 30.5
    assert body["feelsLikeC"] == 33.1
    assert body["humidityPercent"] == 78
    assert body["precipitationMm"] == 1.2
    assert body["windKph"] == 18.4
    assert body["windDirection"] == "NE"
    assert body["pressureHpa"] == 1008.2
    assert body["condition"] == "Rain"
    assert body["icon"] == "rain"
    assert body["source"] == "Open-Meteo"
    assert body["stale"] is False
    assert body["fetched_at"]


def test_current_weather_failure_returns_stale_cache(seeded_client, monkeypatch):
    calls = 0

    async def success(url, params):
        return {
            "current": {
                "time": "2026-11-21T20:30",
                "temperature_2m": 29.0,
                "apparent_temperature": 31.0,
                "relative_humidity_2m": 70,
                "precipitation": 0.0,
                "wind_speed_10m": 12.0,
                "wind_direction_10m": 180,
                "surface_pressure": 1009.0,
                "weather_code": 0,
            }
        }

    monkeypatch.setattr(weather, "fetch_upstream_json", success)
    from tests.conftest import login

    assert login(seeded_client, "admin").status_code == 200
    first = seeded_client.get("/weather/current")
    assert first.status_code == 200

    weather._cache["weather:current"]["cached_at_monotonic"] = 0

    async def failure(url, params):
        raise RuntimeError("network unavailable")

    monkeypatch.setattr(weather, "fetch_upstream_json", failure)
    stale = seeded_client.get("/weather/current")
    assert stale.status_code == 200
    assert stale.json()["temperatureC"] == 29.0
    assert stale.json()["stale"] is True
    assert stale.json()["source"] == "Open-Meteo"


def test_current_weather_failure_without_cache_is_unavailable(seeded_client, monkeypatch):
    async def failure(url, params):
        raise RuntimeError("network unavailable")

    monkeypatch.setattr(weather, "fetch_upstream_json", failure)
    from tests.conftest import login

    assert login(seeded_client, "prevention").status_code == 200
    response = seeded_client.get("/weather/current")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "WEATHER_UNAVAILABLE"


def test_forecast_success(seeded_client, monkeypatch):
    async def upstream(url, params):
        return {
            "daily": {
                "time": ["2026-11-21", "2026-11-22"],
                "temperature_2m_max": [31.0, 30.0],
                "temperature_2m_min": [25.0, 24.0],
                "precipitation_sum": [2.0, 0.0],
                "weather_code": [61, 1],
                "wind_speed_10m_max": [20.0, 15.0],
                "wind_direction_10m_dominant": [225, 180],
            }
        }

    monkeypatch.setattr(weather, "fetch_upstream_json", upstream)
    from tests.conftest import login

    assert login(seeded_client, "operations").status_code == 200
    response = seeded_client.get("/weather/forecast")
    assert response.status_code == 200
    body = response.json()
    assert len(body["days"]) == 2
    assert body["days"][0]["temperatureMaxC"] == 31.0
    assert body["days"][0]["precipitationMm"] == 2.0
    assert body["days"][0]["condition"] == "Rain"


def test_weather_history_does_not_infer_zero_incidents_from_missing_records(
    seeded_client,
    monkeypatch,
):
    async def upstream(url, params):
        return {
            "daily": {
                "time": [params["end_date"]],
                "temperature_2m_mean": [29.5],
                "precipitation_sum": [0.0],
            }
        }

    monkeypatch.setattr(weather, "fetch_upstream_json", upstream)
    from tests.conftest import login

    assert login(seeded_client, "analyst").status_code == 200
    response = seeded_client.get("/weather/history?days=1")

    assert response.status_code == 200
    point = response.json()["items"][0]
    assert point["temperatureMeanC"] == 29.5
    assert point["incidentCount"] is None
