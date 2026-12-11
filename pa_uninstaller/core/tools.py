"""外部命令路径探测。"""

import os
import shutil

def _tool(name, fallback):
    """优先 PATH，其次常见绝对路径，最后原样返回（让报错更直白）。"""
    found = shutil.which(name)
    if found:
        return found
    return fallback if os.path.exists(fallback) else name


PACMAN = _tool("pacman", "/usr/bin/pacman")


PKEXEC = shutil.which("pkexec")


RUN0 = shutil.which("run0")


SUDO = shutil.which("sudo")


RM = _tool("rm", "/usr/bin/rm")


LOCAL_DB = "/var/lib/pacman/local"


LC_ENV = dict(os.environ, LC_ALL="C", LANG="C")
