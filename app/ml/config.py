from __future__ import annotations

ML_CONFIG = {
    "readiness_gates": {
        "barangay_risk": {
            "positive_barangay_period_events": 30,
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
