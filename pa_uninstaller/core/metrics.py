"""UI 缩放：所有尺寸都从 px()/pt() 派生，系数按屏幕宽度计算。

不绑定具体 toolkit：有 Qt 用 Qt 取屏幕宽度，有 GTK 用 Gdk，都没有就按 1920 估。
"""

UI_SCALE = 1.0

_FALLBACK_WIDTH = 1920


def screen_width():
    """当前主屏可用宽度（px）。取不到时返回 1920，保证缩放系数至少能算出来。"""
    try:
        from PyQt5.QtWidgets import QApplication
    except ImportError:
        pass
    else:
        screen = QApplication.primaryScreen()
        if screen is not None:
            return screen.availableGeometry().width()

    try:
        import gi

        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
    except (ImportError, ValueError):
        return _FALLBACK_WIDTH

    display = Gdk.Display.get_default()
    if display is None:
        return _FALLBACK_WIDTH
    monitor = display.get_primary_monitor() or display.get_monitor(0)
    if monitor is None:
        return _FALLBACK_WIDTH
    return monitor.get_workarea().width


def ui_scale_for_screen(width=None):
    width = width or screen_width()
    return max(0.9, min(1.45, width / 1700.0))


def set_scale(scale):
    global UI_SCALE
    UI_SCALE = scale


def px(value):
    return int(round(value * UI_SCALE))


def pt(value):
    return value * UI_SCALE
