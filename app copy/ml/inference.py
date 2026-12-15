from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ml.features import engineer_improvement_features
from app.models import MlModelVersion, MlRun


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PANEL_PATH = PROJECT_ROOT / "data" / "ml_panel_preview.csv"
_ARTIFACT_CACHE: tuple[int, str, dict[str, Any]] | None = None


def _month(value: date | pd.Timestamp | str) -> pd.Timestamp:
    if isinstance(value, str):
        return pd.Period(value, freq="M").to_timestamp()
    if isinstance(value, pd.Timestamp):
        return value.to_period("M").to_timestamp()
    return pd.Timestamp(value.year, value.month, 1)


def approved_model_version(db: Session, target: str) -> MlModelVersion | None:
    return db.scalar(
        select(MlModelVersion)
        .join(MlRun, MlModelVersion.run_id == MlRun.id)
        .where(
            MlRun.target == target,
            MlModelVersion.status == "approved",
        )
        .order_by(
            MlModelVersion.approved_at_utc.desc(),
            MlModelVersion.id.desc(),
        )
        .limit(1)
    )


def load_approved_artifact(
    db: Session,
    target: str = "barangay_risk",
) -> tuple[MlModelVersion, dict[str, Any]] | None:
    global _ARTIFACT_CACHE
    version = approved_model_version(db, target)
    if version is None:
        return None
    artifact_path = str(version.artifact_path or "")
    if not artifact_path:
        raise RuntimeError(
            f"Approved model version {version.id} has no artifact path."
        )
    path = Path(artifact_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    cache_key = (int(version.id), path.resolve().as_posix())
    if (
        _ARTIFACT_CACHE is not None
        and _ARTIFACT_CACHE[:2] == cache_key
    ):
        return version, _ARTIFACT_CACHE[2]
    artifact = joblib.load(path)
    _ARTIFACT_CACHE = (*cache_key, artifact)
    return version, artifact


def latest_complete_feature_month(
    panel: pd.DataFrame,
) -> pd.Timestamp:
    if panel.empty:
        raise ValueError("ML panel is empty.")
    return pd.to_datetime(
        panel["year"].astype(str)
        + "-"
        + panel["month"].astype(str).str.zfill(2)
        + "-01",
        errors="raise",
    ).max()


def _append_next_month_placeholder(
    panel: pd.DataFrame,
    feature_month: pd.Timestamp,
) -> pd.DataFrame:
    if feature_month != latest_complete_feature_month(panel):
        return panel.copy()
    target_month = feature_month + pd.offsets.MonthBegin(1)
    weather = panel.loc[
        pd.to_datetime(
            panel["year"].astype(str)
            + "-"
            + panel["month"].astype(str).str.zfill(2)
            + "-01",
            errors="raise",
        ) == feature_month
    ].iloc[0]
    rows = []
    for barangay_id in panel["barangay_id"].drop_duplicates():
        row = {
            "barangay_id": int(barangay_id),
            "year": int(target_month.year),
            "month": int(target_month.month),
            "incident_count": 0,
            "target": 0,
        }
        for column in (
            "rainfall_total_mm",
            "mean_temperature_max_c",
            "mean_humidity_pct",
            "maximum_wind_kmh",
            "rainy_days",
        ):
            row[column] = weather[column]
        rows.append(row)
    return pd.concat([panel, pd.DataFrame(rows)], ignore_index=True)


def build_feature_rows(
    panel: pd.DataFrame,
    *,
    artifact: dict[str, Any],
    adjacency: dict[int, list[int]],
    feature_month: date | pd.Timestamp | str,
) -> tuple[pd.DataFrame, list[str], dict[str, Any]]:
    feature_month_value = _month(feature_month)
    config = artifact["feature_engineering_config"]
    inference_panel = _append_next_month_placeholder(
        panel,
        feature_month_value,
    )
    features, feature_names, feature_config = engineer_improvement_features(
        inference_panel,
        adjacency=adjacency,
        training_end=str(config["training_end"]),
        feature_set=str(config["feature_set"]),
        population_mapping=artifact.get("population_mapping"),
        population_area_km2=None,
    )
    if feature_names != artifact["feature_list"]:
        raise RuntimeError(
            "Training artifact feature list does not match the feature engine."
        )
    selected = features.loc[
        features["feature_month"] == feature_month_value
    ].copy()
    if selected.empty:
        raise RuntimeError(
            f"No feature rows are available for feature month "
            f"{feature_month_value:%Y-%m}."
        )
    selected["target_month"] = feature_month_value + pd.offsets.MonthBegin(1)
    return selected, feature_names, feature_config


def predict_for_feature_month(
    panel: pd.DataFrame,
    *,
    artifact: dict[str, Any],
    adjacency: dict[int, list[int]],
    feature_month: date | pd.Timestamp | str,
) -> list[dict[str, Any]]:
    feature_rows, feature_names, _ = build_feature_rows(
        panel,
        artifact=artifact,
        adjacency=adjacency,
        feature_month=feature_month,
    )
    probabilities = artifact["pipeline"].predict_proba(
        feature_rows[feature_names]
    )[:, 1]
    order = np.argsort(-probabilities, kind="stable")
    ranks = np.empty(len(probabilities), dtype=int)
    ranks[order] = np.arange(1, len(probabilities) + 1)
    target_month = feature_rows["target_month"].iloc[0]
    rows = []
    for index, row in enumerate(feature_rows.itertuples(index=False)):
        rank = int(ranks[index])
        tier = "High" if rank <= 10 else "Elevated" if rank <= 30 else "Lower"
        rows.append(
            {
                "barangay_id": int(row.barangay_id),
                "feature_month": feature_rows["feature_month"].iloc[index]
                .date()
                .isoformat(),
                "target_month": target_month.date().isoformat(),
                "probability": float(probabilities[index]),
                "rank": rank,
                "tier": tier,
                "baseline_rate": float(row.smoothed_historical_rate),
                "feature_snapshot": {
                    "incident_count_last_12m": float(
                        row.incident_count_last_12m
                    ),
                    "neighbor_smoothed_historical_rate": float(
                        row.neighbor_smoothed_historical_rate
                    ),
                    "months_since_last_incident": float(
                        row.months_since_last_incident
                    ),
                    "city_average_smoothed_historical_rate": float(
                        feature_rows["smoothed_historical_rate"].mean()
                    ),
                },
            }
        )
    return rows


def read_panel(path: Path = DEFAULT_PANEL_PATH) -> pd.DataFrame:
    return pd.read_csv(path)
