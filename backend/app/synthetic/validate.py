"""Data-quality, invariant, privacy-boundary, and planted-pattern validator.

Usage:
    python -m app.synthetic.validate
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from app.core.config import get_settings
from app.db.connection import connect_analytics, readonly_uri


@dataclass(frozen=True)
class CheckResult:
    code: str
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class ValidationReport:
    passed: bool
    checks: list[CheckResult]
    dataset_summary: dict[str, Any]
    patterns: dict[str, Any]


def _parse_iso_ms(ts: str) -> int:
    # 'YYYY-MM-DDTHH:MM:SS.mmmZ' -> integer epoch milliseconds
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return int(round(dt.timestamp() * 1000))


def run_all_checks(
    analytics_db: Path | None = None,
    responses_db: Path | None = None,
) -> ValidationReport:
    settings = get_settings()
    a_path = analytics_db or settings.analytics_db
    r_path = responses_db or settings.responses_db

    conn = connect_analytics(a_path, read_only=True)
    checks: list[CheckResult] = []
    try:
        # -----------------------------------------------------------------
        # I1: Submission lifecycle (form_started at seq=1, single terminal event)
        # -----------------------------------------------------------------
        bad_i1 = conn.execute(
            """
            SELECT s.submission_id
            FROM form_submissions s
            LEFT JOIN (
              SELECT
                submission_id,
                COUNT(*) AS total_events,
                MAX(sequence_no) AS max_seq,
                SUM(event_type = 'form_started') AS n_start,
                MAX(CASE WHEN sequence_no = 1 THEN event_type END) AS first_type,
                SUM(event_type IN ('form_submitted','form_abandoned')) AS n_term
              FROM analytics_events
              GROUP BY submission_id
            ) e ON e.submission_id = s.submission_id
            LEFT JOIN analytics_events last_e
              ON last_e.submission_id = s.submission_id AND last_e.sequence_no = e.max_seq
            WHERE e.submission_id IS NULL
               OR e.n_start != 1
               OR e.first_type != 'form_started'
               OR e.n_term != 1
               OR e.total_events != e.max_seq
               OR last_e.event_type NOT IN ('form_submitted','form_abandoned')
            """
        ).fetchall()
        checks.append(
            CheckResult(
                "I1",
                "Submission lifecycle & contiguous sequence_no",
                len(bad_i1) == 0,
                f"violations={len(bad_i1)}",
            )
        )

        # -----------------------------------------------------------------
        # I2: Monotonic timestamps within [started_at, ended_at] & coverage window
        # -----------------------------------------------------------------
        bad_seq_ts = conn.execute(
            """
            SELECT COUNT(*) FROM analytics_events a
            JOIN analytics_events b
              ON a.submission_id = b.submission_id AND b.sequence_no = a.sequence_no + 1
            WHERE b.occurred_at < a.occurred_at
            """
        ).fetchone()[0]
        bad_bounds = conn.execute(
            """
            SELECT COUNT(*) FROM analytics_events e
            JOIN form_submissions s ON s.submission_id = e.submission_id
            WHERE e.occurred_at < s.started_at
               OR e.occurred_at > s.ended_at
               OR s.started_at < '2026-06-01T00:00:00.000Z'
               OR s.started_at >= '2026-12-01T00:00:00.000Z'
            """
        ).fetchone()[0]
        checks.append(
            CheckResult(
                "I2",
                "Monotonic timestamps & coverage bounds",
                bad_seq_ts == 0 and bad_bounds == 0,
                f"non_monotonic={bad_seq_ts}, out_of_bounds={bad_bounds}",
            )
        )

        # -----------------------------------------------------------------
        # I3: Zero events on hidden/undetermined fields; matching form_version
        # -----------------------------------------------------------------
        bad_app_events = conn.execute(
            """
            SELECT COUNT(*) FROM analytics_events e
            JOIN form_submissions s ON s.submission_id = e.submission_id
            JOIN form_fields ff ON ff.field_id = e.field_id
            LEFT JOIN submission_fields sf
              ON sf.submission_id = e.submission_id AND sf.field_id = e.field_id
            WHERE e.field_id IS NOT NULL
              AND (sf.applicability IS NULL OR sf.applicability != 'applicable' OR ff.form_version_id != s.form_version_id)
            """
        ).fetchone()[0]
        checks.append(
            CheckResult(
                "I3",
                "Only applicable fields emit events",
                bad_app_events == 0,
                f"violations={bad_app_events}",
            )
        )

        # -----------------------------------------------------------------
        # I4 & I5: Field lifecycle ordering & exact duration_ms match
        # -----------------------------------------------------------------
        inst_rows = conn.execute(
            """
            SELECT submission_id, field_id, sequence_no, event_type, occurred_at, duration_ms
            FROM analytics_events
            WHERE field_id IS NOT NULL
            ORDER BY submission_id, field_id, sequence_no
            """
        ).fetchall()

        i4_violations = 0
        i5_violations = 0
        cur_key: tuple[str, str] | None = None
        cur_events: list[sqlite3.Row] = []

        def _check_instance(evts: list[sqlite3.Row]) -> tuple[int, int]:
            v4 = 0
            v5 = 0
            viewed_seq: int | None = None
            first_started_seq: int | None = None
            first_started_ts: str | None = None
            completed_seq: int | None = None
            n_completed = 0

            for ev in evts:
                et = ev["event_type"]
                seq = ev["sequence_no"]
                if et == "field_viewed":
                    if viewed_seq is None:
                        viewed_seq = seq
                elif et == "field_started":
                    if first_started_seq is None:
                        first_started_seq = seq
                        first_started_ts = ev["occurred_at"]
                elif et == "field_completed":
                    n_completed += 1
                    completed_seq = seq
                    if first_started_ts is None:
                        v4 += 1
                    else:
                        expected_ms = _parse_iso_ms(ev["occurred_at"]) - _parse_iso_ms(first_started_ts)
                        if expected_ms != ev["duration_ms"]:
                            v5 += 1
                elif et == "field_corrected":
                    if completed_seq is None or seq <= completed_seq:
                        v4 += 1

            if n_completed > 1:
                v4 += 1
            if viewed_seq is not None and first_started_seq is not None and first_started_seq <= viewed_seq:
                v4 += 1
            if first_started_seq is not None and completed_seq is not None and completed_seq <= first_started_seq:
                v4 += 1
            return v4, v5

        for row in inst_rows:
            k = (row["submission_id"], row["field_id"])
            if k != cur_key:
                if cur_events:
                    d4, d5 = _check_instance(cur_events)
                    i4_violations += d4
                    i5_violations += d5
                cur_key = k
                cur_events = [row]
            else:
                cur_events.append(row)
        if cur_events:
            d4, d5 = _check_instance(cur_events)
            i4_violations += d4
            i5_violations += d5

        checks.append(
            CheckResult(
                "I4",
                "Field lifecycle ordering & max-1 completion",
                i4_violations == 0,
                f"violations={i4_violations}",
            )
        )
        checks.append(
            CheckResult(
                "I5",
                "Exact field_completed duration_ms match",
                i5_violations == 0,
                f"violations={i5_violations}",
            )
        )

        # -----------------------------------------------------------------
        # I6: Submitted forms complete 100% of required applicable fields
        # -----------------------------------------------------------------
        bad_i6 = conn.execute(
            """
            SELECT COUNT(*) FROM v_field_instances
            WHERE submission_status = 'submitted'
              AND is_required = 1
              AND (completed = 0 OR final_skipped = 1)
            """
        ).fetchone()[0]
        checks.append(
            CheckResult(
                "I6",
                "Submitted forms complete all required applicable fields",
                bad_i6 == 0,
                f"violations={bad_i6}",
            )
        )

        # -----------------------------------------------------------------
        # I7: form_submissions summary matches analytics_events
        # -----------------------------------------------------------------
        bad_i7 = conn.execute(
            """
            SELECT COUNT(*) FROM form_submissions s
            JOIN analytics_events e1
              ON e1.submission_id = s.submission_id AND e1.event_type = 'form_started'
            JOIN analytics_events e2
              ON e2.submission_id = s.submission_id AND e2.event_type IN ('form_submitted','form_abandoned')
            WHERE s.started_at != e1.occurred_at
               OR s.ended_at != e2.occurred_at
               OR (s.status = 'submitted' AND e2.event_type != 'form_submitted')
               OR (s.status = 'abandoned' AND e2.event_type != 'form_abandoned')
            """
        ).fetchone()[0]
        checks.append(
            CheckResult(
                "I7",
                "Submission summary columns match events",
                bad_i7 == 0,
                f"violations={bad_i7}",
            )
        )

        # -----------------------------------------------------------------
        # I8: Same customer for engineer & transformer; valid version date
        # -----------------------------------------------------------------
        bad_i8 = conn.execute(
            """
            SELECT COUNT(*) FROM form_submissions s
            JOIN transformers t ON t.transformer_id = s.transformer_id
            JOIN engineers e ON e.engineer_id = s.engineer_id
            JOIN form_versions fv ON fv.form_version_id = s.form_version_id
            WHERE t.customer_id != e.customer_id
               OR substr(s.started_at, 1, 10) < fv.effective_from
               OR (fv.effective_to IS NOT NULL AND substr(s.started_at, 1, 10) >= fv.effective_to)
            """
        ).fetchone()[0]
        checks.append(
            CheckResult(
                "I8",
                "Customer alignment & form version effective window",
                bad_i8 == 0,
                f"violations={bad_i8}",
            )
        )

        # -----------------------------------------------------------------
        # I9: Full submission_fields matrix & undetermined only on abandoned answer fields
        # -----------------------------------------------------------------
        missing_sf = conn.execute(
            """
            SELECT COUNT(*) FROM form_submissions s
            JOIN form_fields ff ON ff.form_version_id = s.form_version_id
            LEFT JOIN submission_fields sf
              ON sf.submission_id = s.submission_id AND sf.field_id = ff.field_id
            WHERE sf.field_id IS NULL
            """
        ).fetchone()[0]
        bad_undet = conn.execute(
            """
            SELECT COUNT(*) FROM submission_fields sf
            JOIN form_submissions s ON s.submission_id = sf.submission_id
            JOIN form_fields ff ON ff.field_id = sf.field_id
            WHERE sf.applicability = 'undetermined'
              AND (s.status != 'abandoned' OR ff.condition_source != 'answer')
            """
        ).fetchone()[0]
        checks.append(
            CheckResult(
                "I9",
                "Complete submission_fields matrix & undetermined rules",
                missing_sf == 0 and bad_undet == 0,
                f"missing={missing_sf}, invalid_undetermined={bad_undet}",
            )
        )

        # -----------------------------------------------------------------
        # I10: Transformer physical consistency
        # -----------------------------------------------------------------
        bad_tx = conn.execute(
            """
            SELECT COUNT(*) FROM transformers
            WHERE (phases = 1 AND (winding_count != 2 OR vector_group != 'Ii0' OR transformer_class != 'distribution'))
               OR (winding_count = 3 AND (phases != 3 OR transformer_class != 'power' OR preservation_system != 'conservator'))
               OR (tap_changer_type = 'off_circuit' AND tap_positions != 5)
               OR (tap_changer_type = 'on_load' AND tap_positions NOT IN (9, 17, 21, 33))
            """
        ).fetchone()[0]
        checks.append(
            CheckResult(
                "I10",
                "Transformer physical configuration consistency",
                bad_tx == 0,
                f"violations={bad_tx}",
            )
        )

        # -----------------------------------------------------------------
        # I11: DB separation & privacy views
        # -----------------------------------------------------------------
        has_resp_in_analytics = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='field_responses'"
        ).fetchone()[0]
        v_sub_cols = {r[1] for r in conn.execute("PRAGMA table_info(v_submissions)").fetchall()}
        v_fi_cols = {r[1] for r in conn.execute("PRAGMA table_info(v_field_instances)").fetchall()}
        privacy_ok = "engineer_id" not in v_sub_cols and "engineer_id" not in v_fi_cols

        resp_mismatch = -1
        if r_path.exists():
            conn.execute(f"ATTACH DATABASE '{readonly_uri(r_path)}' AS resp")
            resp_mismatch = conn.execute(
                """
                WITH completed AS (
                  SELECT submission_id, field_id
                  FROM analytics_events
                  WHERE event_type = 'field_completed'
                ),
                r_all AS (
                  SELECT submission_id, field_id FROM resp.field_responses
                )
                SELECT
                  (SELECT COUNT(*) FROM completed c LEFT JOIN r_all r ON r.submission_id = c.submission_id AND r.field_id = c.field_id WHERE r.field_id IS NULL)
                  +
                  (SELECT COUNT(*) FROM r_all r LEFT JOIN completed c ON c.submission_id = r.submission_id AND c.field_id = r.field_id WHERE c.field_id IS NULL)
                """
            ).fetchone()[0]
            conn.execute("DETACH DATABASE resp")

        checks.append(
            CheckResult(
                "I11",
                "DB separation (responses.db 1-to-1) & privacy views",
                has_resp_in_analytics == 0 and privacy_ok and resp_mismatch == 0,
                f"resp_in_analytics={has_resp_in_analytics}, privacy_ok={privacy_ok}, resp_mismatch={resp_mismatch}",
            )
        )

        # -----------------------------------------------------------------
        # Volume & coverage checks
        # -----------------------------------------------------------------
        counts = {
            "customers": conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0],
            "transformers": conn.execute("SELECT COUNT(*) FROM transformers").fetchone()[0],
            "engineers": conn.execute("SELECT COUNT(*) FROM engineers").fetchone()[0],
            "forms": conn.execute("SELECT COUNT(*) FROM inspection_forms").fetchone()[0],
            "form_versions": conn.execute("SELECT COUNT(*) FROM form_versions").fetchone()[0],
            "submissions": conn.execute("SELECT COUNT(*) FROM form_submissions").fetchone()[0],
            "submitted": conn.execute("SELECT COUNT(*) FROM form_submissions WHERE status='submitted'").fetchone()[0],
            "abandoned": conn.execute("SELECT COUNT(*) FROM form_submissions WHERE status='abandoned'").fetchone()[0],
            "submission_fields": conn.execute("SELECT COUNT(*) FROM submission_fields").fetchone()[0],
            "applicable_fields": conn.execute("SELECT COUNT(*) FROM submission_fields WHERE applicability='applicable'").fetchone()[0],
            "hidden_fields": conn.execute("SELECT COUNT(*) FROM submission_fields WHERE applicability='hidden'").fetchone()[0],
            "undetermined_fields": conn.execute("SELECT COUNT(*) FROM submission_fields WHERE applicability='undetermined'").fetchone()[0],
            "analytics_events": conn.execute("SELECT COUNT(*) FROM analytics_events").fetchone()[0],
        }
        months = conn.execute("SELECT COUNT(DISTINCT started_month) FROM v_submissions").fetchone()[0]
        wr_versions = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT form_version_id, COUNT(*) FROM v_submissions WHERE form_code='WR' GROUP BY form_version_id"
            ).fetchall()
        }
        vol_ok = (
            counts["customers"] == 4
            and counts["transformers"] == 150
            and counts["engineers"] == 36
            and counts["forms"] == 5
            and 2800 <= counts["submissions"] <= 3200
            and months == 6
            and wr_versions.get("FORM-WR-v1", 0) > 100
            and wr_versions.get("FORM-WR-v2", 0) > 50
        )
        checks.append(
            CheckResult(
                "VOL",
                "Volume, 6-month coverage & WR v1/v2 split",
                vol_ok,
                f"submissions={counts['submissions']}, months={months}, wr={wr_versions}",
            )
        )

        # -----------------------------------------------------------------
        # Planted patterns G1–G10
        # -----------------------------------------------------------------
        patterns: dict[str, Any] = {}

        # G1: WR v1 vs v2 LV error drop
        g1_rows = conn.execute(
            """
            SELECT version_number,
                   SUM(started) AS attempted,
                   SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) AS with_err
            FROM v_field_instances
            WHERE form_code = 'WR' AND field_key IN ('lv_r_ph_a','lv_r_ph_b','lv_r_ph_c')
            GROUP BY version_number
            """
        ).fetchall()
        g1_rates = {r["version_number"]: r["with_err"] / r["attempted"] for r in g1_rows}
        g1_um = conn.execute(
            """
            SELECT SUM(e.error_code = 'unit_mismatch') * 1.0 / COUNT(*)
            FROM analytics_events e
            JOIN form_fields ff ON ff.field_id = e.field_id
            WHERE e.event_type = 'validation_error'
              AND ff.form_version_id = 'FORM-WR-v1'
              AND ff.field_key IN ('lv_r_ph_a','lv_r_ph_b','lv_r_ph_c')
            """
        ).fetchone()[0]
        g1_ok = g1_rates[1] >= 0.25 and g1_rates[2] <= 0.12 and (g1_um or 0.0) >= 0.70
        patterns["G1_wr_lv_errors"] = {
            "v1_error_rate": round(g1_rates[1], 4),
            "v2_error_rate": round(g1_rates[2], 4),
            "v1_unit_mismatch_share": round(g1_um or 0.0, 4),
        }
        checks.append(CheckResult("G1", "WR v1 LV unit_mismatch drop in v2", g1_ok, json.dumps(patterns["G1_wr_lv_errors"])))

        # G2: TTR ratio_tap_matrix #1 exit point & scales with taps/windings
        ttr_exits = conn.execute(
            """
            SELECT field_key, SUM(is_exit_point) AS exits
            FROM v_field_instances
            WHERE form_code = 'TTR'
            GROUP BY field_key
            ORDER BY exits DESC
            """
        ).fetchall()
        top_ttr_exit = ttr_exits[0]["field_key"]
        dur_off = median(
            r[0]
            for r in conn.execute(
                "SELECT completion_ms FROM v_field_instances WHERE form_code='TTR' AND field_key='ratio_tap_matrix' AND tap_changer_type='off_circuit' AND completion_ms IS NOT NULL"
            ).fetchall()
        )
        dur_on2 = median(
            r[0]
            for r in conn.execute(
                "SELECT completion_ms FROM v_field_instances WHERE form_code='TTR' AND field_key='ratio_tap_matrix' AND tap_changer_type='on_load' AND winding_count=2 AND completion_ms IS NOT NULL"
            ).fetchall()
        )
        dur_on3 = median(
            r[0]
            for r in conn.execute(
                "SELECT completion_ms FROM v_field_instances WHERE form_code='TTR' AND field_key='ratio_tap_matrix' AND tap_changer_type='on_load' AND winding_count=3 AND completion_ms IS NOT NULL"
            ).fetchall()
        )
        g2_ok = top_ttr_exit == "ratio_tap_matrix" and dur_off < dur_on2 < dur_on3
        patterns["G2_ttr_tap_matrix"] = {
            "top_exit_field": top_ttr_exit,
            "exits": ttr_exits[0]["exits"],
            "median_ms_off_circuit": dur_off,
            "median_ms_on_load_2w": dur_on2,
            "median_ms_on_load_3w": dur_on3,
        }
        checks.append(CheckResult("G2", "TTR ratio_tap_matrix abandonment & scaling", g2_ok, json.dumps(patterns["G2_ttr_tap_matrix"])))

        # G3: Asset-mix confounding on TTR between CUST-A and CUST-B
        raw_ttr = {
            r["customer_id"]: (r["abandoned"] / r["total"], r["total"])
            for r in conn.execute(
                """
                SELECT customer_id,
                       COUNT(*) AS total,
                       SUM(status = 'abandoned') AS abandoned
                FROM v_submissions
                WHERE form_code = 'TTR' AND customer_id IN ('CUST-A','CUST-B')
                GROUP BY customer_id
                """
            ).fetchall()
        }
        onload_ttr = {
            r["customer_id"]: (r["abandoned"] / r["total"], r["total"])
            for r in conn.execute(
                """
                SELECT customer_id,
                       COUNT(*) AS total,
                       SUM(status = 'abandoned') AS abandoned
                FROM v_submissions
                WHERE form_code = 'TTR' AND tap_changer_type = 'on_load' AND customer_id IN ('CUST-A','CUST-B')
                GROUP BY customer_id
                """
            ).fetchall()
        }
        raw_gap = raw_ttr["CUST-A"][0] - raw_ttr["CUST-B"][0]
        onload_diff = onload_ttr["CUST-A"][0] - onload_ttr["CUST-B"][0]
        g3_ok = (
            raw_gap >= 0.08
            and abs(onload_diff) <= 0.10
            and onload_diff <= 0.08
            and onload_ttr["CUST-A"][1] >= 30
            and onload_ttr["CUST-B"][1] >= 30
        )
        patterns["G3_confounding_ttr"] = {
            "cust_a_raw_rate": round(raw_ttr["CUST-A"][0], 4),
            "cust_a_n": raw_ttr["CUST-A"][1],
            "cust_b_raw_rate": round(raw_ttr["CUST-B"][0], 4),
            "cust_b_n": raw_ttr["CUST-B"][1],
            "cust_a_onload_rate": round(onload_ttr["CUST-A"][0], 4),
            "cust_a_onload_n": onload_ttr["CUST-A"][1],
            "cust_b_onload_rate": round(onload_ttr["CUST-B"][0], 4),
            "cust_b_onload_n": onload_ttr["CUST-B"][1],
        }
        checks.append(CheckResult("G3", "CUST-A vs CUST-B TTR asset-mix confounding", g3_ok, json.dumps(patterns["G3_confounding_ttr"])))

        # G4: IR humidity skip & 10-min procedure wait time
        hum = conn.execute(
            "SELECT SUM(final_skipped) * 1.0 / SUM(viewed) FROM v_field_instances WHERE form_code='IR' AND field_key='humidity_pct'"
        ).fetchone()[0]
        ir10_rows = conn.execute(
            """
            SELECT completion_ms, n_validation_errors, is_exit_point, started
            FROM v_field_instances
            WHERE form_code='IR' AND field_key LIKE '%_10min'
            """
        ).fetchall()
        ir10_med = median(r["completion_ms"] for r in ir10_rows if r["completion_ms"] is not None)
        ir10_err = sum(1 for r in ir10_rows if r["n_validation_errors"] > 0) / sum(r["started"] for r in ir10_rows)
        ir10_exit = sum(r["is_exit_point"] for r in ir10_rows) / len(ir10_rows)
        g4_ok = hum >= 0.35 and ir10_med >= 500_000 and ir10_err <= 0.05 and ir10_exit <= 0.02
        patterns["G4_ir_signals"] = {
            "humidity_skip_rate": round(hum, 4),
            "ir10_median_ms": ir10_med,
            "ir10_err_rate": round(ir10_err, 4),
            "ir10_exit_rate": round(ir10_exit, 4),
        }
        checks.append(CheckResult("G4", "IR humidity skip & 10-min procedure time", g4_ok, json.dumps(patterns["G4_ir_signals"])))

        # G5: OQ sample_id errors & moisture_ppm / lab_dispatch_ref skips
        oq_sid_err = conn.execute(
            """
            SELECT SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) * 1.0 / SUM(started)
            FROM v_field_instances WHERE form_code='OQ' AND field_key='sample_id'
            """
        ).fetchone()[0]
        oq_moist_skip = conn.execute(
            "SELECT SUM(final_skipped) * 1.0 / SUM(viewed) FROM v_field_instances WHERE form_code='OQ' AND field_key='moisture_ppm'"
        ).fetchone()[0]
        oq_lab_skip = conn.execute(
            "SELECT SUM(final_skipped) * 1.0 / SUM(viewed) FROM v_field_instances WHERE form_code='OQ' AND field_key='lab_dispatch_ref'"
        ).fetchone()[0]
        g5_ok = oq_sid_err >= 0.20 and oq_moist_skip >= 0.35 and oq_lab_skip >= 0.30
        patterns["G5_oq_signals"] = {
            "sample_id_err_rate": round(oq_sid_err, 4),
            "moisture_skip_rate": round(oq_moist_skip, 4),
            "lab_ref_skip_rate": round(oq_lab_skip, 4),
        }
        checks.append(CheckResult("G5", "OQ sample_id errors & optional skips", g5_ok, json.dumps(patterns["G5_oq_signals"])))

        # G6: VI photo fields slower & higher exit on mobile vs tablet
        vi_dev = {
            r["device_type"]: (
                r["exits"] / r["viewed"],
                median(
                    x[0]
                    for x in conn.execute(
                        "SELECT completion_ms FROM v_field_instances WHERE form_code='VI' AND field_type='file' AND device_type=? AND completion_ms IS NOT NULL",
                        (r["device_type"],),
                    ).fetchall()
                ),
            )
            for r in conn.execute(
                """
                SELECT device_type, SUM(viewed) AS viewed, SUM(is_exit_point) AS exits
                FROM v_field_instances
                WHERE form_code='VI' AND field_type='file'
                GROUP BY device_type
                """
            ).fetchall()
        }
        dur_ratio = vi_dev["mobile"][1] / vi_dev["tablet"][1]
        g6_ok = dur_ratio >= 1.8 and vi_dev["mobile"][0] > vi_dev["tablet"][0] * 1.8
        patterns["G6_vi_mobile_photos"] = {
            "mobile_median_ms": vi_dev["mobile"][1],
            "tablet_median_ms": vi_dev["tablet"][1],
            "duration_ratio": round(dur_ratio, 2),
            "mobile_exit_rate": round(vi_dev["mobile"][0], 4),
            "tablet_exit_rate": round(vi_dev["tablet"][0], 4),
        }
        checks.append(CheckResult("G6", "VI photo mobile vs tablet disparity", g6_ok, json.dumps(patterns["G6_vi_mobile_photos"])))

        # G7: TTR vector_group_confirmed elevated correction rate
        vg_corr = conn.execute(
            """
            SELECT SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) * 1.0 / SUM(completed)
            FROM v_field_instances WHERE form_code='TTR' AND field_key='vector_group_confirmed'
            """
        ).fetchone()[0]
        g7_ok = vg_corr >= 0.15
        patterns["G7_ttr_vector_group_corr"] = {"correction_rate": round(vg_corr, 4)}
        checks.append(CheckResult("G7", "TTR vector_group_confirmed corrections", g7_ok, json.dumps(patterns["G7_ttr_vector_group_corr"])))

        # G8: Experience band correction ratio (lt_1y / gt_3y)
        exp_corr = {
            r["experience_band"]: r["corr"] / r["comp"]
            for r in conn.execute(
                """
                SELECT experience_band,
                       SUM(completed) AS comp,
                       SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) AS corr
                FROM v_field_instances
                GROUP BY experience_band
                """
            ).fetchall()
        }
        exp_ratio = exp_corr["lt_1y"] / exp_corr["gt_3y"]
        g8_ok = 1.30 <= exp_ratio <= 1.85
        patterns["G8_experience_corrections"] = {
            k: round(v, 4) for k, v in exp_corr.items()
        } | {"lt_1y_to_gt_3y_ratio": round(exp_ratio, 3)}
        checks.append(CheckResult("G8", "Experience-band correction rate gradient", g8_ok, json.dumps(patterns["G8_experience_corrections"])))

        # G9: CUST-D TTR < 30
        cust_d_ttr = conn.execute(
            "SELECT COUNT(*) FROM v_submissions WHERE customer_id='CUST-D' AND form_code='TTR'"
        ).fetchone()[0]
        g9_ok = 0 < cust_d_ttr < 30
        patterns["G9_cust_d_ttr_n"] = {"ttr_submissions": cust_d_ttr}
        checks.append(CheckResult("G9", "Meridian (CUST-D) TTR sample size < 30", g9_ok, f"n={cust_d_ttr}"))

        # G10: Control fields clean baseline
        ctrl_rows = conn.execute(
            """
            SELECT field_key,
                   SUM(CASE WHEN n_validation_errors > 0 THEN 1 ELSE 0 END) * 1.0 / SUM(started) AS err_rate,
                   SUM(CASE WHEN n_corrections > 0 THEN 1 ELSE 0 END) * 1.0 / SUM(completed) AS corr_rate,
                   SUM(is_exit_point) * 1.0 / SUM(viewed) AS exit_rate
            FROM v_field_instances
            WHERE field_key IN ('instrument_id','ambient_temp_c','guard_terminal_used','earthing_ok','paint_corrosion')
            GROUP BY field_key
            """
        ).fetchall()
        ctrl_ok = all(r["err_rate"] <= 0.06 and r["corr_rate"] <= 0.08 and r["exit_rate"] <= 0.02 for r in ctrl_rows)
        patterns["G10_control_fields"] = {
            r["field_key"]: {
                "err": round(r["err_rate"], 4),
                "corr": round(r["corr_rate"], 4),
                "exit": round(r["exit_rate"], 4),
            }
            for r in ctrl_rows
        }
        checks.append(CheckResult("G10", "Control fields clean baseline", ctrl_ok, f"checked={len(ctrl_rows)} fields"))

        all_passed = all(c.passed for c in checks)
        return ValidationReport(
            passed=all_passed,
            checks=checks,
            dataset_summary=counts,
            patterns=patterns,
        )
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate FormLens AI synthetic databases.")
    parser.add_argument("--analytics-db", type=Path, default=None)
    parser.add_argument("--responses-db", type=Path, default=None)
    args = parser.parse_args()

    report = run_all_checks(args.analytics_db, args.responses_db)
    print(
        json.dumps(
            {
                "passed": report.passed,
                "dataset_summary": report.dataset_summary,
                "checks": [asdict(c) for c in report.checks],
                "patterns": report.patterns,
            },
            indent=2,
        )
    )
    sys.exit(0 if report.passed else 1)


if __name__ == "__main__":
    main()
