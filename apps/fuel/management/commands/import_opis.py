"""
Import the OPIS fuel-price CSV into FuelStop.

Idempotent: re-running updates existing rows (unique on opis_id).

Usage:
    python manage.py import_opis
    python manage.py import_opis --path data/fuel-prices.csv
    python manage.py import_opis --dry-run
    python manage.py import_opis --sample 200    # only first 200 unique stops

Dedupe rule: the CSV has multiple rows per opis_id (fuel grade / report date).
We keep the row with the LOWEST Retail Price (the "cost effective" price),
matching the assignment brief and the edge-case list.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.fuel.models import FuelStop
from apps.events.factory import get_event_bus


DEFAULT_PATH = Path(settings.BASE_DIR) / "data" / "fuel-prices.csv"

# Accept the canonical headers plus a few common aliases, so a re-saved
# CSV (Excel sometimes renames / reorders) still imports.
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "opis_id":   ("OPIS Truckstop ID", "OPIS ID", "opis_id", "OPIS Truckstop Id"),
    "name":      ("Truckstop Name", "Name", "name"),
    "address":   ("Address", "address"),
    "city":      ("City", "city"),
    "state":     ("State", "state"),
    "price":     ("Retail Price", "Price", "retail_price"),
}


@dataclass
class ImportStats:
    rows_read: int = 0
    rejected_price: int = 0
    rejected_id: int = 0
    rejected_location: int = 0
    unique_stops: int = 0
    duplicates_collapsed: int = 0
    inserted: int = 0
    updated: int = 0


class Command(BaseCommand):
    help = "Import the OPIS fuel-price CSV into FuelStop (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--path", type=str, default=str(DEFAULT_PATH))
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--sample", type=int, default=None,
                            help="Only import the first N unique opis_ids (smoke test).")

    def handle(self, *args, path: str, dry_run: bool, sample: int | None, **opts):
        csv_path = Path(path)
        if not csv_path.exists():
            raise CommandError(f"CSV not found: {csv_path}")

        self.stdout.write(f"Reading {csv_path} ...")

        try:
            rows = self._read_and_normalize(csv_path)
        except UnicodeDecodeError as e:
            raise CommandError(
                f"Could not decode {csv_path}: {e}. "
                f"Try saving as UTF-8 from Excel."
            ) from e

        stats = ImportStats(rows_read=len(rows))

        # Dedupe by opis_id, keep min price.
        by_id: dict[int, dict] = {}
        for row in rows:
            opis_id = row["opis_id"]
            if opis_id is None:
                stats.rejected_id += 1
                continue
            price_cents = row["price_cents"]
            if price_cents is None:
                stats.rejected_price += 1
                continue
            if not row["city"] or not row["state"]:
                stats.rejected_location += 1
                continue
            existing = by_id.get(opis_id)
            if existing is None:
                by_id[opis_id] = row
            else:
                stats.duplicates_collapsed += 1
                if price_cents < existing["price_cents"]:
                    by_id[opis_id] = row

        stats.unique_stops = len(by_id)

        if sample:
            by_id = dict(list(by_id.items())[:sample])
            stats.unique_stops = len(by_id)

        self.stdout.write(
            f"Read {stats.rows_read} rows. "
            f"Rejected: {stats.rejected_price} (bad price), "
            f"{stats.rejected_id} (bad id), "
            f"{stats.rejected_location} (missing city/state)."
        )
        self.stdout.write(
            f"Unique opis_id: {stats.unique_stops} "
            f"({stats.duplicates_collapsed} duplicate rows collapsed)."
        )

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN — nothing written."))
            return

        inserted, updated = self._bulk_upsert(list(by_id.values()))
        stats.inserted = inserted
        stats.updated = updated

        self.stdout.write(self.style.SUCCESS(
            f"Done. Inserted: {inserted}, Updated: {updated}."
        ))

        # Fire-and-forget event (Noop in dev; Kafka in prod).
        bus = get_event_bus()
        bus.publish_sync("fuel.imported", {
            "inserted": inserted,
            "updated": updated,
            "unique_stops": stats.unique_stops,
        })

    # ------------------------------------------------------------------ #

    def _read_and_normalize(self, csv_path: Path) -> list[dict]:
        with csv_path.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None:
                raise CommandError(f"Empty CSV: {csv_path}")

            colmap = self._build_colmap(reader.fieldnames)
            rows: list[dict] = []
            for raw in reader:
                rows.append({
                    "opis_id": self._parse_int(raw.get(colmap["opis_id"])),
                    "name": (raw.get(colmap["name"]) or "").strip()[:255],
                    "address": (raw.get(colmap["address"]) or "").strip()[:255],
                    "city": (raw.get(colmap["city"]) or "").strip()[:128],
                    "state": (raw.get(colmap["state"]) or "").strip()[:2].upper(),
                    "price_cents": self._parse_price_cents(raw.get(colmap["price"])),
                })
            return rows

    @staticmethod
    def _build_colmap(fieldnames: list[str]) -> dict[str, str]:
        colmap: dict[str, str] = {}
        for key, aliases in HEADER_ALIASES.items():
            for alias in aliases:
                if alias in fieldnames:
                    colmap[key] = alias
                    break
            else:
                raise CommandError(
                    f"Missing required column for '{key}'. "
                    f"Tried: {aliases}. Got headers: {fieldnames}"
                )
        return colmap

    @staticmethod
    def _parse_int(raw: str | None) -> int | None:
        if raw is None:
            return None
        raw = raw.strip()
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    @staticmethod
    def _parse_price_cents(raw: str | None) -> int | None:
        if raw is None:
            return None
        raw = raw.strip()
        if not raw:
            return None
        try:
            d = Decimal(raw)
        except InvalidOperation:
            return None
        if not d.is_finite() or d <= 0:
            return None
        # Round half-up to integer cents: $3.00733333 -> 301
        return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    @staticmethod
    def _bulk_upsert(rows: list[dict]) -> tuple[int, int]:
        """Returns (inserted, updated)."""
        if not rows:
            return 0, 0

        objs = [FuelStop(**row) for row in rows]

        existing = set(
            FuelStop.objects.filter(opis_id__in=[r["opis_id"] for r in rows])
            .values_list("opis_id", flat=True)
        )
        updated = sum(1 for r in rows if r["opis_id"] in existing)
        inserted = len(rows) - updated

        with transaction.atomic():
            FuelStop.objects.bulk_create(
                objs,
                update_conflicts=True,
                unique_fields=["opis_id"],
                update_fields=[
                    "name", "address", "city", "state",
                    "price_cents", "updated_at",
                ],
                batch_size=1000,
            )
        return inserted, updated