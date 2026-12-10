from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import utc_now
from app.db import SessionLocal
from app.importer import parse_csv
from app.models import Barangay, ImportBatch, ImportError, Incident


def run(file_path: Path, dry_run: bool) -> dict:
    if not file_path.is_file():
        raise FileNotFoundError(f"CSV file not found: {file_path}")
    if file_path.suffix.lower() != ".csv":
        raise ValueError("Only .csv files are accepted.")
    content = file_path.read_bytes()
    if len(content) > 10 * 1024 * 1024:
        raise ValueError("CSV file must be 10 MB or smaller.")
    text = content.decode("utf-8-sig")

    if SessionLocal is None:
        raise RuntimeError("DATABASE_URL is not set.")
    with SessionLocal() as db:
        barangays = {
            row.name.casefold(): row.id
            for row in db.scalars(select(Barangay)).all()
        }
        valid_rows, parse_errors = parse_csv(text, barangays)
        existing_ids = set(
            db.scalars(
                select(Incident.incident_id).where(
                    Incident.incident_id.in_([
                        row["incident_id"] for row in valid_rows
                    ])
                )
            ).all()
        ) if valid_rows else set()
        duplicates = sum(
            1
            for row in valid_rows
            if row["incident_id"] in existing_ids
        )
        existing_rows = {
            record.incident_id: record
            for record in db.scalars(
                select(Incident).where(Incident.incident_id.in_(existing_ids))
            ).all()
        } if existing_ids else {}
        location_updates = sum(
            1
            for row in valid_rows
            if row["incident_id"] in existing_rows
            and not existing_rows[row["incident_id"]].location_text
            and row.get("location_text")
        )
        total = len(text.splitlines()) - 1

        if dry_run:
            return {
                "batch_id": None,
                "total": total,
                "inserted": 0,
                "duplicates": duplicates,
                "location_updates": location_updates,
                "rejected": len(parse_errors),
                "first_100_errors": parse_errors[:100],
                "dry_run": True,
            }

        batch = ImportBatch(
            source_filename=file_path.name,
            source_sha256=hashhash(content),
            status="processing",
            total_rows=total,
            imported_rows=0,
            rejected_rows=len(parse_errors),
            started_at_utc=utc_now(),
        )
        db.add(batch)
        db.flush()

        inserted = 0
        location_updates = 0
        for row in valid_rows:
            if row["incident_id"] in existing_ids:
                existing = existing_rows[row["incident_id"]]
                if not existing.location_text and row.get("location_text"):
                    existing.location_text = row["location_text"]
                    location_updates += 1
                continue
            incident = Incident(
                **row,
                import_batch_id=batch.id,
                source_filename=file_path.name,
                created_at_utc=utc_now(),
            )
            db.add(incident)
            db.flush()
            inserted += 1
            existing_ids.add(row["incident_id"])
            existing_rows[row["incident_id"]] = incident

        for error in parse_errors:
            db.add(
                ImportError(
                    import_batch_id=batch.id,
                    source_row_number=int(error["row"]),
                    error_code=str(error["code"]),
                    error_message=str(error["message"]),
                    row_data={
                        key: value
                        for key, value in error.items()
                        if key not in {"row", "code", "message"}
                    } or None,
                    created_at_utc=utc_now(),
                )
            )

        duplicates = total - inserted - len(parse_errors)
        batch.imported_rows = inserted
        batch.rejected_rows = len(parse_errors)
        batch.status = "completed_with_errors" if parse_errors else "completed"
        batch.finished_at_utc = utc_now()
        db.commit()
        db.refresh(batch)
        return {
            "batch_id": batch.id,
            "total": total,
            "inserted": inserted,
            "duplicates": max(0, duplicates),
            "location_updates": location_updates,
            "rejected": len(parse_errors),
            "first_100_errors": parse_errors[:100],
            "dry_run": False,
        }


def hashhash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Import SigaTacloban incident CSV records.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.file, args.dry_run)
        print(result)
        return 0
    except (OSError, UnicodeDecodeError, ValueError, RuntimeError) as error:
        print(f"Import failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
