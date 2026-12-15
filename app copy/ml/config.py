from __future__ import annotations

TACLOBAN_CITY_CENTER = (11.2433, 125.0039)
# Fixed city-center point for Tacloban City; weather must not use incident-derived coordinates.

RISK_FEATURE_CONFIG = {
    "history_months": 12,
    "smoothing_alpha_months": 12.0,
    "rolling_incident_windows": (1, 3, 6, 12),
    "max_months_since_incident": 120,
    "random_state": 42,
    "train_target_start": "2017-01",
    "train_target_end": "2022-12",
    "validation_target_start": "2023-01",
    "validation_target_end": "2023-12",
    "test_target_start": "2024-01",
    "test_target_end": "2025-12",
    "climatology_training_years": (2017, 2018, 2019, 2020, 2021, 2022),
}

RISK_MODEL_GRIDS = {
    "logistic_regression": {
        "C": (0.1, 1.0, 10.0),
    },
    "random_forest": {
        "max_depth": (4, None),
        "min_samples_leaf": (2, 10),
    },
    "hist_gradient_boosting": {
        "learning_rate": (0.05, 0.1),
        "max_leaf_nodes": (7, 15),
    },
}

ML_CONFIG = {
    "readiness_gates": {
        "barangay_risk": {
            "positive_barangay_months": 30,
            "distinct_years": 3,
        },
        "severity": {
            "rows_per_modelled_class": 10,
        },
        "response_time": {
            "non_mock_rows": 30,
        },
        "weather_analysis": {
            "incidents_with_coordinates_and_dates": 10,
        },
    },
    "split_settings": {
        "train_fraction": 0.70,
        "validation_fraction": 0.15,
        "test_fraction": 0.15,
    },
    "random_seed": 42,
    "model_storage_directory": "model_artifacts",
    "metric_thresholds": {
        "minimum_accuracy": 0.70,
        "minimum_f1": 0.60,
        "maximum_response_mae": 15.0,
    },
    "approved_model_stale_days": 90,
    "archive_grid_precision": 0.1,
}
