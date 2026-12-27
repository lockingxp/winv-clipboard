#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置管理：JSON 原子写入，默认对齐银河麒麟 V10 低配与合规约束。"""

import json
import os
import tempfile

APP_NAME = "winv-clipboard"
CONFIG_DIR = os.path.expanduser("~/.config/%s" % APP_NAME)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
DATA_DIR = os.path.expanduser("~/.local/share/%s" % APP_NAME)
CACHE_DIR = os.path.expanduser("~/.cache/%s" % APP_NAME)

DEFAULTS = {
    "hotkey": "Super+V",          # 全局热键（XGrabKey 解析）
    "hotkey_desktop": False,      # 由桌面会话接管热键（实验性：本机实测桌面不派发动作，默认关闭）
    "style": "win10",             # 界面样式：win10（原生精简）/ enhanced（增强版）
    "max_items": 50,              # 历史上限
    "merge_ms": 80,               # 连续重复复制合并窗口（毫秒）
    "persist": True,              # 磁盘持久化（关闭则仅内存）
    "privacy_mode": False,        # 隐私模式：不记录任何历史
    "auto_clear_minutes": 0,      # 自动清除未固定条目（分钟，0=关闭）
    "clear_on_reboot": False,     # 启动时清空未固定条目（对齐 V10 原生行为）
    "exclude_apps": [],           # 按 WM_CLASS 子串排除来源应用
    "capture_images": True,       # 采集图片
    "capture_html": True,         # 采集富文本 HTML
    "capture_files": True,        # 采集文件 URI
    "capture_all_formats": True,  # 动态采集源应用公布的全部格式（含 RTF/Qt/OOo 私有格式）
    "max_targets": 40,            # 单条最多采集的 target 数
    "max_item_bytes": 16 * 1024 * 1024,  # 单条所有格式原始字节总量上限
    "max_image_bytes": 8 * 1024 * 1024,
    "max_text_bytes": 1024 * 1024,
    "thumbnail_size": 168,
    "autostart": False,           # 登录自启
    "notify": True,               # 热键冲突等桌面通知
    "show_on_start": False,
    "watchdog_ms": 3200,          # 采集看门狗：属主无响应时强制释放 _busy 的时限
    "poll_ms": 3000,              # 主动内容轮询周期：兼容 UKUI 剪贴板代理固定 owner
}


class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = path
        self._data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if k in DEFAULTS:
                        self._data[k] = v
        except (OSError, ValueError):
            pass
        # 互斥不变量：隐私模式不得同时开启磁盘持久化（手工编辑配置时兜底）
        if self._data.get("privacy_mode"):
            self._data["persist"] = False
        return self._data

    def get(self, key, default=None):
        return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key, value):
        if key not in DEFAULTS:
            raise KeyError("未知配置项: %s" % key)
        if key == "max_items":
            value = max(1, min(500, int(value)))
        elif key in ("auto_clear_minutes", "merge_ms", "max_image_bytes", "max_text_bytes", "thumbnail_size"):
            value = max(0, int(value))
        elif isinstance(DEFAULTS[key], bool):
            value = bool(value)
        elif isinstance(DEFAULTS[key], list):
            value = [str(x) for x in value]
        if key == "style" and value not in ("win10", "enhanced"):
            value = "win10"
        self._data[key] = value
        # 保存历史与隐私模式互斥
        if key == "privacy_mode" and value:
            self._data["persist"] = False
        elif key == "persist" and value:
            self._data["privacy_mode"] = False
        self.save()
        return value

    def update(self, pairs):
        for k, v in pairs.items():
            self.set(k, v)

    def as_dict(self):
        return dict(self._data)

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".winv-cfg-", dir=os.path.dirname(self.path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
