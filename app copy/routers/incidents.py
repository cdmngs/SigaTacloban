from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import csv
import io
import math
from decimal import Decimal
from typing import Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.alerting import evaluate_alerts_background
from app.db import get_db
from app.deps import require_permission
from app.models import Barangay, Incident, Station
from app.audit import utc_now, write_audit


router = APIRouter(tags=["statistics"])
try:
    MANILA = ZoneInfo("Asia/Manila")
except ZoneInfoNotFoundError:
    MANILA = timezone(timedelta(hours=8), name="Asia/Manila")
UTC = timezone.utc


def utc_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def manila_datetime(value: datetime | None) -> datetime | None:
    value = utc_naive(value)
    if value is None:
        return None
    return value.replace(tzinfo=UTC).astimezone(MANILA)


def decimal_value(value: Decimal | float | int | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def data_as_of(records: Iterable[Incident]) -> str:
    latest: datetime | None = None
    for record in records:
        candidate = record.incident_datetime_utc or record.created_at_utc
        candidate = utc_naive(candidate)
        if candidate is not None and (latest is None or candidate > latest):
            latest = candidate
    if latest is None:
        latest = datetime.now(UTC).replace(tzinfo=None)
    return manila_datetime(latest).isoformat()


def incident_note(records: Iterable[Incident]) -> str:
    record_list = list(records)
    mock_fields: set[str] = set()
    unknown_count = 0
    unknown_names = {
        "barangay",
        "barangay_id",
        "location_text",
        "fire_class",
        "severity",
        "alarm_status",
        "cause",
        "response_time_min",
        "injured",
        "fatalities",
        "damage_php",
    }

    for record in record_list:
        raw = record.mock_fields
        if isinstance(raw, dict):
            for key, value in raw.items():
                if value:
                    mock_fields.add(str(key))
        elif isinstance(raw, list):
            mock_fields.update(str(value) for value in raw if value)

        for field_name in unknown_names:
            value = getattr(record, field_name if field_name != "barangay" else "barangay_id", None)
            if value is None:
                unknown_count += 1

    parts: list[str] = []
    if mock_fields:
        parts.append(
            "Mock fields: " + ", ".join(sorted(mock_fields)) + ". "
            "Mock values are not verified incident observations."
        )
    if unknown_count:
        parts.append(
            "Unknown values are stored as NULL and are not treated as confirmed zeros."
        )
    if not parts:
        parts.append("No mock or unknown field notes are recorded for the returned data.")
    return " ".join(parts)


def known_records(db: Session) -> list[Incident]:
    return list(db.scalars(select(Incident)).all())


def available_incident_years(records: Iterable[Incident]) -> list[int]:
    return sorted(
        {
            local.year
            for record in records
            if (local := manila_datetime(record.incident_datetime_utc)) is not None
        }
    )


def selected_incident_year(records: Iterable[Incident], requested: str) -> int | None:
    value = requested.strip().lower()
    years = available_incident_years(records)
    if value == "all":
        return None
    if value in {"latest", ""}:
        return years[-1] if years else None
    try:
        year = int(value)
    except ValueError:
        raise api_error("INVALID_YEAR", "Year must be a year or 'all'.", 422)
    if not 1900 <= year <= 2200:
        raise api_error("INVALID_YEAR", "Year must be between 1900 and 2200.", 422)
    return year


def records_in_year(records: Iterable[Incident], year: int | None) -> list[Incident]:
    record_list = list(records)
    if year is None:
        return record_list
    return [
        record
        for record in record_list
        if (local := manila_datetime(record.incident_datetime_utc)) is not None
        and local.year == year
    ]


def has_mock_fields(record: Incident) -> bool:
    mock_fields = record.mock_fields
    if isinstance(mock_fields, dict):
        return any(
            value is True
            or (isinstance(value, (int, float)) and value != 0)
            or (
                isinstance(value, str)
                and value.strip().casefold() in {"1", "true", "yes"}
            )
            for value in mock_fields.values()
        )
    return isinstance(mock_fields, list) and any(
        isinstance(value, str) and bool(value.strip()) for value in mock_fields
    )


@router.get("/barangays")
def list_barangays(
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    rows = db.scalars(
        select(Barangay)
        .where(Barangay.psgc_code.is_not(None))
        .order_by(Barangay.name.asc())
    ).all()
    return {
        "items": [{"id": row.id, "name": row.name} for row in rows],
    }


@router.get("/stats/overview")
def stats_overview(
    year: str = Query(default="all"),
    exclude_damage_outliers: bool = Query(default=False),
    damage_outlier_threshold_php: Decimal = Query(default=Decimal("100000000")),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    all_records = known_records(db)
    resolved_year = selected_incident_year(all_records, year)
    records = records_in_year(all_records, resolved_year)
    if exclude_damage_outliers:
        records = [
            record
            for record in records
            if record.damage_php is None
            or decimal_value(record.damage_php) <= damage_outlier_threshold_php
        ]

    manila_now = datetime.now(UTC).astimezone(MANILA)
    this_year = manila_now.year
    yearly_count = sum(
        1
        for record in all_records
        if (manila_datetime(record.incident_datetime_utc) is not None
            and manila_datetime(record.incident_datetime_utc).year == this_year)
    )
    injured = (
        None
        if not records or any(record.injured is None for record in records)
        else sum(record.injured for record in records)
    )
    fatalities = (
        None
        if not records or any(record.fatalities is None for record in records)
        else sum(record.fatalities for record in records)
    )
    casualties = (
        None
        if injured is None or fatalities is None
        else injured + fatalities
    )
    damage = (
        None
        if not records or any(record.damage_php is None for record in records)
        else sum(
            (decimal_value(record.damage_php) or Decimal("0"))
            for record in records
        )
    )
    unknown_barangay = sum(1 for record in records if record.barangay_id is None)
    station_count = db.scalar(select(func.count()).select_from(Station)) or 0
    active_station_count = db.scalar(
        select(func.count()).select_from(Station).where(Station.is_operational.is_(True))
    ) or 0
    unknown_station_status_count = db.scalar(
        select(func.count()).select_from(Station).where(Station.is_operational.is_(None))
    ) or 0

    return {
        "total_incidents": len(records),
        "this_year_incidents": yearly_count,
        "window": {"year": resolved_year, "label": "All time" if resolved_year is None else str(resolved_year)},
        "available_years": available_incident_years(all_records),
        "latest_year": max(available_incident_years(all_records), default=None),
        "injured": injured,
        "fatalities": fatalities,
        "total_casualties": casualties,
        "total_damage_php": str(damage) if damage is not None else None,
        "includes_mock_fields": any(has_mock_fields(record) for record in records),
        "unknown_barangay_incidents": unknown_barangay,
        "active_stations": (
            active_station_count
            if station_count == 0 or active_station_count or unknown_station_status_count == 0
            else None
        ),
        "outlier_filter": {
            "excluded": exclude_damage_outliers,
            "threshold_php": str(damage_outlier_threshold_php),
        },
        "data_as_of": data_as_of(all_records),
        "note": incident_note(records),
    }


@router.get("/stats/monthly")
def stats_monthly(
    year: str = Query(default="all"),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    all_records = known_records(db)
    resolved_year = selected_incident_year(all_records, year)
    records = records_in_year(all_records, resolved_year)
    counts: Counter[tuple[int, int]] = Counter()
    for record in records:
        local = manila_datetime(record.incident_datetime_utc)
        if local is not None:
            counts[(local.year, local.month)] += 1
    return {
        "items": [
            {"year": year, "month": month, "incident_count": counts[(year, month)]}
            for year, month in sorted(counts)
        ],
        "window": {"year": resolved_year, "label": "All time" if resolved_year is None else str(resolved_year)},
        "data_as_of": data_as_of(all_records),
        "note": incident_note(records),
    }


@router.get("/stats/yearly")
def stats_yearly(
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    records = known_records(db)
    counts: Counter[int] = Counter()
    for record in records:
        local = manila_datetime(record.incident_datetime_utc)
        if local is not None:
            counts[local.year] += 1
    return {
        "items": [
            {"year": year, "incident_count": counts[year]}
            for year in sorted(counts)
        ],
        "data_as_of": data_as_of(records),
        "note": incident_note(records),
    }


@router.get("/stats/by-barangay")
def stats_by_barangay(
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    records = known_records(db)
    barangay_names = {
        barangay.id: barangay.name
        for barangay in db.scalars(select(Barangay)).all()
    }
    counts: Counter[str] = Counter()
    unknown = 0
    for record in records:
        if record.barangay_id is None or barangay_names.get(record.barangay_id, "").strip().casefold() == "unknown":
            unknown += 1
        else:
            counts[barangay_names.get(record.barangay_id, f"ID {record.barangay_id}")] += 1
    items = [
        {"barangay": name, "incident_count": count}
        for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    if unknown:
        items.append({"barangay": "Unknown", "incident_count": unknown})
    return {
        "items": items,
        "data_as_of": data_as_of(records),
        "note": incident_note(records),
    }


@router.get("/stats/by-class")
def stats_by_class(
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    records = known_records(db)
    counts: Counter[str] = Counter()
    for record in records:
        counts[record.fire_class.strip() if record.fire_class and record.fire_class.strip() else "Unknown"] += 1
    return {
        "items": [
            {"fire_class": name, "incident_count": count}
            for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        "data_as_of": data_as_of(records),
        "note": incident_note(records),
    }


@router.get("/stats/by-hour")
def stats_by_hour(
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    records = known_records(db)
    counts: Counter[int] = Counter()
    for record in records:
        local = manila_datetime(record.incident_datetime_utc)
        if local is not None:
            counts[local.hour] += 1
    return {
        "items": [
            {"hour": hour, "incident_count": counts[hour]}
            for hour in range(24)
        ],
        "data_as_of": data_as_of(records),
        "note": incident_note(records),
    }


class IncidentCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    incident_id: str = Field(min_length=1, max_length=64)
    incident_datetime: datetime | None = None
    barangay_id: int | None = None
    location_text: str | None = Field(default=None, max_length=255)
    fire_class: str | None = Field(default=None, max_length=80)
    severity: str | None = Field(default=None, max_length=32)
    alarm_status: str | None = Field(default=None, max_length=48)
    cause: str | None = Field(default=None, max_length=255)
    response_time_min: Decimal | None = Field(default=None, ge=0)
    latitude: Decimal | None = Field(default=None)
    longitude: Decimal | None = Field(default=None)
    injured: int | None = Field(default=None, ge=0)
    fatalities: int | None = Field(default=None, ge=0)
    damage_php: Decimal | None = Field(default=None, ge=0)
    notes: str | None = None

    @model_validator(mode="after")
    def validate_location_and_datetime(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together.")
        if self.latitude is not None:
            if not (Decimal("11.10") <= self.latitude <= Decimal("11.35")):
                raise ValueError("latitude is outside the Tacloban bounding box.")
            if not (Decimal("124.90") <= self.longitude <= Decimal("125.10")):
                raise ValueError("longitude is outside the Tacloban bounding box.")
        if self.incident_datetime is not None:
            local_now = datetime.now(MANILA)
            local_value = (
                self.incident_datetime.astimezone(MANILA)
                if self.incident_datetime.tzinfo
                else self.incident_datetime.replace(tzinfo=MANILA)
            )
            if local_value > local_now:
                raise ValueError("Incident date cannot be in the future.")
        return self


class IncidentPatch(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    incident_id: str | None = Field(default=None, min_length=1, max_length=64)
    incident_datetime: datetime | None = None
    barangay_id: int | None = None
    location_text: str | None = Field(default=None, max_length=255)
    fire_class: str | None = Field(default=None, max_length=80)
    severity: str | None = Field(default=None, max_length=32)
    alarm_status: str | None = Field(default=None, max_length=48)
    cause: str | None = Field(default=None, max_length=255)
    response_time_min: Decimal | None = Field(default=None, ge=0)
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    injured: int | None = Field(default=None, ge=0)
    fatalities: int | None = Field(default=None, ge=0)
    damage_php: Decimal | None = Field(default=None, ge=0)
    notes: str | None = None


class IncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: str
    incident_datetime: datetime | None
    barangay_id: int | None
    barangay: str | None = None
    location_text: str | None = None
    fire_class: str | None
    severity: str | None
    alarm_status: str | None
    cause: str | None
    response_time_min: float | None
    latitude: float | None
    longitude: float | None
    injured: int | None
    fatalities: int | None
    damage_php: float | None
    notes: str | None
    mock_fields: dict | list | None
    suggested_severity: str | None = None


def api_error(code: str, message: str, status_code: int) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message}},
    )


def to_storage_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=MANILA)
    return value.astimezone(UTC).replace(tzinfo=None)


def to_response_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(MANILA)


def suggest_severity(alarm_status: str | None, fatalities: int | None) -> str:
    if fatalities is not None and fatalities > 0:
        return "High" if fatalities == 1 else "Very High"
    alarm = (alarm_status or "").strip().lower()
    if "3rd" in alarm or "3 " in alarm or "fourth" in alarm or "4th" in alarm:
        return "Very High"
    if "2nd" in alarm or "second" in alarm:
        return "High"
    if "1st" in alarm or "first" in alarm:
        return "Moderate"
    return "Low"


def serialize_incident(db: Session, record: Incident) -> IncidentResponse:
    barangay = (
        db.scalar(select(Barangay).where(Barangay.id == record.barangay_id))
        if record.barangay_id is not None
        else None
    )
    if barangay is not None and barangay.name.strip().casefold() == "unknown":
        barangay = None
    return IncidentResponse(
        id=record.id,
        incident_id=record.incident_id,
        incident_datetime=to_response_datetime(record.incident_datetime_utc),
        barangay_id=barangay.id if barangay else None,
        barangay=barangay.name if barangay else None,
        location_text=record.location_text,
        fire_class=record.fire_class,
        severity=record.severity,
        alarm_status=record.alarm_status,
        cause=record.cause,
        response_time_min=(
            float(decimal_value(record.response_time_min))
            if record.response_time_min is not None
            else None
        ),
        latitude=(
            float(decimal_value(record.latitude))
            if record.latitude is not None
            else None
        ),
        longitude=(
            float(decimal_value(record.longitude))
            if record.longitude is not None
            else None
        ),
        injured=record.injured,
        fatalities=record.fatalities,
        damage_php=(
            float(decimal_value(record.damage_php))
            if record.damage_php is not None
            else None
        ),
        notes=record.notes,
        mock_fields=record.mock_fields,
        suggested_severity=suggest_severity(record.alarm_status, record.fatalities),
    )


def incident_snapshot(record: Incident) -> dict:
    return {
        "incident_id": record.incident_id,
        "incident_datetime_utc": (
            record.incident_datetime_utc.isoformat()
            if record.incident_datetime_utc
            else None
        ),
        "barangay_id": record.barangay_id,
        "location_text": record.location_text,
        "fire_class": record.fire_class,
        "severity": record.severity,
        "alarm_status": record.alarm_status,
        "cause": record.cause,
        "response_time_min": str(record.response_time_min) if record.response_time_min is not None else None,
        "latitude": str(record.latitude) if record.latitude is not None else None,
        "longitude": str(record.longitude) if record.longitude is not None else None,
        "injured": record.injured,
        "fatalities": record.fatalities,
        "damage_php": str(record.damage_php) if record.damage_php is not None else None,
        "notes": record.notes,
        "mock_fields": record.mock_fields,
    }


def validate_barangay(db: Session, barangay_id: int | None) -> None:
    if barangay_id is None:
        return
    barangay = db.scalar(select(Barangay).where(Barangay.id == barangay_id))
    if barangay is None:
        raise api_error("BARANGAY_NOT_FOUND", "Barangay not found.", 404)
    if barangay.name.strip().casefold() == "unknown":
        raise api_error("INVALID_BARANGAY", "Select a known barangay or leave it blank.", 422)


def validate_location_values(
    latitude: Decimal | None,
    longitude: Decimal | None,
) -> None:
    if (latitude is None) != (longitude is None):
        raise api_error(
            "INVALID_LOCATION",
            "latitude and longitude must be given together.",
            422,
        )
    if latitude is not None:
        if not (Decimal("11.10") <= latitude <= Decimal("11.35")):
            raise api_error("INVALID_LOCATION", "Latitude is outside the Tacloban bounding box.", 422)
        if not (Decimal("124.90") <= longitude <= Decimal("125.10")):
            raise api_error("INVALID_LOCATION", "Longitude is outside the Tacloban bounding box.", 422)


def validate_incident_datetime(value: datetime | None) -> None:
    if value is None:
        return
    local_value = (
        value.astimezone(MANILA)
        if value.tzinfo
        else value.replace(tzinfo=MANILA)
    )
    if local_value > datetime.now(MANILA):
        raise api_error("FUTURE_INCIDENT_DATE", "Incident date cannot be in the future.", 422)


def apply_fields(record: Incident, data: dict) -> None:
    for name in (
        "incident_id",
        "fire_class",
        "severity",
        "alarm_status",
        "cause",
        "response_time_min",
        "latitude",
        "longitude",
        "injured",
        "fatalities",
        "damage_php",
        "notes",
        "barangay_id",
    ):
        if name in data:
            setattr(record, name, data[name])
    if "incident_datetime" in data:
        record.incident_datetime_utc = to_storage_datetime(data["incident_datetime"])


def incident_sort_column(sort: str):
    sort_names = {
        "id": Incident.id,
        "incident_id": Incident.incident_id,
        "date": Incident.incident_datetime_utc,
        "incident_datetime": Incident.incident_datetime_utc,
        "incident_datetime_utc": Incident.incident_datetime_utc,
        "barangay": Incident.barangay_id,
        "fire_class": Incident.fire_class,
        "severity": Incident.severity,
        "alarm_status": Incident.alarm_status,
        "damage": Incident.damage_php,
        "damage_php": Incident.damage_php,
        "injured": Incident.injured,
        "fatalities": Incident.fatalities,
    }
    return sort_names.get(sort.lower(), Incident.incident_datetime_utc)


def apply_incident_filters(
    statement,
    *,
    db: Session,
    q: str | None,
    barangay: str | None,
    date_from: date | None,
    date_to: date | None,
    fire_class: str | None,
    severity: str | None,
    alarm_status: str | None,
    damage_min: Decimal | None,
    damage_max: Decimal | None,
):
    if q:
        pattern = f"%{q.lower()}%"
        statement = statement.where(
            or_(
                func.lower(Incident.incident_id).like(pattern),
                func.lower(func.coalesce(Incident.cause, "")).like(pattern),
                func.lower(func.coalesce(Incident.notes, "")).like(pattern),
                func.lower(func.coalesce(Incident.location_text, "")).like(pattern),
            )
        )
    if barangay:
        if barangay.isdigit():
            statement = statement.where(Incident.barangay_id == int(barangay))
        else:
            barangay_row = db.scalar(
                select(Barangay).where(func.lower(Barangay.name) == barangay.strip().lower())
            )
            statement = statement.where(
                Incident.barangay_id == barangay_row.id
                if barangay_row
                else and_(func.false())
            )
    if date_from:
        start = datetime.combine(date_from, datetime.min.time(), tzinfo=MANILA).astimezone(UTC).replace(tzinfo=None)
        statement = statement.where(Incident.incident_datetime_utc >= start)
    if date_to:
        end = datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tzinfo=MANILA).astimezone(UTC).replace(tzinfo=None)
        statement = statement.where(Incident.incident_datetime_utc < end)
    if fire_class:
        statement = statement.where(Incident.fire_class == fire_class)
    if severity:
        statement = statement.where(Incident.severity == severity)
    if alarm_status:
        statement = statement.where(Incident.alarm_status == alarm_status)
    if damage_min is not None:
        statement = statement.where(Incident.damage_php >= damage_min)
    if damage_max is not None:
        statement = statement.where(Incident.damage_php <= damage_max)
    return statement


@router.get("/incidents/export.csv")
def export_incidents_csv(
    q: str | None = None,
    barangay: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    fire_class: str | None = None,
    severity: str | None = None,
    alarm_status: str | None = None,
    damage_min: Decimal | None = None,
    damage_max: Decimal | None = None,
    sort: str = "incident_datetime_utc",
    direction: str = "desc",
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    statement = select(Incident)
    statement = apply_incident_filters(
        statement,
        db=db,
        q=q,
        barangay=barangay,
        date_from=date_from,
        date_to=date_to,
        fire_class=fire_class,
        severity=severity,
        alarm_status=alarm_status,
        damage_min=damage_min,
        damage_max=damage_max,
    )
    sort_column = incident_sort_column(sort)
    statement = statement.order_by(
        sort_column.asc() if direction.lower() == "asc" else sort_column.desc()
    )
    records = list(db.scalars(statement).all())

    output = io.StringIO(newline="")
    fieldnames = [
        "incident_id",
        "date",
        "time",
        "barangay",
        "location_text",
        "fire_class",
        "severity",
        "cause",
        "response_time_min",
        "latitude",
        "longitude",
        "injured",
        "fatalities",
        "damage_php",
        "alarm_status",
        "notes",
        "cause_is_mock",
        "response_is_mock",
        "coords_are_mock",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    names = {
        row.id: row.name
        for row in db.scalars(select(Barangay)).all()
        if row.name.strip().casefold() != "unknown"
    }
    for record in records:
        local = to_response_datetime(record.incident_datetime_utc)
        raw_mock = record.mock_fields
        mock_keys = set(raw_mock if isinstance(raw_mock, list) else (raw_mock or {}).keys())
        mock_values = raw_mock if isinstance(raw_mock, dict) else {}
        is_mock = lambda key: mock_values.get(key) is True or key in mock_keys
        writer.writerow(
            {
                "incident_id": record.incident_id,
                "date": local.date().isoformat() if local else "",
                "time": local.strftime("%H:%M") if local else "",
                "barangay": names.get(record.barangay_id, "") if record.barangay_id is not None else "",
                "location_text": record.location_text or "",
                "fire_class": record.fire_class or "",
                "severity": record.severity or "",
                "cause": record.cause or "",
                "response_time_min": "" if record.response_time_min is None else str(record.response_time_min),
                "latitude": "" if record.latitude is None else str(record.latitude),
                "longitude": "" if record.longitude is None else str(record.longitude),
                "injured": "" if record.injured is None else str(record.injured),
                "fatalities": "" if record.fatalities is None else str(record.fatalities),
                "damage_php": "" if record.damage_php is None else str(record.damage_php),
                "alarm_status": record.alarm_status or "",
                "notes": record.notes or "",
                "cause_is_mock": "1" if is_mock("cause") or is_mock("cause_is_mock") else "0",
                "response_is_mock": "1" if is_mock("response_time_min") or is_mock("response_is_mock") else "0",
                "coords_are_mock": "1" if is_mock("coordinates") or is_mock("coords_are_mock") else "0",
            }
        )

    return StreamingResponse(
        iter([output.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="incidents.csv"'},
    )


@router.get("/incidents")
def list_incidents(
    q: str | None = None,
    barangay: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    fire_class: str | None = None,
    severity: str | None = None,
    alarm_status: str | None = None,
    damage_min: Decimal | None = None,
    damage_max: Decimal | None = None,
    sort: str = "incident_datetime_utc",
    direction: str = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    statement = apply_incident_filters(
        select(Incident),
        db=db,
        q=q,
        barangay=barangay,
        date_from=date_from,
        date_to=date_to,
        fire_class=fire_class,
        severity=severity,
        alarm_status=alarm_status,
        damage_min=damage_min,
        damage_max=damage_max,
    )
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    sort_column = incident_sort_column(sort)
    statement = statement.order_by(
        sort_column.asc() if direction.lower() == "asc" else sort_column.desc()
    )
    records = list(
        db.scalars(statement.offset((page - 1) * page_size).limit(page_size)).all()
    )
    return {
        "items": [serialize_incident(db, record) for record in records],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/incidents/{incident_id}")
def get_incident(
    incident_id: str,
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    record = db.scalar(
        select(Incident).where(
            or_(Incident.incident_id == incident_id, Incident.id == int(incident_id))
            if incident_id.isdigit()
            else Incident.incident_id == incident_id
        )
    )
    if record is None:
        raise api_error("INCIDENT_NOT_FOUND", "Incident not found.", 404)
    return serialize_incident(db, record)


@router.post("/incidents", status_code=status.HTTP_201_CREATED)
def create_incident(
    payload: IncidentCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor=Depends(require_permission("manage_incidents")),
):
    validate_barangay(db, payload.barangay_id)
    validate_location_values(payload.latitude, payload.longitude)
    validate_incident_datetime(payload.incident_datetime)

    if db.scalar(select(Incident).where(Incident.incident_id == payload.incident_id)):
        raise api_error("INCIDENT_ID_EXISTS", "Incident ID already exists.", 409)

    severity = payload.severity or suggest_severity(
        payload.alarm_status,
        payload.fatalities,
    )
    record = Incident(
        incident_id=payload.incident_id,
        incident_datetime_utc=to_storage_datetime(payload.incident_datetime),
        barangay_id=payload.barangay_id,
        fire_class=payload.fire_class,
        severity=severity,
        alarm_status=payload.alarm_status,
        cause=payload.cause,
        response_time_min=payload.response_time_min,
        latitude=payload.latitude,
        longitude=payload.longitude,
        injured=payload.injured,
        fatalities=payload.fatalities,
        damage_php=payload.damage_php,
        notes=payload.notes,
        mock_fields={},
        created_at_utc=utc_now(),
    )
    db.add(record)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id,
        action="incident_created",
        entity_type="incident",
        entity_id=str(record.id),
        detail={"before": None, "after": incident_snapshot(record)},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    background_tasks.add_task(evaluate_alerts_background, db.get_bind())
    db.refresh(record)
    return serialize_incident(db, record)


@router.patch("/incidents/{incident_id}")
def patch_incident(
    incident_id: str,
    payload: IncidentPatch,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor=Depends(require_permission("manage_incidents")),
):
    record = db.scalar(
        select(Incident).where(
            or_(Incident.incident_id == incident_id, Incident.id == int(incident_id))
            if incident_id.isdigit()
            else Incident.incident_id == incident_id
        )
    )
    if record is None:
        raise api_error("INCIDENT_NOT_FOUND", "Incident not found.", 404)

    before = incident_snapshot(record)
    data = payload.model_dump(exclude_unset=True)

    if "barangay_id" in data:
        validate_barangay(db, data["barangay_id"])
    if "latitude" in data or "longitude" in data:
        if "latitude" in data and "longitude" not in data and data["latitude"] is None:
            data["longitude"] = None
        elif "longitude" in data and "latitude" not in data and data["longitude"] is None:
            data["latitude"] = None
        latitude = (
            data["latitude"]
            if "latitude" in data
            else record.latitude
        )
        longitude = (
            data["longitude"]
            if "longitude" in data
            else record.longitude
        )
        validate_location_values(
            latitude if latitude is not None else None,
            longitude if longitude is not None else None,
        )
    if "incident_datetime" in data:
        validate_incident_datetime(data["incident_datetime"])
    if "incident_id" in data:
        duplicate = db.scalar(
            select(Incident).where(
                Incident.incident_id == data["incident_id"],
                Incident.id != record.id,
            )
        )
        if duplicate:
            raise api_error("INCIDENT_ID_EXISTS", "Incident ID already exists.", 409)

    apply_fields(record, data)

    severity_was_provided = "severity" in payload.model_fields_set
    if not severity_was_provided and (
        "alarm_status" in payload.model_fields_set
        or "fatalities" in payload.model_fields_set
    ):
        record.severity = suggest_severity(record.alarm_status, record.fatalities)

    db.flush()
    after = incident_snapshot(record)
    write_audit(
        db,
        actor_user_id=actor.id,
        action="incident_updated",
        entity_type="incident",
        entity_id=str(record.id),
        detail={"before": before, "after": after},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    background_tasks.add_task(evaluate_alerts_background, db.get_bind())
    db.refresh(record)
    return serialize_incident(db, record)


@router.delete("/incidents/{incident_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_incident(
    incident_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor=Depends(require_permission("manage_incidents")),
):
    record = db.scalar(
        select(Incident).where(
            or_(Incident.incident_id == incident_id, Incident.id == int(incident_id))
            if incident_id.isdigit()
            else Incident.incident_id == incident_id
        )
    )
    if record is None:
        raise api_error("INCIDENT_NOT_FOUND", "Incident not found.", 404)

    before = incident_snapshot(record)
    write_audit(
        db,
        actor_user_id=actor.id,
        action="incident_deleted",
        entity_type="incident",
        entity_id=str(record.id),
        detail={"before": before, "after": None},
        ip_address=request.client.host if request.client else None,
    )
    db.delete(record)
    db.commit()
    background_tasks.add_task(evaluate_alerts_background, db.get_bind())
    return Response(status_code=status.HTTP_204_NO_CONTENT)


SEVERITY_WEIGHTS = {
    "low": 0.25,
    "moderate": 0.50,
    "high": 0.75,
    "very high": 1.00,
    "veryhigh": 1.00,
}


def normalized_severity(value: str | None) -> str:
    if not value:
        return "unknown"
    normalized = " ".join(value.strip().lower().replace("_", " ").replace("-", " ").split())
    return normalized


def compute_baseline_risk(
    db: Session,
    *,
    years: int = 10,
    start_year: int | None = None,
    end_year: int | None = None,
) -> dict:
    records = known_records(db)
    barangays = list(
        db.scalars(
            select(Barangay)
            .where(Barangay.psgc_code.is_not(None))
            .order_by(Barangay.name.asc())
        ).all()
    )

    dated_records = [
        record
        for record in records
        if manila_datetime(record.incident_datetime_utc) is not None
    ]
    latest_data_year = max(available_incident_years(dated_records), default=None)
    window_end = end_year or latest_data_year or datetime.now(UTC).astimezone(MANILA).year
    window_start = start_year or (window_end - years + 1)
    if window_start > window_end:
        raise api_error("INVALID_ANALYSIS_WINDOW", "Start year must not exceed end year.", 422)
    window_years = window_end - window_start + 1
    analysis_records = [
        record
        for record in dated_records
        if window_start <= manila_datetime(record.incident_datetime_utc).year <= window_end
    ]

    severity_weights: list[float] = []
    for record in analysis_records:
        normalized = normalized_severity(record.severity)
        if normalized in SEVERITY_WEIGHTS:
            severity_weights.append(SEVERITY_WEIGHTS[normalized])
    city_mean_severity = (
        sum(severity_weights) / len(severity_weights)
        if severity_weights
        else 0.50
    )

    weighted_by_barangay: dict[int, float] = defaultdict(float)
    recent_weighted_by_barangay: dict[int, float] = defaultdict(float)
    weighted_count_by_barangay: dict[int, float] = defaultdict(float)
    incident_count_by_barangay: Counter[int] = Counter()
    severity_sum_by_barangay: dict[int, float] = defaultdict(float)
    severity_known_by_barangay: dict[int, int] = defaultdict(int)
    unknown_severity_by_barangay: dict[int, int] = defaultdict(int)
    barangay_ids = {barangay.id for barangay in barangays}

    for record in analysis_records:
        local = manila_datetime(record.incident_datetime_utc)
        if local is None:
            continue
        age = window_end - local.year
        recency_weight = 0.70 ** age
        severity = normalized_severity(record.severity)
        severity_weight = (
            SEVERITY_WEIGHTS[severity]
            if severity in SEVERITY_WEIGHTS
            else city_mean_severity
        )
        weighted = severity_weight * recency_weight
        if record.barangay_id not in barangay_ids:
            continue
        incident_count_by_barangay[record.barangay_id] += 1
        weighted_by_barangay[record.barangay_id] += weighted
        weighted_count_by_barangay[record.barangay_id] += weighted
        if age <= 1:
            recent_weighted_by_barangay[record.barangay_id] += weighted
        if severity in SEVERITY_WEIGHTS:
            severity_sum_by_barangay[record.barangay_id] += severity_weight
            severity_known_by_barangay[record.barangay_id] += 1
        else:
            unknown_severity_by_barangay[record.barangay_id] += 1

    city_weighted_annual_rate = (
        sum(weighted_by_barangay.values()) / (window_years * max(len(barangays), 1))
    )
    prior_strength = 5.0
    smoothed: dict[int, float] = {}
    for barangay in barangays:
        annual_weighted = weighted_count_by_barangay[barangay.id] / window_years
        smoothed[barangay.id] = (
            annual_weighted + prior_strength * city_weighted_annual_rate
        ) / (prior_strength + 1.0)

    max_smoothed = max(
        (
            smoothed[barangay.id]
            for barangay in barangays
            if incident_count_by_barangay[barangay.id] > 0
        ),
        default=0.0,
    )

    items = []
    for barangay in barangays:
        incident_count = incident_count_by_barangay[barangay.id]
        annual_weighted = weighted_count_by_barangay[barangay.id] / window_years
        smoothed_rate = smoothed[barangay.id]
        frequency_index = round(smoothed_rate / max_smoothed * 100.0, 2) if max_smoothed else 0.0
        known_count = severity_known_by_barangay[barangay.id]
        if known_count:
            mean_severity = severity_sum_by_barangay[barangay.id] / known_count
        else:
            mean_severity = city_mean_severity
        severity_index = round(mean_severity * 100.0, 2)
        total_weighted = weighted_count_by_barangay[barangay.id]
        recent_index = (
            round(recent_weighted_by_barangay[barangay.id] / total_weighted * 100.0, 2)
            if total_weighted > 0
            else 0.0
        )
        risk_index = (
            round(
                0.60 * frequency_index
                + 0.25 * severity_index
                + 0.15 * recent_index,
                2,
            )
            if incident_count
            else None
        )
        items.append(
            {
                "barangay_id": barangay.id,
                "barangay": barangay.name,
                "risk_index": min(100.0, max(0.0, risk_index)) if risk_index is not None else None,
                "incident_count": incident_count,
                "reason": None if incident_count else "no incidents recorded",
                "components": {
                    "annual_weighted_incident_rate": round(annual_weighted, 6),
                    "citywide_weighted_annual_rate": round(city_weighted_annual_rate, 6),
                    "smoothed_weighted_annual_rate": round(smoothed_rate, 6),
                    "frequency_index": frequency_index,
                    "severity_index": severity_index,
                    "recent_index": recent_index,
                    "unknown_severity_incidents": unknown_severity_by_barangay[barangay.id],
                },
            }
        )

    items.sort(
        key=lambda item: (
            item["risk_index"] is None,
            -(item["risk_index"] or 0),
            item["barangay"],
        )
    )
    return {
        "analysis_window": {
            "years": window_years,
            "start_year": window_start,
            "end_year": window_end,
        },
        "formula_version": "frequency-severity-recent-v1",
        "items": items,
        "data_as_of": data_as_of(records),
        "note": incident_note(records),
    }


@router.get("/risk/baseline")
def baseline_risk_index(
    years: int = Query(default=10, ge=1, le=50),
    start_year: int | None = Query(default=None, ge=1900, le=2200),
    end_year: int | None = Query(default=None, ge=1900, le=2200),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("view_dashboard_map")),
):
    return compute_baseline_risk(
        db,
        years=years,
        start_year=start_year,
        end_year=end_year,
    )
