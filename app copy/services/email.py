from __future__ import annotations

import html
import logging
import smtplib
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from threading import Lock, Thread
from typing import Callable
from urllib.parse import quote
from zoneinfo import ZoneInfo

from sqlalchemy import func, inspect, or_, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker

from app import config
from app.audit import utc_now
from app.db import SessionLocal
from app.models import Alert, EmailDelivery, User


logger = logging.getLogger(__name__)
_OUTBOX_LOCK = Lock()
_LEVEL_RANK = {"low": 0, "moderate": 1, "high": 2, "veryhigh": 3}
_LEVEL_LABEL = {
    "low": "Low",
    "moderate": "Moderate",
    "high": "High",
    "veryhigh": "Critical",
}
_MANILA = ZoneInfo("Asia/Manila")


def smtp_exception_details(exc: Exception) -> tuple[int | None, str]:
    code = getattr(exc, "smtp_code", None)
    raw_message = getattr(exc, "smtp_error", None)
    if isinstance(raw_message, bytes):
        message = raw_message.decode("utf-8", errors="replace")
    elif raw_message is not None:
        message = str(raw_message)
    else:
        message = str(exc)

    for secret in (config.SMTP_PASSWORD, config.SMTP_USERNAME):
        if secret:
            message = message.replace(secret, "[redacted]")
    return code if isinstance(code, int) else None, message[:1000]


def _email_subject(alert: Alert) -> str:
    severity = _LEVEL_LABEL.get(alert.level, alert.level.title())
    return f"[SigaTacloban] {severity} fire-risk alert: {alert.subject_name}"


def _build_message(
    *,
    to_email: str,
    subject: str,
    message: str,
    severity: str,
    risk_value: float,
    threshold_value: int,
    barangay: str,
    created_at: datetime,
    subject_id: int | None,
) -> EmailMessage:
    timestamp = created_at.replace(tzinfo=timezone.utc).astimezone(_MANILA)
    timestamp_text = timestamp.strftime("%B %d, %Y %I:%M %p PHT")
    map_link = (
        f"{config.APP_BASE_URL}/risk-map.html?area={quote(str(subject_id), safe='')}"
        if subject_id is not None
        else f"{config.APP_BASE_URL}/risk-map.html"
    )
    plain = (
        f"{message}\n\n"
        f"Severity: {severity}\n"
        f"Risk score: {risk_value:.2f}\n"
        f"Threshold: {threshold_value}\n"
        f"Barangay: {barangay}\n"
        f"Time: {timestamp_text}\n\n"
        f"View on map: {map_link}\n"
    )
    safe_message = html.escape(message)
    safe_severity = html.escape(severity)
    safe_barangay = html.escape(barangay)
    safe_timestamp = html.escape(timestamp_text)
    safe_link = html.escape(map_link, quote=True)
    markup = (
        "<html><body>"
        f"<p>{safe_message}</p>"
        "<ul>"
        f"<li><strong>Severity:</strong> {safe_severity}</li>"
        f"<li><strong>Risk score:</strong> {risk_value:.2f}</li>"
        f"<li><strong>Threshold:</strong> {threshold_value}</li>"
        f"<li><strong>Barangay:</strong> {safe_barangay}</li>"
        f"<li><strong>Time:</strong> {safe_timestamp}</li>"
        "</ul>"
        f'<p><a href="{safe_link}">View on map</a></p>'
        "</body></html>"
    )
    email = EmailMessage()
    email["Subject"] = subject
    email["From"] = formataddr((config.EMAIL_FROM_NAME, config.EMAIL_FROM))
    email["To"] = to_email
    email.set_content(plain)
    email.add_alternative(markup, subtype="html")
    return email


def _write_outbox(email: EmailMessage) -> None:
    outbox_path = config.ROOT / "logs" / "email_outbox.log"
    with _OUTBOX_LOCK:
        outbox_path.parent.mkdir(parents=True, exist_ok=True)
        with outbox_path.open("a", encoding="utf-8") as outbox:
            outbox.write("\n--- email ---\n")
            outbox.write(email.as_string())
            outbox.write("\n")


def send_message(email: EmailMessage) -> None:
    if not config.EMAIL_ENABLED:
        raise RuntimeError("Email notifications are disabled.")
    if config.EMAIL_MODE == "log":
        _write_outbox(email)
        return
    if not config.SMTP_HOST:
        raise RuntimeError("SMTP host is not configured.")
    if bool(config.SMTP_USERNAME) != bool(config.SMTP_PASSWORD):
        raise RuntimeError("Both SMTP username and password must be configured.")
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as smtp:
        if config.SMTP_USE_TLS:
            smtp.starttls(context=ssl.create_default_context())
        if config.SMTP_USERNAME:
            smtp.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
        smtp.send_message(email)


def send_test_email(to_email: str) -> None:
    now = utc_now()
    email = _build_message(
        to_email=to_email,
        subject="[SigaTacloban] Test email",
        message="This is a test email from SigaTacloban alert notifications.",
        severity="Test",
        risk_value=0,
        threshold_value=0,
        barangay="Email configuration test",
        created_at=now,
        subject_id=None,
    )
    send_message(email)


def _cooldown_is_active(
    db: Session,
    *,
    user_id: int,
    alert: Alert,
    cooldown_hours: int,
    now: datetime,
) -> bool:
    if alert.subject_type != "barangay" or alert.subject_id is None:
        return False
    cutoff = now - timedelta(hours=cooldown_hours)
    previous = db.execute(
        select(EmailDelivery, Alert)
        .join(Alert, Alert.id == EmailDelivery.alert_id)
        .where(
            EmailDelivery.user_id == user_id,
            EmailDelivery.status.in_(("queued", "sent")),
            or_(
                (EmailDelivery.status == "sent") & (EmailDelivery.sent_at >= cutoff),
                (EmailDelivery.status == "queued") & (EmailDelivery.created_at >= cutoff),
            ),
            Alert.subject_type == "barangay",
            Alert.subject_id == alert.subject_id,
        )
        .order_by(func.coalesce(EmailDelivery.sent_at, EmailDelivery.created_at).desc())
    ).first()
    if previous is None:
        return False
    previous_alert = previous[1]
    return _LEVEL_RANK.get(previous_alert.level, 0) >= _LEVEL_RANK.get(alert.level, 0)


def queue_alert_deliveries(db: Session, alert: Alert, rules: dict) -> list[int]:
    inspector = inspect(db.connection())
    if not inspector.has_table("email_deliveries") or "email_alerts_enabled" not in {
        column["name"] for column in inspector.get_columns("users")
    }:
        logger.error("Email deliveries are unavailable; run scripts/migrate.py.")
        return []

    if (
        alert.subject_type == "mock_barangay"
        or alert.message.startswith("[MOCK-")
    ) and not config.EMAIL_INCLUDE_MOCK_ALERTS:
        return []

    roles = [
        role for role, enabled in rules.get("recipients", {}).items()
        if enabled and role in {"admin", "prevention", "operations", "analyst"}
    ]
    if not roles:
        return []

    users = db.scalars(select(User).where(User.role.in_(roles))).all()
    if not users:
        return []

    now = utc_now()
    subject = _email_subject(alert)
    minimum_severity = rules.get("emailMinimumSeverity", "high")
    minimum_rank = 3 if minimum_severity == "critical" else 2
    cooldown_hours = int(rules.get("emailCooldownHours", 6))
    channel_enabled = bool(rules.get("channels", {}).get("email", False))
    skip_reason = None
    if not config.EMAIL_ENABLED:
        skip_reason = "Email is disabled on the server."
    elif not channel_enabled:
        skip_reason = "Email is disabled in alert rules."
    elif _LEVEL_RANK.get(alert.level, 0) < minimum_rank:
        skip_reason = f"Alert is below the {minimum_severity} email minimum severity."
    elif rules.get("quietHours", False):
        skip_reason = "Quiet hours are enabled; email was skipped."

    delivery_ids = []
    for user in users:
        if db.scalar(
            select(EmailDelivery.id).where(
                EmailDelivery.alert_id == alert.id,
                EmailDelivery.user_id == user.id,
            )
        ) is not None:
            continue

        reason = skip_reason
        if reason is None and not user.is_active:
            reason = "User account is inactive."
        elif reason is None and not user.email_alerts_enabled:
            reason = "User has opted out of email alerts."
        elif reason is None and _cooldown_is_active(
            db,
            user_id=user.id,
            alert=alert,
            cooldown_hours=cooldown_hours,
            now=now,
        ):
            reason = "Barangay email cooldown is active."

        delivery = EmailDelivery(
            alert_id=alert.id,
            user_id=user.id,
            to_email=user.email,
            subject=subject,
            status="skipped" if reason else "queued",
            error=reason,
            created_at=now,
        )
        db.add(delivery)
        db.flush()
        if reason is None:
            delivery_ids.append(delivery.id)
    return delivery_ids


def _delivery_factory(bind: Engine | Connection | None) -> sessionmaker | None:
    if bind is not None:
        return sessionmaker(autocommit=False, autoflush=False, bind=bind)
    return SessionLocal


def process_email_delivery(
    delivery_id: int,
    factory: sessionmaker,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    for attempt in range(1, 4):
        with factory() as db:
            delivery = db.get(EmailDelivery, delivery_id)
            if delivery is None or delivery.status != "queued":
                return
            alert = db.get(Alert, delivery.alert_id)
            if alert is None:
                delivery.status = "failed"
                delivery.error = "Alert no longer exists."
                db.commit()
                return
            delivery.attempts = attempt
            email = _build_message(
                to_email=delivery.to_email,
                subject=delivery.subject,
                message=alert.message,
                severity=_LEVEL_LABEL.get(alert.level, alert.level.title()),
                risk_value=float(alert.risk_value),
                threshold_value=alert.threshold_value,
                barangay=alert.subject_name,
                created_at=alert.created_at_utc,
                subject_id=alert.subject_id,
            )
            db.commit()

        try:
            send_message(email)
        except Exception as exc:
            safe_error = f"Email send failed ({type(exc).__name__})."
            with factory() as db:
                delivery = db.get(EmailDelivery, delivery_id)
                if delivery is None:
                    return
                delivery.error = safe_error
                if attempt == 3:
                    delivery.status = "failed"
                db.commit()
            if attempt < 3:
                sleep(2 ** (attempt - 1))
            else:
                logger.error(
                    "Email delivery %s failed after %s attempts (%s).",
                    delivery_id,
                    attempt,
                    type(exc).__name__,
                )
            continue

        with factory() as db:
            delivery = db.get(EmailDelivery, delivery_id)
            if delivery is not None:
                delivery.status = "sent"
                delivery.error = None
                delivery.sent_at = utc_now()
                db.commit()
        logger.info(
            "Email delivery %s sent after %s attempt(s).",
            delivery_id,
            attempt,
        )
        return


def dispatch_email_deliveries(
    delivery_ids: list[int],
    bind: Engine | Connection | None = None,
) -> None:
    if not delivery_ids:
        return
    factory = _delivery_factory(bind)
    if factory is None:
        logger.error("Email deliveries were queued but DATABASE_URL is not set.")
        return
    for delivery_id in delivery_ids:
        worker = Thread(
            target=_run_email_delivery,
            args=(delivery_id, factory),
            name=f"email-delivery-{delivery_id}",
            daemon=True,
        )
        try:
            worker.start()
        except Exception as exc:
            logger.error(
                "Email delivery %s could not be started (%s).",
                delivery_id,
                type(exc).__name__,
            )


def _run_email_delivery(delivery_id: int, factory: sessionmaker) -> None:
    try:
        process_email_delivery(delivery_id, factory)
    except Exception as exc:
        try:
            with factory() as db:
                delivery = db.get(EmailDelivery, delivery_id)
                if delivery is not None and delivery.status == "queued":
                    delivery.status = "failed"
                    delivery.error = f"Email delivery failed ({type(exc).__name__})."
                    db.commit()
        except Exception as persist_error:
            logger.error(
                "Email delivery %s could not be marked failed (%s).",
                delivery_id,
                type(persist_error).__name__,
            )
        logger.error(
            "Email delivery %s failed before sending (%s).",
            delivery_id,
            type(exc).__name__,
        )
