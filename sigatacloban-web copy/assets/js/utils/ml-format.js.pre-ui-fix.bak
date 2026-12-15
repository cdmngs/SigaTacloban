export function splitReadinessReason(reason) {
  const value = String(reason || "").trim();
  if (!value) return [];
  const parts = value.split(";").map((part) => part.trim()).filter(Boolean);
  if (
    parts.length > 1
    && parts.every((part) => /^[^:]+:\s*.+$/.test(part))
  ) {
    return parts;
  }
  return [value];
}

export function formatDecimal(value, digits = 4) {
  if (value == null || value === "") return "—";
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : "—";
}

export function formatSignedDifference(value, digits = 4) {
  return formatDecimal(value, digits).replace(/^-/, "−");
}

export function formatMetricDifference(value, interval, digits = 4) {
  const point = formatSignedDifference(value, digits);
  if (point === "—") return "—";
  const ci = formatConfidenceInterval(interval, digits);
  return ci === "—" ? point : `${point} (${ci})`;
}

export function metricVerdict(
  model,
  baseline,
  {
    lowerIsBetter = false,
    interval = null,
    tolerance = 0.0005,
  } = {},
) {
  const modelNumber = Number(model);
  const baselineNumber = Number(baseline);
  if (
    !Number.isFinite(modelNumber)
    || !Number.isFinite(baselineNumber)
  ) {
    return "Not computable";
  }
  const difference = lowerIsBetter
    ? baselineNumber - modelNumber
    : modelNumber - baselineNumber;
  const ciIncludesZero = Array.isArray(interval)
    && interval.length >= 2
    && Number(interval[0]) <= 0
    && Number(interval[1]) >= 0;
  if (Math.abs(difference) <= tolerance || ciIncludesZero) {
    return "Comparable to baseline";
  }
  return difference > 0
    ? "Better than baseline"
    : "Worse than baseline";
}

export function featureImportanceRows(
  items,
  selectedModel,
  limit = 15,
) {
  if (!Array.isArray(items)) return [];
  return items
    .filter(
      (row) =>
        row.model === selectedModel
        && row.importance_type === "test_permutation_pr_auc",
    )
    .map((row) => ({
      feature: String(row.feature || ""),
      value: Number(row.importance_mean),
      std: Number(row.importance_std) || 0,
    }))
    .filter((row) => row.feature && Number.isFinite(row.value))
    .sort((left, right) => right.value - left.value)
    .slice(0, limit);
}

export function formatConfidenceInterval(value, digits = 4) {
  if (!Array.isArray(value) || value.length < 2) return "—";
  const lower = formatDecimal(value[0], digits);
  const upper = formatDecimal(value[1], digits);
  if (lower === "—" || upper === "—") return "—";
  return `${lower.replace("-", "−")} to ${upper.replace("-", "−")}`;
}

export function splitLimitations(value) {
  const text = String(value || "").trim();
  if (!text) return [];
  const markdownBullets = text
    .split(/\r?\n/)
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => part.replace(/^[-*]\s+/, ""));
  if (
    markdownBullets.length > 1
    && text.split(/\r?\n/).every((line) => !line.trim() || /^[-*]\s+/.test(line.trim()))
  ) {
    return markdownBullets;
  }
  const parts = text
    .split(" - ")
    .map((part) => part.trim())
    .filter(Boolean);
  return parts.length > 1 ? parts : [text];
}

export function modelVersionBaselineLabel(card) {
  if (card?.beats_baseline === true) return "Beats baseline";
  if (card?.beats_baseline === false) return "Does not beat baseline";
  return "—";
}

export function paginateRows(rows, page, pageSize) {
  const items = Array.isArray(rows) ? rows : [];
  const size = Math.max(1, Number(pageSize) || 10);
  const pages = Math.max(1, Math.ceil(items.length / size));
  const current = Math.min(Math.max(1, Number(page) || 1), pages);
  return {
    page: current,
    pages,
    pageSize: size,
    rows: items.slice((current - 1) * size, current * size),
  };
}

export function featureSetLegend(rows) {
  const descriptions = {
    A: "All Phase 3 features plus spatial neighbor features",
    B: "History and spatial, no weather or climatology",
    C: "History and spatial with current-month weather, no climatology",
  };
  const featureSets = new Set(
    (Array.isArray(rows) ? rows : [])
      .map((row) => String(row.feature_set || "").trim())
      .filter((value) => descriptions[value]),
  );
  return [...featureSets].map((featureSet) => ({
    featureSet,
    description: descriptions[featureSet],
  }));
}
