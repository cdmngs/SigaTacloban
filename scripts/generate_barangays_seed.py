from __future__ import annotations

import csv
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PSGC_URL = "https://psgc.gitlab.io/api/cities/083747000/barangays/"
CITY_RELATION_ID = 5154028
CITY_AREA_ID = 3600000000 + CITY_RELATION_ID
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)


def fetch_json(url: str, data: bytes | None = None) -> Any:
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Accept": "application/json",
            "User-Agent": "SigaTacloban barangay reference-data updater",
        },
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.load(response)


def fetch_overpass() -> list[dict[str, Any]]:
    query = (
        "[out:json][timeout:120];"
        f"area({CITY_AREA_ID})->.city;"
        "("
        f"relation({CITY_RELATION_ID});"
        'relation["boundary"="administrative"]["admin_level"="10"](area.city);'
        ");out geom;"
    )
    body = urllib.parse.urlencode({"data": query}).encode()
    errors = []
    for attempt in range(3):
        for endpoint in OVERPASS_URLS:
            try:
                data = fetch_json(endpoint, body)
                relations = [
                    item
                    for item in data.get("elements", [])
                    if item.get("type") == "relation"
                ]
                if len(relations) != 139:
                    raise ValueError(
                        f"Expected city relation plus 138 barangay relations; got {len(relations)}."
                    )
                return relations
            except (OSError, ValueError, json.JSONDecodeError) as error:
                errors.append(f"{endpoint}: {error}")
        time.sleep(2 ** attempt)
    raise RuntimeError("Unable to retrieve OSM boundaries: " + "; ".join(errors))


def normalize_name(value: str) -> str:
    value = value.casefold().strip()
    value = re.sub(r"^(?:barangays?|bgys?\.?|brgy\.?)\s*", "", value)
    value = re.sub(r"[\s.,]+", " ", value)
    return value.strip()


def number_key(value: str) -> str | None:
    match = re.match(
        r"^\s*(?:(?:barangay|brgy\.?)\s*)?(\d+)\s*-?\s*([a-z])?(?=\s|$|[,])",
        value,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    return match.group(1) + (match.group(2) or "").upper()


def old_name_aliases(value: str) -> list[str]:
    parts = re.split(r"\s*(?:&|,|/|\band\b)\s*", value, flags=re.IGNORECASE)
    aliases = []
    for part in parts:
        normalized = normalize_name(part)
        normalized = re.sub(r"^(?:san|santa|santo|sta|sto)\s+", "", normalized)
        if normalized:
            aliases.append(normalized)
    return aliases


def relation_names(relation: dict[str, Any]) -> set[str]:
    tags = relation.get("tags", {})
    return {
        normalize_name(str(value))
        for key, value in tags.items()
        if key in {"name", "old_name", "alt_name", "name:en", "name:tl", "official_name"}
        and value
    }


def match_relation(
    official: dict[str, Any],
    relations: list[dict[str, Any]],
    used_ids: set[int],
) -> dict[str, Any]:
    name = str(official["name"])
    old_name = str(official.get("oldName") or "")
    official_name = normalize_name(name)
    official_number = number_key(name)
    exact_aliases = set(old_name_aliases(old_name))
    alias_numbers = {
        key for key in (number_key(alias) for alias in exact_aliases) if key
    }
    candidates: list[tuple[int, dict[str, Any]]] = []
    for relation in relations:
        if relation["id"] in used_ids:
            continue
        tags = relation.get("tags", {})
        aliases = relation_names(relation)
        score = 99
        if official_name in aliases:
            score = 0
        elif official_number and number_key(str(tags.get("name", ""))) == official_number:
            score = 0
        elif not official_number and number_key(str(tags.get("name", ""))) in alias_numbers:
            score = 2
        else:
            cleaned_aliases = {
                re.sub(r"^(?:san|santa|santo|sta|sto)\s+", "", alias)
                for alias in aliases
            }
            if cleaned_aliases & exact_aliases:
                score = 1
            elif any(
                len(alias) >= 7
                and SequenceMatcher(None, alias, candidate).ratio() >= 0.90
                for alias in exact_aliases
                for candidate in cleaned_aliases
            ):
                score = 3
        if score < 99:
            candidates.append((score, relation))

    if not candidates:
        raise ValueError(
            f"No unique OSM boundary match for PSGC {official['code']} {name!r} ({old_name!r})."
        )
    best_score = min(score for score, _relation in candidates)
    best = [relation for score, relation in candidates if score == best_score]
    if len(best) != 1:
        names = [relation.get("tags", {}).get("name", "") for relation in best]
        raise ValueError(
            f"Ambiguous OSM boundary match for PSGC {official['code']} {name!r}: {names!r}."
        )
    return best[0]


def join_rings(relation: dict[str, Any], role: str) -> list[list[list[float]]]:
    segments = []
    for member in relation.get("members", []):
        if member.get("role") != role:
            continue
        points = [
            [float(point["lon"]), float(point["lat"])]
            for point in member.get("geometry", [])
            if "lon" in point and "lat" in point
        ]
        if len(points) >= 2:
            segments.append(points)

    rings: list[list[list[float]]] = []
    while segments:
        chain = segments.pop(0)
        while chain[0] != chain[-1]:
            connection = None
            for index, segment in enumerate(segments):
                if segment[0] == chain[-1]:
                    connection = (index, segment, False)
                    break
                if segment[-1] == chain[-1]:
                    connection = (index, segment, True)
                    break
            if connection is None:
                raise ValueError(
                    f"Open {role} ring in OSM relation {relation['id']}."
                )
            index, segment, reverse = connection
            segments.pop(index)
            if reverse:
                segment.reverse()
            chain.extend(segment[1:])
        if len(chain) < 4:
            raise ValueError(f"Invalid {role} ring in OSM relation {relation['id']}.")
        rings.append(chain)
    return rings


def point_in_ring(point: tuple[float, float], ring: list[list[float]]) -> bool:
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
    return inside


def ring_centroid(ring: list[list[float]]) -> tuple[float, float, float]:
    twice_area = 0.0
    centroid_x = 0.0
    centroid_y = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        cross = x1 * y2 - x2 * y1
        twice_area += cross
        centroid_x += (x1 + x2) * cross
        centroid_y += (y1 + y2) * cross
    if abs(twice_area) < 1e-18:
        raise ValueError("OSM polygon contains a zero-area ring.")
    return abs(twice_area / 2), centroid_x / (3 * twice_area), centroid_y / (3 * twice_area)


def polygon_geometry(relation: dict[str, Any]) -> tuple[dict[str, Any], tuple[float, float]]:
    outers = join_rings(relation, "outer")
    inners = join_rings(relation, "inner")
    if not outers:
        raise ValueError(f"OSM relation {relation['id']} has no outer polygon.")

    polygons = [[ring] for ring in outers]
    for inner in inners:
        inner_point = (inner[0][0], inner[0][1])
        containers = [
            polygon
            for polygon in polygons
            if point_in_ring(inner_point, polygon[0])
        ]
        if len(containers) != 1:
            raise ValueError(
                f"Cannot assign an inner ring in OSM relation {relation['id']}."
            )
        containers[0].append(inner)

    total_area = 0.0
    x_total = 0.0
    y_total = 0.0
    for polygon in polygons:
        for ring_index, ring in enumerate(polygon):
            area, x, y = ring_centroid(ring)
            weight = area if ring_index == 0 else -area
            total_area += weight
            x_total += weight * x
            y_total += weight * y
    if total_area <= 0:
        raise ValueError(f"OSM relation {relation['id']} has no positive area.")

    if len(polygons) == 1:
        geometry = {"type": "Polygon", "coordinates": polygons[0]}
    else:
        geometry = {"type": "MultiPolygon", "coordinates": polygons}
    return geometry, (x_total / total_area, y_total / total_area)


def database_name(psgc_name: str) -> str:
    key = number_key(psgc_name)
    if key:
        number, suffix = re.match(r"(\d+)([A-Z]?)", key).groups()
        return f"Brgy. {number}{suffix}"
    return psgc_name.strip()


def make_city_feature(relation: dict[str, Any]) -> dict[str, Any]:
    geometry, _centroid = polygon_geometry(relation)
    return {
        "type": "Feature",
        "properties": {
            "source": "OpenStreetMap",
            "relation_id": relation["id"],
            "retrieved_at": date.today().isoformat(),
        },
        "geometry": geometry,
    }


def generate() -> int:
    official = fetch_json(PSGC_URL)
    if len(official) != 138:
        raise ValueError(f"Expected 138 PSGC records; received {len(official)}.")

    relations = fetch_overpass()
    city_relation = next(
        (relation for relation in relations if relation["id"] == CITY_RELATION_ID),
        None,
    )
    barangay_relations = [
        relation for relation in relations if relation["id"] != CITY_RELATION_ID
    ]
    if city_relation is None or len(barangay_relations) != 138:
        raise ValueError("The Tacloban boundary or 138 barangay boundaries are missing.")

    used_relation_ids: set[int] = set()
    rows = []
    for item in official:
        relation = match_relation(item, barangay_relations, used_relation_ids)
        used_relation_ids.add(relation["id"])
        geometry, (longitude, latitude) = polygon_geometry(relation)
        psgc_name = str(item["name"]).strip()
        name = database_name(psgc_name)
        feature = {
            "type": "Feature",
            "properties": {
                "source": "OpenStreetMap",
                "relation_id": relation["id"],
                "source_name": relation.get("tags", {}).get("name"),
                "retrieved_at": date.today().isoformat(),
                "centroid": {"latitude": latitude, "longitude": longitude},
            },
            "geometry": geometry,
        }
        rows.append(
            {
                "psgc_code": item["code"],
                "psgc_name": psgc_name,
                "name": name,
                "city": "Tacloban City",
                "latitude": f"{latitude:.8f}",
                "longitude": f"{longitude:.8f}",
                "osm_relation_id": relation["id"],
                "osm_name": relation.get("tags", {}).get("name", ""),
                "boundary_geojson": json.dumps(
                    feature, ensure_ascii=False, separators=(",", ":")
                ),
            }
        )
    if len(used_relation_ids) != 138:
        raise ValueError("A boundary relation was reused or left unmatched.")
    if len({row["psgc_code"] for row in rows}) != 138:
        raise ValueError("PSGC codes are not unique.")
    if len({row["name"].casefold() for row in rows}) != 138:
        raise ValueError("Normalized database names are not unique.")

    retrieved = date.today().isoformat()
    seed_path = ROOT / "data" / "barangays_seed.csv"
    city_path = ROOT / "data" / "tacloban_city_boundary.geojson"
    with seed_path.open("w", encoding="utf-8", newline="") as output:
        output.write(
            f"# PSGC names/codes: {PSGC_URL} (PSA PSGC mirror), retrieved {retrieved}.\n"
        )
        output.write(
            f"# Boundaries: OpenStreetMap admin_level=10 relations via Overpass, retrieved {retrieved}; "
            "city boundary relation 5154028; © OpenStreetMap contributors, ODbL.\n"
        )
        writer = csv.DictWriter(
            output,
            fieldnames=(
                "psgc_code",
                "psgc_name",
                "name",
                "city",
                "latitude",
                "longitude",
                "osm_relation_id",
                "osm_name",
                "boundary_geojson",
            ),
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)

    city_path.write_text(
        json.dumps(make_city_feature(city_relation), ensure_ascii=False, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(rows)} official barangays to {seed_path}.")
    print(f"Wrote Tacloban city boundary to {city_path}.")
    print(f"Source retrieval date: {retrieved}.")
    for row in rows:
        if row["name"] != row["psgc_name"] and not number_key(row["psgc_name"]):
            print(f"Named PSGC entry: {row['psgc_code']} {row['psgc_name']} <- {row['osm_name']}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(generate())
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Barangay source generation failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
