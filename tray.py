"""Windows 通知区域。与 pywebview 共用 WinForms 消息循环。"""
import logging

log = logging.getLogger(__name__)


class SystemTray:
    def __init__(self, window, start_hidden=False):
        self.window = window
        self.start_hidden = start_hidden
        self.icon = None
        self.menu = None
        self.form = None

    def install(self):
        """before_show 在 WinForms STA 线程运行，此时已有原生窗口和应用图标。"""
        try:
            from System.Windows.Forms import (ContextMenuStrip, FormWindowState,
                                              MouseButtons, NotifyIcon)

            self.form = self.window.native
            self._minimized = FormWindowState.Minimized
            self._previous = self.form.WindowState
            self._left = MouseButtons.Left
            self.menu = ContextMenuStrip()
            show = self.menu.Items.Add("显示主窗口")
            show.Click += self.restore
            quit_item = self.menu.Items.Add("退出程序")
            quit_item.Click += self._exit

            self.icon = NotifyIcon()
            self.icon.Text = "LivingEarth Wallpaper"
            self.icon.Icon = self.form.Icon
            if self.icon.Icon is None:
                raise RuntimeError("缺少托盘图标")
            self.icon.ContextMenuStrip = self.menu
            self.icon.MouseClick += self._click
            self.form.FormClosed += self.dispose
            self.form.Resize += self._resize
            if self.start_hidden:
                self.icon.Visible = True
                self.window.hidden = True
        except Exception:
            # 只有图标可用时才允许隐藏，避免用户无法重新打开窗口。
            log.exception("无法初始化系统托盘")
            self.window.hidden = False
            self.dispose()

    def minimize(self):
        """JS 桥接方法在工作线程运行，切回窗口所属线程操作 WinForms。"""
        if self.icon is None:
            return {"ok": False, "msg": "系统托盘不可用，窗口已保留"}
        try:
            if self.form.InvokeRequired:
                from System import Action
                self.form.Invoke(Action(self._hide))
            else:
                self._hide()
            return {"ok": True}
        except Exception:
            log.exception("最小化到托盘失败")
            return {"ok": False, "msg": "无法收至系统托盘，请重试"}

    def _hide(self):
        self.icon.Visible = True
        # 隐藏原生窗口即可移除任务栏按钮，不重建 WebView 窗口句柄。
        self.form.Hide()

    def _resize(self, *_):
        if self.form.WindowState != self._minimized:
            self._previous = self.form.WindowState
        elif self.icon is not None and self.form.Visible:
            self.minimize()

    def _click(self, sender, event):
        if event.Button == self._left:
            self.restore()

    def restore(self, *_):
        if self.icon is None:
            return
        if self.form.WindowState == self._minimized:
            self.form.WindowState = self._previous
        self.form.Show()
        self.form.Activate()
        self.icon.Visible = False

    def _exit(self, *_):
        self.form.Close()

    def dispose(self, *_):
        if self.icon is not None:
            self.icon.Visible = False
            self.icon.Dispose()
            self.icon = None
        if self.menu is not None:
            self.menu.Dispose()
            self.menu = None
