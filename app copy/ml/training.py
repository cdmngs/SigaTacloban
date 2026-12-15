from __future__ import annotations

import itertools
import json
import math
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import matplotlib
matplotlib.use("Agg")

import numpy as np
import pandas as pd
from matplotlib import pyplot as plt
from sklearn.calibration import calibration_curve
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    precision_recall_curve,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.ml.config import (
    RISK_FEATURE_CONFIG,
    RISK_MODEL_GRIDS,
    TACLOBAN_CITY_CENTER,
)
from app.ml.features import engineer_risk_features


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTS_ROOT = PROJECT_ROOT / "reports" / "ml"
MODEL_NAMES = (
    "logistic_regression",
    "random_forest",
    "hist_gradient_boosting",
)


def _date(value: str) -> pd.Timestamp:
    return pd.Period(value, freq="M").to_timestamp()


def chronological_split(features: pd.DataFrame) -> dict[str, pd.DataFrame]:
    boundaries = {
        "train": (
            _date(RISK_FEATURE_CONFIG["train_target_start"]),
            _date(RISK_FEATURE_CONFIG["train_target_end"]),
        ),
        "validation": (
            _date(RISK_FEATURE_CONFIG["validation_target_start"]),
            _date(RISK_FEATURE_CONFIG["validation_target_end"]),
        ),
        "test": (
            _date(RISK_FEATURE_CONFIG["test_target_start"]),
            _date(RISK_FEATURE_CONFIG["test_target_end"]),
        ),
    }
    splits = {
        name: features.loc[features["target_month"].between(start, end)].copy()
        for name, (start, end) in boundaries.items()
    }
    for name, rows in splits.items():
        if rows.empty or rows["target"].nunique() != 2:
            raise ValueError(f"{name} split must contain rows from both target classes.")
    if sum(len(rows) for rows in splits.values()) != len(features):
        raise ValueError(
            "Feature rows fall outside the configured train/validation/test periods."
        )
    return splits


def _model_pipeline(
    name: str,
    params: dict[str, Any],
    *,
    class_weight: str | None = "balanced",
) -> Pipeline:
    steps: list[tuple[str, Any]] = [("imputer", SimpleImputer(strategy="median"))]
    seed = int(RISK_FEATURE_CONFIG["random_state"])
    if name == "logistic_regression":
        steps.extend(
            [
                ("scaler", StandardScaler()),
                (
                    "model",
                    LogisticRegression(
                        C=float(params["C"]),
                        class_weight=class_weight,
                        max_iter=2000,
                        random_state=seed,
                    ),
                ),
            ]
        )
    elif name == "random_forest":
        steps.append(
            (
                "model",
                RandomForestClassifier(
                    n_estimators=100,
                    max_depth=params["max_depth"],
                    min_samples_leaf=int(params["min_samples_leaf"]),
                    class_weight=(
                        "balanced_subsample"
                        if class_weight == "balanced"
                        else class_weight
                    ),
                    random_state=seed,
                    n_jobs=1,
                ),
            )
        )
    elif name == "hist_gradient_boosting":
        steps.append(
            (
                "model",
                HistGradientBoostingClassifier(
                    learning_rate=float(params["learning_rate"]),
                    max_leaf_nodes=int(params["max_leaf_nodes"]),
                    max_iter=100,
                    class_weight=class_weight,
                    random_state=seed,
                    early_stopping=False,
                ),
            )
        )
    else:
        raise ValueError(f"Unknown risk model: {name}")
    return Pipeline(steps)


def _parameter_candidates(name: str) -> list[dict[str, Any]]:
    grid = RISK_MODEL_GRIDS[name]
    keys = list(grid)
    return [
        dict(zip(keys, values))
        for values in itertools.product(*(grid[key] for key in keys))
    ]


def _top_k_metrics(
    labels: np.ndarray,
    scores: np.ndarray,
    target_months: pd.Series,
    k: int,
) -> tuple[float, float]:
    target_months = target_months.reset_index(drop=True)
    precision_values: list[float] = []
    recall_values: list[float] = []
    for row_indexes in target_months.groupby(target_months, sort=True).indices.values():
        row_indexes = np.asarray(row_indexes, dtype=int)
        top_indexes = row_indexes[
            np.argsort(scores[row_indexes], kind="stable")[-min(k, len(row_indexes)) :]
        ]
        precision_values.append(float(labels[top_indexes].mean()))
        positive_count = int(labels[row_indexes].sum())
        if positive_count:
            recall_values.append(float(labels[top_indexes].sum() / positive_count))
    return (
        float(np.mean(precision_values)) if precision_values else float("nan"),
        float(np.mean(recall_values)) if recall_values else float("nan"),
    )


def _month_bootstrap_intervals(
    labels: np.ndarray,
    scores: np.ndarray,
    target_months: pd.Series,
    *,
    resamples: int = 1000,
) -> dict[str, Any]:
    target_months = target_months.reset_index(drop=True)
    seed = int(RISK_FEATURE_CONFIG["random_state"])
    rng = np.random.default_rng(seed)
    month_groups = [
        np.asarray(indexes, dtype=int)
        for indexes in target_months.groupby(target_months, sort=True).indices.values()
    ]
    samples: dict[str, list[float]] = {"pr_auc": [], "roc_auc": []}
    attempts = 0
    maximum_attempts = resamples * 100
    while len(samples["pr_auc"]) < resamples and attempts < maximum_attempts:
        attempts += 1
        chosen = rng.integers(0, len(month_groups), size=len(month_groups))
        indexes = np.concatenate([month_groups[index] for index in chosen])
        sampled_labels = labels[indexes]
        if np.unique(sampled_labels).size != 2:
            continue
        sampled_scores = scores[indexes]
        samples["pr_auc"].append(
            float(average_precision_score(sampled_labels, sampled_scores))
        )
        samples["roc_auc"].append(float(roc_auc_score(sampled_labels, sampled_scores)))
    if len(samples["pr_auc"]) != resamples:
        raise ValueError(
            "Unable to obtain 1,000 valid month-cluster bootstrap samples containing "
            "both classes."
        )
    return {
        metric: [
            float(np.quantile(values, 0.025)),
            float(np.quantile(values, 0.975)),
        ]
        for metric, values in samples.items()
    } | {"valid_resamples": resamples, "attempts": attempts}


def _evaluate(
    labels: np.ndarray,
    scores: np.ndarray,
    target_months: pd.Series,
) -> dict[str, Any]:
    intervals = _month_bootstrap_intervals(labels, scores, target_months)
    top_5_precision, top_5_recall = _top_k_metrics(
        labels, scores, target_months, 5
    )
    top_10_precision, top_10_recall = _top_k_metrics(
        labels, scores, target_months, 10
    )
    return {
        "pr_auc": float(average_precision_score(labels, scores)),
        "pr_auc_ci95": intervals["pr_auc"],
        "roc_auc": float(roc_auc_score(labels, scores)),
        "roc_auc_ci95": intervals["roc_auc"],
        "brier_score": float(brier_score_loss(labels, scores)),
        "top_5_precision_per_month": top_5_precision,
        "top_5_recall_per_month": top_5_recall,
        "top_10_precision_per_month": top_10_precision,
        "top_10_recall_per_month": top_10_recall,
        "positive_count": int(labels.sum()),
        "positive_rate": float(labels.mean()),
        "bootstrap_valid_resamples": intervals["valid_resamples"],
    }


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _feature_importance(
    best_name: str,
    best_model: Pipeline,
    logistic_model: Pipeline,
    X_test: pd.DataFrame,
    y_test: np.ndarray,
    feature_names: list[str],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    permutation = permutation_importance(
        best_model,
        X_test,
        y_test,
        scoring="average_precision",
        n_repeats=5,
        random_state=int(RISK_FEATURE_CONFIG["random_state"]),
        n_jobs=1,
    )
    rows = [
        {
            "model": best_name,
            "feature": feature,
            "importance_type": "test_permutation_pr_auc",
            "importance_mean": float(mean),
            "importance_std": float(std),
        }
        for feature, mean, std in zip(
            feature_names,
            permutation.importances_mean,
            permutation.importances_std,
        )
    ]
    logistic_coefficients = logistic_model.named_steps["model"].coef_[0]
    rows.extend(
        {
            "model": "logistic_regression",
            "feature": feature,
            "importance_type": "coefficient",
            "importance_mean": float(coefficient),
            "importance_std": 0.0,
        }
        for feature, coefficient in zip(feature_names, logistic_coefficients)
    )
    table = pd.DataFrame(rows).sort_values(
        ["importance_type", "importance_mean"],
        ascending=[True, False],
    )
    json_result = {
        "best_model": best_name,
        "permutation_test_pr_auc": {
            feature: {
                "mean": float(mean),
                "std": float(std),
            }
            for feature, mean, std in zip(
                feature_names,
                permutation.importances_mean,
                permutation.importances_std,
            )
        },
        "logistic_regression_coefficients": {
            feature: float(coefficient)
            for feature, coefficient in zip(feature_names, logistic_coefficients)
        },
    }
    return table, json_result


def _save_plots(
    output_dir: Path,
    labels: np.ndarray,
    probabilities: dict[str, np.ndarray],
    importance: pd.DataFrame,
    best_name: str,
) -> None:
    figure, axis = plt.subplots(figsize=(8, 6))
    for name, scores in probabilities.items():
        precision, recall, _ = precision_recall_curve(labels, scores)
        axis.plot(recall, precision, label=name.replace("_", " "))
    axis.set(
        xlabel="Recall",
        ylabel="Precision",
        title="Test precision-recall curves",
    )
    axis.legend()
    figure.tight_layout()
    figure.savefig(output_dir / "pr_curves.png", dpi=160)
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(8, 6))
    for name, scores in probabilities.items():
        observed, predicted = calibration_curve(
            labels,
            scores,
            n_bins=10,
            strategy="quantile",
        )
        axis.plot(predicted, observed, marker="o", label=name.replace("_", " "))
    axis.plot([0, 1], [0, 1], linestyle="--", color="black", label="perfect calibration")
    axis.set(
        xlabel="Mean predicted probability",
        ylabel="Observed positive rate",
        title="Test calibration",
    )
    axis.legend()
    figure.tight_layout()
    figure.savefig(output_dir / "calibration.png", dpi=160)
    plt.close(figure)

    top = (
        importance[
            (importance["model"] == best_name)
            & (importance["importance_type"] == "test_permutation_pr_auc")
        ]
        .nlargest(15, "importance_mean")
        .sort_values("importance_mean")
    )
    figure, axis = plt.subplots(figsize=(9, max(5, len(top) * 0.32)))
    axis.barh(top["feature"], top["importance_mean"], xerr=top["importance_std"])
    axis.set(
        xlabel="Decrease in test PR-AUC after permutation",
        title=f"Test permutation importance: {best_name.replace('_', ' ')}",
    )
    figure.tight_layout()
    figure.savefig(output_dir / "feature_importance.png", dpi=160)
    plt.close(figure)


def _write_model_card(
    output_dir: Path,
    card: dict[str, Any],
    comparisons: pd.DataFrame,
    split_summary: dict[str, Any],
    feature_names: list[str],
    params: dict[str, Any],
) -> None:
    table_columns = [
        "model",
        "pr_auc",
        "pr_auc_ci95_low",
        "pr_auc_ci95_high",
        "roc_auc",
        "roc_auc_ci95_low",
        "roc_auc_ci95_high",
        "brier_score",
        "top_5_precision_per_month",
        "top_5_recall_per_month",
        "top_10_precision_per_month",
        "top_10_recall_per_month",
        "positive_count",
        "positive_rate",
        "beats_baseline",
        "pr_auc_delta_vs_baseline",
    ]
    table_rows = [table_columns]
    for _, row in comparisons[table_columns].iterrows():
        table_rows.append(
            [
                f"{value:.4f}" if isinstance(value, (float, np.floating)) else str(value)
                for value in row.tolist()
            ]
        )
    metric_table = "\n".join(
        "| " + " | ".join(values) + " |"
        for values in [
            table_rows[0],
            ["---"] * len(table_columns),
            *table_rows[1:],
        ]
    )
    split_lines = "\n".join(
        f"- **{name.title()}:** {values['rows']:,} rows; "
        f"{values['positive_count']:,} positives ({values['positive_rate']:.4%})"
        for name, values in split_summary.items()
    )
    markdown = f"""# Barangay next-month fire-risk model card

## Summary

- **Run:** `{card['run_id']}`
- **Selected classifier:** `{card['best_model']}` (selected by validation PR-AUC)
- **Target:** probability of one or more recorded fires in the next calendar month.
- **Intended use:** academic decision support only; not an operational forecast.

## Data source and provenance

The panel is derived from the BFP-source incident CSV and the Tacloban barangay reference list (panel period: 2016-01 through 2025-12). After excluding unknown, unresolved, and inferred barangay labels, it contains {card['panel_summary']['labeled_incidents']} countable incidents and {card['panel_summary']['positive_barangay_months']} positive barangay-months. Synthetic cause, response time, coordinates, and severity are excluded. The city-level weather features use Open-Meteo archive values fetched for the fixed city-center coordinate ({card['weather_coordinate'][0]}, {card['weather_coordinate'][1]}), not enriched-workbook weather.

## Feature construction

Each feature row is available at the end of feature month *t* and predicts the target in month *t + 1*. Predictors: `{', '.join(feature_names)}`.

- Rolling incident counts include feature month *t* and cover 1, 3, 6, and 12 months.
- The smoothed rate uses positive barangay-months, alpha={card['feature_engineering_config']['smoothing_alpha_months']}, and only information available through *t*. Its citywide prior is fixed from training targets for validation/test; training rows use an expanding prior.
- Calendar-month weather climatology is restricted to training years and observations available by *t*. **Actual target-month weather is not used**, because it is unknown at prediction time.
- Imputation and scaling are fitted inside each training pipeline: on train for validation selection, then on train+validation for the final test evaluation. Test rows never fit preprocessing statistics.
- Logistic regression uses balanced class weights and standard scaling; the random forest uses `balanced_subsample`; histogram gradient boosting uses balanced class weights. All random states are fixed at {RISK_FEATURE_CONFIG['random_state']}.
- No cause, response time, coordinates, severity, or mock/provenance-marked fields are used.

## Chronological evaluation

{split_lines}

- Training target months: {card['split']['train_target_months']}
- Validation target months (hyperparameter selection only): {card['split']['validation_target_months']}
- Test target months (one final evaluation): {card['split']['test_target_months']}
- Hyperparameter grids: `{json.dumps(params, sort_keys=True)}`

## Test results

{metric_table}

PR-AUC is average precision. Classifier hyperparameters are selected on validation PR-AUC; the baseline is an untuned comparator. Confidence intervals use 1,000 valid month-cluster bootstrap resamples (95% percentile intervals). Top-k precision/recall are macro-averaged by target month.
The `beats_baseline` flag is a test-set PR-AUC point-estimate comparison; confidence-interval overlap is not represented as statistical significance.

## Limitations

- Only 168 source incidents span the full source period; barangay-month positives are sparse and the positive rate is approximately 1%.
- Records represent reported/recorded incidents, not all fire events; reporting and barangay assignment bias are possible.
- City-level weather does not represent within-city microclimates.
- The chronological test set is small, so intervals and model rankings are uncertain.
- This model is for academic demonstration and research discussion only, not dispatch, resource allocation, or public-safety operations.
"""
    (output_dir / "model_card.md").write_text(markdown, encoding="utf-8")


def train_risk_model(
    panel: pd.DataFrame,
    *,
    run_id: str | int | None = None,
    reports_root: Path = REPORTS_ROOT,
    mode: str = "full",
) -> dict[str, Any]:
    features, feature_names, feature_config = engineer_risk_features(panel)
    splits = chronological_split(features)
    train = splits["train"]
    validation = splits["validation"]
    test = splits["test"]
    X_train = train[feature_names]
    y_train = train["target"].to_numpy(dtype=int)
    X_validation = validation[feature_names]
    y_validation = validation["target"].to_numpy(dtype=int)
    baseline_validation_pr_auc = float(
        average_precision_score(
            y_validation,
            validation["smoothed_historical_rate"].to_numpy(dtype=float),
        )
    )
    X_test = test[feature_names]
    y_test = test["target"].to_numpy(dtype=int)

    selected_params: dict[str, dict[str, Any]] = {}
    validation_pr_auc: dict[str, float] = {}
    for name in MODEL_NAMES:
        best_score = -math.inf
        best_params: dict[str, Any] | None = None
        for candidate in _parameter_candidates(name):
            candidate_model = _model_pipeline(name, candidate)
            candidate_model.fit(X_train, y_train)
            scores = candidate_model.predict_proba(X_validation)[:, 1]
            score = float(average_precision_score(y_validation, scores))
            if score > best_score:
                best_score = score
                best_params = candidate
        if best_params is None:
            raise RuntimeError(f"No hyperparameter candidate was evaluated for {name}.")
        selected_params[name] = best_params
        validation_pr_auc[name] = best_score

    best_name = max(MODEL_NAMES, key=lambda name: validation_pr_auc[name])
    run_label = str(
        run_id
        or (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid.uuid4().hex[:8]
        )
    )
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", run_label):
        raise ValueError("run_id must contain only letters, numbers, dot, underscore, or hyphen.")
    output_dir = reports_root / run_label
    output_dir.mkdir(parents=True, exist_ok=False)
    artifact_dir = output_dir / "artifacts"
    artifact_dir.mkdir()

    X_refit = pd.concat([X_train, X_validation], axis=0)
    y_refit = np.concatenate([y_train, y_validation])
    fitted_models: dict[str, Pipeline] = {}
    artifact_paths: dict[str, str] = {}
    for name in MODEL_NAMES:
        model = _model_pipeline(name, selected_params[name])
        model.fit(X_refit, y_refit)
        fitted_models[name] = model
        artifact = artifact_dir / f"{name}.joblib"
        try:
            artifact_paths[name] = artifact.resolve().relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            artifact_paths[name] = artifact.resolve().as_posix()

    baseline_scores = test["smoothed_historical_rate"].to_numpy(dtype=float)
    probabilities = {"baseline": baseline_scores}
    for name, model in fitted_models.items():
        probabilities[name] = model.predict_proba(X_test)[:, 1]

    baseline_metrics = _evaluate(y_test, baseline_scores, test["target_month"])
    comparisons: list[dict[str, Any]] = []
    for name, scores in probabilities.items():
        metrics = baseline_metrics if name == "baseline" else _evaluate(
            y_test, scores, test["target_month"]
        )
        delta = (
            metrics["pr_auc"] - baseline_metrics["pr_auc"]
            if name != "baseline"
            else 0.0
        )
        comparisons.append(
            {
                "model": name,
                **metrics,
                "pr_auc_ci95_low": metrics["pr_auc_ci95"][0],
                "pr_auc_ci95_high": metrics["pr_auc_ci95"][1],
                "roc_auc_ci95_low": metrics["roc_auc_ci95"][0],
                "roc_auc_ci95_high": metrics["roc_auc_ci95"][1],
                "validation_pr_auc": (
                    baseline_validation_pr_auc
                    if name == "baseline"
                    else validation_pr_auc[name]
                ),
                "selected_params": json.dumps(selected_params.get(name, {}), sort_keys=True),
                "beats_baseline": bool(
                    name != "baseline" and delta > 0
                ),
                "pr_auc_delta_vs_baseline": float(delta),
            }
        )
    comparison_frame = pd.DataFrame(comparisons)
    baseline_pr_auc = float(
        comparison_frame.loc[comparison_frame["model"] == "baseline", "pr_auc"].iloc[0]
    )
    best_row = comparison_frame.loc[comparison_frame["model"] == best_name].iloc[0]
    best_beats_baseline = bool(best_row["pr_auc"] > baseline_pr_auc)
    split_summary = {
        name: {
            "rows": int(len(rows)),
            "positive_count": int(rows["target"].sum()),
            "positive_rate": float(rows["target"].mean()),
        }
        for name, rows in splits.items()
    }
    test_importance, importance_json = _feature_importance(
        best_name,
        fitted_models[best_name],
        fitted_models["logistic_regression"],
        X_test,
        y_test,
        feature_names,
    )
    comparison_frame.to_csv(output_dir / "metrics_comparison.csv", index=False)
    test_importance.to_csv(output_dir / "feature_importance.csv", index=False)
    _save_plots(
        output_dir,
        y_test,
        probabilities,
        test_importance,
        best_name,
    )

    train_range = {
        "target_month_start": RISK_FEATURE_CONFIG["train_target_start"],
        "target_month_end": RISK_FEATURE_CONFIG["train_target_end"],
        "refit_target_month_start": RISK_FEATURE_CONFIG["train_target_start"],
        "refit_target_month_end": RISK_FEATURE_CONFIG["validation_target_end"],
    }
    card: dict[str, Any] = {
        "run_id": run_label,
        "target": "barangay_risk_next_calendar_month",
        "mode": mode,
        "best_model": best_name,
        "best_params": selected_params[best_name],
        "validation_pr_auc": {
            "baseline": baseline_validation_pr_auc,
            **validation_pr_auc,
        },
        "beats_baseline": best_beats_baseline,
        "pr_auc_delta_vs_baseline": float(best_row["pr_auc"] - baseline_pr_auc),
        "metrics": comparison_frame.to_dict(orient="records"),
        "split": {
            "train_target_months": (
                f"{RISK_FEATURE_CONFIG['train_target_start']} to "
                f"{RISK_FEATURE_CONFIG['train_target_end']}"
            ),
            "validation_target_months": (
                f"{RISK_FEATURE_CONFIG['validation_target_start']} to "
                f"{RISK_FEATURE_CONFIG['validation_target_end']}"
            ),
            "test_target_months": (
                f"{RISK_FEATURE_CONFIG['test_target_start']} to "
                f"{RISK_FEATURE_CONFIG['test_target_end']}"
            ),
            "row_counts": split_summary,
        },
        "training_date_range": train_range,
        "feature_list": feature_names,
        "feature_engineering_config": feature_config,
        "weather_coordinate": list(TACLOBAN_CITY_CENTER),
        "panel_summary": {
            "rows": int(len(panel)),
            "labeled_incidents": int(panel["incident_count"].sum()),
            "positive_barangay_months": int(panel["target"].sum()),
            "start_month": (
                f"{int(panel['year'].min())}-"
                f"{int(panel.loc[panel['year'] == panel['year'].min(), 'month'].min()):02d}"
            ),
            "end_month": (
                f"{int(panel['year'].max())}-"
                f"{int(panel.loc[panel['year'] == panel['year'].max(), 'month'].max()):02d}"
            ),
        },
        "artifacts": artifact_paths,
        "report_directory": output_dir.resolve().as_posix(),
        "model_card_path": (output_dir / "model_card.md").resolve().as_posix(),
        "provenance_exclusions": [
            "cause",
            "response_time_min",
            "latitude",
            "longitude",
            "severity",
            "all fields/labels marked in mock_fields",
            "unknown, unresolved, and inferred barangay labels",
        ],
        "known_limitations": [
            "small source sample and approximately 1% positive rate",
            "recorded-incident and barangay-assignment bias",
            "single city-level weather coordinate",
            "academic decision support only; not an operational forecast",
        ],
    }
    card = _jsonable(card)
    _write_model_card(
        output_dir,
        card,
        comparison_frame,
        split_summary,
        feature_names,
        RISK_MODEL_GRIDS,
    )

    for name, model in fitted_models.items():
        artifact_path = output_dir / "artifacts" / f"{name}.joblib"
        artifact_metadata = {
            "pipeline": model,
            "feature_list": feature_names,
            "feature_engineering_config": feature_config,
            "training_date_range": train_range,
            "model_card": card,
            "model_name": name,
            "selected_params": selected_params[name],
        }
        joblib.dump(artifact_metadata, artifact_path)

    metrics_by_model = {
        row["model"]: {
            key: row[key]
            for key in (
                "pr_auc",
                "pr_auc_ci95",
                "roc_auc",
                "roc_auc_ci95",
                "brier_score",
                "top_5_precision_per_month",
                "top_5_recall_per_month",
                "top_10_precision_per_month",
                "top_10_recall_per_month",
                "positive_count",
                "positive_rate",
                "beats_baseline",
                "pr_auc_delta_vs_baseline",
                "validation_pr_auc",
                "selected_params",
            )
        }
        for row in comparisons
    }
    return {
        "run_id": run_label,
        "metrics": metrics_by_model,
        "baseline_metrics": metrics_by_model["baseline"],
        "beats_baseline": best_beats_baseline,
        "best_model": best_name,
        "best_params": selected_params[best_name],
        "best_artifact_path": artifact_paths[best_name],
        "artifact_paths": artifact_paths,
        "feature_importance": importance_json,
        "feature_list": feature_names,
        "feature_engineering_config": feature_config,
        "training_date_range": train_range,
        "row_counts": split_summary,
        "model_card": card,
        "report_directory": output_dir.resolve().as_posix(),
        "metrics_comparison_csv": (output_dir / "metrics_comparison.csv").resolve().as_posix(),
        "feature_importance_csv": (output_dir / "feature_importance.csv").resolve().as_posix(),
    }
