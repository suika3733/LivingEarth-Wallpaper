"""LivingEarth — Web 视图桌面应用 (pywebview + HTML/CSS)

UI 严格按 "Cosmic Observatory" v5.0 设计系统 (见 RealEarth_Design_Spec.md)。
后端逻辑见 backend.py, 与 UI 框架完全解耦。
"""
import os
import sys

import webview
import threading
import mission
import updates
import orbit

from backend import RealEarthBackend
from tray import SystemTray


def resource_path(rel):
    """定位资源文件: 开发时相对脚本, 打包后位于 sys._MEIPASS"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


class Api:
    """暴露给前端 JS (window.pywebview.api.*) 的桥接层"""

    def __init__(self):
        self._backend = RealEarthBackend()
        self._alarm = None
        self._updating = threading.Lock()
        self._window_ref = None  # 下划线前缀，避免 pywebview 递归暴露
        self._maximized = False
        self._tray = None

    # ---- 生命周期 ----
    def init(self):
        """前端 DOM 就绪后调用: 恢复自动刷新 + 返回初始状态"""
        self._backend.resume_auto_refresh()
        return self._backend.get_initial_state()

    def get_initial_state(self):
        return self._backend.get_initial_state()

    def open_website(self):
        """只打开固定的官网地址，不接受来自网页的路径或命令。"""
        try:
            os.startfile("https://realearth.online/")
        except OSError:
            return {"ok": False}
        return {"ok": True}

    # ---- 面板/APOD ----
    def set_source(self, source):
        return self._backend.set_source(source)

    def select_category(self, key):
        return self._backend.select_category(key)

    def prev_image(self):
        return self._backend.prev_image()

    def next_image(self):
        return self._backend.next_image()

    def set_apod_wallpaper(self):
        return self._backend.set_apod_wallpaper()

    def fetch_apod(self, days):
        return self._backend.fetch_apod(days)

    def update_now(self):
        return self._backend.update_now()

    # ---- 卫星 ----
    def get_satellites(self):
        return self._backend.get_satellites()

    def set_layers(self, satellite, layers):
        return self._backend.set_layers(satellite, layers)

    def source_status(self):
        return self._backend.source_status()

    def select_source(self, route):
        return self._backend.select_source(route)

    def set_satellite(self, sat_id):
        return self._backend.set_satellite(sat_id)

    def set_sat_color(self, color):
        return self._backend.set_sat_color(color)

    def set_sat_size(self, size):
        return self._backend.set_sat_size(size)

    def fetch_satellite(self):
        return self._backend.fetch_satellite()

    def set_sat_wallpaper(self):
        return self._backend.set_sat_wallpaper()

    # ---- SDO ----
    def get_sdo_bands(self):
        return self._backend.get_sdo_bands()

    def set_sdo_band(self, band):
        return self._backend.set_sdo_band(band)

    def fetch_sdo(self):
        return self._backend.fetch_sdo()

    def set_sdo_wallpaper(self):
        return self._backend.set_sdo_wallpaper()

    # ---- 时间流逝 ----
    def get_timelapse_overview(self):
        return self._backend.get_timelapse_overview()

    def get_timelapse_days(self, satellite):
        return self._backend.get_timelapse_days(satellite)

    def get_timelapse_frames(self, satellite, date):
        return self._backend.get_timelapse_frames(satellite, date)

    def get_timelapse_frame_image(self, satellite, date, time_code, thumb=False):
        return self._backend.get_timelapse_frame_image(satellite, date, time_code, thumb)

    def set_archive_sat(self, satellite, on):
        return self._backend.set_archive_sat(satellite, on)

    def delete_timelapse_days(self, satellite, dates):
        return self._backend.delete_timelapse_days(satellite, dates)

    def get_storage_stats(self):
        return self._backend.get_storage_stats()

    def open_timelapse_cache(self):
        return self._backend.open_timelapse_cache()

    def open_timelapse_export(self):
        return self._backend.open_timelapse_export()

    def start_live_wallpaper(self, satellite, date=None, fps=None):
        result = self._backend.start_live_wallpaper(satellite, date, fps)
        if result.get("ok"):
            result["tray"] = self.minimize()
        return result

    def stop_live_wallpaper(self):
        return self._backend.stop_live_wallpaper()

    def toggle_live_pause(self):
        return self._backend.toggle_live_pause()

    def submit_backfill(self, satellite, start, end, color=None, target_size=None):
        return self._backend.submit_backfill(satellite, start, end, color, target_size)

    def submit_export(self, satellite, start, end, fmt="gif", fps=None, interval=1, out_path=None):
        return self._backend.submit_export(satellite, start, end, fmt, fps, interval, out_path)

    def choose_export_path(self, default_name=None, fmt="gif"):
        return self._backend.choose_export_path(default_name, fmt)

    def get_task_progress(self, task_id):
        return self._backend.get_task_progress(task_id)

    def cancel_task(self, task_id):
        return self._backend.cancel_task(task_id)

    # ---- 自动刷新 ----
    def toggle_sat_auto_refresh(self):
        return self._backend.toggle_sat_auto_refresh()

    def toggle_sdo_auto_refresh(self):
        return self._backend.toggle_sdo_auto_refresh()

    # ---- 设置 ----
    def get_settings(self):
        return self._backend.get_settings()

    def save_settings(self, s):
        return self._backend.save_settings(s)

    def city_weather(self):
        return mission.weather(self._backend.get_settings())

    def focus_alarm(self, seconds):
        if self._alarm:
            self._alarm.cancel()
        if 0 < seconds <= 7200:
            import winsound
            self._alarm = threading.Timer(seconds, winsound.MessageBeep)
            self._alarm.daemon = True
            self._alarm.start()

    def track_station(self):
        return orbit.track()

    def search_city(self, query):
        return orbit.cities(query)

    def check_release(self):
        try:
            return updates.latest()
        except updates.CheckFailed as exc:
            return dict(ok=False, msg=str(exc))
        except Exception as exc:
            return dict(ok=False, msg="检查更新失败：" + type(exc).__name__)

    def open_releases(self):
        try:
            os.startfile(updates.RELEASES + "/latest")
            return {"ok": True}
        except OSError:
            return {"ok": False}

    def install_release(self, tag):
        if not self._updating.acquire(blocking=False):
            return dict(ok=False, msg="正在更新")
        try:
            def progress(percent):
                self._backend._eval_js(f"window.updateProgress({percent})")
            updates.launch_update(tag, progress)
        except Exception as exc:
            self._updating.release()
            if isinstance(exc, updates.CheckFailed):
                return dict(ok=False, msg=str(exc))
            if isinstance(exc, updates.requests.RequestException):
                return dict(ok=False, msg="下载失败：" + updates.describe(exc))
            return dict(ok=False, msg=str(exc) if type(exc) is ValueError else
                        "更新未完成，请检查网络、程序目录写权限和剩余空间")
        return self.quit_app()

    def get_status(self):
        return self._backend.get_status()

    # ---- 窗口控制 ----
    def minimize(self):
        if self._tray is None:
            return {"ok": False, "msg": "系统托盘尚未就绪"}
        return self._tray.minimize()

    def toggle_maximize(self):
        if self._window_ref:
            try:
                if self._maximized:
                    self._window_ref.restore()
                else:
                    self._window_ref.maximize()
                self._maximized = not self._maximized
            except Exception:
                pass
        return {"ok": True}

    def quit_app(self):
        if self._window_ref:
            self._window_ref.destroy()
        return {"ok": True}


def main():
    api = Api()
    window = webview.create_window(
        "LivingEarth Wallpaper",
        url=resource_path(os.path.join("web", "index.html")),
        js_api=api,
        frameless=True,
        easy_drag=False,  # 关闭 easy_drag，避免 modal 内滑块/按钮触发窗口拖动（仅 .pywebview-drag-region 可拖）
        width=1200,
        height=780,
        min_size=(960, 600),
        text_select=False,
        background_color="#080B14",
    )
    api._window_ref = window      # 下划线前缀，避免 pywebview 递归暴露 window 对象
    api._backend._window = window  # 同上
    api._tray = SystemTray(window, start_hidden="--minimized" in sys.argv)
    window.events.before_show += api._tray.install
    # 首次启动自动拉取近 10 天 APOD
    api._backend.auto_fetch_on_startup()
    try:
        webview.start(debug=False, icon=resource_path("docs/app.ico"))
    finally:
        api._backend.shutdown()


def smoke_test():
    """离线验证打包产物。不会打开窗口、连接卫星或修改用户桌面。"""
    import tempfile
    from pathlib import Path
    from PIL import Image
    from astronomy import MoonPhase, Time
    assert 0 <= MoonPhase(Time.Now()) < 360
    from export import _export_mp4, _export_gif
    from config import APP_VERSION
    for name in ("index.html", "app.js", "mission.js", "positions.js", "moon.png", "port.png", "base.png", "earth.js", "land.js", "styles.css", "logo.png"):
        if not Path(resource_path(os.path.join("web", name))).is_file():
            raise RuntimeError("缺少界面文件 " + name)
    with Image.open(resource_path("docs/app.ico")) as icon:
        icon.load()
    with tempfile.TemporaryDirectory() as temp:
        files = []
        for i, color in enumerate(("red", "green", "blue")):
            path = Path(temp) / f"{i}.jpg"
            Image.new("RGB", (80 + i, 64), color).save(path)
            files.append(path)
        video = Path(temp) / "smoke.mp4"
        gif = Path(temp) / "smoke.gif"
        _export_mp4(files, video, 10, 3, None)
        _export_gif(files, gif, 10, 3, None)
        if b"ftyp" not in video.read_bytes()[:32] or not gif.read_bytes().startswith(b"GIF"):
            raise RuntimeError("媒体导出验证失败")
    return APP_VERSION


if __name__ == "__main__":
    try:
        if "--finish-update" in sys.argv and getattr(sys, "frozen", False):
            from pathlib import Path
            try:
                updates.replace_and_restart(Path(sys.executable).resolve())
            except Exception:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, "无法替换或启动程序，请检查原目录及 .bak 备份。", "LivingEarth 更新", 16)
                raise
        elif len(sys.argv) == 3 and sys.argv[1] == "--clean-update" and getattr(sys, "frozen", False):
            from pathlib import Path
            threading.Thread(target=updates.clean_stage, args=(Path(sys.executable).resolve(), sys.argv[2]),
                             daemon=True).start()
            main()
        elif "--self-test" in sys.argv:
            smoke_test()
        else:
            main()
    except Exception:
        # 兜底: 异常写入日志, 避免窗口模式静默退出难以排查
        import traceback
        try:
            if getattr(sys, "frozen", False):
                base_dir = os.path.dirname(os.path.abspath(sys.executable))
            else:
                base_dir = os.path.dirname(os.path.abspath(__file__))
            log_path = os.path.join(base_dir, "error.log")
            with open(log_path, "a", encoding="utf-8") as f:
                f.write("=" * 40 + "\n")
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise
