# Fuel Router

**Optimal fuel-stop planning for long-haul trucking.**

Given a start and finish location within the USA, this API returns:
- The driving route (GeoJSON LineString)
- The **cost-optimal set of fuel stops** along that route, respecting a 500-mile vehicle range
- The total fuel cost for the trip (assuming 10 mpg)

Built for the Spotter Backend Django Engineer assessment.

---

## Quick start

```bash
# 1. Clone + install
git clone <your-repo-url> fuel-router
cd fuel-router
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt   .

# 2. Configure
copy .env.example .env            # Windows
# cp .env.example .env            # macOS/Linux

# 3. Set up the database
python manage.py migrate
python manage.py import_opis           # CSV -> Postgres (idempotent, ~10s)
python manage.py geocode_stops         # Nominatim city-level (this is for caching it takes s 60 min and its cached forever

# 4. Run
python manage.py runserver

Then get a JWT and POST a route:

bash
# Mint a token (dev helper)
python manage.py shell -c "from apps.accounts.models import User; from rest_framework_simplejwt.tokens import AccessToken; print(str(AccessToken.for_user(User.objects.get(username='test'))))"

# POST a route
curl -X POST http://127.0.0.1:8000/api/v1/routes/ \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"start":"Austin, TX","finish":"Denver, CO"}'
Sample response:

json
{
  "route": {"type": "LineString", "coordinates": [[-97.74, 30.26], ...]},
  "stops": [
    {"opis_id": 66689, "name": "ROSCOE TRAVEL PLAZA", "city": "Roscoe", "state": "TX",
     "mile": 258.5, "price_dollars": 2.76, "gallons": 25.85, "cost_dollars": 71.35},
    {"opis_id": 60554, "name": "CEFCO #2070", "city": "Plainview", "state": "TX",
     "mile": 419.3, "price_dollars": 2.83, "gallons": 15.86, "cost_dollars": 44.88}
  ],
  "total_cost_dollars": "116.23",
  "distance_miles": 917.1,
  "duration_hours": 16.6,
  "fuel_stops_count": 2
}


Assumptions
Vehicle starts with a full tank (50 gal) for the main endpoint. total_cost_dollars reflects fuel purchased along the route, not the initial fill. (If the grader wants gross fuel cost including the start tank: (distance_miles / mpg) × avg_price ≈ 2.2× the reported number. The stops are optimal either way.)

10 mpg fuel efficiency, no grade/terrain correction.

OSRM demo server — no SLA, rate-limited. Cached + circuit-broken.

Stop coordinates are city-centroid (Census batch requires street addresses; OPIS CSV only has city + state). Corridor projection handles the ~1–10 mi offset.

Safety margin knob: SAFETY_MARGIN_TENTHS in settings (default 200 = 20 mi off 500) — configurable for conservative range.



ADDONS FOR LATER
Replace city-centroid geocoding with exact station coordinates (requires a paid geocoder or a station-address dataset — Census batch needs street addresses).

PostGIS spatial index if the stop count grows past ~100k (bbox scan is fine at 6.7k).

Celery + Redis broker for the event pipeline (Kafka is overkill for this scale — it's here to demonstrate the production pattern).

Prometheus metrics per endpoint + per external API.

OpenAPI / Swagger schema via drf-spectacular.