"""GTK 前端入口。"""

import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from .window import Window

APP_ID = "io.github.asunano.PA_uninstaller"


def run(backend):
    app = Gtk.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
    Gtk.Window.set_default_icon_name("edit-delete")
    state = {}

    def on_activate(_app):
        window = state.get("window")
        if window is not None:
            window.present()
            return
        if backend is None:
            dialog = Gtk.MessageDialog(
                modal=True, message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK,
                text="找不到包管理器")
            dialog.format_secondary_text(
                "没有检测到受支持的包管理器。\n"
                "当前版本只支持 pacman（Arch / CachyOS / Manjaro / EndeavourOS）。")
            dialog.run()
            dialog.destroy()
            _app.quit()
            return
        state["window"] = Window(_app, backend)

    def on_shutdown(_app):
        window = state.get("window")
        if window is not None:
            window.save_layout()
            window.shutdown()

    app.connect("activate", on_activate)
    app.connect("shutdown", on_shutdown)

    # Ctrl+C 也能正常退出（和 Qt 版的手感一致）
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: (app.quit(), True)[1])
    return app.run([sys.argv[0]])
