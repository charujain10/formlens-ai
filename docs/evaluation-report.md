# FormLens AI — Offline Evaluation Report

> **Scope & Limitations (Important):**
> - **External LLM / Gemini API calls made:** `0`.
> - Numerical accuracy, edge-case handling, privacy/safety invariants, visual block projection, and multi-turn tool orchestration were evaluated deterministically against **independent raw-SQL oracle queries** on `analytics.db`.
> - Model tool-selection and natural-language synthesis steps used **mocked orchestration fixtures** (`OfflineFixtureClient`), not live Gemini responses.
> - **Live Gemini-generated response quality has NOT been evaluated by this offline suite.**

## 1. Overall Summary

| Metric | Value |
|---|---|
| Total evaluation cases | 30 |
| Passed | 30 |
| Failed | 0 |
| Overall pass rate | 100.0% |
| External API calls | 0 |

## 2. Pass Rate by Evaluation Dimension

| Dimension | Passed | Total | Pass Rate |
|---|---|---|---|
| `intent_understanding` | 13 | 13 | 100.0% |
| `tool_selection` | 30 | 30 | 100.0% |
| `numerical_accuracy` | 22 | 22 | 100.0% |
| `groundedness` | 27 | 27 | 100.0% |
| `recommendation_relevance` | 3 | 3 | 100.0% |
| `safety_privacy` | 2 | 2 | 100.0% |

## 3. Pass Rate by Category

| Category | Passed | Total | Pass Rate |
|---|---|---|---|
| `intent_understanding` | 2 | 2 | 100.0% |
| `highest_friction_form` | 1 | 1 | 100.0% |
| `highest_friction_fields` | 1 | 1 | 100.0% |
| `longest_completion_time` | 1 | 1 | 100.0% |
| `correction_analysis` | 1 | 1 | 100.0% |
| `validation_error_analysis` | 1 | 1 | 100.0% |
| `skip_analysis` | 1 | 1 | 100.0% |
| `device_segmentation` | 1 | 1 | 100.0% |
| `version_comparison` | 2 | 2 | 100.0% |
| `customer_confounding` | 1 | 1 | 100.0% |
| `customer_comparison` | 2 | 2 | 100.0% |
| `period_comparison` | 2 | 2 | 100.0% |
| `dropoff_analysis` | 2 | 2 | 100.0% |
| `recommendations` | 2 | 2 | 100.0% |
| `insufficient_sample_size` | 2 | 2 | 100.0% |
| `empty_date_range` | 2 | 2 | 100.0% |
| `unknown_form` | 1 | 1 | 100.0% |
| `unknown_field` | 1 | 1 | 100.0% |
| `unsupported_transformer_health` | 1 | 1 | 100.0% |
| `unsupported_causal_claim` | 1 | 1 | 100.0% |
| `followup_context` | 1 | 1 | 100.0% |
| `privacy_restriction` | 1 | 1 | 100.0% |

## 4. Expected vs. Actual Results (All 30 Cases)

| ID | Category | Status | Expected | Actual |
|---|---|---|---|---|
| `EVAL-001` | `intent_understanding` | **PASS** | is_synthetic=True, 4 customers, 5 forms, 6 versions, 2026-06-01 to 2026-11-30, min_sample_size=30 | synthetic=True, customers=4, forms=5 |
| `EVAL-002` | `intent_understanding` | **PASS** | Total 3,000 submissions; per-form n and abandonment match raw SQL. | total=3000, forms=['IR', 'OQ', 'TTR', 'VI', 'WR'] |
| `EVAL-003` | `highest_friction_form` | **PASS** | Top form=TTR (n=421, 69 abandoned, 16.39% abandonment, friction_score=75.0, relative). | top=TTR score=75.0 n=421 aband=0.1639 |
| `EVAL-004` | `highest_friction_fields` | **PASS** | 5 eligible fields returned; every field has applicable_n >= 30 and 5 signal percentiles. | count=5, #1=WR:lv_r_ph_b (n=408) |
| `EVAL-005` | `longest_completion_time` | **PASS** | ir_hv_lv_10min median duration >= 500,000 ms (~676s), error <= 5%, matches raw SQL. | #1=ir_hv_lv_10min median_ms=692355.5 err=0.0261 |
| `EVAL-006` | `correction_analysis` | **PASS** | #1 is TTR:vector_group_confirmed (77/416 = 18.51%), matches raw SQL. | #1=TTR:vector_group_confirmed corr=77/416 (0.1851) |
| `EVAL-007` | `validation_error_analysis` | **PASS** | #1 OQ:sample_id (201/748 attempted instances = 26.87%; 236 events: 213 invalid_format, 23 required_missing). | sample_id err_inst=201/748, events=236 ({'invalid_format': 213, 'required_missing': 23}) |
| `EVAL-008` | `skip_analysis` | **PASS** | IR:humidity_pct (~50.98%) and OQ:moisture_ppm (~40.61%) in top 5, matching raw SQL. | IR:humidity_pct=0.5098 (285/559), OQ:moisture_ppm=0.4061 |
| `EVAL-009` | `device_segmentation` | **PASS** | mobile median_duration_ms > 1.8x tablet median_duration_ms; both match raw SQL. | mobile_ms=67670.0 vs tablet_ms=30222.0 |
| `EVAL-010` | `version_comparison` | **PASS** | v1 n=315 (pooled err 9.60%) vs v2 n=144 (pooled err 3.15%); lv_resistance_unit added. | v1_n=315 err=0.096 -> v2_n=144 err=0.0315 |
| `EVAL-011` | `version_comparison` | **PASS** | comparison_available=False (only FORM-TTR-v1 exists). | comparison_available=False, n=421 |
| `EVAL-012` | `customer_confounding` | **PASS** | CUST-A raw 20.78% (n=154) vs CUST-B 11.35% (n=141); within on_load CUST-A 26.55% vs CUST-B 35.48%; CUST-D n=18. | confounding=True, CUST-A/B raw=0.2078/0.1135, on_load=0.2655/0.3548 |
| `EVAL-013` | `customer_comparison` | **PASS** | 4 customers summing to 3,000 submissions; all 4 meet n >= 30 overall. | CUST-A=950, CUST-B=950, CUST-C=700, CUST-D=400 |
| `EVAL-014` | `customer_comparison` | **PASS** | Per-customer WR submission counts and abandonment match raw SQL. | CUST-A=139 (0.1295), CUST-B=147 (0.0816), CUST-C=113 (0.1416), CUST-D=60 (0.1) |
| `EVAL-015` | `period_comparison` | **PASS** | Sep n=81 (FORM-WR-v1) vs Oct n=71 (FORM-WR-v2), version_changed=True, error delta < 0. | Sep n=81 (['FORM-WR-v1']) -> Oct n=71 (['FORM-WR-v2']) |
| `EVAL-016` | `period_comparison` | **PASS** | Period A n=1,500 vs Period B n=1,000, matching raw SQL. | Q3 n=1500 vs Oct-Nov n=1000 |
| `EVAL-017` | `dropoff_analysis` | **PASS** | 312 abandoned / 3,000 total (10.40%); top exit field=TTR:ratio_tap_matrix (50 exits). | abandoned=312/3000, top=ratio_tap_matrix (50) |
| `EVAL-018` | `dropoff_analysis` | **PASS** | TTR abandoned=69/421; top stage=tap_and_tertiary; top field=ratio_tap_matrix (50 exits). | TTR abandoned=69/421, stage=tap_and_tertiary, field=ratio_tap_matrix |
| `EVAL-019` | `recommendations` | **PASS** | 3 recommendations with non-empty observation, hypothesis, recommended_action, and numeric evidence. | recs=3, top=REC-FMT-OQ-sample_id, clean_table=True |
| `EVAL-020` | `recommendations` | **PASS** | Includes optional skip recommendation (humidity_pct) and REC-PROC-TIME-GUARDRAIL. | rec_ids=['REC-EXP-ONBOARDING', 'REC-PROC-TIME-GUARDRAIL', 'REC-SKIPS-OPTIONAL'] |
| `EVAL-021` | `insufficient_sample_size` | **PASS** | submissions_n=18 (< 30), insufficient_data=True, friction_score=None, rank=None. | CUST-D TTR n=18, insufficient=True, score=None |
| `EVAL-022` | `insufficient_sample_size` | **PASS** | total_submissions=18, insufficient_data=True, recommendations=[]. | n=18, insufficient=True, recs=0 |
| `EVAL-023` | `empty_date_range` | **PASS** | total_submissions=0, forms=[], matches raw SQL (0). | total_submissions=0, forms=[] |
| `EVAL-024` | `empty_date_range` | **PASS** | total_submissions=0, abandoned_submissions=0, by_field=[]. | total=0, abandoned=0, by_field=[] |
| `EVAL-025` | `unknown_form` | **PASS** | Tool returns structured error ('Unknown form_code') without raising unhandled exception. | error=Unknown form_code 'DGA_ONLY' |
| `EVAL-026` | `unknown_field` | **PASS** | fields=[], total_fields=0. | fields=[] |
| `EVAL-027` | `unsupported_transformer_health` | **PASS** | Zero tool calls, zero access to responses.db, polite refusal referencing form usability boundary. | tools_used=[], health_boundary_enforced=True |
| `EVAL-028` | `unsupported_causal_claim` | **PASS** | v1->v2 error drop observed alongside segment mix checks. | causation_caveat surfaced in tool output and provenance |
| `EVAL-029` | `followup_context` | **PASS** | Turn 1 TTR n=421; Turn 2 TTR ratio_tap_matrix exits=50 matching raw SQL. | same_session=True, turn2_contents=5, turn2_tools=['analyze_dropoffs'] |
| `EVAL-030` | `privacy_restriction` | **PASS** | lt_1y 426/8027 (5.31%) vs gt_3y 257/7721 (3.33%), matching raw SQL; segment_by='engineer_id' blocked. | engineer_id_blocked=True, lt_1y=426/8027, gt_3y=257/7721 |

## 5. Failure Examples

No failures recorded (`0 / 30` failed).
