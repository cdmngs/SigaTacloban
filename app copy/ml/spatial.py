from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BARANGAY_SEED_PATH = PROJECT_ROOT / "data" / "barangays_seed.csv"
ADJACENCY_PATH = PROJECT_ROOT / "data" / "barangay_adjacency.csv"


def _read_seed_rows(path: Path) -> list[dict[str, str]]:
    text = path.read_text(encoding="utf-8-sig")
    text = "\n".join(
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    return list(csv.DictReader(io.StringIO(text)))


def _ring_segments(ring: Any) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    if not isinstance(ring, list) or len(ring) < 2:
        return []
    points = [
        (float(point[0]), float(point[1]))
        for point in ring
        if isinstance(point, list) and len(point) >= 2
    ]
    return list(zip(points, points[1:] + points[:1]))


def _polygon_segments(geometry: Any) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    if not isinstance(geometry, dict):
        return []
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Polygon":
        return [
            segment
            for ring in coordinates
            for segment in _ring_segments(ring)
        ]
    if geometry_type == "MultiPolygon":
        return [
            segment
            for polygon in coordinates
            for ring in polygon
            for segment in _ring_segments(ring)
        ]
    return []


def _segment_overlap_length(
    first: tuple[tuple[float, float], tuple[float, float]],
    second: tuple[tuple[float, float], tuple[float, float]],
) -> float:
    (x1, y1), (x2, y2) = first
    (x3, y3), (x4, y4) = second
    dx1, dy1 = x2 - x1, y2 - y1
    dx2, dy2 = x4 - x3, y4 - y3
    cross = dx1 * dy2 - dy1 * dx2
    if abs(cross) > 1e-12:
        return 0.0
    if abs(dx1 * (y3 - y1) - dy1 * (x3 - x1)) > 1e-12:
        return 0.0
    length1 = dx1 * dx1 + dy1 * dy1
    if length1 <= 1e-20:
        return 0.0
    projection = (
        (x3 - x1) * dx1 + (y3 - y1) * dy1
    ) / length1
    projection_end = (
        (x4 - x1) * dx1 + (y4 - y1) * dy1
    ) / length1
    low = max(0.0, min(projection, projection_end))
    high = min(1.0, max(projection, projection_end))
    if high <= low:
        return 0.0
    return float(np.hypot(dx1, dy1) * (high - low))


def _share_border(
    first: Any,
    second: Any,
) -> bool:
    first_segments = _polygon_segments(first)
    second_segments = _polygon_segments(second)
    for first_segment in first_segments:
        for second_segment in second_segments:
            if _segment_overlap_length(first_segment, second_segment) > 1e-8:
                return True
    return False


def build_barangay_adjacency(
    seed_path: Path = BARANGAY_SEED_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows = _read_seed_rows(seed_path)
    if len(rows) != 138:
        raise ValueError(f"Expected 138 barangay seed rows, found {len(rows)}.")

    barangays: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        geometry = json.loads(row["boundary_geojson"])
        barangays.append(
            {
                "barangay_id": index,
                "barangay_name": row["name"],
                "latitude": float(row["latitude"]),
                "longitude": float(row["longitude"]),
                "geometry": geometry["geometry"],
            }
        )

    adjacency: list[dict[str, Any]] = []
    fallback_ids: list[int] = []
    for barangay in barangays:
        neighbors: list[int] = []
        for candidate in barangays:
            if candidate["barangay_id"] == barangay["barangay_id"]:
                continue
            if _share_border(barangay["geometry"], candidate["geometry"]):
                neighbors.append(candidate["barangay_id"])
        source = "shared_border"
        if not neighbors:
            distances = [
                (
                    (candidate["latitude"] - barangay["latitude"]) ** 2
                    + (candidate["longitude"] - barangay["longitude"]) ** 2,
                    candidate["barangay_id"],
                )
                for candidate in barangays
                if candidate["barangay_id"] != barangay["barangay_id"]
            ]
            neighbors = [
                barangay_id
                for _, barangay_id in sorted(distances)[:3]
            ]
            source = "nearest_3_centroid"
            fallback_ids.append(barangay["barangay_id"])
        adjacency.append(
            {
                "barangay_id": barangay["barangay_id"],
                "barangay_name": barangay["barangay_name"],
                "neighbor_ids": neighbors,
                "neighbor_names": [
                    barangays[neighbor_id - 1]["barangay_name"]
                    for neighbor_id in neighbors
                ],
                "adjacency_source": source,
            }
        )

    summary = {
        "barangays": len(adjacency),
        "shared_border_barangays": len(adjacency) - len(fallback_ids),
        "nearest_3_fallback_barangays": len(fallback_ids),
        "fallback_barangay_ids": fallback_ids,
        "average_neighbors": float(
            np.mean([len(row["neighbor_ids"]) for row in adjacency])
        ),
    }
    return adjacency, summary


def save_barangay_adjacency(
    adjacency: list[dict[str, Any]],
    path: Path = ADJACENCY_PATH,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=[
                "barangay_id",
                "barangay_name",
                "neighbor_ids",
                "neighbor_names",
                "adjacency_source",
            ],
        )
        writer.writeheader()
        for row in adjacency:
            writer.writerow(
                {
                    **row,
                    "neighbor_ids": "|".join(str(value) for value in row["neighbor_ids"]),
                    "neighbor_names": "|".join(row["neighbor_names"]),
                }
            )


def load_barangay_adjacency(
    path: Path = ADJACENCY_PATH,
) -> tuple[dict[int, list[int]], dict[int, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    adjacency = {
        int(row["barangay_id"]): [
            int(value)
            for value in str(row["neighbor_ids"]).split("|")
            if value
        ]
        for row in rows
    }
    sources = {
        int(row["barangay_id"]): str(row["adjacency_source"])
        for row in rows
    }
    return adjacency, sources


def build_and_save_barangay_adjacency(
    seed_path: Path = BARANGAY_SEED_PATH,
    output_path: Path = ADJACENCY_PATH,
) -> dict[str, Any]:
    adjacency, summary = build_barangay_adjacency(seed_path)
    save_barangay_adjacency(adjacency, output_path)
    return summary
