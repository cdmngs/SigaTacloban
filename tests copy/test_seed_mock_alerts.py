from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from app.models import (
    Alert,
    AlertRead,
    AlertRecipient,
    Barangay,
    Incident,
    User,
)
from app.security import hash_password
from scripts.seed_mock_alerts import (
    MOCK_MESSAGE_PREFIX,
    remove_mock_alerts,
    seed_mock_alerts,
)


def test_mock_alert_seed_is_idempotent_and_removes_only_its_rows(
    db_session_factory,
):
    with db_session_factory() as session:
        barangays = [
            Barangay(name=name, city="Tacloban City")
            for name in ("Brgy. 42", "Brgy. 77", "Brgy. 79", "Brgy. 97")
        ]
        users = [
            User(
                full_name=f"{role.title()} User",
                email=f"{role}@example.test",
                role=role,
                password_hash=hash_password("ValidPass123!"),
                is_active=True,
            )
            for role in ("admin", "prevention", "operations")
        ]
        session.add_all([*barangays, *users])
        session.flush()
        real_incident = Incident(
            incident_id="REAL-KEEP",
            barangay_id=barangays[0].id,
            severity="High",
        )
        real_alert = Alert(
            alert_type="risk alert",
            rule_key="risk_high",
            subject_type="barangay",
            subject_id=barangays[0].id,
            subject_name=barangays[0].name,
            level="high",
            risk_value=70,
            threshold_value=60,
            message="Existing alert to preserve.",
            status="open",
            active_key="barangay:existing:high",
            created_at_utc=datetime(2026, 12, 14),
        )
        session.add_all([real_incident, real_alert])
        session.flush()
        session.add(
            AlertRecipient(alert_id=real_alert.id, role="admin")
        )
        session.commit()

        now = datetime(2026, 12, 15, 12)
        assert seed_mock_alerts(session, now=now) == {
            "incidents_created": 4,
            "alerts_created": 4,
        }
        assert seed_mock_alerts(session, now=now) == {
            "incidents_created": 0,
            "alerts_created": 0,
        }

        mock_incidents = session.scalars(
            select(Incident).where(Incident.incident_id.like("MOCK-ALERT-%"))
        ).all()
        mock_alerts = session.scalars(
            select(Alert).where(Alert.message.startswith(MOCK_MESSAGE_PREFIX))
        ).all()
        assert len(mock_incidents) == 4
        assert len(mock_alerts) == 4
        for incident in mock_incidents:
            assert incident.cause is None
            assert incident.latitude is None
            assert incident.longitude is None
            assert incident.injured is None
            assert incident.fatalities is None
            assert incident.damage_php is None
            assert incident.response_time_min is None

        brgy79 = next(alert for alert in mock_alerts if alert.subject_name == "Brgy. 79")
        brgy42 = next(alert for alert in mock_alerts if alert.subject_name == "Brgy. 42")
        assert brgy79.status == "open"
        assert session.scalar(
            select(AlertRead.alert_id).where(AlertRead.alert_id == brgy79.id)
        ) is None
        assert session.query(AlertRead).filter(AlertRead.alert_id == brgy42.id).count() == 3

        assert remove_mock_alerts(session) == {
            "incidents_removed": 4,
            "alerts_removed": 4,
        }
        assert session.query(Incident).filter_by(incident_id="REAL-KEEP").count() == 1
        assert session.query(Alert).filter_by(id=real_alert.id).count() == 1
        assert session.query(AlertRecipient).filter_by(alert_id=real_alert.id).count() == 1
        assert session.query(Incident).filter(
            Incident.incident_id.like("MOCK-ALERT-%")
        ).count() == 0
        assert session.query(Alert).filter(
            Alert.message.startswith(MOCK_MESSAGE_PREFIX)
        ).count() == 0
        assert remove_mock_alerts(session) == {
            "incidents_removed": 0,
            "alerts_removed": 0,
        }
