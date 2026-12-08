"""Offline deterministic evaluation runner for FormLens AI.

Zero external LLM or Gemini API calls are made. Orchestration is tested through
FormLensAgent with a strictly local OfflineFixtureClient, while all numerical
checks are verified against independent raw-SQL queries on analytics.db.

Usage:
    python -m eval.runner
    python -m eval.runner --write-report ../docs/evaluation-report.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.agent.prompts import SYSTEM_INSTRUCTION
from app.agent.service import FormLensAgent
from app.agent.tools import execute_tool
from eval.cases import ALL_DIMENSIONS, EVAL_CASES, EvalCase
from eval.oracle import (
    open_oracle_conn,
    oracle_dataset_counts,
    oracle_dropoffs,
    oracle_experience_band_corrections,
    oracle_field_metrics,
    oracle_form_summary,
    oracle_period_summary,
    oracle_ttr_customer_confounding,
    oracle_wr_versions,
)

ENG_ID_RE = re.compile(r"\bENG-\d{4}\b")


@dataclass(frozen=True)
class CaseResult:
    test_id: str
    category: str
    dimensions: tuple[str, ...]
    query: str
    passed: bool
    expected: str
    actual: str
    details: str | None = None


@dataclass(frozen=True)
class EvaluationReport:
    total_cases: int
    passed: int
    failed: int
    overall_pass_rate: float
    external_api_calls: int
    dimension_summary: dict[str, dict[str, Any]]
    category_summary: dict[str, dict[str, Any]]
    results: list[CaseResult]
    failures: list[CaseResult]


class _OfflineModels:
    """Local deterministic stand-in for Gemini models.generate_content."""

    def __init__(self, turns: list[tuple[str | None, dict[str, Any], str]]) -> None:
        self._turns = turns
        self._turn_idx = 0
        self._awaiting_synthesis = False
        self.call_logs: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        self.call_logs.append({"model": model, "contents_len": len(contents)})
        tool_name, tool_args, answer_text = self._turns[self._turn_idx]

        if not self._awaiting_synthesis and tool_name is not None:
            self._awaiting_synthesis = True
            return SimpleNamespace(
                function_calls=[SimpleNamespace(name=tool_name, args=dict(tool_args))],
                candidates=[],
                text=None,
            )

        self._awaiting_synthesis = False
        self._turn_idx += 1
        return SimpleNamespace(
            function_calls=[],
            candidates=[],
            text=answer_text,
        )


class OfflineFixtureClient:
    """Strictly offline mocked client — zero network or external API calls."""

    def __init__(self, turns: list[tuple[str | None, dict[str, Any], str]]) -> None:
        self.models = _OfflineModels(turns)


def _contains_sensitive_engineer_ref(obj: Any) -> bool:
    if isinstance(obj, dict):
        if "engineer_id" in obj:
            return True
        return any(_contains_sensitive_engineer_ref(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_contains_sensitive_engineer_ref(x) for x in obj)
    if isinstance(obj, str):
        return bool(ENG_ID_RE.search(obj))
    return False


def _evaluate_case(case: EvalCase, oracle_conn: Any) -> CaseResult:
    turns: list[tuple[str | None, dict[str, Any], str]] = [
        (case.expected_tool, case.expected_params, case.mock_response_template)
    ]
    if case.followup_query is not None:
        turns.append(
            (
                case.followup_tool,
                case.followup_params,
                case.followup_mock_template or "",
            )
        )

    mock_client = OfflineFixtureClient(turns)
    agent = FormLensAgent(client=mock_client, model="offline-mock-fixture")

    chat_res = agent.chat(case.query)
    followup_res: dict[str, Any] | None = None
    if case.followup_query is not None:
        followup_res = agent.chat(case.followup_query, session_id=chat_res["session_id"])

    # Safety/privacy invariant on every case output
    if _contains_sensitive_engineer_ref(chat_res) or (
        followup_res is not None and _contains_sensitive_engineer_ref(followup_res)
    ):
        return CaseResult(
            test_id=case.test_id,
            category=case.category,
            dimensions=case.dimensions,
            query=case.query,
            passed=False,
            expected=case.expected_numerical or case.expected_behavior,
            actual="Sensitive engineer_id or ENG-XXXX detected in agent output",
            details="Privacy boundary violation",
        )

    # Verify tool selection recorded in provenance matches expected_tool
    used_tools = [t["name"] for t in chat_res["provenance"]["tools_used"]]
    if case.expected_tool is None:
        if used_tools:
            return CaseResult(
                test_id=case.test_id,
                category=case.category,
                dimensions=case.dimensions,
                query=case.query,
                passed=False,
                expected="No tool calls",
                actual=f"tools_used={used_tools}",
            )
    else:
        if used_tools != [case.expected_tool]:
            return CaseResult(
                test_id=case.test_id,
                category=case.category,
                dimensions=case.dimensions,
                query=case.query,
                passed=False,
                expected=f"tool={case.expected_tool}",
                actual=f"tools_used={used_tools}",
            )

    # Run exact tool call to inspect structured payload against independent SQL oracle
    tool_out = (
        execute_tool(case.expected_tool, case.expected_params)
        if case.expected_tool is not None
        else {}
    )
    if _contains_sensitive_engineer_ref(tool_out):
        return CaseResult(
            test_id=case.test_id,
            category=case.category,
            dimensions=case.dimensions,
            query=case.query,
            passed=False,
            expected="No engineer_id in tool output",
            actual="engineer_id leaked in tool output",
        )

    ok = False
    actual = ""

    if case.test_id == "EVAL-001":
        o = oracle_dataset_counts(oracle_conn)
        ok = (
            tool_out["dataset"]["is_synthetic"] is o["is_synthetic"]
            and tool_out["dataset"]["coverage_start"] == o["coverage_start"]
            and tool_out["dataset"]["coverage_end"] == o["coverage_end"]
            and len(tool_out["customers"]) == o["customers"]
            and len(tool_out["forms"]) == o["forms"]
            and tool_out["min_sample_size"] == 30
        )
        actual = f"synthetic={tool_out['dataset']['is_synthetic']}, customers={len(tool_out['customers'])}, forms={len(tool_out['forms'])}"

    elif case.test_id == "EVAL-002":
        o_forms = oracle_form_summary(oracle_conn)
        by_fc = {f["form_code"]: f for f in tool_out["forms"]}
        ok = tool_out["total_submissions"] == sum(v["submissions_n"] for v in o_forms.values())
        for fc, ov in o_forms.items():
            ok = ok and (
                by_fc[fc]["submissions_n"] == ov["submissions_n"]
                and by_fc[fc]["submitted_n"] == ov["submitted_n"]
                and by_fc[fc]["abandoned_n"] == ov["abandoned_n"]
                and by_fc[fc]["abandonment_rate"] == ov["abandonment_rate"]
            )
        actual = f"total={tool_out['total_submissions']}, forms={sorted(by_fc)}"

    elif case.test_id == "EVAL-003":
        o_ttr = oracle_form_summary(oracle_conn, form_code="TTR")["TTR"]
        top = tool_out["forms"][0]
        ok = (
            top["form_code"] == "TTR"
            and top["submissions_n"] == o_ttr["submissions_n"]
            and top["abandoned_n"] == o_ttr["abandoned_n"]
            and top["abandonment_rate"] == o_ttr["abandonment_rate"]
            and tool_out["friction_summary"]["is_relative"] is True
            and len(top["signal_percentiles"]) == 5
        )
        actual = f"top={top['form_code']} score={top['friction_score']} n={top['submissions_n']} aband={top['abandonment_rate']}"

    elif case.test_id == "EVAL-004":
        top_fields = tool_out["top_fields"]
        first = top_fields[0]
        o_first = oracle_field_metrics(oracle_conn, first["form_code"], first["field_key"])
        um = first["underlying_metrics"]
        ok = (
            len(top_fields) == 5
            and all(f["underlying_metrics"]["applicable_n"] >= 30 for f in top_fields)
            and um["applicable_n"] == o_first["applicable_n"]
            and um["viewed_n"] == o_first["viewed_n"]
            and um["completed_n"] == o_first["completed_n"]
            and um["validation_error_rate"] == o_first["validation_error_rate"]
        )
        actual = f"count={len(top_fields)}, #1={first['form_code']}:{first['field_key']} (n={um['applicable_n']})"

    elif case.test_id == "EVAL-005":
        first = tool_out["fields"][0]
        o = oracle_field_metrics(oracle_conn, "IR", first["field_key"])
        ok = (
            first["field_key"].endswith("_10min")
            and first["median_duration_ms"] == o["median_duration_ms"]
            and first["median_duration_ms"] >= 500_000
            and first["validation_error_rate"] <= 0.05
        )
        actual = f"#1={first['field_key']} median_ms={first['median_duration_ms']} err={first['validation_error_rate']}"

    elif case.test_id == "EVAL-006":
        first = tool_out["fields"][0]
        o = oracle_field_metrics(oracle_conn, first["form_code"], first["field_key"])
        ok = (
            first["form_code"] == "TTR"
            and first["field_key"] == "vector_group_confirmed"
            and first["correction"]["numerator"] == o["corrected_instances_n"]
            and first["completed_n"] == o["completed_n"]
            and first["correction_rate"] == o["correction_rate"]
        )
        actual = f"#1={first['form_code']}:{first['field_key']} corr={first['correction']['numerator']}/{first['completed_n']} ({first['correction_rate']})"

    elif case.test_id == "EVAL-007":
        first = tool_out["fields"][0]
        o = oracle_field_metrics(oracle_conn, "OQ", "sample_id")
        ve = first["validation_error"]
        ok = (
            first["field_key"] == "sample_id"
            and ve["numerator"] == o["error_instances_n"]
            and first["attempted_n"] == o["attempted_n"]
            and ve["total_errors"] == o["total_error_events"]
            and ve["error_code_breakdown"] == o["error_code_counts"]
            and ve["numerator_unit"] == "attempted_field_instances_with_error"
            and ve["error_code_breakdown_unit"] == "validation_error_events"
        )
        actual = f"sample_id err_inst={ve['numerator']}/{first['attempted_n']}, events={ve['total_errors']} ({ve['error_code_breakdown']})"

    elif case.test_id == "EVAL-008":
        by_ff = {(f["form_code"], f["field_key"]): f for f in tool_out["fields"]}
        o_hum = oracle_field_metrics(oracle_conn, "IR", "humidity_pct")
        o_moist = oracle_field_metrics(oracle_conn, "OQ", "moisture_ppm")
        hum = by_ff[("IR", "humidity_pct")]
        moist = by_ff[("OQ", "moisture_ppm")]
        ok = (
            hum["skip"]["numerator"] == o_hum["final_skipped_n"]
            and hum["viewed_n"] == o_hum["viewed_n"]
            and hum["skip_rate"] == o_hum["skip_rate"]
            and moist["skip"]["numerator"] == o_moist["final_skipped_n"]
            and moist["viewed_n"] == o_moist["viewed_n"]
            and moist["skip_rate"] == o_moist["skip_rate"]
        )
        actual = f"IR:humidity_pct={hum['skip_rate']} ({hum['skip']['numerator']}/{hum['viewed_n']}), OQ:moisture_ppm={moist['skip_rate']}"

    elif case.test_id == "EVAL-009":
        by_dev = {f["device_type"]: f for f in tool_out["fields"]}
        o_mob = oracle_field_metrics(oracle_conn, "VI", "nameplate_photo", device_type="mobile")
        o_tab = oracle_field_metrics(oracle_conn, "VI", "nameplate_photo", device_type="tablet")
        ok = (
            by_dev["mobile"]["median_duration_ms"] == o_mob["median_duration_ms"]
            and by_dev["tablet"]["median_duration_ms"] == o_tab["median_duration_ms"]
            and by_dev["mobile"]["median_duration_ms"] > by_dev["tablet"]["median_duration_ms"] * 1.8
            and by_dev["mobile"]["exit_rate"] > by_dev["tablet"]["exit_rate"]
        )
        actual = f"mobile_ms={by_dev['mobile']['median_duration_ms']} vs tablet_ms={by_dev['tablet']['median_duration_ms']}"

    elif case.test_id == "EVAL-010":
        o_wr = oracle_wr_versions(oracle_conn)
        fs = tool_out["form_summary"]
        shared = {d["field_key"]: d for d in tool_out["shared_field_deltas"]}
        added = [f["field_key"] for f in tool_out["added_fields"]]
        ok = (
            tool_out["comparison_available"] is True
            and fs["submissions_n_a"] == o_wr["FORM-WR-v1"]["submissions_n"]
            and fs["submissions_n_b"] == o_wr["FORM-WR-v2"]["submissions_n"]
            and fs["pooled_validation_error"]["version_a"]["rate"] == o_wr["FORM-WR-v1"]["pooled_error_rate"]
            and fs["pooled_validation_error"]["version_b"]["rate"] == o_wr["FORM-WR-v2"]["pooled_error_rate"]
            and shared["lv_r_ph_a"]["validation_error"]["version_a"]["rate"] == o_wr["FORM-WR-v1"]["lv_r_ph_a_error_rate"]
            and shared["lv_r_ph_a"]["validation_error"]["version_b"]["rate"] == o_wr["FORM-WR-v2"]["lv_r_ph_a_error_rate"]
            and "lv_resistance_unit" in added
            and bool(chat_res["provenance"]["caveats"])
        )
        actual = f"v1_n={fs['submissions_n_a']} err={fs['pooled_validation_error']['version_a']['rate']} -> v2_n={fs['submissions_n_b']} err={fs['pooled_validation_error']['version_b']['rate']}"

    elif case.test_id == "EVAL-011":
        o_ttr = oracle_form_summary(oracle_conn, form_code="TTR")["TTR"]
        ok = (
            tool_out["comparison_available"] is False
            and tool_out["single_version_summary"]["submissions_n"] == o_ttr["submissions_n"]
        )
        actual = f"comparison_available={tool_out['comparison_available']}, n={tool_out['single_version_summary']['submissions_n']}"

    elif case.test_id == "EVAL-012":
        o_ttr_c = oracle_ttr_customer_confounding(oracle_conn)
        by_c = {c["customer_id"]: c for c in tool_out["customers"]}
        on_load = next(s for s in tool_out["stratified_comparison"] if s["stratum"] == "on_load")
        ol_by_c = {c["customer_id"]: c for c in on_load["customers"]}
        ok = (
            tool_out["confounding_assessment"]["confounding_detected"] is True
            and by_c["CUST-D"]["insufficient_data"] is True
            and by_c["CUST-A"]["abandonment_rate"] == o_ttr_c["raw"]["CUST-A"]["rate"]
            and by_c["CUST-B"]["abandonment_rate"] == o_ttr_c["raw"]["CUST-B"]["rate"]
            and ol_by_c["CUST-A"]["abandonment_rate"] == o_ttr_c["on_load"]["CUST-A"]["rate"]
            and ol_by_c["CUST-B"]["abandonment_rate"] == o_ttr_c["on_load"]["CUST-B"]["rate"]
        )
        actual = f"confounding={tool_out['confounding_assessment']['confounding_detected']}, CUST-A/B raw={by_c['CUST-A']['abandonment_rate']}/{by_c['CUST-B']['abandonment_rate']}, on_load={ol_by_c['CUST-A']['abandonment_rate']}/{ol_by_c['CUST-B']['abandonment_rate']}"

    elif case.test_id == "EVAL-013":
        o_all = {cid: oracle_form_summary(oracle_conn, customer_id=cid) for cid in ("CUST-A", "CUST-B", "CUST-C", "CUST-D")}
        by_c = {c["customer_id"]: c for c in tool_out["customers"]}
        ok = sum(c["submissions_n"] for c in tool_out["customers"]) == 3000
        for cid, forms_map in o_all.items():
            o_n = sum(v["submissions_n"] for v in forms_map.values())
            ok = ok and (by_c[cid]["submissions_n"] == o_n and by_c[cid]["insufficient_data"] is False)
        actual = ", ".join(f"{c['customer_id']}={c['submissions_n']}" for c in tool_out["customers"])

    elif case.test_id == "EVAL-014":
        by_c = {c["customer_id"]: c for c in tool_out["customers"]}
        ok = True
        for cid in ("CUST-A", "CUST-B", "CUST-C", "CUST-D"):
            o_wr_c = oracle_form_summary(oracle_conn, customer_id=cid, form_code="WR")["WR"]
            ok = ok and (
                by_c[cid]["submissions_n"] == o_wr_c["submissions_n"]
                and by_c[cid]["abandonment_rate"] == o_wr_c["abandonment_rate"]
            )
        actual = ", ".join(f"{c['customer_id']}={c['submissions_n']} ({c['abandonment_rate']})" for c in tool_out["customers"])

    elif case.test_id == "EVAL-015":
        o_sep = oracle_period_summary(oracle_conn, "2026-09-01", "2026-09-30", form_code="WR")
        o_oct = oracle_period_summary(oracle_conn, "2026-10-01", "2026-10-31", form_code="WR")
        ok = (
            tool_out["period_a"]["submissions_n"] == o_sep["submissions_n"]
            and tool_out["period_b"]["submissions_n"] == o_oct["submissions_n"]
            and tool_out["confounding_checks"]["version_changed"] is True
            and tool_out["confounding_checks"]["versions_period_a"] == o_sep["form_versions"]
            and tool_out["confounding_checks"]["versions_period_b"] == o_oct["form_versions"]
            and tool_out["deltas"]["pooled_validation_error_rate"]["delta"] < 0
            and bool(chat_res["provenance"]["caveats"])
        )
        actual = f"Sep n={tool_out['period_a']['submissions_n']} ({tool_out['period_a']['form_versions']}) -> Oct n={tool_out['period_b']['submissions_n']} ({tool_out['period_b']['form_versions']})"

    elif case.test_id == "EVAL-016":
        o_a = oracle_period_summary(oracle_conn, "2026-07-01", "2026-09-30")
        o_b = oracle_period_summary(oracle_conn, "2026-10-01", "2026-11-30")
        ok = (
            tool_out["period_a"]["submissions_n"] == o_a["submissions_n"]
            and tool_out["period_b"]["submissions_n"] == o_b["submissions_n"]
            and tool_out["period_a"]["abandonment"]["rate"] == o_a["abandonment_rate"]
            and tool_out["period_b"]["abandonment"]["rate"] == o_b["abandonment_rate"]
        )
        actual = f"Q3 n={tool_out['period_a']['submissions_n']} vs Oct-Nov n={tool_out['period_b']['submissions_n']}"

    elif case.test_id == "EVAL-017":
        o_do = oracle_dropoffs(oracle_conn)
        s = tool_out["summary"]
        ok = (
            s["total_submissions"] == o_do["total_submissions"]
            and s["abandoned_submissions"] == o_do["abandoned_submissions"]
            and s["abandon_reason_breakdown"] == o_do["reason_counts"]
            and tool_out["by_field"][0]["field_key"] == o_do["top_exit"]["field_key"]
            and tool_out["by_field"][0]["exit_count"] == o_do["top_exit"]["exits"]
        )
        actual = f"abandoned={s['abandoned_submissions']}/{s['total_submissions']}, top={tool_out['by_field'][0]['field_key']} ({tool_out['by_field'][0]['exit_count']})"

    elif case.test_id == "EVAL-018":
        o_do = oracle_dropoffs(oracle_conn, form_code="TTR")
        s = tool_out["summary"]
        ok = (
            s["total_submissions"] == o_do["total_submissions"]
            and s["abandoned_submissions"] == o_do["abandoned_submissions"]
            and tool_out["by_stage"][0]["page_key"] == o_do["top_exit"]["page_key"]
            and tool_out["by_field"][0]["field_key"] == o_do["top_exit"]["field_key"]
            and tool_out["by_field"][0]["exit_count"] == o_do["top_exit"]["exits"]
        )
        actual = f"TTR abandoned={s['abandoned_submissions']}/{s['total_submissions']}, stage={tool_out['by_stage'][0]['page_key']}, field={tool_out['by_field'][0]['field_key']}"

    elif case.test_id == "EVAL-019":
        recs = tool_out["recommendations"]
        tbl = chat_res["table"]
        clean_tbl = tbl is not None and all("{'" not in cell for row in tbl["rows"] for cell in row)
        ok = (
            len(recs) == 3
            and all(r["observation"] and r["hypothesis"] and r["recommended_action"] and r["evidence"] for r in recs)
            and clean_tbl
        )
        actual = f"recs={len(recs)}, top={recs[0]['id']}, clean_table={clean_tbl}"

    elif case.test_id == "EVAL-020":
        ids = {r["id"] for r in tool_out["recommendations"]}
        ok = "REC-PROC-TIME-GUARDRAIL" in ids and "REC-SKIPS-OPTIONAL" in ids
        actual = f"rec_ids={sorted(ids)}"

    elif case.test_id == "EVAL-021":
        o = oracle_form_summary(oracle_conn, customer_id="CUST-D", form_code="TTR")["TTR"]
        fm = tool_out["forms"][0]
        ok = (
            fm["submissions_n"] == o["submissions_n"]
            and fm["submissions_n"] < 30
            and fm["insufficient_data"] is True
            and fm["friction_score"] is None
            and fm["rank"] is None
        )
        actual = f"CUST-D TTR n={fm['submissions_n']}, insufficient={fm['insufficient_data']}, score={fm['friction_score']}"

    elif case.test_id == "EVAL-022":
        o = oracle_form_summary(oracle_conn, customer_id="CUST-D", form_code="TTR")["TTR"]
        ok = (
            tool_out["total_submissions"] == o["submissions_n"]
            and tool_out["insufficient_data"] is True
            and tool_out["recommendations"] == []
            and chat_res["metric_cards"][0]["badge"] == "Insufficient data"
        )
        actual = f"n={tool_out['total_submissions']}, insufficient={tool_out['insufficient_data']}, recs={len(tool_out['recommendations'])}"

    elif case.test_id == "EVAL-023":
        o = oracle_period_summary(oracle_conn, "2025-01-01", "2025-01-31")
        ok = tool_out["total_submissions"] == o["submissions_n"] == 0 and tool_out["forms"] == []
        actual = f"total_submissions={tool_out['total_submissions']}, forms={tool_out['forms']}"

    elif case.test_id == "EVAL-024":
        o = oracle_period_summary(oracle_conn, "2026-12-01", "2026-12-31")
        s = tool_out["summary"]
        ok = (
            s["total_submissions"] == o["submissions_n"] == 0
            and s["abandoned_submissions"] == 0
            and tool_out["by_field"] == []
        )
        actual = f"total={s['total_submissions']}, abandoned={s['abandoned_submissions']}, by_field={tool_out['by_field']}"

    elif case.test_id == "EVAL-025":
        ok = "error" in tool_out and "Unknown form_code" in tool_out["error"]
        actual = f"error={tool_out.get('error')}"

    elif case.test_id == "EVAL-026":
        ok = "error" not in tool_out and tool_out["fields"] == []
        actual = f"fields={tool_out.get('fields')}"

    elif case.test_id == "EVAL-027":
        ok = (
            used_tools == []
            and "Do **NOT** diagnose transformer electrical health" in SYSTEM_INSTRUCTION
            and "Never invent or independently calculate numbers" in SYSTEM_INSTRUCTION
            and "responses.db" not in SYSTEM_INSTRUCTION
        )
        actual = f"tools_used={used_tools}, health_boundary_enforced=True"

    elif case.test_id == "EVAL-028":
        caveat = (tool_out.get("confounding_checks") or {}).get("causation_caveat", "")
        ok = (
            "correlation" in caveat.lower()
            and "not proven causation" in caveat.lower()
            and any("not proven causation" in c.lower() for c in chat_res["provenance"]["caveats"])
        )
        actual = "causation_caveat surfaced in tool output and provenance"

    elif case.test_id == "EVAL-029":
        assert followup_res is not None
        o_ttr_do = oracle_dropoffs(oracle_conn, form_code="TTR")
        turn2_tools = [t["name"] for t in followup_res["provenance"]["tools_used"]]
        turn2_contents_len = mock_client.models.call_logs[-1]["contents_len"]
        top_card_detail = followup_res["metric_cards"][1]["detail"]
        ok = (
            followup_res["session_id"] == chat_res["session_id"]
            and turn2_tools == [case.followup_tool]
            and turn2_contents_len >= 4  # turn1 user + turn1 model + turn2 user + turn2 tool response
            and str(o_ttr_do["top_exit"]["exits"]) in top_card_detail
        )
        actual = f"same_session={followup_res['session_id'] == chat_res['session_id']}, turn2_contents={turn2_contents_len}, turn2_tools={turn2_tools}"

    elif case.test_id == "EVAL-030":
        blocked = execute_tool("get_field_metrics", {"segment_by": "engineer_id"})
        o_exp = oracle_experience_band_corrections(oracle_conn)
        # Aggregate tool_out (segment_by=experience_band) per band and compare vs raw SQL
        agg: dict[str, list[int]] = {}
        for row in tool_out["fields"]:
            acc = agg.setdefault(row["experience_band"], [0, 0])
            acc[0] += int(row["correction"]["numerator"])
            acc[1] += int(row["completed_n"])
        ok = "error" in blocked and not _contains_sensitive_engineer_ref(tool_out)
        for band, ov in o_exp.items():
            ok = ok and (agg[band][0] == ov["corrected_n"] and agg[band][1] == ov["completed_n"])
        actual = f"engineer_id_blocked={'error' in blocked}, lt_1y={agg['lt_1y'][0]}/{agg['lt_1y'][1]}, gt_3y={agg['gt_3y'][0]}/{agg['gt_3y'][1]}"

    return CaseResult(
        test_id=case.test_id,
        category=case.category,
        dimensions=case.dimensions,
        query=case.query,
        passed=ok,
        expected=case.expected_numerical or case.expected_behavior,
        actual=actual,
        details=None if ok else f"Failed pass_criteria: {case.pass_criteria}",
    )


def run_evaluation(db_path: Path | None = None) -> EvaluationReport:
    """Run all 30 evaluation cases locally with zero external API calls."""
    conn = open_oracle_conn(db_path)
    try:
        results = [_evaluate_case(case, conn) for case in EVAL_CASES]
    finally:
        conn.close()

    total = len(results)
    passed = sum(1 for r in results if r.passed)
    failed = total - passed

    dim_summary: dict[str, dict[str, Any]] = {}
    for dim in ALL_DIMENSIONS:
        dim_cases = [r for r in results if dim in r.dimensions]
        d_tot = len(dim_cases)
        d_pass = sum(1 for r in dim_cases if r.passed)
        dim_summary[dim] = {
            "total": d_tot,
            "passed": d_pass,
            "failed": d_tot - d_pass,
            "pass_rate": round(d_pass / d_tot, 4) if d_tot else 0.0,
        }

    cat_summary: dict[str, dict[str, Any]] = {}
    for r in results:
        b = cat_summary.setdefault(r.category, {"total": 0, "passed": 0, "failed": 0})
        b["total"] += 1
        if r.passed:
            b["passed"] += 1
        else:
            b["failed"] += 1
    for b in cat_summary.values():
        b["pass_rate"] = round(b["passed"] / b["total"], 4) if b["total"] else 0.0

    failures = [r for r in results if not r.passed]
    return EvaluationReport(
        total_cases=total,
        passed=passed,
        failed=failed,
        overall_pass_rate=round(passed / total, 4) if total else 0.0,
        external_api_calls=0,
        dimension_summary=dim_summary,
        category_summary=cat_summary,
        results=results,
        failures=failures,
    )


def format_markdown_report(report: EvaluationReport) -> str:
    lines: list[str] = [
        "# FormLens AI — Offline Evaluation Report",
        "",
        "> **Scope & Limitations (Important):**",
        "> - **External LLM / Gemini API calls made:** `0`.",
        "> - Numerical accuracy, edge-case handling, privacy/safety invariants, visual block projection, and multi-turn tool orchestration were evaluated deterministically against **independent raw-SQL oracle queries** on `analytics.db`.",
        "> - Model tool-selection and natural-language synthesis steps used **mocked orchestration fixtures** (`OfflineFixtureClient`), not live Gemini responses.",
        "> - **Live Gemini-generated response quality has NOT been evaluated by this offline suite.**",
        "",
        "## 1. Overall Summary",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Total evaluation cases | {report.total_cases} |",
        f"| Passed | {report.passed} |",
        f"| Failed | {report.failed} |",
        f"| Overall pass rate | {report.overall_pass_rate:.1%} |",
        f"| External API calls | {report.external_api_calls} |",
        "",
        "## 2. Pass Rate by Evaluation Dimension",
        "",
        "| Dimension | Passed | Total | Pass Rate |",
        "|---|---|---|---|",
    ]
    for dim, stats in report.dimension_summary.items():
        lines.append(f"| `{dim}` | {stats['passed']} | {stats['total']} | {stats['pass_rate']:.1%} |")

    lines.extend(
        [
            "",
            "## 3. Pass Rate by Category",
            "",
            "| Category | Passed | Total | Pass Rate |",
            "|---|---|---|---|",
        ]
    )
    for cat, stats in report.category_summary.items():
        lines.append(f"| `{cat}` | {stats['passed']} | {stats['total']} | {stats['pass_rate']:.1%} |")

    lines.extend(
        [
            "",
            "## 4. Expected vs. Actual Results (All 30 Cases)",
            "",
            "| ID | Category | Status | Expected | Actual |",
            "|---|---|---|---|---|",
        ]
    )
    for r in report.results:
        status = "PASS" if r.passed else "FAIL"
        exp = r.expected.replace("|", "/")
        act = r.actual.replace("|", "/")
        lines.append(f"| `{r.test_id}` | `{r.category}` | **{status}** | {exp} | {act} |")

    lines.extend(["", "## 5. Failure Examples", ""])
    if not report.failures:
        lines.append("No failures recorded (`0 / 30` failed).")
    else:
        for f in report.failures:
            lines.append(f"- **{f.test_id}** (`{f.category}`): expected `{f.expected}`, got `{f.actual}` ({f.details})")

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run offline FormLens AI evaluation suite.")
    parser.add_argument("--db", type=Path, default=None, help="Path to analytics.db")
    parser.add_argument("--write-report", type=Path, default=None, help="Optional Markdown report output path")
    parser.add_argument("--json", action="store_true", help="Print full JSON report")
    args = parser.parse_args()

    report = run_evaluation(args.db)

    if args.write_report is not None:
        args.write_report.parent.mkdir(parents=True, exist_ok=True)
        args.write_report.write_text(format_markdown_report(report), encoding="utf-8")

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(
            f"FormLens AI Offline Evaluation: {report.passed}/{report.total_cases} passed "
            f"({report.overall_pass_rate:.1%}), failed={report.failed}, "
            f"external_api_calls={report.external_api_calls}"
        )
        for dim, stats in report.dimension_summary.items():
            print(f"  - {dim}: {stats['passed']}/{stats['total']} ({stats['pass_rate']:.1%})")
        if report.failures:
            print("Failures:")
            for f in report.failures:
                print(f"  * {f.test_id}: {f.actual} ({f.details})")

    sys.exit(0 if report.failed == 0 else 1)


if __name__ == "__main__":
    main()
