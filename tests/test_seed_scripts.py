from __future__ import annotations

from pathlib import Path

from app.security import verify_password
from scripts.seed import ACCOUNT_SEEDS, load_barangays, make_seed_users


ROOT = Path(__file__).resolve().parents[1]


def test_barangay_seed_loads_all_official_geojson_rows():
    rows = load_barangays(ROOT / "data" / "barangays_seed.csv")

    assert len(rows) == 138
    assert len({row["psgc_code"] for row in rows}) == 138
    assert len({row["name"].casefold() for row in rows}) == 138
    assert all(row["boundary_geojson"]["type"] == "Feature" for row in rows)


def test_managed_user_seed_hashes_password_separately(monkeypatch):
    password = "Private-Seed-Test-Value-123"
    monkeypatch.setenv("SEED_USER_PASSWORD", password)

    users = make_seed_users()
    hashes = [user["password_hash"] for user in users]

    assert len(users) == len(ACCOUNT_SEEDS) == 4
    assert len(set(hashes)) == 4
    assert all(password_hash.startswith("$argon2id$") for password_hash in hashes)
    assert all(verify_password(password_hash, password) for password_hash in hashes)


def test_managed_user_seed_requires_password_environment(monkeypatch):
    monkeypatch.delenv("SEED_USER_PASSWORD", raising=False)

    try:
        make_seed_users()
    except RuntimeError as error:
        assert "SEED_USER_PASSWORD" in str(error)
    else:
        raise AssertionError("Missing seed password must stop user seeding.")
