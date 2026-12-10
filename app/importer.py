from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


try:
    MANILA = ZoneInfo("Asia/Manila")
except ZoneInfoNotFoundError:
    MANILA = timezone.utc

REQUIRED_HEADERS = ("incident_id", "date", "time")


def _normalized_header(value: str) -> str:
    return "".join(character for character in value.strip().lower() if character.isalnum())


def _header_map(fieldnames: Iterable[str]) -> dict[str, str]:
    return {
        _normalized_header(str(field)): str(field)
        for field in fieldnames
        if field is not None
    }


def _value(row: Mapping[str, Any], headers: Mapping[str, str], *names: str) -> str:
    for name in names:
        column = headers.get(_normalized_header(name))
        if column is not None:
            value = row.get(column)
            if value is not None:
                text = str(value).strip()
                if text:
                    return text
    return ""


def _decimal(value: str, field: str, row_number: int, errors: list[dict[str, Any]]) -> Decimal | None:
    if not value:
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        errors.append(
            {
                "row": row_number,
                "code": "INVALID_NUMBER",
                "message": f"{field} must be a number.",
                "field": field,
                "value": value,
            }
        )
        return None
    if parsed < 0:
        errors.append(
            {
                "row": row_number,
                "code": "NEGATIVE_NUMBER",
                "message": f"{field} cannot be negative.",
                "field": field,
                "value": value,
            }
        )
        return None
    return parsed


def _integer(value: str, field: str, row_number: int, errors: list[dict[str, Any]]) -> int | None:
    if not value:
        return None
    try:
        parsed = int(value)
    except ValueError:
        errors.append(
            {
                "row": row_number,
                "code": "INVALID_INTEGER",
                "message": f"{field} must be a whole number.",
                "field": field,
                "value": value,
            }
        )
        return None
    if parsed < 0:
        errors.append(
            {
                "row": row_number,
                "code": "NEGATIVE_NUMBER",
                "message": f"{field} cannot be negative.",
                "field": field,
                "value": value,
            }
        )
        return None
    return parsed


def parse_csv(
    source: str | bytes | Path | io.TextIOBase,
    barangay_lookup: Mapping[str, int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (valid_records, row_errors)."""
    if isinstance(source, bytes):
        text = source.decode("utf-8-sig")
    elif isinstance(source, Path):
        text = source.read_text(encoding="utf-8-sig")
    elif isinstance(source, str):
        path = Path(source)
        text = path.read_text(encoding="utf-8-sig") if path.is_file() else source
    elif hasattr(source, "read"):
        text = source.read()
        if isinstance(text, bytes):
            text = text.decode("utf-8-sig")
    else:
        raise TypeError("source must be CSV text, bytes, a path, or a text stream")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], [{"row": 1, "code": "INVALID_CSV", "message": "CSV header is missing.", "field": None, "value": None}]

    headers = _header_map(reader.fieldnames)
    missing = [name for name in REQUIRED_HEADERS if _normalized_header(name) not in headers]
    if missing:
        return [], [
            {
                "row": 1,
                "code": "MISSING_COLUMNS",
                "message": f"Missing required columns: {', '.join(missing)}.",
                "field": None,
                "value": None,
            }
        ]

    lookup = {
        str(key).strip().casefold(): int(value)
        for key, value in (barangay_lookup or {}).items()
    }
    valid: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for row_number, row in enumerate(reader, start=2):
        row_errors: list[dict[str, Any]] = []
        incident_code = _value(row, headers, "incident_id", "incident_code")
        date_value = _value(row, headers, "date")
        time_value = _value(row, headers, "time")
        if not incident_code:
            row_errors.append({"row": row_number, "code": "MISSING_VALUE", "message": "incident_id is required.", "field": "incident_id", "value": None})
        if not date_value:
            row_errors.append({"row": row_number, "code": "MISSING_VALUE", "message": "date is required.", "field": "date", "value": None})

        incident_datetime = None
        if date_value:
            try:
                combined = f"{date_value} {time_value or '00:00'}"
                local_value = datetime.strptime(combined, "%Y-%m-%d %H:%M").replace(tzinfo=MANILA)
                if local_value > datetime.now(MANILA):
                    row_errors.append({"row": row_number, "code": "FUTURE_DATE", "message": "Incident date cannot be in the future.", "field": "date", "value": date_value})
                incident_datetime = local_value.astimezone(timezone.utc).replace(tzinfo=None)
            except ValueError:
                row_errors.append({"row": row_number, "code": "INVALID_DATE", "message": "Date/time must use YYYY-MM-DD and HH:MM.", "field": "date", "value": f"{date_value} {time_value}".strip()})

        barangay_name = _value(row, headers, "barangay", "barangay_name")
        barangay_id = lookup.get(barangay_name.casefold()) if barangay_name else None
        if barangay_name and barangay_id is None:
            row_errors.append({"row": row_number, "code": "UNKNOWN_BARANGAY", "message": "Barangay was not found in the database.", "field": "barangay", "value": barangay_name})

        latitude = _decimal(_value(row, headers, "latitude", "lat"), "latitude", row_number, row_errors)
        longitude = _decimal(_value(row, headers, "longitude", "lng", "lon"), "longitude", row_number, row_errors)
        if (latitude is None) != (longitude is None):
            row_errors.append({"row": row_number, "code": "INCOMPLETE_LOCATION", "message": "latitude and longitude must be given together.", "field": "coordinates", "value": None})
        if latitude is not None and not (Decimal("11.10") <= latitude <= Decimal("11.35")):
            row_errors.append({"row": row_number, "code": "INVALID_LOCATION", "message": "Latitude is outside the Tacloban bounding box.", "field": "latitude", "value": str(latitude)})
        if longitude is not None and not (Decimal("124.90") <= longitude <= Decimal("125.10")):
            row_errors.append({"row": row_number, "code": "INVALID_LOCATION", "message": "Longitude is outside the Tacloban bounding box.", "field": "longitude", "value": str(longitude)})

        response_time = _decimal(_value(row, headers, "response_time_min", "response_minutes"), "response_time_min", row_number, row_errors)
        injured = _integer(_value(row, headers, "injured"), "injured", row_number, row_errors)
        fatalities = _integer(_value(row, headers, "fatalities"), "fatalities", row_number, row_errors)
        damage = _decimal(_value(row, headers, "damage_php", "damage"), "damage_php", row_number, row_errors)

        mock_fields: dict[str, bool] = {}
        mock_flags = {
            "cause": "cause_is_mock",
            "response_time_min": "response_is_mock",
            "coordinates": "coords_are_mock",
        }
        for field, flag in mock_flags.items():
            value = _value(row, headers, flag)
            mock_fields[field] = value in {"1", "true", "yes"}
        mock_flags_extra = _value(row, headers, "mock_fields")
        if mock_flags_extra:
            for field in (item.strip() for item in mock_flags_extra.split(",")):
                if field:
                    mock_fields[field] = True

        record = {
            "incident_id": incident_code,
            "incident_datetime_utc": incident_datetime,
            "barangay_id": barangay_id,
            "location_text": _value(row, headers, "location_text", "location") or None,
            "fire_class": _value(row, headers, "fire_class", "class") or None,
            "severity": _value(row, headers, "severity") or None,
            "alarm_status": _value(row, headers, "alarm_status", "alarm") or None,
            "cause": _value(row, headers, "cause") or None,
            "response_time_min": response_time,
            "latitude": latitude,
            "longitude": longitude,
            "injured": injured,
            "fatalities": fatalities,
            "damage_php": damage,
            "notes": _value(row, headers, "notes") or None,
            "mock_fields": mock_fields,
        }
        if row_errors:
            errors.extend(row_errors)
        else:
            valid.append(record)

    return valid, errors
