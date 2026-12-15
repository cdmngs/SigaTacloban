import assert from "node:assert/strict";
import test from "node:test";

import {
  formatConfidenceInterval,
  formatDecimal,
  formatMetricDifference,
  formatSignedDifference,
  featureSetLegend,
  modelVersionBaselineLabel,
  paginateRows,
  featureImportanceRows,
  metricVerdict,
  splitLimitations,
  splitReadinessReason,
} from "../assets/js/utils/ml-format.js";
import { divergingBarMarkup } from "../assets/js/ui/diverging-bar.js";

test("ML formatting helpers preserve decimals, signs, CI strings and delimiters", () => {
  assert.equal(formatDecimal(0.0097, 4), "0.0097");
  assert.equal(formatSignedDifference(-0.0097, 4), "−0.0097");
  assert.equal(formatConfidenceInterval([-0.0295, 0.0126], 4), "−0.0295 to 0.0126");
  assert.equal(formatConfidenceInterval(null, 4), "—");
  assert.deepEqual(
    splitReadinessReason(
      "low: 0 of 10 rows; moderate: 0 of 10 rows; high: 0 of 10 rows",
    ),
    [
      "low: 0 of 10 rows",
      "moderate: 0 of 10 rows",
      "high: 0 of 10 rows",
    ],
  );
  assert.deepEqual(
    splitLimitations("- Small sample\n- City weather\n- Academic use"),
    ["Small sample", "City weather", "Academic use"],
  );
  assert.equal(
    modelVersionBaselineLabel({ beats_baseline: false }),
    "Does not beat baseline",
  );
  assert.deepEqual(
    paginateRows([1, 2, 3, 4, 5], 2, 2),
    { page: 2, pages: 3, pageSize: 2, rows: [3, 4] },
  );
  assert.deepEqual(
    featureSetLegend([
      { feature_set: "A" },
      { feature_set: "B" },
      { feature_set: "A" },
    ]),
    [
      {
        featureSet: "A",
        description: "All Phase 3 features plus spatial neighbor features",
      },
      {
        featureSet: "B",
        description: "History and spatial, no weather or climatology",
      },
    ],
  );
  assert.deepEqual(
    splitReadinessReason("0 of 30 non-mock rows needed"),
    ["0 of 30 non-mock rows needed"],
  );
  assert.deepEqual(
    splitLimitations("Small sample - City-level weather - Academic use only"),
    ["Small sample", "City-level weather", "Academic use only"],
  );
  assert.deepEqual(splitLimitations("Single limitation"), ["Single limitation"]);
  assert.equal(
    formatMetricDifference(-0.0097, [-0.0295, 0.0126], 4),
    "−0.0097 (−0.0295 to 0.0126)",
  );
  assert.equal(formatMetricDifference(-0.0097, null, 4), "−0.0097");
  assert.equal(
    metricVerdict(0.05, 0.05, { interval: [-0.01, 0.01] }),
    "Comparable to baseline",
  );
  assert.equal(
    metricVerdict(0.021, 0.0307, { interval: [-0.0295, 0.0126] }),
    "Comparable to baseline",
  );
  assert.equal(
    metricVerdict(0.008, 0.00946, { lowerIsBetter: true }),
    "Better than baseline",
  );
  assert.deepEqual(
    featureImportanceRows(
      [
        {
          model: "random_forest",
          importance_type: "test_permutation_pr_auc",
          feature: "smoothed_historical_rate",
          importance_mean: 0.006196,
          importance_std: 0.001588,
        },
        {
          model: "random_forest",
          importance_type: "coefficient",
          feature: "ignored",
          importance_mean: 1,
        },
      ],
      "random_forest",
      15,
    ),
    [
      {
        feature: "smoothed_historical_rate",
        value: 0.006196,
        std: 0.001588,
      },
    ],
  );
  assert.match(
    divergingBarMarkup(0.006, 0.006, { ariaLabel: "positive" }),
    /left:50%;width:50%/,
  );
  assert.match(
    divergingBarMarkup(-0.006, 0.006, { ariaLabel: "negative" }),
    /right:50%;width:50%/,
  );
});
