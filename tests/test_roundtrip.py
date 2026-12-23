#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实剪贴板端到端集成测试：写回 → 采集 → 逐格式字节比对。

覆盖静态分析与纯单元测试都无法触及的链路：
- set_clipboard_item 声明的多格式能否被同一 GTK 主循环内的采集器完整取回
- 富格式（HTML/RTF/私有格式）往返后字节是否无损
"""

import contextlib
import os
import struct
import sys
import tempfile
import time
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import GLib

from winv.clipboard import ClipboardMonitor, set_clipboard_item
from winv.config import Config
from winv.store import HistoryStore


def _make_png():
    """生成 1x1 红色 PNG（结构完整：IHDR + IDAT + IEND）。"""

    def chunk(tag, data):
        raw = tag + data
        return struct.pack(">I", len(data)) + raw + struct.pack(">I", zlib.crc32(raw) & 0xFFFFFFFF)

    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    iend = chunk(b"IEND", b"")
    return bytes.fromhex("89504e470d0a1a0a") + ihdr + idat + iend


RTF = (b"{\\rtf1\\ansi\\deff0 {\\fonttbl{\\f0 SimSun;}}"
       b" \\f0\\fs24 \\b \xe6\xa0\x87\xe9\xa2\x98\\f0\\fs21 Body}")
HTML = (b'<html><body><p style="font-size:18pt"><b>\xe6\xa0\x87\xe9\xa2\x98</b>'
        b'<table border="1"><tr><td>A1</td><td>B1</td></tr></table></body></html>')
PNG = _make_png()


@unittest.skipUnless(os.environ.get("DISPLAY"), "需要 X11 显示环境")
class TestRoundtrip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = Config(os.path.join(self.tmp, "c.json"))
        self.store = HistoryStore(self.cfg, os.path.join(self.tmp, "h.db"))

    def tearDown(self):
        self.store.close()

    def _roundtrip(self, item):
        """写回真实剪贴板 → 采集器取回 → 返回采集到的 targets。"""
        set_clipboard_item(item)
        captured = []

        def on_capture(item_id, action, payload):
            captured.append(dict(payload))

        monitor = ClipboardMonitor(self.cfg, self.store, on_capture=on_capture)
        monitor.capture_now("roundtrip-test", "t")
        deadline = time.time() + 6
        while not captured and time.time() < deadline:
            with contextlib.suppress(Exception):
                GLib.main_context_default().iteration(False)
            time.sleep(0.02)
        return captured[0]["targets"] if captured else None

    def test_text_roundtrip(self):
        item = {"kind": "text", "text": "hello往返", "html": b"", "image": b"",
                "files": [], "source_app": "t",
                "targets": {"UTF8_STRING": "hello往返".encode()}}
        got = self._roundtrip(item)
        self.assertIsNotNone(got, "6 秒内未采集到内容")
        self.assertEqual(got.get("UTF8_STRING"), "hello往返".encode())

    def test_rich_roundtrip_byte_identical(self):
        item = {"kind": "rich", "text": "标题 Body", "html": HTML, "image": b"",
                "files": [], "source_app": "t",
                "targets": {"UTF8_STRING": "标题 Body".encode(),
                            "text/html": HTML, "text/rtf": RTF,
                            "application/x-qt-mime-raw-data": b"PRIVATE-BLOB-\x00\xff"}}
        got = self._roundtrip(item)
        self.assertIsNotNone(got, "6 秒内未采集到内容")
        for name, data in item["targets"].items():
            self.assertIn(name, got, "格式 %s 在往返后丢失" % name)
            self.assertEqual(got[name], data, "格式 %s 往返后字节不一致" % name)

    def test_image_roundtrip(self):
        item = {"kind": "image", "text": "", "html": b"", "image": PNG,
                "files": [], "source_app": "t",
                "targets": {"image/png": PNG}}
        got = self._roundtrip(item)
        self.assertIsNotNone(got, "6 秒内未采集到内容")
        self.assertEqual(got.get("image/png"), PNG)


if __name__ == "__main__":
    unittest.main(verbosity=2)
