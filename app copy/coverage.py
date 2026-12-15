from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from app.config import (
    COVERAGE_MINUTE_BANDS,
    COVERAGE_SPEED_M_PER_MIN,
    COVERAGE_TARGET_MINUTES,
    TACLOBAN_LATITUDE_BOUNDS,
    TACLOBAN_LONGITUDE_BOUNDS,
)
from app.models import Barangay, Station
from app.weather_barangays import get_barangay_centroids


EARTH_RADIUS_METERS = 6_371_008.8


def haversine_distance_m(
    first_latitude: float,
    first_longitude: float,
    second_latitude: float,
    second_longitude: float,
) -> float:
    latitude_delta = math.radians(second_latitude - first_latitude)
    longitude_delta = math.radians(second_longitude - first_longitude)
    first_radians = math.radians(first_latitude)
    second_radians = math.radians(second_latitude)
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(first_radians)
        * math.cos(second_radians)
        * math.sin(longitude_delta / 2) ** 2
    )
    return 2 * EARTH_RADIUS_METERS * math.asin(min(1.0, math.sqrt(haversine)))


def estimated_response_minutes(distance_m: float) -> float:
    return distance_m / COVERAGE_SPEED_M_PER_MIN


def coverage_configuration() -> dict[str, Any]:
    return {
        "speed_m_per_min": COVERAGE_SPEED_M_PER_MIN,
        "minute_bands": list(COVERAGE_MINUTE_BANDS),
        "target_minutes": COVERAGE_TARGET_MINUTES,
        "distance_basis": "area_weighted_barangay_polygon_centroid",
        "estimate_label": "Estimated, straight-line",
    }


def calculate_coverage(
    barangays: Iterable[Barangay],
    stations: Iterable[Station],
) -> dict[str, Any]:
    areas = [
        area for area in barangays
        if area.name.strip().casefold() != "unknown"
    ]
    station_list = list(stations)
    active_stations = [
        station for station in station_list
        if station.is_operational is True
        and station.latitude is not None
        and station.longitude is not None
        and TACLOBAN_LATITUDE_BOUNDS[0] <= float(station.latitude) <= TACLOBAN_LATITUDE_BOUNDS[1]
        and TACLOBAN_LONGITUDE_BOUNDS[0] <= float(station.longitude) <= TACLOBAN_LONGITUDE_BOUNDS[1]
    ]
    configuration = coverage_configuration()

    if not active_stations:
        return {
            "available": False,
            "empty_reason": "No active stations with valid Tacloban coordinates are configured.",
            "configuration": configuration,
            "summary": {
                "total_barangays": len(areas),
                "evaluated_barangays": None,
                "covered_count": None,
                "underserved_count": None,
                "coverage_percent": None,
                "unlocated_count": None,
            },
            "items": [],
            "underserved": [],
        }

    centroids = get_barangay_centroids(areas)
    station_coordinates = [
        (
            station,
            float(station.latitude),
            float(station.longitude),
        )
        for station in active_stations
    ]
    items: list[dict[str, Any]] = []
    underserved: list[dict[str, Any]] = []
    covered_count = 0
    evaluated_count = 0
    unlocated_count = 0

    for area in areas:
        centroid = centroids.get(area.id)
        if centroid is None:
            unlocated_count += 1
            items.append({
                "barangay_id": area.id,
                "barangay": area.name,
                "center": None,
                "nearest_station": None,
                "distance_m": None,
                "estimated_response_minutes": None,
                "status": "unavailable",
            })
            continue

        latitude, longitude = centroid
        station, distance_m = min(
            (
                (candidate, haversine_distance_m(
                    latitude,
                    longitude,
                    station_latitude,
                    station_longitude,
                ))
                for candidate, station_latitude, station_longitude in station_coordinates
            ),
            key=lambda item: item[1],
        )
        minutes = estimated_response_minutes(distance_m)
        status = "covered" if minutes <= COVERAGE_TARGET_MINUTES else "underserved"
        evaluated_count += 1
        if status == "covered":
            covered_count += 1
        item = {
            "barangay_id": area.id,
            "barangay": area.name,
            "center": [latitude, longitude],
            "nearest_station": {
                "id": str(station.id),
                "name": station.name,
                "latitude": float(station.latitude),
                "longitude": float(station.longitude),
            },
            "distance_m": round(distance_m, 1),
            "estimated_response_minutes": round(minutes, 2),
            "status": status,
        }
        items.append(item)
        if status == "underserved":
            underserved.append(item)

    underserved.sort(
        key=lambda item: (
            -item["estimated_response_minutes"],
            item["barangay"].casefold(),
        )
    )
    coverage_percent = (
        round(covered_count / evaluated_count * 100, 1)
        if evaluated_count
        else None
    )
    return {
        "available": evaluated_count > 0,
        "empty_reason": None if evaluated_count else "No barangay polygon centroids are available.",
        "configuration": configuration,
        "summary": {
            "total_barangays": len(areas),
            "evaluated_barangays": evaluated_count if evaluated_count else None,
            "covered_count": covered_count if evaluated_count else None,
            "underserved_count": len(underserved) if evaluated_count else None,
            "coverage_percent": coverage_percent,
            "unlocated_count": unlocated_count,
        },
        "items": items,
        "underserved": underserved,
    }
