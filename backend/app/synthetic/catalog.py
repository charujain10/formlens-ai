"""Synthetic SurveyJS inspection form catalog and applicability evaluator.

Defines the five oil-immersed transformer inspection forms (six versions total,
including the Winding Resistance v1 -> v2 change on 2026-10-01) and deterministic
rules for evaluating field applicability per transformer asset and session answers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FormSpec:
    form_id: str
    form_code: str
    name: str
    category: str
    description: str


@dataclass(frozen=True)
class FormVersionSpec:
    form_version_id: str
    form_id: str
    version_number: int
    effective_from: str
    effective_to: str | None
    change_summary: str


@dataclass(frozen=True)
class FieldSpec:
    form_version_id: str
    field_key: str
    label: str
    page_key: str
    page_order: int
    display_order: int
    field_type: str
    is_required: bool
    captures_measurement: bool
    unit: str | None = None
    validation_rule: dict[str, Any] | None = None
    visibility_expression: str | None = None
    condition_source: str = "always"
    controlling_field_key: str | None = None

    @property
    def field_id(self) -> str:
        return f"{self.form_version_id}:{self.field_key}"

    @property
    def validation_rule_json(self) -> str | None:
        return json.dumps(self.validation_rule, sort_keys=True) if self.validation_rule else None


FORMS: tuple[FormSpec, ...] = (
    FormSpec(
        form_id="FORM-WR",
        form_code="WR",
        name="Winding Resistance Test",
        category="electrical_test",
        description="DC winding resistance measurements across HV, LV, and tertiary windings and tap positions.",
    ),
    FormSpec(
        form_id="FORM-TTR",
        form_code="TTR",
        name="Transformer Turns Ratio (TTR) Test",
        category="electrical_test",
        description="Voltage ratio, phase deviation, and excitation current measurements across taps and windings.",
    ),
    FormSpec(
        form_id="FORM-IR",
        form_code="IR",
        name="Insulation Resistance Test",
        category="electrical_test",
        description="1-minute and 10-minute insulation resistance measurements between windings, core, and ground.",
    ),
    FormSpec(
        form_id="FORM-OQ",
        form_code="OQ",
        name="Oil Quality Testing",
        category="oil_test",
        description="Oil sampling, on-site breakdown voltage and moisture checks, and DGA lab dispatch.",
    ),
    FormSpec(
        form_id="FORM-VI",
        form_code="VI",
        name="Visual Inspection",
        category="visual_inspection",
        description="External physical inspection covering nameplate, leaks, bushings, conservator, cooling, and earthing.",
    ),
)

FORM_VERSIONS: tuple[FormVersionSpec, ...] = (
    FormVersionSpec(
        form_version_id="FORM-WR-v1",
        form_id="FORM-WR",
        version_number=1,
        effective_from="2026-06-01",
        effective_to="2026-10-01",
        change_summary="Initial SurveyJS release",
    ),
    FormVersionSpec(
        form_version_id="FORM-WR-v2",
        form_id="FORM-WR",
        version_number=2,
        effective_from="2026-10-01",
        effective_to=None,
        change_summary="Added explicit LV resistance unit selector (Ω/mΩ) and clarified LV input labels",
    ),
    FormVersionSpec(
        form_version_id="FORM-TTR-v1",
        form_id="FORM-TTR",
        version_number=1,
        effective_from="2026-06-01",
        effective_to=None,
        change_summary="Initial SurveyJS release",
    ),
    FormVersionSpec(
        form_version_id="FORM-IR-v1",
        form_id="FORM-IR",
        version_number=1,
        effective_from="2026-06-01",
        effective_to=None,
        change_summary="Initial SurveyJS release",
    ),
    FormVersionSpec(
        form_version_id="FORM-OQ-v1",
        form_id="FORM-OQ",
        version_number=1,
        effective_from="2026-06-01",
        effective_to=None,
        change_summary="Initial SurveyJS release",
    ),
    FormVersionSpec(
        form_version_id="FORM-VI-v1",
        form_id="FORM-VI",
        version_number=1,
        effective_from="2026-06-01",
        effective_to=None,
        change_summary="Initial SurveyJS release",
    ),
)


def _wr_fields(version_id: str, *, include_lv_unit: bool) -> list[FieldSpec]:
    fields: list[FieldSpec] = []
    order = 1

    def add(**kwargs: Any) -> None:
        nonlocal order
        fields.append(FieldSpec(form_version_id=version_id, display_order=order, **kwargs))
        order += 1

    # Page 1: setup
    add(
        field_key="instrument_id",
        label="Winding Resistance Meter ID",
        page_key="setup",
        page_order=1,
        field_type="text",
        is_required=True,
        captures_measurement=False,
        validation_rule={"type": "regex", "pattern": "^WRM-[0-9]{4}$"},
    )
    add(
        field_key="ambient_temp_c",
        label="Ambient Temperature",
        page_key="setup",
        page_order=1,
        field_type="number",
        is_required=True,
        captures_measurement=False,
        unit="°C",
        validation_rule={"type": "numeric", "min": -20, "max": 60},
    )
    add(
        field_key="top_oil_temp_c",
        label="Top Oil Temperature",
        page_key="setup",
        page_order=1,
        field_type="number",
        is_required=True,
        captures_measurement=False,
        unit="°C",
        validation_rule={"type": "numeric", "min": -10, "max": 115},
    )
    add(
        field_key="test_current_a",
        label="DC Test Current",
        page_key="setup",
        page_order=1,
        field_type="number",
        is_required=True,
        captures_measurement=False,
        unit="A",
        validation_rule={"type": "numeric", "min": 0.1, "max": 100},
    )

    # Page 2: hv_winding
    add(
        field_key="hv_r_ph_a",
        label="HV Winding Resistance Phase A",
        page_key="hv_winding",
        page_order=2,
        field_type="number",
        is_required=True,
        captures_measurement=True,
        unit="Ω",
        validation_rule={"type": "numeric", "min": 0.01, "max": 100},
    )
    add(
        field_key="hv_r_ph_b",
        label="HV Winding Resistance Phase B",
        page_key="hv_winding",
        page_order=2,
        field_type="number",
        is_required=True,
        captures_measurement=True,
        unit="Ω",
        validation_rule={"type": "numeric", "min": 0.01, "max": 100},
        visibility_expression="{asset.phases} = 3",
        condition_source="asset",
    )
    add(
        field_key="hv_r_ph_c",
        label="HV Winding Resistance Phase C",
        page_key="hv_winding",
        page_order=2,
        field_type="number",
        is_required=True,
        captures_measurement=True,
        unit="Ω",
        validation_rule={"type": "numeric", "min": 0.01, "max": 100},
        visibility_expression="{asset.phases} = 3",
        condition_source="asset",
    )
    add(
        field_key="hv_tap_resistance_matrix",
        label="HV Tap Position Resistance Matrix",
        page_key="hv_winding",
        page_order=2,
        field_type="matrix",
        is_required=True,
        captures_measurement=True,
        unit="Ω",
        validation_rule={"type": "matrix_numeric", "min": 0.01, "max": 100},
        visibility_expression="{asset.tap_changer_type} != 'none'",
        condition_source="asset",
    )

    # Page 3: lv_winding
    if include_lv_unit:
        add(
            field_key="lv_resistance_unit",
            label="LV Resistance Entry Unit",
            page_key="lv_winding",
            page_order=3,
            field_type="dropdown",
            is_required=True,
            captures_measurement=False,
            validation_rule={"type": "choice", "options": ["Ω", "mΩ"]},
        )
    lv_label_suffix = " (in selected unit)" if include_lv_unit else ""
    add(
        field_key="lv_r_ph_a",
        label=f"LV Winding Resistance Phase A{lv_label_suffix}",
        page_key="lv_winding",
        page_order=3,
        field_type="number",
        is_required=True,
        captures_measurement=True,
        unit="mΩ",
        validation_rule={"type": "numeric", "min": 0.1, "max": 5000},
    )
    add(
        field_key="lv_r_ph_b",
        label=f"LV Winding Resistance Phase B{lv_label_suffix}",
        page_key="lv_winding",
        page_order=3,
        field_type="number",
        is_required=True,
        captures_measurement=True,
        unit="mΩ",
        validation_rule={"type": "numeric", "min": 0.1, "max": 5000},
        visibility_expression="{asset.phases} = 3",
        condition_source="asset",
    )
    add(
        field_key="lv_r_ph_c",
        label=f"LV Winding Resistance Phase C{lv_label_suffix}",
        page_key="lv_winding",
        page_order=3,
        field_type="number",
        is_required=True,
        captures_measurement=True,
        unit="mΩ",
        validation_rule={"type": "numeric", "min": 0.1, "max": 5000},
        visibility_expression="{asset.phases} = 3",
        condition_source="asset",
    )

    # Page 4: tv_and_summary
    add(
        field_key="tv_r_matrix",
        label="Tertiary Winding Resistance Matrix",
        page_key="tv_and_summary",
        page_order=4,
        field_type="matrix",
        is_required=True,
        captures_measurement=True,
        unit="mΩ",
        validation_rule={"type": "matrix_numeric", "min": 0.1, "max": 5000},
        visibility_expression="{asset.winding_count} = 3",
        condition_source="asset",
    )
    add(
        field_key="reference_temp_c",
        label="Reference Correction Temperature",
        page_key="tv_and_summary",
        page_order=4,
        field_type="dropdown",
        is_required=True,
        captures_measurement=False,
        unit="°C",
        validation_rule={"type": "choice", "options": ["75", "85"]},
    )
    add(
        field_key="remarks",
        label="Winding Resistance Test Remarks",
        page_key="tv_and_summary",
        page_order=4,
        field_type="comment",
        is_required=False,
        captures_measurement=False,
    )
    return fields


def _ttr_fields() -> list[FieldSpec]:
    v = "FORM-TTR-v1"
    specs = [
        # Page 1: setup
        ("instrument_id", "TTR Analyzer ID", "setup", 1, "text", True, False, None, {"type": "regex", "pattern": "^TTR-[0-9]{4}$"}, None, "always", None),
        ("test_voltage_v", "TTR Excitation Voltage", "setup", 1, "dropdown", True, False, "V", {"type": "choice", "options": ["40", "100", "250"]}, None, "always", None),
        ("vector_group_confirmed", "Confirmed Vector Group", "setup", 1, "dropdown", True, False, None, {"type": "choice", "options": ["Dyn11", "Dyn1", "YNd1", "YNyn0", "YNyn0d1", "YNyn0d11", "Ii0"]}, None, "always", None),
        # Page 2: nominal_ratios
        ("ratio_nominal_ph_a", "Nominal Turns Ratio Phase A", "nominal_ratios", 2, "number", True, True, None, {"type": "numeric", "min": 1.0, "max": 500.0}, None, "always", None),
        ("ratio_nominal_ph_b", "Nominal Turns Ratio Phase B", "nominal_ratios", 2, "number", True, True, None, {"type": "numeric", "min": 1.0, "max": 500.0}, "{asset.phases} = 3", "asset", None),
        ("ratio_nominal_ph_c", "Nominal Turns Ratio Phase C", "nominal_ratios", 2, "number", True, True, None, {"type": "numeric", "min": 1.0, "max": 500.0}, "{asset.phases} = 3", "asset", None),
        # Page 3: tap_and_tertiary
        ("ratio_tap_matrix", "Tap Changer Turns Ratio Matrix", "tap_and_tertiary", 3, "matrix", True, True, None, {"type": "matrix_numeric", "min": 0.5, "max": 600.0}, "{asset.tap_changer_type} != 'none'", "asset", None),
        ("tertiary_ratio_matrix", "Tertiary Winding Ratio Matrix", "tap_and_tertiary", 3, "matrix", True, True, None, {"type": "matrix_numeric", "min": 0.5, "max": 600.0}, "{asset.winding_count} = 3", "asset", None),
        # Page 4: diagnostics_and_notes
        ("excitation_current_matrix", "Excitation Current Matrix", "diagnostics_and_notes", 4, "matrix", False, True, "mA", {"type": "matrix_numeric", "min": 0.01, "max": 500.0}, "{asset.phases} = 3", "asset", None),
        ("phase_deviation_deg", "Phase Angle Deviation", "diagnostics_and_notes", 4, "number", False, True, "deg", {"type": "numeric", "min": -180.0, "max": 180.0}, None, "always", None),
        ("remarks", "TTR Test Remarks", "diagnostics_and_notes", 4, "comment", False, False, None, None, None, "always", None),
    ]
    return [
        FieldSpec(
            form_version_id=v,
            field_key=fk,
            label=lbl,
            page_key=pk,
            page_order=po,
            display_order=idx,
            field_type=ft,
            is_required=req,
            captures_measurement=cm,
            unit=unit,
            validation_rule=vr,
            visibility_expression=ve,
            condition_source=cs,
            controlling_field_key=cfk,
        )
        for idx, (fk, lbl, pk, po, ft, req, cm, unit, vr, ve, cs, cfk) in enumerate(specs, start=1)
    ]


def _ir_fields() -> list[FieldSpec]:
    v = "FORM-IR-v1"
    specs = [
        # Page 1: setup
        ("test_voltage_kv", "DC Insulation Test Voltage", "setup", 1, "dropdown", True, False, "kV", {"type": "choice", "options": ["1", "2.5", "5"]}, None, "always", None),
        ("ambient_temp_c", "Ambient Temperature", "setup", 1, "number", True, False, "°C", {"type": "numeric", "min": -20, "max": 60}, None, "always", None),
        ("humidity_pct", "Relative Humidity", "setup", 1, "number", False, False, "%", {"type": "numeric", "min": 0, "max": 100}, None, "always", None),
        ("ir_unit", "Insulation Resistance Unit", "setup", 1, "dropdown", True, False, None, {"type": "choice", "options": ["MΩ", "GΩ"]}, None, "always", None),
        ("guard_terminal_used", "Guard Terminal Connected", "setup", 1, "boolean", True, False, None, None, None, "always", None),
        # Page 2: primary_ir
        ("ir_hv_lv_1min", "HV-LV Insulation Resistance (1 min)", "primary_ir", 2, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, None, "always", None),
        ("ir_hv_lv_10min", "HV-LV Insulation Resistance (10 min)", "primary_ir", 2, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, None, "always", None),
        ("ir_hv_gnd_1min", "HV-Ground Insulation Resistance (1 min)", "primary_ir", 2, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, None, "always", None),
        ("ir_hv_gnd_10min", "HV-Ground Insulation Resistance (10 min)", "primary_ir", 2, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, None, "always", None),
        ("ir_lv_gnd_1min", "LV-Ground Insulation Resistance (1 min)", "primary_ir", 2, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, None, "always", None),
        ("ir_lv_gnd_10min", "LV-Ground Insulation Resistance (10 min)", "primary_ir", 2, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, None, "always", None),
        # Page 3: additional_ir
        ("ir_tv_gnd_1min", "Tertiary-Ground Insulation Resistance (1 min)", "additional_ir", 3, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, "{asset.winding_count} = 3", "asset", None),
        ("ir_tv_gnd_10min", "Tertiary-Ground Insulation Resistance (10 min)", "additional_ir", 3, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, "{asset.winding_count} = 3", "asset", None),
        ("ir_hv_tv_1min", "HV-Tertiary Insulation Resistance (1 min)", "additional_ir", 3, "number", True, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, "{asset.winding_count} = 3", "asset", None),
        ("ir_core_gnd", "Core-to-Ground Insulation Resistance", "additional_ir", 3, "number", False, True, "MΩ", {"type": "numeric", "min": 1, "max": 500000}, "{asset.transformer_class} = 'power'", "asset", None),
        ("remarks", "Insulation Resistance Remarks", "additional_ir", 3, "comment", False, False, None, None, None, "always", None),
    ]
    return [
        FieldSpec(
            form_version_id=v,
            field_key=fk,
            label=lbl,
            page_key=pk,
            page_order=po,
            display_order=idx,
            field_type=ft,
            is_required=req,
            captures_measurement=cm,
            unit=unit,
            validation_rule=vr,
            visibility_expression=ve,
            condition_source=cs,
            controlling_field_key=cfk,
        )
        for idx, (fk, lbl, pk, po, ft, req, cm, unit, vr, ve, cs, cfk) in enumerate(specs, start=1)
    ]


def _oq_fields() -> list[FieldSpec]:
    v = "FORM-OQ-v1"
    specs = [
        # Page 1: sampling
        ("sample_point", "Oil Sampling Valve Point", "sampling", 1, "dropdown", True, False, None, {"type": "choice", "options": ["Main Tank Bottom", "Main Tank Top", "OLTC Diverter"]}, None, "always", None),
        ("sample_id", "Oil Sample Bottle ID", "sampling", 1, "text", True, False, None, {"type": "regex", "pattern": "^OS-2026-[0-9]{5}$"}, None, "always", None),
        ("sample_temp_c", "Oil Sample Temperature", "sampling", 1, "number", True, True, "°C", {"type": "numeric", "min": 0, "max": 100}, None, "always", None),
        ("oil_colour", "Visual Oil Colour", "sampling", 1, "dropdown", True, True, None, {"type": "choice", "options": ["Clear/Pale", "Yellow", "Amber", "Dark"]}, None, "always", None),
        ("oltc_compartment_sampled", "OLTC Compartment Sampled", "sampling", 1, "boolean", True, False, None, None, "{asset.tap_changer_type} = 'on_load'", "asset", None),
        ("breather_silica_colour", "Conservator Breather Silica Gel Colour", "sampling", 1, "dropdown", True, False, None, {"type": "choice", "options": ["Orange", "Blue", "Pink", "Green"]}, "{asset.preservation_system} = 'conservator'", "asset", None),
        # Page 2: onsite_tests
        ("bdv_kv", "On-Site Breakdown Voltage (BDV)", "onsite_tests", 2, "number", True, True, "kV", {"type": "numeric", "min": 5, "max": 100}, None, "always", None),
        ("moisture_ppm", "On-Site Moisture Content", "onsite_tests", 2, "number", False, True, "ppm", {"type": "numeric", "min": 1, "max": 120}, None, "always", None),
        ("dga_requested", "DGA Laboratory Analysis Requested", "onsite_tests", 2, "boolean", True, False, None, None, None, "always", None),
        # Page 3: dga_dispatch
        ("dga_lab_name", "Receiving DGA Laboratory", "dga_dispatch", 3, "dropdown", True, False, None, {"type": "choice", "options": ["Central Oil Lab", "GridChem Analytics", "Regional Lab B"]}, "{dga_requested} = true", "answer", "dga_requested"),
        ("lab_dispatch_ref", "Courier / Lab Dispatch Reference", "dga_dispatch", 3, "text", False, False, None, {"type": "regex", "pattern": "^LAB-[0-9]{6}$"}, "{dga_requested} = true", "answer", "dga_requested"),
        ("remarks", "Oil Quality Remarks", "dga_dispatch", 3, "comment", False, False, None, None, None, "always", None),
    ]
    return [
        FieldSpec(
            form_version_id=v,
            field_key=fk,
            label=lbl,
            page_key=pk,
            page_order=po,
            display_order=idx,
            field_type=ft,
            is_required=req,
            captures_measurement=cm,
            unit=unit,
            validation_rule=vr,
            visibility_expression=ve,
            condition_source=cs,
            controlling_field_key=cfk,
        )
        for idx, (fk, lbl, pk, po, ft, req, cm, unit, vr, ve, cs, cfk) in enumerate(specs, start=1)
    ]


def _vi_fields() -> list[FieldSpec]:
    v = "FORM-VI-v1"
    specs = [
        # Page 1: identification_and_leaks
        ("nameplate_photo", "Asset Nameplate Photo", "identification_and_leaks", 1, "file", True, False, None, {"type": "file", "max_mb": 10}, None, "always", None),
        ("oil_leak_observed", "Visible Oil Leak Observed", "identification_and_leaks", 1, "boolean", True, False, None, None, None, "always", None),
        # Page 2: leak_details
        ("leak_location", "Primary Oil Leak Location", "leak_details", 2, "dropdown", True, False, None, {"type": "choice", "options": ["HV Bushing Gasket", "LV Bushing Gasket", "Radiator Valve", "Main Tank Flange", "OLTC Drain"]}, "{oil_leak_observed} = true", "answer", "oil_leak_observed"),
        ("leak_photo", "Oil Leak Evidence Photo", "leak_details", 2, "file", True, False, None, {"type": "file", "max_mb": 10}, "{oil_leak_observed} = true", "answer", "oil_leak_observed"),
        # Page 3: components
        ("bushing_condition", "Bushing External Condition", "components", 3, "radiogroup", True, False, None, {"type": "choice", "options": ["Clean/Intact", "Minor Contamination", "Chipped/Cracked"]}, None, "always", None),
        ("bushing_photo", "Bushing Inspection Photo", "components", 3, "file", False, False, None, {"type": "file", "max_mb": 10}, None, "always", None),
        ("conservator_oil_level", "Conservator Oil Level Gauge", "components", 3, "dropdown", True, False, None, {"type": "choice", "options": ["Normal", "Low", "High"]}, "{asset.preservation_system} = 'conservator'", "asset", None),
        ("silica_gel_colour", "Breather Silica Gel Colour", "components", 3, "dropdown", True, False, None, {"type": "choice", "options": ["Orange", "Blue", "Pink"]}, "{asset.preservation_system} = 'conservator'", "asset", None),
        ("buchholz_relay_checked", "Buchholz Relay Gas/Oil Sight Check", "components", 3, "boolean", True, False, None, None, "{asset.preservation_system} = 'conservator' and {asset.transformer_class} = 'power'", "asset", None),
        ("cooling_fans_operational", "Cooling Fans / Pumps Operational", "components", 3, "boolean", True, False, None, None, "{asset.cooling_type} in ['ONAF','OFAF']", "asset", None),
        ("oltc_counter_reading", "OLTC Operations Counter Reading", "components", 3, "number", True, False, None, {"type": "numeric", "min": 0, "max": 999999}, "{asset.tap_changer_type} = 'on_load'", "asset", None),
        # Page 4: general
        ("paint_corrosion", "Tank Paint & Corrosion Condition", "general", 4, "radiogroup", True, False, None, {"type": "choice", "options": ["Good", "Minor Surface Rust", "Significant Corrosion"]}, None, "always", None),
        ("earthing_ok", "Tank & Neutral Earthing Connections Intact", "general", 4, "boolean", True, False, None, None, None, "always", None),
        ("general_remarks", "General Visual Inspection Remarks", "general", 4, "comment", False, False, None, None, None, "always", None),
    ]
    return [
        FieldSpec(
            form_version_id=v,
            field_key=fk,
            label=lbl,
            page_key=pk,
            page_order=po,
            display_order=idx,
            field_type=ft,
            is_required=req,
            captures_measurement=cm,
            unit=unit,
            validation_rule=vr,
            visibility_expression=ve,
            condition_source=cs,
            controlling_field_key=cfk,
        )
        for idx, (fk, lbl, pk, po, ft, req, cm, unit, vr, ve, cs, cfk) in enumerate(specs, start=1)
    ]


FORM_FIELDS: tuple[FieldSpec, ...] = tuple(
    _wr_fields("FORM-WR-v1", include_lv_unit=False)
    + _wr_fields("FORM-WR-v2", include_lv_unit=True)
    + _ttr_fields()
    + _ir_fields()
    + _oq_fields()
    + _vi_fields()
)

FIELDS_BY_VERSION: dict[str, tuple[FieldSpec, ...]] = {
    fv.form_version_id: tuple(
        sorted(
            (f for f in FORM_FIELDS if f.form_version_id == fv.form_version_id),
            key=lambda f: f.display_order,
        )
    )
    for fv in FORM_VERSIONS
}


def select_form_version(form_code: str, started_date: str) -> FormVersionSpec:
    """Return the active FormVersionSpec for a form_code on a YYYY-MM-DD UTC date."""
    form_id = f"FORM-{form_code}"
    for fv in FORM_VERSIONS:
        if fv.form_id != form_id:
            continue
        if started_date >= fv.effective_from and (
            fv.effective_to is None or started_date < fv.effective_to
        ):
            return fv
    raise ValueError(f"No active form version for {form_code} on {started_date}")


def evaluate_field_applicability(
    field: FieldSpec,
    transformer: dict[str, Any],
    answers: dict[str, Any],
) -> tuple[str, str]:
    """Evaluate field applicability ('applicable', 'hidden', or 'undetermined') and reason."""
    if field.condition_source == "always":
        return "applicable", "always"

    if field.condition_source == "asset":
        expr = field.visibility_expression or ""
        if expr == "{asset.phases} = 3":
            ok = transformer["phases"] == 3
            return ("applicable" if ok else "hidden"), f"asset: phases={transformer['phases']}"
        if expr == "{asset.tap_changer_type} != 'none'":
            ok = transformer["tap_changer_type"] != "none"
            return (
                ("applicable" if ok else "hidden"),
                f"asset: tap_changer_type={transformer['tap_changer_type']}",
            )
        if expr == "{asset.tap_changer_type} = 'on_load'":
            ok = transformer["tap_changer_type"] == "on_load"
            return (
                ("applicable" if ok else "hidden"),
                f"asset: tap_changer_type={transformer['tap_changer_type']}",
            )
        if expr == "{asset.winding_count} = 3":
            ok = transformer["winding_count"] == 3
            return (
                ("applicable" if ok else "hidden"),
                f"asset: winding_count={transformer['winding_count']}",
            )
        if expr == "{asset.transformer_class} = 'power'":
            ok = transformer["transformer_class"] == "power"
            return (
                ("applicable" if ok else "hidden"),
                f"asset: transformer_class={transformer['transformer_class']}",
            )
        if expr == "{asset.preservation_system} = 'conservator'":
            ok = transformer["preservation_system"] == "conservator"
            return (
                ("applicable" if ok else "hidden"),
                f"asset: preservation_system={transformer['preservation_system']}",
            )
        if expr == "{asset.preservation_system} = 'conservator' and {asset.transformer_class} = 'power'":
            ok = (
                transformer["preservation_system"] == "conservator"
                and transformer["transformer_class"] == "power"
            )
            return (
                ("applicable" if ok else "hidden"),
                (
                    f"asset: preservation_system={transformer['preservation_system']}, "
                    f"transformer_class={transformer['transformer_class']}"
                ),
            )
        if expr == "{asset.cooling_type} in ['ONAF','OFAF']":
            ok = transformer["cooling_type"] in ("ONAF", "OFAF")
            return (
                ("applicable" if ok else "hidden"),
                f"asset: cooling_type={transformer['cooling_type']}",
            )
        raise ValueError(f"Unsupported asset visibility expression: {expr}")

    if field.condition_source == "answer":
        ctrl = field.controlling_field_key
        if not ctrl or ctrl not in answers:
            return "undetermined", f"answer: {ctrl} not completed before abandonment"
        val = bool(answers[ctrl])
        return ("applicable" if val else "hidden"), f"answer: {ctrl}={'true' if val else 'false'}"

    raise ValueError(f"Unknown condition_source: {field.condition_source}")
