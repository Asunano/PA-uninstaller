"""GTK 列表模型：ListStore + 过滤 + 排序，与 Qt 版的行为对齐。

勾选状态只存在 Python 的 `checked` 集合里（过滤视野外也能保留），
ListStore 里的布尔列只是给 CellRendererToggle 看的一个镜像。
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf, GObject, Gtk  # noqa: E402

from ..backends.base import display_name_of

HEADERS = ["名称", "版本", "大小", "安装日期", "类型", "描述"]

MODE_DESKTOP, MODE_ALL, MODE_EXPLICIT, MODE_DEP = range(4)

COL_CHECK = 0
COL_ICON = 1
COL_NAME = 2
COL_VERSION = 3
COL_SIZE = 4
COL_DATE = 5
COL_KIND = 6
COL_KIND_DIM = 7
COL_DESC = 8
COL_PKG = 9

# 视图列 -> sort_keys 里的下标
SORT_KEY_INDEX = {
    COL_NAME: 0, COL_VERSION: 1, COL_SIZE: 2,
    COL_DATE: 3, COL_KIND: 4, COL_DESC: 5,
}


class PackageStore:
    def __init__(self, icons):
        self.icons = icons
        self.store = Gtk.ListStore(GObject.TYPE_BOOLEAN, GdkPixbuf.Pixbuf,
                                   GObject.TYPE_STRING, GObject.TYPE_STRING,
                                   GObject.TYPE_STRING, GObject.TYPE_STRING,
                                   GObject.TYPE_STRING, GObject.TYPE_BOOLEAN,
                                   GObject.TYPE_STRING, GObject.TYPE_PYOBJECT)
        self.filter = self.store.filter_new()
        self.filter.set_visible_func(self._visible)
        self.sorted = Gtk.TreeModelSort(model=self.filter)
        for column, key in SORT_KEY_INDEX.items():
            self.sorted.set_sort_func(column, self._compare, key)
        self.sorted.set_sort_column_id(COL_NAME, Gtk.SortType.ASCENDING)

        self.packages = {}
        self.desktop = set()
        self.checked = set()
        self.keywords = []
        self.mode = MODE_DESKTOP

    # ------------------------------------------------------------------ 数据

    def set_packages(self, packages):
        self.store.clear()
        self.packages = {pkg["name"]: pkg for pkg in packages}
        for pkg in packages:
            self.store.append([
                pkg["name"] in self.checked,
                self.icons.generic,          # 先全给通用图标，真实图标由主线程分批换上
                display_name_of(pkg), pkg["version"], pkg["size_text"], pkg["date_short"],
                pkg["kind_text"], not pkg["explicit"], pkg["desc"], pkg,
            ])

    def icons_spec(self, pkg):
        return self._icon_names.get(pkg["name"], "") if hasattr(self, "_icon_names") else ""

    def set_icon_names(self, names):
        self._icon_names = names or {}

    def refresh_icons(self):
        for row in self.store:
            pkg = row[COL_PKG]
            row[COL_ICON] = self.icons.for_package(pkg["name"], self.icons_spec(pkg))

    def refresh_check_column(self):
        for row in self.store:
            row[COL_CHECK] = row[COL_PKG]["name"] in self.checked

    # ------------------------------------------------------------------ 过滤

    def set_desktop(self, desktop):
        self.desktop = set(desktop or ())
        self.filter.refilter()

    def set_filters(self, keywords, mode):
        self.keywords = list(keywords or [])
        self.mode = mode
        self.filter.refilter()

    def _visible(self, model, it, _data=None):
        pkg = model.get_value(it, COL_PKG)
        if pkg is None:
            return False
        if self.mode == MODE_DESKTOP and pkg["name"] not in self.desktop:
            return False
        if self.mode == MODE_EXPLICIT and not pkg["explicit"]:
            return False
        if self.mode == MODE_DEP and pkg["explicit"]:
            return False
        if self.keywords:
            haystack = pkg["search_text"]
            for word in self.keywords:
                if word not in haystack:
                    return False
        return True

    def _compare(self, model, left, right, key):
        a = model.get_value(left, COL_PKG)["sort_keys"][key]
        b = model.get_value(right, COL_PKG)["sort_keys"][key]
        return (a > b) - (a < b)

    # ------------------------------------------------------------------ 选中 / 勾选

    def pkg_at(self, it):
        return self.sorted.get_value(it, COL_PKG)

    def visible_packages(self):
        return [row[COL_PKG] for row in self.filter]

    def visible_names(self):
        return [row[COL_PKG]["name"] for row in self.filter]

    def visible_count(self):
        return sum(1 for _row in self.filter)

    def visible_checked_count(self):
        checked = self.checked
        return sum(1 for row in self.filter if row[COL_PKG]["name"] in checked)

    def toggle(self, name):
        if name in self.checked:
            self.checked.discard(name)
        else:
            self.checked.add(name)
        self._sync_name(name)

    def set_checked(self, name, value):
        if value:
            self.checked.add(name)
        else:
            self.checked.discard(name)
        self._sync_name(name)

    def _sync_name(self, name):
        for row in self.store:
            if row[COL_PKG]["name"] == name:
                row[COL_CHECK] = name in self.checked
                return

    def set_all(self, checked, only_visible=True):
        names = (self.visible_names() if only_visible
                 else [row[COL_PKG]["name"] for row in self.store])
        if checked:
            self.checked.update(names)
        else:
            self.checked.difference_update(names)
        self.refresh_check_column()

    def checked_names(self):
        return sorted(self.checked)

    def checked_size(self):
        total = 0
        for name in self.checked:
            pkg = self.packages.get(name)
            if pkg is not None:
                total += pkg["size"]
        return total

    # ------------------------------------------------------------------ 排序

    def sort_by(self, column, ascending):
        self.sorted.set_sort_column_id(
            column, Gtk.SortType.ASCENDING if ascending else Gtk.SortType.DESCENDING)
