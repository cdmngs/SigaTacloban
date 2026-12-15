ALTER TABLE users
    ADD COLUMN email_alerts_enabled TINYINT(1) NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS email_deliveries (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    alert_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    to_email VARCHAR(254) NOT NULL,
    subject VARCHAR(255) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'queued',
    error TEXT NULL,
    attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    sent_at DATETIME(6) NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_email_deliveries_alert_user (alert_id, user_id),
    KEY ix_email_deliveries_user_created (user_id, created_at),
    KEY ix_email_deliveries_status_created (status, created_at),
    CONSTRAINT fk_email_deliveries_alert
        FOREIGN KEY (alert_id) REFERENCES alerts (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_email_deliveries_user
        FOREIGN KEY (user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT chk_email_deliveries_status
        CHECK (status IN ('queued', 'sent', 'failed', 'skipped'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
