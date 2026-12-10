# SigaTacloban baseline risk index

The baseline risk index is a frequency-based summary, not a fire prediction or
the probability that a fire will occur.

## Analysis window

The endpoint uses the `years` most recent incident years, with a default of five.
The `end_year` is the latest year represented by dated incidents.  A date is
converted from the stored UTC value to `Asia/Manila` before year and hour
grouping.

## Incident weights

- Low: 0.25
- Moderate: 0.50
- High: 0.75
- Very High: 1.00

Unknown or unrecognized severity is not converted to a confirmed zero.  It is
assigned the mean severity weight of all known incidents in the analysis
window. The response returns the number of unknown-severity incidents in each
barangay.

The recency weight for an incident aged `age` years is `0.70 ^ age`, with the
newest year at age zero.

## Smoothed frequency

For each barangay:

```text
annual_weighted_count =
    sum(severity_weight * recency_weight) / years

citywide_weighted_annual_rate =
    sum(all barangay weighted incident totals)
    / (years * number_of_barangays)

smoothed_rate =
    (annual_weighted_count + 5 * citywide_weighted_annual_rate) / 6
```

The `5` is an empirical shrinkage prior.  It gives the citywide rate about five
equivalent observations and prevents one incident from causing a very large
score. Unknown barangays are excluded from this calculation.

The frequency component is the smoothed rate divided by the largest smoothed
rate among barangays, scaled to 0-100:

```text
frequency_index = smoothed_rate / max_smoothed_rate * 100
```

The severity component is the mean known severity weight for the barangay,
scaled to 0-100.  If no severity is known, the city mean is used.

The recent component is the share of weighted incidents occurring in the newest
two years:

```text
recent_index =
    recent_weighted_incidents / total_weighted_incidents * 100
```

The final index is:

```text
risk_index =
    0.60 * frequency_index
    + 0.25 * severity_index
    + 0.15 * recent_index
```

The result is clamped to 0-100 and rounded to two decimal places.  Component
values are returned so a result can be explained.  This index summarizes
historical frequency and severity; it is not a fire forecast and should not be
presented as an exact probability.
