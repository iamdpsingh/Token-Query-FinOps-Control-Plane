"""GCP Vertex AI Gemini LLM provider adapter (sync generateContent + SSE streaming)."""

from __future__ import annotations

import importlib
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from finops.domain.errors import (
    ControlPlaneUnavailableError,
    UpstreamProviderError,
    UpstreamTimeoutError,
)
from finops.domain.models import ChatRequest, ChatResponse, ChatStreamChunk, TokenUsage
from finops.domain.router import estimate_prompt_tokens


def _default_adc_token() -> str:
    """Fetch a GCP OAuth2 access token via Application Default Credentials (lazy import)."""
    try:
        google_auth = importlib.import_module("google.auth")
        auth_requests = importlib.import_module("google.auth.transport.requests")
    except ImportError as exc:
        raise ControlPlaneUnavailableError(
            "google-auth package is required for VertexAIGeminiProvider without custom token"
        ) from exc

    creds, _ = google_auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not creds.valid or not creds.token:
        creds.refresh(auth_requests.Request())
    return str(creds.token)


def _to_vertex_payload(request: ChatRequest) -> dict[str, Any]:
    system_parts: list[dict[str, str]] = []
    contents: list[dict[str, Any]] = []
    for msg in request.messages:
        if msg.role == "system":
            system_parts.append({"text": msg.content})
        else:
            vertex_role = "model" if msg.role == "assistant" else "user"
            contents.append({"role": vertex_role, "parts": [{"text": msg.content}]})

    payload: dict[str, Any] = {
        "contents": contents or [{"role": "user", "parts": [{"text": ""}]}],
        "generationConfig": {
            "temperature": request.temperature,
            "maxOutputTokens": request.max_tokens,
        },
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    return payload


def _extract_text_and_usage(
    data: dict[str, Any],
    *,
    fallback_input_tokens: int,
) -> tuple[str, TokenUsage | None, str | None]:
    candidates = data.get("candidates") or []
    text_fragments: list[str] = []
    finish_reason: str | None = None
    if candidates:
        first = candidates[0]
        parts = first.get("content", {}).get("parts") or []
        for part in parts:
            if isinstance(part, dict) and "text" in part:
                text_fragments.append(str(part["text"]))
        raw_finish = first.get("finishReason")
        if raw_finish is not None:
            finish_reason = str(raw_finish).lower()

    usage_meta = data.get("usageMetadata")
    usage: TokenUsage | None = None
    if isinstance(usage_meta, dict):
        prompt_tokens = int(usage_meta.get("promptTokenCount") or fallback_input_tokens)
        output_tokens = int(usage_meta.get("candidatesTokenCount") or 0)
        cached_tokens = min(
            prompt_tokens,
            int(usage_meta.get("cachedContentTokenCount") or 0),
        )
        thinking_tokens = int(usage_meta.get("thoughtsTokenCount") or 0)
        usage = TokenUsage(
            input_tokens=prompt_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_tokens,
            reasoning_tokens=thinking_tokens,
        )
    return "".join(text_fragments), usage, finish_reason


class VertexAIGeminiProvider:
    """Production Vertex AI Gemini REST adapter with exact cached & thinking token accounting."""

    provider_name: str = "vertex_ai"

    def __init__(
        self,
        *,
        project_id: str,
        location: str = "us-central1",
        token_provider: Callable[[], str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not project_id.strip():
            raise ValueError("project_id is required for VertexAIGeminiProvider")
        self._project_id = project_id
        self._location = location
        self._token_provider = token_provider if token_provider is not None else _default_adc_token
        self._client = http_client

    def _endpoint(self, *, model: str, stream: bool) -> str:
        method = "streamGenerateContent?alt=sse" if stream else "generateContent"
        return (
            f"https://{self._location}-aiplatform.googleapis.com/v1/"
            f"projects/{self._project_id}/locations/{self._location}/"
            f"publishers/google/models/{model}:{method}"
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token_provider()}",
            "Content-Type": "application/json",
        }

    async def complete(
        self,
        request: ChatRequest,
        *,
        model: str,
        timeout_s: float,
    ) -> ChatResponse:
        start = time.perf_counter()
        url = self._endpoint(model=model, stream=False)
        payload = _to_vertex_payload(request)
        owns_client = self._client is None
        client = self._client if self._client is not None else httpx.AsyncClient()
        try:
            resp = await client.post(
                url,
                headers=self._headers(),
                json=payload,
                timeout=timeout_s,
            )
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError(
                "Vertex AI Gemini request timed out",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamProviderError(
                f"Vertex AI Gemini transport error: {exc}",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        if resp.status_code in {408, 504}:
            raise UpstreamTimeoutError(
                f"Vertex AI Gemini returned HTTP {resp.status_code}",
                details={"provider": self.provider_name, "status_code": resp.status_code},
            )
        if resp.status_code >= 400:
            raise UpstreamProviderError(
                f"Vertex AI Gemini returned HTTP {resp.status_code}",
                details={"provider": self.provider_name, "status_code": resp.status_code},
            )

        data = resp.json()
        fallback_in = estimate_prompt_tokens(request)
        content, usage, finish_reason = _extract_text_and_usage(
            data,
            fallback_input_tokens=fallback_in,
        )
        if usage is None:
            usage = TokenUsage(
                input_tokens=fallback_in,
                output_tokens=max(1, len(content.split())),
            )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return ChatResponse(
            response_id=f"chatcmpl-{uuid.uuid4().hex[:16]}",
            provider=self.provider_name,
            model=model,
            content=content,
            finish_reason=finish_reason or "stop",
            usage=usage,
            upstream_latency_ms=elapsed_ms,
        )

    async def stream(
        self,
        request: ChatRequest,
        *,
        model: str,
        timeout_s: float,
    ) -> AsyncIterator[ChatStreamChunk]:
        url = self._endpoint(model=model, stream=True)
        payload = _to_vertex_payload(request)
        response_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"
        fallback_in = estimate_prompt_tokens(request)
        owns_client = self._client is None
        client = self._client if self._client is not None else httpx.AsyncClient()
        try:
            async with client.stream(
                "POST",
                url,
                headers=self._headers(),
                json=payload,
                timeout=timeout_s,
            ) as resp:
                if resp.status_code in {408, 504}:
                    raise UpstreamTimeoutError(
                        f"Vertex AI stream returned HTTP {resp.status_code}",
                        details={"provider": self.provider_name, "status_code": resp.status_code},
                    )
                if resp.status_code >= 400:
                    raise UpstreamProviderError(
                        f"Vertex AI stream returned HTTP {resp.status_code}",
                        details={"provider": self.provider_name, "status_code": resp.status_code},
                    )
                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if not body or body == "[DONE]":
                        continue
                    chunk_data = json.loads(body)
                    delta, usage, finish_reason = _extract_text_and_usage(
                        chunk_data,
                        fallback_input_tokens=fallback_in,
                    )
                    yield ChatStreamChunk(
                        response_id=response_id,
                        model=model,
                        delta_content=delta,
                        finish_reason=finish_reason,
                        usage=usage,
                    )
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError(
                "Vertex AI Gemini stream timed out",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamProviderError(
                f"Vertex AI Gemini stream transport error: {exc}",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        finally:
            if owns_client:
                await client.aclose()
