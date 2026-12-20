"""Contract tests verifying LLMProvider conformance across Mock, Ollama, and Vertex AI."""

from __future__ import annotations

import json

import httpx
import pytest

from finops.adapters.gcp.vertex_llm import VertexAIGeminiProvider
from finops.adapters.local.mock_llm import MockLLMProvider, OllamaLLMProvider
from finops.domain.errors import (
    InvalidRequestError,
    UpstreamProviderError,
    UpstreamTimeoutError,
)
from finops.domain.models import ChatMessage, ChatRequest
from finops.ports.interfaces import LLMProvider


def _sample_request(*, stream: bool = False) -> ChatRequest:
    return ChatRequest(
        tenant_id="tenant_a",
        model="gemini-2.5-flash",
        messages=(
            ChatMessage(role="system", content="You are a concise FinOps assistant."),
            ChatMessage(role="user", content="Explain semantic caching in one sentence."),
        ),
        temperature=0.0,
        max_tokens=128,
        stream=stream,
    )


async def _assert_provider_contract(provider: LLMProvider, *, model: str) -> None:
    req = _sample_request(stream=False)
    resp = await provider.complete(req, model=model, timeout_s=5.0)
    assert resp.provider == provider.provider_name
    assert resp.model == model
    assert resp.content.strip() != ""
    assert resp.usage.input_tokens > 0
    assert resp.usage.output_tokens > 0
    assert resp.upstream_latency_ms >= 0.0

    chunks = [chunk async for chunk in provider.stream(req, model=model, timeout_s=5.0)]
    assert len(chunks) >= 1
    combined = "".join(c.delta_content for c in chunks)
    assert combined.strip() != ""
    assert chunks[-1].usage is not None
    assert chunks[-1].finish_reason is not None


@pytest.mark.asyncio
async def test_mock_llm_provider_contract_and_fault_injection() -> None:
    provider = MockLLMProvider()
    await _assert_provider_contract(provider, model="gemini-2.5-flash")

    pro_resp = await provider.complete(_sample_request(), model="gemini-2.5-pro", timeout_s=5.0)
    assert pro_resp.usage.reasoning_tokens == 24

    failing = MockLLMProvider(fail_next_n=1, fail_with_timeout=False)
    with pytest.raises(UpstreamProviderError):
        await failing.complete(_sample_request(), model="gemini-2.5-flash", timeout_s=5.0)
    # Succeeds on next call after injected failure is consumed
    ok = await failing.complete(_sample_request(), model="gemini-2.5-flash", timeout_s=5.0)
    assert ok.content != ""

    timeout_provider = MockLLMProvider(fail_next_n=1, fail_with_timeout=True)
    with pytest.raises(UpstreamTimeoutError):
        await timeout_provider.complete(_sample_request(), model="gemini-2.5-flash", timeout_s=5.0)


@pytest.mark.asyncio
async def test_ollama_provider_contract_ssrf_and_errors() -> None:
    with pytest.raises(InvalidRequestError):
        OllamaLLMProvider(base_url="http://169.254.169.254/latest/meta-data")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            lines = (
                json.dumps({"message": {"content": "Semantic "}, "done": False})
                + "\n"
                + json.dumps(
                    {
                        "message": {"content": "caching saves tokens."},
                        "done": True,
                        "prompt_eval_count": 20,
                        "eval_count": 6,
                    }
                )
                + "\n"
            )
            return httpx.Response(200, text=lines)
        return httpx.Response(
            200,
            json={
                "message": {"content": "Semantic caching reuses answers."},
                "prompt_eval_count": 20,
                "eval_count": 7,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OllamaLLMProvider(base_url="http://localhost:11434", http_client=client)
        await _assert_provider_contract(provider, model="llama3.2:3b")

    def err_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="overloaded")

    async with httpx.AsyncClient(transport=httpx.MockTransport(err_handler)) as err_client:
        err_provider = OllamaLLMProvider(http_client=err_client)
        with pytest.raises(UpstreamProviderError):
            await err_provider.complete(_sample_request(), model="llama3.2:3b", timeout_s=2.0)


@pytest.mark.asyncio
async def test_vertex_ai_gemini_provider_contract_cached_and_thinking_tokens() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer fake-gcp-token"
        if "streamGenerateContent" in str(request.url):
            sse = (
                "data: "
                + json.dumps(
                    {
                        "candidates": [{"content": {"parts": [{"text": "Cached "}]}}],
                    }
                )
                + "\n\n"
                + "data: "
                + json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {"parts": [{"text": "tokens billed accurately."}]},
                                "finishReason": "STOP",
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 120,
                            "candidatesTokenCount": 18,
                            "cachedContentTokenCount": 80,
                            "thoughtsTokenCount": 12,
                        },
                    }
                )
                + "\n\n"
            )
            return httpx.Response(200, text=sse)

        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": "Vertex AI response text."}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 100,
                    "candidatesTokenCount": 25,
                    "cachedContentTokenCount": 60,
                    "thoughtsTokenCount": 15,
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = VertexAIGeminiProvider(
            project_id="aegis-finops-prod",
            location="us-central1",
            token_provider=lambda: "fake-gcp-token",
            http_client=client,
        )
        await _assert_provider_contract(provider, model="gemini-2.5-pro")

        resp = await provider.complete(_sample_request(), model="gemini-2.5-pro", timeout_s=5.0)
        assert resp.usage.input_tokens == 100
        assert resp.usage.cached_input_tokens == 60
        assert resp.usage.uncached_input_tokens == 40
        assert resp.usage.output_tokens == 25
        assert resp.usage.reasoning_tokens == 15

    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(504, text="gateway timeout")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as t_client:
        t_provider = VertexAIGeminiProvider(
            project_id="aegis-finops-prod",
            token_provider=lambda: "tok",
            http_client=t_client,
        )
        with pytest.raises(UpstreamTimeoutError):
            await t_provider.complete(_sample_request(), model="gemini-2.5-flash", timeout_s=2.0)
