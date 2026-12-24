#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守护进程控制通道（Unix 域套接字）。

用途
----
* ``--toggle`` / ``--show`` 客户端把「唤出面板」请求转发给已运行的守护进程；
* 客户端据此判定守护进程是否存活（连不上 = 没人守护 → 走冷启动）。

为什么不用 GApplication 的远程 Activate
--------------------------------------
GApplication 的转发依赖主实例始终注册着 D-Bus 名称且主循环存活，
任何一次异常退出都会让转发静默失效（客户端既不报错也不生效）。
套接字的状态可以被客户端明确判定，连不上就是连不上。

协议：纯文本单行命令，``show`` / ``toggle``。
"""

import os
import socket
import threading

SOCKET_NAME = "control.sock"


class ControlServer:
    """守护进程侧：监听本地套接字并把收到的命令转交给主循环。"""

    def __init__(self, path, on_command):
        self.path = path
        self.on_command = on_command
        self._sock = None
        self._thread = None
        self._stop = threading.Event()

    def start(self):
        """绑定并开始监听；失败返回 False（例如已有实例占用）。"""
        directory = os.path.dirname(self.path)
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            return False
        # 清理上次异常退出留下的失效 socket 文件
        if os.path.exists(self.path):
            if send_command(self.path, "ping", timeout=0.5):
                return False
            try:
                os.unlink(self.path)
            except OSError:
                return False
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.bind(self.path)
            sock.listen(8)
            sock.settimeout(0.5)
        except OSError:
            return False
        self._sock = sock
        self._thread = threading.Thread(target=self._loop, name="winv-control", daemon=True)
        self._thread.start()
        return True

    def _loop(self):
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(2.0)
                data = conn.recv(256).decode("utf-8", "replace").strip()
                if data and data != "ping" and self.on_command:
                    self.on_command(data)
            except OSError:
                pass
            finally:
                with_suppress_oserror(conn.close)

    def stop(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        try:
            if os.path.exists(self.path):
                os.unlink(self.path)
        except OSError:
            pass


def with_suppress_oserror(func):
    """执行 func 并忽略 OSError（关闭套接字时的常见异常）。"""
    try:
        func()
    except OSError:
        pass


def send_command(path, command, timeout=2.0):
    """向守护进程发送命令；成功返回 True（说明已有实例在运行）。"""
    if not path or not os.path.exists(path):
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall((command + "\n").encode("utf-8"))
        return True
    except OSError:
        return False
    finally:
        with_suppress_oserror(sock.close)
