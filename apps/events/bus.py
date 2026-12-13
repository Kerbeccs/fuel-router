"""
EventBus protocol + Noop implementation.

Kafka implementation is a separate class behind the same protocol —
injected via settings.EVENT_BUS_CLASS, so the app runs without a broker.
"""
from __future__ import annotations

import logging
from typing import Protocol

logger = logging.getLogger(__name__)


class EventBus(Protocol):
    def publish_sync(self, topic: str, payload: dict) -> None: ...
    async def publish(self, topic: str, payload: dict) -> None: ...


class NoopEventBus:
    """Logs events, does nothing else. Used in dev and as a fallback when Kafka is down."""

    def publish_sync(self, topic: str, payload: dict) -> None:
        logger.info("event (noop) topic=%s payload=%s", topic, payload)

    async def publish(self, topic: str, payload: dict) -> None:
        logger.info("event (noop) topic=%s payload=%s", topic, payload)