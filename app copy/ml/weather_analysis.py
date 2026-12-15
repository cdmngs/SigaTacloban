from __future__ import annotations

import asyncio
import math
import random
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

import httpx
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.db import SessionLocal
from app.ml.config import ML_CONFIG
from app.models import Incident, MlRun, WeatherHistoryCache
from app.weather_barangays import WEATHER_CONDITIONS


MANILA = ZoneInfo("Asia/Manila")
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
REQUEST_TIMEOUT_SECONDS = 30.0
CACHE_CONDITIONS = (
    "temp_max",
    "humidity_mean",
    "precipitation_sum",
    "wind_max",
)


def grid_cell_key(latitude: float, longitude: float) -> tuple[float, float]:
    precision = float(ML_CONFIG["archive_grid_precision"])
    if precision <= 0:
        raise ValueError("archive_grid_precision must be positive")
    return (
        round(round(float(latitude) / precision) * precision, 7),
        round(round(float(longitude) / precision) * precision, 7),
    )


def group_incidents_by_grid(
    incident_points: Iterable[tuple[Any, date]],
) -> dict[tuple[float, float], tuple[tuple[float, float], list[tuple[Any, date]]]]:
    grouped: dict[tuple[float, float], tuple[tuple[float, float], list[tuple[Any, date]]]] = {}
    for record, incident_day in incident_points:
        key = grid_cell_key(float(record.latitude), float(record.longitude))
        if key not in grouped:
            grouped[key] = ((float(record.latitude), float(record.longitude)), [])
        grouped[key][1].append((record, incident_day))
    return grouped


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def conditions_met(row: dict[str, Any]) -> list[str]:
    matched: list[str] = []
    for key, definition in WEATHER_CONDITIONS.items():
        value = row.get(definition["field"])
        if value is None:
            continue
        threshold = definition["threshold"]
        operator = definition["operator"]
        if operator == ">=" and value >= threshold:
            matched.append(key)
        elif operator == "<=" and value <= threshold:
            matched.append(key)
        elif operator == "<" and value < threshold:
            matched.append(key)
    return matched


def parse_archive_payload(payload: Any) -> dict[str, dict[str, float | None]]:
    if isinstance(payload, list):
        payload = payload[0] if payload else None
    if not isinstance(payload, dict):
        return {}
    if payload.get("error"):
        return {}

    daily = payload.get("daily")
    if not isinstance(daily, dict) and isinstance(payload.get("time"), list):
        daily = payload
    if not isinstance(daily, dict):
        return {}
    dates = daily.get("time")
    if not isinstance(dates, list):
        return {}

    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        hourly = daily.get("hourly")
    humidity_by_date: dict[str, list[float]] = {}
    if isinstance(hourly, dict):
        times = hourly.get("time")
        values = hourly.get("relative_humidity_2m")
        if isinstance(times, list) and isinstance(values, list):
            for timestamp, raw in zip(times, values):
                value = _finite(raw)
                if value is not None and isinstance(timestamp, str):
                    humidity_by_date.setdefault(timestamp[:10], []).append(value)

    def series(name: str) -> list[Any]:
        value = daily.get(name)
        return value if isinstance(value, list) else []

    temp_values = series("temperature_2m_max")
    rain_values = series("precipitation_sum")
    wind_values = series("wind_speed_10m_max")
    humidity_values = series("relative_humidity_2m_mean")

    parsed: dict[str, dict[str, float | None]] = {}
    for index, raw_date in enumerate(dates):
        if not isinstance(raw_date, str):
            continue
        hourly_mean = humidity_by_date.get(raw_date)
        humidity = (
            sum(hourly_mean) / len(hourly_mean)
            if hourly_mean
            else _finite(humidity_values[index])
            if index < len(humidity_values)
            else None
        )
        row = {
            "temp_max": _finite(temp_values[index]) if index < len(temp_values) else None,
            "humidity_mean": _finite(humidity) if humidity is not None else None,
            "precipitation_sum": _finite(rain_values[index]) if index < len(rain_values) else None,
            "wind_max": _finite(wind_values[index]) if index < len(wind_values) else None,
        }
        if any(value is not None for value in row.values()):
            parsed[raw_date] = row
    return parsed


def control_days(
    incident_date: date,
    incident_dates: Iterable[date],
    latest_archive_date: date,
    limit: int = 10,
    seed: int | None = None,
) -> list[date]:
    seed = ML_CONFIG["random_seed"] if seed is None else seed
    rng = random.Random(f"{seed}-{incident_date.isoformat()}")
    incident_dates_set = set(incident_dates)
    excluded: set[date] = set()
    incident_doy = incident_date.timetuple().tm_yday

    for incident_day in incident_dates_set:
        for offset in range(-3, 4):
            excluded.add(incident_day + timedelta(days=offset))

    candidates: list[date] = []
    first_year = 2016
    last_year = latest_archive_date.year
    for year in range(first_year, last_year + 1):
        month_start = date(year, 1, 1)
        month_end = latest_archive_date
        current = month_start
        while current <= month_end:
            if current.year == year:
                doy_difference = abs(current.timetuple().tm_yday - incident_doy)
                same_month = current.month == incident_date.month
                if (
                    (same_month or doy_difference <= 30)
                    and current not in excluded
                    and current not in incident_dates_set
                    and current <= latest_archive_date
                ):
                    candidates.append(current)
            current += timedelta(days=1)
    rng.shuffle(candidates)
    return candidates[:limit]


def bootstrap_ci(
    incident: list[float],
    control: list[float],
    resamples: int = 5000,
    seed: int | None = None,
) -> tuple[float, float]:
    rng = np.random.default_rng(ML_CONFIG["random_seed"] if seed is None else seed)
    if not incident or not control:
        return (float("nan"), float("nan"))
    incident_array = np.asarray(incident, dtype=float)
    control_array = np.asarray(control, dtype=float)
    differences = np.empty(resamples, dtype=float)
    for index in range(resamples):
        incident_sample = rng.choice(incident_array, size=len(incident_array), replace=True)
        control_sample = rng.choice(control_array, size=len(control_array), replace=True)
        differences[index] = float(np.mean(incident_sample) - np.mean(control_sample))
    lower, upper = np.quantile(differences, [0.025, 0.975])
    return (float(lower), float(upper))


def permutation_pvalue(
    incident: list[float],
    control: list[float],
    resamples: int = 5000,
    seed: int | None = None,
) -> float:
    if not incident or not control:
        return float("nan")
    rng = np.random.default_rng(ML_CONFIG["random_seed"] if seed is None else seed)
    observed = abs(float(np.mean(incident) - np.mean(control)))
    combined = np.asarray([*incident, *control], dtype=float)
    incident_count = len(incident)
    extreme = 0
    for _ in range(resamples):
        shuffled = rng.permutation(combined)
        difference = abs(float(np.mean(shuffled[:incident_count]) - np.mean(shuffled[incident_count:])))
        if difference >= observed:
            extreme += 1
    return (extreme + 1) / (resamples + 1)


def summarize_measure(
    name: str,
    incident_values: list[float],
    control_values: list[float],
) -> dict[str, Any]:
    incident_array = np.asarray(incident_values, dtype=float) if incident_values else np.asarray([], dtype=float)
    control_array = np.asarray(control_values, dtype=float) if control_values else np.asarray([], dtype=float)
    if incident_array.size:
        incident_mean = float(np.mean(incident_array))
        incident_median = float(np.median(incident_array))
    else:
        incident_mean = incident_median = None
    if control_array.size:
        control_mean = float(np.mean(control_array))
        control_median = float(np.median(control_array))
    else:
        control_mean = control_median = None
    difference = (
        incident_mean - control_mean
        if incident_mean is not None and control_mean is not None
        else None
    )
    lower, upper = bootstrap_ci(incident_values, control_values)
    p_value = permutation_pvalue(incident_values, control_values)

    if difference is None or math.isnan(lower) or math.isnan(upper):
        verdict = "no detectable difference"
    elif lower <= 0 <= upper:
        verdict = "no detectable difference"
    elif difference > 0:
        verdict = "incident days are higher"
    else:
        verdict = "incident days are lower"
    if len(incident_values) < 50:
        verdict = f"{verdict}; n={len(incident_values)}; low statistical power"

    return {
        "name": name,
        "incident_mean": incident_mean,
        "incident_median": incident_median,
        "control_mean": control_mean,
        "control_median": control_median,
        "difference": difference,
        "ci95": [lower if not math.isnan(lower) else None, upper if not math.isnan(upper) else None],
        "permutation_p_value": p_value if not math.isnan(p_value) else None,
        "incident_n": len(incident_values),
        "control_n": len(control_values),
        "verdict": verdict,
    }


def share_meeting_condition(
    incident_rows: list[dict[str, Any]],
    control_rows: list[dict[str, Any]],
    condition_key: str,
) -> dict[str, float | int]:
    incident_count = sum(condition_key in row.get("conditions_met", []) for row in incident_rows)
    control_count = sum(condition_key in row.get("conditions_met", []) for row in control_rows)
    incident_n = len(incident_rows)
    control_n = len(control_rows)
    return {
        "incident_n": incident_n,
        "control_n": control_n,
        "incident_share": incident_count / incident_n if incident_n else None,
        "control_share": control_count / control_n if control_n else None,
    }


async def fetch_archive_payload(
    latitude: float,
    longitude: float,
    start_date: date,
    end_date: date,
) -> Any:
    params = {
        "latitude": str(latitude),
        "longitude": str(longitude),
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "daily": "temperature_2m_max,precipitation_sum,wind_speed_10m_max,relative_humidity_2m_mean",
        "hourly": "relative_humidity_2m",
        "timezone": "Asia/Manila",
    }
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                response = await client.get(ARCHIVE_URL, params=params)
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else 1.0
                    await asyncio.sleep(delay)
                    if attempt == 1:
                        raise RuntimeError("Open-Meteo rate limit")
                    continue
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, (dict, list)):
                    raise ValueError("Open-Meteo returned invalid JSON")
                return payload
        except (httpx.HTTPError, ValueError) as error:
            last_error = error
            if attempt == 0:
                await asyncio.sleep(0.25)
    raise RuntimeError(str(last_error or "Archive request failed"))


def _cache_key(latitude: float, longitude: float) -> tuple[float, float]:
    return (round(float(latitude), 7), round(float(longitude), 7))


def cached_weather(db: Session, latitude: float, longitude: float, day: date) -> dict[str, float | None] | None:
    lat, lng = _cache_key(latitude, longitude)
    start = datetime(day.year, day.month, day.day)
    end = start + timedelta(days=1)
    row = db.scalar(
        select(WeatherHistoryCache).where(
            WeatherHistoryCache.latitude == lat,
            WeatherHistoryCache.longitude == lng,
            WeatherHistoryCache.date >= start,
            WeatherHistoryCache.date < end,
        )
    )
    if row is None:
        return None
    return {
        "temp_max": float(row.temp_max) if row.temp_max is not None else None,
        "humidity_mean": float(row.humidity_mean) if row.humidity_mean is not None else None,
        "precipitation_sum": float(row.precipitation_sum) if row.precipitation_sum is not None else None,
        "wind_max": float(row.wind_max) if row.wind_max is not None else None,
    }


def cache_weather(db: Session, latitude: float, longitude: float, day: date, values: dict[str, float | None]) -> None:
    if not any(values.get(field) is not None for field in CACHE_CONDITIONS):
        return
    lat, lng = _cache_key(latitude, longitude)
    existing = db.scalar(
        select(WeatherHistoryCache).where(
            WeatherHistoryCache.latitude == lat,
            WeatherHistoryCache.longitude == lng,
            WeatherHistoryCache.date == datetime(day.year, day.month, day.day),
        )
    )
    if existing is not None:
        return
    db.add(WeatherHistoryCache(
        latitude=Decimal(str(lat)),
        longitude=Decimal(str(lng)),
        date=datetime(day.year, day.month, day.day),
        temp_max=Decimal(str(values["temp_max"])) if values["temp_max"] is not None else None,
        humidity_mean=Decimal(str(values["humidity_mean"])) if values["humidity_mean"] is not None else None,
        precipitation_sum=Decimal(str(values["precipitation_sum"])) if values["precipitation_sum"] is not None else None,
        wind_max=Decimal(str(values["wind_max"])) if values["wind_max"] is not None else None,
        fetched_at_utc=utc_now(),
    ))
    db.commit()


def archive_chunks(days: Iterable[date]) -> list[tuple[date, date]]:
    ordered = sorted(set(days))
    if not ordered:
        return []
    chunks: list[tuple[date, date]] = []
    chunk_start = ordered[0]
    chunk_end = ordered[0]
    for day in ordered[1:]:
        if day.year == chunk_end.year and day - chunk_end <= timedelta(days=7):
            chunk_end = day
        else:
            chunks.append((chunk_start, chunk_end))
            chunk_start = chunk_end = day
    chunks.append((chunk_start, chunk_end))
    return chunks


async def fetch_dates(
    db: Session,
    latitude: float,
    longitude: float,
    start_date: date,
    end_date: date,
    progress_callback: Callable[[int, int], None] | None = None,
) -> tuple[dict[str, dict[str, float | None]], int, int, int]:
    missing_days: set[date] = set()
    successful: dict[str, dict[str, float | None]] = {}
    request_count = 0
    chunks_failed = 0

    current = start_date
    uncached: list[date] = []
    while current <= end_date:
        cached = cached_weather(db, latitude, longitude, current)
        if cached is not None:
            successful[current.isoformat()] = cached
        else:
            uncached.append(current)
        current += timedelta(days=1)

    if uncached:
        chunks = archive_chunks(uncached)

        chunks_done = 0
        for chunk_start, chunk_end in chunks:
            request_count += 1
            try:
                payload = await fetch_archive_payload(
                    latitude,
                    longitude,
                    chunk_start,
                    chunk_end,
                )
                parsed = parse_archive_payload(payload)
                for day in uncached:
                    if chunk_start <= day <= chunk_end:
                        values = parsed.get(day.isoformat())
                        if values is not None:
                            cache_weather(db, latitude, longitude, day, values)
                            successful[day.isoformat()] = values
                        else:
                            missing_days.add(day)
            except Exception:
                chunks_failed += 1
                for day in uncached:
                    if chunk_start <= day <= chunk_end:
                        missing_days.add(day)
            finally:
                chunks_done += 1
                if progress_callback:
                    progress_callback(chunks_done, len(chunks))
                await asyncio.sleep(0.2)

    for day in uncached:
        cached = cached_weather(db, latitude, longitude, day)
        if cached is not None:
            successful[day.isoformat()] = cached
    return successful, request_count, len(missing_days), chunks_failed
