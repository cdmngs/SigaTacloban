from __future__ import annotations

import base64
import zlib
from datetime import date, datetime
from decimal import Decimal

from fastapi.routing import APIRoute
from sqlalchemy import select

from app.main import app
from app.models import AuditLog, Barangay, Incident, MlModelVersion, MlRun
from app.reporting import last_full_month_range, render_report_pdf


def assert_json_error(response, status_code: int, code: str) -> None:
    assert response.status_code == status_code
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"]["code"] == code


def pdf_has_text(pdf: bytes, text: str) -> bool:
    position = 0
    while True:
        marker = pdf.find(b"stream\n", position)
        if marker < 0:
            return False
        start = marker + len(b"stream\n")
        end = pdf.find(b"endstream", start)
        if end < 0:
            return False
        encoded_stream = pdf[start:end].rstrip(b"\r\n")
        try:
            decoded_stream = zlib.decompress(
                base64.a85decode(encoded_stream, adobe=True)
            )
        except (ValueError, zlib.error):
            position = end + len(b"endstream")
            continue
        if text.encode() in decoded_stream:
            return True
        position = end + len(b"endstream")


def login_as(client, role: str) -> None:
    response = client.post(
        "/auth/login",
        json={"email": f"{role}@bfp.gov.ph", "password": "ValidPass123!"},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert response.status_code == 200


def login_as_admin(client) -> None:
    login_as(client, "admin")


def test_api_errors_are_json_for_all_common_failure_statuses(seeded_client):
    headers = {"X-Requested-With": "SigaTacloban"}

    assert_json_error(seeded_client.get("/api/not-a-route"), 404, "NOT_FOUND")
    assert_json_error(seeded_client.get("/api/auth/login"), 405, "METHOD_NOT_ALLOWED")
    assert_json_error(
        seeded_client.post("/api/auth/login", json={}, headers=headers),
        422,
        "VALIDATION_ERROR",
    )

    def fail():
        raise RuntimeError("internal detail must not be exposed")

    route = APIRoute("/api/test-internal-error", fail, methods=["GET"])
    api_fallback_index = next(
        index
        for index, existing in enumerate(app.router.routes)
        if getattr(existing, "name", None) == "missing_api_path"
    )
    app.router.routes.insert(api_fallback_index, route)
    try:
        response = seeded_client.get("/api/test-internal-error")
    finally:
        app.router.routes.remove(route)

    assert_json_error(response, 500, "INTERNAL_ERROR")
    assert "internal detail" not in response.text


def test_supported_empty_endpoints_return_empty_payloads(seeded_client):
    login_as_admin(seeded_client)

    assert seeded_client.get("/api/notifications").json() == {"items": []}
    assert seeded_client.get("/api/alerts").json() == {"items": []}
    assert seeded_client.get("/api/stations").json() == {"stations": []}
    assert seeded_client.get("/api/map/stations").json() == {"stations": []}
    empty_coverage = seeded_client.get("/api/coverage").json()
    assert empty_coverage["available"] is False
    assert empty_coverage["stations"] == []
    assert empty_coverage["items"] == []
    assert empty_coverage["summary"]["covered_count"] is None
    assert empty_coverage["summary"]["underserved_count"] is None
    assert empty_coverage["configuration"]["distance_basis"] == (
        "area_weighted_barangay_polygon_centroid"
    )
    assert seeded_client.get("/api/reports").json() == {"items": []}
    empty_stats = seeded_client.get("/api/stats/overview?year=2025").json()
    assert empty_stats["total_incidents"] == 0
    assert empty_stats["total_damage_php"] is None
    assert empty_stats["total_casualties"] is None


def test_barangays_endpoint_exposes_only_psgc_coded_rows(
    seeded_client,
    db_session_factory,
):
    with db_session_factory() as session:
        session.add_all(
            [
                Barangay(
                    name="Brgy. Official",
                    city="Tacloban City",
                    psgc_code="083747999",
                ),
                Barangay(name="Brgy. Unresolved", city="Tacloban City"),
            ]
        )
        session.commit()

    login_as_admin(seeded_client)
    response = seeded_client.get("/api/barangays")

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"id": 1, "name": "Brgy. Official"},
        ],
    }


def test_model_evaluation_is_empty_for_analysts_and_denied_to_other_roles(seeded_client):
    login_as(seeded_client, "analyst")
    response = seeded_client.get("/api/models/evaluation")
    assert response.status_code == 200
    assert response.json()["models"] == []
    assert response.json()["uploadedRecords"] == 0

    login_as(seeded_client, "operations")
    denied = seeded_client.get("/api/models/evaluation")
    assert_json_error(denied, 403, "FORBIDDEN")


def test_ml_readiness_permissions_and_empty_gates(seeded_client):
    login_as(seeded_client, "analyst")
    response = seeded_client.get("/api/ml/readiness")
    assert response.status_code == 200
    payload = response.json()
    assert payload["row_count"] == 0
    assert payload["barangay_incident_bins"] == {"0": 0, "1": 0, "2+": 0}
    assert payload["targets"]["barangay_risk"]["passed"] is False
    assert payload["targets"]["severity"]["passed"] is False
    assert payload["targets"]["response_time"]["passed"] is False
    assert payload["targets"]["weather_analysis"]["passed"] is False
    assert payload["provenance"]["mock_status_unverified"] is False

    login_as(seeded_client, "operations")
    assert_json_error(seeded_client.get("/api/ml/readiness"), 403, "FORBIDDEN")

    login_as(seeded_client, "admin")
    assert seeded_client.get("/api/ml/readiness").status_code == 200


def test_ml_readiness_gate_pass_and_model_audit_entries(
    seeded_client,
    db_session_factory,
):
    with db_session_factory() as session:
        barangays = [
            Barangay(name=f"Brgy. ML {index}", city="Tacloban City", psgc_code=f"ML{index}")
            for index in range(1, 31)
        ]
        session.add_all(barangays)
        session.flush()
        for index in range(30):
            year = 2022 + (index % 3)
            severity = ("low", "moderate", "high")[index % 3]
            session.add(
                Incident(
                    incident_id=f"ML-{index}",
                    barangay_id=barangays[index % len(barangays)].id,
                    incident_datetime_utc=datetime(year, 1, (index % 28) + 1, 12, 0),
                    severity=severity,
                    fire_class="Residential",
                    alarm_status="1st Alarm",
                    cause="Electrical",
                    latitude=11.24,
                    longitude=125.0,
                    response_time_min=10 + index,
                    injured=0,
                    fatalities=0,
                    damage_php=1000,
                    mock_fields={},
                )
            )
        session.commit()

    login_as(seeded_client, "analyst")
    readiness = seeded_client.get("/api/ml/readiness")
    assert readiness.status_code == 200
    payload = readiness.json()
    assert payload["targets"]["severity"]["passed"] is True
    assert payload["targets"]["response_time"]["passed"] is True
    assert payload["targets"]["weather_analysis"]["passed"] is True
    assert payload["targets"]["barangay_risk"]["passed"] is True

    run = seeded_client.post(
        "/api/ml/runs",
        json={"target": "severity", "mode": "exploratory", "params": {"random_seed": 42}},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert run.status_code == 202
    run_id = int(run.json()["id"])

    version = seeded_client.post(
        "/api/ml/model-versions",
        json={"run_id": run_id, "version_label": "v1", "model_card": {"target": "severity"}},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert version.status_code == 201
    version_id = int(version.json()["id"])

    login_as(seeded_client, "analyst")
    denied = seeded_client.post(
        f"/api/ml/model-versions/{version_id}/approve",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert_json_error(denied, 403, "FORBIDDEN")

    login_as(seeded_client, "admin")
    approved = seeded_client.post(
        f"/api/ml/model-versions/{version_id}/approve",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert approved.status_code == 409
    assert approved.json()["error"]["code"] == "ML_APPROVAL_NOT_ALLOWED"

    retired = seeded_client.post(
        f"/api/ml/model-versions/{version_id}/retire",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert retired.status_code == 200
    assert retired.json()["status"] == "retired"

    with db_session_factory() as session:
        actions = set(
            session.scalars(
                select(AuditLog.action).where(AuditLog.action.in_((
                    "ml_run_created",
                    "ml_model_version_created",
                    "ml_model_version_approved",
                    "ml_model_version_retired",
                )))
            ).all()
        )
        assert actions == {
            "ml_run_created",
            "ml_model_version_created",
            "ml_model_version_retired",
        }


def test_fixture_approved_prediction_is_visible_then_hidden_after_retire(
    seeded_client,
    db_session_factory,
):
    login_as(seeded_client, "analyst")
    before = seeded_client.get("/api/map/risk").json()

    none = seeded_client.get("/api/ml/predictions/barangay_risk?barangay_id=1")
    assert none.status_code == 404
    assert none.json()["error"]["code"] == "NO_APPROVED_MODEL"

    with db_session_factory() as session:
        run = MlRun(
            target="barangay_risk",
            mode="full",
            status="completed",
            created_by_user_id=1,
            data_snapshot_hash="a" * 64,
            metrics={"roc_auc": 0.75},
            baseline_metrics={"historical_index": {"roc_auc": 0.70}},
        )
        session.add(run)
        session.flush()
        version = MlModelVersion(
            run_id=run.id,
            version_label="fixture-v1",
            artifact_path="model_artifacts/fixture.joblib",
            status="approved",
            approved_by_user_id=1,
            approved_at_utc=datetime(2026, 12, 1),
            model_card={
                "target": "barangay_risk",
                "window_days": 30,
                "relative_score": 71.4,
                "rank": 3,
                "evaluation_date": "2026-12-01",
                "baseline_comparison": "Beat the historical index by 0.05 on the test period.",
                "features_used": ["prior_count_1y", "month"],
                "features_excluded": ["cause", "response_time_min", "coordinates"],
                "known_limitations": ["Experimental; not a fire prediction."],
                "beats_baseline": True,
            },
        )
        session.add(version)
        session.commit()
        version_id = version.id

    fixture = seeded_client.get("/api/ml/predictions/barangay_risk?barangay_id=1")
    assert fixture.status_code == 200
    assert fixture.json()["relative_score"] == 71.4
    assert fixture.json()["rank"] == 3
    assert fixture.json()["window"] == "next 30 days"
    assert fixture.json()["model_version"] == "fixture-v1"
    assert fixture.json()["label"] == "Model output (experimental, not a fire prediction)"

    audit = seeded_client.post(
        "/api/ml/predictions/view-audit",
        json={"target": "barangay_risk", "view": "bulk"},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert audit.status_code == 200

    after = seeded_client.get("/api/map/risk").json()
    assert after["items"] == before["items"]
    assert after["analysis_window"] == before["analysis_window"]
    assert after["formula_version"] == before["formula_version"]

    login_as(seeded_client, "admin")
    retired = seeded_client.post(
        f"/api/ml/versions/{version_id}/retire",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert retired.status_code == 200

    login_as(seeded_client, "analyst")
    hidden = seeded_client.get("/api/ml/predictions/barangay_risk?barangay_id=1")
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "NO_APPROVED_MODEL"


def test_alert_rules_are_persisted_and_role_restricted(seeded_client):
    login_as_admin(seeded_client)
    rules = {
        "moderateThreshold": 45,
        "highThreshold": 65,
        "veryHighThreshold": 85,
        "channels": {"inApp": True, "email": True, "sms": False},
        "quietHours": True,
        "recipients": {
            "admin": True,
            "prevention": True,
            "operations": False,
            "analyst": False,
        },
    }
    saved = seeded_client.put(
        "/api/alerts/rules",
        json=rules,
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert saved.status_code == 200
    assert seeded_client.get("/api/alerts/rules").json() == rules

    login_as(seeded_client, "operations")
    denied = seeded_client.put(
        "/api/alerts/rules",
        json=rules,
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert_json_error(denied, 403, "FORBIDDEN")


def test_whatif_scenario_crud_is_private_and_validated(seeded_client, db_session_factory):
    with db_session_factory() as session:
        session.add(Barangay(id=101, name="Brgy. 101", city="Tacloban City"))
        session.commit()

    headers = {"X-Requested-With": "SigaTacloban"}
    login_as(seeded_client, "admin")
    created = seeded_client.post(
        "/api/what-if/scenarios",
        json={
            "name": "Typhoon Planning",
            "barangay_id": 101,
            "conditions": {
                "high_temp": 33,
                "low_humidity": 80,
                "low_rain": 1,
                "strong_wind": 20,
                "forecast_days": 7,
            },
            "score": 72.5,
        },
        headers=headers,
    )
    assert created.status_code == 201
    scenario = created.json()
    assert scenario["name"] == "Typhoon Planning"
    assert scenario["score"] == 72.5

    listed = seeded_client.get("/api/what-if/scenarios")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [scenario["id"]]

    renamed = seeded_client.patch(
        f"/api/what-if/scenarios/{scenario['id']}",
        json={"name": "Storm Preparation"},
        headers=headers,
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Storm Preparation"

    login_as(seeded_client, "prevention")
    assert seeded_client.get("/api/what-if/scenarios").json()["items"] == []
    assert seeded_client.get(f"/api/what-if/scenarios/{scenario['id']}").status_code == 404
    assert seeded_client.patch(
        f"/api/what-if/scenarios/{scenario['id']}",
        json={"name": "Unauthorized Rename"},
        headers=headers,
    ).status_code == 404
    assert seeded_client.delete(
        f"/api/what-if/scenarios/{scenario['id']}",
        headers=headers,
    ).status_code == 404

    login_as(seeded_client, "admin")
    invalid_name = seeded_client.post(
        "/api/what-if/scenarios",
        json={
            "name": " ",
            "barangay_id": 101,
            "conditions": {
                "high_temp": 33,
                "low_humidity": 80,
                "low_rain": 1,
                "strong_wind": 20,
                "forecast_days": 7,
            },
        },
        headers=headers,
    )
    assert invalid_name.status_code == 422

    invalid_range = seeded_client.post(
        "/api/what-if/scenarios",
        json={
            "name": "Invalid Range",
            "barangay_id": 101,
            "conditions": {
                "high_temp": 33,
                "low_humidity": 101,
                "low_rain": 1,
                "strong_wind": 20,
                "forecast_days": 8,
            },
        },
        headers=headers,
    )
    assert invalid_range.status_code == 422
    assert invalid_range.json()["error"]["code"] == "VALIDATION_ERROR"

    login_as(seeded_client, "operations")
    assert seeded_client.get("/api/what-if/scenarios").status_code == 403
    assert seeded_client.post(
        "/api/what-if/scenarios",
        json={"name": "Denied", "barangay_id": 101, "conditions": {}},
        headers=headers,
    ).status_code == 403

    login_as(seeded_client, "admin")
    deleted = seeded_client.delete(
        f"/api/what-if/scenarios/{scenario['id']}",
        headers=headers,
    )
    assert deleted.status_code == 204
    assert seeded_client.get(f"/api/what-if/scenarios/{scenario['id']}").status_code == 404


def test_legacy_whatif_routes_are_removed(seeded_client):
    login_as_admin(seeded_client)
    assert seeded_client.get("/api/whatif/areas").status_code == 404
    assert seeded_client.get("/api/whatif/scenarios").status_code == 404
    assert seeded_client.post(
        "/api/whatif/scenarios",
        json={},
        headers={"X-Requested-With": "SigaTacloban"},
    ).status_code == 404
    assert seeded_client.delete(
        "/api/whatif/scenarios/1",
        headers={"X-Requested-With": "SigaTacloban"},
    ).status_code == 404


def test_barangay_without_incidents_has_null_risk(seeded_client, db_session_factory):
    with db_session_factory() as session:
        session.add_all(
            [
                Barangay(
                    name="Brgy. Empty",
                    city="Tacloban City",
                    psgc_code="083747998",
                ),
                Barangay(name="Brgy. Unresolved", city="Tacloban City"),
            ]
        )
        session.commit()

    login_as_admin(seeded_client)
    response = seeded_client.get("/api/map/risk")

    assert response.status_code == 200
    item = next(
        item
        for item in response.json()["items"]
        if item["barangay"] == "Brgy. Empty"
    )
    assert item["risk_index"] is None
    assert item["reason"] == "no incidents recorded"
    assert not any(
        entry["barangay"] == "Brgy. Unresolved"
        for entry in response.json()["items"]
    )


def test_false_mock_flags_do_not_mark_statistics_as_mock(seeded_client, db_session_factory):
    with db_session_factory() as session:
        area = Barangay(name="Brgy. Verified", city="Tacloban City")
        session.add(area)
        session.flush()
        session.add(
            Incident(
                incident_id="TAC-2025-002",
                barangay_id=area.id,
                incident_datetime_utc=datetime(2025, 1, 2, 1, 0),
                mock_fields={"cause": False, "coordinates": False},
            )
        )
        session.commit()

    login_as_admin(seeded_client)
    stats = seeded_client.get("/api/stats/overview?year=2025").json()
    assert stats["includes_mock_fields"] is False


def test_report_pdf_includes_incident_data_and_empty_state(
    seeded_client,
    db_session_factory,
):
    login_as_admin(seeded_client)
    with db_session_factory() as session:
        area = Barangay(name="Brgy. Report", city="Tacloban City")
        session.add(area)
        session.flush()
        session.add(
            Incident(
                incident_id="TAC-2025-001",
                barangay_id=area.id,
                incident_datetime_utc=datetime(2025, 1, 2, 1, 0),
                injured=0,
                fatalities=0,
                damage_php=Decimal("1250.00"),
                mock_fields={"coordinates": True},
            )
        )
        session.commit()

    settings = {
        "title": "Test report",
        "dateStart": "2025-01-01",
        "dateEnd": "2025-12-31",
        "areaId": "",
    }
    created = seeded_client.post(
        "/api/reports",
        json={"settings": settings},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert created.status_code == 201
    report_id = created.json()["id"]
    snapshot = created.json()["snapshot"]
    assert snapshot["summary"]["incidentCount"] == 1
    assert snapshot["summary"]["totalDamagePhp"] == "1250.00"
    assert snapshot["summary"]["totalCasualties"] == 0
    assert snapshot["summary"]["includesMockFields"] is True
    assert snapshot["sectionStatus"]["coverage"]["available"] is False
    assert snapshot["sectionStatus"]["coverage"]["reason"]
    assert snapshot["sectionStatus"]["mlSummary"]["available"] is False

    detail = seeded_client.get(f"/api/reports/{report_id}")
    assert detail.status_code == 200
    assert detail.json()["snapshot"] == snapshot

    pdf = seeded_client.get(f"/api/reports/{report_id}/pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF")
    assert pdf_has_text(pdf.content, "fields marked as mock")
    repeated_pdf = seeded_client.get(f"/api/reports/{report_id}/pdf")
    assert repeated_pdf.content == pdf.content

    empty_settings = {**settings, "dateStart": "2016-01-01", "dateEnd": "2016-12-31"}
    empty_report = seeded_client.post(
        "/api/reports",
        json={"settings": empty_settings},
        headers={"X-Requested-With": "SigaTacloban"},
    )
    empty_pdf = seeded_client.get(
        f"/api/reports/{empty_report.json()['id']}/pdf"
    )
    assert empty_report.json()["snapshot"]["sectionStatus"]["executiveSummary"] == {
        "available": False,
        "reason": "No incidents are recorded in this report window.",
    }
    assert empty_pdf.content.startswith(b"%PDF")


def test_2025_report_snapshot_contains_all_19_incidents_and_is_immutable(
    seeded_client,
    db_session_factory,
):
    login_as_admin(seeded_client)
    with db_session_factory() as session:
        area = Barangay(name="Brgy. Report 2025", city="Tacloban City")
        session.add(area)
        session.flush()
        for day in range(1, 20):
            session.add(
                Incident(
                    incident_id=f"TAC-2025-{day:03d}",
                    barangay_id=area.id,
                    incident_datetime_utc=datetime(2025, 1, day, 1, 0),
                    injured=0,
                    fatalities=0,
                    damage_php=Decimal("1000.00"),
                )
            )
        session.commit()

    created = seeded_client.post(
        "/api/reports",
        json={
            "title": "2025 incident report",
            "dateStart": "2025-01-01",
            "dateEnd": "2025-12-31",
            "areaId": "",
            "sections": ["executiveSummary", "incidentHistory", "trends"],
        },
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert created.status_code == 201
    report_id = created.json()["id"]
    assert created.json()["snapshot"]["summary"]["incidentCount"] == 19
    first_pdf = seeded_client.get(f"/api/reports/{report_id}/pdf").content
    assert any(item["id"] == report_id for item in seeded_client.get("/api/reports").json()["items"])

    with db_session_factory() as session:
        incident = session.scalar(
            select(Incident).where(Incident.incident_id == "TAC-2025-001")
        )
        incident.damage_php = Decimal("999999.00")
        session.commit()

    downloaded = seeded_client.get(f"/api/reports/{report_id}/pdf")
    assert downloaded.status_code == 200
    assert downloaded.content == first_pdf
    assert seeded_client.get(f"/api/reports/{report_id}").json()["snapshot"]["summary"]["incidentCount"] == 19

    login_as(seeded_client, "operations")
    denied = seeded_client.get(f"/api/reports/{report_id}")
    assert_json_error(denied, 403, "FORBIDDEN")

    login_as_admin(seeded_client)
    deleted = seeded_client.delete(
        f"/api/reports/{report_id}",
        headers={"X-Requested-With": "SigaTacloban"},
    )
    assert deleted.status_code == 204
    assert_json_error(seeded_client.get(f"/api/reports/{report_id}"), 404, "NOT_FOUND")


def test_last_full_month_range_uses_calendar_month_boundaries():
    assert last_full_month_range(date(2026, 1, 22)) == ("2025-12-01", "2025-12-31")
    assert last_full_month_range(date(2026, 3, 10)) == ("2026-02-01", "2026-02-28")


def test_report_pdf_is_a4_and_paginates_long_incident_history():
    snapshot = {
        "title": "Pagination check",
        "generatedAt": "2026-11-22T13:00:00+08:00",
        "window": {"label": "2025-01-01 through 2025-12-31"},
        "area": {"name": "All barangays"},
        "settings": {"sections": ["incidentHistory"]},
        "summary": {"includesMockFields": False},
        "sectionStatus": {
            "incidentHistory": {"available": True, "reason": None},
        },
        "incidentHistory": {
            "items": [
                {
                    "incidentId": f"TAC-2025-{number:03d}",
                    "date": "2025-01-01 09:00",
                    "barangay": "Brgy. 1",
                    "fireClass": "Residential",
                    "injured": 0,
                    "fatalities": 0,
                    "damagePhp": "1250.00",
                }
                for number in range(1, 101)
            ],
        },
    }

    pdf = render_report_pdf(snapshot)
    assert pdf.count(b"/MediaBox [ 0 0 595.2756 841.8898 ]") >= 2
    assert pdf.count(b"/Type /Page\n") >= 2
