from __future__ import annotations

from datetime import datetime

import joblib
import pandas as pd
import pytest
from sqlalchemy.exc import IntegrityError

from app.ml.features import engineer_improvement_features
from app.ml.inference import (
    build_feature_rows,
    load_approved_artifact,
    predict_for_feature_month,
)
from app.models import MlModelVersion, MlPrediction, MlRun


def make_panel() -> pd.DataFrame:
    rows = []
    for month_index, month in enumerate(
        pd.date_range("2016-01-01", "2025-12-01", freq="MS")
    ):
        for barangay_id in range(1, 4):
            incident_count = int((month_index + barangay_id * 7) % 11 == 0)
            rows.append(
                {
                    "barangay_id": barangay_id,
                    "year": month.year,
                    "month": month.month,
                    "incident_count": incident_count,
                    "target": incident_count,
                    "rainfall_total_mm": float(month.month + month.year - 2015),
                    "mean_temperature_max_c": float(28 + month.month / 10),
                    "mean_humidity_pct": float(70 + month.month),
                    "maximum_wind_kmh": float(10 + month.month),
                    "rainy_days": float(month.month % 7),
                }
            )
    return pd.DataFrame(rows)


class DummyPipeline:
    def predict_proba(self, frame):
        values = frame["smoothed_historical_rate"].to_numpy(dtype=float)
        return pd.DataFrame({"zero": 1 - values, "one": values}).to_numpy()


def make_artifact(tmp_path) -> dict:
    panel = make_panel()
    adjacency = {1: [2], 2: [1, 3], 3: [2]}
    _, feature_names, config = engineer_improvement_features(
        panel,
        adjacency=adjacency,
        training_end="2023-12",
        feature_set="A",
    )
    artifact = {
        "pipeline": DummyPipeline(),
        "feature_list": feature_names,
        "feature_engineering_config": config,
        "feature_set": "A",
        "adjacency": adjacency,
    }
    path = tmp_path / "model.joblib"
    joblib.dump(artifact, path)
    return artifact


def test_inference_features_exactly_match_training_feature_code(tmp_path):
    panel = make_panel()
    adjacency = {1: [2], 2: [1, 3], 3: [2]}
    artifact = make_artifact(tmp_path)
    selected, feature_names, _ = build_feature_rows(
        panel,
        artifact=artifact,
        adjacency=adjacency,
        feature_month="2025-11",
    )
    exact, exact_names, _ = engineer_improvement_features(
        panel,
        adjacency=adjacency,
        training_end="2023-12",
        feature_set="A",
    )
    exact = exact[exact["feature_month"] == pd.Timestamp("2025-11-01")]
    pd.testing.assert_frame_equal(
        selected[feature_names].reset_index(drop=True),
        exact[exact_names].reset_index(drop=True),
    )


def test_prediction_does_not_use_data_after_feature_month(tmp_path):
    panel = make_panel()
    artifact = make_artifact(tmp_path)
    adjacency = artifact["adjacency"]
    before = predict_for_feature_month(
        panel,
        artifact=artifact,
        adjacency=adjacency,
        feature_month="2024-12",
    )
    changed = panel.copy()
    future = (
        (changed["year"] == 2025)
        & (changed["month"] == 1)
        & (changed["barangay_id"] == 1)
    )
    changed.loc[future, ["incident_count", "target"]] = [1, 1]
    after = predict_for_feature_month(
        changed,
        artifact=artifact,
        adjacency=adjacency,
        feature_month="2024-12",
    )
    assert before == after


def test_load_approved_artifact_only_uses_approved_version(
    db_session_factory,
    tmp_path,
):
    artifact = make_artifact(tmp_path)
    path = tmp_path / "approved.joblib"
    joblib.dump(artifact, path)
    with db_session_factory() as db:
        run = MlRun(
            target="barangay_risk",
            mode="full",
            status="completed",
            created_by_user_id=1,
        )
        db.add(run)
        db.flush()
        db.add(
            MlModelVersion(
                run_id=run.id,
                version_label="draft",
                artifact_path=str(path),
                status="draft",
            )
        )
        db.commit()
        assert load_approved_artifact(db) is None


def test_approved_improvement_version_is_found_by_prediction_generator(
    db_session_factory,
    tmp_path,
):
    artifact = make_artifact(tmp_path)
    path = tmp_path / "approved-improvement.joblib"
    joblib.dump(artifact, path)
    with db_session_factory() as db:
        run = MlRun(
            target="barangay_risk",
            mode="full",
            status="completed",
            created_by_user_id=1,
        )
        db.add(run)
        db.flush()
        version = MlModelVersion(
            run_id=run.id,
            version_label="barangay-risk-improvement-test",
            artifact_path=str(path),
            status="approved",
            model_card={
                "target": "barangay_risk",
                "mode": "full",
                "beats_baseline": False,
            },
        )
        db.add(version)
        db.commit()
        loaded_version, loaded_artifact = load_approved_artifact(db)
        assert loaded_version.id == version.id
        assert loaded_artifact["feature_set"] == "A"


def test_ml_prediction_unique_constraint(db_session_factory):
    with db_session_factory() as db:
        db.add(
            MlPrediction(
                model_version_id=1,
                feature_month=datetime(2025, 11, 1),
                target_month=datetime(2025, 12, 1),
                barangay_id=1,
                probability=0.01,
                rank=1,
                tier="High",
                baseline_rate=0.01,
                feature_snapshot={},
            )
        )
        db.commit()
        db.add(
            MlPrediction(
                model_version_id=1,
                feature_month=datetime(2025, 11, 1),
                target_month=datetime(2025, 12, 1),
                barangay_id=1,
                probability=0.02,
                rank=2,
                tier="High",
                baseline_rate=0.02,
                feature_snapshot={},
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
