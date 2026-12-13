"""图标解析（GTK 版）：IconTheme → PNG → SVG（必要时光栅化）→ 包内自带索引 → 通用图标。

与 Qt 版 `ui/icons.py` 的解析顺序一致，区别只是返回 GdkPixbuf 而不是 QIcon。
"""

import hashlib
import math
import os
import pkgutil
import shutil
import subprocess

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gtk  # noqa: E402

from ..core.glyphs import glyph_png
from ..core.paths import ICON_CACHE_DIR

ICON_CATEGORIES = ("apps", "actions", "categories", "devices", "places", "status",
                   "mimetypes", "emblems", "animations")

PNG_SIZE_DIRS = ("64x64", "48x48", "32x32", "256x256", "128x128", "96x96",
                 "24x24", "22x22", "16x16")

SVG_SIZE_DIRS = ("22", "24", "32", "48", "64", "128", "256", "scalable")


def app_icon(size=64):
    """应用自身图标：蓝底圆角 + 白色包裹 + 红色减号。

    主题里的 `edit-delete` 在浅色主题下经常是白色符号图标，放在白底对话框/标题栏上
    几乎看不见，所以窗口与「关于」页用这张自绘图，完全不依赖图标主题。
    """
    try:
        from gi.repository import GdkPixbuf
    except Exception:  # noqa: BLE001
        GdkPixbuf = None

    asset = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "assets", "app-icon.png")
    if GdkPixbuf is not None and os.path.exists(asset):
        try:
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(asset, size, size, True)
        except Exception:  # noqa: BLE001
            pass

    if GdkPixbuf is not None:
        try:
            data = pkgutil.get_data("pa_uninstaller", "assets/app-icon.png")
        except (OSError, ImportError):
            data = None
        if data:
            try:
                loader = GdkPixbuf.PixbufLoader()
                loader.write(data)
                loader.close()
                pb = loader.get_pixbuf()
                if pb is not None:
                    return pb.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)
            except Exception:  # noqa: BLE001
                pass

    try:
        import cairo
        from gi.repository import Gdk
    except Exception:  # noqa: BLE001 - 没有 cairo 就退回主题图标
        return None

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)

    radius = size * 0.22
    ctx.new_sub_path()
    ctx.arc(size - radius, radius, radius, -math.pi / 2, 0)
    ctx.arc(size - radius, size - radius, radius, 0, math.pi / 2)
    ctx.arc(radius, size - radius, radius, math.pi / 2, math.pi)
    ctx.arc(radius, radius, radius, math.pi, 3 * math.pi / 2)
    ctx.close_path()
    ctx.set_source_rgb(0.13, 0.45, 0.85)
    ctx.fill()

    # 白色垃圾桶 + ×（与 assets/app-icon.svg 同款）
    u = size / 24.0 * 0.82
    ox, oy = size * 0.5 - 12 * u, size * 0.5 - 12 * u
    ctx.set_source_rgb(1, 1, 1)
    ctx.set_line_width(max(1.0, 1.9 * u))
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)

    def p(x, y):
        return ox + x * u, oy + y * u

    ctx.move_to(*p(4, 7)); ctx.line_to(*p(20, 7)); ctx.stroke()
    ctx.move_to(*p(5, 7)); ctx.line_to(*p(6, 19))
    ctx.curve_to(*p(6, 21), *p(7, 22), *p(8, 22))
    ctx.line_to(*p(16, 22))
    ctx.curve_to(*p(17, 22), *p(18, 21), *p(18, 19))
    ctx.line_to(*p(19, 7))
    ctx.stroke()
    ctx.move_to(*p(9, 7)); ctx.line_to(*p(9, 4))
    ctx.curve_to(*p(9, 3), *p(10, 3), *p(10, 3))
    ctx.line_to(*p(14, 3))
    ctx.curve_to(*p(15, 3), *p(15, 3), *p(15, 4))
    ctx.line_to(*p(15, 7))
    ctx.stroke()
    ctx.move_to(*p(10, 12)); ctx.line_to(*p(14, 16))
    ctx.move_to(*p(14, 12)); ctx.line_to(*p(10, 16))
    ctx.stroke()

    return Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)


TABLER_REFRESH = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
    'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round" class="icon icon-tabler icons-tabler-outline icon-tabler-refresh">'
    '<path stroke="none" d="M0 0h24v24H0z" fill="none" />'
    '<path d="M20 11a8.1 8.1 0 0 0 -15.5 -2m-.5 -4v4h4" />'
    '<path d="M4 13a8.1 8.1 0 0 0 15.5 2m.5 4v-4h-4" /></svg>'
)


def svg_glyph(markup, size=16, suffix="glyph"):
    """把一段 SVG（{color} 占位会替换成当前前景色）光栅化并加载为 pixbuf。"""
    try:
        os.makedirs(ICON_CACHE_DIR, exist_ok=True)
        digest = hashlib.md5(markup.encode("utf-8")).hexdigest()[:10]
        svg_path = os.path.join(ICON_CACHE_DIR, "%s-%s.svg" % (digest, suffix))
        with open(svg_path, "w", encoding="utf-8") as fh:
            fh.write(markup)
        png = _rasterize(svg_path, size)
        if not png:
            return None
        return GdkPixbuf.Pixbuf.new_from_file_at_scale(png, size, size, True)
    except Exception:  # noqa: BLE001
        return None


def tabler_refresh(size=16, color=(0.2, 0.2, 0.2)):
    """工具栏刷新图标：与 Qt 版共用 core.glyphs 里的 Tabler 图形。"""
    path = glyph_png("refresh", size, color)
    if path:
        try:
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, size, size, True)
        except Exception:  # noqa: BLE001
            pass
    return glyph_icon("refresh", size, color)


def glyph_icon(kind, size=16, color=(0.2, 0.2, 0.2)):
    """工具栏/详情头用的小图标：按给定前景色现画，避免主题给出白色图标看不清。"""
    try:
        import cairo
        from gi.repository import Gdk
    except Exception:  # noqa: BLE001
        return None

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*color)
    ctx.set_line_width(max(1.2, size * 0.09))
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)

    c = size / 2
    if kind == "refresh":
        r = size * 0.32
        ctx.arc(c, c, r, -2.4, 1.6)
        ctx.stroke()
        # 箭头
        ax, ay = c + r * 0.05, c - r
        ctx.move_to(ax - size * 0.16, ay + size * 0.02)
        ctx.line_to(ax + size * 0.10, ay + size * 0.06)
        ctx.line_to(ax - size * 0.02, ay + size * 0.24)
        ctx.close_path()
        ctx.fill()
    elif kind == "info":
        r = size * 0.36
        ctx.arc(c, c, r, 0, 2 * 3.14159)
        ctx.stroke()
        ctx.arc(c, c - r * 0.45, size * 0.055, 0, 2 * 3.14159)
        ctx.fill()
        ctx.rectangle(c - size * 0.045, c - r * 0.05, size * 0.09, r * 0.75)
        ctx.fill()
    elif kind == "close":
        m = size * 0.28
        ctx.move_to(m, m)
        ctx.line_to(size - m, size - m)
        ctx.move_to(size - m, m)
        ctx.line_to(m, size - m)
        ctx.stroke()
    else:
        return None

    return Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)


def icon_roots():
    bases = [os.path.expanduser("~/.local/share"), "/usr/local/share", "/usr/share"]
    for extra in os.environ.get("XDG_DATA_DIRS", "").split(":"):
        if extra:
            bases.append(extra)
    themes = ("hicolor", "Adwaita", "breeze", "breeze-dark", "Papirus", "Papirus-Dark")
    roots = []
    for base in bases:
        for theme in themes:
            path = os.path.join(base, "icons", theme)
            if os.path.isdir(path) and path not in roots:
                roots.append(path)
    return tuple(roots)


def _svg_supported():
    try:
        return "svg" in [fmt.get_name() for fmt in GdkPixbuf.Pixbuf.get_formats()]
    except Exception:  # noqa: BLE001
        return False


def _rasterize(svg_path, size=32):
    """SVG -> 缓存的 PNG。优先 rsvg-convert，退化到 inkscape / ImageMagick（同 Qt 版）。"""
    if not svg_path:
        return None
    try:
        os.makedirs(ICON_CACHE_DIR, exist_ok=True)
        digest = hashlib.md5(svg_path.encode("utf-8")).hexdigest()[:10]
        out = os.path.join(ICON_CACHE_DIR, "%s-%s.png" % (digest, os.path.basename(svg_path)[:-4]))
        if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(svg_path):
            return out
        commands = (
            ("rsvg-convert", ["-w", str(size), "-h", str(size), "-o", out, svg_path]),
            ("inkscape", ["--export-type=png", "--export-filename", out,
                          "-w", str(size), "-h", str(size), svg_path]),
            ("convert", ["-background", "none", "-resize", "%dx%d" % (size, size), svg_path, out]),
        )
        for name, args in commands:
            tool = shutil.which(name)
            if not tool:
                continue
            try:
                result = subprocess.run([tool] + args, capture_output=True, timeout=15)
            except (OSError, subprocess.SubprocessError):
                continue
            if result.returncode == 0 and os.path.exists(out):
                return out
    except OSError:
        return None
    return None


class IconResolver:
    """包名 -> GdkPixbuf，带缓存；SVG 缺加载器时调外部工具光栅化。"""

    def __init__(self, size=22):
        self.size = size
        self.roots = icon_roots()
        self.svg = _svg_supported()
        self.theme = Gtk.IconTheme.get_default()
        self.index = {}
        self._cache = {}
        self.generic = self._load_named("package-x-generic") or self._blank()

    def _blank(self):
        for fmt in GdkPixbuf.Pixbuf.get_formats():
            if fmt.get_name() == "png":
                return GdkPixbuf.Pixbuf.new(fmt, True, 8, self.size, self.size)
        return GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 1, 1)

    def _load(self, path):
        if not path or not os.path.exists(path):
            return None
        if path.endswith(".svg") and not self.svg:
            path = _rasterize(path, max(32, self.size))
        try:
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, self.size, self.size, True)
        except Exception:  # noqa: BLE001 - 坏图标不该让列表崩
            return None

    def _load_named(self, name):
        if not name:
            return None
        try:
            return self.theme.load_icon(name, self.size, Gtk.IconLookupFlags.FORCE_SIZE)
        except Exception:  # noqa: BLE001
            return None

    def _search(self, name, ext, size_dirs):
        pixmap = os.path.join("/usr/share/pixmaps", name + ext)
        if os.path.exists(pixmap):
            return pixmap
        for root in self.roots:
            for category in ICON_CATEGORIES:
                for size in size_dirs:
                    for path in (os.path.join(root, size, category, name + ext),
                                 os.path.join(root, category, size, name + ext)):
                        if os.path.exists(path):
                            return path
        return None

    def path_for(self, spec):
        """只做文件系统查找（不碰 GTK），给后台线程/预热用。"""
        if not spec:
            return None
        if os.path.isabs(spec):
            return spec if os.path.exists(spec) else None
        path = self._search(spec, ".png", PNG_SIZE_DIRS)
        if path:
            return path
        path = self._search(spec, ".svg", SVG_SIZE_DIRS)
        if path:
            return path
        return self.index.get(spec)

    def set_index(self, index):
        """后端扫描出的「图标名 -> 文件路径」索引。"""
        self.index = index or {}
        self._cache.clear()

    def resolve(self, spec, fallback="package-x-generic"):
        if spec:
            if os.path.isabs(spec):
                pixbuf = self._load(spec)
                if pixbuf is not None:
                    return pixbuf
            else:
                pixbuf = self._load_named(spec)
                if pixbuf is not None:
                    return pixbuf
                pixbuf = self._load(self.path_for(spec))
                if pixbuf is not None:
                    return pixbuf
        if fallback and fallback != spec:
            return self.resolve(fallback, fallback)
        return self.generic

    def for_package(self, name, spec):
        key = (name, spec)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        pixbuf = self.resolve(spec) if spec else self.generic
        self._cache[key] = pixbuf
        return pixbuf

    def clear(self):
        self._cache.clear()

    def named(self, name):
        """工具栏/对话框用的主题图标，取不到就返回 None。"""
        return self._load_named(name)
