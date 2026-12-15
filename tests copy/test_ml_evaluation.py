from __future__ import annotations

import time

import pandas as pd
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app.ml import evaluation


CSRF = {"X-Requested-With": "SigaTacloban"}


def _login(client, role: str) -> None:
    response = client.post(
        "/auth/login",
        json={"email": f"{role}@bfp.gov.ph", "password": "ValidPass123!"},
        headers=CSRF,
    )
    assert response.status_code == 200


def _upload(client, content: bytes, filename: str = "fixture.csv"):
    return client.post(
        "/api/ml/evaluation/datasets",
        files={"file": (filename, content, "text/csv")},
        headers=CSRF,
    )


def _wait_for_job(client, job_id: int) -> dict:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = client.get(f"/api/ml/evaluation/training/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"completed", "failed"}:
            return job
        time.sleep(0.05)
    raise AssertionError("Training job did not finish within 15 seconds.")


def test_upload_validation_enforces_size_type_encoding_and_csv_caps(
    seeded_client,
    monkeypatch,
    tmp_path,
):
    _login(seeded_client, "analyst")
    monkeypatch.setattr(evaluation, "STORAGE_ROOT", tmp_path / "validation")

    non_csv = _upload(seeded_client, b"a,b\n1,2\n", "data.txt")
    assert non_csv.status_code == 415
    assert non_csv.json()["error"]["code"] == "CSV_REQUIRED"

    invalid_encoding = _upload(seeded_client, b"\xff,field\n1,2\n")
    assert invalid_encoding.status_code == 422
    assert invalid_encoding.json()["error"]["code"] == "INVALID_CSV_ENCODING"

    oversized = _upload(
        seeded_client,
        b"a,b\n" + (b"x" * (evaluation.MAX_UPLOAD_BYTES + 1)),
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "UPLOAD_TOO_LARGE"

    monkeypatch.setattr(evaluation, "MAX_CSV_ROWS", 2)
    too_many_rows = _upload(seeded_client, b"a,b\n1,2\n3,4\n5,6\n")
    assert too_many_rows.status_code == 413
    assert too_many_rows.json()["error"]["code"] == "CSV_ROW_LIMIT_EXCEEDED"

    monkeypatch.setattr(evaluation, "MAX_CSV_COLUMNS", 2)
    too_many_columns = _upload(seeded_client, b"a,b,c\n1,2,3\n")
    assert too_many_columns.status_code == 413
    assert too_many_columns.json()["error"]["code"] == "CSV_COLUMN_LIMIT_EXCEEDED"


def test_preparation_drops_duplicates_and_unusable_rows_and_reports_balance():
    frame, _ = evaluation._parse_csv_bytes(
        b"feature,cause,label\n"
        b"1,smoke,no\n"
        b"1,smoke,no\n"
        b"2,wood,yes\n"
        b"3,wood,yes\n"
        b", ,no\n"
        b"4,wood,\n"
        b"5,wood,no\n"
    )

    prepared = evaluation.prepare_dataframe(
        frame,
        "label",
        ["feature", "cause"],
    )

    report = prepared["report"]
    assert report["input_rows"] == 7
    assert report["duplicate_rows_dropped"] == 1
    assert report["prepared_rows"] == 4
    assert report["rejected_row_count"] == 3
    assert report["rejected_by_reason"] == {
        "duplicate row": 1,
        "all selected feature values are missing": 1,
        "missing target": 1,
    }
    assert report["class_balance"] == [
        {"class": "no", "count": 2, "percent": 50.0},
        {"class": "yes", "count": 2, "percent": 50.0},
    ]
    assert prepared["mock_fields"] == ["cause"]
    assert report["missing_value_rule"] == evaluation.MISSING_VALUE_RULE


def test_preparation_rejects_targets_with_one_class_or_rare_class():
    one_class = pd.DataFrame(
        {"feature": ["1", "2", "3"], "label": ["yes", "yes", "yes"]},
        dtype="string",
    )
    try:
        evaluation.prepare_dataframe(one_class, "label", ["feature"])
    except HTTPException as error:
        assert error.status_code == 422
        assert error.detail["error"]["code"] == "TARGET_REQUIRES_MULTIPLE_CLASSES"
    else:
        raise AssertionError("A one-class target must be rejected.")

    rare_class = pd.DataFrame(
        {"feature": ["1", "2", "3"], "label": ["yes", "yes", "no"]},
        dtype="string",
    )
    try:
        evaluation.prepare_dataframe(rare_class, "label", ["feature"])
    except HTTPException as error:
        assert error.status_code == 422
        assert error.detail["error"]["code"] == "TARGET_CLASS_TOO_SMALL"
    else:
        raise AssertionError("A class with one row must be rejected.")


def test_training_is_repeatable_and_persists_candidate_artifacts(
    seeded_client,
    monkeypatch,
    tmp_path,
):
    _login(seeded_client, "analyst")
    monkeypatch.setattr(evaluation, "STORAGE_ROOT", tmp_path / "private-evaluation")

    def run_training_inline(job_id, bind):
        factory = sessionmaker(
            bind=bind,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
        evaluation._run_training_job(job_id, factory)

    monkeypatch.setattr(evaluation, "_start_background_training", run_training_inline)
    rows = ["cause,weather,label"]
    for index in range(24):
        cause = "" if index == 0 else "electrical" if index % 2 else "cooking"
        weather = "" if index == 1 else str(20 + index)
        label = "fire" if index % 2 else "no_fire"
        rows.append(f"{cause},{weather},{label}")
    upload = _upload(seeded_client, ("\n".join(rows) + "\n").encode())
    assert upload.status_code == 201
    dataset_id = upload.json()["id"]

    prepared = seeded_client.post(
        f"/api/ml/evaluation/datasets/{dataset_id}/prepare",
        json={"target_column": "label", "feature_columns": ["cause", "weather"]},
        headers=CSRF,
    )
    assert prepared.status_code == 200
    assert prepared.json()["mock_fields"] == ["cause"]

    first_start = seeded_client.post(
        f"/api/ml/evaluation/datasets/{dataset_id}/train",
        json={"seed": 42},
        headers=CSRF,
    )
    assert first_start.status_code == 202
    first_job = _wait_for_job(seeded_client, first_start.json()["id"])
    assert first_job["status"] == "completed"
    first_models = seeded_client.get("/api/ml/evaluation/models").json()["items"]
    first_metrics = {
        model["algorithm"]: model["metrics"]
        for model in first_models
        if model["dataset_id"] == dataset_id
    }
    assert len(first_metrics) == 3
    assert all(
        len(model["confusion_matrix"]) == len(model["class_labels"]) == 2
        and all(len(row) == 2 for row in model["confusion_matrix"])
        for model in first_models
        if model["dataset_id"] == dataset_id
    )
    assert all(model["mock_fields"] == ["cause"] for model in first_models)
    assert all(
        model["evaluation_notice"] == evaluation.EVALUATION_NOTICE
        for model in first_models
    )

    second_start = seeded_client.post(
        f"/api/ml/evaluation/datasets/{dataset_id}/train",
        json={"seed": 42},
        headers=CSRF,
    )
    assert second_start.status_code == 202
    second_job = _wait_for_job(seeded_client, second_start.json()["id"])
    assert second_job["status"] == "completed"
    all_models = seeded_client.get("/api/ml/evaluation/models").json()["items"]
    second_metrics = {
        model["algorithm"]: model["metrics"]
        for model in all_models
        if model["training_job_id"] == second_start.json()["id"]
    }
    assert first_metrics == second_metrics
    assert sum(model["is_selected"] for model in all_models) == 1

    model_to_select = next(model for model in all_models if not model["is_selected"])
    selected_response = seeded_client.post(
        f"/api/ml/evaluation/models/{model_to_select['id']}/select",
        headers=CSRF,
    )
    assert selected_response.status_code == 200
    assert selected_response.json()["is_selected"] is True
    retrain_start = seeded_client.post(
        f"/api/ml/evaluation/models/{model_to_select['id']}/retrain",
        headers=CSRF,
    )
    assert retrain_start.status_code == 202
    retrain_job = _wait_for_job(seeded_client, retrain_start.json()["id"])
    assert retrain_job["status"] == "completed"
    models_after_retrain = seeded_client.get("/api/ml/evaluation/models").json()["items"]
    assert sum(model["is_selected"] for model in models_after_retrain) == 1
    selected_after_retrain = next(
        model for model in models_after_retrain if model["is_selected"]
    )
    deleted = seeded_client.delete(
        f"/api/ml/evaluation/models/{selected_after_retrain['id']}",
        headers=CSRF,
    )
    assert deleted.status_code == 204
    final_models = seeded_client.get("/api/ml/evaluation/models").json()["items"]
    assert len(final_models) == 6
    assert sum(model["is_selected"] for model in final_models) == 1
    assert len(list((tmp_path / "private-evaluation" / "artifacts").glob("*.joblib"))) == 6

    legacy_evaluation = seeded_client.get("/api/models/evaluation")
    assert legacy_evaluation.status_code == 200
    assert len(legacy_evaluation.json()["models"]) == 6


def test_evaluation_endpoints_deny_roles_without_permission(seeded_client):
    _login(seeded_client, "operations")
    denied = seeded_client.get("/api/ml/evaluation/datasets")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "FORBIDDEN"
