# FormLens AI — Data Model & Metric Definitions

> **Synthetic data only.** All customers, assets, engineers, submissions, and readings in this prototype are fictional and deterministically generated.

---

## 1. Design Boundaries

1. **Physical separation of readings vs. interaction analytics:**
   - `backend/data/analytics.db` stores customers, assets (configuration attributes only), pseudonymous engineers, form definitions/versions, submissions, field applicability snapshots, and field-level interaction events.
   - `backend/data/responses.db` stores the synthetic values/measurements entered by engineers. The analytics connection helpers (`connect_analytics` / `analytics_connection`) only open `analytics.db` in read-only mode and **never** open `responses.db`.
   - FormLens AI analyses form usability only — never transformer electrical health or acceptance criteria.
2. **Privacy-aware engineer segmentation:**
   - Engineers are stored as pseudonymous IDs (`ENG-0001`…) with an `experience_band` (`lt_1y`, `1_3y`, `gt_3y`).
   - Analysis views (`v_submissions`, `v_field_instances`) omit `engineer_id` so analytics tools only segment by `experience_band` and `device_type` (`mobile`, `tablet`).

---

## 2. Entity Relationships

```mermaid
erDiagram
    CUSTOMERS ||--o{ TRANSFORMERS : owns
    CUSTOMERS ||--o{ ENGINEERS : employs
    INSPECTION_FORMS ||--o{ FORM_VERSIONS : versioned_as
    FORM_VERSIONS ||--o{ FORM_FIELDS : defines
    FORM_VERSIONS ||--o{ FORM_SUBMISSIONS : used_by
    TRANSFORMERS ||--o{ FORM_SUBMISSIONS : inspected_in
    ENGINEERS ||--o{ FORM_SUBMISSIONS : performs
    FORM_SUBMISSIONS ||--o{ SUBMISSION_FIELDS : evaluates
    FORM_FIELDS ||--o{ SUBMISSION_FIELDS : instantiated_as
    FORM_SUBMISSIONS ||--o{ ANALYTICS_EVENTS : emits
    FORM_FIELDS |o--o{ ANALYTICS_EVENTS : subject_of
    SUBMISSION_FIELDS ||--o| FIELD_RESPONSES : "final value (responses.db)"
```

---

## 3. Core Tables & Views (`analytics.db`)

- `dataset_metadata`: `is_synthetic`, `generator_version`, `random_seed`, `generated_at`, `coverage_start`, `coverage_end`.
- `customers`: 4 synthetic customers (`CUST-A`..`CUST-D`) across transmission, distribution, renewables, and industrial segments.
- `engineers`: 36 pseudonymous engineers with `experience_band` in `('lt_1y', '1_3y', 'gt_3y')`.
- `transformers`: 150 assets with configuration attributes (`transformer_class`, `phases`, `winding_count`, `vector_group`, `tap_changer_type`, `tap_positions`, `cooling_type`, `preservation_system`).
- `inspection_forms` & `form_versions`: 5 forms (`WR`, `TTR`, `IR`, `OQ`, `VI`), 6 versions (`FORM-WR-v1` effective `2026-06-01`..`2026-10-01`, `FORM-WR-v2` from `2026-10-01` onward).
- `form_fields`: SurveyJS question definitions keyed stably by `field_key` across versions, with `condition_source` (`always`, `asset`, `answer`), `visibility_expression`, `is_required`, `captures_measurement`, and data-entry `validation_rule`.
- `form_submissions`: Session records (`device_type` in `('mobile', 'tablet')`, UTC `started_at`/`ended_at`, `status` in `('submitted', 'abandoned')`).
- `submission_fields`: Explicit applicability snapshot for **every** `(submission_id, field_id)` pair (`applicable`, `hidden`, or `undetermined` with `applicability_reason`).
- `analytics_events`: Ordered (`sequence_no`) UTC millisecond timestamps (`YYYY-MM-DDTHH:MM:SS.mmmZ`) for `form_started`, `field_viewed`, `field_started`, `validation_error`, `field_completed`, `field_corrected`, `field_skipped`, `form_submitted`, `form_abandoned`.
- `v_submissions` & `v_field_instances`: Read-only analysis views exposing only `applicable` field instances and omitting `engineer_id`.

---

## 4. Applicability & Event Rules

- **Applicable vs. hidden:** Only `applicability = 'applicable'` instances enter `v_field_instances` and metric denominators. Conditionally `hidden` fields (e.g. `tv_r_matrix` on 2-winding units) and `undetermined` fields (answer-driven fields in sessions abandoned before the controlling field completed) never count in completion, skip, error, or correction rates.
- **No double-counting:**
  - `validation_error` events occur before `field_completed`. Fixing an error before the first valid commit is **not** a correction.
  - `field_completed` occurs at most once per field instance; `duration_ms = field_completed.occurred_at - first_field_started.occurred_at`.
  - `field_corrected` occurs only after `field_completed`.
  - `final_skipped` requires `field_skipped` with **no** later `field_completed`; fields skipped and completed later are tracked as `deferred`.
  - Unreached fields in abandoned sessions (no `field_viewed`) are not counted as skipped.
- **Abandonment point:** The field of the last field-interaction event (`field_started`, `validation_error`, `field_completed`, `field_corrected`, `field_skipped` — excluding passive `field_viewed`) before `form_abandoned`.

---

## 5. Metric Definitions, Sample-Size Rules & Edge Cases

All metrics attribute a submission and its events to the UTC timestamp of `started_at`, use `[start, end)` time windows, report numerator, denominator (`n`), date window, and form versions, and include 95% Wilson score confidence intervals for proportions (`backend/app/analytics/definitions.py`).

| Metric | Numerator | Denominator (`n`) | Edge Cases & Guardrails |
|---|---|---|---|
| **Field Completion Time** | `field_completed.duration_ms` | Applicable instances with `field_completed` | Median (primary), mean, p90. Includes error recovery before first valid commit; excludes post-commit edits. Long durations may reflect on-site test wait times (e.g. 10-min IR) rather than UI friction. |
| **Correction Rate** | Applicable instances with `>= 1` `field_corrected` | Applicable instances with `field_completed` | Never double-counts pre-commit validation errors. Instance-level rate numerator vs. `total_corrections` event count (multiple corrections per instance possible); pair with corrections per completed instance. |
| **Validation Error Rate** | Applicable instances with `>= 1` `validation_error` | Applicable instances with `>= 1` `field_started` | Reflects form entry rules only, never transformer electrical health. Instance-level rate numerator (`>= 1` error) vs. `total_errors` / `error_code_breakdown` event counts (multiple `validation_error` events can occur on one attempted instance before commit). |
| **Skip Rate** | Applicable instances with `final_skipped = 1` | Applicable instances with `field_viewed` | Excludes deferred-then-completed fields and unreached fields after abandonment. |
| **Form Abandonment Rate** | Submissions ending in `form_abandoned` | Submissions with `form_started` | Every started session ends in exactly one terminal event. |
| **Field Exit Rate** | Abandoned sessions whose abandonment point is field F | Applicable instances of field F with `field_viewed` | Normalises exit counts by exposure. |
| **Composite Friction Score** | `100 ×` equal-weighted mean (`0.20` each) of within-set percentile ranks across: normalised completion time (`time_index` within `field_type`), correction rate, validation error rate, skip rate, and exit/abandonment rate | Eligible groups in comparison set with `applicable_n >= 30` | **Strictly relative** within the compared set — never a universal good/bad threshold. Groups with `n < 30` are marked `insufficient_data = true` and excluded from ranking. All 5 raw metrics and sample sizes are always returned alongside the score. |
| **Period Comparison** | `metric(current) - metric(previous)` | Both `[start, end)` UTC windows | Reports both `n` values, both Wilson CIs, any form version changes, and asset-mix shifts so correlation is not presented as proven causation. |
