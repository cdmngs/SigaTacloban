from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.ml.migration import require_ml_tables
from app.ml.routes import serialize_model_version
from app.ml.pipeline import run_experiment
from app.ml.readiness import compute_readiness
from app.ml.weather_analysis import group_incidents_by_grid
from app.models import Barangay, Incident, MlModelVersion, MlRun
from tests.conftest import login


def test_two_incidents_in_same_grid_cell_are_grouped():
    from datetime import date

    one = SimpleNamespace(latitude=11.24, longitude=125.00)
    two = SimpleNamespace(latitude=11.21, longitude=125.04)
    groups = group_incidents_by_grid(
        [
            (one, date(2024, 1, 1)),
            (two, date(2024, 1, 2)),
        ]
    )
    assert len(groups) == 1
    assert sum(len(rows) for _, rows in groups.values()) == 2


def test_readiness_counts_positive_barangay_months_and_excludes_mock_fields(
    db_session_factory,
):
    with db_session_factory() as db:
        area = Barangay(name="Brgy. Readiness", city="Tacloban City")
        db.add(area)
        db.flush()
        db.add_all(
            [
                Incident(
                    incident_id="READINESS-1",
                    barangay_id=area.id,
                    incident_datetime_utc=datetime(2024, 1, 10, 12),
                    severity="High",
                    response_time_min=8,
                    latitude=11.2,
                    longitude=125.0,
                    mock_fields={
                        "severity": True,
                        "response_time_min": True,
                        "coordinates": True,
                    },
                ),
                Incident(
                    incident_id="READINESS-2",
                    barangay_id=area.id,
                    incident_datetime_utc=datetime(2024, 1, 20, 12),
                    mock_fields={},
                ),
                Incident(
                    incident_id="READINESS-3",
                    barangay_id=area.id,
                    incident_datetime_utc=datetime(2024, 2, 1, 12),
                    mock_fields={},
                ),
                Incident(
                    incident_id="READINESS-4",
                    barangay_id=area.id,
                    incident_datetime_utc=datetime(2025, 2, 1, 12),
                    severity="Low",
                    response_time_min=6,
                    latitude=11.2,
                    longitude=125.0,
                    mock_fields={"cause": True},
                ),
                Incident(
                    incident_id="READINESS-UNKNOWN",
                    barangay_id=None,
                    incident_datetime_utc=datetime(2025, 2, 2, 12),
                    mock_fields={"barangay_unknown": True},
                ),
            ]
        )
        db.commit()
        readiness = compute_readiness(db)

    risk = readiness["targets"]["barangay_risk"]
    assert risk["current"]["positive_barangay_months"] == 3
    assert risk["current"]["positive_barangay_period_events"] == 3
    assert risk["current"]["distinct_years"] == 2
    assert readiness["rows_per_severity"] == {"Low": 1}
    assert readiness["raw_rows_per_severity"]["High"] == 1
    assert readiness["targets"]["response_time"]["current"]["non_mock_rows"] == 1
    assert readiness["targets"]["weather_analysis"]["current"][
        "incidents_with_coordinates_and_dates"
    ] == 1
    assert readiness["field_fill_counts"]["coordinates"] == 1
    assert readiness["raw_field_fill_counts"]["coordinates"] == 2


def test_legacy_targets_are_disabled_with_provenance_explanations():
    for target, reason in (
        ("severity", "synthetic"),
        ("response_time", "LogisticRegression"),
    ):
        result = run_experiment(None, target, "exploratory")
        assert result["disabled"] is True
        assert reason in result["message"]


def test_disabled_targets_are_rejected_by_run_api(seeded_client):
    login(seeded_client, "analyst")
    for target in ("severity", "response_time"):
        response = seeded_client.post(
            "/api/ml/runs",
            json={"target": target, "mode": "exploratory"},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "ML_TARGET_DISABLED"


def test_prediction_route_requires_approved_model(seeded_client):
    login(seeded_client, "analyst")
    response = seeded_client.get(
        "/api/ml/predictions/barangay_risk?barangay_id=1"
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NO_APPROVED_MODEL"


def test_prediction_endpoint_role_permissions(seeded_client):
    from tests.conftest import login

    logged_out = seeded_client.get("/api/ml/predictions/barangay_risk")
    assert logged_out.status_code == 401
    for role in ("admin", "prevention", "operations", "analyst"):
        login(seeded_client, role)
        response = seeded_client.get("/api/ml/predictions/barangay_risk")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NO_APPROVED_MODEL"


def test_improvement_version_approval_requires_acknowledgment(
    seeded_client,
    db_session_factory,
):
    with db_session_factory() as db:
        run = MlRun(
            target="barangay_risk",
            mode="full",
            status="completed",
            created_by_user_id=1,
            created_at_utc=datetime(2026, 12, 10, 16, 10, 34),
        )
        db.add(run)
        db.flush()
        version = MlModelVersion(
            run_id=run.id,
            version_label="barangay-risk-improvement-test",
            artifact_path="reports/ml/13/artifacts/random_forest.joblib",
            status="draft",
            model_card={
                "target": "barangay_risk",
                "mode": "full",
                "evaluation_date": "2026-12-10T16:10:34",
                "beats_baseline": False,
            },
        )
        db.add(version)
        db.commit()
        version_id = version.id

    login(seeded_client, "admin")
    rejected = seeded_client.post(
        f"/api/ml/versions/{version_id}/approve",
        json={"acknowledge_not_beating_baseline": False},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "ML_APPROVAL_NOT_ALLOWED"
    assert "does not outperform" in rejected.json()["error"]["message"]

    approved = seeded_client.post(
        f"/api/ml/versions/{version_id}/approve",
        json={"acknowledge_not_beating_baseline": True},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["target"] == "barangay_risk"
    assert approved.json()["mode"] == "full"
    assert approved.json()["created_at"] == "2026-12-10T16:10:34"


def test_legacy_barangay_risk_api_run_is_disabled(seeded_client):
    login(seeded_client, "analyst")
    response = seeded_client.post(
        "/api/ml/runs",
        json={
            "target": "barangay_risk",
            "mode": "exploratory",
            "params": {"window": 90, "random_seed": 42},
        },
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ML_LEGACY_RUN_DISABLED"


def test_serialize_improvement_version_includes_report_data(
    db_session_factory,
):
    with db_session_factory() as db:
        run = MlRun(
            target="barangay_risk",
            mode="full",
            status="completed",
            created_by_user_id=1,
            created_at_utc=datetime(2026, 12, 10, 16, 10, 34),
            metrics=[{"model": "random_forest", "pr_auc": 0.02}],
            baseline_metrics={"model": "baseline", "pr_auc": 0.03},
        )
        db.add(run)
        db.flush()
        version = MlModelVersion(
            run_id=run.id,
            version_label="improvement-test",
            status="approved",
            model_card={
                "target": "barangay_risk",
                "mode": "full",
                "feature_list": ["smoothed_historical_rate"],
                "report_directory": str(
                    Path(__file__).resolve().parents[1] / "reports" / "ml" / "13"
                ),
            },
        )
        db.add(version)
        db.flush()
        payload = serialize_model_version(version, run)
        assert payload["target"] == "barangay_risk"
        assert payload["mode"] == "full"
        assert payload["run_created_at"] == "2026-12-10T16:10:34"
        assert payload["run_metrics"][0]["model"] == "random_forest"
        assert payload["metrics_table"]
        assert payload["cv_summary"]
        assert payload["model_card_sections"]["limitations"]


def test_missing_ml_tables_raise_migration_error():
    engine = create_engine("sqlite://")
    factory = sessionmaker(bind=engine)
    with factory() as db:
        try:
            require_ml_tables(db)
            raise AssertionError("Missing migration check did not raise")
        except HTTPException as error:
            assert error.status_code == 503
            assert error.detail["error"]["code"] == "ML_TABLES_NOT_MIGRATED"
            assert "run scripts/migrate.py" in error.detail["error"]["message"]
    engine.dispose()
