from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
from sqlalchemy import select

from app.db import SessionLocal
from app.ml.inference import (
    load_approved_artifact,
    predict_for_feature_month,
    read_panel,
)
from app.models import MlPrediction


def _month_starts(start: date, end: date) -> list[pd.Timestamp]:
    return list(pd.date_range(start, end, freq="MS"))


def generate_predictions() -> dict[str, object]:
    if SessionLocal is None:
        raise RuntimeError("DATABASE_URL is not set.")
    panel = read_panel()
    with SessionLocal() as db:
        approved = load_approved_artifact(db)
        if approved is None:
            raise RuntimeError(
                "No approved barangay-risk model version is available."
            )
        version, artifact = approved
        adjacency = artifact.get("adjacency")
        if not isinstance(adjacency, dict):
            raise RuntimeError(
                "Approved artifact does not contain a saved adjacency list."
            )

        feature_months = [
            pd.Timestamp("2025-12-01"),
            *[
                month - pd.offsets.MonthBegin(1)
                for month in _month_starts(
                    date(2024, 1, 1),
                    date(2025, 12, 1),
                )
            ],
        ]
        generated = 0
        updated = 0
        target_months: list[str] = []
        for feature_month in feature_months:
            target_month = feature_month + pd.offsets.MonthBegin(1)
            target_months.append(target_month.strftime("%Y-%m"))
            rows = predict_for_feature_month(
                panel,
                artifact=artifact,
                adjacency=adjacency,
                feature_month=feature_month,
            )
            for row in rows:
                existing = db.scalar(
                    select(MlPrediction).where(
                        MlPrediction.model_version_id == version.id,
                        MlPrediction.target_month
                        == pd.Timestamp(row["target_month"]).to_pydatetime(),
                        MlPrediction.barangay_id == row["barangay_id"],
                    )
                )
                values = {
                    "model_version_id": version.id,
                    "feature_month": pd.Timestamp(row["feature_month"]).to_pydatetime(),
                    "target_month": pd.Timestamp(row["target_month"]).to_pydatetime(),
                    "barangay_id": row["barangay_id"],
                    "probability": row["probability"],
                    "rank": row["rank"],
                    "tier": row["tier"],
                    "baseline_rate": row["baseline_rate"],
                    "feature_snapshot": row["feature_snapshot"],
                }
                if existing is None:
                    db.add(MlPrediction(**values))
                    generated += 1
                else:
                    for key, value in values.items():
                        setattr(existing, key, value)
                    updated += 1
        db.commit()
        return {
            "model_version_id": version.id,
            "target_months": sorted(set(target_months)),
            "generated": generated,
            "updated": updated,
        }


def main() -> int:
    argparse.ArgumentParser(
        description="Generate latest and backtest predictions from the approved model."
    ).parse_args()
    try:
        print(json.dumps(generate_predictions(), indent=2, sort_keys=True))
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Prediction generation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
