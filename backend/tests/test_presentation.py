"""Targeted tests for answer readability, unit-conversion safety, and follow-up context."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.agent.presentation import (
    enrich_for_llm,
    fix_unit_conversions,
    format_duration_delta_ms,
    format_duration_ms,
    polish_answer,
)
from app.agent.service import FormLensAgent
from app.agent.tools import build_visual_blocks, compact_for_llm, execute_tool


def test_duration_formatting_and_deltas() -> None:
    assert format_duration_ms(None) == "—"
    assert format_duration_ms(22014.0) == "22.0 s"
    assert format_duration_ms(163800.0) == "2 min 44 s"
    assert format_duration_ms(692355.5) == "11 min 32 s"
    assert format_duration_ms(3900000.0) == "1 h 05 min"
    assert format_duration_delta_ms(-7900.0) == "−7.9 s"
    assert format_duration_delta_ms(65000.0) == "+1 min 05 s"


def test_fix_unit_conversions_catches_seconds_minutes_and_ms_errors() -> None:
    bad = "HV Tap Position Resistance Matrix has a median duration of 163.8 seconds (approximately 27 minutes)."
    assert fix_unit_conversions(bad) == (
        "HV Tap Position Resistance Matrix has a median duration of 163.8 seconds (approximately 2.7 minutes)."
    )

    bad_rev = "The field takes 27 minutes (163.8 seconds) on average."
    assert fix_unit_conversions(bad_rev) == "The field takes 2.7 minutes (163.8 seconds) on average."

    bad_ms = "Median time is 22014 ms (2.2 s)."
    assert fix_unit_conversions(bad_ms) == "Median time is 22014 ms (22.0 s)."

    # Accurate conversions and compound formats must remain unchanged
    ok_1 = "Median 163.8 s (~2.7 min) across n = 344 entries."
    ok_2 = "IR fields take 692.4 seconds (about 11.5 minutes) due to test wait time."
    ok_3 = "Median duration is 2 min 44 s (2.7 min)."
    assert fix_unit_conversions(ok_1) == ok_1
    assert fix_unit_conversions(ok_2) == ok_2
    assert fix_unit_conversions(ok_3) == ok_3


def test_polish_answer_strips_latex_and_humanizes_identifiers() -> None:
    raw = (
        "On `FORM-WR-v2`, `hv_tap_resistance_matrix` took 163.8 seconds (~27 minutes) "
        "and `sample_id` had 26.9\\% `invalid_format` errors ($n \\geq 30$)."
    )
    polished = polish_answer(raw)
    assert "2.7 minutes" in polished
    assert "27 minutes" not in polished
    assert "HV Tap Position Resistance Matrix" in polished
    assert "Oil Sample Bottle ID" in polished
    assert "invalid format" in polished
    assert "WR v2" in polished
    assert "n ≥ 30" in polished
    assert "26.9%" in polished
    assert "$" not in polished
    assert "\\geq" not in polished


def test_compact_for_llm_enriches_without_mutating_raw_metrics() -> None:
    raw = execute_tool("get_field_metrics", {"form_code": "WR", "limit": 5})
    first_raw_ms = raw["fields"][0]["median_duration_ms"]
    first_raw_rate = raw["fields"][0]["validation_error_rate"]

    compacted = compact_for_llm(raw)
    first = compacted["fields"][0]
    assert first["median_duration_ms"] == first_raw_ms
    assert first["validation_error_rate"] == first_raw_rate
    assert first["median_duration_display"] == format_duration_ms(first_raw_ms)
    assert first["form_name"] == "Winding Resistance Test"
    assert "presentation_note" in compacted

    # Verify enrich_for_llm handles top_error_code too
    top_res = execute_tool("get_top_friction", {"limit": 3})
    top_comp = enrich_for_llm(top_res)
    um = top_comp["top_fields"][0]["underlying_metrics"]
    assert um["median_duration_display"] == format_duration_ms(um["median_duration_ms"])
    assert um["top_error_label"] == "Unit mismatch"


def test_visual_blocks_use_human_readable_names_and_formatted_durations() -> None:
    tf = execute_tool("get_top_friction", {"limit": 5})
    visuals = build_visual_blocks([{"name": "get_top_friction", "args": {"limit": 5}, "result": tf}])
    # Primary card and chart use human-readable field label, not raw snake_case
    assert visuals["metric_cards"][0]["value"] == "LV Winding Resistance Phase B"
    assert "lv_r_ph_b" not in visuals["metric_cards"][0]["value"]
    assert "LV Winding Resistance Phase B" in visuals["chart"]["bars"][0]["label"]
    # Supporting table preserves internal Field ID in dedicated column
    assert visuals["table"]["columns"][-1] == "Field ID"
    assert visuals["table"]["rows"][0][-1] == "WR:lv_r_ph_b"

    # IR 10-minute field duration displays in minutes + seconds, never raw 692.4s
    ir = execute_tool("get_field_metrics", {"form_code": "IR", "sort_by": "median_duration_ms", "limit": 3})
    ir_vis = build_visual_blocks([{"name": "get_field_metrics", "args": {"form_code": "IR"}, "result": ir}])
    assert "min" in ir_vis["metric_cards"][3]["value"]


def test_agent_polishes_answers_and_records_entity_context_for_followups() -> None:
    seen_contents: list[list[Any]] = []

    class _FakeModels:
        def __init__(self) -> None:
            self.n = 0

        def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
            self.n += 1
            seen_contents.append(list(contents))
            if self.n == 1:
                return SimpleNamespace(
                    function_calls=[
                        SimpleNamespace(
                            name="get_field_metrics",
                            args={"form_code": "WR", "sort_by": "median_duration_ms", "limit": 3},
                        )
                    ],
                    candidates=[],
                    text=None,
                )
            if self.n == 2:
                return SimpleNamespace(
                    function_calls=[],
                    candidates=[],
                    text="The `hv_tap_resistance_matrix` field takes 163.8 seconds (approximately 27 minutes) with $n \\geq 30$.",
                )
            return SimpleNamespace(
                function_calls=[],
                candidates=[],
                text="Checked the other phases in Winding Resistance.",
            )

    agent = FormLensAgent(client=SimpleNamespace(models=_FakeModels()))
    res1 = agent.chat("How long does the HV tap matrix take in WR?")
    assert "HV Tap Position Resistance Matrix" in res1["answer"]
    assert "2.7 minutes" in res1["answer"]
    assert "27 minutes" not in res1["answer"]
    assert "n ≥ 30" in res1["answer"]

    # Follow-up should receive structured [Earlier context: ...] with form & field info
    res2 = agent.chat("What about the other phases?", session_id=res1["session_id"])
    assert res2["session_id"] == res1["session_id"]
    turn2_history_texts = [
        p.text for c in seen_contents[-1] for p in (c.parts or []) if getattr(p, "text", None)
    ]
    assert any("[Earlier context:" in t and "WR:" in t for t in turn2_history_texts)
