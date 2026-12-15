from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import posixpath
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import xml.etree.ElementTree as ET

from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.audit import utc_now, write_audit
from app.db import SessionLocal
from app.importer import parse_csv
from app.models import Barangay, ImportBatch, Incident


MANILA = ZoneInfo("Asia/Manila")
SOURCE_CSV = ROOT / "SigaTacloban_incidents_import.csv"
SOURCE_WORKBOOK = ROOT / "SigaTacloban_incidents_enriched.xlsx"
RECONCILIATION_EXPORT = ROOT / "data" / "reconciliation" / "pre_import_20_rows.csv"
SYNTHETIC_FIELDS = ("cause", "response_time_min", "coordinates", "severity")
EXPORTED_SOURCE_FIELDS = (
    "incident_id",
    "incident_datetime_utc",
    "barangay_id",
    "location_text",
    "fire_class",
    "severity",
    "alarm_status",
    "cause",
    "response_time_min",
    "latitude",
    "longitude",
    "injured",
    "fatalities",
    "damage_php",
    "notes",
    "mock_fields",
)


def _column_index(reference: str) -> int:
    letters = re.match(r"[A-Z]+", reference)
    if letters is None:
        raise ValueError(f"Invalid workbook cell reference: {reference}")
    index = 0
    for character in letters.group(0):
        index = index * 26 + ord(character) - ord("A") + 1
    return index - 1


def load_source_quality_flags(
    workbook_path: Path,
    source_ids: set[str],
) -> dict[str, str]:
    namespace = {
        "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "office_rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "package_rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    }

    with zipfile.ZipFile(workbook_path) as workbook:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in workbook.namelist():
            shared_xml = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(text_node.text or "" for text_node in item.findall(".//main:t", namespace))
                for item in shared_xml.findall("main:si", namespace)
            ]

        workbook_xml = ET.fromstring(workbook.read("xl/workbook.xml"))
        relationships_xml = ET.fromstring(workbook.read("xl/_rels/workbook.xml.rels"))
        relationships = {
            item.attrib["Id"]: item.attrib["Target"]
            for item in relationships_xml.findall("package_rel:Relationship", namespace)
        }
        sheet = next(
            (
                item
                for item in workbook_xml.findall("main:sheets/main:sheet", namespace)
                if item.attrib.get("name") == "Incidents_Enriched"
            ),
            None,
        )
        if sheet is None:
            raise ValueError("The enriched workbook is missing its Incidents_Enriched sheet.")

        target = relationships[sheet.attrib[f"{{{namespace['office_rel']}}}id"]]
        sheet_path = (
            target.lstrip("/")
            if target.startswith("/")
            else posixpath.normpath(posixpath.join("xl", target))
        )
        sheet_xml = ET.fromstring(workbook.read(sheet_path))
        rows: list[dict[int, str]] = []
        for row in sheet_xml.findall(".//main:sheetData/main:row", namespace):
            values: dict[int, str] = {}
            for cell in row.findall("main:c", namespace):
                index = _column_index(cell.attrib.get("r", ""))
                cell_type = cell.attrib.get("t")
                value_node = cell.find("main:v", namespace)
                if cell_type == "inlineStr":
                    value = "".join(
                        node.text or "" for node in cell.findall(".//main:t", namespace)
                    )
                elif value_node is None:
                    value = ""
                elif cell_type == "s":
                    value = shared_strings[int(value_node.text or "0")]
                else:
                    value = value_node.text or ""
                values[index] = value.strip()
            rows.append(values)

    header = next(
        (
            row
            for row in rows
            if "Incident ID" in row.values() and "Data-quality flags" in row.values()
        ),
        None,
    )
    if header is None:
        raise ValueError("The enriched workbook is missing its incident quality headers.")
    columns = {value: index for index, value in header.items()}
    quality_flags: dict[str, str] = {}
    for row in rows:
        incident_id = row.get(columns["Incident ID"], "")
        if incident_id in source_ids:
            quality_flags[incident_id] = row.get(columns["Data-quality flags"], "")

    missing_ids = source_ids - quality_flags.keys()
    if missing_ids:
        raise ValueError(
            f"The enriched workbook has no quality flags for {len(missing_ids)} source incidents."
        )
    return quality_flags


def _is_unknown_barangay(name: str, flags: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", name.casefold())
    return (
        normalized in {"", "unknown", "notstated", "na"}
        or "barangay not stated" in flags.casefold()
    )


def _source_records(
    content: bytes,
    quality_flags: dict[str, str],
    barangay_lookup: dict[str, int],
) -> tuple[list[dict[str, Any]], int]:
    text_content = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text_content))
    if not reader.fieldnames:
        raise ValueError("The source CSV is missing its header.")

    original_rows = list(reader)
    incident_ids = [str(row.get("incident_id") or "").strip() for row in original_rows]
    if not all(incident_ids) or len(set(incident_ids)) != len(incident_ids):
        raise ValueError("Source incident IDs must be present and unique.")

    transformed_rows: list[dict[str, str]] = []
    unresolved_ids: set[str] = set()
    for row, incident_id in zip(original_rows, incident_ids):
        flags = quality_flags[incident_id]
        transformed = {key: value or "" for key, value in row.items() if key is not None}
        barangay_name = transformed.get("barangay", "")
        if _is_unknown_barangay(barangay_name, flags):
            transformed["barangay"] = ""
        elif barangay_name.casefold() not in barangay_lookup:
            transformed["barangay"] = ""
            unresolved_ids.add(incident_id)
        transformed_rows.append(transformed)

    serialized = io.StringIO(newline="")
    writer = csv.DictWriter(serialized, fieldnames=reader.fieldnames)
    writer.writeheader()
    writer.writerows(transformed_rows)
    parsed_rows, errors = parse_csv(serialized.getvalue(), barangay_lookup)
    if errors:
        examples = "; ".join(
            f"row {item['row']}: {item['code']} ({item['message']})"
            for item in errors[:5]
        )
        raise ValueError(f"Source CSV validation failed ({len(errors)} errors): {examples}")

    parsed_by_id = {row["incident_id"]: row for row in parsed_rows}
    if parsed_by_id.keys() != set(incident_ids):
        raise ValueError("The importer did not parse every source incident.")

    records: list[dict[str, Any]] = []
    for source_row, incident_id in zip(original_rows, incident_ids):
        flags = quality_flags[incident_id]
        quality_text = flags.casefold()
        record = dict(parsed_by_id[incident_id])
        record["mock_fields"] = {
            **(record.get("mock_fields") or {}),
            **{field: True for field in SYNTHETIC_FIELDS},
        }
        if _is_unknown_barangay(source_row.get("barangay", ""), flags):
            record["barangay_id"] = None
            record["mock_fields"]["barangay_unknown"] = True
        elif incident_id in unresolved_ids:
            record["barangay_id"] = None
            record["mock_fields"]["barangay_unresolved"] = True
        if "barangay inferred" in quality_text:
            record["mock_fields"]["barangay_inferred"] = True
        if "casualties n/a in letter" in quality_text:
            record["injured"] = None
            record["fatalities"] = None
        records.append(record)
    return records, len(unresolved_ids)


def _same_source_values(existing: Incident, record: dict[str, Any]) -> bool:
    return all(getattr(existing, field) == record.get(field) for field in EXPORTED_SOURCE_FIELDS)


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _export_pre_import_rows(
    db: Session,
    incident_ids: set[str],
    destination: Path,
) -> bool:
    if not incident_ids:
        return False
    if destination.exists():
        with destination.open(encoding="utf-8", newline="") as source:
            existing_ids = {
                row.get("incident_id", "")
                for row in csv.DictReader(source)
            }
        if existing_ids == incident_ids:
            return False
        raise FileExistsError(
            f"Refusing to overwrite an unrelated reconciliation export: {destination}"
        )

    statement = text("SELECT * FROM incidents WHERE incident_id IN :incident_ids").bindparams(
        bindparam("incident_ids", expanding=True)
    )
    result = db.execute(statement, {"incident_ids": sorted(incident_ids)})
    columns = list(result.keys())
    rows = result.fetchall()
    found_ids = {str(row._mapping["incident_id"]) for row in rows}
    if found_ids != incident_ids:
        raise RuntimeError("The reconciliation export did not select every conflicting row.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {column: _csv_value(row._mapping[column]) for column in columns}
            )
    return True


def run(
    source_path: Path = SOURCE_CSV,
    metadata_workbook: Path = SOURCE_WORKBOOK,
    *,
    session_factory: sessionmaker | None = None,
    reconciliation_export_path: Path = RECONCILIATION_EXPORT,
    reconcile_id_collisions: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    if not source_path.is_file():
        raise FileNotFoundError(f"Source CSV not found: {source_path}")
    if not metadata_workbook.is_file():
        raise FileNotFoundError(f"Quality metadata workbook not found: {metadata_workbook}")
    content = source_path.read_bytes()
    if len(content) > 10 * 1024 * 1024:
        raise ValueError("Source CSV must be 10 MB or smaller.")
    if session_factory is None:
        session_factory = SessionLocal
    if session_factory is None:
        raise RuntimeError("DATABASE_URL is not set.")

    with source_path.open(encoding="utf-8-sig", newline="") as source:
        source_rows = list(csv.DictReader(source))
    source_ids = {str(row.get("incident_id") or "").strip() for row in source_rows}
    if "" in source_ids or len(source_ids) != len(source_rows):
        raise ValueError("Source incident IDs must be present and unique.")
    quality_flags = load_source_quality_flags(metadata_workbook, source_ids)

    with session_factory() as db:
        barangay_lookup = {
            row.name.casefold(): row.id
            for row in db.scalars(select(Barangay)).all()
        }
        records, unresolved_barangays = _source_records(
            content,
            quality_flags,
            barangay_lookup,
        )
        existing_by_id = {
            row.incident_id: row
            for row in db.scalars(
                select(Incident).where(Incident.incident_id.in_(source_ids))
            ).all()
        }
        existing_by_event: dict[tuple[datetime, int], Incident] = {}
        for existing in db.scalars(select(Incident)).all():
            if existing.incident_datetime_utc is not None and existing.barangay_id is not None:
                existing_by_event[
                    (existing.incident_datetime_utc, existing.barangay_id)
                ] = existing

        updates: list[tuple[Incident, dict[str, Any]]] = []
        inserts: list[dict[str, Any]] = []
        duplicates = 0
        conflicts: list[str] = []
        for record in records:
            existing = existing_by_id.get(record["incident_id"])
            if existing is not None:
                if _same_source_values(existing, record):
                    duplicates += 1
                elif reconcile_id_collisions:
                    updates.append((existing, record))
                else:
                    conflicts.append(record["incident_id"])
                continue

            event_key = (
                record["incident_datetime_utc"],
                record["barangay_id"],
            )
            matching_event = (
                existing_by_event.get(event_key)
                if event_key[0] is not None and event_key[1] is not None
                else None
            )
            if matching_event is not None:
                duplicates += 1
            else:
                inserts.append(record)

        if conflicts:
            raise ValueError(
                f"{len(conflicts)} source IDs collide with different existing events; "
                "review them or pass --reconcile-id-collisions after authorization."
            )

        summary = {
            "source_rows": len(records),
            "updated": len(updates),
            "inserted": len(inserts),
            "rows_imported": len(updates) + len(inserts),
            "skipped": duplicates,
            "duplicates": duplicates,
            "unknown_barangays": sum(
                bool(record["mock_fields"].get("barangay_unknown")) for record in records
            ),
            "unresolved_barangays": unresolved_barangays,
            "inferred_barangays": sum(
                bool(record["mock_fields"].get("barangay_inferred")) for record in records
            ),
            "reconciliation_export": None,
            "dry_run": dry_run,
        }
        if dry_run:
            return summary

        export_ids = {existing.incident_id for existing, _ in updates}
        if export_ids:
            exported = _export_pre_import_rows(
                db,
                export_ids,
                reconciliation_export_path,
            )
            summary["reconciliation_export"] = (
                str(reconciliation_export_path.resolve()) if exported else "already present and verified"
            )

        if not updates and not inserts:
            return summary

        now = utc_now()
        batch = ImportBatch(
            source_filename=source_path.name,
            source_sha256=hashlib.sha256(content).hexdigest(),
            status="processing",
            total_rows=len(records),
            imported_rows=0,
            rejected_rows=0,
            started_at_utc=now,
            created_at_utc=now,
        )
        db.add(batch)
        db.flush()

        for existing, record in updates:
            changed_fields = [
                field
                for field in EXPORTED_SOURCE_FIELDS
                if getattr(existing, field) != record.get(field)
            ]
            for field in EXPORTED_SOURCE_FIELDS:
                setattr(existing, field, record.get(field))
            existing.import_batch_id = batch.id
            existing.source_filename = source_path.name
            write_audit(
                db,
                actor_user_id=None,
                action="incident_reconciled",
                entity_type="incident",
                entity_id=existing.incident_id,
                detail={
                    "message": "reconciled to BFP source",
                    "source_filename": source_path.name,
                    "changed_fields": changed_fields,
                },
            )

        for record in inserts:
            db.add(
                Incident(
                    **record,
                    import_batch_id=batch.id,
                    source_filename=source_path.name,
                    created_at_utc=now,
                )
            )

        imported = len(updates) + len(inserts)
        batch.imported_rows = imported
        batch.status = "completed"
        batch.finished_at_utc = utc_now()
        db.commit()
        summary["batch_id"] = batch.id
        return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import and reconcile source BFP incidents with provenance markers."
    )
    parser.add_argument("--source", type=Path, default=SOURCE_CSV)
    parser.add_argument("--metadata-workbook", type=Path, default=SOURCE_WORKBOOK)
    parser.add_argument(
        "--reconciliation-export",
        type=Path,
        default=RECONCILIATION_EXPORT,
    )
    parser.add_argument(
        "--reconcile-id-collisions",
        action="store_true",
        help="Update existing records with matching incident IDs from the authoritative source.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                run(
                    args.source,
                    args.metadata_workbook,
                    reconciliation_export_path=args.reconciliation_export,
                    reconcile_id_collisions=args.reconcile_id_collisions,
                    dry_run=args.dry_run,
                ),
                default=str,
            )
        )
        return 0
    except (OSError, UnicodeDecodeError, ValueError, RuntimeError) as error:
        print(f"Source import failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
