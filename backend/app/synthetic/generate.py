"""Deterministic synthetic dataset generator for FormLens AI.

Generates two separate SQLite databases from a fixed random seed:
  * analytics.db — form-interaction analytics (customers, assets, forms,
    versions, fields, submissions, applicability snapshots, events).
  * responses.db — synthetic engineer-entered values and measurements
    (kept physically separate; never read by analytics tools or the agent).

Usage:
    python -m app.synthetic.generate
"""

from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.db.connection import ANALYTICS_SCHEMA, RESPONSES_SCHEMA, create_database
from app.synthetic.catalog import (
    FIELDS_BY_VERSION,
    FORM_FIELDS,
    FORM_VERSIONS,
    FORMS,
    FieldSpec,
    evaluate_field_applicability,
    select_form_version,
)

GENERATOR_VERSION = "1.0.0"
COVERAGE_START = "2026-06-01"
COVERAGE_END = "2026-11-30"
GENERATED_AT = "2026-12-01T00:00:00.000Z"

CUSTOMERS: tuple[dict[str, str], ...] = (
    {
        "customer_id": "CUST-A",
        "name": "Northvale Power (Synthetic)",
        "segment": "transmission_utility",
        "region": "Region North",
        "onboarded_on": "2025-03-15",
    },
    {
        "customer_id": "CUST-B",
        "name": "Eastbrook Distribution (Synthetic)",
        "segment": "distribution_utility",
        "region": "Region East",
        "onboarded_on": "2025-06-01",
    },
    {
        "customer_id": "CUST-C",
        "name": "Solaris Renewables (Synthetic)",
        "segment": "renewables",
        "region": "Region West",
        "onboarded_on": "2025-09-10",
    },
    {
        "customer_id": "CUST-D",
        "name": "Meridian Steelworks (Synthetic)",
        "segment": "industrial",
        "region": "Region South",
        "onboarded_on": "2026-01-20",
    },
)

MONTHS: tuple[tuple[str, int], ...] = (
    ("2026-06", 30),
    ("2026-07", 31),
    ("2026-08", 31),
    ("2026-09", 30),
    ("2026-10", 31),
    ("2026-11", 30),
)

SUBMISSION_COUNTS_BY_CUSTOMER: dict[str, int] = {
    "CUST-A": 950,
    "CUST-B": 950,
    "CUST-C": 700,
    "CUST-D": 400,
}

FORM_WEIGHTS_DEFAULT: dict[str, float] = {
    "VI": 0.27,
    "OQ": 0.23,
    "IR": 0.19,
    "WR": 0.15,
    "TTR": 0.16,
}

# G9: Meridian (CUST-D) has < 30 TTR submissions (target ~18).
FORM_WEIGHTS_CUST_D: dict[str, float] = {
    "VI": 0.30,
    "OQ": 0.265,
    "IR": 0.22,
    "WR": 0.17,
    "TTR": 0.045,
}

EXP_CORRECTION_MULT: dict[str, float] = {
    "lt_1y": 1.55,
    "1_3y": 1.20,
    "gt_3y": 1.00,
}

EXP_DURATION_MULT: dict[str, float] = {
    "lt_1y": 1.15,
    "1_3y": 1.05,
    "gt_3y": 1.00,
}

BASE_MEDIAN_MS_BY_TYPE: dict[str, int] = {
    "boolean": 4_500,
    "dropdown": 7_500,
    "radiogroup": 6_500,
    "text": 11_000,
    "number": 16_000,
    "matrix": 85_000,
    "file": 26_000,
    "comment": 24_000,
}

CONTROL_FIELDS: frozenset[str] = frozenset(
    {
        "instrument_id",
        "ambient_temp_c",
        "guard_terminal_used",
        "earthing_ok",
        "paint_corrosion",
    }
)


@dataclass(frozen=True)
class _AssetProfile:
    transformer_class: str
    phases: int
    winding_count: int
    tap_changer_type: str
    tap_positions: int | None
    preservation_system: str
    cooling_type: str


def _fmt_ts(base_dt: datetime, offset_ms: int) -> str:
    dt = base_dt + timedelta(milliseconds=offset_ms)
    ms = dt.microsecond // 1000
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{ms:03d}Z"


def _lognormal_ms(rng: random.Random, median_ms: float, sigma: float = 0.38) -> int:
    mu = math.log(max(median_ms, 500.0))
    return max(500, int(round(rng.lognormvariate(mu, sigma))))


def _build_transformers(rng: random.Random) -> list[dict[str, Any]]:
    """Build 150 physically consistent synthetic transformers with realistic customer asset mixes."""
    profiles_by_customer: dict[str, list[_AssetProfile]] = {
        # CUST-A (45): Transmission utility — ~82% power, ~78% on_load, 40% 3-winding
        "CUST-A": (
            [
                _AssetProfile("power", 3, 3, "on_load", rng.choice((17, 21, 33)), "conservator", rng.choice(("ONAF", "OFAF")))
                for _ in range(18)
            ]
            + [
                _AssetProfile("power", 3, 2, "on_load", rng.choice((17, 21)), "conservator", rng.choice(("ONAF", "OFAF")))
                for _ in range(17)
            ]
            + [
                _AssetProfile("power", 3, 2, "off_circuit", 5, "conservator", "ONAN")
                for _ in range(2)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "off_circuit", 5, "conservator", "ONAN")
                for _ in range(6)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "none", None, "sealed", "ONAN")
                for _ in range(2)
            ]
        ),
        # CUST-B (45): Distribution utility — 80% distribution, ~31% 1-phase, ~29% on_load
        "CUST-B": (
            [
                _AssetProfile("power", 3, 2, "on_load", rng.choice((9, 17)), "conservator", "ONAF")
                for _ in range(5)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "on_load", 9, "conservator", "ONAN")
                for _ in range(8)
            ]
            + [
                _AssetProfile("power", 3, 2, "off_circuit", 5, "conservator", "ONAN")
                for _ in range(4)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "off_circuit", 5, "sealed", "ONAN")
                for _ in range(6)
            ]
            + [
                _AssetProfile("distribution", 1, 2, "off_circuit", 5, "sealed", "ONAN")
                for _ in range(6)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "none", None, "sealed", "ONAN")
                for _ in range(8)
            ]
            + [
                _AssetProfile("distribution", 1, 2, "none", None, "sealed", "ONAN")
                for _ in range(8)
            ]
        ),
        # CUST-C (35): Renewables — 3-phase 2-winding mix of collector/step-up units
        "CUST-C": (
            [
                _AssetProfile("power", 3, 2, "on_load", rng.choice((17, 21)), "conservator", "ONAF")
                for _ in range(10)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "on_load", 9, "conservator", "ONAN")
                for _ in range(4)
            ]
            + [
                _AssetProfile("power", 3, 2, "off_circuit", 5, "conservator", "ONAN")
                for _ in range(4)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "off_circuit", 5, "sealed", "ONAN")
                for _ in range(10)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "none", None, "sealed", "ONAN")
                for _ in range(7)
            ]
        ),
        # CUST-D (25): Industrial — mix of furnace/plant power and distribution units
        "CUST-D": (
            [
                _AssetProfile("power", 3, 3, "on_load", 17, "conservator", "OFAF")
                for _ in range(3)
            ]
            + [
                _AssetProfile("power", 3, 2, "on_load", 17, "conservator", "ONAF")
                for _ in range(4)
            ]
            + [
                _AssetProfile("power", 3, 2, "off_circuit", 5, "conservator", "ONAN")
                for _ in range(4)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "off_circuit", 5, "sealed", "ONAN")
                for _ in range(7)
            ]
            + [
                _AssetProfile("distribution", 3, 2, "none", None, "sealed", "ONAN")
                for _ in range(7)
            ]
        ),
    }

    site_prefixes = {
        "CUST-A": "Northvale Sub",
        "CUST-B": "Eastbrook Feeder",
        "CUST-C": "Solaris Collector",
        "CUST-D": "Meridian Plant",
    }

    transformers: list[dict[str, Any]] = []
    tx_idx = 1
    for cust_id, profiles in profiles_by_customer.items():
        rng.shuffle(profiles)
        for site_num, p in enumerate(profiles, start=1):
            if p.phases == 1:
                vg = "Ii0"
                mva = round(rng.uniform(0.05, 0.5), 2)
                hv_kv = rng.choice((11.0, 20.0, 33.0))
                lv_kv = 0.4
            elif p.winding_count == 3:
                vg = rng.choice(("YNyn0d1", "YNyn0d11"))
                mva = float(rng.choice((40, 63, 100, 160, 250)))
                hv_kv = rng.choice((132.0, 220.0, 400.0))
                lv_kv = rng.choice((33.0, 66.0))
            elif p.transformer_class == "power":
                vg = rng.choice(("YNd1", "YNyn0", "Dyn11"))
                mva = float(rng.choice((10, 20, 40, 63)))
                hv_kv = rng.choice((66.0, 110.0, 132.0))
                lv_kv = rng.choice((11.0, 33.0))
            else:
                vg = rng.choice(("Dyn11", "Dyn1"))
                mva = float(rng.choice((0.5, 1.0, 2.5, 5.0)))
                hv_kv = rng.choice((11.0, 20.0, 33.0))
                lv_kv = 0.433

            transformers.append(
                {
                    "transformer_id": f"TX-{tx_idx:04d}",
                    "customer_id": cust_id,
                    "site_name": f"{site_prefixes[cust_id]} {site_num:02d} (Synthetic)",
                    "transformer_class": p.transformer_class,
                    "phases": p.phases,
                    "winding_count": p.winding_count,
                    "vector_group": vg,
                    "tap_changer_type": p.tap_changer_type,
                    "tap_positions": p.tap_positions,
                    "cooling_type": p.cooling_type,
                    "preservation_system": p.preservation_system,
                    "rated_power_mva": mva,
                    "hv_kv": hv_kv,
                    "lv_kv": lv_kv,
                    "manufacture_year": rng.randint(1998, 2024),
                }
            )
            tx_idx += 1
    return transformers


def _build_engineers(rng: random.Random) -> list[dict[str, str]]:
    """Build 36 pseudonymous engineers distributed across the 4 customers."""
    bands_by_customer: dict[str, list[str]] = {
        "CUST-A": ["lt_1y"] * 3 + ["1_3y"] * 5 + ["gt_3y"] * 3,
        "CUST-B": ["lt_1y"] * 3 + ["1_3y"] * 5 + ["gt_3y"] * 3,
        "CUST-C": ["lt_1y"] * 2 + ["1_3y"] * 4 + ["gt_3y"] * 2,
        "CUST-D": ["lt_1y"] * 2 + ["1_3y"] * 2 + ["gt_3y"] * 2,
    }
    engineers: list[dict[str, str]] = []
    eng_idx = 1
    for cust_id, bands in bands_by_customer.items():
        rng.shuffle(bands)
        for band in bands:
            year = rng.randint(2022, 2025)
            month = rng.randint(1, 12)
            day = rng.randint(1, 28)
            engineers.append(
                {
                    "engineer_id": f"ENG-{eng_idx:04d}",
                    "customer_id": cust_id,
                    "experience_band": band,
                    "active_from": f"{year:04d}-{month:02d}-{day:02d}",
                }
            )
            eng_idx += 1
    return engineers


def _generate_synthetic_value(
    rng: random.Random,
    field: FieldSpec,
    transformer: dict[str, Any],
) -> tuple[str | None, float | None, str | None, Any]:
    """Generate a plausible random response value (never reflects asset health).

    Returns (value_text, value_numeric, unit, raw_python_answer).
    """
    fk = field.field_key
    ft = field.field_type

    if ft == "boolean":
        if fk == "dga_requested":
            val = rng.random() < 0.35
        elif fk == "oil_leak_observed":
            val = rng.random() < 0.25
        elif fk == "oltc_compartment_sampled":
            val = rng.random() < 0.85
        else:
            val = rng.random() < 0.92
        return ("true" if val else "false"), (1.0 if val else 0.0), None, val

    if ft == "dropdown" or ft == "radiogroup":
        if fk == "vector_group_confirmed":
            val_str = transformer["vector_group"]
        else:
            options = (field.validation_rule or {}).get("options", ["Option A"])
            val_str = rng.choice(options)
        return val_str, None, field.unit, val_str

    if ft == "text":
        if fk == "instrument_id":
            prefix = "WRM" if "WR" in field.form_version_id else "TTR"
            val_str = f"{prefix}-{rng.randint(1000, 9999)}"
        elif fk == "sample_id":
            val_str = f"OS-2026-{rng.randint(10000, 99999)}"
        elif fk == "lab_dispatch_ref":
            val_str = f"LAB-{rng.randint(100000, 999999)}"
        else:
            val_str = f"SYN-{rng.randint(1000, 9999)}"
        return val_str, None, None, val_str

    if ft == "file":
        val_str = f"synthetic://{fk}/{rng.randint(100000, 999999)}.jpg"
        return val_str, None, None, val_str

    if ft == "comment":
        val_str = rng.choice(
            (
                "Synthetic inspection entry completed.",
                "Standard test setup verified.",
                "No additional site notes.",
            )
        )
        return val_str, None, None, val_str

    if ft == "matrix":
        taps = transformer["tap_positions"] or 3
        rows = min(taps, 33) if "tap" in fk else 3
        sample_vals = {
            f"r_{i}": round(rng.uniform(1.0, 50.0), 3) for i in range(1, min(rows, 5) + 1)
        }
        return json.dumps({"rows": rows, "sample": sample_vals}), None, field.unit, sample_vals

    # numeric
    rule = field.validation_rule or {}
    lo = float(rule.get("min", 1.0))
    hi = float(rule.get("max", 100.0))
    if fk == "oltc_counter_reading":
        num = float(rng.randint(500, 45000))
    elif fk in ("ambient_temp_c", "sample_temp_c"):
        num = round(rng.uniform(18.0, 38.0), 1)
    elif fk == "top_oil_temp_c":
        num = round(rng.uniform(28.0, 62.0), 1)
    elif fk == "humidity_pct":
        num = round(rng.uniform(35.0, 78.0), 1)
    else:
        # Uniform within central safe band of the entry rule
        span_lo = lo + 0.05 * (hi - lo)
        span_hi = lo + 0.45 * (hi - lo)
        num = round(rng.uniform(span_lo, span_hi), 3)
    return None, num, field.unit, num


def _field_behavior_params(
    field: FieldSpec,
    form_code: str,
    version_number: int,
    transformer: dict[str, Any],
    experience_band: str,
    device_type: str,
) -> dict[str, Any]:
    """Return calibrated interaction probabilities and median duration (ms)."""
    fk = field.field_key
    ft = field.field_type

    median_ms = float(BASE_MEDIAN_MS_BY_TYPE.get(ft, 10_000))
    err_prob = 0.03
    err_weights: list[tuple[str, float]] = [
        ("out_of_range", 0.50),
        ("invalid_format", 0.25),
        ("required_missing", 0.25),
    ]
    skip_prob = 0.0
    deferred_prob = 0.12
    exit_prob = 0.008
    corr_prob = 0.035

    if fk in CONTROL_FIELDS:
        err_prob = 0.018
        corr_prob = 0.030
        exit_prob = 0.004

    # G1: WR v1 LV resistance unit mismatch -> drops in WR v2
    if form_code == "WR" and fk in ("lv_r_ph_a", "lv_r_ph_b", "lv_r_ph_c"):
        if version_number == 1:
            err_prob = 0.34
            err_weights = [
                ("unit_mismatch", 0.86),
                ("out_of_range", 0.10),
                ("required_missing", 0.04),
            ]
            median_ms = 24_000.0
            exit_prob = 0.016
        else:
            err_prob = 0.055
            err_weights = [
                ("unit_mismatch", 0.30),
                ("out_of_range", 0.50),
                ("required_missing", 0.20),
            ]
            median_ms = 17_000.0
            exit_prob = 0.008

    # WR HV tap matrix scales with tap_positions (moderate, not as extreme as TTR)
    if form_code == "WR" and fk == "hv_tap_resistance_matrix":
        taps = transformer["tap_positions"] or 5
        median_ms = 55_000.0 + taps * 5_500.0
        exit_prob = 0.035 if transformer["tap_changer_type"] == "on_load" else 0.015

    # G2 & G3: TTR ratio_tap_matrix — scales with taps & 3-winding; primary TTR exit point.
    # Zero customer-specific penalty so CUST-A vs CUST-B difference is purely asset mix (G3).
    if form_code == "TTR":
        if fk == "ratio_tap_matrix":
            taps = transformer["tap_positions"] or 5
            median_ms = 40_000.0 + taps * 10_500.0
            if transformer["winding_count"] == 3:
                median_ms *= 1.30
            if transformer["tap_changer_type"] == "on_load":
                exit_prob = 0.23
            else:
                exit_prob = 0.035
            err_prob = 0.07
        else:
            exit_prob = 0.004

    # G7: TTR prefilled vector_group_confirmed elevated correction rate
    if form_code == "TTR" and fk == "vector_group_confirmed":
        corr_prob = 0.19
        median_ms = 11_000.0

    # G4: IR humidity_pct high skip; 10-minute dielectric readings long procedure time, low friction otherwise
    if form_code == "IR":
        if fk == "humidity_pct":
            skip_prob = 0.54
            deferred_prob = 0.08
        elif fk.endswith("_10min"):
            median_ms = 640_000.0  # ~10.7 min procedure wait time
            err_prob = 0.018
            corr_prob = 0.025
            exit_prob = 0.005

    # G5: OQ sample_id format errors; moisture_ppm & lab_dispatch_ref skips
    if form_code == "OQ":
        if fk == "sample_id":
            err_prob = 0.28
            err_weights = [
                ("invalid_format", 0.85),
                ("required_missing", 0.15),
            ]
            median_ms = 18_000.0
        elif fk == "moisture_ppm":
            skip_prob = 0.48
            deferred_prob = 0.08
        elif fk == "lab_dispatch_ref":
            skip_prob = 0.44
            deferred_prob = 0.08

    # G6: VI photo fields slower & higher exit on mobile vs tablet
    if form_code == "VI" and ft == "file":
        base_file = 28_000.0 if fk != "bushing_photo" else 24_000.0
        if device_type == "mobile":
            median_ms = base_file * 2.3
            exit_prob = 0.052 if fk != "leak_photo" else 0.065
        else:
            median_ms = base_file
            exit_prob = 0.014
        if fk == "bushing_photo":
            skip_prob = 0.22

    # Generic optional field skips (comments, optional diagnostic numbers)
    if not field.is_required and skip_prob == 0.0:
        if ft == "comment":
            skip_prob = 0.36
        else:
            skip_prob = 0.24

    # G8: Experience band effects on corrections and duration
    corr_prob = min(0.65, corr_prob * EXP_CORRECTION_MULT[experience_band])
    median_ms *= EXP_DURATION_MULT[experience_band]

    return {
        "median_ms": median_ms,
        "err_prob": err_prob,
        "err_weights": err_weights,
        "skip_prob": skip_prob,
        "deferred_prob": deferred_prob,
        "exit_prob": exit_prob,
        "corr_prob": corr_prob,
    }


def _choose_weighted(rng: random.Random, weighted_items: list[tuple[str, float]]) -> str:
    total = sum(w for _, w in weighted_items)
    r = rng.random() * total
    acc = 0.0
    for item, weight in weighted_items:
        acc += weight
        if r <= acc:
            return item
    return weighted_items[-1][0]


def generate_dataset(
    analytics_db: Path | None = None,
    responses_db: Path | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate analytics.db and responses.db deterministically from `seed`."""
    settings = get_settings()
    a_path = analytics_db or settings.analytics_db
    r_path = responses_db or settings.responses_db

    rng = random.Random(seed)
    transformers = _build_transformers(rng)
    engineers = _build_engineers(rng)

    tx_by_customer: dict[str, list[dict[str, Any]]] = {c["customer_id"]: [] for c in CUSTOMERS}
    for tx in transformers:
        tx_by_customer[tx["customer_id"]].append(tx)

    eng_by_customer: dict[str, list[dict[str, str]]] = {c["customer_id"]: [] for c in CUSTOMERS}
    for eng in engineers:
        eng_by_customer[eng["customer_id"]].append(eng)

    # Build 3,000 submission skeletons evenly across 6 months (500/month)
    customer_slot_list: list[str] = []
    for cust_id, count in SUBMISSION_COUNTS_BY_CUSTOMER.items():
        customer_slot_list.extend([cust_id] * count)
    rng.shuffle(customer_slot_list)

    submission_specs: list[tuple[str, str, datetime]] = []
    slot_idx = 0
    for month_str, days_in_month in MONTHS:
        year, month = map(int, month_str.split("-"))
        for _ in range(500):
            cust_id = customer_slot_list[slot_idx]
            slot_idx += 1
            day = rng.randint(1, days_in_month)
            hour = rng.randint(6, 18)
            minute = rng.randint(0, 59)
            second = rng.randint(0, 59)
            ms = rng.randint(0, 999)
            base_dt = datetime(year, month, day, hour, minute, second, ms * 1000, tzinfo=timezone.utc)
            weights = FORM_WEIGHTS_CUST_D if cust_id == "CUST-D" else FORM_WEIGHTS_DEFAULT
            form_code = _choose_weighted(rng, list(weights.items()))
            submission_specs.append((cust_id, form_code, base_dt))

    # Sort chronologically so submission IDs increase roughly with time
    submission_specs.sort(key=lambda item: item[2])

    sub_rows: list[tuple[Any, ...]] = []
    sf_rows: list[tuple[Any, ...]] = []
    event_rows: list[tuple[Any, ...]] = []
    resp_rows: list[tuple[Any, ...]] = []

    event_id_seq = 1
    submitted_count = 0
    abandoned_count = 0

    for sub_num, (cust_id, form_code, base_dt) in enumerate(submission_specs, start=1):
        sub_id = f"SUB-{sub_num:06d}"
        started_date = base_dt.strftime("%Y-%m-%d")
        fv = select_form_version(form_code, started_date)
        fields = FIELDS_BY_VERSION[fv.form_version_id]

        tx = rng.choice(tx_by_customer[cust_id])
        eng = rng.choice(eng_by_customer[cust_id])
        device_type = "mobile" if rng.random() < 0.42 else "tablet"

        # Group fields by page_order
        pages: dict[int, list[FieldSpec]] = {}
        for f in fields:
            pages.setdefault(f.page_order, []).append(f)

        t_ms = 0
        seq_no = 1
        started_at_str = _fmt_ts(base_dt, 0)
        event_rows.append((event_id_seq, sub_id, seq_no, "form_started", None, started_at_str, None, None, None))
        event_id_seq += 1
        seq_no += 1

        answers: dict[str, Any] = {}
        applicability_map: dict[str, tuple[str, str]] = {}
        deferred_fields: list[FieldSpec] = []
        completed_fields: list[tuple[FieldSpec, dict[str, Any]]] = []
        abandoned = False
        abandon_reason: str | None = None

        for page_order in sorted(pages):
            page_fields = pages[page_order]
            applicable_on_page: list[FieldSpec] = []

            for f in page_fields:
                app_state, reason = evaluate_field_applicability(f, tx, answers)
                applicability_map[f.field_id] = (app_state, reason)
                if app_state == "applicable":
                    applicable_on_page.append(f)

            if not applicable_on_page:
                continue

            # Render page: emit field_viewed for every applicable field on this page
            for f in applicable_on_page:
                t_ms += rng.randint(80, 250)
                event_rows.append(
                    (event_id_seq, sub_id, seq_no, "field_viewed", f.field_id, _fmt_ts(base_dt, t_ms), None, None, None)
                )
                event_id_seq += 1
                seq_no += 1

            # Walk applicable fields in display_order
            for f in applicable_on_page:
                params = _field_behavior_params(
                    f,
                    form_code,
                    fv.version_number,
                    tx,
                    eng["experience_band"],
                    device_type,
                )

                # Check abandonment before completion
                if rng.random() < params["exit_prob"]:
                    t_ms += rng.randint(300, 1_500)
                    event_rows.append(
                        (event_id_seq, sub_id, seq_no, "field_started", f.field_id, _fmt_ts(base_dt, t_ms), None, None, None)
                    )
                    event_id_seq += 1
                    seq_no += 1

                    # Optional validation error right before giving up
                    if rng.random() < min(0.8, params["err_prob"] * 1.5):
                        t_ms += rng.randint(1_500, 8_000)
                        err_code = _choose_weighted(rng, params["err_weights"])
                        event_rows.append(
                            (event_id_seq, sub_id, seq_no, "validation_error", f.field_id, _fmt_ts(base_dt, t_ms), None, err_code, None)
                        )
                        event_id_seq += 1
                        seq_no += 1

                    if rng.random() < 0.65:
                        abandon_reason = "closed_without_submit"
                        t_ms += rng.randint(5_000, 45_000)
                    else:
                        abandon_reason = "inactivity_timeout"
                        t_ms += rng.randint(1_800_000, 5_400_000)

                    abandoned = True
                    break

                # Optional field skip
                if not f.is_required and rng.random() < params["skip_prob"]:
                    t_ms += rng.randint(200, 900)
                    event_rows.append(
                        (event_id_seq, sub_id, seq_no, "field_skipped", f.field_id, _fmt_ts(base_dt, t_ms), None, None, None)
                    )
                    event_id_seq += 1
                    seq_no += 1
                    if rng.random() < params["deferred_prob"]:
                        deferred_fields.append(f)
                    continue

                # Complete field normally
                t_ms += rng.randint(250, 1_200)
                t_start = t_ms
                event_rows.append(
                    (event_id_seq, sub_id, seq_no, "field_started", f.field_id, _fmt_ts(base_dt, t_start), None, None, None)
                )
                event_id_seq += 1
                seq_no += 1

                if rng.random() < params["err_prob"]:
                    n_errs = 2 if rng.random() < 0.22 else 1
                    for _ in range(n_errs):
                        t_ms += rng.randint(2_000, 10_000)
                        err_code = _choose_weighted(rng, params["err_weights"])
                        event_rows.append(
                            (event_id_seq, sub_id, seq_no, "validation_error", f.field_id, _fmt_ts(base_dt, t_ms), None, err_code, None)
                        )
                        event_id_seq += 1
                        seq_no += 1

                sampled_dur = _lognormal_ms(rng, params["median_ms"])
                t_complete = max(t_start + sampled_dur, t_ms + rng.randint(1_200, 6_000))
                dur_ms = t_complete - t_start
                t_ms = t_complete
                event_rows.append(
                    (event_id_seq, sub_id, seq_no, "field_completed", f.field_id, _fmt_ts(base_dt, t_complete), dur_ms, None, None)
                )
                event_id_seq += 1
                seq_no += 1

                val_text, val_num, unit, raw_ans = _generate_synthetic_value(rng, f, tx)
                answers[f.field_key] = raw_ans
                resp_rows.append((sub_id, f.field_id, val_text, val_num, unit))
                completed_fields.append((f, params))

            if abandoned:
                break

        if abandoned:
            # Populate applicability for any remaining unvisited pages
            for f in fields:
                if f.field_id not in applicability_map:
                    app_state, reason = evaluate_field_applicability(f, tx, answers)
                    applicability_map[f.field_id] = (app_state, reason)

            ended_at_str = _fmt_ts(base_dt, t_ms)
            event_rows.append(
                (event_id_seq, sub_id, seq_no, "form_abandoned", None, ended_at_str, None, None, abandon_reason)
            )
            event_id_seq += 1
            status = "abandoned"
            abandoned_count += 1
        else:
            # Complete deferred optional fields
            for f in deferred_fields:
                params = _field_behavior_params(
                    f, form_code, fv.version_number, tx, eng["experience_band"], device_type
                )
                t_ms += rng.randint(400, 1_500)
                t_start = t_ms
                event_rows.append(
                    (event_id_seq, sub_id, seq_no, "field_started", f.field_id, _fmt_ts(base_dt, t_start), None, None, None)
                )
                event_id_seq += 1
                seq_no += 1

                t_complete = t_start + _lognormal_ms(rng, params["median_ms"] * 0.85)
                dur_ms = t_complete - t_start
                t_ms = t_complete
                event_rows.append(
                    (event_id_seq, sub_id, seq_no, "field_completed", f.field_id, _fmt_ts(base_dt, t_complete), dur_ms, None, None)
                )
                event_id_seq += 1
                seq_no += 1

                val_text, val_num, unit, raw_ans = _generate_synthetic_value(rng, f, tx)
                answers[f.field_key] = raw_ans
                resp_rows.append((sub_id, f.field_id, val_text, val_num, unit))
                completed_fields.append((f, params))

            # Post-completion corrections (never double-counted with validation errors)
            for f, params in completed_fields:
                if rng.random() < params["corr_prob"]:
                    n_corr = 2 if rng.random() < 0.12 else 1
                    for _ in range(n_corr):
                        t_ms += rng.randint(2_000, 10_000)
                        edit_ms = rng.randint(4_000, 22_000)
                        t_ms += edit_ms
                        event_rows.append(
                            (event_id_seq, sub_id, seq_no, "field_corrected", f.field_id, _fmt_ts(base_dt, t_ms), edit_ms, None, None)
                        )
                        event_id_seq += 1
                        seq_no += 1

            t_ms += rng.randint(1_000, 4_000)
            ended_at_str = _fmt_ts(base_dt, t_ms)
            event_rows.append(
                (event_id_seq, sub_id, seq_no, "form_submitted", None, ended_at_str, None, None, None)
            )
            event_id_seq += 1
            status = "submitted"
            submitted_count += 1

        sub_rows.append(
            (sub_id, fv.form_version_id, tx["transformer_id"], eng["engineer_id"], device_type, started_at_str, ended_at_str, status)
        )
        for f in fields:
            app_state, reason = applicability_map[f.field_id]
            sf_rows.append((sub_id, f.field_id, app_state, reason))

    # Write analytics.db
    a_conn = create_database(a_path, ANALYTICS_SCHEMA)
    try:
        with a_conn:
            a_conn.executemany(
                "INSERT INTO dataset_metadata (key, value) VALUES (?, ?)",
                [
                    ("is_synthetic", "true"),
                    ("generator_version", GENERATOR_VERSION),
                    ("random_seed", str(seed)),
                    ("generated_at", GENERATED_AT),
                    ("coverage_start", COVERAGE_START),
                    ("coverage_end", COVERAGE_END),
                ],
            )
            a_conn.executemany(
                "INSERT INTO customers (customer_id, name, segment, region, onboarded_on) VALUES (?, ?, ?, ?, ?)",
                [(c["customer_id"], c["name"], c["segment"], c["region"], c["onboarded_on"]) for c in CUSTOMERS],
            )
            a_conn.executemany(
                "INSERT INTO engineers (engineer_id, customer_id, experience_band, active_from) VALUES (?, ?, ?, ?)",
                [(e["engineer_id"], e["customer_id"], e["experience_band"], e["active_from"]) for e in engineers],
            )
            a_conn.executemany(
                """INSERT INTO transformers (
                    transformer_id, customer_id, site_name, transformer_class, phases,
                    winding_count, vector_group, tap_changer_type, tap_positions,
                    cooling_type, preservation_system, rated_power_mva, hv_kv, lv_kv, manufacture_year
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        t["transformer_id"],
                        t["customer_id"],
                        t["site_name"],
                        t["transformer_class"],
                        t["phases"],
                        t["winding_count"],
                        t["vector_group"],
                        t["tap_changer_type"],
                        t["tap_positions"],
                        t["cooling_type"],
                        t["preservation_system"],
                        t["rated_power_mva"],
                        t["hv_kv"],
                        t["lv_kv"],
                        t["manufacture_year"],
                    )
                    for t in transformers
                ],
            )
            a_conn.executemany(
                "INSERT INTO inspection_forms (form_id, form_code, name, category, description) VALUES (?, ?, ?, ?, ?)",
                [(f.form_id, f.form_code, f.name, f.category, f.description) for f in FORMS],
            )
            a_conn.executemany(
                """INSERT INTO form_versions (
                    form_version_id, form_id, version_number, effective_from, effective_to, change_summary
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    (fv.form_version_id, fv.form_id, fv.version_number, fv.effective_from, fv.effective_to, fv.change_summary)
                    for fv in FORM_VERSIONS
                ],
            )
            a_conn.executemany(
                """INSERT INTO form_fields (
                    field_id, form_version_id, field_key, label, page_key, page_order, display_order,
                    field_type, is_required, captures_measurement, unit, validation_rule,
                    visibility_expression, condition_source, controlling_field_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        ff.field_id,
                        ff.form_version_id,
                        ff.field_key,
                        ff.label,
                        ff.page_key,
                        ff.page_order,
                        ff.display_order,
                        ff.field_type,
                        int(ff.is_required),
                        int(ff.captures_measurement),
                        ff.unit,
                        ff.validation_rule_json,
                        ff.visibility_expression,
                        ff.condition_source,
                        ff.controlling_field_key,
                    )
                    for ff in FORM_FIELDS
                ],
            )
            a_conn.executemany(
                """INSERT INTO form_submissions (
                    submission_id, form_version_id, transformer_id, engineer_id,
                    device_type, started_at, ended_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                sub_rows,
            )
            a_conn.executemany(
                """INSERT INTO submission_fields (
                    submission_id, field_id, applicability, applicability_reason
                ) VALUES (?, ?, ?, ?)""",
                sf_rows,
            )
            a_conn.executemany(
                """INSERT INTO analytics_events (
                    event_id, submission_id, sequence_no, event_type, field_id,
                    occurred_at, duration_ms, error_code, abandon_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                event_rows,
            )
            # Materialize read-only analysis views into indexed tables so
            # queries stay sub-100ms even on low-CPU hosting (e.g. Render Free).
            a_conn.executescript(
                """
                CREATE TABLE _mv_field_instances AS SELECT * FROM v_field_instances;
                CREATE TABLE _mv_submissions AS SELECT * FROM v_submissions;
                DROP VIEW v_field_instances;
                DROP VIEW v_submissions;
                ALTER TABLE _mv_submissions RENAME TO v_submissions;
                ALTER TABLE _mv_field_instances RENAME TO v_field_instances;
                CREATE INDEX ix_vsub_form_cust ON v_submissions(form_code, customer_id, started_at);
                CREATE INDEX ix_vsub_version   ON v_submissions(form_version_id, status);
                CREATE INDEX ix_vfi_form_field ON v_field_instances(form_code, field_key);
                CREATE INDEX ix_vfi_cust_form  ON v_field_instances(customer_id, form_code);
                CREATE INDEX ix_vfi_ver_start  ON v_field_instances(form_version_id, started_at);
                CREATE INDEX ix_vfi_sub        ON v_field_instances(submission_id);
                ANALYZE;
                """
            )
    finally:
        a_conn.close()

    # Write responses.db (separate file; never read by analytics layer)
    r_conn = create_database(r_path, RESPONSES_SCHEMA)
    try:
        with r_conn:
            r_conn.executemany(
                "INSERT INTO responses_metadata (key, value) VALUES (?, ?)",
                [
                    ("is_synthetic", "true"),
                    ("generator_version", GENERATOR_VERSION),
                    ("random_seed", str(seed)),
                    ("generated_at", GENERATED_AT),
                    ("disclaimer", "Synthetic values only; never interpret as transformer health diagnosis."),
                ],
            )
            r_conn.executemany(
                "INSERT INTO field_responses (submission_id, field_id, value_text, value_numeric, unit) VALUES (?, ?, ?, ?, ?)",
                resp_rows,
            )
    finally:
        r_conn.close()

    return {
        "analytics_db": str(a_path),
        "responses_db": str(r_path),
        "seed": seed,
        "customers": len(CUSTOMERS),
        "transformers": len(transformers),
        "engineers": len(engineers),
        "forms": len(FORMS),
        "form_versions": len(FORM_VERSIONS),
        "form_fields": len(FORM_FIELDS),
        "submissions": len(sub_rows),
        "submitted": submitted_count,
        "abandoned": abandoned_count,
        "submission_fields": len(sf_rows),
        "analytics_events": len(event_rows),
        "field_responses": len(resp_rows),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic FormLens AI SQLite databases.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed (default: 42)")
    parser.add_argument("--analytics-db", type=Path, default=None, help="Output path for analytics.db")
    parser.add_argument("--responses-db", type=Path, default=None, help="Output path for responses.db")
    args = parser.parse_args()
    summary = generate_dataset(args.analytics_db, args.responses_db, seed=args.seed)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
