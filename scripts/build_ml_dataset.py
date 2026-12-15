from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.ml.city_weather import aggregate_city_monthly_weather, backfill_city_weather
from app.ml.readiness import _field_is_mock
from app.models import Barangay, Incident


MANILA = ZoneInfo("Asia/Manila")
PANEL_START = date(2016, 1, 1)
PANEL_END = date(2025, 12, 31)
EXPECTED_BARANGAYS = 138
OUTPUT_PATH = ROOT / "data" / "ml_panel_preview.csv"
OUTPUT_COLUMNS = (
    "barangay_id",
    "year",
    "month",
    "incident_count",
    "target",
    "rainfall_total_mm",
    "mean_temperature_max_c",
    "mean_humidity_pct",
    "maximum_wind_kmh",
    "rainy_days",
)
WEATHER_COLUMNS = OUTPUT_COLUMNS[5:]


def _is_month_boundary(start_date: date, end_date: date) -> bool:
    return start_date.day == 1 and (end_date + timedelta(days=1)).day == 1


def _manila_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MANILA)


def _excluded_barangay_label(record: Incident) -> bool:
    return _field_is_mock(record, "barangay_id") or _field_is_mock(
        record,
        "incident_datetime_utc",
    )


def build_panel_rows(
    db: Session,
    monthly_weather: list[dict[str, Any]],
    start_date: date = PANEL_START,
    end_date: date = PANEL_END,
) -> list[dict[str, Any]]:
    if not _is_month_boundary(start_date, end_date):
        raise ValueError("Panel range must start on the first and end on the last day of a month.")
    barangays = db.scalars(select(Barangay).order_by(Barangay.id)).all()
    months = [
        (int(row["year"]), int(row["month"]))
        for row in monthly_weather
    ]
    weather_by_month = {
        (int(row["year"]), int(row["month"])): row
        for row in monthly_weather
    }
    expected_month_keys = {
        (month.year, month.month)
        for month in _iter_month_starts(start_date, end_date)
    }
    if len(months) != len(set(months)) or set(months) != expected_month_keys:
        raise ValueError("Monthly weather aggregates must cover every panel month exactly once.")

    counts: Counter[tuple[int, int, int]] = Counter()
    incidents = db.scalars(select(Incident)).all()
    for record in incidents:
        if (
            record.barangay_id is None
            or _excluded_barangay_label(record)
            or record.incident_datetime_utc is None
        ):
            continue
        local = _manila_datetime(record.incident_datetime_utc)
        if not start_date <= local.date() <= end_date:
            continue
        counts[(record.barangay_id, local.year, local.month)] += 1

    panel: list[dict[str, Any]] = []
    for barangay in barangays:
        for month in _iter_month_starts(start_date, end_date):
            incident_count = counts[(barangay.id, month.year, month.month)]
            weather = weather_by_month[(month.year, month.month)]
            row: dict[str, Any] = {
                "barangay_id": barangay.id,
                "year": month.year,
                "month": month.month,
                "incident_count": incident_count,
                "target": int(incident_count > 0),
            }
            row.update({column: weather.get(column) for column in WEATHER_COLUMNS})
            panel.append(row)
    return panel


def _iter_month_starts(start_date: date, end_date: date) -> list[date]:
    months: list[date] = []
    current = date(start_date.year, start_date.month, 1)
    final = date(end_date.year, end_date.month, 1)
    while current <= final:
        months.append(current)
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    return months


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    positive_rows = sum(row["target"] for row in rows)
    positives_per_year: dict[str, int] = {
        str(year): 0
        for year in range(
            min((row["year"] for row in rows), default=PANEL_START.year),
            max((row["year"] for row in rows), default=PANEL_END.year) + 1,
        )
    }
    for row in rows:
        if row["target"]:
            key = str(row["year"])
            positives_per_year[key] = positives_per_year.get(key, 0) + 1
    return {
        "total_rows": len(rows),
        "positive_rows": positive_rows,
        "positive_rate": positive_rows / len(rows) if rows else 0.0,
        "positives_per_year": dict(sorted(positives_per_year.items())),
    }


def write_panel(rows: list[dict[str, Any]], output_path: Path = OUTPUT_PATH) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.",
        suffix=".tmp",
        dir=output_path.parent,
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=OUTPUT_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
            output.flush()
            os.fsync(output.fileno())
        Path(temporary_name).replace(output_path)
    except Exception:
        Path(temporary_name).unlink(missing_ok=True)
        raise


async def build_dataset(
    output_path: Path = OUTPUT_PATH,
    *,
    session_factory: Any = None,
    start_date: date = PANEL_START,
    end_date: date = PANEL_END,
    expected_barangays: int | None = EXPECTED_BARANGAYS,
) -> dict[str, Any]:
    if session_factory is None:
        session_factory = SessionLocal
    if session_factory is None:
        raise RuntimeError("DATABASE_URL is not set.")
    if not _is_month_boundary(start_date, end_date):
        raise ValueError("Panel range must start on the first and end on the last day of a month.")

    with session_factory() as db:
        barangay_count = len(db.scalars(select(Barangay)).all())
        if expected_barangays is not None and barangay_count != expected_barangays:
            raise RuntimeError(
                f"Expected {expected_barangays} barangays, found {barangay_count}."
            )
        backfill = await backfill_city_weather(db, start_date, end_date)
        weather = aggregate_city_monthly_weather(db, start_date, end_date)
        incomplete_weather = [
            f"{row['year']}-{row['month']:02d}"
            for row in weather
            if row["weather_days_covered"] != row["weather_days_expected"]
            or any(row[column] is None for column in WEATHER_COLUMNS)
        ]
        if incomplete_weather:
            raise RuntimeError(
                "City weather is incomplete after archive backfill for months: "
                + ", ".join(incomplete_weather[:12])
            )
        rows = build_panel_rows(db, weather, start_date, end_date)
        month_count = len(_iter_month_starts(start_date, end_date))
        if len(rows) != barangay_count * month_count:
            raise RuntimeError(
                f"Expected {barangay_count * month_count} panel rows, got {len(rows)}."
            )
        write_panel(rows, output_path)
        result = _summary(rows)
        result["barangays"] = barangay_count
        result["weather_backfill"] = backfill
        result["output"] = str(output_path.resolve())
        return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the 138-barangay monthly panel and export a verification CSV."
    )
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args()
    try:
        result = asyncio.run(build_dataset(args.output))
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        print(f"ML dataset export failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
