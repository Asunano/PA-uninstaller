"""程序入口。"""

import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMessageBox

from .backends import detect_backend
from .core import metrics
from .core.format import human_size
from .core.metrics import ui_scale_for_screen
from .ui.icons import resolve_icon
from .ui.main_window import Uninstaller


def main():
    backend = detect_backend()

    if "--check" in sys.argv:
        if backend is None:
            print("no supported package manager backend found")
            return 2
        payload = backend.fetch()
        packages = payload.get("packages", [])
        print("backend=%s packages=%d size=%s icons=%d db=%d"
              % (backend.id, len(packages),
                 human_size(sum(pkg.get("size", 0) for pkg in packages)),
                 len(payload.get("icons", {})), len(packages)))
        return 0

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    metrics.set_scale(ui_scale_for_screen())
    base_font = app.font()
    base_font.setPointSizeF(metrics.pt(10.0))
    app.setFont(base_font)

    if backend is None:
        QMessageBox.critical(
            None, "找不到包管理器",
            "没有检测到受支持的包管理器。\n"
            "当前版本只支持 pacman（Arch / CachyOS / Manjaro / EndeavourOS）。")
        return 3

    app.setApplicationName("PA-uninstaller")
    app.setApplicationDisplayName("PA-uninstaller")
    app.setDesktopFileName("pa-uninstaller")
    app.setWindowIcon(resolve_icon("edit-delete"))
    window = Uninstaller(backend)
    window.show()
    app.aboutToQuit.connect(window.shutdown)
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
