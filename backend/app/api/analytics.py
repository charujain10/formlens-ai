"""FastAPI REST endpoints for deterministic form-usability analytics."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Query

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

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


def _run_readonly(fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        with analytics_connection() as conn:
            return fn(conn, *args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _build_filters(
    *,
    customer_id: str | None = None,
    form_code: str | None = None,
    form_version_id: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    device_type: str | None = None,
    experience_band: str | None = None,
    tap_changer_type: str | None = None,
    winding_count: int | None = None,
) -> AnalyticsFilters:
    try:
        return AnalyticsFilters(
            customer_id=customer_id,
            form_code=form_code,
            form_version_id=form_version_id,
            start_date=start_date,
            end_date=end_date,
            device_type=device_type,
            experience_band=experience_band,
            tap_changer_type=tap_changer_type,
            winding_count=winding_count,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/metadata")
def analytics_metadata() -> dict[str, Any]:
    return _run_readonly(get_metadata)


@router.get("/fields")
def analytics_fields(
    customer_id: str | None = Query(default=None),
    form_code: str | None = Query(default=None),
    form_version_id: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    device_type: str | None = Query(default=None),
    experience_band: str | None = Query(default=None),
    tap_changer_type: str | None = Query(default=None),
    winding_count: int | None = Query(default=None),
    field_key: str | None = Query(default=None),
    group_by_version: bool = Query(default=False),
    segment_by: str | None = Query(default=None),
    sort_by: str = Query(default="friction_score"),
    limit: int | None = Query(default=None, ge=1, le=500),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    filters = _build_filters(
        customer_id=customer_id,
        form_code=form_code,
        form_version_id=form_version_id,
        start_date=start_date,
        end_date=end_date,
        device_type=device_type,
        experience_band=experience_band,
        tap_changer_type=tap_changer_type,
        winding_count=winding_count,
    )
    return _run_readonly(
        get_field_analytics,
        filters,
        group_by_version=group_by_version,
        field_key=field_key,
        segment_by=segment_by,
        sort_by=sort_by,
        limit=limit,
        min_n=min_sample_size,
    )


@router.get("/forms")
def analytics_forms(
    customer_id: str | None = Query(default=None),
    form_code: str | None = Query(default=None),
    form_version_id: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    device_type: str | None = Query(default=None),
    experience_band: str | None = Query(default=None),
    tap_changer_type: str | None = Query(default=None),
    winding_count: int | None = Query(default=None),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    filters = _build_filters(
        customer_id=customer_id,
        form_code=form_code,
        form_version_id=form_version_id,
        start_date=start_date,
        end_date=end_date,
        device_type=device_type,
        experience_band=experience_band,
        tap_changer_type=tap_changer_type,
        winding_count=winding_count,
    )
    return _run_readonly(get_form_analytics, filters, min_n=min_sample_size)


@router.get("/customers")
def analytics_customers(
    customer_id: str | None = Query(default=None),
    form_code: str | None = Query(default=None),
    form_version_id: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    device_type: str | None = Query(default=None),
    experience_band: str | None = Query(default=None),
    tap_changer_type: str | None = Query(default=None),
    winding_count: int | None = Query(default=None),
    stratify_by: str = Query(default="tap_changer_type"),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    filters = _build_filters(
        customer_id=customer_id,
        form_code=form_code,
        form_version_id=form_version_id,
        start_date=start_date,
        end_date=end_date,
        device_type=device_type,
        experience_band=experience_band,
        tap_changer_type=tap_changer_type,
        winding_count=winding_count,
    )
    return _run_readonly(
        get_customer_comparison,
        filters,
        stratify_by=stratify_by,
        min_n=min_sample_size,
    )


@router.get("/versions")
def analytics_versions(
    form_code: str = Query(default="WR"),
    version_a: str | None = Query(default=None),
    version_b: str | None = Query(default=None),
    customer_id: str | None = Query(default=None),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    return _run_readonly(
        get_version_comparison,
        form_code=form_code,
        version_a=version_a,
        version_b=version_b,
        customer_id=customer_id,
        min_n=min_sample_size,
    )


@router.get("/periods")
def analytics_periods(
    period_a_start: str = Query(...),
    period_a_end: str = Query(...),
    period_b_start: str = Query(...),
    period_b_end: str = Query(...),
    customer_id: str | None = Query(default=None),
    form_code: str | None = Query(default=None),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    return _run_readonly(
        get_period_comparison,
        period_a_start=period_a_start,
        period_a_end=period_a_end,
        period_b_start=period_b_start,
        period_b_end=period_b_end,
        customer_id=customer_id,
        form_code=form_code,
        min_n=min_sample_size,
    )


@router.get("/dropoffs")
def analytics_dropoffs(
    customer_id: str | None = Query(default=None),
    form_code: str | None = Query(default=None),
    form_version_id: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    device_type: str | None = Query(default=None),
    experience_band: str | None = Query(default=None),
    tap_changer_type: str | None = Query(default=None),
    winding_count: int | None = Query(default=None),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    filters = _build_filters(
        customer_id=customer_id,
        form_code=form_code,
        form_version_id=form_version_id,
        start_date=start_date,
        end_date=end_date,
        device_type=device_type,
        experience_band=experience_band,
        tap_changer_type=tap_changer_type,
        winding_count=winding_count,
    )
    return _run_readonly(get_dropoff_analysis, filters, min_n=min_sample_size)


@router.get("/friction")
def analytics_friction(
    customer_id: str | None = Query(default=None),
    form_code: str | None = Query(default=None),
    form_version_id: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    device_type: str | None = Query(default=None),
    experience_band: str | None = Query(default=None),
    tap_changer_type: str | None = Query(default=None),
    winding_count: int | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=100),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    filters = _build_filters(
        customer_id=customer_id,
        form_code=form_code,
        form_version_id=form_version_id,
        start_date=start_date,
        end_date=end_date,
        device_type=device_type,
        experience_band=experience_band,
        tap_changer_type=tap_changer_type,
        winding_count=winding_count,
    )
    return _run_readonly(get_top_friction_points, filters, limit=limit, min_n=min_sample_size)


@router.get("/recommendations")
def analytics_recommendations(
    customer_id: str | None = Query(default=None),
    form_code: str | None = Query(default=None),
    form_version_id: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    device_type: str | None = Query(default=None),
    experience_band: str | None = Query(default=None),
    tap_changer_type: str | None = Query(default=None),
    winding_count: int | None = Query(default=None),
    limit: int = Query(default=5, ge=1, le=20),
    min_sample_size: int = Query(default=MIN_SAMPLE_SIZE, ge=1),
) -> dict[str, Any]:
    filters = _build_filters(
        customer_id=customer_id,
        form_code=form_code,
        form_version_id=form_version_id,
        start_date=start_date,
        end_date=end_date,
        device_type=device_type,
        experience_band=experience_band,
        tap_changer_type=tap_changer_type,
        winding_count=winding_count,
    )
    return _run_readonly(get_recommendations, filters, limit=limit, min_n=min_sample_size)
