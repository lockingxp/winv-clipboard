#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""X11 底层封装（零第三方依赖，ctypes 直通 libX11 / libXfixes / libXtst）。

职责：
1. XGrabKey 全局热键（默认 Super+V，自动兼容 NumLock/CapsLock）
2. XFixesSelectSelectionInput 精确监听 CLIPBOARD owner 变化
3. 记录唤起面板前的焦点窗口及其 WM_CLASS（用于排除应用 / 焦点恢复）
4. XTest 注入 Ctrl+V，将条目原格式粘回原窗口

仅支持 X11 会话；Wayland 下调用方应降级为"写入剪贴板后由用户自行 Ctrl+V"。
"""

import contextlib
import ctypes
import ctypes.util
import threading
import time
from typing import List

_x11 = ctypes.CDLL("libX11.so.6")
_xfixes = ctypes.CDLL("libXfixes.so.3")
_xtst = ctypes.CDLL("libXtst.so.6")

Display = ctypes.c_void_p
Window = ctypes.c_ulong
Atom = ctypes.c_ulong
XID = ctypes.c_ulong
Bool = ctypes.c_int
Status = ctypes.c_int
KeyCode = ctypes.c_uint

# X11 常量
KeyPress = 2
KeyRelease = 3
ButtonPress = 4
ButtonPressMask = 1 << 2
GrabModeSync = 0
GrabModeAsync = 1
CurrentTime = 0
PropModeReplace = 0
Success = 0

ShiftMask = 1 << 0
LockMask = 1 << 1
ControlMask = 1 << 2
Mod1Mask = 1 << 3
Mod2Mask = 1 << 4
Mod3Mask = 1 << 5
Mod4Mask = 1 << 6
Mod5Mask = 1 << 7
AnyModifier = 1 << 15

# XFixes 常量
XFixesSelectionNotify = 0
XFixesSelectionNotifyMask = 1 << 0

# X 协议错误码
BadAccess = 10  # 资源/按键已被其它客户端占用（XGrabKey 抢占失败时抛出）

# XEvent 联合体在 64 位平台为 192 字节（long pad[24]）
class XEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("pad", ctypes.c_long * 24)]


class XAnyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", Display),
        ("window", Window),
    ]


class XKeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", Display),
        ("window", Window),
        ("root", Window),
        ("subwindow", Window),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


# XButtonEvent 与 XKeyEvent 字段布局一致（末字段 detail 复用 keycode 位置）
XButtonEvent = XKeyEvent


class XErrorEvent(ctypes.Structure):
    """X11 错误事件。

    字段顺序必须与 Xproto.h 完全一致：type / display / resourceid / serial /
    error_code / request_code / minor_code。error_code 位于偏移 32，
    写错顺序会读到 serial 而非错误码（曾导致 BadAccess 判定失真）。
    """
    _fields_ = [
        ("type", ctypes.c_int),
        ("display", Display),
        ("resourceid", XID),
        ("serial", ctypes.c_ulong),
        ("error_code", ctypes.c_ubyte),
        ("request_code", ctypes.c_ubyte),
        ("minor_code", ctypes.c_ubyte),
    ]


class XFixesSelectionNotifyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", Display),
        ("window", Window),
        ("subtype", ctypes.c_int),
        ("owner", Window),
        ("selection", Atom),
        ("timestamp", ctypes.c_ulong),
        ("selection_timestamp", ctypes.c_ulong),
    ]


ErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, Display, ctypes.POINTER(XErrorEvent))

# 函数原型
_x11.XOpenDisplay.restype = Display
_x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
_x11.XCloseDisplay.restype = ctypes.c_int
_x11.XCloseDisplay.argtypes = [Display]
_x11.XDefaultRootWindow.restype = Window
_x11.XDefaultRootWindow.argtypes = [Display]
_x11.XStringToKeysym.restype = ctypes.c_ulong
_x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
_x11.XKeysymToKeycode.restype = KeyCode
_x11.XKeysymToKeycode.argtypes = [Display, ctypes.c_ulong]
_x11.XGrabKey.restype = ctypes.c_int
_x11.XGrabKey.argtypes = [Display, ctypes.c_int, ctypes.c_uint, Window, Bool, ctypes.c_int, ctypes.c_int]
_x11.XUngrabKey.restype = ctypes.c_int
_x11.XUngrabKey.argtypes = [Display, ctypes.c_int, ctypes.c_uint, Window]
_x11.XNextEvent.restype = ctypes.c_int
_x11.XNextEvent.argtypes = [Display, ctypes.POINTER(XEvent)]
_x11.XPending.restype = ctypes.c_int
_x11.XPending.argtypes = [Display]
_x11.XInternAtom.restype = Atom
_x11.XInternAtom.argtypes = [Display, ctypes.c_char_p, Bool]
_x11.XGetAtomName.restype = ctypes.c_char_p
_x11.XGetAtomName.argtypes = [Display, Atom]
_x11.XFree.argtypes = [ctypes.c_void_p]
_x11.XGetInputFocus.restype = ctypes.c_int
_x11.XGetInputFocus.argtypes = [Display, ctypes.POINTER(Window), ctypes.POINTER(ctypes.c_int)]
_x11.XSetInputFocus.restype = ctypes.c_int
_x11.XSetInputFocus.argtypes = [Display, Window, ctypes.c_int, ctypes.c_ulong]
_x11.XSelectInput.restype = ctypes.c_int
_x11.XSelectInput.argtypes = [Display, Window, ctypes.c_long]
_x11.XGetWindowProperty.restype = ctypes.c_int
_x11.XGetWindowProperty.argtypes = [
    Display, Window, Atom, ctypes.c_long, ctypes.c_long, Bool, Atom,
    ctypes.POINTER(Atom), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
    ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
]
_x11.XInitThreads.restype = ctypes.c_int
_x11.XInitThreads.argtypes = []
_x11.XQueryTree.restype = Bool
_x11.XQueryTree.argtypes = [
    Display, Window, ctypes.POINTER(Window), ctypes.POINTER(Window),
    ctypes.POINTER(ctypes.POINTER(Window)), ctypes.POINTER(ctypes.c_uint),
]
_x11.XFlush.restype = ctypes.c_int
_x11.XFlush.argtypes = [Display]
_x11.XSync.restype = ctypes.c_int
_x11.XSync.argtypes = [Display, Bool]
_x11.XSetErrorHandler.restype = ctypes.c_void_p
_x11.XSetErrorHandler.argtypes = [ErrorHandler]

_xfixes.XQueryExtension.restype = Bool
_xfixes.XQueryExtension.argtypes = [
    Display, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int),
    ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
]
_xfixes.XFixesSelectSelectionInput.restype = None
_xfixes.XFixesSelectSelectionInput.argtypes = [Display, Window, Atom, ctypes.c_ulong]

_xtst.XTestFakeKeyEvent.restype = Status
_xtst.XTestFakeKeyEvent.argtypes = [Display, ctypes.c_uint, Bool, ctypes.c_ulong]


# 多线程 Xlib 必须初始化线程支持，且须在任何 XOpenDisplay 之前
_x11.XInitThreads()

# 全局 X 错误记录：模块级错误处理器不再静默吞掉错误，
# 否则 XGrabKey 抢占失败（BadAccess）等异步错误完全不可见。
_x11_errors: List[int] = []


def _record_x11_error(_dpy, err):
    """全局 X 错误处理器：记录错误码（保留最近 32 条）后返回。"""
    try:
        _x11_errors.append(int(err.contents.error_code))
        del _x11_errors[:-32]
    except Exception:  # pragma: no cover - 处理器本身不允许抛异常
        pass
    return 0


# 保持回调存活
_error_handler_ref = ErrorHandler(_record_x11_error)
_x11.XSetErrorHandler(_error_handler_ref)

# 修饰键名映射
_MODIFIERS = {
    "Super": Mod4Mask, "Meta": Mod4Mask, "Win": Mod4Mask, "Command": Mod4Mask,
    "Ctrl": ControlMask, "Control": ControlMask,
    "Alt": Mod1Mask, "Shift": ShiftMask,
}


def parse_hotkey(spec):
    """解析 'Super+V' / 'Ctrl+Alt+V' 为 (modifiers, keysym_name)。"""
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("空快捷键")
    mods = 0
    for p in parts[:-1]:
        if p not in _MODIFIERS:
            raise ValueError("不支持的修饰键: %s" % p)
        mods |= _MODIFIERS[p]
    return mods, parts[-1]


def format_hotkey(mods, keysym):
    """将修饰键掩码与键名格式化为中文显示文本。"""
    names = []
    if mods & ControlMask:
        names.append("Ctrl")
    if mods & Mod1Mask:
        names.append("Alt")
    if mods & ShiftMask:
        names.append("Shift")
    if mods & Mod4Mask:
        names.append("Win")
    names.append(keysym.upper() if len(keysym) == 1 else keysym)
    return "+".join(names)


def grab_hotkey(dpy, root, keycode, mods_list):
    """抢占一组 (keycode, modifiers) 组合。

    返回 (成功集合, 被占用集合)。

    注意：libX11 的 ``XGrabKey`` **恒返回 1**，不能用返回值判定成败；
    组合被其它客户端抢占时只会异步抛出 BadAccess(error_code=10)。
    因此这里逐个组合 grab + XSync，并用临时错误处理器捕获 BadAccess 判定占用。
    """
    captured = []

    def _handler(_dpy, err):
        captured.append(int(err.contents.error_code))
        return 0

    handler = ErrorHandler(_handler)
    ok_mods, busy_mods = set(), set()
    _x11.XSetErrorHandler(handler)
    try:
        for m in mods_list:
            captured.clear()
            _x11.XGrabKey(dpy, keycode, m, root, True, GrabModeAsync, GrabModeAsync)
            _x11.XSync(dpy, False)
            if BadAccess in captured:
                busy_mods.add(m)
            else:
                ok_mods.add(m)
    finally:
        _x11.XSetErrorHandler(_error_handler_ref)
    return ok_mods, busy_mods


def probe_grabbed(dpy, root, keycode, mods_list):
    """探测组合是否已被**其它客户端**抢占（不改变既有 grab 状态）。

    返回被占用的组合集合：尝试 grab 一次，成功说明空闲并立刻 ungrab
    （仅解除本次探测自己的抓取）；BadAccess 说明已被别的客户端占用。
    """
    captured = []

    def _handler(_dpy, err):
        captured.append(int(err.contents.error_code))
        return 0

    handler = ErrorHandler(_handler)
    busy = set()
    _x11.XSetErrorHandler(handler)
    try:
        for m in mods_list:
            captured.clear()
            _x11.XGrabKey(dpy, keycode, m, root, False, GrabModeAsync, GrabModeAsync)
            _x11.XSync(dpy, False)
            if BadAccess in captured:
                busy.add(m)
            else:
                _x11.XUngrabKey(dpy, keycode, m, root)
                _x11.XSync(dpy, False)
    finally:
        _x11.XSetErrorHandler(_error_handler_ref)
    return busy


def _get_xfixes_event_base(dpy):
    major = ctypes.c_int()
    first_event = ctypes.c_int()
    first_error = ctypes.c_int()
    ok = _xfixes.XQueryExtension(
        dpy, b"XFIXES", ctypes.byref(major), ctypes.byref(first_event), ctypes.byref(first_error)
    )
    return first_event.value if ok else None


def get_focus_window_info():
    """返回当前焦点窗口 (window_id, wm_class, title)。

    某些应用（如 GTK/Chromium）焦点落在其子窗口，需向上查询父窗口的 WM_CLASS。
    """
    dpy = _x11.XOpenDisplay(None)
    if not dpy:
        return (0, "", "")
    try:
        focus = Window()
        revert = ctypes.c_int()
        _x11.XGetInputFocus(dpy, ctypes.byref(focus), ctypes.byref(revert))
        wid = int(focus.value)
        if not wid or wid == 1:  # PointerRoot / None
            return (0, "", "")

        wm_class = ""
        title = ""
        cur = wid
        for _ in range(8):
            atom_type = Atom()
            format_ret = ctypes.c_int()
            nitems = ctypes.c_ulong()
            bytes_after = ctypes.c_ulong()
            def read_prop(win, atom_name, prop_type,
                          atype, fmt, count, remaining):
                atom = _x11.XInternAtom(dpy, atom_name, True)
                if not atom:
                    return None
                prop_out = ctypes.POINTER(ctypes.c_ubyte)()
                status = _x11.XGetWindowProperty(
                    dpy, win, atom, 0, 256, False, prop_type,
                    ctypes.byref(atype), ctypes.byref(fmt),
                    ctypes.byref(count), ctypes.byref(remaining),
                    ctypes.byref(prop_out),
                )
                if status != Success or not prop_out:
                    return None
                data = bytes(prop_out[:count.value])
                _x11.XFree(prop_out)
                return data.split(b"\0")[0].decode("utf-8", "replace") if data else ""

            any_type = _x11.XInternAtom(dpy, b"AnyPropertyType", True)
            if not wm_class:
                wm_class = read_prop(cur, b"WM_CLASS", any_type,
                                     atom_type, format_ret, nitems, bytes_after) or ""
            if not title:
                title = (read_prop(cur, b"_NET_WM_NAME", any_type,
                                   atom_type, format_ret, nitems, bytes_after)
                         or read_prop(cur, b"WM_NAME", any_type,
                                      atom_type, format_ret, nitems, bytes_after) or "")
            if wm_class and title:
                break

            root = Window()
            parent = Window()
            children = ctypes.POINTER(Window)()
            nchildren = ctypes.c_uint()
            if not _x11.XQueryTree(
                dpy, cur, ctypes.byref(root), ctypes.byref(parent),
                ctypes.byref(children), ctypes.byref(nchildren)
            ):
                break
            if children:
                _x11.XFree(children)
            if not parent.value or parent.value == root.value or parent.value == cur:
                break
            cur = parent.value
        return (wid, wm_class, title)
    finally:
        _x11.XCloseDisplay(dpy)


def set_focus_window(wid):
    """将焦点恢复到指定窗口（RevertToParent）。"""
    if not wid:
        return
    dpy = _x11.XOpenDisplay(None)
    if not dpy:
        return
    try:
        _x11.XSetInputFocus(dpy, wid, 1, CurrentTime)  # RevertToPointerRoot
        _x11.XFlush(dpy)
    finally:
        _x11.XCloseDisplay(dpy)


def inject_ctrl_v():
    """通过 XTest 注入 Ctrl+V，实现向原窗口原格式粘贴。"""
    dpy = _x11.XOpenDisplay(None)
    if not dpy:
        return False
    try:
        ctrl = _x11.XKeysymToKeycode(dpy, _x11.XStringToKeysym(b"Control_L"))
        v = _x11.XKeysymToKeycode(dpy, _x11.XStringToKeysym(b"v"))
        if not ctrl or not v:
            return False
        _xtst.XTestFakeKeyEvent(dpy, ctrl, True, CurrentTime)
        _xtst.XTestFakeKeyEvent(dpy, v, True, CurrentTime)
        _xtst.XTestFakeKeyEvent(dpy, v, False, CurrentTime)
        _xtst.XTestFakeKeyEvent(dpy, ctrl, False, CurrentTime)
        _x11.XSync(dpy, False)
        return True
    finally:
        _x11.XCloseDisplay(dpy)


class X11Listener:
    """后台 X11 监听线程：全局热键 + XFixes 选区变更。

    两条独立的 X 连接分别 grab key 与 select selection input，避免阻塞 GTK 主循环。
    """

    def __init__(self, hotkey="Super+V", on_hotkey=None, on_selection_change=None,
                 on_outside_click=None, on_error=None, desktop_owner=False):
        self.hotkey = hotkey
        self.on_hotkey = on_hotkey
        self.on_selection_change = on_selection_change
        self.on_outside_click = on_outside_click
        self.on_error = on_error
        # 是否存在桌面级（ukui-settings-daemon）绑定：存在时热键由桌面抢占，
        # 本进程只负责被桌面拉起，不重复抢占（重复抢占会触发 BadAccess）
        self.desktop_owner = desktop_owner
        self.hotkey_by_desktop = False
        self._stop = threading.Event()
        self._threads = []
        self.grab_ok = False
        self.grab_error = ""
        self.selection_ok = False
        self._panel_xid = 0  # 面板窗口 XID；0 表示面板未显示

    def _report_error(self, context, exc):
        if self.on_error:
            with contextlib.suppress(Exception):
                self.on_error(context, exc)

    def set_panel_xid(self, xid):
        """设置当前面板 XID，用于区分面板内点击与面板外点击。"""
        self._panel_xid = int(xid or 0)

    def start(self):
        t1 = threading.Thread(target=self._hotkey_loop, name="winv-hotkey", daemon=True)
        t1.start()
        self._threads.append(t1)
        t2 = threading.Thread(target=self._selection_loop, name="winv-selection", daemon=True)
        t2.start()
        self._threads.append(t2)
        t3 = threading.Thread(target=self._outside_click_loop, name="winv-outside-click", daemon=True)
        t3.start()
        self._threads.append(t3)
        return self

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=1.5)

    def rebind(self, hotkey):
        """热键重建：停止并重新 grab（在调用线程外异步重建）。"""
        self.hotkey = hotkey
        self._stop.set()
        for t in self._threads:
            t.join(timeout=1.5)
        self._stop.clear()
        self._threads.clear()
        self.start()

    def _hotkey_loop(self):
        """全局热键监听（XGrabKey 被动抓取）。

        注意 X11 语义：同一 (keycode, modifiers) 组合只允许一个客户端 grab。
        当桌面的 ukui-settings-daemon 已接管该组合（冷启动模式）时，
        本进程不再重复抢占，唤出请求改由桌面动作 -> SIGUSR1 通道送达。
        """
        self._grab_loop()

    # ---------- XGrabKey 兜底 ----------

    def _grab_loop(self):
        dpy = _x11.XOpenDisplay(None)
        if not dpy:
            self.grab_error = "无法连接 X 显示"
            return
        grabbed = False
        try:
            root = _x11.XDefaultRootWindow(dpy)
            mods, keysym = parse_hotkey(self.hotkey)
            keycode = _x11.XKeysymToKeycode(dpy, _x11.XStringToKeysym(keysym.encode("utf-8")))
            if not keycode:
                self.grab_error = "无法解析按键: %s" % keysym
                return
            grab_mods = {mods, mods | LockMask, mods | Mod2Mask, mods | LockMask | Mod2Mask}

            # 桌面级接管（冷启动路径）：桌面会话常驻并替我们抢占按键。
            # 此时本进程不重复抢占，唤出请求走「桌面动作 -> SIGUSR1」通道。
            if self.desktop_owner:
                deadline = time.time() + 8
                while time.time() < deadline and not self._stop.is_set():
                    if probe_grabbed(dpy, root, keycode, grab_mods):
                        self.hotkey_by_desktop = True
                        self.grab_ok = True
                        self.grab_error = ""
                        return
                    time.sleep(0.5)

            ok_mods, _busy_mods = grab_hotkey(dpy, root, keycode, grab_mods)
            if not ok_mods:
                self.grab_error = (
                    "热键 %s 已被其他程序占用（如 UKUI 智能剪切板），"
                    "可在设置中更换热键，或通过托盘图标唤出" % self.hotkey)
                return
            grabbed = True
            self.grab_ok = True
            self.grab_error = ""
            ev = XEvent()
            while not self._stop.is_set():
                if _x11.XPending(dpy) == 0:
                    time.sleep(0.03)
                    continue
                _x11.XNextEvent(dpy, ctypes.byref(ev))
                if ev.type == KeyPress:
                    key = ctypes.cast(ctypes.byref(ev), ctypes.POINTER(XKeyEvent)).contents
                    if key.keycode == keycode and self.on_hotkey:
                        self.on_hotkey()
        except Exception as exc:  # pragma: no cover - 后台线程不应崩溃
            self.grab_error = str(exc)
            self._report_error("全局热键监听异常", exc)
        finally:
            if grabbed:
                with contextlib.suppress(Exception):
                    mods, keysym = parse_hotkey(self.hotkey)
                    keycode = _x11.XKeysymToKeycode(dpy, _x11.XStringToKeysym(keysym.encode("utf-8")))
                    for m in {mods, mods | LockMask, mods | Mod2Mask, mods | LockMask | Mod2Mask}:
                        _x11.XUngrabKey(dpy, keycode, m, root)
                    _x11.XFlush(dpy)
            _x11.XCloseDisplay(dpy)

    def _selection_loop(self):
        dpy = _x11.XOpenDisplay(None)
        if not dpy:
            return
        try:
            root = _x11.XDefaultRootWindow(dpy)
            base = _get_xfixes_event_base(dpy)
            if base is None:
                return
            clipboard = _x11.XInternAtom(dpy, b"CLIPBOARD", False)
            _xfixes.XFixesSelectSelectionInput(dpy, root, clipboard, XFixesSelectionNotifyMask)
            _x11.XFlush(dpy)
            self.selection_ok = True
            ev = XEvent()
            while not self._stop.is_set():
                if _x11.XPending(dpy) == 0:
                    time.sleep(0.05)
                    continue
                _x11.XNextEvent(dpy, ctypes.byref(ev))
                if ev.type == base + XFixesSelectionNotify:
                    se = ctypes.cast(ctypes.byref(ev), ctypes.POINTER(XFixesSelectionNotifyEvent)).contents
                    if se.selection == clipboard and self.on_selection_change:
                        self.on_selection_change(int(se.owner), int(se.selection_timestamp))
        except Exception as exc:
            self._report_error("剪贴板选区监听异常", exc)
        finally:
            _x11.XCloseDisplay(dpy)

    @staticmethod
    def _is_inside_panel(dpy, wid, panel_xid):
        """沿 X 窗口父链判断点击是否落在面板（含子控件）内。"""
        cur = Window(wid)
        for _ in range(8):
            if int(cur.value) == panel_xid:
                return True
            root = Window()
            parent = Window()
            children = ctypes.POINTER(Window)()
            nchildren = ctypes.c_uint()
            ok = _x11.XQueryTree(
                dpy, cur, ctypes.byref(root), ctypes.byref(parent),
                ctypes.byref(children), ctypes.byref(nchildren),
            )
            if children:
                _x11.XFree(children)
            if not ok or int(parent.value) in (0, int(root.value)):
                return False
            cur = parent
        return False

    def _outside_click_loop(self):
        """在 root 上被动观察 ButtonPress（不抓取/不拦截），用于点面板外收起。"""
        dpy = _x11.XOpenDisplay(None)
        if not dpy:
            return
        try:
            root = _x11.XDefaultRootWindow(dpy)
            _x11.XSelectInput(dpy, root, ButtonPressMask)
            _x11.XFlush(dpy)
            ev = XEvent()
            while not self._stop.is_set():
                if _x11.XPending(dpy) == 0:
                    time.sleep(0.03)
                    continue
                _x11.XNextEvent(dpy, ctypes.byref(ev))
                if ev.type != ButtonPress or not self._panel_xid:
                    continue
                btn = ctypes.cast(ctypes.byref(ev), ctypes.POINTER(XButtonEvent)).contents
                if (self.on_outside_click
                        and not self._is_inside_panel(dpy, int(btn.window), self._panel_xid)):
                    self.on_outside_click()
        except Exception as exc:
            self._report_error("面板外点击监听异常", exc)
        finally:
            with contextlib.suppress(Exception):
                _x11.XSelectInput(dpy, root, 0)
            _x11.XCloseDisplay(dpy)
