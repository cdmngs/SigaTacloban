from __future__ import annotations

import json
import math
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

import joblib
import matplotlib

matplotlib.use("Agg")

import numpy as np
import pandas as pd
from matplotlib import pyplot as plt
from sklearn.calibration import CalibratedClassifierCV, calibration_curve
from sklearn.inspection import permutation_importance
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    precision_recall_curve,
    roc_auc_score,
)

from app.ml.config import RISK_FEATURE_CONFIG, TACLOBAN_CITY_CENTER
from app.ml.features import (
    IMPROVEMENT_FEATURE_SETS,
    engineer_improvement_features,
)
from app.ml.spatial import ADJACENCY_PATH
from app.ml.training import (
    _evaluate,
    _model_pipeline,
    _parameter_candidates,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTS_ROOT = PROJECT_ROOT / "reports" / "ml"
CV_FOLD_YEARS = (2019, 2020, 2021, 2022, 2023)
MODEL_NAMES = (
    "logistic_regression",
    "random_forest",
    "hist_gradient_boosting",
)
FEATURE_SETS = ("A", "B", "C")
TEST_START = "2024-01"
TEST_END = "2025-12"


def _month(value: str) -> pd.Timestamp:
    return pd.Period(value, freq="M").to_timestamp()


def _panel_month(frame: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(
        frame["year"].astype(str)
        + "-"
        + frame["month"].astype(str).str.zfill(2)
        + "-01",
        errors="raise",
    )


def _cv_panel(panel: pd.DataFrame) -> pd.DataFrame:
    frame = panel.copy()
    frame["_panel_month"] = _panel_month(frame)
    return frame.loc[
        frame["_panel_month"] <= pd.Timestamp("2023-12-01")
    ].drop(columns=["_panel_month"]).reset_index(drop=True)


def _fold_data(
    panel: pd.DataFrame,
    adjacency: dict[int, list[int]],
    feature_set: str,
    fold_year: int,
) -> tuple[pd.DataFrame, pd.DataFrame, list[str], dict[str, Any]]:
    training_end = f"{fold_year - 1}-12"
    feature_month_limit = pd.Timestamp(f"{fold_year}-12-01")
    frame = panel.copy()
    frame["_panel_month"] = _panel_month(frame)
    frame = frame.loc[
        frame["_panel_month"] <= feature_month_limit
    ].drop(columns=["_panel_month"])
    features, feature_names, config = engineer_improvement_features(
        frame,
        adjacency=adjacency,
        training_end=training_end,
        feature_set=feature_set,
    )
    train = features.loc[
        features["target_month"] <= _month(training_end)
    ].copy()
    validation = features.loc[
        features["target_month"].dt.year == fold_year
    ].copy()
    if train.empty or validation.empty:
        raise ValueError(
            f"Fold {fold_year} did not produce train and validation rows."
        )
    return train, validation, feature_names, config


def _candidate_parameters(name: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for base in _parameter_candidates(name):
        for class_weight in (None, "balanced"):
            candidates.append(
                {
                    **base,
                    "class_weight": class_weight,
                }
            )
    return candidates


def _fit_base_model(
    name: str,
    params: dict[str, Any],
    X_train: pd.DataFrame,
    y_train: np.ndarray,
) -> Any:
    model = _model_pipeline(
        name,
        params,
        class_weight=params["class_weight"],
    )
    model.fit(X_train, y_train)
    return model


def _calibrated_model(
    name: str,
    params: dict[str, Any],
    method: str,
) -> CalibratedClassifierCV:
    estimator = _model_pipeline(
        name,
        params,
        class_weight=params["class_weight"],
    )
    return CalibratedClassifierCV(
        estimator=estimator,
        method=method,
        cv=3,
        n_jobs=1,
        ensemble=True,
    )


def _choose_calibration_method(
    fold_train_positive_counts: list[int],
    fold_validation_positive_counts: list[int],
    method_scores: dict[str, list[float]],
) -> str:
    if (
        min(fold_train_positive_counts) < 30
        or min(fold_validation_positive_counts) < 10
    ):
        return "sigmoid"
    if np.mean(method_scores["isotonic"]) <= np.mean(method_scores["sigmoid"]):
        return "isotonic"
    return "sigmoid"


def _cv_hyperparameter_selection(
    name: str,
    feature_set: str,
    folds: list[dict[str, Any]],
) -> tuple[dict[str, Any], float, float]:
    best_params: dict[str, Any] | None = None
    best_mean = -math.inf
    best_std = 0.0
    for candidate in _candidate_parameters(name):
        fold_scores: list[float] = []
        for fold in folds:
            model = _fit_base_model(
                name,
                candidate,
                fold["X_train"],
                fold["y_train"],
            )
            scores = model.predict_proba(fold["X_validation"])[:, 1]
            fold_scores.append(
                float(average_precision_score(fold["y_validation"], scores))
            )
        mean_score = float(np.mean(fold_scores))
        std_score = float(np.std(fold_scores))
        if mean_score > best_mean:
            best_mean = mean_score
            best_std = std_score
            best_params = candidate
    if best_params is None:
        raise RuntimeError(f"No hyperparameter candidate for {name}.")
    return best_params, best_mean, best_std


def _calibrate_selected_model(
    name: str,
    params: dict[str, Any],
    folds: list[dict[str, Any]],
) -> tuple[str, list[dict[str, float]], dict[str, list[float]]]:
    method_scores: dict[str, list[float]] = {
        "sigmoid": [],
        "isotonic": [],
    }
    fold_results: list[dict[str, float]] = []
    for fold in folds:
        base = _fit_base_model(
            name,
            params,
            fold["X_train"],
            fold["y_train"],
        )
        base_scores = base.predict_proba(fold["X_validation"])[:, 1]
        base_pr_auc = float(
            average_precision_score(fold["y_validation"], base_scores)
        )
        base_brier = float(
            brier_score_loss(fold["y_validation"], base_scores)
        )
        calibrated_scores: dict[str, np.ndarray] = {}
        for method in ("sigmoid", "isotonic"):
            calibrated = _calibrated_model(name, params, method)
            calibrated.fit(fold["X_train"], fold["y_train"])
            calibrated_scores[method] = calibrated.predict_proba(
                fold["X_validation"]
            )[:, 1]
            method_scores[method].append(
                float(
                    brier_score_loss(
                        fold["y_validation"],
                        calibrated_scores[method],
                    )
                )
            )
        fold_results.append(
            {
                "base_pr_auc": base_pr_auc,
                "base_brier": base_brier,
                "sigmoid_pr_auc": float(
                    average_precision_score(
                        fold["y_validation"],
                        calibrated_scores["sigmoid"],
                    )
                ),
                "sigmoid_brier": method_scores["sigmoid"][-1],
                "isotonic_pr_auc": float(
                    average_precision_score(
                        fold["y_validation"],
                        calibrated_scores["isotonic"],
                    )
                ),
                "isotonic_brier": method_scores["isotonic"][-1],
            }
        )
    method = _choose_calibration_method(
        [int(fold["y_train"].sum()) for fold in folds],
        [int(fold["y_validation"].sum()) for fold in folds],
        method_scores,
    )
    return method, fold_results, method_scores


def _run_cv(
    panel: pd.DataFrame,
    adjacency: dict[int, list[int]],
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    cv_panel = panel.copy()
    per_fold_rows: list[dict[str, Any]] = []
    summary_rows: list[dict[str, Any]] = []
    baseline_folds: list[dict[str, Any]] = []

    for feature_set in FEATURE_SETS:
        fold_data: list[dict[str, Any]] = []
        for fold_year in CV_FOLD_YEARS:
            train, validation, feature_names, config = _fold_data(
                cv_panel,
                adjacency,
                feature_set,
                fold_year,
            )
            fold_data.append(
                {
                    "fold_year": fold_year,
                    "train": train,
                    "validation": validation,
                    "X_train": train[feature_names],
                    "y_train": train["target"].to_numpy(dtype=int),
                    "X_validation": validation[feature_names],
                    "y_validation": validation["target"].to_numpy(dtype=int),
                    "feature_names": feature_names,
                    "feature_config": config,
                }
            )

        for name in MODEL_NAMES:
            params, mean_score, std_score = _cv_hyperparameter_selection(
                name,
                feature_set,
                fold_data,
            )
            method, calibrated_results, method_scores = _calibrate_selected_model(
                name,
                params,
                fold_data,
            )
            for fold, calibrated in zip(fold_data, calibrated_results):
                per_fold_rows.append(
                    {
                        "model": name,
                        "feature_set": feature_set,
                        "fold": fold["fold_year"],
                        "validation_year": fold["fold_year"],
                        "train_start": "2017-01",
                        "train_end": f"{fold['fold_year'] - 1}-12",
                        "validation_start": f"{fold['fold_year']}-01",
                        "validation_end": f"{fold['fold_year']}-12",
                        "train_rows": int(len(fold["train"])),
                        "train_positive_count": int(fold["y_train"].sum()),
                        "validation_rows": int(len(fold["validation"])),
                        "validation_positive_count": int(
                            fold["y_validation"].sum()
                        ),
                        "base_pr_auc": calibrated["base_pr_auc"],
                        "base_brier": calibrated["base_brier"],
                        "calibrated_pr_auc": calibrated[f"{method}_pr_auc"],
                        "calibrated_brier": calibrated[f"{method}_brier"],
                        "calibration_method": method,
                        "selected_params": json.dumps(params, sort_keys=True),
                        "class_weight": (
                            "balanced" if params["class_weight"] else "none"
                        ),
                    }
                )
            calibrated_pr_auc = [
                row["calibrated_pr_auc"]
                for row in per_fold_rows
                if row["model"] == name
                and row["feature_set"] == feature_set
            ]
            calibrated_brier = [
                row["calibrated_brier"]
                for row in per_fold_rows
                if row["model"] == name
                and row["feature_set"] == feature_set
            ]
            summary_rows.append(
                {
                    "model": name,
                    "feature_set": feature_set,
                    "mean_base_pr_auc": mean_score,
                    "std_base_pr_auc": std_score,
                    "mean_calibrated_pr_auc": float(
                        np.mean(calibrated_pr_auc)
                    ),
                    "std_calibrated_pr_auc": float(
                        np.std(calibrated_pr_auc)
                    ),
                    "mean_base_brier": float(
                        np.mean(
                            [
                                row["base_brier"]
                                for row in per_fold_rows
                                if row["model"] == name
                                and row["feature_set"] == feature_set
                            ]
                        )
                    ),
                    "mean_calibrated_brier": float(
                        np.mean(calibrated_brier)
                    ),
                    "calibration_method": method,
                    "selected_params": json.dumps(params, sort_keys=True),
                    "class_weight": (
                        "balanced" if params["class_weight"] else "none"
                    ),
                    "method_brier_sigmoid": float(
                        np.mean(method_scores["sigmoid"])
                    ),
                    "method_brier_isotonic": float(
                        np.mean(method_scores["isotonic"])
                    ),
                }
            )

    for fold_year in CV_FOLD_YEARS:
        train, validation, _, _ = _fold_data(
            cv_panel,
            adjacency,
            "B",
            fold_year,
        )
        scores = validation["smoothed_historical_rate"].to_numpy(dtype=float)
        labels = validation["target"].to_numpy(dtype=int)
        baseline_folds.append(
            {
                "fold": fold_year,
                "pr_auc": float(average_precision_score(labels, scores)),
                "brier": float(brier_score_loss(labels, scores)),
            }
        )
        per_fold_rows.append(
            {
                "model": "baseline",
                "feature_set": "baseline",
                "fold": fold_year,
                "validation_year": fold_year,
                "train_start": "2017-01",
                "train_end": f"{fold_year - 1}-12",
                "validation_start": f"{fold_year}-01",
                "validation_end": f"{fold_year}-12",
                "train_rows": int(len(train)),
                "train_positive_count": int(train["target"].sum()),
                "validation_rows": int(len(validation)),
                "validation_positive_count": int(validation["target"].sum()),
                "base_pr_auc": float(
                    average_precision_score(labels, scores)
                ),
                "base_brier": float(brier_score_loss(labels, scores)),
                "calibrated_pr_auc": float(
                    average_precision_score(labels, scores)
                ),
                "calibrated_brier": float(brier_score_loss(labels, scores)),
                "calibration_method": "none",
                "selected_params": "{}",
                "class_weight": "none",
            }
        )
    baseline_summary = {
        "model": "baseline",
        "feature_set": "baseline",
        "mean_base_pr_auc": float(
            np.mean([row["pr_auc"] for row in baseline_folds])
        ),
        "std_base_pr_auc": float(
            np.std([row["pr_auc"] for row in baseline_folds])
        ),
        "mean_calibrated_pr_auc": float(
            np.mean([row["pr_auc"] for row in baseline_folds])
        ),
        "std_calibrated_pr_auc": float(
            np.std([row["pr_auc"] for row in baseline_folds])
        ),
        "mean_base_brier": float(
            np.mean([row["brier"] for row in baseline_folds])
        ),
        "mean_calibrated_brier": float(
            np.mean([row["brier"] for row in baseline_folds])
        ),
        "calibration_method": "none",
        "selected_params": "{}",
        "class_weight": "none",
        "method_brier_sigmoid": float("nan"),
        "method_brier_isotonic": float("nan"),
    }
    summary_rows.append(baseline_summary)

    cv_results = pd.DataFrame(per_fold_rows)
    cv_summary = pd.DataFrame(summary_rows)
    selected = cv_summary.loc[
        cv_summary["model"].isin(MODEL_NAMES)
    ].sort_values(
        "mean_calibrated_pr_auc",
        ascending=False,
    ).iloc[0]
    selected_model = str(selected["model"])
    selected_feature_set = str(selected["feature_set"])
    selected_params = json.loads(str(selected["selected_params"]))
    selected_config = {
        "model": selected_model,
        "feature_set": selected_feature_set,
        "selected_params": selected_params,
        "calibration_method": str(selected["calibration_method"]),
        "class_weight": str(selected["class_weight"]),
        "mean_calibrated_pr_auc": float(
            selected["mean_calibrated_pr_auc"]
        ),
    }
    return cv_results, cv_summary, selected_config


def _paired_bootstrap(
    labels: np.ndarray,
    best_scores: np.ndarray,
    baseline_scores: np.ndarray,
    target_months: pd.Series,
    *,
    resamples: int = 1000,
) -> dict[str, Any]:
    target_months = target_months.reset_index(drop=True)
    month_groups = [
        np.asarray(indexes, dtype=int)
        for indexes in target_months.groupby(target_months, sort=True).indices.values()
    ]
    rng = np.random.default_rng(int(RISK_FEATURE_CONFIG["random_state"]))
    differences: list[float] = []
    attempts = 0
    while len(differences) < resamples and attempts < resamples * 100:
        attempts += 1
        chosen = rng.integers(0, len(month_groups), size=len(month_groups))
        indexes = np.concatenate([month_groups[index] for index in chosen])
        sampled_labels = labels[indexes]
        if np.unique(sampled_labels).size != 2:
            continue
        differences.append(
            float(
                average_precision_score(
                    sampled_labels,
                    best_scores[indexes],
                )
                - average_precision_score(
                    sampled_labels,
                    baseline_scores[indexes],
                )
            )
        )
    if len(differences) != resamples:
        raise ValueError("Unable to obtain paired bootstrap samples.")
    low, high = np.quantile(differences, [0.025, 0.975])
    return {
        "difference": float(
            average_precision_score(labels, best_scores)
            - average_precision_score(labels, baseline_scores)
        ),
        "ci95_low": float(low),
        "ci95_high": float(high),
        "ci95_excludes_zero": bool(low > 0 or high < 0),
        "valid_resamples": resamples,
        "attempts": attempts,
    }


def _feature_importance(
    best_name: str,
    best_model: Any,
    logistic_model: Any,
    X_test: pd.DataFrame,
    y_test: np.ndarray,
    feature_names: list[str],
    logistic_feature_names: list[str],
) -> pd.DataFrame:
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
    calibrated = logistic_model.calibrated_classifiers_
    coefficients = np.mean(
        [
            classifier.estimator.named_steps["model"].coef_[0]
            for classifier in calibrated
        ],
        axis=0,
    )
    rows.extend(
        {
            "model": "logistic_regression",
            "feature": feature,
            "importance_type": "coefficient",
            "importance_mean": float(coefficient),
            "importance_std": 0.0,
        }
        for feature, coefficient in zip(logistic_feature_names, coefficients)
    )
    return pd.DataFrame(rows)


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
    axis.set(xlabel="Recall", ylabel="Precision", title="Test precision-recall curves")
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
    axis.plot([0, 1], [0, 1], linestyle="--", color="black")
    axis.set(
        xlabel="Mean predicted probability",
        ylabel="Observed positive rate",
        title="Test calibration",
    )
    axis.legend()
    figure.tight_layout()
    figure.savefig(output_dir / "calibration.png", dpi=160)
    plt.close(figure)

    top = importance[
        (importance["model"] == best_name)
        & (importance["importance_type"] == "test_permutation_pr_auc")
    ].nlargest(15, "importance_mean").sort_values("importance_mean")
    figure, axis = plt.subplots(figsize=(9, max(5, len(top) * 0.32)))
    axis.barh(top["feature"], top["importance_mean"], xerr=top["importance_std"])
    axis.set(
        xlabel="Decrease in test PR-AUC after permutation",
        title=f"Test permutation importance: {best_name.replace('_', ' ')}",
    )
    figure.tight_layout()
    figure.savefig(output_dir / "feature_importance.png", dpi=160)
    plt.close(figure)


def _run10_comparison(reports_root: Path) -> pd.DataFrame | None:
    path = reports_root / "10" / "metrics_comparison.csv"
    if not path.is_file():
        return None
    return pd.read_csv(path)


def _write_model_card(
    output_dir: Path,
    card: dict[str, Any],
    comparisons: pd.DataFrame,
    cv_summary: pd.DataFrame,
    paired: dict[str, Any],
    run10: pd.DataFrame | None,
) -> None:
    metric_columns = [
        "model",
        "feature_set",
        "pr_auc",
        "pr_auc_ci95_low",
        "pr_auc_ci95_high",
        "roc_auc",
        "roc_auc_ci95_low",
        "roc_auc_ci95_high",
        "brier_score",
        "uncalibrated_brier_score",
        "top_5_precision_per_month",
        "top_5_recall_per_month",
        "top_10_precision_per_month",
        "top_10_recall_per_month",
        "beats_baseline",
        "pr_auc_delta_vs_baseline",
    ]
    metric_table = comparisons[metric_columns].copy()
    metric_markdown = _markdown_table(metric_table)

    cv_table = cv_summary[
        [
            "model",
            "feature_set",
            "mean_calibrated_pr_auc",
            "std_calibrated_pr_auc",
            "mean_calibrated_brier",
            "calibration_method",
            "class_weight",
        ]
    ].copy()
    cv_markdown = _markdown_table(cv_table)

    run10_section = ""
    if run10 is not None:
        run10_values = run10.set_index("model")["pr_auc"].to_dict()
        current_values = comparisons.set_index("model")["pr_auc"].to_dict()
        rows = []
        for model in ["baseline", "logistic_regression", "random_forest", "hist_gradient_boosting"]:
            rows.append(
                f"| {model} | {run10_values.get(model, float('nan')):.4f} | "
                f"{current_values.get(model, float('nan')):.4f} |"
            )
        run10_section = (
            "\n### Run 10 side-by-side comparison\n"
            "\n| Model | Run 10 test PR-AUC | This run test PR-AUC |\n"
            "|---|---:|---:|\n"
            + "\n".join(rows)
            + "\n"
        )

    markdown = f"""# Barangay next-month fire-risk model card

## Summary

- **Run:** `{card['run_id']}`
- **Selected model:** `{card['selected_model']}`
- **Selected feature set:** `{card['selected_feature_set']}`
- **Target:** probability of at least one recorded fire in the next calendar month.
- **Intended use:** academic decision support only; not an operational forecast.

## Pre-declared improvement round

This round was pre-declared before its implementation. The 2024-2025 test set had already been viewed after run 10; it was not used for model selection or tuning in this round. The test set was accessed only for the final one-time evaluation after rolling-origin CV selection.

## Data, provenance, and spatial features

The panel uses 138 Tacloban barangays and 120 months (2016-01 to 2025-12). Unknown, unresolved, and inferred barangay labels are excluded. Synthetic cause, response time, coordinates, severity, and all mock/provenance-marked fields are excluded. The city weather uses the fixed Tacloban City center coordinate ({TACLOBAN_CITY_CENTER[0]}, {TACLOBAN_CITY_CENTER[1]}).

Spatial neighbors are built from barangay boundary polygons. `{card['adjacency_summary']['shared_border_barangays']}` barangays use shared-border adjacency; `{card['adjacency_summary']['nearest_3_fallback_barangays']}` use nearest-three-centroid fallback. The adjacency list is saved with the artifact.

The optional `data/barangay_population.csv` file was not present, so population features were skipped. No population values were guessed.

## Feature sets and CV

The five expanding-window folds are target years 2019-2023. Each fold trains on all earlier target months and validates on that year. Hyperparameters and class weighting are selected by mean CV PR-AUC. Calibration is selected using fold Brier scores; sigmoid is preferred when positives are too few for isotonic.

{cv_markdown}

- Feature set A: all Phase 3 features plus spatial neighbor features.
- Feature set B: history + spatial, no weather or climatology.
- Feature set C: history + spatial + current-month weather, no climatology.

## Final test evaluation

The selected combination was refit on all data through 2023 and evaluated once on 2024-2025.

{metric_markdown}

Paired month-cluster bootstrap difference between the selected model and baseline:

- Difference: `{paired['difference']:.4f}`
- 95% CI: `[{paired['ci95_low']:.4f}, {paired['ci95_high']:.4f}]`
- CI excludes zero: `{paired['ci95_excludes_zero']}`

{run10_section}

## Limitations

- Positive barangay-months remain sparse (approximately 1%).
- Recorded incidents are not all fires and may contain reporting/assignment bias.
- City-level weather does not represent microclimates.
- Spatial boundaries are used for adjacency, with nearest-centroid fallback only when needed.
- The test set is small and bootstrap intervals are uncertain.
- This model is academic decision support only, not an operational forecast.
"""
    (output_dir / "model_card.md").write_text(markdown, encoding="utf-8")


def _markdown_table(frame: pd.DataFrame) -> str:
    columns = [str(column) for column in frame.columns]
    lines = [
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for _, row in frame.iterrows():
        values = []
        for value in row.tolist():
            if isinstance(value, (float, np.floating)):
                values.append(f"{float(value):.4f}")
            else:
                values.append(str(value))
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def _final_evaluation(
    panel: pd.DataFrame,
    adjacency: dict[int, list[int]],
    cv_summary: pd.DataFrame,
    selected_config: dict[str, Any],
    output_dir: Path,
    reports_root: Path,
) -> dict[str, Any]:
    model_rows: list[dict[str, Any]] = []
    model_entries: dict[str, dict[str, Any]] = {}
    probabilities: dict[str, np.ndarray] = {}
    feature_sets: dict[str, str] = {}
    feature_names_by_model: dict[str, list[str]] = {}
    feature_configs: dict[str, dict[str, Any]] = {}

    for name in MODEL_NAMES:
        model_summary = cv_summary.loc[
            (cv_summary["model"] == name)
        ].sort_values(
            "mean_calibrated_pr_auc",
            ascending=False,
        ).iloc[0]
        feature_set = str(model_summary["feature_set"])
        params = json.loads(str(model_summary["selected_params"]))
        method = str(model_summary["calibration_method"])
        features, feature_names, feature_config = engineer_improvement_features(
            panel,
            adjacency=adjacency,
            training_end="2023-12",
            feature_set=feature_set,
        )
        train = features.loc[
            features["target_month"] <= _month("2023-12")
        ].copy()
        test = features.loc[
            features["target_month"].between(
                _month(TEST_START),
                _month(TEST_END),
            )
        ].copy()
        X_train = train[feature_names]
        y_train = train["target"].to_numpy(dtype=int)
        X_test = test[feature_names]
        y_test = test["target"].to_numpy(dtype=int)
        base = _fit_base_model(name, params, X_train, y_train)
        base_scores = base.predict_proba(X_test)[:, 1]
        calibrated = _calibrated_model(name, params, method)
        calibrated.fit(X_train, y_train)
        calibrated_scores = calibrated.predict_proba(X_test)[:, 1]
        metrics = _evaluate(
            y_test,
            calibrated_scores,
            test["target_month"],
        )
        metrics.update(
            {
                "model": name,
                "feature_set": feature_set,
                "uncalibrated_brier_score": float(
                    brier_score_loss(y_test, base_scores)
                ),
                "calibration_method": method,
                "class_weight": (
                    "balanced" if params["class_weight"] else "none"
                ),
                "selected_params": json.dumps(params, sort_keys=True),
                "validation_mean_calibrated_pr_auc": float(
                    model_summary["mean_calibrated_pr_auc"]
                ),
                "validation_std_calibrated_pr_auc": float(
                    model_summary["std_calibrated_pr_auc"]
                ),
            }
        )
        model_rows.append(metrics)
        model_entries[name] = {
            "pipeline": calibrated,
            "feature_names": feature_names,
            "feature_config": feature_config,
            "feature_set": feature_set,
            "params": params,
            "method": method,
        }
        feature_sets[name] = feature_set
        feature_names_by_model[name] = feature_names
        feature_configs[name] = feature_config
        probabilities[name] = calibrated_scores

    best_feature_set = str(
        cv_summary.loc[
            (cv_summary["model"] == selected_config["model"])
            & (cv_summary["feature_set"] == selected_config["feature_set"])
        ].iloc[0]["feature_set"]
    )
    best_features, best_feature_names, best_feature_config = engineer_improvement_features(
        panel,
        adjacency=adjacency,
        training_end="2023-12",
        feature_set=best_feature_set,
    )
    test = best_features.loc[
        best_features["target_month"].between(
            _month(TEST_START),
            _month(TEST_END),
        )
    ].copy()
    y_test = test["target"].to_numpy(dtype=int)
    baseline_scores = test["smoothed_historical_rate"].to_numpy(dtype=float)
    baseline_metrics = _evaluate(
        y_test,
        baseline_scores,
        test["target_month"],
    )
    baseline_metrics.update(
        {
            "model": "baseline",
            "feature_set": "baseline",
            "uncalibrated_brier_score": baseline_metrics["brier_score"],
            "calibration_method": "none",
            "class_weight": "none",
            "selected_params": "{}",
            "validation_mean_calibrated_pr_auc": float(
                cv_summary.loc[
                    cv_summary["model"] == "baseline",
                    "mean_calibrated_pr_auc",
                ].iloc[0]
            ),
            "validation_std_calibrated_pr_auc": float(
                cv_summary.loc[
                    cv_summary["model"] == "baseline",
                    "std_calibrated_pr_auc",
                ].iloc[0]
            ),
        }
    )
    model_rows.append(baseline_metrics)
    probabilities["baseline"] = baseline_scores

    comparisons = pd.DataFrame(model_rows)
    baseline_pr_auc = float(
        comparisons.loc[comparisons["model"] == "baseline", "pr_auc"].iloc[0]
    )
    comparisons["pr_auc_delta_vs_baseline"] = (
        comparisons["pr_auc"] - baseline_pr_auc
    )
    comparisons["beats_baseline"] = comparisons["model"].map(
        lambda name: bool(name != "baseline" and comparisons.loc[
            comparisons["model"] == name, "pr_auc"
        ].iloc[0] > baseline_pr_auc)
    )
    comparisons["pr_auc_ci95_low"] = comparisons["pr_auc_ci95"].map(
        lambda value: value[0]
    )
    comparisons["pr_auc_ci95_high"] = comparisons["pr_auc_ci95"].map(
        lambda value: value[1]
    )
    comparisons["roc_auc_ci95_low"] = comparisons["roc_auc_ci95"].map(
        lambda value: value[0]
    )
    comparisons["roc_auc_ci95_high"] = comparisons["roc_auc_ci95"].map(
        lambda value: value[1]
    )
    selected_model = selected_config["model"]
    selected_row = comparisons.loc[
        comparisons["model"] == selected_model
    ].iloc[0]
    best_beats_baseline = bool(
        selected_row["pr_auc"] > baseline_pr_auc
    )
    paired = _paired_bootstrap(
        y_test,
        probabilities[selected_model],
        baseline_scores,
        test["target_month"],
    )

    selected_entry = model_entries[selected_model]
    selected_feature_names = selected_entry["feature_names"]
    importance = _feature_importance(
        selected_model,
        selected_entry["pipeline"],
        model_entries["logistic_regression"]["pipeline"],
        test[selected_feature_names],
        y_test,
        selected_feature_names,
        model_entries["logistic_regression"]["feature_names"],
    )
    _save_plots(
        output_dir,
        y_test,
        probabilities,
        importance,
        selected_model,
    )
    comparisons.to_csv(output_dir / "metrics_comparison.csv", index=False)
    importance.to_csv(output_dir / "feature_importance.csv", index=False)
    pd.DataFrame([paired]).to_csv(
        output_dir / "paired_bootstrap.csv",
        index=False,
    )

    adjacency_summary = {
        "barangays": len(adjacency),
        "shared_border_barangays": sum(
            1
            for source in (ADJACENCY_PATH.read_text(encoding="utf-8").splitlines())
            if "shared_border" in source
        ),
        "nearest_3_fallback_barangays": sum(
            1
            for source in (ADJACENCY_PATH.read_text(encoding="utf-8").splitlines())
            if "nearest_3_centroid" in source
        ),
    }
    selected_params = selected_entry["params"]
    card = {
        "run_id": output_dir.name,
        "selected_model": selected_model,
        "selected_feature_set": selected_config["feature_set"],
        "best_model": selected_model,
        "best_params": selected_params,
        "beats_baseline": best_beats_baseline,
        "pr_auc_delta_vs_baseline": float(
            selected_row["pr_auc"] - baseline_pr_auc
        ),
        "selected_calibration_method": selected_entry["method"],
        "selected_class_weight": (
            "balanced" if selected_params["class_weight"] else "none"
        ),
        "feature_set": selected_config["feature_set"],
        "feature_list": selected_feature_names,
        "training_date_range": {
            "target_month_start": "2017-01",
            "target_month_end": "2023-12",
        },
        "adjacency_summary": adjacency_summary,
        "population_file": None,
        "population_matched_barangays": 0,
        "test_set": {
            "target_month_start": TEST_START,
            "target_month_end": TEST_END,
            "rows": int(len(test)),
            "positive_count": int(y_test.sum()),
            "positive_rate": float(y_test.mean()),
        },
        "paired_bootstrap": paired,
    }
    card["artifacts"] = {
        name: (
            output_dir / "artifacts" / f"{name}.joblib"
        ).resolve().as_posix()
        for name in MODEL_NAMES
    }
    card["best_artifact_path"] = card["artifacts"][selected_model]
    card["report_directory"] = output_dir.resolve().as_posix()
    card["model_card_path"] = (
        output_dir / "model_card.md"
    ).resolve().as_posix()
    card["metrics_comparison_csv"] = (
        output_dir / "metrics_comparison.csv"
    ).resolve().as_posix()
    card["feature_importance_csv"] = (
        output_dir / "feature_importance.csv"
    ).resolve().as_posix()
    card["cv_results_csv"] = (
        output_dir / "cv_results.csv"
    ).resolve().as_posix()

    artifact_dir = output_dir / "artifacts"
    artifact_dir.mkdir(exist_ok=True)
    adjacency_artifact = artifact_dir / "barangay_adjacency.csv"
    shutil.copyfile(ADJACENCY_PATH, adjacency_artifact)
    for name, entry in model_entries.items():
        joblib.dump(
            {
                "pipeline": entry["pipeline"],
                "feature_list": entry["feature_names"],
                "feature_engineering_config": entry["feature_config"],
                "training_date_range": card["training_date_range"],
                "model_card": card,
                "model_name": name,
                "feature_set": entry["feature_set"],
                "selected_params": entry["params"],
                "calibration_method": entry["method"],
                "class_weight": (
                    "balanced" if entry["params"]["class_weight"] else "none"
                ),
                "adjacency": adjacency,
                "adjacency_path": adjacency_artifact.resolve().as_posix(),
                "population_mapping": None,
                "population_mapping_path": None,
            },
            artifact_dir / f"{name}.joblib",
        )

    run10 = _run10_comparison(reports_root)
    _write_model_card(
        output_dir,
        card,
        comparisons,
        cv_summary,
        paired,
        run10,
    )
    return {
        "run_id": output_dir.name,
        "metrics": comparisons.to_dict(orient="records"),
        "baseline_metrics": baseline_metrics,
        "beats_baseline": best_beats_baseline,
        "best_model": selected_model,
        "best_feature_set": selected_config["feature_set"],
        "best_params": selected_params,
        "best_artifact_path": card["best_artifact_path"],
        "artifact_paths": card["artifacts"],
        "feature_importance": importance.to_dict(orient="records"),
        "feature_list": selected_feature_names,
        "feature_engineering_config": selected_entry["feature_config"],
        "training_date_range": card["training_date_range"],
        "row_counts": {
            "test": {
                "rows": int(len(test)),
                "positive_count": int(y_test.sum()),
                "positive_rate": float(y_test.mean()),
            }
        },
        "model_card": card,
        "report_directory": output_dir.resolve().as_posix(),
        "metrics_comparison_csv": card["metrics_comparison_csv"],
        "feature_importance_csv": card["feature_importance_csv"],
        "cv_results_csv": card["cv_results_csv"],
        "paired_bootstrap": paired,
    }


def run_improvement_round(
    panel: pd.DataFrame,
    adjacency: dict[int, list[int]],
    *,
    run_id: str | int,
    reports_root: Path = REPORTS_ROOT,
) -> dict[str, Any]:
    run_label = str(run_id)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", run_label):
        raise ValueError("run_id must contain only letters, numbers, dot, underscore, or hyphen.")
    output_dir = reports_root / run_label
    output_dir.mkdir(parents=True, exist_ok=False)
    cv_panel = _cv_panel(panel)
    cv_results, cv_summary, selected = _run_cv(cv_panel, adjacency)
    cv_results.to_csv(output_dir / "cv_results.csv", index=False)
    cv_summary.to_csv(output_dir / "cv_summary.csv", index=False)
    result = _final_evaluation(
        panel,
        adjacency,
        cv_summary,
        selected,
        output_dir,
        reports_root,
    )
    result["cv_results"] = cv_results.to_dict(orient="records")
    result["cv_summary"] = cv_summary.to_dict(orient="records")
    result["selected_cv_config"] = selected
    return result
