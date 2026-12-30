#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多格式剪贴板采集与原格式粘回（GTK3 Clipboard + X11）。

采集策略：
  - 通过 request_targets 动态发现源应用公布的全部 target，
    排除控制类 target 后按原始字节全量采集（含 text/rtf、
    application/x-qt-mime-raw-data、application/x-openoffice-*、
    text/html、CF_HTML 等效格式等），支持 WPS/Office 复杂排版。
  - 不存在于 X11 的 Windows OLE 复合文档无需自行实现：源应用以自有
    MIME/私有格式承载对象与排版，本模块只做字节级无损透传，粘回时
    由目标应用自行选择它认识的格式（与 CopyQ 一致）。
粘回策略：按条目的原始 targets 声明 Gtk.Clipboard.set_with_data，
          使目标应用请求哪种格式就原样提供哪种格式，随后 XTest 注入 Ctrl+V。
"""

import codecs
import contextlib
import ctypes
import time
import urllib.parse
from typing import Any, Dict, List

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

# PyGObject 未暴露 gtk_clipboard_set_with_data，使用 ctypes 直通 libgtk-3 /
# libgdk-3，以便按原始 targets 精确提供多格式数据（原格式粘回的关键）。
_gtk = ctypes.CDLL("libgtk-3.so.0")
_gdk = ctypes.CDLL("libgdk-3.so.0")


class _GtkTargetEntry(ctypes.Structure):
    _fields_ = [("target", ctypes.c_char_p), ("flags", ctypes.c_uint), ("info", ctypes.c_uint)]


_GET_FUNC = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p)
_CLEAR_FUNC = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)

_gdk.gdk_atom_intern.restype = ctypes.c_ulong
_gdk.gdk_atom_intern.argtypes = [ctypes.c_char_p, ctypes.c_int]
_gdk.gdk_atom_name.restype = ctypes.c_char_p
_gdk.gdk_atom_name.argtypes = [ctypes.c_ulong]
_gtk.gtk_clipboard_get.restype = ctypes.c_void_p
_gtk.gtk_clipboard_get.argtypes = [ctypes.c_ulong]
_gtk.gtk_clipboard_set_with_data.restype = ctypes.c_int
_gtk.gtk_clipboard_set_with_data.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(_GtkTargetEntry), ctypes.c_uint,
    _GET_FUNC, _CLEAR_FUNC, ctypes.c_void_p,
]
_gtk.gtk_clipboard_set_can_store.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
_gtk.gtk_clipboard_store.argtypes = [ctypes.c_void_p]
_gtk.gtk_selection_data_get_target.restype = ctypes.c_ulong
_gtk.gtk_selection_data_get_target.argtypes = [ctypes.c_void_p]
_gtk.gtk_selection_data_set.argtypes = [
    ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
]

_CURRENT_TARGETS: Dict[str, bytes] = {}
_KEEPALIVE: List[Any] = []  # 保持 C 回调闭包存活，防止 GC 造成悬空函数指针

# 按优先级排列的采集目标（用于摘要/分类/缩略图）
TEXT_TARGETS = [
    "UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "STRING", "TEXT",
]
HTML_TARGETS = ["text/html;charset=utf-8", "text/html", "application/x-moz-html"]
IMAGE_TARGETS = ["image/png", "image/bmp", "image/jpeg", "image/gif", "image/tiff", "image/webp"]
FILE_TARGETS = ["text/uri-list", "x-special/gnome-copied-files", "application/x-kde-cutselection"]
ALL_TARGETS = TEXT_TARGETS + HTML_TARGETS + IMAGE_TARGETS + FILE_TARGETS

# X11 控制类 target：仅用于协商，不含内容，采集/写回时排除
CONTROL_TARGETS = {
    "TARGETS", "TIMESTAMP", "MULTIPLE", "SAVE_TARGETS", "CLIPBOARD_MANAGER",
    "ATOM", "ATOM_PAIR", "CLIPBOARD", "PRIMARY", "SECONDARY",
}
# 已知富文本/专有格式前缀（用于归类为 rich，触发复杂排版保真）
RICH_TARGET_PREFIXES = (
    "text/rtf", "application/rtf", "text/html", "application/x-qt-mime-raw-data",
    "application/x-openoffice", "application/x-kword", "application/x-moz",
    "application/vnd.oasis.opendocument", "text/richtext", "text/enriched",
)
# 单条采集的字节保护上限（避免极端专有格式导致内存膨胀）
MAX_TOTAL_FORMAT_BYTES = 32 * 1024 * 1024


def _atom_name(atom):
    try:
        return atom.name()
    except Exception:
        return ""


def _pixbuf_to_png(pixbuf):
    ok, data = pixbuf.save_to_bufferv("png", [], [])
    return data if ok else b""


_TEXT_PRIORITY = {
    "UTF8_STRING": 4,
    "text/plain;charset=utf-8": 3,
    "text/plain": 2,
    "STRING": 1,
    "TEXT": 1,
}


def _uri_to_path(uri):
    try:
        return urllib.parse.unquote(urllib.parse.urlparse(uri).path)
    except Exception:
        return uri


def classify(payload):
    """根据采集到的原始格式判定 Win10 卡片类型。"""
    targets = payload.get("targets") or {}
    image = payload.get("image") or b""
    files = payload.get("files") or []
    text = (payload.get("text") or "").strip()

    if image:
        return "image"
    if files:
        if len(files) == 1 and (files[0].startswith("http://") or files[0].startswith("https://")):
            return "link"
        return "file"
    if text.startswith("http://") or text.startswith("https://"):
        return "link"
    if any(t.startswith("text/html") for t in targets):
        return "rich"
    if any(t == p or t.startswith(p) for t in targets for p in RICH_TARGET_PREFIXES):
        return "rich"
    return "text"


def is_excluded(source_app, exclude_apps):
    if not source_app or not exclude_apps:
        return False
    low = source_app.lower()
    return any(pat and pat.lower() in low for pat in exclude_apps)


class ClipboardMonitor:
    """异步采集 CLIPBOARD 多格式内容，避免阻塞 GTK 主循环。"""

    def __init__(self, config, store, on_capture=None, on_error=None):
        self.config = config
        self.store = store
        self.on_capture = on_capture
        self.on_error = on_error
        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self._debounce_id = 0
        self._self_write_fp = ""
        self._self_write_ts = 0.0
        self._busy = False
        self._awaiting_targets = False  # 已发起 request_targets 但回调未返回
        self._watchdog_id = 0
        self._poll_id = 0  # 主动内容轮询 GLib source id

    def _report_error(self, context, exc):
        if self.on_error:
            with contextlib.suppress(Exception):
                self.on_error(context, exc)

    def mark_self_write(self, payload):
        """标记由本程序写回剪贴板的内容，避免自身粘贴污染历史。"""
        self._self_write_fp = self.store.fingerprint(payload)
        self._self_write_ts = time.time()

    def on_selection_change(self, owner, timestamp):
        GLib.idle_add(self._schedule_capture)

    def _schedule_capture(self):
        if self._debounce_id:
            GLib.source_remove(self._debounce_id)
        self._debounce_id = GLib.timeout_add(70, self._do_capture)

    def start_polling(self):
        """启动主动内容轮询：兼容 UKUI 剪贴板代理长期持有固定 owner（owner 不变时复制仍入库）。"""
        self.stop_polling()
        delay = max(500, int(self.config.get("poll_ms") or 3000))
        self._poll_id = GLib.timeout_add(delay, self._poll_fire)

    def stop_polling(self):
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0

    def _poll_fire(self):
        self._poll_id = 0
        if not self._busy:
            self.capture_now(poll=True)
        delay = max(500, int(self.config.get("poll_ms") or 3000))
        self._poll_id = GLib.timeout_add(delay, self._poll_fire)
        return False

    def capture_now(self, source_app="", title="", poll=False):
        """同步发起一次采集（须在 GTK 主线程调用），返回 True 表示已发起。

        poll=True 表示主动轮询触发：相同内容不刷新排序，避免轮询抖动历史顺序。
        """
        if self._busy:
            return False
        self._busy = True
        self._awaiting_targets = True
        try:
            self.clipboard.request_targets(self._on_targets, (source_app, title, poll))
        except Exception as exc:
            self._busy = False
            self._awaiting_targets = False
            self._report_error("剪贴板采集启动失败", exc)
            return False
        # 看门狗：若属主进程在回调前退出导致 request_targets 永不返回，
        # 强制释放 _busy 并显式通知，避免采集通道永久卡死（静默停摆）。
        if self._watchdog_id:
            GLib.source_remove(self._watchdog_id)
        delay = max(50, int(self.config.get("watchdog_ms") or 3200))
        self._watchdog_id = GLib.timeout_add(delay, self._watchdog_fire)
        return True

    def _watchdog_fire(self):
        self._watchdog_id = 0
        if self._busy and self._awaiting_targets:
            self._busy = False
            self._awaiting_targets = False
            self._report_error(
                "剪贴板采集超时", RuntimeError("剪贴板属主无响应，已跳过本次采集并恢复监听"))
        return False

    def _do_capture(self):
        self._debounce_id = 0
        from .x11 import get_focus_window_info
        _, source_app, title = get_focus_window_info()
        if not self.capture_now(source_app, title):
            # 上一轮采集未结束：稍后重试而不是静默丢弃（看门狗保证 _busy 一定会释放）
            self._debounce_id = GLib.timeout_add(150, self._do_capture)
        return False

    def _on_targets(self, clipboard, targets, n_targets, user_data):
        self._awaiting_targets = False
        if self._watchdog_id:
            GLib.source_remove(self._watchdog_id)
            self._watchdog_id = 0
        ud = user_data or ("", "", False)
        if len(ud) == 2:
            source_app, title, poll = ud[0], ud[1], False
        else:
            source_app, title, poll = ud
        avail = [_atom_name(a) for a in (targets or []) if _atom_name(a)]
        # 动态发现全部内容格式（含 WPS/Office 的 RTF、Qt/OOo 私有格式），
        # 仅排除 X11 协商控制目标；保留所有原始字节以便粘回时原样声明。
        if self.config.get("capture_all_formats"):
            wanted = [t for t in avail if t not in CONTROL_TARGETS]
            max_targets = int(self.config.get("max_targets") or 40)
            if len(wanted) > max_targets:
                # 已知标准格式优先，其余按字母序截断
                head = [t for t in wanted if t in ALL_TARGETS]
                tail = [t for t in wanted if t not in ALL_TARGETS][:max(0, max_targets - len(head))]
                wanted = head + tail
        else:
            wanted = [t for t in ALL_TARGETS if t in avail] if avail else []
        if not wanted:
            wanted = ["UTF8_STRING"]

        payload = {"targets": {}, "text": "", "html": b"", "image": b"", "files": [],
                   "source_app": source_app, "title": title}
        state = {"remaining": len(wanted), "done": False}

        def finish():
            if state["done"]:
                return
            state["done"] = True
            self._busy = False
            payload.pop("_text_pri", None)
            # 控制类 target 不入历史
            for ct in list(payload["targets"]):
                if ct in CONTROL_TARGETS:
                    payload["targets"].pop(ct, None)
            # 总字节保护：超限则按重要性保留（标准格式优先），丢弃过大私有格式
            cap = min(int(self.config.get("max_item_bytes") or MAX_TOTAL_FORMAT_BYTES),
                      MAX_TOTAL_FORMAT_BYTES)
            total = sum(len(v) for v in payload["targets"].values() if isinstance(v, bytes))
            if total > cap:
                for name in sorted(payload["targets"],
                                   key=lambda k: (k not in ALL_TARGETS, k)):
                    val = payload["targets"][name]
                    if isinstance(val, bytes) and total > cap:
                        total -= len(val)
                        payload["targets"].pop(name, None)
            # 空内容不入历史：所有 target 被过滤或读取为空时，避免渲染出
            # 只有图钉/叉号的灰底空白条目（对齐 Rust store_captured 的 data.is_empty()）
            has_content = (
                bool((payload.get("text") or "").strip())
                or bool(payload.get("html"))
                or bool(payload.get("image"))
                or bool(payload.get("files"))
                or any(bool(v) for v in (payload.get("targets") or {}).values())
            )
            if not has_content:
                return
            payload["kind"] = classify(payload)
            if is_excluded(payload["source_app"], self.config.get("exclude_apps")):
                return
            if self.config.get("privacy_mode"):
                return
            if (self._self_write_fp and time.time() - self._self_write_ts < 2.0
                    and self.store.fingerprint(payload) == self._self_write_fp):
                return
            item_id, action = self.store.add(payload, allow_reorder=not poll)
            if self.on_capture:
                self.on_capture(item_id, action, payload)

        # 请求超时保护，避免目标应用无响应时卡住采集（多格式需更长窗口）
        GLib.timeout_add(2500, lambda: (finish(), False)[1])

        for target in wanted:
            clipboard.request_contents(
                Gdk.Atom.intern(target, False),
                self._on_content,
                (target, payload, state, finish),
            )

    def _on_content(self, clipboard, selection_data, user_data):
        target, payload, state, finish = user_data
        try:
            if selection_data is None:
                return
            data = selection_data.get_data() or b""
            if not data:
                return
            payload["targets"][target] = data

            if target in TEXT_TARGETS:
                pri = _TEXT_PRIORITY.get(target, 0)
                if pri > payload.get("_text_pri", 0):
                    txt = None
                    with contextlib.suppress(Exception):
                        txt = selection_data.get_text()
                    if txt is None:
                        txt = data.decode("utf-8", "replace")
                    if target == "STRING" and "\\u" in txt:
                        with contextlib.suppress(Exception):
                            txt = codecs.decode(txt, "unicode_escape")
                    payload["text"] = txt
                    payload["_text_pri"] = pri

            elif target in HTML_TARGETS and not payload["html"] and data:
                payload["html"] = data

            elif target in IMAGE_TARGETS and not payload["image"]:
                if self.config.get("capture_images"):
                    png = b""
                    try:
                        if target == "image/png":
                            png = data
                        else:
                            pixbuf = selection_data.get_pixbuf()
                            if pixbuf:
                                png = _pixbuf_to_png(pixbuf)
                    except Exception:
                        png = b""
                    if png and len(png) <= self.config.get("max_image_bytes"):
                        payload["image"] = png
                        # 保留原始图片格式字节（如 image/jpeg），另补 image/png 作为通用回退
                        payload["targets"].setdefault("image/png", png)

            elif target in FILE_TARGETS and not payload["files"] and self.config.get("capture_files"):
                raw = data.decode("utf-8", "replace")
                uris = [u.strip() for u in raw.replace("\r\n", "\n").split("\n") if u.strip()]
                payload["files"] = uris
        finally:
            state["remaining"] -= 1
            if state["remaining"] <= 0:
                finish()


def set_clipboard_item(item):
    """按原始 targets 声明数据，供粘贴到任意应用时原格式取回。"""
    targets = {k: v for k, v in (item.get("targets") or {}).items() if k not in CONTROL_TARGETS}
    text = item.get("text") or ""

    # 仅在原始 targets 缺失该格式时补充，避免覆盖源应用（WPS/Office）的原始字节；
    # 已采集的 text/html、text/rtf、application/x-qt-mime-raw-data 等原样透传。
    if text:
        for name in TEXT_TARGETS:
            targets.setdefault(name, text.encode("utf-8"))
    if item.get("html"):
        for name in HTML_TARGETS:
            targets.setdefault(name, item["html"])
    if item.get("image"):
        targets.setdefault("image/png", item["image"])
    if item.get("files"):
        targets.setdefault("text/uri-list", ("\r\n".join(item["files"]) + "\r\n").encode("utf-8"))

    if not targets:
        targets = {"UTF8_STRING": b""}

    # 清理旧的回调数据缓存，保持全局引用存活
    _CURRENT_TARGETS.clear()
    _CURRENT_TARGETS.update(targets)

    def provide(clipboard, selection_data, info, user_data):
        atom = _gtk.gtk_selection_data_get_target(selection_data)
        raw_name = _gdk.gdk_atom_name(atom)
        name = raw_name.decode("utf-8", "replace") if raw_name else ""
        value = _CURRENT_TARGETS.get(name)
        if value is None:
            return
        if isinstance(value, str):
            value = value.encode("utf-8")
        buf = ctypes.create_string_buffer(value)
        _gtk.gtk_selection_data_set(selection_data, atom, 8, buf, len(value))

    def clear(clipboard, user_data):
        _CURRENT_TARGETS.clear()

    get_ref = _GET_FUNC(provide)
    clear_ref = _CLEAR_FUNC(clear)
    _KEEPALIVE[:] = [get_ref, clear_ref]
    entries = (_GtkTargetEntry * len(targets))(
        *[_GtkTargetEntry(k.encode("utf-8"), 0, i) for i, k in enumerate(targets)]
    )
    clipboard_atom = _gdk.gdk_atom_intern(b"CLIPBOARD", 0)
    ptr = _gtk.gtk_clipboard_get(clipboard_atom)
    ok = _gtk.gtk_clipboard_set_with_data(ptr, entries, len(targets), get_ref, clear_ref, None)
    if ok:
        _gtk.gtk_clipboard_set_can_store(ptr, None, 0)
        _gtk.gtk_clipboard_store(ptr)
    return targets
