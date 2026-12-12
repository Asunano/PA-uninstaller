"""程序入口：按 `--ui=` 或环境自动选前端（有 Qt 用 Qt，缺 Qt 退 GTK）。

两个前端共用 `backends/` 与 `core/`，只是渲染层不同；`--check` 不需要任何 toolkit。
"""

import sys

from .backends import detect_backend
from .core.format import human_size


def requested_ui(argv):
    """取最后一个 --ui=；这样启动器固化 gtk 后，命令行里的 --ui=qt 仍可覆盖。"""
    chosen = None
    for arg in argv:
        if arg.startswith("--ui="):
            chosen = arg.split("=", 1)[1].strip().lower()
    return chosen


def has_qt():
    try:
        import PyQt5.QtWidgets  # noqa: F401
    except ImportError:
        return False
    return True


def has_gtk():
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # noqa: F401
    except (ImportError, ValueError):
        return False
    return True


def choose_ui(argv):
    """返回 'qt' / 'gtk' / None。显式 --ui= 优先，其次 Qt → GTK。"""
    wanted = requested_ui(argv)
    if wanted in ("qt", "gtk"):
        return wanted
    if wanted in (None, "", "auto"):
        if has_qt():
            return "qt"
        if has_gtk():
            return "gtk"
    return None


def _run_qt(backend):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QMessageBox

    from .core import metrics
    from .core.metrics import ui_scale_for_screen
    from .ui.icons import resolve_icon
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
    app.setWindowIcon(resolve_icon("edit-delete"))
    window = Uninstaller(backend)
    window.show()
    app.aboutToQuit.connect(window.shutdown)
    return app.exec_()


def main():
    argv = sys.argv
    backend = detect_backend()

    if "--check" in argv:
        if backend is None:
            print("no supported package manager backend found")
            return 2
        payload = backend.fetch()
        packages = payload.get("packages", [])
        print("backend=%s packages=%d size=%s icons=%d db=%d ui=%s"
              % (backend.id, len(packages),
                 human_size(sum(pkg.get("size", 0) for pkg in packages)),
                 len(payload.get("icons", {})), len(packages), choose_ui(argv) or "none"))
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
