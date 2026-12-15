CREATE TABLE IF NOT EXISTS ml_predictions (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    model_version_id BIGINT UNSIGNED NOT NULL,
    feature_month DATETIME(6) NOT NULL,
    target_month DATETIME(6) NOT NULL,
    barangay_id BIGINT UNSIGNED NOT NULL,
    probability DECIMAL(10, 8) NOT NULL,
    rank INT UNSIGNED NOT NULL,
    tier VARCHAR(16) NOT NULL,
    baseline_rate DECIMAL(10, 8) NOT NULL,
    feature_snapshot JSON NOT NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_ml_predictions_version_target_barangay (
        model_version_id,
        target_month,
        barangay_id
    ),
    KEY ix_ml_predictions_version_target (
        model_version_id,
        target_month
    ),
    CONSTRAINT fk_ml_predictions_version
        FOREIGN KEY (model_version_id) REFERENCES ml_model_versions (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_ml_predictions_barangay
        FOREIGN KEY (barangay_id) REFERENCES barangays (id)
        ON UPDATE CASCADE ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
