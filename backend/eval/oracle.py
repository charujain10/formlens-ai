"""Independent raw-SQL ground-truth oracle for FormLens AI evaluation.

Queries base tables directly (customers, transformers, engineers,
inspection_forms, form_versions, form_fields, form_submissions,
submission_fields, analytics_events) without reusing app.analytics.engine
or the SQL views (v_submissions, v_field_instances).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from statistics import median
from typing import Any
from urllib.parse import quote

from app.core.config import get_settings


def open_oracle_conn(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or get_settings().analytics_db
    uri = f"file:{quote(target.resolve().as_posix())}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def oracle_dataset_counts(conn: sqlite3.Connection) -> dict[str, Any]:
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM dataset_metadata")}
    return {
        "is_synthetic": meta.get("is_synthetic") == "true",
        "coverage_start": meta.get("coverage_start"),
        "coverage_end": meta.get("coverage_end"),
        "customers": conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0],
        "transformers": conn.execute("SELECT COUNT(*) FROM transformers").fetchone()[0],
        "engineers": conn.execute("SELECT COUNT(*) FROM engineers").fetchone()[0],
        "forms": conn.execute("SELECT COUNT(*) FROM inspection_forms").fetchone()[0],
        "form_versions": conn.execute("SELECT COUNT(*) FROM form_versions").fetchone()[0],
        "submissions": conn.execute("SELECT COUNT(*) FROM form_submissions").fetchone()[0],
    }


def oracle_form_summary(
    conn: sqlite3.Connection,
    *,
    customer_id: str | None = None,
    form_code: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if customer_id:
        clauses.append("t.customer_id = ?")
        params.append(customer_id)
    if form_code:
        clauses.append("f.form_code = ?")
        params.append(form_code)
    if start_date:
        clauses.append("substr(s.started_at, 1, 10) >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("substr(s.started_at, 1, 10) <= ?")
        params.append(end_date)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    rows = conn.execute(
        f"""
        SELECT
          f.form_code,
          COUNT(*) AS submissions_n,
          SUM(CASE WHEN s.status = 'submitted' THEN 1 ELSE 0 END) AS submitted_n,
          SUM(CASE WHEN s.status = 'abandoned' THEN 1 ELSE 0 END) AS abandoned_n
        FROM form_submissions s
        JOIN form_versions fv ON fv.form_version_id = s.form_version_id
        JOIN inspection_forms f ON f.form_id = fv.form_id
        JOIN transformers t ON t.transformer_id = s.transformer_id
        {where_sql}
        GROUP BY f.form_code
        ORDER BY f.form_code
        """,
        params,
    ).fetchall()
    return {
        r["form_code"]: {
            "submissions_n": int(r["submissions_n"]),
            "submitted_n": int(r["submitted_n"]),
            "abandoned_n": int(r["abandoned_n"]),
            "abandonment_rate": round(r["abandoned_n"] / r["submissions_n"], 4),
        }
        for r in rows
    }


def oracle_field_metrics(
    conn: sqlite3.Connection,
    form_code: str,
    field_key: str,
    *,
    form_version_id: str | None = None,
    device_type: str | None = None,
) -> dict[str, Any]:
    clauses = ["f.form_code = ?", "ff.field_key = ?"]
    params: list[Any] = [form_code, field_key]
    if form_version_id:
        clauses.append("fv.form_version_id = ?")
        params.append(form_version_id)
    if device_type:
        clauses.append("s.device_type = ?")
        params.append(device_type)
    where_sql = "WHERE " + " AND ".join(clauses)

    sf_counts = {
        r["applicability"]: int(r["cnt"])
        for r in conn.execute(
            f"""
            SELECT sf.applicability, COUNT(*) AS cnt
            FROM submission_fields sf
            JOIN form_fields ff ON ff.field_id = sf.field_id
            JOIN form_versions fv ON fv.form_version_id = ff.form_version_id
            JOIN inspection_forms f ON f.form_id = fv.form_id
            JOIN form_submissions s ON s.submission_id = sf.submission_id
            {where_sql}
            GROUP BY sf.applicability
            """,
            params,
        ).fetchall()
    }

    ev_rows = conn.execute(
        f"""
        SELECT e.submission_id, e.sequence_no, e.event_type, e.duration_ms, e.error_code
        FROM analytics_events e
        JOIN form_fields ff ON ff.field_id = e.field_id
        JOIN form_versions fv ON fv.form_version_id = ff.form_version_id
        JOIN inspection_forms f ON f.form_id = fv.form_id
        JOIN form_submissions s ON s.submission_id = e.submission_id
        {where_sql}
        ORDER BY e.submission_id, e.sequence_no
        """,
        params,
    ).fetchall()

    viewed_subs: set[str] = set()
    started_subs: set[str] = set()
    completed_subs: set[str] = set()
    corrected_subs: set[str] = set()
    error_subs: set[str] = set()
    skipped_subs: set[str] = set()
    durations: list[int] = []
    error_codes: dict[str, int] = {}
    total_errors = 0

    for r in ev_rows:
        sid = r["submission_id"]
        et = r["event_type"]
        if et == "field_viewed":
            viewed_subs.add(sid)
        elif et == "field_started":
            started_subs.add(sid)
        elif et == "field_completed":
            completed_subs.add(sid)
            durations.append(int(r["duration_ms"]))
        elif et == "field_corrected":
            corrected_subs.add(sid)
        elif et == "validation_error":
            error_subs.add(sid)
            total_errors += 1
            ec = r["error_code"]
            error_codes[ec] = error_codes.get(ec, 0) + 1
        elif et == "field_skipped":
            skipped_subs.add(sid)

    final_skipped = len(skipped_subs - completed_subs)
    viewed_n = len(viewed_subs)
    attempted_n = len(started_subs)
    completed_n = len(completed_subs)

    return {
        "applicable_n": sf_counts.get("applicable", 0),
        "hidden_n": sf_counts.get("hidden", 0),
        "undetermined_n": sf_counts.get("undetermined", 0),
        "viewed_n": viewed_n,
        "attempted_n": attempted_n,
        "completed_n": completed_n,
        "corrected_instances_n": len(corrected_subs),
        "correction_rate": round(len(corrected_subs) / completed_n, 4) if completed_n else 0.0,
        "error_instances_n": len(error_subs),
        "validation_error_rate": round(len(error_subs) / attempted_n, 4) if attempted_n else 0.0,
        "total_error_events": total_errors,
        "error_code_counts": error_codes,
        "final_skipped_n": final_skipped,
        "skip_rate": round(final_skipped / viewed_n, 4) if viewed_n else 0.0,
        "median_duration_ms": round(float(median(durations)), 1) if durations else None,
    }


def oracle_wr_versions(conn: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for vid in ("FORM-WR-v1", "FORM-WR-v2"):
        sub_row = conn.execute(
            """
            SELECT COUNT(*) AS n, SUM(CASE WHEN status='abandoned' THEN 1 ELSE 0 END) AS ab
            FROM form_submissions WHERE form_version_id = ?
            """,
            (vid,),
        ).fetchone()
        inst_rows = conn.execute(
            """
            SELECT
              e.submission_id, e.field_id,
              MAX(CASE WHEN e.event_type='field_started' THEN 1 ELSE 0 END) AS att,
              MAX(CASE WHEN e.event_type='validation_error' THEN 1 ELSE 0 END) AS err
            FROM analytics_events e
            JOIN form_submissions s ON s.submission_id = e.submission_id
            WHERE s.form_version_id = ? AND e.field_id IS NOT NULL
            GROUP BY e.submission_id, e.field_id
            """,
            (vid,),
        ).fetchall()
        att = sum(r["att"] for r in inst_rows)
        err = sum(r["err"] for r in inst_rows)
        lv_a = oracle_field_metrics(conn, "WR", "lv_r_ph_a", form_version_id=vid)
        out[vid] = {
            "submissions_n": int(sub_row["n"]),
            "abandoned_n": int(sub_row["ab"]),
            "pooled_attempted_n": att,
            "pooled_error_instances_n": err,
            "pooled_error_rate": round(err / att, 4) if att else 0.0,
            "lv_r_ph_a_error_rate": lv_a["validation_error_rate"],
        }
    return out


def oracle_ttr_customer_confounding(conn: sqlite3.Connection) -> dict[str, Any]:
    raw = {
        r["customer_id"]: {
            "n": int(r["n"]),
            "abandoned": int(r["ab"]),
            "rate": round(r["ab"] / r["n"], 4),
        }
        for r in conn.execute(
            """
            SELECT t.customer_id, COUNT(*) AS n, SUM(CASE WHEN s.status='abandoned' THEN 1 ELSE 0 END) AS ab
            FROM form_submissions s
            JOIN form_versions fv ON fv.form_version_id = s.form_version_id
            JOIN inspection_forms f ON f.form_id = fv.form_id
            JOIN transformers t ON t.transformer_id = s.transformer_id
            WHERE f.form_code = 'TTR'
            GROUP BY t.customer_id
            """
        ).fetchall()
    }
    on_load = {
        r["customer_id"]: {
            "n": int(r["n"]),
            "abandoned": int(r["ab"]),
            "rate": round(r["ab"] / r["n"], 4),
        }
        for r in conn.execute(
            """
            SELECT t.customer_id, COUNT(*) AS n, SUM(CASE WHEN s.status='abandoned' THEN 1 ELSE 0 END) AS ab
            FROM form_submissions s
            JOIN form_versions fv ON fv.form_version_id = s.form_version_id
            JOIN inspection_forms f ON f.form_id = fv.form_id
            JOIN transformers t ON t.transformer_id = s.transformer_id
            WHERE f.form_code = 'TTR' AND t.tap_changer_type = 'on_load'
            GROUP BY t.customer_id
            """
        ).fetchall()
    }
    return {"raw": raw, "on_load": on_load}


def oracle_period_summary(
    conn: sqlite3.Connection,
    start_date: str,
    end_date: str,
    *,
    form_code: str | None = None,
) -> dict[str, Any]:
    clauses = ["substr(s.started_at, 1, 10) >= ?", "substr(s.started_at, 1, 10) <= ?"]
    params: list[Any] = [start_date, end_date]
    if form_code:
        clauses.append("f.form_code = ?")
        params.append(form_code)
    where_sql = "WHERE " + " AND ".join(clauses)

    row = conn.execute(
        f"""
        SELECT COUNT(*) AS n, SUM(CASE WHEN s.status='abandoned' THEN 1 ELSE 0 END) AS ab
        FROM form_submissions s
        JOIN form_versions fv ON fv.form_version_id = s.form_version_id
        JOIN inspection_forms f ON f.form_id = fv.form_id
        {where_sql}
        """,
        params,
    ).fetchone()
    versions = [
        r[0]
        for r in conn.execute(
            f"""
            SELECT DISTINCT s.form_version_id
            FROM form_submissions s
            JOIN form_versions fv ON fv.form_version_id = s.form_version_id
            JOIN inspection_forms f ON f.form_id = fv.form_id
            {where_sql}
            ORDER BY s.form_version_id
            """,
            params,
        ).fetchall()
    ]
    n = int(row["n"])
    ab = int(row["ab"] or 0)
    return {
        "submissions_n": n,
        "abandoned_n": ab,
        "abandonment_rate": round(ab / n, 4) if n else 0.0,
        "form_versions": versions,
    }


def oracle_dropoffs(conn: sqlite3.Connection, *, form_code: str | None = None) -> dict[str, Any]:
    where_fc = "AND f.form_code = ?" if form_code else ""
    params: tuple[Any, ...] = (form_code,) if form_code else ()

    sub_row = conn.execute(
        f"""
        SELECT COUNT(*) AS n, SUM(CASE WHEN s.status='abandoned' THEN 1 ELSE 0 END) AS ab
        FROM form_submissions s
        JOIN form_versions fv ON fv.form_version_id = s.form_version_id
        JOIN inspection_forms f ON f.form_id = fv.form_id
        WHERE 1=1 {where_fc}
        """,
        params,
    ).fetchone()

    reason_counts = {
        r["abandon_reason"]: int(r["cnt"])
        for r in conn.execute(
            f"""
            SELECT e.abandon_reason, COUNT(*) AS cnt
            FROM analytics_events e
            JOIN form_submissions s ON s.submission_id = e.submission_id
            JOIN form_versions fv ON fv.form_version_id = s.form_version_id
            JOIN inspection_forms f ON f.form_id = fv.form_id
            WHERE e.event_type = 'form_abandoned' {where_fc}
            GROUP BY e.abandon_reason
            """,
            params,
        ).fetchall()
    }

    exits = conn.execute(
        f"""
        WITH last_int AS (
          SELECT e.submission_id, MAX(e.sequence_no) AS seq
          FROM analytics_events e
          JOIN form_submissions s ON s.submission_id = e.submission_id
          JOIN form_versions fv ON fv.form_version_id = s.form_version_id
          JOIN inspection_forms f ON f.form_id = fv.form_id
          WHERE s.status = 'abandoned'
            AND e.event_type IN ('field_started','validation_error','field_completed','field_corrected','field_skipped')
            {where_fc}
          GROUP BY e.submission_id
        )
        SELECT f.form_code, ff.field_key, ff.page_key, COUNT(*) AS exits
        FROM last_int li
        JOIN analytics_events e ON e.submission_id = li.submission_id AND e.sequence_no = li.seq
        JOIN form_fields ff ON ff.field_id = e.field_id
        JOIN form_versions fv ON fv.form_version_id = ff.form_version_id
        JOIN inspection_forms f ON f.form_id = fv.form_id
        GROUP BY f.form_code, ff.field_key, ff.page_key
        ORDER BY exits DESC
        """,
        params,
    ).fetchall()

    return {
        "total_submissions": int(sub_row["n"]),
        "abandoned_submissions": int(sub_row["ab"] or 0),
        "reason_counts": reason_counts,
        "top_exit": dict(exits[0]) if exits else None,
        "total_exits": sum(int(r["exits"]) for r in exits),
    }


def oracle_experience_band_corrections(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
          eng.experience_band,
          COUNT(DISTINCT CASE WHEN ev.event_type = 'field_completed' THEN ev.submission_id || ':' || ev.field_id END) AS comp_n,
          COUNT(DISTINCT CASE WHEN ev.event_type = 'field_corrected' THEN ev.submission_id || ':' || ev.field_id END) AS corr_n
        FROM analytics_events ev
        JOIN form_submissions s ON s.submission_id = ev.submission_id
        JOIN engineers eng ON eng.engineer_id = s.engineer_id
        WHERE ev.field_id IS NOT NULL
        GROUP BY eng.experience_band
        """
    ).fetchall()
    return {
        r["experience_band"]: {
            "completed_n": int(r["comp_n"]),
            "corrected_n": int(r["corr_n"]),
            "correction_rate": round(r["corr_n"] / r["comp_n"], 4),
        }
        for r in rows
    }
