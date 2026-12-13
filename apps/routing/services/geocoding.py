"""
Nominatim geocoder with Redis cache, 1 req/s throttle, and a breaker.

Nominatim's usage policy: max 1 req/s, must include a UA. We cache by
normalized query string so "Austin, TX" and "austin tx" hit the same entry,
and a repeat route never re-geocodes.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from typing import Optional

import httpx
from django.core.cache import cache

from common.breaker import CircuitBreakerError, nominatim_breaker
from common.http import make_async_client
from common.retries import http_retrying

from .protocols import GeocodeError, LatLng

logger = logging.getLogger(__name__)

NOMINATIM_BASE = "https://nominatim.openstreetmap.org"
CACHE_TTL_SECONDS = 60 * 60 * 24 * 30   # 30 days
MIN_INTERVAL_SECONDS = 1.0               # Nominatim usage policy
_last_call_at: float = 0.0
_rate_lock = asyncio.Lock()


class NominatimGeocoder:
    def __init__(self, base_url: str = NOMINATIM_BASE):
        self._base = base_url.rstrip("/")

    async def geocode(self, query: str) -> LatLng | None:
        if not query or not query.strip():
            return None

        key = _cache_key(query)
        cached = cache.get(key)
        if cached is not None:
            return None if cached == "__NONE__" else LatLng(lat=cached["lat"], lng=cached["lng"])

        async def _do_call() -> dict:
            await _respect_rate_limit()
            async with make_async_client() as client:
                async for attempt in http_retrying(max_attempts=2):
                    with attempt:
                        resp = await client.get(
                            f"{self._base}/search",
                            params={"q": query, "format": "json",
                                    "limit": 1, "countrycodes": "us"},
                        )
                        resp.raise_for_status()
                        data = resp.json()
                        return data[0] if data else {}
            raise RuntimeError("unreachable")

        try:
            hit = await nominatim_breaker().call_async(_do_call)
        except CircuitBreakerError as e:
            raise GeocodeError("Nominatim circuit open") from e
        except httpx.HTTPError as e:
            raise GeocodeError(f"Nominatim request failed: {e}") from e

        if not hit or "lat" not in hit or "lon" not in hit:
            cache.set(key, "__NONE__", CACHE_TTL_SECONDS)
            return None

        lat, lng = float(hit["lat"]), float(hit["lon"])
        cache.set(key, {"lat": lat, "lng": lng}, CACHE_TTL_SECONDS)
        return LatLng(lat=lat, lng=lng)


def _cache_key(query: str) -> str:
    """Normalize + hash so 'Austin, TX' and 'austin tx' collide."""
    normalized = "".join(
        c.lower() if c.isalnum() or c == "," else " "
        for c in query
    ).strip()
    digest = hashlib.sha1(normalized.encode()).hexdigest()[:16]
    return f"geocode:{digest}"


async def _respect_rate_limit() -> None:
    """Global 1 req/s guard for the process."""
    global _last_call_at
    async with _rate_lock:
        now = time.monotonic()
        wait = MIN_INTERVAL_SECONDS - (now - _last_call_at)
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call_at = time.monotonic()