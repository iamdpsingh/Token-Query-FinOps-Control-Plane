"""Local LLM provider adapters: deterministic MockLLMProvider and OllamaLLMProvider."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlparse

import httpx

from finops.domain.errors import (
    InvalidRequestError,
    UpstreamProviderError,
    UpstreamTimeoutError,
)
from finops.domain.models import ChatRequest, ChatResponse, ChatStreamChunk, TokenUsage
from finops.domain.router import estimate_prompt_tokens

_DEFAULT_ALLOWED_OLLAMA_HOSTS = frozenset({"localhost", "127.0.0.1", "ollama", "::1"})


class MockLLMProvider:
    """Deterministic zero-dependency LLM provider for offline demos, tests, and benchmarks."""

    provider_name: str = "mock"

    def __init__(
        self,
        *,
        simulated_latency_ms: float = 0.0,
        fail_next_n: int = 0,
        fail_with_timeout: bool = False,
    ) -> None:
        self.simulated_latency_ms = max(0.0, simulated_latency_ms)
        self.fail_next_n = max(0, fail_next_n)
        self.fail_with_timeout = fail_with_timeout
        self.call_count: int = 0

    def _maybe_inject_failure(self, *, model: str) -> None:
        if self.fail_next_n > 0:
            self.fail_next_n -= 1
            if self.fail_with_timeout:
                raise UpstreamTimeoutError(
                    f"Simulated upstream timeout for model '{model}'",
                    details={"provider": self.provider_name, "model": model},
                )
            raise UpstreamProviderError(
                f"Simulated upstream 503 failure for model '{model}'",
                details={"provider": self.provider_name, "model": model},
            )

    def _build_deterministic_output(
        self, request: ChatRequest, *, model: str
    ) -> tuple[str, TokenUsage]:
        last_user = next(
            (m.content for m in reversed(request.messages) if m.role == "user"),
            request.messages[-1].content,
        )
        digest = hashlib.sha256(f"{model}:{last_user}".encode()).hexdigest()[:10]
        snippet = " ".join(last_user.strip().split())[:120]
        content = (
            f"[{model}] Aegis deterministic response ({digest}): "
            f"Processed request '{snippet}' safely within FinOps policy."
        )
        input_tokens = estimate_prompt_tokens(request)
        output_tokens = max(12, min(request.max_tokens, len(content.split()) * 2))
        reasoning_tokens = 24 if "pro" in model.lower() else 0
        cached_input = input_tokens // 4 if input_tokens >= 400 else 0
        usage = TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input,
            reasoning_tokens=reasoning_tokens,
        )
        return content, usage

    async def complete(
        self,
        request: ChatRequest,
        *,
        model: str,
        timeout_s: float,
    ) -> ChatResponse:
        start = time.perf_counter()
        self.call_count += 1
        self._maybe_inject_failure(model=model)
        if self.simulated_latency_ms > 0.0:
            delay_s = self.simulated_latency_ms / 1000.0
            if delay_s > timeout_s:
                raise UpstreamTimeoutError(
                    f"Mock provider exceeded timeout {timeout_s}s",
                    details={"provider": self.provider_name, "model": model},
                )
            await asyncio.sleep(delay_s)

        content, usage = self._build_deterministic_output(request, model=model)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return ChatResponse(
            response_id=f"chatcmpl-{uuid.uuid4().hex[:16]}",
            provider=self.provider_name,
            model=model,
            content=content,
            finish_reason="stop",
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
        self.call_count += 1
        self._maybe_inject_failure(model=model)
        if self.simulated_latency_ms > 0.0:
            delay_s = self.simulated_latency_ms / 1000.0
            if delay_s > timeout_s:
                raise UpstreamTimeoutError(
                    f"Mock provider stream exceeded timeout {timeout_s}s",
                    details={"provider": self.provider_name, "model": model},
                )
            await asyncio.sleep(delay_s)

        content, usage = self._build_deterministic_output(request, model=model)
        response_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"
        words = content.split(" ")
        for idx, word in enumerate(words):
            delta = word if idx == 0 else f" {word}"
            yield ChatStreamChunk(
                response_id=response_id,
                model=model,
                delta_content=delta,
                finish_reason=None,
                usage=None,
            )
        yield ChatStreamChunk(
            response_id=response_id,
            model=model,
            delta_content="",
            finish_reason="stop",
            usage=usage,
        )


class OllamaLLMProvider:
    """Async Ollama adapter enforcing SSRF host allowlist and explicit timeouts."""

    provider_name: str = "ollama"

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        allowed_hosts: frozenset[str] = _DEFAULT_ALLOWED_OLLAMA_HOSTS,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise InvalidRequestError(f"Invalid Ollama base_url: '{base_url}'")
        if parsed.hostname.lower() not in allowed_hosts:
            raise InvalidRequestError(
                f"Ollama host '{parsed.hostname}' is not in SSRF allowlist",
                details={"allowed_hosts": sorted(allowed_hosts)},
            )
        self._base_url = base_url.rstrip("/")
        self._client = http_client

    def _payload(self, request: ChatRequest, *, model: str, stream: bool) -> dict[str, Any]:
        return {
            "model": model,
            "stream": stream,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }

    async def complete(
        self,
        request: ChatRequest,
        *,
        model: str,
        timeout_s: float,
    ) -> ChatResponse:
        start = time.perf_counter()
        url = f"{self._base_url}/api/chat"
        payload = self._payload(request, model=model, stream=False)
        owns_client = self._client is None
        client = self._client if self._client is not None else httpx.AsyncClient()
        try:
            resp = await client.post(url, json=payload, timeout=timeout_s)
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError(
                "Ollama upstream timed out",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamProviderError(
                f"Ollama transport error: {exc}",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        if resp.status_code >= 400:
            raise UpstreamProviderError(
                f"Ollama returned HTTP {resp.status_code}",
                details={"provider": self.provider_name, "status_code": resp.status_code},
            )

        data = resp.json()
        message = data.get("message", {})
        content = str(message.get("content", ""))
        input_tokens = int(data.get("prompt_eval_count") or estimate_prompt_tokens(request))
        output_tokens = int(data.get("eval_count") or max(1, len(content.split())))
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return ChatResponse(
            response_id=f"chatcmpl-{uuid.uuid4().hex[:16]}",
            provider=self.provider_name,
            model=model,
            content=content,
            finish_reason="stop",
            usage=TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens),
            upstream_latency_ms=elapsed_ms,
        )

    async def stream(
        self,
        request: ChatRequest,
        *,
        model: str,
        timeout_s: float,
    ) -> AsyncIterator[ChatStreamChunk]:
        url = f"{self._base_url}/api/chat"
        payload = self._payload(request, model=model, stream=True)
        response_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"
        owns_client = self._client is None
        client = self._client if self._client is not None else httpx.AsyncClient()
        try:
            async with client.stream("POST", url, json=payload, timeout=timeout_s) as resp:
                if resp.status_code >= 400:
                    raise UpstreamProviderError(
                        f"Ollama stream returned HTTP {resp.status_code}",
                        details={"provider": self.provider_name, "status_code": resp.status_code},
                    )
                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    chunk_data = json.loads(line)
                    delta = str(chunk_data.get("message", {}).get("content", ""))
                    done = bool(chunk_data.get("done", False))
                    usage: TokenUsage | None = None
                    if done:
                        usage = TokenUsage(
                            input_tokens=int(
                                chunk_data.get("prompt_eval_count")
                                or estimate_prompt_tokens(request)
                            ),
                            output_tokens=int(chunk_data.get("eval_count") or 1),
                        )
                    yield ChatStreamChunk(
                        response_id=response_id,
                        model=model,
                        delta_content=delta,
                        finish_reason="stop" if done else None,
                        usage=usage,
                    )
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError(
                "Ollama stream timed out",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamProviderError(
                f"Ollama stream transport error: {exc}",
                details={"provider": self.provider_name, "model": model},
            ) from exc
        finally:
            if owns_client:
                await client.aclose()
