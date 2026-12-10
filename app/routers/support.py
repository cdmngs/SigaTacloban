from __future__ import annotations

from datetime import date, datetime, timezone
import json
import re
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import utc_now, write_audit
from app.config import TACLOBAN_LATITUDE_BOUNDS, TACLOBAN_LONGITUDE_BOUNDS
from app.coverage import calculate_coverage
from app.db import get_db
from app.deps import require_permission
from app.models import (
    AlertRuleSetting,
    Barangay,
    GeneratedReport,
    Incident,
    Station,
    User,
    WhatIfScenario,
    MlModelVersion,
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


router = APIRouter(tags=["application features"])
MANILA = ZoneInfo("Asia/Manila")
UTC = timezone.utc

DEFAULT_ALERT_RULES: dict[str, Any] = {
    "moderateThreshold": 40,
    "highThreshold": 60,
    "veryHighThreshold": 80,
    "channels": {"inApp": True, "email": False, "sms": False},
    "quietHours": False,
    "recipients": {
        "admin": True,
        "prevention": True,
        "operations": True,
        "analyst": False,
    },
}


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
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    return {"items": []}


@router.get("/models/evaluation")
def get_model_evaluation(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("model_evaluation")),
):
    require_ml_tables(db)
    versions = db.scalars(
        select(MlModelVersion).order_by(MlModelVersion.id.asc())
    ).all()
    return {
        "models": [],
        "fileName": "",
        "uploadedRecords": 0,
        "steps": [],
        "note": "No validated model evaluation is available.",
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
    barangay_id: int,
    db: Session = Depends(get_db),
    _actor: User = Depends(require_permission("view_dashboard_map")),
):
    require_ml_tables(db)
    if target not in {"barangay_risk", "severity", "response_time"}:
        raise api_error("INVALID_ML_TARGET", "Unknown ML target.", 422)
    version = db.scalar(
        select(MlModelVersion)
        .join(MlRun, MlModelVersion.run_id == MlRun.id)
        .where(MlRun.target == target, MlModelVersion.status == "approved")
        .order_by(MlModelVersion.approved_at_utc.desc(), MlModelVersion.id.desc())
        .limit(1)
    )
    if version is None:
        raise api_error("NO_APPROVED_MODEL", "No approved model.", 404)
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
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    return {"updated": 0}


@router.get("/alerts")
@router.get("/alerts/operational")
def list_alerts(
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    return {"items": []}


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge_alert(
    alert_id: str,
    _user: User = Depends(require_permission("view_dashboard_map")),
):
    del alert_id
    raise api_error("ALERT_NOT_FOUND", "Alert not found.", 404)


class AlertRulesPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    moderateThreshold: int = Field(ge=0, le=100)
    highThreshold: int = Field(ge=0, le=100)
    veryHighThreshold: int = Field(ge=0, le=100)
    channels: dict[str, bool]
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
    saved = db.get(AlertRuleSetting, 1)
    return saved.settings if saved else DEFAULT_ALERT_RULES


@router.put("/alerts/rules")
def put_alert_rules(
    payload: AlertRulesPayload,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("alert_rules")),
):
    saved = db.get(AlertRuleSetting, 1)
    if saved is None:
        saved = AlertRuleSetting(id=1, settings=payload.model_dump(), updated_by_user_id=actor.id)
        db.add(saved)
    else:
        saved.settings = payload.model_dump()
        saved.updated_by_user_id = actor.id
    db.commit()
    return saved.settings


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
