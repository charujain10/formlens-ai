"""Gemini function-calling declarations, deterministic tool execution, and UI builders."""

from __future__ import annotations

from typing import Any

from google.genai import types

from app.agent.presentation import (
    category_label,
    enrich_for_llm,
    error_label,
    field_label,
    form_name,
    format_delta_block,
    format_duration_delta_ms,
    format_duration_ms,
    format_pct,
    format_pp,
    format_rate_block,
    signal_label,
    version_label,
)
from app.analytics.definitions import MIN_SAMPLE_SIZE
from app.analytics.engine import (
    get_customer_comparison,
    get_dropoff_analysis,
    get_field_analytics,
    get_form_analytics,
    get_metadata,
    get_period_comparison,
    get_recommendations,
    get_top_friction_points,
    get_version_comparison,
)
from app.analytics.filters import AnalyticsFilters
from app.db.connection import analytics_connection


def _str_prop(desc: str, enum: list[str] | None = None) -> types.Schema:
    return types.Schema(type=types.Type.STRING, description=desc, enum=enum)


def _int_prop(desc: str) -> types.Schema:
    return types.Schema(type=types.Type.INTEGER, description=desc)


def _bool_prop(desc: str) -> types.Schema:
    return types.Schema(type=types.Type.BOOLEAN, description=desc)


_COMMON_FILTER_PROPS: dict[str, types.Schema] = {
    "customer_id": _str_prop(
        "Optional customer ID filter.",
        ["CUST-A", "CUST-B", "CUST-C", "CUST-D"],
    ),
    "form_code": _str_prop(
        "Optional inspection form code.",
        ["WR", "TTR", "IR", "OQ", "VI"],
    ),
    "form_version_id": _str_prop(
        "Optional specific form version ID (e.g. FORM-WR-v1, FORM-WR-v2, FORM-TTR-v1)."
    ),
    "start_date": _str_prop("Optional inclusive UTC start date (YYYY-MM-DD, coverage starts 2026-06-01)."),
    "end_date": _str_prop("Optional inclusive UTC end date (YYYY-MM-DD, coverage ends 2026-11-30)."),
    "device_type": _str_prop("Optional device filter.", ["mobile", "tablet"]),
    "experience_band": _str_prop(
        "Optional engineer experience band filter.",
        ["lt_1y", "1_3y", "gt_3y"],
    ),
    "tap_changer_type": _str_prop(
        "Optional transformer tap changer type filter.",
        ["none", "off_circuit", "on_load"],
    ),
    "winding_count": _int_prop("Optional transformer winding count filter (2 or 3)."),
    "min_sample_size": _int_prop("Minimum sample size threshold (default 30)."),
}


TOOL_DECLARATIONS: list[types.FunctionDeclaration] = [
    types.FunctionDeclaration(
        name="get_dataset_overview",
        description=(
            "Return dataset metadata (synthetic flag, coverage dates), customers, "
            "inspection forms and versions, allowed filters, and formal metric definitions."
        ),
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="get_field_metrics",
        description=(
            "Retrieve field-level usability metrics: median/mean/p90 completion time, "
            "correction rate, validation error rate with error_code breakdown, skip rate, "
            "exit rate, composite friction score, and separate hidden/undetermined counts. "
            "Supports segmentation by device_type, experience_band, or tap_changer_type, "
            "or grouping by form_version_id."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                **_COMMON_FILTER_PROPS,
                "field_key": _str_prop("Optional exact SurveyJS field_key to inspect (e.g. lv_r_ph_a, ratio_tap_matrix)."),
                "group_by_version": _bool_prop("If true, separate metrics by form_version_id (e.g. WR v1 vs v2)."),
                "segment_by": _str_prop(
                    "Optional segmentation dimension.",
                    ["device_type", "experience_band", "tap_changer_type"],
                ),
                "sort_by": _str_prop(
                    "Field metric to sort descending.",
                    [
                        "friction_score",
                        "median_duration_ms",
                        "correction_rate",
                        "validation_error_rate",
                        "skip_rate",
                        "exit_rate",
                        "applicable_n",
                    ],
                ),
                "limit": _int_prop("Maximum number of field rows to return (e.g. 5 or 10)."),
            },
        ),
    ),
    types.FunctionDeclaration(
        name="get_form_metrics",
        description=(
            "Retrieve form-level metrics across WR, TTR, IR, OQ, VI: submission volume, "
            "completion rate, abandonment rate, median duration, median duration per applicable field, "
            "pooled error/correction/skip rates, and relative composite friction ranking."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties=dict(_COMMON_FILTER_PROPS),
        ),
    ),
    types.FunctionDeclaration(
        name="compare_customers",
        description=(
            "Compare usability metrics across customers (CUST-A Northvale, CUST-B Eastbrook, "
            "CUST-C Solaris, CUST-D Meridian), including asset-mix shares, stratified comparison, "
            "direct standardization, and confounding assessment. Note: pools all form versions "
            "together; does NOT split v1 vs v2 per customer (use compare_form_versions with "
            "customer_id for customer-level version comparisons)."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "form_code": _COMMON_FILTER_PROPS["form_code"],
                "stratify_by": _str_prop(
                    "Asset configuration attribute to stratify by (default tap_changer_type).",
                    ["tap_changer_type", "transformer_class", "winding_count", "phases", "preservation_system"],
                ),
                "start_date": _COMMON_FILTER_PROPS["start_date"],
                "end_date": _COMMON_FILTER_PROPS["end_date"],
                "device_type": _COMMON_FILTER_PROPS["device_type"],
                "experience_band": _COMMON_FILTER_PROPS["experience_band"],
                "min_sample_size": _COMMON_FILTER_PROPS["min_sample_size"],
            },
        ),
    ),
    types.FunctionDeclaration(
        name="compare_form_versions",
        description=(
            "Compare two versions of an inspection form (e.g. Winding Resistance v1 vs v2), "
            "returning form-level deltas, shared field deltas, added/removed fields, "
            "segment mix checks, and correlation-vs-causation caveats. Pass customer_id "
            "(CUST-A/B/C/D) to evaluate whether a version difference holds for a specific customer."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "form_code": _str_prop("Form code to compare versions for (default WR).", ["WR", "TTR", "IR", "OQ", "VI"]),
                "version_a": _str_prop("Optional baseline form_version_id (e.g. FORM-WR-v1)."),
                "version_b": _str_prop("Optional comparison form_version_id (e.g. FORM-WR-v2)."),
                "customer_id": _COMMON_FILTER_PROPS["customer_id"],
                "min_sample_size": _COMMON_FILTER_PROPS["min_sample_size"],
            },
        ),
    ),
    types.FunctionDeclaration(
        name="compare_time_periods",
        description=(
            "Compare form usability metrics between two inclusive UTC date windows "
            "(period_a vs period_b), returning deltas, confidence intervals, form version changes, "
            "and asset-mix shifts."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "period_a_start": _str_prop("Period A inclusive start date (YYYY-MM-DD)."),
                "period_a_end": _str_prop("Period A inclusive end date (YYYY-MM-DD)."),
                "period_b_start": _str_prop("Period B inclusive start date (YYYY-MM-DD)."),
                "period_b_end": _str_prop("Period B inclusive end date (YYYY-MM-DD)."),
                "customer_id": _COMMON_FILTER_PROPS["customer_id"],
                "form_code": _COMMON_FILTER_PROPS["form_code"],
                "min_sample_size": _COMMON_FILTER_PROPS["min_sample_size"],
            },
            required=["period_a_start", "period_a_end", "period_b_start", "period_b_end"],
        ),
    ),
    types.FunctionDeclaration(
        name="analyze_dropoffs",
        description=(
            "Analyze form abandonment: total abandoned sessions, abandon reasons, "
            "median progress at abandonment, drop-off stages (pages), exit fields with exit rates "
            "and shares, and abandonment by tap_changer_type, winding_count, device_type, and experience_band."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties=dict(_COMMON_FILTER_PROPS),
        ),
    ),
    types.FunctionDeclaration(
        name="get_top_friction",
        description=(
            "Identify top friction fields and form rankings using the 5-signal normalised "
            "composite friction score (min_sample_size=30), returning primary drivers and "
            "underlying raw metrics and sample sizes."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                **_COMMON_FILTER_PROPS,
                "limit": _int_prop("Number of top friction fields to return (default 10)."),
            },
        ),
    ),
    types.FunctionDeclaration(
        name="get_improvement_recommendations",
        description=(
            "Generate prioritised, evidence-backed usability recommendations grounded in observed "
            "metrics, explicitly separating observations from hypotheses and recommended actions."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                **_COMMON_FILTER_PROPS,
                "limit": _int_prop("Maximum number of recommendations to return (default 5)."),
            },
        ),
    ),
]

GEMINI_TOOLS = [types.Tool(function_declarations=TOOL_DECLARATIONS)]


def _opt_int(val: Any) -> int | None:
    if val is None:
        return None
    return int(round(float(val)))


def _opt_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes")
    return bool(val)


def _filters_from_args(args: dict[str, Any]) -> AnalyticsFilters:
    return AnalyticsFilters(
        customer_id=args.get("customer_id"),
        form_code=args.get("form_code"),
        form_version_id=args.get("form_version_id"),
        start_date=args.get("start_date"),
        end_date=args.get("end_date"),
        device_type=args.get("device_type"),
        experience_band=args.get("experience_band"),
        tap_changer_type=args.get("tap_changer_type"),
        winding_count=_opt_int(args.get("winding_count")),
    )


def execute_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute a declared analytics tool deterministically against read-only analytics.db."""
    a = dict(args or {})
    try:
        min_n = _opt_int(a.get("min_sample_size")) or MIN_SAMPLE_SIZE
        with analytics_connection() as conn:
            if name == "get_dataset_overview":
                return get_metadata(conn)
            if name == "get_field_metrics":
                return get_field_analytics(
                    conn,
                    _filters_from_args(a),
                    group_by_version=_opt_bool(a.get("group_by_version"), False),
                    field_key=a.get("field_key"),
                    segment_by=a.get("segment_by"),
                    sort_by=a.get("sort_by") or "friction_score",
                    limit=_opt_int(a.get("limit")),
                    min_n=min_n,
                )
            if name == "get_form_metrics":
                return get_form_analytics(conn, _filters_from_args(a), min_n=min_n)
            if name == "compare_customers":
                filters = AnalyticsFilters(
                    form_code=a.get("form_code"),
                    start_date=a.get("start_date"),
                    end_date=a.get("end_date"),
                    device_type=a.get("device_type"),
                    experience_band=a.get("experience_band"),
                )
                return get_customer_comparison(
                    conn,
                    filters,
                    stratify_by=a.get("stratify_by") or "tap_changer_type",
                    min_n=min_n,
                )
            if name == "compare_form_versions":
                return get_version_comparison(
                    conn,
                    form_code=a.get("form_code") or "WR",
                    version_a=a.get("version_a"),
                    version_b=a.get("version_b"),
                    customer_id=a.get("customer_id"),
                    min_n=min_n,
                )
            if name == "compare_time_periods":
                for req in ("period_a_start", "period_a_end", "period_b_start", "period_b_end"):
                    if not a.get(req):
                        raise ValueError(f"Missing required argument '{req}'")
                return get_period_comparison(
                    conn,
                    period_a_start=str(a["period_a_start"]),
                    period_a_end=str(a["period_a_end"]),
                    period_b_start=str(a["period_b_start"]),
                    period_b_end=str(a["period_b_end"]),
                    customer_id=a.get("customer_id"),
                    form_code=a.get("form_code"),
                    min_n=min_n,
                )
            if name == "analyze_dropoffs":
                return get_dropoff_analysis(conn, _filters_from_args(a), min_n=min_n)
            if name == "get_top_friction":
                return get_top_friction_points(
                    conn,
                    _filters_from_args(a),
                    limit=_opt_int(a.get("limit")) or 10,
                    min_n=min_n,
                )
            if name == "get_improvement_recommendations":
                return get_recommendations(
                    conn,
                    _filters_from_args(a),
                    limit=_opt_int(a.get("limit")) or 5,
                    min_n=min_n,
                )
            return {"error": f"Unknown tool '{name}'"}
    except (ValueError, TypeError) as exc:
        return {"error": str(exc)}


def compact_for_llm(result: dict[str, Any]) -> dict[str, Any]:
    """Keep Gemini tool payloads concise and pre-format units for the model.

    Raw numeric values are preserved; human-readable ``*_display`` strings,
    form names, field labels and error labels are added so the model never has
    to convert milliseconds/seconds/minutes or decode internal identifiers.
    """
    out = dict(result)
    if "meta" in out and isinstance(out["meta"], dict):
        meta = dict(out["meta"])
        meta.pop("metric_definitions", None)
        out["meta"] = meta
    if isinstance(out.get("fields"), list) and len(out["fields"]) > 20:
        out["total_fields_returned"] = len(out["fields"])
        out["fields"] = out["fields"][:20]
        out["truncated_note"] = "Showing top 20 field rows; pass a narrower filter or field_key for others."
    if isinstance(out.get("shared_field_deltas"), list) and len(out["shared_field_deltas"]) > 12:
        out["total_shared_fields"] = len(out["shared_field_deltas"])
        out["shared_field_deltas"] = out["shared_field_deltas"][:12]
    enriched = enrich_for_llm(out)
    enriched["presentation_note"] = (
        "Use rate_display, delta_display, and *_display strings verbatim so prose matches "
        "insight cards, charts, and tables exactly (computed from unrounded numerators/"
        "denominators, rounded once). Never manually convert units or re-round rates. "
        "Use form_name / field_label / top_error_label in prose instead of internal keys."
    )
    return enriched


def _pct(val: float | None) -> str:
    return format_pct(val)


def _sec(ms: float | None) -> str:
    """Human-readable duration (kept name for backwards compatibility)."""
    return format_duration_ms(ms)


def _field_name(row: dict[str, Any]) -> str:
    explicit = row.get("field_label") or row.get("field_label_b") or row.get("field_label_a")
    if explicit:
        return str(explicit)
    return field_label(row.get("form_code"), row.get("field_key"))


def _format_scope(scope: dict[str, Any]) -> str:
    fields = scope.get("fields")
    form_code = scope.get("form_code")
    if isinstance(fields, list) and fields:
        names = []
        for f in fields:
            s = str(f)
            if ":" in s:
                fc, fk = s.split(":", 1)
                names.append(f"{form_name(fc)}: {field_label(fc, fk)}")
            else:
                names.append(field_label(form_code, s))
        base = ", ".join(names)
        if form_code and not any(":" in str(f) for f in fields):
            base = f"{form_name(form_code)}: {base}"
        if scope.get("segment"):
            return f"{base} ({scope['segment']})"
        return base
    if scope.get("segment"):
        return str(scope["segment"])
    if form_code:
        return form_name(form_code)
    return ", ".join(f"{k}={v}" for k, v in scope.items()) or "All forms"


def _humanize_title(title: str, scope: dict[str, Any]) -> str:
    """Replace raw field keys / form codes inside engine-generated titles."""
    out = title
    form_code = scope.get("form_code")
    for f in scope.get("fields") or []:
        s = str(f)
        fc, fk = (s.split(":", 1) if ":" in s else (form_code, s))
        label = field_label(fc, fk)
        out = out.replace(f"'{fk}'", label).replace(fk, label)
    return out


def build_visual_blocks(tool_runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically build UI cards, chart, table, and provenance from tool outputs.

    Primary visuals use human-readable names. Internal identifiers (field keys,
    version IDs, error codes) appear only in the supporting table columns that
    are tucked behind "Details & definitions" in the UI.
    """
    metric_cards: list[dict[str, Any]] = []
    chart: dict[str, Any] | None = None
    table: dict[str, Any] | None = None
    caveats: list[str] = []
    tools_used: list[dict[str, Any]] = []
    follow_ups: list[str] = []

    date_range: dict[str, Any] | None = None
    form_versions: set[str] = set()
    min_sample_size = MIN_SAMPLE_SIZE
    is_synthetic = True

    def _add_caveat(text: str | None) -> None:
        if text and text not in caveats:
            caveats.append(text)

    for run in tool_runs:
        tname = run["name"]
        targs = run["args"]
        res = run["result"]
        tools_used.append({"name": tname, "args": targs})
        if "error" in res:
            continue

        meta = res.get("meta")
        if isinstance(meta, dict):
            if meta.get("date_range"):
                date_range = meta["date_range"]
            for fv in meta.get("form_versions_included") or []:
                form_versions.add(fv)
            if meta.get("min_sample_size"):
                min_sample_size = int(meta["min_sample_size"])
            ds = meta.get("dataset") or {}
            if "is_synthetic" in ds:
                is_synthetic = bool(ds["is_synthetic"])
        elif isinstance(res.get("dataset"), dict):
            ds = res["dataset"]
            date_range = {
                "start_date": ds.get("coverage_start"),
                "end_date": ds.get("coverage_end"),
                "bounds": "inclusive_utc_dates",
            }

        if tname == "get_form_metrics" and res.get("forms"):
            forms = res["forms"]
            eligible = [f for f in forms if not f.get("insufficient_data")]
            top = eligible[0] if eligible else forms[0]
            highest_aband = max(forms, key=lambda f: f["abandonment_rate"])
            highest_err = max(forms, key=lambda f: f["validation_error_rate"])
            metric_cards = [
                {
                    "label": "Highest-friction form",
                    "value": form_name(top["form_code"]),
                    "detail": (
                        f"Friction score {top['friction_score']:.1f} of 100 · n = {top['submissions_n']:,} sessions"
                        if top.get("friction_score") is not None
                        else f"n = {top['submissions_n']} (below minimum of {min_sample_size})"
                    ),
                    "badge": "Ranked #1" if top.get("friction_score") is not None else "Insufficient n",
                },
                {
                    "label": "Highest abandonment",
                    "value": f"{_pct(highest_aband['abandonment_rate'])}",
                    "detail": f"{form_name(highest_aband['form_code'])} · {highest_aband['abandoned_n']:,} of {highest_aband['submissions_n']:,} sessions",
                },
                {
                    "label": "Highest validation error rate",
                    "value": f"{_pct(highest_err['validation_error_rate'])}",
                    "detail": f"{form_name(highest_err['form_code'])} · share of attempted field entries with ≥1 error",
                },
                {
                    "label": "Sessions analysed",
                    "value": f"{res['total_submissions']:,}",
                    "detail": f"Across {len(forms)} inspection forms",
                },
            ]
            chart = {
                "title": "Relative friction score by form",
                "subtitle": "0–100, relative to the other forms in this selection (not an absolute threshold).",
                "unit": "score",
                "max_value": 100.0,
                "bars": [
                    {
                        "label": form_name(f["form_code"]),
                        "value": f["friction_score"] or 0.0,
                        "display_value": f"{f['friction_score']:.1f}" if f.get("friction_score") is not None else "Insufficient",
                        "n": f["submissions_n"],
                        "secondary": f"Abandonment {_pct(f['abandonment_rate'])} · Validation errors {_pct(f['validation_error_rate'])} · Median {_sec(f.get('median_form_duration_ms'))} per session",
                        "muted": bool(f.get("insufficient_data")),
                    }
                    for f in forms
                ],
            }
            table = {
                "title": "Form usability summary",
                "columns": ["Form", "Sessions (n)", "Median session time", "Abandonment", "Validation errors", "Corrections", "Skips", "Friction score", "Form code"],
                "rows": [
                    [
                        form_name(f["form_code"]),
                        f"{f['submissions_n']:,}",
                        _sec(f.get("median_form_duration_ms")),
                        _pct(f["abandonment_rate"]),
                        _pct(f["validation_error_rate"]),
                        _pct(f["correction_rate"]),
                        _pct(f["skip_rate"]),
                        f"{f['friction_score']:.1f}" if f.get("friction_score") is not None else f"Insufficient (<{min_sample_size})",
                        f["form_code"],
                    ]
                    for f in forms
                ],
            }
            _add_caveat((res.get("friction_summary") or {}).get("note"))
            follow_ups = [
                f"Which {form_name(top['form_code'])} fields cause the most friction?",
                "Where are engineers abandoning forms?",
                "What should we fix first?",
            ]

        elif tname == "get_field_metrics" and res.get("fields"):
            rows = res["fields"]
            sort_by = res.get("sort_by", "friction_score")
            eligible = [r for r in rows if not r.get("insufficient_data")]
            top = eligible[0] if eligible else rows[0]
            top_err = (top.get("validation_error") or {}).get("error_code_breakdown") or {}
            top_err_code = max(top_err, key=top_err.get) if top_err else None
            sort_names = {
                "friction_score": "friction",
                "correction_rate": "correction rate",
                "validation_error_rate": "validation error rate",
                "skip_rate": "skip rate",
                "exit_rate": "exit rate",
                "median_duration_ms": "completion time",
                "applicable_n": "sample size",
            }
            metric_cards = [
                {
                    "label": f"Top field by {sort_names.get(sort_by, sort_by)}",
                    "value": _field_name(top),
                    "detail": f"{form_name(top['form_code'])} · n = {top['applicable_n']:,} applicable entries",
                },
                {
                    "label": "Correction rate",
                    "value": _pct(top["correction_rate"]),
                    "detail": f"{(top.get('correction') or {}).get('numerator', '—')} of {top['completed_n']:,} completed entries",
                },
                {
                    "label": "Validation error rate",
                    "value": _pct(top["validation_error_rate"]),
                    "detail": (
                        f"Most common: {error_label(top_err_code).lower()}"
                        if top_err_code
                        else f"{top.get('attempted_n', 0):,} attempted entries"
                    ),
                },
                {
                    "label": "Median completion time",
                    "value": _sec(top["median_duration_ms"]),
                    "detail": f"Skip rate {_pct(top['skip_rate'])}",
                },
            ]
            metric_label = {
                "friction_score": ("Relative friction score by field", "score", 100.0, lambda r: (r.get("friction_score") or 0.0, f"{r['friction_score']:.1f}" if r.get("friction_score") is not None else "Insufficient")),
                "correction_rate": ("Correction rate by field", "%", None, lambda r: (round(r["correction_rate"] * 100, 2), _pct(r["correction_rate"]))),
                "validation_error_rate": ("Validation error rate by field", "%", None, lambda r: (round(r["validation_error_rate"] * 100, 2), _pct(r["validation_error_rate"]))),
                "skip_rate": ("Skip rate by field", "%", None, lambda r: (round(r["skip_rate"] * 100, 2), _pct(r["skip_rate"]))),
                "exit_rate": ("Exit rate by field", "%", None, lambda r: (round(r["exit_rate"] * 100, 2), _pct(r["exit_rate"]))),
                "median_duration_ms": ("Median completion time by field", "seconds", None, lambda r: (round((r["median_duration_ms"] or 0) / 1000.0, 1), _sec(r["median_duration_ms"]))),
                "applicable_n": ("Applicable entries by field", "n", None, lambda r: (float(r["applicable_n"]), f"{r['applicable_n']:,}")),
            }[sort_by]
            seg_col = res.get("segment_by")
            top_chart_rows = rows[:6]
            vals = [metric_label[3](r)[0] for r in top_chart_rows]
            max_val = metric_label[2] or max(vals or [1.0]) or 1.0
            chart = {
                "title": metric_label[0],
                "subtitle": "Hidden (not applicable) fields are excluded from every rate.",
                "unit": metric_label[1],
                "max_value": max_val,
                "bars": [
                    {
                        "label": (
                            f"{_field_name(r)} · {form_name(r['form_code'])}"
                            + (f" [{r[seg_col]}]" if seg_col else "")
                            + (f" ({version_label(r.get('form_version_id'))})" if res.get("group_by_version") else "")
                        ),
                        "value": metric_label[3](r)[0],
                        "display_value": metric_label[3](r)[1],
                        "n": r["applicable_n"],
                        "secondary": f"Median {_sec(r['median_duration_ms'])} · Errors {_pct(r['validation_error_rate'])} · Corrections {_pct(r['correction_rate'])}",
                        "muted": bool(r.get("insufficient_data")),
                    }
                    for r in top_chart_rows
                ],
            }
            cols = ["Field", "Form"] + ([seg_col] if seg_col else []) + (["Version"] if res.get("group_by_version") else []) + ["Applicable (n)", "Median time", "Validation errors", "Corrections", "Skips", "Field ID"]
            table = {
                "title": "Field-level interaction metrics",
                "columns": cols,
                "rows": [
                    [
                        _field_name(r),
                        form_name(r["form_code"]),
                        *([str(r[seg_col])] if seg_col else []),
                        *([version_label(r.get("form_version_id"))] if res.get("group_by_version") else []),
                        f"{r['applicable_n']:,}",
                        _sec(r["median_duration_ms"]),
                        _pct(r["validation_error_rate"]),
                        _pct(r["correction_rate"]),
                        _pct(r["skip_rate"]),
                        f"{r['form_code']}:{r['field_key']}",
                    ]
                    for r in rows[:8]
                ],
            }
            if res.get("friction_summary"):
                _add_caveat(res["friction_summary"].get("note"))
            follow_ups = [
                f"Why do engineers struggle with {_field_name(top)}?",
                f"How should we improve {form_name(top['form_code'])}?",
                "Where are engineers abandoning forms?",
            ]

        elif tname == "get_top_friction" and res.get("top_fields"):
            top_fields = res["top_fields"]
            first = top_fields[0]
            um = first["underlying_metrics"]
            excl = res.get("excluded_insufficient_data") or {}
            metric_cards = [
                {
                    "label": "Highest-friction field",
                    "value": _field_name(first),
                    "detail": f"{form_name(first['form_code'])} · score {first['friction_score']:.1f} of 100 · n = {um['applicable_n']:,}",
                },
                {
                    "label": "Main drivers",
                    "value": ", ".join(signal_label(d["signal"]) for d in first["primary_drivers"][:2]).capitalize() or "Mixed",
                    "detail": f"Validation errors {_pct(um['validation_error_rate'])} · corrections {_pct(um['correction_rate'])}",
                },
                {
                    "label": "Most common error",
                    "value": error_label(um.get("top_error_code")),
                    "detail": f"Median completion time {_sec(um['median_duration_ms'])}",
                },
                {
                    "label": "Fields ranked",
                    "value": str((res.get("friction_summary") or {}).get("eligible_count", len(top_fields))),
                    "detail": f"{excl.get('count', 0)} excluded (n < {min_sample_size})",
                },
            ]
            chart = {
                "title": "Top friction fields (relative score 0–100)",
                "subtitle": "Combines completion time, corrections, validation errors, skips and exits.",
                "unit": "score",
                "max_value": 100.0,
                "bars": [
                    {
                        "label": f"{_field_name(tf)} · {form_name(tf['form_code'])}",
                        "value": tf["friction_score"],
                        "display_value": f"{tf['friction_score']:.1f}",
                        "n": tf["underlying_metrics"]["applicable_n"],
                        "secondary": f"Errors {_pct(tf['underlying_metrics']['validation_error_rate'])} · Corrections {_pct(tf['underlying_metrics']['correction_rate'])} · Exits {_pct(tf['underlying_metrics']['exit_rate'])}",
                    }
                    for tf in top_fields[:6]
                ],
            }
            table = {
                "title": "Top friction points and underlying signals",
                "columns": ["Rank", "Field", "Form", "n", "Median time", "Validation errors", "Corrections", "Skips", "Exits", "Score", "Field ID"],
                "rows": [
                    [
                        str(tf["rank"]),
                        _field_name(tf),
                        form_name(tf["form_code"]),
                        f"{tf['underlying_metrics']['applicable_n']:,}",
                        _sec(tf["underlying_metrics"]["median_duration_ms"]),
                        _pct(tf["underlying_metrics"]["validation_error_rate"]),
                        _pct(tf["underlying_metrics"]["correction_rate"]),
                        _pct(tf["underlying_metrics"]["skip_rate"]),
                        _pct(tf["underlying_metrics"]["exit_rate"]),
                        f"{tf['friction_score']:.1f}",
                        f"{tf['form_code']}:{tf['field_key']}",
                    ]
                    for tf in top_fields[:8]
                ],
            }
            _add_caveat((res.get("friction_summary") or {}).get("note"))
            for tf in top_fields:
                if tf.get("caveat"):
                    _add_caveat(tf["caveat"])
            follow_ups = [
                f"Why do engineers struggle with {_field_name(first)}?",
                "What should we fix first?",
                "Where are engineers abandoning forms?",
            ]

        elif tname == "compare_customers" and res.get("customers"):
            custs = res["customers"]
            conf = res.get("confounding_assessment") or {}
            strat_by = res.get("stratify_by", "tap_changer_type")
            strat_label = strat_by.replace("_", " ")
            raw_hi = conf.get("raw_leader")
            raw_lo = conf.get("raw_lowest")
            raw_spread = conf.get("raw_abandonment_spread")
            adj_spread = conf.get("adjusted_abandonment_spread")
            name_by_id = {c["customer_id"]: c["customer_name"].replace(" (Synthetic)", "") for c in custs}
            by_cid = {c["customer_id"]: c for c in custs}
            hi_rate_str = format_rate_block(by_cid[raw_hi["customer_id"]]["abandonment"]) if raw_hi and raw_hi["customer_id"] in by_cid else (_pct(raw_hi["rate"]) if raw_hi else "—")
            lo_rate_str = format_rate_block(by_cid[raw_lo["customer_id"]]["abandonment"]) if raw_lo and raw_lo["customer_id"] in by_cid else (_pct(raw_lo["rate"]) if raw_lo else "—")
            metric_cards = [
                {
                    "label": "Asset-mix effect",
                    "value": "Partial confounding" if (conf.get("confounding_detected") and adj_spread is not None and adj_spread >= 0.03) else ("Confounding detected" if conf.get("confounding_detected") else "Not detected"),
                    "detail": (
                        f"Raw spread {raw_spread * 100:.1f} pp → adjusted {adj_spread * 100:.1f} pp ({strat_label})"
                        if raw_spread is not None and adj_spread is not None
                        else f"Checked by {strat_label}"
                    ),
                    "badge": "Residual gap remains" if (conf.get("confounding_detected") and adj_spread is not None and adj_spread >= 0.03) else ("Confounding check" if conf.get("confounding_detected") else None),
                },
                {
                    "label": "Highest raw abandonment",
                    "value": hi_rate_str,
                    "detail": f"{name_by_id.get(raw_hi['customer_id'], raw_hi['customer_id'])} · n = {raw_hi['n']:,} (unadjusted)" if raw_hi else "Insufficient eligible customers",
                },
                {
                    "label": "Lowest raw abandonment",
                    "value": lo_rate_str,
                    "detail": f"{name_by_id.get(raw_lo['customer_id'], raw_lo['customer_id'])} · n = {raw_lo['n']:,} (unadjusted)" if raw_lo else "Insufficient eligible customers",
                },
                {
                    "label": "Excluded (small sample)",
                    "value": str(len(conf.get("excluded_insufficient_data") or [])),
                    "detail": ", ".join(name_by_id.get(x["customer_id"], x["customer_id"]) for x in conf.get("excluded_insufficient_data") or []) or "None",
                },
            ]
            max_rate = max((c["abandonment_rate"] * 100 for c in custs), default=25.0) or 25.0
            chart = {
                "title": "Abandonment by customer: raw vs. asset-mix adjusted",
                "subtitle": f"Bars show raw abandonment; subtitles show rates standardized by {strat_label} (muted bars: n < {min_sample_size}).",
                "unit": "%",
                "max_value": max(25.0, round(max_rate + 5.0, 0)),
                "bars": [
                    {
                        "label": c["customer_name"].replace(" (Synthetic)", ""),
                        "value": round(c["abandonment_rate"] * 100, 2),
                        "display_value": format_rate_block(c["abandonment"]),
                        "n": c["submissions_n"],
                        "secondary": (
                            f"Asset-mix adjusted ({strat_label}): {_pct(c['asset_mix_standardized_abandonment_rate'])}"
                            if not c["insufficient_data"]
                            else f"Insufficient data (n = {c['submissions_n']} < {min_sample_size})"
                        ),
                        "muted": bool(c["insufficient_data"]),
                    }
                    for c in custs
                ],
            }
            table = {
                "title": "Customer comparison summary (raw vs. asset-mix adjusted)",
                "columns": ["Customer", "Sessions (n)", "Raw abandonment", f"Adjusted ({strat_label})", "Validation errors", "Status", "Customer ID"],
                "rows": [
                    [
                        c["customer_name"].replace(" (Synthetic)", ""),
                        f"{c['submissions_n']:,}",
                        format_rate_block(c["abandonment"]),
                        _pct(c["asset_mix_standardized_abandonment_rate"]),
                        format_rate_block(c["pooled_validation_error"]),
                        f"Insufficient (<{min_sample_size})" if c["insufficient_data"] else "Eligible",
                        c["customer_id"],
                    ]
                    for c in custs
                ],
            }
            _add_caveat(conf.get("summary"))
            form_hint = targs.get("form_code")
            follow_ups = [
                f"Where are engineers abandoning {form_name(form_hint)}?" if form_hint else "Where are engineers abandoning forms?",
                "Does device type affect completion time?",
            ]

        elif tname == "compare_form_versions":
            if res.get("comparison_available"):
                fs = res["form_summary"]
                deltas = res.get("shared_field_deltas") or []
                top_d = deltas[0] if deltas else None
                fc = res.get("form_code")
                va = version_label(res["version_a"]["form_version_id"])
                vb = version_label(res["version_b"]["form_version_id"])
                conf = res.get("confounding_checks") or {}
                obs_a = conf.get("observation_period_a") or {}
                obs_b = conf.get("observation_period_b") or {}
                win_a = f"{obs_a.get('start_date') or res['version_a']['effective_from']} to {obs_a.get('end_date') or res['version_a'].get('effective_to') or 'end'}"
                win_b = f"{obs_b.get('start_date') or res['version_b']['effective_from']} to {obs_b.get('end_date') or 'end'}"
                metric_cards = [
                    {
                        "label": "Validation error change",
                        "value": format_delta_block(fs["pooled_validation_error"]),
                        "detail": f"{format_rate_block(fs['pooled_validation_error']['version_a'])} ({va}, n={fs['submissions_n_a']:,}) → {format_rate_block(fs['pooled_validation_error']['version_b'])} ({vb}, n={fs['submissions_n_b']:,})",
                    },
                    {
                        "label": "Abandonment change",
                        "value": format_delta_block(fs["abandonment"]),
                        "detail": f"{format_rate_block(fs['abandonment']['version_a'])} ({va}) → {format_rate_block(fs['abandonment']['version_b'])} ({vb})",
                    },
                    {
                        "label": "Largest field shift",
                        "value": _field_name({"form_code": fc, **top_d}) if top_d else "—",
                        "detail": f"Validation errors {format_delta_block(top_d['validation_error'])}" if top_d else f"Added fields: {len(res.get('added_fields') or [])}",
                    },
                    {
                        "label": "Sample sizes & periods",
                        "value": f"{va}: {fs['submissions_n_a']:,} · {vb}: {fs['submissions_n_b']:,}",
                        "detail": f"{win_a} vs {win_b}",
                    },
                ]
                top_rows = deltas[:6]
                max_err = max(
                    [max(d["validation_error"]["version_a"]["rate"], d["validation_error"]["version_b"]["rate"]) * 100 for d in top_rows]
                    or [35.0]
                )
                chart = {
                    "title": f"{form_name(fc)}: validation error rate, {va} → {vb}",
                    "subtitle": f"Observed association across different periods ({win_a} vs {win_b}) — correlation, not proven causation.",
                    "unit": "%",
                    "max_value": max(10.0, round(max_err + 5.0, 0)),
                    "bars": [
                        {
                            "label": _field_name({"form_code": fc, **d}),
                            "value": round(d["validation_error"]["version_a"]["rate"] * 100, 2),
                            "display_value": f"{format_rate_block(d['validation_error']['version_a'])} → {format_rate_block(d['validation_error']['version_b'])}",
                            "n": d["applicable_n_a"],
                            "secondary": f"Change {format_delta_block(d['validation_error'])} · {va} n = {d['applicable_n_a']:,}, {vb} n = {d['applicable_n_b']:,}",
                            "muted": bool(d["insufficient_data"]),
                        }
                        for d in top_rows
                    ],
                }
                table = {
                    "title": "Shared field comparison",
                    "columns": ["Field", f"n ({va} / {vb})", f"Errors {va}", f"Errors {vb}", "Error change", "Median time change", "Field ID"],
                    "rows": [
                        [
                            _field_name({"form_code": fc, **d}),
                            f"{d['applicable_n_a']:,} / {d['applicable_n_b']:,}",
                            format_rate_block(d["validation_error"]["version_a"]),
                            format_rate_block(d["validation_error"]["version_b"]),
                            format_delta_block(d["validation_error"]),
                            format_duration_delta_ms(d.get("median_duration_delta_ms")),
                            d["field_key"],
                        ]
                        for d in deltas[:8]
                    ],
                }
                _add_caveat(conf.get("causation_caveat"))
                follow_ups = [
                    "Did overall usability change from September to October?",
                    f"What friction remains in {vb}?",
                    "Does this hold for each customer?",
                ]

        elif tname == "compare_time_periods" and res.get("period_a"):
            pa, pb, deltas = res["period_a"], res["period_b"], res["deltas"]
            conf = res.get("confounding_checks") or {}
            label_a = f"{pa['date_range']['start_date']} to {pa['date_range']['end_date']}"
            label_b = f"{pb['date_range']['start_date']} to {pb['date_range']['end_date']}"
            metric_cards = [
                {
                    "label": "Abandonment change",
                    "value": format_delta_block(deltas["abandonment_rate"]),
                    "detail": f"{format_rate_block(pa['abandonment'])} → {format_rate_block(pb['abandonment'])}",
                },
                {
                    "label": "Validation error change",
                    "value": format_delta_block(deltas["pooled_validation_error_rate"]),
                    "detail": f"{format_rate_block(pa['pooled_validation_error'])} → {format_rate_block(pb['pooled_validation_error'])}",
                },
                {
                    "label": "Sessions",
                    "value": f"A: {pa['submissions_n']:,} · B: {pb['submissions_n']:,}",
                    "detail": f"{label_a} vs {label_b}",
                },
                {
                    "label": "Form version changed",
                    "value": "Yes" if conf.get("version_changed") else "No",
                    "detail": ", ".join(version_label(v) for v in conf.get("versions_period_b") or []) or "—",
                },
            ]
            table = {
                "title": "Period comparison",
                "columns": ["Metric", f"Period A ({label_a})", f"Period B ({label_b})", "Change"],
                "rows": [
                    ["Sessions", f"{pa['submissions_n']:,}", f"{pb['submissions_n']:,}", f"{pb['submissions_n'] - pa['submissions_n']:+,d}"],
                    ["Abandonment rate", format_rate_block(pa["abandonment"]), format_rate_block(pb["abandonment"]), format_delta_block(deltas["abandonment_rate"])],
                    ["Validation error rate", format_rate_block(pa["pooled_validation_error"]), format_rate_block(pb["pooled_validation_error"]), format_delta_block(deltas["pooled_validation_error_rate"])],
                    ["Correction rate", format_rate_block(pa["pooled_correction"]), format_rate_block(pb["pooled_correction"]), format_delta_block(deltas["pooled_correction_rate"])],
                    ["Skip rate", format_rate_block(pa["pooled_skip"]), format_rate_block(pb["pooled_skip"]), format_delta_block(deltas["pooled_skip_rate"])],
                ],
            }
            _add_caveat(conf.get("causation_caveat"))
            follow_ups = [
                "Which fields changed the most between these periods?",
                "Is the change consistent across customers?",
            ]

        elif tname == "analyze_dropoffs" and res.get("summary"):
            s = res["summary"]
            by_field = res.get("by_field") or []
            by_stage = res.get("by_stage") or []
            top_f = by_field[0] if by_field else None
            top_stage = by_stage[0] if by_stage else None
            metric_cards = [
                {
                    "label": "Abandonment rate",
                    "value": format_rate_block(s["abandonment"]),
                    "detail": f"{s['abandoned_submissions']:,} of {s['total_submissions']:,} sessions (95% CI {_pct(s['abandonment']['ci_95'][0])}–{_pct(s['abandonment']['ci_95'][1])})",
                },
                {
                    "label": "Top last-interacted field",
                    "value": _field_name(top_f) if top_f else "None",
                    "detail": f"{form_name(top_f['form_code'])} · {top_f['exit_count']} exits ({format_rate_block(top_f['exit'])} of viewers; not necessarily cause)" if top_f else "No exits",
                },
                {
                    "label": "Top exit stage",
                    "value": top_stage["page_key"].replace("_", " ").capitalize() if top_stage else "—",
                    "detail": f"{form_name(top_stage['form_code'])} · {top_stage['exit_count']} exits ({_pct(top_stage['abandonment_share'])} of all abandonments)" if top_stage else "—",
                },
                {
                    "label": "Median progress at exit",
                    "value": _pct(s.get("median_progress_at_abandonment")),
                    "detail": "Share of applicable fields completed before leaving",
                },
            ]
            if by_field:
                max_exits = max(f["exit_count"] for f in by_field[:6]) or 1
                chart = {
                    "title": "Last-interacted fields in abandoned sessions (exit count)",
                    "subtitle": "Last field interacted with before abandonment — indicates where sessions ended, not necessarily the cause.",
                    "unit": "exits",
                    "max_value": float(max_exits),
                    "bars": [
                        {
                            "label": f"{_field_name(f)} · {form_name(f['form_code'])}",
                            "value": float(f["exit_count"]),
                            "display_value": f"{f['exit_count']} ({format_rate_block(f['exit'])})",
                            "n": f["viewed_n"],
                            "secondary": f"{_pct(f['abandonment_share'])} of all abandonments · stage: {f['page_key'].replace('_', ' ')}",
                            "muted": bool(f["insufficient_data"]),
                        }
                        for f in by_field[:6]
                    ],
                }
                table = {
                    "title": "Drop-off hotspots by last-interacted field",
                    "columns": ["Field", "Form", "Stage", "Viewed (n)", "Exits", "Share of abandonments", "Last-interacted exit rate", "Field ID"],
                    "rows": [
                        [
                            _field_name(f),
                            form_name(f["form_code"]),
                            f["page_key"].replace("_", " "),
                            f"{f['viewed_n']:,}",
                            str(f["exit_count"]),
                            _pct(f["abandonment_share"]),
                            format_rate_block(f["exit"]),
                            f"{f['form_code']}:{f['field_key']}",
                        ]
                        for f in by_field[:8]
                    ],
                }
            follow_ups = [
                f"Why do engineers leave at {_field_name(top_f)}?" if top_f else "Which forms have the most friction?",
                "Does this differ by customer?",
                "What should we fix first?",
            ]

        elif tname == "get_improvement_recommendations":
            recs = res.get("recommendations") or []
            if res.get("insufficient_data"):
                metric_cards = [
                    {
                        "label": "Matching Submissions",
                        "value": str(res.get("total_submissions", 0)),
                        "detail": f"Below the minimum sample size of {min_sample_size}",
                        "badge": "Insufficient data",
                    }
                ]
                _add_caveat(res.get("limitation"))
            elif recs:
                metric_cards = [
                    {
                        "label": "Top priority",
                        "value": _humanize_title(recs[0]["title"], recs[0].get("scope") or {}),
                        "detail": f"{category_label(recs[0]['category'])} · {_format_scope(recs[0].get('scope') or {})}",
                    },
                    {
                        "label": "Recommendations",
                        "value": str(len(recs)),
                        "detail": f"Based on {res.get('total_submissions', 0):,} sessions",
                    },
                ]
                table = {
                    "title": "Prioritised recommendations",
                    "columns": ["Priority", "Recommendation", "Where", "Theme", "ID"],
                    "rows": [
                        [
                            f"#{r['priority_rank']}",
                            _humanize_title(r["title"], r.get("scope") or {}),
                            _format_scope(r.get("scope") or {}),
                            category_label(r["category"]),
                            r["id"],
                        ]
                        for r in recs[:6]
                    ],
                }
                follow_ups = [
                    "What evidence supports the top recommendation?",
                    "Which fields have the highest validation error rates?",
                ]

    return {
        "metric_cards": metric_cards[:4],
        "chart": chart,
        "table": table,
        "provenance": {
            "is_synthetic": is_synthetic,
            "date_range": date_range,
            "form_versions_included": sorted(form_versions),
            "min_sample_size": min_sample_size,
            "tools_used": tools_used,
            "caveats": caveats,
        },
        "follow_up_suggestions": follow_ups[:3],
    }
