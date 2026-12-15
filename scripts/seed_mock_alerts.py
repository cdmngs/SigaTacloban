from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.alerting import alert_rules, create_alert_notification, require_alert_tables
from app.audit import utc_now
from app.config import EMAIL_INCLUDE_MOCK_ALERTS
from app.db import SessionLocal
from app.models import Alert, AlertRead, AlertRecipient, Barangay, Incident, User
from app.services.email import dispatch_email_deliveries, queue_alert_deliveries


MOCK_SOURCE = "MOCK-ALERT-SEED"
MOCK_MESSAGE_PREFIX = "[MOCK ALERT SEED]"


@dataclass(frozen=True)
class MockAlert:
    incident_id: str
    barangay_name: str
    severity: str
    incident_status: str
    hours_ago: int
    level: str
    score: float
    threshold: int
    alert_status: str
    is_read: bool

    @property
    def rule_key(self) -> str:
        return f"mock_seed_{self.incident_id.rsplit('-', 1)[-1].lower()}"


MOCK_ALERTS = (
    MockAlert(
        "MOCK-ALERT-BRG79", "Brgy. 79", "High", "active", 2,
        "high", 72.0, 60, "open", False,
    ),
    MockAlert(
        "MOCK-ALERT-BRG77", "Brgy. 77", "Moderate", "active", 8,
        "moderate", 50.0, 40, "open", False,
    ),
    MockAlert(
        "MOCK-ALERT-BRG97", "Brgy. 97", "Low", "resolved", 24,
        "low", 20.0, 0, "resolved", True,
    ),
    MockAlert(
        "MOCK-ALERT-BRG42", "Brgy. 42", "High", "under investigation", 48,
        "high", 68.0, 60, "open", True,
    ),
)


def _barangays_by_name(db: Session) -> dict[str, Barangay]:
    names = {item.barangay_name for item in MOCK_ALERTS}
    barangays = db.scalars(select(Barangay).where(Barangay.name.in_(names))).all()
    result = {barangay.name: barangay for barangay in barangays}
    missing = sorted(names - result.keys())
    if missing:
        raise RuntimeError(
            "Required barangays are missing from the database: " + ", ".join(missing)
        )
    return result


def _existing_mock_incidents(db: Session) -> dict[str, Incident]:
    incident_ids = [item.incident_id for item in MOCK_ALERTS]
    incidents = db.scalars(
        select(Incident).where(Incident.incident_id.in_(incident_ids))
    ).all()
    result = {incident.incident_id: incident for incident in incidents}
    for spec in MOCK_ALERTS:
        incident = result.get(spec.incident_id)
        if incident is not None and incident.source_filename != MOCK_SOURCE:
            raise RuntimeError(
                f"Refusing to overwrite incident ID {spec.incident_id}; "
                "it is not marked as created by this mock seeder."
            )
    return result


def _incident_for(
    spec: MockAlert,
    barangay_id: int,
    now: datetime,
) -> Incident:
    return Incident(
        incident_id=spec.incident_id,
        source_filename=MOCK_SOURCE,
        barangay_id=barangay_id,
        incident_datetime_utc=now - timedelta(hours=spec.hours_ago),
        severity=spec.severity,
        notes=f"Mock seed status: {spec.incident_status}.",
        mock_fields={"incident_datetime_utc": True, "severity": True},
    )


def _find_seed_alert(
    db: Session,
    spec: MockAlert,
    barangay_id: int,
) -> Alert | None:
    candidates = db.scalars(
        select(Alert).where(
            Alert.rule_key == spec.rule_key,
            Alert.subject_id == barangay_id,
        )
    ).all()
    marked = [
        alert
        for alert in candidates
        if alert.message.startswith(MOCK_MESSAGE_PREFIX)
        and alert.subject_type == "mock_barangay"
    ]
    if len(marked) > 1:
        raise RuntimeError(
            f"Multiple mock alerts exist for {spec.incident_id}; refusing to duplicate."
        )
    if candidates and not marked:
        raise RuntimeError(
            f"Refusing to reuse alert rule key {spec.rule_key}; "
            "the existing alert is not marked as mock."
        )
    return marked[0] if marked else None


def seed_mock_alerts(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    require_alert_tables(db)
    now = now or utc_now()
    barangays = _barangays_by_name(db)
    incidents = _existing_mock_incidents(db)
    rules = alert_rules(db)
    recipients = [
        role
        for role, enabled in rules["recipients"].items()
        if enabled and role in {"admin", "prevention", "operations", "analyst"}
    ]
    if not rules["channels"]["inApp"] or not recipients:
        raise RuntimeError(
            "In-app alerts need to be enabled with at least one recipient before seeding."
        )

    users = db.scalars(
        select(User).where(
            User.is_active.is_(True),
            User.role.in_(recipients),
        )
    ).all()
    incident_count = 0
    alert_count = 0
    queued_email_ids: list[int] = []

    for spec in MOCK_ALERTS:
        barangay = barangays[spec.barangay_name]
        incident = incidents.get(spec.incident_id)
        if incident is None:
            incident = _incident_for(spec, barangay.id, now)
            db.add(incident)
            incident_count += 1
        elif incident.barangay_id != barangay.id:
            raise RuntimeError(
                f"Existing mock incident {spec.incident_id} is linked to a different barangay."
            )

        db.flush()
        alert = _find_seed_alert(db, spec, barangay.id)
        if alert is not None:
            continue

        message = (
            f"{MOCK_MESSAGE_PREFIX} {spec.level.title()} notification for "
            f"{spec.barangay_name}; test incident status: {spec.incident_status}."
        )
        alert = create_alert_notification(
            db,
            alert_type="risk alert",
            rule_key=spec.rule_key,
            subject_type="mock_barangay",
            subject_id=barangay.id,
            subject_name=barangay.name,
            level=spec.level,
            risk_value=spec.score,
            threshold_value=spec.threshold,
            message=message,
            status=spec.alert_status,
            active_key=(
                f"mock-seed:{spec.incident_id}"
                if spec.alert_status != "resolved"
                else None
            ),
            recipients=recipients,
            created_at_utc=now,
            resolved_at_utc=now if spec.alert_status == "resolved" else None,
        )
        if EMAIL_INCLUDE_MOCK_ALERTS:
            queued_email_ids.extend(queue_alert_deliveries(db, alert, rules))
        if spec.is_read:
            db.add_all(
                AlertRead(alert_id=alert.id, user_id=user.id, read_at_utc=now)
                for user in users
            )
        alert_count += 1

    db.commit()
    dispatch_email_deliveries(queued_email_ids, db.get_bind())
    return {"incidents_created": incident_count, "alerts_created": alert_count}


def remove_mock_alerts(db: Session) -> dict[str, int]:
    require_alert_tables(db)
    incidents = _existing_mock_incidents(db)
    rule_keys = [spec.rule_key for spec in MOCK_ALERTS]
    alerts = db.scalars(
        select(Alert).where(
            Alert.rule_key.in_(rule_keys),
            Alert.message.startswith(MOCK_MESSAGE_PREFIX),
            Alert.subject_type == "mock_barangay",
        )
    ).all()
    alert_ids = [alert.id for alert in alerts]
    if alert_ids:
        db.execute(delete(AlertRead).where(AlertRead.alert_id.in_(alert_ids)))
        db.execute(delete(AlertRecipient).where(AlertRecipient.alert_id.in_(alert_ids)))
        db.execute(delete(Alert).where(Alert.id.in_(alert_ids)))

    incident_ids = [
        incident.incident_id
        for incident in incidents.values()
        if incident.source_filename == MOCK_SOURCE
    ]
    if incident_ids:
        db.execute(
            delete(Incident).where(
                Incident.incident_id.in_(incident_ids),
                Incident.source_filename == MOCK_SOURCE,
            )
        )
    db.commit()
    return {"incidents_removed": len(incident_ids), "alerts_removed": len(alert_ids)}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Seed or remove marked mock incidents and alert notifications."
    )
    parser.add_argument(
        "--remove",
        action="store_true",
        help="Remove only rows marked by this mock-alert seeder.",
    )
    args = parser.parse_args()
    if SessionLocal is None:
        print("DATABASE_URL is not configured.", file=sys.stderr)
        return 1

    try:
        with SessionLocal() as db:
            result = remove_mock_alerts(db) if args.remove else seed_mock_alerts(db)
        print(result)
        return 0
    except HTTPException as error:
        print(f"Mock alert seeding failed: {error.detail}", file=sys.stderr)
    except (RuntimeError, SQLAlchemyError, ValueError) as error:
        print(f"Mock alert seeding failed: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
