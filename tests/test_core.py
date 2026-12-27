#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""核心层单元测试（配置、存储、去重、固定、清理）。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from winv.config import DEFAULTS, Config
from winv.store import HistoryStore, kind_label, summarize
from winv.x11 import format_hotkey, parse_hotkey


class TestConfig(unittest.TestCase):
    def test_defaults_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Config(os.path.join(d, "config.json"))
            self.assertEqual(cfg.get("hotkey"), "Super+V")
            cfg.set("max_items", 999)
            self.assertEqual(cfg.get("max_items"), 500)
            cfg.set("privacy_mode", True)
            cfg.set("exclude_apps", ["firefox", "chromium"])
            cfg2 = Config(os.path.join(d, "config.json"))
            self.assertTrue(cfg2.get("privacy_mode"))
            self.assertEqual(cfg2.get("exclude_apps"), ["firefox", "chromium"])
            self.assertEqual(len(DEFAULTS), len(cfg2.as_dict()))
            self.assertEqual(cfg2.get("poll_ms"), 3000)


    def test_summary_link_and_mixed_path_separators(self):
        # 链接直接使用完整 URL 预览
        self.assertEqual(
            summarize({"kind": "link", "text": "https://example.com/a/b?x=1"}),
            "https://example.com/a/b?x=1",
        )
        # 文件路径同时兼容 POSIX '/' 与 Windows '\\'
        files = ["file:///home/user/a.txt", "file:///C:/Users/john/C:\\docs\\b.png"]
        self.assertEqual(
            summarize({"kind": "file", "files": files}),
            "a.txt, b.png",
        )


class TestX11Hotkey(unittest.TestCase):
    def test_parse_and_format(self):
        self.assertEqual(parse_hotkey("Super+V"), (64, "V"))
        self.assertEqual(format_hotkey(64, "v"), "Win+V")
        self.assertEqual(parse_hotkey("Ctrl+Alt+Delete")[0], 4 | 8)
        with self.assertRaises(ValueError):
            parse_hotkey("Bogus+V")


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(os.path.join(self.tmp.name, "config.json"))
        self.cfg.set("max_items", 3)
        self.store = HistoryStore(self.cfg, os.path.join(self.tmp.name, "history.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _payload(self, text, kind="text", **kw):
        p = {"kind": kind, "text": text, "source_app": "firefox.desktop", "title": "Test"}
        p.update(kw)
        return p

    def test_add_and_dedupe(self):
        i1, a1 = self.store.add(self._payload("hello"))
        self.assertEqual(a1, "added")
        i2, a2 = self.store.add(self._payload("hello"))
        self.assertEqual(a2, "duplicate")
        self.assertEqual(i1, i2)
        self.assertEqual(len(self.store.list_items()), 1)

    def test_recopy_after_delete_is_added(self):
        """删除条目后重新复制相同内容必须重新入库（回归：_last_fingerprint 残留
        导致返回 duplicate、UI 不刷新，用户看到"复制了新内容但不显示"）。"""
        i1, a1 = self.store.add(self._payload("重新复制"))
        self.assertEqual(a1, "added")
        self.assertTrue(self.store.delete_item(i1))
        i2, a2 = self.store.add(self._payload("重新复制"))
        self.assertEqual(a2, "added")
        self.assertNotEqual(i2, i1)
        self.assertEqual([x["summary"] for x in self.store.list_items()], ["重新复制"])
        # 正常去重/合并行为不受影响
        self.assertEqual(self.store.add(self._payload("重新复制"))[1], "duplicate")

    def test_recopy_after_clear_is_added(self):
        """全部清除（keep_pinned=True）删除未固定条目后重复制同样必须重新入库。"""
        self.store.add(self._payload("清除后复制"))
        self.store.clear(keep_pinned=True)
        _i, a = self.store.add(self._payload("清除后复制"))
        self.assertEqual(a, "added")
        self.assertEqual(len(self.store.list_items()), 1)

    def test_pin_order_and_clear(self):
        i1, _ = self.store.add(self._payload("A"))
        _, _ = self.store.add(self._payload("B"))
        self.store.set_pinned(i1, True)
        items = self.store.list_items()
        self.assertEqual(items[0]["id"], i1)
        self.assertTrue(items[0]["pinned"])
        self.assertEqual(self.store.clear(keep_pinned=True), 1)
        self.assertEqual([x["id"] for x in self.store.list_items()], [i1])
        self.assertEqual(self.store.clear(keep_pinned=False), 1)
        self.assertEqual(self.store.list_items(), [])

    def test_limit_prune(self):
        for c in "ABCD":
            self.store.add(self._payload(c))
        items = self.store.list_items()
        self.assertEqual(len(items), 3)
        self.assertEqual([x["summary"] for x in items], ["D", "C", "B"])

    def test_search_and_kind_filter(self):
        self.store.add(self._payload("https://example.com", kind="link"))
        self.store.add(self._payload("普通文本", kind="text"))
        self.assertEqual(len(self.store.list_items(kind="link")), 1)
        self.assertEqual(len(self.store.list_items(query="example")), 1)
        self.assertEqual(kind_label("image"), "图片")
        self.assertEqual(summarize({"kind": "image"}), "[图片]")

    def test_privacy_mode(self):
        self.cfg.set("privacy_mode", True)
        self.assertEqual(self.store.add(self._payload("secret")), (None, "ignored"))
        self.assertEqual(self.store.list_items(), [])

    def test_style_and_retention_exclusivity(self):
        cfg = Config(os.path.join(self.tmp.name, "excl.json"))
        self.assertEqual(cfg.get("style"), "win10")
        cfg.set("style", "enhanced")
        self.assertEqual(cfg.get("style"), "enhanced")
        cfg.set("style", "invalid")
        self.assertEqual(cfg.get("style"), "win10")

        # 保存历史与隐私模式互斥
        cfg.set("persist", True)
        cfg.set("privacy_mode", True)
        self.assertFalse(cfg.get("persist"))
        cfg.set("persist", True)
        self.assertFalse(cfg.get("privacy_mode"))
        # 手工篡改配置时，加载阶段以隐私模式优先
        with open(cfg.path, encoding="utf-8") as f:
            raw = __import__("json").load(f)
        raw["persist"] = True
        raw["privacy_mode"] = True
        with open(cfg.path, "w", encoding="utf-8") as f:
            __import__("json").dump(raw, f)
        cfg2 = Config(cfg.path)
        self.assertFalse(cfg2.get("persist"))
        self.assertTrue(cfg2.get("privacy_mode"))
        # 隐私模式绝不落盘
        s = HistoryStore(cfg2)
        self.assertEqual(s.db_path, ":memory:")
        s.close()

    def test_memory_mode_wal(self):
        cfg = Config(os.path.join(self.tmp.name, "mem.json"))
        cfg.set("persist", False)
        s = HistoryStore(cfg)
        s.add(self._payload("ephemeral"))
        self.assertEqual(len(s.list_items()), 1)
        s.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
