"""Gemini conversational analytics agent with function calling and session memory."""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.agent.presentation import polish_answer
from app.agent.prompts import SYSTEM_INSTRUCTION
from app.agent.tools import GEMINI_TOOLS, build_visual_blocks, compact_for_llm, execute_tool
from app.core.config import get_settings


class AgentConfigError(Exception):
    """Raised when GEMINI_API_KEY is missing or invalidly configured."""


class AgentRateLimitError(Exception):
    """Raised when Gemini API free-tier quota or rate limits are hit."""


class AgentUpstreamError(Exception):
    """Raised when Gemini API fails with a non-rate-limit upstream error."""


@dataclass
class _Turn:
    role: str
    text: str
    tool_summary: str | None = None


@dataclass
class _SessionState:
    turns: list[_Turn] = field(default_factory=list)


class ConversationStore:
    """Thread-safe bounded in-memory conversation store keyed by session_id."""

    def __init__(self, max_sessions: int = 100, max_turns: int = 20) -> None:
        self._max_sessions = max_sessions
        self._max_turns = max_turns
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, _SessionState] = OrderedDict()

    def get_history(self, session_id: str) -> list[_Turn]:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                return []
            self._sessions.move_to_end(session_id)
            return list(sess.turns)

    def append_exchange(
        self,
        session_id: str,
        user_text: str,
        assistant_text: str,
        tool_summary: str | None = None,
    ) -> None:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                sess = _SessionState()
                self._sessions[session_id] = sess
            else:
                self._sessions.move_to_end(session_id)
            sess.turns.append(_Turn(role="user", text=user_text))
            sess.turns.append(_Turn(role="model", text=assistant_text, tool_summary=tool_summary))
            if len(sess.turns) > self._max_turns * 2:
                sess.turns = sess.turns[-(self._max_turns * 2) :]
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)

    def clear(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(session_id, None) is not None


def _summarize_tool_context(tool_runs: list[dict[str, Any]]) -> str | None:
    """Build a compact context note from tool runs to support natural follow-ups."""
    if not tool_runs:
        return None
    parts: list[str] = []
    for run in tool_runs:
        name = run["name"]
        args = run["args"]
        res = run.get("result") or {}
        hint = ""
        if isinstance(res, dict) and "error" not in res:
            if res.get("forms"):
                top = res["forms"][0]
                hint = f" -> top form: {top.get('form_code')}"
            elif res.get("fields"):
                top = res["fields"][0]
                hint = f" -> top field: {top.get('form_code')}:{top.get('field_key')} ({top.get('field_label')})"
            elif res.get("top_fields"):
                top = res["top_fields"][0]
                hint = f" -> top field: {top.get('form_code')}:{top.get('field_key')} ({top.get('field_label')})"
            elif res.get("by_field"):
                top = res["by_field"][0]
                hint = f" -> top exit: {top.get('form_code')}:{top.get('field_key')} ({top.get('field_label')})"
            elif res.get("version_a") and res.get("version_b"):
                hint = (
                    f" -> compared {res['version_a'].get('form_version_id')} "
                    f"vs {res['version_b'].get('form_version_id')}"
                )
            elif res.get("customers"):
                cids = [c.get("customer_id") for c in res["customers"][:4] if c.get("customer_id")]
                if cids:
                    hint = f" -> customers: {', '.join(cids)}"
        parts.append(f"{name}({args}){hint}")
    return "; ".join(parts)


class FormLensAgent:
    """Orchestrates multi-turn conversations between Gemini Flash and deterministic tools."""

    def __init__(
        self,
        *,
        client: Any | None = None,
        model: str | None = None,
        store: ConversationStore | None = None,
    ) -> None:
        settings = get_settings()
        self._injected_client = client
        self._client: Any | None = client
        self._model = model or settings.gemini_model
        self._temperature = settings.gemini_temperature
        self._max_rounds = settings.gemini_max_tool_rounds
        self._timeout_ms = settings.gemini_timeout_ms
        self._store = store or ConversationStore()

    @property
    def model(self) -> str:
        return self._model

    @property
    def store(self) -> ConversationStore:
        return self._store

    def is_configured(self) -> bool:
        if self._injected_client is not None:
            return True
        key = get_settings().gemini_api_key
        return bool(key and key.get_secret_value().strip())

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        key = get_settings().gemini_api_key
        secret = key.get_secret_value().strip() if key else ""
        if not secret:
            raise AgentConfigError(
                "GEMINI_API_KEY is not configured on the backend. Add it to backend/.env."
            )
        self._client = genai.Client(
            api_key=secret,
            http_options=types.HttpOptions(timeout=self._timeout_ms),
        )
        return self._client

    def _call_model(self, client: Any, contents: list[types.Content]) -> Any:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            tools=GEMINI_TOOLS,
            temperature=self._temperature,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        try:
            return client.models.generate_content(
                model=self._model,
                contents=contents,
                config=config,
            )
        except genai_errors.APIError as exc:
            status = getattr(exc, "code", None)
            msg = str(exc)
            if status == 429 or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
                raise AgentRateLimitError(
                    "Gemini API free-tier rate limit or quota reached. Please wait briefly and retry."
                ) from exc
            if status in (401, 403) or "API_KEY" in msg.upper():
                raise AgentConfigError(
                    "Gemini API rejected the configured server credentials."
                ) from exc
            if status == 503 or "UNAVAILABLE" in msg:
                raise AgentUpstreamError(
                    "Gemini model is temporarily experiencing high demand (HTTP 503). Please retry shortly."
                ) from exc
            if status == 404 or "NOT_FOUND" in msg:
                raise AgentUpstreamError(
                    f"Configured Gemini model '{self._model}' is unavailable (HTTP 404)."
                ) from exc
            raise AgentUpstreamError(
                f"Gemini API request failed (status={status or 'unknown'})."
            ) from exc
        except Exception as exc:
            raise AgentUpstreamError("Failed to communicate with Gemini API.") from exc

    def chat(self, message: str, session_id: str | None = None) -> dict[str, Any]:
        cleaned = message.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")

        sid = session_id or str(uuid.uuid4())
        client = self._get_client()

        contents: list[types.Content] = []
        for turn in self._store.get_history(sid):
            text = turn.text
            if turn.role == "model" and turn.tool_summary:
                text = f"[Earlier context: {turn.tool_summary}]\n{text}"
            contents.append(
                types.Content(role=turn.role, parts=[types.Part.from_text(text=text)])
            )

        contents.append(
            types.Content(role="user", parts=[types.Part.from_text(text=cleaned)])
        )

        tool_runs: list[dict[str, Any]] = []
        final_text = ""

        for _ in range(self._max_rounds):
            response = self._call_model(client, contents)
            fcalls = list(getattr(response, "function_calls", None) or [])
            if not fcalls:
                final_text = (getattr(response, "text", None) or "").strip()
                break

            candidates = getattr(response, "candidates", None) or []
            if candidates and getattr(candidates[0], "content", None) is not None:
                contents.append(candidates[0].content)
            else:
                contents.append(
                    types.Content(
                        role="model",
                        parts=[
                            types.Part.from_function_call(
                                name=fc.name,
                                args=dict(fc.args or {}),
                            )
                            for fc in fcalls
                        ],
                    )
                )

            response_parts: list[types.Part] = []
            for fc in fcalls:
                args = dict(fc.args or {})
                raw_res = execute_tool(fc.name, args)
                tool_runs.append({"name": fc.name, "args": args, "result": raw_res})
                compact = compact_for_llm(raw_res)
                response_parts.append(
                    types.Part.from_function_response(
                        name=fc.name,
                        response={"result": compact},
                    )
                )
            contents.append(types.Content(role="user", parts=response_parts))
        else:
            # One final synthesis pass without further tool calls if max rounds reached
            final_text = (
                "I reached the maximum tool-call steps for a single turn. "
                "Here are the retrieved metrics; please ask a more specific follow-up if needed."
            )

        if not final_text:
            final_text = (
                "I retrieved the analytics data, but could not generate a text summary. "
                "Please rephrase your question or retry."
            )
        else:
            final_text = polish_answer(final_text)

        visuals = build_visual_blocks(tool_runs)
        tool_summary = _summarize_tool_context(tool_runs)
        self._store.append_exchange(sid, cleaned, final_text, tool_summary=tool_summary)

        return {
            "session_id": sid,
            "model": self._model,
            "answer": final_text,
            **visuals,
        }


_agent_lock = threading.Lock()
_agent_instance: FormLensAgent | None = None


def get_agent() -> FormLensAgent:
    global _agent_instance
    with _agent_lock:
        if _agent_instance is None:
            _agent_instance = FormLensAgent()
        return _agent_instance


def reset_agent(agent: FormLensAgent | None = None) -> None:
    """Replace or clear the singleton agent (used by automated tests)."""
    global _agent_instance
    with _agent_lock:
        _agent_instance = agent
