"""地球静止卫星图像获取 — 基于 CIRA RAMMB-Slider

数据来源: https://rammb-slider.cira.colostate.edu
支持卫星: GOES-16/18, Himawari-8, GK2A, Meteosat-9/0deg
"""

import datetime
import json
import logging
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
    "goes-16":      {"name": "GOES-16 (美洲)",      "size": 678, "region": "americas"},
    "goes-18":      {"name": "GOES-18 (美洲西)",     "size": 678, "region": "americas"},
    "himawari":     {"name": "Himawari-8 (亚太)",   "size": 688, "region": "asia_pacific"},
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
) -> str | None:
    """获取地球静止卫星合成图像

    Args:
        satellite: 卫星标识 (goes-16/goes-18/himawari/gk2a/meteosat-0deg/meteosat-9)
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
        if satellite != "gk2a" or not allow_backup:
            latest, _ = _get_time_code(satellite, color)
            return _fetch_and_compose(satellite, color, scale, latest, force=force)

        def latest_code(sat):
            try:
                return _get_time_code(sat, color)[0]
            except Exception as exc:
                logger.warning("无法读取 %s 时间列表: %s", sat, exc)
                return None

        def download(sat, code):
            if code is None:
                return None
            try:
                return _fetch_and_compose(sat, color, _calc_scale(sat, target_size),
                                          code, force=force)
            except Exception as exc:
                logger.warning("%s 影像下载失败: %s", sat, exc)
                return None

        primary = latest_code("gk2a")
        cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
        if primary is None or primary <= int(cutoff.strftime("%Y%m%d%H%M%S")):
            backup = latest_code("himawari")
            if backup and (primary is None or backup > primary):
                result = download("himawari", backup)
                if result:
                    return result
        return download("gk2a", primary)
    except Exception as e:
        logger.error(f"fetch_satellite_image error: {e}")
        return None
