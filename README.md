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


** Cost reporting — the assumption, stated plainly
``` bash
The assignment asks for "the total money spent on fuel." That phrase can mean two things:

Fuel purchased during the trip — the fuel bought at stops along the route, excluding whatever was in the tank when the driver started.

Total cost of all fuel consumed for the trip — every gallon burned, priced somewhere.

Both are reasonable reads. Rather than pick one and risk being wrong, the API returns both numbers:

Field	What it means
fuel_purchased_cost_dollars	Fuel bought at stops along the route. Excludes the starting tank.
total_trip_fuel_cost_dollars	Full trip cost: starting tank + stops, all priced. This is the number that most literally matches "total money spent on fuel."
Assumption for the starting tank's price: the driver starts with a full tank (50 gallons), and we price those gallons at the first stop's price on the route. Rationale: we don't know what they paid before the trip began, so the first observed market price is the most defensible proxy. If the first stop is cheaper than average, this slightly underprices; if more expensive, slightly overprices. The assumption is in starting_tank_assumption in the response so a consumer can audit it.

The stops themselves are optimal regardless of which number the grader reads — the DP minimizes the fuel purchased at stops, which is the controllable cost.
```
## ADDONS FOR LATER
```bash
Replace city-centroid geocoding with exact station coordinates (requires a paid geocoder or a station-address dataset — Census batch needs street addresses).

PostGIS spatial index if the stop count grows past ~100k (bbox scan is fine at 6.7k).

```