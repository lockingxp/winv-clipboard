#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线渲染两种界面模式并截图（不启动守护进程、不抓取任何全局按键）。

用法：/usr/bin/python3 tools/render_previews.py
输出：assets/preview.png（Win10 原生精简版）、assets/preview-enhanced.png（增强版）

样例覆盖 6 类日常剪贴板内容，类型互不重复：
终端命令（固定置顶）、网页链接、富文本、图片、多文件、短信验证码。
两种面板高度恰好容纳 6 行 / 两行卡片，不出滚动条。
"""

import os
import struct
import sys
import tempfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GLib, Gtk

import winv.ui as ui
from winv.config import Config
from winv.store import HistoryStore
from winv.ui import ClipboardPanel, apply_css

LINK_URL = "https://www.kylinos.cn/"
RICH_TEXT = "项目周报：本周完成剪贴板历史模块与设置窗口联调，双样式界面已验收。"
SMS_TEXT = "【云文档】验证码 739204，10 分钟内有效，请勿泄露给他人。"
FILE_URIS = [
    "file:///home/user/报告.docx",
    "file:///home/user/数据.xlsx",
    "file:///home/user/架构图.pdf",
]


def encode_png(w, h, rows):
    """将逐行 RGB 像素编码为 PNG（零第三方依赖）。"""

    def chunk(tag, data):
        blob = tag + data
        return (struct.pack(">I", len(data)) + blob
                + struct.pack(">I", zlib.crc32(blob) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + row for row in rows)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(raw))
    iend = chunk(b"IEND", b"")
    return bytes.fromhex("89504e470d0a1a0a") + ihdr + idat + iend


def make_photo_png():
    """生成 240x148 风景示意图片（天空渐变 + 太阳 + 山丘 + 草地）。"""
    w, h = 240, 148
    horizon = 100
    mountains = ((70, 46, 72, (118, 158, 126)), (162, 58, 86, (96, 138, 108)))
    rows = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            if y < horizon:
                t = y / horizon
                r, g, b = int(112 + 93 * t), int(172 + 56 * t), int(236 - 10 * t)
                d2 = (x - 188) ** 2 + (y - 34) ** 2
                if d2 < 17 ** 2:  # 太阳
                    r, g, b = 253, 214, 96
                elif d2 < 25 ** 2:  # 光晕
                    r, g, b = min(255, r + 36), min(255, g + 26), b
                for ax, ay, bw, col in mountains:  # 远山、近山
                    if ay <= y and abs(x - ax) <= (y - ay) * bw / (horizon - ay):
                        r, g, b = col
                if 46 <= y <= 62 and abs(x - 70) <= (y - 46) * 9 / 16:  # 雪顶
                    r, g, b = 243, 247, 251
            else:  # 草地
                t = (y - horizon) / (h - horizon)
                r, g, b = int(116 + 24 * t), int(168 + 18 * t), int(102 + 14 * t)
            row.extend((r, g, b))
        rows.append(bytes(row))
    return encode_png(w, h, rows)


def rtf_escape(text):
    """中文转 RTF \\uN 转义，保证样例 RTF 载荷保真。"""
    out = []
    for ch in text:
        cp = ord(ch)
        out.append(ch if cp < 128 else "\\u%d?" % (cp - 65536 if cp > 32767 else cp))
    return "".join(out)


def build_store(cfg):
    store = HistoryStore(cfg, os.path.join(tempfile.mkdtemp(), "preview.db"))
    png = make_photo_png()
    rich_html = ('<p style="font-family:SimSun;font-size:12pt"><b>项目周报</b>'
                 '：本周完成剪贴板历史模块与设置窗口联调，双样式界面已验收。').encode()
    rich_rtf = ("{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0\\fcharset134 SimSun;}}"
                "\\f0\\fs24{\\b %s\\b0 %s}"
                % (rtf_escape("项目周报"),
                   rtf_escape(RICH_TEXT[RICH_TEXT.index("："):]))).encode()
    samples = [
        # 1. 终端命令（固定置顶：演示图钉高亮态）
        {"name": "command", "kind": "text",
         "text": "sudo apt install python3-gi gir1.2-gtk-3.0",
         "targets": {"UTF8_STRING": b"sudo apt install python3-gi gir1.2-gtk-3.0"}},
        # 2. 网页链接（浏览器地址栏复制）
        {"name": "link", "kind": "link", "text": LINK_URL,
         "targets": {"UTF8_STRING": LINK_URL.encode()}},
        # 3. 富文本（WPS 文档复制：HTML + RTF 双格式）
        {"name": "rich", "kind": "rich", "text": RICH_TEXT, "html": rich_html,
         "targets": {"UTF8_STRING": RICH_TEXT.encode(), "text/html": rich_html,
                     "text/rtf": rich_rtf}},
        # 4. 图片（截图/照片）
        {"name": "image", "kind": "image", "text": "", "image": png,
         "targets": {"image/png": png}},
        # 5. 多文件（文件管理器复制）
        {"name": "files", "kind": "file", "text": "", "files": FILE_URIS,
         "targets": {"text/uri-list": "\n".join(FILE_URIS).encode(),
                     "x-special/gnome-copied-files":
                         ("copy\n" + "\n".join(FILE_URIS)).encode()}},
        # 6. 短信验证码
        {"name": "sms", "kind": "text", "text": SMS_TEXT,
         "targets": {"UTF8_STRING": SMS_TEXT.encode()}},
    ]
    # 面板按“最近复制在上”排序：倒序插入后，自上而下依次为
    # 命令(固定) → 链接 → 富文本 → 图片 → 多文件 → 验证码
    ids = {}
    for s in reversed(samples):
        payload = {"kind": s["kind"], "targets": s["targets"],
                   "text": s.get("text", ""), "html": s.get("html", b""),
                   "image": s.get("image", b""), "files": s.get("files", []),
                   "source_app": "preview", "title": ""}
        iid, _ = store.add(payload)
        ids[s["name"]] = iid
    store.set_pinned(ids["command"], True)
    return store


class Stub:
    def __init__(self, cfg, store):
        self.config = cfg
        self.store = store
        self.settings_open = False

    def paste_item(self, item):
        pass

    def hide_panel(self):
        pass

    def open_settings(self):
        pass


def render(style, out_path):
    # 缩略图缓存指向临时目录：预览库条目 ID 与守护进程真实历史 ID 重叠，
    # 若共用缓存会错取旧缩略图
    ui.CACHE_DIR = tempfile.mkdtemp(prefix="winv-preview-")
    cfg = Config(os.path.join(tempfile.mkdtemp(), "c.json"))
    cfg.set("style", style)
    store = build_store(cfg)
    apply_css()
    panel = ClipboardPanel(Stub(cfg, store))
    panel.move(400, 200)
    panel.show_all()
    panel.refresh()

    def shoot():
        win = panel.get_window()
        gx, gy = win.get_geometry()[0:2]
        pos = panel.get_position()
        x, y = (pos[0], pos[1]) if gx == -1 else (gx, gy)
        w, h = panel.get_size_request()
        screen = Gdk.Screen.get_default()
        pix = Gdk.pixbuf_get_from_window(screen.get_root_window(), x, y, w, h)
        pix.savev(out_path, "png", [], [])
        print("rendered", style, "->", out_path, "%dx%d" % (w, h))
        panel.hide()
        panel.destroy()
        store.close()
        Gtk.main_quit()
        return False

    GLib.timeout_add(600, shoot)
    Gtk.main()


if __name__ == "__main__":
    os.makedirs(os.path.join(ROOT, "assets"), exist_ok=True)
    render("win10", os.path.join(ROOT, "assets", "preview.png"))
    render("enhanced", os.path.join(ROOT, "assets", "preview-enhanced.png"))
