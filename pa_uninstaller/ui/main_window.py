"""主窗口：包列表、详情、右键菜单、卸载流程。"""

import csv
import html
import os
import shlex

from PyQt5.QtCore import QModelIndex, QSettings, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QFontMetrics, QIcon, QKeySequence
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSplitter,
    QTableView,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..backends import detect_backend
from ..core.format import human_size
from ..backends.base import display_name_of
from ..core.fs import path_size
from ..core import animation
from ..core.leftovers import HOME_LEFTOVERS, SYSTEM_LEFTOVERS
from ..core.metrics import pt, px
from ..core.privilege import elevation, find_terminal, open_in_terminal
from ..core.workers import IconWarmup, PackageLoader
from .dialogs import AboutDialog, CommandDialog, LeftoverDialog, PackageFilesDialog
from . import icons
from .icons import (SVG_SIZE_DIRS, _rasterize, _search_icon, glyph_icon,
                    icon_file, resolve_icon)
from .models import (
    COL_DATE,
    COL_DESC,
    COL_KIND,
    COL_NAME,
    COL_SIZE,
    COL_VERSION,
    HEADERS,
    MODE_ALL,
    MODE_DEP,
    MODE_DESKTOP,
    MODE_EXPLICIT,
    PackageFilterProxy,
    PackageModel,
)

class Uninstaller(QMainWindow):
    def __init__(self, backend=None):
        super().__init__()
        self.backend = backend or detect_backend()
        if self.backend is None:
            raise RuntimeError("没有可用的包管理器后端")
        self.setWindowTitle("PA-uninstaller")
        self.settings = QSettings("PA-uninstaller", "ui")
        available = QApplication.primaryScreen().availableGeometry()
        # 默认窗口别铺满屏幕：1080p 上约 1114×713（约屏幕的 58% × 66%）
        self.resize(min(px(1000), int(available.width() * 0.58)),
                    min(px(650), int(available.height() * 0.66)))
        self.setMinimumSize(min(px(620), int(available.width() * 0.8)),
                            min(px(400), int(available.height() * 0.7)))
        self.packages = {}
        self.desktop_packages = set()
        self._visible_checked = 0
        self.icon_names = {}
        self.icon_cache = {}
        self._generic = None
        self.loader = None
        self.warmup = None

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(px(10), px(10), px(10), px(10))
        root.setSpacing(px(6))

        # ---- 顶部工具条
        bar = QHBoxLayout()
        bar.setSpacing(px(8))
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("搜索包名或描述（Ctrl+F）")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(px(32))
        self.search.textChanged.connect(self.apply_filter)
        bar.addWidget(self.search, 1)

        self.mode = QComboBox(self)
        self.mode.addItems(["桌面应用", "全部包", "仅显式安装", "仅依赖"])
        self.mode.setCurrentIndex(MODE_DESKTOP)
        self.mode.setFixedHeight(px(32))
        self.mode.setMinimumWidth(px(170))
        self.mode.currentIndexChanged.connect(self.apply_filter)
        bar.addWidget(self.mode)

        self.btn_refresh = QPushButton(glyph_icon("refresh", px(18)), "刷新", self)
        self.btn_refresh.setFixedHeight(px(32))
        self.btn_refresh.setMinimumWidth(px(76))
        self.btn_refresh.clicked.connect(self.reload)
        bar.addWidget(self.btn_refresh)

        self.btn_about = QPushButton(glyph_icon("info", px(18)), "关于", self)
        self.btn_about.setFixedHeight(px(32))
        self.btn_about.setMinimumWidth(px(76))
        self.btn_about.clicked.connect(self.show_about)
        bar.addWidget(self.btn_about)
        root.addLayout(bar)

        # ---- 列表 + 详情
        # 左右分栏：左侧列表，右侧详情（点行后才出现）
        self.splitter = QSplitter(Qt.Vertical, self)
        splitter = self.splitter
        root.addWidget(splitter, 1)

        self.model = PackageModel(self)
        self.model.icon_provider = self.icon_for
        self.model.dataChanged.connect(self.on_data_changed)
        self.proxy = PackageFilterProxy(self)
        self.proxy.setSourceModel(self.model)

        self.table = QTableView(self)
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        # 自己处理排序：记录滚动位置/当前行，避免排序后视图跳一下
        self.table.setSortingEnabled(False)
        self._sort_column = COL_NAME
        self._sort_order = Qt.AscendingOrder
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(px(32))
        self.table.setIconSize(QSize(px(22), px(22)))
        self.table.setShowGrid(False)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_context_menu)
        self.table.doubleClicked.connect(self.toggle_index_check)
        self.table.selectionModel().currentChanged.connect(self.show_details)
        header = self.table.horizontalHeader()
        header.setFixedHeight(px(34))
        header.sectionHandleDoubleClicked.connect(self.autofit_column)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(COL_NAME, Qt.AscendingOrder)
        header.sectionClicked.connect(self.sort_by_column)
        # 预留箭头位置：切换排序时表头文字不会左右跳
        # 左对齐 + 右侧预留箭头宽度：切换排序时文字位置完全不动
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setStyleSheet(
            "QHeaderView::section { padding-left: %dpx; padding-right: %dpx; }"
            % (px(8), px(18)))
        header_font = header.font()
        header_font.setBold(True)
        header.setFont(header_font)
        for column in range(5):
            header.setSectionResizeMode(column, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_DESC, QHeaderView.Stretch)
        self.table.setColumnWidth(COL_NAME, px(220))
        self.table.setColumnWidth(COL_VERSION, px(150))
        self.table.setColumnWidth(COL_SIZE, px(104))
        self.table.setColumnWidth(COL_DATE, px(108))
        self.table.setColumnWidth(COL_KIND, px(54))
        splitter.addWidget(self.table)

        self.details_panel = QWidget(self)
        self.details_panel.setMinimumHeight(px(96))
        panel_layout = QVBoxLayout(self.details_panel)
        panel_layout.setContentsMargins(px(6), px(6), px(6), px(6))
        panel_layout.setSpacing(px(4))

        details_header = QHBoxLayout()
        details_header.setContentsMargins(0, 0, 0, 0)
        details_title = QLabel("详情", self)
        details_title.setStyleSheet("color: #777;")
        details_header.addWidget(details_title)
        details_header.addStretch(1)
        self.btn_close_details = QToolButton(self)
        close_icon = glyph_icon("close", px(14))
        if not close_icon.isNull():
            self.btn_close_details.setIcon(close_icon)
        else:
            self.btn_close_details.setText("×")
        self.btn_close_details.setToolTip("关闭详情")
        self.btn_close_details.setAutoRaise(True)
        self.btn_close_details.clicked.connect(lambda: self.hide_details())
        details_header.addWidget(self.btn_close_details)
        panel_layout.addLayout(details_header)

        details_columns = QHBoxLayout()
        details_columns.setSpacing(px(10))
        self.details = QTextBrowser(self)
        self.details.setOpenExternalLinks(True)
        self.details.setStyleSheet(
            "QTextBrowser { padding: %dpx %dpx; }" % (px(4), px(8)))
        details_columns.addWidget(self.details, 3)
        self.details_deps = QTextBrowser(self)
        self.details_deps.setOpenExternalLinks(True)
        self.details_deps.setStyleSheet(
            "QTextBrowser { padding: %dpx %dpx; }" % (px(4), px(8)))
        details_columns.addWidget(self.details_deps, 2)
        panel_layout.addLayout(details_columns, 1)

        self._details_height = px(150)
        self._table_had_focus = False
        self._split_timer = None
        self.details_panel.setVisible(False)
        splitter.addWidget(self.details_panel)

        # ---- 底部操作区
        options = QHBoxLayout()
        options.setSpacing(px(10))
        self.option_boxes = {}
        for option in self.backend.remove_options():
            box = QCheckBox(option.label, self)
            box.setChecked(option.default)
            box.setToolTip(option.tooltip)
            box.setFixedHeight(px(22))
            self.option_boxes[option.key] = box
            options.addWidget(box)
        options.addStretch(1)

        self.btn_check_all = QPushButton("全选", self)
        self.btn_check_all.setToolTip("勾选当前筛选出来的所有包")
        self.btn_check_all.clicked.connect(lambda: self.set_all_checked(True))
        options.addWidget(self.btn_check_all)
        self.btn_clear = QPushButton("清空", self)
        self.btn_clear.setToolTip("清空所有勾选（含当前筛选之外的）")
        self.btn_clear.clicked.connect(lambda: self.set_all_checked(False, only_visible=False))
        options.addWidget(self.btn_clear)

        self.btn_orphans = QPushButton(QIcon.fromTheme("edit-clear"), "孤儿包", self)
        self.btn_orphans.setToolTip("删除没有任何包依赖、也不是你自己显式安装的残留包")
        self.btn_orphans.clicked.connect(self.clean_orphans)
        options.addWidget(self.btn_orphans)

        self.btn_remove = QPushButton(QIcon.fromTheme("edit-delete"), "卸载选中", self)
        self.btn_remove.setEnabled(False)
        self.btn_remove.setStyleSheet(
            "QPushButton { background-color: #c0392b; color: white; font-weight: bold;"
            " padding: 5px 14px; border-radius: 4px; }"
            "QPushButton:disabled { background-color: #9a9a9a; color: #eee; }"
        )
        self.btn_remove.clicked.connect(self.remove_selected)
        options.addWidget(self.btn_remove)
        root.addLayout(options)

        hints = [option.hint for option in self.backend.remove_options() if option.hint]
        self.option_hint = QLabel("　·　".join(hints), self)
        self.option_hint.setContentsMargins(0, 0, 0, 0)
        self.option_hint.setStyleSheet("color: #777; font-size: %.1fpt;" % pt(8.0))
        self.status = QLabel("正在读取软件包列表…", self)
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status.setStyleSheet("color: #777; font-size: %.1fpt;" % pt(8.0))
        footer = QHBoxLayout()
        footer.setSpacing(px(12))
        footer.addWidget(self.option_hint, 1)
        footer.addWidget(self.status, 0)
        root.addLayout(footer)

        for button in (self.btn_check_all, self.btn_clear, self.btn_orphans, self.btn_remove):
            button.setFixedHeight(px(26))
        self.setStyleSheet(
            "QCheckBox::indicator { width: %dpx; height: %dpx; }" % (px(15), px(15)))

        QShortcut(QKeySequence("Ctrl+F"), self, self.search.setFocus)
        QShortcut(QKeySequence("Ctrl+R"), self, self.reload)
        QShortcut(QKeySequence("Ctrl+Return"), self, self.remove_selected)

        self.show_placeholder()
        self.restore_layout()
        # 关键：先把空窗口画出来，再开始读数据
        QTimer.singleShot(0, self.reload)

    # ------------------------------------------------------------------ 数据加载

    def reload(self):
        if self.loader is not None and self.loader.isRunning():
            return
        self.status.setText("正在读取软件包列表…")
        self.btn_remove.setEnabled(False)
        self.loader = PackageLoader(self.backend, self)
        self.loader.loaded.connect(self.on_loaded)
        self.loader.start()

    def on_loaded(self, payload, error):
        if error or not payload:
            self.status.setText("读取失败")
            QMessageBox.critical(self, "读取失败", "无法读取已安装的软件包：\n%s" % (error or "未知错误"))
            return
        packages = payload["packages"]
        icons.set_icon_index(payload.get("index") or {})
        self.icon_names = payload.get("icons", {})
        self.icon_cache.clear()
        self.packages = {p["name"]: p for p in packages}
        self.desktop_packages = payload.get("desktop", set())
        self.proxy.set_desktop(self.desktop_packages)
        self.model.set_packages(packages)
        header = self.table.horizontalHeader()
        self._apply_sort()
        self.apply_filter()
        self.fit_name_column()
        self.start_icon_warmup()

    # ------------------------------------------------------------------ 图标

    def icon_for(self, name):
        cached = self.icon_cache.get(name)
        if cached is not None:
            return cached
        spec = self.icon_names.get(name)
        icon = resolve_icon(spec, "package-x-generic") if spec else self.generic_icon()
        if icon.isNull():
            icon = self.generic_icon()
        self.icon_cache[name] = icon
        return icon

    def generic_icon(self):
        """通用包图标：把 Breeze 的 SVG 转成 32px PNG，矢量渲染更清晰。"""
        if self._generic is None:
            icon = QIcon()
            for name in ("package-x-generic", "package"):
                svg = _search_icon(name, ".svg", SVG_SIZE_DIRS)
                path = _rasterize(svg) if svg else icon_file(name)
                if path:
                    icon = QIcon(path)
                    break
            self._generic = icon
        return self._generic

    def start_icon_warmup(self):
        """把只在 SVG 里存在的图标先在后台转成 PNG，转完刷新一次。"""
        specs = {spec for spec in self.icon_names.values() if spec}
        if not specs:
            return
        if self.warmup is not None and self.warmup.isRunning():
            self.warmup.wait(2000)      # 上一轮还没跑完，先等它，避免信号重复连接
        self.warmup = IconWarmup(specs, self)
        self.warmup.finished_warmup.connect(self.repaint_icons)
        self.warmup.start()

    def repaint_icons(self):
        self.icon_cache.clear()
        if self.model.rowCount():
            self.model.dataChanged.emit(self.model.index(0, COL_NAME),
                                        self.model.index(self.model.rowCount() - 1, COL_NAME),
                                        [Qt.DecorationRole])

    # ------------------------------------------------------------------ 过滤 / 选择

    def apply_filter(self, *_):
        keywords = self.search.text().lower().split()
        mode = self.mode.currentIndex()
        self.proxy.set_filters(keywords, mode)
        self.recount_visible_checked()
        self.refresh_status()
        # 换筛选类别时按新内容贴一次列宽；打字时不跟着抖
        if mode != getattr(self, "_fitted_mode", None):
            self._fitted_mode = mode
            self.fit_name_column()

    def recount_visible_checked(self):
        """过滤条件变了才数一次；勾选时靠增量维护，避免每次点击 O(n)。"""
        checked = self.model.checked
        rows = self.model.rows
        total = 0
        for row in range(self.proxy.rowCount()):
            if rows[self.proxy.mapToSource(self.proxy.index(row, COL_NAME)).row()]["name"] in checked:
                total += 1
        self._visible_checked = total

    def refresh_status(self):
        checked = self.model.checked
        total_size = 0
        for name in checked:
            pkg = self.packages.get(name)
            if pkg is not None:
                total_size += pkg["size"]
        visible = self.proxy.rowCount()
        hidden_checked = len(checked) - self._visible_checked
        extra = "，其中 %d 个在当前筛选之外" % hidden_checked if hidden_checked else ""
        if self.packages:
            self.status.setText(
                "共 %d 个包（桌面应用 %d 个）· 当前显示 %d 个 · 已选 %d 个%s（合计 %s）"
                % (len(self.packages), len(self.desktop_packages), visible, len(checked),
                   extra, human_size(total_size)))
        self.btn_remove.setText("卸载选中（%d）" % len(checked) if checked else "卸载选中")
        self.btn_remove.setEnabled(bool(checked))

    def checked_names(self):
        return sorted(self.model.checked)

    def selected_names(self):
        checked = self.checked_names()
        if checked:
            return checked
        names = set()
        for index in self.table.selectionModel().selectedRows():
            source = self.proxy.mapToSource(index)
            names.add(self.model.name_at(source.row()))
        return sorted(names)

    def set_all_checked(self, checked, only_visible=True):
        if only_visible:
            names = [self.model.rows[self.proxy.mapToSource(self.proxy.index(row, COL_NAME)).row()]["name"]
                     for row in range(self.proxy.rowCount())]
        else:
            names = [pkg["name"] for pkg in self.model.rows]
        if checked:
            self.model.checked.update(names)
        else:
            self.model.checked.difference_update(names)
        if self.model.rowCount():
            self.model.dataChanged.emit(self.model.index(0, COL_NAME),
                                        self.model.index(self.model.rowCount() - 1, COL_NAME),
                                        [Qt.CheckStateRole])
        self.recount_visible_checked()
        self.refresh_status()

    def on_data_changed(self, top_left, bottom_right, roles=None):
        if roles and Qt.CheckStateRole in roles:
            if top_left.row() == bottom_right.row() and top_left.column() == bottom_right.column():
                # 单行勾选：判断它是否在当前筛选内，直接 ±1
                name = self.model.name_at(top_left.row())
                mapped = self.proxy.mapFromSource(self.model.index(top_left.row(), COL_NAME))
                if mapped.isValid():
                    self._visible_checked += 1 if name in self.model.checked else -1
                    if self._visible_checked < 0:
                        self._visible_checked = 0
            else:
                self.recount_visible_checked()
            self.refresh_status()

    def toggle_index_check(self, index):
        source = self.proxy.mapToSource(index)
        self.model.toggle_row(source.row())

    # ------------------------------------------------------------------ 详情

    def _animate_sizes(self, start, end, on_done=None):
        """按 core.animation 的配置补间 QSplitter 尺寸（与 GTK 共用同一套参数）。

        不用 QVariantAnimation / QPropertyAnimation：这套 PyQt5 + Qt5 组合下它们会在
        事件分发里触发 Qt 断言直接 abort；QTimer + PreciseTimer 实测稳定。
        """
        if self._split_timer is not None:
            self._split_timer.stop()
            self._split_timer = None

        if not animation.enabled() or animation.duration_ms() <= 0:
            self.splitter.setSizes(list(end))
            if on_done is not None:
                QTimer.singleShot(0, on_done)
            return

        interval = animation.interval_ms()
        total_steps = animation.steps()
        state = {"i": 0}
        timer = QTimer(self)
        timer.setTimerType(Qt.PreciseTimer)
        timer.setInterval(interval)

        def tick():
            state["i"] += 1
            eased = animation.eased(state["i"] / float(total_steps))
            self.splitter.setSizes(
                [int(round(a + (b - a) * eased)) for a, b in zip(start, end)])
            if state["i"] >= total_steps:
                timer.stop()
                if self._split_timer is timer:
                    self._split_timer = None
                if on_done is not None:
                    on_done()

        timer.timeout.connect(tick)
        self._split_timer = timer
        timer.start()

    def _details_target_height(self):
        total = max(self.splitter.height(), px(500))
        return max(px(96), min(self._details_height, total - px(260)))

    def _show_details_panel(self):
        if self.details_panel.isVisible():
            return
        height = self._details_target_height()
        total = max(self.splitter.height(), px(500))
        # 先以 0 高度显示一次，让详情的首次布局/绘制发生在动画之前
        self.splitter.setSizes([total, 0])
        self.details_panel.setVisible(True)
        QTimer.singleShot(
            0, lambda: self._animate_sizes([total, 0], [total - height, height],
                                           self._keep_selection_visible))

    def _keep_selection_visible(self):
        """展开/收起详情后，让选中行仍在可视区域内，并且保持高亮。"""
        current = self.table.currentIndex()
        if current.isValid():
            self.table.scrollTo(current, QAbstractItemView.EnsureVisible)
        if self._table_had_focus:
            self.table.setFocus(Qt.OtherFocusReason)

    def hide_details(self, clear=True, animate=True):
        sizes = self.splitter.sizes()
        if len(sizes) > 1 and sizes[1] > 0:
            self._details_height = sizes[1]
        total = max(self.splitter.height(), px(500))
        current = sizes[1] if len(sizes) > 1 else self._details_target_height()

        def finish():
            self.details_panel.setVisible(False)

        if animate and self.details_panel.isVisible() and current > 0:
            self._animate_sizes([total - current, current], [total, 0], finish)
        else:
            self.splitter.setSizes([total, 0])
            finish()
        if clear:
            self.table.clearSelection()
            self.table.setCurrentIndex(self.model.index(-1, -1))
        self.show_placeholder()

    def show_details(self, current, _previous):
        if not current.isValid():
            self.hide_details(clear=False)
            return
        self._table_had_focus = self.table.hasFocus()
        # 放到事件循环里执行：在 currentChanged 里改视图会让 Qt 重入并 assert
        QTimer.singleShot(0, lambda index=QModelIndex(current): self._render_details(index))

    def _render_details(self, current):
        if not current.isValid():
            self.hide_details(clear=False)
            return
        self._show_details_panel()
        pkg = self.model.rows[self.proxy.mapToSource(current).row()]

        esc = html.escape
        dependents = ", ".join(pkg["required_by"])
        meta = " · ".join(value for value in (
            esc(pkg["repo"]) or "—", human_size(pkg["size"]),
            "显式安装" if pkg["explicit"] else "作为依赖安装",
            esc(pkg["install_date"]) or "—") if value)
        basic = [
            "<b style='font-size:14px'>%s</b> <span style='color:#888'>%s</span>"
            % (esc(display_name_of(pkg)), esc(pkg["version"])),
            "%s" % ("<div style='color:#888'>包名：%s</div>" % esc(pkg["name"])
                    if display_name_of(pkg) != pkg["name"] else ""),
            "<div style='margin:2px 0 4px 0'>%s</div>" % (esc(pkg["desc"]) or "（无描述）"),
            "<div style='color:#888'>%s</div>" % meta,
        ]
        page_url = self.backend.package_page(pkg["name"])
        if page_url:
            basic.append("<div style='margin-top:8px'><a href='%s'>在浏览器打开软件包页面</a></div>"
                         % esc(page_url))
        self.details.setHtml("".join(basic))

        deps = [
            "<div>依赖它：<span style='color:%s'>%s</span></div>"
            % ("#c0392b" if dependents else "#1a7f37",
               esc(dependents) if dependents else "无（没有其他包依赖它）"),
            "<div style='color:#888; margin-top:8px'>依赖：%s</div>"
            % esc(", ".join(pkg["depends"])[:600] or "无"),
        ]
        if pkg["optional_for"]:
            deps.append("<div style='color:#888'>可选依赖它：%s</div>"
                        % esc(", ".join(pkg["optional_for"])[:300]))
        if pkg["provides"]:
            deps.append("<div style='color:#888'>提供：%s</div>"
                        % esc(", ".join(pkg["provides"])[:300]))
        self.details_deps.setHtml("".join(deps))
        # 面板展开后列表可视区变小：等这一轮布局完成，再把选中行滚进可视范围
        QTimer.singleShot(0, self._keep_selection_visible)

    def show_placeholder(self):
        self.details.setHtml("<div style='color:#888'>点一行查看详情；双击整行勾选。</div>")
        self.details_deps.clear()

    # ------------------------------------------------------------------ 排序

    def sort_by_column(self, column):
        if column == self._sort_column:
            order = Qt.DescendingOrder if self._sort_order == Qt.AscendingOrder else Qt.AscendingOrder
        else:
            order = Qt.AscendingOrder
        self._sort_column, self._sort_order = column, order
        self._apply_sort()

    def _apply_sort(self):
        """排序时保住列宽、滚动位置和当前行，避免视觉抖动。"""
        widths = [self.table.columnWidth(c) for c in range(len(HEADERS))]
        scroll = self.table.verticalScrollBar().value()
        current = self._current_package()
        current_name = current["name"] if current else None

        self.model.sort_rows(self._sort_column, self._sort_order)
        self.table.horizontalHeader().setSortIndicator(self._sort_column, self._sort_order)
        for column, width in enumerate(widths):
            if self.table.columnWidth(column) != width:
                self.table.setColumnWidth(column, width)
        QTimer.singleShot(0, lambda: self._restore_view(scroll, current_name))

    def _restore_view(self, scroll, name):
        if name:
            for row in range(self.proxy.rowCount()):
                source = self.proxy.mapToSource(self.proxy.index(row, COL_NAME))
                if self.model.rows[source.row()]["name"] == name:
                    self.table.setCurrentIndex(self.proxy.index(row, COL_NAME))
                    break
        self.table.verticalScrollBar().setValue(scroll)

    def show_about(self):
        AboutDialog(self.backend, self, current_ui="qt").exec_()

    # ------------------------------------------------------------------ 列宽

    def _column_text(self, pkg, column):
        return {
            COL_NAME: display_name_of(pkg), COL_VERSION: pkg["version"], COL_SIZE: pkg["size_text"],
            COL_DATE: pkg["date_short"], COL_KIND: pkg["kind_text"], COL_DESC: pkg["desc"],
        }.get(column, "")

    COLUMN_CAPS = {
        COL_NAME: (120, 360),
        COL_VERSION: (90, 180),
        COL_SIZE: (90, 130),
        COL_DATE: (90, 140),
        COL_KIND: (50, 90),
    }

    def autofit_column(self, column):
        """按当前筛选出来的内容贴合列宽（双击表头分隔线也会调这里）。"""
        if column == COL_DESC or self.model.rowCount() == 0:
            return
        low, high = self.COLUMN_CAPS.get(column, (60, 420))
        metrics = QFontMetrics(self.table.font())
        widest = metrics.horizontalAdvance(str(self.model.headerData(column, Qt.Horizontal) or ""))
        for row in range(self.proxy.rowCount()):
            pkg = self.model.rows[self.proxy.mapToSource(self.proxy.index(row, COL_NAME)).row()]
            width = metrics.horizontalAdvance(self._column_text(pkg, column))
            if width > widest:
                widest = width
        extra = self.table.iconSize().width() + px(44) if column == COL_NAME else px(24)
        self.table.setColumnWidth(column, max(px(low), min(px(high), widest + extra)))

    def fit_name_column(self):
        self.autofit_column(COL_NAME)

    # ------------------------------------------------------------------ 布局

    LAYOUT_VERSION = 5

    def restore_layout(self):
        try:
            stored_version = int(self.settings.value("ui_version", 0) or 0)
        except (TypeError, ValueError):
            stored_version = 0
        geometry = self.settings.value("geometry") if stored_version >= self.LAYOUT_VERSION else None
        if geometry is not None:
            self.restoreGeometry(geometry)
            available = QApplication.primaryScreen().availableGeometry()
            if self.width() > available.width() or self.height() > available.height():
                self.resize(min(self.width(), int(available.width() * 0.92)),
                            min(self.height(), int(available.height() * 0.9)))
        self.apply_responsive(self.width())
        details_height = self.settings.value("details_height")
        if details_height is not None:
            try:
                self._details_height = max(px(96), min(int(details_height), px(360)))
            except (TypeError, ValueError):
                pass
        widths = self.settings.value("columns")
        if isinstance(widths, list) and len(widths) == len(HEADERS):
            for column, width in enumerate(widths):
                try:
                    self.table.setColumnWidth(column, int(width))
                except (TypeError, ValueError):
                    pass

    def save_layout(self):
        self.settings.setValue("ui_version", self.LAYOUT_VERSION)
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("details_height", self._details_height)
        self.settings.setValue("columns", [self.table.columnWidth(c) for c in range(len(HEADERS))])

    def _effective_table_width(self):
        return max(0, self.width() - px(20))

    def apply_responsive(self, width=None):
        """窄窗口下先隐藏次要列，保证包名/描述不被挤没。"""
        width = width or self._effective_table_width()
        self.table.setColumnHidden(COL_DATE, width < px(900))
        self.table.setColumnHidden(COL_KIND, width < px(760))
        self.table.setColumnHidden(COL_VERSION, width < px(600))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply_responsive()

    def shutdown(self):
        """线程还在跑就退出会触发 QThread 析构崩溃，这里先等它们结束。"""
        for thread in (self.loader, self.warmup):
            if thread is not None and thread.isRunning():
                thread.wait(3000)

    def closeEvent(self, event):
        self.save_layout()
        self.shutdown()
        super().closeEvent(event)

    # ------------------------------------------------------------------ 右键菜单

    def show_context_menu(self, pos):
        names = self.selected_names()
        menu = QMenu(self)
        if names:
            label = names[0] if len(names) == 1 else "选中项"
            menu.addAction("卸载 %s（%d 个）" % (label, len(names)), self.remove_selected)
            action = menu.addAction("强制卸载（跳过依赖检查 -dd）…", self.force_remove)
            action.setIcon(QIcon.fromTheme("dialog-warning"))
        if len(names) == 1:
            menu.addSeparator()
            menu.addAction(QIcon.fromTheme("folder-open"), "打开安装目录", self.open_install_dir)
            menu.addAction(QIcon.fromTheme("view-list-details"), "查看包内文件…", self.show_package_files)
            menu.addAction(QIcon.fromTheme("edit-copy"), "复制包名", self.copy_package_name)
            if self.backend.package_page(names[0]):
                menu.addAction(QIcon.fromTheme("web-browser"), "在浏览器打开软件包页面", self.open_package_page)
        menu.addSeparator()
        menu.addAction(QIcon.fromTheme("document-save-as"), "导出列表为 CSV…", self.export_csv)
        menu.addAction(QIcon.fromTheme("edit-clear"), "清理孤儿包…", self.clean_orphans)
        menu.addAction(QIcon.fromTheme("view-refresh"), "刷新", self.reload)
        menu.exec_(self.table.viewport().mapToGlobal(pos))

    def _current_package(self):
        current = self.table.currentIndex()
        if not current.isValid():
            return None
        return self.model.rows[self.proxy.mapToSource(current).row()]

    def open_install_dir(self):
        pkg = self._current_package()
        if not pkg:
            return
        files = [f for f in self.backend.package_files(pkg["name"]) if not f.endswith("/")]
        target = None
        for pattern in ("/usr/bin/", "/usr/lib/%s/" % pkg["name"], "/usr/share/%s/" % pkg["name"], "/opt/"):
            for path in files:
                if path.startswith(pattern):
                    target = path if os.path.isdir(path) else os.path.dirname(path)
                    break
            if target and os.path.isdir(target):
                break
        if not target or not os.path.isdir(target):
            target = "/usr"
        QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    def show_package_files(self):
        pkg = self._current_package()
        if not pkg:
            return
        PackageFilesDialog(pkg["name"], self.backend.package_files(pkg["name"]), self).exec_()

    def copy_package_name(self):
        pkg = self._current_package()
        if pkg:
            QApplication.clipboard().setText(pkg["name"])

    def open_package_page(self):
        pkg = self._current_package()
        if pkg:
            url = self.backend.package_page(pkg["name"])
            if url:
                QDesktopServices.openUrl(QUrl(url))

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出已安装包列表",
            os.path.expanduser("~/pa-uninstaller-packages.csv"), "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.writer(fh)
                writer.writerow(["包名", "版本", "大小(MB)", "安装日期", "类型", "仓库", "描述"])
                for pkg in sorted(self.packages.values(), key=lambda p: p["name"]):
                    writer.writerow([pkg["name"], pkg["version"], "%.1f" % (pkg["size"] / 1048576),
                                     pkg["install_date"],
                                     "显式" if pkg["explicit"] else "依赖",
                                     pkg["repo"], pkg["desc"]])
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        QMessageBox.information(self, "已导出", "已写入 %s" % path)

    # ------------------------------------------------------------------ 卸载

    def selected_options(self):
        return {key for key, box in self.option_boxes.items() if box.isChecked()}

    def confirm(self, names, argv, options, force=False, program=None):
        dependents = {n: self.packages[n]["required_by"] for n in names
                      if n in self.packages and self.packages[n]["required_by"]}
        dangerous = [n for n in names if n in self.backend.core_packages()]
        program = os.path.basename(program or self.backend.program or self.backend.id)

        message = QMessageBox(self)
        message.setWindowTitle("确认卸载")
        message.setIcon(QMessageBox.Critical if (dangerous or force) else QMessageBox.Warning)
        message.setText("确定要卸载选中的 %d 个包？删除后无法撤销。" % len(names))
        preview = " ".join(argv)
        if len(preview) > 120:
            preview = preview[:117] + " …"
        info = ["命令：%s %s" % (program, preview)]
        if force:
            info.append("⚠ 强制卸载（跳过依赖检查）可能直接搞坏系统。")
        if dangerous:
            info.append("⚠ 包含核心包：%s —— 删掉后系统可能无法使用。" % " ".join(dangerous))
        if dependents:
            info.append("⚠ 以下包被别的软件依赖，正常卸载会被拒绝：")
            for name, users in list(dependents.items())[:6]:
                info.append("   %s ← %s" % (name, ", ".join(users)))
        info.extend(self.backend.remove_note(options))
        message.setInformativeText("\n".join(info))
        message.setDetailedText("\n".join(names))
        message.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        message.setDefaultButton(QMessageBox.Cancel)
        message.button(QMessageBox.Yes).setText("强制卸载" if force else "卸载")
        message.button(QMessageBox.Cancel).setText("取消")
        return message.exec_() == QMessageBox.Yes

    def remove_selected(self):
        names = self.checked_names() or self.selected_names()
        if not names:
            QMessageBox.information(self, "没有选中", "先勾选要卸载的包。")
            return
        options = self.selected_options()
        argv = self.backend.remove_argv(names, options)
        if not self.confirm(names, argv, options):
            return
        self._do_remove(names, argv, options, leftover_scan=True)

    def force_remove(self):
        names = self.checked_names() or self.selected_names()
        if not names:
            return
        argv = self.backend.force_argv(names)
        if not self.confirm(names, argv, self.selected_options(), force=True,
                            program=self.backend.force_program):
            return
        self._do_remove(names, argv, self.selected_options(), leftover_scan=True,
                        program=self.backend.force_program)

    def run_root(self, argv, title="正在执行…", program=None):
        """用当前可用的提权后端跑命令；后端缺失/授权失败时给出终端兜底。

        返回 (ok, output)。ok 为 None 表示用户改用了手动方式。
        program 不传就用后端的默认程序（apt 的强制卸载要换成 dpkg）。
        """
        target = [program or self.backend.program] + list(argv)
        command = elevation().command(target)
        if command is None:
            self.manual_fallback(target, "没有可用的提权方式（pkexec / run0 / 免密 sudo）。")
            return None, ""
        dialog = CommandDialog(command, title, self)
        dialog.exec_()
        if dialog.exit_code == 0:
            return True, dialog.output
        lowered = dialog.output.lower()
        if dialog.exit_code in (126, 127) or "authentication agent" in lowered or "not authorized" in lowered:
            self.manual_fallback(target, "提权失败（缺少 polkit 认证代理，或授权被拒绝）。")
            return None, dialog.output
        return False, dialog.output

    def manual_fallback(self, args, reason):
        """没有图形授权时：给命令 + 复制 + 在当前桌面终端里跑。"""
        command = "sudo " + " ".join(shlex.quote(arg) for arg in args)
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Warning)
        message.setWindowTitle("需要手动执行")
        message.setText(reason)
        message.setInformativeText("命令：\n\n%s" % command)
        copy_button = message.addButton("复制命令", QMessageBox.ActionRole)
        terminal_button = None
        if find_terminal():
            terminal_button = message.addButton("在终端中运行", QMessageBox.ActionRole)
        message.addButton("关闭", QMessageBox.RejectRole)
        message.exec_()
        clicked = message.clickedButton()
        if clicked is copy_button:
            QApplication.clipboard().setText(command)
        elif terminal_button is not None and clicked is terminal_button:
            open_in_terminal(args)

    def _do_remove(self, names, argv, options, leftover_scan=False, program=None):
        ok, output = self.run_root(argv, program=program)
        if ok is None:
            self.reload()
            return False
        if ok:
            self.reload()
        else:
            self.status.setText("上次卸载失败，列表未变")
        if ok and leftover_scan:
            extras = self.backend.leftover_extra(output)
            self.offer_leftover_scan(names, extras)
        return bool(ok)

    def clean_orphans(self):
        orphans = self.backend.orphan_names()
        if not orphans:
            QMessageBox.information(self, "孤儿包", "没有孤儿包。")
            return
        options = self.selected_options()
        argv = self.backend.remove_argv(orphans, options)
        if not self.confirm(orphans, argv, options):
            return
        self._do_remove(orphans, argv, options, leftover_scan=True)

    # ------------------------------------------------------------------ 残留扫描

    def offer_leftover_scan(self, names, extras=()):
        extra = "（已发现 %d 个后端报告的残留）" % len(extras) if extras else ""
        answer = QMessageBox.question(
            self, "扫描残留",
            "卸载完成（%d 个包）。是否扫描残留的配置/缓存文件？%s" % (len(names), extra),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            return
        LeftoverDialog(self.scan_leftovers(names, extras), self).exec_()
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
                return  # 别的包还在用这个路径，绝对不动
            found.append((path, path_size(path), scope))

        for path, scope in extras:
            consider(path, scope)

        for name in names:
            if name in self.packages:      # 没删成功，别动它的东西
                continue
            for pattern in HOME_LEFTOVERS:
                consider(os.path.join(home, pattern.format(n=name)), "user")
            for pattern in SYSTEM_LEFTOVERS:
                consider(pattern.format(n=name), "system")
        found.sort(key=lambda item: (item[2], item[0]))
        return found
