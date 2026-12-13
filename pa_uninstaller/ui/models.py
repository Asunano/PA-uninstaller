"""表格模型与过滤代理。"""

from PyQt5.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PyQt5.QtGui import QColor

from ..backends.base import display_name_of

HEADERS = ["名称", "版本", "大小", "安装日期", "类型", "描述"]


COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC = range(6)


COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC = range(6)


COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC = range(6)


COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC = range(6)


COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC = range(6)


COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC = range(6)


MODE_DESKTOP, MODE_ALL, MODE_EXPLICIT, MODE_DEP = range(4)


MODE_DESKTOP, MODE_ALL, MODE_EXPLICIT, MODE_DEP = range(4)


MODE_DESKTOP, MODE_ALL, MODE_EXPLICIT, MODE_DEP = range(4)


MODE_DESKTOP, MODE_ALL, MODE_EXPLICIT, MODE_DEP = range(4)


class PackageModel(QAbstractTableModel):
    """一张 Python 列表直接当表，行/列全按需取，不预建 widget。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.checked = set()
        self.icon_provider = None
        self._generic = None

    def set_packages(self, packages):
        self.beginResetModel()
        self.rows = packages
        self.checked.clear()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and section < len(HEADERS):
            return HEADERS[section]
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == COL_NAME:
            flags |= Qt.ItemIsUserCheckable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        pkg = self.rows[index.row()]
        column = index.column()

        if role == Qt.DisplayRole:
            if column == COL_NAME:
                return display_name_of(pkg)
            if column == COL_VERSION:
                return pkg["version"]
            if column == COL_SIZE:
                return pkg["size_text"]
            if column == COL_DATE:
                return pkg["date_short"]
            if column == COL_KIND:
                return pkg["kind_text"]
            return pkg["desc"]

        if role == Qt.CheckStateRole and column == COL_NAME:
            return Qt.Checked if pkg["name"] in self.checked else Qt.Unchecked

        if role == Qt.DecorationRole and column == COL_NAME and self.icon_provider:
            return self.icon_provider(pkg["name"])

        if role == Qt.ToolTipRole:
            if column == COL_NAME:
                display = display_name_of(pkg)
                return pkg["name"] if display == pkg["name"] else "%s\n包名：%s" % (display, pkg["name"])
            if column == COL_VERSION:
                return pkg["version"]
            if column == COL_KIND:
                return pkg["reason"]
            if column == COL_DESC:
                return pkg["desc"]
            return pkg["desc"] or pkg["name"]

        if role == Qt.ForegroundRole and column == COL_KIND and not pkg["explicit"]:
            return QColor("#8a8a8a")

        if role == Qt.UserRole:
            return pkg["name"]
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role == Qt.CheckStateRole and index.column() == COL_NAME:
            name = self.rows[index.row()]["name"]
            state = Qt.CheckState(int(value))
            if state == Qt.Checked:
                self.checked.add(name)
            else:
                self.checked.discard(name)
            self.dataChanged.emit(index, index, [role])
            return True
        return False

    def toggle_row(self, row):
        name = self.rows[row]["name"]
        state = Qt.Unchecked if name in self.checked else Qt.Checked
        self.setData(self.index(row, COL_NAME), state, Qt.CheckStateRole)

    def name_at(self, row):
        return self.rows[row]["name"]

    def sort_rows(self, column, order):
        """直接在 Python 列表上用 C 层 sorted(key=) 排序，绕开 proxy 的逐次 Python 比较。"""
        if not self.rows:
            return
        reverse = order == Qt.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        self.rows.sort(key=lambda pkg: pkg["sort_keys"][column], reverse=reverse)
        self.layoutChanged.emit()


class PackageFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.keywords = []
        self.mode = MODE_DESKTOP
        self.desktop = set()
        self.setDynamicSortFilter(False)     # 排序交给源模型，过滤时不再重排

    def set_filters(self, keywords, mode):
        self.keywords = keywords
        self.mode = mode
        self.invalidateFilter()

    def set_desktop(self, desktop):
        self.desktop = desktop
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, _source_parent):
        pkg = self.sourceModel().rows[source_row]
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

    def sort(self, column, order=Qt.AscendingOrder):
        model = self.sourceModel()
        if model is not None:
            model.sort_rows(column, order)

    def lessThan(self, left, right):
        rows = self.sourceModel().rows
        column = left.column()
        return rows[left.row()]["sort_keys"][column] < rows[right.row()]["sort_keys"][column]
