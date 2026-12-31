"""Local mission settings and opt-in weather for the saved coordinates."""
from datetime import date
from math import isfinite
from time import monotonic
import requests

DEFAULTS = dict(birthday="", weather_enabled=False, hud_enabled=False,
                focus_minutes=25, rest_minutes=5, focus_sound=True)
_cache = {}


def validate(values):
    if values["birthday"]:
        born = date.fromisoformat(values["birthday"])
        if born > date.today():
            raise ValueError
        values["birthday"] = born.isoformat()
    for key, maximum in (("focus_minutes", 120), ("rest_minutes", 60)):
        minutes = int(str(values[key]))
        if not 1 <= minutes <= maximum:
            raise ValueError
        values[key] = minutes


def condition(code):
    for codes, label in [
        ((0, 1), "晴"), ((2,), "多云"), ((3,), "阴"), ((45, 48), "雾"),
        ((51, 53, 55), "毛毛雨"), ((56, 57, 66, 67), "冻雨"),
        ((61, 63, 65), "雨"), ((71, 73, 75, 77, 85, 86), "雪"),
        ((80, 81, 82), "阵雨"), ((95, 96, 99), "雷暴")]:
        if code in codes:
            return label
    return "天气未知"


def weather(cfg):
    if not cfg.get("weather_enabled"):
        return {"ok": False}
    try:
        key = float(cfg["city_lat"]), float(cfg["city_lon"])
        if not (-90 <= key[0] <= 90 and -180 <= key[1] <= 180):
            return {"ok": False}
        cached = _cache.get(key)
        if cached and monotonic() - cached[0] < 600:
            return cached[1]
        response = requests.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": key[0], "longitude": key[1],
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
            "timezone": "auto"}, timeout=(3, 6))
        response.raise_for_status()
        now = response.json()["current"]
        temp, humidity, wind = (float(now[k]) for k in
                                ("temperature_2m", "relative_humidity_2m", "wind_speed_10m"))
        if not all(map(isfinite, (temp, humidity, wind))):
            raise ValueError
        result = dict(ok=True, summary=f"{condition(now['weather_code'])}  {temp:.1f}°C",
                      detail=f"湿度 {humidity:.0f}%   风速 {wind:.1f} km/h",
                      local=now["time"].replace("T", " "))
        _cache.clear()
        _cache[key] = monotonic(), result
        return result
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        return {"ok": False}
