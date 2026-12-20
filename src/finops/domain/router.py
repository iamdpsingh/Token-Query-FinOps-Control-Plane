"""Deterministic, sub-millisecond prompt complexity router for cost-aware tier selection."""

from __future__ import annotations

import re
from dataclasses import dataclass

from finops.domain.models import ChatRequest, RouteTier, RoutingMode

_REASONING_CUES_RE = re.compile(
    r"\b("
    r"prove|proof|theorem|architect(?:ure)?|trade[- ]?offs?|compare|contrast|"
    r"step[- ]by[- ]step|root[- ]cause|debug|refactor|optimize|security\s+audit|"
    r"threat\s+model|migration|distributed|consistency|sql\s+query|algorithm|"
    r"complexity|formal(?:ly)?|derive|synthesi[sz]e|multi[- ]step|benchmark"
    r")\b",
    re.IGNORECASE,
)
_CODE_BLOCK_RE = re.compile(r"```|\b(def |class |SELECT |CREATE TABLE |async def )\b")
_FRONTIER_HINT_MODELS = ("pro", "opus", "sonnet", "gpt-4", "o1", "o3")


def estimate_prompt_tokens(request: ChatRequest) -> int:
    """Fast heuristic token estimate (~4 chars/token + per-message overhead)."""
    total_chars = sum(len(m.content) for m in request.messages)
    return max(1, (total_chars // 4) + (4 * len(request.messages)))


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    tier: RouteTier
    primary_model: str
    fallback_model: str
    complexity_score: float
    reasons: tuple[str, ...]


class ComplexityRouter:
    """Routes prompts to FAST or FRONTIER models with deterministic rules (<1ms)."""

    def __init__(
        self,
        *,
        fast_model: str = "gemini-2.5-flash",
        frontier_model: str = "gemini-2.5-pro",
        complexity_threshold: float = 0.55,
    ) -> None:
        if not (0.0 < complexity_threshold <= 1.0):
            raise ValueError("complexity_threshold must be in (0.0, 1.0]")
        self.fast_model = fast_model
        self.frontier_model = frontier_model
        self.complexity_threshold = complexity_threshold

    def route(self, request: ChatRequest) -> RoutingDecision:
        """Select primary and fallback models for a chat completion request."""
        if request.routing_mode is RoutingMode.FAST:
            return RoutingDecision(
                tier=RouteTier.FAST,
                primary_model=self.fast_model,
                fallback_model=self.frontier_model,
                complexity_score=0.0,
                reasons=("routing_mode_override:fast",),
            )
        if request.routing_mode is RoutingMode.FRONTIER:
            return RoutingDecision(
                tier=RouteTier.FRONTIER,
                primary_model=self.frontier_model,
                fallback_model=self.fast_model,
                complexity_score=1.0,
                reasons=("routing_mode_override:frontier",),
            )

        score = 0.0
        reasons: list[str] = []
        joined = "\n".join(m.content for m in request.messages)
        est_tokens = estimate_prompt_tokens(request)

        reasoning_hits = _REASONING_CUES_RE.findall(joined)
        if reasoning_hits:
            cue_bonus = min(0.45, 0.20 + 0.08 * (len(reasoning_hits) - 1))
            score += cue_bonus
            reasons.append(f"reasoning_cues:{len(reasoning_hits)}")

        if _CODE_BLOCK_RE.search(joined):
            score += 0.20
            reasons.append("code_or_sql_structure")

        if est_tokens >= 1500:
            score += 0.30
            reasons.append("long_context:1500+")
        elif est_tokens >= 500:
            score += 0.15
            reasons.append("medium_context:500+")

        if len(request.messages) >= 6:
            score += 0.15
            reasons.append("deep_multi_turn")

        if request.has_tools:
            score += 0.25
            reasons.append("tool_calling")

        if request.max_tokens >= 2048:
            score += 0.15
            reasons.append("high_max_tokens")

        lower_model = request.model.lower()
        if request.model not in {"auto", "default"} and any(
            hint in lower_model for hint in _FRONTIER_HINT_MODELS
        ):
            score += 0.15
            reasons.append("frontier_model_hint")

        bounded_score = min(1.0, round(score, 4))
        if bounded_score >= self.complexity_threshold:
            return RoutingDecision(
                tier=RouteTier.FRONTIER,
                primary_model=self.frontier_model,
                fallback_model=self.fast_model,
                complexity_score=bounded_score,
                reasons=tuple(reasons),
            )

        return RoutingDecision(
            tier=RouteTier.FAST,
            primary_model=self.fast_model,
            fallback_model=self.frontier_model,
            complexity_score=bounded_score,
            reasons=tuple(reasons) if reasons else ("simple_prompt",),
        )
