"""UI 缩放：所有尺寸都从 px()/pt() 派生，系数按屏幕宽度计算。"""

from PyQt5.QtWidgets import QApplication

UI_SCALE = 1.0


def ui_scale_for_screen(screen=None):
    screen = screen or QApplication.primaryScreen()
    width = screen.availableGeometry().width()
    return max(0.9, min(1.45, width / 1700.0))


def set_scale(scale):
    global UI_SCALE
    UI_SCALE = scale


def px(value):
    return int(round(value * UI_SCALE))


def pt(value):
    return value * UI_SCALE
