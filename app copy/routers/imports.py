from __future__ import annotations

import csv
import hashlib
import io
from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.alerting import evaluate_alerts_background
from app.audit import utc_now
from app.db import get_db
from app.deps import require_permission
from app.importer import parse_csv
from app.models import (
    Barangay,
    ImportBatch,
    ImportError,
    Incident,
    User,
)


router = APIRouter(prefix="/imports", tags=["imports"])
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def api_error(code: str, message: str, status_code: int) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message}},
    )


def serialize_batch(batch: ImportBatch, imported_by_name: str | None = None) -> dict:
    return {
        "id": batch.id,
        "source_filename": batch.source_filename,
        "source_sha256": batch.source_sha256,
        "imported_by": imported_by_name,
        "status": batch.status,
        "total": batch.total_rows,
        "inserted": batch.imported_rows,
        "rejected": batch.rejected_rows,
        "duplicates": max(
            0,
            batch.total_rows - batch.imported_rows - batch.rejected_rows,
        ),
        "started_at": (
            batch.started_at_utc.isoformat()
            if batch.started_at_utc
            else None
        ),
        "finished_at": (
            batch.finished_at_utc.isoformat()
            if batch.finished_at_utc
            else None
        ),
    }


@router.post("/incidents")
async def import_incidents(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    dry_run: bool = Query(default=False),
    db: Session = Depends(get_db),
    actor=Depends(require_permission("manage_incidents")),
):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise api_error("INVALID_FILE_TYPE", "Only CSV files are accepted.", 422)

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise api_error("FILE_TOO_LARGE", "CSV file must be 10 MB or smaller.", 413)
    if not content:
        raise api_error("EMPTY_FILE", "CSV file is empty.", 422)

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise api_error("INVALID_ENCODING", "CSV must be UTF-8 encoded.", 422)

    barangays = {
        row.name.casefold(): row.id
        for row in db.scalars(select(Barangay)).all()
    }
    valid_rows, parse_errors = parse_csv(text, barangays)
    total = sum(1 for _ in _count_csv_rows(text))

    sha256 = hashlib.sha256(content).hexdigest()
    if dry_run:
        existing_rows = {
            record.incident_id: record
            for record in db.scalars(
                select(Incident).where(
                    Incident.incident_id.in_([
                        row["incident_id"] for row in valid_rows
                    ])
                )
            ).all()
        } if valid_rows else {}
        duplicates = sum(1 for row in valid_rows if row["incident_id"] in existing_rows)
        location_updates = sum(
            1
            for row in valid_rows
            if row["incident_id"] in existing_rows
            and not existing_rows[row["incident_id"]].location_text
            and row.get("location_text")
        )
        insertable = len(valid_rows) - duplicates
        return {
            "batch_id": None,
            "total": total,
            "inserted": 0 if dry_run else insertable,
            "duplicates": duplicates,
            "location_updates": location_updates,
            "rejected": len(parse_errors),
            "first_100_errors": parse_errors[:100],
            "dry_run": True,
        }

    batch = ImportBatch(
        source_filename=file.filename,
        source_sha256=sha256,
        status="processing",
        total_rows=total,
        imported_rows=0,
        rejected_rows=len(parse_errors),
        started_at_utc=utc_now(),
        imported_by_user_id=actor.id,
    )
    db.add(batch)
    db.flush()

    duplicates = 0
    inserted = 0
    location_updates = 0
    for row in valid_rows:
        existing = db.scalar(
            select(Incident).where(Incident.incident_id == row["incident_id"])
        )
        if existing is not None:
            duplicates += 1
            if not existing.location_text and row.get("location_text"):
                existing.location_text = row["location_text"]
                location_updates += 1
            continue
        incident = Incident(
            **row,
            import_batch_id=batch.id,
            source_filename=file.filename,
            created_at_utc=utc_now(),
        )
        db.add(incident)
        db.flush()
        inserted += 1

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

    batch.imported_rows = inserted
    batch.rejected_rows = len(parse_errors)
    batch.status = "completed_with_errors" if parse_errors else "completed"
    batch.finished_at_utc = utc_now()
    db.commit()
    if inserted:
        background_tasks.add_task(evaluate_alerts_background, db.get_bind())
    db.refresh(batch)

    return {
        "batch_id": batch.id,
        "total": total,
        "inserted": inserted,
        "duplicates": duplicates,
        "location_updates": location_updates,
        "rejected": len(parse_errors),
        "first_100_errors": parse_errors[:100],
        "dry_run": False,
    }


def _count_csv_rows(text: str) -> list[str]:
    import csv

    reader = csv.DictReader(io.StringIO(text))
    return list(reader)


@router.get("")
def list_import_batches(
    db: Session = Depends(get_db),
    _user=Depends(require_permission("manage_incidents")),
):
    batches = db.scalars(
        select(ImportBatch).order_by(ImportBatch.created_at_utc.desc())
    ).all()
    importer_ids = {
        batch.imported_by_user_id
        for batch in batches
        if batch.imported_by_user_id is not None
    }
    importers = {
        user.id: user.full_name
        for user in db.scalars(select(User).where(User.id.in_(importer_ids))).all()
    } if importer_ids else {}
    return {
        "items": [
            serialize_batch(batch, importers.get(batch.imported_by_user_id))
            for batch in batches
        ],
        "max_upload_bytes": MAX_UPLOAD_BYTES,
    }


@router.get("/{batch_id}/errors.csv")
def export_import_errors(
    batch_id: int,
    db: Session = Depends(get_db),
    _user=Depends(require_permission("manage_incidents")),
):
    batch = db.scalar(select(ImportBatch).where(ImportBatch.id == batch_id))
    if batch is None:
        raise api_error("IMPORT_NOT_FOUND", "Import batch not found.", 404)
    errors = db.scalars(
        select(ImportError)
        .where(ImportError.import_batch_id == batch_id)
        .order_by(ImportError.source_row_number.asc())
    ).all()
    output = io.StringIO(newline="")
    writer = csv.DictWriter(
        output,
        fieldnames=["source_row_number", "error_code", "error_message", "row_data"],
    )
    writer.writeheader()
    for error in errors:
        writer.writerow(
            {
                "source_row_number": error.source_row_number,
                "error_code": error.error_code,
                "error_message": error.error_message,
                "row_data": str(error.row_data or ""),
            }
        )
    return StreamingResponse(
        iter([output.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="import-{batch_id}-errors.csv"'
        },
    )
