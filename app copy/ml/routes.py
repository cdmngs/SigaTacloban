from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.db import get_db
from app.deps import require_permission
from app.ml.readiness import compute_readiness
from app.models import MlModelVersion, MlRun, User
from app.ml.weather_analysis import (
    control_days,
    fetch_dates,
    summarize_measure,
    conditions_met,
    share_meeting_condition,
    archive_chunks,
    cached_weather,
    group_incidents_by_grid,
)
from app.db import SessionLocal
from app.ml.readiness import compute_readiness
from app.models import WeatherHistoryCache, Incident
from app.ml.config import ML_CONFIG
from app.weather_barangays import WEATHER_CONDITIONS
from sqlalchemy import select
import hashlib
import pandas as pd
from datetime import date, timedelta
from zoneinfo import ZoneInfo
from app.ml.pipeline import run_experiment, snapshot_hash


router = APIRouter(prefix="/ml", tags=["machine learning"])


def ml_error(code: str, message: str, status_code: int) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message}},
    )


from app.ml.migration import require_ml_tables


class MlRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=1, max_length=64)
    mode: str
    params: dict[str, Any] | None = None
    notes: str | None = Field(default=None, max_length=5000)


class MlModelVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: int = Field(gt=0)
    version_label: str = Field(min_length=1, max_length=64)
    artifact_path: str | None = Field(default=None, max_length=255)
    model_card: dict[str, Any] | None = None


class MlModelApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acknowledge_not_beating_baseline: bool = False


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.get("/readiness")
def get_ml_readiness(
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("model_evaluation")),
):
    return compute_readiness(db)


MANILA = ZoneInfo("Asia/Manila")

def update_weather_progress(
    db: Session,
    ml_run: MlRun,
    chunks_done: int,
    chunks_total: int,
    archive_requests: int,
) -> None:
    counts = dict(ml_run.row_counts or {})
    counts.update({
        "chunks_done": chunks_done,
        "chunks_total": chunks_total,
        "archive_requests": archive_requests,
    })
    ml_run.row_counts = counts
    db.commit()


def _snapshot_hash(records: list[Incident]) -> str:
    payload = "\n".join(
        "|".join(
            (
                record.incident_id,
                record.incident_datetime_utc.isoformat() if record.incident_datetime_utc else "",
                str(record.latitude),
                str(record.longitude),
            )
        )
        for record in records
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def execute_weather_analysis(run_id: int) -> None:
    if SessionLocal is None:
        return
    with SessionLocal() as db:
        ml_run = db.get(MlRun, run_id)
        if ml_run is None:
            return
        try:
            ml_run.status = "running"
            db.commit()

            records = list(
                db.scalars(
                    select(Incident).where(
                        Incident.incident_datetime_utc.is_not(None),
                        Incident.latitude.is_not(None),
                        Incident.longitude.is_not(None),
                    )
                ).all()
            )
            ml_run.data_snapshot_hash = _snapshot_hash(records)

            incident_dates = []
            incident_points = []
            for record in records:
                local = record.incident_datetime_utc
                if local.tzinfo is None:
                    local = local.replace(tzinfo=timezone.utc)
                local = local.astimezone(MANILA).date()
                incident_dates.append(local)
                incident_points.append((record, local))

            latest_archive_date = date.today() - timedelta(days=5)
            grid_groups = group_incidents_by_grid(incident_points)

            per_incident: list[dict[str, Any]] = []
            control_rows: list[dict[str, Any]] = []
            request_count = 0
            incident_missing = 0
            control_missing = 0
            fetched_incident_days = 0
            fetched_control_days = 0
            chunks_done = 0
            chunks_total = 0
            chunks_failed = 0

            for _cell_key, (fetch_coordinate, incident_coordinate_rows) in grid_groups.items():
                latitude, longitude = fetch_coordinate
                needed_for_coordinate: set[date] = set()
                for record, incident_day in incident_coordinate_rows:
                    needed_for_coordinate.add(incident_day)
                    needed_for_coordinate.update(control_days(
                        incident_day,
                        incident_dates,
                        latest_archive_date,
                        limit=10,
                        seed=ML_CONFIG["random_seed"],
                    ))
                uncached_for_coordinate = [
                    day for day in needed_for_coordinate
                    if cached_weather(db, latitude, longitude, day) is None
                ]
                chunks_total += len(archive_chunks(uncached_for_coordinate))
            ml_run.row_counts = {
                "chunks_done": 0,
                "chunks_total": chunks_total,
                "archive_requests": 0,
                "grid_cells": len(grid_groups),
            }
            db.commit()

            def progress_callback(_done: int, _total: int) -> None:
                nonlocal chunks_done, request_count
                chunks_done += 1
                request_count += 1
                update_weather_progress(
                    db,
                    ml_run,
                    chunks_done,
                    chunks_total,
                    request_count,
                )

            for _cell_key, (fetch_coordinate, incident_coordinate_rows) in grid_groups.items():
                latitude, longitude = fetch_coordinate
                needed: set[date] = set()
                local_controls: dict[str, list[date]] = {}
                for record, incident_day in incident_coordinate_rows:
                    needed.add(incident_day)
                    local_controls[str(record.id)] = control_days(
                        incident_day,
                        incident_dates,
                        latest_archive_date,
                        limit=10,
                        seed=ML_CONFIG["random_seed"],
                    )
                    needed.update(local_controls[str(record.id)])

                if needed:
                    fetched, coordinate_requests, coordinate_missing, coordinate_chunks_failed = await fetch_dates(
                        db,
                        latitude,
                        longitude,
                        min(needed),
                        max(needed),
                        progress_callback=progress_callback,
                    )
                    chunks_failed += coordinate_chunks_failed

                    for record, incident_day in incident_coordinate_rows:
                        incident_values = fetched.get(incident_day.isoformat())
                        if incident_values is None:
                            incident_missing += 1
                            incident_row = {
                                "incident_id": record.incident_id,
                                "date": incident_day.isoformat(),
                                "temp_max": None,
                                "humidity_mean": None,
                                "precipitation_sum": None,
                                "wind_max": None,
                                "conditions_met": [],
                                "missing": True,
                            }
                        else:
                            fetched_incident_days += 1
                            incident_row = {
                                "incident_id": record.incident_id,
                                "date": incident_day.isoformat(),
                                **incident_values,
                                "conditions_met": conditions_met(incident_values),
                                "missing": False,
                            }
                        per_incident.append(incident_row)

                        for control_day in local_controls[str(record.id)]:
                            control_values = fetched.get(control_day.isoformat())
                            if control_values is None:
                                control_missing += 1
                            else:
                                fetched_control_days += 1
                                control_rows.append({
                                    "date": control_day.isoformat(),
                                    "incident_id": record.incident_id,
                                    **control_values,
                                    "conditions_met": conditions_met(control_values),
                                    "missing": False,
                                })

            incident_rows = [row for row in per_incident if not row["missing"]]
            summary: dict[str, Any] = {}
            measures = {
                "temp_max": "temperature 2m max",
                "humidity_mean": "mean relative humidity",
                "precipitation_sum": "precipitation sum",
                "wind_max": "max wind",
                "conditions_count": "conditions met",
            }
            for field, name in measures.items():
                if field == "conditions_count":
                    incident_values = [
                        float(len(row["conditions_met"])) for row in incident_rows
                    ]
                    control_values = [
                        float(len(row["conditions_met"])) for row in control_rows
                    ]
                else:
                    incident_values = [
                        float(row[field]) for row in incident_rows
                        if row.get(field) is not None
                    ]
                    control_values = [
                        float(row[field]) for row in control_rows
                        if row.get(field) is not None
                    ]
                summary[field] = summarize_measure(name, incident_values, control_values)

            condition_shares = {
                key: share_meeting_condition(incident_rows, control_rows, key)
                for key in WEATHER_CONDITIONS
            }
            ml_run.status = "completed"
            ml_run.row_counts = {
                "incidents": len(records),
                "grid_cells": len(grid_groups),
                "incident_days": len(per_incident),
                "chunks_done": chunks_done,
                "chunks_total": chunks_total,
                "chunks_failed": chunks_failed,
                "control_days_requested": sum(
                    len(control_days(
                        incident_day,
                        incident_dates,
                        latest_archive_date,
                        limit=10,
                        seed=ML_CONFIG["random_seed"],
                    ))
                    for _, incident_day in incident_points
                ),
                "incident_days_fetched": fetched_incident_days,
                "incident_days_missing": incident_missing,
                "control_days_fetched": fetched_control_days,
                "control_days_missing": control_missing,
                "archive_requests": request_count,
            }
            ml_run.metrics = {
                "summary": summary,
                "condition_shares": condition_shares,
                "per_incident": per_incident,
                "control_row_count": len(control_rows),
                "latest_archive_date": latest_archive_date.isoformat(),
            }
            ml_run.error = None
            db.commit()

            write_audit(
                db,
                actor_user_id=ml_run.created_by_user_id,
                action="ml_weather_analysis_completed",
                entity_type="ml_run",
                entity_id=str(ml_run.id),
                detail={"target": "weather_analysis", "status": "completed"},
            )
            db.commit()
        except Exception as error:
            ml_run.status = "failed"
            ml_run.error = str(error)
            db.commit()
            write_audit(
                db,
                actor_user_id=ml_run.created_by_user_id,
                action="ml_weather_analysis_failed",
                entity_type="ml_run",
                entity_id=str(ml_run.id),
                detail={"target": "weather_analysis", "error": str(error)},
            )
            db.commit()


@router.post("/weather-analysis/run", status_code=status.HTTP_202_ACCEPTED)
def start_weather_analysis(
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    readiness = compute_readiness(db)
    target = readiness["targets"]["weather_analysis"]
    if not target["passed"]:
        raise ml_error("ML_READINESS_GATE_NOT_PASSED", target["reason"], 409)

    ml_run = MlRun(
        target="weather_analysis",
        mode="exploratory",
        status="running",
        created_by_user_id=actor.id,
        created_at_utc=utc_now(),
    )
    db.add(ml_run)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id,
        action="ml_weather_analysis_started",
        entity_type="ml_run",
        entity_id=str(ml_run.id),
        detail={"target": "weather_analysis"},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(ml_run)
    background_tasks.add_task(execute_weather_analysis, ml_run.id)
    return {
        "id": str(ml_run.id),
        "target": ml_run.target,
        "status": ml_run.status,
        "progress": 0,
    }


@router.get("/runs")
def list_ml_runs(
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    runs = db.scalars(
        select(MlRun).order_by(MlRun.created_at_utc.desc(), MlRun.id.desc())
    ).all()
    return {
        "items": [
            {
                "id": str(run.id),
                "target": run.target,
                "mode": run.mode,
                "status": run.status,
                "created_at": run.created_at_utc.isoformat(),
                "progress": (
                    100 if run.status == "completed"
                    else 0 if run.status in {"failed", "draft"}
                    else (
                        round(
                            100 * (run.row_counts or {}).get("chunks_done", 0)
                            / max((run.row_counts or {}).get("chunks_total", 1), 1)
                        )
                        if run.status == "running"
                        else 50
                    )
                ),
            }
            for run in runs
        ]
    }


@router.get("/runs/{run_id}")
def get_ml_run(
    run_id: int,
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    run = db.get(MlRun, run_id)
    if run is None:
        raise ml_error("ML_RUN_NOT_FOUND", "ML run not found.", 404)
    version = db.scalar(
        select(MlModelVersion)
        .where(MlModelVersion.run_id == run.id)
        .order_by(MlModelVersion.id.desc())
        .limit(1)
    )
    card = version.model_card if version is not None else None
    return {
        "id": str(run.id),
        "target": run.target,
        "mode": run.mode,
        "status": run.status,
        "created_at": run.created_at_utc.isoformat(),
        "progress": (
            100 if run.status == "completed"
            else 0 if run.status in {"failed", "draft"}
            else (
                round(
                    100 * (run.row_counts or {}).get("chunks_done", 0)
                    / max((run.row_counts or {}).get("chunks_total", 1), 1)
                )
                if run.status == "running"
                else 50
            )
        ),
        "data_snapshot_hash": run.data_snapshot_hash,
        "row_counts": run.row_counts,
        "params": run.params,
        "metrics": run.metrics,
        "baseline_metrics": run.baseline_metrics,
        "feature_importance": run.feature_importance,
        "model_card": card,
        "notes": run.notes,
        "error": run.error,
    }


def execute_experiment(run_id: int) -> None:
    if SessionLocal is None:
        return
    with SessionLocal() as db:
        ml_run = db.get(MlRun, run_id)
        if ml_run is None:
            return
        try:
            ml_run.status = "running"
            db.commit()
            params = ml_run.params or {}
            window = int(params.get("window", 30))
            result = run_experiment(
                db,
                ml_run.target,
                ml_run.mode,
                window,
                run_id=ml_run.id,
            )
            if result.get("disabled"):
                raise RuntimeError(result["message"])
            ml_run.data_snapshot_hash = snapshot_hash(db)
            ml_run.row_counts = result.get("row_counts")
            ml_run.metrics = result.get("metrics")
            ml_run.baseline_metrics = result.get("baseline_metrics")
            ml_run.feature_importance = result.get("feature_importance")
            ml_run.status = "completed"
            ml_run.error = None
            card = dict(result["model_card"])
            card["evaluation_date"] = utc_now().isoformat()
            card["mode"] = ml_run.mode
            ml_run.params = {
                **params,
                "random_seed": ML_CONFIG["random_seed"],
                "prediction_period": "next calendar month",
                "legacy_window_ignored": window,
            }

            if ml_run.mode == "full":
                version = MlModelVersion(
                    run_id=ml_run.id,
                    version_label=f"{ml_run.target}-v{ml_run.id}",
                    artifact_path=result["best_artifact_path"],
                    status="draft",
                    model_card=card,
                )
                db.add(version)
            db.commit()
            write_audit(
                db,
                actor_user_id=ml_run.created_by_user_id,
                action="ml_run_completed",
                entity_type="ml_run",
                entity_id=str(ml_run.id),
                detail={"target": ml_run.target, "mode": ml_run.mode, "status": "completed"},
            )
            db.commit()
        except Exception as error:
            ml_run.status = "failed"
            ml_run.error = str(error)
            db.commit()
            write_audit(
                db,
                actor_user_id=ml_run.created_by_user_id,
                action="ml_run_failed",
                entity_type="ml_run",
                entity_id=str(ml_run.id),
                detail={"target": ml_run.target, "error": str(error)},
            )
            db.commit()


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def create_ml_run(
    background_tasks: BackgroundTasks,
    payload: MlRunCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    if payload.mode not in {"exploratory", "full"}:
        raise ml_error("INVALID_ML_MODE", "Mode must be exploratory or full.", 422)
    if payload.target not in {"barangay_risk", "severity", "response_time"}:
        raise ml_error("INVALID_ML_TARGET", "Target must be barangay_risk, severity or response_time.", 422)
    if payload.target == "barangay_risk":
        raise ml_error(
            "ML_LEGACY_RUN_DISABLED",
            "Legacy 30/90-day barangay-risk runs are disabled. Run scripts/train_risk_model.py for the reproducible improvement pipeline.",
            409,
        )
    if payload.target in {"severity", "response_time"}:
        disabled = run_experiment(db, payload.target, payload.mode)
        raise ml_error("ML_TARGET_DISABLED", disabled["message"], 409)
    allowed_params = {"window", "folds", "random_seed"}
    params = payload.params or {}
    unknown = sorted(set(params).difference(allowed_params))
    if unknown:
        raise ml_error("INVALID_ML_PARAMS", f"Unsupported parameter(s): {', '.join(unknown)}", 422)
    if "window" in params and int(params["window"]) not in {30, 90}:
        raise ml_error("INVALID_ML_WINDOW", "Window must be 30 or 90 days.", 422)
    if "random_seed" in params and int(params["random_seed"]) != ML_CONFIG["random_seed"]:
        raise ml_error(
            "INVALID_ML_RANDOM_SEED",
            f"Risk-model random_state is fixed at {ML_CONFIG['random_seed']}.",
            422,
        )
    readiness = compute_readiness(db)
    target_readiness = readiness["targets"][payload.target]
    if payload.mode == "full" and not target_readiness["passed"]:
        raise ml_error(
            "ML_READINESS_GATE_NOT_PASSED",
            f"Full mode refused by readiness gate: {target_readiness['reason']}",
            409,
        )
    normalized_params = {
        "window": int(params.get("window", 30)),
        "folds": int(params.get("folds", 5)),
        "random_seed": ML_CONFIG["random_seed"],
        "prediction_period": "next calendar month",
    }
    ml_run = MlRun(
        target=payload.target,
        mode=payload.mode,
        status="running",
        created_by_user_id=actor.id,
        params=normalized_params,
        notes=payload.notes,
        created_at_utc=utc_now(),
    )
    db.add(ml_run)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id,
        action="ml_run_created",
        entity_type="ml_run",
        entity_id=str(ml_run.id),
        detail={"target": ml_run.target, "mode": ml_run.mode},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(ml_run)
    background_tasks.add_task(execute_experiment, ml_run.id)
    return {
        "id": str(ml_run.id),
        "target": ml_run.target,
        "mode": ml_run.mode,
        "status": ml_run.status,
        "created_at": ml_run.created_at_utc.isoformat(),
    }


@router.post("/model-versions", status_code=status.HTTP_201_CREATED)
def create_ml_model_version(
    payload: MlModelVersionCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    ml_run = db.get(MlRun, payload.run_id)
    if ml_run is None:
        raise ml_error("ML_RUN_NOT_FOUND", "ML run not found.", 404)
    version = MlModelVersion(
        run_id=ml_run.id,
        version_label=payload.version_label,
        artifact_path=payload.artifact_path,
        status="draft",
        model_card=payload.model_card,
    )
    db.add(version)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id,
        action="ml_model_version_created",
        entity_type="ml_model_version",
        entity_id=str(version.id),
        detail={"run_id": ml_run.id, "version_label": version.version_label},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(version)
    return serialize_model_version(version, ml_run)


def serialize_model_version(
    version: MlModelVersion,
    run: MlRun | None = None,
) -> dict[str, Any]:
    card = version.model_card or {}
    report_data = _report_data(card)
    return {
        "id": str(version.id),
        "run_id": str(version.run_id),
        "version": version.version_label,
        "target": card.get("target") or (run.target if run else None),
        "mode": card.get("mode") or (run.mode if run else None),
        "created_at": (
            card.get("evaluation_date")
            or (run.created_at_utc.isoformat() if run else None)
        ),
        "artifact_path": version.artifact_path,
        "status": version.status,
        "approved_by_user_id": str(version.approved_by_user_id) if version.approved_by_user_id else None,
        "approved_at": version.approved_at_utc.isoformat() if version.approved_at_utc else None,
        "model_card": version.model_card,
        "run_metrics": run.metrics if run else None,
        "run_baseline_metrics": run.baseline_metrics if run else None,
        "run_created_at": run.created_at_utc.isoformat() if run else None,
        "run_status": run.status if run else None,
        **report_data,
    }


def _report_data(card: dict[str, Any]) -> dict[str, Any]:
    report_dir = Path(str(card.get("report_directory", "")))
    result: dict[str, Any] = {
        "metrics_table": [],
        "cv_summary": [],
        "feature_importance": [],
        "model_card_sections": {},
        "report_images": {},
    }
    if not report_dir.is_dir():
        return result
    for key, filename in (
        ("metrics_table", "metrics_comparison.csv"),
        ("cv_summary", "cv_summary.csv"),
        ("feature_importance", "feature_importance.csv"),
    ):
        path = report_dir / filename
        if path.is_file():
            frame = pd.read_csv(path)
            result[key] = frame.astype(object).where(
                pd.notna(frame),
                None,
            ).to_dict(
                orient="records"
            )
    model_card_path = report_dir / "model_card.md"
    if model_card_path.is_file():
        markdown = model_card_path.read_text(encoding="utf-8")
        result["model_card_sections"] = {
            "data_source_and_provenance": _markdown_section(
                markdown,
                "Data source and provenance",
                "Feature sets and CV",
            ),
            "feature_construction": _markdown_section(
                markdown,
                "Feature sets and CV",
                "Final test evaluation",
            ),
            "limitations": _markdown_section(
                markdown,
                "Limitations",
                None,
            ),
        }
    result["report_images"] = {
        name: f"/api/ml/predictions/barangay_risk/report-image/{name}"
        for name in (
            "pr_curves.png",
            "calibration.png",
            "feature_importance.png",
        )
    }
    return result


def _markdown_section(
    markdown: str,
    start_heading: str,
    end_heading: str | None,
) -> str:
    start = markdown.find(f"## {start_heading}")
    if start < 0:
        return ""
    start += len(f"## {start_heading}")
    end = (
        markdown.find(f"## {end_heading}", start)
        if end_heading
        else len(markdown)
    )
    if end < 0:
        end = len(markdown)
    return markdown[start:end].strip()


@router.post("/model-versions/{version_id}/approve")
def approve_ml_model_version(
    version_id: int,
    request: Request,
    payload: MlModelApprovalRequest = Body(default=MlModelApprovalRequest()),
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("model_approve")),
):
    require_ml_tables(db)
    version = db.get(MlModelVersion, version_id)
    if version is None:
        raise ml_error("ML_MODEL_VERSION_NOT_FOUND", "ML model version not found.", 404)
    run = db.get(MlRun, version.run_id)
    if run is None or run.mode != "full":
        raise ml_error("ML_APPROVAL_NOT_ALLOWED", "Only full-mode drafts can be approved.", 409)
    if version.status != "draft":
        raise ml_error("ML_APPROVAL_NOT_ALLOWED", "Only draft model versions can be approved.", 409)
    card = version.model_card or {}
    if not card.get("beats_baseline"):
        if not payload.acknowledge_not_beating_baseline:
            raise ml_error(
                "ML_APPROVAL_NOT_ALLOWED",
                "This model does not outperform the baseline. Explicitly acknowledge its academic-demonstration-only status to approve it.",
                409,
            )
        card = dict(card)
        card["approval_acknowledged_not_beating_baseline"] = True
        card["approval_acknowledgment"] = (
            "approved for academic demonstration; does not outperform baseline"
        )
        version.model_card = card
    previous = db.scalars(
        select(MlModelVersion).join(MlRun, MlModelVersion.run_id == MlRun.id).where(
            MlRun.target == run.target,
            MlModelVersion.status == "approved",
            MlModelVersion.id != version.id,
        )
    ).all()
    for old_version in previous:
        old_version.status = "retired"
        db.add(old_version)
        write_audit(
            db,
            actor_user_id=actor.id,
            action="ml_model_version_retired",
            entity_type="ml_model_version",
            entity_id=str(old_version.id),
            detail={"reason": "superseded by approval", "run_id": old_version.run_id},
            ip_address=request.client.host if request.client else None,
        )
    version.status = "approved"
    version.approved_by_user_id = actor.id
    version.approved_at_utc = utc_now()
    db.add(version)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id,
        action="ml_model_version_approved",
        entity_type="ml_model_version",
        entity_id=str(version.id),
        detail={"run_id": version.run_id, "version_label": version.version_label},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(version)
    return serialize_model_version(version, run)


@router.get("/versions")
def list_ml_versions(
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    version_runs = db.execute(
        select(MlModelVersion, MlRun)
        .join(MlRun, MlModelVersion.run_id == MlRun.id)
        .order_by(MlModelVersion.id.desc())
    ).all()
    return {
        "items": [
            serialize_model_version(version, run)
            for version, run in version_runs
        ]
    }


@router.get("/versions/{version_id}/card")
def get_ml_version_card(
    version_id: int,
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    version = db.get(MlModelVersion, version_id)
    if version is None:
        raise ml_error("ML_MODEL_VERSION_NOT_FOUND", "ML model version not found.", 404)
    return {"id": str(version.id), "card": version.model_card}


@router.post("/versions/{version_id}/approve")
def approve_ml_version_alias(
    version_id: int,
    request: Request,
    payload: MlModelApprovalRequest = Body(default=MlModelApprovalRequest()),
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("model_approve")),
):
    return approve_ml_model_version(version_id, request, payload, db, actor)


@router.post("/versions/{version_id}/retire")
def retire_ml_version_alias(
    version_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("model_approve")),
):
    return retire_ml_model_version(version_id, request, db, actor)


@router.post("/model-versions/{version_id}/retire")
def retire_ml_model_version(
    version_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("model_approve")),
):
    require_ml_tables(db)
    version = db.get(MlModelVersion, version_id)
    if version is None:
        raise ml_error("ML_MODEL_VERSION_NOT_FOUND", "ML model version not found.", 404)
    version.status = "retired"
    db.add(version)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id,
        action="ml_model_version_retired",
        entity_type="ml_model_version",
        entity_id=str(version.id),
        detail={"run_id": version.run_id, "version_label": version.version_label},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(version)
    return serialize_model_version(version, db.get(MlRun, version.run_id))
