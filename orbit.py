"""CSS Tianhe SGP4 ground track. Coordinates are estimates, never GPS fixes."""
import datetime as dt
import math
import threading
import time
import requests
from sgp4.api import Satrec, jday
from config import APP_DIR
from storage import staged_file

CACHE = APP_DIR / "css-48274.tle"
_lock = threading.Lock()
_retry = 0
UTC = dt.timezone.utc


def _parse(text, now):
    lines = [line.strip() for line in text.splitlines() if line.startswith(("1 48274", "2 48274"))]
    if len(lines) != 2 or not lines[0].startswith("1 "):
        raise ValueError("缺少天和核心舱轨道数据")
    for line in lines:
        if len(line) != 69 or sum(int(c) if c.isdigit() else int(c == "-") for c in line[:68]) % 10 != int(line[68]):
            raise ValueError("轨道校验失败")
    sat = Satrec.twoline2rv(*lines)
    epoch = (sat.jdsatepoch + sat.jdsatepochF - 2440587.5) * 86400
    if not -86400 < now.timestamp() - epoch < 3 * 86400:
        raise ValueError("轨道数据过期")
    return sat, dt.datetime.fromtimestamp(epoch, UTC)


def elements(now):
    global _retry
    with _lock:
        cached = None
        try:
            cached = _parse(CACHE.read_text(encoding="ascii"), now)
            if 0 <= time.time() - CACHE.stat().st_mtime < 7200:
                return cached
        except (ValueError, OSError):
            pass
        if time.monotonic() >= _retry:
            _retry = time.monotonic() + 300
            try:
                r = requests.get("https://celestrak.org/NORAD/elements/gp.php",
                                 params={"CATNR": "48274", "FORMAT": "TLE"}, timeout=(4, 8))
                r.raise_for_status()
                data = _parse(r.text, now)
                with staged_file(CACHE) as tmp:
                    tmp.write_text(r.text, encoding="ascii")
                return data
            except (requests.RequestException, OSError, ValueError):
                pass
        if cached:
            return cached
        raise ValueError("未取得近期天宫轨道数据，稍后重试")


def position(sat, when):
    jd, fraction = jday(when.year, when.month, when.day, when.hour, when.minute,
                        when.second + when.microsecond / 1e6)
    err, (x, y, z), _ = sat.sgp4(jd, fraction)
    if err or not all(map(math.isfinite, (x, y, z))):
        raise ValueError("轨道推算失败")
    days = jd + fraction - 2451545
    t = days / 36525
    gmst = 280.46061837 + 360.98564736629 * days + .000387933 * t*t - t**3 / 38710000
    lon = (math.degrees(math.atan2(y, x)) - gmst + 180) % 360 - 180
    rho = math.hypot(x, y)
    lat = math.atan2(z, rho)
    for _ in range(5):
        n = 6378.137 / math.sqrt(1 - .00669438 * math.sin(lat)**2)
        lat = math.atan2(z + n * .00669438 * math.sin(lat), rho)
    return [round(math.degrees(lat), 4), round(lon, 4), round(rho / math.cos(lat) - n, 1)]


def track():
    now = dt.datetime.now(UTC)
    try:
        sat, epoch = elements(now)
        points = [position(sat, now + dt.timedelta(seconds=i*30)) for i in range(-90, 91)]
        return dict(ok=True, points=points, current=points[90],
                    time=now.astimezone().strftime("%H:%M:%S"),
                    epoch=epoch.astimezone().strftime("%m-%d %H:%M"))
    except (ValueError, OSError, ArithmeticError):
        return dict(ok=False, msg="天宫轨道不可用或超过 72 小时，暂不显示推算位置")


def cities(query):
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 60:
        return []
    try:
        r = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                         params={"name": query.strip(), "count": 8, "language": "zh"}, timeout=(4, 7))
        r.raise_for_status()
        return [dict(name=item["name"], region=" · ".join(filter(None, (
            item.get("admin1"), item.get("country")))), lat=item["latitude"], lon=item["longitude"])
            for item in r.json().get("results", [])]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return []
