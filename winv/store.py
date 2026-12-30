#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SQLite WAL 剪贴板历史存储。

设计要点（对齐调研结论）：
- 单条增量写盘，避免全量 JSON 重写带来的 I/O 与延迟；
- 内容指纹去重 + merge_ms 合并窗口，避免自身写回 CLIPBOARD 造成重复条目；
- 固定条目置顶且不受"全部清除"影响；
- persist=False 使用 :memory: 数据库，进程退出即清空；
- privacy_mode=True 时不落库、不缓存任何内容。
"""

import base64
import contextlib
import hashlib
import json
import os
import sqlite3
import time

from .config import CACHE_DIR, DATA_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    text TEXT,
    html BLOB,
    image BLOB,
    files TEXT,
    targets TEXT,
    source_app TEXT,
    title TEXT,
    pinned INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_order ON items(pinned DESC, last_at DESC);
"""

KIND_LABEL = {
    "text": "文本",
    "rich": "富文本",
    "image": "图片",
    "file": "文件",
    "link": "链接",
}


def _b64(data):
    return base64.b64encode(data).decode("ascii") if data else ""


def _unb64(s):
    return base64.b64decode(s) if s else b""


def kind_label(kind):
    return KIND_LABEL.get(kind, "文本")


def summarize(item, max_len=160):
    """生成卡片摘要文本（同时用于搜索）。"""
    kind = item.get("kind", "text")
    if kind == "image":
        return "[图片]"
    text = item.get("text") or ""
    files = item.get("files") or []
    if kind == "file" and files:
        # 与 Rust 复刻版一致：路径同时兼容 POSIX '/' 与 Windows '\\' 分隔符
        names = [
            os.path.basename(
                u.replace("file://", "").rstrip("/\\").replace("\\", "/")
            )
            for u in files
        ]
        return ", ".join(names)[:max_len]
    # link 类型直接使用完整 URL 预览（由 text 提供，不取文件名）
    if not text and item.get("html"):
        import re
        raw = item["html"].decode("utf-8", "replace")
        text = re.sub(r"<[^>]+>", " ", raw)
        text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = " ".join(text.split())
    if not text and kind == "rich":
        return "[富文本 · 保留原始排版]"
    return text[:max_len]


class HistoryStore:
    def __init__(self, config, db_path=None):
        self.config = config
        self.db_path = db_path
        if self.db_path is None:
            # 隐私模式绝不落盘（即使配置被手工篡改）
            use_disk = config.get("persist") and not config.get("privacy_mode")
            self.db_path = os.path.join(DATA_DIR, "history.db") if use_disk else ":memory:"
        if self.db_path != ":memory:":
            os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
            os.makedirs(os.path.join(CACHE_DIR, "thumbs"), exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        if self.db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self._last_fingerprint = None
        self._last_ts = 0.0

    def close(self):
        with contextlib.suppress(Exception):
            self.conn.close()

    @staticmethod
    def fingerprint(payload):
        h = hashlib.sha256()
        h.update((payload.get("kind") or "text").encode("utf-8"))
        h.update((payload.get("text") or "").encode("utf-8"))
        h.update(payload.get("html") or b"")
        h.update(payload.get("image") or b"")
        for u in sorted(payload.get("files") or []):
            h.update(u.encode("utf-8"))
        for target, data in sorted((payload.get("targets") or {}).items()):
            h.update(target.encode("utf-8"))
            h.update(data if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8"))
        return h.hexdigest()

    def add(self, payload, allow_reorder=True):
        """写入一条剪贴板内容，返回 (item_id, action)。

        action: 'added' | 'duplicate' | 'ignored'
        allow_reorder=False 用于自身写回 CLIPBOARD 时，避免打乱用户既有排序。
        """
        if self.config.get("privacy_mode"):
            return (None, "ignored")
        # 空内容不入库：避免采集到空 target 时产生只有图钉/叉号的空白条目
        has_content = (
            bool((payload.get("text") or "").strip())
            or bool(payload.get("html"))
            or bool(payload.get("image"))
            or bool(payload.get("files"))
            or any(bool(v) for v in (payload.get("targets") or {}).values())
        )
        if not has_content:
            return (None, "ignored")
        fp = self.fingerprint(payload)
        now = time.time()
        row = self.conn.execute("SELECT id FROM items WHERE fingerprint=?", (fp,)).fetchone()
        if row is None:
            # 指纹对应的行已不存在（单条删除/清除后被重新复制）：
            # 必须当作新内容插入，否则会命中下面的 duplicate 分支却不刷新 UI，
            # 造成"复制了新东西但不显示"（delete_item 不重置 _last_fingerprint）
            self._last_fingerprint, self._last_ts = fp, now
        elif fp == self._last_fingerprint and (now - self._last_ts) * 1000 <= self.config.get("merge_ms"):
            return (row["id"], "duplicate")

        if row:
            # 内容已存在于历史中：不重复插入；按需刷新排序（不改动固定标记）
            if allow_reorder:
                self.conn.execute("UPDATE items SET last_at=? WHERE id=?", (now, row["id"]))
                self.conn.commit()
                self.prune()
            self._last_fingerprint, self._last_ts = fp, now
            return (row["id"], "duplicate")

        cur = self.conn.execute(
            """INSERT INTO items
            (fingerprint, kind, text, html, image, files, targets, source_app, title, pinned, created_at, last_at)
            VALUES (?,?,?,?,?,?,?,?,?,0,?,?)""",
            (
                fp,
                payload.get("kind") or "text",
                payload.get("text") or "",
                payload.get("html") or b"",
                payload.get("image") or b"",
                json.dumps(payload.get("files") or [], ensure_ascii=False),
                json.dumps({k: _b64(v) if isinstance(v, (bytes, bytearray)) else str(v)
                            for k, v in (payload.get("targets") or {}).items()}, ensure_ascii=False),
                payload.get("source_app") or "",
                payload.get("title") or "",
                now,
                now,
            ),
        )
        self.conn.commit()
        self._last_fingerprint, self._last_ts = fp, now
        self.prune()
        return (cur.lastrowid, "added")

    def _decode(self, row):
        d = dict(row)
        if isinstance(d.get("html"), (bytes, bytearray)):
            d["html"] = bytes(d["html"])
        if isinstance(d.get("image"), (bytes, bytearray)):
            d["image"] = bytes(d["image"])
        d["files"] = json.loads(d.get("files") or "[]")
        raw_targets = json.loads(d.get("targets") or "{}")
        d["targets"] = {k: _unb64(v) for k, v in raw_targets.items()}
        d["pinned"] = bool(d.get("pinned"))
        d["summary"] = summarize(d)
        return d

    def get_item(self, item_id):
        row = self.conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return self._decode(row) if row else None

    def list_items(self, kind="all", query="", pinned_only=False, limit=None):
        sql = "SELECT * FROM items WHERE 1=1"
        args = []
        if pinned_only:
            sql += " AND pinned=1"
        if kind and kind != "all":
            sql += " AND kind=?"
            args.append(kind)
        if query:
            sql += " AND (text LIKE ? OR files LIKE ? OR html LIKE ?)"
            like = "%" + query + "%"
            args.extend([like, like, like])
        sql += " ORDER BY pinned DESC, last_at DESC"
        if limit:
            sql += " LIMIT ?"
            args.append(limit)
        rows = self.conn.execute(sql, args).fetchall()
        return [self._decode(r) for r in rows]

    def set_pinned(self, item_id, pinned):
        cur = self.conn.execute("UPDATE items SET pinned=? WHERE id=?", (1 if pinned else 0, item_id))
        self.conn.commit()
        return cur.rowcount > 0

    def delete_item(self, item_id):
        cur = self.conn.execute("DELETE FROM items WHERE id=?", (item_id,))
        self.conn.commit()
        self._remove_thumb(item_id)
        return cur.rowcount > 0

    def clear(self, keep_pinned=True):
        if keep_pinned:
            rows = self.conn.execute("SELECT id FROM items WHERE pinned=0").fetchall()
            self.conn.execute("DELETE FROM items WHERE pinned=0")
        else:
            rows = self.conn.execute("SELECT id FROM items").fetchall()
            self.conn.execute("DELETE FROM items")
        self.conn.commit()
        for r in rows:
            self._remove_thumb(r["id"])
        self._last_fingerprint = None
        return len(rows)

    def clear_unpinned_on_start(self):
        if self.config.get("clear_on_reboot"):
            return self.clear(keep_pinned=True)
        return 0

    def prune(self):
        """按历史上限与自动清理策略修剪未固定条目。"""
        removed = []
        auto_min = self.config.get("auto_clear_minutes")
        if auto_min > 0:
            cutoff = time.time() - auto_min * 60
            rows = self.conn.execute(
                "SELECT id FROM items WHERE pinned=0 AND last_at < ?", (cutoff,)
            ).fetchall()
            for r in rows:
                removed.append(r["id"])
            if rows:
                self.conn.executemany("DELETE FROM items WHERE id=?", [(r["id"],) for r in rows])
                self.conn.commit()

        max_items = self.config.get("max_items")
        rows = self.conn.execute(
            "SELECT id FROM items WHERE pinned=0 ORDER BY last_at DESC LIMIT -1 OFFSET ?",
            (max_items,),
        ).fetchall()
        for r in rows:
            removed.append(r["id"])
        if rows:
            self.conn.executemany("DELETE FROM items WHERE id=?", [(r["id"],) for r in rows])
            self.conn.commit()
        for i in removed:
            self._remove_thumb(i)
        return len(removed)

    def stats(self):
        row = self.conn.execute(
            "SELECT COUNT(*) AS total, SUM(pinned) AS pinned FROM items"
        ).fetchone()
        return {"total": row["total"] or 0, "pinned": row["pinned"] or 0, "db": self.db_path}

    def _remove_thumb(self, item_id):
        path = os.path.join(CACHE_DIR, "thumbs", "%s.png" % item_id)
        try:
            if os.path.exists(path):
                os.unlink(path)
        except OSError:
            pass
