"""
EventBus factory — resolves settings.EVENT_BUS_CLASS to an instance.

In dev: NoopEventBus (logs only, never blocks).
In prod: KafkaEventBus (aiokafka, fire-and-forget).
"""
from __future__ import annotations

from functools import lru_cache
from importlib import import_module

from django.conf import settings


@lru_cache(maxsize=1)
def get_event_bus():
    path = settings.EVENT_BUS_CLASS  # e.g. "apps.events.bus.NoopEventBus"
    module_path, _, class_name = path.rpartition(".")
    cls = getattr(import_module(module_path), class_name)
    return cls()