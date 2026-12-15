from __future__ import annotations

from datetime import datetime

from app.alerting import evaluate_alerts
from app.models import (
    Alert,
    AlertRead,
    AlertRecipient,
    AlertRiskState,
    AlertRuleSetting,
    AuditLog,
    Barangay,
    Incident,
    User,
)
from app.security import hash_password
from app.routers import incidents as incident_routes


CSRF = {"X-Requested-With": "SigaTacloban"}


def _login(client, role: str) -> None:
    response = client.post(
        "/auth/login",
        json={"email": f"{role}@bfp.gov.ph", "password": "ValidPass123!"},
        headers=CSRF,
    )
    assert response.status_code == 200


def _seed_risk_incidents(db_session_factory) -> None:
    with db_session_factory() as session:
        session.add_all(
            [
                Barangay(
                    id=101,
                    name="Brgy. Alert",
                    city="Tacloban City",
                    psgc_code="083747101",
                ),
                Barangay(
                    id=102,
                    name="Brgy. Quiet",
                    city="Tacloban City",
                    psgc_code="083747102",
                ),
                Incident(
                    incident_id="ALERT-1",
                    barangay_id=101,
                    incident_datetime_utc=datetime(2025, 1, 1),
                    severity="High",
                ),
            ]
        )
        session.commit()


def test_real_risk_generation_is_deduplicated_and_list_is_paginated(
    db_session_factory,
    seeded_client,
):
    _seed_risk_incidents(db_session_factory)
    with db_session_factory() as session:
        first = evaluate_alerts(session)
        second = evaluate_alerts(session)
        alerts = session.query(Alert).all()

    assert first == {"evaluated": 2, "created": 1, "resolved": 0}
    assert second == {"evaluated": 2, "created": 0, "resolved": 0}
    assert len(alerts) == 1
    assert alerts[0].level == "veryhigh"
    assert float(alerts[0].risk_value) == 93.75
    assert alerts[0].status == "open"

    _login(seeded_client, "admin")
    response = seeded_client.get(
        "/api/alerts",
        params={"status": "active", "level": "veryhigh", "page": 1, "page_size": 1},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["pagination"] == {
        "page": 1,
        "page_size": 1,
        "total": 1,
        "pages": 1,
    }
    assert payload["items"][0]["area"] == "Brgy. Alert"
    assert payload["items"][0]["score"] == 93.75
    assert payload["items"][0]["read"] is False
    out_of_range = seeded_client.get(
        "/api/alerts",
        params={"date_from": "2030-01-01", "date_to": "2030-01-31"},
    )
    assert out_of_range.status_code == 200
    assert out_of_range.json()["items"] == []
    invalid_range = seeded_client.get(
        "/api/alerts",
        params={"date_from": "2030-02-01", "date_to": "2030-01-31"},
    )
    assert invalid_range.status_code == 422


def test_threshold_updates_downgrade_and_auto_resolve_alerts(
    db_session_factory,
    monkeypatch,
):
    score = {"value": 95.0}
    monkeypatch.setattr(
        incident_routes,
        "compute_baseline_risk",
        lambda _db: {
            "items": [
                {
                    "barangay_id": 101,
                    "barangay": "Brgy. Alert",
                    "risk_index": score["value"],
                }
            ]
        },
    )
    with db_session_factory() as session:
        session.add(
            Barangay(
                id=101,
                name="Brgy. Alert",
                city="Tacloban City",
                psgc_code="083747101",
            )
        )
        session.commit()

        assert evaluate_alerts(session)["created"] == 1
        initial = session.query(Alert).one()
        assert initial.level == "veryhigh"

        session.add(
            AlertRuleSetting(
                id=1,
                settings={
                    "moderateThreshold": 30,
                    "highThreshold": 50,
                    "veryHighThreshold": 90,
                    "channels": {"inApp": True, "email": False, "sms": False},
                    "quietHours": False,
                    "recipients": {
                        "admin": True,
                        "prevention": True,
                        "operations": True,
                        "analyst": False,
                    },
                },
            )
        )
        session.commit()
        score["value"] = 55.0
        result = evaluate_alerts(session)
        session.expire_all()
        alerts = session.query(Alert).order_by(Alert.id).all()
        assert result == {"evaluated": 1, "created": 1, "resolved": 1}
        assert alerts[0].status == "resolved"
        assert alerts[1].level == "high"
        assert alerts[1].status == "open"

        score["value"] = 20.0
        result = evaluate_alerts(session)
        session.expire_all()
        assert result["created"] == 0
        assert result["resolved"] == 1
        assert session.query(Alert).filter(Alert.status == "open").count() == 0


def test_unread_markers_are_per_user_and_acknowledge_resolve_are_audited(
    db_session_factory,
    seeded_client,
):
    _seed_risk_incidents(db_session_factory)
    with db_session_factory() as session:
        evaluate_alerts(session)
        alert_id = session.query(Alert.id).one()[0]

    _login(seeded_client, "admin")
    assert seeded_client.get("/api/notifications/unread-count").json() == {"count": 1}
    read = seeded_client.post(f"/api/alerts/{alert_id}/read", headers=CSRF)
    assert read.status_code == 200
    assert seeded_client.get("/api/notifications/unread-count").json() == {"count": 0}

    _login(seeded_client, "prevention")
    assert seeded_client.get("/api/notifications/unread-count").json() == {"count": 1}
    acknowledged = seeded_client.post(
        f"/api/alerts/{alert_id}/acknowledge",
        json={"note": "Reviewed"},
        headers=CSRF,
    )
    assert acknowledged.status_code == 200
    assert acknowledged.json()["item"]["acknowledgedBy"] == "Prevention User"
    assert seeded_client.get("/api/notifications/unread-count").json() == {"count": 0}

    resolved = seeded_client.post(
        f"/api/alerts/{alert_id}/resolve",
        headers=CSRF,
    )
    assert resolved.status_code == 200
    assert resolved.json()["item"]["status"] == "resolved"
    with db_session_factory() as session:
        alert = session.get(Alert, alert_id)
        assert alert is not None
        assert alert.status == "resolved"
        assert alert.active_key is None
        assert session.query(AlertRead).filter(AlertRead.alert_id == alert_id).count() == 2
        actions = {
            row.action
            for row in session.query(AuditLog)
            .filter(AuditLog.entity_type == "alert")
            .all()
        }
        assert actions == {"alert_acknowledged", "alert_resolved"}
        recipient_roles = {
            row.role
            for row in session.query(AlertRecipient)
            .filter(AlertRecipient.alert_id == alert_id)
            .all()
        }
        assert recipient_roles == {"admin", "prevention", "operations"}


def test_alert_visibility_and_rule_editing_are_server_enforced(
    db_session_factory,
    seeded_client,
):
    with db_session_factory() as session:
        session.add(
            User(
                full_name="Guest User",
                email="guest@bfp.gov.ph",
                role="guest",
                station_unit="BFP Tacloban",
                password_hash=hash_password("ValidPass123!"),
                is_active=True,
            )
        )
        session.commit()

    _login(seeded_client, "guest")
    denied = seeded_client.get("/api/alerts")
    assert denied.status_code == 403

    _login(seeded_client, "operations")
    rules_denied = seeded_client.put(
        "/api/alerts/rules",
        json={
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
        },
        headers=CSRF,
    )
    assert rules_denied.status_code == 403

    _login(seeded_client, "analyst")
    assert seeded_client.get("/api/alerts").json()["items"] == []
