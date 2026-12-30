#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 10 Win+V 原生风格 GTK3 界面（精简版）。

仅保留 Win10 原生元素：标题栏「剪贴板」+「全部清除」、
单列灰底行 / 三列圆角卡片网格、图钉/删除、空状态。操作区（图钉 + ×）
仅在条目悬停时显示；已固定条目非悬停时常显右上角蓝色实心图钉标志，
未悬停保留等宽占位以避免布局抖动。条目级 enter/leave 事件过滤
INFERIOR 通知，规避子控件间移动导致的显隐竞态。设置窗口提供三选一互斥的历史策略。
"""

import contextlib
import os
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from . import x11
from .config import CACHE_DIR
from .store import kind_label

CSS = """
.panel {
    background-color: #ffffff;
    border: 1px solid #c6c6c6;
    border-radius: 4px;
}
.header {
    background-color: #ffffff;
    border-bottom: 1px solid #ededed;
}
.title {
    font-family: "Noto Sans CJK SC", "Microsoft YaHei", "WenQuanYi Micro Hei", sans-serif;
    font-size: 15px;
    font-weight: bold;
    color: #1a1a1a;
}
.link-btn {
    background: transparent;
    border: none;
    color: #0078d7;
    font-size: 12px;
    padding: 4px 8px;
}
.link-btn:hover { background-color: #e6f2fc; }
.icon-btn {
    background: transparent;
    border: none;
    padding: 4px;
}
.icon-btn:hover { background-color: #e6f2fc; }
.card {
    background-color: #fafafa;
    border: 1px solid #e5e5e5;
    border-radius: 4px;
}
.card:hover {
    background-color: #f2f8ff;
    border-color: #0078d7;
}
.card-text {
    color: #262626;
    font-size: 12px;
}
.card-meta {
    color: #8a8a8a;
    font-size: 10px;
}
.card-btn {
    background-color: transparent;
    border: none;
    padding: 1px;
}
.card-btn:hover { background-color: #e6f2fc; }
.card-btn.pinned { background-color: #cce8ff; }
/* 悬停操作区：图钉 + × 仅悬停显示；已固定条目非悬停时常显右上角蓝色实心图钉 */
.actions-slot { background: transparent; }
.pin-indicator { background: transparent; }
.card-item.pinned .pin-btn { background-color: #cce8ff; }
/* Win10 原生：单列灰底圆角行 */
.row-item {
    background-color: #f2f2f2;
    border-radius: 4px;
}
.row-item:hover {
    background-color: #e9e9e9;
}
.row-item.pinned {
    background-color: #e8f1fb;
}
.row-text {
    color: #1a1a1a;
    font-size: 13px;
}
.toolbar {
    background-color: #ffffff;
    border-bottom: 1px solid #ededed;
}
.tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: #4a4a4a;
    font-size: 12px;
    padding: 6px 11px;
}
.tab:hover { background-color: #f4f4f4; }
.tab.active {
    color: #0078d7;
    border-bottom-color: #0078d7;
    font-weight: bold;
}
.search {
    background: #f2f2f2;
    border: 1px solid transparent;
    border-radius: 3px;
    color: #262626;
    font-size: 12px;
    padding: 2px 8px;
}
.search:focus {
    background: #ffffff;
    border-color: #0078d7;
}
.statusbar {
    background-color: #f7f7f7;
    border-top: 1px solid #ededed;
    color: #767676;
    font-size: 10px;
}
.status-warn { color: #c75600; font-weight: bold; }
.card-badge {
    background-color: #e8e8e8;
    border-radius: 3px;
    color: #595959;
    font-size: 10px;
    padding: 0px 4px;
}
.empty-title { color: #4a4a4a; font-size: 14px; font-weight: bold; }
.empty-sub { color: #8a8a8a; font-size: 11px; }
.settings-heading { font-size: 13px; font-weight: bold; color: #0078d7; }
"""

# Win10 Segoe MDL2 风格线性 SVG 图标（零外部素材依赖）
SVG_PIN = """<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">
<path d="M5.5 2 L10.5 2 L10 6 L12 8 L11.2 9 L8.6 8.4 L8.4 13.5 L7.6 13.5 L7.4 8.4 L4.8 9 L4 8 L6 6 Z"
 fill="none" stroke="{color}" stroke-width="1.2" stroke-linejoin="round"/></svg>"""

SVG_PIN_FILLED = """<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">
<path d="M5.5 2 L10.5 2 L10 6 L12 8 L11.2 9 L8.6 8.4 L8.4 13.5 L7.6 13.5 L7.4 8.4 L4.8 9 L4 8 L6 6 Z"
 fill="{color}" stroke="{color}" stroke-width="1.0" stroke-linejoin="round"/></svg>"""

SVG_CLOSE = """<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">
<path d="M4 4 L12 12 M12 4 L4 12" stroke="{color}" stroke-width="1.5" stroke-linecap="round"/></svg>"""

SVG_GEAR = """<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24">
<path fill="{color}" fill-rule="evenodd" d="M19.43 12.98c.04-.32.07-.65.07-.98s-.03-.66-.08-.98l2.11-1.65c.19-.15.24-.42.12-.64l-2-3.46c-.12-.22-.37-.31-.6-.22l-2.49 1c-.52-.4-1.07-.73-1.68-.98l-.38-2.65C14.46 2.18 14.25 2 14 2h-4c-.25 0-.46.18-.5.42l-.38 2.65c-.61.25-1.17.59-1.68.98l-2.49-1c-.23-.09-.48 0-.6.22l-2 3.46c-.13.22-.07.49.12.64l2.11 1.65c-.05.32-.08.66-.08.98s.03.66.08.98l-2.11 1.65c-.19.15-.24.42-.12.64l2 3.46c.12.22.37.31.6.22l2.49-1c.52.4 1.07.73 1.68.98l.38 2.65c.05.24.26.42.5.42h4c.25 0 .46-.18.5-.42l.38-2.65c.61-.25 1.17-.58 1.68-.98l2.49 1c.23.09.48 0 .6-.22l2-3.46c.12-.22.07-.49-.12-.64l-2.1-1.65zM12 15.5c-1.93 0-3.5-1.57-3.5-3.5s1.57-3.5 3.5-3.5 3.5 1.57 3.5 3.5-1.57 3.5-3.5 3.5z"/></svg>"""

SVG_CLIPBOARD = """<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">
<rect x="5" y="5" width="22" height="24" rx="2.5" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>
<rect x="11" y="3" width="10" height="5" rx="1.5" fill="{bg}" stroke="{fg}" stroke-width="1.8"/>
<path d="M10 14 L22 14 M10 19 L22 19 M10 24 L17 24" stroke="{fg}" stroke-width="1.6" stroke-linecap="round"/></svg>"""

SVG_FILE = """<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">
<path d="M5 2.5 L14 2.5 L19 7.5 L19 21.5 L5 21.5 Z" fill="#eef5fc" stroke="#4a86c8" stroke-width="1.3" stroke-linejoin="round"/>
<path d="M14 2.5 L14 7.5 L19 7.5" fill="none" stroke="#4a86c8" stroke-width="1.3"/></svg>"""


TABS = [
    ("all", "全部"),
    ("text", "文本"),
    ("image", "图片"),
    ("file", "文件"),
    ("link", "链接"),
]


def svg_icon(template, size=16, color="#4a4a4a", **kw):
    try:
        data = template.format(color=color, **kw).encode("utf-8")
        loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
        loader.set_size(size, size)
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except Exception:
        return None


def relative_time(ts):
    delta = max(0, int(time.time() - ts))
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return "%d 分钟前" % (delta // 60)
    tm = time.localtime(ts)
    if time.localtime()[:3] == tm[:3]:
        return "%02d:%02d" % (tm[3], tm[4])
    return "%02d-%02d" % (tm[1], tm[2])


def make_thumbnail(item):
    """使用 GdkPixbuf 生成并缓存图片缩略图（零 Pillow 依赖）。"""
    path = os.path.join(CACHE_DIR, "thumbs", "%s.png" % item["id"])
    if os.path.exists(path):
        return path
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        loader.write(item["image"])
        loader.close()
        pix = loader.get_pixbuf()
        max_w, max_h = 172, 76
        w, h = pix.get_width(), pix.get_height()
        if w > 0 and h > 0:
            ratio = min(max_w / float(w), max_h / float(h), 1.0)
            if ratio < 1.0:
                pix = pix.scale_simple(max(1, int(w * ratio)), max(1, int(h * ratio)),
                                       GdkPixbuf.InterpType.BILINEAR)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pix.savev(path, "png", [], [])
        return path
    except Exception:
        return ""


# 两种样式的缩略图展示框（宽, 高）：精简版行内小图 / 增强版卡片大图
THUMB_BOX_NATIVE = (72, 44)
THUMB_BOX_ENHANCED = (168, 54)


def load_thumbnail_image(item, box):
    """统一缩略图加载：等比缩放至目标框内并居中显示。

    两种样式共用本函数，保证缩略图表现一致：
    1. 始终按目标框等比缩放（Gtk.Image.new_from_file 会按原图尺寸加载，
       大图会被裁切，看起来"没有缩略图"）；
    2. 固定 size_request，避免原图尺寸撑高行/卡片（FlowBox 均质布局会
       把整列拉到同一高度，导致面板溢出）；
    3. 水平垂直居中，与精简版原有的左对齐行为统一。
    """
    if not (item.get("kind") == "image" and item.get("image")):
        return None
    thumb = make_thumbnail(item)
    if not thumb or not os.path.exists(thumb):
        return None
    try:
        pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(thumb, box[0], box[1], True)
    except Exception:
        return None
    img = Gtk.Image.new_from_pixbuf(pix)
    img.set_size_request(box[0], box[1])
    img.set_halign(Gtk.Align.CENTER)
    img.set_valign(Gtk.Align.CENTER)
    return img


def apply_css():
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


class ClipboardPanel(Gtk.Window):
    """剪贴板历史浮层：win10 原生精简 / enhanced 增强双样式。"""

    def __init__(self, controller):
        Gtk.Window.__init__(self, type=Gtk.WindowType.POPUP)
        self.controller = controller
        self.config = controller.config
        self.store = controller.store
        self.enhanced = self.config.get("style") == "enhanced"

        self.set_title("剪贴板")
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        w, h = (648, 440) if self.enhanced else (380, 560)
        self.set_default_size(w, h)
        self.set_size_request(w, h)
        self.set_resizable(False)
        self.set_accept_focus(True)
        self.connect("delete-event", self._on_delete)
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("key-press-event", self._on_key_press)

        self.items = []
        self.current_tab = "all"
        self.query = ""
        self._suppress_focus_out = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.get_style_context().add_class("panel")
        self.add(root)
        root.pack_start(self._build_header(), False, False, 0)
        if self.enhanced:
            root.pack_start(self._build_toolbar(), False, False, 0)
        root.pack_start(self._build_content(), True, True, 0)
        if self.enhanced:
            root.pack_start(self._build_statusbar(), False, False, 0)

        self.refresh()

    def _icon_image(self, template, size=16, color="#4a4a4a"):
        pix = svg_icon(template, size=size, color=color)
        return Gtk.Image.new_from_pixbuf(pix) if pix else Gtk.Label(label="*")

    def _build_header(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6,
                      margin_left=16, margin_right=12, margin_top=10, margin_bottom=10)
        bar.get_style_context().add_class("header")
        title = Gtk.Label(label="剪贴板", xalign=0)
        title.get_style_context().add_class("title")
        bar.pack_start(title, True, True, 0)

        self.clear_btn = Gtk.Button(label="全部清除")
        self.clear_btn.get_style_context().add_class("link-btn")
        self.clear_btn.set_tooltip_text("清除所有未固定的历史条目")
        self.clear_btn.connect("clicked", self._on_clear_all)
        bar.pack_start(self.clear_btn, False, False, 0)

        if self.enhanced:
            self.pin_filter_btn = Gtk.Button()
            self.pin_filter_btn.get_style_context().add_class("icon-btn")
            self.pin_filter_btn.set_image(self._icon_image(SVG_PIN, 15, "#767676"))
            self.pin_filter_btn.set_tooltip_text("仅显示已固定条目")
            self.pin_filter_btn.connect("clicked", lambda b: self._on_pin_filter())
            bar.pack_start(self.pin_filter_btn, False, False, 0)

        settings_btn = Gtk.Button()
        settings_btn.get_style_context().add_class("icon-btn")
        settings_btn.set_image(self._icon_image(SVG_GEAR, 15, "#4a4a4a"))
        settings_btn.set_tooltip_text("剪贴板设置")
        settings_btn.connect("clicked", lambda b: self.controller.open_settings())
        bar.pack_start(settings_btn, False, False, 0)
        return bar

    def _build_toolbar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4,
                      margin_left=10, margin_right=12)
        bar.get_style_context().add_class("toolbar")
        self.tab_buttons = {}
        for key, label in TABS:
            btn = Gtk.Button(label=label)
            btn.get_style_context().add_class("tab")
            btn.connect("clicked", lambda b, k=key: self._switch_tab(k))
            bar.pack_start(btn, False, False, 0)
            self.tab_buttons[key] = btn
        bar.pack_start(Gtk.Box(), True, True, 0)

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("搜索剪贴板历史")
        self.search.set_size_request(190, -1)
        self.search.get_style_context().add_class("search")
        self.search.connect("search-changed", self._on_search_changed)
        self.search.connect("button-press-event", self._on_search_click)
        bar.pack_start(self.search, False, False, 0)
        self._update_tabs()
        return bar

    def _build_statusbar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                      margin_left=14, margin_right=14, margin_top=5, margin_bottom=5)
        bar.get_style_context().add_class("statusbar")
        self.status_left = Gtk.Label(label="", xalign=0)
        bar.pack_start(self.status_left, True, True, 0)
        self.status_right = Gtk.Label(label="1-9 快速粘贴   ·   Esc 关闭", xalign=1)
        bar.pack_start(self.status_right, False, False, 0)
        return bar

    def _build_content(self):
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.set_shadow_type(Gtk.ShadowType.NONE)

        self.flow = Gtk.FlowBox()
        self.flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flow.set_homogeneous(not self.enhanced)
        if self.enhanced:
            self.flow.set_min_children_per_line(3)
            self.flow.set_max_children_per_line(3)
            self.flow.set_column_spacing(10)
            self.flow.set_row_spacing(10)
            self.flow.set_margin_left(14)
            self.flow.set_margin_right(14)
            self.flow.set_margin_top(12)
            self.flow.set_margin_bottom(12)
        else:
            # Win10 原生：单列竖排列表（小面板、条目纵向堆叠）
            self.flow.set_min_children_per_line(1)
            self.flow.set_max_children_per_line(1)
            self.flow.set_column_spacing(0)
            self.flow.set_row_spacing(6)
            self.flow.set_margin_left(8)
            self.flow.set_margin_right(8)
            self.flow.set_margin_top(8)
            self.flow.set_margin_bottom(8)
        self.flow.connect("child-activated", self._activate_child)

        self.empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                                 halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        pix = svg_icon(SVG_CLIPBOARD, 48, color="#b4b4b4", bg="#f8f8f8")
        if pix:
            self.empty_box.pack_start(Gtk.Image.new_from_pixbuf(pix), False, False, 4)
        t = Gtk.Label(label="剪贴板为空")
        t.get_style_context().add_class("empty-title")
        self.empty_box.pack_start(t, False, False, 0)
        s = Gtk.Label(label="复制文本、图片或文件后，按 Win+V 查看历史")
        s.get_style_context().add_class("empty-sub")
        self.empty_box.pack_start(s, False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.add_named(self.scrolled, "list")
        self.stack.add_named(self.empty_box, "empty")
        self.scrolled.add(self.flow)
        return self.stack

    # ---------- 数据与渲染 ----------

    def refresh(self):
        stats = self.store.stats()
        if self.enhanced:
            self.items = self.store.list_items(
                kind=self.current_tab if self.current_tab != "all" else "all",
                query=self.query,
                pinned_only=(self.current_tab == "pinned"),
            )
        else:
            self.items = self.store.list_items()
        # 防御历史库残留的空内容条目：summary 为空且无图片/文件时跳过，
        # 避免渲染出只有图钉/叉号的灰底空白行
        self.items = [
            it for it in self.items
            if (it.get("summary") or "").strip()
            or it.get("kind") == "image"
            or it.get("files")
        ]
        for child in self.flow.get_children():
            self.flow.remove(child)

        if not self.items:
            self.stack.set_visible_child_name("empty")
        else:
            for idx, item in enumerate(self.items):
                self.flow.add(self._make_card(item, idx))
            self.stack.set_visible_child_name("list")
            self.flow.show_all()
            # show_all() 会覆盖悬停显隐初始态：重放「操作区隐藏 + 固定图钉常显」
            self._apply_all_hover_initial()

        if self.enhanced:
            status = "共 %d 项 · 已固定 %d 项" % (stats["total"], stats["pinned"])
            if self.config.get("privacy_mode"):
                status += "   ·   隐私模式：不记录历史"
                self.status_left.get_style_context().add_class("status-warn")
            else:
                self.status_left.get_style_context().remove_class("status-warn")
            self.status_left.set_label(status)

    def _apply_all_hover_initial(self):
        for child in self.flow.get_children():
            ebox = child.get_child()
            fn = getattr(ebox, "_apply_hover_initial", None)
            if fn is not None:
                fn()

    def _make_card(self, item, idx=0):
        if self.enhanced:
            return self._make_enhanced_card(item, idx)
        return self._make_native_row(item)

    def _make_native_row(self, item):
        """Win10 原生条目：单列灰底圆角行，左侧缩略图/图标，中间两行文本，右侧图钉+叉号。"""
        ebox = Gtk.EventBox()
        ebox.set_size_request(-1, 70)  # 对齐 Rust native_row .height(70.0)
        ebox.get_style_context().add_class("row-item")
        if item["pinned"]:
            ebox.get_style_context().add_class("pinned")
        ebox.connect("button-press-event", self._on_card_click, item)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10,
                      margin_left=12, margin_right=10)
        row.set_size_request(-1, 70)
        ebox.add(row)

        # 左侧：图片缩略图 / 文件图标（缩略图等比压至 72x44：
        # Gtk.Image 的最小尺寸受原图约束，会撑大整行；行固定 70px 并
        # 关闭 FlowBox 均质布局，避免缩略图把整行连带撑高）
        thumb_img = load_thumbnail_image(item, THUMB_BOX_NATIVE)
        if thumb_img is not None:
            thumb_img.set_valign(Gtk.Align.CENTER)
            row.pack_start(thumb_img, False, False, 0)
        elif item["kind"] == "file":
            icon = svg_icon(SVG_FILE, 22)
            if icon:
                ib = Gtk.Image.new_from_pixbuf(icon)
                ib.set_valign(Gtk.Align.CENTER)
                row.pack_start(ib, False, False, 0)

        # 中间：文本预览（两行省略，垂直居中）
        summary = item.get("summary") or ("[图片]" if item["kind"] == "image" else "")
        lb = Gtk.Label(label=summary, xalign=0, lines=2, wrap=True, ellipsize=3)
        lb.set_valign(Gtk.Align.CENTER)
        lb.get_style_context().add_class("row-text")
        if item["kind"] == "link":
            lb.set_markup('<span foreground="#0078d7">%s</span>' %
                          GLib.markup_escape_text(summary))
        row.pack_start(lb, True, True, 0)

        # 右侧：图钉 + 叉号仅悬停显示；已固定条目非悬停时常显右上角蓝色实心图钉，
        # 定宽占位避免悬停切换导致布局抖动
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        actions.set_valign(Gtk.Align.CENTER)
        pin_btn = Gtk.Button()
        pin_btn.set_size_request(22, 22)
        pin_btn.get_style_context().add_class("card-btn")
        pin_btn.get_style_context().add_class("pin-btn")
        if item["pinned"]:
            pin_btn.get_style_context().add_class("pinned")
            pin_btn.set_image(self._icon_image(SVG_PIN_FILLED, 13, "#0078d7"))
        else:
            pin_btn.set_image(self._icon_image(SVG_PIN, 13, "#a0a0a0"))
        pin_btn.set_tooltip_text("取消固定" if item["pinned"] else "固定此条目")
        pin_btn.connect("button-press-event", lambda w, e, eb=ebox: self._mark_action(eb))
        pin_btn.connect("clicked", lambda b, i=item: self._on_pin(i))
        actions.pack_start(pin_btn, False, False, 0)

        del_btn = Gtk.Button()
        del_btn.set_size_request(22, 22)
        del_btn.get_style_context().add_class("card-btn")
        del_btn.set_image(self._icon_image(SVG_CLOSE, 13, "#a0a0a0"))
        del_btn.set_tooltip_text("删除")
        del_btn.connect("button-press-event", lambda w, e, eb=ebox: self._mark_action(eb))
        del_btn.connect("clicked", lambda b, i=item: self._on_delete_item(i))
        actions.pack_start(del_btn, False, False, 0)

        indicator = (self._icon_image(SVG_PIN_FILLED, 13, "#0078d7")
                     if item["pinned"] else None)
        slot = self._make_actions_slot(actions, indicator, 46, 22)
        row.pack_start(slot, False, False, 0)
        self._bind_hover_actions(ebox, actions, indicator)

        ebox.item = item
        return self._wrap_child(ebox)

    def _make_enhanced_card(self, item, idx=0):
        ebox = Gtk.EventBox()
        ebox.set_size_request(186, 110)
        ebox.get_style_context().add_class("card-item")
        if item["pinned"]:
            ebox.get_style_context().add_class("pinned")
        ebox.connect("button-press-event", self._on_card_click, item)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                       margin_left=9, margin_right=9, margin_top=7, margin_bottom=6)
        card.get_style_context().add_class("card")
        ebox.add(card)

        # 操作栏：图钉 +（Win10 原生「…」菜单 / 增强版「×」）
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=1)
        pin_btn = Gtk.Button()
        pin_btn.set_size_request(20, 20)
        pin_btn.get_style_context().add_class("card-btn")
        pin_btn.get_style_context().add_class("pin-btn")
        if item["pinned"]:
            pin_btn.get_style_context().add_class("pinned")
            pin_btn.set_image(self._icon_image(SVG_PIN_FILLED, 13, "#0078d7"))
        else:
            pin_btn.set_image(self._icon_image(SVG_PIN, 13, "#a0a0a0"))
        pin_btn.set_tooltip_text("取消固定" if item["pinned"] else "固定此条目")
        pin_btn.connect("button-press-event", lambda w, e, eb=ebox: self._mark_action(eb))
        pin_btn.connect("clicked", lambda b, i=item: self._on_pin(i))
        actions.pack_start(pin_btn, False, False, 0)

        del_btn = Gtk.Button()
        del_btn.set_size_request(20, 20)
        del_btn.get_style_context().add_class("card-btn")
        del_btn.set_image(self._icon_image(SVG_CLOSE, 13, "#a0a0a0"))
        del_btn.set_tooltip_text("删除")
        del_btn.connect("button-press-event", lambda w, e, eb=ebox: self._mark_action(eb))
        del_btn.connect("clicked", lambda b, i=item: self._on_delete_item(i))
        actions.pack_start(del_btn, False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        # 图片条目：与精简版共用同一缩略图加载函数（等比缩放 + 居中 + 定尺寸），
        # 避免按原图尺寸加载导致大图被卡片裁切、看起来"没有缩略图"
        thumb_img = load_thumbnail_image(item, THUMB_BOX_ENHANCED)
        if thumb_img is not None:
            body.pack_start(thumb_img, True, True, 0)
        elif item["kind"] == "image":
            lb = Gtk.Label(label="[图片]", xalign=0.5)
            lb.get_style_context().add_class("card-text")
            body.pack_start(lb, True, True, 0)
        else:
            summary = item.get("summary") or ""
            if item["kind"] == "file" and item.get("files"):
                icon = svg_icon(SVG_FILE, 20)
                fbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                if icon:
                    fbox.pack_start(Gtk.Image.new_from_pixbuf(icon), False, False, 0)
                lb = Gtk.Label(label=summary, xalign=0, lines=3, wrap=True, ellipsize=3)
                lb.get_style_context().add_class("card-text")
                fbox.pack_start(lb, True, True, 0)
                body.pack_start(fbox, True, True, 0)
            else:
                lb = Gtk.Label(label=summary, xalign=0, lines=3, wrap=True, ellipsize=3)
                lb.set_line_wrap_mode(2)
                lb.get_style_context().add_class("card-text")
                if item["kind"] == "link":
                    lb.set_markup('<span foreground="#0078d7">%s</span>' %
                                  GLib.markup_escape_text(summary))
                body.pack_start(lb, True, True, 0)

        if self.enhanced:
            # 增强版：元信息头 + 内容 + 底部徽章/固定标记
            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            meta = Gtk.Label(
                label="%s · %s" % (kind_label(item["kind"]), relative_time(item["last_at"])),
                xalign=0,
            )
            meta.get_style_context().add_class("card-meta")
            header.pack_start(meta, True, True, 0)
            indicator = (self._icon_image(SVG_PIN_FILLED, 13, "#0078d7")
                         if item["pinned"] else None)
            slot = self._make_actions_slot(actions, indicator, 41, 20)
            header.pack_start(slot, False, False, 0)
            self._bind_hover_actions(ebox, actions, indicator)
            card.pack_start(header, False, False, 0)
            card.pack_start(body, True, True, 0)
            footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            if idx < 9:
                badge = Gtk.Label(label=str(idx + 1))
                badge.get_style_context().add_class("card-badge")
                footer.pack_start(badge, False, False, 0)
            if item["pinned"]:
                pin_lbl = Gtk.Label(label="已固定", xalign=1)
                pin_lbl.get_style_context().add_class("card-meta")
                footer.pack_start(pin_lbl, True, True, 0)
            card.pack_start(footer, False, False, 0)

        ebox.item = item
        return self._wrap_child(ebox)

    @staticmethod
    def _wrap_child(widget):
        child = Gtk.FlowBoxChild()
        # 默认 FlowBox 会把单行子项纵向拉伸填满整个可用高度（约 490px），
        # 导致灰底条目变成大色块；START 对齐让行保持自然高度（精简版 70px）
        child.set_valign(Gtk.Align.START)
        child.set_halign(Gtk.Align.FILL)
        child.add(widget)
        return child

    # ---------- 交互 ----------

    @staticmethod
    def _make_actions_slot(actions, indicator, width, height):
        """定宽操作区容器：悬停时放图钉+×，非悬停时等宽占位或常显蓝色图钉。"""
        slot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        slot.get_style_context().add_class("actions-slot")
        slot.set_size_request(width, height)
        slot.set_halign(Gtk.Align.END)
        slot.set_valign(Gtk.Align.CENTER)
        slot.pack_start(actions, False, False, 0)
        if indicator is not None:
            indicator.set_halign(Gtk.Align.END)
            indicator.set_valign(Gtk.Align.CENTER)
            indicator.get_style_context().add_class("pin-indicator")
            slot.pack_start(indicator, False, False, 0)
        return slot

    @staticmethod
    def _bind_hover_actions(ebox, actions, indicator):
        """条目级悬停显隐：仅响应真实边界穿越，忽略 INFERIOR 子控件事件避免抖动。

        show_all() 会把 actions 重新置为可见，因此把「默认隐藏操作区、
        固定条目常显图钉」的初始态挂到 ebox，供 refresh 的 show_all() 后重放。
        """
        def apply_initial():
            actions.set_visible(False)
            if indicator is not None:
                indicator.set_visible(True)

        def on_enter(widget, event):
            if event.detail == Gdk.NotifyType.INFERIOR:
                return False
            actions.set_visible(True)
            if indicator is not None:
                indicator.set_visible(False)
            return False

        def on_leave(widget, event):
            if event.detail == Gdk.NotifyType.INFERIOR:
                return False
            apply_initial()
            return False

        ebox.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        ebox.connect("enter-notify-event", on_enter)
        ebox.connect("leave-notify-event", on_leave)
        ebox._apply_hover_initial = apply_initial
        apply_initial()

    @staticmethod
    def _mark_action(ebox):
        """标记本次点击落在操作按钮上，防止冒泡触发整卡粘贴；返回 False 不阻断 clicked。"""
        ebox._ignore_click = True
        return False

    def _on_card_click(self, widget, event, item):
        if getattr(widget, "_ignore_click", False):
            widget._ignore_click = False
            return True
        if event.button == 1:
            self.controller.paste_item(item)
        return True

    def _activate_child(self, flow, child):
        widget = child.get_child()
        if hasattr(widget, "item") and widget.item:
            self.controller.paste_item(widget.item)

    def _on_pin(self, item):
        self.store.set_pinned(item["id"], not item["pinned"])
        self.refresh()

    def _on_delete_item(self, item):
        self.store.delete_item(item["id"])
        self.refresh()

    def _on_clear_all(self, btn):
        self.store.clear(keep_pinned=True)
        self.refresh()

    # ---------- 增强版专属交互 ----------

    def _switch_tab(self, key):
        self.current_tab = key
        self._update_tabs()
        self.refresh()

    def _on_pin_filter(self):
        self.current_tab = "pinned" if self.current_tab != "pinned" else "all"
        self._update_tabs()
        self.refresh()

    def _update_tabs(self):
        for key, btn in self.tab_buttons.items():
            if key == self.current_tab:
                btn.get_style_context().add_class("active")
            else:
                btn.get_style_context().remove_class("active")
        if hasattr(self, "pin_filter_btn"):
            pix = svg_icon(SVG_PIN_FILLED if self.current_tab == "pinned" else SVG_PIN, 15,
                           "#0078d7" if self.current_tab == "pinned" else "#767676")
            if pix:
                self.pin_filter_btn.set_image(Gtk.Image.new_from_pixbuf(pix))

    def _on_search_changed(self, entry):
        self.query = entry.get_text().strip()
        self.refresh()

    def _on_search_click(self, widget, event):
        self.set_focus(widget)
        widget.grab_focus()
        with contextlib.suppress(Exception):
            from gi.repository import GdkX11  # noqa: F401
            x11.set_focus_window(self.get_window().get_xid())
        return False

    def _on_key_press(self, widget, event):
        # 仅面板取得焦点时响应；不注册任何全局数字键抓取，避免干扰输入法选词
        keyval = event.keyval
        state = event.state
        if keyval == Gdk.KEY_Escape:
            self.controller.hide_panel()
            return True
        if self.enhanced and (state & Gdk.ModifierType.CONTROL_MASK) and keyval == Gdk.KEY_f:
            self.search.grab_focus()
            return True
        if self.enhanced and self.search.has_focus():
            return False  # 搜索框输入数字/文本时不拦截
        if Gdk.KEY_1 <= keyval <= Gdk.KEY_9:
            idx = keyval - Gdk.KEY_1
            if idx < len(self.items):
                self.controller.paste_item(self.items[idx])
            return True
        return False

    def _on_focus_out(self, widget, event):
        if self._suppress_focus_out or self.controller.settings_open:
            return False
        if self.is_visible():
            self.controller.hide_panel()
        return False

    def _on_delete(self, widget, event):
        self.controller.hide_panel()
        return True

    # ---------- 显隐 ----------

    def present_at_center(self):
        screen = self.get_screen()
        w, _ = self.get_size()
        sw, sh = screen.get_width(), screen.get_height()
        x = max(0, (sw - w) // 2)
        y = max(0, int(sh * 0.22))
        self.move(x, y)
        self.show_all()
        self.refresh()
        self._apply_all_hover_initial()
        self._suppress_focus_out = True
        self.present()
        self.grab_focus()
        # POPUP 显式设置 X 焦点，确保面板内 Esc/1-9 生效，不影响面板外输入
        with contextlib.suppress(Exception):
            from gi.repository import GdkX11  # noqa: F401
            xid = self.get_window().get_xid()
            GLib.timeout_add(20, lambda: (x11.set_focus_window(xid), False)[1])
        GLib.timeout_add(160, self._clear_focus_suppress)

    def _clear_focus_suppress(self):
        self._suppress_focus_out = False
        return False


class SettingsWindow(Gtk.Window):
    """Win10 设置风格的剪贴板配置窗口。"""

    def __init__(self, controller):
        Gtk.Window.__init__(self, type=Gtk.WindowType.TOPLEVEL)
        self.controller = controller
        self.config = controller.config
        self.set_title("剪贴板设置")
        self.set_default_size(440, 520)
        # 固定窗口尺寸：内容放进可滚动容器，避免选项增多把窗口撑高
        self.set_size_request(440, 520)
        self.set_resizable(False)
        self.set_border_width(16)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.connect("destroy", lambda w: self.controller.on_settings_closed())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_shadow_type(Gtk.ShadowType.NONE)
        self.add(scroller)
        scroller.add(box)

        def heading(text):
            label = Gtk.Label(label=text, xalign=0)
            label.get_style_context().add_class("settings-heading")
            box.pack_start(label, False, False, 6)

        def row(label, widget):
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, margin_left=8)
            caption = Gtk.Label(label=label, xalign=0)
            caption.set_size_request(140, -1)
            r.pack_start(caption, False, False, 0)
            r.pack_start(widget, True, True, 0)
            box.pack_start(r, False, False, 2)
            return r

        heading("界面样式")
        self.radio_win10 = Gtk.RadioButton.new_with_label_from_widget(
            None, "Win10 原生精简（标题栏 + 卡片网格）")
        self.radio_enhanced = Gtk.RadioButton.new_with_label_from_widget(
            self.radio_win10, "增强版（分类标签 / 搜索 / 状态栏 / 数字徽章）")
        self.radio_win10.connect("toggled", self._on_style_toggled)
        self.radio_enhanced.connect("toggled", self._on_style_toggled)
        if self.config.get("style") == "enhanced":
            self.radio_enhanced.set_active(True)
        else:
            self.radio_win10.set_active(True)
        box.pack_start(self.radio_win10, False, False, 2)
        box.pack_start(self.radio_enhanced, False, False, 2)

        heading("常规")
        self.hotkey_entry = Gtk.Entry()
        self.hotkey_entry.set_text(self.config.get("hotkey"))
        row("全局快捷键", self.hotkey_entry)

        self.desktop_hotkey_check = Gtk.CheckButton(
            label="由桌面会话接管热键（实验性）")
        self.desktop_hotkey_check.set_tooltip_text(
            "把 Win+V 登记到 UKUI 桌面快捷键，由桌面常驻进程抢占按键。\n"
            "本机实测：桌面只占用按键、不派发动作，登记后反而会导致热键无响应，"
            "故默认关闭。")
        self.desktop_hotkey_check.set_active(self.config.get("hotkey_desktop"))
        box.pack_start(self.desktop_hotkey_check, False, False, 2)

        _owned, _desc = self.controller.desktop_hotkey_state()
        self.hotkey_state_label = Gtk.Label(label="当前：%s" % _desc, xalign=0)
        self.hotkey_state_label.set_line_wrap(True)
        self.hotkey_state_label.get_style_context().add_class("card-meta")
        box.pack_start(self.hotkey_state_label, False, False, 4)

        self.max_spin = Gtk.SpinButton.new_with_range(1, 500, 1)
        self.max_spin.set_value(self.config.get("max_items"))
        row("历史记录上限", self.max_spin)

        # 保存历史与隐私模式严格互斥：三选一单选组
        heading("历史记录策略（三选一，互斥）")
        self.radio_persist = Gtk.RadioButton.new_with_label_from_widget(
            None, "保存历史到磁盘（SQLite WAL，重启后保留）")
        self.radio_memory = Gtk.RadioButton.new_with_label_from_widget(
            self.radio_persist, "仅本次会话记录（不落盘，退出清空）")
        self.radio_privacy = Gtk.RadioButton.new_with_label_from_widget(
            self.radio_persist, "隐私模式（不记录任何历史）")
        if self.config.get("privacy_mode"):
            self.radio_privacy.set_active(True)
        elif self.config.get("persist"):
            self.radio_persist.set_active(True)
        else:
            self.radio_memory.set_active(True)
        for rb in (self.radio_persist, self.radio_memory, self.radio_privacy):
            box.pack_start(rb, False, False, 2)

        self.reboot_check = Gtk.CheckButton(label="重启时清空未固定条目（政务终端推荐）")
        self.reboot_check.set_active(self.config.get("clear_on_reboot"))
        box.pack_start(self.reboot_check, False, False, 2)

        heading("自动清理与排除")
        self.auto_spin = Gtk.SpinButton.new_with_range(0, 1440, 5)
        self.auto_spin.set_value(self.config.get("auto_clear_minutes"))
        row("自动清除(分钟, 0=关闭)", self.auto_spin)

        self.exclude_entry = Gtk.Entry()
        self.exclude_entry.set_text(", ".join(self.config.get("exclude_apps")))
        self.exclude_entry.set_placeholder_text("如 firefox, chromium, gnome-terminal")
        row("排除的应用", self.exclude_entry)

        self.autostart_check = Gtk.CheckButton(label="登录时自动启动")
        self.autostart_check.set_active(self.config.get("autostart"))
        box.pack_start(self.autostart_check, False, False, 2)

        note = Gtk.Label(
            label="合规提示：本工具仅在本地保存，不进行云同步。\n"
                  "X11 下任意进程可读取剪贴板，请勿在涉密终端记录\n"
                  "案卷、口令或身份证号等敏感信息。",
            xalign=0, wrap=True, justify=2,
        )
        note.set_line_wrap(True)
        note.override_color(Gtk.StateFlags.NORMAL, Gdk.RGBA(0.55, 0.35, 0.05, 1.0))
        box.pack_start(note, False, False, 10)

        spacer = Gtk.Box()
        box.pack_start(spacer, True, True, 0)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label="取消")
        cancel.connect("clicked", lambda b: self.destroy())
        save = Gtk.Button(label="保存")
        save.get_style_context().add_class("suggested-action")
        save.connect("clicked", self._on_save)
        btns.pack_start(cancel, False, False, 0)
        btns.pack_start(save, False, False, 0)
        box.pack_start(btns, False, False, 0)
        self.show_all()

    def _on_style_toggled(self, btn):
        """样式单选即时生效并重建左侧预览，无需点保存。"""
        if not btn.get_active():
            return
        style = "enhanced" if self.radio_enhanced.get_active() else "win10"
        if self.config.get("style") == style:
            return
        self.config.set("style", style)
        self.controller.rebuild_panel()
        self.controller.preview_panel()

    def _on_save(self, btn):
        try:
            hotkey = self.hotkey_entry.get_text().strip() or "Super+V"
            from .x11 import parse_hotkey
            parse_hotkey(hotkey)
        except ValueError as exc:
            d = Gtk.MessageDialog(transient_for=self, message_type=Gtk.MessageType.ERROR,
                                  buttons=Gtk.ButtonsType.OK, text="快捷键无效：%s" % exc)
            d.run()
            d.destroy()
            return
        apps = [x.strip() for x in self.exclude_entry.get_text().split(",") if x.strip()]
        old_hotkey = self.config.get("hotkey")
        self.config.update({
            "style": "enhanced" if self.radio_enhanced.get_active() else "win10",
            "hotkey": hotkey,
            "hotkey_desktop": self.desktop_hotkey_check.get_active(),
            "max_items": int(self.max_spin.get_value()),
            "persist": self.radio_persist.get_active(),
            "privacy_mode": self.radio_privacy.get_active(),
            "clear_on_reboot": self.reboot_check.get_active(),
            "auto_clear_minutes": int(self.auto_spin.get_value()),
            "exclude_apps": apps,
            "autostart": self.autostart_check.get_active(),
        })
        self.controller.apply_retention_policy()
        self.controller.on_settings_saved(old_hotkey)
        self.destroy()


class TrayIcon:
    """系统托盘图标：左键切换面板，右键快捷菜单。"""

    def __init__(self, controller):
        self.controller = controller
        self.icon = Gtk.StatusIcon()
        pix = svg_icon(SVG_CLIPBOARD, 32, color="#0078d7", bg="#ffffff")
        if pix:
            self.icon.set_from_pixbuf(pix)
        self.icon.set_tooltip_text("Win10风格剪贴板 for KYLIN")
        self.icon.connect("activate", lambda i: self.controller.toggle_panel())
        self.icon.connect("popup-menu", self._on_menu)

    def _on_menu(self, icon, button, time_):
        menu = Gtk.Menu()
        item = Gtk.MenuItem(label="显示/隐藏剪贴板 (Win+V)")
        item.connect("activate", lambda m: self.controller.toggle_panel())
        menu.append(item)

        clear = Gtk.MenuItem(label="清空未固定历史")
        clear.connect("activate", lambda m: (self.controller.store.clear(keep_pinned=True),
                                             self.controller.panel.refresh()))
        menu.append(clear)

        priv = Gtk.CheckMenuItem(label="隐私模式（不记录）")
        priv.set_active(self.controller.config.get("privacy_mode"))
        priv.connect("toggled", self._on_privacy_toggle)
        menu.append(priv)

        menu.append(Gtk.SeparatorMenuItem())

        settings = Gtk.MenuItem(label="设置…")
        settings.connect("activate", lambda m: self.controller.open_settings())
        menu.append(settings)

        quit_item = Gtk.MenuItem(label="退出")
        quit_item.connect("activate", lambda m: self.controller.quit())
        menu.append(quit_item)

        menu.show_all()
        menu.popup(None, None, Gtk.StatusIcon.position_menu, self.icon, button, time_)

    def _on_privacy_toggle(self, item):
        self.controller.config.set("privacy_mode", item.get_active())
        self.controller.apply_retention_policy()
