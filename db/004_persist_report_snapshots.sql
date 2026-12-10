ALTER TABLE generated_reports
    ADD COLUMN snapshot_json JSON NULL AFTER settings,
    ADD COLUMN pdf_bytes MEDIUMBLOB NULL AFTER snapshot_json;
