"""Explicit metric definitions, confidence intervals, and composite friction math.

All analytics functions in later stages must reference these definitions so
every number returned to the conversational agent carries an explicit numerator,
denominator, sample size, date window, and edge-case semantics.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median
from typing import Any, Mapping, Sequence

MIN_SAMPLE_SIZE = 30
DEFAULT_Z_95 = 1.959963984540054

DEFAULT_FRICTION_WEIGHTS: dict[str, float] = {
    "time_index": 0.20,
    "correction_rate": 0.20,
    "validation_error_rate": 0.20,
    "skip_rate": 0.20,
    "abandonment_rate": 0.20,
}


@dataclass(frozen=True)
class MetricDefinition:
    name: str
    numerator: str
    denominator: str
    unit: str
    population: str
    time_attribution: str
    min_sample_size: int
    edge_cases: str


METRIC_DEFINITIONS: dict[str, MetricDefinition] = {
    "field_completion_time": MetricDefinition(
        name="Field Completion Time",
        numerator="Elapsed ms from first field_started to field_completed (duration_ms)",
        denominator="Applicable field instances with a field_completed event",
        unit="milliseconds (reported as seconds/minutes alongside median, mean, p90)",
        population="Completed applicable field instances (hidden and undetermined excluded)",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Includes validation-error recovery before first valid commit; excludes post-completion corrections; may include physical test wait time (e.g. 10-min IR).",
    ),
    "correction_rate": MetricDefinition(
        name="Correction Rate",
        numerator="Applicable field instances with >= 1 field_corrected event",
        denominator="Applicable field instances with a field_completed event",
        unit="proportion (0..1) + 95% Wilson CI",
        population="Completed applicable field instances",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Pre-commit validation-error fixes are NOT counted as corrections. Rate numerator counts completed field instances with >= 1 correction, whereas total_corrections counts individual field_corrected events (which can exceed the instance numerator when a single field is corrected multiple times).",
    ),
    "validation_error_rate": MetricDefinition(
        name="Validation Error Rate",
        numerator="Applicable field instances with >= 1 validation_error event",
        denominator="Applicable field instances with >= 1 field_started event (attempted)",
        unit="proportion (0..1) + 95% Wilson CI",
        population="Attempted applicable field instances",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Reflects form data-entry rules only, never transformer electrical acceptance criteria. Rate numerator counts attempted field instances with >= 1 validation_error event, whereas total_errors and error_code_breakdown count individual validation_error events (which can exceed the instance numerator when a single attempt triggers multiple errors).",
    ),
    "skip_rate": MetricDefinition(
        name="Skip Rate",
        numerator="Applicable field instances whose final state is skipped (field_skipped with no subsequent field_completed)",
        denominator="Applicable field instances with a field_viewed event (reached)",
        unit="proportion (0..1) + 95% Wilson CI",
        population="Reached applicable field instances",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Distinct from deferred fields (skipped then completed later, NOT counted as final skipped) and from incomplete/abandoned sessions (unreached fields after abandonment are excluded from the denominator).",
    ),
    "form_abandonment_rate": MetricDefinition(
        name="Form Abandonment Rate",
        numerator="Submissions ending in form_abandoned",
        denominator="Submissions with form_started in the window",
        unit="proportion (0..1) + 95% Wilson CI",
        population="All started submissions matching filters",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Every started submission ends in exactly one terminal state: submitted (complete) or abandoned (incomplete). Distinct from field-level skips and deferrals.",
    ),
    "field_exit_rate": MetricDefinition(
        name="Field Exit Rate (Last-Interacted Field)",
        numerator="Abandoned submissions whose last field-interaction event (excluding field_viewed) occurred on field F",
        denominator="Applicable field instances of field F with a field_viewed event",
        unit="proportion (0..1) + 95% Wilson CI",
        population="Reached applicable field instances of field F",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Identifies the last-interacted field in an abandoned submission, NOT necessarily the cause of abandonment. Normalises exit counts by field exposure; pair with abandonment share to distinguish concentration from exposure-adjusted rate.",
    ),
    "composite_friction_score": MetricDefinition(
        name="Composite Friction Score",
        numerator="Weighted sum of within-set percentile ranks (0..1) across 5 normalised signals, scaled 0..100",
        denominator="Eligible groups in comparison set meeting min_sample_size (default 30)",
        unit="relative score (0..100), always accompanied by all 5 raw signals and sample sizes",
        population="Groups with applicable_n >= min_sample_size",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Strictly relative within the compared set — never a universal good/bad threshold. Groups below min_sample_size are flagged insufficient_data=True and excluded from ranking.",
    ),
    "period_comparison": MetricDefinition(
        name="Period-over-Period Comparison",
        numerator="metric(current_window) - metric(previous_window)",
        denominator="Both windows evaluated independently using [start, end) UTC bounds",
        unit="absolute delta + both sample sizes and 95% Wilson CIs",
        population="Submissions started in each respective UTC window",
        time_attribution="Attributed to UTC timestamp of submission started_at",
        min_sample_size=MIN_SAMPLE_SIZE,
        edge_cases="Must report any form_version changes or asset-configuration mix shifts between periods so correlation is not presented as proven causation.",
    ),
}


def wilson_ci(successes: int, total: int, z: float = DEFAULT_Z_95) -> tuple[float, float]:
    """Return the 95% Wilson score confidence interval (lower, upper) in [0.0, 1.0]."""
    if total <= 0:
        return (0.0, 0.0)
    if successes < 0 or successes > total:
        raise ValueError(f"successes ({successes}) must be within [0, {total}]")

    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half_width = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return (max(0.0, center - half_width), min(1.0, center + half_width))


def percentile_ranks(values: Sequence[float]) -> list[float]:
    """Compute average-rank percentiles scaled to [0.0, 1.0] (ties share average rank)."""
    n = len(values)
    if n == 0:
        return []
    if n == 1:
        return [0.5]

    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        while j < n and indexed[j][1] == indexed[i][1]:
            j += 1
        # Average 0-based rank across indices i .. j-1
        avg_rank = (i + j - 1) / 2.0
        pct = avg_rank / (n - 1)
        for k in range(i, j):
            ranks[indexed[k][0]] = pct
        i = j
    return ranks


def _validate_weights(weights: Mapping[str, float] | None) -> dict[str, float]:
    w = dict(DEFAULT_FRICTION_WEIGHTS if weights is None else weights)
    expected = set(DEFAULT_FRICTION_WEIGHTS)
    if set(w) != expected:
        raise ValueError(f"Weights must contain exact keys {sorted(expected)}, got {sorted(w)}")
    if any(v < 0 for v in w.values()):
        raise ValueError("Friction weights must be non-negative")
    total = sum(w.values())
    if total <= 0:
        raise ValueError("Friction weights must sum to > 0")
    return {k: v / total for k, v in w.items()}


def compute_composite_friction(
    items: Sequence[Mapping[str, Any]],
    *,
    weights: Mapping[str, float] | None = None,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Compute transparent, relative composite friction scores for fields or forms.

    Each input item must contain:
      - ``applicable_n`` (int): sample size for eligibility (`>= min_n`)
      - ``median_duration_ms`` (float | None): raw median time (or ``duration_per_field_ms`` for forms)
      - ``correction_rate`` (float)
      - ``validation_error_rate`` (float)
      - ``skip_rate`` (float)
      - ``exit_rate`` or ``abandonment_rate`` (float)
      - optional ``field_type`` (str): when present, normalises completion time against
        the median of eligible items sharing the same ``field_type``.
    """
    norm_weights = _validate_weights(weights)
    eligible: list[dict[str, Any]] = []
    insufficient: list[dict[str, Any]] = []

    for raw in items:
        row = dict(raw)
        n = int(row.get("applicable_n", 0))
        if n < min_n:
            row["insufficient_data"] = True
            row["friction_score"] = None
            row["rank"] = None
            row["top_quartile_signals"] = None
            row["signal_percentiles"] = None
            insufficient.append(row)
        else:
            row["insufficient_data"] = False
            eligible.append(row)

    if not eligible:
        return {
            "is_relative": True,
            "note": "Composite friction is relative to the eligible comparison set; no absolute good/bad threshold is applied.",
            "min_sample_size": min_n,
            "weights": norm_weights,
            "eligible_count": 0,
            "insufficient_count": len(insufficient),
            "ranked_items": [],
            "insufficient_items": insufficient,
        }

    # Compute time_index (normalised within field_type when present, else overall median)
    by_type: dict[str, list[float]] = {}
    all_times: list[float] = []
    for row in eligible:
        t = row.get("median_duration_ms")
        if t is not None and float(t) > 0:
            ft = row.get("field_type")
            if ft:
                by_type.setdefault(str(ft), []).append(float(t))
            all_times.append(float(t))

    type_medians = {ft: median(vals) for ft, vals in by_type.items() if vals}
    global_median = median(all_times) if all_times else 1.0

    time_indices: list[float] = []
    corr_vals: list[float] = []
    err_vals: list[float] = []
    skip_vals: list[float] = []
    aband_vals: list[float] = []

    for row in eligible:
        t = row.get("median_duration_ms")
        ft = row.get("field_type")
        denom = type_medians.get(str(ft), global_median) if ft else global_median
        time_idx = (float(t) / denom) if (t is not None and denom > 0) else 1.0
        row["time_index"] = round(time_idx, 4)

        aband = float(row.get("abandonment_rate", row.get("exit_rate", 0.0)))
        time_indices.append(time_idx)
        corr_vals.append(float(row["correction_rate"]))
        err_vals.append(float(row["validation_error_rate"]))
        skip_vals.append(float(row["skip_rate"]))
        aband_vals.append(aband)

    pct_map = {
        "time_index": percentile_ranks(time_indices),
        "correction_rate": percentile_ranks(corr_vals),
        "validation_error_rate": percentile_ranks(err_vals),
        "skip_rate": percentile_ranks(skip_vals),
        "abandonment_rate": percentile_ranks(aband_vals),
    }

    for idx, row in enumerate(eligible):
        sig_pcts = {sig: round(pct_map[sig][idx], 4) for sig in DEFAULT_FRICTION_WEIGHTS}
        score = sum(norm_weights[sig] * pct_map[sig][idx] for sig in DEFAULT_FRICTION_WEIGHTS) * 100.0
        top_q = sum(1 for pct in sig_pcts.values() if pct >= 0.75)
        row["signal_percentiles"] = sig_pcts
        row["top_quartile_signals"] = top_q
        row["friction_score"] = round(score, 2)

    eligible.sort(key=lambda r: (-float(r["friction_score"]), -int(r["applicable_n"])))
    for rank, row in enumerate(eligible, start=1):
        row["rank"] = rank

    return {
        "is_relative": True,
        "note": "Composite friction is relative to the eligible comparison set; no absolute good/bad threshold is applied.",
        "min_sample_size": min_n,
        "weights": norm_weights,
        "eligible_count": len(eligible),
        "insufficient_count": len(insufficient),
        "ranked_items": eligible,
        "insufficient_items": insufficient,
    }
