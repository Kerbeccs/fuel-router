"""
Fuel planning algorithm — pure module, no Django / DB / network imports.

Model
-----
* Vehicle: `mpg` miles/gallon, `tank_gallons` tank (10 mpg / 50 gal = 500 mi).
* Candidate stops are already projected onto the route (mile markers + $/gal).
* We start with a known amount of fuel (full tank, or the driver's remaining
  fuel on a reroute). Initial fuel is a sunk cost and is tracked, not wasted.
* Strategy (provably optimal on a line with linear prices, continuous fuel):
  at each stop, look ahead within one tank for the first stop that is equal or
  cheaper. If found, buy only enough to reach it. Otherwise fill up (or buy
  just enough to reach the destination if it is within range).

Why not Dijkstra / DP
---------------------
The route is a line. A forward greedy with a price look-ahead is exact and
O(n^2) worst case. Feasibility is simply "every consecutive gap fits".

Units
-----
Distances are integer TENTHS of miles. Prices are exact Fractions of dollars.
Each purchase is rounded half-up to cents once; the total is the sum of the
rounded legs, so the itemised bill always adds up.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Optional, Sequence

MPG = 10
TANK_GALLONS = 50
RANGE_MILES = MPG * TANK_GALLONS  # 500

TOLERANCE_TENTHS = 10           # accept stops projected up to 1.0 mi outside the route
DEDUPE_MILE_EPSILON_TENTHS = 5  # stops within 0.5 mi are "the same location"


@dataclass(frozen=True)
class FuelStop:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    lat: float
    lng: float
    mile: float   # projected mile marker (0 = start)
    price: float  # retail $/gal


@dataclass(frozen=True)
class FuelLeg:
    stop: FuelStop
    mile: float
    gallons: float
    cost_cents: int


@dataclass(frozen=True)
class FuelPlan:
    legs: tuple[FuelLeg, ...]   # empty => initial fuel covers the whole route
    total_cost_cents: int
    route_miles: float
    initial_tank_miles: float


@dataclass(frozen=True)
class UnreachableDetail:
    route_miles: float
    last_reachable_mile: float
    blocking_gap_miles: float
    nearest_stops_ahead: tuple[dict, ...] = field(default_factory=tuple)
    nearest_stops_behind: tuple[dict, ...] = field(default_factory=tuple)
    kind: str = "destination_unreachable"          
    miles_left_in_tank: Optional[float] = None     

class DestinationUnreachable(Exception):
    def __init__(self, detail: UnreachableDetail):
        super().__init__(
            f"destination unreachable: stuck at mile {detail.last_reachable_mile:.1f} "
            f"of {detail.route_miles:.1f}"
        )
        self.detail = detail


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _price_to_dollars(price: Optional[float]) -> Optional[Fraction]:
    """Exact price; None if missing/invalid (NaN, <= 0)."""
    if price is None:
        return None
    try:
        d = Decimal(str(price))
    except Exception:
        return None
    if not d.is_finite() or d <= 0:
        return None
    return Fraction(d)


def _round_frac_half_up(fr: Fraction) -> int:
    """Exact round-half-up of a non-negative Fraction."""
    return (2 * fr.numerator + fr.denominator) // (2 * fr.denominator)


def _normalize_and_dedupe(
    stops: Sequence[FuelStop], route_t: int
) -> list[tuple[int, Fraction, FuelStop]]:
    """
    [(mile_tenths, price_dollars, stop)] sorted by mile:
      * drops stops outside the route (+-1 mi tolerance, then clamps in);
      * drops stops with missing/invalid price;
      * dedupes by OPIS id, keeping the cheapest row;
      * dedupes stops within 0.5 mi, keeping the cheaper one.
    """
    by_id: dict[int, tuple[int, Fraction, FuelStop]] = {}
    for s in stops:
        price = _price_to_dollars(s.price)
        if price is None or s.mile != s.mile:  # NaN mile
            continue
        mile_t = int(round(s.mile * 10))
        if mile_t < -TOLERANCE_TENTHS or mile_t > route_t + TOLERANCE_TENTHS:
            continue
        mile_t = max(0, min(mile_t, route_t))
        cur = by_id.get(s.opis_id)
        if cur is None or price < cur[1]:
            by_id[s.opis_id] = (mile_t, price, s)

    ordered = sorted(by_id.values(), key=lambda x: (x[0], x[1]))
    kept: list[tuple[int, Fraction, FuelStop]] = []
    for item in ordered:
        if kept and item[0] - kept[-1][0] <= DEDUPE_MILE_EPSILON_TENTHS:
            if item[1] < kept[-1][1]:
                kept[-1] = item
            continue
        kept.append(item)
    return kept


def _raise_unreachable(
    candidates: list[tuple[int, Fraction, FuelStop]],
    last_t: int,
    gap_t: int,
    limit_t: int,
    route_t: int,
    *,
    kind: str,
    miles_left_in_tank: Optional[float],
) -> None:
    ahead, behind = [], []
    for mile_t, _price, s in candidates:
        d = mile_t - last_t
        entry = {
            "name": s.name,
            "city": s.city,
            "state": s.state,
            "mile": mile_t / 10,
            "price": s.price,
            "beyond_reach_miles": round((d - limit_t) / 10, 1) if d > 0 else None,
            "backtrack_miles": round(-d / 10, 1) if d <= 0 else None,
        }
        (ahead if d > 0 else behind).append(entry)
    ahead.sort(key=lambda e: e["mile"])
    behind.sort(key=lambda e: -e["mile"])
    raise DestinationUnreachable(UnreachableDetail(
        route_miles=route_t / 10,
        last_reachable_mile=last_t / 10,
        blocking_gap_miles=gap_t / 10,
        nearest_stops_ahead=tuple(ahead[:3]),
        nearest_stops_behind=tuple(behind[:3]),
        kind=kind,
        miles_left_in_tank=miles_left_in_tank,
    ))


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #

def plan_fuel_stops(
    stops: Sequence[FuelStop],
    route_length_miles: float,
    *,
    miles_left_in_tank: Optional[float] = None,
    safety_margin_miles: float = 0.0,
    mpg: int = MPG,
    tank_gallons: int = TANK_GALLONS,
) -> FuelPlan:
    """
    Min-cost refuelling plan along a route.

    miles_left_in_tank: initial fuel in MILES of range (None = full tank).
    safety_margin_miles: slack subtracted from the usable tank (e.g. 20 -> 480 mi).

    Raises DestinationUnreachable (with .detail) for the 422 cases — both
    "destination unreachable" and, on reroute, "you're stranded".
    """
    if route_length_miles <= 0:
        raise ValueError("route_length_miles must be positive")
    range_miles = tank_gallons * mpg
    if not (0.0 <= safety_margin_miles < range_miles):
        raise ValueError(f"safety_margin_miles must be in [0, {range_miles})")

    route_t = int(round(route_length_miles * 10))
    cap_t = int(round((range_miles - safety_margin_miles) * 10))  # usable tank, tenths of miles
    if miles_left_in_tank is None:
        init_t = cap_t
    else:
        init_t = int(round(miles_left_in_tank * 10))
        if not (0 < init_t <= range_miles * 10):
            raise ValueError(f"miles_left_in_tank must be in (0, {range_miles}]")
        init_t = min(init_t, cap_t)

    candidates = _normalize_and_dedupe(stops, route_t)
    positions = [c[0] for c in candidates]
    prices = [c[1] for c in candidates]

    # ---- feasibility: every consecutive gap must fit ------------------------
    prev = 0
    for k, pos in enumerate(positions + [route_t]):
        gap = pos - prev
        limit = init_t if k == 0 else cap_t
        if gap > limit:
            _raise_unreachable(
                candidates, prev, gap, limit, route_t,
                kind="reroute_wont_help" if miles_left_in_tank is not None else "destination_unreachable",
                miles_left_in_tank=miles_left_in_tank,
            )
        prev = pos

    # ---- greedy with look-ahead --------------------------------------------
    legs: list[FuelLeg] = []
    total_cents = 0
    fuel = init_t          # tenths of miles of range currently in the tank
    pos_now = 0
    n = len(candidates)

    for i in range(n):
        fuel -= positions[i] - pos_now
        pos_now = positions[i]

        # first stop within one tank that is equal-or-cheaper
        need = None
        for k in range(i + 1, n):
            if positions[k] - pos_now > cap_t:
                break
            if prices[k] <= prices[i]:
                need = positions[k] - pos_now
                break
        if need is None:
            to_end = route_t - pos_now
            need = to_end if to_end <= cap_t else cap_t  # destination in range, else fill up

        buy_t = need - fuel
        if buy_t <= 0:
            continue

        gallons = Fraction(buy_t, 10 * mpg)
        cost_c = _round_frac_half_up(gallons * prices[i] * 100)
        legs.append(FuelLeg(
            stop=candidates[i][2],
            mile=pos_now / 10,
            gallons=float(gallons),
            cost_cents=cost_c,
        ))
        total_cents += cost_c
        fuel += buy_t

    return FuelPlan(
        legs=tuple(legs),
        total_cost_cents=total_cents,
        route_miles=route_t / 10,
        initial_tank_miles=init_t / 10,
    )


if __name__ == "__main__":
    S = lambda i, name, mile, price: FuelStop(i, name, "", "X", "TX", 0, 0, mile=mile, price=price)
    stops = [S(1, "EXPENSIVE #1", 200, 3.00), S(2, "EXPENSIVE #2", 400, 4.00), S(3, "CHEAP #3", 450, 2.00)]

    # 1) Start full (500 mi). Arrive at mile 450 with 50 mi left, buy 400 mi = 40 gal @ $2.
    plan = plan_fuel_stops(stops, 900)
    assert [l.stop.opis_id for l in plan.legs] == [3]
    assert plan.legs[0].gallons == 40.0 and plan.total_cost_cents == 8000

    # 2) Route within initial range -> no stops, $0.
    plan = plan_fuel_stops(stops, 300)
    assert plan.legs == () and plan.total_cost_cents == 0

    # 3) Unreachable: last stop at 400, route 901 -> gap 501.
    try:
        plan_fuel_stops(stops[:2], 901)
        raise AssertionError("should have raised")
    except DestinationUnreachable as e:
        assert e.detail.blocking_gap_miles == 501.0
        assert e.detail.nearest_stops_behind[0]["name"] == "EXPENSIVE #2"

    # 4) Reroute stranded: 100 mi of fuel, nearest stop 200 mi away -> 100 mi beyond reach.
    try:
        plan_fuel_stops(stops, 900, miles_left_in_tank=100)
        raise AssertionError("should have raised")
    except DestinationUnreachable as e:
        assert e.detail.nearest_stops_ahead[0]["beyond_reach_miles"] == 100.0

    # 5) Reroute with partial tank (250 mi): 20 gal @ $3 at mile 200, then 45 gal @ $2 at 450.
    plan = plan_fuel_stops(stops, 900, miles_left_in_tank=250)
    assert plan.total_cost_cents == 15000

    # 6) Exactly 500.0 gap is allowed (float-precision trap).
    plan = plan_fuel_stops([], 500.0)
    assert plan.legs == ()

    print("all sanity checks passed")