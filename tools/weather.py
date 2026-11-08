"""
tools/weather.py

Current weather via Open-Meteo (free, no API key required).
Two calls: geocoding (city name -> lat/lon) then the forecast endpoint.
"""

import requests

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

SCHEMA = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather conditions for a city.",
        "parameters": {
            "type": "object",
            "properties": {
                "city": {
                    "type": "string",
                    "description": "City name, e.g. 'Campo Grande' or 'Tokyo'",
                }
            },
            "required": ["city"],
        },
    },
}

# WMO weather codes -> short description
_WEATHER_CODES = {
    0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "depositing rime fog",
    51: "light drizzle", 53: "moderate drizzle", 55: "dense drizzle",
    61: "light rain", 63: "moderate rain", 65: "heavy rain",
    66: "light freezing rain", 67: "heavy freezing rain",
    71: "light snow", 73: "moderate snow", 75: "heavy snow", 77: "snow grains",
    80: "light rain showers", 81: "moderate rain showers", 82: "violent rain showers",
    85: "light snow showers", 86: "heavy snow showers",
    95: "thunderstorm", 96: "thunderstorm with light hail", 99: "thunderstorm with heavy hail",
}


def run(args: dict) -> str:
    city = str(args.get("city", "")).strip()
    if not city:
        return "Error: no city provided"

    try:
        geo = requests.get(GEOCODE_URL, params={"name": city, "count": 1}, timeout=8).json()
    except requests.RequestException as e:
        return f"Error: could not reach geocoding service ({e})"

    results = geo.get("results")
    if not results:
        return f"Error: could not find a location named '{city}'"

    place = results[0]
    lat, lon = place["latitude"], place["longitude"]
    label = place.get("name", city)
    country = place.get("country", "")

    try:
        fc = requests.get(
            FORECAST_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                "timezone": "auto",
            },
            timeout=8,
        ).json()
    except requests.RequestException as e:
        return f"Error: could not reach forecast service ({e})"

    current = fc.get("current")
    if not current:
        return f"Error: no current weather data for {label}"

    temp = current.get("temperature_2m")
    feels = current.get("apparent_temperature")
    humidity = current.get("relative_humidity_2m")
    wind = current.get("wind_speed_10m")
    code = current.get("weather_code")
    condition = _WEATHER_CODES.get(code, "unknown conditions")

    return (
        f"{label}, {country}: {condition}, {temp}°C (feels like {feels}°C), "
        f"humidity {humidity}%, wind {wind} km/h."
    )