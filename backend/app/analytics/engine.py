"""Deterministic form-usability analytics engine over analytics.db.

All metric calculations happen here in Python and SQL. No LLM generates or
estimates numbers, no query touches responses.db, and no query exposes
individual engineer identities.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import asdict
from datetime import datetime
from statistics import mean, median
from typing import Any, Sequence

from app.analytics.definitions import (
    DEFAULT_FRICTION_WEIGHTS,
    METRIC_DEFINITIONS,
    MIN_SAMPLE_SIZE,
    compute_composite_friction,
    wilson_ci,
)
from app.analytics.filters import (
    BOUNDARY_NOTICE,
    AnalyticsFilters,
    build_response_meta,
    build_where,
    get_dataset_metadata,
    parse_iso_date,
    validate_min_n,
)

VALID_SEGMENT_BY = frozenset({"device_type", "experience_band", "tap_changer_type"})
VALID_STRATIFY_BY = frozenset(
    {"tap_changer_type", "transformer_class", "winding_count", "phases", "preservation_system"}
)
VALID_FIELD_SORT_BY = frozenset(
    {
        "friction_score",
        "median_duration_ms",
        "correction_rate",
        "validation_error_rate",
        "skip_rate",
        "exit_rate",
        "applicable_n",
    }
)

CAUSATION_CAVEAT = (
    "Observed differences coincide with the compared version or time window across different "
    "observation periods and unequal sample sizes, and reflect correlation in observational "
    "interaction data — not proven causation. Shifts in customer, engineer, device, and "
    "asset-configuration mix may also contribute."
)


def _exact_rate(block: dict[str, Any]) -> float:
    den = block.get("denominator")
    num = block.get("numerator")
    if isinstance(den, (int, float)) and den > 0 and isinstance(num, (int, float)):
        return float(num) / float(den)
    return float(block.get("rate") or 0.0)


def _parse_iso_ms(ts: str) -> int:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return int(round(dt.timestamp() * 1000))


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    pos = (len(s) - 1) * pct
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(s[lo])
    frac = pos - lo
    return float(s[lo] + frac * (s[hi] - s[lo]))


def _rate_block(num: int, den: int) -> dict[str, Any]:
    if den <= 0:
        return {"numerator": num, "denominator": den, "rate": 0.0, "ci_95": [0.0, 0.0]}
    lo, hi = wilson_ci(num, den)
    return {
        "numerator": num,
        "denominator": den,
        "rate": round(num / den, 4),
        "ci_95": [round(lo, 4), round(hi, 4)],
    }


def _duration_summary(durations_ms: Sequence[int]) -> dict[str, Any]:
    if not durations_ms:
        return {
            "completed_n": 0,
            "median_ms": None,
            "mean_ms": None,
            "p90_ms": None,
            "median_seconds": None,
            "mean_seconds": None,
            "p90_seconds": None,
        }
    med = float(median(durations_ms))
    avg = float(mean(durations_ms))
    p90 = float(_percentile(durations_ms, 0.90) or med)
    return {
        "completed_n": len(durations_ms),
        "median_ms": round(med, 1),
        "mean_ms": round(avg, 1),
        "p90_ms": round(p90, 1),
        "median_seconds": round(med / 1000.0, 2),
        "mean_seconds": round(avg / 1000.0, 2),
        "p90_seconds": round(p90 / 1000.0, 2),
    }


def _mix_shares(rows: Sequence[sqlite3.Row], key: str) -> dict[str, float]:
    total = len(rows)
    if total == 0:
        return {}
    counts: dict[str, int] = {}
    for r in rows:
        val = str(r[key])
        counts[val] = counts.get(val, 0) + 1
    return {k: round(v / total, 4) for k, v in sorted(counts.items())}


def get_metadata(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return synthetic dataset metadata, customers, forms/versions, and metric definitions."""
    ds_meta = get_dataset_metadata(conn)
    customers = [
        dict(r)
        for r in conn.execute(
            "SELECT customer_id, name, segment, region, onboarded_on FROM customers ORDER BY customer_id"
        ).fetchall()
    ]
    forms = [
        dict(r)
        for r in conn.execute(
            "SELECT form_id, form_code, name, category, description FROM inspection_forms ORDER BY form_id"
        ).fetchall()
    ]
    versions = [
        dict(r)
        for r in conn.execute(
            """
            SELECT form_version_id, form_id, version_number, effective_from, effective_to, change_summary
            FROM form_versions
            ORDER BY form_id, version_number
            """
        ).fetchall()
    ]
    versions_by_form: dict[str, list[dict[str, Any]]] = {}
    for v in versions:
        versions_by_form.setdefault(v["form_id"], []).append(v)
    for f in forms:
        f["versions"] = versions_by_form.get(f["form_id"], [])

    return {
        "dataset": {
            "is_synthetic": ds_meta.get("is_synthetic", "true") == "true",
            "generator_version": ds_meta.get("generator_version"),
            "random_seed": ds_meta.get("random_seed"),
            "coverage_start": ds_meta.get("coverage_start"),
            "coverage_end": ds_meta.get("coverage_end"),
        },
        "customers": customers,
        "forms": forms,
        "filter_options": {
            "device_types": ["mobile", "tablet"],
            "experience_bands": ["lt_1y", "1_3y", "gt_3y"],
            "tap_changer_types": ["none", "off_circuit", "on_load"],
            "winding_counts": [2, 3],
            "stratify_by": sorted(VALID_STRATIFY_BY),
            "segment_by": sorted(VALID_SEGMENT_BY),
            "field_sort_by": sorted(VALID_FIELD_SORT_BY),
        },
        "min_sample_size": MIN_SAMPLE_SIZE,
        "default_friction_weights": DEFAULT_FRICTION_WEIGHTS,
        "metric_definitions": {k: asdict(v) for k, v in METRIC_DEFINITIONS.items()},
        "boundary_notice": BOUNDARY_NOTICE,
    }


def get_field_analytics(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
    *,
    group_by_version: bool = False,
    field_key: str | None = None,
    segment_by: str | None = None,
    sort_by: str = "friction_score",
    limit: int | None = None,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Field-level completion time, correction, validation error, skip, exit, and friction."""
    min_n = validate_min_n(min_n)
    if segment_by is not None and segment_by not in VALID_SEGMENT_BY:
        raise ValueError(
            f"Invalid segment_by '{segment_by}': expected one of {sorted(VALID_SEGMENT_BY)}"
        )
    if sort_by not in VALID_FIELD_SORT_BY:
        raise ValueError(
            f"Invalid sort_by '{sort_by}': expected one of {sorted(VALID_FIELD_SORT_BY)}"
        )
    if limit is not None and limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")

    where_sql, params = build_where(filters)
    extra_clause = ""
    extra_params: list[Any] = []
    if field_key is not None:
        extra_clause = (" AND " if where_sql else "WHERE ") + "field_key = ?"
        extra_params.append(field_key)

    group_cols = ["form_code", "field_key"]
    if group_by_version:
        group_cols.append("form_version_id")
    if segment_by is not None:
        group_cols.append(segment_by)

    group_sql = ", ".join(group_cols)
    agg_rows = conn.execute(
        f"""
        SELECT
          {group_sql},
          MIN(field_label)             AS field_label,
          MIN(field_type)              AS field_type,
          MIN(page_key)                AS page_key,
          MIN(display_order)           AS display_order,
          MAX(is_required)             AS is_required,
          MAX(captures_measurement)    AS captures_measurement,
          COUNT(*)                     AS applicable_n,
          SUM(viewed)                  AS viewed_n,
          SUM(started)                 AS attempted_n,
          SUM(completed)               AS completed_n,
          SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) AS corrected_instances_n,
          SUM(n_corrections)           AS total_corrections,
          SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) AS error_instances_n,
          SUM(n_validation_errors)     AS total_validation_errors,
          SUM(final_skipped)           AS final_skipped_n,
          SUM(deferred)                AS deferred_n,
          SUM(is_exit_point)           AS exit_n
        FROM v_field_instances
        {where_sql}{extra_clause}
        GROUP BY {group_sql}
        """,
        params + extra_params,
    ).fetchall()

    # Completion durations per group
    dur_where = f"{where_sql}{extra_clause}"
    dur_where += " AND completion_ms IS NOT NULL" if dur_where else "WHERE completion_ms IS NOT NULL"
    dur_rows = conn.execute(
        f"SELECT {group_sql}, completion_ms FROM v_field_instances {dur_where}",
        params + extra_params,
    ).fetchall()
    durs_by_key: dict[tuple[Any, ...], list[int]] = {}
    for dr in dur_rows:
        gk = tuple(dr[c] for c in group_cols)
        durs_by_key.setdefault(gk, []).append(int(dr["completion_ms"]))

    # Hidden & undetermined counts (reported separately; never in denominators)
    vs_where_sql, vs_params = build_where(filters, alias="vs")
    sf_extra = ""
    sf_params: list[Any] = list(vs_params)
    if field_key is not None:
        sf_extra = " AND ff.field_key = ?"
        sf_params.append(field_key)
    sf_group_exprs = [
        "vs.form_code" if c == "form_code" else ("ff.field_key" if c == "field_key" else f"vs.{c}")
        for c in group_cols
    ]
    sf_group_sql = ", ".join(sf_group_exprs)
    sf_where_prefix = f"{vs_where_sql} AND" if vs_where_sql else "WHERE"
    non_app_rows = conn.execute(
        f"""
        SELECT
          {sf_group_sql},
          SUM(CASE WHEN sf.applicability = 'hidden' THEN 1 ELSE 0 END)       AS hidden_n,
          SUM(CASE WHEN sf.applicability = 'undetermined' THEN 1 ELSE 0 END) AS undetermined_n
        FROM submission_fields sf
        JOIN form_fields ff   ON ff.field_id      = sf.field_id
        JOIN v_submissions vs ON vs.submission_id = sf.submission_id
        {sf_where_prefix} sf.applicability != 'applicable'{sf_extra}
        GROUP BY {sf_group_sql}
        """,
        sf_params,
    ).fetchall()
    non_app_by_key: dict[tuple[Any, ...], tuple[int, int]] = {}
    for nr in non_app_rows:
        gk = tuple(nr[c] for c in group_cols)
        non_app_by_key[gk] = (int(nr["hidden_n"]), int(nr["undetermined_n"]))

    # Error-code breakdown
    err_rows = conn.execute(
        f"""
        SELECT
          {sf_group_sql},
          e.error_code,
          COUNT(*) AS cnt
        FROM analytics_events e
        JOIN form_fields ff   ON ff.field_id      = e.field_id
        JOIN v_submissions vs ON vs.submission_id = e.submission_id
        {sf_where_prefix} e.event_type = 'validation_error'{sf_extra}
        GROUP BY {sf_group_sql}, e.error_code
        """,
        sf_params,
    ).fetchall()
    err_codes_by_key: dict[tuple[Any, ...], dict[str, int]] = {}
    for er in err_rows:
        gk = tuple(er[c] for c in group_cols)
        err_codes_by_key.setdefault(gk, {})[er["error_code"]] = int(er["cnt"])

    items: list[dict[str, Any]] = []
    for r in agg_rows:
        gk = tuple(r[c] for c in group_cols)
        app_n = int(r["applicable_n"])
        viewed_n = int(r["viewed_n"])
        attempted_n = int(r["attempted_n"])
        completed_n = int(r["completed_n"])
        corr_inst = int(r["corrected_instances_n"])
        tot_corr = int(r["total_corrections"])
        err_inst = int(r["error_instances_n"])
        tot_err = int(r["total_validation_errors"])
        skip_n = int(r["final_skipped_n"])
        def_n = int(r["deferred_n"])
        exit_n = int(r["exit_n"])
        hidden_n, undet_n = non_app_by_key.get(gk, (0, 0))

        dur_stats = _duration_summary(durs_by_key.get(gk, []))
        corr_blk = _rate_block(corr_inst, completed_n)
        err_blk = _rate_block(err_inst, attempted_n)
        skip_blk = _rate_block(skip_n, viewed_n)
        exit_blk = _rate_block(exit_n, viewed_n)

        item: dict[str, Any] = {
            "form_code": r["form_code"],
            "field_key": r["field_key"],
            "field_label": r["field_label"],
            "field_type": r["field_type"],
            "page_key": r["page_key"],
            "display_order": int(r["display_order"]),
            "is_required": bool(r["is_required"]),
            "captures_measurement": bool(r["captures_measurement"]),
            "applicable_n": app_n,
            "hidden_n": hidden_n,
            "undetermined_n": undet_n,
            "viewed_n": viewed_n,
            "attempted_n": attempted_n,
            "completed_n": completed_n,
            "median_duration_ms": dur_stats["median_ms"],
            "mean_duration_ms": dur_stats["mean_ms"],
            "p90_duration_ms": dur_stats["p90_ms"],
            "completion_time": dur_stats,
            "correction_rate": corr_blk["rate"],
            "correction": corr_blk | {
                "numerator_unit": "completed_field_instances_with_correction",
                "total_corrections": tot_corr,
                "total_corrections_unit": "field_corrected_events",
                "corrections_per_completed": round(tot_corr / completed_n, 4) if completed_n > 0 else 0.0,
            },
            "validation_error_rate": err_blk["rate"],
            "validation_error": err_blk | {
                "numerator_unit": "attempted_field_instances_with_error",
                "total_errors": tot_err,
                "total_errors_unit": "validation_error_events",
                "errors_per_attempted": round(tot_err / attempted_n, 4) if attempted_n > 0 else 0.0,
                "error_code_breakdown": err_codes_by_key.get(gk, {}),
                "error_code_breakdown_unit": "validation_error_events",
            },
            "skip_rate": skip_blk["rate"],
            "skip": skip_blk | {
                "deferred_n": def_n,
                "deferred_rate": round(def_n / viewed_n, 4) if viewed_n > 0 else 0.0,
            },
            "exit_rate": exit_blk["rate"],
            "exit": exit_blk,
        }
        if group_by_version:
            item["form_version_id"] = r["form_version_id"]
        if segment_by is not None:
            item[segment_by] = r[segment_by]
            item["insufficient_data"] = app_n < min_n
        items.append(item)

    friction_meta: dict[str, Any] | None = None
    if segment_by is None:
        friction_res = compute_composite_friction(items, min_n=min_n)
        all_rows = friction_res["ranked_items"] + friction_res["insufficient_items"]
        friction_meta = {
            "is_relative": friction_res["is_relative"],
            "note": friction_res["note"],
            "weights": friction_res["weights"],
            "eligible_count": friction_res["eligible_count"],
            "insufficient_count": friction_res["insufficient_count"],
        }
    else:
        all_rows = items

    def _sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
        if sort_by == "friction_score" and segment_by is None:
            if row.get("insufficient_data"):
                return (1, 0.0, -int(row["applicable_n"]))
            return (0, -float(row.get("friction_score") or 0.0), -int(row["applicable_n"]))
        val = row.get(sort_by)
        if val is None:
            return (1, 0.0, -int(row["applicable_n"]))
        return (0, -float(val), -int(row["applicable_n"]))

    all_rows.sort(key=_sort_key)
    if limit is not None:
        all_rows = all_rows[:limit]

    return {
        "meta": build_response_meta(
            conn,
            filters,
            metric_keys=(
                "field_completion_time",
                "correction_rate",
                "validation_error_rate",
                "skip_rate",
                "field_exit_rate",
                "composite_friction_score",
            ),
            min_n=min_n,
        ),
        "group_by_version": group_by_version,
        "segment_by": segment_by,
        "sort_by": sort_by,
        "friction_summary": friction_meta,
        "fields": all_rows,
    }


def get_form_analytics(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
    *,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Form-level submission volume, completion/abandonment rates, pooled metrics, and ranking."""
    min_n = validate_min_n(min_n)
    where_sql, params = build_where(filters)

    sub_rows = conn.execute(
        f"""
        SELECT submission_id, form_code, form_name, form_version_id, started_at, ended_at, status
        FROM v_submissions
        {where_sql}
        """,
        params,
    ).fetchall()

    # Count applicable fields per submission to normalize completion time for asset configuration
    app_per_sub = {
        r["submission_id"]: int(r["n_app"])
        for r in conn.execute(
            f"SELECT submission_id, COUNT(*) AS n_app FROM v_field_instances {where_sql} GROUP BY submission_id",
            params,
        ).fetchall()
    }

    pooled_rows = {
        r["form_code"]: r
        for r in conn.execute(
            f"""
            SELECT
              form_code,
              COUNT(*)                     AS applicable_instances_n,
              SUM(viewed)                  AS viewed_n,
              SUM(started)                 AS attempted_n,
              SUM(completed)               AS completed_n,
              SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) AS corrected_instances_n,
              SUM(n_corrections)           AS total_corrections,
              SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) AS error_instances_n,
              SUM(n_validation_errors)     AS total_validation_errors,
              SUM(final_skipped)           AS final_skipped_n,
              SUM(deferred)                AS deferred_n
            FROM v_field_instances
            {where_sql}
            GROUP BY form_code
            """,
            params,
        ).fetchall()
    }

    vs_where, vs_params = build_where(filters, alias="vs")
    sf_prefix = f"{vs_where} AND" if vs_where else "WHERE"
    non_app_by_form = {
        r["form_code"]: (int(r["hidden_n"]), int(r["undetermined_n"]))
        for r in conn.execute(
            f"""
            SELECT
              vs.form_code,
              SUM(CASE WHEN sf.applicability = 'hidden' THEN 1 ELSE 0 END)       AS hidden_n,
              SUM(CASE WHEN sf.applicability = 'undetermined' THEN 1 ELSE 0 END) AS undetermined_n
            FROM submission_fields sf
            JOIN v_submissions vs ON vs.submission_id = sf.submission_id
            {sf_prefix} sf.applicability != 'applicable'
            GROUP BY vs.form_code
            """,
            vs_params,
        ).fetchall()
    }

    by_form: dict[str, dict[str, Any]] = {}
    for s in sub_rows:
        fc = s["form_code"]
        bucket = by_form.setdefault(
            fc,
            {
                "form_code": fc,
                "form_name": s["form_name"],
                "versions": set(),
                "submissions_n": 0,
                "submitted_n": 0,
                "abandoned_n": 0,
                "submitted_durations_ms": [],
                "duration_per_field_ms": [],
                "applicable_counts": [],
            },
        )
        bucket["versions"].add(s["form_version_id"])
        bucket["submissions_n"] += 1
        n_app = app_per_sub.get(s["submission_id"], 0)
        bucket["applicable_counts"].append(n_app)
        if s["status"] == "submitted":
            bucket["submitted_n"] += 1
            dur_ms = max(0, _parse_iso_ms(s["ended_at"]) - _parse_iso_ms(s["started_at"]))
            bucket["submitted_durations_ms"].append(dur_ms)
            if n_app > 0:
                bucket["duration_per_field_ms"].append(dur_ms / n_app)
        else:
            bucket["abandoned_n"] += 1

    form_items: list[dict[str, Any]] = []
    for fc in sorted(by_form):
        b = by_form[fc]
        sub_n = b["submissions_n"]
        comp_blk = _rate_block(b["submitted_n"], sub_n)
        aband_blk = _rate_block(b["abandoned_n"], sub_n)
        p = pooled_rows.get(fc)
        viewed_n = int(p["viewed_n"]) if p else 0
        attempted_n = int(p["attempted_n"]) if p else 0
        completed_n = int(p["completed_n"]) if p else 0
        corr_inst = int(p["corrected_instances_n"]) if p else 0
        err_inst = int(p["error_instances_n"]) if p else 0
        skip_n = int(p["final_skipped_n"]) if p else 0

        corr_blk = _rate_block(corr_inst, completed_n)
        err_blk = _rate_block(err_inst, attempted_n)
        skip_blk = _rate_block(skip_n, viewed_n)

        med_form_ms = round(float(median(b["submitted_durations_ms"])), 1) if b["submitted_durations_ms"] else None
        mean_form_ms = round(float(mean(b["submitted_durations_ms"])), 1) if b["submitted_durations_ms"] else None
        med_per_field_ms = round(float(median(b["duration_per_field_ms"])), 1) if b["duration_per_field_ms"] else None
        med_app_fields = round(float(median(b["applicable_counts"])), 1) if b["applicable_counts"] else 0.0
        hidden_n, undet_n = non_app_by_form.get(fc, (0, 0))

        form_items.append(
            {
                "form_code": fc,
                "form_name": b["form_name"],
                "form_versions": sorted(b["versions"]),
                "applicable_n": sub_n,  # sample size for form-level min_n eligibility
                "submissions_n": sub_n,
                "submitted_n": b["submitted_n"],
                "abandoned_n": b["abandoned_n"],
                "completion_rate": comp_blk["rate"],
                "completion": comp_blk,
                "abandonment_rate": aband_blk["rate"],
                "abandonment": aband_blk,
                "median_form_duration_ms": med_form_ms,
                "mean_form_duration_ms": mean_form_ms,
                "median_duration_ms": med_per_field_ms,  # used as time_index input in composite friction
                "median_duration_per_field_ms": med_per_field_ms,
                "median_applicable_fields": med_app_fields,
                "applicable_instances_n": int(p["applicable_instances_n"]) if p else 0,
                "hidden_instances_n": hidden_n,
                "undetermined_instances_n": undet_n,
                "correction_rate": corr_blk["rate"],
                "pooled_correction": corr_blk,
                "validation_error_rate": err_blk["rate"],
                "pooled_validation_error": err_blk,
                "skip_rate": skip_blk["rate"],
                "pooled_skip": skip_blk,
            }
        )

    friction_res = compute_composite_friction(form_items, min_n=min_n)
    ranked_forms = friction_res["ranked_items"] + friction_res["insufficient_items"]

    return {
        "meta": build_response_meta(
            conn,
            filters,
            metric_keys=(
                "form_abandonment_rate",
                "field_completion_time",
                "correction_rate",
                "validation_error_rate",
                "skip_rate",
                "composite_friction_score",
            ),
            min_n=min_n,
        ),
        "total_submissions": len(sub_rows),
        "friction_summary": {
            "is_relative": friction_res["is_relative"],
            "note": (
                friction_res["note"]
                + " With at most five forms, percentile ranks are coarse; lead with the underlying rates."
            ),
            "weights": friction_res["weights"],
            "eligible_count": friction_res["eligible_count"],
            "insufficient_count": friction_res["insufficient_count"],
        },
        "forms": ranked_forms,
    }


def get_customer_comparison(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
    *,
    stratify_by: str = "tap_changer_type",
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Compare customers on usability metrics while adjusting for transformer asset mix."""
    min_n = validate_min_n(min_n)
    if stratify_by not in VALID_STRATIFY_BY:
        raise ValueError(
            f"Invalid stratify_by '{stratify_by}': expected one of {sorted(VALID_STRATIFY_BY)}"
        )

    where_sql, params = build_where(filters)
    cust_rows = conn.execute(
        "SELECT customer_id, name, segment, region FROM customers ORDER BY customer_id"
    ).fetchall()
    tx_counts = {
        r["customer_id"]: int(r["cnt"])
        for r in conn.execute(
            "SELECT customer_id, COUNT(*) AS cnt FROM transformers GROUP BY customer_id"
        ).fetchall()
    }

    sub_rows = conn.execute(
        f"""
        SELECT
          submission_id, customer_id, status, device_type,
          tap_changer_type, transformer_class, winding_count, phases, preservation_system
        FROM v_submissions
        {where_sql}
        """,
        params,
    ).fetchall()

    pooled_by_cust = {
        r["customer_id"]: r
        for r in conn.execute(
            f"""
            SELECT
              customer_id,
              COUNT(*) AS applicable_instances_n,
              SUM(viewed) AS viewed_n,
              SUM(started) AS attempted_n,
              SUM(completed) AS completed_n,
              SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) AS corr_n,
              SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) AS err_n,
              SUM(final_skipped) AS skip_n
            FROM v_field_instances
            {where_sql}
            GROUP BY customer_id
            """,
            params,
        ).fetchall()
    }

    strat_field_rows = {
        (str(r["stratum"]), r["customer_id"]): r
        for r in conn.execute(
            f"""
            SELECT
              {stratify_by} AS stratum,
              customer_id,
              SUM(viewed) AS viewed_n,
              SUM(started) AS attempted_n,
              SUM(completed) AS completed_n,
              SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) AS corr_n,
              SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) AS err_n
            FROM v_field_instances
            {where_sql}
            GROUP BY {stratify_by}, customer_id
            """,
            params,
        ).fetchall()
    }

    subs_by_cust: dict[str, list[sqlite3.Row]] = {}
    subs_by_stratum_cust: dict[tuple[str, str], list[sqlite3.Row]] = {}
    stratum_totals: dict[str, int] = {}

    for s in sub_rows:
        cid = s["customer_id"]
        st = str(s[stratify_by])
        subs_by_cust.setdefault(cid, []).append(s)
        subs_by_stratum_cust.setdefault((st, cid), []).append(s)
        stratum_totals[st] = stratum_totals.get(st, 0) + 1

    total_subs = len(sub_rows)
    stratum_weights = {
        st: (cnt / total_subs) if total_subs > 0 else 0.0
        for st, cnt in sorted(stratum_totals.items())
    }

    customers_out: list[dict[str, Any]] = []
    for c in cust_rows:
        cid = c["customer_id"]
        if filters.customer_id is not None and cid != filters.customer_id:
            continue
        c_subs = subs_by_cust.get(cid, [])
        n = len(c_subs)
        abandoned_n = sum(1 for r in c_subs if r["status"] == "abandoned")
        submitted_n = n - abandoned_n
        comp_blk = _rate_block(submitted_n, n)
        aband_blk = _rate_block(abandoned_n, n)

        p = pooled_by_cust.get(cid)
        err_blk = _rate_block(int(p["err_n"]), int(p["attempted_n"])) if p else _rate_block(0, 0)
        corr_blk = _rate_block(int(p["corr_n"]), int(p["completed_n"])) if p else _rate_block(0, 0)
        skip_blk = _rate_block(int(p["skip_n"]), int(p["viewed_n"])) if p else _rate_block(0, 0)

        # Direct standardization over observed strata of stratify_by
        covered_w = 0.0
        weighted_rate_sum = 0.0
        small_strata: list[str] = []
        for st, w in stratum_weights.items():
            st_rows = subs_by_stratum_cust.get((st, cid), [])
            if st_rows:
                st_aband = sum(1 for r in st_rows if r["status"] == "abandoned")
                weighted_rate_sum += w * (st_aband / len(st_rows))
                covered_w += w
                if len(st_rows) < min_n:
                    small_strata.append(st)

        adj_rate = round(weighted_rate_sum / covered_w, 4) if covered_w > 0 else None

        customers_out.append(
            {
                "customer_id": cid,
                "customer_name": c["name"],
                "segment": c["segment"],
                "region": c["region"],
                "transformer_count": tx_counts.get(cid, 0),
                "submissions_n": n,
                "submitted_n": submitted_n,
                "abandoned_n": abandoned_n,
                "insufficient_data": n < min_n,
                "completion": comp_blk,
                "abandonment_rate": aband_blk["rate"],
                "abandonment": aband_blk,
                "asset_mix_standardized_abandonment_rate": adj_rate,
                "standardization_covered_weight": round(covered_w, 4),
                "small_strata_in_standardization": small_strata,
                "pooled_validation_error": err_blk,
                "pooled_correction": corr_blk,
                "pooled_skip": skip_blk,
                "asset_mix": {
                    "tap_changer_type": _mix_shares(c_subs, "tap_changer_type"),
                    "winding_count": _mix_shares(c_subs, "winding_count"),
                    "transformer_class": _mix_shares(c_subs, "transformer_class"),
                    "phases": _mix_shares(c_subs, "phases"),
                    "device_type": _mix_shares(c_subs, "device_type"),
                },
            }
        )

    stratified_out: list[dict[str, Any]] = []
    for st in sorted(stratum_totals):
        per_cust: list[dict[str, Any]] = []
        for c in customers_out:
            cid = c["customer_id"]
            st_rows = subs_by_stratum_cust.get((st, cid), [])
            st_n = len(st_rows)
            if st_n == 0:
                continue
            st_ab = sum(1 for r in st_rows if r["status"] == "abandoned")
            ab_blk = _rate_block(st_ab, st_n)
            sf_r = strat_field_rows.get((st, cid))
            st_err = _rate_block(int(sf_r["err_n"]), int(sf_r["attempted_n"])) if sf_r else _rate_block(0, 0)
            st_corr = _rate_block(int(sf_r["corr_n"]), int(sf_r["completed_n"])) if sf_r else _rate_block(0, 0)
            per_cust.append(
                {
                    "customer_id": cid,
                    "customer_name": c["customer_name"],
                    "submissions_n": st_n,
                    "abandoned_n": st_ab,
                    "insufficient_data": st_n < min_n,
                    "abandonment_rate": ab_blk["rate"],
                    "abandonment": ab_blk,
                    "pooled_validation_error": st_err,
                    "pooled_correction": st_corr,
                }
            )
        stratified_out.append(
            {
                "stratum": st,
                "pooled_weight": round(stratum_weights[st], 4),
                "total_submissions": stratum_totals[st],
                "customers": per_cust,
            }
        )

    # Confounding assessment across eligible customers (submissions_n >= min_n)
    eligible = [c for c in customers_out if not c["insufficient_data"]]
    confounding: dict[str, Any] = {
        "stratify_by": stratify_by,
        "confounding_detected": False,
        "eligible_customers": [c["customer_id"] for c in eligible],
        "excluded_insufficient_data": [
            {"customer_id": c["customer_id"], "submissions_n": c["submissions_n"]}
            for c in customers_out
            if c["insufficient_data"]
        ],
    }

    if len(eligible) >= 2:
        raw_sorted = sorted(eligible, key=lambda c: _exact_rate(c["abandonment"]), reverse=True)
        raw_high = raw_sorted[0]
        raw_low = raw_sorted[-1]
        raw_spread = round(_exact_rate(raw_high["abandonment"]) - _exact_rate(raw_low["abandonment"]), 4)

        adj_vals = [
            c["asset_mix_standardized_abandonment_rate"]
            for c in eligible
            if c["asset_mix_standardized_abandonment_rate"] is not None
        ]
        adj_spread = round(max(adj_vals) - min(adj_vals), 4) if len(adj_vals) >= 2 else None

        # Check asset mix disparity across eligible customers on the chosen dimension
        max_mix_diff = 0.0
        max_mix_stratum: str | None = None
        for st in stratum_totals:
            shares = [c["asset_mix"].get(stratify_by, {}).get(st, 0.0) for c in eligible]
            diff = max(shares) - min(shares)
            if diff > max_mix_diff:
                max_mix_diff = diff
                max_mix_stratum = st

        # Check raw_high vs raw_low inside the dominant high-risk stratum (where both have n >= min_n)
        strat_comparison = None
        for sb in stratified_out:
            by_cid = {x["customer_id"]: x for x in sb["customers"] if not x["insufficient_data"]}
            if raw_high["customer_id"] in by_cid and raw_low["customer_id"] in by_cid:
                hi_st = by_cid[raw_high["customer_id"]]
                lo_st = by_cid[raw_low["customer_id"]]
                candidate = {
                    "stratum": sb["stratum"],
                    "raw_leader_id": raw_high["customer_id"],
                    "raw_leader_rate": hi_st["abandonment_rate"],
                    "raw_leader_n": hi_st["submissions_n"],
                    "raw_laggard_id": raw_low["customer_id"],
                    "raw_laggard_rate": lo_st["abandonment_rate"],
                    "raw_laggard_n": lo_st["submissions_n"],
                    "within_stratum_diff": round(hi_st["abandonment_rate"] - lo_st["abandonment_rate"], 4),
                }
                if strat_comparison is None or sb["stratum"] == "on_load":
                    strat_comparison = candidate

        gap_shrank = adj_spread is not None and adj_spread < raw_spread
        reversed_or_closed = (
            strat_comparison is not None
            and strat_comparison["within_stratum_diff"] < raw_spread * 0.5
        )
        detected = max_mix_diff >= 0.25 and raw_spread >= 0.05 and (gap_shrank or reversed_or_closed)

        summary = (
            f"Raw abandonment ranges from {_exact_rate(raw_low['abandonment']):.1%} ({raw_low['customer_id']}, n={raw_low['submissions_n']}) "
            f"to {_exact_rate(raw_high['abandonment']):.1%} ({raw_high['customer_id']}, n={raw_high['submissions_n']}; raw spread {raw_spread * 100:.1f} pp). "
            f"Asset mix differs by up to {max_mix_diff:.1%} on {stratify_by}='{max_mix_stratum}'."
        )
        if strat_comparison is not None:
            summary += (
                f" Within {stratify_by}='{strat_comparison['stratum']}', {strat_comparison['raw_leader_id']} "
                f"is {strat_comparison['raw_leader_rate']:.1%} (n={strat_comparison['raw_leader_n']}) vs "
                f"{strat_comparison['raw_laggard_id']} at {strat_comparison['raw_laggard_rate']:.1%} (n={strat_comparison['raw_laggard_n']})."
            )
        if detected:
            if adj_spread is not None and adj_spread >= 0.03:
                summary += (
                    f" Asset-mix confounding is present (raw spread narrows from {raw_spread * 100:.1f} pp to "
                    f"an adjusted spread of {adj_spread * 100:.1f} pp after standardizing on {stratify_by}), "
                    f"but a {adj_spread * 100:.1f} pp residual difference remains. Single-dimension asset-mix "
                    f"adjustment does not fully explain customer differences; unmeasured or customer-specific "
                    f"factors and small within-stratum samples may also contribute."
                )
            else:
                summary += (
                    f" Asset-mix confounding is present: after standardizing on {stratify_by}, the spread narrows "
                    f"substantially (raw {raw_spread * 100:.1f} pp vs adjusted {(adj_spread or 0.0) * 100:.1f} pp), "
                    f"though single-dimension standardization cannot rule out unmeasured factors."
                )

        confounding.update(
            {
                "confounding_detected": detected,
                "raw_leader": {"customer_id": raw_high["customer_id"], "rate": raw_high["abandonment_rate"], "n": raw_high["submissions_n"]},
                "raw_lowest": {"customer_id": raw_low["customer_id"], "rate": raw_low["abandonment_rate"], "n": raw_low["submissions_n"]},
                "raw_abandonment_spread": raw_spread,
                "adjusted_abandonment_spread": adj_spread,
                "max_asset_mix_diff": round(max_mix_diff, 4),
                "max_asset_mix_stratum": max_mix_stratum,
                "within_stratum_comparison": strat_comparison,
                "summary": summary,
            }
        )
    else:
        confounding["summary"] = (
            f"Fewer than 2 customers meet min_sample_size={min_n} for cross-customer comparison."
        )

    return {
        "meta": build_response_meta(
            conn,
            filters,
            metric_keys=(
                "form_abandonment_rate",
                "validation_error_rate",
                "correction_rate",
                "skip_rate",
            ),
            min_n=min_n,
        ),
        "stratify_by": stratify_by,
        "stratum_weights": {k: round(v, 4) for k, v in stratum_weights.items()},
        "customers": customers_out,
        "stratified_comparison": stratified_out,
        "confounding_assessment": confounding,
    }


def _version_snapshot(
    conn: sqlite3.Connection,
    form_version_id: str,
    customer_id: str | None,
    min_n: int,
) -> dict[str, Any]:
    f = AnalyticsFilters(form_version_id=form_version_id, customer_id=customer_id)
    where_sql, params = build_where(f)
    subs = conn.execute(
        f"""
        SELECT submission_id, customer_id, status, started_at, ended_at, device_type, experience_band,
               tap_changer_type, winding_count, transformer_class
        FROM v_submissions
        {where_sql}
        """,
        params,
    ).fetchall()
    n = len(subs)
    abandoned_n = sum(1 for r in subs if r["status"] == "abandoned")
    submitted_n = n - abandoned_n

    fields_res = get_field_analytics(conn, f, group_by_version=True, min_n=min_n)
    fields_by_key = {row["field_key"]: row for row in fields_res["fields"]}

    pooled_row = conn.execute(
        f"""
        SELECT
          COUNT(*) AS app_n,
          SUM(viewed) AS viewed_n,
          SUM(started) AS attempted_n,
          SUM(completed) AS completed_n,
          SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) AS corr_n,
          SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) AS err_n,
          SUM(final_skipped) AS skip_n
        FROM v_field_instances
        {where_sql}
        """,
        params,
    ).fetchone()

    viewed_n = int(pooled_row["viewed_n"] or 0)
    attempted_n = int(pooled_row["attempted_n"] or 0)
    completed_n = int(pooled_row["completed_n"] or 0)

    durs = [
        max(0, _parse_iso_ms(r["ended_at"]) - _parse_iso_ms(r["started_at"]))
        for r in subs
        if r["status"] == "submitted"
    ]

    started_dates = [str(r["started_at"])[:10] for r in subs if r["started_at"]]
    observation_period = {
        "start_date": min(started_dates) if started_dates else None,
        "end_date": max(started_dates) if started_dates else None,
    }

    return {
        "form_version_id": form_version_id,
        "submissions_n": n,
        "submitted_n": submitted_n,
        "abandoned_n": abandoned_n,
        "insufficient_data": n < min_n,
        "observation_period": observation_period,
        "completion": _rate_block(submitted_n, n),
        "abandonment": _rate_block(abandoned_n, n),
        "median_form_duration_ms": round(float(median(durs)), 1) if durs else None,
        "pooled_validation_error": _rate_block(int(pooled_row["err_n"] or 0), attempted_n),
        "pooled_correction": _rate_block(int(pooled_row["corr_n"] or 0), completed_n),
        "pooled_skip": _rate_block(int(pooled_row["skip_n"] or 0), viewed_n),
        "mix": {
            "customer_id": _mix_shares(subs, "customer_id"),
            "tap_changer_type": _mix_shares(subs, "tap_changer_type"),
            "winding_count": _mix_shares(subs, "winding_count"),
            "transformer_class": _mix_shares(subs, "transformer_class"),
            "device_type": _mix_shares(subs, "device_type"),
            "experience_band": _mix_shares(subs, "experience_band"),
        },
        "fields_by_key": fields_by_key,
    }


def get_version_comparison(
    conn: sqlite3.Connection,
    *,
    form_code: str = "WR",
    version_a: str | None = None,
    version_b: str | None = None,
    customer_id: str | None = None,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Compare two versions of a form across form-level and field-level usability metrics."""
    min_n = validate_min_n(min_n)
    code = form_code.strip().upper()
    versions = [
        dict(r)
        for r in conn.execute(
            """
            SELECT fv.form_version_id, fv.version_number, fv.effective_from, fv.effective_to, fv.change_summary, f.name AS form_name
            FROM form_versions fv
            JOIN inspection_forms f ON f.form_id = fv.form_id
            WHERE f.form_code = ?
            ORDER BY fv.version_number
            """,
            (code,),
        ).fetchall()
    ]
    if not versions:
        raise ValueError(f"Unknown form_code '{form_code}'")

    base_filters = AnalyticsFilters(form_code=code, customer_id=customer_id)

    if len(versions) < 2 and (version_a is None or version_b is None):
        v_only = versions[0]
        snap = _version_snapshot(conn, v_only["form_version_id"], customer_id, min_n)
        snap_summary = {k: v for k, v in snap.items() if k != "fields_by_key"}
        return {
            "meta": build_response_meta(
                conn,
                base_filters,
                metric_keys=("period_comparison", "validation_error_rate", "correction_rate", "skip_rate", "form_abandonment_rate"),
                min_n=min_n,
            ),
            "form_code": code,
            "form_name": v_only["form_name"],
            "comparison_available": False,
            "reason": f"Form '{code}' only has one version ({v_only['form_version_id']}) in the dataset.",
            "versions": [v_only],
            "single_version_summary": snap_summary,
        }

    by_vid = {v["form_version_id"]: v for v in versions}
    if version_a and version_a not in by_vid:
        raise ValueError(f"Version '{version_a}' not found for form '{code}'")
    if version_b and version_b not in by_vid:
        raise ValueError(f"Version '{version_b}' not found for form '{code}'")
    va_meta = by_vid[version_a] if version_a else versions[-2]
    vb_meta = by_vid[version_b] if version_b else versions[-1]

    snap_a = _version_snapshot(conn, va_meta["form_version_id"], customer_id, min_n)
    snap_b = _version_snapshot(conn, vb_meta["form_version_id"], customer_id, min_n)

    def _delta_rate(block_a: dict[str, Any], block_b: dict[str, Any]) -> dict[str, Any]:
        return {
            "version_a": block_a,
            "version_b": block_b,
            "delta": round(_exact_rate(block_b) - _exact_rate(block_a), 4),
        }

    fa = snap_a["fields_by_key"]
    fb = snap_b["fields_by_key"]
    shared_keys = [k for k in fa if k in fb]
    added_keys = [k for k in fb if k not in fa]
    removed_keys = [k for k in fa if k not in fb]

    shared_deltas: list[dict[str, Any]] = []
    for fk in shared_keys:
        ra, rb = fa[fk], fb[fk]
        med_a = ra["median_duration_ms"]
        med_b = rb["median_duration_ms"]
        shared_deltas.append(
            {
                "field_key": fk,
                "field_label_a": ra["field_label"],
                "field_label_b": rb["field_label"],
                "field_type": rb["field_type"],
                "applicable_n_a": ra["applicable_n"],
                "applicable_n_b": rb["applicable_n"],
                "insufficient_data": ra["applicable_n"] < min_n or rb["applicable_n"] < min_n,
                "validation_error": _delta_rate(ra["validation_error"], rb["validation_error"]),
                "correction": _delta_rate(ra["correction"], rb["correction"]),
                "skip": _delta_rate(ra["skip"], rb["skip"]),
                "exit": _delta_rate(ra["exit"], rb["exit"]),
                "median_duration_ms_a": med_a,
                "median_duration_ms_b": med_b,
                "median_duration_delta_ms": round(med_b - med_a, 1) if (med_a is not None and med_b is not None) else None,
                "error_codes_a": ra["validation_error"]["error_code_breakdown"],
                "error_codes_b": rb["validation_error"]["error_code_breakdown"],
            }
        )

    shared_deltas.sort(key=lambda d: abs(d["validation_error"]["delta"]), reverse=True)

    return {
        "meta": build_response_meta(
            conn,
            base_filters,
            metric_keys=(
                "period_comparison",
                "form_abandonment_rate",
                "validation_error_rate",
                "correction_rate",
                "skip_rate",
                "field_completion_time",
            ),
            min_n=min_n,
        ),
        "form_code": code,
        "form_name": va_meta["form_name"],
        "comparison_available": True,
        "version_a": va_meta,
        "version_b": vb_meta,
        "form_summary": {
            "submissions_n_a": snap_a["submissions_n"],
            "submissions_n_b": snap_b["submissions_n"],
            "insufficient_data": snap_a["insufficient_data"] or snap_b["insufficient_data"],
            "abandonment": _delta_rate(snap_a["abandonment"], snap_b["abandonment"]),
            "pooled_validation_error": _delta_rate(snap_a["pooled_validation_error"], snap_b["pooled_validation_error"]),
            "pooled_correction": _delta_rate(snap_a["pooled_correction"], snap_b["pooled_correction"]),
            "pooled_skip": _delta_rate(snap_a["pooled_skip"], snap_b["pooled_skip"]),
            "median_form_duration_ms_a": snap_a["median_form_duration_ms"],
            "median_form_duration_ms_b": snap_b["median_form_duration_ms"],
        },
        "shared_field_deltas": shared_deltas,
        "added_fields": [fb[k] for k in added_keys],
        "removed_fields": [fa[k] for k in removed_keys],
        "confounding_checks": {
            "observation_period_a": snap_a["observation_period"],
            "observation_period_b": snap_b["observation_period"],
            "mix_version_a": snap_a["mix"],
            "mix_version_b": snap_b["mix"],
            "causation_caveat": CAUSATION_CAVEAT,
        },
    }


def _period_summary(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
) -> dict[str, Any]:
    where_sql, params = build_where(filters)
    subs = conn.execute(
        f"""
        SELECT submission_id, form_code, form_version_id, status, started_at, ended_at,
               tap_changer_type, winding_count, device_type, experience_band
        FROM v_submissions
        {where_sql}
        """,
        params,
    ).fetchall()

    n = len(subs)
    abandoned_n = sum(1 for r in subs if r["status"] == "abandoned")
    submitted_n = n - abandoned_n
    durs = [
        max(0, _parse_iso_ms(r["ended_at"]) - _parse_iso_ms(r["started_at"]))
        for r in subs
        if r["status"] == "submitted"
    ]

    pooled = conn.execute(
        f"""
        SELECT
          COUNT(*) AS app_n,
          SUM(viewed) AS viewed_n,
          SUM(started) AS attempted_n,
          SUM(completed) AS completed_n,
          SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) AS corr_n,
          SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) AS err_n,
          SUM(final_skipped) AS skip_n
        FROM v_field_instances
        {where_sql}
        """,
        params,
    ).fetchone()

    return {
        "date_range": {"start_date": filters.start_date, "end_date": filters.end_date, "bounds": "inclusive_utc_dates"},
        "submissions_n": n,
        "submitted_n": submitted_n,
        "abandoned_n": abandoned_n,
        "form_versions": sorted({r["form_version_id"] for r in subs}),
        "completion": _rate_block(submitted_n, n),
        "abandonment": _rate_block(abandoned_n, n),
        "median_form_duration_ms": round(float(median(durs)), 1) if durs else None,
        "pooled_validation_error": _rate_block(int(pooled["err_n"] or 0), int(pooled["attempted_n"] or 0)),
        "pooled_correction": _rate_block(int(pooled["corr_n"] or 0), int(pooled["completed_n"] or 0)),
        "pooled_skip": _rate_block(int(pooled["skip_n"] or 0), int(pooled["viewed_n"] or 0)),
        "mix": {
            "tap_changer_type": _mix_shares(subs, "tap_changer_type"),
            "winding_count": _mix_shares(subs, "winding_count"),
            "device_type": _mix_shares(subs, "device_type"),
            "experience_band": _mix_shares(subs, "experience_band"),
        },
    }


def get_period_comparison(
    conn: sqlite3.Connection,
    *,
    period_a_start: str,
    period_a_end: str,
    period_b_start: str,
    period_b_end: str,
    customer_id: str | None = None,
    form_code: str | None = None,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Compare usability metrics between two UTC date windows [start, end]."""
    min_n = validate_min_n(min_n)
    pa_s = parse_iso_date(period_a_start, "period_a_start")
    pa_e = parse_iso_date(period_a_end, "period_a_end")
    pb_s = parse_iso_date(period_b_start, "period_b_start")
    pb_e = parse_iso_date(period_b_end, "period_b_end")
    if pa_s > pa_e:
        raise ValueError("period_a_start cannot be after period_a_end")
    if pb_s > pb_e:
        raise ValueError("period_b_start cannot be after period_b_end")

    fa = AnalyticsFilters(
        customer_id=customer_id,
        form_code=form_code,
        start_date=period_a_start,
        end_date=period_a_end,
    )
    fb = AnalyticsFilters(
        customer_id=customer_id,
        form_code=form_code,
        start_date=period_b_start,
        end_date=period_b_end,
    )
    sum_a = _period_summary(conn, fa)
    sum_b = _period_summary(conn, fb)

    def _delta(key: str) -> dict[str, Any]:
        return {
            "period_a": sum_a[key],
            "period_b": sum_b[key],
            "delta": round(_exact_rate(sum_b[key]) - _exact_rate(sum_a[key]), 4),
        }

    vers_a = set(sum_a["form_versions"])
    vers_b = set(sum_b["form_versions"])
    version_changed = bool(vers_a and vers_b and vers_a != vers_b)

    scope_filters = AnalyticsFilters(
        customer_id=customer_id,
        form_code=form_code,
        start_date=min(period_a_start, period_b_start),
        end_date=max(period_a_end, period_b_end),
    )

    return {
        "meta": build_response_meta(
            conn,
            scope_filters,
            metric_keys=(
                "period_comparison",
                "form_abandonment_rate",
                "validation_error_rate",
                "correction_rate",
                "skip_rate",
                "field_completion_time",
            ),
            min_n=min_n,
        ),
        "period_a": sum_a,
        "period_b": sum_b,
        "insufficient_data": sum_a["submissions_n"] < min_n or sum_b["submissions_n"] < min_n,
        "deltas": {
            "abandonment_rate": _delta("abandonment"),
            "pooled_validation_error_rate": _delta("pooled_validation_error"),
            "pooled_correction_rate": _delta("pooled_correction"),
            "pooled_skip_rate": _delta("pooled_skip"),
            "median_form_duration_delta_ms": (
                round(sum_b["median_form_duration_ms"] - sum_a["median_form_duration_ms"], 1)
                if (sum_a["median_form_duration_ms"] is not None and sum_b["median_form_duration_ms"] is not None)
                else None
            ),
        },
        "confounding_checks": {
            "version_changed": version_changed,
            "versions_period_a": sum_a["form_versions"],
            "versions_period_b": sum_b["form_versions"],
            "mix_period_a": sum_a["mix"],
            "mix_period_b": sum_b["mix"],
            "causation_caveat": CAUSATION_CAVEAT,
        },
    }


def get_dropoff_analysis(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
    *,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Identify fields, stages, and asset/device segments where incomplete sessions cluster."""
    min_n = validate_min_n(min_n)
    where_sql, params = build_where(filters)
    vs_where, vs_params = build_where(filters, alias="vs")
    vfi_where, vfi_params = build_where(filters, alias="vfi")

    sub_rows = conn.execute(
        f"""
        SELECT submission_id, form_code, status, tap_changer_type, winding_count, device_type, experience_band
        FROM v_submissions
        {where_sql}
        """,
        params,
    ).fetchall()
    total_subs = len(sub_rows)
    abandoned_subs = sum(1 for r in sub_rows if r["status"] == "abandoned")
    aband_blk = _rate_block(abandoned_subs, total_subs)

    # Abandon reason breakdown from terminal events
    vs_prefix = f"{vs_where} AND" if vs_where else "WHERE"
    reason_rows = conn.execute(
        f"""
        SELECT e.abandon_reason, COUNT(*) AS cnt
        FROM analytics_events e
        JOIN v_submissions vs ON vs.submission_id = e.submission_id
        {vs_prefix} e.event_type = 'form_abandoned'
        GROUP BY e.abandon_reason
        """,
        vs_params,
    ).fetchall()
    reason_breakdown = {r["abandon_reason"]: int(r["cnt"]) for r in reason_rows}

    # Progress at abandonment & undetermined fields
    prog_rows = conn.execute(
        f"""
        SELECT
          submission_id,
          COUNT(*) AS total_app,
          SUM(completed) AS comp_app
        FROM v_field_instances
        {(where_sql + ' AND') if where_sql else 'WHERE'} submission_status = 'abandoned'
        GROUP BY submission_id
        """,
        params,
    ).fetchall()
    progress_vals = [
        r["comp_app"] / r["total_app"]
        for r in prog_rows
        if r["total_app"] > 0
    ]
    median_progress = round(float(median(progress_vals)), 4) if progress_vals else None

    undet_n = conn.execute(
        f"""
        SELECT COUNT(*)
        FROM submission_fields sf
        JOIN v_submissions vs ON vs.submission_id = sf.submission_id
        {vs_prefix} sf.applicability = 'undetermined'
        """,
        vs_params,
    ).fetchone()[0]

    # Drop-offs by stage (page_key)
    stage_rows = conn.execute(
        f"""
        SELECT
          vfi.form_code,
          vfi.page_key,
          MIN(ff.page_order) AS page_order,
          COUNT(DISTINCT CASE WHEN vfi.viewed = 1 THEN vfi.submission_id END) AS reached_n,
          SUM(vfi.is_exit_point) AS exit_count
        FROM v_field_instances vfi
        JOIN form_fields ff ON ff.field_id = vfi.field_id
        {vfi_where}
        GROUP BY vfi.form_code, vfi.page_key
        ORDER BY exit_count DESC, vfi.form_code, page_order
        """,
        vfi_params,
    ).fetchall()
    by_stage = []
    for sr in stage_rows:
        reached = int(sr["reached_n"])
        exits = int(sr["exit_count"])
        exit_blk = _rate_block(exits, reached)
        by_stage.append(
            {
                "form_code": sr["form_code"],
                "page_key": sr["page_key"],
                "page_order": int(sr["page_order"]),
                "reached_n": reached,
                "exit_count": exits,
                "abandonment_share": round(exits / abandoned_subs, 4) if abandoned_subs > 0 else 0.0,
                "stage_exit_rate": exit_blk["rate"],
                "stage_exit": exit_blk,
                "insufficient_data": reached < min_n,
            }
        )

    # Drop-offs by field
    field_rows = conn.execute(
        f"""
        SELECT
          form_code,
          field_key,
          MIN(field_label) AS field_label,
          MIN(page_key) AS page_key,
          MIN(field_type) AS field_type,
          SUM(viewed) AS viewed_n,
          SUM(is_exit_point) AS exit_count
        FROM v_field_instances
        {where_sql}
        GROUP BY form_code, field_key
        HAVING exit_count > 0
        ORDER BY exit_count DESC, (SUM(is_exit_point) * 1.0 / MAX(SUM(viewed), 1)) DESC
        """,
        params,
    ).fetchall()
    by_field = []
    for fr in field_rows:
        viewed = int(fr["viewed_n"])
        exits = int(fr["exit_count"])
        exit_blk = _rate_block(exits, viewed)
        by_field.append(
            {
                "form_code": fr["form_code"],
                "field_key": fr["field_key"],
                "field_label": fr["field_label"],
                "page_key": fr["page_key"],
                "field_type": fr["field_type"],
                "viewed_n": viewed,
                "exit_count": exits,
                "abandonment_share": round(exits / abandoned_subs, 4) if abandoned_subs > 0 else 0.0,
                "exit_rate": exit_blk["rate"],
                "exit": exit_blk,
                "insufficient_data": viewed < min_n,
            }
        )

    # Abandonment by non-identifying operational dimensions
    by_dimension: dict[str, list[dict[str, Any]]] = {}
    for dim in ("tap_changer_type", "winding_count", "device_type", "experience_band"):
        buckets: dict[str, list[sqlite3.Row]] = {}
        for r in sub_rows:
            buckets.setdefault(str(r[dim]), []).append(r)
        dim_list = []
        for val in sorted(buckets):
            rows_d = buckets[val]
            dn = len(rows_d)
            dab = sum(1 for r in rows_d if r["status"] == "abandoned")
            blk = _rate_block(dab, dn)
            dim_list.append(
                {
                    "value": val,
                    "submissions_n": dn,
                    "abandoned_n": dab,
                    "abandonment_rate": blk["rate"],
                    "abandonment": blk,
                    "insufficient_data": dn < min_n,
                }
            )
        by_dimension[dim] = dim_list

    return {
        "meta": build_response_meta(
            conn,
            filters,
            metric_keys=("form_abandonment_rate", "field_exit_rate"),
            min_n=min_n,
        ),
        "summary": {
            "total_submissions": total_subs,
            "abandoned_submissions": abandoned_subs,
            "insufficient_data": total_subs < min_n,
            "abandonment": aband_blk,
            "abandon_reason_breakdown": reason_breakdown,
            "median_progress_at_abandonment": median_progress,
            "undetermined_field_instances_n": int(undet_n),
        },
        "by_stage": by_stage,
        "by_field": by_field,
        "by_dimension": by_dimension,
    }


def get_top_friction_points(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
    *,
    limit: int = 10,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Return top friction fields and form rankings with explicit signals and evidence."""
    min_n = validate_min_n(min_n)
    if limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")

    field_res = get_field_analytics(conn, filters, sort_by="friction_score", min_n=min_n)
    form_res = get_form_analytics(conn, filters, min_n=min_n)

    eligible_fields = [f for f in field_res["fields"] if not f.get("insufficient_data")]
    insufficient_fields = [f for f in field_res["fields"] if f.get("insufficient_data")]

    top_fields: list[dict[str, Any]] = []
    for f in eligible_fields[:limit]:
        sig_pcts = f.get("signal_percentiles") or {}
        drivers = [
            {"signal": sig, "percentile": pct}
            for sig, pct in sorted(sig_pcts.items(), key=lambda kv: -kv[1])
            if pct >= 0.75
        ]
        err_codes = f["validation_error"]["error_code_breakdown"]
        top_err_code = max(err_codes.items(), key=lambda kv: kv[1])[0] if err_codes else None
        is_proc_wait = (
            f["field_key"].endswith("_10min")
            and f["validation_error_rate"] <= 0.05
            and f["exit_rate"] <= 0.02
        )
        top_fields.append(
            {
                "rank": f["rank"],
                "form_code": f["form_code"],
                "field_key": f["field_key"],
                "field_label": f["field_label"],
                "field_type": f["field_type"],
                "page_key": f["page_key"],
                "friction_score": f["friction_score"],
                "top_quartile_signals": f["top_quartile_signals"],
                "time_index": f["time_index"],
                "signal_percentiles": sig_pcts,
                "primary_drivers": drivers,
                "underlying_metrics": {
                    "applicable_n": f["applicable_n"],
                    "viewed_n": f["viewed_n"],
                    "attempted_n": f["attempted_n"],
                    "completed_n": f["completed_n"],
                    "hidden_n": f["hidden_n"],
                    "undetermined_n": f["undetermined_n"],
                    "median_duration_ms": f["median_duration_ms"],
                    "median_duration_seconds": f["completion_time"]["median_seconds"],
                    "correction_rate": f["correction_rate"],
                    "correction_ci_95": f["correction"]["ci_95"],
                    "validation_error_rate": f["validation_error_rate"],
                    "validation_error_ci_95": f["validation_error"]["ci_95"],
                    "top_error_code": top_err_code,
                    "error_code_breakdown": err_codes,
                    "skip_rate": f["skip_rate"],
                    "skip_ci_95": f["skip"]["ci_95"],
                    "exit_rate": f["exit_rate"],
                    "exit_ci_95": f["exit"]["ci_95"],
                },
                "caveat": (
                    "Elapsed time primarily reflects physical 10-minute dielectric test procedure wait time rather than UI interaction friction."
                    if is_proc_wait
                    else None
                ),
            }
        )

    return {
        "meta": build_response_meta(
            conn,
            filters,
            metric_keys=(
                "composite_friction_score",
                "field_completion_time",
                "correction_rate",
                "validation_error_rate",
                "skip_rate",
                "field_exit_rate",
                "form_abandonment_rate",
            ),
            min_n=min_n,
        ),
        "friction_summary": field_res["friction_summary"],
        "top_fields": top_fields,
        "form_ranking": form_res["forms"],
        "excluded_insufficient_data": {
            "count": len(insufficient_fields),
            "fields": [
                {
                    "form_code": f["form_code"],
                    "field_key": f["field_key"],
                    "applicable_n": f["applicable_n"],
                }
                for f in insufficient_fields
            ],
        },
    }


def get_recommendations(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
    *,
    limit: int = 5,
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Generate deterministic, evidence-backed recommendations separating observations from hypotheses."""
    min_n = validate_min_n(min_n)
    if limit < 1:
        raise ValueError(f"limit must be >= 1, got {limit}")

    meta = build_response_meta(
        conn,
        filters,
        metric_keys=(
            "composite_friction_score",
            "validation_error_rate",
            "correction_rate",
            "skip_rate",
            "field_exit_rate",
            "form_abandonment_rate",
            "field_completion_time",
        ),
        min_n=min_n,
    )
    where_sql, params = build_where(filters)
    total_subs = conn.execute(
        f"SELECT COUNT(*) FROM v_submissions {where_sql}", params
    ).fetchone()[0]

    if total_subs < min_n:
        return {
            "meta": meta,
            "total_submissions": total_subs,
            "insufficient_data": True,
            "limitation": (
                f"Only {total_subs} submissions match the requested filters, below min_sample_size={min_n}. "
                "Cannot generate statistically reliable recommendations for this slice."
            ),
            "recommendations": [],
        }

    field_res = get_field_analytics(conn, filters, group_by_version=True, min_n=min_n)
    field_agg = get_field_analytics(conn, filters, group_by_version=False, min_n=min_n)
    dev_res = get_field_analytics(conn, filters, segment_by="device_type", min_n=min_n)
    exp_res = get_field_analytics(conn, filters, segment_by="experience_band", min_n=min_n)

    candidates: list[dict[str, Any]] = []
    date_lbl = f"{meta['date_range']['start_date']} to {meta['date_range']['end_date']}"

    # 1. WR LV unit_mismatch (checking versioned rows so v1 spike & v2 drop are visible)
    wr_v1_lv = [
        r
        for r in field_res["fields"]
        if not r.get("insufficient_data")
        and r["form_code"] == "WR"
        and r.get("form_version_id") == "FORM-WR-v1"
        and r["field_key"] in ("lv_r_ph_a", "lv_r_ph_b", "lv_r_ph_c")
    ]
    wr_v2_lv = [
        r
        for r in field_res["fields"]
        if not r.get("insufficient_data")
        and r["form_code"] == "WR"
        and r.get("form_version_id") == "FORM-WR-v2"
        and r["field_key"] in ("lv_r_ph_a", "lv_r_ph_b", "lv_r_ph_c")
    ]
    if wr_v1_lv:
        v1_att = sum(r["attempted_n"] for r in wr_v1_lv)
        v1_err_inst = sum(r["validation_error"]["numerator"] for r in wr_v1_lv)
        v1_um = sum(r["validation_error"]["error_code_breakdown"].get("unit_mismatch", 0) for r in wr_v1_lv)
        v1_tot_err = sum(r["validation_error"]["total_errors"] for r in wr_v1_lv)
        v1_rate = v1_err_inst / v1_att if v1_att > 0 else 0.0
        um_share = v1_um / v1_tot_err if v1_tot_err > 0 else 0.0
        if v1_rate >= 0.15 and um_share >= 0.50:
            obs = (
                f"In FORM-WR-v1 (effective 2026-06-01 to 2026-09-30; query window {date_lbl}), "
                f"LV resistance fields (lv_r_ph_a/b/c) had a {v1_rate:.1%} validation error rate "
                f"({v1_err_inst}/{v1_att} attempted field instances with >=1 error); across those "
                f"{v1_err_inst} instances there were {v1_tot_err} validation_error events (multiple errors "
                f"per attempt possible), with unit_mismatch accounting for {um_share:.1%} ({v1_um}/{v1_tot_err} events)."
            )
            ev: dict[str, Any] = {
                "v1_attempted_n": v1_att,
                "v1_error_instances_n": v1_err_inst,
                "v1_error_rate": round(v1_rate, 4),
                "v1_total_error_events": v1_tot_err,
                "v1_unit_mismatch_events": v1_um,
                "v1_unit_mismatch_share": round(um_share, 4),
                "units": {
                    "error_rate": "attempted_field_instances_with_error / attempted_field_instances",
                    "error_breakdown": "validation_error_events",
                },
            }
            if wr_v2_lv:
                v2_att = sum(r["attempted_n"] for r in wr_v2_lv)
                v2_err_inst = sum(r["validation_error"]["numerator"] for r in wr_v2_lv)
                v2_rate = v2_err_inst / v2_att if v2_att > 0 else 0.0
                obs += (
                    f" In FORM-WR-v2 (effective 2026-10-01), the observed error rate is {v2_rate:.1%} "
                    f"({v2_err_inst}/{v2_att}), coinciding with adding lv_resistance_unit (correlation, not proven causation)."
                )
                ev["v2_attempted_n"] = v2_att
                ev["v2_error_rate"] = round(v2_rate, 4)
                action = (
                    "Retain the explicit Ω/mΩ unit selector introduced in WR v2 and monitor LV unit_mismatch "
                    "errors in subsequent months to verify the lower rate persists across asset mixes."
                )
            else:
                action = (
                    "Add an explicit unit selector (Ω vs mΩ) with dynamic validation bounds before LV winding "
                    "resistance inputs and clarify field labels."
                )
            candidates.append(
                {
                    "id": "REC-WR-LV-UNIT",
                    "category": "validation_errors",
                    "title": "Address unit-mismatch errors on WR LV winding resistance fields",
                    "scope": {"form_code": "WR", "fields": ["lv_r_ph_a", "lv_r_ph_b", "lv_r_ph_c"]},
                    "observation": obs,
                    "hypothesis": (
                        "Engineers may enter LV resistance in Ω instead of mΩ when the form does not surface an "
                        "explicit unit toggle alongside the numeric input."
                    ),
                    "recommended_action": action,
                    "evidence": ev,
                    "impact_score": round(v1_err_inst * v1_rate, 2),
                }
            )

    # 2. High invalid_format validation error fields (e.g. OQ sample_id)
    for r in field_agg["fields"]:
        if r.get("insufficient_data"):
            continue
        tot_err = r["validation_error"]["total_errors"]
        inv_fmt = r["validation_error"]["error_code_breakdown"].get("invalid_format", 0)
        fmt_share = inv_fmt / tot_err if tot_err > 0 else 0.0
        if r["validation_error_rate"] >= 0.15 and fmt_share >= 0.50:
            candidates.append(
                {
                    "id": f"REC-FMT-{r['form_code']}-{r['field_key']}",
                    "category": "validation_errors",
                    "title": f"Simplify format entry on {r['form_code']} {r['field_key']}",
                    "scope": {"form_code": r["form_code"], "fields": [r["field_key"]]},
                    "observation": (
                        f"{r['form_code']} '{r['field_key']}' ({date_lbl}): {r['validation_error_rate']:.1%} of "
                        f"attempted field instances had >=1 validation error ({r['validation_error']['numerator']}/"
                        f"{r['attempted_n']} attempted instances, 95% CI {r['validation_error']['ci_95'][0]:.1%}–"
                        f"{r['validation_error']['ci_95'][1]:.1%}); across those {r['validation_error']['numerator']} "
                        f"instances there were {tot_err} validation_error events (multiple errors per attempt possible), "
                        f"of which {inv_fmt} ({fmt_share:.1%}) were invalid_format."
                    ),
                    "hypothesis": (
                        "Strict manual pattern entry without an input mask, inline placeholder example, or barcode/QR scan "
                        "likely causes avoidable syntax rejections."
                    ),
                    "recommended_action": (
                        f"Add an input mask/auto-prefix and barcode scan option or inline format hint for '{r['field_key']}'."
                    ),
                    "evidence": {
                        "attempted_n": r["attempted_n"],
                        "error_instances_n": r["validation_error"]["numerator"],
                        "validation_error_rate": r["validation_error_rate"],
                        "total_error_events": tot_err,
                        "invalid_format_events": inv_fmt,
                        "invalid_format_share": round(fmt_share, 4),
                        "units": {
                            "error_rate": "attempted_field_instances_with_error / attempted_field_instances",
                            "error_breakdown": "validation_error_events",
                        },
                    },
                    "impact_score": round(r["validation_error"]["numerator"] * 0.9, 2),
                }
            )

    # 3. High-abandonment matrix bottlenecks (e.g. TTR ratio_tap_matrix)
    for r in field_agg["fields"]:
        if r.get("insufficient_data"):
            continue
        if r["field_type"] == "matrix" and r["exit_rate"] >= 0.08:
            candidates.append(
                {
                    "id": f"REC-EXIT-{r['form_code']}-{r['field_key']}",
                    "category": "abandonment",
                    "title": f"Reduce drop-offs on {r['form_code']} {r['field_key']}",
                    "scope": {"form_code": r["form_code"], "fields": [r["field_key"]]},
                    "observation": (
                        f"{r['form_code']} '{r['field_key']}' ({date_lbl}) is a major exit point with a "
                        f"{r['exit_rate']:.1%} exit rate ({r['exit']['numerator']}/{r['viewed_n']} viewed, "
                        f"95% CI {r['exit']['ci_95'][0]:.1%}–{r['exit']['ci_95'][1]:.1%}) and median completion time "
                        f"of {r['completion_time']['median_seconds']}s (n={r['completed_n']})."
                    ),
                    "hypothesis": (
                        "Large tap-changer matrices (especially on 17–33 tap on-load and 3-winding units) create high "
                        "per-session entry fatigue when all taps must be entered in a single blocking matrix."
                    ),
                    "recommended_action": (
                        "Support CSV/instrument import or progressive tap-row autosave and split large tap matrices into "
                        "paginated or resumable blocks."
                    ),
                    "evidence": {
                        "viewed_n": r["viewed_n"],
                        "exit_count": r["exit"]["numerator"],
                        "exit_rate": r["exit_rate"],
                        "median_duration_seconds": r["completion_time"]["median_seconds"],
                    },
                    "impact_score": round(r["exit"]["numerator"] * 1.5, 2),
                }
            )

    # 4. Mobile vs tablet photo disparity (VI file fields)
    file_by_dev: dict[str, dict[str, dict[str, Any]]] = {}
    for row in dev_res["fields"]:
        if row["field_type"] == "file" and not row.get("insufficient_data"):
            file_by_dev.setdefault(row["form_code"], {}).setdefault(row["device_type"], {})[row["field_key"]] = row
    for fc, dev_map in file_by_dev.items():
        mob = dev_map.get("mobile", {})
        tab = dev_map.get("tablet", {})
        common = [k for k in mob if k in tab and mob[k]["median_duration_ms"] and tab[k]["median_duration_ms"]]
        if not common:
            continue
        mob_med = median(mob[k]["median_duration_ms"] for k in common)
        tab_med = median(tab[k]["median_duration_ms"] for k in common)
        mob_exit = sum(mob[k]["exit"]["numerator"] for k in common) / max(1, sum(mob[k]["viewed_n"] for k in common))
        tab_exit = sum(tab[k]["exit"]["numerator"] for k in common) / max(1, sum(tab[k]["viewed_n"] for k in common))
        if tab_med > 0 and (mob_med / tab_med) >= 1.6 and mob_exit > tab_exit:
            candidates.append(
                {
                    "id": f"REC-MOBILE-FILE-{fc}",
                    "category": "device_usability",
                    "title": f"Optimise {fc} photo capture and upload on mobile devices",
                    "scope": {"form_code": fc, "fields": sorted(common), "segment": "device_type=mobile"},
                    "observation": (
                        f"Across {fc} file fields ({', '.join(sorted(common))}, {date_lbl}), mobile sessions show a "
                        f"{mob_med / 1000.0:.1f}s median duration vs {tab_med / 1000.0:.1f}s on tablets "
                        f"({mob_med / tab_med:.2f}× slower), and a {mob_exit:.1%} exit rate vs {tab_exit:.1%} on tablets."
                    ),
                    "hypothesis": (
                        "Client-side image compression, camera-picker UI friction, or mobile upload timeouts on larger "
                        "phone photos may slow uploads and trigger exits."
                    ),
                    "recommended_action": (
                        "Compress photos client-side before upload, show upload progress indicators, and allow non-blocking background attachment."
                    ),
                    "evidence": {
                        "mobile_median_seconds": round(mob_med / 1000.0, 2),
                        "tablet_median_seconds": round(tab_med / 1000.0, 2),
                        "duration_ratio": round(mob_med / tab_med, 2),
                        "mobile_exit_rate": round(mob_exit, 4),
                        "tablet_exit_rate": round(tab_exit, 4),
                    },
                    "impact_score": round(sum(mob[k]["exit"]["numerator"] for k in common) * 1.4, 2),
                }
            )

    # 5. High correction rate on non-matrix fields (e.g. TTR vector_group_confirmed)
    for r in field_agg["fields"]:
        if r.get("insufficient_data"):
            continue
        if r["field_type"] != "matrix" and r["correction_rate"] >= 0.12:
            candidates.append(
                {
                    "id": f"REC-CORR-{r['form_code']}-{r['field_key']}",
                    "category": "corrections",
                    "title": f"Review prefill/selection clarity on {r['form_code']} {r['field_key']}",
                    "scope": {"form_code": r["form_code"], "fields": [r["field_key"]]},
                    "observation": (
                        f"{r['form_code']} '{r['field_key']}' ({date_lbl}) has a {r['correction_rate']:.1%} post-completion "
                        f"correction rate ({r['correction']['numerator']}/{r['completed_n']} completed, "
                        f"95% CI {r['correction']['ci_95'][0]:.1%}–{r['correction']['ci_95'][1]:.1%})."
                    ),
                    "hypothesis": (
                        "Engineers may initially accept a prefilled or top dropdown option and only notice a mismatch after "
                        "starting subsequent test measurements."
                    ),
                    "recommended_action": (
                        f"Require explicit confirmation or surface asset nameplate context next to '{r['field_key']}' before advancing."
                    ),
                    "evidence": {
                        "completed_n": r["completed_n"],
                        "corrected_instances_n": r["correction"]["numerator"],
                        "correction_rate": r["correction_rate"],
                    },
                    "impact_score": round(r["correction"]["numerator"] * 0.7, 2),
                }
            )

    # 6. High skip rate on optional fields
    high_skips = [
        r
        for r in field_agg["fields"]
        if not r.get("insufficient_data") and not r["is_required"] and r["skip_rate"] >= 0.35
    ]
    if high_skips:
        high_skips.sort(key=lambda r: r["skip_rate"], reverse=True)
        top_skips = high_skips[:4]
        desc = "; ".join(
            f"{r['form_code']} {r['field_key']} ({r['skip_rate']:.1%}, {r['skip']['numerator']}/{r['viewed_n']})"
            for r in top_skips
        )
        candidates.append(
            {
                "id": "REC-SKIPS-OPTIONAL",
                "category": "skips",
                "title": "Audit or auto-capture frequently skipped optional fields",
                "scope": {"fields": [f"{r['form_code']}:{r['field_key']}" for r in top_skips]},
                "observation": f"Several optional fields are frequently skipped ({date_lbl}): {desc}.",
                "hypothesis": (
                    "Field engineers may lack portable sensors/lab dispatch numbers during the test or consider these "
                    "optional entries redundant when they are not required for submission."
                ),
                "recommended_action": (
                    "Review with operations whether these fields should be moved to a post-test/back-office step, "
                    "auto-populated from weather/lab feeds, or removed if unused."
                ),
                "evidence": {
                    f"{r['form_code']}:{r['field_key']}": {
                        "skip_rate": r["skip_rate"],
                        "skipped_n": r["skip"]["numerator"],
                        "viewed_n": r["viewed_n"],
                    }
                    for r in top_skips
                },
                "impact_score": round(sum(r["skip"]["numerator"] for r in top_skips) * 0.12, 2),
            }
        )

    # 7. Experience-band correction gap (aggregated by band, never individual engineers)
    exp_totals: dict[str, list[int]] = {}
    for row in exp_res["fields"]:
        band = row["experience_band"]
        acc = exp_totals.setdefault(band, [0, 0])
        acc[0] += int(row["correction"]["numerator"])
        acc[1] += int(row["completed_n"])
    if "lt_1y" in exp_totals and "gt_3y" in exp_totals:
        lt_num, lt_den = exp_totals["lt_1y"]
        gt_num, gt_den = exp_totals["gt_3y"]
        if lt_den >= min_n and gt_den >= min_n:
            lt_rate = lt_num / lt_den
            gt_rate = gt_num / gt_den
            if gt_rate > 0 and (lt_rate / gt_rate) >= 1.30:
                candidates.append(
                    {
                        "id": "REC-EXP-ONBOARDING",
                        "category": "guidance",
                        "title": "Add inline guidance for less-experienced engineers (<1 year band)",
                        "scope": {"segment": "experience_band"},
                        "observation": (
                            f"Across the selected scope ({date_lbl}), engineers in the lt_1y experience band show a "
                            f"{lt_rate:.1%} correction rate ({lt_num}/{lt_den}) vs {gt_rate:.1%} ({gt_num}/{gt_den}) "
                            f"in gt_3y ({lt_rate / gt_rate:.2f}× ratio)."
                        ),
                        "hypothesis": (
                            "Newer engineers may be less familiar with expected test-setup conventions or unit scales and "
                            "benefit from contextual help text."
                        ),
                        "recommended_action": (
                            "Embed concise inline tooltips and example ranges on complex test fields rather than relying on post-entry corrections."
                        ),
                        "evidence": {
                            "lt_1y_correction_rate": round(lt_rate, 4),
                            "lt_1y_completed_n": lt_den,
                            "gt_3y_correction_rate": round(gt_rate, 4),
                            "gt_3y_completed_n": gt_den,
                            "ratio": round(lt_rate / gt_rate, 3),
                        },
                        "impact_score": round((lt_rate - gt_rate) * lt_den * 0.5, 2),
                    }
                )

    # 8. Procedure-time caveat (e.g. IR 10-min readings)
    proc_fields = [
        r
        for r in field_agg["fields"]
        if not r.get("insufficient_data")
        and (r["median_duration_ms"] or 0) >= 300_000
        and r["validation_error_rate"] <= 0.05
        and r["exit_rate"] <= 0.02
    ]
    if proc_fields:
        candidates.append(
            {
                "id": "REC-PROC-TIME-GUARDRAIL",
                "category": "interpretation_guardrail",
                "title": "Separate physical test wait times from UI friction before redesigning timed tests",
                "scope": {"fields": [f"{r['form_code']}:{r['field_key']}" for r in proc_fields]},
                "observation": (
                    f"{len(proc_fields)} field(s) ({', '.join(r['field_key'] for r in proc_fields)}) have median "
                    f"completion times >= 5 min ({date_lbl}) alongside low validation error rates "
                    f"({max(r['validation_error_rate'] for r in proc_fields):.1%} max) and low exit rates "
                    f"({max(r['exit_rate'] for r in proc_fields):.1%} max)."
                ),
                "hypothesis": (
                    "Elapsed time on 10-minute insulation resistance steps reflects the mandatory physical dielectric "
                    "absorption test interval rather than form usability friction."
                ),
                "recommended_action": (
                    "Do not prioritise UI redesign solely for elapsed time on timed test steps; instead consider an in-form "
                    "countdown timer or async notification while waiting."
                ),
                "evidence": {
                    "fields_count": len(proc_fields),
                    "max_median_seconds": max(r["completion_time"]["median_seconds"] for r in proc_fields),
                    "max_error_rate": max(r["validation_error_rate"] for r in proc_fields),
                    "max_exit_rate": max(r["exit_rate"] for r in proc_fields),
                },
                "impact_score": 5.0,
            }
        )

    candidates.sort(key=lambda c: -float(c["impact_score"]))
    ranked = [
        {"priority_rank": idx, **cand}
        for idx, cand in enumerate(candidates[:limit], start=1)
    ]

    return {
        "meta": meta,
        "total_submissions": total_subs,
        "insufficient_data": False,
        "recommendations": ranked,
    }
