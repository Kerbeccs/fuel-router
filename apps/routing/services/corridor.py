"""
Corridor filtering + mile-marker projection.

Given a route geometry (polyline as [(lng, lat), ...]) and the full set of
fuel stops in Postgres, produce the subset that lies within `corridor_miles`
of the polyline, each annotated with its projected mile marker along the route.

Algorithm:
  1. Bounding-box prefilter in SQL (fast, cheap, uses the (lat, lng) index).
  2. Haversine distance from each candidate to the nearest polyline vertex
     (cheap approximation — actual segment distance is O(V) per stop).
  3. Polyline projection: walk the route segments, compute cumulative distance,
     and for each stop find the closest segment + fraction along it.
  4. Dedupe by projected mile (epsilon) — two stops at the same interchange
     become one candidate (cheapest wins, same rule as the importer).

Why not a spatial index / PostGIS? The assignment is US-wide, ~6.7k stops, one
route. A bbox + linear scan is O(stops_in_bbox) and finishes in ~10ms. PostGIS
would be the right answer at 10M stops or 10 req/s — overkill here, and adds a
dependency.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

from apps.fuel.models import FuelStop


EARTH_RADIUS_MILES = 3958.7613
DEFAULT_CORRIDOR_MILES = 15.0     # "within 15 mi of the route" — tunable
DEDUPE_MILE_EPSILON_MILES = 0.5   # same-interchange tolerance


@dataclass(frozen=True)
class ProjectedStop:
    opis_id: int
    name: str
    city: str
    state: str
    lat: float
    lng: float
    mile: float          # projected mile marker (0 = start)
    price_cents: int


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #

def stops_along_route(
    *,
    coordinates: Sequence[tuple[float, float]],
    bbox: tuple[float, float, float, float],
    corridor_miles: float = DEFAULT_CORRIDOR_MILES,
) -> list[ProjectedStop]:
    """
    Return the stops within `corridor_miles` of the polyline, each projected
    onto the route as a mile marker. Sorted by mile.
    """
    if len(coordinates) < 2:
        return []

    candidates = _bbox_query(bbox)
    if not candidates:
        return []

    # Precompute cumulative distance at each vertex (miles).
    cumulative = _cumulative_distances(coordinates)
    total = cumulative[-1]

    projected: list[ProjectedStop] = []
    for stop in candidates:
        result = _project_point_to_polyline(
            stop.lng, stop.lat, coordinates, cumulative, corridor_miles
        )
        if result is None:
            continue
        mile, dist_off_route = result
        projected.append(ProjectedStop(
            opis_id=stop.opis_id,
            name=stop.name,
            city=stop.city,
            state=stop.state,
            lat=stop.lat,
            lng=stop.lng,
            mile=mile,
            price_cents=stop.price_cents,
        ))

    # Dedupe by projected-mile epsilon: two stops at same interchange = one.
    # Cheaper wins (same rule as the importer).
    projected.sort(key=lambda s: (s.mile, s.price_cents))
    deduped: list[ProjectedStop] = []
    for s in projected:
        if deduped and s.mile - deduped[-1].mile <= DEDUPE_MILE_EPSILON_MILES:
            if s.price_cents < deduped[-1].price_cents:
                deduped[-1] = s
            continue
        deduped.append(s)

    return deduped


# --------------------------------------------------------------------------- #
# DB prefilter
# --------------------------------------------------------------------------- #

def _bbox_query(bbox: tuple[float, float, float, float]) -> Iterable[FuelStop]:
    """Fetch stops whose lat/lng fall inside the route's bounding box."""
    min_lng, min_lat, max_lng, max_lat = bbox
    return (
        FuelStop.objects
        .filter(
            lat__gte=min_lat, lat__lte=max_lat,
            lng__gte=min_lng, lng__lte=max_lng,
            lat__isnull=False, lng__isnull=False,
        )
        .only("opis_id", "name", "city", "state", "lat", "lng", "price_cents")
    )


# --------------------------------------------------------------------------- #
# Geometry
# --------------------------------------------------------------------------- #

def _haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def _cumulative_distances(coords: Sequence[tuple[float, float]]) -> list[float]:
    """Cumulative haversine distance (miles) at each vertex; length == len(coords)."""
    out = [0.0]
    for i in range(1, len(coords)):
        lng1, lat1 = coords[i - 1]
        lng2, lat2 = coords[i]
        out.append(out[-1] + _haversine_miles(lat1, lng1, lat2, lng2))
    return out


def _project_point_to_polyline(
    lng: float,
    lat: float,
    coords: Sequence[tuple[float, float]],
    cumulative: Sequence[float],
    max_off_route_miles: float,
) -> tuple[float, float] | None:
    """
    Project (lng, lat) onto the polyline.

    Returns (mile_marker, off_route_distance_miles) if the point is within
    `max_off_route_miles` of some segment, else None.

    For each segment, compute the point-segment distance in a local planar
    approximation (fine for <15 mi tolerance at US latitudes), then take
    the segment with the smallest distance. The mile marker is
    cumulative[i] + fraction_along_segment * segment_length.
    """
    best_dist = float("inf")
    best_mile = 0.0

    # Local planar approximation: convert (lng, lat) to miles using cos(lat)
    # for longitude scaling. Accurate to <1% over 15 mi at US latitudes.
    coslat = math.cos(math.radians(lat))

    for i in range(len(coords) - 1):
        x1, y1 = _to_xy(*coords[i], coslat=coslat)
        x2, y2 = _to_xy(*coords[i + 1], coslat=coslat)
        px, py = _to_xy(lng, lat, coslat=coslat)

        dx, dy = x2 - x1, y2 - y1
        seg_len_sq = dx * dx + dy * dy
        if seg_len_sq == 0:
            continue
        # Fraction along segment (clamped to [0, 1])
        t = ((px - x1) * dx + (py - y1) * dy) / seg_len_sq
        t = max(0.0, min(1.0, t))
        proj_x = x1 + t * dx
        proj_y = y1 + t * dy
        d = math.hypot(px - proj_x, py - proj_y)

        if d < best_dist:
            best_dist = d
            seg_len = cumulative[i + 1] - cumulative[i]
            best_mile = cumulative[i] + t * seg_len

    if best_dist > max_off_route_miles:
        return None
    return best_mile, best_dist


def _to_xy(lng: float, lat: float, *, coslat: float) -> tuple[float, float]:
    """Local planar coords in miles (equirectangular projection)."""
    x = lng * math.pi / 180.0 * EARTH_RADIUS_MILES * coslat
    y = lat * math.pi / 180.0 * EARTH_RADIUS_MILES
    return x, y