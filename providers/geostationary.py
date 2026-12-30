"""地球静止卫星图像获取 — 基于 CIRA RAMMB-Slider

数据来源: https://rammb-slider.cira.colostate.edu
支持卫星: GOES-19/18, Himawari-9, GK2A, Meteosat-9/0deg
"""

import datetime
from email.utils import parsedate_to_datetime
from io import BytesIO
import json
import logging
import re
import time
from storage import staged_file
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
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
    "gk2a":         {"name": "GK2A (韩国)",          "size": 688, "region": "asia_pacific"},
    "meteosat-0deg": {"name": "Meteosat 0° (欧/非)", "size": 464, "region": "europe_africa"},
    "meteosat-9":   {"name": "Meteosat-9 (印度洋)",  "size": 464, "region": "indian_ocean"},
}

for _sat, _data in GEOSTATIONARY_SATELLITES.items():
    _data["agency"] = {"himawari": "JMA", "gk2a": "KMA"}.get(
        _sat, "NOAA" if _sat.startswith("goes") else "EUMETSAT")
    _data["region"] = {"americas": "美洲", "asia_pacific": "亚太",
                       "europe_africa": "欧洲 / 非洲", "indian_ocean": "印度洋"}[_data["region"]]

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


def _get_time_code(satellite: str, color: str) -> tuple[int, str]:
    """获取最新可用时间戳"""
    url = f"{RAMMB_BASE}/data/json/{satellite}/full_disk/{color}/latest_times.json"
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=15) as f:
        data = json.load(f)
    latest = max(int(t) for t in data["timestamps_int"])
    date = datetime.datetime.strptime(str(latest), "%Y%m%d%H%M%S").strftime("%Y/%m/%d")
    return latest, date


def observation_time(path) -> datetime.datetime:
    code = Path(path).stem.rsplit("_", 1)[-1]
    return datetime.datetime.strptime(code, "%Y%m%d%H%M%S").replace(
        tzinfo=datetime.timezone.utc).astimezone()


def observation_label(path):
    return observation_time(path).strftime("观测 %Y-%m-%d %H:%M (UTC%z)")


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
    return f"{RAMMB_BASE}/data/imagery/{date}/{satellite}---full_disk/{color}/{time_code}/0{scale}"


def _download_tile(url: str) -> Image.Image:
    """下载单个瓦片"""
    import requests
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    from io import BytesIO
    return Image.open(BytesIO(resp.content))


def _fetch_and_compose(satellite: str, color: str, scale: int,
                       time_code: int, force: bool = False) -> str | None:
    """下载指定时刻的瓦片并拼接为整盘影像，返回缓存路径。

    cache 路径 = SATELLITE_CACHE_DIR/complete/{satellite}_{color}_{scale}_{time_code}.jpg
    """
    base_url = _build_url(satellite, scale, color, time_code)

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

    def _fetch(row, col):
        url = f"{base_url}/{row:03d}_{col:03d}.png"
        for attempt in range(4):
            try:
                with _download_tile(url) as tile:
                    if tile.size != (tilesize, tilesize):
                        raise ValueError(f"瓦片尺寸异常 {tile.size}")
                    return tile.convert("RGB")
            except Exception:
                if attempt == 3:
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
                for other in pending:
                    other.cancel()
                logger.warning("缺少瓦片 %s,%s，放弃本帧: %s", row, col, exc)
                return None
    with staged_file(cache_path) as tmp:
        canvas.save(tmp, "JPEG", quality=94)
    logger.info(f"Saved: {cache_path} ({full_w}x{full_h})")
    return str(cache_path)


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
        asia = satellite in ("himawari", "gk2a")
        smart = route in ("asia-hd", "asia-fast") and asia
        if smart:
            allow_backup = True
            quicklook = route == "asia-fast"
        if not smart and route != "auto":
            item = source_catalog(target_size).get(route)
            if not item or (satellite, color) != (item["satellite"], item["color"]):
                return None
            code = _probe(item, target_size, datetime.datetime.now(datetime.timezone.utc))
            if item["provider"] == "JMA":
                return _jma_image(code, item["product"])
            if item["provider"] == "NOAA STAR":
                return _noaa_image(satellite, target_size, code, force)
            return _fetch_and_compose(satellite, color, scale, code, force=force)
        quicklook = quicklook and color == "natural_color" and (
            satellite == "himawari" or (satellite == "gk2a" and allow_backup))
        noaa = satellite in ("goes-18", "goes-19") and color == "geocolor"
        if not smart and not quicklook and not noaa and (satellite != "gk2a" or not allow_backup):
            latest, _ = _get_time_code(satellite, color)
            return _fetch_and_compose(satellite, color, scale, latest, force=force)

        sources = [satellite]
        if satellite == "gk2a":
            sources.append("himawari")
        elif smart:
            sources.append("gk2a")
        now = datetime.datetime.now(datetime.timezone.utc)
        ceiling = int(now.strftime("%Y%m%d%H%M%S"))
        candidates = []
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {sat: pool.submit(_get_time_code, sat, color) for sat in sources}
            if noaa:
                jobs["noaa"] = pool.submit(_noaa_latest, satellite, target_size)
            if quicklook:
                jobs["jma"] = pool.submit(_jma_latest, now, jma_product)
            for sat, job in jobs.items():
                try:
                    code = job.result()[0]
                    if 0 < code <= ceiling:
                        candidates.append((sat, code))
                except Exception as exc:
                    logger.warning("%s 时间列表不可用: %s", sat, exc)

        # Stable sorting preserves the selected satellite and HD on ties.
        for sat, code in sorted(candidates, key=lambda item: item[1], reverse=True):
            try:
                if sat == "noaa":
                    result = _noaa_image(satellite, target_size, code, force)
                elif sat == "jma":
                    result = _jma_image(code, jma_product)
                else:
                    result = _fetch_and_compose(sat, color, _calc_scale(sat, target_size),
                                                code, force=force)
                if result:
                    return result
            except Exception as exc:
                logger.warning("%s 影像下载失败: %s", sat, exc)
        return None
    except Exception as e:
        logger.error(f"fetch_satellite_image error: {e}")
        return None


JMA_PRODUCTS = {"trm": "日夜合成", "tre": "真彩增强", "b13": "红外 B13"}


def _jma_request(slot, method, product="trm"):
    if product not in JMA_PRODUCTS:
        raise ValueError("未知 JMA 产品")
    # JMA reuses the same HHMM filename every day. Check HEAD and GET separately.
    url = f"https://www.data.jma.go.jp/mscweb/data/himawari/img/fd_/fd__{product}_{slot:%H%M}.jpg"
    req = urllib.request.Request(url, method=method, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=5) as response:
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
