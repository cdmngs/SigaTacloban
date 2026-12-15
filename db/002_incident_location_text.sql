ALTER TABLE incidents
    ADD COLUMN location_text VARCHAR(255) NULL AFTER barangay_id;
