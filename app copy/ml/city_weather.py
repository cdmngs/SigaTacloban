from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import mean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ml.config import TACLOBAN_CITY_CENTER
from app.ml.weather_analysis import fetch_dates
from app.models import WeatherHistoryCache


CITY_CENTER = TACLOBAN_CITY_CENTER
CITY_WEATHER_COORDINATES = (CITY_CENTER,)
WEATHER_FIELDS = (
    "temp_max",
    "humidity_mean",
    "precipitation_sum",
    "wind_max",
)
MONTHLY_FIELD_NAMES = {
    "rainfall_total_mm": "precipitation_sum",
    "mean_temperature_max_c": "temp_max",
    "mean_humidity_pct": "humidity_mean",
    "maximum_wind_kmh": "wind_max",
}
RAINY_DAY_THRESHOLD_MM = 1.0


def city_weather_coordinates() -> list[tuple[float, float]]:
    return list(CITY_WEATHER_COORDINATES)


async def backfill_city_weather(
    db: Session,
    start_date: date,
    end_date: date,
) -> dict[str, int]:
    if end_date < start_date:
        raise ValueError("end_date must not be earlier than start_date.")
    sites = city_weather_coordinates()
    summary = {"coordinates": len(sites), "requests": 0, "missing_days": 0, "failed_chunks": 0}
    for latitude, longitude in sites:
        _, requests, missing_days, failed_chunks = await fetch_dates(
            db,
            latitude,
            longitude,
            start_date,
            end_date,
        )
        summary["requests"] += requests
        summary["missing_days"] += missing_days
        summary["failed_chunks"] += failed_chunks
    if summary["missing_days"] or summary["failed_chunks"]:
        raise RuntimeError(
            "Open-Meteo backfill was incomplete: "
            f"{summary['missing_days']} missing days across "
            f"{summary['failed_chunks']} failed request chunks."
        )
    return summary


def _month_starts(start_date: date, end_date: date) -> list[date]:
    current = date(start_date.year, start_date.month, 1)
    last = date(end_date.year, end_date.month, 1)
    months: list[date] = []
    while current <= last:
        months.append(current)
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    return months


def aggregate_city_monthly_weather(
    db: Session,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    if end_date < start_date:
        raise ValueError("end_date must not be earlier than start_date.")
    sites = city_weather_coordinates()
    site_keys = set(sites)
    rows = db.scalars(
        select(WeatherHistoryCache).where(
            WeatherHistoryCache.date >= datetime.combine(start_date, datetime.min.time()),
            WeatherHistoryCache.date < datetime.combine(
                end_date + timedelta(days=1),
                datetime.min.time(),
            ),
        )
    ).all()
    by_day_and_site: dict[tuple[date, tuple[float, float]], WeatherHistoryCache] = {}
    for row in rows:
        if row.latitude is None or row.longitude is None:
            continue
        site = (round(float(row.latitude), 7), round(float(row.longitude), 7))
        if site in site_keys:
            by_day_and_site[(row.date.date(), site)] = row

    daily: dict[date, dict[str, float | None]] = {}
    day = start_date
    while day <= end_date:
        site_rows = [by_day_and_site.get((day, site)) for site in sites]
        daily_values: dict[str, float | None] = {}
        for field in WEATHER_FIELDS:
            values = [
                float(getattr(row, field))
                for row in site_rows
                if row is not None and getattr(row, field) is not None
            ]
            # Use only the fixed Tacloban city-center coordinate, never incident-derived sites.
            daily_values[field] = (
                mean(values) if len(values) == len(sites) else None
            )
        daily[day] = daily_values
        day += timedelta(days=1)

    result: list[dict[str, Any]] = []
    for month_start in _month_starts(start_date, end_date):
        days = [
            current
            for current in daily
            if current.year == month_start.year and current.month == month_start.month
        ]
        month_data: dict[str, Any] = {
            "year": month_start.year,
            "month": month_start.month,
            "weather_days_covered": sum(
                all(daily[current][field] is not None for field in WEATHER_FIELDS)
                for current in days
            ),
            "weather_days_expected": len(days),
        }
        for output_name, field in MONTHLY_FIELD_NAMES.items():
            values = [daily[current][field] for current in days]
            complete = bool(values) and all(value is not None for value in values)
            if not complete:
                month_data[output_name] = None
            elif field == "precipitation_sum":
                month_data[output_name] = round(sum(values), 2)
            elif field == "wind_max":
                month_data[output_name] = round(max(values), 2)
            else:
                month_data[output_name] = round(mean(values), 2)

        precipitation = [daily[current]["precipitation_sum"] for current in days]
        if precipitation and all(value is not None for value in precipitation):
            month_data["rainy_days"] = sum(
                value >= RAINY_DAY_THRESHOLD_MM for value in precipitation
            )
        else:
            month_data["rainy_days"] = None
        result.append(month_data)
    return result
