from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors

from app.agent.service import FormLensAgent, reset_agent
from app.agent.tools import execute_tool
from app.core.config import get_settings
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


class _FakeModels:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        return self._handler(len(self.calls), contents, config)


class _FakeClient:
    def __init__(self, handler: Any) -> None:
        self.models = _FakeModels(handler)


@pytest.fixture(autouse=True)
def _restore_agent():
    yield
    reset_agent(None)


def test_all_nine_tools_execute_cleanly_without_engineer_id() -> None:
    calls = [
        ("get_dataset_overview", {}),
        ("get_field_metrics", {"form_code": "WR", "group_by_version": True, "limit": 5}),
        ("get_form_metrics", {}),
        ("compare_customers", {"form_code": "TTR", "stratify_by": "tap_changer_type"}),
        ("compare_form_versions", {"form_code": "WR"}),
        (
            "compare_time_periods",
            {
                "period_a_start": "2026-09-01",
                "period_a_end": "2026-09-30",
                "period_b_start": "2026-10-01",
                "period_b_end": "2026-10-31",
                "form_code": "WR",
            },
        ),
        ("analyze_dropoffs", {"form_code": "TTR"}),
        ("get_top_friction", {"limit": 5}),
        ("get_improvement_recommendations", {"limit": 5}),
    ]
    for name, args in calls:
        res = execute_tool(name, args)
        assert "error" not in res, f"Tool {name} failed: {res}"
        _assert_no_engineer_id(res)


def test_chat_tool_calling_followup_and_delete() -> None:
    def handler(call_idx: int, contents: list[Any], _config: Any) -> Any:
        if call_idx == 1:
            return SimpleNamespace(
                function_calls=[SimpleNamespace(name="get_form_metrics", args={})],
                candidates=[],
                text=None,
            )
        if call_idx == 2:
            return SimpleNamespace(
                function_calls=[],
                candidates=[],
                text="TTR has the highest abandonment and composite friction across 3,000 sessions.",
            )
        if call_idx == 3:
            # Verify prior exchange is present in contents for follow-up context
            assert len(contents) >= 3
            return SimpleNamespace(
                function_calls=[
                    SimpleNamespace(name="compare_form_versions", args={"form_code": "WR"})
                ],
                candidates=[],
                text=None,
            )
        return SimpleNamespace(
            function_calls=[],
            candidates=[],
            text="Between WR v1 (n=315) and WR v2 (n=144), LV validation errors dropped cleanly.",
        )

    fake_client = _FakeClient(handler)
    reset_agent(FormLensAgent(client=fake_client, model="gemini-3.5-flash-lite"))

    res1 = client.post("/api/chat", json={"message": "Which inspection form has the highest friction?"})
    assert res1.status_code == 200
    body1 = res1.json()
    sid = body1["session_id"]
    assert body1["model"] == "gemini-3.5-flash-lite"
    assert len(body1["metric_cards"]) == 4
    assert body1["chart"] is not None
    assert body1["table"] is not None
    assert body1["provenance"]["tools_used"][0]["name"] == "get_form_metrics"
    assert body1["provenance"]["is_synthetic"] is True
    _assert_no_engineer_id(body1)

    # Follow-up in same session
    res2 = client.post(
        "/api/chat",
        json={"message": "Compare Winding Resistance v1 and v2.", "session_id": sid},
    )
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["session_id"] == sid
    assert body2["provenance"]["tools_used"][0]["name"] == "compare_form_versions"
    assert any("correlation" in c.lower() for c in body2["provenance"]["caveats"])

    # Clear session
    del_res = client.delete(f"/api/chat/{sid}")
    assert del_res.status_code == 200
    assert del_res.json() == {"cleared": True, "session_id": sid}


def test_insufficient_data_propagates_to_visuals() -> None:
    def handler(call_idx: int, _contents: list[Any], _config: Any) -> Any:
        if call_idx == 1:
            return SimpleNamespace(
                function_calls=[
                    SimpleNamespace(
                        name="get_improvement_recommendations",
                        args={"customer_id": "CUST-D", "form_code": "TTR"},
                    )
                ],
                candidates=[],
                text=None,
            )
        return SimpleNamespace(
            function_calls=[],
            candidates=[],
            text="Meridian Steelworks (CUST-D) has only 18 TTR submissions (< 30 minimum).",
        )

    reset_agent(FormLensAgent(client=_FakeClient(handler)))
    res = client.post("/api/chat", json={"message": "What should Meridian improve on TTR?"})
    assert res.status_code == 200
    body = res.json()
    assert body["metric_cards"][0]["badge"] == "Insufficient data"
    assert body["metric_cards"][0]["value"] == "18"


def test_chat_error_handling_and_secret_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Missing API key -> 503
    monkeypatch.setattr(get_settings(), "gemini_api_key", None)
    reset_agent(FormLensAgent(client=None))
    status_res = client.get("/api/chat/status")
    assert status_res.status_code == 200
    assert status_res.json()["configured"] is False
    assert "api_key" not in status_res.text.lower()

    res_503 = client.post("/api/chat", json={"message": "Hello"})
    assert res_503.status_code == 503

    # 2. Rate limit -> 429
    def rate_limit_handler(*_args: Any) -> Any:
        raise genai_errors.APIError(429, {"error": {"message": "RESOURCE_EXHAUSTED"}})

    reset_agent(FormLensAgent(client=_FakeClient(rate_limit_handler)))
    assert client.post("/api/chat", json={"message": "Hello"}).status_code == 429

    # 3. Upstream API error -> 502
    def server_err_handler(*_args: Any) -> Any:
        raise genai_errors.APIError(500, {"error": {"message": "INTERNAL"}})

    reset_agent(FormLensAgent(client=_FakeClient(server_err_handler)))
    assert client.post("/api/chat", json={"message": "Hello"}).status_code == 502

    # 4. Empty message -> 422
    assert client.post("/api/chat", json={"message": "   "}).status_code == 422


def test_recommendation_visual_scope_formatting() -> None:
    from app.agent.tools import build_visual_blocks

    rec_res = execute_tool("get_improvement_recommendations", {"limit": 8})
    visuals = build_visual_blocks(
        [{"name": "get_improvement_recommendations", "args": {"limit": 8}, "result": rec_res}]
    )
    table = visuals["table"]
    assert table is not None
    for row in table["rows"]:
        for cell in row:
            assert "{'" not in cell, f"Raw dict repr leaked into UI table cell: {cell}"

