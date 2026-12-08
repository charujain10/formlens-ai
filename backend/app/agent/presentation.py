"""Deterministic presentation helpers for assistant answers and visual evidence.

These helpers never change underlying analytics values. They only:
- format durations, percentages and counts into human-readable strings;
- map internal identifiers (form codes, field keys, error codes, version IDs)
  to human-readable names;
- enrich tool payloads sent to the LLM with pre-formatted display strings so the
  model does not need to perform unit conversions itself;
- sanitise final answer text (strip LaTeX notation, correct inconsistent
  seconds/minutes conversions, humanise leaked identifiers).
"""

from __future__ import annotations

import re
from typing import Any

from app.synthetic.catalog import FORM_FIELDS, FORMS

# ---------------------------------------------------------------------------
# Human-readable name lookups
# ---------------------------------------------------------------------------

FORM_NAMES: dict[str, str] = {f.form_code: f.name for f in FORMS}

FORM_SHORT_NAMES: dict[str, str] = {
    "WR": "Winding Resistance",
    "TTR": "Turns Ratio (TTR)",
    "IR": "Insulation Resistance",
    "OQ": "Oil Quality",
    "VI": "Visual Inspection",
}

ERROR_CODE_LABELS: dict[str, str] = {
    "invalid_format": "Invalid format",
    "out_of_range": "Out of range",
    "required_missing": "Required value missing",
    "unit_mismatch": "Unit mismatch",
}

SIGNAL_LABELS: dict[str, str] = {
    "time_index": "slow completion",
    "correction_rate": "frequent corrections",
    "validation_error_rate": "validation errors",
    "skip_rate": "skipped entries",
    "abandonment_rate": "form exits",
    "exit_rate": "form exits",
}

CATEGORY_LABELS: dict[str, str] = {
    "validation_errors": "Validation errors",
    "corrections": "Corrections",
    "skips": "Skipped fields",
    "dropoff": "Drop-offs",
    "dropoffs": "Drop-offs",
    "time": "Completion time",
    "procedure_time": "Procedure time",
}

_FIELD_LABELS: dict[tuple[str, str], str] = {}
_FIELD_LABELS_ANY: dict[str, str] = {}
for _f in FORM_FIELDS:
    _code = _f.form_version_id.split("-")[1] if "-" in _f.form_version_id else _f.form_version_id
    _FIELD_LABELS[(_code, _f.field_key)] = _f.label
    _FIELD_LABELS_ANY.setdefault(_f.field_key, _f.label)


def form_name(form_code: str | None, short: bool = True) -> str:
    if not form_code:
        return "All forms"
    table = FORM_SHORT_NAMES if short else FORM_NAMES
    return table.get(form_code, FORM_NAMES.get(form_code, form_code))


def field_label(form_code: str | None, field_key: str | None, fallback: str | None = None) -> str:
    if not field_key:
        return fallback or "—"
    if form_code and (form_code, field_key) in _FIELD_LABELS:
        return _FIELD_LABELS[(form_code, field_key)]
    return fallback or _FIELD_LABELS_ANY.get(field_key, field_key.replace("_", " "))


def error_label(code: str | None) -> str:
    if not code:
        return "—"
    return ERROR_CODE_LABELS.get(code, code.replace("_", " ").capitalize())


def signal_label(signal: str) -> str:
    return SIGNAL_LABELS.get(signal, signal.replace("_", " "))


def category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category.replace("_", " ").capitalize())


def version_label(form_version_id: str | None) -> str:
    """'FORM-WR-v2' -> 'WR v2'."""
    if not form_version_id:
        return "—"
    m = re.fullmatch(r"FORM-([A-Z]+)-v(\d+)", form_version_id)
    return f"{m.group(1)} v{m.group(2)}" if m else form_version_id


# ---------------------------------------------------------------------------
# Number formatting
# ---------------------------------------------------------------------------


def format_duration_ms(ms: float | None) -> str:
    """Human-readable duration from milliseconds.

    < 60 s       -> '22.0 s'
    < 60 min     -> '2 min 44 s'
    otherwise    -> '1 h 05 min'
    """
    if ms is None:
        return "—"
    total_s = float(ms) / 1000.0
    if total_s < 60:
        return f"{total_s:.1f} s"
    rounded = int(round(total_s))
    if rounded < 3600:
        minutes, seconds = divmod(rounded, 60)
        return f"{minutes} min {seconds:02d} s"
    hours, rem = divmod(rounded, 3600)
    return f"{hours} h {rem // 60:02d} min"


def format_duration_delta_ms(ms: float | None) -> str:
    if ms is None:
        return "—"
    sign = "+" if ms >= 0 else "−"
    return f"{sign}{format_duration_ms(abs(ms))}"


def exact_rate(block: dict[str, Any] | None) -> float | None:
    """Compute an unrounded proportion from numerator/denominator when present."""
    if not isinstance(block, dict):
        return None
    den = block.get("denominator")
    num = block.get("numerator")
    if isinstance(den, (int, float)) and den > 0 and isinstance(num, (int, float)):
        return float(num) / float(den)
    rate = block.get("rate")
    return float(rate) if isinstance(rate, (int, float)) else None


def format_pct(rate: float | None, digits: int = 1) -> str:
    if rate is None:
        return "—"
    return f"{rate * 100:.{digits}f}%"


def format_rate_block(block: dict[str, Any] | None, digits: int = 1) -> str:
    """Format a {numerator, denominator, rate} block without double-rounding."""
    return format_pct(exact_rate(block), digits=digits)


def format_pp(delta: float | None) -> str:
    if delta is None:
        return "—"
    return f"{delta * 100:+.1f} pp"


def format_delta_block(delta_block: dict[str, Any] | None) -> str:
    """Compute percentage-point delta from unrounded numerators/denominators, then round once."""
    if not isinstance(delta_block, dict):
        return "—"
    a = delta_block.get("version_a") or delta_block.get("period_a")
    b = delta_block.get("version_b") or delta_block.get("period_b")
    ra = exact_rate(a) if isinstance(a, dict) else None
    rb = exact_rate(b) if isinstance(b, dict) else None
    if ra is not None and rb is not None:
        return format_pp(rb - ra)
    raw_delta = delta_block.get("delta")
    return format_pp(float(raw_delta)) if isinstance(raw_delta, (int, float)) else "—"


# ---------------------------------------------------------------------------
# LLM payload enrichment
# ---------------------------------------------------------------------------

_DURATION_KEY_RE = re.compile(r"^(?P<base>.*?)(?:_ms)(?P<suffix>_a|_b)?$")


def enrich_for_llm(obj: Any) -> Any:
    """Recursively add pre-formatted display strings next to raw values.

    - ``*_ms`` (and ``*_ms_a`` / ``*_ms_b``) numeric keys gain ``*_display``
      strings, e.g. ``median_duration_ms: 163800`` ->
      ``median_duration_display: '2 min 44 s'``.
    - ``top_error_code`` gains ``top_error_label``.
    - ``form_code`` gains ``form_name``; rows with ``field_key`` but no
      ``field_label`` gain one.
    Raw values are preserved unchanged.
    """
    if isinstance(obj, list):
        return [enrich_for_llm(x) for x in obj]
    if not isinstance(obj, dict):
        return obj

    out: dict[str, Any] = {}
    for key, val in obj.items():
        out[key] = enrich_for_llm(val)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            m = _DURATION_KEY_RE.match(key)
            if m and key.endswith(("_ms", "_ms_a", "_ms_b")):
                display_key = f"{m.group('base')}_display{m.group('suffix') or ''}"
                if display_key not in obj:
                    if "delta" in key:
                        out[display_key] = format_duration_delta_ms(val)
                    else:
                        out[display_key] = format_duration_ms(val)
    if isinstance(obj.get("top_error_code"), str):
        out["top_error_label"] = error_label(obj["top_error_code"])
    if isinstance(obj.get("form_code"), str) and "form_name" not in obj:
        out["form_name"] = form_name(obj["form_code"], short=False)
    if isinstance(obj.get("field_key"), str) and "field_label" not in obj and "field_label_a" not in obj:
        out["field_label"] = field_label(obj.get("form_code"), obj["field_key"])
    if (
        "numerator" in obj
        and "denominator" in obj
        and "rate" in obj
        and "rate_display" not in obj
    ):
        out["rate_display"] = format_rate_block(obj)
    if (
        "delta" in obj
        and ("version_a" in obj or "period_a" in obj)
        and ("version_b" in obj or "period_b" in obj)
        and "delta_display" not in obj
    ):
        out["delta_display"] = format_delta_block(obj)
    return out


# ---------------------------------------------------------------------------
# Final answer sanitisation
# ---------------------------------------------------------------------------

_LATEX_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (r"\geq", "≥"),
    (r"\ge", "≥"),
    (r"\leq", "≤"),
    (r"\le", "≤"),
    (r"\neq", "≠"),
    (r"\times", "×"),
    (r"\approx", "≈"),
    (r"\sim", "~"),
    (r"\rightarrow", "→"),
    (r"\to", "→"),
    (r"\pm", "±"),
    (r"\Omega", "Ω"),
    (r"\%", "%"),
    (r"\,", " "),
    (r"\;", " "),
)

_NUM = r"\d+(?:,\d{3})*(?:\.\d+)?"
_APPROX = r"(?:≈|~|approximately|approx\.?|about|roughly|around|nearly|or|i\.e\.,?|just over|just under|over|under)"

_SEC_THEN_MIN = re.compile(
    rf"(?P<sec>{_NUM})\s*(?:s|secs?|seconds)\b(?P<mid>\s*[(\[]?\s*(?:{_APPROX}\s*)?)"
    rf"(?P<min>{_NUM})\s*(?P<unit>mins?|minutes?)\b"
)
_MIN_THEN_SEC = re.compile(
    rf"(?P<min>{_NUM})\s*(?P<unit>mins?|minutes?)\b(?P<mid>\s*[(\[]\s*(?:{_APPROX}\s*)?)"
    rf"(?P<sec>{_NUM})\s*(?:s|secs?|seconds)\b"
)
_MS_THEN_SEC = re.compile(
    rf"(?P<ms>{_NUM})\s*ms\b(?P<mid>\s*[(\[]?\s*(?:{_APPROX}\s*)?)"
    rf"(?P<sec>{_NUM})\s*(?P<unit>s|secs?|seconds)\b"
)


def _to_float(s: str) -> float:
    return float(s.replace(",", ""))


def _fmt_minutes(minutes: float) -> str:
    return f"{minutes:.1f}" if minutes < 10 else f"{round(minutes):d}"


def _mismatch(stated: float, correct: float) -> bool:
    if correct <= 0:
        return stated != 0
    return abs(stated - correct) / correct > 0.15


def fix_unit_conversions(text: str) -> str:
    """Correct inconsistent paired durations such as '163.8 seconds (~27 minutes)'.

    The seconds (or milliseconds) value is treated as authoritative because it is
    copied from tool output; the derived minutes (or seconds) value is recomputed.
    Compound forms like '2 min 44 s' are left untouched.
    """

    def _replace_group(m: re.Match[str], group: str, new_value: str) -> str:
        whole = m.group(0)
        start = m.start(group) - m.start()
        end = m.end(group) - m.start()
        return whole[:start] + new_value + whole[end:]

    def _make_sec_min(source: str):
        def _sec_min(m: re.Match[str]) -> str:
            if re.search(r"\b(?:mins?|minutes?)\s*$", source[: m.start()]):
                return m.group(0)  # part of a compound like '2 min 44 s ...'
            correct = _to_float(m.group("sec")) / 60.0
            if not _mismatch(_to_float(m.group("min")), correct):
                return m.group(0)
            return _replace_group(m, "min", _fmt_minutes(correct))

        return _sec_min

    def _min_sec(m: re.Match[str]) -> str:
        correct = _to_float(m.group("sec")) / 60.0
        if not _mismatch(_to_float(m.group("min")), correct):
            return m.group(0)
        return _replace_group(m, "min", _fmt_minutes(correct))

    def _ms_sec(m: re.Match[str]) -> str:
        correct = _to_float(m.group("ms")) / 1000.0
        if not _mismatch(_to_float(m.group("sec")), correct):
            return m.group(0)
        return _replace_group(m, "sec", f"{correct:.1f}")

    text = _SEC_THEN_MIN.sub(_make_sec_min(text), text)
    text = _MIN_THEN_SEC.sub(_min_sec, text)
    text = _MS_THEN_SEC.sub(_ms_sec, text)
    return text


def strip_latex(text: str) -> str:
    def _inline(m: re.Match[str]) -> str:
        inner = m.group(1)
        inner = re.sub(r"\\text\{([^}]*)\}", r"\1", inner)
        inner = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", inner)
        for src, dst in _LATEX_REPLACEMENTS:
            inner = inner.replace(src, dst)
        return re.sub(r"\s{2,}", " ", inner).strip()

    text = re.sub(r"\$\$([^$]{1,200})\$\$", _inline, text)
    text = re.sub(r"\$([^$\n]{1,120})\$", _inline, text)
    text = re.sub(r"\\text\{([^}]*)\}", r"\1", text)
    for src, dst in _LATEX_REPLACEMENTS:
        # only replace commands not followed by more letters (e.g. avoid '\left')
        text = re.sub(re.escape(src) + r"(?![A-Za-z])", dst, text)
    return text


_BACKTICK_TOKEN = re.compile(r"`([A-Za-z0-9_\-]+)`")
_VERSION_ID = re.compile(r"\bFORM-([A-Z]+)-v(\d+)\b")


def humanize_identifiers(text: str) -> str:
    """Replace leaked internal identifiers with readable names in prose."""

    def _bt(m: re.Match[str]) -> str:
        token = m.group(1)
        if token in _FIELD_LABELS_ANY:
            return _FIELD_LABELS_ANY[token]
        if token in ERROR_CODE_LABELS:
            return ERROR_CODE_LABELS[token].lower()
        vm = _VERSION_ID.fullmatch(token)
        if vm:
            return f"{vm.group(1)} v{vm.group(2)}"
        return m.group(0)

    text = _BACKTICK_TOKEN.sub(_bt, text)
    text = _VERSION_ID.sub(lambda m: f"{m.group(1)} v{m.group(2)}", text)

    def _bare(m: re.Match[str]) -> str:
        token = m.group(0)
        if token in _FIELD_LABELS_ANY:
            return _FIELD_LABELS_ANY[token]
        if token in ERROR_CODE_LABELS:
            return ERROR_CODE_LABELS[token].lower()
        return token

    # Only snake_case tokens (contain an underscore) to avoid touching normal words.
    text = re.sub(r"(?<![\w/.\-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w/\-])", _bare, text)
    return text


def tidy_markdown(text: str) -> str:
    # Collapse 3+ blank lines; trim trailing spaces.
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def polish_answer(text: str) -> str:
    """Apply all deterministic answer sanitisation steps."""
    if not text:
        return text
    text = strip_latex(text)
    text = fix_unit_conversions(text)
    text = humanize_identifiers(text)
    return tidy_markdown(text)
