from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SEED_PATH = ROOT / "data" / "barangays_seed.csv"
CITY_PATH = ROOT / "data" / "tacloban_city_boundary.geojson"


def rings_for_polygon(geometry: dict[str, Any]) -> list[list[list[list[float]]]]:
    if geometry.get("type") == "Polygon":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiPolygon":
        return geometry["coordinates"]
    raise ValueError(f"Unsupported geometry type: {geometry.get('type')!r}.")


def point_in_ring(point: tuple[float, float], ring: list[list[float]]) -> bool:
    longitude, latitude = point
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > latitude) != (y2 > latitude):
            crossing_x = (x2 - x1) * (latitude - y1) / (y2 - y1) + x1
            if longitude < crossing_x:
                inside = not inside
    return inside


def point_in_geometry(
    point: tuple[float, float], geometry: dict[str, Any]
) -> bool:
    for polygon in rings_for_polygon(geometry):
        if polygon and point_in_ring(point, polygon[0]) and not any(
            point_in_ring(point, hole) for hole in polygon[1:]
        ):
            return True
    return False


def load_seed_rows() -> list[dict[str, str]]:
    with SEED_PATH.open("r", encoding="utf-8-sig", newline="") as source:
        contents = "".join(
            line for line in source if line.strip() and not line.lstrip().startswith("#")
        )
    return list(csv.DictReader(contents.splitlines()))


def validate() -> int:
    rows = load_seed_rows()
    errors: list[str] = []
    warnings: list[str] = []
    if len(rows) != 138:
        errors.append(f"Expected 138 official barangays; found {len(rows)}.")

    names = [row.get("name", "").strip().casefold() for row in rows]
    codes = [row.get("psgc_code", "").strip() for row in rows]
    if any(not name for name in names):
        errors.append("One or more barangay names are blank.")
    if any(not code for code in codes):
        errors.append("One or more PSGC codes are blank.")
    if len(set(names)) != len(names):
        errors.append("Barangay names are not unique.")
    if len(set(codes)) != len(codes):
        errors.append("PSGC codes are not unique.")

    city_feature = json.loads(CITY_PATH.read_text(encoding="utf-8"))
    city_geometry = city_feature.get("geometry")
    if not isinstance(city_geometry, dict):
        errors.append("Tacloban city boundary GeoJSON has no geometry.")
        city_geometry = {}

    coords = [
        point
        for polygon in rings_for_polygon(city_geometry)
        for ring in polygon
        for point in ring
    ]
    west = min(point[0] for point in coords)
    east = max(point[0] for point in coords)
    south = min(point[1] for point in coords)
    north = max(point[1] for point in coords)
    outside_city: list[str] = []
    outside_own_polygon: list[str] = []

    for row in rows:
        name = row.get("name", "").strip()
        try:
            latitude = float(row["latitude"])
            longitude = float(row["longitude"])
        except (KeyError, TypeError, ValueError):
            errors.append(f"{name or row.get('psgc_code', 'Unknown')}: invalid coordinate.")
            continue
        if not (math.isfinite(latitude) and math.isfinite(longitude)):
            errors.append(f"{name}: coordinate is not finite.")
            continue
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            errors.append(f"{name}: coordinate is outside valid latitude/longitude ranges.")
            continue
        if not west <= longitude <= east or not south <= latitude <= north:
            errors.append(f"{name}: coordinate is outside the city-boundary bounding box.")
        centroid = (longitude, latitude)
        if not point_in_geometry(centroid, city_geometry):
            outside_city.append(name)

        try:
            feature = json.loads(row["boundary_geojson"])
            own_geometry = feature["geometry"]
            if not point_in_geometry(centroid, own_geometry):
                outside_own_polygon.append(name)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            errors.append(f"{name}: invalid barangay boundary GeoJSON.")

    if outside_city:
        errors.append("Centroids outside the Tacloban boundary: " + ", ".join(outside_city))
    if outside_own_polygon:
        warnings.append(
            "Centroids outside their own OSM barangay polygons: "
            + ", ".join(outside_own_polygon)
        )

    print(f"Official barangay rows: {len(rows)} (expected 138)")
    print(f"Unique names: {len(set(names))}; unique PSGC codes: {len(set(codes))}")
    print(
        "City boundary bbox: "
        f"west={west:.7f}, south={south:.7f}, east={east:.7f}, north={north:.7f}"
    )
    print(f"Centroids outside city boundary: {len(outside_city)}")
    print(f"Centroids outside own barangay polygon: {len(outside_own_polygon)}")
    for warning in warnings:
        print(f"WARNING: {warning}")
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        return 1
    print("Validation passed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(validate())
    except (OSError, ValueError, KeyError) as error:
        print(f"Barangay validation failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
