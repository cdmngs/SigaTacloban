from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "")
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "sqlite:///./sigatacloban_test.db",
)

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "")
JWT_ALGORITHM = "HS256"
JWT_ACCESS_TOKEN_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_MINUTES", "15"))

COOKIE_NAME = "sigatacloban_session"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}
ML_ALLOW_UNVERIFIED_PROVENANCE = os.getenv(
    "ML_ALLOW_UNVERIFIED_PROVENANCE",
    "false",
).strip().lower() in {"1", "true", "yes"}

EMAIL_ENABLED = os.getenv("EMAIL_ENABLED", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}
EMAIL_MODE = os.getenv("EMAIL_MODE", "log").strip().lower()
if EMAIL_MODE not in {"smtp", "log"}:
    raise ValueError("EMAIL_MODE must be 'smtp' or 'log'.")
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
if not 1 <= SMTP_PORT <= 65535:
    raise ValueError("SMTP_PORT must be between 1 and 65535.")
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").strip().lower() in {
    "1",
    "true",
    "yes",
}
EMAIL_FROM = os.getenv("EMAIL_FROM", "no-reply@sigatacloban.local").strip()
EMAIL_FROM_NAME = os.getenv("EMAIL_FROM_NAME", "SigaTacloban").strip()
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
EMAIL_INCLUDE_MOCK_ALERTS = os.getenv(
    "EMAIL_INCLUDE_MOCK_ALERTS",
    "false",
).strip().lower() in {"1", "true", "yes"}

CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://127.0.0.1:5501,http://localhost:5501",
    ).split(",")
    if origin.strip()
]

PERMISSIONS: dict[str, set[str]] = {
    "view_dashboard_map": {"admin", "prevention", "operations", "analyst"},
    "view_predictions": {"admin", "prevention", "operations", "analyst"},
    "manage_incidents": {"admin", "operations"},
    "generate_reports": {"admin", "prevention", "analyst"},
    "model_evaluation": {"admin", "analyst"},
    "model_approve": {"admin"},
    "manage_users": {"admin"},
    "run_what_if": {"admin", "prevention"},
    "alert_rules": {"admin", "prevention"},
    "station_planning": {"admin", "prevention"},
}

LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES = 5

TACLOBAN_LATITUDE_BOUNDS = (11.1838481, 11.3521575)
TACLOBAN_LONGITUDE_BOUNDS = (124.9000977, 125.0786439)

COVERAGE_SPEED_M_PER_MIN = 280
COVERAGE_MINUTE_BANDS = tuple(
    sorted(
        {
            int(value.strip())
            for value in os.getenv("COVERAGE_MINUTE_BANDS", "4,8,12").split(",")
            if value.strip()
        }
    )
)
COVERAGE_TARGET_MINUTES = float(os.getenv("COVERAGE_TARGET_MINUTES", "8"))
if not COVERAGE_MINUTE_BANDS or COVERAGE_MINUTE_BANDS[0] <= 0:
    raise ValueError("COVERAGE_MINUTE_BANDS must contain positive whole minutes.")
if not 0 < COVERAGE_TARGET_MINUTES <= 1440:
    raise ValueError("COVERAGE_TARGET_MINUTES must be greater than 0 and no more than 1440.")
