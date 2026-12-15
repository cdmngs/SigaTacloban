from __future__ import annotations

import asyncio
from datetime import date, timedelta

import httpx
import pytest

import app.weather_barangays as weather_barangays
from app.models import Barangay
from tests.conftest import login


def square_boundary(longitude: float, latitude: float) -> dict:
    return {
        "type": "Feature",
        "geometry": {
            "type": "Polygon",
            "coordinates": [[
                [longitude, latitude],
                [longitude + 0.01, latitude],
                [longitude + 0.01, latitude + 0.01],
                [longitude, latitude + 0.01],
                [longitude, latitude],
            ]],
        },
    }


def forecast_payload():
    dates = [(date(2026, 12, 2) + timedelta(days=index)).isoformat() for index in range(7)]
    times = [
        f"{forecast_date}T{hour:02}:00"
        for forecast_date in dates
        for hour in range(24)
    ]
    return {
        "daily": {
            "time": dates,
            "temperature_2m_max": [33] * 7,
            "precipitation_sum": [0] * 7,
            "wind_speed_10m_max": [20] * 7,
        },
        "hourly": {
            "time": times,
            "relative_humidity_2m": [
                60 if index % 24 < 12 else 80
                for index in range(len(times))
            ],
        },
    }


@pytest.fixture(autouse=True)
def clear_barangay_weather_cache():
    weather_barangays._response_cache.clear()
    weather_barangays._response_locks.clear()
    weather_barangays._batch_cache.clear()
    weather_barangays._centroid_cache.clear()
    yield
    weather_barangays._response_cache.clear()
    weather_barangays._response_locks.clear()
    weather_barangays._batch_cache.clear()
    weather_barangays._centroid_cache.clear()


def test_area_weighted_centroid_uses_polygon_area_not_bounding_box():
    l_shape = {
        "type": "Polygon",
        "coordinates": [[
            [0, 0],
            [4, 0],
            [4, 1],
            [1, 1],
            [1, 4],
            [0, 4],
            [0, 0],
        ]],
    }

    longitude, latitude = weather_barangays.area_weighted_centroid(l_shape)

    assert longitude == pytest.approx(1.3571428571)
    assert latitude == pytest.approx(1.3571428571)
    assert (longitude, latitude) != (2, 2)


def test_barangay_weather_aggregates_hourly_humidity_and_caches_response(
    seeded_client,
    db_session_factory,
    monkeypatch,
):
    with db_session_factory() as db:
        db.add_all(
            [
                Barangay(
                    psgc_code="086012001",
                    name="Barangay One",
                    city="Tacloban City",
                    boundary_geojson=square_boundary(124.95, 11.24),
                ),
                Barangay(
                    psgc_code="086012002",
                    name="Barangay Two",
                    city="Tacloban City",
                    boundary_geojson=square_boundary(124.96, 11.25),
                ),
                Barangay(
                    psgc_code="086012003",
                    name="Barangay Without Boundary",
                    city="Tacloban City",
                    boundary_geojson=None,
                ),
            ]
        )
        db.commit()

    calls = []

    async def upstream(locations):
        calls.append(locations)
        return [forecast_payload() for _ in locations]

    monkeypatch.setattr(weather_barangays, "fetch_open_meteo_batch", upstream)
    assert login(seeded_client, "analyst").status_code == 200

    first = seeded_client.get("/api/weather/barangays")
    second = seeded_client.get("/api/weather/barangays")

    assert first.status_code == second.status_code == 200
    payload = first.json()
    assert len(payload["items"]) == 2
    assert payload["excluded_count"] == 1
    assert payload["humidity_method"] == "hourly_relative_humidity_2m_daily_mean"
    assert payload["fetched_at"]
    assert payload["items"][0]["risk_index"] is None
    assert payload["items"][0]["days"][0]["humidity_mean"] == 70
    assert payload["items"][0]["days"][0]["conditions"] == [
        "high_temp",
        "low_humidity",
        "low_rain",
        "strong_wind",
    ]
    assert payload["days"][0] == {"date": payload["items"][0]["days"][0]["date"]}
    assert len(calls) == 1


def test_weather_request_retries_once_and_uses_hourly_humidity(monkeypatch):
    calls = []
    sleeps = []

    class FakeResponse:
        def __init__(self, fail):
            self.fail = fail

        def raise_for_status(self):
            if self.fail:
                raise httpx.ReadTimeout("timeout")

        def json(self):
            return forecast_payload()

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == weather_barangays.REQUEST_TIMEOUT_SECONDS

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params):
            calls.append((url, params))
            return FakeResponse(len(calls) == 1)

    async def sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(weather_barangays.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(weather_barangays.asyncio, "sleep", sleep)

    payloads = asyncio.run(
        weather_barangays.fetch_open_meteo_batch([(1, 11.24, 124.95)])
    )

    assert len(payloads) == 1
    assert len(calls) == 2
    url, params = calls[0]
    assert url == weather_barangays.FORECAST_URL
    assert params["latitude"] == "11.24"
    assert params["longitude"] == "124.95"
    assert params["timezone"] == "Asia/Manila"
    assert params["forecast_days"] == "7"
    assert params["hourly"] == "relative_humidity_2m"
    assert params["daily"] == (
        "temperature_2m_max,precipitation_sum,wind_speed_10m_max"
    )
    assert sleeps == [weather_barangays.RETRY_DELAY_SECONDS]


def test_weather_request_accepts_multi_location_array(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return [forecast_payload(), forecast_payload()]

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == weather_barangays.REQUEST_TIMEOUT_SECONDS

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, _url, params):
            assert len(params["latitude"].split(",")) == 2
            return FakeResponse()

    monkeypatch.setattr(weather_barangays.httpx, "AsyncClient", FakeClient)

    payloads = asyncio.run(
        weather_barangays.fetch_open_meteo_batch(
            [(1, 11.24, 124.95), (2, 11.25, 124.96)]
        )
    )

    assert len(payloads) == 2
    assert all(len(weather_barangays._parse_location_forecast(item)) == 7 for item in payloads)


def test_barangay_weather_batches_at_fifty_and_reports_partial_failures(
    seeded_client,
    db_session_factory,
    monkeypatch,
):
    with db_session_factory() as db:
        db.add_all(
            [
                Barangay(
                    psgc_code=f"086012{index:03}",
                    name=f"Barangay {index:02}",
                    city="Tacloban City",
                    boundary_geojson=square_boundary(124 + index / 1000, 11.2),
                )
                for index in range(51)
            ]
        )
        db.commit()

    batch_sizes = []

    async def upstream(locations):
        batch_sizes.append(len(locations))
        if len(batch_sizes) == 2:
            raise RuntimeError("batch unavailable")
        return [forecast_payload() for _ in locations]

    monkeypatch.setattr(weather_barangays, "fetch_open_meteo_batch", upstream)
    assert login(seeded_client, "admin").status_code == 200

    response = seeded_client.get("/api/weather/barangays")

    assert response.status_code == 200
    payload = response.json()
    assert batch_sizes == [50, 1]
    assert len(payload["items"]) == 51
    failed_id = payload["items"][-1]["id"]
    assert payload["failed_barangay_ids"] == [failed_id]
    assert payload["failed_batches"] == [
        {"barangay_ids": [failed_id], "reason": "batch unavailable"}
    ]
    assert payload["items"][-1]["forecast_available"] is False
    assert payload["items"][-1]["days"] == []
    assert tuple(item["id"] for item in payload["items"]) not in weather_barangays._response_cache
    assert len(weather_barangays._batch_cache) == 1

    retry = seeded_client.get("/api/weather/barangays")
    assert retry.status_code == 200
    assert retry.json()["failed_barangay_ids"] == []
    assert batch_sizes == [50, 1, 1]

    seeded_client.get("/api/weather/barangays")
    assert batch_sizes == [50, 1, 1]


def test_barangay_weather_returns_unavailable_when_every_batch_fails(
    seeded_client,
    db_session_factory,
    monkeypatch,
):
    with db_session_factory() as db:
        db.add(
            Barangay(
                psgc_code="086012001",
                name="Barangay One",
                city="Tacloban City",
                boundary_geojson=square_boundary(124.95, 11.24),
            )
        )
        db.commit()

    async def upstream(_locations):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(weather_barangays, "fetch_open_meteo_batch", upstream)
    assert login(seeded_client, "analyst").status_code == 200

    response = seeded_client.get("/api/weather/barangays")

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "WEATHER_BARANGAY_FORECAST_UNAVAILABLE"
    assert len(error["failed_barangay_ids"]) == 1
    assert error["failed_batches"][0]["reason"] == "upstream unavailable"
    assert not weather_barangays._response_cache
    assert not weather_barangays._batch_cache


def test_weather_request_retries_rate_limit_with_backoff(monkeypatch):
    calls = []
    sleeps = []

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == weather_barangays.REQUEST_TIMEOUT_SECONDS

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params):
            calls.append((url, params))
            request = httpx.Request("GET", url)
            if len(calls) == 1:
                return httpx.Response(
                    429,
                    json={"reason": "rate limit exceeded"},
                    request=request,
                )
            return httpx.Response(200, json=forecast_payload(), request=request)

    async def sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(weather_barangays.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(weather_barangays.asyncio, "sleep", sleep)

    payloads = asyncio.run(
        weather_barangays.fetch_open_meteo_batch([(1, 11.24, 124.95)])
    )

    assert len(payloads) == 1
    assert len(calls) == 2
    assert sleeps == [weather_barangays.RETRY_DELAY_SECONDS * 2]


def test_weather_request_preserves_upstream_failure_reason(monkeypatch):
    class FakeClient:
        def __init__(self, timeout):
            assert timeout == weather_barangays.REQUEST_TIMEOUT_SECONDS

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params):
            return httpx.Response(
                400,
                json={"reason": "Invalid daily variable."},
                request=httpx.Request("GET", url),
            )

    async def sleep(_seconds):
        return None

    monkeypatch.setattr(weather_barangays.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(weather_barangays.asyncio, "sleep", sleep)

    with pytest.raises(weather_barangays.WeatherBatchError, match="Invalid daily variable"):
        asyncio.run(
            weather_barangays.fetch_open_meteo_batch([(1, 11.24, 124.95)])
        )


def test_barangay_weather_detail_returns_forecast_and_reuses_cache(
    seeded_client,
    db_session_factory,
    monkeypatch,
):
    with db_session_factory() as db:
        barangay = Barangay(
            psgc_code="086012101",
            name="Barangay One",
            city="Tacloban City",
            boundary_geojson=square_boundary(124.95, 11.24),
        )
        db.add(barangay)
        db.commit()
        barangay_id = barangay.id

    calls = []

    async def upstream(locations, *, timeout_seconds):
        calls.append((locations, timeout_seconds))
        return [forecast_payload()]

    monkeypatch.setattr(weather_barangays, "fetch_open_meteo_batch", upstream)
    assert login(seeded_client, "analyst").status_code == 200

    first = seeded_client.get(f"/api/weather/barangays/{barangay_id}")
    second = seeded_client.get(f"/api/weather/barangays/{barangay_id}")

    assert first.status_code == second.status_code == 200
    payload = first.json()
    assert payload["id"] == barangay_id
    assert payload["name"] == "Barangay One"
    assert payload["fetched_at"]
    assert payload["risk_basis"]["risk_index"] == payload["risk_index"]
    assert payload["thresholds_used"] == weather_barangays.WEATHER_CONDITIONS
    assert len(payload["days"]) == 7
    assert payload["days"][0] == {
        "date": "2026-12-02",
        "temp_max": 33.0,
        "humidity_mean": 70.0,
        "precipitation_sum": 0.0,
        "wind_max": 20.0,
        "conditions_met": [
            "high_temp",
            "low_humidity",
            "low_rain",
            "strong_wind",
        ],
    }
    assert len(calls) == 1
    assert calls[0][1] == 12.0
    assert calls[0][0][0] == pytest.approx((barangay_id, 11.245, 124.955))


def test_barangay_weather_detail_returns_not_found_without_upstream_call(
    seeded_client,
    monkeypatch,
):
    async def upstream(*_args, **_kwargs):
        raise AssertionError("upstream must not be called for an unknown barangay")

    monkeypatch.setattr(weather_barangays, "fetch_open_meteo_batch", upstream)
    assert login(seeded_client, "analyst").status_code == 200

    response = seeded_client.get("/api/weather/barangays/999999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_barangay_weather_detail_distinguishes_missing_boundary(
    seeded_client,
    db_session_factory,
    monkeypatch,
):
    with db_session_factory() as db:
        barangay = Barangay(
            psgc_code="086012102",
            name="Boundary Missing",
            city="Tacloban City",
            boundary_geojson=None,
        )
        db.add(barangay)
        db.commit()
        barangay_id = barangay.id

    async def upstream(*_args, **_kwargs):
        raise AssertionError("upstream must not be called without a boundary")

    monkeypatch.setattr(weather_barangays, "fetch_open_meteo_batch", upstream)
    assert login(seeded_client, "analyst").status_code == 200

    response = seeded_client.get(f"/api/weather/barangays/{barangay_id}")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "BARANGAY_BOUNDARY_UNAVAILABLE"


def test_barangay_weather_detail_returns_upstream_failure_without_caching(
    seeded_client,
    db_session_factory,
    monkeypatch,
):
    with db_session_factory() as db:
        barangay = Barangay(
            psgc_code="086012103",
            name="Barangay One",
            city="Tacloban City",
            boundary_geojson=square_boundary(124.95, 11.24),
        )
        db.add(barangay)
        db.commit()
        barangay_id = barangay.id

    async def upstream(_locations, *, timeout_seconds):
        assert timeout_seconds == weather_barangays.SINGLE_REQUEST_TIMEOUT_SECONDS
        raise weather_barangays.WeatherBatchError("Open-Meteo is unavailable.")

    monkeypatch.setattr(weather_barangays, "fetch_open_meteo_batch", upstream)
    assert login(seeded_client, "analyst").status_code == 200

    response = seeded_client.get(f"/api/weather/barangays/{barangay_id}")

    assert response.status_code == 503
    payload = response.json()
    assert payload["error"]["code"] == "WEATHER_BARANGAY_FORECAST_UNAVAILABLE"
    assert payload["error"]["detail"] == "Open-Meteo is unavailable."
    assert "risk_basis" in payload
    assert "days" not in payload
    assert not weather_barangays._batch_cache


def test_barangay_weather_detail_accepts_single_object_upstream_response(
    seeded_client,
    db_session_factory,
    monkeypatch,
):
    with db_session_factory() as db:
        barangay = Barangay(
            psgc_code="086012104",
            name="Barangay One",
            city="Tacloban City",
            boundary_geojson=square_boundary(124.95, 11.24),
        )
        db.add(barangay)
        db.commit()
        barangay_id = barangay.id

    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return forecast_payload()

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == weather_barangays.SINGLE_REQUEST_TIMEOUT_SECONDS

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params):
            calls.append((url, params))
            return FakeResponse()

    monkeypatch.setattr(weather_barangays.httpx, "AsyncClient", FakeClient)
    assert login(seeded_client, "analyst").status_code == 200

    response = seeded_client.get(f"/api/weather/barangays/{barangay_id}")

    assert response.status_code == 200
    assert len(response.json()["days"]) == 7
    assert calls[0][0] == weather_barangays.FORECAST_URL
    assert float(calls[0][1]["latitude"]) == pytest.approx(11.245)
    assert float(calls[0][1]["longitude"]) == pytest.approx(124.955)
    assert calls[0][1]["timezone"] == "Asia/Manila"
    assert calls[0][1]["hourly"] == "relative_humidity_2m"

