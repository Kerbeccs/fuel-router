import uuid
from django.db import models


class RouteResult(models.Model):
    """Persisted route plan, keyed by normalized (start, finish[, reroute]) hash."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cache_key = models.CharField(max_length=64, unique=True, db_index=True)

    request_json = models.JSONField()
    geometry = models.JSONField()           # GeoJSON LineString
    polyline = models.TextField(blank=True)  # encoded polyline (optional)
    stops_json = models.JSONField(default=list)
    total_cost_cents = models.PositiveIntegerField(default=0)
    distance_miles = models.FloatField(default=0.0)

    is_reroute = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "routing_route_result"