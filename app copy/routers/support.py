from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
import json
import re
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.alerting import (
    alert_rules,
    evaluate_alerts_background,
    require_alert_tables,
)
from app.audit import utc_now, write_audit
from app.config import (
    EMAIL_ENABLED,
    EMAIL_MODE,
    TACLOBAN_LATITUDE_BOUNDS,
    TACLOBAN_LONGITUDE_BOUNDS,
)
from app.coverage import calculate_coverage
from app.db import get_db
from app.deps import error, require_permission
from app.models import (
    Alert,
    AlertRead,
    AlertRecipient,
    AlertRuleSetting,
    Barangay,
    GeneratedReport,
    Incident,
    Station,
    User,
    MlEvaluationDataset,
    MlEvaluationModel,
    WhatIfScenario,
    MlModelVersion,
    MlPrediction,
    MlRun,
)
from app.reporting import (
    DEFAULT_REPORT_SECTIONS,
    REPORT_SECTION_LABELS,
    build_report_snapshot,
    last_full_month_range,
    render_report_pdf,
)
from app.routers.incidents import (
    compute_baseline_risk,
    manila_datetime,
    to_response_datetime,
)
from app.ml.migration import require_ml_tables
from app.ml.evaluation import require_evaluation_tables, serialize_model
from app.ml.inference import approved_model_version
from app.ml.readiness import _field_is_mock
from app.services.email import send_test_email, smtp_exception_details


router = APIRouter(tags=["application features"])
logger = logging.getLogger(__name__)
MANILA = ZoneInfo("Asia/Manila")
UTC = timezone.utc


def api_error(code: str, message: str, status_code: int) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message}},
    )


class WhatIfConditionsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    high_temp: float = Field(ge=-50, le=100)
    low_humidity: float = Field(ge=0, le=100)
    low_rain: float = Field(ge=0, le=1000)
    strong_wind: float = Field(ge=0, le=500)
    forecast_days: int = Field(ge=1, le=7)


class WhatIfScenarioPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    barangay_id: int = Field(gt=0)
    conditions: WhatIfConditionsPayload
    score: float | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def validate_name(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Scenario name is required.")
        return self


class WhatIfScenarioRenamePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)

    @model_validator(mode="after")
    def validate_name(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Scenario name is required.")
        return self


def serialize_whatif_scenario(
    scenario: WhatIfScenario,
    barangay_name: str | None = None,
) -> dict[str, Any]:
    return {
        "id": scenario.id,
        "name": scenario.name,
        "barangay_id": scenario.barangay_id,
        "barangay": barangay_name,
        "conditions": scenario.conditions,
        "score": float(scenario.score) if scenario.score is not None else None,
        "created_at": (
            scenario.created_at_utc.isoformat()
            if scenario.created_at_utc
            else None
        ),
    }


@router.get("/what-if/scenarios")
def list_whatif_scenarios(
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("run_what_if")),
):
    scenarios = db.scalars(
        select(WhatIfScenario)
        .where(WhatIfScenario.user_id == actor.id)
        .order_by(WhatIfScenario.created_at_utc.desc(), WhatIfScenario.id.desc())
    ).all()
    barangays = {
        row.id: row.name
        for row in db.scalars(select(Barangay)).all()
    }
    return {
        "items": [
            serialize_whatif_scenario(
                scenario,
                barangays.get(scenario.barangay_id),
            )
            for scenario in scenarios
        ],
    }


@router.post("/what-if/scenarios", status_code=201)
def create_whatif_scenario(
    payload: WhatIfScenarioPayload,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("run_what_if")),
):
    barangay = db.scalar(select(Barangay).where(Barangay.id == payload.barangay_id))
    if barangay is None:
        raise api_error("BARANGAY_NOT_FOUND", "The selected barangay was not found.", 404)

    duplicate = db.scalar(
        select(WhatIfScenario).where(
            WhatIfScenario.user_id == actor.id,
            func.lower(WhatIfScenario.name) == payload.name.casefold(),
        )
    )
    if duplicate is not None:
        raise api_error("SCENARIO_NAME_EXISTS", "A scenario with this name already exists.", 409)

    scenario = WhatIfScenario(
        user_id=actor.id,
        barangay_id=payload.barangay_id,
        name=payload.name,
        conditions=payload.conditions.model_dump(),
        score=payload.score,
    )
    db.add(scenario)
    db.flush()
    write_audit(
        db,
        actor_user_id=actor.id,
        action="whatif_scenario_created",
        entity_type="whatif_scenario",
        entity_id=str(scenario.id),
        detail={"name": scenario.name, "barangay_id": scenario.barangay_id},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(scenario)
    return serialize_whatif_scenario(scenario, barangay.name)


@router.get("/what-if/scenarios/{scenario_id}")
def get_whatif_scenario(
    scenario_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("run_what_if")),
):
    scenario = db.scalar(
        select(WhatIfScenario).where(
            WhatIfScenario.id == scenario_id,
            WhatIfScenario.user_id == actor.id,
        )
    )
    if scenario is None:
        raise api_error("SCENARIO_NOT_FOUND", "Saved scenario not found.", 404)
    barangay = db.scalar(select(Barangay).where(Barangay.id == scenario.barangay_id))
    return serialize_whatif_scenario(scenario, barangay.name if barangay else None)


@router.patch("/what-if/scenarios/{scenario_id}")
def rename_whatif_scenario(
    scenario_id: int,
    payload: WhatIfScenarioRenamePayload,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("run_what_if")),
):
    scenario = db.scalar(
        select(WhatIfScenario).where(
            WhatIfScenario.id == scenario_id,
            WhatIfScenario.user_id == actor.id,
        )
    )
    if scenario is None:
        raise api_error("SCENARIO_NOT_FOUND", "Saved scenario not found.", 404)
    duplicate = db.scalar(
        select(WhatIfScenario).where(
            WhatIfScenario.user_id == actor.id,
            WhatIfScenario.id != scenario_id,
            func.lower(WhatIfScenario.name) == payload.name.casefold(),
        )
    )
    if duplicate is not None:
        raise api_error("SCENARIO_NAME_EXISTS", "A scenario with this name already exists.", 409)
    scenario.name = payload.name
    write_audit(
        db,
        actor_user_id=actor.id,
        action="whatif_scenario_renamed",
        entity_type="whatif_scenario",
        entity_id=str(scenario.id),
        detail={"name": scenario.name},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(scenario)
    barangay = db.scalar(select(Barangay).where(Barangay.id == scenario.barangay_id))
    return serialize_whatif_scenario(scenario, barangay.name if barangay else None)


@router.delete("/what-if/scenarios/{scenario_id}", status_code=204)
def delete_whatif_scenario(
    scenario_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("run_what_if")),
):
    scenario = db.scalar(
        select(WhatIfScenario).where(
            WhatIfScenario.id == scenario_id,
            WhatIfScenario.user_id == actor.id,
        )
    )
    if scenario is None:
        raise api_error("SCENARIO_NOT_FOUND", "Saved scenario not found.", 404)
    write_audit(
        db,
        actor_user_id=actor.id,
        action="whatif_scenario_deleted",
        entity_type="whatif_scenario",
        entity_id=str(scenario.id),
        detail={"name": scenario.name, "barangay_id": scenario.barangay_id},
        ip_address=request.client.host if request.client else None,
    )
    db.delete(scenario)
    db.commit()
    return Response(status_code=204)


def station_payload(db: Session) -> list[dict[str, Any]]:
    barangay_names = {
        row.id: row.name
        for row in db.scalars(select(Barangay)).all()
        if row.name.strip().casefold() != "unknown"
    }
    return [
        {
            "id": str(station.id),
            "name": station.name,
            "stationCode": station.station_code,
            "address": station.address,
            "barangayId": station.barangay_id,
            "barangay": barangay_names.get(station.barangay_id),
            "lat": float(station.latitude) if station.latitude is not None else None,
            "lng": float(station.longitude) if station.longitude is not None else None,
            "operational": station.is_operational,
            "status": "active" if station.is_operational is True else "inactive",
        }
        for station in db.scalars(select(Station).order_by(Station.name.asc())).all()
    ]


@router.get("/notifications")
def list_notifications(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_dashboard_map")),
):
    require_alert_tables(db)
    acknowledging_user = aliased(User)
    rows = db.execute(
        select(Alert, AlertRead.alert_id, acknowledging_user.full_name)
        .join(AlertRecipient, AlertRecipient.alert_id == Alert.id)
        .outerjoin(
            AlertRead,
            and_(
                AlertRead.alert_id == Alert.id,
                AlertRead.user_id == user.id,
            ),
        )
        .outerjoin(
            acknowledging_user,
            acknowledging_user.id == Alert.acknowledged_by_user_id,
        )
        .where(AlertRecipient.role == user.role)
        .order_by(Alert.created_at_utc.desc(), Alert.id.desc())
        .limit(5)
    ).all()
    return {
        "items": [
            serialize_alert(alert, read_id is not None, acknowledged_by)
            for alert, read_id, acknowledged_by in rows
        ]
    }


def _unread_alert_count(db: Session, user: User) -> int:
    return int(
        db.scalar(
            select(func.count(Alert.id))
            .join(AlertRecipient, AlertRecipient.alert_id == Alert.id)
            .outerjoin(
                AlertRead,
                and_(
                    AlertRead.alert_id == Alert.id,
                    AlertRead.user_id == user.id,
                ),
            )
            .where(
                AlertRecipient.role == user.role,
                AlertRead.alert_id.is_(None),
            )
        )
        or 0
    )


@router.get("/notifications/unread-count")
def unread_notification_count(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_dashboard_map")),
):
    require_alert_tables(db)
    return {"count": _unread_alert_count(db, user)}


@router.get("/models/evaluation")
def get_model_evaluation(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    require_evaluation_tables(db)
    versions = db.scalars(
        select(MlModelVersion).order_by(MlModelVersion.id.asc())
    ).all()
    evaluation_models = db.scalars(
        select(MlEvaluationModel).order_by(
            MlEvaluationModel.created_at_utc.desc(),
            MlEvaluationModel.id.desc(),
        )
    ).all()
    latest_dataset = db.scalar(
        select(MlEvaluationDataset).order_by(
            MlEvaluationDataset.created_at_utc.desc(),
            MlEvaluationDataset.id.desc(),
        )
    )
    datasets = db.scalars(select(MlEvaluationDataset)).all()
    return {
        "models": [serialize_model(model) for model in evaluation_models],
        "fileName": latest_dataset.original_filename if latest_dataset else "",
        "uploadedRecords": sum(dataset.row_count for dataset in datasets),
        "steps": [],
        "note": (
            "Evaluation only. Not validated for operational use."
            if evaluation_models
            else "No evaluation models are available yet."
        ),
        "model_versions": [
            {
                "id": str(version.id),
                "run_id": str(version.run_id),
                "version": version.version_label,
                "artifact_path": version.artifact_path,
                "status": version.status,
                "approved_at": (
                    version.approved_at_utc.isoformat()
                    if version.approved_at_utc
                    else None
                ),
                "model_card": version.model_card,
            }
            for version in versions
        ],
    }


@router.get("/ml/predictions/{target}")
def get_ml_prediction(
    target: str,
    barangay_id: int | None = Query(default=None),
    target_month: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("view_predictions")),
):
    require_ml_tables(db)
    if target != "barangay_risk":
        raise api_error("INVALID_ML_TARGET", "Unknown ML target.", 422)
    version = approved_model_version(db, target)
    if version is None:
        raise api_error("NO_APPROVED_MODEL", "No approved model.", 404)
    month = _parse_prediction_month(target_month)
    query = select(MlPrediction).where(
        MlPrediction.model_version_id == version.id
    )
    if month is not None:
        query = query.where(MlPrediction.target_month == month)
    else:
        latest = db.scalar(
            select(func.max(MlPrediction.target_month)).where(
                MlPrediction.model_version_id == version.id
            )
        )
        if latest is None:
            raise api_error(
                "PREDICTIONS_NOT_GENERATED",
                "The approved model has no stored predictions.",
                404,
            )
        month = latest
        query = query.where(MlPrediction.target_month == latest)
    if barangay_id is not None:
        query = query.where(MlPrediction.barangay_id == barangay_id)
    predictions = db.scalars(query.order_by(MlPrediction.rank.asc())).all()
    if not predictions:
        raise api_error(
            "PREDICTIONS_NOT_GENERATED",
            "No stored predictions exist for this target month.",
            404,
        )
    barangays = {
        row.id: row.name
        for row in db.scalars(select(Barangay)).all()
    }
    card = version.model_card or {}
    items = [
        {
            "barangay_id": prediction.barangay_id,
            "barangay_name": barangays.get(prediction.barangay_id),
            "feature_month": prediction.feature_month.date().isoformat(),
            "target_month": prediction.target_month.date().isoformat(),
            "probability": float(prediction.probability),
            "rank": prediction.rank,
            "tier": prediction.tier,
            "baseline_rate": float(prediction.baseline_rate),
            "feature_snapshot": prediction.feature_snapshot,
        }
        for prediction in predictions
    ]
    response = {
        "target": target,
        "target_month": month.date().isoformat(),
        "model_version": {
            "id": str(version.id),
            "version": version.version_label,
            "approved_at": (
                version.approved_at_utc.isoformat()
                if version.approved_at_utc
                else None
            ),
            "beats_baseline": card.get("beats_baseline"),
        },
        "notice": (
            "Academic decision-support model. Does not outperform a "
            "historical-rate baseline. Not an operational fire forecast."
        ),
        "items": items,
    }
    if barangay_id is not None:
        return response["items"][0]
    return response


def _parse_prediction_month(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = pd.Period(value, freq="M").to_timestamp()
    except (TypeError, ValueError):
        raise api_error(
            "INVALID_TARGET_MONTH",
            "target_month must use YYYY-MM.",
            422,
        )
    return parsed.to_pydatetime()


@router.get("/ml/predictions/{target}/detail/{barangay_id}")
def get_ml_prediction_detail(
    target: str,
    barangay_id: int,
    target_month: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("view_predictions")),
):
    require_ml_tables(db)
    if target != "barangay_risk":
        raise api_error("INVALID_ML_TARGET", "Unknown ML target.", 422)
    version = approved_model_version(db, target)
    if version is None:
        raise api_error("NO_APPROVED_MODEL", "No approved model.", 404)
    month = _parse_prediction_month(target_month)
    query = select(MlPrediction).where(
        MlPrediction.model_version_id == version.id,
        MlPrediction.barangay_id == barangay_id,
    )
    if month is None:
        latest = db.scalar(
            select(func.max(MlPrediction.target_month)).where(
                MlPrediction.model_version_id == version.id,
                MlPrediction.barangay_id == barangay_id,
            )
        )
        if latest is None:
            raise api_error("PREDICTION_NOT_FOUND", "Prediction not found.", 404)
        month = latest
    prediction = db.scalar(
        query.where(MlPrediction.target_month == month)
    )
    if prediction is None:
        raise api_error("PREDICTION_NOT_FOUND", "Prediction not found.", 404)
    feature_snapshot = prediction.feature_snapshot or {}
    card = version.model_card or {}
    top_features = _top_feature_names(card)
    return {
        "target": target,
        "barangay_id": barangay_id,
        "barangay_name": db.get(Barangay, barangay_id).name
        if db.get(Barangay, barangay_id)
        else None,
        "target_month": prediction.target_month.date().isoformat(),
        "probability": float(prediction.probability),
        "rank": prediction.rank,
        "tier": prediction.tier,
        "baseline_rate": float(prediction.baseline_rate),
        "feature_values": feature_snapshot,
        "city_average": feature_snapshot.get(
            "city_average_smoothed_historical_rate"
        ),
        "global_top_features": top_features,
        "notice": (
            "Academic decision-support model. Does not outperform a "
            "historical-rate baseline. Not an operational fire forecast."
        ),
    }


def _top_feature_names(card: dict[str, Any]) -> list[str]:
    report_dir = Path(str(card.get("report_directory", "")))
    path = report_dir / "feature_importance.csv"
    if not path.is_file():
        return []
    frame = pd.read_csv(path)
    selected = frame[
        (frame["model"] == card.get("best_model"))
        & (frame["importance_type"] == "test_permutation_pr_auc")
    ].sort_values("importance_mean", ascending=False)
    return selected["feature"].head(5).tolist()


@router.get("/ml/predictions/{target}/backtest")
def get_ml_prediction_backtest(
    target: str,
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("view_predictions")),
):
    require_ml_tables(db)
    if target != "barangay_risk":
        raise api_error("INVALID_ML_TARGET", "Unknown ML target.", 422)
    version = approved_model_version(db, target)
    if version is None:
        raise api_error("NO_APPROVED_MODEL", "No approved model.", 404)
    start = pd.Timestamp("2024-01-01").to_pydatetime()
    end = pd.Timestamp("2025-12-01").to_pydatetime()
    predictions = db.scalars(
        select(MlPrediction)
        .where(
            MlPrediction.model_version_id == version.id,
            MlPrediction.target_month.between(start, end),
        )
        .order_by(MlPrediction.target_month.asc(), MlPrediction.rank.asc())
    ).all()
    if not predictions:
        raise api_error(
            "PREDICTIONS_NOT_GENERATED",
            "Backtest predictions have not been generated.",
            404,
        )
    actual: set[tuple[int, int, int]] = set()
    for record in db.scalars(select(Incident)).all():
        if (
            record.barangay_id is None
            or record.incident_datetime_utc is None
            or _field_is_mock(record, "barangay_id")
            or _field_is_mock(record, "incident_datetime_utc")
        ):
            continue
        local = manila_datetime(record.incident_datetime_utc)
        if (
            (local.year, local.month) >= (start.year, start.month)
            and (local.year, local.month) <= (end.year, end.month)
        ):
            actual.add((local.year, local.month, record.barangay_id))
    by_month: dict[datetime, list[MlPrediction]] = {}
    for prediction in predictions:
        by_month.setdefault(prediction.target_month, []).append(prediction)
    months = []
    model_hits = 0
    baseline_hits = 0
    for month, rows in sorted(by_month.items()):
        model_top = sorted(rows, key=lambda row: row.rank)[:10]
        baseline_top = sorted(
            rows,
            key=lambda row: (-float(row.baseline_rate), row.barangay_id),
        )[:10]
        actual_ids = {
            barangay_id
            for year, month_number, barangay_id in actual
            if year == month.year and month_number == month.month
        }
        model_hit_ids = [
            row.barangay_id
            for row in model_top
            if row.barangay_id in actual_ids
        ]
        baseline_hit_ids = [
            row.barangay_id
            for row in baseline_top
            if row.barangay_id in actual_ids
        ]
        model_hits += len(model_hit_ids)
        baseline_hits += len(baseline_hit_ids)
        months.append(
            {
                "target_month": month.date().isoformat(),
                "predicted_top_10": [
                    {
                        "barangay_id": row.barangay_id,
                        "probability": float(row.probability),
                        "rank": row.rank,
                    }
                    for row in model_top
                ],
                "baseline_top_10": [
                    {
                        "barangay_id": row.barangay_id,
                        "baseline_rate": float(row.baseline_rate),
                    }
                    for row in baseline_top
                ],
                "actual_incident_barangays": sorted(actual_ids),
                "model_hit_barangays": model_hit_ids,
                "baseline_hit_barangays": baseline_hit_ids,
                "model_hit_count": len(model_hit_ids),
                "baseline_hit_count": len(baseline_hit_ids),
            }
        )
    denominator = max(1, len(months) * 10)
    return {
        "target": target,
        "model_version": {
            "id": str(version.id),
            "version": version.version_label,
        },
        "months": months,
        "overall": {
            "model_hit_rate": model_hits / denominator,
            "baseline_hit_rate": baseline_hits / denominator,
            "model_hits": model_hits,
            "baseline_hits": baseline_hits,
            "top_10_slots": denominator,
        },
        "notice": (
            "Academic decision-support model. Does not outperform a "
            "historical-rate baseline. Not an operational fire forecast."
        ),
    }


def _latest_version(db: Session, target: str) -> MlModelVersion | None:
    return db.scalar(
        select(MlModelVersion)
        .join(MlRun, MlModelVersion.run_id == MlRun.id)
        .where(
            MlRun.target == target,
            MlModelVersion.status == "approved",
        )
        .order_by(MlModelVersion.id.desc())
        .limit(1)
    )


@router.get("/ml/predictions/{target}/model-info")
def get_ml_prediction_model_info(
    target: str,
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("view_predictions")),
):
    require_ml_tables(db)
    if target != "barangay_risk":
        raise api_error("INVALID_ML_TARGET", "Unknown ML target.", 422)
    version = _latest_version(db, target)
    if version is None:
        raise api_error("NO_MODEL_VERSION", "No model version exists.", 404)
    card = version.model_card or {}
    report_dir = Path(str(card.get("report_directory", "")))
    metrics = []
    cv_summary = []
    feature_importance = []
    if report_dir.is_dir():
        metrics_path = report_dir / "metrics_comparison.csv"
        cv_path = report_dir / "cv_summary.csv"
        importance_path = report_dir / "feature_importance.csv"
        if metrics_path.is_file():
            frame = pd.read_csv(metrics_path)
            metrics = frame.astype(object).where(
                pd.notna(frame),
                None,
            ).to_dict(
                orient="records"
            )
        if cv_path.is_file():
            frame = pd.read_csv(cv_path)
            cv_summary = frame.astype(object).where(
                pd.notna(frame),
                None,
            ).to_dict(
                orient="records"
            )
        if importance_path.is_file():
            frame = pd.read_csv(importance_path)
            feature_importance = frame.astype(object).where(
                pd.notna(frame),
                None,
            ).to_dict(orient="records")
    return {
        "target": target,
        "model_version": {
            "id": str(version.id),
            "version": version.version_label,
            "status": version.status,
        },
        "model_card": card,
        "model_card_sections": {
            "data_source_and_provenance": (
                "BFP-source incident CSV and Tacloban barangay reference list; "
                "2016-01 through 2025-12. Unknown, unresolved, and inferred "
                "barangay labels are excluded. Synthetic cause, response time, "
                "coordinates, severity, and mock/provenance-marked fields are "
                "excluded."
            ),
            "feature_construction": (
                "The feature list is stored in the model card. The train period "
                "is 2017-01 to 2022-12, rolling-origin CV uses 2019-2023, and "
                "the test period is 2024-01 to 2025-12."
            ),
            "limitations": (
                "Approximately 1% positive rate; recorded-incident bias; "
                "city-level weather; small test set; academic use only."
            ),
        },
        "metrics_table": metrics,
        "cv_summary": cv_summary,
        "feature_importance": feature_importance,
        "report_images": {
            name: f"/api/ml/predictions/{target}/report-image/{name}"
            for name in (
                "pr_curves.png",
                "calibration.png",
                "feature_importance.png",
            )
        },
    }


@router.get("/ml/predictions/{target}/report-image/{filename}")
def get_ml_prediction_report_image(
    target: str,
    filename: str,
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("view_predictions")),
):
    require_ml_tables(db)
    if target != "barangay_risk":
        raise api_error("INVALID_ML_TARGET", "Unknown ML target.", 422)
    if filename not in {
        "pr_curves.png",
        "calibration.png",
        "feature_importance.png",
    }:
        raise api_error("INVALID_REPORT_IMAGE", "Unknown report image.", 404)
    version = _latest_version(db, target)
    if version is None:
        raise api_error("NO_MODEL_VERSION", "No model version exists.", 404)
    report_dir = Path(str((version.model_card or {}).get("report_directory", "")))
    image = report_dir / filename
    if not image.is_file():
        raise api_error("REPORT_IMAGE_NOT_FOUND", "Report image not found.", 404)
    return FileResponse(image, media_type="image/png")
    card = version.model_card or {}
    approved_at = version.approved_at_utc.isoformat() if version.approved_at_utc else None
    relative_score = card.get("relative_score")
    rank = card.get("rank")
    window_days = card.get("window_days", 30)
    baseline_comparison = card.get(
        "baseline_comparison",
        card.get("beats_baseline_detail", {}).get("flag")
        if isinstance(card.get("beats_baseline_detail"), dict)
        else "No better than baseline",
    )
    return {
        "target": target,
        "barangay_id": barangay_id,
        "label": "Model output (experimental, not a fire prediction)",
        "model_card_summary": version.model_card,
        "relative_score": relative_score,
        "rank": rank,
        "window": f"next {window_days} days",
        "model_version": version.version_label,
        "evaluation_date": card.get("evaluation_date"),
        "approved_at": approved_at,
        "baseline_comparison": baseline_comparison,
        "output": "approved model artifact exists",
    }


class MlPredictionViewAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str
    view: str


@router.post("/ml/predictions/view-audit")
def audit_ml_prediction_view(
    payload: MlPredictionViewAudit,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("view_dashboard_map")),
):
    write_audit(
        db,
        actor_user_id=actor.id,
        action="ml_model_output_viewed",
        entity_type="ml_prediction",
        entity_id=payload.target,
        detail={"target": payload.target, "view": payload.view},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    return {"status": "audited"}


@router.post("/notifications/mark-read")
@router.post("/alerts/read")
def mark_notifications_read(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_dashboard_map")),
):
    require_alert_tables(db)
    rows = db.execute(
        select(Alert.id, AlertRead.alert_id)
        .join(AlertRecipient, AlertRecipient.alert_id == Alert.id)
        .outerjoin(
            AlertRead,
            and_(
                AlertRead.alert_id == Alert.id,
                AlertRead.user_id == user.id,
            ),
        )
        .where(
            AlertRecipient.role == user.role,
            AlertRead.alert_id.is_(None),
        )
    ).all()
    now = utc_now()
    db.add_all(
        AlertRead(alert_id=alert_id, user_id=user.id, read_at_utc=now)
        for alert_id, _ in rows
    )
    db.commit()
    return {"updated": len(rows)}


@router.get("/alerts")
@router.get("/alerts/operational")
def list_alerts(
    status_filter: str = Query(default="active", alias="status"),
    level: str | None = Query(default=None),
    category: str = Query(default="all"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    search: str = Query(default="", max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_dashboard_map")),
):
    require_alert_tables(db)
    if status_filter not in {"active", "open", "acknowledged", "resolved", "all"}:
        raise api_error("INVALID_ALERT_STATUS", "Alert status filter is invalid.", 422)
    if level is not None and level not in {"low", "moderate", "high", "veryhigh"}:
        raise api_error("INVALID_ALERT_LEVEL", "Alert level filter is invalid.", 422)
    if category not in {"all", "critical", "warnings", "system"}:
        raise api_error("INVALID_ALERT_CATEGORY", "Alert category filter is invalid.", 422)
    if date_from is not None and date_to is not None and date_from > date_to:
        raise api_error("INVALID_ALERT_DATE_RANGE", "Start date must not exceed end date.", 422)

    conditions = [AlertRecipient.role == user.role]
    if status_filter == "active":
        conditions.append(Alert.status.in_(("open", "acknowledged")))
    elif status_filter != "all":
        conditions.append(Alert.status == status_filter)
    if level is not None:
        conditions.append(Alert.level == level)
    if date_from is not None:
        conditions.append(Alert.created_at_utc >= datetime.combine(date_from, time.min))
    if date_to is not None:
        conditions.append(
            Alert.created_at_utc < datetime.combine(date_to + timedelta(days=1), time.min)
        )
    if search.strip():
        term = f"%{search.strip()}%"
        conditions.append(
            Alert.message.ilike(term) | Alert.subject_name.ilike(term)
        )

    grouped_counts = db.execute(
        select(Alert.alert_type, Alert.level, func.count(Alert.id))
        .join(AlertRecipient, AlertRecipient.alert_id == Alert.id)
        .where(*conditions)
        .group_by(Alert.alert_type, Alert.level)
    ).all()
    counts = {"all": 0, "critical": 0, "warnings": 0, "system": 0}
    for alert_type, alert_level, count in grouped_counts:
        counts["all"] += count
        if alert_type == "system":
            counts["system"] += count
        else:
            counts["warnings"] += count
            if alert_level in {"high", "veryhigh"}:
                counts["critical"] += count

    category_conditions = []
    if category == "critical":
        category_conditions.append(Alert.level.in_(("high", "veryhigh")))
        category_conditions.append(Alert.alert_type != "system")
    elif category == "warnings":
        category_conditions.append(Alert.alert_type != "system")
    elif category == "system":
        category_conditions.append(Alert.alert_type == "system")

    page_conditions = [*conditions, *category_conditions]
    total = int(
        db.scalar(
            select(func.count(Alert.id))
            .join(AlertRecipient, AlertRecipient.alert_id == Alert.id)
            .where(*page_conditions)
        )
        or 0
    )
    acknowledging_user = aliased(User)
    rows = db.execute(
        select(Alert, AlertRead.alert_id, acknowledging_user.full_name)
        .join(AlertRecipient, AlertRecipient.alert_id == Alert.id)
        .outerjoin(
            AlertRead,
            and_(
                AlertRead.alert_id == Alert.id,
                AlertRead.user_id == user.id,
            ),
        )
        .outerjoin(
            acknowledging_user,
            acknowledging_user.id == Alert.acknowledged_by_user_id,
        )
        .where(*page_conditions)
        .order_by(Alert.created_at_utc.desc(), Alert.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [
            serialize_alert(alert, read_id is not None, acknowledged_by)
            for alert, read_id, acknowledged_by in rows
        ],
        "counts": counts,
        "unread_count": _unread_alert_count(db, user),
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": (total + page_size - 1) // page_size,
        },
    }


def serialize_alert(
    alert: Alert,
    is_read: bool,
    acknowledged_by: str | None,
) -> dict[str, Any]:
    def iso_utc(value: datetime | None) -> str | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC).isoformat()

    return {
        "id": str(alert.id),
        "type": alert.alert_type,
        "rule": alert.rule_key,
        "subject": {
            "type": alert.subject_type,
            "id": alert.subject_id,
            "name": alert.subject_name,
        },
        "area": alert.subject_name,
        "areaId": str(alert.subject_id) if alert.subject_id is not None else None,
        "level": alert.level,
        "score": float(alert.risk_value),
        "threshold": alert.threshold_value,
        "message": alert.message,
        "createdAt": iso_utc(alert.created_at_utc),
        "status": alert.status,
        "read": is_read,
        "acknowledged": alert.acknowledged_at_utc is not None,
        "acknowledgedBy": acknowledged_by,
        "acknowledgedAt": iso_utc(alert.acknowledged_at_utc),
        "acknowledgmentNote": alert.acknowledgment_note,
        "resolvedAt": iso_utc(alert.resolved_at_utc),
        "topFactors": [],
    }


def _visible_alert(db: Session, alert_id: int, user: User) -> Alert:
    alert = db.get(Alert, alert_id)
    if alert is None or db.scalar(
        select(AlertRecipient.alert_id).where(
            AlertRecipient.alert_id == alert_id,
            AlertRecipient.role == user.role,
        )
    ) is None:
        raise api_error("ALERT_NOT_FOUND", "Alert not found.", 404)
    return alert


def _mark_alert_read(db: Session, alert_id: int, user_id: int) -> bool:
    if db.get(AlertRead, (alert_id, user_id)) is not None:
        return False
    db.add(AlertRead(alert_id=alert_id, user_id=user_id, read_at_utc=utc_now()))
    return True


@router.post("/alerts/{alert_id}/read")
def mark_alert_read(
    alert_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_dashboard_map")),
):
    require_alert_tables(db)
    _visible_alert(db, alert_id, user)
    updated = _mark_alert_read(db, alert_id, user.id)
    db.commit()
    return {"read": True, "updated": updated}


class AcknowledgeAlertPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=2000)


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge_alert(
    alert_id: int,
    request: Request,
    payload: AcknowledgeAlertPayload | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_dashboard_map")),
):
    require_alert_tables(db)
    alert = _visible_alert(db, alert_id, user)
    if alert.status == "resolved":
        raise api_error("ALERT_ALREADY_RESOLVED", "Resolved alerts cannot be acknowledged.", 409)
    changed = alert.status == "open"
    if changed:
        alert.status = "acknowledged"
        alert.acknowledged_by_user_id = user.id
        alert.acknowledged_at_utc = utc_now()
        alert.acknowledgment_note = (
            payload.note.strip()
            if payload is not None and payload.note
            else None
        )
        write_audit(
            db,
            actor_user_id=user.id,
            action="alert_acknowledged",
            entity_type="alert",
            entity_id=str(alert.id),
            detail={"level": alert.level, "subject": alert.subject_name},
            ip_address=request.client.host if request.client else None,
        )
    _mark_alert_read(db, alert.id, user.id)
    db.commit()
    return {"item": serialize_alert(alert, True, user.full_name)}


@router.post("/alerts/{alert_id}/resolve")
def resolve_alert(
    alert_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("view_dashboard_map")),
):
    require_alert_tables(db)
    alert = _visible_alert(db, alert_id, user)
    if alert.status != "resolved":
        alert.status = "resolved"
        alert.active_key = None
        alert.resolved_by_user_id = user.id
        alert.resolved_at_utc = utc_now()
        write_audit(
            db,
            actor_user_id=user.id,
            action="alert_resolved",
            entity_type="alert",
            entity_id=str(alert.id),
            detail={"level": alert.level, "subject": alert.subject_name},
            ip_address=request.client.host if request.client else None,
        )
    _mark_alert_read(db, alert.id, user.id)
    db.commit()
    return {"item": serialize_alert(alert, True, None)}


class AlertRulesPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    moderateThreshold: int = Field(ge=0, le=100)
    highThreshold: int = Field(ge=0, le=100)
    veryHighThreshold: int = Field(ge=0, le=100)
    channels: dict[str, bool]
    emailMinimumSeverity: Literal["high", "critical"] = "high"
    emailCooldownHours: Literal[1, 6, 12, 24] = 6
    quietHours: bool
    recipients: dict[str, bool]

    @model_validator(mode="after")
    def validate_order_and_keys(self):
        if not (
            self.moderateThreshold < self.highThreshold < self.veryHighThreshold
        ):
            raise ValueError("Risk thresholds must be strictly increasing.")
        if set(self.channels) != {"inApp", "email", "sms"}:
            raise ValueError("All notification channels must be specified.")
        if set(self.recipients) != {"admin", "prevention", "operations", "analyst"}:
            raise ValueError("All recipient roles must be specified.")
        return self


@router.get("/alerts/rules")
def get_alert_rules(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    return {**alert_rules(db), "emailConfigured": EMAIL_ENABLED}


@router.put("/alerts/rules")
def put_alert_rules(
    payload: AlertRulesPayload,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("alert_rules")),
):
    saved = db.get(AlertRuleSetting, 1)
    before = alert_rules(db)
    after = payload.model_dump()
    if saved is None:
        saved = AlertRuleSetting(id=1, settings=after, updated_by_user_id=actor.id)
        db.add(saved)
    else:
        saved.settings = after
        saved.updated_by_user_id = actor.id
    if before != after:
        write_audit(
            db,
            actor_user_id=actor.id,
            action="alert_rules_updated",
            entity_type="alert_rule_settings",
            entity_id="1",
            detail={"before": before, "after": after},
            ip_address=request.client.host if request.client else None,
        )
    db.commit()
    if before != after:
        background_tasks.add_task(evaluate_alerts_background, db.get_bind())
    return after


@router.post("/alerts/rules/test-email")
def post_alert_test_email(
    actor: User = Depends(require_permission("alert_rules")),
):
    if actor.role != "admin":
        raise error("FORBIDDEN", "Only administrators can send a test email.", 403)
    if not EMAIL_ENABLED:
        raise error("EMAIL_NOT_CONFIGURED", "Email is not configured on the server.", 503)
    try:
        send_test_email(actor.email)
    except Exception as exc:
        smtp_code, smtp_message = smtp_exception_details(exc)
        logger.error(
            "Test email failed: type=%s code=%s message=%s",
            type(exc).__name__,
            smtp_code,
            smtp_message,
        )
        raise error(
            "EMAIL_SEND_FAILED",
            "Test email could not be sent. Check the server email settings.",
            502,
        )
    return {
        "message": (
            "Test email written to logs/email_outbox.log."
            if EMAIL_MODE == "log"
            else "Test email sent."
        )
    }


@router.get("/stations")
@router.get("/map/stations")
def list_stations(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    return {"stations": station_payload(db)}


class StationCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=160)
    station_code: str | None = Field(default=None, max_length=48)
    address: str | None = Field(default=None, max_length=255)
    barangay_id: int | None = Field(default=None, gt=0)
    latitude: float | None = None
    longitude: float | None = None

    @model_validator(mode="after")
    def normalize_and_validate_location(self):
        self.name = self.name.strip() if self.name else self.name
        self.station_code = self.station_code.strip() if self.station_code else None
        self.address = self.address.strip() if self.address else None
        return self


class StationUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=160)
    station_code: str | None = Field(default=None, max_length=48)
    address: str | None = Field(default=None, max_length=255)
    barangay_id: int | None = Field(default=None, gt=0)
    latitude: float | None = None
    longitude: float | None = None

    @model_validator(mode="after")
    def normalize_and_validate_fields(self):
        if self.name is not None:
            self.name = self.name.strip()
        if self.station_code is not None:
            self.station_code = self.station_code.strip() or None
        if self.address is not None:
            self.address = self.address.strip() or None
        return self


def validate_station_code(
    db: Session,
    station_code: str | None,
    *,
    exclude_station_id: int | None = None,
) -> None:
    if not station_code:
        return
    query = select(Station).where(func.lower(Station.station_code) == station_code.casefold())
    if exclude_station_id is not None:
        query = query.where(Station.id != exclude_station_id)
    if db.scalar(query) is not None:
        raise api_error("STATION_CODE_EXISTS", "A station with this code already exists.", 409)


def validate_station_barangay(db: Session, barangay_id: int | None) -> None:
    if barangay_id is not None and db.get(Barangay, barangay_id) is None:
        raise api_error("BARANGAY_NOT_FOUND", "The selected barangay was not found.", 404)


def validate_station_coordinates(latitude: float, longitude: float) -> None:
    if not (
        TACLOBAN_LATITUDE_BOUNDS[0] <= latitude <= TACLOBAN_LATITUDE_BOUNDS[1]
        and TACLOBAN_LONGITUDE_BOUNDS[0] <= longitude <= TACLOBAN_LONGITUDE_BOUNDS[1]
    ):
        raise api_error(
            "STATION_OUTSIDE_TACLOBAN",
            "Station coordinates must be inside Tacloban City.",
            422,
        )


@router.post("/stations", status_code=201)
def create_station(
    payload: StationCreatePayload,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("station_planning")),
):
    name = payload.name.strip() if payload.name else ""
    if not name:
        raise api_error("STATION_NAME_REQUIRED", "Station name is required.", 422)
    if payload.latitude is None or payload.longitude is None:
        raise api_error(
            "STATION_LOCATION_REQUIRED",
            "Station latitude and longitude are required.",
            422,
        )
    validate_station_coordinates(payload.latitude, payload.longitude)
    validate_station_code(db, payload.station_code)
    validate_station_barangay(db, payload.barangay_id)
    station = Station(
        name=name,
        station_code=payload.station_code,
        address=payload.address,
        barangay_id=payload.barangay_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
        is_operational=True,
    )
    db.add(station)
    try:
        db.flush()
        write_audit(
            db,
            actor_user_id=actor.id,
            action="station_created",
            entity_type="station",
            entity_id=str(station.id),
            detail={"name": station.name, "station_code": station.station_code},
            ip_address=request.client.host if request.client else None,
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise api_error("STATION_CODE_EXISTS", "A station with this code already exists.", 409) from error
    db.refresh(station)
    return {"station": next(item for item in station_payload(db) if item["id"] == str(station.id))}


@router.patch("/stations/{station_id}")
def update_station(
    station_id: int,
    payload: StationUpdatePayload,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("station_planning")),
):
    station = db.get(Station, station_id)
    if station is None:
        raise api_error("STATION_NOT_FOUND", "Station not found.", 404)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise api_error("EMPTY_STATION_UPDATE", "Provide at least one station field to update.", 422)
    if "name" in changes:
        changes["name"] = changes["name"].strip() if changes["name"] else ""
        if not changes["name"]:
            raise api_error("STATION_NAME_REQUIRED", "Station name is required.", 422)
    if ("latitude" in changes) != ("longitude" in changes):
        raise api_error(
            "STATION_LOCATION_PAIR_REQUIRED",
            "Provide both latitude and longitude when moving a station.",
            422,
        )
    validate_station_code(
        db,
        changes.get("station_code", station.station_code),
        exclude_station_id=station_id,
    )
    validate_station_barangay(db, changes.get("barangay_id", station.barangay_id))
    latitude = changes.get("latitude", station.latitude)
    longitude = changes.get("longitude", station.longitude)
    if latitude is None or longitude is None:
        raise api_error(
            "STATION_LOCATION_REQUIRED",
            "Station latitude and longitude are required.",
            422,
        )
    validate_station_coordinates(float(latitude), float(longitude))
    for field, value in changes.items():
        if field in {"latitude", "longitude"} and value is None:
            raise api_error(
                "STATION_LOCATION_REQUIRED",
                "Station latitude and longitude are required.",
                422,
            )
        setattr(station, field, value)
    try:
        write_audit(
            db,
            actor_user_id=actor.id,
            action="station_updated",
            entity_type="station",
            entity_id=str(station.id),
            detail={"fields": sorted(changes)},
            ip_address=request.client.host if request.client else None,
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise api_error("STATION_CODE_EXISTS", "A station with this code already exists.", 409) from error
    db.refresh(station)
    return {"station": next(item for item in station_payload(db) if item["id"] == str(station.id))}


@router.post("/stations/{station_id}/deactivate")
def deactivate_station(
    station_id: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("station_planning")),
):
    station = db.get(Station, station_id)
    if station is None:
        raise api_error("STATION_NOT_FOUND", "Station not found.", 404)
    if station.is_operational is not False:
        station.is_operational = False
        write_audit(
            db,
            actor_user_id=actor.id,
            action="station_deactivated",
            entity_type="station",
            entity_id=str(station.id),
            detail={"name": station.name},
            ip_address=request.client.host if request.client else None,
        )
        db.commit()
    db.refresh(station)
    return {"station": next(item for item in station_payload(db) if item["id"] == str(station.id))}


@router.get("/coverage")
def get_coverage(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    station_rows = db.scalars(select(Station).order_by(Station.name.asc())).all()
    barangays = db.scalars(select(Barangay).order_by(Barangay.name.asc())).all()
    coverage = calculate_coverage(barangays, station_rows)
    return {
        "stations": station_payload(db),
        **coverage,
    }


class StationPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


@router.post("/coverage/stations/plan")
def plan_station_coverage(
    payload: StationPlanRequest,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("station_planning")),
):
    stations = db.scalar(select(func.count()).select_from(Station)) or 0
    return {
        "available": False,
        "coverage_score": None,
        "reason": (
            "Station coverage cannot be calculated without station records."
            if not stations
            else "Response-area data is not configured."
        ),
        "requested_location": {"lat": payload.lat, "lng": payload.lng},
    }


def coordinates_are_mock(value: dict | list | None) -> bool:
    if isinstance(value, dict):
        return bool(value.get("coordinates") or value.get("coords_are_mock"))
    if isinstance(value, list):
        return "coordinates" in value or "coords_are_mock" in value
    return False


@router.get("/map/incidents")
def list_map_incidents(
    start_year: int | None = Query(default=None, ge=1900, le=2200),
    end_year: int | None = Query(default=None, ge=1900, le=2200),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    if start_year is not None and end_year is not None and start_year > end_year:
        raise api_error("INVALID_YEAR_RANGE", "Start year must not exceed end year.", 422)
    names = {
        row.id: row.name
        for row in db.scalars(select(Barangay)).all()
        if row.name.strip().casefold() != "unknown"
    }
    records = db.scalars(
        select(Incident).order_by(Incident.incident_datetime_utc.asc(), Incident.id.asc())
    ).all()
    items = []
    for record in records:
        local = manila_datetime(record.incident_datetime_utc)
        if start_year is not None and (local is None or local.year < start_year):
            continue
        if end_year is not None and (local is None or local.year > end_year):
            continue
        items.append(
            {
                "id": record.incident_id,
                "barangay": names.get(record.barangay_id),
                "locationText": record.location_text,
                "date": local.date().isoformat() if local else None,
                "time": local.strftime("%H:%M") if local else None,
                "lat": float(record.latitude) if record.latitude is not None else None,
                "lng": float(record.longitude) if record.longitude is not None else None,
                "class": record.fire_class,
                "severity": record.severity,
                "coordinatesAreMock": coordinates_are_mock(record.mock_fields),
            }
        )
    return {
        "items": items,
        "start_year": start_year,
        "end_year": end_year,
        "note": "Mock coordinates are explicitly marked." if any(item["coordinatesAreMock"] for item in items) else "",
    }


@router.get("/map/risk")
def list_map_risk(
    years: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    result = compute_baseline_risk(db, years=years)
    geometry_by_id: dict[int, Any] = {}
    for barangay in db.scalars(select(Barangay)).all():
        if barangay.name.strip().casefold() == "unknown" or barangay.boundary_geojson is None:
            continue
        geometry = barangay.boundary_geojson
        if isinstance(geometry, str):
            try:
                geometry = json.loads(geometry)
            except json.JSONDecodeError:
                continue
        geometry_by_id[barangay.id] = geometry
    for item in result["items"]:
        item["geometry"] = geometry_by_id.get(item["barangay_id"])
    return {
        "items": result["items"],
        "analysis_window": result["analysis_window"],
        "formula_version": result["formula_version"],
        "data_as_of": result["data_as_of"],
        "note": result["note"],
    }


@router.get("/map/forecast")
def map_forecast(
    day: int = Query(default=0, ge=0, le=7),
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    return {
        "available": False,
        "status": "no_forecast_available",
        "message": "No forecast available.",
        "day": day,
    }


@router.get("/risk/forecast/{day}")
def legacy_risk_forecast(
    day: int,
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    return {
        "available": False,
        "status": "no_forecast_available",
        "message": "No forecast available.",
        "day": day,
    }


class ReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: dict[str, Any] | None = None
    title: str | None = None
    dateStart: str | None = None
    dateEnd: str | None = None
    areaId: int | str | None = None
    sections: list[str] | None = None
    generatedBy: str | None = None


def parse_report_date(value: Any, field: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise api_error("INVALID_REPORT_DATE", f"{field} must use YYYY-MM-DD.", 422)


def report_records(db: Session, settings: dict[str, Any]) -> list[Incident]:
    start_date = parse_report_date(settings.get("dateStart"), "dateStart")
    end_date = parse_report_date(settings.get("dateEnd"), "dateEnd")
    if start_date and end_date and start_date > end_date:
        raise api_error("INVALID_REPORT_WINDOW", "Report start date must not exceed end date.", 422)
    records = list(db.scalars(select(Incident)).all())
    selected = []
    for record in records:
        local = manila_datetime(record.incident_datetime_utc)
        if start_date and (local is None or local.date() < start_date):
            continue
        if end_date and (local is None or local.date() > end_date):
            continue
        selected.append(record)
    area_id = settings.get("areaId")
    if area_id:
        try:
            normalized_area_id = int(area_id)
        except (TypeError, ValueError):
            raise api_error("INVALID_REPORT_AREA", "Report area is invalid.", 422)
        if db.get(Barangay, normalized_area_id) is None:
            raise api_error("INVALID_REPORT_AREA", "Report area is invalid.", 422)
        selected = [
            record
            for record in selected
            if record.barangay_id == normalized_area_id
        ]
    return selected


def report_file_name(title: str, report_id: int) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-") or "sigatacloban-report"
    return f"{slug[:100]}-{report_id}.pdf"


def serialize_report(
    report: GeneratedReport,
    db: Session,
    *,
    include_snapshot: bool = False,
) -> dict[str, Any]:
    user = db.get(User, report.created_by_user_id) if report.created_by_user_id else None
    created = report.created_at_utc
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return {
        "id": str(report.id),
        "title": report.title,
        "fileName": report.file_name,
        "sizeLabel": (
            f"{len(report.pdf_bytes) / 1024:.1f} KB"
            if report.pdf_bytes
            else "—"
        ),
        "generatedBy": user.full_name if user else "Former user",
        "generatedAt": created.isoformat(),
        "settings": report.settings,
        **({"snapshot": report.snapshot_json} if include_snapshot else {}),
    }


def normalized_report_settings(payload: ReportCreate) -> dict[str, Any]:
    settings = dict(payload.settings or {})
    direct_values = {
        "title": payload.title,
        "dateStart": payload.dateStart,
        "dateEnd": payload.dateEnd,
        "areaId": payload.areaId,
    }
    for key, value in direct_values.items():
        if value is not None:
            settings[key] = value
    if payload.sections is not None:
        settings["sections"] = payload.sections

    title = str(settings.get("title") or "").strip()
    if len(title) > 255:
        raise api_error("INVALID_REPORT_TITLE", "Report title must be 255 characters or fewer.", 422)
    if not title:
        title = "Tacloban City Fire Risk Assessment"

    sections = settings.get("sections", DEFAULT_REPORT_SECTIONS)
    if not isinstance(sections, list) or any(
        not isinstance(section, str) or section not in REPORT_SECTION_LABELS
        for section in sections
    ):
        raise api_error("INVALID_REPORT_SECTIONS", "Report sections contain an unsupported value.", 422)

    start_date = parse_report_date(settings.get("dateStart"), "dateStart")
    end_date = parse_report_date(settings.get("dateEnd"), "dateEnd")
    if start_date is None and end_date is None:
        start, end = last_full_month_range()
        settings["dateStart"] = start
        settings["dateEnd"] = end
    elif start_date and end_date and start_date > end_date:
        raise api_error("INVALID_REPORT_WINDOW", "Report start date must not exceed end date.", 422)

    area_id = settings.get("areaId")
    if area_id not in (None, ""):
        try:
            settings["areaId"] = str(int(area_id))
        except (TypeError, ValueError):
            raise api_error("INVALID_REPORT_AREA", "Report area is invalid.", 422)
    else:
        settings["areaId"] = ""

    settings["title"] = title
    settings["sections"] = list(dict.fromkeys(sections))
    return settings


@router.get("/reports")
def list_reports(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("generate_reports")),
):
    reports = db.scalars(
        select(GeneratedReport).order_by(GeneratedReport.created_at_utc.desc(), GeneratedReport.id.desc())
    ).all()
    return {"items": [serialize_report(report, db) for report in reports]}


@router.get("/reports/{report_id}")
def get_report(
    report_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("generate_reports")),
):
    report = db.get(GeneratedReport, report_id)
    if report is None:
        raise api_error("REPORT_NOT_FOUND", "Report not found.", 404)
    return serialize_report(report, db, include_snapshot=True)


@router.post("/reports", status_code=201)
def create_report(
    payload: ReportCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("generate_reports")),
):
    settings = normalized_report_settings(payload)
    title = settings["title"]
    records = report_records(db, settings)
    snapshot = build_report_snapshot(db, settings, records)
    pdf_bytes = render_report_pdf(snapshot)
    report = GeneratedReport(
        created_by_user_id=actor.id,
        title=title,
        file_name="",
        settings=settings,
        snapshot_json=snapshot,
        pdf_bytes=pdf_bytes,
        created_at_utc=utc_now(),
    )
    db.add(report)
    db.flush()
    report.file_name = report_file_name(title, report.id)
    db.commit()
    db.refresh(report)
    return serialize_report(report, db, include_snapshot=True)


@router.delete("/reports/{report_id}", status_code=204)
def delete_report(
    report_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("generate_reports")),
):
    report = db.get(GeneratedReport, report_id)
    if report is None:
        raise api_error("REPORT_NOT_FOUND", "Report not found.", 404)
    if actor.role != "admin" and report.created_by_user_id != actor.id:
        raise api_error("FORBIDDEN", "You can only delete reports you created.", 403)
    db.delete(report)
    db.commit()
    return Response(status_code=204)


@router.get("/reports/{report_id}/pdf")
def download_report_pdf(
    report_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("generate_reports")),
):
    report = db.get(GeneratedReport, report_id)
    if report is None:
        raise api_error("REPORT_NOT_FOUND", "Report not found.", 404)
    if not report.pdf_bytes:
        raise api_error(
            "REPORT_FILE_UNAVAILABLE",
            "The stored PDF is unavailable for this report.",
            409,
        )
    return Response(
        content=report.pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{report.file_name}"'},
    )
