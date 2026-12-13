"""图标解析：主题探测、PNG 优先、SVG 光栅化成 PNG 缓存。"""

import hashlib
import os
import pkgutil
import shutil
import subprocess

from PyQt5.QtGui import QIcon, QPixmap

from ..core.glyphs import glyph_png
from ..core.paths import ICON_CACHE_DIR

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


def set_icon_index(index):
    """由后端扫描/缓存得到的「图标文件名 -> 路径」索引，注入到这里供 icon_file 兜底。"""
    global _ICON_FILE_INDEX
    _ICON_FILE_INDEX = index or {}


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


def app_icon_path():
    """随包分发的应用图标（两个前端共用同一张 PNG）。"""
    return os.path.abspath(os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "app-icon.png"))


def glyph_icon(kind, size=16):
    """工具栏图标：按当前调色板前景色渲染，浅色/深色主题都清晰。"""
    from PyQt5.QtGui import QPalette
    from PyQt5.QtWidgets import QApplication

    color = QApplication.palette().color(QPalette.WindowText)
    path = glyph_png(kind, size, (color.redF(), color.greenF(), color.blueF()))
    if path and os.path.exists(path):
        return QIcon(path)
    return QIcon()


def app_icon():
    path = app_icon_path()
    if os.path.exists(path):
        return QIcon(path)
    # zipapp 里没有真实文件路径：直接从包内读 PNG 字节
    data = asset_bytes()
    if data:
        pixmap = QPixmap()
        if pixmap.loadFromData(data, "PNG"):
            return QIcon(pixmap)
    return resolve_icon("edit-delete")


def asset_bytes():
    try:
        return pkgutil.get_data("pa_uninstaller", "assets/app-icon.png")
    except (OSError, ImportError):
        return None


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
