from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ml.config import RISK_FEATURE_CONFIG
from app.ml.readiness import _field_is_mock
from app.ml.training import REPORTS_ROOT, train_risk_model
from app.models import Incident


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PANEL_PATH = PROJECT_ROOT / "data" / "ml_panel_preview.csv"


def snapshot_hash(db: Session) -> str:
    records = list(
        db.scalars(
            select(Incident).order_by(
                Incident.incident_id.asc(),
            )
        ).all()
    )
    payload = "|".join(
        f"{record.incident_id}:{record.incident_datetime_utc}:"
        f"{record.barangay_id}"
        for record in records
        if record.incident_datetime_utc is not None
        and record.barangay_id is not None
        and not _field_is_mock(record, "incident_datetime_utc")
        and not _field_is_mock(record, "barangay_id")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _disabled_target_result(target: str) -> dict[str, Any]:
    if target == "severity":
        message = (
            "Severity training is disabled: severity is synthetic or "
            "researcher-derived in this dataset and is not a defensible target."
        )
    elif target == "response_time":
        message = (
            "Response-time training is disabled: response_time_min is synthetic "
            "or researcher-derived, and the previous implementation incorrectly "
            "used LogisticRegression for a numeric target."
        )
    else:
        message = f"Unsupported ML target: {target}"
    return {
        "disabled": True,
        "message": message,
        "metrics": {},
        "baseline_metrics": {},
        "beats_baseline": False,
        "feature_importance": {},
        "features_used": [],
        "features_excluded": ["cause", "response_time_min", "coordinates", "severity"],
        "row_counts": {},
    }


def run_severity(db: Session, exploratory: bool = False) -> dict[str, Any]:
    del db, exploratory
    return _disabled_target_result("severity")


def run_response_time(db: Session, exploratory: bool = False) -> dict[str, Any]:
    del db, exploratory
    return _disabled_target_result("response_time")


def run_experiment(
    db: Session,
    target: str,
    mode: str,
    window: int = 30,
    *,
    run_id: str | int | None = None,
    panel_path: Path | None = None,
    reports_root: Path = REPORTS_ROOT,
) -> dict[str, Any]:
    if target == "severity":
        return run_severity(db, mode == "exploratory")
    if target == "response_time":
        return run_response_time(db, mode == "exploratory")
    if target != "barangay_risk":
        raise ValueError(f"Unknown ML target: {target}")
    if mode not in {"full", "exploratory"}:
        raise ValueError(f"Unknown ML mode: {mode}")

    source_path = panel_path or DEFAULT_PANEL_PATH
    if not source_path.is_file():
        raise FileNotFoundError(
            f"Monthly ML panel is missing: {source_path}. "
            "Run scripts/build_ml_dataset.py first."
        )
    panel = pd.read_csv(source_path)
    result = train_risk_model(
        panel,
        run_id=run_id,
        reports_root=reports_root,
        mode=mode,
    )
    result["features_used"] = result["feature_list"]
    result["features_excluded"] = [
        "cause",
        "response_time_min",
        "latitude",
        "longitude",
        "severity",
        "all fields/labels marked in mock_fields",
    ]
    result["baseline_notes"] = {
        "baseline": "smoothed historical barangay rate, using only data known by month t"
    }
    result["training_config"] = {
        "prediction_period": "next calendar month",
        "feature_history_months": RISK_FEATURE_CONFIG["history_months"],
        "legacy_window_ignored": int(window),
    }
    return result
