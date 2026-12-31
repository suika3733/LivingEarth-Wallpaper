"""RealEarth 后端业务逻辑 — 与 UI 框架完全解耦

供 Web 前端 (pywebview) 通过 Api 桥接类调用。
所有方法返回可被 JSON 序列化的 dict / list / str / bool / None。
图片以 data:image/jpeg;base64,... 形式返回, 避免本地文件路径依赖。
自动刷新倒计时通过 window.evaluate_js 反向推送前端。
"""
import base64
import io
import json
import logging
import os
import threading
import orbit
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

from config import (
    APP_VERSION, watermark_settings, load_config, update_config, load_metadata, save_metadata,
    IMAGE_CACHE_DIR, TIMELAPSE_DIR, EXPORT_DIR, DEFAULT_API_KEY, ALL_CATEGORY,
)
from nasa_api import fetch_apod_range, download_image, ApodImage
from categorizer import categorize_image, get_category_name, get_all_category_keys
from wallpaper import apply_wallpaper, layout_settings, _get_screen_size
from scheduler import RefreshLoop, check_and_update
from providers.geostationary import patch_info, reduced_frame, source_catalog, inspect_sources, layer_stack, CATALOG, product_id
from providers.geostationary import observation_label, observation_time, _calc_scale, satellite_frame_info, JMA_PRODUCTS
from startup import set_startup
from providers import GEOSTATIONARY_SATELLITES, SDO_BANDS, fetch_satellite_image, fetch_sdo_image
from archive import (
    archive_frame, set_archive_sat, list_days as tl_list_days,
    list_frames as tl_list_frames, delete_days as tl_delete_days,
    storage_stats as tl_storage_stats, get_archive_sats,
)
from tasks import TaskManager
from backfill import backfill as backfill_fn
from export import export_timelapse as export_fn
from timelapse_player import TimelapsePlayer

logger = logging.getLogger(__name__)


# 数据源强调色 (供前端动态注入, 规范 2.1.5)
ACCENTS = {
    "apod":      {"primary": "#7C5CFC", "light": "#9D7FFF", "glow": "rgba(124,92,252,0.25)"},
    "satellite": {"primary": "#00B4D8", "light": "#33C9E8", "glow": "rgba(0,180,216,0.25)"},
    "sdo":       {"primary": "#FF8C00", "light": "#FFAA33", "glow": "rgba(255,140,0,0.25)"},
    "fy4":       {"primary": "#E8453C", "light": "#FF6B60", "glow": "rgba(232,69,60,0.25)"},
    "timelapse": {"primary": "#22C55E", "light": "#4ADE80", "glow": "rgba(34,197,94,0.25)"},
}


import mission


class RealEarthBackend:
    def __init__(self):
        self._lock = threading.RLock()
        self.config = load_config()
        self._clock = RefreshLoop(self._refresh, self._countdown)
        self._requests = {"sat": 0, "sdo": 0}
        self._frames = {}
        self._desktop_revision = 0
        self._last_sat = None
        self.metadata = load_metadata()
        self.images_by_cat = {}
        self.current_cat = ALL_CATEGORY
        self.current_idx = 0
        self.current_image = None

        self.current_source = "apod"

        # 卫星
        self.satellite_id = self.config.get("satellite_id", "himawari")
        self.satellite_color = self.config.get("satellite_color", "natural_color")
        if self.satellite_color == "enhanced_color":
            # 旧版前端选项值与数据源产品名不一致，迁移为 geocolor
            self.satellite_color = "geocolor"
            self.config["satellite_color"] = "geocolor"
        self.satellite_size = self.config.get("satellite_size", 1080)
        self.sat_image_path = None
        self.satellite_route = self.config.get("satellite_route", "auto")
        if self.satellite_route not in (*source_catalog(self.satellite_size), "asia-fast", "asia-hd", "asia-balanced"):
            self.satellite_route = "auto"
        self.satellite_layers = self.config.get("satellite_layers") or []
        if self.satellite_layers:
            try:
                layer_stack(self.satellite_id, self.satellite_layers)
            except (TypeError, KeyError, ValueError):
                self.satellite_layers = []
        self._probe_lock = threading.Lock()

        # SDO
        self.sdo_band = self.config.get("sdo_band", "0304")
        self.sdo_image_path = None

        # 自动刷新
        self.sat_auto_refresh = bool(self.config.get("satellite_auto_refresh", False))
        self.sdo_auto_refresh = bool(self.config.get("sdo_auto_refresh", False))
        self._window = None  # 由 Api 在窗口创建后赋值；下划线前缀避免 pywebview 递归暴露

        # 时间流逝：动态壁纸播放器单例（None = 未运行）
        self._tl_player = None
        if self.config.get("timelapse_live_sat"):
            self._save(timelapse_live_sat=None, timelapse_live_date=None)

        self.rebuild_category_data()

    # ------------------------------------------------------------------
    # 图片辅助
    # ------------------------------------------------------------------
    def _save(self, **changes):
        with self._lock:
            self.config = update_config(**changes)

    def _pin(self, source, options, **extra):
        self._desktop_revision += 1
        self._save(wallpaper_source=source, wallpaper_options=options, **extra)

    def _image_to_b64(self, path, max_edge=1200):
        try:
            with Image.open(path) as original:
                original.thumbnail((max_edge, max_edge), Image.LANCZOS)
                img = original.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception as e:
            logger.error(f"image to b64 failed: {e}")
            return None

    def _apod_cache_path(self, img):
        cache_path = IMAGE_CACHE_DIR / f"{img.date}.jpg"
        if not cache_path.exists() and getattr(img, "hdurl", None):
            cache_path = IMAGE_CACHE_DIR / f"{img.date}_hd.jpg"
        return cache_path

    def _eval_js(self, expr):
        if not self._window:
            return
        try:
            self._window.evaluate_js(expr)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 分类 / APOD
    # ------------------------------------------------------------------
    def rebuild_category_data(self):
        self.images_by_cat = {key: [] for key in get_all_category_keys()}
        images = self.metadata.get("images", {})
        for _date_str, data in images.items():
            try:
                img = ApodImage.from_dict(data)
            except Exception:
                continue
            cat = categorize_image(img)
            self.images_by_cat.setdefault(cat, []).append(img)
            self.images_by_cat[ALL_CATEGORY].append(img)
        for key in self.images_by_cat:
            self.images_by_cat[key].sort(key=lambda x: x.date, reverse=True)

    def get_categories(self):
        keys = get_all_category_keys()
        return [
            {
                "key": key,
                "name": get_category_name(key),
                "count": len(self.images_by_cat.get(key, [])),
                "selected": key == self.current_cat,
            }
            for key in keys
        ]

    def set_source(self, source):
        if source not in ("apod", "satellite", "sdo", "timelapse"):
            source = "apod"
        self.current_source = source
        return {"source": source, "status": self._status_text(source)}

    def select_category(self, key):
        if key not in self.images_by_cat:
            return self.get_current_apod()
        self.current_cat = key
        self.current_idx = 0
        return self.get_current_apod()

    def prev_image(self):
        if self.current_idx > 0:
            self.current_idx -= 1
        return self.get_current_apod()

    def next_image(self):
        images = self.images_by_cat.get(self.current_cat, [])
        if self.current_idx < len(images) - 1:
            self.current_idx += 1
        return self.get_current_apod()

    def get_current_apod(self):
        images = self.images_by_cat.get(self.current_cat, [])
        total = len(images)
        if total == 0:
            return {
                "title": "", "date": "", "info": "", "image": None,
                "idx": 0, "total": 0, "has_image": False, "placeholder": True,
            }
        self.current_idx = max(0, min(self.current_idx, total - 1))
        img = images[self.current_idx]
        self.current_image = img
        cache = self._apod_cache_path(img)
        image_b64 = None
        if cache.exists():
            image_b64 = self._image_to_b64(str(cache))
        else:
            try:
                p = download_image(img, hd=self.config.get("hd", True))
                if p:
                    image_b64 = self._image_to_b64(p)
            except Exception as e:
                logger.error(f"apod download failed: {e}")
        info = f"{img.date}    {img.title}"
        if getattr(img, "copyright", None):
            info += f"    © {img.copyright}"
        return {
            "title": img.title, "date": img.date, "info": info,
            "image": image_b64, "idx": self.current_idx + 1, "total": total,
            "has_image": image_b64 is not None, "placeholder": False,
        }

    def set_apod_wallpaper(self):
        if not self.current_image:
            return {"ok": False, "msg": "请先选择一张图片"}
        cache = self._apod_cache_path(self.current_image)
        if not cache.exists():
            try:
                p = download_image(self.current_image, hd=self.config.get("hd", True))
                if p:
                    cache = Path(p)
            except Exception as e:
                logger.error(e)
        if not cache.exists():
            return {"ok": False, "msg": "图片尚未下载完成"}
        ok = self._apply_apod(self.current_image, cache)
        return {"ok": ok, "msg": "壁纸已更换" if ok else "壁纸设置失败"}

    def _apply_apod(self, image, path, revision=None):
        with self._lock:
            if revision is not None and not self._can_sync("apod", revision):
                return False
            if not apply_wallpaper(path, image.date.replace("-", ""), self.config,
                                   left_text="来源: NASA 每日天文图片 (APOD)",
                                   right_text=f"发布: {image.date} | {image.title}",
                                   output_key=f"apod_{image.date}"):
                return False
            self._pin("apod", {}, last_update=datetime.now().isoformat())
            return True

    def fetch_apod(self, days):
        try:
            end = datetime.now()
            start = end - timedelta(days=days)
            images = fetch_apod_range(
                start_date=start.strftime("%Y-%m-%d"),
                end_date=end.strftime("%Y-%m-%d"),
                api_key=self.config.get("api_key"),
            )
            meta = load_metadata()
            for img in images:
                meta["images"][img.date] = img.to_dict()
            save_metadata(meta)
            self.metadata = meta
            self.rebuild_category_data()
            return {
                "ok": True, "count": len(images),
                "apod": self.get_current_apod(),
                "categories": self.get_categories(),
            }
        except Exception as e:
            logger.error(f"fetch apod error: {e}")
            return {"ok": False, "msg": f"获取失败: {e}"}

    def update_now(self):
        try:
            result = check_and_update(apply=self._apply_apod)
            self.metadata = load_metadata()
            self.rebuild_category_data()
            return {
                "ok": True, "updated": result,
                "apod": self.get_current_apod(),
                "categories": self.get_categories(),
            }
        except Exception as e:
            logger.error(f"update error: {e}")
            return {"ok": False, "msg": f"更新失败: {e}"}

    # ------------------------------------------------------------------
    # 卫星影像
    # ------------------------------------------------------------------
    def get_satellites(self):
        sats = []
        for sid, info in GEOSTATIONARY_SATELLITES.items():
            sats.append({
                "id": sid,
                "name": info.get("name", sid),
                "color": info.get("color", "#00B4D8"),
                "agency": info.get("agency", ""),
                "region": info.get("region", "-"),
                "selected": sid == self.satellite_id,
            })
        return sats

    def set_layers(self, satellite, layers):
        with self._lock:
            if satellite != self.satellite_id:
                raise ValueError("请重新选择卫星")
            if layers:
                layer_stack(satellite, layers)
            self._select("sat", satellite_layers=layers or [], satellite_route="auto")
            return self.get_sat_info()

    def _select(self, source, **changes):
        with self._lock:
            if source == "sat" and "satellite_route" in changes:
                changes.setdefault("satellite_layers", [])
            self._save(**changes)
            for key, value in changes.items():
                setattr(self, key, value)
            self._requests[source] += 1
            self._frames.pop(source, None)
            if source == "sat":
                self.sat_image_path = None
            else:
                self.sdo_image_path = None

    def source_status(self):
        if not self._probe_lock.acquire(blocking=False):
            return {"busy": True}
        try:
            size = self.satellite_size
            return {"rows": inspect_sources(size), "size": size,
                    "checked": datetime.now().strftime("%H:%M:%S")}
        finally:
            self._probe_lock.release()

    def select_source(self, route):
        if route == "auto":
            self._select("sat", satellite_route="auto")
        elif route in ("asia-fast", "asia-hd", "asia-balanced"):
            sat = self.satellite_id if self.satellite_id in ("himawari", "gk2a") else "himawari"
            color = "natural_color" if route in ("asia-fast", "asia-balanced") else self.satellite_color
            self._select("sat", satellite_route=route, satellite_id=sat, satellite_color=color)
        else:
            item = source_catalog(self.satellite_size).get(route)
            if not item:
                raise ValueError("未知来源")
            self._select("sat", satellite_route=route, satellite_id=item["satellite"],
                         satellite_color=item["color"])
        return self.get_sat_info()

    def set_satellite(self, sat_id):
        if sat_id in GEOSTATIONARY_SATELLITES and sat_id != self.satellite_id:
            self._select("sat", satellite_id=sat_id, satellite_route="auto",
                         satellite_color="geocolor" if sat_id.startswith("jpss") else self.satellite_color)
        return self.get_sat_info()

    def set_sat_color(self, color):
        if color in ("natural_color", "geocolor") and (color != self.satellite_color or self.satellite_layers):
            self._select("sat", satellite_color=color, satellite_route="auto")
        return self.get_sat_info()

    def set_sat_size(self, size):
        if str(size) in ("540", "1080", "2200") and int(size) != self.satellite_size:
            self._select("sat", satellite_size=int(size))
        return self.get_sat_info()

    def get_sat_info(self):
        info = GEOSTATIONARY_SATELLITES.get(self.satellite_id, {})
        row = source_catalog(self.satellite_size).get(self.satellite_route)
        products = CATALOG[self.satellite_id][1]
        scale = _calc_scale(self.satellite_id, self.satellite_size)
        layers = self.satellite_layers
        if layers:
            scale = min(scale, *(products[k][2] for k, v in layers if v))
        return {
            "products": products, "layers": layers,
            "base_product": product_id(self.satellite_id, self.satellite_color),
            "cadence": "按轨道过境" if self.satellite_id.startswith("jpss") else (
                "随产品变化" if layers else "约 15 分钟" if self.satellite_id in ("meteosat-9","meteosat-0deg") else "约 10 分钟"),
            "id": self.satellite_id,
            "route": self.satellite_route,
            "catalog": list(source_catalog(self.satellite_size).values()),
            "provider": "自定义图层" if layers else row["provider"] if row else {
                "asia-balanced": "亚太均衡", "asia-hd": "亚太高清", "asia-fast": "亚太实时"}.get(self.satellite_route, "自动择新"),
            "name": info.get("name", self.satellite_id),
            "agency": info.get("agency", ""),
            "region": info.get("region", "-"),
            "color": self.satellite_color,
            "size": self.satellite_size,
            "pixels": row["pixels"] if row else info["size"] * 2**scale,
            "color_label": products[layers[0][0]][0] if layers else row["label"] if row else "自然色" if self.satellite_color == "natural_color" else "地球色",
        }

    def fetch_satellite(self):
        return self._fetch("sat")

    def set_sat_wallpaper(self):
        return self._apply("sat")

    def get_sdo_bands(self):
        bands = []
        for key, info in SDO_BANDS.items():
            bands.append({
                "key": key,
                "name": info.get("name", key),
                "wavelength": info.get("wavelength", ""),
                "selected": key == self.sdo_band,
            })
        return bands

    def set_sdo_band(self, band):
        if band in SDO_BANDS and band != self.sdo_band:
            self._select("sdo", sdo_band=band)
        return self.get_sdo_band_info()

    def get_sdo_band_info(self):
        info = SDO_BANDS.get(self.sdo_band, {})
        return {
            "key": self.sdo_band,
            "name": info.get("name", self.sdo_band),
            "wavelength": info.get("wavelength", ""),
        }

    def fetch_sdo(self):
        return self._fetch("sdo")

    def set_sdo_wallpaper(self):
        return self._apply("sdo")

    def _options(self, source):
        if source == "sat":
            return dict(satellite=self.satellite_id, color=self.satellite_color,
                        target_size=self.satellite_size,
                        **({"layers": self.satellite_layers} if self.satellite_layers else {}),
                        **({"route": self.satellite_route} if self.satellite_route != "auto" else {}))
        return dict(band=self.sdo_band, target_size=self.config.get("sdo_size", 2048))

    def _download(self, source, options, force=False):
        if source == "sat":
            path = fetch_satellite_image(**options, jma_product=self.config.get("jma_product", "trm"),
                                         quicklook=self.config.get("jma_quicklook", False),
                                         allow_backup=self.config.get("gk2a_backup", True))
            if not path:
                return None
            sat, name, provider = satellite_frame_info(path, options["satellite"])
            stamp = observation_label(path)
            observed = observation_time(path)
            now = datetime.now().astimezone()
            delay = max(0, int((now - observed).total_seconds() / 60))
            meta = f"{provider} · {stamp} · 检查 {now:%H:%M} · {delay} 分钟前观测"
            if reduced_frame(path, options):
                with Image.open(path) as im:
                    meta += f" · 临时 {im.width}px"
            elif options.get("layers"):
                labels = CATALOG[sat][1]
                name += " · " + labels[options["layers"][0][0]][0]
            elif provider != "JMA" and not patch_info(path):
                archive_frame(sat, path)
            key = f"sat_{sat}"
        else:
            path = fetch_sdo_image(**options, force=force)
            if not path:
                return None
            band = options["band"]
            name = "NASA SDO · " + SDO_BANDS[band]["name"]
            stamp = datetime.fromtimestamp(Path(path).stat().st_mtime).strftime("获取 %Y-%m-%d %H:%M")
            meta, key = stamp, f"sdo_{band}"
        return dict(path=path, title=name, meta=meta, stamp=stamp, key=key, options=options)

    def _fetch(self, source, auto=False):
        with self._lock:
            self._requests[source] += 1
            request = self._requests[source]
            options = self._options(source)
        try:
            frame = self._download(source, options, force=not auto)
            if not frame:
                return {"ok": False, "msg": "影像未更新，已保留原图，请稍后重试"}
            preview = self._image_to_b64(frame["path"])
            if not preview:
                return {"ok": False, "msg": "无法读取影像"}
            with self._lock:
                if request != self._requests[source]:
                    return {"ok": False, "msg": "已忽略过期请求"}
                previous = self._frames.get(source)
                if (auto and source == "sat" and previous and previous["options"] == options
                        and observation_time(frame["path"]) < observation_time(previous["path"])):
                    return {"ok": False, "msg": "数据源返回旧图，已保留较新观测"}
                same = source == "sat" and previous and previous["path"] == frame["path"]
                self._frames[source] = frame
                if source == "sat":
                    self.sat_image_path = frame["path"]
                else:
                    self.sdo_image_path = frame["path"]
            patched = source == "sat" and bool(patch_info(frame["path"]))
            return dict(ok=True, unchanged=bool(same), patched=patched, image=preview, title=frame["title"], meta=frame["meta"],
                        status=("临时补图，等待更新 · " if patched else "暂无新观测 · " if same else "已更新 · ") + frame["title"])
        except ValueError as exc:
            if options.get("layers"):
                return {"ok": False, "msg": str(exc)}
            return {"ok": False, "msg": "数据格式异常，已保留原图"}
        except Exception:
            logger.exception("获取失败 %s", source)
            return {"ok": False, "msg": "获取失败，已保留原图"}

    def _can_sync(self, source, revision):
        return (revision == self._desktop_revision and not self._clock.stopped.is_set()
                and self.config.get("wallpaper_source") == source
                and self.config.get("auto_update") and not self.config.get("timelapse_live_sat")
                and (source != "sat" or self.sat_auto_refresh)
                and (source != "sdo" or self.sdo_auto_refresh))

    def _apply(self, source, frame=None, revision=None):
        weather_cfg = self.get_settings() if source == "sat" else {}
        weather = mission.weather(weather_cfg) if weather_cfg.get("weather_enabled") else {}
        track = orbit.track() if source == "sat" and self.config.get("tiangong") else {}
        with self._lock:
            if revision is not None and not self._can_sync(source, revision):
                return {"ok": False, "msg": "已跳过自动更新"}
            if frame is None:
                frame = self._frames.get(source)
                if not frame or frame["options"] != self._options(source):
                    return {"ok": False, "msg": "请先获取当前选项的影像"}
            if not Path(frame["path"]).exists():
                return {"ok": False, "msg": "请重新获取影像"}
            if source == "sat":
                observed = observation_time(frame["path"])
                if revision is not None and self._last_sat:
                    options, last, old_path, settings = self._last_sat
                    if options == frame["options"] and settings == self.get_settings():
                        if observed < last or (observed == last and old_path == frame["path"] and not track.get("ok") and not weather.get("ok")):
                            return {"ok": True, "msg": f"暂无更新，保留 {last:%H:%M} 观测的影像"}
            if not apply_wallpaper(frame["path"], frame["key"], dict(self.config, _track=track,
                                   _weather=weather if weather_cfg == self.get_settings() else {}),
                                   left_text="来源: " + frame["title"],
                                   right_text=frame["stamp"], output_key=frame["key"]):
                return {"ok": False, "msg": "壁纸设置失败"}
            if revision is None:
                self._pin(source, frame["options"])
            if source == "sat":
                self._last_sat = (frame["options"].copy(), observed, frame["path"], self.get_settings())
            return {"ok": True, "msg": "壁纸已设置 · " + frame["title"]}

    def get_timelapse_overview(self):
        """总览: 白名单 + 各卫星归档统计 + 磁盘占用 + 动态壁纸状态"""
        stats = tl_storage_stats()
        sats = []
        archived = set(get_archive_sats())
        for s in stats.get("sats", []):
            sats.append({
                "id": s["id"],
                "days": s["days"],
                "frames": s["frames"],
                "size_mb": s["size_mb"],
                "archived": s["id"] in archived,
            })
        return {
            "ok": True,
            "archive_sats": get_archive_sats(),
            "sats": sats,
            "total_mb": stats.get("total_mb", 0.0),
            "total_frames": stats.get("total_frames", 0),
            "cache_path": str(TIMELAPSE_DIR),
            "export_dir": str(EXPORT_DIR),
            "live": self._tl_live_state(),
        }

    def get_timelapse_days(self, satellite):
        return {"ok": True, "satellite": satellite,
                "days": tl_list_days(satellite)}

    def get_timelapse_frames(self, satellite, date):
        return {"ok": True, "satellite": satellite, "date": date,
                "frames": tl_list_frames(satellite, date)}

    def get_timelapse_frame_image(self, satellite, date, time_code, thumb=False):
        """按需读取单帧为 data URL（前端预览播放用）"""
        p = TIMELAPSE_DIR / satellite / date / f"{time_code}.jpg"
        if not p.exists():
            return {"ok": False, "msg": "帧不存在"}
        b64 = self._image_to_b64(str(p), max_edge=180 if thumb else 900)
        if not b64:
            return {"ok": False, "msg": "帧读取失败"}
        return {"ok": True, "image": b64, "time": time_code}

    def set_archive_sat(self, satellite, on):
        """开启/关闭某卫星的归档（白名单）"""
        res = set_archive_sat(satellite, bool(on))
        return {"ok": True, "archive_sats": res.get("archive_sats", [])}

    def delete_timelapse_days(self, satellite, dates):
        """删除指定日期目录, 返回删除帧数"""
        if not isinstance(dates, list):
            dates = [dates]
        n = tl_delete_days(satellite, dates)
        return {"ok": True, "deleted": n,
                "overview": self.get_timelapse_overview()}

    def get_storage_stats(self):
        return tl_storage_stats()

    def open_timelapse_cache(self):
        """在资源管理器中打开时间流逝缓存目录（用户可自行查看/清理帧文件）"""
        try:
            TIMELAPSE_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(TIMELAPSE_DIR))
            return {"ok": True, "path": str(TIMELAPSE_DIR)}
        except Exception as e:
            logger.error(f"open_timelapse_cache: {e}")
            return {"ok": False, "msg": f"打开失败: {e}"}

    def open_timelapse_export(self):
        """在资源管理器中打开时间流逝导出输出目录"""
        try:
            EXPORT_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(EXPORT_DIR))
            return {"ok": True, "path": str(EXPORT_DIR)}
        except Exception as e:
            logger.error(f"open_timelapse_export: {e}")
            return {"ok": False, "msg": f"打开失败: {e}"}

    # ---- 动态壁纸播放器 ----
    def _tl_live_state(self):
        if self._tl_player:
            try:
                return self._tl_player.state()
            except Exception:
                pass
        return {"running": False, "sat": None, "date": None, "frames": 0,
                "fps": self.config.get("timelapse_fps", 10), "paused": False}

    def start_live_wallpaper(self, satellite, date=None, fps=None):
        """启动时间流逝动态壁纸（常驻桌面底层），成功后自动最小化主窗口便于查看"""
        try:
            if self._tl_player is None:
                self._tl_player = TimelapsePlayer(
                    fps=int(fps or self.config.get("timelapse_fps", 10)),
                    low_fps=int(self.config.get("timelapse_low_fps", 3)),
                    scan_interval=int(self.config.get("timelapse_scan_interval", 30)),
                )
            date = date or datetime.now().date().isoformat()
            if not tl_list_frames(satellite, date):
                return {"ok": False, "msg": "该日期没有可播放的帧，请先回填"}
            f = max(1, min(30, int(fps or self.config.get("timelapse_fps", 10))))
            import cosmos
            cosmos.stop()
            state = self._tl_player.start(
                satellite, date, fps=f)
            if not state.get("running"):
                # 播放线程创建窗口失败（_loop 内异常被吞），如实上报
                err = state.get("error") or "未知错误"
                return {"ok": False, "msg": f"壁纸窗口创建失败: {err}",
                        "live": state}
            self._save(timelapse_live_sat=satellite, timelapse_live_date=date)
            return {"ok": True, "live": state}
        except Exception as e:
            logger.error(f"start live wallpaper error: {e}")
            return {"ok": False, "msg": f"启动失败: {e}"}

    def stop_live_wallpaper(self):
        if self._tl_player:
            try:
                self._tl_player.stop()
            except Exception as e:
                return {"ok": False, "msg": str(e), "live": self._tl_live_state()}
        self._save(timelapse_live_sat=None, timelapse_live_date=None)
        return {"ok": True, "live": self._tl_live_state()}

    def toggle_live_pause(self):
        """暂停/恢复动态壁纸"""
        if not self._tl_player:
            return {"ok": False, "msg": "动态壁纸未运行"}
        s = self._tl_player.state()
        if s.get("running"):
            if s.get("paused"):
                self._tl_player.resume()
            else:
                self._tl_player.pause()
        return {"ok": True, "live": self._tl_live_state()}

    # ---- 后台任务 (回填 / 导出) ----
    def submit_backfill(self, satellite, start, end,
                        color=None, target_size=None):
        """回填历史帧到存档 (后台任务)。
        回填即归档意愿, 自动把该卫星加入归档白名单。
        """
        try:
            set_archive_sat(satellite, True)
        except OSError as exc:
            return {"ok": False, "msg": f"无法开启归档: {exc}"}
        color = color or self.satellite_color
        target_size = target_size or self.satellite_size
        tid = TaskManager.submit(backfill_fn, satellite, start, end,
                                 color=color, target_size=target_size)
        return {"ok": True, "task_id": tid}

    def choose_export_path(self, default_name=None, fmt="gif"):
        """弹出系统保存对话框选择导出路径（pywebview js_api 运行在 UI 线程，可直接调用）。

        返回 {ok, path}；用户取消时返回 {ok: False, canceled: True}。
        """
        try:
            import webview
            if self._window is None:
                return {"ok": False, "msg": "窗口未初始化"}
            desc = "MP4 视频 (*.mp4)" if fmt == "mp4" else "GIF 动画 (*.gif)"
            res = self._window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename=default_name or f"timelapse.{fmt}",
                file_types=(desc,),
            )
            if not res:
                return {"ok": False, "canceled": True, "msg": "已取消"}
            return {"ok": True, "path": res[0]}
        except Exception as e:
            logger.error(f"choose_export_path error: {e}")
            return {"ok": False, "msg": f"选择导出路径失败: {e}"}

    def submit_export(self, satellite, start, end,
                      fmt="gif", fps=None, interval=1, out_path=None):
        """导出动画 (后台任务)。out_path 为保存对话框选择的路径，缺省用 EXPORT_DIR。"""
        fps = fps or self.config.get("timelapse_fps", 10)
        tid = TaskManager.submit(export_fn, satellite, start, end,
                                 fmt=fmt, fps=int(fps), interval=int(interval),
                                 out_path=out_path)
        return {"ok": True, "task_id": tid}

    def get_task_progress(self, task_id):
        return TaskManager.progress(task_id)

    def cancel_task(self, task_id):
        TaskManager.cancel(task_id)
        return {"ok": True}

    # ------------------------------------------------------------------
    # 自动刷新 (倒计时经 evaluate_js 推送前端)
    # ------------------------------------------------------------------
    def resume_auto_refresh(self):
        if self._window:
            self._clock.configure("sat", self.config.get("satellite_refresh_interval", 10) * 60,
                                  self.sat_auto_refresh)
            self._clock.configure("sdo", self.config.get("sdo_refresh_interval", 60) * 60,
                                  self.sdo_auto_refresh)
            self._clock.configure("apod", 300, True)
            self._clock.start()

    def _countdown(self, source, remaining):
        minutes, seconds = divmod(remaining, 60)
        self._eval_js(f"window.updateCountdown('{source}', '{minutes:02d}:{seconds:02d}')")

    def toggle_sat_auto_refresh(self):
        self.sat_auto_refresh = not self.sat_auto_refresh
        self._save(satellite_auto_refresh=self.sat_auto_refresh)
        self.resume_auto_refresh()
        return {"on": self.sat_auto_refresh}

    def toggle_sdo_auto_refresh(self):
        self.sdo_auto_refresh = not self.sdo_auto_refresh
        self._save(sdo_auto_refresh=self.sdo_auto_refresh)
        self.resume_auto_refresh()
        return {"on": self.sdo_auto_refresh}

    def _refresh(self, source):
        with self._lock:
            revision = self._desktop_revision
            sync = self._can_sync(source, revision)
            pinned = self.config.get("wallpaper_options", {}).copy()
            if source == "apod":
                now = datetime.now()
                due = (now.strftime("%H:%M") >= self.config.get("update_time", "09:00")
                       and not (self.config.get("last_update") or "").startswith(now.date().isoformat()))
            else:
                options = self._options(source)
        if source == "apod":
            if sync and due:
                check_and_update(apply=lambda image, path: self._apply_apod(image, path, revision))
            return

        label = "Sat" if source == "sat" else "Sdo"
        self._eval_js(f"window.on{label}Refreshing(true)")
        try:
            result = self._fetch(source, auto=True)
            if source == "sat" and (not sync or pinned == options):
                period = self.config.get("satellite_refresh_interval", 10) * 60
                if not result["ok"] or result.get("unchanged") or result.get("patched"):
                    period = min(period, 60)
                self._clock.configure("sat", period, self.sat_auto_refresh)
            if result["ok"]:
                self._eval_js(f"window.on{label}Refreshed(" + json.dumps(result) + ")")
            else:
                self._eval_js("window.onStatus(" + json.dumps(result["msg"]) + ",false)")
            if sync and pinned:
                if pinned != options:
                    frame = self._download(source, pinned)
                    if source == "sat":
                        period = self.config.get("satellite_refresh_interval", 10) * 60
                        if not frame or patch_info(frame["path"]):
                            period = min(period, 60)
                        self._clock.configure("sat", period, self.sat_auto_refresh)
                else:
                    with self._lock:
                        frame = self._frames.get(source) if result["ok"] else None
                if frame and frame["options"] == pinned:
                    status = self._apply(source, frame, revision)
                    self._eval_js("window.onStatus(" + json.dumps(status["msg"]) + "," +
                                  json.dumps(status["ok"]) + ")")
        finally:
            self._eval_js(f"window.on{label}Refreshing(false)")

    def get_settings(self):
        return {
            "stars": self.config.get("stars", False),
            "tiangong": self.config.get("tiangong", False),
            **{k: self.config.get(k, v) for k, v in mission.DEFAULTS.items()},
            "city_enabled": self.config.get("city_enabled", False),
            "city_name": self.config.get("city_name", ""),
            "city_lat": self.config.get("city_lat", ""),
            "city_lon": self.config.get("city_lon", ""),
            "api_key": self.config.get("api_key", DEFAULT_API_KEY),
            "wallpaper_style": self.config.get("wallpaper_style", "fill"),
            "wallpaper_pos_x": self.config.get("wallpaper_pos_x", 50),
            "wallpaper_pos_y": self.config.get("wallpaper_pos_y", 50),
            "wallpaper_scale": self.config.get("wallpaper_scale", 50),
            "auto_update": self.config.get("auto_update", True),
            "hd": self.config.get("hd", True),
            "auto_start": self.config.get("auto_start", False),
            "watermark": self.config.get("watermark", True),
            "jma_product": self.config.get("jma_product", "trm"),
            "jma_quicklook": self.config.get("jma_quicklook", False),
            "gk2a_backup": self.config.get("gk2a_backup", True),
            **watermark_settings(self.config),
            "desktop_layout_v2": bool(self.config.get("desktop_layout_v2")),
            **layout_settings(self.config),
        }

    def save_settings(self, s):
        changes = self.get_settings()
        changes.update({key: s[key] for key in changes if key in s})
        if changes.get("jma_product") not in JMA_PRODUCTS:
            changes["jma_product"] = "trm"
        changes["city_name"] = str(changes["city_name"]).strip()[:28]
        try:
            mission.validate(changes)
        except (ValueError, TypeError):
            return {"ok": False, "msg": "请检查出生日期和专注、休息时长（整数分钟）"}
        if changes["city_enabled"] or changes["weather_enabled"]:
            try:
                lat, lon = float(changes["city_lat"]), float(changes["city_lon"])
                if not changes["city_name"] or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError
                changes.update(city_lat=lat, city_lon=lon)
            except (ValueError, TypeError):
                return {"ok": False, "msg": "请输入城市名称和有效的纬度（±90）、经度（±180）"}
        changes.update(watermark_settings(changes))
        changes.update(layout_settings(changes))
        changes["api_key"] = (changes["api_key"] or "").strip() or DEFAULT_API_KEY
        for key in ("wallpaper_pos_x", "wallpaper_pos_y", "wallpaper_scale"):
            changes[key] = max(0, min(100, int(changes[key])))
        try:
            if "auto_start" in s and (s["auto_start"] or self.config.get("auto_start")):
                set_startup(bool(changes["auto_start"]))
            self._save(**changes)
            return {"ok": True}
        except OSError as exc:
            return {"ok": False, "msg": f"设置保存失败: {exc}"}

    def get_status(self):
        n = len(self.metadata.get("images", {}))
        disk = 0
        try:
            for f in IMAGE_CACHE_DIR.rglob("*"):
                if f.is_file():
                    disk += f.stat().st_size
        except Exception:
            pass
        return {
            "cache_count": n,
            "disk_mb": round(disk / (1024 * 1024), 1),
            "scheduler_running": self._clock.running,
            "sync": self.config.get("wallpaper_source") if self.config.get("auto_update") else None,
            "status_text": self._status_text(self.current_source),
        }

    def _status_text(self, source):
        if source == "apod":
            return "天文图片模式 · NASA APOD 每日精选"
        if source == "satellite":
            name = GEOSTATIONARY_SATELLITES.get(self.satellite_id, {}).get("name", "卫星")
            color_label = "自然色" if self.satellite_color == "natural_color" else "地球色"
            return f"卫星影像模式 · {name} {color_label}"
        if source == "sdo":
            name = SDO_BANDS.get(self.sdo_band, {}).get("name", "太阳")
            return f"太阳观测模式 · NASA SDO {name}"
        if source == "timelapse":
            return "时间流逝模式 · 卫星影像动态回放"
        return ""

    # ------------------------------------------------------------------
    # 首次自动获取
    # ------------------------------------------------------------------
    def auto_fetch_on_startup(self):
        if self.metadata.get("images"):
            return {"ok": True, "already": True}
        threading.Thread(target=self._do_auto_fetch, daemon=True).start()
        return {"ok": True, "started": True}

    def _do_auto_fetch(self):
        try:
            end = datetime.now()
            start = end - timedelta(days=10)
            api_key = self.config.get("api_key") or DEFAULT_API_KEY
            images = fetch_apod_range(start_date=start.strftime("%Y-%m-%d"),
                                      end_date=end.strftime("%Y-%m-%d"), api_key=api_key)
            if images:
                meta = load_metadata()
                for img in images:
                    meta["images"][img.date] = img.to_dict()
                save_metadata(meta)
                self.metadata = meta
                self.rebuild_category_data()
                self._eval_js("window.onAutoFetchDone(" + str(len(images)) + ")")
            else:
                self._eval_js("window.onAutoFetchFail()")
        except Exception as e:
            logger.error(f"auto fetch error: {e}")
            self._eval_js("window.onAutoFetchFail()")

    # ------------------------------------------------------------------
    # 窗口控制
    # ------------------------------------------------------------------
    def shutdown(self):
        """所有退出入口均在 WebView 主循环结束后停止后台任务。"""
        self._clock.stop()
        import cosmos
        cosmos.stop()
        if self._tl_player:
            self.stop_live_wallpaper()

    def get_initial_state(self):
        return {
            "source": self.current_source,
            "categories": self.get_categories(),
            "apod": self.get_current_apod(),
            "satellites": self.get_satellites(),
            "sat_info": self.get_sat_info(),
            "sdo_bands": self.get_sdo_bands(),
            "sdo_info": self.get_sdo_band_info(),
            "settings": self.get_settings(),
            "screen_size": _get_screen_size(),
            "status": self.get_status(),
            "sat_auto": self.sat_auto_refresh,
            "sdo_auto": self.sdo_auto_refresh,
            "timelapse": self.get_timelapse_overview(),
            "accents": ACCENTS,
            "version": APP_VERSION,
        }
