from __future__ import annotations

from datetime import datetime, timedelta
import logging
import smtplib

from app import alerting
from app.models import Alert, AlertRuleSetting, Barangay, EmailDelivery, User
from app.routers import incidents as incident_routes
from app.services import email as email_service


def _alert(*, level: str, subject_id: int = 101, message: str | None = None) -> Alert:
    return Alert(
        alert_type="risk alert",
        rule_key=f"risk_{level}",
        subject_type="barangay",
        subject_id=subject_id,
        subject_name="Brgy. Test",
        level=level,
        risk_value=72.5,
        threshold_value=60,
        message=message or f"{level.title()} fire-risk alert for Brgy. Test.",
        status="open",
        active_key=f"barangay:{subject_id}:{level}",
        created_at_utc=datetime(2026, 12, 15, 2, 0),
    )


def _user(*, email_alerts_enabled: bool = True, is_active: bool = True) -> User:
    return User(
        full_name="Test Admin",
        email="admin@bfp.gov.ph",
        role="admin",
        password_hash="test-hash",
        is_active=is_active,
        email_alerts_enabled=email_alerts_enabled,
    )


def _rules(**overrides) -> dict:
    rules = {
        "channels": {"inApp": True, "email": True, "sms": False},
        "emailMinimumSeverity": "high",
        "emailCooldownHours": 6,
        "quietHours": False,
        "recipients": {"admin": True},
    }
    rules.update(overrides)
    return rules


def test_moderate_alert_is_skipped_and_delivery_is_deduplicated(
    db_session_factory,
    monkeypatch,
):
    monkeypatch.setattr(email_service.config, "EMAIL_ENABLED", True)
    with db_session_factory() as db:
        user = _user()
        alert = _alert(level="moderate")
        db.add_all([user, alert])
        db.flush()

        assert email_service.queue_alert_deliveries(db, alert, _rules()) == []
        assert email_service.queue_alert_deliveries(db, alert, _rules()) == []
        deliveries = db.query(EmailDelivery).all()

        assert len(deliveries) == 1
        assert deliveries[0].status == "skipped"
        assert "below the high" in deliveries[0].error


def test_mock_seed_alerts_need_explicit_opt_in(db_session_factory, monkeypatch):
    monkeypatch.setattr(email_service.config, "EMAIL_ENABLED", True)
    monkeypatch.setattr(email_service.config, "EMAIL_INCLUDE_MOCK_ALERTS", False)
    with db_session_factory() as db:
        user = _user()
        alert = _alert(level="high")
        alert.subject_type = "mock_barangay"
        alert.message = "[MOCK-ALERT] High fire-risk alert."
        db.add_all([user, alert])
        db.flush()
        assert email_service.queue_alert_deliveries(db, alert, _rules()) == []
        assert db.query(EmailDelivery).count() == 0

        monkeypatch.setattr(email_service.config, "EMAIL_INCLUDE_MOCK_ALERTS", True)
        opted_in_alert = _alert(level="high", subject_id=102)
        opted_in_alert.subject_type = "mock_barangay"
        opted_in_alert.message = "[MOCK-ALERT] High fire-risk alert."
        db.add(opted_in_alert)
        db.flush()
        assert len(
            email_service.queue_alert_deliveries(db, opted_in_alert, _rules())
        ) == 1


def test_opted_out_and_inactive_recipients_are_skipped(
    db_session_factory,
    monkeypatch,
):
    monkeypatch.setattr(email_service.config, "EMAIL_ENABLED", True)
    with db_session_factory() as db:
        opted_out = _user(email_alerts_enabled=False)
        inactive = User(
            full_name="Inactive Admin",
            email="inactive@bfp.gov.ph",
            role="admin",
            password_hash="test-hash",
            is_active=False,
        )
        alert = _alert(level="high")
        db.add_all([opted_out, inactive, alert])
        db.flush()

        assert email_service.queue_alert_deliveries(db, alert, _rules()) == []
        rows = db.query(EmailDelivery).order_by(EmailDelivery.user_id).all()
        assert {row.status for row in rows} == {"skipped"}
        assert {row.error for row in rows} == {
            "User has opted out of email alerts.",
            "User account is inactive.",
        }


def test_cooldown_skips_same_severity_but_allows_severity_increase(
    db_session_factory,
    monkeypatch,
):
    monkeypatch.setattr(email_service.config, "EMAIL_ENABLED", True)
    fixed_now = datetime(2026, 12, 15, 2, 0)
    monkeypatch.setattr(email_service, "utc_now", lambda: fixed_now)
    with db_session_factory() as db:
        user = _user()
        previous_alert = _alert(level="high")
        db.add_all([user, previous_alert])
        db.flush()
        db.add(
            EmailDelivery(
                alert_id=previous_alert.id,
                user_id=user.id,
                to_email=user.email,
                subject="previous",
                status="sent",
                attempts=1,
                created_at=fixed_now - timedelta(hours=1),
                sent_at=fixed_now - timedelta(hours=1),
            )
        )
        same_severity = _alert(level="high")
        same_severity.active_key = "new-high-alert"
        db.add(same_severity)
        db.flush()
        assert email_service.queue_alert_deliveries(
            db, same_severity, _rules()
        ) == []
        assert db.query(EmailDelivery).filter_by(alert_id=same_severity.id).one().status == "skipped"

        higher_severity = _alert(level="veryhigh")
        higher_severity.active_key = "new-critical-alert"
        db.add(higher_severity)
        db.flush()
        queued = email_service.queue_alert_deliveries(
            db, higher_severity, _rules()
        )
        assert len(queued) == 1
        assert db.query(EmailDelivery).filter_by(alert_id=higher_severity.id).one().status == "queued"


def test_log_delivery_writes_full_email_and_html_values_are_escaped(
    db_session_factory,
    monkeypatch,
    tmp_path,
    caplog,
):
    monkeypatch.setattr(email_service.config, "EMAIL_ENABLED", True)
    monkeypatch.setattr(email_service.config, "EMAIL_MODE", "log")
    monkeypatch.setattr(email_service.config, "ROOT", tmp_path)
    caplog.set_level(logging.INFO, logger="app.services.email")
    with db_session_factory() as db:
        user = _user()
        alert = _alert(level="high", message="<script>alert('x')</script>")
        db.add_all([user, alert])
        db.flush()
        delivery = EmailDelivery(
            alert_id=alert.id,
            user_id=user.id,
            to_email=user.email,
            subject="[SigaTacloban] High fire-risk alert: Brgy. Test",
            status="queued",
        )
        db.add(delivery)
        db.commit()
        delivery_id = delivery.id
        factory = db_session_factory

    email_service.process_email_delivery(delivery_id, factory, sleep=lambda _delay: None)
    outbox = (tmp_path / "logs" / "email_outbox.log").read_text(encoding="utf-8")
    assert "[SigaTacloban] High fire-risk alert: Brgy. Test" in outbox
    assert "Risk score: 72.50" in outbox
    assert "View on map: http://127.0.0.1:8000/risk-map.html?area=101" in outbox
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;" in outbox
    assert f"Email delivery {delivery_id} sent after 1 attempt(s)." in caplog.text
    with factory() as db:
        sent = db.get(EmailDelivery, delivery_id)
        assert sent.status == "sent"
        assert sent.attempts == 1


def test_new_high_alert_is_logged_by_the_alert_evaluator(
    db_session_factory,
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(email_service.config, "EMAIL_ENABLED", True)
    monkeypatch.setattr(email_service.config, "EMAIL_MODE", "log")
    monkeypatch.setattr(email_service.config, "ROOT", tmp_path)
    monkeypatch.setattr(
        incident_routes,
        "compute_baseline_risk",
        lambda _db: {
            "items": [
                {"barangay_id": 101, "barangay": "Brgy. Test", "risk_index": 72.5}
            ]
        },
    )

    def deliver_inline(delivery_ids, _bind):
        for delivery_id in delivery_ids:
            email_service.process_email_delivery(
                delivery_id,
                db_session_factory,
                sleep=lambda _delay: None,
            )

    monkeypatch.setattr(alerting, "dispatch_email_deliveries", deliver_inline)
    with db_session_factory() as db:
        db.add_all(
            [
                Barangay(id=101, name="Brgy. Test", city="Tacloban City"),
                _user(),
                AlertRuleSetting(
                    id=1,
                    settings={
                        "moderateThreshold": 40,
                        "highThreshold": 60,
                        "veryHighThreshold": 80,
                        "channels": {"inApp": True, "email": True, "sms": False},
                        "emailMinimumSeverity": "high",
                        "emailCooldownHours": 6,
                        "quietHours": False,
                        "recipients": {
                            "admin": True,
                            "prevention": False,
                            "operations": False,
                            "analyst": False,
                        },
                    },
                ),
            ]
        )
        db.commit()
        assert alerting.evaluate_alerts(db)["created"] == 1
        alert = db.query(Alert).one()
        delivery = db.query(EmailDelivery).one()
        assert alert.level == "high"
        assert delivery.status == "sent"

    outbox = (tmp_path / "logs" / "email_outbox.log").read_text(encoding="utf-8")
    assert "[SigaTacloban] High fire-risk alert: Brgy. Test" in outbox
    assert "Risk score: 72.50" in outbox


def test_failed_smtp_delivery_is_marked_failed_without_changing_alert(
    db_session_factory,
    monkeypatch,
):
    monkeypatch.setattr(email_service.config, "EMAIL_ENABLED", True)
    monkeypatch.setattr(email_service.config, "EMAIL_MODE", "smtp")
    monkeypatch.setattr(email_service.config, "SMTP_HOST", "")
    with db_session_factory() as db:
        user = _user()
        alert = _alert(level="high")
        db.add_all([user, alert])
        db.flush()
        delivery = EmailDelivery(
            alert_id=alert.id,
            user_id=user.id,
            to_email=user.email,
            subject="[SigaTacloban] High fire-risk alert: Brgy. Test",
            status="queued",
        )
        db.add(delivery)
        db.commit()
        delivery_id = delivery.id
        alert_id = alert.id
        factory = db_session_factory

    email_service.process_email_delivery(delivery_id, factory, sleep=lambda _delay: None)
    with factory() as db:
        failed = db.get(EmailDelivery, delivery_id)
        unchanged_alert = db.get(Alert, alert_id)
        assert failed.status == "failed"
        assert failed.attempts == 3
        assert failed.error == "Email send failed (RuntimeError)."
        assert unchanged_alert.status == "open"


def test_smtp_exception_details_include_response_but_redact_credentials(monkeypatch):
    monkeypatch.setattr(email_service.config, "SMTP_USERNAME", "mailgun-user")
    monkeypatch.setattr(email_service.config, "SMTP_PASSWORD", "private-password")
    exc = smtplib.SMTPAuthenticationError(
        535,
        b"535 invalid mailgun-user private-password credentials",
    )

    code, message = email_service.smtp_exception_details(exc)

    assert code == 535
    assert "535 invalid [redacted] [redacted] credentials" == message
    assert "private-password" not in message
