from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select
import pandas as pd

from app.db import SessionLocal
from app.ml.config import ML_CONFIG
from app.ml.improvement import run_improvement_round
from app.ml.migration import require_ml_tables
from app.ml.pipeline import snapshot_hash
from app.ml.readiness import compute_readiness
from app.ml.spatial import ADJACENCY_PATH, load_barangay_adjacency
from app.models import MlModelVersion, MlRun, User
from scripts.build_ml_dataset import OUTPUT_PATH, build_dataset


def _create_run() -> int:
    if SessionLocal is None:
        raise RuntimeError("DATABASE_URL is not set.")
    with SessionLocal() as db:
        require_ml_tables(db)
        readiness = compute_readiness(db)["targets"]["barangay_risk"]
        if not readiness["passed"]:
            raise RuntimeError(
                f"Barangay-risk readiness gate failed: {readiness['reason']}"
            )
        actor = db.scalar(
            select(User)
            .where(User.role == "admin", User.is_active.is_(True))
            .order_by(User.id)
            .limit(1)
        )
        if actor is None:
            raise RuntimeError(
                "An active admin user is required to record the ML training run."
            )
        run = MlRun(
            target="barangay_risk",
            mode="full",
            status="running",
            created_by_user_id=actor.id,
            created_at_utc=datetime.now(timezone.utc).replace(tzinfo=None),
            params={
                "prediction_period": "next calendar month",
                "random_seed": ML_CONFIG["random_seed"],
                "round": "predeclared_improvement",
                "cv_folds": [2019, 2020, 2021, 2022, 2023],
                "feature_sets": ["A", "B", "C"],
                "test_months": ["2024-01", "2025-12"],
            },
            notes=(
                "Pre-declared rolling-origin CV, calibration, spatial-feature "
                "improvement round."
            ),
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run.id


def _training_result(run_id: int) -> dict[str, Any]:
    if SessionLocal is None:
        raise RuntimeError("DATABASE_URL is not set.")
    with SessionLocal() as db:
        run = db.get(MlRun, run_id)
        if run is None:
            raise RuntimeError(f"Training run {run_id} disappeared.")
        if run.status != "completed":
            raise RuntimeError(
                f"Training run {run_id} failed: {run.error or run.status}"
            )
        version = db.scalar(
            select(MlModelVersion)
            .where(MlModelVersion.run_id == run_id)
            .order_by(MlModelVersion.id.desc())
            .limit(1)
        )
        if version is None:
            raise RuntimeError(
                f"Training run {run_id} completed without creating a draft model version."
            )
        return {
            "run_id": run_id,
            "status": run.status,
            "metrics": run.metrics,
            "best_model": (version.model_card or {}).get("best_model"),
            "beats_baseline": (version.model_card or {}).get("beats_baseline"),
            "artifact_path": version.artifact_path,
            "report_directory": (version.model_card or {}).get("report_directory"),
        }


def train() -> dict[str, Any]:
    dataset_summary = asyncio.run(build_dataset(OUTPUT_PATH))
    run_id = _create_run()
    try:
        panel = pd.read_csv(OUTPUT_PATH)
        adjacency, _ = load_barangay_adjacency(ADJACENCY_PATH)
        result = run_improvement_round(
            panel,
            adjacency,
            run_id=run_id,
            reports_root=ROOT / "reports" / "ml",
        )
        if SessionLocal is None:
            raise RuntimeError("DATABASE_URL is not set.")
        with SessionLocal() as db:
            run = db.get(MlRun, run_id)
            if run is None:
                raise RuntimeError(f"Training run {run_id} disappeared.")
            run.status = "completed"
            run.error = None
            run.data_snapshot_hash = snapshot_hash(db)
            run.metrics = result["metrics"]
            run.baseline_metrics = result["baseline_metrics"]
            run.feature_importance = result["feature_importance"]
            run.row_counts = result["row_counts"]
            run.params = {
                **(run.params or {}),
                "selected_model": result["best_model"],
                "selected_feature_set": result["best_feature_set"],
                "selected_params": result["best_params"],
                "calibration_method": (
                    result["model_card"].get("selected_calibration_method")
                ),
                "beats_baseline": result["beats_baseline"],
            }
            db.add(run)
            db.flush()
            card = dict(result["model_card"])
            card.update(
                {
                    "target": "barangay_risk",
                    "mode": "full",
                    "evaluation_date": datetime.now(timezone.utc)
                    .replace(tzinfo=None)
                    .isoformat(),
                }
            )
            result["model_card"] = card
            version = MlModelVersion(
                run_id=run.id,
                version_label=f"barangay-risk-improvement-v{run.id}",
                artifact_path=result["best_artifact_path"],
                status="draft",
                model_card=card,
            )
            db.add(version)
            db.commit()
            version_id = version.id
        result["dataset"] = dataset_summary
        result["database_run_id"] = run_id
        result["draft_model_version"] = version_id
        return result
    except Exception as error:
        if SessionLocal is not None:
            with SessionLocal() as db:
                run = db.get(MlRun, run_id)
                if run is not None:
                    run.status = "failed"
                    run.error = str(error)
                    db.add(run)
                    db.commit()
        raise


def main() -> int:
    argparse.ArgumentParser(
        description=(
            "Backfill city-center weather, rebuild the monthly panel, and run "
            "the pre-declared rolling-origin next-month risk improvement round."
        )
    ).parse_args()
    try:
        print(json.dumps(train(), sort_keys=True, indent=2))
        return 0
    except (HTTPException, OSError, RuntimeError, SQLAlchemyError, TypeError, ValueError) as error:
        print(f"Risk-model training failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
