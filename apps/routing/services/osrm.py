"""
OSRM client. One call per unique (start, finish). Full route geometry in GeoJSON.

Free public demo server: https://router.project-osrm.org
Rate limit is ~1 req/s and has no SLA — that's exactly why we cache and
circuit-break. Retries with backoff+jitter handle transient 5xx.
"""
from __future__ import annotations

import logging
from typing import Sequence

import httpx

from common.breaker import CircuitBreakerError, osrm_breaker
from common.http import make_async_client
from common.retries import http_retrying

from .protocols import LatLng, RouteGeometry, RouteNotFound
from common.breaker import CircuitBreakerError, osrm_breaker
logger = logging.getLogger(__name__)

OSRM_BASE = "https://router.project-osrm.org"


class OsrmRouter:
    def __init__(self, base_url: str = OSRM_BASE):
        self._base = base_url.rstrip("/")

    async def route(
        self,
        start: LatLng,
        finish: LatLng,
        *,
        exclude: Sequence[str] | None = None,
    ) -> RouteGeometry:
        # OSRM uses (lng,lat) order in the URL, comma-separated.
        coords = f"{start.lng},{start.lat};{finish.lng},{finish.lat}"
        params = {
            "overview": "full",
            "geometries": "geojson",
            "alternatives": "false",
            "steps": "false",
        }
        if exclude:
            params["exclude"] = ",".join(exclude)

        url = f"{self._base}/route/v1/driving/{coords}"

        async def _do_call() -> dict:
            async with make_async_client() as client:
                async for attempt in http_retrying():
                    with attempt:
                        resp = await client.get(url, params=params)
                        resp.raise_for_status()
                        return resp.json()
            raise RuntimeError("unreachable")

        try:
            # call_async is the correct async API on pybreaker 1.4.1 —
            # the @breaker decorator form is sync-only.
            payload = await osrm_breaker().call_async(_do_call)
        except CircuitBreakerError as e:
            raise RouteNotFound("OSRM circuit breaker open — upstream unavailable") from e
        except httpx.HTTPError as e:
            raise RouteNotFound(f"OSRM request failed: {e}") from e

        if payload.get("code") != "Ok" or not payload.get("routes"):
            raise RouteNotFound(
                f"OSRM could not route: code={payload.get('code')!r}"
            )

        r = payload["routes"][0]
        coords_out = [(float(x), float(y)) for x, y in r["geometry"]["coordinates"]]
        bbox_raw = r.get("bbox") or _bbox_from_coords(coords_out)

        return RouteGeometry(
            coordinates=coords_out,
            distance_miles=r["distance"] / 1609.344,  # meters -> miles
            duration_seconds=float(r["duration"]),
            bbox=(float(bbox_raw[0]), float(bbox_raw[1]),
                  float(bbox_raw[2]), float(bbox_raw[3])),
        )


def _bbox_from_coords(coords: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    lngs = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    return (min(lngs), min(lats), max(lngs), max(lats))