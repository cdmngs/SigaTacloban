CREATE TABLE IF NOT EXISTS ml_runs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    target VARCHAR(64) NOT NULL,
    mode VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL,
    created_by_user_id BIGINT UNSIGNED NOT NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    data_snapshot_hash CHAR(64) NULL,
    row_counts JSON NULL,
    params JSON NULL,
    metrics JSON NULL,
    baseline_metrics JSON NULL,
    feature_importance JSON NULL,
    notes TEXT NULL,
    error TEXT NULL,
    PRIMARY KEY (id),
    KEY ix_ml_runs_target_created (target, created_at_utc),
    CONSTRAINT fk_ml_runs_user
        FOREIGN KEY (created_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT chk_ml_runs_mode
        CHECK (mode IN ('exploratory', 'full')),
    CONSTRAINT chk_ml_runs_status
        CHECK (status IN ('pending', 'running', 'completed', 'failed', 'draft'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ml_model_versions (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    run_id BIGINT UNSIGNED NOT NULL,
    version_label VARCHAR(64) NOT NULL,
    artifact_path VARCHAR(255) NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    approved_by_user_id BIGINT UNSIGNED NULL,
    approved_at_utc DATETIME(6) NULL,
    model_card JSON NULL,
    PRIMARY KEY (id),
    KEY ix_ml_model_versions_run (run_id),
    KEY ix_ml_model_versions_status (status),
    CONSTRAINT fk_ml_model_versions_run
        FOREIGN KEY (run_id) REFERENCES ml_runs (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_ml_model_versions_approved_by
        FOREIGN KEY (approved_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_ml_model_versions_status
        CHECK (status IN ('draft', 'approved', 'retired'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS weather_history_cache (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    barangay_id BIGINT UNSIGNED NULL,
    latitude DECIMAL(10, 7) NULL,
    longitude DECIMAL(10, 7) NULL,
    date DATETIME(6) NOT NULL,
    temp_max DECIMAL(8, 2) NULL,
    humidity_mean DECIMAL(8, 2) NULL,
    precipitation_sum DECIMAL(10, 2) NULL,
    wind_max DECIMAL(8, 2) NULL,
    fetched_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    KEY ix_weather_history_barangay_date (barangay_id, date),
    KEY ix_weather_history_location_date (latitude, longitude, date),
    CONSTRAINT fk_weather_history_barangay
        FOREIGN KEY (barangay_id) REFERENCES barangays (id)
        ON UPDATE CASCADE ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
