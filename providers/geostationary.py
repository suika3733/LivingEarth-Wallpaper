"""地球静止卫星图像获取 — 基于 CIRA RAMMB-Slider

数据来源: https://rammb-slider.cira.colostate.edu
支持卫星: GOES-19/18, Himawari-9, GK2A, Meteosat-9/0deg
"""

import datetime
import hashlib
import threading
from collections import OrderedDict
from .products import CATALOG
from email.utils import parsedate_to_datetime
from io import BytesIO
import json
import logging
import re
import time
from storage import staged_file
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED
from pathlib import Path

from PIL import Image

from config import IMAGE_CACHE_DIR

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 卫星元数据
# ---------------------------------------------------------------------------
GEOSTATIONARY_SATELLITES = {
    "goes-19":      {"name": "GOES-19 (美洲)",      "size": 678, "region": "americas"},
    "goes-18":      {"name": "GOES-18 (美洲西)",     "size": 678, "region": "americas"},
    "himawari":     {"name": "Himawari-9 (亚太)",   "size": 688, "region": "asia_pacific"},
    "gk2a":         {"name": "GEO-KOMPSAT-2A (GK2A)",          "size": 688, "region": "asia_pacific"},
    "meteosat-0deg": {"name": "Meteosat-10 (0°)", "size": 464, "region": "europe_africa"},
    "meteosat-9":   {"name": "Meteosat-9 (印度洋)",  "size": 464, "region": "indian_ocean"},
}

GEOSTATIONARY_SATELLITES["meteosat-12"] = dict(name="Meteosat-12 (0°)", size=696, region="europe_africa")
for _sat, _data in GEOSTATIONARY_SATELLITES.items():
    _data["agency"] = {"himawari": "JMA", "gk2a": "KMA"}.get(
        _sat, "NOAA" if _sat.startswith("goes") else "EUMETSAT")
    _data["region"] = {"americas": "美洲", "asia_pacific": "亚太",
                       "europe_africa": "欧洲 / 非洲", "indian_ocean": "印度洋"}[_data["region"]]

# JPSS is sector-based. Keep each projection in its own archive and cache.
for _key, _region, _size in [("jpss", "北半球", 1000), ("jpss-south", "南半球", 1000),
                             ("jpss-conus", "美国本土", 500), ("jpss-alaska", "阿拉斯加", 750)]:
    GEOSTATIONARY_SATELLITES[_key] = dict(name=f"JPSS · {_region}", size=_size,
                                          region="JPSS", agency="NOAA N20 / N21")

SATELLITE_SIZES = {k: v["size"] for k, v in GEOSTATIONARY_SATELLITES.items()}

COLOR_MODES = {
    "natural_color": "自然色",
    "geocolor":      "地球色 (含夜景)",
}

RAMMB_BASE = "https://rammb-slider.cira.colostate.edu"

# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------
SATELLITE_CACHE_DIR = IMAGE_CACHE_DIR / "satellite"


def product_id(sat, color):
    if sat.startswith("jpss"):
        if color == "geocolor":
            return "cira_geocolor"
        if color == "natural_color" and color not in CATALOG[sat][1]:
            return "eumetsat_natural_color"
    return color


def product_path(sat, product, separator="/"):
    sector, products = CATALOG[sat]
    key = product_id(sat, product)
    if key not in products:
        raise ValueError("此区域不支持该产品")
    return f"{sat.split('-')[0] if sat.startswith('jpss') else sat}{separator}{sector}/{key}"


SLIDER = "https://slider.cira.colostate.edu"
_tile_cache = OrderedDict()
_cache_lock = threading.Lock()
_cache_bytes = 0


def _index(host, path):
    url = f"{host}/data/json/{path}/latest_times.json"
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=10) as f:
        data = json.load(f)
    ceiling = int(datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S"))
    result = set()
    for stamp in data["timestamps_int"]:
        try:
            if not re.fullmatch("[0-9]{14}", str(stamp)) or int(stamp) > ceiling:
                continue
            datetime.datetime.strptime(str(stamp), "%Y%m%d%H%M%S")
            result.add(int(stamp))
        except ValueError:
            continue
    if not result:
        raise ValueError("时间列表为空或观测时间异常")
    return result


def _times(sat, product):
    path = product_path(sat, product)
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        first = pool.submit(_index, RAMMB_BASE, path)
        done, pending = wait([first], timeout=1.5)
        if done and not first.exception():
            cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=35)
            if max(first.result()) >= int(cutoff.strftime("%Y%m%d%H%M%S")):
                return first.result()
            # A stale CDN listing may lag a second copy of the same product.
            other = pool.submit(_index, SLIDER, path)
            done, _ = wait([other], timeout=3)
            if done and not other.exception():
                return first.result() | other.result()
            return first.result()
        second = pool.submit(_index, SLIDER, path)
        pending = {first, second}
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            valid = [job.result() for job in done if not job.exception()]
            if valid:
                return set.union(*valid)
        raise OSError("CIRA 两个入口均未返回有效时间列表")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _get_time_code(satellite: str, color: str) -> tuple[int, str]:
    latest = max(_times(satellite, color))
    date = datetime.datetime.strptime(str(latest), "%Y%m%d%H%M%S").strftime("%Y/%m/%d")
    return latest, date


def observation_time(path) -> datetime.datetime:
    code = Path(path).stem.rsplit("_", 1)[-1]
    return datetime.datetime.strptime(code, "%Y%m%d%H%M%S").replace(
        tzinfo=datetime.timezone.utc).astimezone()


def patch_info(path):
    match = re.search(r"_patch([0-9a-f]+)-(\d{14})_(\d{14})$", Path(path).stem)
    if not match:
        return None
    old = observation_time("frame_" + match[2] + ".jpg")
    return int(match[1], 16).bit_count(), old


def observation_label(path):
    label = observation_time(path).strftime("观测 %Y-%m-%d %H:%M (UTC%z)")
    patch = patch_info(path)
    if patch:
        label += f" · {patch[0]} 块沿用 {patch[1]:%H:%M}"
    return label


def _patch_missing(canvas, cache_path, missing, tilesize):
    # Read only original complete frames. A patched frame never seeds another timestamp.
    prefix, code = cache_path.stem.rsplit("_", 1)
    target = observation_time(cache_path)
    candidates = sorted(cache_path.parent.glob(prefix + "_??????????????.jpg"), reverse=True)
    for previous in candidates:
        try:
            age = target - observation_time(previous)
            if age < datetime.timedelta(0):
                continue
            if age > datetime.timedelta(minutes=30):
                break
            with Image.open(previous) as image:
                if image.size != canvas.size or image.format != "JPEG":
                    continue
                image.load()
                if previous == cache_path:
                    return str(previous)
                mask = 0
                for row, col in missing:
                    x, y = col * tilesize, row * tilesize
                    canvas.paste(image.crop((x, y, x + tilesize, y + tilesize)), (x, y))
                    mask |= 1 << (row * 4 + col)
        except (OSError, ValueError):
            continue
        old_code = previous.stem.rsplit("_", 1)[1]
        out = SATELLITE_CACHE_DIR / "partial" / f"{prefix}_patch{mask:x}-{old_code}_{code}.jpg"
        with staged_file(out) as tmp:
            canvas.save(tmp, "JPEG", quality=94)
        logger.info("临时拼图 %s，%d 块来自 %s", code, len(missing), old_code)
        return str(out)
    return None


def _calc_scale(satellite: str, target_size: int) -> int:
    """计算缩放级别 (0-4)"""
    base = SATELLITE_SIZES[satellite]
    ratio = target_size / base / 1.2
    scale = int(ratio).bit_length()  # log2 取整
    scale = max(0, min(scale, 4))
    if satellite.startswith("meteosat") and scale == 4:
        scale = 3  # Meteosat 最大 8 倍
    return scale


def _build_url(satellite: str, scale: int, color: str, time_code: int) -> str:
    """构建指定时刻的瓦片基础 URL"""
    date = datetime.datetime.strptime(str(time_code), "%Y%m%d%H%M%S").strftime("%Y/%m/%d")
    return f"{RAMMB_BASE}/data/imagery/{date}/{product_path(satellite, color, '---')}/{time_code}/0{scale}"


def _download_tile(url):
    # Only immutable, timestamped tile paths are shared across retries.
    import requests
    key = url.split("/data/imagery/", 1)[-1]
    with _cache_lock:
        data = _tile_cache.get(key)
    if data is None:
        resp = requests.get(url, timeout=(6, 10))
        resp.raise_for_status()
        data = resp.content
    tile = Image.open(BytesIO(data))
    tile.load()
    tile._source_bytes = data
    return tile


def _remember(url, tile):
    global _cache_bytes
    key = url.split("/data/imagery/", 1)[-1]
    with _cache_lock:
        if key in _tile_cache:
            _tile_cache.move_to_end(key)
            return
        data = getattr(tile, "_source_bytes", None)
        if not data:
            return
        _tile_cache[key] = data
        _cache_bytes += len(data)
        while _cache_bytes > 32 * 1024**2:
            _cache_bytes -= len(_tile_cache.popitem(last=False)[1])


def _fetch_and_compose(satellite: str, color: str, scale: int,
                       time_code: int, force: bool = False, layers=None, attempts=4, allow_patch=False) -> str | None:
    """下载指定时刻的瓦片并拼接为整盘影像，返回缓存路径。

    cache 路径 = SATELLITE_CACHE_DIR/complete/{satellite}_{color}_{scale}_{time_code}.jpg
    """
    stack = layers or [(color, 100)]
    urls = [(_build_url(satellite, scale, key, time_code), opacity) for key, opacity in stack]
    if layers:
        color = "layers-" + hashlib.sha256(repr(stack).encode()).hexdigest()[:16]

    SATELLITE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_key = f"{satellite}_{color}_{scale}_{time_code}"
    # 与旧版本允许缺块的缓存分开；历史归档仍能读取。
    cache_path = SATELLITE_CACHE_DIR / "complete" / f"{cache_key}.jpg"
    if not force and cache_path.is_file():
        try:
            with Image.open(cache_path) as cached:
                if cached.size == (SATELLITE_SIZES[satellite] * 2**scale,) * 2:
                    cached.verify()
                    return str(cache_path)
        except OSError:
            logger.warning("缓存损坏，重新下载 %s", cache_key)

    # 瓦片数量: 2^scale x 2^scale
    tiles_n = 2 ** scale
    tilesize = SATELLITE_SIZES[satellite]

    logger.info(f"Fetching {satellite} ({color}) t={time_code}, scale={scale}, "
                f"{tiles_n}x{tiles_n} tiles")

    full_w = full_h = tilesize * tiles_n
    canvas = Image.new("RGB", (full_w, full_h))

    # Only the live 4x4 geostationary grid has a fixed, compatible footprint.
    patchable = allow_patch and tiles_n == 4 and not satellite.startswith("jpss")
    missing = []
    cancelled = threading.Event()

    def _fetch(row, col):
        result = Image.new("RGB", (tilesize, tilesize))
        for base_url, opacity in urls:
            url = f"{base_url}/{row:03d}_{col:03d}.png"
            with _read(url) as rgba:
                mask = rgba.getchannel("A")
                if opacity != 100:
                    mask = mask.point(lambda x: round(x * opacity / 100))
                result.paste(rgba, (0, 0), mask)
        return result

    def _read(url):
        for attempt in range(attempts):
            if cancelled.is_set():
                raise OSError("已取消不完整帧")
            endpoint = url if attempt % 2 == 0 else url.replace(RAMMB_BASE, SLIDER, 1)
            try:
                with _download_tile(endpoint) as tile:
                    if tile.size != (tilesize, tilesize):
                        raise ValueError(f"瓦片尺寸异常 {tile.size}")
                    _remember(endpoint, tile)
                    return tile.convert("RGBA")
            except Exception as exc:
                if attempt + 1 == attempts or (attempt >= 1 and isinstance(exc, OSError)
                                     and getattr(exc, "response", None) is not None
                                     and exc.response.status_code == 404):
                    raise
                time.sleep(0.35 * 2**attempt)

    with ThreadPoolExecutor(max_workers=min(tiles_n**2, 12)) as pool:
        pending = {pool.submit(_fetch, r, c): (r, c)
                   for r in range(tiles_n) for c in range(tiles_n)}
        for future in as_completed(pending):
            row, col = pending.pop(future)
            try:
                with future.result() as tile:
                    canvas.paste(tile, (col * tilesize, row * tilesize))
            except Exception as exc:
                if patchable and len(missing) < 4:
                    missing.append((row, col))
                    continue
                cancelled.set()
                for other in pending:
                    other.cancel()
                logger.warning("缺少瓦片 %s,%s，放弃本帧: %s", row, col, exc)
                return None
    if missing:
        return _patch_missing(canvas, cache_path, missing, tilesize)
    if (layers or satellite.startswith("jpss")) and not canvas.getbbox():
        return None
    with staged_file(cache_path) as tmp:
        canvas.save(tmp, "JPEG", quality=94)
    logger.info(f"Saved: {cache_path} ({full_w}x{full_h})")
    return str(cache_path)


def layer_stack(sat, layers):
    if not isinstance(layers, list) or not 1 <= len(layers) <= 3:
        raise ValueError("请选择底图和最多两个叠加图层")
    active = []
    for i, layer in enumerate(layers):
        key, opacity = layer
        if key not in CATALOG[sat][1] or type(opacity) is not int or not 0 <= opacity <= 100:
            raise ValueError("无效产品或透明度")
        if not i and opacity != 100:
            raise ValueError("底图必须完全显示")
        if opacity:
            active.append((key, opacity))
    return active


def _composite(sat, layers, scale, force):
    active = layer_stack(sat, layers)
    with ThreadPoolExecutor(max_workers=3) as pool:
        slots = set.intersection(*pool.map(lambda pair: _times(sat, pair[0]), active))
    if not slots:
        raise ValueError("所选图层没有共同观测时刻，请更换图层")
    scale = min(scale, *(CATALOG[sat][1][k][2] for k, _ in active))
    return _fetch_and_compose(sat, active[0][0], scale, max(slots), force=force, layers=active, allow_patch=True)


def fetch_satellite_image(
    satellite: str = "himawari",
    color: str = "natural_color",
    target_size: int = 1080,
    force: bool = False,
    time_code: int | None = None,
    allow_backup: bool = False,
    quicklook: bool = False,
    jma_product: str = "trm",
    route: str = "auto",
    layers=None,
) -> str | None:
    """获取地球静止卫星合成图像

    Args:
        satellite: 卫星标识 (goes-19/goes-18/himawari/gk2a/meteosat-0deg/meteosat-9)
        color: 颜色模式 (natural_color / geocolor)
        target_size: 目标尺寸（像素），自动计算缩放级别
        force: 强制重新下载，忽略缓存
        allow_backup: GK2A 停更时临时使用更新的向日葵影像，不影响历史补帧
        time_code: 指定时刻 (YYYYMMDDHHMMSS)；缺省 = 最新可用时刻

    Returns:
        图像文件路径，失败返回 None
    """
    if satellite not in SATELLITE_SIZES:
        logger.error(f"Unknown satellite: {satellite}")
        return None

    if color not in COLOR_MODES:
        logger.error(f"Unknown color mode: {color}")
        return None

    try:
        scale = _calc_scale(satellite, target_size)
        if time_code is not None:
            return _fetch_and_compose(satellite, color, scale, time_code, force=force)
        if layers:
            return _composite(satellite, layers, scale, force)
        asia = satellite in ("himawari", "gk2a")
        smart = route in ("asia-hd", "asia-fast", "asia-balanced") and asia
        if smart:
            allow_backup = True
            quicklook = route in ("asia-fast", "asia-balanced")
        if not smart and route != "auto":
            item = source_catalog(target_size).get(route)
            if not item or (satellite, color) != (item["satellite"], item["color"]):
                return None
            code = _probe(item, target_size, datetime.datetime.now(datetime.timezone.utc))
            if item["provider"] == "JMA":
                return _jma_image(code, item["product"])
            if item["provider"] == "NOAA STAR":
                return _noaa_image(satellite, target_size, code, force)
            return _fetch_and_compose(satellite, color, scale, code, force=force, allow_patch=True)
        quicklook = quicklook and color == "natural_color" and (
            satellite == "himawari" or (satellite == "gk2a" and allow_backup))
        noaa = satellite in ("goes-18", "goes-19") and color == "geocolor"
        if not smart and not quicklook and not noaa and (satellite != "gk2a" or not allow_backup):
            latest, _ = _get_time_code(satellite, color)
            return _fetch_and_compose(satellite, color, scale, latest, force=force, allow_patch=True)

        sources = [satellite]
        if satellite == "gk2a":
            sources.append("himawari")
        elif smart:
            sources.append("gk2a")
        now = datetime.datetime.now(datetime.timezone.utc)
        ceiling = int(now.strftime("%Y%m%d%H%M%S"))
        candidates = []
        pool = ThreadPoolExecutor(max_workers=3)
        try:
            jobs = {sat: pool.submit(_get_time_code, sat, color) for sat in sources}
            if noaa:
                jobs["noaa"] = pool.submit(_noaa_latest, satellite, target_size)
            if quicklook:
                jobs["jma"] = pool.submit(_jma_latest, now, jma_product)
            done, pending = wait(jobs.values(), timeout=10)
            if not any(not f.exception() for f in done):
                wait(pending, timeout=9)
            for sat, job in jobs.items():
                if not job.done():
                    logger.warning("跳过本轮慢源 %s", sat)
                    continue
                try:
                    code = job.result()[0]
                    if 0 < code <= ceiling:
                        candidates.append((sat, code))
                except Exception as exc:
                    logger.warning("%s 时间列表不可用: %s", sat, exc)

        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        # Sort by real timestamps. Within the balance window prefer current HD,
        # then JMA, then older candidates if a download fails.
        candidates.sort(key=lambda item: item[1], reverse=True)
        if route == "asia-balanced" and len(candidates) > 1 and candidates[0][0] == "jma":
            quick, hd = [datetime.datetime.strptime(str(code), "%Y%m%d%H%M%S").replace(
                tzinfo=datetime.timezone.utc) for _, code in candidates[:2]]
            if (now - hd).total_seconds() < 2400 and (quick - hd).total_seconds() < 1200:
                candidates[0], candidates[1] = candidates[1], candidates[0]
        for sat, code in candidates:
            try:
                if sat == "noaa":
                    result = _noaa_image(satellite, target_size, code, force)
                elif sat == "jma":
                    result = _jma_image(code, jma_product)
                else:
                    level = _calc_scale(sat, target_size)
                    result = _fetch_and_compose(sat, color, level, code, force=force, attempts=2 if smart else 4, allow_patch=True)
                    if not result and smart and level >= 2:
                        # Same satellite, same observation, 4 tiles instead of 16.
                        result = _fetch_and_compose(sat, color, level - 1, code, force=force, attempts=2)
                if result:
                    return result
            except Exception as exc:
                logger.warning("%s 影像下载失败: %s", sat, exc)
        return None
    except Exception as e:
        if layers and isinstance(e, ValueError):
            raise
        logger.error(f"fetch_satellite_image error: {e}")
        return None


JMA_PRODUCTS = {"trm": "日夜合成", "tre": "真彩增强", "b13": "红外 B13"}


def _jma_request(slot, method, product="trm"):
    if product not in JMA_PRODUCTS:
        raise ValueError("未知 JMA 产品")
    # JMA reuses the same HHMM filename every day. Check HEAD and GET separately.
    url = f"https://www.data.jma.go.jp/mscweb/data/himawari/img/fd_/fd__{product}_{slot:%H%M}.jpg"
    req = urllib.request.Request(url, method=method, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=9) as response:
        modified = parsedate_to_datetime(response.headers["Last-Modified"])
        if not 0 <= (modified - slot).total_seconds() < 3600:
            raise ValueError("JMA 时次不匹配")
        if method == "GET":
            return response.read(2000000)


def _jma_latest(now, product="trm"):
    slot = now.replace(minute=now.minute // 10 * 10, second=0, microsecond=0)
    for age in (10, 20, 30):
        candidate = slot - datetime.timedelta(minutes=age)
        try:
            _jma_request(candidate, "HEAD", product)
            return int(candidate.strftime("%Y%m%d%H%M%S")), None
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        except (ValueError, KeyError, TypeError):
            continue
    raise ValueError("无近期 JMA 快报")


def _jma_image(code, product="trm"):
    if product not in JMA_PRODUCTS:
        raise ValueError("未知 JMA 产品")
    path = SATELLITE_CACHE_DIR / "complete" / f"himawari_jma_{product}_0_{code}.jpg"
    if path.exists():
        try:
            with Image.open(path) as image:
                if image.size == (601, 601):
                    image.load()
                    return str(path)
        except OSError:
            pass
    slot = datetime.datetime.strptime(str(code), "%Y%m%d%H%M%S").replace(
        tzinfo=datetime.timezone.utc)
    data = _jma_request(slot, "GET", product)
    with Image.open(BytesIO(data)) as image:
        if image.format != "JPEG" or image.size != (601, 601):
            raise ValueError("无效的 JMA 快报")
        image.load()
    path.parent.mkdir(parents=True, exist_ok=True)
    with staged_file(path) as tmp:
        Path(tmp).write_bytes(data)
    return str(path)


def reduced_frame(path, options):
    if options.get("route") not in ("asia-hd", "asia-fast", "asia-balanced"):
        return False
    match = re.fullmatch(r"(gk2a|himawari)_(natural_color|geocolor)_(\d+)_[0-9]{14}", Path(path).stem)
    return bool(match and int(match[3]) < _calc_scale(match[1], options["target_size"]))


def satellite_frame_info(path, requested):
    filename = Path(path).name
    sat = filename.split("_", 1)[0]
    if sat not in GEOSTATIONARY_SATELLITES:
        sat = requested
    name = GEOSTATIONARY_SATELLITES[sat]["name"]
    provider = "CIRA"
    if sat != requested:
        name = "Himawari (GK2A 备用)" if sat == "himawari" else "GK2A (向日葵备用)"
    if filename.startswith("himawari_jma_"):
        product = filename.split("_")[2]
        name = f"JMA Himawari · {JMA_PRODUCTS.get(product, '快报')} 601px"
        provider = "JMA"
    elif "_noaa_" in filename:
        name += " · NOAA STAR"
        provider = "NOAA STAR"
    return sat, name, provider


def _noaa_base(satellite):
    number = {"goes-18": "18", "goes-19": "19"}[satellite]
    return f"https://cdn.star.nesdis.noaa.gov/GOES{number}/ABI/FD/GEOCOLOR/"


def _noaa_suffix(satellite, target):
    width = 678 if target <= 678 else 1808 if target <= 1808 else 5424
    return f"_{satellite.upper().replace('-', '')}-ABI-FD-GEOCOLOR-{width}x{width}.jpg", width


def _noaa_latest(satellite, target):
    suffix, _ = _noaa_suffix(satellite, target)
    req = urllib.request.Request(_noaa_base(satellite), headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=8) as response:
        listing = response.read(4000000).decode("ascii", "ignore")
    # NOAA uses UTC year + day-of-year + HHMM, not a calendar date.
    times = re.findall(r'href="([0-9]{11})' + re.escape(suffix) + '"', listing)
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    for stamp in sorted(set(times), reverse=True):
        try:
            slot = datetime.datetime.strptime(stamp, "%Y%j%H%M")
        except ValueError:
            continue
        if slot <= now and slot.strftime("%Y%j%H%M") == stamp:
            return int(slot.strftime("%Y%m%d%H%M%S")), None
    raise ValueError("NOAA 未提供该尺寸的有效观测")


def _noaa_image(satellite, target, code, force):
    suffix, width = _noaa_suffix(satellite, target)
    slot = datetime.datetime.strptime(str(code), "%Y%m%d%H%M%S")
    url = _noaa_base(satellite) + slot.strftime("%Y%j%H%M") + suffix
    path = SATELLITE_CACHE_DIR / "complete" / f"{satellite}_noaa_geocolor_{width}_{code}.jpg"
    if not force and path.is_file():
        try:
            with Image.open(path) as image:
                if image.size == (width, width):
                    image.load()
                    return str(path)
        except OSError:
            pass
    with urllib.request.urlopen(url, timeout=25) as response:
        data = response.read(32000000)
    with Image.open(BytesIO(data)) as image:
        if image.format != "JPEG" or image.size != (width, width):
            raise ValueError("NOAA 返回的整图尺寸或格式异常")
        image.load()
    with staged_file(path) as tmp:
        tmp.write_bytes(data)
    return str(path)

def source_catalog(size):
    rows = {}

    def add(key, provider, sat, color, product, label, pixels):
        rows[key] = dict(id=key, provider=provider, satellite=sat, color=color,
                         product=product, label=label, pixels=pixels,
                         name=GEOSTATIONARY_SATELLITES[sat]["name"].split(" (")[0],
                         region=GEOSTATIONARY_SATELLITES[sat]["region"])

    for sat, base in SATELLITE_SIZES.items():
        for color, label in COLOR_MODES.items():
            add(f"cira:{sat}:{color}", "CIRA", sat, color, color, label,
                base * 2 ** _calc_scale(sat, size))
        if sat in ("goes-18", "goes-19"):
            add(f"noaa:{sat}", "NOAA STAR", sat, "geocolor", "geocolor",
                "地球色 (含夜景)", _noaa_suffix(sat, size)[1])
    for product, label in JMA_PRODUCTS.items():
        add(f"jma:{product}", "JMA", "himawari", "natural_color", product, label, 601)
    return rows


def _probe(row, size, now):
    if row["provider"] == "JMA":
        code = _jma_latest(now, row["product"])[0]
    elif row["provider"] == "NOAA STAR":
        code = _noaa_latest(row["satellite"], size)[0]
    else:
        code = _get_time_code(row["satellite"], row["color"])[0]
    dt = datetime.datetime.strptime(str(code), "%Y%m%d%H%M%S").replace(tzinfo=datetime.timezone.utc)
    if dt > now:
        raise ValueError("观测时间异常")
    return code


def inspect_sources(size):
    now = datetime.datetime.now(datetime.timezone.utc)
    rows = list(source_catalog(size).values())

    def check(row):
        start = time.monotonic()
        try:
            code = _probe(row, size, now)
            dt = datetime.datetime.strptime(str(code), "%Y%m%d%H%M%S").replace(tzinfo=datetime.timezone.utc)
            row.update(observed=dt.astimezone().strftime("%m-%d %H:%M"), epoch=int(dt.timestamp()))
        except Exception as exc:
            row.update(epoch=None, error="超时" if isinstance(exc, TimeoutError) else "查询失败")
            logger.warning("数据源检测 %s: %s", row["id"], exc)
        row["ms"] = round((time.monotonic() - start) * 1000)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(check, rows))
    rows.sort(key=lambda row: -(row["epoch"] or 0))
    return rows
