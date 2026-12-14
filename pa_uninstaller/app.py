"""程序入口：按 `--ui=` 或环境自动选前端（有 Qt 用 Qt，缺 Qt 退 GTK）。

两个前端共用 `backends/` 与 `core/`，只是渲染层不同；`--check` 不需要任何 toolkit。
"""

import sys

from .backends import detect_backend
from .core import animation, ui_choice
from .core.format import human_size


def requested_ui(argv):
    return ui_choice.requested_ui(argv)


def has_qt():
    return ui_choice.has_qt()


def has_gtk():
    return ui_choice.has_gtk()


def choose_ui(argv):
    return ui_choice.selected_ui(argv)


def _run_qt(backend):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QMessageBox

    from .core import animation, metrics
    from .core.metrics import ui_scale_for_screen
    from .ui.icons import app_icon
    from .ui.main_window import Uninstaller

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
            "未找到可用的包管理后端。支持 pacman（Arch / CachyOS / Manjaro / "
            "EndeavourOS）与 apt + dpkg（Debian / Ubuntu / Mint / Kali / deepin 等）。")
        return 3

    app.setApplicationName("PA-uninstaller")
    app.setApplicationDisplayName("PA-uninstaller")
    app.setDesktopFileName("pa-uninstaller")
    app.setWindowIcon(app_icon())
    window = Uninstaller(backend)
    window.show()
    app.aboutToQuit.connect(window.shutdown)
    return app.exec_()


def main():
    argv = sys.argv
    animation.apply_argv(argv)          # --no-anim / --anim-ms=N 之类
    backend = detect_backend()

    if "--check" in argv:
        if backend is None:
            print("no supported package manager backend found")
            return 2
        payload = backend.fetch()
        packages = payload.get("packages", [])
        anim = animation.current()
        print("backend=%s packages=%d size=%s icons=%d db=%d ui=%s anim=%s(%dms/%dms)"
              % (backend.id, len(packages),
                 human_size(sum(pkg.get("size", 0) for pkg in packages)),
                 len(payload.get("icons", {})), len(packages), choose_ui(argv) or "none",
                 "on" if anim["enabled"] else "off", anim["duration_ms"], anim["interval_ms"]))
        return 0

    choice = choose_ui(argv)
    if choice == "gtk":
        from .ui_gtk.app import run as run_gtk

        return run_gtk(backend)
    if choice == "qt":
        return _run_qt(backend)

    print("没有可用的图形界面工具包：需要 PyQt5 或 GTK3（python3-gi / python-gobject）。",
          file=sys.stderr)
    return 4


if __name__ == "__main__":
    sys.exit(main())
