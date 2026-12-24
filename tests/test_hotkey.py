#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""热键接管层单元测试（桌面级 dconf 绑定语法 + 守护进程控制通道）。"""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from winv import control, desktop_hotkey


class TestDesktopBinding(unittest.TestCase):
    """UKUI 的 egg 加速键解析器只认 Meta 表示 Super，写错则抢占失败。"""

    def test_super_is_written_as_meta(self):
        self.assertEqual(desktop_hotkey.to_ukui_binding("Super+V"), "Meta+V")
        self.assertEqual(desktop_hotkey.to_ukui_binding("Super+v"), "Meta+v")
        self.assertEqual(desktop_hotkey.to_ukui_binding("Win+V"), "Meta+V")
        self.assertEqual(desktop_hotkey.to_ukui_binding("Meta+V"), "Meta+V")

    def test_other_modifiers_keep_names(self):
        self.assertEqual(desktop_hotkey.to_ukui_binding("Ctrl+Alt+V"), "Ctrl+Alt+V")
        self.assertEqual(desktop_hotkey.to_ukui_binding("Ctrl+Shift+Escape"),
                         "Ctrl+Shift+Escape")
        self.assertEqual(desktop_hotkey.to_ukui_binding("Super+Ctrl+Shift+V"),
                         "Ctrl+Shift+Meta+V")

    def test_invalid_input(self):
        self.assertIsNone(desktop_hotkey.to_ukui_binding(""))
        self.assertIsNone(desktop_hotkey.to_ukui_binding("V"))
        self.assertIsNone(desktop_hotkey.to_ukui_binding("Hyper+V"))

    def test_modifier_order_is_stable(self):
        self.assertEqual(desktop_hotkey.to_ukui_binding("Shift+Ctrl+V"), "Ctrl+Shift+V")


class TestControlChannel(unittest.TestCase):
    """守护进程控制套接字：--toggle / --show 的转发通道。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="winv-ctl-")
        self.path = os.path.join(self.tmp, "control.sock")
        self.received = []
        self.server = control.ControlServer(self.path, self.received.append)
        self.assertTrue(self.server.start())

    def tearDown(self):
        self.server.stop()
        try:
            os.unlink(self.tmp)
        except OSError:
            pass

    def test_send_command_reaches_server(self):
        self.assertTrue(control.send_command(self.path, "show"))
        deadline = time.time() + 3
        while time.time() < deadline and not self.received:
            time.sleep(0.05)
        self.assertEqual(self.received, ["show"])

    def test_ping_is_not_forwarded(self):
        self.assertTrue(control.send_command(self.path, "ping"))
        time.sleep(0.3)
        self.assertEqual(self.received, [])

    def test_missing_socket_reports_no_instance(self):
        self.assertFalse(control.send_command(os.path.join(self.tmp, "nope.sock"), "show"))

    def test_second_server_cannot_take_same_socket(self):
        other = control.ControlServer(self.path, lambda _c: None)
        self.assertFalse(other.start())

    def test_stale_socket_file_is_replaced(self):
        self.server.stop()
        # 模拟异常退出残留的失效 socket 文件
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("stale")
        again = control.ControlServer(self.path, self.received.append)
        self.assertTrue(again.start())
        self.assertTrue(control.send_command(self.path, "toggle"))
        again.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
