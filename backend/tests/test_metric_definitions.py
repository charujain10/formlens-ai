import pytest

from app.analytics.definitions import (
    DEFAULT_FRICTION_WEIGHTS,
    METRIC_DEFINITIONS,
    MIN_SAMPLE_SIZE,
    compute_composite_friction,
    percentile_ranks,
    wilson_ci,
)


def test_metric_definitions_complete() -> None:
    expected = {
        "field_completion_time",
        "correction_rate",
        "validation_error_rate",
        "skip_rate",
        "form_abandonment_rate",
        "field_exit_rate",
        "composite_friction_score",
        "period_comparison",
    }
    assert expected.issubset(METRIC_DEFINITIONS)
    for defn in METRIC_DEFINITIONS.values():
        assert defn.min_sample_size == MIN_SAMPLE_SIZE
        assert defn.numerator and defn.denominator and defn.edge_cases


def test_wilson_ci_bounds() -> None:
    assert wilson_ci(0, 0) == (0.0, 0.0)
    lo, hi = wilson_ci(30, 100)
    assert 0.20 < lo < 0.30 < hi < 0.40
    with pytest.raises(ValueError):
        wilson_ci(101, 100)


def test_percentile_ranks_handles_ties_and_singleton() -> None:
    assert percentile_ranks([]) == []
    assert percentile_ranks([42.0]) == [0.5]
    # [10, 20, 20, 30] -> ranks 0, avg(1,2)=1.5, 1.5, 3 -> / 3
    pcts = percentile_ranks([10.0, 20.0, 20.0, 30.0])
    assert pcts == pytest.approx([0.0, 0.5, 0.5, 1.0])


def test_composite_friction_respects_min_n_and_preserves_raw_signals() -> None:
    items = [
        {
            "field_key": "high_friction",
            "field_type": "number",
            "applicable_n": 100,
            "median_duration_ms": 40_000,
            "correction_rate": 0.20,
            "validation_error_rate": 0.30,
            "skip_rate": 0.15,
            "exit_rate": 0.08,
        },
        {
            "field_key": "mid_friction",
            "field_type": "number",
            "applicable_n": 100,
            "median_duration_ms": 20_000,
            "correction_rate": 0.08,
            "validation_error_rate": 0.10,
            "skip_rate": 0.05,
            "exit_rate": 0.02,
        },
        {
            "field_key": "low_friction",
            "field_type": "number",
            "applicable_n": 100,
            "median_duration_ms": 10_000,
            "correction_rate": 0.02,
            "validation_error_rate": 0.01,
            "skip_rate": 0.00,
            "exit_rate": 0.00,
        },
        {
            "field_key": "too_small",
            "field_type": "number",
            "applicable_n": 29,
            "median_duration_ms": 90_000,
            "correction_rate": 0.50,
            "validation_error_rate": 0.50,
            "skip_rate": 0.50,
            "exit_rate": 0.50,
        },
    ]
    res = compute_composite_friction(items, min_n=30)
    assert res["is_relative"] is True
    assert res["weights"] == pytest.approx(DEFAULT_FRICTION_WEIGHTS)
    assert res["eligible_count"] == 3
    assert res["insufficient_count"] == 1
    assert res["insufficient_items"][0]["field_key"] == "too_small"
    assert res["insufficient_items"][0]["insufficient_data"] is True
    assert res["insufficient_items"][0]["friction_score"] is None

    ranked = res["ranked_items"]
    assert [r["field_key"] for r in ranked] == ["high_friction", "mid_friction", "low_friction"]
    assert ranked[0]["friction_score"] == 100.0
    assert ranked[0]["top_quartile_signals"] == 5
    assert ranked[2]["friction_score"] == 0.0
    assert ranked[0]["applicable_n"] == 100
    assert ranked[0]["validation_error_rate"] == 0.30
