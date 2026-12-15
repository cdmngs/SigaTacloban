from __future__ import annotations

import pandas as pd
import pytest

from app.ml.features import (
    engineer_improvement_features,
    engineer_risk_features,
)
from app.ml.improvement import (
    _calibrated_model,
    run_improvement_round,
)
from app.ml.training import chronological_split, train_risk_model


WEATHER_FIELDS = (
    "rainfall_total_mm",
    "mean_temperature_max_c",
    "mean_humidity_pct",
    "maximum_wind_kmh",
    "rainy_days",
)


def make_panel(barangays: int = 3) -> pd.DataFrame:
    rows = []
    for month_index, month in enumerate(pd.date_range("2016-01-01", "2025-12-01", freq="MS")):
        for barangay_id in range(1, barangays + 1):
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


def test_features_are_one_month_ahead_and_future_incidents_do_not_change_past_features():
    panel = make_panel()
    before, feature_names, _ = engineer_risk_features(panel)
    first = before.iloc[0]
    assert first["feature_month"] == pd.Timestamp("2016-12-01")
    assert first["target_month"] == pd.Timestamp("2017-01-01")

    changed = panel.copy()
    future = (
        (changed["barangay_id"] == 1)
        & (changed["year"] == 2025)
        & (changed["month"] == 1)
    )
    changed.loc[future, ["incident_count", "target"]] = [1, 1]
    after, _, _ = engineer_risk_features(changed)

    before_rows = before[before["feature_month"] <= pd.Timestamp("2024-12-01")]
    after_rows = after[after["feature_month"] <= pd.Timestamp("2024-12-01")]
    pd.testing.assert_frame_equal(
        before_rows[feature_names].reset_index(drop=True),
        after_rows[feature_names].reset_index(drop=True),
    )


def test_climatology_and_smoothing_priors_are_training_only():
    panel = make_panel()
    features, _, config = engineer_risk_features(panel)
    splits = chronological_split(features)
    expected_training_rate = float(splits["train"]["target"].mean())
    assert config["training_citywide_positive_rate"] == pytest.approx(
        expected_training_rate
    )

    changed = panel.copy()
    later = changed["year"] >= 2023
    changed.loc[later, "target"] = 1 - changed.loc[later, "target"].astype(int)
    changed.loc[later, "incident_count"] = changed.loc[later, "target"].astype(int)
    changed.loc[later, list(WEATHER_FIELDS)] = 9999
    changed_features, _, changed_config = engineer_risk_features(changed)
    assert changed_config["training_citywide_positive_rate"] == pytest.approx(
        expected_training_rate
    )

    test_row = features[
        (features["barangay_id"] == 1)
        & (features["target_month"] == pd.Timestamp("2024-01-01"))
    ].iloc[0]
    changed_row = changed_features[
        (changed_features["barangay_id"] == 1)
        & (changed_features["target_month"] == pd.Timestamp("2024-01-01"))
    ].iloc[0]
    climate_column = "target_month_climatology_mean_temperature_max_c"
    assert test_row[climate_column] == pytest.approx(changed_row[climate_column])
    assert test_row["smoothed_historical_rate"] != changed_row["smoothed_historical_rate"]


def test_risk_features_reject_provenance_fields():
    panel = make_panel()
    with pytest.raises(ValueError, match="severity"):
        engineer_risk_features(panel.assign(severity="synthetic"))
    with pytest.raises(ValueError, match="mock_fields"):
        engineer_risk_features(panel.assign(mock_fields=[{"severity": True}] * len(panel)))


def test_chronological_split_boundaries_and_sizes():
    features, _, _ = engineer_risk_features(make_panel())
    splits = chronological_split(features)
    assert (
        splits["train"]["target_month"].min(),
        splits["train"]["target_month"].max(),
        len(splits["train"]),
    ) == (pd.Timestamp("2017-01-01"), pd.Timestamp("2022-12-01"), 216)
    assert (
        splits["validation"]["target_month"].min(),
        splits["validation"]["target_month"].max(),
        len(splits["validation"]),
    ) == (pd.Timestamp("2023-01-01"), pd.Timestamp("2023-12-01"), 36)
    assert (
        splits["test"]["target_month"].min(),
        splits["test"]["target_month"].max(),
        len(splits["test"]),
    ) == (pd.Timestamp("2024-01-01"), pd.Timestamp("2025-12-01"), 72)


def test_saved_fitted_pipeline_loads_and_returns_probabilities(tmp_path):
    result = train_risk_model(
        make_panel(),
        run_id="artifact-test",
        reports_root=tmp_path / "reports" / "ml",
    )
    report_dir = tmp_path / "reports" / "ml" / "artifact-test"
    for filename in (
        "metrics_comparison.csv",
        "feature_importance.csv",
        "pr_curves.png",
        "calibration.png",
        "feature_importance.png",
        "model_card.md",
    ):
        assert (report_dir / filename).is_file()
    artifact_path = report_dir / "artifacts"
    stored = __import__("joblib").load(
        artifact_path / f"{result['best_model']}.joblib"
    )
    features, names, _ = engineer_risk_features(make_panel())
    test_rows = chronological_split(features)["test"]
    probabilities = stored["pipeline"].predict_proba(test_rows[names])[:, 1]
    assert stored["feature_list"] == names
    assert ((probabilities >= 0) & (probabilities <= 1)).all()


def test_neighbor_features_never_use_data_after_feature_month():
    panel = make_panel()
    adjacency = {1: [2], 2: [1, 3], 3: [2]}
    before, feature_names, _ = engineer_improvement_features(
        panel,
        adjacency=adjacency,
        training_end="2022-12",
        feature_set="A",
    )
    changed = panel.copy()
    future = (
        (changed["barangay_id"] == 1)
        & (changed["year"] == 2025)
        & (changed["month"] == 1)
    )
    changed.loc[future, ["incident_count", "target"]] = [1, 1]
    after, _, _ = engineer_improvement_features(
        changed,
        adjacency=adjacency,
        training_end="2022-12",
        feature_set="A",
    )
    neighbor_columns = [
        "neighbor_incident_count_last_3m",
        "neighbor_incident_count_last_12m",
        "neighbor_smoothed_historical_rate",
    ]
    before_rows = before[
        before["feature_month"] <= pd.Timestamp("2024-12-01")
    ]
    after_rows = after[
        after["feature_month"] <= pd.Timestamp("2024-12-01")
    ]
    pd.testing.assert_frame_equal(
        before_rows[neighbor_columns].reset_index(drop=True),
        after_rows[neighbor_columns].reset_index(drop=True),
    )
    assert set(neighbor_columns).issubset(feature_names)


def test_each_cv_fold_statistics_use_only_that_fold_training_data():
    panel = make_panel()
    adjacency = {1: [2], 2: [1, 3], 3: [2]}
    for fold_year in range(2019, 2024):
        training_end = f"{fold_year - 1}-12"
        features, feature_names, config = engineer_improvement_features(
            panel,
            adjacency=adjacency,
            training_end=training_end,
            feature_set="B",
        )
        changed = panel.copy()
        validation = (
            (changed["year"] == fold_year)
            & (changed["month"] <= 12)
        )
        changed.loc[validation, ["incident_count", "target"]] = [1, 1]
        changed.loc[validation, ["rainfall_total_mm"]] = 9999
        changed_features, _, changed_config = engineer_improvement_features(
            changed,
            adjacency=adjacency,
            training_end=training_end,
            feature_set="B",
        )
        assert config["training_citywide_positive_rate"] == pytest.approx(
            changed_config["training_citywide_positive_rate"]
        )
        training_mask = features["target_month"] <= pd.Period(
            training_end,
            freq="M",
        ).to_timestamp()
        changed_training_mask = changed_features[
            "target_month"
        ] <= pd.Period(training_end, freq="M").to_timestamp()
        pd.testing.assert_frame_equal(
            features.loc[training_mask, feature_names].reset_index(drop=True),
            changed_features.loc[
                changed_training_mask,
                feature_names,
            ].reset_index(drop=True),
        )


def test_calibrated_probabilities_are_within_unit_interval():
    panel = make_panel()
    adjacency = {1: [2], 2: [1, 3], 3: [2]}
    features, feature_names, _ = engineer_improvement_features(
        panel,
        adjacency=adjacency,
        training_end="2022-12",
        feature_set="B",
    )
    train = features[features["target_month"] <= pd.Timestamp("2022-12-01")]
    validation = features[
        features["target_month"].between(
            pd.Timestamp("2023-01-01"),
            pd.Timestamp("2023-12-01"),
        )
    ]
    params = {"C": 1.0, "class_weight": "balanced"}
    calibrated = _calibrated_model(
        "logistic_regression",
        params,
        "sigmoid",
    )
    calibrated.fit(
        train[feature_names],
        train["target"].to_numpy(dtype=int),
    )
    probabilities = calibrated.predict_proba(validation[feature_names])[:, 1]
    assert ((probabilities >= 0) & (probabilities <= 1)).all()


def test_test_set_is_not_accessed_before_final_evaluation(monkeypatch, tmp_path):
    from app.ml import improvement

    panel = make_panel()
    calls: list[tuple[str, int]] = []

    def fake_cv(cv_panel, adjacency):
        del adjacency
        calls.append(("cv", int(cv_panel["year"].max())))
        return (
            pd.DataFrame(),
            pd.DataFrame(),
            {
                "model": "logistic_regression",
                "feature_set": "B",
                "selected_params": {},
                "calibration_method": "sigmoid",
                "class_weight": "none",
            },
        )

    def fake_final(full_panel, adjacency, cv_summary, selected, output_dir, reports_root):
        del adjacency, cv_summary, selected, reports_root
        calls.append(("final", int(full_panel["year"].max())))
        return {"run_id": output_dir.name}

    monkeypatch.setattr(improvement, "_run_cv", fake_cv)
    monkeypatch.setattr(improvement, "_final_evaluation", fake_final)
    run_improvement_round(
        panel,
        {1: [2], 2: [1, 3], 3: [2]},
        run_id="test-access",
        reports_root=tmp_path,
    )
    assert calls == [("cv", 2023), ("final", 2025)]
