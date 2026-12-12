"""前端选择：--ui 参数 > 配置文件 > 自动探测（Qt 优先）。

安装脚本把 `--ui=` 写进配置文件（`~/.config/pa-uninstaller/ui`），
「关于」页里的切换按钮同样改这份配置，因此选择会持久生效。
"""

import os
import subprocess
import sys

CONFIG_PATH = os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
    "pa-uninstaller", "ui")

VALID = ("qt", "gtk")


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


def available_uis():
    return [ui for ui, ok in (("qt", has_qt()), ("gtk", has_gtk())) if ok]


def read_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            value = fh.read().strip().lower()
    except OSError:
        return None
    return value if value in VALID else None


def write_config(ui):
    if ui not in VALID:
        raise ValueError(ui)
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        fh.write(ui + "\n")


def requested_ui(argv):
    """命令行里最后一个 --ui=；允许覆盖配置。"""
    chosen = None
    for arg in argv:
        if arg.startswith("--ui="):
            chosen = arg.split("=", 1)[1].strip().lower()
    return chosen


def selected_ui(argv):
    """决定本次使用哪个前端：显式参数 > 配置 > Qt > GTK。"""
    explicit = requested_ui(argv)
    if explicit in VALID:
        return explicit
    configured = read_config()
    if configured:
        return configured
    if has_qt():
        return "qt"
    if has_gtk():
        return "gtk"
    return None


def relaunch(ui):
    """以指定前端重启本程序（脱离当前进程，退出后仍然活着）。"""
    if ui not in VALID:
        raise ValueError(ui)
    package_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ)
    env["PYTHONPATH"] = package_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    if os.path.isdir(os.path.join(package_root, "pa_uninstaller")):
        argv = [sys.executable, "-m", "pa_uninstaller", "--ui=" + ui]
    else:   # zipapp 等场景：用当前入口文件重启
        argv = [sys.executable, sys.argv[0], "--ui=" + ui]
    subprocess.Popen(argv, env=env, start_new_session=True, close_fds=True)
