"""Windows 托盘回归测试，不连接网络、不改桌面或注册表。"""
import unittest
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from main import Api, resource_path
from tray import SystemTray


class TrayTests(unittest.TestCase):
    def setUp(self):
        self.form = Mock(InvokeRequired=False, WindowState="normal", Visible=True)
        self.window = SimpleNamespace(native=self.form, hidden=False)
        self.tray = SystemTray(self.window)
        self.tray.form = self.form
        self.tray.icon = Mock(Visible=False)
        self.tray.menu = Mock()
        self.tray._left = "left"
        self.tray._previous = "normal"
        self.tray._minimized = "minimized"

    def test_hide_and_restore(self):
        icon = self.tray.icon
        for i in range(3):
            self.assertTrue(self.tray.minimize()["ok"])
            self.assertIs(self.tray.icon, icon)
            self.assertTrue(icon.Visible)
            self.tray._click(None, SimpleNamespace(Button="right"))
            self.assertTrue(icon.Visible)
            self.tray._click(None, SimpleNamespace(Button="left"))
            self.assertFalse(icon.Visible)
        self.assertEqual(self.form.Hide.call_count, 3)
        self.assertEqual(self.form.Show.call_count, 3)
        self.assertEqual(self.form.Activate.call_count, 3)

    def test_native_minimize_preserves_maximized_state(self):
        self.form.WindowState = "maximized"
        self.tray._resize()
        self.form.WindowState = "minimized"
        self.tray._resize()
        self.form.Hide.assert_called_once()
        self.tray.restore()
        self.assertEqual(self.form.WindowState, "maximized")

    def test_exit_cleanup(self):
        icon, menu = self.tray.icon, self.tray.menu
        self.tray._exit()
        self.form.Close.assert_called_once()
        self.tray.dispose()
        self.tray.dispose()
        self.assertFalse(icon.Visible)
        icon.Dispose.assert_called_once()
        menu.Dispose.assert_called_once()

    def test_tray_failure_keeps_visible_window(self):
        self.tray.icon = None
        self.assertFalse(self.tray.minimize()["ok"])
        self.form.Hide.assert_not_called()

    @patch("main.RealEarthBackend")
    def test_player_uses_same_tray(self, backend):
        api = Api()
        api._tray = self.tray
        backend.return_value.start_live_wallpaper.return_value = {"ok": False}
        api.start_live_wallpaper("himawari")
        self.form.Hide.assert_not_called()
        backend.return_value.start_live_wallpaper.return_value = {"ok": True}
        result = api.start_live_wallpaper("himawari")
        self.assertTrue(result["tray"]["ok"])
        self.form.Hide.assert_called_once()

    def test_native_tray_and_menu(self):
        # 在独立 STA 线程使用真实的 .NET 窗体和菜单。窗口透明，不切换壁纸。
        import clr
        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        from System.Drawing import Icon
        from System.Threading import ApartmentState, Thread, ThreadStart
        from System.Windows.Forms import Application, Form
        errors = []

        def run():
            form = None
            tray = None
            try:
                form = Form()
                form.Opacity = 0
                form.Icon = Icon(resource_path("docs/app.ico"))
                window = SimpleNamespace(native=form, hidden=False)
                tray = SystemTray(window, start_hidden=True)
                tray.install()
                self.assertTrue(window.hidden)
                self.assertTrue(tray.icon.Visible)
                self.assertEqual(tray.menu.Items.Count, 2)
                tray.menu.Items[0].PerformClick()
                self.assertTrue(form.Visible)
                self.assertFalse(tray.icon.Visible)
                # 与 WebView JS 桥接一致，从工作线程发送最小化请求。
                results = []
                worker = threading.Thread(target=lambda: results.append(tray.minimize()),
                                          daemon=True)
                worker.start()
                deadline = time.monotonic() + 5
                while worker.is_alive() and time.monotonic() < deadline:
                    Application.DoEvents()
                    worker.join(0.01)
                self.assertEqual(results, [{"ok": True}])
                self.assertFalse(form.Visible)
                self.assertTrue(tray.icon.Visible)
                tray.menu.Items[1].PerformClick()
                self.assertIsNone(tray.icon)
            except BaseException as exc:
                errors.append(exc)
            finally:
                if tray is not None:
                    tray.dispose()
                if form is not None:
                    form.Dispose()

        thread = Thread(ThreadStart(run))
        thread.SetApartmentState(ApartmentState.STA)
        thread.Start()
        self.assertTrue(thread.Join(10000), "托盘测试超时")
        if errors:
            raise errors[0]
