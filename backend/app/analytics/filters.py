"""Validated query filters, parameterized SQL WHERE builder, and response metadata."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Sequence

from app.analytics.definitions import METRIC_DEFINITIONS, MIN_SAMPLE_SIZE

VALID_DEVICE_TYPES = frozenset({"mobile", "tablet"})
VALID_EXPERIENCE_BANDS = frozenset({"lt_1y", "1_3y", "gt_3y"})
VALID_TAP_CHANGER_TYPES = frozenset({"none", "off_circuit", "on_load"})
VALID_WINDING_COUNTS = frozenset({2, 3})

BOUNDARY_NOTICE = (
    "Form usability analytics only (synthetic data). Electrical readings are stored "
    "separately in responses.db and are never interpreted as transformer health diagnoses."
)


def parse_iso_date(value: str, label: str = "date") -> date:
    """Validate and parse a YYYY-MM-DD date string."""
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Invalid {label} '{value}': expected YYYY-MM-DD") from exc


@dataclass(frozen=True)
class AnalyticsFilters:
    customer_id: str | None = None
    form_code: str | None = None
    form_version_id: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    device_type: str | None = None
    experience_band: str | None = None
    tap_changer_type: str | None = None
    winding_count: int | None = None

    def __post_init__(self) -> None:
        if self.form_code is not None:
            object.__setattr__(self, "form_code", self.form_code.strip().upper())

        parsed_start: date | None = None
        parsed_end: date | None = None
        if self.start_date is not None:
            parsed_start = parse_iso_date(self.start_date, "start_date")
        if self.end_date is not None:
            parsed_end = parse_iso_date(self.end_date, "end_date")
        if parsed_start is not None and parsed_end is not None and parsed_start > parsed_end:
            raise ValueError(
                f"start_date ({self.start_date}) cannot be after end_date ({self.end_date})"
            )

        if self.device_type is not None and self.device_type not in VALID_DEVICE_TYPES:
            raise ValueError(
                f"Invalid device_type '{self.device_type}': expected one of {sorted(VALID_DEVICE_TYPES)}"
            )
        if self.experience_band is not None and self.experience_band not in VALID_EXPERIENCE_BANDS:
            raise ValueError(
                f"Invalid experience_band '{self.experience_band}': expected one of {sorted(VALID_EXPERIENCE_BANDS)}"
            )
        if self.tap_changer_type is not None and self.tap_changer_type not in VALID_TAP_CHANGER_TYPES:
            raise ValueError(
                f"Invalid tap_changer_type '{self.tap_changer_type}': expected one of {sorted(VALID_TAP_CHANGER_TYPES)}"
            )
        if self.winding_count is not None and self.winding_count not in VALID_WINDING_COUNTS:
            raise ValueError(
                f"Invalid winding_count '{self.winding_count}': expected one of {sorted(VALID_WINDING_COUNTS)}"
            )

    def active_dict(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in {
                "customer_id": self.customer_id,
                "form_code": self.form_code,
                "form_version_id": self.form_version_id,
                "start_date": self.start_date,
                "end_date": self.end_date,
                "device_type": self.device_type,
                "experience_band": self.experience_band,
                "tap_changer_type": self.tap_changer_type,
                "winding_count": self.winding_count,
            }.items()
            if v is not None
        }


def build_where(filters: AnalyticsFilters, *, alias: str = "") -> tuple[str, list[Any]]:
    """Build a parameterized SQL WHERE clause for v_submissions / v_field_instances."""
    prefix = f"{alias}." if alias else ""
    clauses: list[str] = []
    params: list[Any] = []

    if filters.customer_id is not None:
        clauses.append(f"{prefix}customer_id = ?")
        params.append(filters.customer_id)
    if filters.form_code is not None:
        clauses.append(f"{prefix}form_code = ?")
        params.append(filters.form_code)
    if filters.form_version_id is not None:
        clauses.append(f"{prefix}form_version_id = ?")
        params.append(filters.form_version_id)
    if filters.start_date is not None:
        clauses.append(f"substr({prefix}started_at, 1, 10) >= ?")
        params.append(filters.start_date)
    if filters.end_date is not None:
        clauses.append(f"substr({prefix}started_at, 1, 10) <= ?")
        params.append(filters.end_date)
    if filters.device_type is not None:
        clauses.append(f"{prefix}device_type = ?")
        params.append(filters.device_type)
    if filters.experience_band is not None:
        clauses.append(f"{prefix}experience_band = ?")
        params.append(filters.experience_band)
    if filters.tap_changer_type is not None:
        clauses.append(f"{prefix}tap_changer_type = ?")
        params.append(filters.tap_changer_type)
    if filters.winding_count is not None:
        clauses.append(f"{prefix}winding_count = ?")
        params.append(filters.winding_count)

    sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return sql, params


def validate_min_n(min_n: int) -> int:
    if min_n < 1:
        raise ValueError(f"min_sample_size must be >= 1, got {min_n}")
    return min_n


def get_dataset_metadata(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM dataset_metadata").fetchall()
    return {r["key"]: r["value"] for r in rows}


def build_response_meta(
    conn: sqlite3.Connection,
    filters: AnalyticsFilters,
    *,
    metric_keys: Sequence[str],
    min_n: int = MIN_SAMPLE_SIZE,
) -> dict[str, Any]:
    """Build standard provenance, date range, version list, and metric definitions."""
    ds_meta = get_dataset_metadata(conn)
    where_sql, params = build_where(filters)
    versions = [
        r[0]
        for r in conn.execute(
            f"SELECT DISTINCT form_version_id FROM v_submissions {where_sql} ORDER BY form_version_id",
            params,
        ).fetchall()
    ]
    return {
        "dataset": {
            "is_synthetic": ds_meta.get("is_synthetic", "true") == "true",
            "generator_version": ds_meta.get("generator_version"),
            "random_seed": ds_meta.get("random_seed"),
            "coverage_start": ds_meta.get("coverage_start"),
            "coverage_end": ds_meta.get("coverage_end"),
        },
        "date_range": {
            "start_date": filters.start_date or ds_meta.get("coverage_start"),
            "end_date": filters.end_date or ds_meta.get("coverage_end"),
            "bounds": "inclusive_utc_dates",
        },
        "filters": filters.active_dict(),
        "form_versions_included": versions,
        "min_sample_size": min_n,
        "metric_definitions": {
            k: asdict(METRIC_DEFINITIONS[k]) for k in metric_keys
        },
        "boundary_notice": BOUNDARY_NOTICE,
    }
