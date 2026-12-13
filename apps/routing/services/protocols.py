"""
Ports (protocols) for external services.

Services depend on these Protocols, not concrete clients — so tests inject
fakes and prod swaps OSRM ↔ Valhalla without touching a service.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence


@dataclass(frozen=True)
class LatLng:
    lat: float
    lng: float


@dataclass(frozen=True)
class RouteGeometry:
    """What a router returns for one (start, finish) request."""
    coordinates: list[tuple[float, float]]   # [(lng, lat), ...] — GeoJSON order
    distance_miles: float
    duration_seconds: float
    bbox: tuple[float, float, float, float]  # (min_lng, min_lat, max_lng, max_lat)


class RouteNotFound(Exception):
    """Raised when a router can't produce a route (OSRM NoRoute)."""


class GeocodeError(Exception):
    """Raised when geocoding fails unrecoverably."""


class Router(Protocol):
    async def route(
        self,
        start: LatLng,
        finish: LatLng,
        *,
        exclude: Sequence[str] | None = None,
    ) -> RouteGeometry: ...


class Geocoder(Protocol):
    async def geocode(self, query: str) -> LatLng | None: ...