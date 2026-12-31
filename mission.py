"""Local mission settings and opt-in weather for the saved coordinates."""
from datetime import date
from math import isfinite
from time import monotonic
import requests

DEFAULTS = dict(birthday="", weather_enabled=False, hud_enabled=False,
                focus_minutes=25, rest_minutes=5, focus_sound=True)
DEFAULTS.update(layer_positions={}, life_enabled=False, life_position="br", hud_position="bl",
                hud_scale=100, hud_color="cyan", show_frame=True, show_location=True,
                show_stamp=True, show_utc=True, moon=False, halo=False,
                twinkle=False, meteors=False, scene_theme="none")
_cache = {}


def validate(values):
    positions = values["layer_positions"]
    if not isinstance(positions, dict):
        raise ValueError
    for name, point in positions.items():
        if name not in ("life", "hud", "moon", "city", "station"):
            raise ValueError
        if not isinstance(point, list) or len(point)!=3 or not all(type(v) is int for v in point):
            raise ValueError
        if not (0<=point[0]<=100 and 0<=point[1]<=100 and 50<=point[2]<=180):
            raise ValueError
    for key in ("life_position", "hud_position"):
        if values[key] not in "tl tc tr ml mc mr bl bc br".split():
            raise ValueError
    if values["scene_theme"] not in ("none", "port", "base") or values["hud_color"] not in ("cyan", "amber", "mint"):
        raise ValueError
    values["hud_scale"] = int(values["hud_scale"])
    if not 65 <= values["hud_scale"] <= 150:
        raise ValueError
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
