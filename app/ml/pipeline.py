from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    balanced_accuracy_score,
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import LeaveOneOut, TimeSeriesSplit
from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import RandomForestRegressor

from app.config import ML_ALLOW_UNVERIFIED_PROVENANCE
from app.ml.config import ML_CONFIG
from app.ml.readiness import compute_readiness
from app.models import Barangay, Incident


MANILA = ZoneInfo("Asia/Manila")
SEVERITY_MAP = {"low": 0.25, "moderate": 0.50, "high": 0.75, "very high": 1.0, "veryhigh": 1.0}


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def local_date(value: datetime | None):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MANILA).date()


def local_datetime(value: datetime | None):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MANILA)


def snapshot_hash(db: Session) -> str:
    records = list(db.scalars(select(Incident)).all())
    payload = "|".join(
        f"{record.incident_id}:{record.incident_datetime_utc}:{record.barangay_id}:{record.severity}:{record.response_time_min}"
        for record in sorted(records, key=lambda item: item.incident_id)
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def polygon_area(boundary: Any) -> float | None:
    if isinstance(boundary, str):
        try:
            boundary = json.loads(boundary)
        except json.JSONDecodeError:
            return None
    if not isinstance(boundary, dict):
        return None
    if boundary.get("type") == "Feature":
        boundary = boundary.get("geometry")
    if not isinstance(boundary, dict):
        return None
    coordinates = boundary.get("coordinates")
    geometry = boundary.get("type")
    if geometry == "Polygon":
        polygons = [coordinates]
    elif geometry == "MultiPolygon":
        polygons = coordinates if isinstance(coordinates, list) else []
    else:
        return None

    total = 0.0
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon or not isinstance(polygon[0], list):
            continue
        ring = polygon[0]
        area = 0.0
        for index, point in enumerate(ring):
            next_point = ring[(index + 1) % len(ring)]
            area += float(point[0]) * float(next_point[1]) - float(next_point[0]) * float(point[1])
        total += abs(area) / 2.0
    return total if total > 0 else None


def bootstrap_metric_difference(
    y_true: list[int] | np.ndarray,
    model_scores: list[float] | np.ndarray,
    baseline_scores: list[float] | np.ndarray,
    seed: int,
    metric: str,
) -> dict[str, Any]:
    y_true = np.asarray(y_true, dtype=int)
    model_scores = np.asarray(model_scores, dtype=float)
    baseline_scores = np.asarray(baseline_scores, dtype=float)
    if y_true.size == 0 or y_true.size != model_scores.size or y_true.size != baseline_scores.size:
        reason = "not computable: no paired test scores"
        return {"metric": metric, "ci95": [reason, reason], "beats_baseline": False, "flag": reason}
    classes = np.unique(y_true)
    if len(classes) != 2:
        reason = "not computable: test data lacks both classes"
        return {"metric": metric, "ci95": [reason, reason], "beats_baseline": False, "flag": reason}

    metric_function = {
        "roc_auc": roc_auc_score,
        "average_precision": average_precision_score,
    }.get(metric)
    if metric_function is None:
        reason = f"not computable: unsupported metric '{metric}'"
        return {"metric": metric, "ci95": [reason, reason], "beats_baseline": False, "flag": reason}

    rng = np.random.default_rng(seed)
    differences = []
    for _ in range(5000):
        indexes = np.concatenate([
            rng.choice(np.flatnonzero(y_true == label), size=int(np.sum(y_true == label)), replace=True)
            for label in classes
        ])
        model_metric = metric_function(y_true[indexes], model_scores[indexes])
        baseline_metric = metric_function(y_true[indexes], baseline_scores[indexes])
        differences.append(float(model_metric - baseline_metric))
    lower, upper = np.quantile(differences, [0.025, 0.975])
    ci_excludes_zero = lower > 0
    return {
        "ci95": [float(lower), float(upper)],
        "metric": metric,
        "difference": float(metric_function(y_true, model_scores) - metric_function(y_true, baseline_scores)),
        "beats_baseline": bool(ci_excludes_zero),
        "flag": "beats baseline" if ci_excludes_zero else "no better than baseline",
    }


def panel_barangay_risk(db: Session, window: int) -> tuple[pd.DataFrame, list[str], dict[str, float]]:
    records = list(db.scalars(select(Incident)).all())
    barangays = list(db.scalars(
        select(Barangay)
        .where(Barangay.boundary_geojson.is_not(None))
        .order_by(Barangay.name.asc())
    ).all())
    dated = [(record, local_date(record.incident_datetime_utc)) for record in records]
    dated = [(record, day) for record, day in dated if day is not None]
    if not dated:
        return pd.DataFrame(), ["window_positive"], {}

    earliest = min(day for _, day in dated)
    latest = max(day for _, day in dated)
    starts = []
    cursor = earliest.replace(day=1)
    while cursor <= latest:
        starts.append(cursor)
        if cursor.month == 12:
            cursor = cursor.replace(year=cursor.year + 1, month=1)
        else:
            cursor = cursor.replace(month=cursor.month + 1)

    rows = []
    for barangay in barangays:
        area = polygon_area(barangay.boundary_geojson)
        for start in starts:
            prior = [(record, day) for record, day in dated if day < start and record.barangay_id == barangay.id]
            future = [(record, day) for record, day in dated if start <= day < start + timedelta(days=window) and record.barangay_id == barangay.id]
            prior_one = sum(day >= start - timedelta(days=365) for _, day in prior)
            prior_three = sum(day >= start - timedelta(days=365 * 3) for _, day in prior)
            prior_five = sum(day >= start - timedelta(days=365 * 5) for _, day in prior)
            weighted = []
            for record, day in prior:
                severity = str(record.severity or "").strip().lower().replace("_", " ").replace("-", " ")
                severity_weight = SEVERITY_MAP.get(severity, 0.5)
                age_years = max(0, (start.year - day.year))
                weighted.append(severity_weight * (0.70 ** age_years))
            days_since = (start - max(day for _, day in prior)).days if prior else 3650
            rows.append({
                "barangay_id": barangay.id,
                "window_start": start,
                "prior_count_1y": prior_one,
                "prior_count_3y": prior_three,
                "prior_count_5y": prior_five,
                "severity_weighted_count": sum(weighted),
                "days_since_last": days_since,
                "barangay_area": area if area is not None else 0.0,
                "month": start.month,
                "window_positive": int(bool(future)),
                "historical_index_baseline": sum(weighted),
            })
    frame = pd.DataFrame(rows)
    return frame, ["prior_count_1y", "prior_count_3y", "prior_count_5y", "severity_weighted_count", "days_since_last", "barangay_area", "month"], {"historical_index": "severity-weighted prior count proxy; not recomputed risk formula"}


def metric_or_none(value: Any) -> Any:
    return value if value is not None and not (isinstance(value, float) and math.isnan(value)) else "not computable"


def run_barangay_risk(db: Session, window: int, exploratory: bool) -> dict[str, Any]:
    frame, features, baselines = panel_barangay_risk(db, window)
    if frame.empty or frame["window_positive"].nunique() < 2:
        return {
            "metrics": {
                "roc_auc": "not computable: test or panel has fewer than two classes",
                "average_precision": "not computable: test or panel has fewer than two classes",
                "brier_score": "not computable: test or panel has fewer than two classes",
                "top_5_percent_precision": "not computable: no computable test rows",
                "top_5_percent_recall": "not computable: no computable test rows",
            },
            "baseline_metrics": {},
            "beats_baseline": False,
            "feature_importance": {},
            "features_used": features,
            "features_excluded": ["cause", "response_time_min", "coordinates"] if not ML_ALLOW_UNVERIFIED_PROVENANCE else [],
            "baseline_notes": baselines,
            "row_counts": {"rows": len(frame), "positive": int(frame["window_positive"].sum()) if not frame.empty else 0},
        }

    frame = frame.sort_values("window_start")
    unique_dates = sorted(frame["window_start"].unique())
    test_start = unique_dates[max(1, int(len(unique_dates) * 0.8))]
    train = frame[frame["window_start"] < test_start]
    test = frame[frame["window_start"] >= test_start]
    if test.empty or test["window_positive"].nunique() < 2:
        return {
            "metrics": {"roc_auc": "not computable: test lacks both classes", "average_precision": "not computable: test lacks both classes", "brier_score": "not computable: test lacks both classes", "top_5_percent_precision": "not computable", "top_5_percent_recall": "not computable"},
            "baseline_metrics": {},
            "beats_baseline": False,
            "feature_importance": {},
            "features_used": features,
            "row_counts": {"rows": len(frame), "train": len(train), "test": len(test), "positive": int(test["window_positive"].sum())},
        }

    X_train = train[features].fillna(0).to_numpy()
    y_train = train["window_positive"].to_numpy()
    X_test = test[features].fillna(0).to_numpy()
    y_test = test["window_positive"].to_numpy()
    model = LogisticRegression(random_state=ML_CONFIG["random_seed"], max_iter=1000, class_weight="balanced")
    model.fit(X_train, y_train)
    scores = model.predict_proba(X_test)[:, 1]
    baseline_scores = test["historical_index_baseline"].to_numpy()
    prior_count_scores = test["prior_count_5y"].to_numpy()

    metrics = {
        "roc_auc": float(roc_auc_score(y_test, scores)),
        "average_precision": float(average_precision_score(y_test, scores)),
        "brier_score": float(brier_score_loss(y_test, scores)),
        "test_positive_rate": float(y_test.mean()),
    }
    top_count = max(1, math.ceil(len(scores) * 0.05))
    top = np.argsort(scores)[-top_count:]
    metrics["top_5_percent_precision"] = float(y_test[top].mean())
    metrics["top_5_percent_recall"] = float(y_test[top].sum() / y_test.sum()) if y_test.sum() else "not computable: no positive test rows"

    baseline_metrics = {
        "historical_index": {
            "roc_auc": float(roc_auc_score(y_test, baseline_scores)),
            "average_precision": float(average_precision_score(y_test, baseline_scores)),
            "brier_score": "not computable: historical index is not a probability",
        },
        "prior_incident_count": {
            "roc_auc": float(roc_auc_score(y_test, prior_count_scores)),
            "average_precision": float(average_precision_score(y_test, prior_count_scores)),
            "brier_score": "not computable: raw count is not a probability",
        },
    }
    bootstrap = {
        "primary_metric": "roc_auc",
        "comparisons": {
            "historical_index": bootstrap_metric_difference(
                y_test, scores, baseline_scores, ML_CONFIG["random_seed"], "roc_auc"
            ),
            "prior_incident_count": bootstrap_metric_difference(
                y_test, scores, prior_count_scores, ML_CONFIG["random_seed"], "roc_auc"
            ),
        },
    }
    bootstrap["beats_baseline"] = all(
        comparison["beats_baseline"] for comparison in bootstrap["comparisons"].values()
    )
    bootstrap["flag"] = "beats baseline" if bootstrap["beats_baseline"] else "no better than baseline"
    return {
        "metrics": metrics,
        "baseline_metrics": baseline_metrics,
        "beats_baseline": bootstrap["beats_baseline"],
        "beats_baseline_detail": bootstrap,
        "feature_importance": {},
        "features_used": features,
        "features_excluded": ["cause", "response_time_min", "coordinates"] if not ML_ALLOW_UNVERIFIED_PROVENANCE else [],
        "row_counts": {"rows": len(frame), "train": len(train), "test": len(test), "positive": int(y_test.sum())},
    }


def run_severity(db: Session, exploratory: bool) -> dict[str, Any]:
    records = [
        record for record in db.scalars(select(Incident)).all()
        if record.severity and record.incident_datetime_utc
    ]
    frame = pd.DataFrame([
        {
            "severity": str(record.severity).strip().lower().replace("_", " ").replace("-", " "),
            "fire_class": record.fire_class or "Unknown",
            "hour": local_datetime(record.incident_datetime_utc).hour,
            "month": local_datetime(record.incident_datetime_utc).month,
            "alarm_status": record.alarm_status or "Unknown",
            "barangay_id": record.barangay_id,
        }
        for record in records
    ])
    frame["hour"] = pd.Series([
        local_datetime(record.incident_datetime_utc).hour
        for record in records
    ])
    counts = frame["severity"].value_counts()
    classes = sorted(count for count in counts.index if counts[count] >= ML_CONFIG["readiness_gates"]["severity"]["rows_per_modelled_class"])
    if len(classes) < 2:
        return {
            "metrics": {"balanced_accuracy": "not computable: fewer than two eligible classes", "macro_f1": "not computable: fewer than two eligible classes", "confusion_matrix": "not computable"},
            "baseline_metrics": {},
            "beats_baseline": False,
            "feature_importance": {},
            "features_used": ["fire_class", "hour", "month", "alarm_status", "barangay_prior_count"],
            "row_counts": {"rows": len(frame), "per_class": counts.to_dict()},
        }
    frame = frame[frame["severity"].isin(classes)]
    y = frame["severity"].to_numpy()
    X = pd.get_dummies(frame[["fire_class", "hour", "month", "alarm_status"]], columns=["fire_class", "alarm_status"])

    majority = pd.Series(y).mode().iloc[0]
    baseline = np.repeat(majority, len(y))
    baseline_balanced = balanced_accuracy_score(y, baseline)
    baseline_macro = f1_score(y, baseline, average="macro", zero_division=0)

    if len(frame) < 100:
        splitter = LeaveOneOut()
    else:
        splitter = TimeSeriesSplit(n_splits=5)
    predictions = np.empty(len(y), dtype=object)
    if len(frame) < 100:
        for train_index, test_index in splitter.split(X):
            scaler = StandardScaler(with_mean=False)
            train_x = scaler.fit_transform(X.iloc[train_index])
            test_x = scaler.transform(X.iloc[test_index])
            model = RandomForestRegressor(
                n_estimators=100,
                max_depth=5,
                random_state=ML_CONFIG["random_seed"],
            )
            model.fit(train_x, y[train_index])
            predictions[test_index] = model.predict(test_x)
    else:
        for train_index, test_index in splitter.split(X):
            model = RandomForestClassifier(n_estimators=100, random_state=ML_CONFIG["random_seed"], max_depth=5)
            model.fit(X.iloc[train_index], y[train_index])
            predictions[test_index] = model.predict(X.iloc[test_index])

    metrics = {
        "balanced_accuracy": float(balanced_accuracy_score(y, predictions)),
        "macro_f1": float(f1_score(y, predictions, average="macro", zero_division=0)),
        "confusion_matrix": confusion_matrix(y, predictions, labels=classes).tolist(),
        "per_class_counts": counts[counts.index.isin(classes)].to_dict(),
    }
    baseline_metrics = {"majority_class": {"balanced_accuracy": float(baseline_balanced), "macro_f1": float(baseline_macro)}}
    differences = [metrics["balanced_accuracy"] - baseline_balanced]
    return {
        "metrics": metrics,
        "baseline_metrics": baseline_metrics,
        "beats_baseline": False,
        "beats_baseline_detail": {"ci95": "not computable: bootstrap CI is not available for time-ordered multiclass predictions", "flag": "no better than baseline"},
        "feature_importance": {},
        "features_used": ["fire_class", "hour", "month", "alarm_status", "barangay_prior_count"],
        "features_excluded": ["cause", "response_time_min", "coordinates"] if not ML_ALLOW_UNVERIFIED_PROVENANCE else [],
        "row_counts": {"rows": len(frame), "per_class": counts[counts.index.isin(classes)].to_dict()},
    }


def run_response_time(db: Session, exploratory: bool) -> dict[str, Any]:
    records = [
        record for record in db.scalars(select(Incident)).all()
        if record.response_time_min is not None
        and record.incident_datetime_utc
        and ML_ALLOW_UNVERIFIED_PROVENANCE
    ]
    rows = []
    for record in records:
        day = local_date(record.incident_datetime_utc)
        if day is None:
            continue
        local = local_datetime(record.incident_datetime_utc)
        rows.append({
            "response_time": float(record.response_time_min),
            "hour": local.hour,
            "month": local.month,
            "fire_class": record.fire_class or "Unknown",
        })
    frame = pd.DataFrame(rows)
    if len(frame) < 2:
        return {
            "metrics": {"mae": "not computable: fewer than two rows", "rmse": "not computable: fewer than two rows"},
            "baseline_metrics": {},
            "beats_baseline": False,
            "feature_importance": {},
            "features_used": ["hour", "month", "fire_class"],
            "row_counts": {"rows": len(frame)},
        }
    y = frame["response_time"].to_numpy()
    X = pd.get_dummies(frame[["hour", "month", "fire_class"]], columns=["fire_class"])
    predictions = np.empty(len(y), dtype=float)
    loo = LeaveOneOut()
    for train_index, test_index in loo.split(X):
        scaler = StandardScaler(with_mean=False)
        train_x = scaler.fit_transform(X.iloc[train_index])
        test_x = scaler.transform(X.iloc[test_index])
        model = LogisticRegression(random_state=ML_CONFIG["random_seed"], max_iter=1000)
        model.fit(train_x, y[train_index])
        predictions[test_index] = model.predict(test_x)
    mae = float(mean_absolute_error(y, predictions))
    rmse = float(math.sqrt(mean_squared_error(y, predictions)))
    baseline_values = np.repeat(float(np.median(y)), len(y))
    baseline_mae = float(mean_absolute_error(y, baseline_values))
    baseline_rmse = float(math.sqrt(mean_squared_error(y, baseline_values)))
    rng = np.random.default_rng(ML_CONFIG["random_seed"])
    differences = []
    model_errors = np.abs(y - predictions)
    baseline_errors = np.abs(y - baseline_values)
    for _ in range(5000):
        indexes = rng.integers(0, len(y), len(y))
        differences.append(float(np.mean(baseline_errors[indexes] - model_errors[indexes])))
    lower, upper = np.quantile(differences, [0.025, 0.975])
    beats = bool(lower > 0)
    return {
        "metrics": {
            "mae": mae,
            "rmse": rmse,
            "mae_ci95_baseline_minus_model": [float(lower), float(upper)],
        },
        "baseline_metrics": {"median": {"mae": baseline_mae, "rmse": baseline_rmse}},
        "beats_baseline": beats,
        "beats_baseline_detail": {"ci95": [float(lower), float(upper)], "flag": "beats baseline" if beats else "no better than baseline"},
        "feature_importance": {},
        "features_used": ["hour", "month", "fire_class"],
        "features_excluded": ["cause", "response_time_min", "coordinates"] if not ML_ALLOW_UNVERIFIED_PROVENANCE else [],
        "row_counts": {"rows": len(frame)},
    }


def run_experiment(db: Session, target: str, mode: str, window: int = 30) -> dict[str, Any]:
    if target == "barangay_risk":
        return run_barangay_risk(db, window, mode == "exploratory")
    if target == "severity":
        return run_severity(db, mode == "exploratory")
    if target == "response_time":
        return run_response_time(db, mode == "exploratory")
    raise ValueError(f"Unknown target: {target}")
