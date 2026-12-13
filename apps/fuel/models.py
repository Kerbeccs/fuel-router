from django.db import models


class FuelStop(models.Model):
    """One row per OPIS truckstop (deduped by opis_id at import)."""

    opis_id = models.BigIntegerField(unique=True, db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=128, db_index=True)
    state = models.CharField(max_length=2, db_index=True)

    lat = models.FloatField(null=True, blank=True, db_index=True)
    lng = models.FloatField(null=True, blank=True, db_index=True)

    price_cents = models.PositiveIntegerField()  # $/gal in integer cents
    geocoded_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "fuel_stop"
        indexes = [
            models.Index(fields=["lat", "lng"]),  # bbox prefilter
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) ${self.price_cents/100:.3f}"