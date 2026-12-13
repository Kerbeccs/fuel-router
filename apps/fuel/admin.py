from django.contrib import admin
from .models import FuelStop


@admin.register(FuelStop)
class FuelStopAdmin(admin.ModelAdmin):
    list_display = ("opis_id", "name", "city", "state", "price_cents", "lat", "lng")
    list_filter = ("state",)
    search_fields = ("name", "city", "opis_id")