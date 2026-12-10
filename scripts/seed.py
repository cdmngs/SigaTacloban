from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.exc import SQLAlchemyError
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

ACCOUNT_SEEDS = (
    ("Cale", "admin@bfp.gov.ph", "admin"),
    ("Josh Lewis", "prevention@bfp.gov.ph", "prevention"),
    ("John Earth", "operations@bfp.gov.ph", "operations"),
    ("Benedict Josef", "analyst@bfp.gov.ph", "analyst"),
)


def database_url() -> str:
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and set it.")
    return value


def seed_csv_path() -> Path:
    configured = Path(os.getenv("BARANGAY_SEED_CSV", "data/barangays_seed.csv"))
    return configured if configured.is_absolute() else ROOT / configured


def normalized_header(value: str) -> str:
    return "".join(character for character in value.strip().lower() if character.isalnum())


def first_column(headers: dict[str, str], candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        key = normalized_header(candidate)
        if key in headers:
            return headers[key]
    return None


def load_barangays(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(
            f"Barangay seed CSV not found: {path}. Provide data/barangays_seed.csv "
            "or set BARANGAY_SEED_CSV."
        )

    with path.open("r", encoding="utf-8-sig", newline="") as source:
        contents = "".join(
            line for line in source if line.strip() and not line.lstrip().startswith("#")
        )
        reader = csv.DictReader(io.StringIO(contents))
        if not reader.fieldnames:
            raise ValueError(f"{path} has no CSV header.")
        headers = {normalized_header(name): name for name in reader.fieldnames if name}
        name_column = first_column(headers, ("barangay_name", "name", "barangay"))
        code_column = first_column(headers, ("psgc_code", "barangay_code", "code", "barangay_id"))
        city_column = first_column(headers, ("city", "municipality", "city_name"))
        latitude_column = first_column(headers, ("latitude", "lat"))
        longitude_column = first_column(headers, ("longitude", "lon", "lng"))
        geometry_column = first_column(headers, ("boundary_geojson", "geometry"))
        if not all((name_column, code_column, city_column, latitude_column, longitude_column, geometry_column)):
            raise ValueError(
                f"{path} must contain PSGC code, name, city, latitude, longitude, "
                "and boundary_geojson columns."
            )

        barangays: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        seen_codes: set[str] = set()
        for line_number, row in enumerate(reader, start=2):
            name = str(row.get(name_column) or "").strip()
            if not name:
                raise ValueError(f"{path}:{line_number}: barangay name is blank.")
            code = str(row.get(code_column) or "").strip() if code_column else ""
            city = str(row.get(city_column) or "").strip() if city_column else ""
            latitude = str(row.get(latitude_column) or "").strip() if latitude_column else ""
            longitude = str(row.get(longitude_column) or "").strip() if longitude_column else ""
            geometry_text = str(row.get(geometry_column) or "").strip() if geometry_column else ""
            if not code or not latitude or not longitude or not geometry_text:
                raise ValueError(f"{path}:{line_number}: PSGC code or spatial data is blank.")
            try:
                geometry = json.loads(geometry_text)
                float(latitude)
                float(longitude)
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                raise ValueError(f"{path}:{line_number}: invalid coordinate or GeoJSON.") from error
            if not isinstance(geometry, dict) or geometry.get("type") != "Feature":
                raise ValueError(f"{path}:{line_number}: boundary_geojson must be a GeoJSON Feature.")
            name_key = (name.casefold(), (city or "Tacloban City").casefold())
            if name_key in seen_names:
                raise ValueError(f"{path}:{line_number}: duplicate barangay name {name!r}.")
            if code and code in seen_codes:
                raise ValueError(f"{path}:{line_number}: duplicate barangay code {code!r}.")
            seen_names.add(name_key)
            if code:
                seen_codes.add(code)
            barangays.append(
                {
                    "psgc_code": code or None,
                    "name": name,
                    "city": city or "Tacloban City",
                    "boundary_geojson": geometry,
                }
            )

    if len(barangays) != 138:
        raise ValueError(f"{path} must contain exactly 138 official barangays; got {len(barangays)}.")
    return barangays


def make_seed_users() -> list[dict[str, str]]:
    from app.security import hash_password

    password = os.getenv("SEED_USER_PASSWORD", "")
    if len(password) < 12:
        raise RuntimeError("SEED_USER_PASSWORD must be set to at least 12 characters.")

    return [
        {
            "full_name": full_name,
            "email": email,
            "role": role,
            "password_hash": hash_password(password),
        }
        for full_name, email, role in ACCOUNT_SEEDS
    ]


def upsert_barangays(connection, barangays: list[dict[str, Any]]) -> None:
    from app.models import Barangay

    statement = mysql_insert(Barangay).values(barangays)
    connection.execute(
        statement.on_duplicate_key_update(
            psgc_code=statement.inserted.psgc_code,
            name=statement.inserted.name,
            city=statement.inserted.city,
            boundary_geojson=statement.inserted.boundary_geojson,
        )
    )


def upsert_users(connection, users: list[dict[str, str]]) -> None:
    connection.execute(
        text(
            """
            INSERT INTO users
                (full_name, email, role, password_hash, is_active)
            VALUES
                (:full_name, :email, :role, :password_hash, 1)
            ON DUPLICATE KEY UPDATE
                full_name = VALUES(full_name),
                role = VALUES(role),
                password_hash = VALUES(password_hash),
                is_active = 1,
                updated_at_utc = UTC_TIMESTAMP(6)
            """
        ),
        users,
    )


def seed(force: bool, barangays_only: bool) -> None:
    barangays = load_barangays(seed_csv_path())
    users = [] if barangays_only else make_seed_users()
    engine = create_engine(database_url(), pool_pre_ping=True)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("SET time_zone = '+00:00'")
            if users:
                existing_users = connection.execute(
                    text("SELECT COUNT(*) FROM users")
                ).scalar_one()
                if existing_users and not force:
                    raise RuntimeError(
                        f"Refusing to seed: users already contains {existing_users} row(s). "
                        "Pass --force to upsert the four managed accounts."
                    )
                upsert_users(connection, users)
            upsert_barangays(connection, barangays)
    finally:
        engine.dispose()

    seeded = "barangays only" if barangays_only else "managed users and barangays"
    print(f"Seeded {len(barangays)} official barangays ({seeded}).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed initial SigaTacloban users and barangays.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow reseeding when users exist; managed-account passwords will be replaced.",
    )
    parser.add_argument(
        "--barangays-only",
        action="store_true",
        help="Update the 138 PSGC barangays without touching user accounts.",
    )
    args = parser.parse_args()
    try:
        seed(force=args.force, barangays_only=args.barangays_only)
    except (OSError, ValueError, RuntimeError, SQLAlchemyError) as error:
        print(f"Seed failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
