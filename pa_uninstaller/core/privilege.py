"""提权后端探测与终端兜底。"""

import os
import shlex
import shutil
import subprocess

from .tools import PKEXEC, RUN0, SUDO

def sudo_passwordless():
    if not SUDO:
        return False
    try:
        return subprocess.run([SUDO, "-n", "true"], capture_output=True, timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class Elevation:
    """提权后端探测：pkexec（图形授权）→ run0（systemd）→ 免密 sudo → 手动。"""

    def __init__(self):
        self.kind = None
        self.prefix = []
        if os.geteuid() == 0:
            self.kind, self.prefix = "root", []
        elif PKEXEC:
            self.kind, self.prefix = "pkexec", [PKEXEC]
        elif RUN0:
            self.kind, self.prefix = "run0", [RUN0]
        elif SUDO and sudo_passwordless():
            self.kind, self.prefix = "sudo", [SUDO, "-n"]

    def command(self, args):
        return None if self.kind is None else self.prefix + list(args)


ELEVATION = None


def elevation():
    global ELEVATION
    if ELEVATION is None:
        ELEVATION = Elevation()
    return ELEVATION


def find_terminal():
    """返回 (终端程序, 参数前缀)，用于兜底在终端里跑 sudo。"""
    for name, prefix in (
        ("konsole", ["-e"]),
        ("alacritty", ["-e"]),
        ("foot", ["-e"]),
        ("xterm", ["-e"]),
        ("xfce4-terminal", ["-x"]),
        ("mate-terminal", ["-x"]),
        ("gnome-terminal", ["--"]),
        ("kgx", ["--"]),
        ("ptyxis", ["--"]),
        ("kitty", []),
        ("wezterm", ["start", "--"]),
    ):
        path = shutil.which(name)
        if path:
            return path, prefix
    return None


def terminal_privilege_prefix():
    """终端里用什么提权：有 sudo 用 sudo，否则 pkexec / run0。"""
    if SUDO:
        return "sudo"
    if PKEXEC:
        return "pkexec"
    if RUN0:
        return "run0"
    return ""


def open_in_terminal(args):
    found = find_terminal()
    if not found:
        return False
    path, prefix = found
    leader = terminal_privilege_prefix()
    command = (leader + " " if leader else "") + " ".join(shlex.quote(arg) for arg in args)
    script = command + "; status=$?; printf '\\n[退出码 %s] 按回车关闭…' \"$status\"; read -r _"
    argv = list(prefix) + ["bash", "-lc", script]
    try:
        from PyQt5.QtCore import QProcess      # 有 Qt 时用 QProcess 脱离父进程
    except ImportError:
        try:
            subprocess.Popen(argv, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError:
            return False
        return True
    QProcess.startDetached(path, argv)
    return True

