"""对话框：执行输出、关于、包内文件、残留清理。"""

import os
import shlex
import shutil
import sys

from PyQt5.QtCore import PYQT_VERSION_STR, QT_VERSION_STR, QProcess, Qt, QUrl
from PyQt5.QtGui import QColor, QDesktopServices, QFont, QTextCursor
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from .. import APP_NAME, APP_VERSION, RELEASES_URL, REPO_URL
from ..core.format import human_size
from ..core.fs import path_size
from ..core import animation, ui_choice
from ..core.metrics import pt, px
from ..core.privilege import elevation, find_terminal, open_in_terminal
from ..core.tools import RM
from ..updates import UpdateChecker, is_newer
from .icons import app_icon, resolve_icon

class CommandDialog(QDialog):
    """流式显示命令输出。授权框由 polkit 弹出，这里只显示结果、不允许中途关窗。"""

    def __init__(self, cmd, title="正在执行…", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(px(880), px(460))
        self.exit_code = None
        self.output = ""
        self.command = cmd

        layout = QVBoxLayout(self)
        self.view = QPlainTextEdit(self)
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("monospace")
        font.setStyleHint(QFont.TypeWriter)
        font.setPointSizeF(pt(10.0))
        self.view.setFont(font)
        layout.addWidget(self.view, 1)

        self.buttons = QDialogButtonBox(parent=self)
        self.copy_button = self.buttons.addButton("复制命令", QDialogButtonBox.ActionRole)
        self.copy_button.clicked.connect(self._copy_command)
        self.close_button = self.buttons.addButton(QDialogButtonBox.Close)
        self.close_button.setEnabled(False)
        self.close_button.setText("关闭")
        self.close_button.clicked.connect(self.accept)
        layout.addWidget(self.buttons)

        self._append("$ " + " ".join(cmd) + "\n\n")

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.setStandardInputFile(QProcess.nullDevice())   # 提问也只会得到 EOF
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)
        self.proc.start(cmd[0], cmd[1:])

    def _append(self, text: str):
        self.output += text
        self.view.moveCursor(QTextCursor.End)
        self.view.insertPlainText(text)
        self.view.moveCursor(QTextCursor.End)

    def _copy_command(self):
        QApplication.clipboard().setText(" ".join(self.command))

    def _read(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        if data:
            self._append(data)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self._append("\n[启动失败] 无法执行 %s\n" % self.proc.program())
            self.exit_code = -1
            self._unlock()

    def _finished(self, code, status):
        self._read()
        normal = status == QProcess.NormalExit
        self.exit_code = code if normal else -1
        if normal and code == 0:
            self._append("\n[完成] 退出码 0\n")
            self.setWindowTitle("执行完成")
        else:
            self._append("\n[失败] 退出码 %s\n" % ("未知" if not normal else code))
            self.setWindowTitle("执行失败")
        self._unlock()

    def _unlock(self):
        self.close_button.setEnabled(True)
        self.close_button.setFocus()

    def closeEvent(self, event):
        if self.exit_code is None:
            event.ignore()
        else:
            super().closeEvent(event)

    def reject(self):
        if self.exit_code is None:
            return
        super().reject()


class AboutDialog(QDialog):
    """关于页：版本、运行环境、检查更新、仓库地址。"""

    def __init__(self, backend=None, parent=None, current_ui="qt"):
        super().__init__(parent)
        self.current_ui = current_ui
        self.setWindowTitle("关于 %s" % APP_NAME)
        self.resize(px(480), px(340))
        self.release_url = RELEASES_URL
        self.checker = None

        layout = QVBoxLayout(self)
        layout.setSpacing(px(10))

        header = QHBoxLayout()
        header.setSpacing(px(12))
        icon_label = QLabel(self)
        icon = QApplication.windowIcon()
        if icon.isNull():
            icon = app_icon()
        icon_label.setPixmap(icon.pixmap(px(56), px(56)))
        header.addWidget(icon_label)

        title_box = QVBoxLayout()
        title_box.setSpacing(px(2))
        name = QLabel("<b style='font-size:%dpt'>%s</b>"
                      " <span style='color:#888'>v%s</span>" % (int(pt(13)), APP_NAME, APP_VERSION), self)
        backend_name = getattr(backend, "display_name", "") if backend else ""
        backend_version = ""
        if backend is not None:
            try:
                backend_version = backend.version()
            except Exception:  # noqa: BLE001
                backend_version = ""
        backend_text = ""
        if backend_version:
            backend_text = " · 后端 %s" % backend_version
        elif backend_name:
            backend_text = " · 后端 %s" % backend_name
        desc = QLabel("图形化卸载已安装的软件包" + backend_text, self)
        desc.setStyleSheet("color: #777;")
        title_box.addWidget(name)
        title_box.addWidget(desc)
        header.addLayout(title_box)
        header.addStretch(1)
        layout.addLayout(header)

        info = QLabel(
            "Python %s　·　Qt %s　·　PyQt %s" % (
                "%d.%d.%d" % sys.version_info[:3], QT_VERSION_STR, PYQT_VERSION_STR), self)
        info.setStyleSheet("color: #777;")
        layout.addWidget(info)

        link = QLabel('<a href="%s">%s</a>' % (REPO_URL, REPO_URL), self)
        link.setOpenExternalLinks(True)
        link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        layout.addWidget(link)

        self.status_label = QLabel("", self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        anim_row = QHBoxLayout()
        anim_row.addWidget(QLabel("面板动画："))
        self.anim_check = QCheckBox("启用过渡动画", self)
        self.anim_check.setChecked(animation.enabled())
        self.anim_check.setToolTip("时长 %d ms · 帧间隔 %d ms（配置文件 ~/.config/pa-uninstaller/animation.json）"
                                   % (animation.duration_ms(), animation.interval_ms()))
        self.anim_check.toggled.connect(self.on_anim_toggled)
        anim_row.addWidget(self.anim_check)
        anim_row.addStretch(1)
        layout.addLayout(anim_row)

        ui_row = QHBoxLayout()
        ui_row.addWidget(QLabel("界面："))
        current_label = QLabel("Qt" if self.current_ui == "qt" else "GTK")
        current_label.setStyleSheet("font-weight: bold;")
        ui_row.addWidget(current_label)
        ui_row.addStretch(1)
        for ui, name in (("qt", "Qt"), ("gtk", "GTK")):
            if ui == self.current_ui or ui not in ui_choice.available_uis():
                continue
            button = QPushButton("切换到 %s" % name, self)
            button.setMinimumHeight(px(30))
            button.clicked.connect(lambda _checked=False, target=ui: self.switch_ui(target))
            ui_row.addWidget(button)
        layout.addLayout(ui_row)
        layout.addStretch(1)

        buttons = QHBoxLayout()
        self.update_button = QPushButton("检查更新", self)
        self.update_button.setMinimumHeight(px(30))
        self.update_button.clicked.connect(self.check_updates)
        buttons.addWidget(self.update_button)

        self.release_button = QPushButton("下载新版本", self)
        self.release_button.setMinimumHeight(px(30))
        self.release_button.setVisible(False)
        self.release_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.release_url)))
        buttons.addWidget(self.release_button)

        repo_button = QPushButton("打开仓库", self)
        repo_button.setMinimumHeight(px(30))
        repo_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPO_URL)))
        buttons.addWidget(repo_button)

        buttons.addStretch(1)
        close_button = QPushButton("关闭", self)
        close_button.setMinimumHeight(px(30))
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

    def on_anim_toggled(self, checked):
        config = animation.set_enabled(checked)
        self.anim_check.setToolTip("时长 %d ms · 帧间隔 %d ms（配置文件 ~/.config/pa-uninstaller/animation.json）"
                                   % (config["duration_ms"], config["interval_ms"]))

    def switch_ui(self, ui):
        """写入配置并以另一端重启；当前进程退出。"""
        try:
            ui_choice.write_config(ui)
            ui_choice.relaunch(ui)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "切换失败", str(exc))
            return
        QApplication.quit()

    def check_updates(self):
        self.status_label.setText("正在检查更新…")
        self.update_button.setEnabled(False)
        self.release_button.setVisible(False)
        self.checker = UpdateChecker(self)
        self.checker.checked.connect(self.on_checked)
        self.checker.start()

    def on_checked(self, result):
        self.update_button.setEnabled(True)
        if "error" in result:
            self.status_label.setText("检查失败：%s" % result["error"])
            return
        tag = result.get("tag") or ""
        self.release_url = result.get("url") or RELEASES_URL
        if is_newer(tag):
            self.status_label.setText("发现新版本 v%s（当前 v%s）" % (tag, APP_VERSION))
            self.release_button.setVisible(True)
        else:
            self.status_label.setText("已是最新版本（v%s）" % APP_VERSION)

    def closeEvent(self, event):
        if self.checker is not None and self.checker.isRunning():
            self.checker.wait(2000)
        super().closeEvent(event)


class PackageFilesDialog(QDialog):
    def __init__(self, name, files, parent=None):
        super().__init__(parent)
        self.setWindowTitle("%s — 包内文件（%d）" % (name, len(files)))
        self.resize(px(760), px(560))
        layout = QVBoxLayout(self)
        view = QPlainTextEdit(self)
        view.setReadOnly(True)
        view.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("monospace")
        font.setPointSizeF(pt(9.0))
        view.setFont(font)
        view.setPlainText("\n".join(files))
        layout.addWidget(view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class LeftoverDialog(QDialog):
    """卸载后的残留扫描（对应 Geek/HiBit 的 “强制卸载 + 清残留”）。"""

    def __init__(self, leftovers, parent=None):
        super().__init__(parent)
        self.setWindowTitle("残留文件")
        self.resize(px(820), px(480))
        self.deleted_any = False

        layout = QVBoxLayout(self)
        tip = QLabel(
            "这些文件不属于任何已安装的包，通常是刚卸载的软件留下的配置/缓存。\n"
            "勾选后删除；系统目录（/etc、/opt、/usr/…）需要再次授权。", self
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["路径", "大小", "位置"])
        self.tree.setRootIsDecorated(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setColumnWidth(1, 100)
        self.tree.setColumnWidth(2, 70)
        layout.addWidget(self.tree, 1)

        for path, size, scope in leftovers:
            self._add_item(path, size, scope)
        if not leftovers:
            item = QTreeWidgetItem(self.tree)
            item.setText(0, "没有发现残留文件。")
            item.setFlags(Qt.ItemIsEnabled)

        row = QHBoxLayout()
        btn_all = QPushButton("全选", self)
        btn_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        btn_none = QPushButton("全不选", self)
        btn_none.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        row.addWidget(btn_all)
        row.addWidget(btn_none)
        row.addStretch(1)
        self.btn_delete = QPushButton("删除选中", self)
        self.btn_delete.setEnabled(bool(leftovers))
        self.btn_delete.clicked.connect(self._delete)
        row.addWidget(self.btn_delete)
        btn_close = QPushButton("关闭", self)
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        layout.addLayout(row)

    def _add_item(self, path, size, scope):
        item = QTreeWidgetItem(self.tree)
        item.setText(0, path)
        item.setText(1, human_size(size))
        item.setText(2, "系统" if scope == "system" else "用户")
        item.setData(0, Qt.UserRole, (path, scope))
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Checked)
        if scope == "system":
            item.setForeground(2, QColor("#c0392b"))

    def _set_all(self, state):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.data(0, Qt.UserRole):
                item.setCheckState(0, state)

    def _delete(self):
        keep, user_paths, system_paths = [], [], []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.UserRole)
            if not data:
                continue
            path, scope = data
            if item.checkState(0) != Qt.Checked:
                keep.append((path, path_size(path), scope))
                continue
            (system_paths if scope == "system" else user_paths).append(path)

        errors = []
        for path in user_paths:
            try:
                if os.path.islink(path) or os.path.isfile(path):
                    os.unlink(path)
                else:
                    shutil.rmtree(path)
            except OSError as exc:
                errors.append("%s: %s" % (path, exc))
        if errors:
            QMessageBox.warning(self, "部分文件未删除", "\n".join(errors[:10]))

        if system_paths:
            command = elevation().command([RM, "-rf", "--"] + system_paths)
            if command is None:
                QMessageBox.warning(
                    self, "无法删除系统残留",
                    "没有可用的提权方式，请手动执行。\n\nsudo rm -rf -- %s"
                    % " ".join(shlex.quote(p) for p in system_paths))
            else:
                dialog = CommandDialog(command, "删除系统残留", self)
                dialog.exec_()
                if dialog.exit_code != 0:
                    if find_terminal() and QMessageBox.question(
                            self, "系统残留未删干净",
                            "授权失败或删除出错。要在这个桌面的终端里手动执行吗？",
                            QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
                        open_in_terminal([RM, "-rf", "--"] + system_paths)
                    else:
                        QMessageBox.information(self, "系统残留未删干净", "见上一个窗口的输出。")

        self.deleted_any = True
        self.tree.clear()
        for path, size, scope in keep:
            self._add_item(path, size, scope)
        if self.tree.topLevelItemCount() == 0:
            self.btn_delete.setEnabled(False)
            self.accept()
