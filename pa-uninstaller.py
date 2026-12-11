#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pa-uninstaller —— 图形化卸载已安装的软件包（当前后端：pacman）。

交互参考 HiBit Uninstaller / Geek Uninstaller：
  带图标的包列表、可排序列、右键菜单、详情面板、强制卸载、卸载后残留扫描。

实现要点：
  * 列表用 QAbstractTableModel + QSortFilterProxyModel，不用 QTableWidget：
    1695 行 × 6 列不用逐格建 widget，首帧不会被“批量 setIcon”卡住，
    搜索/排序也只是模型层的事。
  * 数据在后台线程里跑 `LC_ALL=C pacman -Qi`（约 0.35s），窗口先画出来再填数据；
    本地库扫描结果带 JSON 缓存（首次 0.15s，之后 0.01s）。
  * 一律带 `--noconfirm`（确认已在对话框做过），子进程 stdin 指向 /dev/null，
    避免 pacman 在无人值守的管道上等 [Y/n]。
  * 提权后端按 pkexec → run0 → 免密 sudo → 手动兜底 探测；真正执行的仍是 pacman。
"""

import csv
import hashlib
import html
import json
import urllib.error
import urllib.request
import os
import re
import shlex
import shutil
import subprocess
import sys

from PyQt5.QtCore import (
    QT_VERSION_STR,
    PYQT_VERSION_STR,
    QAbstractTableModel,
    QSettings,
    QModelIndex,
    QProcess,
    QSize,
    QSortFilterProxyModel,
    QThread,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt5.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QIcon,
                         QKeySequence, QTextCursor)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QShortcut,
    QSplitter,
    QTableView,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


# --------------------------------------------------------------------------- 外部工具探测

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

CORE_PKGS = {"pacman", "glibc", "systemd", "bash", "filesystem", "coreutils", "linux", "pacman-mirrors"}

_UNIT = {"B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "TiB": 1024 ** 4}

HOME_LEFTOVERS = (".config/{n}", ".local/share/{n}", ".local/state/{n}", ".cache/{n}", ".{n}")
SYSTEM_LEFTOVERS = (
    "/etc/{n}",
    "/var/lib/{n}",
    "/var/cache/{n}",
    "/var/log/{n}",
    "/opt/{n}",
    "/usr/lib/{n}",
    "/usr/share/{n}",
    "/usr/local/lib/{n}",
    "/usr/local/share/{n}",
)

APP_VERSION = "1.0.0"
APP_NAME = "PA-uninstaller"
REPO_OWNER = "Asunano"
REPO_NAME = "PA-uninstaller"
REPO_URL = "https://github.com/Asunano/PA-uninstaller"
RELEASES_URL = REPO_URL + "/releases"
API_LATEST = "https://api.github.com/repos/Asunano/PA-uninstaller/releases/latest"
API_TAGS = "https://api.github.com/repos/Asunano/PA-uninstaller/tags"

HEADERS = ["包名", "版本", "大小", "安装日期", "类型", "描述"]
COL_NAME, COL_VERSION, COL_SIZE, COL_DATE, COL_KIND, COL_DESC = range(6)

# UI 缩放：按屏幕可用宽度算一个系数，所有尺寸（行高、字号、控件高度、列宽）统一乘它
UI_SCALE = 1.0


def ui_scale_for_screen(screen=None):
    screen = screen or QApplication.primaryScreen()
    width = screen.availableGeometry().width()
    return max(0.9, min(1.45, width / 1700.0))


def px(value):
    return int(round(value * UI_SCALE))

CACHE_HOME = os.path.join(
    os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "pa-uninstaller")
ICON_CACHE_DIR = os.path.join(CACHE_HOME, "icons")
DB_CACHE_FILE = os.path.join(CACHE_HOME, "localdb.json")
DB_CACHE_VERSION = 2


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
    QProcess.startDetached(path, list(prefix) + ["bash", "-lc", script])
    return True


# --------------------------------------------------------------------------- 数据层

def parse_size(text: str) -> int:
    match = re.match(r"([\d.]+)\s*([A-Za-z]+)", text or "")
    if not match:
        return 0
    return int(float(match.group(1)) * _UNIT.get(match.group(2), 0))


def human_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{int(value)} B"


_MONTHS = {name: index for index, name in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def format_date(raw: str) -> str:
    """'Fri Dec 11 18:12:34 2026' -> '2026-12-11 18:12'。

    不能用 strptime：它按进程 locale 解析 %a/%b，中文环境下会失败。
    """
    match = re.match(r"[A-Za-z]{3}\s+([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):\d{2}\s+(\d{4})",
                     raw or "")
    if not match:
        return raw
    month_name, day, hour, minute, year = match.groups()
    month = _MONTHS.get(month_name)
    if not month:
        return raw
    return "%s-%02d-%02d %s:%s" % (year, month, int(day), hour, minute)


def split_names(value: str) -> list:
    value = (value or "").strip()
    if not value or value == "None":
        return []
    return value.split()


def load_packages() -> list:
    result = subprocess.run([PACMAN, "-Qi"], capture_output=True, text=True, env=LC_ENV)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "pacman -Qi 执行失败")

    packages = []
    for block in re.split(r"\n[ \t]*\n", result.stdout.strip()):
        info = {}
        for line in block.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                info[key.strip()] = value.strip()
        name = info.get("Name")
        if not name:
            continue
        reason = info.get("Install Reason", "")
        installed_from = (info.get("Installed From") or "").strip()
        packages.append(
            {
                "name": name,
                "version": info.get("Version", ""),
                "desc": info.get("Description", ""),
                "size": parse_size(info.get("Installed Size", "")),
                "reason": reason,
                "explicit": reason.startswith("Explicitly"),
                "required_by": split_names(info.get("Required By", "")),
                "optional_for": split_names(info.get("Optional For", "")),
                "depends": split_names(info.get("Depends On", "")),
                "provides": split_names(info.get("Provides", "")),
                "repo": "本地/未知" if installed_from in ("", "None") else installed_from,
                "install_date": format_date(info.get("Install Date", "")),
            }
        )
        # 预计算：搜索串、显示串、排序键（避免每次按键/每帧/每次比较重复算）
        pkg = packages[-1]
        pkg["search_text"] = (pkg["name"] + " " + pkg["desc"]).lower()
        pkg["size_text"] = human_size(pkg["size"])
        pkg["date_short"] = pkg["install_date"][:10]
        pkg["kind_text"] = "显式" if pkg["explicit"] else "依赖"
        pkg["sort_keys"] = (pkg["name"].lower(), pkg["version"], pkg["size"],
                            pkg["install_date"], pkg["explicit"], pkg["desc"].lower())
    packages.sort(key=lambda p: p["name"])
    return packages


def local_db_index() -> dict:
    index = {}
    try:
        entries = os.listdir(LOCAL_DB)
    except OSError:
        return index
    for entry in entries:
        if os.path.isdir(os.path.join(LOCAL_DB, entry)):
            index.setdefault(entry.rsplit("-", 2)[0], os.path.join(LOCAL_DB, entry))
    return index


def package_files(name: str, index=None) -> list:
    index = index or local_db_index()
    entry = index.get(name)
    if not entry:
        return []
    files = []
    try:
        with open(os.path.join(entry, "files"), encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if line.startswith("%"):
                    if line == "%FILES%":
                        continue
                    break
                if line:
                    files.append("/" + line)
    except OSError:
        pass
    return files


# ---- 图标：Qt5 没有 SVG 图像插件（无 libqsvg.so）而 Breeze 只有 SVG，
#      所以先找 PNG，找不到就把 SVG 光栅化成 PNG 缓存到 ~/.cache 下。

def _read_ini_value(path, section, key):
    current = None
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    current = line[1:-1]
                elif current == section and line.startswith(key + "="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def detect_icon_themes():
    """按 KDE → GTK → gsettings 的顺序找图标主题名（每台机器配置位置不同）。"""
    names = []
    for candidate in (
        _read_ini_value(os.path.expanduser("~/.config/kdeglobals"), "Icons", "Theme"),
        _read_ini_value(os.path.expanduser("~/.config/gtk-3.0/settings.ini"), "Settings", "gtk-icon-theme-name"),
        _read_ini_value(os.path.expanduser("~/.config/gtk-4.0/settings.ini"), "Settings", "gtk-icon-theme-name"),
    ):
        if candidate and candidate not in names:
            names.append(candidate)
    if not names and shutil.which("gsettings"):
        try:
            out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "icon-theme"],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
            if out:
                names.append(out.strip("'\""))
        except (OSError, subprocess.SubprocessError):
            pass
    return names


def icon_roots():
    """把探测到的主题目录 + 常见主题组成搜索根目录（去重、只保留存在的）。"""
    bases = [os.path.expanduser("~/.local/share"), "/usr/local/share", "/usr/share"]
    for extra in os.environ.get("XDG_DATA_DIRS", "").split(":"):
        if extra:
            bases.append(extra)

    themes = detect_icon_themes() + ["hicolor", "Adwaita", "breeze", "breeze-dark",
                                     "Papirus", "Papirus-Dark"]
    roots = []
    for base in bases:
        for theme in themes:
            path = os.path.join(base, "icons", theme)
            if os.path.isdir(path) and path not in roots:
                roots.append(path)
    if not roots:
        roots = ["/usr/share/icons/hicolor", "/usr/share/icons/Adwaita"]
    return tuple(roots)


ICON_ROOTS = icon_roots()
ICON_CATEGORIES = ("apps", "actions", "categories", "devices", "places", "status",
                   "mimetypes", "emblems", "animations")
PNG_SIZE_DIRS = ("64x64", "48x48", "32x32", "256x256", "128x128", "96x96",
                 "24x24", "22x22", "16x16")
SVG_SIZE_DIRS = ("22", "24", "32", "48", "64", "128", "256", "scalable")

_icon_path_cache = {}
_ICON_FILE_INDEX = {}
ICON_EXTS = (".png", ".svg", ".xpm")
ICON_DIR_HINTS = ("usr/share/icons/", "usr/share/pixmaps/", "opt/")


def _search_icon(name: str, ext: str, size_dirs):
    """两种目录布局都试：hicolor 是 <size>/<category>，Breeze 是 <category>/<size>。"""
    pixmap = os.path.join("/usr/share/pixmaps", name + ext)
    if os.path.exists(pixmap):
        return pixmap
    for root in ICON_ROOTS:
        for category in ICON_CATEGORIES:
            for size in size_dirs:
                for path in (os.path.join(root, size, category, name + ext),
                             os.path.join(root, category, size, name + ext)):
                    if os.path.exists(path):
                        return path
    return None


def _rasterize(svg_path: str):
    """SVG -> 缓存的 PNG。优先 rsvg-convert，退化到 inkscape / ImageMagick。"""
    os.makedirs(ICON_CACHE_DIR, exist_ok=True)
    digest = hashlib.md5(svg_path.encode("utf-8")).hexdigest()[:10]
    out = os.path.join(ICON_CACHE_DIR, "%s-%s.png" % (digest, os.path.basename(svg_path)[:-4]))
    try:
        if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(svg_path):
            return out
        for name, extra in (
            ("rsvg-convert", ["-w", "32", "-h", "32", "-o", out, svg_path]),
            ("inkscape", ["--export-type=png", "--export-filename", out,
                          "-w", "32", "-h", "32", svg_path]),
            ("convert", ["-background", "none", "-resize", "32x32", svg_path, out]),
        ):
            tool = shutil.which(name)
            if not tool:
                continue
            result = subprocess.run([tool] + extra, capture_output=True, timeout=15)
            if result.returncode == 0 and os.path.exists(out):
                return out
        return None
    except (OSError, subprocess.SubprocessError):
        return None


def icon_file(name: str):
    """图标名 -> 可直接给 QIcon 的图片文件（找 PNG，必要时把 SVG 转成 PNG）。"""
    if name in _icon_path_cache:
        return _icon_path_cache[name]
    path = _search_icon(name, ".png", PNG_SIZE_DIRS)
    if not path:
        svg = _search_icon(name, ".svg", SVG_SIZE_DIRS)
        path = _rasterize(svg) if svg else None
    if not path:
        found = _ICON_FILE_INDEX.get(name)      # 包内自带图标（/opt/…、/usr/share/pixmaps/…）
        if found:
            path = _rasterize(found) if found.endswith(".svg") else found
    _icon_path_cache[name] = path
    return path


def resolve_icon(spec: str, fallback: str = "package-x-generic"):
    """图标名/绝对路径 -> QIcon，逐级回退。"""
    if not spec:
        spec = fallback
    if os.path.isabs(spec) and os.path.exists(spec):
        if spec.endswith(".svg"):
            spec = _rasterize(spec) or ""
        else:
            return QIcon(spec)
    icon = QIcon.fromTheme(spec) if spec else QIcon()
    if not icon.isNull():
        return icon
    path = icon_file(spec)
    if path:
        return QIcon(path)
    if spec != fallback:
        return resolve_icon(fallback, fallback)
    return QIcon()


def _desktop_entry_info(path: str) -> dict:
    """读 [Desktop Entry] 段里的键值（Icon/Type/Terminal/NoDisplay/Hidden/Name）。"""
    info = {}
    in_entry = False
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("["):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if in_entry and "=" in line and not line.startswith("#"):
                    key, _, value = line.partition("=")
                    info.setdefault(key.strip(), value.strip())
    except OSError:
        return {}
    return info


def _is_desktop_app(info: dict) -> bool:
    """判定“桌面应用”：GUI 程序，排除 NoDisplay/Hidden 和只能在终端里跑的。"""
    if info.get("Type") != "Application":
        return False
    if info.get("NoDisplay", "").lower() == "true":
        return False
    if info.get("Hidden", "").lower() == "true":
        return False
    if not info.get("Name"):
        return False
    if info.get("Terminal", "false").lower() == "true":
        return False
    return True


def _db_fingerprint(entries):
    """本地库指纹：条目数 + 最新 mtime。安装/升级/卸载都会让它变化。"""
    newest = 0
    for entry in entries:
        try:
            newest = max(newest, os.path.getmtime(os.path.join(LOCAL_DB, entry)))
        except OSError:
            continue
    return [len(entries), int(newest)]


def _db_entries():
    try:
        return [e for e in os.listdir(LOCAL_DB) if os.path.isdir(os.path.join(LOCAL_DB, e))]
    except OSError:
        return []


def read_db_cache(fingerprint):
    """读缓存；指纹不匹配或文件坏了返回 None。"""
    global _ICON_FILE_INDEX
    try:
        with open(DB_CACHE_FILE, encoding="utf-8") as fh:
            cached = json.load(fh)
    except (OSError, ValueError):
        return None
    if cached.get("version") != DB_CACHE_VERSION or cached.get("fp") != fingerprint:
        return None
    _ICON_FILE_INDEX = cached.get("index", {})
    return {
        "packages": cached["packages"],
        "icons": cached["icons"],
        "desktop": set(cached["desktop"]),
        "index": _ICON_FILE_INDEX,
    }


def write_db_cache(fingerprint, packages, icons, desktop, index):
    try:
        os.makedirs(CACHE_HOME, exist_ok=True)
        tmp = DB_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": DB_CACHE_VERSION, "fp": fingerprint, "packages": packages,
                       "icons": icons, "desktop": sorted(desktop), "index": index}, fh)
        os.replace(tmp, DB_CACHE_FILE)
    except OSError:
        pass


def scan_local_db():
    """扫 pacman 本地库（带缓存）：返回 (包名->图标, 桌面应用集合, 图标文件索引)。"""
    global _ICON_FILE_INDEX
    entries = _db_entries()
    if not entries:
        return {}, set(), {}
    fingerprint = _db_fingerprint(entries)
    cached = read_db_cache(fingerprint)
    if cached is not None:
        return cached["icons"], cached["desktop"], cached["index"]
    icons, desktop, index = _scan_local_db_uncached(entries)
    _ICON_FILE_INDEX = index
    write_db_cache(fingerprint, [], icons, desktop, index)
    return icons, desktop, index


def _scan_local_db_uncached(entries):
    global _ICON_FILE_INDEX
    icons = {}
    desktop = set()
    _ICON_FILE_INDEX = {}
    for entry in entries:
        entry_path = os.path.join(LOCAL_DB, entry)
        if not os.path.isdir(entry_path):
            continue
        name = entry.rsplit("-", 2)[0]
        try:
            with open(os.path.join(entry_path, "files"), encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    line = line.rstrip()
                    if line.startswith("%"):
                        if line == "%FILES%":
                            continue
                        break
                    if line.startswith("usr/share/applications/") and line.endswith(".desktop"):
                        info = _desktop_entry_info("/" + line)
                        if _is_desktop_app(info):
                            desktop.add(name)
                            if name not in icons and info.get("Icon"):
                                icons[name] = info["Icon"]
                        elif name not in icons and info.get("Icon"):
                            icons[name] = info["Icon"]      # “全部包”里也有图标可看
                    elif line.endswith(ICON_EXTS) and any(hint in line for hint in ICON_DIR_HINTS):
                        base = os.path.basename(line)
                        _ICON_FILE_INDEX.setdefault(os.path.splitext(base)[0], "/" + line)
        except OSError:
            continue
    return icons, desktop, _ICON_FILE_INDEX


def scan_package_icons():
    """兼容自检用：只要图标字典。"""
    return scan_local_db()[0]


def package_owner(path: str):
    try:
        result = subprocess.run([PACMAN, "-Qo", path], capture_output=True, text=True, env=LC_ENV)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def path_size(path: str) -> int:
    if os.path.islink(path):
        return 0
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path, onerror=lambda _e: None):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


# --------------------------------------------------------------------------- 后台线程

class PackageLoader(QThread):
    """后台跑 pacman -Qi + 扫本地库，窗口先画出来再等结果。"""

    loaded = pyqtSignal(object, object)     # (payload, error_message)

    def run(self):
        try:
            entries = _db_entries()
            fingerprint = _db_fingerprint(entries) if entries else [0, 0]
            cached = read_db_cache(fingerprint) if entries else None
            if cached is not None and cached.get("packages"):
                self.loaded.emit(cached, None)
                return

            packages = load_packages()
            icons, desktop, index = _scan_local_db_uncached(entries)
            payload = {"packages": packages, "icons": icons,
                       "desktop": desktop, "index": index}
            if entries:
                write_db_cache(fingerprint, packages, icons, desktop, index)
            self.loaded.emit(payload, None)
        except Exception as exc:  # noqa: BLE001
            self.loaded.emit(None, str(exc))


class UpdateChecker(QThread):
    """查 GitHub 的最新 release / tag，纯标准库，超时 8 秒。"""

    checked = pyqtSignal(object)

    def _fetch(self, url):
        request = urllib.request.Request(url, headers={
            "User-Agent": "%s/%s" % (APP_NAME, APP_VERSION),
            "Accept": "application/vnd.github+json",
        })
        with urllib.request.urlopen(request, timeout=8) as response:
            return json.load(response)

    def run(self):
        try:
            try:
                data = self._fetch(API_LATEST)
                tag = data.get("tag_name", "")
                url = data.get("html_url") or RELEASES_URL
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
                tags = self._fetch(API_TAGS)
                if not tags:
                    self.checked.emit({"error": "仓库里还没有 release 或 tag"})
                    return
                tag = tags[0].get("name", "")
                url = RELEASES_URL
            self.checked.emit({"tag": tag.lstrip("vV"), "url": url})
        except Exception as exc:  # noqa: BLE001
            self.checked.emit({"error": str(exc)})


def version_tuple(text):
    parts = []
    for chunk in re.split(r"[.\-_+]", text):
        if chunk.isdigit():
            parts.append(int(chunk))
        else:
            parts.append(chunk)
    return tuple(parts)


def is_newer(candidate, current=APP_VERSION):
    try:
        return version_tuple(candidate) > version_tuple(current)
    except TypeError:
        return candidate != current


class IconWarmup(QThread):
    """后台把 SVG 图标转成 PNG，完成后通知主线程重绘。"""

    finished_warmup = pyqtSignal()

    def __init__(self, specs, parent=None):
        super().__init__(parent)
        self.specs = list(specs)

    def run(self):
        for spec in self.specs:
            try:
                icon_file(spec)
            except Exception:  # noqa: BLE001
                pass
        self.finished_warmup.emit()


# --------------------------------------------------------------------------- 模型

class PackageModel(QAbstractTableModel):
    """一张 Python 列表直接当表，行/列全按需取，不预建 widget。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.checked = set()
        self.icon_provider = None
        self._generic = None

    def set_packages(self, packages):
        self.beginResetModel()
        self.rows = packages
        self.checked.clear()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and section < len(HEADERS):
            return HEADERS[section]
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == COL_NAME:
            flags |= Qt.ItemIsUserCheckable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        pkg = self.rows[index.row()]
        column = index.column()

        if role == Qt.DisplayRole:
            if column == COL_NAME:
                return pkg["name"]
            if column == COL_VERSION:
                return pkg["version"]
            if column == COL_SIZE:
                return pkg["size_text"]
            if column == COL_DATE:
                return pkg["date_short"]
            if column == COL_KIND:
                return pkg["kind_text"]
            return pkg["desc"]

        if role == Qt.CheckStateRole and column == COL_NAME:
            return Qt.Checked if pkg["name"] in self.checked else Qt.Unchecked

        if role == Qt.DecorationRole and column == COL_NAME and self.icon_provider:
            return self.icon_provider(pkg["name"])

        if role == Qt.ToolTipRole:
            if column == COL_VERSION:
                return pkg["version"]
            if column == COL_KIND:
                return pkg["reason"]
            if column == COL_DESC:
                return pkg["desc"]
            return pkg["desc"] or pkg["name"]

        if role == Qt.ForegroundRole and column == COL_KIND and not pkg["explicit"]:
            return QColor("#8a8a8a")

        if role == Qt.UserRole:
            return pkg["name"]
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role == Qt.CheckStateRole and index.column() == COL_NAME:
            name = self.rows[index.row()]["name"]
            state = Qt.CheckState(int(value))
            if state == Qt.Checked:
                self.checked.add(name)
            else:
                self.checked.discard(name)
            self.dataChanged.emit(index, index, [role])
            return True
        return False

    def toggle_row(self, row):
        name = self.rows[row]["name"]
        state = Qt.Unchecked if name in self.checked else Qt.Checked
        self.setData(self.index(row, COL_NAME), state, Qt.CheckStateRole)

    def name_at(self, row):
        return self.rows[row]["name"]

    def sort_rows(self, column, order):
        """直接在 Python 列表上用 C 层 sorted(key=) 排序，绕开 proxy 的逐次 Python 比较。"""
        if not self.rows:
            return
        reverse = order == Qt.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        self.rows.sort(key=lambda pkg: pkg["sort_keys"][column], reverse=reverse)
        self.layoutChanged.emit()


MODE_DESKTOP, MODE_ALL, MODE_EXPLICIT, MODE_DEP = range(4)


class PackageFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.keywords = []
        self.mode = MODE_DESKTOP
        self.desktop = set()
        self.setDynamicSortFilter(False)     # 排序交给源模型，过滤时不再重排

    def set_filters(self, keywords, mode):
        self.keywords = keywords
        self.mode = mode
        self.invalidateFilter()

    def set_desktop(self, desktop):
        self.desktop = desktop
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, _source_parent):
        pkg = self.sourceModel().rows[source_row]
        if self.mode == MODE_DESKTOP and pkg["name"] not in self.desktop:
            return False
        if self.mode == MODE_EXPLICIT and not pkg["explicit"]:
            return False
        if self.mode == MODE_DEP and pkg["explicit"]:
            return False
        if self.keywords:
            haystack = pkg["search_text"]
            for word in self.keywords:
                if word not in haystack:
                    return False
        return True

    def sort(self, column, order=Qt.AscendingOrder):
        model = self.sourceModel()
        if model is not None:
            model.sort_rows(column, order)

    def lessThan(self, left, right):
        rows = self.sourceModel().rows
        column = left.column()
        return rows[left.row()]["sort_keys"][column] < rows[right.row()]["sort_keys"][column]


# --------------------------------------------------------------------------- 通用控件

class CommandDialog(QDialog):
    """流式显示 pacman 输出。授权框由 polkit 弹出，这里只显示结果、不允许中途关窗。"""

    def __init__(self, cmd, title="正在执行…", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(px(880), px(460))
        self.exit_code = None
        self.output = ""
        self.command = cmd

        layout = QVBoxLayout(self)
        self.view = QPlainTextEdit(self)
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("monospace")
        font.setStyleHint(QFont.TypeWriter)
        font.setPointSizeF(10.0 * UI_SCALE)
        self.view.setFont(font)
        layout.addWidget(self.view, 1)

        self.buttons = QDialogButtonBox(parent=self)
        self.copy_button = self.buttons.addButton("复制命令", QDialogButtonBox.ActionRole)
        self.copy_button.clicked.connect(self._copy_command)
        self.close_button = self.buttons.addButton(QDialogButtonBox.Close)
        self.close_button.setEnabled(False)
        self.close_button.setText("关闭")
        self.close_button.clicked.connect(self.accept)
        layout.addWidget(self.buttons)

        self._append("$ " + " ".join(cmd) + "\n\n")

        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.setStandardInputFile(QProcess.nullDevice())   # 提问也只会得到 EOF
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)
        self.proc.start(cmd[0], cmd[1:])

    def _append(self, text: str):
        self.output += text
        self.view.moveCursor(QTextCursor.End)
        self.view.insertPlainText(text)
        self.view.moveCursor(QTextCursor.End)

    def _copy_command(self):
        QApplication.clipboard().setText(" ".join(self.command))

    def _read(self):
        data = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        if data:
            self._append(data)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self._append("\n[启动失败] 无法执行 %s\n" % self.proc.program())
            self.exit_code = -1
            self._unlock()

    def _finished(self, code, status):
        self._read()
        normal = status == QProcess.NormalExit
        self.exit_code = code if normal else -1
        if normal and code == 0:
            self._append("\n[完成] 退出码 0\n")
            self.setWindowTitle("执行完成")
        else:
            self._append("\n[失败] 退出码 %s\n" % ("未知" if not normal else code))
            self.setWindowTitle("执行失败")
        self._unlock()

    def _unlock(self):
        self.close_button.setEnabled(True)
        self.close_button.setFocus()

    def closeEvent(self, event):
        if self.exit_code is None:
            event.ignore()
        else:
            super().closeEvent(event)

    def reject(self):
        if self.exit_code is None:
            return
        super().reject()


class AboutDialog(QDialog):
    """关于页：版本、运行环境、检查更新、仓库地址。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于 %s" % APP_NAME)
        self.resize(px(480), px(340))
        self.release_url = RELEASES_URL
        self.checker = None

        layout = QVBoxLayout(self)
        layout.setSpacing(px(10))

        header = QHBoxLayout()
        header.setSpacing(px(12))
        icon_label = QLabel(self)
        icon = QApplication.windowIcon()
        if icon.isNull():
            icon = resolve_icon("edit-delete")
        icon_label.setPixmap(icon.pixmap(px(56), px(56)))
        header.addWidget(icon_label)

        title_box = QVBoxLayout()
        title_box.setSpacing(px(2))
        name = QLabel("<b style='font-size:%dpt'>%s</b>"
                      " <span style='color:#888'>v%s</span>" % (int(13 * UI_SCALE), APP_NAME, APP_VERSION), self)
        desc = QLabel("图形化卸载已安装的软件包 · 当前后端 pacman", self)
        desc.setStyleSheet("color: #777;")
        title_box.addWidget(name)
        title_box.addWidget(desc)
        header.addLayout(title_box)
        header.addStretch(1)
        layout.addLayout(header)

        info = QLabel(
            "Python %s　·　Qt %s　·　PyQt %s" % (
                "%d.%d.%d" % sys.version_info[:3], QT_VERSION_STR, PYQT_VERSION_STR), self)
        info.setStyleSheet("color: #777;")
        layout.addWidget(info)

        link = QLabel('<a href="%s">%s</a>' % (REPO_URL, REPO_URL), self)
        link.setOpenExternalLinks(True)
        link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        layout.addWidget(link)

        self.status_label = QLabel("", self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        layout.addStretch(1)

        buttons = QHBoxLayout()
        self.update_button = QPushButton("检查更新", self)
        self.update_button.setMinimumHeight(px(30))
        self.update_button.clicked.connect(self.check_updates)
        buttons.addWidget(self.update_button)

        self.release_button = QPushButton("下载新版本", self)
        self.release_button.setMinimumHeight(px(30))
        self.release_button.setVisible(False)
        self.release_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.release_url)))
        buttons.addWidget(self.release_button)

        repo_button = QPushButton("打开仓库", self)
        repo_button.setMinimumHeight(px(30))
        repo_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPO_URL)))
        buttons.addWidget(repo_button)

        buttons.addStretch(1)
        close_button = QPushButton("关闭", self)
        close_button.setMinimumHeight(px(30))
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

    def check_updates(self):
        self.status_label.setText("正在检查更新…")
        self.update_button.setEnabled(False)
        self.release_button.setVisible(False)
        self.checker = UpdateChecker(self)
        self.checker.checked.connect(self.on_checked)
        self.checker.start()

    def on_checked(self, result):
        self.update_button.setEnabled(True)
        if "error" in result:
            self.status_label.setText("检查失败：%s" % result["error"])
            return
        tag = result.get("tag") or ""
        self.release_url = result.get("url") or RELEASES_URL
        if is_newer(tag):
            self.status_label.setText("发现新版本 v%s（当前 v%s）" % (tag, APP_VERSION))
            self.release_button.setVisible(True)
        else:
            self.status_label.setText("已是最新版本（v%s）" % APP_VERSION)

    def closeEvent(self, event):
        if self.checker is not None and self.checker.isRunning():
            self.checker.wait(2000)
        super().closeEvent(event)


class PackageFilesDialog(QDialog):
    def __init__(self, name, files, parent=None):
        super().__init__(parent)
        self.setWindowTitle("%s — 包内文件（%d）" % (name, len(files)))
        self.resize(px(760), px(560))
        layout = QVBoxLayout(self)
        view = QPlainTextEdit(self)
        view.setReadOnly(True)
        view.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFont("monospace")
        font.setPointSizeF(9.0 * UI_SCALE)
        view.setFont(font)
        view.setPlainText("\n".join(files))
        layout.addWidget(view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class LeftoverDialog(QDialog):
    """卸载后的残留扫描（对应 Geek/HiBit 的 “强制卸载 + 清残留”）。"""

    def __init__(self, leftovers, parent=None):
        super().__init__(parent)
        self.setWindowTitle("残留文件")
        self.resize(px(820), px(480))
        self.deleted_any = False

        layout = QVBoxLayout(self)
        tip = QLabel(
            "这些文件不属于任何已安装的包，通常是刚卸载的软件留下的配置/缓存。\n"
            "勾选后删除；系统目录（/etc、/opt、/usr/…）需要再次授权。", self
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["路径", "大小", "位置"])
        self.tree.setRootIsDecorated(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setColumnWidth(1, 100)
        self.tree.setColumnWidth(2, 70)
        layout.addWidget(self.tree, 1)

        for path, size, scope in leftovers:
            self._add_item(path, size, scope)
        if not leftovers:
            item = QTreeWidgetItem(self.tree)
            item.setText(0, "没有发现残留文件。")
            item.setFlags(Qt.ItemIsEnabled)

        row = QHBoxLayout()
        btn_all = QPushButton("全选", self)
        btn_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        btn_none = QPushButton("全不选", self)
        btn_none.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        row.addWidget(btn_all)
        row.addWidget(btn_none)
        row.addStretch(1)
        self.btn_delete = QPushButton("删除选中", self)
        self.btn_delete.setEnabled(bool(leftovers))
        self.btn_delete.clicked.connect(self._delete)
        row.addWidget(self.btn_delete)
        btn_close = QPushButton("关闭", self)
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        layout.addLayout(row)

    def _add_item(self, path, size, scope):
        item = QTreeWidgetItem(self.tree)
        item.setText(0, path)
        item.setText(1, human_size(size))
        item.setText(2, "系统" if scope == "system" else "用户")
        item.setData(0, Qt.UserRole, (path, scope))
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Checked)
        if scope == "system":
            item.setForeground(2, QColor("#c0392b"))

    def _set_all(self, state):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.data(0, Qt.UserRole):
                item.setCheckState(0, state)

    def _delete(self):
        keep, user_paths, system_paths = [], [], []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.UserRole)
            if not data:
                continue
            path, scope = data
            if item.checkState(0) != Qt.Checked:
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
            QMessageBox.warning(self, "部分文件未删除", "\n".join(errors[:10]))

        if system_paths:
            command = elevation().command([RM, "-rf", "--"] + system_paths)
            if command is None:
                QMessageBox.warning(
                    self, "无法删除系统残留",
                    "没有可用的提权方式，请手动执行。\n\nsudo rm -rf -- %s"
                    % " ".join(shlex.quote(p) for p in system_paths))
            else:
                dialog = CommandDialog(command, "删除系统残留", self)
                dialog.exec_()
                if dialog.exit_code != 0:
                    if find_terminal() and QMessageBox.question(
                            self, "系统残留未删干净",
                            "授权失败或删除出错。要在这个桌面的终端里手动执行吗？",
                            QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
                        open_in_terminal([RM, "-rf", "--"] + system_paths)
                    else:
                        QMessageBox.information(self, "系统残留未删干净", "见上一个窗口的输出。")

        self.deleted_any = True
        self.tree.clear()
        for path, size, scope in keep:
            self._add_item(path, size, scope)
        if self.tree.topLevelItemCount() == 0:
            self.btn_delete.setEnabled(False)
            self.accept()


# --------------------------------------------------------------------------- 主窗口

class Uninstaller(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PA-uninstaller")
        self.settings = QSettings("PA-uninstaller", "ui")
        available = QApplication.primaryScreen().availableGeometry()
        # 默认窗口别铺满屏幕：1080p 上约 1114×713（约屏幕的 58% × 66%）
        self.resize(min(px(1000), int(available.width() * 0.58)),
                    min(px(650), int(available.height() * 0.66)))
        self.setMinimumSize(min(px(620), int(available.width() * 0.8)),
                            min(px(400), int(available.height() * 0.7)))
        self.packages = {}
        self.desktop_packages = set()
        self._visible_checked = 0
        self.icon_names = {}
        self.icon_cache = {}
        self.db_index = {}
        self._generic = None
        self.loader = None
        self.warmup = None

        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(px(10), px(10), px(10), px(10))
        root.setSpacing(px(8))

        # ---- 顶部工具条
        bar = QHBoxLayout()
        bar.setSpacing(px(8))
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("搜索包名或描述（Ctrl+F）")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(px(32))
        self.search.textChanged.connect(self.apply_filter)
        bar.addWidget(self.search, 1)

        self.mode = QComboBox(self)
        self.mode.addItems(["桌面应用", "全部包", "仅显式安装", "仅依赖"])
        self.mode.setCurrentIndex(MODE_DESKTOP)
        self.mode.setFixedHeight(px(32))
        self.mode.setMinimumWidth(px(170))
        self.mode.currentIndexChanged.connect(self.apply_filter)
        bar.addWidget(self.mode)

        self.btn_refresh = QPushButton(QIcon.fromTheme("view-refresh"), "刷新", self)
        self.btn_refresh.setFixedHeight(px(32))
        self.btn_refresh.setMinimumWidth(px(76))
        self.btn_refresh.clicked.connect(self.reload)
        bar.addWidget(self.btn_refresh)

        self.btn_about = QPushButton(QIcon.fromTheme("help-about"), "关于", self)
        self.btn_about.setFixedHeight(px(32))
        self.btn_about.setMinimumWidth(px(76))
        self.btn_about.clicked.connect(self.show_about)
        bar.addWidget(self.btn_about)
        root.addLayout(bar)

        # ---- 列表 + 详情
        self.splitter = QSplitter(Qt.Vertical, self)
        splitter = self.splitter
        root.addWidget(splitter, 1)

        self.model = PackageModel(self)
        self.model.icon_provider = self.icon_for
        self.model.dataChanged.connect(self.on_data_changed)
        self.proxy = PackageFilterProxy(self)
        self.proxy.setSourceModel(self.model)

        self.table = QTableView(self)
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COL_NAME, Qt.AscendingOrder)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(px(32))
        self.table.setIconSize(QSize(px(22), px(22)))
        self.table.setShowGrid(False)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_context_menu)
        self.table.doubleClicked.connect(self.toggle_index_check)
        self.table.selectionModel().currentChanged.connect(self.show_details)
        header = self.table.horizontalHeader()
        header.setFixedHeight(px(34))
        header.sectionHandleDoubleClicked.connect(self.autofit_column)
        header_font = header.font()
        header_font.setBold(True)
        header.setFont(header_font)
        for column in range(5):
            header.setSectionResizeMode(column, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_DESC, QHeaderView.Stretch)
        self.table.setColumnWidth(COL_NAME, px(220))
        self.table.setColumnWidth(COL_VERSION, px(150))
        self.table.setColumnWidth(COL_SIZE, px(104))
        self.table.setColumnWidth(COL_DATE, px(108))
        self.table.setColumnWidth(COL_KIND, px(54))
        splitter.addWidget(self.table)

        self.details = QTextBrowser(self)
        self.details.setOpenExternalLinks(True)
        self.details.setMinimumHeight(120)
        self.details.setStyleSheet(
            "QTextBrowser { padding: %dpx %dpx; }" % (px(6), px(10)))
        splitter.addWidget(self.details)
        splitter.setSizes([px(430), px(190)])

        # ---- 底部操作区
        options = QHBoxLayout()
        self.cb_rs = QCheckBox("删依赖 (-Rs)", self)
        self.cb_rs.setChecked(True)
        self.cb_rs.setToolTip("pacman 会顺带删除只被这些包依赖的包")
        self.cb_n = QCheckBox("删配置 (-n)", self)
        self.cb_n.setToolTip("默认会留 .pacsave 备份；勾选后直接删除配置文件")
        self.cb_rc = QCheckBox("级联 (-Rc)", self)
        self.cb_rc.setToolTip("连带删除依赖这些包的其他包，危险")
        for box in (self.cb_rs, self.cb_n, self.cb_rc):
            options.addWidget(box)
        options.addStretch(1)

        self.btn_check_all = QPushButton("全选", self)
        self.btn_check_all.setToolTip("勾选当前筛选出来的所有包")
        self.btn_check_all.clicked.connect(lambda: self.set_all_checked(True))
        options.addWidget(self.btn_check_all)
        self.btn_clear = QPushButton("清空", self)
        self.btn_clear.setToolTip("清空所有勾选（含当前筛选之外的）")
        self.btn_clear.clicked.connect(lambda: self.set_all_checked(False, only_visible=False))
        options.addWidget(self.btn_clear)

        self.btn_orphans = QPushButton(QIcon.fromTheme("edit-clear"), "孤儿包", self)
        self.btn_orphans.setToolTip("删除没有任何包依赖、也不是你自己显式安装的残留包")
        self.btn_orphans.clicked.connect(self.clean_orphans)
        options.addWidget(self.btn_orphans)

        self.btn_remove = QPushButton(QIcon.fromTheme("edit-delete"), "卸载选中", self)
        self.btn_remove.setEnabled(False)
        self.btn_remove.setStyleSheet(
            "QPushButton { background-color: #c0392b; color: white; font-weight: bold;"
            " padding: 5px 14px; border-radius: 4px; }"
            "QPushButton:disabled { background-color: #9a9a9a; color: #eee; }"
        )
        self.btn_remove.clicked.connect(self.remove_selected)
        options.addWidget(self.btn_remove)
        root.addLayout(options)

        self.option_hint = QLabel(
            "-Rs 顺带删除不再被需要的依赖　·　-n 直接删除配置文件，不留 .pacsave 备份　·　"
            "-Rc 连带删除依赖这些包的其他包（危险）", self)
        self.option_hint.setWordWrap(True)
        self.option_hint.setContentsMargins(0, px(2), 0, 0)
        self.option_hint.setStyleSheet("color: #777; font-size: %.1fpt;" % (8.5 * UI_SCALE))
        root.addWidget(self.option_hint)

        for button in (self.btn_check_all, self.btn_clear, self.btn_orphans, self.btn_remove):
            button.setFixedHeight(px(32))
        for box in (self.cb_rs, self.cb_n, self.cb_rc):
            box.setMinimumHeight(px(26))
        self.setStyleSheet(
            "QCheckBox::indicator { width: %dpx; height: %dpx; }" % (px(16), px(16)))

        self.status = QLabel("正在读取软件包列表…", self)
        self.status.setMinimumHeight(px(22))
        root.addWidget(self.status)

        QShortcut(QKeySequence("Ctrl+F"), self, self.search.setFocus)
        QShortcut(QKeySequence("Ctrl+R"), self, self.reload)
        QShortcut(QKeySequence("Ctrl+Return"), self, self.remove_selected)

        self.show_placeholder()
        self.restore_layout()
        # 关键：先把空窗口画出来，再开始读数据
        QTimer.singleShot(0, self.reload)

    # ------------------------------------------------------------------ 数据加载

    def reload(self):
        if self.loader is not None and self.loader.isRunning():
            return
        self.status.setText("正在读取软件包列表…")
        self.btn_remove.setEnabled(False)
        self.loader = PackageLoader(self)
        self.loader.loaded.connect(self.on_loaded)
        self.loader.start()

    def on_loaded(self, payload, error):
        if error or not payload:
            self.status.setText("读取失败")
            QMessageBox.critical(self, "读取失败", "无法读取已安装的软件包：\n%s" % (error or "未知错误"))
            return
        packages = payload["packages"]
        self.icon_names = payload.get("icons", {})
        self.icon_cache.clear()
        self.packages = {p["name"]: p for p in packages}
        self.desktop_packages = payload.get("desktop", set())
        self.db_index = local_db_index()
        self.proxy.set_desktop(self.desktop_packages)
        self.model.set_packages(packages)
        header = self.table.horizontalHeader()
        self.model.sort_rows(header.sortIndicatorSection(), header.sortIndicatorOrder())
        self.apply_filter()
        self.fit_name_column()
        self.start_icon_warmup()

    # ------------------------------------------------------------------ 图标

    def icon_for(self, name):
        cached = self.icon_cache.get(name)
        if cached is not None:
            return cached
        spec = self.icon_names.get(name)
        icon = resolve_icon(spec, "package-x-generic") if spec else self.generic_icon()
        if icon.isNull():
            icon = self.generic_icon()
        self.icon_cache[name] = icon
        return icon

    def generic_icon(self):
        """通用包图标：把 Breeze 的 SVG 转成 32px PNG，矢量渲染更清晰。"""
        if self._generic is None:
            icon = QIcon()
            for name in ("package-x-generic", "package"):
                svg = _search_icon(name, ".svg", SVG_SIZE_DIRS)
                path = _rasterize(svg) if svg else icon_file(name)
                if path:
                    icon = QIcon(path)
                    break
            self._generic = icon
        return self._generic

    def start_icon_warmup(self):
        """把只在 SVG 里存在的图标先在后台转成 PNG，转完刷新一次。"""
        specs = {spec for spec in self.icon_names.values() if spec}
        if not specs:
            return
        if self.warmup is not None and self.warmup.isRunning():
            self.warmup.wait(2000)      # 上一轮还没跑完，先等它，避免信号重复连接
        self.warmup = IconWarmup(specs, self)
        self.warmup.finished_warmup.connect(self.repaint_icons)
        self.warmup.start()

    def repaint_icons(self):
        self.icon_cache.clear()
        if self.model.rowCount():
            self.model.dataChanged.emit(self.model.index(0, COL_NAME),
                                        self.model.index(self.model.rowCount() - 1, COL_NAME),
                                        [Qt.DecorationRole])

    # ------------------------------------------------------------------ 过滤 / 选择

    def apply_filter(self, *_):
        keywords = self.search.text().lower().split()
        mode = self.mode.currentIndex()
        self.proxy.set_filters(keywords, mode)
        self.recount_visible_checked()
        self.refresh_status()
        # 换筛选类别时按新内容贴一次列宽；打字时不跟着抖
        if mode != getattr(self, "_fitted_mode", None):
            self._fitted_mode = mode
            self.fit_name_column()

    def recount_visible_checked(self):
        """过滤条件变了才数一次；勾选时靠增量维护，避免每次点击 O(n)。"""
        checked = self.model.checked
        rows = self.model.rows
        total = 0
        for row in range(self.proxy.rowCount()):
            if rows[self.proxy.mapToSource(self.proxy.index(row, COL_NAME)).row()]["name"] in checked:
                total += 1
        self._visible_checked = total

    def refresh_status(self):
        checked = self.model.checked
        total_size = 0
        for name in checked:
            pkg = self.packages.get(name)
            if pkg is not None:
                total_size += pkg["size"]
        visible = self.proxy.rowCount()
        hidden_checked = len(checked) - self._visible_checked
        extra = "，其中 %d 个在当前筛选之外" % hidden_checked if hidden_checked else ""
        if self.packages:
            self.status.setText(
                "共 %d 个包（桌面应用 %d 个）· 当前显示 %d 个 · 已选 %d 个%s（合计 %s）"
                % (len(self.packages), len(self.desktop_packages), visible, len(checked),
                   extra, human_size(total_size)))
        self.btn_remove.setText("卸载选中（%d）" % len(checked) if checked else "卸载选中")
        self.btn_remove.setEnabled(bool(checked))

    def checked_names(self):
        return sorted(self.model.checked)

    def selected_names(self):
        checked = self.checked_names()
        if checked:
            return checked
        names = set()
        for index in self.table.selectionModel().selectedRows():
            source = self.proxy.mapToSource(index)
            names.add(self.model.name_at(source.row()))
        return sorted(names)

    def set_all_checked(self, checked, only_visible=True):
        if only_visible:
            names = [self.model.rows[self.proxy.mapToSource(self.proxy.index(row, COL_NAME)).row()]["name"]
                     for row in range(self.proxy.rowCount())]
        else:
            names = [pkg["name"] for pkg in self.model.rows]
        if checked:
            self.model.checked.update(names)
        else:
            self.model.checked.difference_update(names)
        if self.model.rowCount():
            self.model.dataChanged.emit(self.model.index(0, COL_NAME),
                                        self.model.index(self.model.rowCount() - 1, COL_NAME),
                                        [Qt.CheckStateRole])
        self.recount_visible_checked()
        self.refresh_status()

    def on_data_changed(self, top_left, bottom_right, roles=None):
        if roles and Qt.CheckStateRole in roles:
            if top_left.row() == bottom_right.row() and top_left.column() == bottom_right.column():
                # 单行勾选：判断它是否在当前筛选内，直接 ±1
                name = self.model.name_at(top_left.row())
                mapped = self.proxy.mapFromSource(self.model.index(top_left.row(), COL_NAME))
                if mapped.isValid():
                    self._visible_checked += 1 if name in self.model.checked else -1
                    if self._visible_checked < 0:
                        self._visible_checked = 0
            else:
                self.recount_visible_checked()
            self.refresh_status()

    def toggle_index_check(self, index):
        source = self.proxy.mapToSource(index)
        self.model.toggle_row(source.row())

    # ------------------------------------------------------------------ 详情

    def show_details(self, current, _previous):
        if not current.isValid():
            self.show_placeholder()
            return
        pkg = self.model.rows[self.proxy.mapToSource(current).row()]

        esc = html.escape
        dependents = ", ".join(pkg["required_by"])
        parts = [
            "<b style='font-size:14px'>%s</b> <span style='color:#888'>%s</span>"
            % (esc(pkg["name"]), esc(pkg["version"])),
            "<div style='margin:2px 0 6px 0'>%s</div>" % (esc(pkg["desc"]) or "（无描述）"),
            "<div style='color:#888'>%s · %s · %s · %s</div>"
            % (esc(pkg["repo"]), human_size(pkg["size"]),
               "显式安装" if pkg["explicit"] else "作为依赖安装", esc(pkg["install_date"])),
            "<div style='margin-top:8px'>依赖它：<span style='color:%s'>%s</span></div>"
            % ("#c0392b" if dependents else "#1a7f37",
               esc(dependents) if dependents else "无（没有其他包依赖它）"),
            "<div style='color:#888'>依赖：%s</div>" % esc(", ".join(pkg["depends"])[:320] or "无"),
        ]
        if pkg["optional_for"]:
            parts.append("<div style='color:#888'>可选依赖它：%s</div>"
                         % esc(", ".join(pkg["optional_for"])[:240]))
        if pkg["provides"]:
            parts.append("<div style='color:#888'>提供：%s</div>" % esc(", ".join(pkg["provides"])[:240]))
        self.details.setHtml("".join(parts))

    def show_placeholder(self):
        self.details.setHtml("<div style='color:#888'>点一行查看详情；双击整行勾选。</div>")

    def show_about(self):
        AboutDialog(self).exec_()

    # ------------------------------------------------------------------ 列宽

    def _column_text(self, pkg, column):
        return {
            COL_NAME: pkg["name"], COL_VERSION: pkg["version"], COL_SIZE: pkg["size_text"],
            COL_DATE: pkg["date_short"], COL_KIND: pkg["kind_text"], COL_DESC: pkg["desc"],
        }.get(column, "")

    COLUMN_CAPS = {
        COL_NAME: (120, 360),
        COL_VERSION: (90, 180),
        COL_SIZE: (90, 130),
        COL_DATE: (90, 140),
        COL_KIND: (50, 90),
    }

    def autofit_column(self, column):
        """按当前筛选出来的内容贴合列宽（双击表头分隔线也会调这里）。"""
        if column == COL_DESC or self.model.rowCount() == 0:
            return
        low, high = self.COLUMN_CAPS.get(column, (60, 420))
        metrics = QFontMetrics(self.table.font())
        widest = metrics.horizontalAdvance(str(self.model.headerData(column, Qt.Horizontal) or ""))
        for row in range(self.proxy.rowCount()):
            pkg = self.model.rows[self.proxy.mapToSource(self.proxy.index(row, COL_NAME)).row()]
            width = metrics.horizontalAdvance(self._column_text(pkg, column))
            if width > widest:
                widest = width
        extra = self.table.iconSize().width() + px(26) if column == COL_NAME else px(18)
        self.table.setColumnWidth(column, max(px(low), min(px(high), widest + extra)))

    def fit_name_column(self):
        self.autofit_column(COL_NAME)

    # ------------------------------------------------------------------ 布局

    LAYOUT_VERSION = 2

    def restore_layout(self):
        try:
            stored_version = int(self.settings.value("ui_version", 0) or 0)
        except (TypeError, ValueError):
            stored_version = 0
        geometry = self.settings.value("geometry") if stored_version >= self.LAYOUT_VERSION else None
        if geometry is not None:
            self.restoreGeometry(geometry)
            available = QApplication.primaryScreen().availableGeometry()
            if self.width() > available.width() or self.height() > available.height():
                self.resize(min(self.width(), int(available.width() * 0.92)),
                            min(self.height(), int(available.height() * 0.9)))
        self.apply_responsive(self.width())
        sizes = self.settings.value("splitter")
        if isinstance(sizes, list) and len(sizes) == 2:
            try:
                self.splitter.setSizes([int(sizes[0]), int(sizes[1])])
            except (TypeError, ValueError):
                pass
        widths = self.settings.value("columns")
        if isinstance(widths, list) and len(widths) == len(HEADERS):
            for column, width in enumerate(widths):
                try:
                    self.table.setColumnWidth(column, int(width))
                except (TypeError, ValueError):
                    pass

    def save_layout(self):
        self.settings.setValue("ui_version", self.LAYOUT_VERSION)
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("splitter", self.splitter.sizes())
        self.settings.setValue("columns", [self.table.columnWidth(c) for c in range(len(HEADERS))])

    def apply_responsive(self, width):
        """窄窗口下先隐藏次要列，保证包名/描述不被挤没。"""
        self.table.setColumnHidden(COL_DATE, width < px(920))
        self.table.setColumnHidden(COL_KIND, width < px(780))
        self.table.setColumnHidden(COL_VERSION, width < px(680))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply_responsive(self.width())

    def shutdown(self):
        """线程还在跑就退出会触发 QThread 析构崩溃，这里先等它们结束。"""
        for thread in (self.loader, self.warmup):
            if thread is not None and thread.isRunning():
                thread.wait(3000)

    def closeEvent(self, event):
        self.save_layout()
        self.shutdown()
        super().closeEvent(event)

    # ------------------------------------------------------------------ 右键菜单

    def show_context_menu(self, pos):
        names = self.selected_names()
        menu = QMenu(self)
        if names:
            label = names[0] if len(names) == 1 else "选中项"
            menu.addAction("卸载 %s（%d 个）" % (label, len(names)), self.remove_selected)
            action = menu.addAction("强制卸载（跳过依赖检查 -dd）…", self.force_remove)
            action.setIcon(QIcon.fromTheme("dialog-warning"))
        if len(names) == 1:
            menu.addSeparator()
            menu.addAction(QIcon.fromTheme("folder-open"), "打开安装目录", self.open_install_dir)
            menu.addAction(QIcon.fromTheme("view-list-details"), "查看包内文件…", self.show_package_files)
            menu.addAction(QIcon.fromTheme("edit-copy"), "复制包名", self.copy_package_name)
            menu.addAction(QIcon.fromTheme("web-browser"), "在浏览器打开软件包页面", self.open_package_page)
        menu.addSeparator()
        menu.addAction(QIcon.fromTheme("document-save-as"), "导出列表为 CSV…", self.export_csv)
        menu.addAction(QIcon.fromTheme("edit-clear"), "清理孤儿包…", self.clean_orphans)
        menu.addAction(QIcon.fromTheme("view-refresh"), "刷新", self.reload)
        menu.exec_(self.table.viewport().mapToGlobal(pos))

    def _current_package(self):
        current = self.table.currentIndex()
        if not current.isValid():
            return None
        return self.model.rows[self.proxy.mapToSource(current).row()]

    def open_install_dir(self):
        pkg = self._current_package()
        if not pkg:
            return
        files = [f for f in package_files(pkg["name"], self.db_index) if not f.endswith("/")]
        target = None
        for pattern in ("/usr/bin/", "/usr/lib/%s/" % pkg["name"], "/usr/share/%s/" % pkg["name"], "/opt/"):
            for path in files:
                if path.startswith(pattern):
                    target = path if os.path.isdir(path) else os.path.dirname(path)
                    break
            if target and os.path.isdir(target):
                break
        if not target or not os.path.isdir(target):
            target = "/usr"
        QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    def show_package_files(self):
        pkg = self._current_package()
        if not pkg:
            return
        PackageFilesDialog(pkg["name"], package_files(pkg["name"], self.db_index), self).exec_()

    def copy_package_name(self):
        pkg = self._current_package()
        if pkg:
            QApplication.clipboard().setText(pkg["name"])

    def open_package_page(self):
        pkg = self._current_package()
        if pkg:
            QDesktopServices.openUrl(QUrl("https://archlinux.org/packages/?q=" + pkg["name"]))

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出已安装包列表",
            os.path.expanduser("~/pacman-packages.csv"), "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.writer(fh)
                writer.writerow(["包名", "版本", "大小(MB)", "安装日期", "类型", "仓库", "描述"])
                for pkg in sorted(self.packages.values(), key=lambda p: p["name"]):
                    writer.writerow([pkg["name"], pkg["version"], "%.1f" % (pkg["size"] / 1048576),
                                     pkg["install_date"],
                                     "显式" if pkg["explicit"] else "依赖",
                                     pkg["repo"], pkg["desc"]])
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        QMessageBox.information(self, "已导出", "已写入 %s" % path)

    # ------------------------------------------------------------------ 卸载

    def current_flags(self):
        flags = "R"
        if self.cb_rs.isChecked():
            flags += "s"
        if self.cb_n.isChecked():
            flags += "n"
        if self.cb_rc.isChecked():
            flags += "c"
        return flags

    def confirm(self, names, flags, force=False):
        dependents = {n: self.packages[n]["required_by"] for n in names
                      if n in self.packages and self.packages[n]["required_by"]}
        dangerous = [n for n in names if n in CORE_PKGS]

        message = QMessageBox(self)
        message.setWindowTitle("确认卸载")
        message.setIcon(QMessageBox.Critical if (dangerous or force) else QMessageBox.Warning)
        message.setText("确定要卸载选中的 %d 个包？删除后无法撤销。" % len(names))
        info = ["命令：%s -%s --noconfirm %s"
                % (PACMAN, flags, " ".join(names[:6]) + (" …" if len(names) > 6 else ""))]
        if force:
            info.append("⚠ 强制卸载（-dd）会忽略依赖关系，可能直接搞坏系统。")
        if dangerous:
            info.append("⚠ 包含核心包：%s —— 删掉后系统可能无法使用。" % " ".join(dangerous))
        if dependents:
            info.append("⚠ 以下包被别的软件依赖，pacman 会拒绝删除（除非强制卸载）：")
            for name, users in list(dependents.items())[:6]:
                info.append("   %s ← %s" % (name, ", ".join(users)))
        if self.cb_n.isChecked():
            info.append("注意：已勾选 -n，配置文件会被直接删除且不留 .pacsave。")
        message.setInformativeText("\n".join(info))
        message.setDetailedText("\n".join(names))
        message.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        message.setDefaultButton(QMessageBox.Cancel)
        message.button(QMessageBox.Yes).setText("强制卸载" if force else "卸载")
        message.button(QMessageBox.Cancel).setText("取消")
        return message.exec_() == QMessageBox.Yes

    def remove_selected(self):
        names = self.checked_names() or self.selected_names()
        if not names:
            QMessageBox.information(self, "没有选中", "先勾选要卸载的包。")
            return
        flags = self.current_flags()
        if not self.confirm(names, flags):
            return
        self._do_remove(names, flags, leftover_scan=True)

    def force_remove(self):
        names = self.checked_names() or self.selected_names()
        if not names:
            return
        if not self.confirm(names, "Rdd", force=True):
            return
        self._do_remove(names, "Rdd", leftover_scan=True)

    def run_root(self, args, title="正在执行…"):
        """用当前可用的提权后端跑命令；后端缺失/授权失败时给出终端兜底。

        返回 (ok, output)。ok 为 None 表示用户改用了手动方式。
        """
        target = [PACMAN] + list(args)
        command = elevation().command(target)
        if command is None:
            self.manual_fallback(target, "没有可用的提权方式（pkexec / run0 / 免密 sudo）。")
            return None, ""
        dialog = CommandDialog(command, title, self)
        dialog.exec_()
        if dialog.exit_code == 0:
            return True, dialog.output
        lowered = dialog.output.lower()
        if dialog.exit_code in (126, 127) or "authentication agent" in lowered or "not authorized" in lowered:
            self.manual_fallback(target, "提权失败（缺少 polkit 认证代理，或授权被拒绝）。")
            return None, dialog.output
        return False, dialog.output

    def manual_fallback(self, args, reason):
        """没有图形授权时：给命令 + 复制 + 在当前桌面终端里跑。"""
        command = "sudo " + " ".join(shlex.quote(arg) for arg in args)
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Warning)
        message.setWindowTitle("需要手动执行")
        message.setText(reason)
        message.setInformativeText("命令：\n\n%s" % command)
        copy_button = message.addButton("复制命令", QMessageBox.ActionRole)
        terminal_button = None
        if find_terminal():
            terminal_button = message.addButton("在终端中运行", QMessageBox.ActionRole)
        message.addButton("关闭", QMessageBox.RejectRole)
        message.exec_()
        clicked = message.clickedButton()
        if clicked is copy_button:
            QApplication.clipboard().setText(command)
        elif terminal_button is not None and clicked is terminal_button:
            open_in_terminal(args)

    def _do_remove(self, names, flags, leftover_scan=False):
        args = ["-" + flags, "--noconfirm"] + names
        ok, output = self.run_root(args)
        if ok is None:
            self.reload()
            return False
        if ok:
            self.reload()
        else:
            self.status.setText("上次卸载失败，列表未变")
        if ok and leftover_scan:
            pacsave = sorted({p for p in re.findall(r"(/[^\s\"']+\.pacsave)\b", output)})
            self.offer_leftover_scan(names, pacsave)
        return bool(ok)

    def clean_orphans(self):
        try:
            result = subprocess.run([PACMAN, "-Qtdq"], capture_output=True, text=True, env=LC_ENV)
        except OSError as exc:
            QMessageBox.critical(self, "无法执行", str(exc))
            return
        orphans = result.stdout.split()
        if not orphans:
            QMessageBox.information(self, "孤儿包", "没有孤儿包。")
            return
        flags = self.current_flags()
        if not self.confirm(orphans, flags):
            return
        self._do_remove(orphans, flags, leftover_scan=True)

    # ------------------------------------------------------------------ 残留扫描

    def offer_leftover_scan(self, names, pacsave):
        extra = "（已发现 %d 个 .pacsave 备份）" % len(pacsave) if pacsave else ""
        answer = QMessageBox.question(
            self, "扫描残留",
            "卸载完成（%d 个包）。是否扫描残留的配置/缓存文件？%s" % (len(names), extra),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            return
        LeftoverDialog(self.scan_leftovers(names, pacsave), self).exec_()
        self.reload()

    def scan_leftovers(self, names, pacsave=()):
        home = os.path.expanduser("~")
        found = []
        seen = set()

        def consider(path, scope):
            if path in seen or not os.path.exists(path):
                return
            seen.add(path)
            if package_owner(path):
                return  # 别的包还在用这个路径，绝对不动
            found.append((path, path_size(path), scope))

        for path in pacsave:
            consider(path, "system" if path.startswith(("/etc", "/usr", "/var", "/opt")) else "user")

        for name in names:
            if name in self.packages:      # 没删成功，别动它的东西
                continue
            for pattern in HOME_LEFTOVERS:
                consider(os.path.join(home, pattern.format(n=name)), "user")
            for pattern in SYSTEM_LEFTOVERS:
                consider(pattern.format(n=name), "system")
        found.sort(key=lambda item: (item[2], item[0]))
        return found


# --------------------------------------------------------------------------- 入口

def main():
    if "--check" in sys.argv:
        packages = load_packages()
        icons = scan_package_icons()
        print("packages=%d size=%s icons=%d db=%d"
              % (len(packages), human_size(sum(p["size"] for p in packages)),
                 len(icons), len(local_db_index())))
        return 0

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    global UI_SCALE
    UI_SCALE = ui_scale_for_screen()
    base_font = app.font()
    base_font.setPointSizeF(10.0 * UI_SCALE)
    app.setFont(base_font)
    if not shutil.which("pacman"):
        QMessageBox.critical(
            None, "找不到 pacman",
            "这个工具只适用于 Arch 系发行版（CachyOS / Arch / Manjaro / EndeavourOS）。\n"
            "当前 PATH 里没有 pacman。")
        return 3
    app.setApplicationName("PA-uninstaller")
    app.setApplicationDisplayName("PA-uninstaller")
    app.setDesktopFileName("pa-uninstaller")
    app.setWindowIcon(resolve_icon("edit-delete"))
    window = Uninstaller()
    window.show()
    app.aboutToQuit.connect(window.shutdown)
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
