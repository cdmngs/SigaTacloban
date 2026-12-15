CREATE TABLE IF NOT EXISTS ml_evaluation_datasets (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    original_filename VARCHAR(255) NOT NULL,
    storage_name CHAR(32) NOT NULL,
    sha256 CHAR(64) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'uploaded',
    row_count INT UNSIGNED NOT NULL,
    column_count INT UNSIGNED NOT NULL,
    profile JSON NOT NULL,
    preparation_report JSON NULL,
    feature_columns JSON NULL,
    target_column VARCHAR(255) NULL,
    mock_fields JSON NOT NULL,
    created_by_user_id BIGINT UNSIGNED NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_ml_evaluation_datasets_storage_name (storage_name),
    KEY ix_ml_evaluation_datasets_created (created_at_utc),
    CONSTRAINT fk_ml_evaluation_datasets_user
        FOREIGN KEY (created_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ml_evaluation_training_jobs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    dataset_id BIGINT UNSIGNED NOT NULL,
    created_by_user_id BIGINT UNSIGNED NULL,
    requested_models JSON NOT NULL,
    seed INT NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'queued',
    results JSON NULL,
    error TEXT NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    started_at_utc DATETIME(6) NULL,
    finished_at_utc DATETIME(6) NULL,
    PRIMARY KEY (id),
    KEY ix_ml_evaluation_jobs_dataset_status (dataset_id, status),
    KEY ix_ml_evaluation_jobs_created (created_at_utc),
    CONSTRAINT fk_ml_evaluation_jobs_dataset
        FOREIGN KEY (dataset_id) REFERENCES ml_evaluation_datasets (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_ml_evaluation_jobs_user
        FOREIGN KEY (created_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_ml_evaluation_jobs_status
        CHECK (status IN ('queued', 'running', 'completed', 'failed'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ml_evaluation_models (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    training_job_id BIGINT UNSIGNED NOT NULL,
    dataset_id BIGINT UNSIGNED NOT NULL,
    created_by_user_id BIGINT UNSIGNED NULL,
    algorithm VARCHAR(64) NOT NULL,
    version_label VARCHAR(96) NOT NULL,
    artifact_name CHAR(32) NOT NULL,
    feature_columns JSON NOT NULL,
    target_column VARCHAR(255) NOT NULL,
    seed INT NOT NULL,
    metrics JSON NOT NULL,
    class_labels JSON NOT NULL,
    confusion_matrix JSON NOT NULL,
    mock_fields JSON NOT NULL,
    is_selected TINYINT(1) NOT NULL DEFAULT 0,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_ml_evaluation_models_artifact (artifact_name),
    KEY ix_ml_evaluation_models_dataset (dataset_id, created_at_utc),
    KEY ix_ml_evaluation_models_selected (is_selected),
    CONSTRAINT fk_ml_evaluation_models_job
        FOREIGN KEY (training_job_id) REFERENCES ml_evaluation_training_jobs (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_ml_evaluation_models_dataset
        FOREIGN KEY (dataset_id) REFERENCES ml_evaluation_datasets (id)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT fk_ml_evaluation_models_user
        FOREIGN KEY (created_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_ml_evaluation_models_selected
        CHECK (is_selected IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
