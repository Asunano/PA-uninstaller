"""GTK 主窗口：与 Qt 版逐项对齐（列表、详情、右键菜单、卸载流程、布局持久化）。

差异说明（GTK 自身限制，非功能缺失）：
- GTK3 的表头没有「双击分隔线」信号，自动列宽改为：筛选/模式变化时自动贴合包名列，
  以及右键菜单「自适应列宽」对当前所有列贴合。
- GTK3 没有 QSettings，布局存 ~/.config/pa-uninstaller/ui-gtk.json。
"""

import csv
import html
import json
import os
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from ..backends import detect_backend
from ..backends.base import display_name_of
from ..core.format import human_size
from ..core.fs import path_size
from ..core import animation
from ..core.leftovers import HOME_LEFTOVERS, SYSTEM_LEFTOVERS
from ..core.metrics import pt, px, set_scale, ui_scale_for_screen
from ..core.privilege import elevation
from .dialogs import (AboutDialog, CommandDialog, LeftoverDialog, PackageFilesDialog,
                      ask_confirm, manual_fallback)
from .icons import IconResolver, app_icon, glyph_icon, tabler_refresh
from .renderers import CheckRenderer
from .model import (
    COL_CHECK, COL_DATE, COL_DESC, COL_ICON, COL_KIND, COL_KIND_DIM,
    COL_NAME, COL_PKG, COL_SIZE, COL_VERSION, MODE_DESKTOP, PackageStore)

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME",
                                         os.path.expanduser("~/.config")), "pa-uninstaller")
CONFIG_FILE = os.path.join(CONFIG_DIR, "ui-gtk.json")

LAYOUT_VERSION = 5

COLUMN_CAPS = {
    COL_NAME: (120, 360),
    COL_VERSION: (90, 180),
    COL_SIZE: (90, 130),
    COL_DATE: (90, 140),
    COL_KIND: (50, 90),
    COL_DESC: (200, 520),
}


def load_settings():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, CONFIG_FILE)
    except OSError:
        pass


class Window(Gtk.ApplicationWindow):
    def __init__(self, app, backend):
        super().__init__(application=app)
        self.backend = backend or detect_backend()
        if self.backend is None:
            raise RuntimeError("没有可用的包管理器后端")

        set_scale(ui_scale_for_screen())
        self.icons = IconResolver(size=px(22))
        self.model = PackageStore(self.icons)
        self.settings = load_settings()

        self.packages = {}
        self.desktop_packages = set()
        self.icon_names = {}
        self._row_path = {}
        self._search_source = 0
        self._warm_queue = []
        self._loading = False
        self._loader = None
        self._anchor_name = None
        self._sort_column = COL_NAME
        self._sort_ascending = True

        self.set_title("PA-uninstaller")
        screen = Gdk.Screen.get_default()
        if screen is not None:
            self.set_default_size(min(px(1000), int(screen.get_width() * 0.58)),
                                  min(px(650), int(screen.get_height() * 0.66)))
        else:
            self.set_default_size(px(1000), px(650))
        self.set_size_request(min(px(620), px(400)) + px(0), px(400))
        icon = app_icon(px(64)) or self.icons.named("edit-delete")
        if icon is not None:
            self.set_icon(icon)
        self._apply_css()

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        root.set_border_width(px(10))
        self.add(root)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        bar.get_style_context().add_class("toolbar")
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("搜索包名或描述（Ctrl+F）")
        self.search.connect("search-changed", self.on_search_changed)
        bar.pack_start(self.search, True, True, 0)
        self.mode = Gtk.ComboBoxText()
        for label in ("桌面应用", "全部包", "仅显式安装", "仅依赖"):
            self.mode.append_text(label)
        self.mode.set_active(MODE_DESKTOP)
        self.mode.connect("changed", lambda *_: self.apply_filter())
        bar.pack_start(self.mode, False, False, 0)
        self.btn_refresh = self._tool_button("refresh", "刷新",
                                             "重新读取软件包列表（Ctrl+R）",
                                             lambda *_: self.reload())
        bar.pack_start(self.btn_refresh, False, False, 0)
        self.btn_about = self._tool_button("info", "关于", "关于本软件",
                                           lambda *_: self.show_about())
        bar.pack_start(self.btn_about, False, False, 0)
        root.pack_start(bar, False, False, 0)

        # ---- 列表 + 详情
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        root.pack_start(self.paned, True, True, 0)

        self.tree = Gtk.TreeView(model=self.model.sorted)
        self.tree.set_enable_search(False)
        self.tree.set_rubber_banding(True)
        self.tree.set_headers_clickable(True)
        self.tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self._build_columns()
        self.tree.connect("row-activated", self.on_row_activated)
        self.tree.connect("button-press-event", self.on_button_press)
        self.tree.get_selection().connect("changed", self.on_selection_changed)
        self.model.sorted.connect("sort-column-changed", self.on_sort_changed)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.tree)
        self.paned.pack1(scroller, True, False)

        self.details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        self.details_box.set_border_width(px(4))
        details_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        details_title = Gtk.Label(label="详情")
        details_title.get_style_context().add_class("dim-label")
        details_header.pack_start(details_title, False, False, 0)
        details_header.pack_start(Gtk.Box(), True, True, 0)
        self.details_close = Gtk.Button()
        self.details_close.set_relief(Gtk.ReliefStyle.NONE)
        close_pixbuf = self._tool_icon("close")
        if close_pixbuf is not None:
            self.details_close.set_image(Gtk.Image.new_from_pixbuf(close_pixbuf))
            self.details_close.set_always_show_image(True)
        else:
            self.details_close.set_label("×")
        self.details_close.set_tooltip_text("关闭详情")
        self.details_close.connect("clicked", lambda *_: self.hide_details())
        details_header.pack_start(self.details_close, False, False, 0)
        self.details_box.pack_start(details_header, False, False, 0)

        details_columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(10))
        self.details_view = self._details_text_view(min_width=px(260))
        self.details = self.details_view.get_buffer()
        left_scroller = self._details_scroller(self.details_view)
        details_columns.pack_start(left_scroller, True, True, 0)

        self.deps_view = self._details_text_view(min_width=px(220))
        self.deps = self.deps_view.get_buffer()
        right_scroller = self._details_scroller(self.deps_view)
        details_columns.pack_start(right_scroller, True, True, 0)
        self.details_box.pack_start(details_columns, True, True, 0)
        self.paned.pack2(self.details_box, False, True)
        self.details_box.set_no_show_all(True)   # 初始隐藏，点了行才显示
        self.details_box.hide()
        self.paned.connect("size-allocate", self._fit_details)

        # ---- 底部操作区
        options = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        self.option_boxes = {}
        for option in self.backend.remove_options():
            box = Gtk.CheckButton(label=option.label)
            box.get_style_context().add_class("compact")
            box.set_active(option.default)
            box.set_tooltip_text(option.tooltip)
            box.connect("toggled", lambda *_: self.refresh_status())
            self.option_boxes[option.key] = box
            options.pack_start(box, False, False, 0)
        options.pack_start(Gtk.Box(), True, True, 0)

        self.btn_check_all = Gtk.Button(label="全选")
        self.btn_check_all.get_style_context().add_class("compact")
        self.btn_check_all.set_tooltip_text("勾选当前筛选出来的所有包")
        self.btn_check_all.connect("clicked", lambda *_: self.set_all_checked(True))
        options.pack_start(self.btn_check_all, False, False, 0)
        self.btn_clear = Gtk.Button(label="清空")
        self.btn_clear.get_style_context().add_class("compact")
        self.btn_clear.set_tooltip_text("清空所有勾选（含当前筛选之外的）")
        self.btn_clear.connect("clicked", lambda *_: self.set_all_checked(False, only_visible=False))
        options.pack_start(self.btn_clear, False, False, 0)
        self.btn_orphans = Gtk.Button(label="孤儿包")
        self.btn_orphans.get_style_context().add_class("compact")
        self.btn_orphans.set_tooltip_text("删除没有任何包依赖、也不是你自己显式安装的残留包")
        self.btn_orphans.connect("clicked", lambda *_: self.clean_orphans())
        options.pack_start(self.btn_orphans, False, False, 0)
        self.btn_remove = Gtk.Button(label="卸载选中")
        self.btn_remove.get_style_context().add_class("compact")
        self.btn_remove.set_sensitive(False)
        self.btn_remove.set_tooltip_text("卸载已勾选的包（Ctrl+Enter）")
        self.btn_remove.get_style_context().add_class("destructive-action")
        self.btn_remove.connect("clicked", lambda *_: self.remove_selected())
        options.pack_start(self.btn_remove, False, False, 0)
        for widget in (self.btn_check_all, self.btn_clear, self.btn_orphans, self.btn_remove):
            widget.set_size_request(-1, px(26))
        for widget in self.option_boxes.values():
            widget.set_size_request(-1, px(22))
        root.pack_start(options, False, False, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(12))
        self.option_hint = Gtk.Label(label="　·　".join(
            option.hint for option in self.backend.remove_options() if option.hint))
        self.option_hint.set_xalign(0)
        self.option_hint.set_ellipsize(Pango.EllipsizeMode.END)
        self.option_hint.get_style_context().add_class("dim-label")
        self.option_hint.get_style_context().add_class("option-hint")
        footer.pack_start(self.option_hint, True, True, 0)

        self.status = Gtk.Label(label="正在读取软件包列表…")
        self.status.set_xalign(1)
        self.status.get_style_context().add_class("dim-label")
        self.status.get_style_context().add_class("option-hint")
        footer.pack_end(self.status, False, False, 0)
        root.pack_start(footer, False, False, 0)

        self._install_accels()
        self.connect("size-allocate", self.on_resize)
        self.connect("delete-event", self.on_delete)
        self.show_all()
        self.show_placeholder()
        self.restore_layout()
        self.apply_responsive(self.get_allocated_width())
        GLib.idle_add(self._initial_load)

    # ------------------------------------------------------------------ 外观

    def _apply_css(self):
        """按 core.metrics 的缩放值统一控件高度/字号，尽量与 Qt 版一致。"""
        css = ("""
        label.dim-label { opacity: 0.62; }
        window { font-size: %.1fpt; }
        button { min-height: %dpx; padding: %dpx %dpx; }
        .toolbar button { min-height: %dpx; padding: %dpx %dpx; }
        button.compact { min-height: %dpx; padding: %dpx %dpx; }
        entry { min-height: %dpx; padding: %dpx %dpx; }
        combobox button { min-height: %dpx; }
        treeview.view { padding-top: 0; padding-bottom: 0; }
        treeview header button { padding-left: %dpx; padding-right: %dpx; }
        checkbutton.compact { min-height: %dpx; padding: 0; }
        checkbutton.compact label { font-size: %.1fpt; }
        label.option-hint { font-size: %.1fpt; padding: 0; border: none; }
        """ % (pt(10.0),
               px(22), px(2), px(8),            # button
               px(26), px(2), px(10),           # .toolbar button
               px(22), px(2), px(8),            # button.compact
               px(26), px(2), px(8),            # entry
               px(22),                          # combobox button
               px(8), px(18),                   # header padding
               px(16),                          # checkbutton.compact
               pt(9.0), pt(7.5))).encode()      # 字体
        provider = Gtk.CssProvider()
        try:
            provider.load_from_data(css)
            screen = Gdk.Screen.get_default()
            if screen is not None:
                Gtk.StyleContext.add_provider_for_screen(
                    screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        except Exception:  # noqa: BLE001 - 主题太老就算了
            pass

    def _details_text_view(self, min_width=0):
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_can_focus(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_left_margin(px(8))
        view.set_right_margin(px(8))
        view.set_top_margin(px(4))
        view.set_bottom_margin(px(4))
        view.connect("button-press-event", self.on_details_click)
        return view

    def _details_scroller(self, view):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(px(72))
        scroller.set_propagate_natural_height(False)
        scroller.add(view)
        return scroller

    def _fg_color(self):
        rgba = self.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        return (rgba.red, rgba.green, rgba.blue)

    def _tool_icon(self, kind, size=None):
        size = size or px(18)
        color = self._fg_color()
        if kind == "refresh":
            return tabler_refresh(size, color)
        return glyph_icon(kind, size, color)

    def _tool_button(self, kind, label, tooltip, callback):
        """带图标+文字的按钮；图标按主题前景色现画，不会出现白色图标看不清。"""
        button = Gtk.Button()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        pixbuf = self._tool_icon(kind)
        if pixbuf is not None:
            box.pack_start(Gtk.Image.new_from_pixbuf(pixbuf), False, False, 0)
        box.pack_start(Gtk.Label(label=label), False, False, 0)
        button.add(box)
        button.set_tooltip_text(tooltip)
        box.set_size_request(-1, px(22))
        label_widget = box.get_children()[-1]
        label_widget.set_size_request(-1, px(20))
        button.set_size_request(-1, px(30))
        button.connect("clicked", callback)
        return button

    def _fit_details(self, _widget, allocation):
        """详情在底部；动画进行时不干预，窗口高度没变也不重排，避免和补间打架。"""
        if allocation.height <= 0 or not self.details_box.get_visible():
            return
        if getattr(self, "_animating", False):
            return
        if getattr(self, "_last_alloc_h", None) == allocation.height:
            return
        self._last_alloc_h = allocation.height
        desired = getattr(self, "_details_height", px(150))
        position = allocation.height - desired
        self.paned.set_position(max(px(100), min(position, allocation.height - px(120))))

    def _animate_paned(self, start, end, on_done=None):
        """按 core.animation 的配置补间分栏位置（与 Qt 共用时长/帧间隔/缓动）。"""
        source = getattr(self, "_anim_source", 0)
        if source:
            GLib.source_remove(source)
            self._anim_source = 0

        if not animation.enabled() or animation.duration_ms() <= 0:
            self.paned.set_position(int(end))
            if on_done is not None:
                on_done()
            return

        interval = animation.interval_ms()
        total_steps = animation.steps()
        state = {"i": 0}

        def step():
            state["i"] += 1
            eased = animation.eased(state["i"] / float(total_steps))
            self.paned.set_position(int(round(start + (end - start) * eased)))
            if state["i"] >= total_steps:
                self._anim_source = 0
                if on_done is not None:
                    on_done()
                return False
            return True

        self._anim_source = GLib.timeout_add(interval, step)

    def _scroll_selection_into_view(self):
        """详情展开后列表可视区变小，把当前行滚进来，避免被面板盖住。"""
        model, paths = self.tree.get_selection().get_selected_rows()
        if not paths:
            return False
        self.tree.scroll_to_cell(paths[0], None, False, 0.5, 0.0)
        return False

    def _show_details_panel(self):
        if self.details_box.get_visible():
            return
        self.details_box.set_no_show_all(False)
        self.details_box.show_all()
        self.apply_responsive()
        self._animating = True
        GLib.idle_add(self._start_show_anim)

    def _start_show_anim(self):
        height = self.paned.get_allocated_height()
        if height > 0:
            desired = getattr(self, "_details_height", px(150))
            target = max(px(100), height - desired)
            self._animate_paned(height, target, self._after_show_anim)
        else:
            self._animating = False
        return False

    def _after_show_anim(self):
        self._animating = False
        # 焦点还给列表，否则选中行会变成主题的“非活动”配色，看着像没选中
        self.tree.grab_focus()
        GLib.idle_add(self._scroll_selection_into_view)

    def hide_details(self, clear=True):
        """关闭底部详情；默认同时取消选中，避免点同一行时又被弹出来。"""
        height = self.paned.get_allocated_height()
        if self.details_box.get_visible() and height > 0:
            self._details_height = max(px(96), height - self.paned.get_position())

        def finish():
            self.details_box.hide()
            self.details_box.set_no_show_all(True)
            self.apply_responsive()

        if self.details_box.get_visible() and height > 0:
            self._animating = True
            self._animate_paned(self.paned.get_position(), height,
                                lambda: (setattr(self, "_animating", False), finish()))
        else:
            finish()
        if clear:
            self.tree.get_selection().unselect_all()
            self._anchor_name = None
            self.show_placeholder()

    def _install_accels(self):
        """和 Qt 版对齐的快捷键：Ctrl+F 搜索、Ctrl+R 刷新、Ctrl+Return 卸载。"""
        group = Gtk.AccelGroup()
        self.add_accel_group(group)
        bindings = (
            ("<Control>f", lambda *_: self.search.grab_focus()),
            ("<Control>r", lambda *_: self.reload()),
            ("<Control>Return", lambda *_: self.remove_selected()),
        )
        for accel, callback in bindings:
            key, mods = Gtk.accelerator_parse(accel)
            group.connect(key, mods, Gtk.AccelFlags.VISIBLE, callback)

    def _build_columns(self):
        # 勾选 + 图标 + 包名，三个渲染器塞在同一列
        toggle = CheckRenderer(size=px(16))
        toggle.set_property("activatable", True)
        toggle.connect("toggled", self.on_toggle)
        pixbuf = Gtk.CellRendererPixbuf()
        pixbuf.set_property("xpad", px(3))
        text = Gtk.CellRendererText()
        text.set_property("ellipsize", Pango.EllipsizeMode.END)
        text.set_property("height", px(28))          # 行高对齐 Qt 版（+主题内边距≈36px）
        column = Gtk.TreeViewColumn("名称")
        column.pack_start(toggle, False)
        column.pack_start(pixbuf, False)
        column.pack_start(text, True)
        column.add_attribute(toggle, "active", COL_CHECK)
        column.add_attribute(pixbuf, "pixbuf", COL_ICON)
        column.add_attribute(text, "text", COL_NAME)
        column.set_sort_column_id(COL_NAME)
        column.set_resizable(True)
        column.set_min_width(px(120))
        column.set_fixed_width(px(220))
        column.set_alignment(0.0)
        self.tree.append_column(column)
        self.col_name = column

        specs = (("版本", COL_VERSION, px(150), False),
                 ("大小", COL_SIZE, px(104), False),
                 ("安装日期", COL_DATE, px(108), False),
                 ("类型", COL_KIND, px(54), False),
                 ("描述", COL_DESC, px(320), True))
        self.columns = {}
        for title, column_id, width, expand in specs:
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            renderer.set_property("height", px(28))
            view_column = Gtk.TreeViewColumn(title, renderer, text=column_id)
            if column_id == COL_KIND:
                view_column.add_attribute(renderer, "foreground-set", COL_KIND_DIM)
            view_column.set_sort_column_id(column_id)
            view_column.set_resizable(True)
            view_column.set_expand(expand)
            view_column.set_min_width(width // 2)
            view_column.set_fixed_width(width)
            view_column.set_alignment(0.0)
            self.tree.append_column(view_column)
            self.columns[column_id] = view_column

    # ------------------------------------------------------------------ 数据加载

    def _initial_load(self):
        self.reload()
        return False

    def reload(self):
        if self._loading:
            return
        self._loading = True
        self.status.set_text("正在读取软件包列表…")
        self.btn_remove.set_sensitive(False)
        self._loader = threading.Thread(target=self._load_worker, daemon=True)
        self._loader.start()

    def _load_worker(self):
        try:
            payload = self.backend.fetch()
            GLib.idle_add(self._on_loaded, payload, None)
        except Exception as exc:  # noqa: BLE001
            GLib.idle_add(self._on_loaded, None, str(exc))

    def _on_loaded(self, payload, error):
        self._loading = False
        if error or not payload:
            self.status.set_text("读取失败")
            self._error("读取失败", "无法读取已安装的软件包：\n%s" % (error or "未知错误"))
            return False
        packages = payload["packages"]
        self.icons.set_index(payload.get("index") or {})
        self.icon_names = payload.get("icons", {})
        self.model.set_icon_names(self.icon_names)
        self.packages = {pkg["name"]: pkg for pkg in packages}
        self.model.checked &= set(self.packages)      # 卸载后重载：丢掉已不存在的包名
        self.desktop_packages = payload.get("desktop", set())
        self.model.set_desktop(self.desktop_packages)
        self.model.set_packages(packages)
        self._row_path = {}
        for index, row in enumerate(self.model.store):
            self._row_path[row[COL_PKG]["name"]] = index
        self.apply_filter()
        self.refresh_status()
        self.autofit_column(COL_NAME)
        self._warm_icons()
        return False

    def _warm_icons(self):
        """图标预热：主线程分批换，避免 Gtk.IconTheme 跨线程（它不保证线程安全）。"""
        self._warm_queue = [(name, spec) for name, spec in self.icon_names.items() if spec]
        if self._warm_queue:
            GLib.idle_add(self._warm_step)

    def _warm_step(self):
        batch = self._warm_queue[:50]
        del self._warm_queue[:50]
        store = self.model.store
        for name, spec in batch:
            path = self._row_path.get(name)
            if path is None:
                continue
            pixbuf = self.icons.for_package(name, spec)
            if pixbuf is None:
                continue
            it = store.get_iter(Gtk.TreePath.new_from_indices([path]))
            if it is not None:
                store.set_value(it, COL_ICON, pixbuf)
        return bool(self._warm_queue)

    # ------------------------------------------------------------------ 过滤 / 勾选

    def on_search_changed(self, *_):
        if self._search_source:
            GLib.source_remove(self._search_source)
        self._search_source = GLib.timeout_add(150, self._debounced_filter)

    def _debounced_filter(self):
        self._search_source = 0
        self.apply_filter()
        return False

    def apply_filter(self):
        keywords = self.search.get_text().lower().split()
        mode = max(0, self.mode.get_active())
        self.model.set_filters(keywords, mode)
        self.refresh_status()
        self.autofit_column(COL_NAME)

    def set_all_checked(self, checked, only_visible=True):
        self.model.set_all(checked, only_visible)
        self.refresh_status()

    def on_toggle(self, _renderer, path):
        it = self.model.sorted.get_iter(path)
        package = self.model.sorted.get_value(it, COL_PKG)
        if package is None:
            return
        self.model.toggle(package["name"])
        self.refresh_status()

    def checked_names(self):
        return self.model.checked_names()

    def selected_packages(self):
        model, paths = self.tree.get_selection().get_selected_rows()
        result = []
        for path in paths:
            it = model.get_iter(path)
            pkg = model.get_value(it, COL_PKG)
            if pkg is not None:
                result.append(pkg)
        return result

    def refresh_status(self):
        checked = self.model.checked
        visible = self.model.visible_count()
        visible_checked = self.model.visible_checked_count()
        hidden = len(checked) - visible_checked
        extra = "，其中 %d 个在当前筛选之外" % hidden if hidden else ""
        if self.packages:
            self.status.set_text(
                "共 %d 个包（桌面应用 %d 个）· 当前显示 %d 个 · 已选 %d 个%s（合计 %s）"
                % (len(self.packages), len(self.desktop_packages), visible, len(checked),
                   extra, human_size(self.model.checked_size())))
        self.btn_remove.set_label("卸载选中（%d）" % len(checked) if checked else "卸载选中")
        self.btn_remove.set_sensitive(bool(checked))

    # ------------------------------------------------------------------ 详情

    def on_selection_changed(self, *_):
        packages = self.selected_packages()
        if not packages:
            self._anchor_name = None
            self.show_placeholder()
            self.hide_details(clear=False)
            return
        self._show_details_panel()
        self._anchor_name = packages[0]["name"]
        self.show_details(packages[0])

    def _set_details(self, markup):
        self.details.set_text("")
        self.details.insert_markup(self.details.get_end_iter(), markup, -1)

    def _set_deps(self, markup):
        self.deps.set_text("")
        self.deps.insert_markup(self.deps.get_end_iter(), markup, -1)

    def show_placeholder(self):
        self._set_details("<span foreground='#888888'>点一行查看详情；双击整行勾选。</span>")
        self._set_deps("")

    def show_details(self, pkg):
        """左栏：基础信息；右栏：依赖关系。"""
        esc = html.escape
        dependents = ", ".join(pkg["required_by"])
        url = self.backend.package_page(pkg["name"])

        meta = " · ".join(value for value in (
            esc(pkg["repo"]) or "—", human_size(pkg["size"]),
            "显式安装" if pkg["explicit"] else "作为依赖安装",
            esc(pkg["install_date"]) or "—") if value)
        display = display_name_of(pkg)
        basic = [
            "<b><big>%s</big></b> <span foreground='#888888'>%s</span>"
            % (esc(display), esc(pkg["version"])),
        ]
        if display != pkg["name"]:
            basic.append("<span foreground='#888888'>包名：%s</span>" % esc(pkg["name"]))
        basic += [
            esc(pkg["desc"]) or "（无描述）",
            "<span foreground='#888888'>%s</span>" % meta,
        ]
        self._set_details("\n".join(basic))

        deps = [
            "依赖它：<span foreground='%s'>%s</span>"
            % ("#c0392b" if dependents else "#1a7f37",
               esc(dependents) if dependents else "无（没有其他包依赖它）"),
            "",
            "<span foreground='#888888'>依赖：%s</span>"
            % esc(", ".join(pkg["depends"])[:600] or "无"),
        ]
        if pkg["optional_for"]:
            deps.append("<span foreground='#888888'>可选依赖它：%s</span>"
                        % esc(", ".join(pkg["optional_for"])[:300]))
        if pkg["provides"]:
            deps.append("<span foreground='#888888'>提供：%s</span>"
                        % esc(", ".join(pkg["provides"])[:300]))
        self._set_deps("\n".join(deps))
        if url:
            tag_name = "pkgpage:%s" % url
            table = self.details.get_tag_table()
            tag = table.lookup(tag_name)
            if tag is None:
                tag = self.details.create_tag(tag_name, foreground="#1c71d8",
                                              underline=Pango.Underline.SINGLE)
            self.details.insert_with_tags(self.details.get_end_iter(),
                                          "\n在浏览器打开软件包页面", tag)

    def on_details_click(self, _widget, event):
        """TextView 里点到 <a> 标签时自己处理（替代 Gtk.Label 的 activate-link）。"""
        if event.button != 1:
            return False
        x, y = self.details_view.window_to_buffer_coords(Gtk.TextWindowType.TEXT,
                                                         int(event.x), int(event.y))
        tags = self.details_view.get_iter_at_location(x, y)[1]
        for tag in tags.get_tags():
            name = tag.get_property("name") or ""
            if name.startswith("pkgpage:"):
                self.open_uri(name.split(":", 1)[1])
                return True
        return False

    # ------------------------------------------------------------------ 排序 / 列宽

    def on_sort_changed(self, *_):
        """排序后把选中行和滚动位置按包名恢复（对齐 Qt 版「排序不跳」的行为）。"""
        GLib.idle_add(self._restore_after_sort)

    def _restore_after_sort(self):
        name = self._anchor_name
        if not name:
            return False
        selection = self.tree.get_selection()
        selection.unselect_all()
        for index in range(len(self.model.sorted)):
            path = Gtk.TreePath.new_from_indices([index])
            it = self.model.sorted.get_iter(path)
            pkg = self.model.sorted.get_value(it, COL_PKG)
            if pkg is not None and pkg["name"] == name:
                selection.select_path(path)
                self.tree.scroll_to_cell(path, None, True, 0.5, 0.0)
                break
        return False

    def _measure(self, text):
        layout = self.create_pango_layout(str(text))
        return layout.get_pixel_size()[0]

    def autofit_column(self, column_id):
        """按当前可见内容贴合某列宽度（带上下限），对应 Qt 版双击表头分隔线。"""
        if column_id == COL_DESC:
            return
        if column_id == COL_NAME:
            column = self.col_name
            header = "名称"
            values = [pkg["name"] for pkg in self.model.visible_packages()]
            extra = self.icons.size + px(44)
        else:
            column = self.columns.get(column_id)
            if column is None:
                return
            header = column.get_title()
            key = {COL_VERSION: "version", COL_SIZE: "size_text", COL_DATE: "date_short",
                   COL_KIND: "kind_text"}.get(column_id, "name")
            values = [str(pkg[key]) for pkg in self.model.visible_packages()]
            extra = px(24)
        if not values:
            return
        widest = max(self._measure(header),
                     max(self._measure(value) for value in values[:400]))
        low, high = COLUMN_CAPS.get(column_id, (60, 420))
        column.set_fixed_width(max(px(low), min(px(high), widest + extra)))

    def autofit_all(self):
        for column_id in (COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND):
            self.autofit_column(column_id)

    def _effective_table_width(self):
        return max(0, self.get_size()[0] - px(20))

    def apply_responsive(self, width=None):
        width = width or self._effective_table_width()
        if not width or width <= 1:
            return
        self.columns[COL_DATE].set_visible(width >= px(900))
        self.columns[COL_KIND].set_visible(width >= px(760))
        self.columns[COL_VERSION].set_visible(width >= px(600))

    def on_resize(self, _widget, _allocation):
        self.apply_responsive()

    # ------------------------------------------------------------------ 布局持久化

    def restore_layout(self):
        if self.settings.get("version") != LAYOUT_VERSION:
            return
        size = self.settings.get("size")
        if isinstance(size, list) and len(size) == 2:
            try:
                self.resize(int(size[0]), int(size[1]))
            except (TypeError, ValueError):
                pass
        height = self.settings.get("details_height")
        if isinstance(height, int):
            self._details_height = max(px(96), min(px(360), height))
        widths = self.settings.get("columns")
        if isinstance(widths, list) and len(widths) == 5:
            for column_id, width in zip((COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC),
                                        widths):
                column = self.columns.get(column_id)
                if column is not None and isinstance(width, int) and width > 0:
                    column.set_fixed_width(max(px(40), width))
        name_width = self.settings.get("name_width")
        if isinstance(name_width, int) and name_width > 0:
            self.col_name.set_fixed_width(max(px(120), name_width))

    def save_layout(self):
        width, height = self.get_size()
        save_settings({
            "version": LAYOUT_VERSION,
            "size": [width, height],
            "details_height": getattr(self, "_details_height", px(150)),
            "name_width": self.col_name.get_width(),
            "columns": [self.columns[column_id].get_width()
                        for column_id in (COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC)],
        })

    def on_delete(self, *_):
        self.save_layout()
        self.shutdown()
        return False

    def shutdown(self):
        """和 Qt 版一样：读取线程还在跑就等它一会儿，别在退出瞬间动数据。"""
        loader = self._loader
        if loader is not None and loader.is_alive():
            loader.join(3.0)

    # ------------------------------------------------------------------ 右键菜单

    def on_button_press(self, _widget, event):
        if event.button != 3:
            return False
        hit = self.tree.get_path_at_pos(int(event.x), int(event.y))
        if hit is not None:
            self.tree.get_selection().unselect_all()
            self.tree.get_selection().select_path(hit[0])
        names = [pkg["name"] for pkg in self.selected_packages()]
        if not names:
            return True
        menu = Gtk.Menu()
        label = names[0] if len(names) == 1 else "选中项"
        self._add_menu_item(menu, "卸载 %s（%d 个）" % (label, len(names)), self.remove_selected)
        self._add_menu_item(menu, "强制卸载（跳过依赖检查 -dd）…", self.force_remove)
        if len(names) == 1:
            menu.append(Gtk.SeparatorMenuItem())
            self._add_menu_item(menu, "打开安装目录", self.open_install_dir)
            self._add_menu_item(menu, "查看包内文件…", self.show_package_files)
            self._add_menu_item(menu, "复制包名", self.copy_package_name)
            if self.backend.package_page(names[0]):
                self._add_menu_item(menu, "在浏览器打开软件包页面", self.open_package_page)
        menu.append(Gtk.SeparatorMenuItem())
        self._add_menu_item(menu, "自适应列宽", self.autofit_all)
        self._add_menu_item(menu, "导出列表为 CSV…", self.export_csv)
        self._add_menu_item(menu, "清理孤儿包…", self.clean_orphans)
        self._add_menu_item(menu, "刷新", self.reload)
        menu.show_all()
        try:
            menu.popup_at_pointer(event)
        except AttributeError:
            menu.popup(None, None, None, None, event.button, event.time)
        return True

    def _add_menu_item(self, menu, label, callback):
        item = Gtk.MenuItem(label=label)
        item.connect("activate", lambda *_: callback())
        menu.append(item)

    # ------------------------------------------------------------------ 行操作

    def on_row_activated(self, _tree, path, _column):
        pkg = self.model.sorted.get_value(self.model.sorted.get_iter(path), COL_PKG)
        if pkg is not None:
            self.model.toggle(pkg["name"])
            self.refresh_status()

    def current_package(self):
        packages = self.selected_packages()
        return packages[0] if packages else None

    def open_install_dir(self):
        pkg = self.current_package()
        if not pkg:
            return
        files = [item for item in self.backend.package_files(pkg["name"])
                 if not item.endswith("/")]
        target = None
        for pattern in ("/usr/bin/", "/usr/lib/%s/" % pkg["name"],
                        "/usr/share/%s/" % pkg["name"], "/opt/"):
            for path in files:
                if path.startswith(pattern):
                    target = path if os.path.isdir(path) else os.path.dirname(path)
                    break
            if target and os.path.isdir(target):
                break
        if not target or not os.path.isdir(target):
            target = "/usr"
        self.open_uri("file://" + target)

    def show_package_files(self):
        pkg = self.current_package()
        if not pkg:
            return
        PackageFilesDialog(pkg["name"], self.backend.package_files(pkg["name"]), self).run()

    def copy_package_name(self):
        pkg = self.current_package()
        if pkg:
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(pkg["name"], -1)

    def open_package_page(self):
        pkg = self.current_package()
        if pkg:
            url = self.backend.package_page(pkg["name"])
            if url:
                self.open_uri(url)

    def open_uri(self, uri):
        try:
            Gtk.show_uri_on_window(self, uri, Gtk.get_current_event_time())
        except Exception:  # noqa: BLE001 - 没有默认浏览器就算了
            pass

    def show_about(self):
        AboutDialog(self.backend, self).run()

    def export_csv(self):
        dialog = Gtk.FileChooserDialog(
            title="导出已安装包列表", transient_for=self, action=Gtk.FileChooserAction.SAVE)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL, "保存", Gtk.ResponseType.ACCEPT)
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_folder(os.path.expanduser("~"))
        dialog.set_current_name("pa-uninstaller-packages.csv")
        response = dialog.run()
        path = dialog.get_filename()
        dialog.destroy()
        if response != Gtk.ResponseType.ACCEPT or not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.writer(fh)
                writer.writerow(["包名", "版本", "大小(MB)", "安装日期", "类型", "仓库", "描述"])
                for pkg in sorted(self.packages.values(), key=lambda item: item["name"]):
                    writer.writerow([pkg["name"], pkg["version"], "%.1f" % (pkg["size"] / 1048576),
                                     pkg["install_date"],
                                     "显式" if pkg["explicit"] else "依赖",
                                     pkg["repo"], pkg["desc"]])
        except OSError as exc:
            self._error("导出失败", str(exc))
            return
        self._info("已导出", "已写入 %s" % path)

    # ------------------------------------------------------------------ 卸载

    def selected_options(self):
        return {key for key, box in self.option_boxes.items() if box.get_active()}

    def _confirm(self, names, argv, options, force=False, program=None):
        dependents = {name: self.packages[name]["required_by"] for name in names
                      if name in self.packages and self.packages[name]["required_by"]}
        dangerous = [name for name in names if name in self.backend.core_packages()]
        program = os.path.basename(program or self.backend.program or self.backend.id)
        return ask_confirm(self, names, argv, program, options, self.backend,
                           dangerous, dependents, force)

    def remove_selected(self):
        names = self.checked_names()
        if not names:
            names = [pkg["name"] for pkg in self.selected_packages()]
        if not names:
            self._info("没有选中", "先勾选要卸载的包。")
            return
        options = self.selected_options()
        argv = self.backend.remove_argv(names, options)
        if not self._confirm(names, argv, options):
            return
        self._do_remove(names, argv, options, leftover_scan=True)

    def force_remove(self):
        names = self.checked_names() or [pkg["name"] for pkg in self.selected_packages()]
        if not names:
            return
        options = self.selected_options()
        argv = self.backend.force_argv(names)
        if not self._confirm(names, argv, options, force=True,
                             program=self.backend.force_program):
            return
        self._do_remove(names, argv, options, leftover_scan=True,
                        program=self.backend.force_program)

    def run_root(self, argv, title="正在执行…", program=None):
        target = [program or self.backend.program] + list(argv)
        command = elevation().command(target)
        if command is None:
            manual_fallback(self, target, "没有可用的提权方式（pkexec / run0 / 免密 sudo）。")
            return None, ""
        dialog = CommandDialog(command, title, self)
        dialog.run()
        code = dialog.exit_code
        output = dialog.output
        dialog.destroy()
        if code == 0:
            return True, output
        lowered = (output or "").lower()
        if code in (126, 127) or "authentication agent" in lowered or "not authorized" in lowered:
            manual_fallback(self, target, "提权失败（缺少 polkit 认证代理，或授权被拒绝）。")
            return None, output
        return False, output

    def _do_remove(self, names, argv, options, leftover_scan=False, program=None):
        ok, output = self.run_root(argv, program=program)
        if ok is None:
            self.reload()
            return False
        if ok:
            self.reload()
        else:
            self.status.set_text("上次卸载失败，列表未变")
        if ok and leftover_scan:
            self.offer_leftover_scan(names, self.backend.leftover_extra(output))
        return bool(ok)

    def clean_orphans(self):
        orphans = self.backend.orphan_names()
        if not orphans:
            self._info("孤儿包", "没有孤儿包。")
            return
        options = self.selected_options()
        argv = self.backend.remove_argv(orphans, options)
        if not self._confirm(orphans, argv, options):
            return
        self._do_remove(orphans, argv, options, leftover_scan=True)

    # ------------------------------------------------------------------ 残留

    def offer_leftover_scan(self, names, extras=()):
        extra = "（已发现 %d 个后端报告的残留）" % len(extras) if extras else ""
        dialog = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text="卸载完成（%d 个包）。是否扫描残留的配置/缓存文件？%s" % (len(names), extra))
        dialog.set_default_response(Gtk.ResponseType.YES)
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.YES:
            return
        LeftoverDialog(self.scan_leftovers(names, extras), self).run()
        self.reload()

    def scan_leftovers(self, names, extras=()):
        home = os.path.expanduser("~")
        found = []
        seen = set()

        def consider(path, scope):
            if path in seen or not os.path.exists(path):
                return
            seen.add(path)
            if self.backend.owner(path):
                return                      # 别的包还在用这个路径，绝对不动
            found.append((path, path_size(path), scope))

        for path, scope in extras:
            consider(path, scope)
        for name in names:
            if name in self.packages:       # 没删成功，别动它的东西
                continue
            for pattern in HOME_LEFTOVERS:
                consider(os.path.join(home, pattern.format(n=name)), "user")
            for pattern in SYSTEM_LEFTOVERS:
                consider(pattern.format(n=name), "system")
        found.sort(key=lambda item: (item[2], item[0]))
        return found

    # ------------------------------------------------------------------ 提示

    def _info(self, title, message):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.INFO,
                                   buttons=Gtk.ButtonsType.OK, text=title)
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

    def _error(self, title, message):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.OK, text=title)
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()
