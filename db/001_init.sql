CREATE TABLE IF NOT EXISTS users (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    full_name VARCHAR(160) NOT NULL,
    email VARCHAR(254) NOT NULL,
    email_normalized VARCHAR(254)
        GENERATED ALWAYS AS (LOWER(email)) STORED,
    role VARCHAR(32) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    station_unit VARCHAR(160) NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    last_login_at_utc DATETIME(6) NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_users_email_normalized (email_normalized),
    KEY ix_users_role_active (role, is_active),
    CONSTRAINT chk_users_role
        CHECK (role IN ('admin', 'prevention', 'operations', 'analyst')),
    CONSTRAINT chk_users_is_active
        CHECK (is_active IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS barangays (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    psgc_code VARCHAR(24) NULL,
    name VARCHAR(120) NOT NULL,
    city VARCHAR(120) NOT NULL DEFAULT 'Tacloban City',
    boundary_geojson JSON NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_barangays_psgc_code (psgc_code),
    UNIQUE KEY uq_barangays_name_city (name, city),
    KEY ix_barangays_city (city)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS stations (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    station_code VARCHAR(48) NULL,
    name VARCHAR(160) NOT NULL,
    barangay_id BIGINT UNSIGNED NULL,
    latitude DECIMAL(10, 7) NULL,
    longitude DECIMAL(10, 7) NULL,
    is_operational TINYINT(1) NULL DEFAULT NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_stations_station_code (station_code),
    KEY ix_stations_barangay (barangay_id),
    KEY ix_stations_operational (is_operational),
    CONSTRAINT fk_stations_barangay
        FOREIGN KEY (barangay_id) REFERENCES barangays (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_stations_latitude
        CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    CONSTRAINT chk_stations_longitude
        CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    CONSTRAINT chk_stations_is_operational
        CHECK (is_operational IS NULL OR is_operational IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS import_batches (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    source_filename VARCHAR(255) NOT NULL,
    source_sha256 CHAR(64) NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    total_rows INT UNSIGNED NOT NULL DEFAULT 0,
    imported_rows INT UNSIGNED NOT NULL DEFAULT 0,
    rejected_rows INT UNSIGNED NOT NULL DEFAULT 0,
    started_at_utc DATETIME(6) NULL,
    finished_at_utc DATETIME(6) NULL,
    imported_by_user_id BIGINT UNSIGNED NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_import_batches_source_sha256 (source_sha256),
    KEY ix_import_batches_status_created (status, created_at_utc),
    KEY ix_import_batches_imported_by (imported_by_user_id),
    CONSTRAINT fk_import_batches_user
        FOREIGN KEY (imported_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_import_batches_status
        CHECK (status IN ('pending', 'processing', 'completed', 'completed_with_errors', 'failed'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS incidents (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    incident_id VARCHAR(64) NOT NULL,
    import_batch_id BIGINT UNSIGNED NULL,
    source_filename VARCHAR(255) NULL,
    barangay_id BIGINT UNSIGNED NULL,
    incident_datetime_utc DATETIME(6) NULL,
    fire_class VARCHAR(80) NULL,
    severity VARCHAR(32) NULL,
    alarm_status VARCHAR(48) NULL,
    cause VARCHAR(255) NULL,
    response_time_min DECIMAL(8, 2) NULL,
    latitude DECIMAL(10, 7) NULL,
    longitude DECIMAL(10, 7) NULL,
    injured INT UNSIGNED NULL,
    fatalities INT UNSIGNED NULL,
    damage_php DECIMAL(16, 2) NULL,
    notes TEXT NULL,
    mock_fields JSON NULL,
    created_by_user_id BIGINT UNSIGNED NULL,
    updated_by_user_id BIGINT UNSIGNED NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    UNIQUE KEY uq_incidents_incident_id (incident_id),
    KEY ix_incidents_datetime (incident_datetime_utc),
    KEY ix_incidents_barangay_datetime (barangay_id, incident_datetime_utc),
    KEY ix_incidents_fire_class (fire_class),
    KEY ix_incidents_severity (severity),
    KEY ix_incidents_alarm_status (alarm_status),
    KEY ix_incidents_import_batch (import_batch_id),
    KEY ix_incidents_created_by (created_by_user_id),
    KEY ix_incidents_updated_by (updated_by_user_id),
    CONSTRAINT fk_incidents_barangay
        FOREIGN KEY (barangay_id) REFERENCES barangays (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT fk_incidents_import_batch
        FOREIGN KEY (import_batch_id) REFERENCES import_batches (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT fk_incidents_created_by
        FOREIGN KEY (created_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT fk_incidents_updated_by
        FOREIGN KEY (updated_by_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL,
    CONSTRAINT chk_incidents_latitude
        CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    CONSTRAINT chk_incidents_longitude
        CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    CONSTRAINT chk_incidents_response_time
        CHECK (response_time_min IS NULL OR response_time_min >= 0),
    CONSTRAINT chk_incidents_damage_php
        CHECK (damage_php IS NULL OR damage_php >= 0)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS import_errors (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    import_batch_id BIGINT UNSIGNED NOT NULL,
    source_row_number INT UNSIGNED NOT NULL,
    error_code VARCHAR(64) NOT NULL,
    error_message TEXT NOT NULL,
    row_data JSON NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    KEY ix_import_errors_batch_row (import_batch_id, source_row_number),
    CONSTRAINT fk_import_errors_batch
        FOREIGN KEY (import_batch_id) REFERENCES import_batches (id)
        ON UPDATE CASCADE ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    actor_user_id BIGINT UNSIGNED NULL,
    action VARCHAR(64) NOT NULL,
    entity_type VARCHAR(64) NOT NULL,
    entity_id VARCHAR(128) NULL,
    detail JSON NULL,
    ip_address VARCHAR(45) NULL,
    created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (id),
    KEY ix_audit_log_created_at (created_at_utc),
    KEY ix_audit_log_actor_created (actor_user_id, created_at_utc),
    KEY ix_audit_log_entity (entity_type, entity_id),
    CONSTRAINT fk_audit_log_actor
        FOREIGN KEY (actor_user_id) REFERENCES users (id)
        ON UPDATE CASCADE ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
