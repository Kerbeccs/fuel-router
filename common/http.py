
from __future__ import annotations

import httpx

# Nominatim requires a valid UA + accepts no more than ~1 req/s.
# OSRM demo server asks for a UA too. Set both from settings.
USER_AGENT = "FuelRouterAssessment/1.0 (https://github.com/Kerbeccs/fuel-router)"

DEFAULT_TIMEOUT = httpx.Timeout(connect=3.0, read=8.0, write=3.0, pool=3.0)


def make_async_client(**overrides) -> httpx.AsyncClient:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    headers.update(overrides.pop("headers", {}))
    return httpx.AsyncClient(
        timeout=overrides.pop("timeout", DEFAULT_TIMEOUT),
        headers=headers,
        follow_redirects=True,
        **overrides,
    )