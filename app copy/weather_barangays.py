from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_permission
from app.models import Barangay
from app.routers.incidents import compute_baseline_risk


router = APIRouter(prefix="/weather", tags=["weather"])
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
SOURCE = "Open-Meteo"
TIMEZONE = "Asia/Manila"
FORECAST_DAYS = 7
BATCH_SIZE = 50
BATCH_DELAY_SECONDS = 0.2
RETRY_DELAY_SECONDS = 0.25
REQUEST_TIMEOUT_SECONDS = 20.0
SINGLE_REQUEST_TIMEOUT_SECONDS = 12.0
CACHE_TTL_SECONDS = 60 * 60

WEATHER_CONDITIONS: dict[str, dict[str, Any]] = {
    "high_temp": {
        "label": "High temp",
        "field": "temp_max",
        "measure": "max",
        "operator": ">=",
        "threshold": 33,
        "unit": "C",
    },
    "low_humidity": {
        "label": "Low humidity",
        "field": "humidity_mean",
        "measure": "mean",
        "operator": "<=",
        "threshold": 80,
        "unit": "%",
    },
    "low_rain": {
        "label": "Low rain",
        "field": "precipitation_sum",
        "measure": "sum",
        "operator": "<",
        "threshold": 1,
        "unit": "mm",
    },
    "strong_wind": {
        "label": "Strong wind",
        "field": "wind_max",
        "measure": "max",
        "operator": ">=",
        "threshold": 20,
        "unit": "km/h",
    },
}

ConditionSignature = tuple[tuple[str, str, str, float], ...]
ResponseCacheKey = tuple[ConditionSignature, tuple[int, ...]]
BatchCacheKey = tuple[ConditionSignature, tuple[tuple[int, float, float], ...]]

_logger = logging.getLogger(__name__)
_response_cache: dict[ResponseCacheKey, dict[str, Any]] = {}
_response_locks: dict[ResponseCacheKey, asyncio.Lock] = {}
_batch_cache: dict[BatchCacheKey, dict[str, Any]] = {}
_centroid_cache: dict[str, dict[int, tuple[float, float]]] = {}


class WeatherBatchError(RuntimeError):
    def __init__(self, reason: str, status_code: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code


def _condition_signature() -> ConditionSignature:
    return tuple(
        (
            key,
            definition["field"],
            definition["operator"],
            float(definition["threshold"]),
        )
        for key, definition in WEATHER_CONDITIONS.items()
    )


def _finite_number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _ring_area_centroid(ring: Any) -> tuple[float, float, float] | None:
    if not isinstance(ring, list) or len(ring) < 3:
        return None
    points: list[tuple[float, float]] = []
    for coordinate in ring:
        if not isinstance(coordinate, (list, tuple)) or len(coordinate) < 2:
            return None
        longitude = _finite_number(coordinate[0])
        latitude = _finite_number(coordinate[1])
        if longitude is None or latitude is None:
            return None
        points.append((longitude, latitude))

    cross_sum = 0.0
    longitude_sum = 0.0
    latitude_sum = 0.0
    for index, (longitude, latitude) in enumerate(points):
        next_longitude, next_latitude = points[(index + 1) % len(points)]
        cross = longitude * next_latitude - next_longitude * latitude
        cross_sum += cross
        longitude_sum += (longitude + next_longitude) * cross
        latitude_sum += (latitude + next_latitude) * cross
    signed_area = cross_sum / 2.0
    if abs(signed_area) < 1e-14:
        return None
    return (
        abs(signed_area),
        longitude_sum / (6.0 * signed_area),
        latitude_sum / (6.0 * signed_area),
    )


def _polygon_centroid(rings: Any) -> tuple[float, float, float] | None:
    if not isinstance(rings, list) or not rings:
        return None
    weighted_area = 0.0
    longitude_sum = 0.0
    latitude_sum = 0.0
    for index, ring in enumerate(rings):
        result = _ring_area_centroid(ring)
        if result is None:
            return None
        area, longitude, latitude = result
        weight = area if index == 0 else -area
        weighted_area += weight
        longitude_sum += longitude * weight
        latitude_sum += latitude * weight
    if weighted_area <= 1e-14:
        return None
    return weighted_area, longitude_sum / weighted_area, latitude_sum / weighted_area


def area_weighted_centroid(boundary: Any) -> tuple[float, float] | None:
    if isinstance(boundary, str):
        try:
            boundary = json.loads(boundary)
        except json.JSONDecodeError:
            return None
    if not isinstance(boundary, dict):
        return None
    if boundary.get("type") == "Feature":
        boundary = boundary.get("geometry")
    if not isinstance(boundary, dict):
        return None

    geometry_type = boundary.get("type")
    coordinates = boundary.get("coordinates")
    if geometry_type == "Polygon":
        polygons = [coordinates]
    elif geometry_type == "MultiPolygon":
        polygons = coordinates
    else:
        return None
    if not isinstance(polygons, list) or not polygons:
        return None

    total_area = 0.0
    longitude_sum = 0.0
    latitude_sum = 0.0
    for polygon in polygons:
        result = _polygon_centroid(polygon)
        if result is None:
            return None
        area, longitude, latitude = result
        total_area += area
        longitude_sum += longitude * area
        latitude_sum += latitude * area
    if total_area <= 1e-14:
        return None
    return longitude_sum / total_area, latitude_sum / total_area


def _boundary_signature(barangays: list[Barangay]) -> str:
    encoded = json.dumps(
        [(barangay.id, barangay.boundary_geojson) for barangay in barangays],
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def get_barangay_centroids(
    barangays: list[Barangay],
) -> dict[int, tuple[float, float]]:
    signature = _boundary_signature(barangays)
    cached = _centroid_cache.get(signature)
    if cached is not None:
        return dict(cached)

    centroids: dict[int, tuple[float, float]] = {}
    for barangay in barangays:
        centroid = area_weighted_centroid(barangay.boundary_geojson)
        if centroid is not None:
            longitude, latitude = centroid
            if -180 <= longitude <= 180 and -90 <= latitude <= 90:
                centroids[barangay.id] = (latitude, longitude)
    _centroid_cache[signature] = centroids
    return dict(centroids)


def _condition_names(day: dict[str, Any]) -> list[str]:
    matches: list[str] = []
    for key, definition in WEATHER_CONDITIONS.items():
        value = day.get(definition["field"])
        if value is None:
            continue
        threshold = definition["threshold"]
        operator = definition["operator"]
        matched = (
            value >= threshold
            if operator == ">="
            else value <= threshold
            if operator == "<="
            else value < threshold
        )
        if matched:
            matches.append(key)
    return matches


def _mean_humidity_by_date(hourly: Any) -> dict[str, float]:
    if not isinstance(hourly, dict):
        return {}
    times = hourly.get("time")
    values = hourly.get("relative_humidity_2m")
    if not isinstance(times, list) or not isinstance(values, list):
        return {}
    grouped: dict[str, list[float]] = {}
    for timestamp, raw_value in zip(times, values):
        value = _finite_number(raw_value)
        if value is None or not isinstance(timestamp, str) or len(timestamp) < 10:
            continue
        grouped.setdefault(timestamp[:10], []).append(value)
    return {
        date: sum(values_for_date) / len(values_for_date)
        for date, values_for_date in grouped.items()
        if values_for_date
    }


def _parse_location_forecast(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError("Open-Meteo returned an invalid location forecast.")
    if payload.get("error"):
        raise ValueError(
            str(payload.get("reason") or "Open-Meteo returned a location error.")
        )
    daily = payload.get("daily")
    if not isinstance(daily, dict) or not isinstance(daily.get("time"), list):
        raise ValueError("Open-Meteo returned no daily forecast.")

    dates = daily["time"][:FORECAST_DAYS]
    if len(dates) != FORECAST_DAYS or any(not isinstance(date, str) for date in dates):
        raise ValueError("Open-Meteo returned invalid forecast dates.")
    temperatures = daily.get("temperature_2m_max") or []
    precipitation = daily.get("precipitation_sum") or []
    wind = daily.get("wind_speed_10m_max") or []
    humidity_by_date = _mean_humidity_by_date(payload.get("hourly"))

    days: list[dict[str, Any]] = []
    for index, date in enumerate(dates):
        day = {
            "date": date,
            "temp_max": _finite_number(temperatures[index]) if index < len(temperatures) else None,
            "humidity_mean": humidity_by_date.get(date),
            "precipitation_sum": (
                _finite_number(precipitation[index]) if index < len(precipitation) else None
            ),
            "wind_max": _finite_number(wind[index]) if index < len(wind) else None,
        }
        day["conditions"] = _condition_names(day)
        days.append(day)
    if not any(
        day[field] is not None
        for day in days
        for field in ("temp_max", "humidity_mean", "precipitation_sum", "wind_max")
    ):
        raise ValueError("Open-Meteo returned no usable weather values.")
    return days


def _coordinate_string(value: float) -> str:
    return f"{value:.7f}".rstrip("0").rstrip(".")


def _upstream_reason(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.reason_phrase or "Open-Meteo returned an HTTP error."
    if isinstance(payload, dict):
        reason = payload.get("reason") or payload.get("message")
        if reason:
            return str(reason)
    return response.reason_phrase or "Open-Meteo returned an HTTP error."


async def fetch_open_meteo_batch(
    locations: list[tuple[int, float, float]],
    *,
    timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    params = {
        "latitude": ",".join(_coordinate_string(latitude) for _, latitude, _ in locations),
        "longitude": ",".join(_coordinate_string(longitude) for _, _, longitude in locations),
        "daily": "temperature_2m_max,precipitation_sum,wind_speed_10m_max",
        "hourly": "relative_humidity_2m",
        "forecast_days": str(FORECAST_DAYS),
        "timezone": TIMEZONE,
        "wind_speed_unit": "kmh",
    }
    last_error: WeatherBatchError | None = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                response = await client.get(FORECAST_URL, params=params)
                response.raise_for_status()
                payload = response.json()
            if isinstance(payload, dict) and payload.get("error"):
                raise ValueError(
                    str(payload.get("reason") or "Open-Meteo returned an error response.")
                )
            if isinstance(payload, dict) and len(locations) == 1:
                return [payload]
            if not isinstance(payload, list) or len(payload) != len(locations):
                raise ValueError("Open-Meteo returned an unexpected multi-location response.")
            return payload
        except httpx.HTTPStatusError as error:
            reason = _upstream_reason(error.response)
            last_error = WeatherBatchError(
                f"Open-Meteo HTTP {error.response.status_code}: {reason}",
                status_code=error.response.status_code,
            )
            if attempt == 0:
                delay = (
                    RETRY_DELAY_SECONDS * 2
                    if error.response.status_code == 429
                    else RETRY_DELAY_SECONDS
                )
                await asyncio.sleep(delay)
        except httpx.TimeoutException:
            last_error = WeatherBatchError("Open-Meteo request timed out.")
            if attempt == 0:
                await asyncio.sleep(RETRY_DELAY_SECONDS)
        except (httpx.HTTPError, ValueError) as error:
            last_error = WeatherBatchError(str(error) or "Open-Meteo forecast request failed.")
            if attempt == 0:
                await asyncio.sleep(RETRY_DELAY_SECONDS)
    raise last_error or WeatherBatchError("Open-Meteo forecast request failed.")


def _cached_payload(
    key: ResponseCacheKey,
    *,
    now: float | None = None,
) -> dict[str, Any] | None:
    entry = _response_cache.get(key)
    if entry is None:
        return None
    current_time = time.monotonic() if now is None else now
    if current_time - entry["cached_at"] >= CACHE_TTL_SECONDS:
        _response_cache.pop(key, None)
        return None
    return json.loads(json.dumps(entry["payload"]))


def _cached_batch(
    key: BatchCacheKey,
) -> dict[str, Any] | None:
    entry = _batch_cache.get(key)
    if entry is None:
        return None
    if time.monotonic() - entry["cached_at"] >= CACHE_TTL_SECONDS:
        _batch_cache.pop(key, None)
        return None
    return json.loads(json.dumps(entry["payload"]))


def _cached_location_forecast(
    condition_signature: ConditionSignature,
    location: tuple[int, float, float],
) -> tuple[list[dict[str, Any]], str] | None:
    barangay_id = location[0]
    for key in list(_batch_cache):
        if key[0] != condition_signature or location not in key[1]:
            continue
        cached = _cached_batch(key)
        if cached is None:
            continue
        forecasts = cached.get("forecasts", {})
        days = forecasts.get(str(barangay_id))
        if isinstance(days, list) and len(days) == FORECAST_DAYS:
            fetched_at = cached.get("fetched_at") or datetime.now(timezone.utc).isoformat()
            return days, fetched_at

    for key in list(_response_cache):
        if key[0] != condition_signature:
            continue
        cached = _cached_payload(key)
        if cached is None:
            continue
        item = next(
            (
                area
                for area in cached.get("items", [])
                if str(area.get("id")) == str(barangay_id)
            ),
            None,
        )
        if (
            item is not None
            and item.get("forecast_available", True)
            and isinstance(item.get("days"), list)
            and len(item["days"]) == FORECAST_DAYS
        ):
            fetched_at = cached.get("fetched_at") or datetime.now(timezone.utc).isoformat()
            return item["days"], fetched_at
    return None


def _thresholds_used() -> dict[str, dict[str, Any]]:
    return {
        key: dict(definition)
        for key, definition in WEATHER_CONDITIONS.items()
    }


def _risk_basis_for_barangay(
    db: Session,
    barangay_id: int,
) -> dict[str, Any]:
    baseline = compute_baseline_risk(db)
    item = next(
        (area for area in baseline["items"] if area["barangay_id"] == barangay_id),
        None,
    )
    return {
        "risk_index": item["risk_index"] if item is not None else None,
        "incident_count": item["incident_count"] if item is not None else 0,
        "analysis_window": baseline["analysis_window"],
        "components": item["components"] if item is not None else None,
    }


async def _assemble_response(
    barangays: list[Barangay],
    centroids: dict[int, tuple[float, float]],
    risk_by_id: dict[int, float | None],
    excluded_count: int,
    condition_signature: ConditionSignature,
    *,
    refresh: bool,
) -> dict[str, Any]:
    locations = [
        (barangay.id, *centroids[barangay.id])
        for barangay in barangays
        if barangay.id in centroids
    ]
    forecast_by_id: dict[int, list[dict[str, Any]]] = {}
    failed_ids: set[int] = set()
    failed_batches: list[dict[str, Any]] = []
    canonical_dates: list[str] = []
    succeeded_batches = 0

    for batch_start in range(0, len(locations), BATCH_SIZE):
        if batch_start:
            await asyncio.sleep(BATCH_DELAY_SECONDS)
        batch = locations[batch_start : batch_start + BATCH_SIZE]
        batch_ids = [location[0] for location in batch]
        batch_key = (condition_signature, tuple(batch))
        if refresh:
            _batch_cache.pop(batch_key, None)
        else:
            cached_batch = _cached_batch(batch_key)
            if cached_batch is not None:
                cached_dates = cached_batch["dates"]
                if canonical_dates and cached_dates != canonical_dates:
                    _batch_cache.pop(batch_key, None)
                    failed_ids.update(batch_ids)
                    failed_batches.append(
                        {
                            "barangay_ids": batch_ids,
                            "reason": "Forecast dates differ between batches.",
                        }
                    )
                    continue
                forecast_by_id.update(
                    {
                        int(barangay_id): forecast
                        for barangay_id, forecast in cached_batch["forecasts"].items()
                    }
                )
                if not canonical_dates:
                    canonical_dates = cached_dates
                succeeded_batches += 1
                continue
        try:
            responses = await fetch_open_meteo_batch(batch)
        except RuntimeError as error:
            reason = getattr(error, "reason", str(error))
            _logger.warning(
                "Weather forecast batch failed for barangay ids %s: %s",
                batch_ids,
                reason,
            )
            failed_ids.update(batch_ids)
            failed_batches.append(
                {"barangay_ids": batch_ids, "reason": reason}
            )
            continue

        if isinstance(responses, dict) and len(batch) == 1:
            responses = [responses]
        if not isinstance(responses, list) or len(responses) != len(batch):
            failed_ids.update(batch_ids)
            failed_batches.append(
                {"barangay_ids": batch_ids, "reason": "invalid_batch_response"}
            )
            continue
        failed_in_batch: list[int] = []
        failed_reasons: list[str] = []
        valid_in_batch = 0
        for barangay_id, location_payload in zip(batch_ids, responses):
            try:
                days = _parse_location_forecast(location_payload)
                if canonical_dates and [day["date"] for day in days] != canonical_dates:
                    raise ValueError("Forecast dates differ between batches.")
            except ValueError as error:
                failed_ids.add(barangay_id)
                failed_in_batch.append(barangay_id)
                failed_reasons.append(str(error))
                continue
            forecast_by_id[barangay_id] = days
            valid_in_batch += 1
            if not canonical_dates:
                canonical_dates = [day["date"] for day in days]
        if valid_in_batch:
            succeeded_batches += 1
        if not failed_in_batch and valid_in_batch == len(batch):
            batch_days = forecast_by_id
            _batch_cache[batch_key] = {
                "cached_at": time.monotonic(),
                "payload": {
                    "forecasts": {
                        barangay_id: batch_days[barangay_id]
                        for barangay_id in batch_ids
                    },
                    "dates": [day["date"] for day in batch_days[batch_ids[0]]],
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                },
            }
        if failed_in_batch:
            failed_batches.append(
                {
                    "barangay_ids": failed_in_batch,
                    "reason": "; ".join(dict.fromkeys(failed_reasons))
                    or "Location forecast data is unavailable.",
                }
            )

    items = []
    for barangay in barangays:
        if barangay.id not in centroids:
            continue
        days = forecast_by_id.get(barangay.id, [])
        items.append(
            {
                "id": barangay.id,
                "name": barangay.name,
                "risk_index": risk_by_id.get(barangay.id),
                "forecast_available": barangay.id not in failed_ids,
                "days": days,
            }
        )

    return {
        "items": items,
        "days": [{"date": date} for date in canonical_dates],
        "excluded_count": excluded_count,
        "failed_barangay_ids": sorted(failed_ids),
        "failed_batches": failed_batches,
        "all_batches_failed": bool(locations) and succeeded_batches == 0,
        "timezone": TIMEZONE,
        "source": SOURCE,
        "humidity_method": "hourly_relative_humidity_2m_daily_mean",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/barangays")
async def get_barangay_weather(
    refresh: bool = Query(default=False),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    barangays = db.scalars(select(Barangay).order_by(Barangay.id)).all()
    condition_signature = _condition_signature()
    cache_key = (
        condition_signature,
        tuple(barangay.id for barangay in barangays),
    )
    lock = _response_locks.setdefault(cache_key, asyncio.Lock())

    async with lock:
        if refresh:
            _response_cache.pop(cache_key, None)
        if not refresh:
            cached = _cached_payload(cache_key)
            if cached is not None:
                if cached.get("items") and not cached.get("failed_barangay_ids"):
                    return cached
                _response_cache.pop(cache_key, None)

        centroids = get_barangay_centroids(barangays)
        excluded_count = len(barangays) - len(centroids)
        baseline = compute_baseline_risk(db)
        risk_by_id = {
            item["barangay_id"]: item["risk_index"]
            for item in baseline["items"]
        }
        payload = await _assemble_response(
            barangays,
            centroids,
            risk_by_id,
            excluded_count,
            condition_signature,
            refresh=refresh,
        )
        if payload["all_batches_failed"]:
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "code": "WEATHER_BARANGAY_FORECAST_UNAVAILABLE",
                        "message": "Barangay weather forecasts are temporarily unavailable.",
                        "failed_barangay_ids": payload["failed_barangay_ids"],
                        "failed_batches": payload["failed_batches"],
                    }
                },
            )
        if payload["items"] and not payload["failed_barangay_ids"]:
            _response_cache[cache_key] = {
                "cached_at": time.monotonic(),
                "payload": payload,
            }
        return payload


@router.get("/barangays/{barangay_id}")
async def get_barangay_weather_detail(
    barangay_id: int,
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    barangay = db.get(Barangay, barangay_id)
    if barangay is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "BARANGAY_NOT_FOUND",
                    "message": "The requested barangay does not exist.",
                }
            },
        )

    centroids = get_barangay_centroids([barangay])
    if barangay_id not in centroids:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "BARANGAY_BOUNDARY_UNAVAILABLE",
                    "message": "This barangay has no usable boundary data.",
                }
            },
        )

    location = (barangay_id, *centroids[barangay_id])
    condition_signature = _condition_signature()
    risk_basis = _risk_basis_for_barangay(db, barangay_id)
    cache_key = (condition_signature, (barangay_id,))
    lock = _response_locks.setdefault(cache_key, asyncio.Lock())

    async with lock:
        cached = _cached_location_forecast(condition_signature, location)
        if cached is None:
            try:
                responses = await fetch_open_meteo_batch(
                    [location],
                    timeout_seconds=SINGLE_REQUEST_TIMEOUT_SECONDS,
                )
                if isinstance(responses, dict):
                    location_payload = responses
                elif isinstance(responses, list) and len(responses) == 1:
                    location_payload = responses[0]
                else:
                    raise ValueError(
                        "Open-Meteo returned an unexpected single-location response."
                    )
                days = _parse_location_forecast(location_payload)
                fetched_at = datetime.now(timezone.utc).isoformat()
            except RuntimeError as error:
                reason = getattr(error, "reason", str(error))
                _logger.warning(
                    "Weather forecast failed for barangay id %s: %s",
                    barangay_id,
                    reason,
                )
                return JSONResponse(
                    status_code=503,
                    content={
                        "error": {
                            "code": "WEATHER_BARANGAY_FORECAST_UNAVAILABLE",
                            "message": "Weather data is temporarily unavailable.",
                            "detail": reason,
                        },
                        "risk_basis": risk_basis,
                    },
                )
            except ValueError as error:
                _logger.warning(
                    "Weather forecast response was invalid for barangay id %s: %s",
                    barangay_id,
                    error,
                )
                return JSONResponse(
                    status_code=502,
                    content={
                        "error": {
                            "code": "WEATHER_BARANGAY_INVALID_RESPONSE",
                            "message": "Open-Meteo returned unusable weather data.",
                            "detail": str(error),
                        },
                        "risk_basis": risk_basis,
                    },
                )

            batch_key = (condition_signature, (location,))
            _batch_cache[batch_key] = {
                "cached_at": time.monotonic(),
                "payload": {
                    "forecasts": {str(barangay_id): days},
                    "dates": [day["date"] for day in days],
                    "fetched_at": fetched_at,
                },
            }
        else:
            days, fetched_at = cached

    return {
        "id": barangay.id,
        "name": barangay.name,
        "risk_index": risk_basis["risk_index"],
        "risk_basis": risk_basis,
        "incident_count": risk_basis["incident_count"],
        "analysis_window": risk_basis["analysis_window"],
        "components": risk_basis["components"],
        "fetched_at": fetched_at,
        "thresholds_used": _thresholds_used(),
        "days": [
            {
                "date": day["date"],
                "temp_max": day["temp_max"],
                "humidity_mean": day["humidity_mean"],
                "precipitation_sum": day["precipitation_sum"],
                "wind_max": day["wind_max"],
                "conditions_met": day["conditions"],
            }
            for day in days
        ],
    }
