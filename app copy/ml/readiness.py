from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import ML_ALLOW_UNVERIFIED_PROVENANCE
from app.ml.config import ML_CONFIG
from app.models import Barangay, Incident


MANILA = ZoneInfo("Asia/Manila")


def _marker_is_true(value: Any) -> bool:
    return (
        value is True
        or (isinstance(value, (int, float)) and value != 0)
        or (isinstance(value, str) and value.strip().casefold() in {"1", "true", "yes"})
    )


def _field_is_mock(record: Incident, field: str) -> bool:
    aliases = {
        "incident_datetime_utc": {"incident_datetime_utc", "incident_datetime", "date"},
        "barangay_id": {
            "barangay_id",
            "barangay",
            "barangay_unknown",
            "barangay_unresolved",
            "barangay_inferred",
        },
        "fire_class": {"fire_class"},
        "severity": {"severity"},
        "cause": {"cause"},
        "response_time_min": {"response_time_min", "response_time"},
        "coordinates": {"coordinates", "coords", "latitude", "longitude"},
        "latitude": {"coordinates", "coords", "latitude"},
        "longitude": {"coordinates", "coords", "longitude"},
    }
    relevant_markers = aliases.get(field, {field})
    value = record.mock_fields
    if isinstance(value, dict):
        return any(
            str(name).strip().casefold() in relevant_markers and _marker_is_true(marker)
            for name, marker in value.items()
        )
    if isinstance(value, list):
        return any(
            isinstance(marker, str)
            and marker.strip().casefold() in relevant_markers
            for marker in value
        )
    return False


def _mock_fields_are_nonempty(record: Incident) -> bool:
    value = record.mock_fields
    if isinstance(value, dict):
        return any(_marker_is_true(item) for item in value.values())
    if isinstance(value, list):
        return any(isinstance(item, str) and bool(item.strip()) for item in value)
    return False


def _manila_local(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MANILA)


def compute_readiness(db: Session) -> dict[str, Any]:
    records = list(db.scalars(select(Incident)).all())
    barangays = list(db.scalars(select(Barangay)).all())
    dated = [
        (record, local)
        for record in records
        if record.incident_datetime_utc is not None
        and not _field_is_mock(record, "incident_datetime_utc")
        and (local := _manila_local(record.incident_datetime_utc)) is not None
    ]

    year_counts: dict[str, int] = {}
    for _, local in dated:
        key = str(local.year)
        year_counts[key] = year_counts.get(key, 0) + 1
    year_counts = dict(sorted(year_counts.items()))

    severity_counts: dict[str, int] = {}
    raw_severity_counts: dict[str, int] = {}
    fire_class_counts: dict[str, int] = {}
    raw_fire_class_counts: dict[str, int] = {}
    for record in records:
        severity = (record.severity or "").strip() or "Unknown"
        fire_class = (record.fire_class or "").strip() or "Unknown"
        raw_severity_counts[severity] = raw_severity_counts.get(severity, 0) + 1
        raw_fire_class_counts[fire_class] = raw_fire_class_counts.get(fire_class, 0) + 1
        if record.severity and not _field_is_mock(record, "severity"):
            severity_counts[severity] = severity_counts.get(severity, 0) + 1
        if record.fire_class and not _field_is_mock(record, "fire_class"):
            fire_class_counts[fire_class] = fire_class_counts.get(fire_class, 0) + 1

    raw_field_fill_counts = {
        "incident_datetime": sum(record.incident_datetime_utc is not None for record in records),
        "coordinates": sum(record.latitude is not None and record.longitude is not None for record in records),
        "severity": sum(bool((record.severity or "").strip()) for record in records),
        "alarm_status": sum(bool((record.alarm_status or "").strip()) for record in records),
        "response_time_min": sum(record.response_time_min is not None for record in records),
        "damage_php": sum(record.damage_php is not None for record in records),
        "injured": sum(record.injured is not None for record in records),
        "fatalities": sum(record.fatalities is not None for record in records),
        "cause": sum(bool((record.cause or "").strip()) for record in records),
        "location_text": sum(bool((record.location_text or "").strip()) for record in records),
        "fire_class": sum(bool((record.fire_class or "").strip()) for record in records),
        "time_of_day": sum(record.incident_datetime_utc is not None for record in records),
    }
    field_fill_counts = {
        "incident_datetime": sum(
            record.incident_datetime_utc is not None
            and not _field_is_mock(record, "incident_datetime_utc")
            for record in records
        ),
        "coordinates": sum(
            record.latitude is not None
            and record.longitude is not None
            and not _field_is_mock(record, "coordinates")
            for record in records
        ),
        "severity": sum(
            bool((record.severity or "").strip())
            and not _field_is_mock(record, "severity")
            for record in records
        ),
        "alarm_status": sum(
            bool((record.alarm_status or "").strip())
            and not _field_is_mock(record, "alarm_status")
            for record in records
        ),
        "response_time_min": sum(
            record.response_time_min is not None
            and not _field_is_mock(record, "response_time_min")
            for record in records
        ),
        "damage_php": sum(
            record.damage_php is not None and not _field_is_mock(record, "damage_php")
            for record in records
        ),
        "injured": sum(
            record.injured is not None and not _field_is_mock(record, "injured")
            for record in records
        ),
        "fatalities": sum(
            record.fatalities is not None and not _field_is_mock(record, "fatalities")
            for record in records
        ),
        "cause": sum(
            bool((record.cause or "").strip()) and not _field_is_mock(record, "cause")
            for record in records
        ),
        "location_text": sum(
            bool((record.location_text or "").strip())
            and not _field_is_mock(record, "location_text")
            for record in records
        ),
        "fire_class": sum(
            bool((record.fire_class or "").strip())
            and not _field_is_mock(record, "fire_class")
            for record in records
        ),
        "time_of_day": sum(
            record.incident_datetime_utc is not None
            and not _field_is_mock(record, "incident_datetime_utc")
            for record in records
        ),
    }

    incident_counts_by_barangay: dict[int, int] = {}
    positive_months: set[tuple[int, int, int]] = set()
    for record, local in dated:
        if record.barangay_id is not None and not _field_is_mock(record, "barangay_id"):
            incident_counts_by_barangay[record.barangay_id] = (
                incident_counts_by_barangay.get(record.barangay_id, 0) + 1
            )
            positive_months.add((record.barangay_id, local.year, local.month))

    bins = {"0": 0, "1": 0, "2+": 0}
    for barangay in barangays:
        count = incident_counts_by_barangay.get(barangay.id, 0)
        if count == 0:
            bins["0"] += 1
        elif count == 1:
            bins["1"] += 1
        else:
            bins["2+"] += 1

    date_values = [local for _, local in dated]
    date_range = {
        "start": date_values[0].date().isoformat() if date_values else None,
        "end": date_values[-1].date().isoformat() if date_values else None,
    }
    if date_values:
        date_range = {
            "start": min(date_values).date().isoformat(),
            "end": max(date_values).date().isoformat(),
        }

    gates = ML_CONFIG["readiness_gates"]
    positive_month_count = len(positive_months)
    distinct_positive_years = len({year for _, year, _ in positive_months})
    barangay_gate = gates["barangay_risk"]
    positive_month_gate = barangay_gate["positive_barangay_months"]
    barangay_passed = (
        positive_month_count >= positive_month_gate
        and distinct_positive_years >= barangay_gate["distinct_years"]
    )

    severity_gate = gates["severity"]["rows_per_modelled_class"]
    modelled_severities = [
        severity
        for severity in ("low", "moderate", "high")
        if severity_counts.get(severity, 0) > 0
        or severity_counts.get(severity.title(), 0) > 0
    ]
    severity_current = {
        severity: severity_counts.get(severity, 0) or severity_counts.get(severity.title(), 0)
        for severity in ("low", "moderate", "high")
    }
    severity_passed = all(severity_current[key] >= severity_gate for key in severity_current)

    non_mock_rows = sum(
        record.response_time_min is not None
        and not _field_is_mock(record, "response_time_min")
        for record in records
    )
    response_gate = gates["response_time"]["non_mock_rows"]

    weather_count = sum(
        record.incident_datetime_utc is not None
        and record.latitude is not None
        and record.longitude is not None
        and not _field_is_mock(record, "incident_datetime_utc")
        and not _field_is_mock(record, "coordinates")
        for record in records
    )
    weather_gate = gates["weather_analysis"]["incidents_with_coordinates_and_dates"]

    mock_marked_rows = sum(_mock_fields_are_nonempty(record) for record in records)
    mock_status_unverified = bool(records) and mock_marked_rows == 0
    excluded_features = {
        field
        for field in ("cause", "response_time_min", "coordinates", "severity")
        if any(_field_is_mock(record, field) for record in records)
    }
    if not ML_ALLOW_UNVERIFIED_PROVENANCE:
        excluded_features.update(("cause", "response_time_min", "coordinates"))

    return {
        "row_count": len(records),
        "date_range": date_range,
        "rows_per_year": year_counts,
        "rows_per_severity": severity_counts,
        "raw_rows_per_severity": raw_severity_counts,
        "rows_per_fire_class": fire_class_counts,
        "raw_rows_per_fire_class": raw_fire_class_counts,
        "field_fill_counts": field_fill_counts,
        "raw_field_fill_counts": raw_field_fill_counts,
        "barangay_incident_bins": bins,
        "targets": {
            "barangay_risk": {
                "gate": {
                    "positive_barangay_months": positive_month_gate,
                    "positive_barangay_period_events": positive_month_gate,
                    "distinct_years": barangay_gate["distinct_years"],
                },
                "current": {
                    "positive_barangay_months": positive_month_count,
                    "positive_barangay_period_events": positive_month_count,
                    "distinct_years": distinct_positive_years,
                },
                "passed": barangay_passed,
                "reason": (
                    f"{positive_month_count} of {positive_month_gate} positive barangay-months needed; "
                    f"{distinct_positive_years} of {barangay_gate['distinct_years']} distinct years needed"
                    if not barangay_passed
                    else "Readiness gate passed"
                ),
            },
            "severity": {
                "gate": {"rows_per_modelled_class": severity_gate},
                "current": severity_current,
                "passed": severity_passed,
                "reason": (
                    "; ".join(
                        f"{key}: {severity_current[key]} of {severity_gate} rows"
                        for key in severity_current
                        if severity_current[key] < severity_gate
                    ) or "Readiness gate passed"
                ),
            },
            "response_time": {
                "gate": {"non_mock_rows": response_gate},
                "current": {"non_mock_rows": non_mock_rows},
                "passed": non_mock_rows >= response_gate,
                "reason": (
                    f"{non_mock_rows} of {response_gate} non-mock rows needed"
                    if non_mock_rows < response_gate
                    else "Readiness gate passed"
                ),
            },
            "weather_analysis": {
                "gate": {"incidents_with_coordinates_and_dates": weather_gate},
                "current": {"incidents_with_coordinates_and_dates": weather_count},
                "passed": weather_count >= weather_gate,
                "reason": (
                    f"{weather_count} of {weather_gate} incidents with coordinates and dates needed"
                    if weather_count < weather_gate
                    else "Readiness gate passed"
                ),
            },
        },
        "provenance": {
            "rows_with_nonempty_mock_fields": mock_marked_rows,
            "mock_status_unverified": mock_status_unverified,
            "allow_unverified_provenance": ML_ALLOW_UNVERIFIED_PROVENANCE,
            "excluded_training_features": sorted(excluded_features),
            "warning": (
                "mock_status_unverified: limitations.md says cause, response time and coordinates are mock, "
                "but mock_fields is empty for all rows"
                if mock_status_unverified
                else None
            ),
        },
    }
