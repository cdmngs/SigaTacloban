from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.ml.config import RISK_FEATURE_CONFIG


PANEL_COLUMNS = {
    "barangay_id",
    "year",
    "month",
    "incident_count",
    "target",
    "rainfall_total_mm",
    "mean_temperature_max_c",
    "mean_humidity_pct",
    "maximum_wind_kmh",
    "rainy_days",
}
FORBIDDEN_COLUMNS = {
    "cause",
    "response_time_min",
    "latitude",
    "longitude",
    "severity",
    "mock_fields",
}
WEATHER_COLUMNS = (
    "rainfall_total_mm",
    "mean_temperature_max_c",
    "mean_humidity_pct",
    "maximum_wind_kmh",
    "rainy_days",
)

IMPROVEMENT_FEATURE_SETS = {
    "A": "full",
    "B": "history_spatial",
    "C": "history_spatial_current_weather",
}


def _month_series(frame: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(
        frame["year"].astype(str)
        + "-"
        + frame["month"].astype(str).str.zfill(2)
        + "-01",
        errors="raise",
    )


def _validate_panel(panel: pd.DataFrame) -> pd.DataFrame:
    present = set(panel.columns)
    forbidden = sorted(present & FORBIDDEN_COLUMNS)
    if forbidden:
        raise ValueError(
            "Risk features reject prohibited or provenance-marked fields: "
            + ", ".join(forbidden)
        )
    unexpected = sorted(present - PANEL_COLUMNS)
    missing = sorted(PANEL_COLUMNS - present)
    if unexpected or missing:
        details = []
        if missing:
            details.append("missing columns: " + ", ".join(missing))
        if unexpected:
            details.append("unexpected columns: " + ", ".join(unexpected))
        raise ValueError("Invalid risk panel (" + "; ".join(details) + ").")

    frame = panel.copy()
    for column in ("barangay_id", "year", "month", "incident_count", "target"):
        frame[column] = pd.to_numeric(frame[column], errors="raise")
    for column in WEATHER_COLUMNS:
        frame[column] = pd.to_numeric(frame[column], errors="raise")
    if frame[list(PANEL_COLUMNS)].isna().any().any():
        raise ValueError("Risk panel contains null labels, keys, or weather values.")
    if frame.duplicated(["barangay_id", "year", "month"]).any():
        raise ValueError("Risk panel contains duplicate barangay-month rows.")
    if not frame["target"].isin((0, 1)).all():
        raise ValueError("Risk panel targets must be binary.")
    if not (frame["target"] == (frame["incident_count"] > 0).astype(int)).all():
        raise ValueError("Panel targets must match same-month incident counts.")

    frame["feature_month"] = _month_series(frame)
    frame = frame.sort_values(["barangay_id", "feature_month"]).reset_index(drop=True)
    month_lists = frame.groupby("barangay_id", sort=False)["feature_month"].apply(list)
    if month_lists.empty or not month_lists.iloc[0]:
        raise ValueError("Risk panel must contain at least one barangay and month.")
    expected_months = month_lists.iloc[0]
    if any(months != expected_months for months in month_lists.iloc[1:]):
        raise ValueError("Each barangay must have the same complete monthly panel.")
    if expected_months != list(
        pd.date_range(expected_months[0], expected_months[-1], freq="MS")
    ):
        raise ValueError("Risk panel months must be consecutive calendar months.")
    if not frame[list(WEATHER_COLUMNS)].apply(
        lambda column: np.isfinite(column.astype(float)).all()
    ).all():
        raise ValueError("Current-month city weather must be finite and complete.")
    return frame


def _months_since_last_incident(frame: pd.DataFrame) -> pd.Series:
    result = pd.Series(index=frame.index, dtype="int64")
    maximum = int(RISK_FEATURE_CONFIG["max_months_since_incident"])
    month_indexes = frame["feature_month"].dt.year * 12 + frame["feature_month"].dt.month
    for indexes in frame.groupby("barangay_id", sort=False).indices.values():
        last_incident_month: int | None = None
        for index in indexes:
            month_index = int(month_indexes.iloc[index])
            if frame.at[index, "incident_count"] > 0:
                last_incident_month = month_index
            result.at[index] = (
                maximum
                if last_incident_month is None
                else min(maximum, month_index - last_incident_month)
            )
    return result


def engineer_risk_features(
    panel: pd.DataFrame,
) -> tuple[pd.DataFrame, list[str], dict[str, Any]]:
    """Create one-step-ahead features using observations available by month t."""
    frame = _validate_panel(panel)
    config = dict(RISK_FEATURE_CONFIG)
    alpha = float(config["smoothing_alpha_months"])
    train_start = pd.Period(config["train_target_start"], freq="M").to_timestamp()
    train_end = pd.Period(config["train_target_end"], freq="M").to_timestamp()

    frame["observed_positive_month"] = frame["target"]
    grouped = frame.groupby("barangay_id", sort=False)
    frame["target"] = grouped["target"].shift(-1)
    frame["target_month"] = grouped["feature_month"].shift(-1)

    for window in config["rolling_incident_windows"]:
        frame[f"incident_count_last_{window}m"] = grouped[
            "incident_count"
        ].transform(
            lambda values: values.rolling(
                window=window,
                min_periods=window,
            ).sum()
        )

    frame["months_since_last_incident"] = _months_since_last_incident(frame)
    positive_months = frame.groupby("barangay_id", sort=False)[
        "observed_positive_month"
    ].transform(
        lambda values: values.fillna(0).cumsum()
    )
    observed_months = frame.groupby("barangay_id", sort=False).cumcount() + 1
    citywide_monthly = frame.groupby("feature_month", sort=True).agg(
        city_incident_count=("incident_count", "sum"),
        city_positive_barangay_months=("observed_positive_month", "sum"),
    )
    citywide_monthly["city_incident_count_last_1m"] = citywide_monthly[
        "city_incident_count"
    ]
    citywide_monthly["city_incident_count_last_3m"] = citywide_monthly[
        "city_incident_count"
    ].rolling(window=3, min_periods=3).sum()
    citywide_monthly["expanding_citywide_rate"] = (
        citywide_monthly["city_positive_barangay_months"].fillna(0).cumsum()
        / (
            frame["barangay_id"].nunique()
            * np.arange(1, len(citywide_monthly) + 1)
        )
    )
    frame = frame.join(
        citywide_monthly[
            [
                "city_incident_count_last_1m",
                "city_incident_count_last_3m",
                "expanding_citywide_rate",
            ]
        ],
        on="feature_month",
    )

    train_mask = frame["target_month"].between(train_start, train_end)
    if not train_mask.any() or frame.loc[train_mask, "target"].nunique() < 2:
        raise ValueError("Training period must contain both target classes.")
    training_citywide_rate = float(frame.loc[train_mask, "target"].mean())
    frame["citywide_rate_prior"] = np.where(
        frame["target_month"] <= train_end,
        frame["expanding_citywide_rate"],
        training_citywide_rate,
    )
    frame["smoothed_historical_rate"] = (
        positive_months + alpha * frame["citywide_rate_prior"]
    ) / (observed_months + alpha)

    month_number = frame["target_month"].dt.month
    frame["target_month_sin"] = np.sin(2 * np.pi * month_number / 12)
    frame["target_month_cos"] = np.cos(2 * np.pi * month_number / 12)

    training_years = set(config["climatology_training_years"])
    climate_source = frame.drop_duplicates("feature_month")[
        ["feature_month", *WEATHER_COLUMNS]
    ].copy()
    climate_source["year"] = climate_source["feature_month"].dt.year
    climate_source["month"] = climate_source["feature_month"].dt.month
    climate_source = climate_source[climate_source["year"].isin(training_years)]
    for weather_column in WEATHER_COLUMNS:
        output_column = f"target_month_climatology_{weather_column}"
        frame[output_column] = np.nan
        for calendar_month in range(1, 13):
            eligible = climate_source.loc[
                climate_source["month"] == calendar_month
            ].sort_values("feature_month")
            row_indexes = frame.index[
                frame["target_month"].dt.month == calendar_month
            ]
            if eligible.empty or row_indexes.empty:
                continue
            source_dates = eligible["feature_month"].to_numpy(dtype="datetime64[ns]")
            source_values = eligible[weather_column].to_numpy(dtype=float)
            cumulative_means = np.cumsum(source_values) / np.arange(
                1,
                len(source_values) + 1,
            )
            feature_dates = frame.loc[row_indexes, "feature_month"].to_numpy(
                dtype="datetime64[ns]"
            )
            positions = np.searchsorted(source_dates, feature_dates, side="right") - 1
            available = positions >= 0
            frame.loc[np.asarray(row_indexes)[available], output_column] = (
                cumulative_means[positions[available]]
            )

    # Climatology is an expanding training-years-only normal; target-month observations
    # are excluded unless they were already observed by the end of feature month t.
    feature_columns = [
        *(f"incident_count_last_{window}m" for window in config["rolling_incident_windows"]),
        "months_since_last_incident",
        "smoothed_historical_rate",
        "city_incident_count_last_1m",
        "city_incident_count_last_3m",
        "target_month_sin",
        "target_month_cos",
        *WEATHER_COLUMNS,
        *(f"target_month_climatology_{column}" for column in WEATHER_COLUMNS),
    ]
    history_ready = frame[
        f"incident_count_last_{config['history_months']}m"
    ].notna()
    target_known = frame["target"].notna() & frame["target_month"].notna()
    result = frame.loc[history_ready & target_known].drop(
        columns=["observed_positive_month", "citywide_rate_prior", "expanding_citywide_rate"]
    ).copy()
    result["target"] = result["target"].astype(int)

    config.update(
        {
            "training_citywide_positive_rate": training_citywide_rate,
            "climatology_source_years": sorted(training_years),
            "climatology_note": (
                "Calendar-month weather normals use training years only and only "
                "weather observations available by the feature month. Actual "
                "target-month weather is never used."
            ),
            "smoothed_rate_note": (
                "Uses positive barangay-months, not raw multi-incident volume; "
                "alpha is equivalent to 12 months. Training rows use an expanding "
                "citywide prior through month t; validation/test use the prior fitted "
                "on training targets only."
            ),
        }
    )
    return result.reset_index(drop=True), feature_columns, config


def _neighbor_feature_values(
    frame: pd.DataFrame,
    adjacency: dict[int, list[int]],
) -> pd.DataFrame:
    monthly_incidents = frame.pivot(
        index="feature_month",
        columns="barangay_id",
        values="incident_count",
    )
    monthly_rates = frame.pivot(
        index="feature_month",
        columns="barangay_id",
        values="smoothed_historical_rate",
    )
    rows: list[dict[str, Any]] = []
    for row in frame.itertuples(index=False):
        neighbors = adjacency.get(int(row.barangay_id), [])
        neighbor_incidents = monthly_incidents.loc[
            :, monthly_incidents.columns.intersection(neighbors)
        ]
        neighbor_rates = monthly_rates.loc[
            :, monthly_rates.columns.intersection(neighbors)
        ]
        available_incidents = neighbor_incidents.loc[
            : row.feature_month
        ]
        available_rates = neighbor_rates.loc[
            : row.feature_month
        ]
        rows.append(
            {
                "barangay_id": int(row.barangay_id),
                "feature_month": row.feature_month,
                "neighbor_incident_count_last_3m": (
                    float(available_incidents.tail(3).sum().sum())
                    if len(available_incidents) >= 3
                    else np.nan
                ),
                "neighbor_incident_count_last_12m": (
                    float(available_incidents.tail(12).sum().sum())
                    if len(available_incidents) >= 12
                    else np.nan
                ),
                "neighbor_smoothed_historical_rate": (
                    float(available_rates.iloc[-1].mean())
                    if not available_rates.empty
                    and available_rates.iloc[-1].notna().any()
                    else np.nan
                ),
            }
        )
    return pd.DataFrame(rows)


def engineer_improvement_features(
    panel: pd.DataFrame,
    *,
    adjacency: dict[int, list[int]],
    training_end: str,
    feature_set: str,
    population_mapping: dict[int, float] | None = None,
    population_area_km2: dict[int, float] | None = None,
) -> tuple[pd.DataFrame, list[str], dict[str, Any]]:
    """Build leakage-safe features with statistics fitted only through training_end."""
    if feature_set not in IMPROVEMENT_FEATURE_SETS:
        raise ValueError(
            f"Unknown feature set: {feature_set}. "
            f"Expected one of {sorted(IMPROVEMENT_FEATURE_SETS)}."
        )
    frame = _validate_panel(panel)
    training_end_month = pd.Period(training_end, freq="M").to_timestamp()
    alpha = float(RISK_FEATURE_CONFIG["smoothing_alpha_months"])

    grouped = frame.groupby("barangay_id", sort=False)
    frame["observed_positive_month"] = frame["target"]
    frame["target"] = grouped["target"].shift(-1)
    frame["target_month"] = grouped["feature_month"].shift(-1)

    for window in RISK_FEATURE_CONFIG["rolling_incident_windows"]:
        frame[f"incident_count_last_{window}m"] = grouped[
            "incident_count"
        ].transform(
            lambda values: values.rolling(
                window=window,
                min_periods=window,
            ).sum()
        )
    frame["months_since_last_incident"] = _months_since_last_incident(frame)

    positive_months = frame.groupby("barangay_id", sort=False)[
        "observed_positive_month"
    ].transform(lambda values: values.fillna(0).cumsum())
    observed_months = frame.groupby("barangay_id", sort=False).cumcount() + 1
    training_mask = frame["target_month"].notna() & (
        frame["target_month"] <= training_end_month
    )
    if not training_mask.any() or frame.loc[training_mask, "target"].nunique() < 2:
        raise ValueError(
            "Training period must contain target rows from both classes."
        )
    training_citywide_rate = float(frame.loc[training_mask, "target"].mean())
    frame["smoothed_historical_rate"] = (
        positive_months + alpha * training_citywide_rate
    ) / (observed_months + alpha)

    citywide_monthly = frame.groupby("feature_month", sort=True).agg(
        city_incident_count=("incident_count", "sum"),
    )
    citywide_monthly["city_incident_count_last_1m"] = citywide_monthly[
        "city_incident_count"
    ]
    citywide_monthly["city_incident_count_last_3m"] = citywide_monthly[
        "city_incident_count"
    ].rolling(window=3, min_periods=3).sum()
    frame = frame.join(
        citywide_monthly[
            ["city_incident_count_last_1m", "city_incident_count_last_3m"]
        ],
        on="feature_month",
    )

    month_number = frame["target_month"].dt.month
    frame["target_month_sin"] = np.sin(2 * np.pi * month_number / 12)
    frame["target_month_cos"] = np.cos(2 * np.pi * month_number / 12)

    neighbor_values = _neighbor_feature_values(frame, adjacency)
    frame = frame.merge(
        neighbor_values,
        on=["barangay_id", "feature_month"],
        how="left",
        validate="one_to_one",
    )

    climate_source = frame.drop_duplicates("feature_month")[
        ["feature_month", "target_month", *WEATHER_COLUMNS]
    ].copy()
    climate_source = climate_source[
        climate_source["target_month"].notna()
        & (climate_source["target_month"] <= training_end_month)
    ]
    for weather_column in WEATHER_COLUMNS:
        output_column = f"target_month_climatology_{weather_column}"
        frame[output_column] = np.nan
        for calendar_month in range(1, 13):
            eligible = climate_source.loc[
                climate_source["feature_month"].dt.month == calendar_month
            ].sort_values("feature_month")
            row_indexes = frame.index[
                frame["target_month"].dt.month == calendar_month
            ]
            if eligible.empty or row_indexes.empty:
                continue
            source_dates = eligible["feature_month"].to_numpy(dtype="datetime64[ns]")
            source_values = eligible[weather_column].to_numpy(dtype=float)
            cumulative_means = np.cumsum(source_values) / np.arange(
                1,
                len(source_values) + 1,
            )
            feature_dates = frame.loc[row_indexes, "feature_month"].to_numpy(
                dtype="datetime64[ns]"
            )
            positions = np.searchsorted(source_dates, feature_dates, side="right") - 1
            available = positions >= 0
            frame.loc[np.asarray(row_indexes)[available], output_column] = (
                cumulative_means[positions[available]]
            )

    if population_mapping is not None:
        frame["population_2020"] = frame["barangay_id"].map(population_mapping)
        frame["population_missing"] = frame["population_2020"].isna().astype(float)
        frame["log_population"] = np.log1p(frame["population_2020"].fillna(0))
        frame["population_density"] = np.nan
        if population_area_km2:
            frame["population_density"] = (
                frame["population_2020"]
                / frame["barangay_id"].map(population_area_km2)
            )

    history_columns = [
        *(f"incident_count_last_{window}m" for window in RISK_FEATURE_CONFIG["rolling_incident_windows"]),
        "months_since_last_incident",
        "smoothed_historical_rate",
        "city_incident_count_last_1m",
        "city_incident_count_last_3m",
        "target_month_sin",
        "target_month_cos",
    ]
    spatial_columns = [
        "neighbor_incident_count_last_3m",
        "neighbor_incident_count_last_12m",
        "neighbor_smoothed_historical_rate",
    ]
    weather_feature_columns = list(WEATHER_COLUMNS)
    climatology_columns = [
        f"target_month_climatology_{column}" for column in WEATHER_COLUMNS
    ]
    population_columns = (
        ["log_population", "population_density", "population_missing"]
        if population_mapping is not None
        else []
    )
    if feature_set == "A":
        feature_columns = (
            history_columns
            + spatial_columns
            + weather_feature_columns
            + climatology_columns
            + population_columns
        )
    elif feature_set == "B":
        feature_columns = history_columns + spatial_columns + population_columns
    else:
        feature_columns = (
            history_columns
            + spatial_columns
            + weather_feature_columns
            + population_columns
        )

    history_ready = frame[
        f"incident_count_last_{RISK_FEATURE_CONFIG['history_months']}m"
    ].notna()
    target_known = frame["target"].notna() & frame["target_month"].notna()
    result = frame.loc[history_ready & target_known].copy()
    result["target"] = result["target"].astype(int)
    result = result.drop(
        columns=["observed_positive_month"],
    )
    config = {
        "feature_set": feature_set,
        "feature_set_name": IMPROVEMENT_FEATURE_SETS[feature_set],
        "training_end": training_end,
        "training_citywide_positive_rate": training_citywide_rate,
        "smoothing_alpha_months": alpha,
        "history_months": RISK_FEATURE_CONFIG["history_months"],
        "random_state": RISK_FEATURE_CONFIG["random_state"],
        "climatology_training_end": training_end,
        "climatology_note": (
            "Calendar-month weather normals use only training target months and "
            "weather observations available by the feature month. Actual "
            "target-month weather is never used."
        ),
        "neighbor_note": (
            "Neighbor incident counts and smoothed rates use only observations "
            "available by feature month t."
        ),
        "population_mapping_used": population_mapping is not None,
        "population_matched_barangays": (
            len(population_mapping) if population_mapping is not None else 0
        ),
    }
    return result.reset_index(drop=True), feature_columns, config
