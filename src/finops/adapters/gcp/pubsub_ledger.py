"""GCP Cloud Pub/Sub event ledger publisher adapter."""

from __future__ import annotations

import asyncio
import importlib
from typing import Any, Protocol

from finops.adapters.local.redis_stream import serialize_ledger_event
from finops.domain.errors import ControlPlaneUnavailableError
from finops.domain.models import LedgerEvent


class _PubSubFuture(Protocol):
    def result(self, timeout: float | None = None) -> Any: ...


class _PubSubClient(Protocol):
    def topic_path(self, project: str, topic: str) -> str: ...

    def publish(self, topic: str, data: bytes, **attrs: str) -> _PubSubFuture: ...


class PubSubLedgerPublisher:
    """Publishes FinOps LedgerEvents to Google Cloud Pub/Sub with lazy SDK loading."""

    backend_name: str = "gcp_pubsub"

    def __init__(
        self,
        *,
        project_id: str,
        topic_id: str = "finops-ledger-events",
        client: _PubSubClient | None = None,
        publish_timeout_s: float = 5.0,
    ) -> None:
        if not project_id.strip():
            raise ValueError("project_id is required for PubSubLedgerPublisher")
        self._project_id = project_id
        self._topic_id = topic_id
        self._client = client
        self._publish_timeout_s = publish_timeout_s

    def _get_client(self) -> _PubSubClient:
        if self._client is not None:
            return self._client
        try:
            pubsub_v1 = importlib.import_module("google.cloud.pubsub_v1")
        except ImportError as exc:
            raise ControlPlaneUnavailableError(
                "google-cloud-pubsub is required for PubSubLedgerPublisher"
            ) from exc
        client: _PubSubClient = pubsub_v1.PublisherClient()
        self._client = client
        return client

    async def publish(self, event: LedgerEvent) -> None:
        client = self._get_client()
        topic_path = client.topic_path(self._project_id, self._topic_id)
        payload = serialize_ledger_event(event).encode("utf-8")

        def _publish_sync() -> Any:
            future = client.publish(
                topic_path,
                payload,
                event_id=event.event_id,
                event_type=str(event.event_type),
                tenant_id=event.tenant_id,
            )
            return future.result(timeout=self._publish_timeout_s)

        await asyncio.to_thread(_publish_sync)
