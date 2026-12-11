"""程序入口。"""

import shutil
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMessageBox

from . import APP_NAME
from .backends.pacman import local_db_index, load_packages, scan_package_icons
from .core import metrics
from .core.format import human_size
from .core.metrics import ui_scale_for_screen
from .ui.icons import resolve_icon
from .ui.main_window import Uninstaller

def main():
    if "--check" in sys.argv:
        packages = load_packages()
        icons = scan_package_icons()
        print("packages=%d size=%s icons=%d db=%d"
              % (len(packages), human_size(sum(p["size"] for p in packages)),
                 len(icons), len(local_db_index())))
        return 0

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    metrics.set_scale(ui_scale_for_screen())
    base_font = app.font()
    base_font.setPointSizeF(metrics.pt(10.0))
    app.setFont(base_font)
    if not shutil.which("pacman"):
        QMessageBox.critical(
            None, "找不到 pacman",
            "这个工具只适用于 Arch 系发行版（CachyOS / Arch / Manjaro / EndeavourOS）。\n"
            "当前 PATH 里没有 pacman。")
        return 3
    app.setApplicationName("PA-uninstaller")
    app.setApplicationDisplayName("PA-uninstaller")
    app.setDesktopFileName("pa-uninstaller")
    app.setWindowIcon(resolve_icon("edit-delete"))
    window = Uninstaller()
    window.show()
    app.aboutToQuit.connect(window.shutdown)
    return app.exec_()
