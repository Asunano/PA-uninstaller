"""工具栏图标：一段 SVG 模板 + 当前前景色，光栅化成 PNG（两个前端共用）。

颜色由调用方按主题前景色传入，避免出现“白底白图标”。
刷新图标取自 Tabler Icons（MIT）。
"""

import hashlib
import os
import shutil
import subprocess

from .paths import ICON_CACHE_DIR

_SVG_HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
             'fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" '
             'stroke-linejoin="round">')

GLYPHS = {
    "refresh": (
        '<path stroke="none" d="M0 0h24v24H0z" fill="none" />'
        '<path d="M20 11a8.1 8.1 0 0 0 -15.5 -2m-.5 -4v4h4" />'
        '<path d="M4 13a8.1 8.1 0 0 0 15.5 2m.5 4v-4h-4" />'
    ),
    "info": (
        '<path stroke="none" d="M0 0h24v24H0z" fill="none" />'
        '<circle cx="12" cy="12" r="9" />'
        '<path d="M12 8v.01" /><path d="M12 11v5" />'
    ),
    "close": (
        '<path stroke="none" d="M0 0h24v24H0z" fill="none" />'
        '<path d="M6 6l12 12" /><path d="M18 6l-12 12" />'
    ),
}


def svg_markup(kind, color):
    hex_color = "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c * 255)))) for c in color)
    body = GLYPHS.get(kind)
    if body is None:
        return None
    return _SVG_HEAD.format(color=hex_color) + body + "</svg>"


def glyph_png(kind, size=16, color=(0.2, 0.2, 0.2)):
    """返回缓存好的 PNG 路径；光栅化失败返回 None。"""
    markup = svg_markup(kind, color)
    if not markup:
        return None
    digest = hashlib.md5((markup + str(size)).encode("utf-8")).hexdigest()[:12]
    out = os.path.join(ICON_CACHE_DIR, "glyph-%s-%s-%d.png" % (kind, digest, size))
    if os.path.exists(out):
        return out
    try:
        os.makedirs(ICON_CACHE_DIR, exist_ok=True)
        svg_path = os.path.join(ICON_CACHE_DIR, "glyph-%s-%s-%d.svg" % (kind, digest, size))
        with open(svg_path, "w", encoding="utf-8") as fh:
            fh.write(markup)
        for name, args in (
            ("rsvg-convert", ["-w", str(size), "-h", str(size), "-o", out, svg_path]),
            ("inkscape", ["--export-type=png", "--export-filename", out,
                          "-w", str(size), "-h", str(size), svg_path]),
            ("convert", ["-background", "none", "-resize", "%dx%d" % (size, size), svg_path, out]),
        ):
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
