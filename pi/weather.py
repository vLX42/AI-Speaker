"""Weather tool for Jarvis: forecast from Open-Meteo (free, no key, no account).

The place name is looked up with Open-Meteo's geocoder, then the forecast is fetched
for that point. Only the place name leaves the house.
"""
import json
import urllib.parse
import urllib.request

DECLARATIONS = [
    {
        "name": "get_weather",
        "description": "Weather now and the forecast for the next 7 days for a town or city. Use it for any question "
                       "about weather, temperature, rain, wind, or what to wear. If the user names no place, use their "
                       "home town from your memory; if you do not know it, ask where they live and remember it.",
        "parameters": {"type": "OBJECT", "required": ["place"], "properties": {
            "place": {"type": "STRING", "description": "Town or city, e.g. 'Roskilde' or 'Paris'"},
            "day": {"type": "INTEGER", "description": "Also give 3-hourly detail for one day: 0 today, 1 tomorrow, up to 6"},
        }},
    },
]

# WMO weather codes, as Open-Meteo reports them
CODES = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
         51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
         61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
         71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
         82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
         96: "thunderstorm with hail", 99: "thunderstorm with hail"}


def fetch(url, params):
    with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(params), timeout=10) as r:
        return json.load(r)


def get_weather(place, day=None):
    found = fetch("https://geocoding-api.open-meteo.com/v1/search", {"name": place, "count": 5, "language": "da"})
    hits = found.get("results") or []
    if not hits:
        return {"error": f"no place called '{place}' found"}
    spot = next((h for h in hits if h.get("country_code") == "DK"), hits[0])     # a Danish town wins over a namesake abroad
    f = fetch("https://api.open-meteo.com/v1/forecast", {
        "latitude": spot["latitude"], "longitude": spot["longitude"], "timezone": "auto", "forecast_days": 7,
        "wind_speed_unit": "ms",
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,wind_gusts_10m,precipitation",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,"
                 "wind_speed_10m_max,wind_gusts_10m_max,sunrise,sunset",
        "hourly": "temperature_2m,weather_code,precipitation,precipitation_probability,wind_speed_10m"})
    sky = lambda code: CODES.get(code, f"code {code}")
    c, d, h = f["current"], f["daily"], f["hourly"]
    out = {"place": f"{spot['name']}, {spot.get('country', '')}".strip(", "),
           "units": "temperature in C, wind in m/s, rain in mm",
           "now": {"time": c["time"][11:], "temperature": c["temperature_2m"], "feels_like": c["apparent_temperature"],
                   "sky": sky(c["weather_code"]), "wind": c["wind_speed_10m"], "gusts": c["wind_gusts_10m"]},
           "days": [{"date": d["time"][i], "sky": sky(d["weather_code"][i]), "min": d["temperature_2m_min"][i],
                     "max": d["temperature_2m_max"][i], "rain_mm": d["precipitation_sum"][i],
                     "rain_chance_pct": d["precipitation_probability_max"][i], "wind_max": d["wind_speed_10m_max"][i],
                     "gusts_max": d["wind_gusts_10m_max"][i], "sunrise": d["sunrise"][i][11:], "sunset": d["sunset"][i][11:]}
                    for i in range(len(d["time"]))]}
    if day is not None and 0 <= int(day) < len(d["time"]):
        date = d["time"][int(day)]
        out["hours"] = [{"time": t[11:], "temperature": h["temperature_2m"][i], "sky": sky(h["weather_code"][i]),
                         "rain_mm": h["precipitation"][i], "rain_chance_pct": h["precipitation_probability"][i],
                         "wind": h["wind_speed_10m"][i]}
                        for i, t in enumerate(h["time"]) if t.startswith(date) and int(t[11:13]) % 3 == 0]
    return out


def call(name, args):
    """Run the tool. Never raises: the model gets the error as text."""
    try:
        return get_weather(**args)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys
    print(json.dumps(call("get_weather", {"place": sys.argv[1], **({"day": int(sys.argv[2])} if len(sys.argv) > 2 else {})}),
                     ensure_ascii=False, indent=1))
