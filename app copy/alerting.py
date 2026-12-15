from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from threading import Lock
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app.audit import utc_now
from app.db import SessionLocal
from app.models import (
    Alert,
    AlertRecipient,
    AlertRiskState,
    AlertRuleSetting,
)
from app.services.email import dispatch_email_deliveries, queue_alert_deliveries


logger = logging.getLogger(__name__)
ALERT_EVALUATION_INTERVAL_SECONDS = 300
_EVALUATION_LOCK = Lock()

DEFAULT_ALERT_RULES: dict[str, Any] = {
    "moderateThreshold": 40,
    "highThreshold": 60,
    "veryHighThreshold": 80,
    "channels": {"inApp": True, "email": False, "sms": False},
    "emailMinimumSeverity": "high",
    "emailCooldownHours": 6,
    "quietHours": False,
    "recipients": {
        "admin": True,
        "prevention": True,
        "operations": True,
        "analyst": False,
    },
}
LEVEL_ORDER = {"low": 0, "moderate": 1, "high": 2, "veryhigh": 3}
LEVEL_LABELS = {
    "low": "Low",
    "moderate": "Moderate",
    "high": "High",
    "veryhigh": "Very high",
}


def alert_rules(db: Session) -> dict[str, Any]:
    saved = db.get(AlertRuleSetting, 1)
    if saved is None:
        return {
            **DEFAULT_ALERT_RULES,
            "channels": dict(DEFAULT_ALERT_RULES["channels"]),
            "recipients": dict(DEFAULT_ALERT_RULES["recipients"]),
        }
    return {
        **DEFAULT_ALERT_RULES,
        **saved.settings,
        "channels": {
            **DEFAULT_ALERT_RULES["channels"],
            **saved.settings.get("channels", {}),
        },
        "recipients": {
            **DEFAULT_ALERT_RULES["recipients"],
            **saved.settings.get("recipients", {}),
        },
    }


def alert_level(score: float | None, rules: dict[str, Any]) -> str:
    if score is None:
        return "low"
    if score >= rules["veryHighThreshold"]:
        return "veryhigh"
    if score >= rules["highThreshold"]:
        return "high"
    if score >= rules["moderateThreshold"]:
        return "moderate"
    return "low"


def require_alert_tables(db: Session) -> None:
    required = {
        "alerts",
        "alert_recipients",
        "alert_reads",
        "alert_risk_states",
    }
    existing = set(inspect(db.get_bind()).get_table_names())
    if not required.issubset(existing):
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": {
                    "code": "ALERT_TABLES_NOT_MIGRATED",
                    "message": "Alert tables are not migrated; run scripts/migrate.py.",
                }
            },
        )


def _resolve_alert(alert: Alert, now) -> None:
    alert.status = "resolved"
    alert.active_key = None
    alert.resolved_at_utc = now


def create_alert_notification(
    db: Session,
    *,
    alert_type: str,
    rule_key: str,
    subject_type: str,
    subject_id: int,
    subject_name: str,
    level: str,
    risk_value: float,
    threshold_value: int,
    message: str,
    status: str,
    active_key: str | None,
    recipients: list[str],
    created_at_utc: datetime,
    resolved_at_utc: datetime | None = None,
) -> Alert:
    alert = Alert(
        alert_type=alert_type,
        rule_key=rule_key,
        subject_type=subject_type,
        subject_id=subject_id,
        subject_name=subject_name,
        level=level,
        risk_value=risk_value,
        threshold_value=threshold_value,
        message=message,
        status=status,
        active_key=active_key,
        created_at_utc=created_at_utc,
        resolved_at_utc=resolved_at_utc,
    )
    db.add(alert)
    db.flush()
    db.add_all(
        AlertRecipient(alert_id=alert.id, role=role)
        for role in dict.fromkeys(recipients)
    )
    return alert


def evaluate_alerts(db: Session) -> dict[str, int]:
    from app.routers.incidents import compute_baseline_risk

    with _EVALUATION_LOCK:
        require_alert_tables(db)
        rules = alert_rules(db)
        recipients = [
            role
            for role, enabled in rules["recipients"].items()
            if enabled and role in {"admin", "prevention", "operations", "analyst"}
        ]
        in_app_enabled = bool(rules["channels"]["inApp"])
        baseline = compute_baseline_risk(db)
        created = 0
        resolved = 0
        queued_email_ids: list[int] = []
        now = utc_now()

        for item in baseline["items"]:
            barangay_id = int(item["barangay_id"])
            score_value = item.get("risk_index")
            score = float(score_value) if score_value is not None else None
            level = alert_level(score, rules)
            threshold = (
                rules["moderateThreshold"]
                if level == "moderate"
                else rules["highThreshold"]
                if level == "high"
                else rules["veryHighThreshold"]
                if level == "veryhigh"
                else 0
            )
            state = db.get(AlertRiskState, barangay_id, with_for_update=True)
            active_alerts = db.scalars(
                select(Alert)
                .where(
                    Alert.subject_type == "barangay",
                    Alert.subject_id == barangay_id,
                    Alert.status.in_(("open", "acknowledged")),
                )
                .order_by(Alert.created_at_utc.asc(), Alert.id.asc())
                .with_for_update()
            ).all()
            current_alerts = []
            for alert in active_alerts:
                if level == "low" or alert.level != level or current_alerts:
                    _resolve_alert(alert, now)
                    resolved += 1
                else:
                    current_alerts.append(alert)

            if state is None:
                state = AlertRiskState(
                    barangay_id=barangay_id,
                    current_level=level,
                    current_risk=score,
                    in_app_enabled=in_app_enabled,
                    evaluated_at_utc=now,
                )
                db.add(state)
                previous_level = None
                previously_enabled = False
                last_alerted_level = None
            else:
                previous_level = state.current_level
                previously_enabled = state.in_app_enabled
                last_alerted_level = state.last_alerted_level
                state.current_level = level
                state.current_risk = score
                state.in_app_enabled = in_app_enabled
                state.evaluated_at_utc = now

            if current_alerts:
                active_alert = current_alerts[0]
                active_alert.active_key = f"barangay:{barangay_id}:{level}"
                last_alerted_level = level
            elif (
                level != "low"
                and in_app_enabled
                and recipients
                and (
                    previous_level is None
                    or level != previous_level
                    or not previously_enabled
                    or last_alerted_level != level
                )
            ):
                message = (
                    f"{LEVEL_LABELS[level]} fire-risk alert for {item['barangay']}: "
                    f"risk score {score:.2f} crossed the {threshold} threshold."
                )
                alert = create_alert_notification(
                    db,
                    alert_type="risk alert",
                    rule_key=f"risk_{level}",
                    subject_type="barangay",
                    subject_id=barangay_id,
                    subject_name=str(item["barangay"]),
                    level=level,
                    risk_value=score,
                    threshold_value=threshold,
                    message=message,
                    status="open",
                    active_key=f"barangay:{barangay_id}:{level}",
                    recipients=recipients,
                    created_at_utc=now,
                )
                queued_email_ids.extend(queue_alert_deliveries(db, alert, rules))
                created += 1
                last_alerted_level = level

            state.last_alerted_level = last_alerted_level

        db.commit()
        dispatch_email_deliveries(queued_email_ids, db.get_bind())
        return {
            "evaluated": len(baseline["items"]),
            "created": created,
            "resolved": resolved,
        }


def evaluate_alerts_background(bind: Engine | Connection | None = None) -> None:
    if bind is None and SessionLocal is None:
        logger.error("Scheduled alert evaluation skipped: DATABASE_URL is not set.")
        return
    factory = SessionLocal if bind is None else sessionmaker(bind=bind)
    if factory is None:
        logger.error("Scheduled alert evaluation skipped: DATABASE_URL is not set.")
        return
    with factory() as db:
        try:
            evaluate_alerts(db)
        except Exception:
            db.rollback()
            logger.exception("Alert evaluation failed.")


async def alert_evaluation_loop() -> None:
    while True:
        await asyncio.sleep(ALERT_EVALUATION_INTERVAL_SECONDS)
        await asyncio.to_thread(evaluate_alerts_background)
