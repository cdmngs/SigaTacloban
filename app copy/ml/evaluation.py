from __future__ import annotations

import csv
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from uuid import uuid4

import joblib
import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import RandomForestClassifier
from sqlalchemy import inspect, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.audit import utc_now, write_audit
from app.db import get_db
from app.deps import require_permission
from app.models import (
    MlEvaluationDataset,
    MlEvaluationModel,
    MlEvaluationTrainingJob,
    User,
)


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ml/evaluation", tags=["ML evaluation"])
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_CSV_ROWS = 50_000
MAX_CSV_COLUMNS = 128
DEFAULT_RANDOM_SEED = 42
EVALUATION_NOTICE = "Evaluation only. Not validated for operational use."
MISSING_VALUE_RULE = (
    "Blank, NA, N/A, NULL, and NaN cells are treated as missing. Rows with a "
    "missing target or no selected feature values are rejected. "
    "Numeric feature gaps are filled with the training-set median; missing "
    "categorical values become a dedicated __MISSING__ category."
)
MOCK_FIELD_NAMES = frozenset(
    {
        "cause",
        "causeofincident",
        "firecause",
        "severity",
        "fireseverity",
        "severitylevel",
        "responsetime",
        "responsetimemin",
        "responsetimeminute",
        "responsetimeminutes",
        "coordinates",
        "coordinate",
        "latitude",
        "longitude",
        "lat",
        "lon",
        "lng",
    }
)
MODEL_LABELS = {
    "logistic_regression": "Logistic Regression",
    "decision_tree": "Decision Tree",
    "random_forest": "Random Forest",
}
STORAGE_ROOT = Path(
    os.environ.get(
        "ML_EVALUATION_STORAGE_DIR",
        str(Path(__file__).resolve().parents[2] / "data" / "ml-evaluation-private"),
    )
).resolve()
TRAINING_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="ml-evaluation",
)


class PrepareDatasetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_column: str = Field(min_length=1, max_length=255)
    feature_columns: list[str] = Field(min_length=1, max_length=MAX_CSV_COLUMNS)


class StartTrainingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int = Field(default=DEFAULT_RANDOM_SEED, ge=0, le=2_147_483_647)


def _evaluation_error(code: str, message: str, status_code: int) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message}},
    )


def require_evaluation_tables(db: Session) -> None:
    required = {
        "ml_evaluation_datasets",
        "ml_evaluation_training_jobs",
        "ml_evaluation_models",
    }
    existing = set(inspect(db.get_bind()).get_table_names())
    if not required.issubset(existing):
        raise _evaluation_error(
            "ML_EVALUATION_TABLES_NOT_MIGRATED",
            "ML evaluation tables are not migrated; run scripts/migrate.py.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )


def _private_path(category: str, storage_name: str) -> Path:
    if category not in {"uploads", "artifacts"} or not re.fullmatch(
        r"[0-9a-f]{32}\.(csv|joblib)", storage_name
    ):
        raise RuntimeError("Invalid server-generated ML evaluation storage key.")
    folder = (STORAGE_ROOT / category).resolve()
    path = (folder / storage_name).resolve()
    if path.parent != folder:
        raise RuntimeError("ML evaluation storage path escaped its private directory.")
    return path


def _ensure_storage_folder(category: str) -> Path:
    folder = (STORAGE_ROOT / category).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _safe_display_filename(filename: str | None) -> str:
    value = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not value:
        raise _evaluation_error(
            "CSV_FILENAME_REQUIRED",
            "Choose a CSV file with a filename.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    return value[:255]


def _parse_csv_bytes(content: bytes) -> tuple[pd.DataFrame, list[str]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise _evaluation_error(
            "INVALID_CSV_ENCODING",
            "CSV files must use UTF-8 encoding.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ) from error
    if "\x00" in text:
        raise _evaluation_error(
            "INVALID_CSV_CONTENT",
            "The uploaded file is not a valid UTF-8 CSV.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        headers = next(reader, None)
        if headers is None:
            raise _evaluation_error(
                "CSV_EMPTY",
                "The CSV file is empty.",
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        headers = [header.strip() for header in headers]
        if not headers or any(not header for header in headers):
            raise _evaluation_error(
                "CSV_INVALID_HEADERS",
                "Every CSV column must have a non-empty header.",
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        if len(headers) > MAX_CSV_COLUMNS:
            raise _evaluation_error(
                "CSV_COLUMN_LIMIT_EXCEEDED",
                f"CSV files may contain at most {MAX_CSV_COLUMNS} columns.",
                status.HTTP_413_CONTENT_TOO_LARGE,
            )
        if len({header.casefold() for header in headers}) != len(headers):
            raise _evaluation_error(
                "CSV_DUPLICATE_HEADERS",
                "CSV column headers must be unique.",
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            )

        rows: list[list[str]] = []
        for row_number, row in enumerate(reader, start=2):
            if not row or all(not value.strip() for value in row):
                continue
            if len(row) != len(headers):
                raise _evaluation_error(
                    "CSV_INCONSISTENT_COLUMNS",
                    f"CSV record {row_number} has a different number of values than the header.",
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                )
            rows.append(row)
            if len(rows) > MAX_CSV_ROWS:
                raise _evaluation_error(
                    "CSV_ROW_LIMIT_EXCEEDED",
                    f"CSV files may contain at most {MAX_CSV_ROWS} data rows.",
                    status.HTTP_413_CONTENT_TOO_LARGE,
                )
    except csv.Error as error:
        raise _evaluation_error(
            "INVALID_CSV_CONTENT",
            "The uploaded file is not a valid CSV.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ) from error

    if not rows:
        raise _evaluation_error(
            "CSV_NO_DATA_ROWS",
            "The CSV must contain at least one data row.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    frame = pd.DataFrame(rows, columns=headers, dtype="string")
    missing_tokens = {"", "na", "n/a", "null", "none", "nan"}
    frame = frame.apply(
        lambda column: column.map(
            lambda value: (
                pd.NA
                if value.strip().casefold() in missing_tokens
                else value.strip()
            )
        )
    )
    return frame, headers


def _normalized_field_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _mock_columns(columns: list[str]) -> list[str]:
    return [
        column
        for column in columns
        if _normalized_field_name(column) in MOCK_FIELD_NAMES
    ]


def _column_type(series: pd.Series) -> str:
    values = series.dropna().astype(str)
    if values.empty:
        return "empty"
    lowered = set(values.str.casefold())
    if lowered.issubset({"true", "false", "yes", "no", "0", "1"}):
        return "boolean"
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().all():
        return "number"
    date_like = values.str.match(
        r"^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})(?:[ T].*)?$"
    ).all()
    parsed_dates = (
        pd.to_datetime(values, errors="coerce", utc=True)
        if date_like
        else pd.Series(dtype="datetime64[ns, UTC]")
    )
    if date_like and parsed_dates.notna().all():
        return "date/time"
    return "text"


def profile_dataframe(frame: pd.DataFrame) -> list[dict[str, Any]]:
    total = len(frame)
    return [
        {
            "name": str(column),
            "type": _column_type(frame[column]),
            "missing_percent": round(
                (int(frame[column].isna().sum()) / total) * 100,
                2,
            )
            if total
            else 0.0,
            "unique_count": int(frame[column].nunique(dropna=True)),
        }
        for column in frame.columns
    ]


def prepare_dataframe(
    frame: pd.DataFrame,
    target_column: str,
    feature_columns: list[str],
) -> dict[str, Any]:
    available = [str(column) for column in frame.columns]
    if target_column not in available:
        raise _evaluation_error(
            "TARGET_COLUMN_NOT_FOUND",
            "Choose a target column that exists in the uploaded CSV.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if not feature_columns or len(set(feature_columns)) != len(feature_columns):
        raise _evaluation_error(
            "INVALID_FEATURE_SELECTION",
            "Choose one or more distinct feature columns.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if target_column in feature_columns:
        raise _evaluation_error(
            "TARGET_CANNOT_BE_FEATURE",
            "The target column cannot also be a feature.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if any(column not in available for column in feature_columns):
        raise _evaluation_error(
            "FEATURE_COLUMN_NOT_FOUND",
            "Every selected feature column must exist in the uploaded CSV.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    data = frame.copy().reset_index(drop=True)
    source_rows = pd.Series(data.index + 2, index=data.index)
    rejected: list[dict[str, Any]] = []
    duplicate_mask = data.duplicated(keep="first")
    for index in data.index[duplicate_mask]:
        rejected.append(
            {"row": int(source_rows.loc[index]), "reason": "duplicate row"}
        )
    data = data.loc[~duplicate_mask].copy()

    missing_target = data[target_column].isna()
    for index in data.index[missing_target]:
        rejected.append(
            {
                "row": int(source_rows.loc[index]),
                "reason": "missing target",
            }
        )
    data = data.loc[~missing_target].copy()

    all_features_missing = data[feature_columns].isna().all(axis=1)
    for index in data.index[all_features_missing]:
        rejected.append(
            {
                "row": int(source_rows.loc[index]),
                "reason": "all selected feature values are missing",
            }
        )
    data = data.loc[~all_features_missing].copy()

    if data.empty:
        raise _evaluation_error(
            "INSUFFICIENT_PREPARED_ROWS",
            "No usable rows remain after removing duplicates and unusable rows.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    all_missing_features = [
        column for column in feature_columns if data[column].isna().all()
    ]
    if all_missing_features:
        raise _evaluation_error(
            "FEATURE_COLUMN_EMPTY",
            "Remove selected feature columns that contain no usable values.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    for column in feature_columns:
        numeric = pd.to_numeric(data[column], errors="coerce")
        non_missing = data[column].notna()
        if non_missing.any() and numeric.loc[non_missing].notna().all():
            data[column] = numeric.astype("float64")
        else:
            data[column] = data[column].astype(object).where(
                data[column].notna(),
                float("nan"),
            )

    labels = data[target_column].astype(str)
    class_counts = labels.value_counts().sort_index()
    class_balance = [
        {
            "class": str(label),
            "count": int(count),
            "percent": round((int(count) / len(labels)) * 100, 2),
        }
        for label, count in class_counts.items()
    ]
    if len(class_counts) < 2:
        raise _evaluation_error(
            "TARGET_REQUIRES_MULTIPLE_CLASSES",
            "The selected target must contain at least two classes after cleaning.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    small_classes = [
        str(label) for label, count in class_counts.items() if int(count) < 2
    ]
    if small_classes:
        raise _evaluation_error(
            "TARGET_CLASS_TOO_SMALL",
            "Each target class needs at least two usable rows for a stratified train/test split.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    rejected_counts = dict(Counter(item["reason"] for item in rejected))
    report = {
        "input_rows": int(len(frame)),
        "input_columns": int(frame.shape[1]),
        "duplicate_rows_dropped": int(duplicate_mask.sum()),
        "prepared_rows": int(len(data)),
        "rejected_row_count": len(rejected),
        "rejected_by_reason": rejected_counts,
        "rejected_rows": rejected,
        "class_balance": class_balance,
        "target_column": target_column,
        "feature_columns": list(feature_columns),
        "missing_value_rule": MISSING_VALUE_RULE,
        "precision_recall_f1_average": "macro",
        "minimum_rows_per_class": 2,
    }
    return {
        "frame": data[feature_columns].copy(),
        "target": labels,
        "report": report,
        "class_labels": [str(label) for label in class_counts.index],
        "mock_fields": _mock_columns([target_column, *feature_columns]),
    }


def _build_preprocessor(frame: pd.DataFrame) -> ColumnTransformer:
    numeric_columns = [
        column
        for column in frame.columns
        if pd.api.types.is_numeric_dtype(frame[column])
    ]
    categorical_columns = [
        column for column in frame.columns if column not in numeric_columns
    ]
    transformers: list[tuple[str, Pipeline, list[str]]] = []
    if numeric_columns:
        transformers.append(
            (
                "numeric",
                Pipeline(
                    [
                        (
                            "imputer",
                            SimpleImputer(
                                strategy="median",
                                keep_empty_features=True,
                            ),
                        )
                    ]
                ),
                numeric_columns,
            )
        )
    if categorical_columns:
        transformers.append(
            (
                "categorical",
                Pipeline(
                    [
                        (
                            "imputer",
                            SimpleImputer(
                                strategy="constant",
                                fill_value="__MISSING__",
                                keep_empty_features=True,
                            ),
                        ),
                        ("one_hot", OneHotEncoder(handle_unknown="ignore")),
                    ]
                ),
                categorical_columns,
            )
        )
    return ColumnTransformer(transformers, remainder="drop")


def _candidate_estimators(seed: int) -> dict[str, Any]:
    return {
        "logistic_regression": LogisticRegression(
            max_iter=500,
            class_weight="balanced",
            random_state=seed,
        ),
        "decision_tree": DecisionTreeClassifier(
            class_weight="balanced",
            random_state=seed,
        ),
        "random_forest": RandomForestClassifier(
            n_estimators=100,
            class_weight="balanced",
            random_state=seed,
            n_jobs=1,
        ),
    }


def train_candidate_models(
    prepared: dict[str, Any],
    *,
    seed: int = DEFAULT_RANDOM_SEED,
    requested_models: list[str] | None = None,
) -> list[dict[str, Any]]:
    frame: pd.DataFrame = prepared["frame"]
    target: pd.Series = prepared["target"]
    labels: list[str] = prepared["class_labels"]
    test_size = max(len(labels), (len(target) + 3) // 4)
    if len(target) - test_size < len(labels):
        raise _evaluation_error(
            "INSUFFICIENT_ROWS_FOR_SPLIT",
            "There are too few usable rows to keep every target class in both the train and test splits.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    X_train, X_test, y_train, y_test = train_test_split(
        frame,
        target,
        test_size=test_size,
        random_state=seed,
        stratify=target,
    )
    estimators = _candidate_estimators(seed)
    selected = requested_models or list(estimators)
    results: list[dict[str, Any]] = []
    for name in selected:
        if name not in estimators:
            raise _evaluation_error(
                "UNKNOWN_EVALUATION_MODEL",
                "The requested candidate model is not supported.",
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        pipeline = Pipeline(
            [
                ("preprocessor", _build_preprocessor(X_train)),
                ("classifier", estimators[name]),
            ]
        )
        pipeline.fit(X_train, y_train)
        predictions = pipeline.predict(X_test)
        matrix = confusion_matrix(y_test, predictions, labels=labels)
        results.append(
            {
                "algorithm": name,
                "label": MODEL_LABELS[name],
                "pipeline": pipeline,
                "metrics": {
                    "accuracy": float(accuracy_score(y_test, predictions)),
                    "precision_macro": float(
                        precision_score(
                            y_test,
                            predictions,
                            labels=labels,
                            average="macro",
                            zero_division=0,
                        )
                    ),
                    "recall_macro": float(
                        recall_score(
                            y_test,
                            predictions,
                            labels=labels,
                            average="macro",
                            zero_division=0,
                        )
                    ),
                    "f1_macro": float(
                        f1_score(
                            y_test,
                            predictions,
                            labels=labels,
                            average="macro",
                            zero_division=0,
                        )
                    ),
                    "average": "macro",
                },
                "class_labels": labels,
                "confusion_matrix": matrix.astype(int).tolist(),
            }
        )
    return results


def serialize_dataset(
    dataset: MlEvaluationDataset,
    *,
    include_report: bool = False,
) -> dict[str, Any]:
    report = dataset.preparation_report or {}
    summary = {
        key: report.get(key)
        for key in (
            "input_rows",
            "prepared_rows",
            "rejected_row_count",
            "rejected_by_reason",
            "class_balance",
            "missing_value_rule",
            "precision_recall_f1_average",
        )
        if key in report
    }
    return {
        "id": dataset.id,
        "filename": dataset.original_filename,
        "status": dataset.status,
        "row_count": dataset.row_count,
        "column_count": dataset.column_count,
        "profile": dataset.profile,
        "target_column": dataset.target_column,
        "feature_columns": dataset.feature_columns or [],
        "mock_fields": dataset.mock_fields or [],
        "mock_field_candidates": _mock_columns(
            [column["name"] for column in dataset.profile]
        ),
        "mock_warning": bool(dataset.mock_fields),
        "warning_message": (
            "Selected fields include documented mock or synthetic data: "
            + ", ".join(dataset.mock_fields or [])
            + "."
            if dataset.mock_fields
            else ""
        ),
        "preparation_summary": summary,
        "preparation_report": report if include_report else None,
        "created_at": dataset.created_at_utc.isoformat(),
        "evaluation_notice": EVALUATION_NOTICE,
    }


def serialize_model(model: MlEvaluationModel) -> dict[str, Any]:
    return {
        "id": model.id,
        "training_job_id": model.training_job_id,
        "dataset_id": model.dataset_id,
        "algorithm": model.algorithm,
        "name": MODEL_LABELS.get(model.algorithm, model.algorithm),
        "version": model.version_label,
        "features": model.feature_columns,
        "target": model.target_column,
        "seed": model.seed,
        "metrics": model.metrics,
        "class_labels": model.class_labels,
        "confusion_matrix": model.confusion_matrix,
        "mock_fields": model.mock_fields or [],
        "mock_warning": bool(model.mock_fields),
        "is_selected": bool(model.is_selected),
        "created_at": model.created_at_utc.isoformat(),
        "evaluation_notice": EVALUATION_NOTICE,
    }


def serialize_training_job(job: MlEvaluationTrainingJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "dataset_id": job.dataset_id,
        "status": job.status,
        "seed": job.seed,
        "results": job.results,
        "error": job.error,
        "created_at": job.created_at_utc.isoformat(),
        "started_at": (
            job.started_at_utc.isoformat() if job.started_at_utc else None
        ),
        "finished_at": (
            job.finished_at_utc.isoformat() if job.finished_at_utc else None
        ),
        "evaluation_notice": EVALUATION_NOTICE,
    }


def _request_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _record_rejected_preparation(
    db: Session,
    dataset: MlEvaluationDataset,
    target_column: str,
    feature_columns: list[str],
    error: HTTPException,
) -> None:
    detail = error.detail if isinstance(error.detail, dict) else {}
    body = detail.get("error", {})
    dataset.status = "failed"
    dataset.target_column = target_column
    dataset.feature_columns = feature_columns
    dataset.mock_fields = _mock_columns([target_column, *feature_columns])
    dataset.preparation_report = {
        "status": "failed",
        "error_code": body.get("code", "PREPARATION_FAILED"),
        "error": body.get("message", "The selected columns could not be prepared."),
        "missing_value_rule": MISSING_VALUE_RULE,
    }
    db.commit()


def _store_artifact(artifact: dict[str, Any], artifact_name: str) -> Path:
    folder = _ensure_storage_folder("artifacts")
    artifact_path = _private_path("artifacts", f"{artifact_name}.joblib")
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".ml-evaluation-",
            suffix=".tmp",
            dir=folder,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
        joblib.dump(artifact, temporary_path)
        os.replace(temporary_path, artifact_path)
    except OSError:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
        raise
    except Exception:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
        raise
    return artifact_path


def _start_background_training(
    job_id: int,
    bind,
) -> None:
    factory = sessionmaker(
        bind=bind,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    TRAINING_EXECUTOR.submit(_run_training_job, job_id, factory)


def _run_training_job(job_id: int, factory: sessionmaker) -> None:
    with factory() as db:
        job = db.get(MlEvaluationTrainingJob, job_id)
        if job is None:
            logger.error("ML evaluation job disappeared before training began.", extra={"job_id": job_id})
            return
        job.status = "running"
        job.started_at_utc = utc_now()
        db.commit()
        try:
            dataset = db.get(MlEvaluationDataset, job.dataset_id)
            if dataset is None or dataset.status != "prepared":
                raise RuntimeError("The prepared dataset is no longer available.")
            if not dataset.target_column or not dataset.feature_columns:
                raise RuntimeError("The dataset has no saved target and feature selection.")
            upload_path = _private_path("uploads", f"{dataset.storage_name}.csv")
            content = upload_path.read_bytes()
            frame, _ = _parse_csv_bytes(content)
            prepared = prepare_dataframe(
                frame,
                dataset.target_column,
                list(dataset.feature_columns),
            )
            results: list[dict[str, Any]] = []
            failed_models: list[dict[str, str]] = []
            for candidate in train_candidate_models(
                prepared,
                seed=job.seed,
                requested_models=list(job.requested_models),
            ):
                artifact_name = uuid4().hex
                artifact_path: Path | None = None
                try:
                    model = MlEvaluationModel(
                        training_job_id=job.id,
                        dataset_id=dataset.id,
                        created_by_user_id=job.created_by_user_id,
                        algorithm=candidate["algorithm"],
                        version_label="pending",
                        artifact_name=artifact_name,
                        feature_columns=list(dataset.feature_columns),
                        target_column=dataset.target_column,
                        seed=job.seed,
                        metrics=candidate["metrics"],
                        class_labels=candidate["class_labels"],
                        confusion_matrix=candidate["confusion_matrix"],
                        mock_fields=prepared["mock_fields"],
                        is_selected=False,
                        created_at_utc=utc_now(),
                    )
                    db.add(model)
                    db.flush()
                    model.version_label = f"{candidate['algorithm']}-v{model.id}"
                    artifact_path = _store_artifact(
                        {
                            "pipeline": candidate["pipeline"],
                            "metadata": {
                                "version": model.version_label,
                                "dataset_id": model.dataset_id,
                                "features": model.feature_columns,
                                "target": model.target_column,
                                "seed": model.seed,
                                "metrics": model.metrics,
                                "created_at": model.created_at_utc.isoformat(),
                            },
                        },
                        artifact_name,
                    )
                    db.commit()
                    results.append(
                        {
                            "model_id": model.id,
                            "algorithm": model.algorithm,
                            "status": "completed",
                        }
                    )
                except Exception:
                    db.rollback()
                    if artifact_path is not None and artifact_path.exists():
                        artifact_path.unlink()
                    logger.exception(
                        "ML evaluation candidate training failed.",
                        extra={"job_id": job_id, "algorithm": candidate["algorithm"]},
                    )
                    failed_models.append(
                        {
                            "algorithm": candidate["algorithm"],
                            "error": "This candidate could not be trained.",
                        }
                    )
                job = db.get(MlEvaluationTrainingJob, job_id)
                if job is None:
                    raise RuntimeError("The training job record disappeared.")
                job.results = {
                    "models": results,
                    "failed_models": failed_models,
                }
                db.commit()

            if not results:
                raise RuntimeError("All requested candidate models failed to train.")
            new_models = db.scalars(
                select(MlEvaluationModel).where(
                    MlEvaluationModel.training_job_id == job_id
                )
            ).all()
            best_model = max(
                new_models,
                key=lambda model: (
                    float(model.metrics.get("f1_macro", 0)),
                    float(model.metrics.get("accuracy", 0)),
                    -model.id,
                ),
            )
            db.query(MlEvaluationModel).filter(
                MlEvaluationModel.is_selected.is_(True),
                MlEvaluationModel.dataset_id == dataset.id,
            ).update(
                {MlEvaluationModel.is_selected: False},
                synchronize_session=False,
            )
            best_model.is_selected = True
            job = db.get(MlEvaluationTrainingJob, job_id)
            job.status = "completed"
            job.finished_at_utc = utc_now()
            job.results = {
                "models": results,
                "failed_models": failed_models,
                "selected_model_id": best_model.id,
            }
            write_audit(
                db,
                actor_user_id=job.created_by_user_id,
                action="ml_evaluation_train_completed",
                entity_type="ml_evaluation_training_job",
                entity_id=str(job.id),
                detail={
                    "dataset_id": job.dataset_id,
                    "trained_model_count": len(results),
                    "failed_model_count": len(failed_models),
                    "selected_model_id": best_model.id,
                },
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception(
                "ML evaluation training job failed.",
                extra={"job_id": job_id},
            )
            job = db.get(MlEvaluationTrainingJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error = "Training could not be completed. Review the server log for details."
                job.finished_at_utc = utc_now()
                write_audit(
                    db,
                    actor_user_id=job.created_by_user_id,
                    action="ml_evaluation_train_failed",
                    entity_type="ml_evaluation_training_job",
                    entity_id=str(job.id),
                    detail={"dataset_id": job.dataset_id},
                )
                db.commit()


@router.post("/datasets", status_code=status.HTTP_201_CREATED)
async def upload_evaluation_dataset(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    display_filename = _safe_display_filename(file.filename)
    if not display_filename.casefold().endswith(".csv"):
        raise _evaluation_error(
            "CSV_REQUIRED",
            "Only CSV files are accepted.",
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        )
    content_type = (file.content_type or "").split(";", 1)[0].strip().casefold()
    if content_type not in {
        "text/csv",
        "application/csv",
        "application/vnd.ms-excel",
        "text/plain",
        "application/octet-stream",
    }:
        raise _evaluation_error(
            "CSV_REQUIRED",
            "The uploaded file must have a CSV content type.",
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        )
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise _evaluation_error(
            "UPLOAD_TOO_LARGE",
            "CSV files must be 10 MB or smaller.",
            status.HTTP_413_CONTENT_TOO_LARGE,
        )
    frame, headers = _parse_csv_bytes(content)
    storage_name = uuid4().hex
    upload_path = _private_path("uploads", f"{storage_name}.csv")
    _ensure_storage_folder("uploads")
    upload_path.write_bytes(content)
    dataset = MlEvaluationDataset(
        original_filename=display_filename,
        storage_name=storage_name,
        sha256=hashlib.sha256(content).hexdigest(),
        status="uploaded",
        row_count=len(frame),
        column_count=len(headers),
        profile=profile_dataframe(frame),
        preparation_report=None,
        feature_columns=None,
        target_column=None,
        mock_fields=[],
        created_by_user_id=user.id,
    )
    db.add(dataset)
    try:
        db.flush()
        write_audit(
            db,
            actor_user_id=user.id,
            action="ml_evaluation_upload",
            entity_type="ml_evaluation_dataset",
            entity_id=str(dataset.id),
            detail={
                "row_count": dataset.row_count,
                "column_count": dataset.column_count,
                "sha256": dataset.sha256,
            },
            ip_address=_request_ip(request),
        )
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        upload_path.unlink(missing_ok=True)
        logger.exception("Could not persist an ML evaluation dataset.")
        raise _evaluation_error(
            "DATASET_PERSIST_FAILED",
            "The CSV was validated but could not be saved.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        ) from error
    return serialize_dataset(dataset)


@router.get("/datasets")
def list_evaluation_datasets(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    datasets = db.scalars(
        select(MlEvaluationDataset).order_by(
            MlEvaluationDataset.created_at_utc.desc(),
            MlEvaluationDataset.id.desc(),
        )
    ).all()
    return {"items": [serialize_dataset(dataset) for dataset in datasets]}


@router.get("/datasets/{dataset_id}")
def get_evaluation_dataset(
    dataset_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    dataset = db.get(MlEvaluationDataset, dataset_id)
    if dataset is None:
        raise _evaluation_error(
            "DATASET_NOT_FOUND",
            "The requested evaluation dataset was not found.",
            status.HTTP_404_NOT_FOUND,
        )
    return serialize_dataset(dataset, include_report=True)


@router.post("/datasets/{dataset_id}/prepare")
def prepare_evaluation_dataset(
    dataset_id: int,
    payload: PrepareDatasetPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    dataset = db.get(MlEvaluationDataset, dataset_id)
    if dataset is None:
        raise _evaluation_error(
            "DATASET_NOT_FOUND",
            "The requested evaluation dataset was not found.",
            status.HTTP_404_NOT_FOUND,
        )
    storage_path = _private_path("uploads", f"{dataset.storage_name}.csv")
    if not storage_path.is_file():
        raise _evaluation_error(
            "DATASET_FILE_MISSING",
            "The stored CSV for this dataset is unavailable.",
            status.HTTP_410_GONE,
        )
    frame, _ = _parse_csv_bytes(storage_path.read_bytes())
    try:
        prepared = prepare_dataframe(
            frame,
            payload.target_column,
            payload.feature_columns,
        )
    except HTTPException as error:
        _record_rejected_preparation(
            db,
            dataset,
            payload.target_column,
            payload.feature_columns,
            error,
        )
        raise
    dataset.status = "prepared"
    dataset.target_column = payload.target_column
    dataset.feature_columns = list(payload.feature_columns)
    dataset.mock_fields = prepared["mock_fields"]
    dataset.preparation_report = prepared["report"]
    write_audit(
        db,
        actor_user_id=user.id,
        action="ml_evaluation_prepare",
        entity_type="ml_evaluation_dataset",
        entity_id=str(dataset.id),
        detail={
            "feature_count": len(payload.feature_columns),
            "mock_field_count": len(dataset.mock_fields),
            "prepared_rows": prepared["report"]["prepared_rows"],
        },
    )
    db.commit()
    return serialize_dataset(dataset, include_report=True)


def _active_job_for_dataset(db: Session, dataset_id: int) -> bool:
    return db.scalar(
        select(MlEvaluationTrainingJob.id).where(
            MlEvaluationTrainingJob.dataset_id == dataset_id,
            MlEvaluationTrainingJob.status.in_(("queued", "running")),
        )
    ) is not None


def _create_training_job(
    *,
    db: Session,
    request: Request,
    user: User,
    dataset: MlEvaluationDataset,
    seed: int,
    requested_models: list[str],
):
    require_evaluation_tables(db)
    if dataset.status != "prepared" or not dataset.feature_columns or not dataset.target_column:
        raise _evaluation_error(
            "DATASET_NOT_PREPARED",
            "Prepare this dataset and choose its target and features before training.",
            status.HTTP_409_CONFLICT,
        )
    if _active_job_for_dataset(db, dataset.id):
        raise _evaluation_error(
            "TRAINING_ALREADY_RUNNING",
            "A training job is already queued or running for this dataset.",
            status.HTTP_409_CONFLICT,
        )
    job = MlEvaluationTrainingJob(
        dataset_id=dataset.id,
        created_by_user_id=user.id,
        requested_models=requested_models,
        seed=seed,
        status="queued",
    )
    db.add(job)
    db.flush()
    write_audit(
        db,
        actor_user_id=user.id,
        action="ml_evaluation_train_started",
        entity_type="ml_evaluation_training_job",
        entity_id=str(job.id),
        detail={
            "dataset_id": dataset.id,
            "requested_model_count": len(requested_models),
            "seed": seed,
        },
        ip_address=_request_ip(request),
    )
    db.commit()
    _start_background_training(job.id, db.get_bind())
    return serialize_training_job(job)


@router.post("/datasets/{dataset_id}/train", status_code=status.HTTP_202_ACCEPTED)
def start_evaluation_training(
    dataset_id: int,
    request: Request,
    payload: StartTrainingPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    dataset = db.get(MlEvaluationDataset, dataset_id)
    if dataset is None:
        raise _evaluation_error(
            "DATASET_NOT_FOUND",
            "The requested evaluation dataset was not found.",
            status.HTTP_404_NOT_FOUND,
        )
    return _create_training_job(
        db=db,
        request=request,
        user=user,
        dataset=dataset,
        seed=payload.seed,
        requested_models=list(MODEL_LABELS),
    )


@router.get("/training/{job_id}")
def get_evaluation_training_status(
    job_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    job = db.get(MlEvaluationTrainingJob, job_id)
    if job is None:
        raise _evaluation_error(
            "TRAINING_JOB_NOT_FOUND",
            "The requested training job was not found.",
            status.HTTP_404_NOT_FOUND,
        )
    return serialize_training_job(job)


@router.get("/training")
def list_evaluation_training_jobs(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    jobs = db.scalars(
        select(MlEvaluationTrainingJob)
        .order_by(
            MlEvaluationTrainingJob.created_at_utc.desc(),
            MlEvaluationTrainingJob.id.desc(),
        )
        .limit(25)
    ).all()
    return {"items": [serialize_training_job(job) for job in jobs]}


@router.get("/models")
def list_evaluation_models(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    models = db.scalars(
        select(MlEvaluationModel).order_by(
            MlEvaluationModel.created_at_utc.desc(),
            MlEvaluationModel.id.desc(),
        )
    ).all()
    return {
        "items": [serialize_model(model) for model in models],
        "selected_model_ids": {
            str(model.dataset_id): model.id
            for model in models
            if model.is_selected
        },
        "evaluation_notice": EVALUATION_NOTICE,
    }


@router.post("/models/{model_id}/select")
def select_evaluation_model(
    model_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    model = db.get(MlEvaluationModel, model_id)
    if model is None:
        raise _evaluation_error(
            "EVALUATION_MODEL_NOT_FOUND",
            "The requested evaluation model was not found.",
            status.HTTP_404_NOT_FOUND,
        )
    db.query(MlEvaluationModel).filter(
        MlEvaluationModel.is_selected.is_(True),
        MlEvaluationModel.dataset_id == model.dataset_id,
    ).update(
        {MlEvaluationModel.is_selected: False},
        synchronize_session=False,
    )
    model.is_selected = True
    write_audit(
        db,
        actor_user_id=user.id,
        action="ml_evaluation_model_selected",
        entity_type="ml_evaluation_model",
        entity_id=str(model.id),
        detail={"dataset_id": model.dataset_id, "algorithm": model.algorithm},
        ip_address=_request_ip(request),
    )
    db.commit()
    return serialize_model(model)


@router.post(
    "/models/{model_id}/retrain",
    status_code=status.HTTP_202_ACCEPTED,
)
def retrain_selected_evaluation_model(
    model_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    model = db.get(MlEvaluationModel, model_id)
    if model is None:
        raise _evaluation_error(
            "EVALUATION_MODEL_NOT_FOUND",
            "The requested evaluation model was not found.",
            status.HTTP_404_NOT_FOUND,
        )
    if not model.is_selected:
        raise _evaluation_error(
            "MODEL_NOT_SELECTED",
            "Only the selected evaluation model can be retrained.",
            status.HTTP_409_CONFLICT,
        )
    dataset = db.get(MlEvaluationDataset, model.dataset_id)
    if dataset is None:
        raise _evaluation_error(
            "DATASET_NOT_FOUND",
            "The dataset for this model is no longer available.",
            status.HTTP_404_NOT_FOUND,
        )
    return _create_training_job(
        db=db,
        request=request,
        user=user,
        dataset=dataset,
        seed=model.seed,
        requested_models=[model.algorithm],
    )


@router.delete("/models/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_evaluation_model(
    model_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("model_evaluation")),
):
    require_evaluation_tables(db)
    model = db.get(MlEvaluationModel, model_id)
    if model is None:
        raise _evaluation_error(
            "EVALUATION_MODEL_NOT_FOUND",
            "The requested evaluation model was not found.",
            status.HTTP_404_NOT_FOUND,
        )
    artifact_path = _private_path("artifacts", f"{model.artifact_name}.joblib")
    was_selected = model.is_selected
    model_id_value = model.id
    dataset_id = model.dataset_id
    algorithm = model.algorithm
    if artifact_path.exists():
        artifact_path.unlink()
    else:
        logger.warning(
            "ML evaluation artifact is missing during model deletion.",
            extra={"model_id": model_id_value},
        )
    db.delete(model)
    db.flush()
    if was_selected:
        replacement = db.scalars(
            select(MlEvaluationModel).order_by(
                MlEvaluationModel.created_at_utc.desc(),
                MlEvaluationModel.id.desc(),
            )
            .where(MlEvaluationModel.dataset_id == dataset_id)
        ).first()
        if replacement is not None:
            replacement.is_selected = True
    write_audit(
        db,
        actor_user_id=user.id,
        action="ml_evaluation_model_deleted",
        entity_type="ml_evaluation_model",
        entity_id=str(model_id_value),
        detail={"dataset_id": dataset_id, "algorithm": algorithm},
        ip_address=_request_ip(request),
    )
    db.commit()
    return None
