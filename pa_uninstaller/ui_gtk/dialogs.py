"""GTK 对话框：命令输出、关于、包内文件、残留清理、确认与手动兜底。"""

import os
import shlex
import shutil
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .. import APP_NAME, APP_VERSION, REPO_URL, RELEASES_URL
from ..core import animation, ui_choice
from .icons import app_icon
from ..core.format import human_size
from ..core.fs import path_size
from ..core.metrics import px
from ..core.privilege import elevation, find_terminal, open_in_terminal
from ..core.tools import RM
from ..updates import fetch_latest, is_newer


class CommandDialog(Gtk.Dialog):
    """流式显示命令输出；跑完之前不允许关闭（和 Qt 版一致）。"""

    def __init__(self, cmd, title="正在执行…", parent=None):
        super().__init__(title=title, transient_for=parent, modal=True)
        self.set_default_size(px(880), px(460))
        self.exit_code = None
        self.output = ""
        self.command = list(cmd)
        self.proc = None
        self._watch_id = 0
        self._poll_id = 0

        content = self.get_content_area()
        content.set_spacing(px(6))
        self.view = Gtk.TextView()
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.set_wrap_mode(Gtk.WrapMode.NONE)
        self.view.override_font(Pango.FontDescription("monospace"))
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.view)
        content.pack_start(scroller, True, True, 0)

        self.copy_button = self.add_button("复制命令", Gtk.ResponseType.NONE)
        self.copy_button.connect("clicked", self._copy_command)
        self.close_button = self.add_button("关闭", Gtk.ResponseType.CLOSE)
        self.close_button.set_sensitive(False)
        self.set_deletable(False)

        self.connect("response", self._on_response)
        self.connect("delete-event", lambda *_a: self.exit_code is None)
        self.show_all()

        self._append("$ " + " ".join(cmd) + "\n\n")
        GLib.idle_add(self._spawn)

    # ---- 输出 ----

    def _append(self, text):
        self.output += text
        buffer = self.view.get_buffer()
        buffer.insert(buffer.get_end_iter(), text)
        self.view.scroll_to_iter(buffer.get_end_iter(), 0.0, False, 0.0, 0.0)

    def _copy_command(self, *_):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(
            " ".join(self.command), -1)

    # ---- 子进程 ----

    def _spawn(self):
        try:
            self.proc = subprocess.Popen(
                self.command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, bufsize=0, close_fds=True)
        except OSError as exc:
            self._append("\n[启动失败] %s\n" % exc)
            self.exit_code = -1
            self._finish()
            return False
        fd = self.proc.stdout.fileno()
        os.set_blocking(fd, False)
        self._watch_id = GLib.io_add_watch(
            fd, GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_io)
        self._poll_id = GLib.timeout_add(250, self._on_poll)
        return False

    def _drain(self):
        if self.proc is None or self.proc.stdout is None:
            return
        fd = self.proc.stdout.fileno()
        while True:
            try:
                chunk = os.read(fd, 65536)
            except (BlockingIOError, OSError):
                return
            if not chunk:
                return
            self._append(chunk.decode("utf-8", "replace"))

    def _on_io(self, fd, _condition):
        try:
            chunk = os.read(fd, 65536)
        except (BlockingIOError, OSError):
            return True
        if not chunk:
            self._watch_id = 0          # watch 自己会被 GLib 摘掉，别在 _finish 里重复 remove
            return False
        self._append(chunk.decode("utf-8", "replace"))
        return True

    def _on_poll(self):
        if self.proc is None:
            return False
        code = self.proc.poll()
        if code is None:
            return True
        self._drain()
        self.exit_code = code
        self._finish()
        return False

    def _finish(self):
        if self._watch_id:
            GLib.source_remove(self._watch_id)
            self._watch_id = 0
        if self.exit_code:
            self._append("\n[失败] 退出码 %s\n" % self.exit_code)
            self.set_title("执行失败")
        else:
            self._append("\n[完成] 退出码 0\n")
            self.set_title("执行完成")
        self.set_deletable(True)
        self.close_button.set_sensitive(True)
        self.close_button.grab_focus()

    def _on_response(self, _dialog, response):
        if response == Gtk.ResponseType.CLOSE and self.exit_code is not None:
            self.destroy()

    def close(self):
        if self.exit_code is None and self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
        self.destroy()


class AboutDialog(Gtk.Dialog):
    """关于页：版本、环境、检查更新、仓库地址、Qt/GTK 切换。"""

    def __init__(self, backend=None, parent=None, current_ui="gtk"):
        super().__init__(title="关于 %s" % APP_NAME, transient_for=parent, modal=True)
        self.current_ui = current_ui
        self.release_url = RELEASES_URL
        self.set_default_size(px(480), px(360))
        self.set_resizable(False)
        dialog_icon = app_icon(px(48))
        if dialog_icon is not None:
            self.set_icon(dialog_icon)

        content = self.get_content_area()
        content.set_spacing(px(10))
        content.set_border_width(px(16))

        # 头部：自绘图标 + 名称/版本/后端
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(12))
        icon = Gtk.Image()
        pixbuf = app_icon(px(56))
        if pixbuf is not None:
            icon.set_from_pixbuf(pixbuf)
        else:
            icon.set_from_icon_name("package-x-generic", Gtk.IconSize.DIALOG)
        icon.set_valign(Gtk.Align.START)
        header.pack_start(icon, False, False, 0)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        title_box.set_valign(Gtk.Align.START)
        name = Gtk.Label()
        name.set_markup("<b>%s</b> <span foreground='#888888'>v%s</span>"
                        % (APP_NAME, APP_VERSION))
        name.set_xalign(0)
        title_box.pack_start(name, False, False, 0)

        backend_version = ""
        if backend is not None:
            try:
                backend_version = backend.version()
            except Exception:  # noqa: BLE001
                backend_version = ""
        backend_name = getattr(backend, "display_name", "") if backend else ""
        subtitle = "图形化卸载已安装的软件包"
        if backend_version:
            subtitle += " · 后端 %s" % backend_version
        elif backend_name:
            subtitle += " · 后端 %s" % backend_name
        desc = Gtk.Label(label=subtitle)
        desc.set_xalign(0)
        title_box.pack_start(desc, False, False, 0)
        header.pack_start(title_box, True, True, 0)
        content.pack_start(header, False, False, 0)

        # 运行环境
        try:
            gtk_version = "%d.%d.%d" % (Gtk.get_major_version(),
                                        Gtk.get_minor_version(),
                                        Gtk.get_micro_version())
        except AttributeError:
            gtk_version = "?"
        info = Gtk.Label(label="Python %s　·　GTK %s　·　PyGObject %s" % (
            "%d.%d.%d" % sys.version_info[:3], gtk_version,
            getattr(__import__("gi"), "__version__", "?")))
        info.set_xalign(0)
        content.pack_start(info, False, False, 0)

        link = Gtk.Label()
        link.set_markup("<a href='%s'>%s</a>" % (REPO_URL, REPO_URL))
        link.set_xalign(0)
        content.pack_start(link, False, False, 0)

        # 界面切换（紧跟在标签后面，不要被弹簧顶到最右边）
        anim_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        self.anim_check = Gtk.CheckButton(label="启用过渡动画")
        self.anim_check.set_active(animation.enabled())
        self.anim_check.set_tooltip_text(
            "时长 %d ms · 帧间隔 %d ms（~/.config/pa-uninstaller/animation.json）"
            % (animation.duration_ms(), animation.interval_ms()))
        self.anim_check.connect("toggled", self.on_anim_toggled)
        anim_row.pack_start(Gtk.Label(label="面板动画："), False, False, 0)
        anim_row.pack_start(self.anim_check, False, False, 0)
        content.pack_start(anim_row, False, False, 0)

        ui_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        ui_row.pack_start(Gtk.Label(label="界面："), False, False, 0)
        current = Gtk.Label()
        current.set_markup("<b>%s</b>" % ("Qt" if self.current_ui == "qt" else "GTK"))
        ui_row.pack_start(current, False, False, 0)
        for ui, label in (("qt", "Qt"), ("gtk", "GTK")):
            if ui == self.current_ui or ui not in ui_choice.available_uis():
                continue
            switch = Gtk.Button(label="切换到 %s" % label)
            switch.connect("clicked", lambda _b, target=ui: self.switch_ui(target))
            ui_row.pack_start(switch, False, False, 0)
        content.pack_start(ui_row, False, False, 0)

        self.status_label = Gtk.Label(label="")
        self.status_label.set_xalign(0)
        self.status_label.set_line_wrap(True)
        content.pack_start(self.status_label, False, False, 0)

        content.pack_start(Gtk.Box(), True, True, 0)

        # 底部按钮：与 Qt 版同一行（检查更新 / 下载 / 仓库 …… 关闭）
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        self.update_button = Gtk.Button(label="检查更新")
        self.update_button.connect("clicked", self.check_updates)
        buttons.pack_start(self.update_button, False, False, 0)
        self.release_button = Gtk.Button(label="下载新版本")
        self.release_button.set_no_show_all(True)
        self.release_button.connect("clicked", self._open_release)
        buttons.pack_start(self.release_button, False, False, 0)
        repo_button = Gtk.Button(label="打开仓库")
        repo_button.connect("clicked", lambda *_: self._open_url(REPO_URL))
        buttons.pack_start(repo_button, False, False, 0)
        close_button = Gtk.Button(label="关闭")
        close_button.connect("clicked", lambda *_: self.destroy())
        buttons.pack_end(close_button, False, False, 0)
        content.pack_start(buttons, False, False, 0)

        # 不用 Gtk.Dialog 自带的按钮区，否则“关闭”会单独占一行
        self.get_action_area().hide()
        self.connect("response", lambda *_: self.destroy())
        self.show_all()

    def _open_url(self, url):
        try:
            Gtk.show_uri_on_window(self, url, Gtk.get_current_event_time())
        except Exception:  # noqa: BLE001
            pass

    def _open_release(self, *_):
        self._open_url(self.release_url)

    def on_anim_toggled(self, widget):
        config = animation.set_enabled(widget.get_active())
        widget.set_tooltip_text(
            "时长 %d ms · 帧间隔 %d ms（~/.config/pa-uninstaller/animation.json）"
            % (config["duration_ms"], config["interval_ms"]))

    def switch_ui(self, ui):
        try:
            ui_choice.write_config(ui)
            ui_choice.relaunch(ui)
        except (OSError, ValueError) as exc:
            self.status_label.set_text("切换失败：%s" % exc)
            return
        application = None
        parent = self.get_transient_for()
        if parent is not None:
            application = parent.get_application()
        self.destroy()
        if application is not None:
            application.quit()

    def check_updates(self, *_):
        self.status_label.set_text("正在检查更新…")
        self.update_button.set_sensitive(False)
        self.release_button.hide()
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self):
        result = fetch_latest()
        GLib.idle_add(self._on_checked, result)

    def _on_checked(self, result):
        self.update_button.set_sensitive(True)
        if "error" in result:
            self.status_label.set_text("检查失败：%s" % result["error"])
            return False
        tag = result.get("tag") or ""
        self.release_url = result.get("url") or RELEASES_URL
        if is_newer(tag):
            self.status_label.set_text("发现新版本 v%s（当前 v%s）" % (tag, APP_VERSION))
            self.release_button.show()
        else:
            self.status_label.set_text("已是最新版本（v%s）" % APP_VERSION)
        return False


class PackageFilesDialog(Gtk.Dialog):
    def __init__(self, name, files, parent=None):
        super().__init__(title="%s — 包内文件（%d）" % (name, len(files)),
                         transient_for=parent, modal=True)
        self.set_default_size(px(760), px(560))
        content = self.get_content_area()
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_wrap_mode(Gtk.WrapMode.NONE)
        view.override_font(None)
        buffer = view.get_buffer()
        buffer.set_text("\n".join(files))
        scroller = Gtk.ScrolledWindow()
        scroller.add(view)
        content.pack_start(scroller, True, True, 0)
        self.add_button("关闭", Gtk.ResponseType.CLOSE)
        self.connect("response", lambda *_: self.destroy())
        self.show_all()


class LeftoverDialog(Gtk.Dialog):
    """卸载后的残留清理（对应 Geek/HiBit 的“强制卸载 + 清残留”）。"""

    def __init__(self, leftovers, parent=None):
        super().__init__(title="残留文件", transient_for=parent, modal=True)
        self.set_default_size(px(820), px(480))
        self.deleted_any = False
        self._rows = {}

        content = self.get_content_area()
        content.set_spacing(px(8))
        content.set_border_width(px(10))
        tip = Gtk.Label(label="这些文件不属于任何已安装的包，通常是刚卸载的软件留下的配置/缓存。\n"
                              "勾选后删除；系统目录（/etc、/opt、/usr/…）需要再次授权。")
        tip.set_xalign(0)
        tip.set_line_wrap(True)
        content.pack_start(tip, False, False, 0)

        # 列：勾选 / 路径 / 大小 / 位置 / 作用域 key / 颜色 / 是否着色
        self.store = Gtk.ListStore(bool, str, str, str, str, str, bool)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_headers_clickable(False)
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggled)
        self.tree.append_column(Gtk.TreeViewColumn("", toggle, active=0))
        columns = (("路径", 480, 1), ("大小", 100, 2), ("位置", 70, 3))
        for title, width, index in columns:
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            if index == 3:
                column.add_attribute(renderer, "foreground", 5)
                column.add_attribute(renderer, "foreground-set", 6)
            column.set_resizable(True)
            column.set_min_width(width // 2)
            self.tree.append_column(column)
        self._path_column = self.tree.get_column(1)

        scroller = Gtk.ScrolledWindow()
        scroller.add(self.tree)
        content.pack_start(scroller, True, True, 0)

        for path, size, scope in leftovers:
            self._add_item(path, size, scope)
        if not leftovers:
            self.store.append([False, "没有发现残留文件。", "", "", "", "", False])
        self.set_title("残留文件（%d 项）" % len(leftovers))

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        btn_all = Gtk.Button(label="全选")
        btn_all.connect("clicked", lambda *_: self._set_all(True))
        bottom.pack_start(btn_all, False, False, 0)
        btn_none = Gtk.Button(label="全不选")
        btn_none.connect("clicked", lambda *_: self._set_all(False))
        bottom.pack_start(btn_none, False, False, 0)
        bottom.pack_start(Gtk.Label(label=""), True, True, 0)
        self.btn_delete = Gtk.Button(label="删除选中")
        self.btn_delete.set_sensitive(bool(leftovers))
        self.btn_delete.connect("clicked", self._delete)
        bottom.pack_start(self.btn_delete, False, False, 0)
        content.pack_start(bottom, False, False, 0)

        self.add_button("关闭", Gtk.ResponseType.CLOSE)
        self.connect("response", lambda *_: self.destroy())
        self.show_all()

    # ---- 行 ----

    def _add_item(self, path, size, scope):
        is_system = scope == "system"
        self.store.append([True, path, human_size(size), "系统" if is_system else "用户",
                           scope, "#c0392b" if is_system else "", is_system])

    def _on_toggled(self, _renderer, path):
        it = self.store.get_iter(path)
        self.store.set_value(it, 0, not self.store.get_value(it, 0))

    def _set_all(self, value):
        for row in self.store:
            if row[4]:
                row[0] = value

    # ---- 删除 ----

    def _delete(self, *_):
        keep, user_paths, system_paths = [], [], []
        for row in self.store:
            if not row[4]:
                continue
            path = row[1]
            scope = row[4]
            if not row[0]:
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
            self._warn("部分文件未删除", "\n".join(errors[:10]))

        if system_paths:
            command = elevation().command([RM, "-rf", "--"] + system_paths)
            if command is None:
                self._warn("无法删除系统残留",
                           "没有可用的提权方式，请手动执行。\n\nsudo rm -rf -- %s"
                           % " ".join(shlex.quote(path) for path in system_paths))
            else:
                dialog = CommandDialog(command, "删除系统残留", self)
                dialog.run()
                code = dialog.exit_code
                dialog.destroy()
                if code != 0 and find_terminal():
                    question = Gtk.MessageDialog(
                        transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                        buttons=Gtk.ButtonsType.YES_NO, text="系统残留未删干净")
                    question.format_secondary_text(
                        "授权失败或删除出错。要在这个桌面的终端里手动执行吗？")
                    response = question.run()
                    question.destroy()
                    if response == Gtk.ResponseType.YES:
                        open_in_terminal([RM, "-rf", "--"] + system_paths)

        self.deleted_any = True
        self.store.clear()
        for path, size, scope in keep:
            self._add_item(path, size, scope)
        if len(self.store) == 0:
            self.btn_delete.set_sensitive(False)

    def _warn(self, title, message):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.WARNING,
                                   buttons=Gtk.ButtonsType.OK, text=title)
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()


def ask_confirm(parent, names, argv, program, options, backend, dangerous, dependents, force=False):
    """卸载确认框：命令预览 + 核心包/被依赖/后端提示，默认按钮是取消。"""
    dialog = Gtk.MessageDialog(
        transient_for=parent, modal=True,
        message_type=Gtk.MessageType.ERROR if (dangerous or force) else Gtk.MessageType.WARNING,
        buttons=Gtk.ButtonsType.NONE,
        text="确定要卸载选中的 %d 个包？删除后无法撤销。" % len(names))

    preview = " ".join(argv)
    if len(preview) > 120:
        preview = preview[:117] + " …"
    lines = ["命令：%s %s" % (program, preview)]
    if force:
        lines.append("⚠ 强制卸载（跳过依赖检查）可能直接搞坏系统。")
    if dangerous:
        lines.append("⚠ 包含核心包：%s —— 删掉后系统可能无法使用。" % " ".join(dangerous))
    if dependents:
        lines.append("⚠ 以下包被别的软件依赖，正常卸载会被拒绝：")
        for name, users in list(dependents.items())[:6]:
            lines.append("   %s ← %s" % (name, ", ".join(users)))
    lines.extend(backend.remove_note(options))
    dialog.format_secondary_text("\n".join(lines))

    # 完整包名清单（对齐 Qt 版 setDetailedText）：超过 8 个才单独给一个可滚动列表
    if len(names) > 8:
        content = dialog.get_content_area()
        caption = Gtk.Label()
        caption.set_markup("<small>包含 %d 个包：</small>" % len(names))
        caption.set_xalign(0)
        content.pack_start(caption, False, False, 0)
        store = Gtk.ListStore(str)
        for name in names:
            store.append([name])
        tree = Gtk.TreeView(model=store)
        tree.set_headers_visible(False)
        tree.append_column(Gtk.TreeViewColumn("包名", Gtk.CellRendererText(), text=0))
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(px(140))
        scroller.add(tree)
        content.pack_start(scroller, True, True, 0)
        content.show_all()

    dialog.add_button("取消", Gtk.ResponseType.CANCEL)
    action = dialog.add_button("强制卸载" if force else "卸载", Gtk.ResponseType.OK)
    action.get_style_context().add_class("destructive-action")
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    response = dialog.run()
    dialog.destroy()
    return response == Gtk.ResponseType.OK


def manual_fallback(parent, args, reason):
    """没有图形授权时：给出命令，可复制、可在当前桌面的终端里跑。"""
    command = "sudo " + " ".join(shlex.quote(arg) for arg in args)
    dialog = Gtk.MessageDialog(transient_for=parent, modal=True,
                               message_type=Gtk.MessageType.WARNING,
                               buttons=Gtk.ButtonsType.NONE, text="需要手动执行")
    dialog.format_secondary_text("%s\n\n命令：\n\n%s" % (reason, command))
    dialog.add_button("关闭", Gtk.ResponseType.CLOSE)
    dialog.add_button("复制命令", Gtk.ResponseType.APPLY)
    terminal_button = None
    if find_terminal():
        terminal_button = dialog.add_button("在终端中运行", Gtk.ResponseType.ACCEPT)
    response = dialog.run()
    dialog.destroy()
    if response == Gtk.ResponseType.APPLY:
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(command, -1)
    elif terminal_button is not None and response == Gtk.ResponseType.ACCEPT:
        open_in_terminal(args)
