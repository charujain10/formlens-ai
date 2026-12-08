"""Regression tests for analytics numerical consistency, version/customer interpretation, and terminology."""

from __future__ import annotations

from app.agent.presentation import format_delta_block, format_rate_block
from app.agent.prompts import SYSTEM_INSTRUCTION
from app.agent.tools import build_visual_blocks, compact_for_llm, execute_tool
from app.analytics.definitions import METRIC_DEFINITIONS


def test_wr_v1_v2_numerical_consistency_across_llm_payload_and_visuals() -> None:
    """WR v2 pooled validation error (57/1812 = 3.1457%) must be 3.1% everywhere, never 3.2%."""
    vc = execute_tool("compare_form_versions", {"form_code": "WR"})
    comp = compact_for_llm(vc)
    vis = build_visual_blocks([{"name": "compare_form_versions", "args": {"form_code": "WR"}, "result": vc}])

    pve = comp["form_summary"]["pooled_validation_error"]
    # Exact unrounded values: 352/3666 = 9.6017% -> 9.6%, 57/1812 = 3.1457% -> 3.1%, delta = -6.4561 pp -> -6.5 pp
    assert pve["version_a"]["rate_display"] == "9.6%"
    assert pve["version_b"]["rate_display"] == "3.1%"
    assert pve["delta_display"] == "-6.5 pp"

    # Abandonment: 37/315 = 11.746% -> 11.7% (no double-rounding to 11.8%), 15/144 = 10.417% -> 10.4%
    aband = comp["form_summary"]["abandonment"]
    assert aband["version_a"]["rate_display"] == "11.7%"
    assert aband["version_b"]["rate_display"] == "10.4%"
    assert aband["delta_display"] == "-1.3 pp"

    # Visual cards must match the LLM display strings identically
    err_card = vis["metric_cards"][0]
    assert err_card["value"] == "-6.5 pp"
    assert "9.6%" in err_card["detail"]
    assert "3.1%" in err_card["detail"]
    assert "3.2%" not in err_card["detail"]

    aband_card = vis["metric_cards"][1]
    assert aband_card["value"] == "-1.3 pp"
    assert "11.7%" in aband_card["detail"]
    assert "10.4%" in aband_card["detail"]


def test_percentage_point_delta_computed_from_unrounded_numerators() -> None:
    """Delta must be computed from unrounded ratios before rounding once for display."""
    # a = 1044/10000 = 0.1044 (10.4%), b = 1096/10000 = 0.1096 (11.0%)
    # Rounded difference: 11.0 - 10.4 = +0.6 pp, but true unrounded delta is +0.52 pp -> +0.5 pp.
    block = {
        "version_a": {"numerator": 1044, "denominator": 10000, "rate": 0.1044},
        "version_b": {"numerator": 1096, "denominator": 10000, "rate": 0.1096},
        "delta": 0.0052,
    }
    assert format_rate_block(block["version_a"]) == "10.4%"
    assert format_rate_block(block["version_b"]) == "11.0%"
    assert format_delta_block(block) == "+0.5 pp"


def test_version_comparison_unequal_samples_periods_and_mix_confounders() -> None:
    """Version comparison must expose separate sample sizes, observation periods, and mix shifts."""
    vc = execute_tool("compare_form_versions", {"form_code": "WR"})
    fs = vc["form_summary"]
    conf = vc["confounding_checks"]

    assert fs["submissions_n_a"] != fs["submissions_n_b"]
    assert fs["submissions_n_a"] == 315
    assert fs["submissions_n_b"] == 144

    # Distinct observation periods for v1 and v2
    obs_a = conf["observation_period_a"]
    obs_b = conf["observation_period_b"]
    assert obs_a["start_date"] < obs_b["start_date"]
    assert obs_a["end_date"] < obs_b["start_date"]

    # Customer, engineer, device, and asset configuration mixes all present
    for mix_key in ("customer_id", "experience_band", "device_type", "tap_changer_type", "winding_count"):
        assert mix_key in conf["mix_version_a"]
        assert mix_key in conf["mix_version_b"]

    vis = build_visual_blocks([{"name": "compare_form_versions", "args": {"form_code": "WR"}, "result": vc}])
    # Sample sizes displayed separately in cards, chart subtitles, and table
    size_card = vis["metric_cards"][3]
    assert "315" in size_card["value"] and "144" in size_card["value"]
    assert obs_a["start_date"] in size_card["detail"] and obs_b["start_date"] in size_card["detail"]
    assert "WR v1 n =" in vis["chart"]["bars"][0]["secondary"]
    assert "WR v2 n =" in vis["chart"]["bars"][0]["secondary"]
    assert "/" in vis["table"]["rows"][0][1]


def test_customer_comparison_reports_residual_differences_transparently() -> None:
    """When asset-mix adjustment leaves a residual gap, never claim asset mix fully explains differences."""
    cc = execute_tool("compare_customers", {"form_code": "TTR", "stratify_by": "tap_changer_type"})
    conf = cc["confounding_assessment"]

    assert conf["confounding_detected"] is True
    assert conf["adjusted_abandonment_spread"] >= 0.03
    summary_low = conf["summary"].lower()
    assert "residual" in summary_low
    assert "does not fully explain" in summary_low
    assert "largely reflect transformer configuration mix rather than" not in summary_low

    vis = build_visual_blocks(
        [{"name": "compare_customers", "args": {"form_code": "TTR"}, "result": cc}]
    )
    # Cards & table clearly separate raw vs asset-mix adjusted rates
    assert "residual" in (vis["metric_cards"][0]["badge"] or "").lower()
    assert "unadjusted" in vis["metric_cards"][1]["detail"].lower()
    assert "Raw abandonment" in vis["table"]["columns"]
    assert any("Adjusted" in col for col in vis["table"]["columns"])


def test_correlation_never_described_as_proven_causation_and_terminology_precise() -> None:
    """Verify non-causal language and Field Exit Rate / skip / deferral / abandonment distinctions."""
    vc = execute_tool("compare_form_versions", {"form_code": "WR"})
    pc = execute_tool(
        "compare_time_periods",
        {
            "period_a_start": "2026-09-01",
            "period_a_end": "2026-09-30",
            "period_b_start": "2026-10-01",
            "period_b_end": "2026-10-31",
            "form_code": "WR",
        },
    )
    for res in (vc, pc):
        caveat = res["confounding_checks"]["causation_caveat"].lower()
        assert "not proven causation" in caveat
        assert "observation" in caveat
        assert "customer" in caveat and "engineer" in caveat and "asset" in caveat

    # Field Exit Rate definition clarifies last-interacted field != cause
    exit_def = METRIC_DEFINITIONS["field_exit_rate"]
    assert "last-interacted" in exit_def.name.lower()
    assert "not necessarily the cause of abandonment" in exit_def.edge_cases.lower()

    # Drop-off visual reflects last-interacted terminology
    do = execute_tool("analyze_dropoffs", {"form_code": "TTR"})
    do_vis = build_visual_blocks([{"name": "analyze_dropoffs", "args": {"form_code": "TTR"}, "result": do}])
    assert "last-interacted" in do_vis["metric_cards"][1]["label"].lower()
    assert "not necessarily" in do_vis["chart"]["subtitle"].lower()

    # System instruction enforces non-causation, no invented effort/impact, and metric distinctions
    inst_low = SYSTEM_INSTRUCTION.lower()
    assert "proven causation" in inst_low
    assert "never claim that a form revision alone caused an improvement" in inst_low
    assert "avoid causal phrasing" in inst_low
    assert "never infer customer-level v1 vs. v2 outcomes from pooled" in inst_low
    assert "not necessarily the cause of abandonment" in inst_low
    assert "do not invent implementation feasibility" in inst_low
    assert "deferred fields" in inst_low and "skipped fields" in inst_low


def test_canonical_metric_definitions_preserved_for_llm_payload() -> None:
    """get_dataset_overview compacted for LLM must retain full canonical metric definitions."""
    overview = execute_tool("get_dataset_overview", {})
    comp = compact_for_llm(overview)
    defs = comp.get("metric_definitions")
    assert isinstance(defs, dict)
    for key in ("field_exit_rate", "skip_rate", "correction_rate", "validation_error_rate"):
        assert key in defs
        for field in ("numerator", "denominator", "population", "edge_cases"):
            assert defs[key].get(field), f"Missing {field} on {key}"
    assert "not counted as corrections" in defs["correction_rate"]["edge_cases"].lower()
    assert "field_viewed" in defs["field_exit_rate"]["denominator"].lower()
    assert "deferred" in defs["skip_rate"]["edge_cases"].lower()


def test_customer_level_version_comparison_uses_customer_specific_v1_v2_evidence() -> None:
    """Customer-level WR v1 vs v2 evidence is retrievable per customer with explicit sample sizes."""
    for cid in ("CUST-A", "CUST-B", "CUST-C", "CUST-D"):
        res = execute_tool("compare_form_versions", {"form_code": "WR", "customer_id": cid})
        assert "error" not in res
        assert res["comparison_available"] is True
        fs = res["form_summary"]
        assert fs["submissions_n_a"] > 0 and fs["submissions_n_b"] > 0
        # CUST-D has small WR v2 sample size and must be flagged insufficient_data
        if cid == "CUST-D":
            assert fs["submissions_n_b"] < 30
            assert fs["insufficient_data"] is True
