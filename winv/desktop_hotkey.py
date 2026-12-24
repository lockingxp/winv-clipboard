#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桌面级（UKUI / 银河麒麟）全局快捷键接管。

为什么需要它
------------
X11 下任何客户端要响应全局按键，都必须自己 ``XGrabKey`` 抢占键盘，
而抢占只在该进程存活期间有效。于是「守护进程没跑 → 按 Win+V 什么也呼不出来」
是本项目冷启动的根本障碍。

UKUI 的 ``ukui-settings-daemon`` 自带快捷键模块（``libkeybindings.so``）会：

1. 监听 dconf 路径 ``/org/ukui/desktop/keybindings/customN/`` 下的
   ``binding`` / ``action`` / ``name`` 三个键；
2. 对 ``binding`` 指定的组合自行 ``XGrabKey`` 抢占（桌面会话常驻）；
3. 命中按键时启动 ``action`` 指定的命令。

把 Win+V 交给它，就实现了真正的**冷启动**：守护进程没在运行时，
桌面依然会响应 Win+V 并拉起我们的 action。

binding 语法（实测结论）
------------------------
解析走 GTK 的 egg 加速键解析器，Super 必须写成 ``Meta``：

===================  ==========================================
写法                 实测结果
===================  ==========================================
``Meta+v``           成功抢占（等价 Super+V）
``Meta+V``           成功抢占
``<Meta>v``          成功抢占
``<Super>v``         抢占失败（按键仍然空闲）
``Super+V``          抢占失败
``<Super><V>``       抢占失败
===================  ==========================================

参照物：UKUI 窗口管理器在 ``~/.config/kglobalshortcutsrc`` 里用
``Meta+D`` 表示 Super（显示/隐藏桌面），可见 ``Meta`` 才是本平台的正确写法。

另注意：dconf 条目必须**单条写入并等待数秒**，连续批量写入时
settings-daemon 来不及逐条重建 grab，会表现为「都没生效」。
"""

import shutil
import subprocess

DCONF_BASE = "/org/ukui/desktop/keybindings"
CUSTOM_PREFIX = "custom"
MAX_INDEX = 99

# 修饰键 -> UKUI binding 写法（Super 必须写成 Meta）
_MOD_NAMES = {
    "Super": "Meta",
    "Meta": "Meta",
    "Win": "Meta",
    "Ctrl": "Ctrl",
    "Control": "Ctrl",
    "Alt": "Alt",
    "Shift": "Shift",
}

# 修饰键顺序（与 KGlobalAccel 习惯一致）
_MOD_ORDER = ("Ctrl", "Alt", "Shift", "Meta")


def available():
    """当前桌面是否支持 dconf 快捷键接管（UKUI/Kylin）。"""
    return shutil.which("dconf") is not None


def to_ukui_binding(hotkey):
    """把 'Super+V' 转成 UKUI 写法 'Meta+v'；无法识别时返回 None。"""
    parts = [p.strip() for p in (hotkey or "").split("+") if p.strip()]
    if len(parts) < 2:
        return None
    key = parts[-1]
    mods = []
    for name in parts[:-1]:
        mapped = _MOD_NAMES.get(name) or _MOD_NAMES.get(name.capitalize())
        if not mapped:
            return None
        if mapped not in mods:
            mods.append(mapped)
    mods.sort(key=lambda m: _MOD_ORDER.index(m) if m in _MOD_ORDER else 99)
    return "+".join([*mods, key])


def _run(args):
    try:
        proc = subprocess.run(args, capture_output=True, timeout=6)  # noqa: S603
        return proc.returncode == 0, proc.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        return False, ""


def _read(path):
    ok, out = _run(["dconf", "read", path])
    if not ok or not out:
        return ""
    out = out.strip()
    if len(out) >= 2 and out[0] == "'" and out[-1] == "'":
        out = out[1:-1]
    return out.replace("\\\\", "\\").replace("\\'", "'")


def _write(path, value):
    return _run(["dconf", "write", path, "'%s'" % value.replace("'", "\\'")])[0]


def _remove(index):
    _run(["dconf", "reset", "-f", "%s/%s%d/" % (DCONF_BASE, CUSTOM_PREFIX, index)])


def list_entries():
    """列出 dconf 中所有 customN 条目：[(index, binding, action, name)]。"""
    entries = []
    for idx in range(0, MAX_INDEX + 1):
        base = "%s/%s%d" % (DCONF_BASE, CUSTOM_PREFIX, idx)
        binding = _read(base + "/binding")
        if not binding:
            continue
        entries.append((idx, binding, _read(base + "/action"), _read(base + "/name")))
    return entries


def find_by_binding(binding):
    """按 binding 查找已存在的条目索引；不存在返回 None。"""
    if not binding:
        return None
    for idx, ent_binding, _action, _name in list_entries():
        if ent_binding == binding:
            return idx
    return None


def find_by_action(action):
    """按 action 命令查找已存在的条目索引；不存在返回 None。"""
    if not action:
        return None
    for idx, _binding, ent_action, _name in list_entries():
        if ent_action == action:
            return idx
    return None


def install(hotkey, action, name="Win10 风格剪贴板"):
    """写入（或更新）一条桌面级快捷键绑定，返回条目索引；失败返回 None。

    单条写入：先清理本动作的旧条目，再写新条目，避免批量写入时
    settings-daemon 来不及逐条重建 grab。
    """
    binding = to_ukui_binding(hotkey)
    if not binding:
        return None
    old = find_by_action(action)
    index = old if old is not None else None
    if index is None:
        # 找一个未被占用的编号（优先复用同 binding 的旧条目）
        same = find_by_binding(binding)
        if same is not None:
            index = same
        else:
            used = {idx for idx, _b, _a, _n in list_entries()}
            index = next((i for i in range(1, MAX_INDEX + 1) if i not in used), None)
        if index is None:
            return None
    base = "%s/%s%d" % (DCONF_BASE, CUSTOM_PREFIX, index)
    ok = (_write(base + "/name", name)
          and _write(base + "/action", action)
          and _write(base + "/binding", binding))
    return index if ok else None


def remove(action):
    """删除指向该 action 的条目。"""
    index = find_by_action(action)
    if index is None:
        return False
    _remove(index)
    return True


def owns(hotkey, action):
    """dconf 中是否已存在「该热键 -> 该命令」的桌面级绑定。"""
    binding = to_ukui_binding(hotkey)
    if not binding:
        return False
    for _idx, ent_binding, ent_action, _name in list_entries():
        if ent_binding == binding and ent_action == action:
            return True
    return False
