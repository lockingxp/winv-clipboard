#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Win10风格剪贴板 for KYLIN —— 主入口与控制器。

用法：
    /usr/bin/python3 winv/main.py            # 启动常驻守护进程（单实例）
    /usr/bin/python3 winv/main.py --toggle   # 唤起/收起面板（已有实例时自动转发）
    /usr/bin/python3 winv/main.py --show     # 唤出面板（已有实例时自动转发）
    /usr/bin/python3 winv/main.py --check    # 环境自检
"""

import contextlib
import os
import shutil
import signal
import subprocess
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

from . import __version__, control, desktop_hotkey, x11
from .clipboard import ClipboardMonitor, set_clipboard_item
from .config import DATA_DIR, Config
from .store import HistoryStore
from .ui import ClipboardPanel, SettingsWindow, TrayIcon, apply_css

APP_ID = "cn.kylin.winvclipboard"
WM_CLASS = "winv-clipboard"  # 与 desktop 的 StartupWMClass 一致，避免任务栏齿轮/图标分裂
AUTOSTART_PATH = os.path.expanduser("~/.config/autostart/winv-clipboard.desktop")
SYSTEMD_UNIT_DIR = os.path.expanduser("~/.config/systemd/user")
SERVICE_NAME = "winv-clipboard.service"
CONTROL_SOCKET = os.path.join(DATA_DIR, control.SOCKET_NAME)
# 桌面级热键动作脚本：ukui-settings-daemon 命中快捷键后执行它
ACTION_SCRIPT = os.path.join(DATA_DIR, "winv-clipboard-show.sh")
# 守护进程 PID 文件：动作脚本用它向守护进程发信号（毫秒级唤出）
PID_FILE = os.path.join(DATA_DIR, "daemon.pid")
# 动作脚本日志：用于核验桌面是否真的执行了动作
ACTION_LOG = os.path.join(DATA_DIR, "hotkey.log")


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
        "Icon=winv-clipboard\n"
        "StartupWMClass=%s\n"
        "X-GNOME-Autostart-enabled=true\n"
        "NoDisplay=true\n" % (script, WM_CLASS)
    )


def _run(cmd):
    """执行外部命令（失败静默）。cmd 全部由本模块以字面量列表拼装，不含外部输入。"""
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,  # noqa: S603
                       timeout=20, check=False)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def service_unit_path():
    return os.path.join(SYSTEMD_UNIT_DIR, SERVICE_NAME)


def service_installed():
    """是否已注册 systemd --user 服务。"""
    return os.path.exists(service_unit_path())


def install_service():
    """注册 systemd --user 服务：崩溃或被杀后自动重启，保证热键始终可用。

    X11 的全局热键依赖进程自身的 XGrabKey 抢占，进程不在时无人能接管按键；
    由 systemd 保活（Restart=always）可把「进程消失」窗口压到 2 秒以内。
    """
    if not shutil.which("systemctl"):
        return False
    script = os.path.abspath(os.path.join(os.path.dirname(__file__), "main.py"))
    unit = (
        "[Unit]\n"
        "Description=Win10 风格剪贴板 for KYLIN\n"
        "After=graphical-session.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        "ExecStart=/usr/bin/python3 %s\n"
        "Restart=always\n"
        "RestartSec=2\n"
        "RestartPreventExitStatus=0\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n" % script
    )
    try:
        os.makedirs(SYSTEMD_UNIT_DIR, exist_ok=True)
        with open(service_unit_path(), "w", encoding="utf-8") as f:
            f.write(unit)
    except OSError:
        return False
    _run(["systemctl", "--user", "daemon-reload"])
    _run(["systemctl", "--user", "enable", SERVICE_NAME])
    return True


def uninstall_service():
    """注销 systemd --user 服务。"""
    _run(["systemctl", "--user", "disable", SERVICE_NAME])
    try:
        if os.path.exists(service_unit_path()):
            os.unlink(service_unit_path())
    except OSError:
        pass
    _run(["systemctl", "--user", "daemon-reload"])


def sync_autostart(enabled):
    """登录自启：已注册 systemd 服务时走 systemd（可自动重启保活），
    否则退回 XDG autostart 方式。"""
    if service_installed():
        _run(["systemctl", "--user", "enable" if enabled else "disable", SERVICE_NAME])
        if enabled:
            _run(["systemctl", "--user", "restart", SERVICE_NAME])
        if os.path.exists(AUTOSTART_PATH):
            try:
                os.unlink(AUTOSTART_PATH)
            except OSError:
                pass
        return
    os.makedirs(os.path.dirname(AUTOSTART_PATH), exist_ok=True)
    if enabled:
        with open(AUTOSTART_PATH, "w", encoding="utf-8") as f:
            f.write(_autostart_desktop())
    elif os.path.exists(AUTOSTART_PATH):
        os.unlink(AUTOSTART_PATH)


def write_action_script():
    """生成桌面级热键动作脚本，返回其绝对路径（失败返回空串）。

    ukui-settings-daemon 命中桌面快捷键后会执行这个脚本。脚本优先用
    SIGUSR1 直接通知守护进程显示面板（毫秒级，无需拉起新进程）；
    守护进程不在时才冷启动本程序（这正是「Win+V 从零呼出」的关键路径）。
    """
    script = os.path.abspath(os.path.join(os.path.dirname(__file__), "main.py"))
    body = (
        "#!/bin/sh\n"
        "# Win10 风格剪贴板 for KYLIN —— 桌面级热键动作\n"
        "# 由 ukui-settings-daemon 在命中 Win+V 时调用；请勿手工修改\n"
        "LOG='%s'\n"
        "PIDFILE='%s'\n"
        "printf '%%s action\\n' \"$(date '+%%F %%T')\" >> \"$LOG\" 2>/dev/null\n"
        "if [ -r \"$PIDFILE\" ]; then\n"
        "  PID=$(cat \"$PIDFILE\" 2>/dev/null)\n"
        "  if [ -n \"$PID\" ] && kill -USR1 \"$PID\" 2>/dev/null; then\n"
        "    printf '%%s forwarded pid=%%s\\n' \"$(date '+%%F %%T')\" \"$PID\" >> \"$LOG\" 2>/dev/null\n"
        "    exit 0\n"
        "  fi\n"
        "fi\n"
        "printf '%%s cold-start\\n' \"$(date '+%%F %%T')\" >> \"$LOG\" 2>/dev/null\n"
        "exec /usr/bin/python3 %s --show\n"
        % (ACTION_LOG, PID_FILE, script)
    )
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(ACTION_SCRIPT, "w", encoding="utf-8") as f:
            f.write(body)
        os.chmod(ACTION_SCRIPT, 0o755)  # noqa: S103 —— 动作脚本必须可执行
        return ACTION_SCRIPT
    except OSError:
        return ""


def write_pid_file():
    """写守护进程 PID 文件（供桌面动作脚本发信号）。"""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(PID_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    except OSError:
        return False


def remove_pid_file():
    try:
        if os.path.exists(PID_FILE):
            os.unlink(PID_FILE)
    except OSError:
        pass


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
        self.control_server = None
        self.desktop_binding = None
        self.desktop_action = ""
        self.running = False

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
        self.control_server = control.ControlServer(CONTROL_SOCKET, self._on_control_command)
        if not self.control_server.start():
            # 已有实例在运行（控制套接字被占用），交由 GApplication 转发
            sys.stderr.write("[winv] 已有实例在运行，本次启动退出\n")
            self.running = False
            self.app.quit()
            return self
        self.running = True
        write_pid_file()
        self._setup_desktop_hotkey()
        self.listener.start()
        if not self.listener.grab_ok and self.listener.grab_error:
            sys.stderr.write("[winv] %s\n" % self.listener.grab_error)
            if self.config.get("notify"):
                _notify("Win10风格剪贴板 for KYLIN", self.listener.grab_error)
        # 采集启动时系统剪贴板已有内容
        GLib.timeout_add(400, lambda: (self.monitor.capture_now(), False)[1])
        # 主动内容轮询：兼容 UKUI 剪贴板代理固定 owner（对齐 Rust 复刻版）
        self.monitor.start_polling()
        return self

    def stop(self):
        self.monitor.stop_polling()
        self.listener.stop()
        if self.control_server:
            self.control_server.stop()
        remove_pid_file()
        self.store.close()

    def on_hotkey_signal(self):
        """桌面动作脚本通过 SIGUSR1 请求唤出面板（毫秒级响应）。"""
        GLib.idle_add(self._show_panel_idle)

    # ---------- 桌面级热键（冷启动） ----------

    def _setup_desktop_hotkey(self):
        """把全局热键交给桌面会话接管，使 Win+V 支持从零呼出。

        ukui-settings-daemon 常驻于桌面会话，会自行抢占 dconf 里登记的
        快捷键并启动我们的动作脚本；因此即使本守护进程没在运行，
        按 Win+V 依然能把程序拉起来（Windows 上的 clipboard history 同理）。
        """
        self.desktop_action = ""
        if not self.config.get("hotkey_desktop"):
            self.listener.desktop_owner = False
            return
        if not desktop_hotkey.available():
            return
        action = write_action_script()
        if not action:
            return
        index = desktop_hotkey.install(self.config.get("hotkey"), action)
        if index is None:
            return
        self.desktop_binding = index
        self.desktop_action = action
        # 桌面可能即将抢占该组合，本进程不要重复抢占（重复抢占会触发 BadAccess）
        self.listener.desktop_owner = True

    def _sync_desktop_hotkey(self):
        """热键或接管开关变更后，同步桌面级绑定。"""
        if not self.config.get("hotkey_desktop"):
            if self.desktop_action:
                desktop_hotkey.remove(self.desktop_action)
            self.desktop_binding = None
            self.desktop_action = ""
            self.listener.desktop_owner = False
            return
        self._setup_desktop_hotkey()

    def desktop_hotkey_state(self):
        """返回 (是否由桌面接管, 状态说明)，供设置窗口展示。"""
        if not self.config.get("hotkey_desktop"):
            return False, "应用内抓取（进程退出后热键失效）"
        if self.desktop_binding is None:
            return False, "桌面接管未生效（ukui-settings-daemon 不可用）"
        if self.listener.hotkey_by_desktop:
            return True, "桌面接管（Win+V 可从零呼出）"
        return True, "桌面接管待生效（桌面进程稍后完成抢占）"

    # ---------- 热键与显隐 ----------

    def _on_hotkey(self):
        # Win+V 只负责唤出/刷新；收起由 Esc 或点击面板外触发
        GLib.idle_add(self._show_panel_idle)

    def _on_control_command(self, command):
        """处理来自 --toggle/--show 客户端的转发命令（子线程 → GTK 主循环）。"""
        if command == "toggle":
            GLib.idle_add(self.toggle_panel)
        elif command == "show":
            GLib.idle_add(self._show_panel_idle)
        elif command == "settings":
            GLib.idle_add(self.open_settings)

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
        # 桌面级绑定先行更新（热键变更时需要重新登记 dconf 条目）
        self._sync_desktop_hotkey()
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
    action = write_action_script()
    binding = desktop_hotkey.to_ukui_binding(cfg.get("hotkey"))
    print("桌面级热键:", "支持" if desktop_hotkey.available() else "不支持（缺 dconf）",
          "| 写法:", binding or "无法解析")
    if action:
        print("桌面动作脚本:", action)
        print("桌面绑定登记:", "已登记" if desktop_hotkey.owns(cfg.get("hotkey"), action) else "未登记")
    print("控制套接字:", CONTROL_SOCKET,
          "（存在=守护进程在运行）" if os.path.exists(CONTROL_SOCKET) else "（不存在=未运行）")
    print("systemd 保活:", "已注册（进程退出后 2 秒内自动拉起）" if service_installed()
          else "未注册（建议执行 main.py --install-service）")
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
    if "--install-service" in argv:
        ok = install_service()
        print("systemd --user 服务已注册" if ok else "注册失败（缺少 systemctl）")
        if ok:
            _run(["systemctl", "--user", "restart", SERVICE_NAME])
        return 0 if ok else 1
    if "--uninstall-service" in argv:
        uninstall_service()
        print("systemd --user 服务已注销")
        return 0

    # --toggle / --show：已有守护进程则转发唤出；没有则冷启动并立即显示面板
    show_on_start = False
    if "--toggle" in argv:
        if control.send_command(CONTROL_SOCKET, "toggle"):
            return 0
        show_on_start = True
    elif "--show" in argv:
        if control.send_command(CONTROL_SOCKET, "show"):
            return 0
        show_on_start = True
    elif "--settings" in argv:
        if control.send_command(CONTROL_SOCKET, "settings"):
            return 0
        show_on_start = False

    # 锁定 X11 WM_CLASS 为 winv-clipboard（否则 Gtk.Application 用 argv[0] 的
    # basename "main.py"，导致 desktop 的 StartupWMClass 无法匹配运行实例）
    GLib.set_prgname(WM_CLASS)
    app = Gtk.Application(application_id=APP_ID)
    controller = {"obj": None}

    def _on_sigusr1(_signum, _frame):
        """桌面动作脚本（ukui-settings-daemon）发来的唤出请求。"""
        ctl = controller["obj"]
        if ctl is not None:
            ctl.on_hotkey_signal()

    with contextlib.suppress(ValueError, OSError):
        signal.signal(signal.SIGUSR1, _on_sigusr1)

    def on_activate(application):
        if controller["obj"] is None:
            ctl = WinVController(app).start()
            controller["obj"] = ctl
            if not ctl.running:
                return
            application.hold()  # 常驻守护，直到显式退出
            if show_on_start:
                GLib.idle_add(ctl.show_panel)
        else:
            controller["obj"].toggle_panel()

    app.connect("activate", on_activate)
    try:
        # 只把程序名交给 Gtk.Application：其内置 GOption 解析器不认 --show/--toggle
        return app.run([argv[0] if argv else sys.argv[0]])
    except KeyboardInterrupt:
        if controller["obj"]:
            controller["obj"].stop()
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
