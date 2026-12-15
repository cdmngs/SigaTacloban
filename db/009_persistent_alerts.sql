CREATE TABLE IF NOT EXISTS alerts (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    alert_type VARCHAR(32) NOT NULL,
    rule_key VARCHAR(32) NOT NULL,
    subject_type VARCHAR(32) NOT NULL,
    subject_id BIGINT UNSIGNED NULL,
    subject_name VARCHAR(255) NOT NULL,
    level VARCHAR(16) NOT NULL,
    risk_value DECIMAL(5, 2) NOT NULL,
    threshold_value INT NOT NULL,
    message TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'open',
    active_key VARCHAR(190) NULL,
    acknowledged_by_user_id BIGINT UNSIGNED NULL,
    acknowledged_at_utc DATETIME(6) NULL,
    acknowledgment_note TEXT NULL,
    resolved_by_user_id BIGINT UNSIGNED NULL,
    resolved_at_utc DATETIME(6) NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_alerts_active_key (active_key),
    KEY ix_alerts_status_level_created (status, level, created_at_utc),
    KEY ix_alerts_subject_created (subject_type, subject_id, created_at_utc),
    CONSTRAINT fk_alerts_subject
        FOREIGN KEY (subject_id) REFERENCES barangays (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT fk_alerts_acknowledged_user
        FOREIGN KEY (acknowledged_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT fk_alerts_resolved_user
        FOREIGN KEY (resolved_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_alerts_level
        CHECK (level IN ('low', 'moderate', 'high', 'veryhigh')),
    CONSTRAINT chk_alerts_status
        CHECK (status IN ('open', 'acknowledged', 'resolved'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS alert_recipients (
    alert_id BIGINT UNSIGNED NOT NULL,
    role VARCHAR(32) NOT NULL,
    PRIMARY KEY (alert_id, role),
    KEY ix_alert_recipients_role (role, alert_id),
    CONSTRAINT fk_alert_recipients_alert
        FOREIGN KEY (alert_id) REFERENCES alerts (id)
        ON UPDATE CASCADE ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS alert_reads (
    alert_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    read_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (alert_id, user_id),
    KEY ix_alert_reads_user_read (user_id, read_at_utc),
    CONSTRAINT fk_alert_reads_alert
        FOREIGN KEY (alert_id) REFERENCES alerts (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_alert_reads_user
        FOREIGN KEY (user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS alert_risk_states (
    barangay_id BIGINT UNSIGNED NOT NULL,
    current_level VARCHAR(16) NOT NULL,
    current_risk DECIMAL(5, 2) NULL,
    last_alerted_level VARCHAR(16) NULL,
    in_app_enabled TINYINT(1) NOT NULL DEFAULT 1,
    evaluated_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (barangay_id),
    CONSTRAINT fk_alert_risk_states_barangay
        FOREIGN KEY (barangay_id) REFERENCES barangays (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT chk_alert_risk_states_level
        CHECK (current_level IN ('low', 'moderate', 'high', 'veryhigh'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
