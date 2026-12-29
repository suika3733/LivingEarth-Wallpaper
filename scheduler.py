"""调度模块 - 支持 NASA APOD + 多卫星 + SDO 更新"""
import threading
import logging
from datetime import datetime, timedelta

from config import load_config, update_config, load_metadata, save_metadata
from nasa_api import fetch_apod, download_image
from categorizer import categorize_image
from wallpaper import set_wallpaper, watermark_image
from providers import GEOSTATIONARY_SATELLITES, fetch_satellite_image, fetch_sdo_image
from archive import archive_frame
from providers.geostationary import observation_label

logger = logging.getLogger(__name__)

_scheduler_thread = None
_stop_event = threading.Event()
_last_earth_tick = None  # Himawari-8 上次更新时间


def check_and_update(apply=None) -> bool:
    """NASA APOD 每日检查更新"""
    config = load_config()
    selected_category = config.get("selected_category", "all")

    logger.info(f"Daily update check, category: {selected_category}")

    image = fetch_apod(api_key=config.get("api_key"))
    if not image:
        logger.warning("Today APOD fetch failed")
        return False

    cat = categorize_image(image)
    logger.info(f"Today APOD: {cat} - {image.title}")

    metadata = load_metadata()
    metadata["images"][image.date] = image.to_dict()
    save_metadata(metadata)

    if selected_category != "all" and cat != selected_category:
        logger.info(f"Category mismatch: {cat} vs {selected_category}, skip")
        download_image(image)
        return False

    path = download_image(image, hd=config.get("hd", True))
    if not path:
        logger.warning("Image download failed")
        return False

    style = config.get("wallpaper_style", "fill")
    px = config.get("wallpaper_pos_x", 50)
    py = config.get("wallpaper_pos_y", 50)
    sc = config.get("wallpaper_scale", 100)
    if apply:
        return apply(image, path)
    wp_path = watermark_image(
        path,
        left_text="来源: NASA 每日天文图片 (APOD)",
        right_text=f"拍摄: {image.date} | {image.title}",
        output_key=f"apod_{image.date}",
    )
    if set_wallpaper(wp_path, image.date.replace("-", ""), style=style,
                     pos_x=px, pos_y=py, scale=sc):
        update_config(last_update=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        logger.info("Wallpaper updated")
        return True

    return False


def check_and_update_satellite() -> bool:
    """卫星影像更新（RAMMB-Slider 多卫星）"""
    config = load_config()
    sat = config.get("satellite_id", "himawari")
    color = config.get("satellite_color", "natural_color")
    size = config.get("satellite_size", 1080)
    name = GEOSTATIONARY_SATELLITES.get(sat, {}).get("name", sat)
    style = config.get("wallpaper_style", "fill")
    px = config.get("wallpaper_pos_x", 50)
    py = config.get("wallpaper_pos_y", 50)
    sc = config.get("wallpaper_scale", 100)

    logger.info(f"Satellite update: {sat} ({color}, {size}px)")
    path = fetch_satellite_image(satellite=sat, color=color, target_size=size)
    if not path:
        logger.warning("Satellite image download failed")
        return False

    # 时间流逝归档（旁路动作）
    try:
        archive_frame(sat, path)
    except Exception:
        pass

    now = datetime.now()
    wp_path = watermark_image(path,
        left_text=f"来源: {name}",
        right_text=observation_label(path),
        output_key=f"sat_{sat}")
    if set_wallpaper(wp_path, f"sat_{sat}", style=style,
                     pos_x=px, pos_y=py, scale=sc):
        update_config(last_sat_update=now.strftime("%Y-%m-%d %H:%M:%S"))
        logger.info(f"Satellite wallpaper updated: {name}")
        return True
    return False


def check_and_update_sdo() -> bool:
    """SDO 太阳图像更新"""
    config = load_config()
    band = config.get("sdo_band", "0304")
    style = config.get("wallpaper_style", "fill")
    px = config.get("wallpaper_pos_x", 50)
    py = config.get("wallpaper_pos_y", 50)
    sc = config.get("wallpaper_scale", 100)
    name = __import__("providers.sdo", fromlist=["SDO_BANDS"]).SDO_BANDS.get(band, {}).get("name", band)

    logger.info(f"SDO update: {band}")
    path = fetch_sdo_image(band=band)
    if not path:
        logger.warning("SDO image download failed")
        return False

    now = datetime.now()
    wp_path = watermark_image(path,
        left_text="来源: NASA SDO 太阳观测",
        right_text=f"波段: {name} | {now.strftime('%Y-%m-%d %H:%M')}",
        output_key=f"sdo_{band}")
    if set_wallpaper(wp_path, f"sdo_{band}", style=style,
                     pos_x=px, pos_y=py, scale=sc):
        update_config(last_sdo_update=now.strftime("%Y-%m-%d %H:%M:%S"))
        logger.info(f"SDO wallpaper updated: {name}")
        return True
    return False


def _scheduler_loop():
    global _last_earth_tick
    logger.info("Scheduler started")

    while not _stop_event.is_set():
        try:
            config = load_config()
            data_source = config.get("data_source", "apod")

            if data_source == "satellite":
                now = datetime.now()
                minute_key_10 = now.strftime("%Y-%m-%d %H:") + str((now.minute // 10) * 10).zfill(2)
                if not config.get("auto_update", True):
                    _stop_event.wait(300)
                    continue
                if _last_earth_tick != minute_key_10:
                    check_and_update_satellite()
                    _last_earth_tick = minute_key_10
                _stop_event.wait(300)

            elif data_source == "sdo":
                now = datetime.now()
                minute_key_60 = now.strftime("%Y-%m-%d %H")
                if not config.get("auto_update", True):
                    _stop_event.wait(300)
                    continue
                if _last_earth_tick != minute_key_60:
                    check_and_update_sdo()
                    _last_earth_tick = minute_key_60
                _stop_event.wait(300)
            else:
                # NASA APOD: 每天检查一次
                if not config.get("auto_update", True):
                    _stop_event.wait(300)
                    continue

                today = datetime.now().strftime("%Y-%m-%d")
                last_update = config.get("last_update") or ""
                if last_update.startswith(today):
                    update_time = config.get("update_time", "09:00")
                    tomorrow = datetime.now() + timedelta(days=1)
                    try:
                        next_run = datetime.strptime(
                            f"{tomorrow.strftime('%Y-%m-%d')} {update_time}",
                            "%Y-%m-%d %H:%M"
                        )
                        wait_seconds = (next_run - datetime.now()).total_seconds()
                        wait_seconds = max(60, min(wait_seconds, 86400))
                    except ValueError:
                        wait_seconds = 3600

                    logger.info(f"Already updated today, wait {wait_seconds:.0f}s")
                    _stop_event.wait(wait_seconds)
                    continue

                check_and_update()
                _stop_event.wait(3600)

        except Exception as e:
            logger.error(f"Scheduler error: {e}")
            _stop_event.wait(1800)

    logger.info("Scheduler stopped")


def start_scheduler():
    global _scheduler_thread, _stop_event

    if _scheduler_thread and _scheduler_thread.is_alive():
        logger.info("Scheduler already running")
        return

    _stop_event = threading.Event()
    _scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True)
    _scheduler_thread.start()
    logger.info("Scheduler thread started")


def stop_scheduler():
    global _stop_event
    if _stop_event:
        _stop_event.set()
    logger.info("Scheduler stop signal sent")


def is_scheduler_running() -> bool:
    return _scheduler_thread is not None and _scheduler_thread.is_alive()


class RefreshLoop:
    """WebView 的单一时钟。各数据源独立，慢请求不会重叠或阻塞其他数据源。"""
    def __init__(self, callback, countdown):
        self.callback = callback
        self.countdown = countdown
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.jobs = {}
        self.thread = None
        self.busy = set()

    def start(self):
        with self.lock:
            if not self.running and not self.stopped.is_set():
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def configure(self, key, seconds, enabled):
        import time
        with self.lock:
            if not enabled:
                self.jobs.pop(key, None)
            elif key not in self.jobs or self.jobs[key][0] != seconds:
                self.jobs[key] = (seconds, time.monotonic() + seconds)

    def _run(self):
        import time
        while not self.stopped.wait(1):
            with self.lock:
                now = time.monotonic()
                ticks = {}
                for key, (period, deadline) in list(self.jobs.items()):
                    if deadline <= now and key not in self.busy:
                        self.busy.add(key)
                        deadline = now + period
                        self.jobs[key] = (period, deadline)
                        threading.Thread(target=self._work, args=(key,), daemon=True).start()
                    ticks[key] = max(0, int(deadline - now))
            for key, remaining in ticks.items():
                if key != "apod":
                    self.countdown(key, remaining)

    def _work(self, key):
        try:
            if not self.stopped.is_set():
                self.callback(key)
        except Exception:
            logger.exception("刷新失败 %s", key)
        finally:
            with self.lock:
                self.busy.discard(key)

    def stop(self):
        self.stopped.set()
