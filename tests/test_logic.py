#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集状态机逻辑测试：用可编程假剪贴板模拟真实故障（属主死亡、回调缺失等）。

针对静态分析（ruff/mypy）无法覆盖的动态缺陷类别：
- 标志位生命周期（_busy 置位后是否保证释放）
- 异步回调时序（request_targets 永不返回时的看门狗）
- 忙时策略（重试而非静默丢弃）
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from winv.clipboard import ClipboardMonitor
from winv.config import Config
from winv.store import HistoryStore


class FakeSelectionData:
    """模拟 Gtk.SelectionData 的最小接口。"""

    def __init__(self, data, text=None):
        self._data = data
        self._text = text

    def get_data(self):
        return self._data

    def get_text(self):
        return self._text

    def get_pixbuf(self):
        return None


class FakeClipboard:
    """可编程假剪贴板：记录请求，由测试控制回调时机（含永不回调）。"""

    def __init__(self):
        self.targets_cb = None
        self.targets_ud = None
        self.content_requests = []
        self.content_data = {}

    def request_targets(self, callback, user_data=None):
        self.targets_cb = callback
        self.targets_ud = user_data

    def deliver_targets(self, names):
        atoms = [Gdk.Atom.intern(n, False) for n in names]
        self.targets_cb(self, atoms, len(atoms), self.targets_ud)

    def request_contents(self, atom, callback, user_data=None):
        self.content_requests.append((atom, callback, user_data))
        self.deliver_content(atom.name())

    def deliver_content(self, name):
        data = self.content_data.get(name, b"")
        for item in list(self.content_requests):
            atom, cb, ud = item
            if atom.name() == name:
                cb(self, FakeSelectionData(data), ud)
                self.content_requests.remove(item)

    def set_content(self, name, data):
        self.content_data[name] = data


class LogicTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = Config(os.path.join(self.tmp, "c.json"))
        self.cfg.set("watchdog_ms", 120)  # 缩短看门狗，加速测试
        self.store = HistoryStore(self.cfg, os.path.join(self.tmp, "h.db"))
        self.errors = []
        self.monitor = ClipboardMonitor(
            self.cfg, self.store, on_capture=None,
            on_error=lambda ctx, exc: self.errors.append((ctx, exc)))
        self.fake = FakeClipboard()
        self.monitor.clipboard = self.fake  # 注入假剪贴板

    def tearDown(self):
        self.store.close()

    def run_loop(self, ms):
        GLib.timeout_add(ms, Gtk.main_quit)
        Gtk.main()


class TestDeadOwner(LogicTestBase):
    """属主进程死亡：request_targets 永不回调，看门狗必须释放 _busy 并显式上报。"""

    def test_busy_released_and_error_reported(self):
        self.assertTrue(self.monitor.capture_now("fake", "t"))
        self.assertTrue(self.monitor._busy)
        # 永不 deliver_targets —— 模拟属主进程在请求后退出
        self.run_loop(600)  # > watchdog_ms(120)
        self.assertFalse(self.monitor._busy, "_busy 未释放：采集通道将永久停摆")
        self.assertFalse(self.monitor._awaiting_targets)
        self.assertTrue(self.errors, "属主无响应未显式上报")
        self.assertIn("超时", self.errors[0][0])

    def test_recovered_after_watchdog(self):
        self.monitor.capture_now("fake", "t")
        self.run_loop(600)  # 触发看门狗
        # 看门狗释放后，新一轮采集应能正常发起
        self.fake.set_content("UTF8_STRING", b"hello")
        self.assertTrue(self.monitor.capture_now("fake", "t"))
        self.fake.deliver_targets(["UTF8_STRING"])
        self.run_loop(200)
        items = self.store.list_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["targets"].get("UTF8_STRING"), b"hello")


class TestBusyRetry(LogicTestBase):
    """采集器忙时不得静默丢弃新变更，应重试。"""

    def test_capture_now_returns_false_when_busy(self):
        self.monitor.capture_now("fake", "t")  # 占住 _busy
        self.assertFalse(self.monitor.capture_now("fake", "t2"))

    def test_do_capture_reschedules_when_busy(self):
        self.monitor.capture_now("fake", "t")
        self.monitor._do_capture()  # 忙时应重排而不是丢弃
        self.assertNotEqual(self.monitor._debounce_id, 0, "忙时未重排采集")


class TestCapturePath(LogicTestBase):
    """正常采集路径与合规过滤。"""

    def _payload_ready(self, text=b"hello"):
        self.fake.set_content("UTF8_STRING", text)
        self.assertTrue(self.monitor.capture_now("test", "t"))
        self.fake.deliver_targets(["UTF8_STRING"])
        self.run_loop(200)

    def test_normal_capture(self):
        self._payload_ready(b"hello")
        items = self.store.list_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["targets"].get("UTF8_STRING"), b"hello")
        self.assertEqual(items[0]["text"], "hello")

    def test_self_write_filtered(self):
        payload = {"targets": {"UTF8_STRING": b"echo"}, "text": "echo",
                   "html": b"", "image": b"", "files": [], "kind": "text"}
        self.monitor.mark_self_write(payload)
        self._payload_ready(b"echo")
        self.assertEqual(len(self.store.list_items()), 0, "自身写回应被指纹过滤")

    def test_privacy_mode_blocks(self):
        self.cfg.set("privacy_mode", True)
        self._payload_ready(b"secret")
        self.assertEqual(len(self.store.list_items()), 0, "隐私模式不得记录历史")

    def test_exclude_apps_blocks(self):
        self.cfg.set("exclude_apps", ["banned"])
        self.fake.set_content("UTF8_STRING", b"x")
        self.assertTrue(self.monitor.capture_now("banned-app", "t"))
        self.fake.deliver_targets(["UTF8_STRING"])
        self.run_loop(200)
        self.assertEqual(len(self.store.list_items()), 0, "排除应用不得记录历史")


if __name__ == "__main__":
    unittest.main(verbosity=2)
