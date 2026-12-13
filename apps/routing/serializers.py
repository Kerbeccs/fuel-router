from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=200)
    finish = serializers.CharField(max_length=200)


class RerouteRequestSerializer(serializers.Serializer):
    current_location = serializers.DictField(child=serializers.FloatField())
    miles_left_in_tank = serializers.FloatField(min_value=0.1, max_value=500.0)
    exclude = serializers.ListField(
        child=serializers.ChoiceField(choices=["motorway", "toll", "ferry"]),
        required=False, default=list,
    )

    def validate_current_location(self, value):
        if "lat" not in value or "lng" not in value:
            raise serializers.ValidationError("Must include lat and lng")
        if not (-90 <= value["lat"] <= 90 and -180 <= value["lng"] <= 180):
            raise serializers.ValidationError("lat/lng out of range")
        return value


class RouteResponseSerializer(serializers.Serializer):
    route = serializers.DictField()
    stops = serializers.ListField(child=serializers.DictField())
    total_cost_dollars = serializers.DecimalField(max_digits=10, decimal_places=2)
    distance_miles = serializers.FloatField()
    duration_hours = serializers.FloatField()
    fuel_stops_count = serializers.IntegerField()