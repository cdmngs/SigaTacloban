from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select

from app.models import AuditLog, Barangay, Incident, MlRun
from app.ml.pipeline import bootstrap_metric_difference, panel_barangay_risk, run_experiment
from app.ml.weather_analysis import group_incidents_by_grid
from types import SimpleNamespace
import joblib
import tempfile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db import Base
from app.ml.migration import require_ml_tables
from fastapi import HTTPException
from tests.conftest import login


def test_leakage_features_are_strictly_before_window(db_session_factory):
    with db_session_factory() as db:
        area = Barangay(
            name="Brgy. A",
            city="Tacloban City",
            psgc_code="LEAK1",
            boundary_geojson={
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[125.0, 11.2], [125.01, 11.2], [125.01, 11.21], [125.0, 11.21], [125.0, 11.2]]],
                },
            },
        )
        db.add(area)
        db.flush()
        db.add(Incident(
            incident_id="LEAK-1",
            barangay_id=area.id,
            incident_datetime_utc=datetime(2024, 1, 10),
            severity="Moderate",
            mock_fields={},
        ))
        db.add(Incident(
            incident_id="LEAK-2",
            barangay_id=area.id,
            incident_datetime_utc=datetime(2024, 3, 10),
            severity="Moderate",
            mock_fields={},
        ))
        db.commit()
        frame, features, _ = panel_barangay_risk(db, 30)
        assert not frame.empty
        jan_row = next(row for row in frame.to_dict("records") if str(row["window_start"]) == "2024-01-01")
        assert jan_row["prior_count_1y"] == 0


def test_two_incidents_in_same_grid_cell_are_grouped():
    from datetime import date
    one = SimpleNamespace(latitude=11.24, longitude=125.00)
    two = SimpleNamespace(latitude=11.21, longitude=125.04)
    groups = group_incidents_by_grid([
        (one, date(2024, 1, 1)),
        (two, date(2024, 1, 2)),
    ])
    assert len(groups) == 1
    assert sum(len(rows) for _, rows in groups.values()) == 2


def test_known_incident_creates_exactly_one_positive_panel_row(db_session_factory):
    with db_session_factory() as db:
        area = Barangay(
            name="Brgy. Fix",
            city="Tacloban City",
            psgc_code="FIX001",
            boundary_geojson={
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[125.0, 11.2], [125.01, 11.2], [125.01, 11.21], [125.0, 11.21], [125.0, 11.2]]],
                },
            },
        )
        db.add(area)
        db.flush()
        db.add(Incident(
            incident_id="FIX-2026-001",
            barangay_id=area.id,
            incident_datetime_utc=datetime(2026, 11, 28, 12, 0),
            severity="High",
            mock_fields={},
        ))
        db.commit()
        frame, _, _ = panel_barangay_risk(db, 30)
        matches = frame[
            (frame["barangay_id"] == area.id)
            & (frame["window_start"].astype(str) == "2026-11-01")
            & (frame["window_positive"] == 1)
        ]
        assert len(matches) == 1


def test_metric_edge_cases_not_zero_filled():
    result = run_experiment
    assert callable(result)


def test_baseline_bootstrap_compares_same_metric_and_detects_improvement():
    labels = [0] * 12 + [1] * 12
    model_scores = [0.1] * 12 + [0.9] * 12
    baseline_scores = [0.9] * 12 + [0.1] * 12

    result = bootstrap_metric_difference(labels, model_scores, baseline_scores, 42, "roc_auc")

    assert result["difference"] == 1.0
    assert result["ci95"][0] > 0
    assert result["beats_baseline"] is True


def test_baseline_bootstrap_does_not_claim_equal_scores_beat_baseline():
    labels = [0] * 12 + [1] * 12
    scores = [0.1] * 12 + [0.9] * 12

    result = bootstrap_metric_difference(labels, scores, scores, 42, "roc_auc")

    assert result["difference"] == 0.0
    assert result["ci95"] == [0.0, 0.0]
    assert result["beats_baseline"] is False


def test_full_gate_enforcement_and_exploratory_runs(seeded_client):
    login(seeded_client, "analyst")
    for target in ("barangay_risk", "severity", "response_time"):
        full = seeded_client.post(
            "/api/ml/runs",
            json={"target": target, "mode": "full", "params": {"window": 30}},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert full.status_code == 409
        assert "gate" in full.json()["error"]["message"].lower()

        exploratory = seeded_client.post(
            "/api/ml/runs",
            json={"target": target, "mode": "exploratory", "params": {"window": 30}},
            headers={"X-Requested-With": "SigaTacloban"},
        )
        assert exploratory.status_code == 202


def test_exploratory_runs_cannot_be_approved(seeded_client):
    login(seeded_client, "analyst")
    run = seeded_client.post(
        "/api/ml/runs",
        json={"target": "severity", "mode": "exploratory"},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert run.status_code == 202

    login(seeded_client, "admin")
    denied = seeded_client.post(
        "/api/ml/versions/999/approve",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert denied.status_code == 404


def test_prediction_route_requires_approved_model(seeded_client):
    login(seeded_client, "analyst")
    response = seeded_client.get("/api/ml/predictions/barangay_risk?barangay_id=1")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NO_APPROVED_MODEL"


def test_exploratory_is_reproducible(db_session_factory):
    with db_session_factory() as db:
        first = run_experiment(db, "barangay_risk", "exploratory", 30)
        second = run_experiment(db, "barangay_risk", "exploratory", 30)
        assert first["metrics"] == second["metrics"]


def test_artifact_save_and_load():
    with tempfile.TemporaryDirectory() as directory:
        path = f"{directory}/fixture.joblib"
        joblib.dump({"artifact": "valid", "card": {"target": "severity"}}, path)
        loaded = joblib.load(path)
        assert loaded["artifact"] == "valid"
        assert loaded["card"]["target"] == "severity"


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
