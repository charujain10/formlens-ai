from typing import Any

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _assert_no_engineer_id(obj: Any) -> None:
    if isinstance(obj, dict):
        assert "engineer_id" not in obj
        for v in obj.values():
            _assert_no_engineer_id(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_engineer_id(item)


def test_metadata_endpoint() -> None:
    res = client.get("/api/analytics/metadata")
    assert res.status_code == 200
    body = res.json()
    assert body["dataset"]["is_synthetic"] is True
    assert len(body["customers"]) == 4
    assert len(body["forms"]) == 5
    assert body["min_sample_size"] == 30
    assert "composite_friction_score" in body["metric_definitions"]
    _assert_no_engineer_id(body)


def test_field_analytics_respects_applicability_and_patterns() -> None:
    # WR v1 LV resistance fields: hidden count > 0 on 1-phase units? Wait: WR has 1-phase units in CUST-B,
    # so lv_r_ph_b/c have hidden_n > 0 and excluded from applicable_n!
    res_wr = client.get(
        "/api/analytics/fields",
        params={"form_code": "WR", "group_by_version": True, "sort_by": "validation_error_rate"},
    )
    assert res_wr.status_code == 200
    body_wr = res_wr.json()
    assert body_wr["meta"]["date_range"]["start_date"] == "2026-06-01"
    rows = {(r["form_version_id"], r["field_key"]): r for r in body_wr["fields"]}
    lv_b_v1 = rows[("FORM-WR-v1", "lv_r_ph_b")]
    assert lv_b_v1["hidden_n"] > 0
    assert lv_b_v1["validation_error_rate"] >= 0.25
    assert lv_b_v1["validation_error"]["error_code_breakdown"].get("unit_mismatch", 0) > 0
    # Ensure hidden instances are NOT in applicable_n or denominators
    assert lv_b_v1["attempted_n"] <= lv_b_v1["applicable_n"]

    # VI segmented by device_type shows mobile vs tablet photo disparity
    res_vi = client.get(
        "/api/analytics/fields",
        params={"form_code": "VI", "segment_by": "device_type", "field_key": "nameplate_photo"},
    )
    assert res_vi.status_code == 200
    by_dev = {r["device_type"]: r for r in res_vi.json()["fields"]}
    assert by_dev["mobile"]["median_duration_ms"] > by_dev["tablet"]["median_duration_ms"] * 1.8
    assert by_dev["mobile"]["exit_rate"] > by_dev["tablet"]["exit_rate"]

    # IR 10-min fields show long duration with low error rate
    res_ir = client.get("/api/analytics/fields", params={"form_code": "IR", "field_key": "ir_hv_lv_10min"})
    assert res_ir.status_code == 200
    ir_row = res_ir.json()["fields"][0]
    assert ir_row["median_duration_ms"] >= 500_000
    assert ir_row["validation_error_rate"] <= 0.05
    _assert_no_engineer_id(body_wr)


def test_form_analytics_and_friction_ranking() -> None:
    res = client.get("/api/analytics/forms")
    assert res.status_code == 200
    body = res.json()
    assert body["total_submissions"] == 3000
    assert len(body["forms"]) == 5
    assert body["friction_summary"]["is_relative"] is True
    assert sum(f["submissions_n"] for f in body["forms"]) == 3000
    for f in body["forms"]:
        assert f["submitted_n"] + f["abandoned_n"] == f["submissions_n"]
        assert "signal_percentiles" in f
        assert len(f["signal_percentiles"]) == 5
    _assert_no_engineer_id(body)


def test_customer_comparison_confounding_and_insufficient_sample() -> None:
    res = client.get("/api/analytics/customers", params={"form_code": "TTR", "stratify_by": "tap_changer_type"})
    assert res.status_code == 200
    body = res.json()
    by_cid = {c["customer_id"]: c for c in body["customers"]}

    # CUST-D has < 30 TTR submissions and must be flagged insufficient_data
    assert by_cid["CUST-D"]["submissions_n"] < 30
    assert by_cid["CUST-D"]["insufficient_data"] is True

    # CUST-A raw abandonment is higher than CUST-B due to asset-mix confounding
    assert by_cid["CUST-A"]["abandonment_rate"] > by_cid["CUST-B"]["abandonment_rate"] + 0.05
    assert body["confounding_assessment"]["confounding_detected"] is True
    assert "CUST-D" in [x["customer_id"] for x in body["confounding_assessment"]["excluded_insufficient_data"]]

    # Within on_load stratum, CUST-A is not worse than CUST-B
    on_load = next(s for s in body["stratified_comparison"] if s["stratum"] == "on_load")
    on_load_by_c = {c["customer_id"]: c for c in on_load["customers"]}
    assert on_load_by_c["CUST-A"]["abandonment_rate"] <= on_load_by_c["CUST-B"]["abandonment_rate"]
    _assert_no_engineer_id(body)


def test_version_comparison_wr_and_single_version_form() -> None:
    res_wr = client.get("/api/analytics/versions", params={"form_code": "WR"})
    assert res_wr.status_code == 200
    wr = res_wr.json()
    assert wr["comparison_available"] is True
    assert wr["version_a"]["form_version_id"] == "FORM-WR-v1"
    assert wr["version_b"]["form_version_id"] == "FORM-WR-v2"
    assert wr["form_summary"]["pooled_validation_error"]["delta"] < 0
    added_keys = [f["field_key"] for f in wr["added_fields"]]
    assert "lv_resistance_unit" in added_keys
    assert "correlation" in wr["confounding_checks"]["causation_caveat"].lower()

    shared = {d["field_key"]: d for d in wr["shared_field_deltas"]}
    assert shared["lv_r_ph_a"]["validation_error"]["delta"] < -0.15

    # Single-version form gracefully reports unavailable comparison
    res_ttr = client.get("/api/analytics/versions", params={"form_code": "TTR"})
    assert res_ttr.status_code == 200
    assert res_ttr.json()["comparison_available"] is False


def test_period_comparison_sep_vs_oct_wr() -> None:
    res = client.get(
        "/api/analytics/periods",
        params={
            "form_code": "WR",
            "period_a_start": "2026-09-01",
            "period_a_end": "2026-09-30",
            "period_b_start": "2026-10-01",
            "period_b_end": "2026-10-31",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["confounding_checks"]["version_changed"] is True
    assert body["confounding_checks"]["versions_period_a"] == ["FORM-WR-v1"]
    assert body["confounding_checks"]["versions_period_b"] == ["FORM-WR-v2"]
    assert body["deltas"]["pooled_validation_error_rate"]["delta"] < 0
    _assert_no_engineer_id(body)


def test_dropoff_analysis_ttr() -> None:
    res = client.get("/api/analytics/dropoffs", params={"form_code": "TTR"})
    assert res.status_code == 200
    body = res.json()
    assert body["by_field"][0]["field_key"] == "ratio_tap_matrix"
    assert body["by_stage"][0]["page_key"] == "tap_and_tertiary"
    reasons_sum = sum(body["summary"]["abandon_reason_breakdown"].values())
    assert reasons_sum == body["summary"]["abandoned_submissions"]
    _assert_no_engineer_id(body)


def test_top_friction_and_recommendations_including_insufficient_slice() -> None:
    res_fric = client.get("/api/analytics/friction", params={"limit": 5})
    assert res_fric.status_code == 200
    fric = res_fric.json()
    assert len(fric["top_fields"]) == 5
    for tf in fric["top_fields"]:
        assert tf["underlying_metrics"]["applicable_n"] >= 30
        assert "validation_error_rate" in tf["underlying_metrics"]
        assert len(tf["signal_percentiles"]) == 5

    res_rec = client.get("/api/analytics/recommendations", params={"limit": 8})
    assert res_rec.status_code == 200
    rec = res_rec.json()
    assert rec["insufficient_data"] is False
    assert len(rec["recommendations"]) >= 4
    for r in rec["recommendations"]:
        assert r["observation"] and r["hypothesis"] and r["recommended_action"]
        assert r["evidence"]
    _assert_no_engineer_id(rec)

    # Insufficient data slice (CUST-D TTR: 18 < 30)
    res_small = client.get("/api/analytics/recommendations", params={"customer_id": "CUST-D", "form_code": "TTR"})
    assert res_small.status_code == 200
    small = res_small.json()
    assert small["insufficient_data"] is True
    assert small["recommendations"] == []


def test_empty_window_and_invalid_parameters() -> None:
    # Empty window across endpoints returns 200 with zero counts and no division-by-zero
    empty_params = {"start_date": "2025-01-01", "end_date": "2025-01-31"}
    for path in (
        "/api/analytics/fields",
        "/api/analytics/forms",
        "/api/analytics/customers",
        "/api/analytics/dropoffs",
        "/api/analytics/friction",
        "/api/analytics/recommendations",
    ):
        r = client.get(path, params=empty_params)
        assert r.status_code == 200, f"{path} failed on empty window: {r.text}"

    # Invalid inputs return 422
    assert client.get("/api/analytics/fields", params={"start_date": "2026-11-30", "end_date": "2026-06-01"}).status_code == 422
    assert client.get("/api/analytics/fields", params={"start_date": "not-a-date"}).status_code == 422
    assert client.get("/api/analytics/fields", params={"segment_by": "engineer_id"}).status_code == 422
    assert client.get("/api/analytics/customers", params={"stratify_by": "bad_col"}).status_code == 422
    assert client.get("/api/analytics/versions", params={"form_code": "NOPE"}).status_code == 422


def test_versions_invalid_version_returns_422() -> None:
    assert client.get("/api/analytics/versions", params={"form_code": "WR", "version_a": "BAD-VER"}).status_code == 422
    assert client.get("/api/analytics/versions", params={"form_code": "WR", "version_b": "BAD-VER"}).status_code == 422


def test_validation_error_instance_vs_event_consistency_and_units() -> None:
    res = client.get("/api/analytics/fields", params={"form_code": "OQ", "field_key": "sample_id"})
    assert res.status_code == 200
    f = res.json()["fields"][0]
    ve = f["validation_error"]
    assert ve["numerator"] == 201
    assert ve["denominator"] == 748
    assert ve["numerator_unit"] == "attempted_field_instances_with_error"
    assert ve["total_errors"] == 236
    assert ve["total_errors_unit"] == "validation_error_events"
    assert ve["error_code_breakdown"] == {"invalid_format": 213, "required_missing": 23}
    assert sum(ve["error_code_breakdown"].values()) == ve["total_errors"]

    rec_res = client.get("/api/analytics/recommendations", params={"form_code": "OQ"})
    assert rec_res.status_code == 200
    fmt_rec = next(r for r in rec_res.json()["recommendations"] if r["id"] == "REC-FMT-OQ-sample_id")
    assert fmt_rec["evidence"]["error_instances_n"] == 201
    assert fmt_rec["evidence"]["total_error_events"] == 236
    assert fmt_rec["evidence"]["invalid_format_events"] == 213
    assert "units" in fmt_rec["evidence"]

