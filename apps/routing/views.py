
from __future__ import annotations

import asyncio
import hashlib
from asgiref.sync import async_to_sync, sync_to_async
#WRPPER NEEDED AS THE APP IS BEING WORKING ON ASYNC AND THE REST FRAMEWORK IS SYNC SO WE WILL BE WRPPING ORM IN IT
from asgiref.sync import async_to_sync
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.fuel.algorithm import (
    DestinationUnreachable,
    FuelStop as AlgoFuelStop,
    UnreachableDetail,
    plan_fuel_stops,
)
from apps.routing.models import RouteResult
from apps.routing.services.corridor import stops_along_route
from apps.routing.services.geocoding import NominatimGeocoder
from apps.routing.services.osrm import OsrmRouter
from apps.routing.services.protocols import GeocodeError, LatLng, RouteNotFound

from .serializers import RouteRequestSerializer


class RouteView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "routes"

    def post(self, request):
        ser = RouteRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        start_q = ser.validated_data["start"]
        finish_q = ser.validated_data["finish"]

        # Fast path: identical start and finish
        if start_q.strip().lower() == finish_q.strip().lower():
            return Response({
                "route": {"type": "LineString", "coordinates": []},
                "stops": [],
                "total_cost_dollars": "0.00",
                "distance_miles": 0.0,
                "duration_hours": 0.0,
                "fuel_stops_count": 0,
                "message": "start and finish are the same — already there",
            })

        try:
            payload = async_to_sync(_plan_route)(start_q, finish_q)
        except _GeocodeFail as e:
            return Response(
                {"error": "geocode_failed", "detail": str(e)},
                status=422,
            )
        except RouteNotFound as e:
            return Response(
                {"error": "route_not_found", "detail": str(e)},
                status=422,
            )
        except DestinationUnreachable as e:
            return Response(
                _unreachable_body(e.detail),
                status=422,
            )

        _persist(start_q, finish_q, payload)

        return Response(payload)


# --------------------------------------------------------------------------- #
# Async pipeline (called via async_to_sync)
# --------------------------------------------------------------------------- #

class _GeocodeFail(Exception):
    pass


async def _plan_route(start_q: str, finish_q: str) -> dict:
    geocoder = NominatimGeocoder()
    router = OsrmRouter()

    # Geocode in parallel (both Nominatim hits run concurrently).
    start_ll, finish_ll = await asyncio.gather(
        geocoder.geocode(start_q),
        geocoder.geocode(finish_q),
    )
    if start_ll is None or finish_ll is None:
        raise _GeocodeFail(
            f"could not resolve start={start_q!r} or finish={finish_q!r} "
            f"to US coordinates — please send explicit lat/lng"
        )

    # ONE OSRM call.
    geom = await router.route(start_ll, finish_ll)

    # Corridor query (sync ORM, but runs in threadpool via async_to_sync).
    # Corridor query is sync-ORM — must run in a thread, not on the event loop.
    candidates = await sync_to_async(stops_along_route)(
        coordinates=geom.coordinates,
        bbox=geom.bbox,
    )

    # Fuel DP — reuse the tested pure module.
    algo_stops = [
        AlgoFuelStop(
            opis_id=s.opis_id, name=s.name, address="",
            city=s.city, state=s.state, lat=s.lat, lng=s.lng,
            mile=s.mile, price=s.price_cents / 100.0,
        )
        for s in candidates
    ]
    plan = plan_fuel_stops(algo_stops, route_length_miles=geom.distance_miles)

    total_miles = geom.distance_miles
    gallons_consumed = total_miles / 10.0  # MPG = 10, from settings
    gallons_purchased = sum(leg.gallons for leg in plan.legs)
    gallons_in_starting_tank = gallons_consumed - gallons_purchased

    if plan.legs:
        starting_price = plan.legs[0].stop.price   # $/gal at first stop
    else:
        starting_price = 0.0   # no stops => no starting-tank cost recorded

    starting_tank_cost_cents = int(round(gallons_in_starting_tank * starting_price * 100))
    total_trip_cost_cents = plan.total_cost_cents + starting_tank_cost_cents

    return {
        "route": {
            "type": "LineString",
            "coordinates": [list(c) for c in geom.coordinates],
        },
        "stops": [
            {
                "opis_id": leg.stop.opis_id,
                "name": leg.stop.name,
                "city": leg.stop.city,
                "state": leg.stop.state,
                "mile": round(leg.mile, 1),
                "price_dollars": round(leg.stop.price, 3),
                "gallons": round(leg.gallons, 2),
                "cost_dollars": round(leg.cost_cents / 100.0, 2),
            }
            for leg in plan.legs
        ],
        "fuel_purchased_cost_dollars": f"{plan.total_cost_cents / 100:.2f}",
        "total_trip_fuel_cost_dollars": f"{total_trip_cost_cents / 100:.2f}",
        "starting_tank_assumption": {
            "gallons": round(gallons_in_starting_tank, 2),
            "price_dollars_per_gallon": round(starting_price, 3),
            "priced_at": "first_stop" if plan.legs else "n/a",
        },
        "distance_miles": round(total_miles, 1),
        "duration_hours": round(geom.duration_seconds / 3600, 2),
        "fuel_stops_count": len(plan.legs),
    }


def _unreachable_body(d: UnreachableDetail) -> dict:
    if d.kind == "reroute_wont_help":
        nearest = d.nearest_stops_ahead[0] if d.nearest_stops_ahead else None
        detail = (
            f"rerouting won't help: no fuel stop within your remaining "
            f"{d.miles_left_in_tank:.0f} mi"
        )
        if nearest:
            detail += (
                f"; nearest is '{nearest['name']}' "
                f"({nearest['beyond_reach_miles']:.0f} mi away)"
            )
        return {"error": "reroute_wont_help", "detail": detail}

    return {
        "error": "destination_unreachable",
        "detail": (
            f"no fuel stop within range: stuck at mile {d.last_reachable_mile:.1f} "
            f"of {d.route_miles:.1f} (gap {d.blocking_gap_miles:.1f} mi)"
        ),
        "nearest_stops_ahead": list(d.nearest_stops_ahead),
        "nearest_stops_behind": list(d.nearest_stops_behind),
    }


def _persist(start_q: str, finish_q: str, payload: dict) -> None:
    key = hashlib.sha1(
        f"{start_q.lower().strip()}|{finish_q.lower().strip()}".encode()
    ).hexdigest()
    RouteResult.objects.update_or_create(
        cache_key=key,
        defaults={
            "request_json": {"start": start_q, "finish": finish_q},
            "geometry": payload["route"],
            "stops_json": payload["stops"],
            "total_cost_cents": int(float(payload["total_trip_fuel_cost_dollars"]) * 100),
            "distance_miles": payload["distance_miles"],
            "is_reroute": False,
        },
    )