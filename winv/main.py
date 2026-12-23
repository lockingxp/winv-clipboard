#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Win10风格剪贴板 for KYLIN —— 主入口与控制器。

用法：
    /usr/bin/python3 winv/main.py            # 启动常驻守护进程（单实例）
    /usr/bin/python3 winv/main.py --toggle   # 唤起/收起面板（已有实例时自动转发）
    /usr/bin/python3 winv/main.py --check    # 环境自检
"""

import contextlib
import os
import shutil
import sys
import threading
import traceback
from typing import Dict

# 允许直接执行 winv/main.py
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    __package__ = "winv"

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import GLib, Gtk

from . import __version__, x11
from .clipboard import ClipboardMonitor, set_clipboard_item
from .config import DATA_DIR, Config
from .store import HistoryStore
from .ui import ClipboardPanel, SettingsWindow, TrayIcon, apply_css

APP_ID = "cn.kylin.winvclipboard"
AUTOSTART_PATH = os.path.expanduser("~/.config/autostart/winv-clipboard.desktop")


_last_error_ts: Dict[str, float] = {}
_error_lock = threading.Lock()


def report_error(context, exc, enabled=True):
    """显式上报后台异常：写 stderr + 桌面通知（同类 30 秒内节流，避免刷屏）。"""
    import time
    msg = "%s: %s" % (context, exc)
    sys.stderr.write("[winv-error] %s\n" % msg)
    sys.stderr.flush()
    if not enabled or not shutil.which("notify-send"):
        return
    now = time.time()
    with _error_lock:
        if now - _last_error_ts.get(context, 0) < 30:
            return
        _last_error_ts[context] = now
    GLib.idle_add(lambda: _notify("Win10风格剪贴板 for KYLIN · 异常", msg))


def _notify(title, body):
    if shutil.which("notify-send"):
        with contextlib.suppress(Exception):
            GLib.spawn_async(None, ["notify-send", title, body], None,
                             GLib.SpawnFlags.SEARCH_PATH, None)


def _autostart_desktop():
    script = os.path.abspath(os.path.join(os.path.dirname(__file__), "main.py"))
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Win10风格剪贴板 for KYLIN\n"
        "Comment=Windows 10 style clipboard history for UKUI/Kylin\n"
        "Exec=/usr/bin/python3 %s\n"
        "X-GNOME-Autostart-enabled=true\n"
        "NoDisplay=true\n" % script
    )


def sync_autostart(enabled):
    os.makedirs(os.path.dirname(AUTOSTART_PATH), exist_ok=True)
    if enabled:
        with open(AUTOSTART_PATH, "w", encoding="utf-8") as f:
            f.write(_autostart_desktop())
    elif os.path.exists(AUTOSTART_PATH):
        os.unlink(AUTOSTART_PATH)


class WinVController:
    def __init__(self, app):
        self.app = app
        self.config = Config()
        self.store = HistoryStore(self.config)
        self.store.clear_unpinned_on_start()
        self.settings_open = False
        self._saved_focus = 0
        self.panel = None
        self.tray = None
        self.settings_win = None
        self._panel_visible = False

        apply_css()

        def on_error(context, exc):
            report_error(context, exc, self.config.get("notify"))

        self.monitor = ClipboardMonitor(self.config, self.store,
                                        on_capture=self._on_capture, on_error=on_error)
        self.listener = x11.X11Listener(
            self.config.get("hotkey"),
            on_hotkey=self._on_hotkey,
            on_selection_change=self.monitor.on_selection_change,
            on_outside_click=self._on_outside_click,
            on_error=on_error,
        )

    def start(self):
        self.panel = ClipboardPanel(self)
        self.tray = TrayIcon(self)
        self.listener.start()
        if not self.listener.grab_ok and self.listener.grab_error:
            sys.stderr.write("[winv] %s\n" % self.listener.grab_error)
            if self.config.get("notify"):
                _notify("Win10风格剪贴板 for KYLIN", self.listener.grab_error)
        # 采集启动时系统剪贴板已有内容
        GLib.timeout_add(400, lambda: (self.monitor.capture_now(), False)[1])
        return self

    def stop(self):
        self.listener.stop()
        self.store.close()

    # ---------- 热键与显隐 ----------

    def _on_hotkey(self):
        # Win+V 只负责唤出/刷新；收起由 Esc 或点击面板外触发
        GLib.idle_add(self._show_panel_idle)

    def _on_outside_click(self):
        GLib.idle_add(self._hide_panel_idle)

    def _show_panel_idle(self):
        self.show_panel()
        return False

    def _hide_panel_idle(self):
        self.hide_panel()
        return False

    def toggle_panel(self):
        if self._panel_visible:
            self.hide_panel()
        else:
            self.show_panel()
        return False  # GLib.idle_add

    def show_panel(self):
        wid, _, _ = x11.get_focus_window_info()
        if wid and not self._panel_visible:
            self._saved_focus = wid
        self._panel_visible = True
        self.panel.present_at_center()
        try:
            from gi.repository import GdkX11  # noqa: F401
            self.listener.set_panel_xid(self.panel.get_window().get_xid())
        except Exception:
            pass

    def hide_panel(self):
        if not self._panel_visible:
            return
        self._panel_visible = False
        self.listener.set_panel_xid(0)
        self.panel.hide()
        if self._saved_focus:
            wid = self._saved_focus
            GLib.timeout_add(40, lambda: (x11.set_focus_window(wid), False)[1])

    # ---------- 粘贴 ----------

    def _on_capture(self, item_id, action, payload):
        if action == "added" and self.panel:
            self.panel.refresh()

    def paste_item(self, item):
        if not item:
            return
        payload = {
            "kind": item["kind"],
            "text": item.get("text") or "",
            "html": item.get("html") or b"",
            "image": item.get("image") or b"",
            "files": item.get("files") or [],
            "targets": item.get("targets") or {},
        }
        set_clipboard_item(item)
        self.monitor.mark_self_write(payload)
        self.hide_panel()
        if os.environ.get("XDG_SESSION_TYPE", "x11") == "x11":
            GLib.timeout_add(90, self._inject_paste)

    def _inject_paste(self):
        if self._saved_focus:
            x11.set_focus_window(self._saved_focus)
        x11.inject_ctrl_v()
        return False

    # ---------- 设置与退出 ----------

    def apply_retention_policy(self):
        """历史策略（磁盘 / 仅内存 / 隐私）变更后同步存储后端。"""
        privacy = self.config.get("privacy_mode")
        want_disk = self.config.get("persist") and not privacy
        want_path = os.path.join(DATA_DIR, "history.db") if want_disk else ":memory:"
        if self.store.db_path == want_path:
            if privacy:
                self.store.clear(keep_pinned=False)
            if self.panel:
                self.panel.refresh()
            return
        old_items = [] if privacy else self.store.list_items()
        old_store = self.store
        new_store = HistoryStore(self.config)
        if want_disk:
            for item in old_items:
                new_store.add(item, allow_reorder=False)
        old_store.close()
        self.store = new_store
        self.panel.store = new_store
        self.monitor.store = new_store
        self.monitor._last_fingerprint = None
        if self.panel:
            self.panel.refresh()

    def rebuild_panel(self):
        """样式变更后重建浮层。"""
        if self.panel:
            self.panel.hide()
            self.panel.destroy()
        self.panel = ClipboardPanel(self)
        self._panel_visible = False

    def preview_panel(self):
        """设置窗口打开期间在左侧显示面板预览，不抢焦点、不启用点外收起。"""
        if not self.panel:
            return
        self.listener.set_panel_xid(0)
        self.panel.move(40, 120)
        self.panel.show_all()
        self.panel.refresh()

    def on_settings_closed(self):
        self.settings_open = False
        if self.panel:
            self.panel.hide()
        self._panel_visible = False

    def open_settings(self):
        if self._panel_visible:
            self.hide_panel()
        if self.settings_win and self.settings_win.get_visible():
            self.settings_win.present()
            return
        self.settings_open = True
        self.settings_win = SettingsWindow(self)
        self.preview_panel()

    def on_settings_saved(self, old_hotkey):
        hotkey = self.config.get("hotkey")
        if hotkey != old_hotkey:
            self.listener.rebind(hotkey)
            if not self.listener.grab_ok:
                _notify("Win10风格剪贴板 for KYLIN", self.listener.grab_error)
        sync_autostart(self.config.get("autostart"))
        self.store.prune()
        if self.panel:
            self.panel.refresh()

    def quit(self):
        self.stop()
        self.app.quit()


def run_check():
    print("Win10风格剪贴板 for KYLIN 版本:", __version__)
    print("会话类型:", os.environ.get("XDG_SESSION_TYPE", "未知"))
    print("显示:", os.environ.get("DISPLAY", "无"))
    wid, wm_class, title = x11.get_focus_window_info()
    print("当前焦点窗口:", wid, wm_class, title)
    cfg = Config()
    print("配置:", cfg.path)
    print("热键:", cfg.get("hotkey"), "历史上限:", cfg.get("max_items"),
          "持久化:", cfg.get("persist"), "隐私模式:", cfg.get("privacy_mode"))
    store = HistoryStore(cfg)
    print("存储:", store.stats())
    store.close()
    listener = x11.X11Listener(cfg.get("hotkey"))
    listener.start()
    import time
    time.sleep(0.3)
    print("热键抓取:", "成功" if listener.grab_ok else "失败 - " + listener.grab_error)
    print("XFixes 剪贴板监听:", "可用" if listener.selection_ok else "不可用")
    listener.stop()
    return 0


def run_selftest():
    """运行时功能探针：向真实剪贴板注入标记载荷，验证守护进程端到端捕获无损。

    专治静态分析与单元测试都无法发现的"采集静默停摆"类故障
    （如属主进程退出导致 _busy 卡死、后台线程静默死亡）。
    注意：会临时占用剪贴板约 6 秒，并在通过后清理测试条目。
    """
    import time

    marker = "winv-selfcheck-probe-%d" % int(time.time())
    print("Win10风格剪贴板 for KYLIN 运行时自检")
    cfg = Config()
    if not cfg.get("persist"):
        print("SKIP：当前为非持久化模式，无法核验落库结果")
        return 0
    store = HistoryStore(cfg)

    rtf = b"{\\rtf1\\ansi\\deff0 SelfTest \\b OK}"
    item = {"kind": "rich", "text": marker, "html": b"<b>selftest</b>", "image": b"",
            "files": [], "source_app": "selftest",
            "targets": {"UTF8_STRING": marker.encode(),
                        "text/html": b"<b>selftest</b>", "text/rtf": rtf}}
    result = set_clipboard_item(item)
    print("探针注入:", "成功" if result else "失败")
    found = None
    deadline = time.time() + 8
    while time.time() < deadline:
        for it in store.list_items():
            if it.get("text") == marker or it["targets"].get("UTF8_STRING") == marker.encode():
                found = it
                break
        if found:
            break
        time.sleep(0.3)
    if not found:
        print("FAIL：8 秒内守护进程未捕获探针 —— 采集链路已停摆，请重启守护进程")
        store.close()
        return 1
    ok = (found["targets"].get("text/rtf") == rtf
          and found["targets"].get("text/html") == b"<b>selftest</b>"
          and found["targets"].get("UTF8_STRING") == marker.encode())
    print("捕获延迟与字节校验:", "PASS（全部格式字节一致）" if ok else "FAIL（字节不一致）")
    store.delete_item(found["id"])
    print("探针条目已清理；剪贴板当前为探针内容，可从历史面板取回原内容")
    store.close()
    return 0 if ok else 1


def main(argv=None):
    argv = argv if argv is not None else sys.argv
    if "--version" in argv:
        print(__version__)
        return 0
    if "--check" in argv:
        return run_check()
    if "--selftest" in argv:
        return run_selftest()

    app = Gtk.Application(application_id=APP_ID)
    controller = {"obj": None}

    def on_activate(application):
        if controller["obj"] is None:
            controller["obj"] = WinVController(app).start()
            application.hold()  # 常驻守护，直到显式退出
        else:
            controller["obj"].toggle_panel()

    app.connect("activate", on_activate)
    try:
        return app.run(argv)
    except KeyboardInterrupt:
        if controller["obj"]:
            controller["obj"].stop()
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
