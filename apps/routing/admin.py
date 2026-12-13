from django.contrib import admin
from .models import RouteResult


@admin.register(RouteResult)
class RouteResultAdmin(admin.ModelAdmin):
    list_display = ("id", "cache_key", "distance_miles", "total_cost_cents", "is_reroute", "created_at")
    readonly_fields = ("id", "created_at")