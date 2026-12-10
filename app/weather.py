from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_permission
from app.models import Incident


router = APIRouter(prefix="/weather", tags=["weather"])
LATITUDE = "11.2444"
LONGITUDE = "125.0039"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
SOURCE = "Open-Meteo"

try:
    MANILA = ZoneInfo("Asia/Manila")
except ZoneInfoNotFoundError:
    MANILA = timezone(timedelta(hours=8), name="Asia/Manila")
UTC = timezone.utc

CURRENT_TTL_SECONDS = 10 * 60
FORECAST_TTL_SECONDS = 60 * 60
REQUEST_TIMEOUT_SECONDS = 8.0
ARCHIVE_REQUEST_TIMEOUT_SECONDS = 12.0

_cache: dict[str, dict[str, Any]] = {}
_cache_locks: dict[str, asyncio.Lock] = {}


def utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def iso_utc(value: datetime | None = None) -> str:
    if value is None:
        value = datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def cache_get(key: str) -> dict[str, Any] | None:
    entry = _cache.get(key)
    if not entry:
        return None
    if time.monotonic() - entry["cached_at_monotonic"] <= entry["ttl_seconds"]:
        return dict(entry["payload"])
    return None


def cache_get_stale(key: str) -> dict[str, Any] | None:
    entry = _cache.get(key)
    return dict(entry["payload"]) if entry else None


def cache_put(key: str, payload: dict[str, Any], ttl_seconds: int) -> dict[str, Any]:
    payload = dict(payload)
    payload["fetched_at"] = iso_utc()
    payload["stale"] = False
    payload["source"] = SOURCE
    _cache[key] = {
        "payload": payload,
        "cached_at_monotonic": time.monotonic(),
        "ttl_seconds": ttl_seconds,
    }
    return payload


async def fetch_upstream_json(
    url: str,
    params: dict[str, str],
) -> dict[str, Any]:
    last_error: Exception | None = None
    timeout_seconds = (
        ARCHIVE_REQUEST_TIMEOUT_SECONDS
        if url == ARCHIVE_URL
        else REQUEST_TIMEOUT_SECONDS
    )
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                response = await client.get(url, params=params)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ValueError("Open-Meteo returned invalid JSON.")
                return payload
        except (httpx.HTTPError, ValueError) as error:
            last_error = error
            if attempt == 0:
                await asyncio.sleep(0.15)
    raise RuntimeError(str(last_error or "Open-Meteo request failed"))


def safe_number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def weather_code(value: Any) -> tuple[str, str]:
    code_number = safe_number(value)
    code = int(code_number) if code_number is not None else -1
    if code == 0:
        return "Clear", "sun"
    if code in (1, 2):
        return "Partly cloudy", "partly-cloudy"
    if code == 3:
        return "Overcast", "cloud"
    if code in (45, 48):
        return "Fog", "fog"
    if code in (51, 53, 55, 56, 57):
        return "Drizzle", "rain"
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "Rain", "rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "Snow", "snow"
    if code in (95, 96, 99):
        return "Thunderstorm", "thunderstorm"
    return "Unknown", "cloud"


def wind_direction(value: Any) -> str:
    degrees = safe_number(value)
    if degrees is None:
        return "Unknown"
    degrees = degrees % 360.0
    names = (
        "N",
        "NE",
        "E",
        "SE",
        "S",
        "SW",
        "W",
        "NW",
    )
    return names[int((degrees + 22.5) / 45.0) % 8]


def unavailable_error(cache_key: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "error": {
                "code": "WEATHER_UNAVAILABLE",
                "message": "Weather service is temporarily unavailable.",
                "cache": cache_key,
            }
        },
    )


@router.get("/current")
async def get_current_weather(
    _user=Depends(require_permission("view_dashboard_map")),
):
    cache_key = "weather:current"
    lock = _cache_locks.setdefault(cache_key, asyncio.Lock())
    async with lock:
        cached = cache_get(cache_key)
        if cached:
            return cached

        stale = cache_get_stale(cache_key)
        try:
            payload = await fetch_upstream_json(
                FORECAST_URL,
                {
                    "latitude": LATITUDE,
                    "longitude": LONGITUDE,
                    "current": (
                        "temperature_2m,"
                        "relative_humidity_2m,"
                        "apparent_temperature,"
                        "precipitation,"
                        "wind_speed_10m,"
                        "wind_direction_10m,"
                        "surface_pressure,"
                        "weather_code"
                    ),
                    "timezone": "Asia/Manila",
                },
            )
        except RuntimeError:
            if stale:
                stale["stale"] = True
                stale["fetched_at"] = stale.get("fetched_at")
                return stale
            raise unavailable_error(cache_key)

        current = payload.get("current") or {}
        temperature = safe_number(current.get("temperature_2m"))
        if temperature is None:
            stale = cache_get_stale(cache_key)
            if stale:
                stale["stale"] = True
                return stale
            raise unavailable_error(cache_key)
        condition, icon = weather_code(current.get("weather_code"))
        result = {
            "temperatureC": temperature,
            "feelsLikeC": safe_number(current.get("apparent_temperature")),
            "humidityPercent": safe_number(current.get("relative_humidity_2m")),
            "precipitationMm": safe_number(current.get("precipitation")),
            "windKph": safe_number(current.get("wind_speed_10m")),
            "windDirection": wind_direction(current.get("wind_direction_10m")),
            "pressureHpa": safe_number(current.get("surface_pressure")),
            "weatherCode": current.get("weather_code"),
            "condition": condition,
            "icon": icon,
            "timezone": "Asia/Manila",
            "currentTime": current.get("time"),
        }
        return cache_put(cache_key, result, CURRENT_TTL_SECONDS)


@router.get("/forecast")
async def get_weather_forecast(
    _user=Depends(require_permission("view_dashboard_map")),
):
    cache_key = "weather:forecast"
    lock = _cache_locks.setdefault(cache_key, asyncio.Lock())
    async with lock:
        cached = cache_get(cache_key)
        if cached:
            return cached

        stale = cache_get_stale(cache_key)
        try:
            payload = await fetch_upstream_json(
                FORECAST_URL,
                {
                    "latitude": LATITUDE,
                    "longitude": LONGITUDE,
                    "daily": (
                        "weather_code,"
                        "temperature_2m_max,"
                        "temperature_2m_min,"
                        "precipitation_sum,"
                        "wind_speed_10m_max,"
                        "wind_direction_10m_dominant"
                    ),
                    "forecast_days": "7",
                    "timezone": "Asia/Manila",
                },
            )
        except RuntimeError:
            if stale:
                stale["stale"] = True
                return stale
            raise unavailable_error(cache_key)

        daily = payload.get("daily") or {}
        dates = daily.get("time") or []
        max_values = daily.get("temperature_2m_max") or []
        min_values = daily.get("temperature_2m_min") or []
        precipitation = daily.get("precipitation_sum") or []
        codes = daily.get("weather_code") or []
        wind_speed = daily.get("wind_speed_10m_max") or []
        wind_direction_values = daily.get("wind_direction_10m_dominant") or []
        if not dates:
            stale = cache_get_stale(cache_key)
            if stale:
                stale["stale"] = True
                return stale
            raise unavailable_error(cache_key)

        days: list[dict[str, Any]] = []
        for index, date in enumerate(dates[:7]):
            condition, icon = weather_code(codes[index] if index < len(codes) else None)
            try:
                label = datetime.fromisoformat(date).strftime("%a")
            except (TypeError, ValueError):
                label = str(date)
            days.append(
                {
                    "date": date,
                    "label": "Today" if index == 0 else label,
                    "temperatureMaxC": safe_number(max_values[index]) if index < len(max_values) else None,
                    "temperatureMinC": safe_number(min_values[index]) if index < len(min_values) else None,
                    "precipitationMm": safe_number(precipitation[index]) if index < len(precipitation) else None,
                    "windKph": safe_number(wind_speed[index]) if index < len(wind_speed) else None,
                    "windDirection": (
                        wind_direction(wind_direction_values[index])
                        if index < len(wind_direction_values)
                        else "Unknown"
                    ),
                    "weatherCode": codes[index] if index < len(codes) else None,
                    "condition": condition,
                    "icon": icon,
                }
            )

        return cache_put(
            cache_key,
            {
                "days": days,
                "timezone": "Asia/Manila",
            },
            FORECAST_TTL_SECONDS,
        )


@router.get("/history")
async def get_weather_history(
    days: int = Query(default=30, ge=1, le=92),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    # Open-Meteo Archive can lag behind the current day by several days.
    end = datetime.now(MANILA).date() - timedelta(days=5)
    start = end - timedelta(days=days - 1)
    try:
        payload = await fetch_upstream_json(
            ARCHIVE_URL,
            {
                "latitude": LATITUDE,
                "longitude": LONGITUDE,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "daily": "temperature_2m_mean,precipitation_sum",
                "timezone": "Asia/Manila",
            },
        )
    except RuntimeError:
        raise unavailable_error("weather:history")

    daily = payload.get("daily") or {}
    dates = daily.get("time") or []
    temperatures = daily.get("temperature_2m_mean") or []
    precipitation = daily.get("precipitation_sum") or []
    if not dates:
        raise unavailable_error("weather:history")

    start_utc = datetime.combine(start, datetime.min.time(), tzinfo=MANILA).astimezone(UTC).replace(tzinfo=None)
    end_utc = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=MANILA).astimezone(UTC).replace(tzinfo=None)
    incidents = db.scalars(
        select(Incident).where(
            Incident.incident_datetime_utc.is_not(None),
            Incident.incident_datetime_utc >= start_utc,
            Incident.incident_datetime_utc < end_utc,
        )
    ).all()
    incident_counts: dict[str, int] = {}
    for incident in incidents:
        value = incident.incident_datetime_utc
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        local_date = value.astimezone(MANILA).date().isoformat()
        incident_counts[local_date] = incident_counts.get(local_date, 0) + 1
    latest_incident_datetime = db.scalar(
        select(func.max(Incident.incident_datetime_utc))
    )
    latest_incident_date = None
    if latest_incident_datetime is not None:
        if latest_incident_datetime.tzinfo is None:
            latest_incident_datetime = latest_incident_datetime.replace(tzinfo=UTC)
        latest_incident_date = latest_incident_datetime.astimezone(MANILA).date().isoformat()

    items = []
    for index, date in enumerate(dates):
        items.append(
            {
                "date": date,
                "temperatureMeanC": (
                    safe_number(temperatures[index]) if index < len(temperatures) else None
                ),
                "precipitationMm": (
                    safe_number(precipitation[index]) if index < len(precipitation) else None
                ),
                "incidentCount": (
                    incident_counts.get(date, 0)
                    if latest_incident_date is not None and date <= latest_incident_date
                    else None
                ),
            }
        )

    return {
        "items": items,
        "timezone": "Asia/Manila",
        "source": SOURCE,
        "fetched_at": iso_utc(),
        "stale": False,
        "note": (
            "Weather is historical Open-Meteo archive data. Incident counts are joined by "
            "Asia/Manila date only through the latest recorded incident date; later counts "
            "are unknown, not zero."
        ),
    }
