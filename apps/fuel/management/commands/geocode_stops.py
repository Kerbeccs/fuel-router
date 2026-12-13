"""
Geocode FuelStop rows via Nominatim (city-level).

Why Nominatim, not Census batch:
  The OPIS CSV has no street addresses — the Address column is a highway
  descriptor ("I-44, EXIT 283 & US-69"). The Census batch geocoder REQUIRES
  a street address and returns No_Match for city-only rows. Nominatim supports
  city-level queries, so we geocode "City, State" and use the centroid.

Accuracy tradeoff:
  City-centroid coordinates are typically 1-10 mi off the actual truck stop.
  That's fine for this app: the corridor filter uses 15 mi tolerance, and the
  DP runs on PROJECTED mile markers, not raw stop coordinates. The projection
  corrects for the offset.

Rate limit:
  Nominatim policy is max 1 req/s. ~1,900 unique city/state pairs => ~32 min.
  Results are cached 30 days (NominatimGeocoder does this), so re-runs are
  instant for anything already geocoded.

Usage:
    python manage.py geocode_stops                 # full run (~32 min)
    python manage.py geocode_stops --limit 200     # smoke test (~3 min)
    python manage.py geocode_stops --regeocode     # force re-geocode all
"""

from __future__ import annotations

import asyncio
import logging

from asgiref.sync import async_to_sync
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.fuel.models import FuelStop
from apps.routing.services.geocoding import NominatimGeocoder

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Geocode FuelStop rows via Nominatim (city-level). ~32 min for full dataset."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit", type=int, default=None,
            help="Only process the first N un-geocoded stops (smoke test).",
        )
        parser.add_argument(
            "--regeocode", action="store_true",
            help="Re-geocode all rows, including ones with lat set.",
        )
        parser.add_argument(
            "--progress-every", type=int, default=50,
            help="Print progress every N cities.",
        )

    def handle(self, *args, limit, regeocode, progress_every, **opts):
        qs = FuelStop.objects.all()
        if not regeocode:
            qs = qs.filter(lat__isnull=True)
        if limit:
            qs = qs[:limit]

        stops = list(qs)
        if not stops:
            self.stdout.write(self.style.SUCCESS(
                f"No un-geocoded stops ({FuelStop.objects.count()} total, all have lat/lng)."
            ))
            return

        self.stdout.write(
            f"Geocoding {len(stops)} stops via Nominatim (city-level)..."
        )

        pairs = sorted({
            (s.city.strip(), s.state.strip())
            for s in stops
            if s.city and s.state
        })
        self.stdout.write(
            f"Unique (city, state) pairs: {len(pairs)} "
            f"(~{len(pairs)} seconds at 1 req/s)"
        )

        # Async inner: geocode each city sequentially (Nominatim rate limit).
        async def _geocode_all() -> dict[tuple[str, str], tuple[float, float] | None]:
            geocoder = NominatimGeocoder()
            out: dict[tuple[str, str], tuple[float, float] | None] = {}
            for i, (city, state) in enumerate(pairs, start=1):
                query = f"{city}, {state}, USA"
                try:
                    result = await geocoder.geocode(query)
                except Exception as e:
                    logger.warning("geocode failed for %s: %s", query, e)
                    result = None
                out[(city, state)] = (
                    (result.lat, result.lng) if result else None
                )
                if i % progress_every == 0 or i == len(pairs):
                    matched = sum(1 for v in out.values() if v is not None)
                    self.stdout.write(
                        f"  [{i}/{len(pairs)}] matched {matched}/{i}"
                    )
            return out

        geocoded = async_to_sync(_geocode_all)()

        # Update DB in one transaction.
        updated = 0
        failed = 0
        now = timezone.now()
        with transaction.atomic():
            for s in stops:
                key = (s.city.strip(), s.state.strip())
                coord = geocoded.get(key)
                if coord is not None:
                    s.lat, s.lng = coord
                    s.geocoded_at = now
                    s.save(update_fields=["lat", "lng", "geocoded_at"])
                    updated += 1
                else:
                    failed += 1

        remaining = FuelStop.objects.filter(lat__isnull=True).count()
        self.stdout.write(self.style.SUCCESS(
            f"Done. Geocoded: {updated}, Failed (no match): {failed}, "
            f"Remaining without lat: {remaining}"
        ))