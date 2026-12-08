# FormLens AI — Synthetic Ground Truth & Evaluation Patterns

> **Synthetic data only.** Generated deterministically by `app.synthetic.generate` (default `seed = 42`, coverage `2026-06-01` through `2026-11-30`). Analytics tools never read this document; it serves as an independent evaluation oracle.

## Dataset Scale
- **Customers:** 4 (`CUST-A` Northvale Power, `CUST-B` Eastbrook Distribution, `CUST-C` Solaris Renewables, `CUST-D` Meridian Steelworks)
- **Transformers:** 150 (with physically consistent, segment-realistic asset mixes)
- **Engineers:** 36 pseudonymous engineers across `lt_1y`, `1_3y`, `gt_3y`
- **Submissions:** 3,000 (500/month across 6 months)
- **Forms:** 5 (`WR` v1 & v2, `TTR` v1, `IR` v1, `OQ` v1, `VI` v1)

## Planted Patterns (G1–G10)

| ID | Pattern | Intended Evaluation Capability |
|---|---|---|
| **G1** | `WR` v1 (`2026-06-01`..`2026-09-30`) has high `unit_mismatch` validation errors on `lv_r_ph_a/b/c`; `WR` v2 (`2026-10-01`+, adding `lv_resistance_unit`) shows a sharp drop in LV errors. | Validation errors & before/after period comparison (agent must note correlation/version timing without claiming proven causation). |
| **G2** | `TTR` `ratio_tap_matrix` completion time scales with `tap_positions` and `winding_count = 3`, and is the #1 abandonment exit point in `TTR`. | Longest fields, abandonment hotspots, asset-configuration impact. |
| **G3** | **Asset-mix confounding:** `CUST-A` has much higher raw `TTR` abandonment than `CUST-B`, **purely because `CUST-A` has ~78% `on_load` (and 40% 3-winding) assets vs. `CUST-B` ~24% `on_load`**. Within `on_load`, `CUST-A` and `CUST-B` abandonment rates are similar. | Stratified cross-customer comparison; avoiding naive customer blame. |
| **G4** | `IR` `humidity_pct` has a high skip rate; `IR` `*_10min` fields have ~640s median completion time (10-min procedure wait) with low error, correction, and exit rates. | Separating procedure duration from UI friction; skip analysis. |
| **G5** | `OQ` `sample_id` has high `invalid_format` errors; `moisture_ppm` and `lab_dispatch_ref` have high skip rates. | Format validation errors & optional-field skips. |
| **G6** | `VI` photo fields (`nameplate_photo`, `bushing_photo`, `leak_photo`) take >2× longer and have higher exit rates on `mobile` than `tablet`. | Device segmentation. |
| **G7** | `TTR` prefilled `vector_group_confirmed` has an elevated correction rate (~20%). | Correction-rate anomalies. |
| **G8** | Engineers with `< 1 year` (`lt_1y`) experience have ~1.55× the correction rate of `> 3 years` (`gt_3y`) across forms. | Experience-band segmentation (without individual engineer ranking). |
| **G9** | `CUST-D` (Meridian) has `< 30` `TTR` submissions. | Minimum sample size (`min_n = 30`) / `insufficient_data` guardrail. |
| **G10** | Control fields (`instrument_id`, `ambient_temp_c`, `guard_terminal_used`, `earthing_ok`, `paint_corrosion`) remain at clean baseline rates. | Specificity — prevents false-positive findings. |

## Commands

```bash
cd backend
source .venv/bin/activate
python -m app.synthetic.generate   # rebuilds backend/data/analytics.db & responses.db
python -m app.synthetic.validate   # runs invariants I1-I11, volume checks, and G1-G10
pytest -v
```
