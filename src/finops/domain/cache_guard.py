"""Pure deterministic tenant-isolation scope keys and Entity/Temporal/Numeric/Negation guards."""

from __future__ import annotations

import hashlib
import re

from finops.domain.models import CacheControlMode, ChatRequest

MAX_CACHEABLE_TEMPERATURE = 0.3

_QUARTER_RE = re.compile(r"\bq[1-4]\b", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_MONTH_RE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
    re.IGNORECASE,
)
_REL_TIME_RE = re.compile(
    r"\b(?:last|past|next)\s+\d+\s+(?:day|days|week|weeks|month|months|year|years|hour|hours)\b|"
    r"\b(?:yesterday|today|tomorrow|mtd|ytd|qtd|wow|mom|yoy)\b",
    re.IGNORECASE,
)

_CURRENCY_RE = re.compile(
    r"(?:[$€£¥]\s*\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s*(?:usd|eur|gbp)\b)", re.IGNORECASE
)
_PERCENT_RE = re.compile(r"\b\d+(?:\.\d+)?%")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9\-_])\d[\d,]*(?:\.\d+)?(?![A-Za-z0-9\-_])")

_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_CODE_ID_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9]*[-_]\d+[A-Z0-9\-_]*\b")
_QUOTED_RE = re.compile(r'"([^"]{1,64})"|\'([^\']{1,64})\'')
_ENTITY_PHRASE_RE = re.compile(
    r"(?<!^)(?<!\. )(?<!\? )(?<!\! )\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b"
)

_NEGATION_RE = re.compile(
    r"\b(?:not|never|without|exclude|excluding|except|no|none|"
    r"don't|doesn't|didn't|won't|can't|cannot|shouldn't|isn't|aren't|wouldn't)\b",
    re.IGNORECASE,
)

_MONTH_WORDS = frozenset(
    {
        "jan",
        "january",
        "feb",
        "february",
        "mar",
        "march",
        "apr",
        "april",
        "may",
        "jun",
        "june",
        "jul",
        "july",
        "aug",
        "august",
        "sep",
        "sept",
        "september",
        "oct",
        "october",
        "nov",
        "november",
        "dec",
        "december",
    }
)
_COMMON_CAPITALIZED = frozenset(
    {"I", "Api", "Sql", "Llm", "Mfa", "Sso", "Gdpr", "Ccpa", "Aws", "Gcp"}
)

SLOT_CATEGORIES: tuple[str, ...] = ("temporal", "numeric", "identifiers", "negation")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_prompt(text: str) -> str:
    """Normalize whitespace and case for exact L1 cache hashing."""
    return " ".join(text.strip().lower().split())


def hash_prompt(text: str) -> str:
    """Compute SHA-256 of normalized prompt text."""
    return _sha256(normalize_prompt(text))


def extract_final_user_prompt(request: ChatRequest) -> str:
    """Extract the final user turn content (or final message content as fallback)."""
    for msg in reversed(request.messages):
        if msg.role == "user":
            return msg.content
    return request.messages[-1].content


def is_cache_eligible(request: ChatRequest) -> tuple[bool, str | None]:
    """Return (eligible, bypass_reason) enforcing deterministic caching safety rules."""
    if request.cache_control is CacheControlMode.NO_CACHE:
        return False, "cache_control_no_cache"
    if request.temperature > MAX_CACHEABLE_TEMPERATURE:
        return False, "high_temperature"
    if request.has_tools:
        return False, "tools_enabled"
    return True, None


def build_cache_scope_key(request: ChatRequest, *, model_policy_id: str) -> str:
    """Build strict tenant + system prompt + conversation prefix + policy isolation key."""
    system_parts = [m.content for m in request.messages if m.role == "system"]
    system_hash = _sha256("\n".join(system_parts))

    # Include all non-system messages prior to the final turn to isolate multi-turn threads
    non_system = [m for m in request.messages if m.role != "system"]
    prefix_turns = non_system[:-1] if len(non_system) > 1 else []
    prefix_hash = _sha256("\n".join(f"{m.role}:{m.content}" for m in prefix_turns))

    temp_bucket = "zero" if request.temperature == 0.0 else "low"
    composite = "|".join(
        (
            f"tenant={request.tenant_id}",
            f"sys={system_hash}",
            f"prefix={prefix_hash}",
            f"policy={model_policy_id}",
            f"tools={request.tools_hash}",
            f"fmt={request.response_format_hash}",
            f"temp={temp_bucket}",
        )
    )
    return _sha256(composite)


def _normalize_number(raw: str) -> str:
    cleaned = raw.replace(",", "").strip().lower()
    if "." in cleaned and cleaned.replace(".", "", 1).isdigit():
        cleaned = cleaned.rstrip("0").rstrip(".")
    return cleaned


def extract_slot_signature(prompt: str) -> dict[str, tuple[str, ...]]:
    """Extract deterministic temporal, numeric, identifier, and negation slot multisets."""
    temporal: list[str] = []
    temporal.extend(m.group(0).lower() for m in _QUARTER_RE.finditer(prompt))
    temporal.extend(m.group(0).lower() for m in _ISO_DATE_RE.finditer(prompt))
    temporal.extend(m.group(0).lower() for m in _YEAR_RE.finditer(prompt))
    temporal.extend(m.group(0).lower() for m in _MONTH_RE.finditer(prompt))
    temporal.extend(" ".join(m.group(0).lower().split()) for m in _REL_TIME_RE.finditer(prompt))

    numeric: list[str] = []
    for m in _CURRENCY_RE.finditer(prompt):
        numeric.append("cur:" + _normalize_number(re.sub(r"\s+", "", m.group(0))))
    for m in _PERCENT_RE.finditer(prompt):
        numeric.append("pct:" + _normalize_number(m.group(0)))
    for m in _NUMBER_RE.finditer(prompt):
        numeric.append("num:" + _normalize_number(m.group(0)))

    identifiers: list[str] = []
    identifiers.extend("uuid:" + m.group(0).lower() for m in _UUID_RE.finditer(prompt))
    identifiers.extend("email:" + m.group(0).lower() for m in _EMAIL_RE.finditer(prompt))
    identifiers.extend("code:" + m.group(0).upper() for m in _CODE_ID_RE.finditer(prompt))
    for m in _QUOTED_RE.finditer(prompt):
        quoted = (m.group(1) or m.group(2) or "").strip().lower()
        if quoted:
            identifiers.append("q:" + quoted)
    for m in _ENTITY_PHRASE_RE.finditer(prompt):
        phrase = m.group(1).strip()
        if phrase.lower() in _MONTH_WORDS or phrase in _COMMON_CAPITALIZED:
            continue
        identifiers.append("ent:" + phrase.lower())

    negation = [m.group(0).lower() for m in _NEGATION_RE.finditer(prompt)]

    return {
        "temporal": tuple(sorted(temporal)),
        "numeric": tuple(sorted(numeric)),
        "identifiers": tuple(sorted(identifiers)),
        "negation": tuple(sorted(negation)),
    }


def slots_match(
    incoming: dict[str, tuple[str, ...]],
    candidate: dict[str, tuple[str, ...]],
) -> tuple[bool, str | None]:
    """Accept a semantic cache candidate only when all deterministic slot multisets match."""
    for category in SLOT_CATEGORIES:
        if incoming.get(category, ()) != candidate.get(category, ()):
            return False, f"slot_mismatch:{category}"
    return True, None
