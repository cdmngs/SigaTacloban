from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt

from app.config import COOKIE_NAME, JWT_ALGORITHM, JWT_SECRET_KEY
from app.models import Barangay
from app.routers.imports import MAX_UPLOAD_BYTES
from tests.conftest import login


CSRF = {"X-Requested-With": "SigaTacloban"}
ROLES = ("admin", "prevention", "operations", "analyst")
ALERT_RULES = {
    "moderateThreshold": 40,
    "highThreshold": 60,
    "veryHighThreshold": 80,
    "channels": {"inApp": True, "email": False, "sms": False},
    "quietHours": False,
    "recipients": {
        "admin": True,
        "prevention": True,
        "operations": True,
        "analyst": False,
    },
}


def test_all_roles_obey_every_endpoint_permission_group(
    seeded_client,
    db_session_factory,
):
    with db_session_factory() as session:
        session.add(Barangay(name="Brgy. Matrix", city="Tacloban City"))
        session.commit()

    for role in ROLES:
        assert login(seeded_client, role).status_code == 200

        for path in ("/api/stats/overview?year=2025", "/api/map/risk", "/api/notifications"):
            assert seeded_client.get(path).status_code == 200

        incident_create = seeded_client.post(
            "/api/incidents",
            json={
                "incident_id": f"MATRIX-{role}",
                "incident_datetime": "2024-01-02T10:00:00",
                "fire_class": "Residential",
            },
            headers=CSRF,
        )
        assert incident_create.status_code == (
            201 if role in {"admin", "operations"} else 403
        )

        import_history = seeded_client.get("/api/imports")
        assert import_history.status_code == (
            200 if role in {"admin", "operations"} else 403
        )

        reports = seeded_client.get("/api/reports")
        assert reports.status_code == (
            200 if role in {"admin", "prevention", "analyst"} else 403
        )

        model_evaluation = seeded_client.get("/api/models/evaluation")
        assert model_evaluation.status_code == (200 if role in {"admin", "analyst"} else 403)

        ml_readiness = seeded_client.get("/api/ml/readiness")
        assert ml_readiness.status_code == (200 if role in {"admin", "analyst"} else 403)

        ml_run = seeded_client.post(
            "/api/ml/runs",
            json={"target": "severity", "mode": "exploratory"},
            headers=CSRF,
        )
        if role in {"admin", "analyst"}:
            assert ml_run.status_code == 409
            assert ml_run.json()["error"]["code"] == "ML_TARGET_DISABLED"
        else:
            assert ml_run.status_code == 403

        response_time_run = seeded_client.post(
            "/api/ml/runs",
            json={"target": "response_time", "mode": "exploratory"},
            headers=CSRF,
        )
        if role in {"admin", "analyst"}:
            assert response_time_run.status_code == 409
            assert response_time_run.json()["error"]["code"] == "ML_TARGET_DISABLED"
        else:
            assert response_time_run.status_code == 403

        ml_approve = seeded_client.post(
            "/api/ml/model-versions/999999/approve",
            headers=CSRF,
        )
        if role == "admin":
            assert ml_approve.status_code == 404
        else:
            assert ml_approve.status_code == 403

        users = seeded_client.get("/api/users")
        assert users.status_code == (200 if role == "admin" else 403)

        alert_rules = seeded_client.put(
            "/api/alerts/rules",
            json=ALERT_RULES,
            headers=CSRF,
        )
        assert alert_rules.status_code == (
            200 if role in {"admin", "prevention"} else 403
        )

        station_plan = seeded_client.post(
            "/api/coverage/stations/plan",
            json={"lat": 11.24, "lng": 125.0},
            headers=CSRF,
        )
        assert station_plan.status_code == (
            200 if role in {"admin", "prevention"} else 403
        )


def test_sql_injection_shaped_incident_search_does_not_bypass_filter(seeded_client):
    assert login(seeded_client, "admin").status_code == 200
    created = seeded_client.post(
        "/api/incidents",
        json={"incident_id": "FILTER-001", "fire_class": "Residential"},
        headers=CSRF,
    )
    assert created.status_code == 201

    injected = seeded_client.get("/api/incidents", params={"q": "' OR 1=1 --"})
    assert injected.status_code == 200
    assert injected.json()["total"] == 0
    assert seeded_client.get("/api/incidents").json()["total"] == 1


def test_upload_rejects_wrong_file_type_and_oversized_csv(seeded_client):
    assert login(seeded_client, "operations").status_code == 200

    wrong_type = seeded_client.post(
        "/api/imports/incidents",
        files={"file": ("payload.txt", b"not a CSV", "text/plain")},
        headers=CSRF,
    )
    assert wrong_type.status_code == 422
    assert wrong_type.json()["error"]["code"] == "INVALID_FILE_TYPE"

    oversized = seeded_client.post(
        "/api/imports/incidents",
        files={
            "file": (
                "oversized.csv",
                b"x" * (MAX_UPLOAD_BYTES + 1),
                "text/csv",
            )
        },
        headers=CSRF,
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_expired_session_cookie_is_rejected(seeded_client):
    expired_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    token = jwt.encode(
        {"sub": "1", "exp": int(expired_at.timestamp())},
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    response = seeded_client.get(
        "/api/incidents",
        headers={"Cookie": f"{COOKIE_NAME}={token}"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"
