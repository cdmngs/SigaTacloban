from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select

from app.models import AuditLog, Barangay, Incident
from scripts import import_source_incidents as source_import


ROOT = Path(__file__).resolve().parents[1]


def _seed_source_barangays(session_factory):
    with (ROOT / "SigaTacloban_incidents_import.csv").open(
        encoding="utf-8-sig",
        newline="",
    ) as source:
        rows = list(csv.DictReader(source))
    names = {
        row["barangay"].strip()
        for row in rows
        if row.get("barangay", "").strip().casefold() not in {"unknown", "not stated"}
        and row["barangay"].strip() not in {"Brgy. 3", "Brgy. 24P"}
    }
    with session_factory() as db:
        db.add_all(
            Barangay(name=name, city="Tacloban City")
            for name in sorted(names)
        )
        db.commit()


def test_source_import_marks_provenance_unknowns_and_is_idempotent(
    db_session_factory,
    tmp_path,
):
    _seed_source_barangays(db_session_factory)
    export_path = tmp_path / "pre_import.csv"
    first = source_import.run(
        ROOT / "SigaTacloban_incidents_import.csv",
        ROOT / "SigaTacloban_incidents_enriched.xlsx",
        session_factory=db_session_factory,
        reconciliation_export_path=export_path,
        reconcile_id_collisions=True,
    )
    assert first["inserted"] == 168
    assert first["updated"] == 0
    assert first["unknown_barangays"] == 3
    assert first["unresolved_barangays"] == 2
    assert first["inferred_barangays"] == 5

    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Incident)) == 168
        incidents = {
            row.incident_id: row
            for row in db.scalars(select(Incident)).all()
        }
        assert all(
            all(
                incidents[incident_id].mock_fields.get(field) is True
                for field in ("cause", "response_time_min", "coordinates", "severity")
            )
            for incident_id in incidents
        )
        unknown = incidents["TAC-2018-001"]
        assert unknown.barangay_id is None
        assert unknown.mock_fields["barangay_unknown"] is True
        inferred = incidents["TAC-2017-003"]
        assert inferred.barangay_id is not None
        assert inferred.mock_fields["barangay_inferred"] is True
        unresolved = incidents["TAC-2020-004"]
        assert unresolved.barangay_id is None
        assert unresolved.mock_fields["barangay_unresolved"] is True
        casualty_unknown = incidents["TAC-2025-001"]
        assert casualty_unknown.injured is None
        assert casualty_unknown.fatalities is None

    second = source_import.run(
        ROOT / "SigaTacloban_incidents_import.csv",
        ROOT / "SigaTacloban_incidents_enriched.xlsx",
        session_factory=db_session_factory,
        reconciliation_export_path=export_path,
        reconcile_id_collisions=True,
    )
    assert second["inserted"] == 0
    assert second["updated"] == 0
    assert second["skipped"] == 168
    assert second["duplicates"] == 168


def test_source_id_reconciliation_exports_before_update_and_audits(
    db_session_factory,
    tmp_path,
):
    with db_session_factory() as db:
        barangay = Barangay(name="Brgy. 56", city="Tacloban City")
        db.add(barangay)
        db.flush()
        db.add(
            Incident(
                incident_id="TAC-2016-001",
                barangay_id=barangay.id,
                incident_datetime_utc=datetime(2024, 1, 1, 12, 0),
                fire_class="Test",
                mock_fields={},
            )
        )
        db.commit()

    export_path = tmp_path / "reconciliation" / "pre_import_20_rows.csv"
    result = source_import.run(
        ROOT / "SigaTacloban_incidents_import.csv",
        ROOT / "SigaTacloban_incidents_enriched.xlsx",
        session_factory=db_session_factory,
        reconciliation_export_path=export_path,
        reconcile_id_collisions=True,
    )
    assert result["updated"] == 1
    assert result["inserted"] == 167
    with export_path.open(encoding="utf-8", newline="") as source:
        exported = list(csv.DictReader(source))
    assert len(exported) == 1
    assert exported[0]["incident_id"] == "TAC-2016-001"
    assert exported[0]["incident_datetime_utc"].startswith("2024-01-01")
    assert set(Incident.__table__.columns.keys()).issubset(exported[0])

    with db_session_factory() as db:
        incident = db.scalar(
            select(Incident).where(Incident.incident_id == "TAC-2016-001")
        )
        assert incident.incident_datetime_utc == datetime(2015, 12, 31, 16, 19)
        audit = db.scalars(
            select(AuditLog).where(AuditLog.entity_id == "TAC-2016-001")
        ).one()
        assert audit.detail["message"] == "reconciled to BFP source"
