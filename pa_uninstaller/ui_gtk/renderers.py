"""自绘单元格渲染器：勾选框用固定配色，不跟随主题的选中态前景色。

GTK3 的 `CellRendererToggle` 在选中行会继承白色前景，导致白底白勾，
所以这里用 cairo 直接画：未选中是白底灰框，选中是蓝底白勾，
选中行（蓝色背景）与普通行（白色背景）都能看清。
"""

import math

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GObject, Gtk  # noqa: E402

def px_extra():
    return 2


BORDER = (0.55, 0.55, 0.55)
BORDER_ON_SELECTED = (1.0, 1.0, 1.0)
FILL_OFF = (1.0, 1.0, 1.0)
FILL_ON = (0.18, 0.46, 0.84)
CHECK = (1.0, 1.0, 1.0)


class CheckRenderer(Gtk.CellRendererPixbuf):
    """可点击的勾选框：active 属性 + toggled 信号（path 为行路径）。"""

    __gsignals__ = {
        "toggled": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    active = GObject.Property(type=bool, default=False)
    activatable = GObject.Property(type=bool, default=True)

    def __init__(self, size=16):
        super().__init__()
        self.size = size
        self.xpad = 3
        # 不声明尺寸的话列宽为 0，cairo 画出来的勾选框会被裁掉
        self.set_fixed_size(size + self.xpad * 2 + px_extra(), size)

    def do_activate(self, event, widget, path, background_area, cell_area, flags):
        self.emit("toggled", path)
        return True

    def do_render(self, cr, widget, background_area, cell_area, flags):
        size = self.size
        x = cell_area.x + float(self.xpad)
        y = cell_area.y + (cell_area.height - size) / 2.0
        selected = bool(flags & Gtk.CellRendererState.SELECTED)

        radius = size * 0.22
        self._rounded_rect(cr, x, y, size, size, radius)
        if self.active:
            cr.set_source_rgb(*FILL_ON)
            cr.fill_preserve()
            cr.set_source_rgb(*(BORDER_ON_SELECTED if selected else FILL_ON))
        else:
            cr.set_source_rgb(*FILL_OFF)
            cr.fill_preserve()
            cr.set_source_rgb(*(BORDER_ON_SELECTED if selected else BORDER))
        cr.set_line_width(max(1.0, size / 16.0))
        cr.stroke()

        if self.active:
            cr.set_source_rgb(*CHECK)
            cr.set_line_width(max(1.6, size / 9.0))
            cr.set_line_cap(__import__("cairo").LINE_CAP_ROUND)
            cr.set_line_join(__import__("cairo").LINE_JOIN_ROUND)
            cr.move_to(x + size * 0.26, y + size * 0.52)
            cr.line_to(x + size * 0.44, y + size * 0.70)
            cr.line_to(x + size * 0.74, y + size * 0.32)
            cr.stroke()

    @staticmethod
    def _rounded_rect(cr, x, y, width, height, radius):
        cr.new_sub_path()
        cr.arc(x + width - radius, y + radius, radius, -math.pi / 2, 0)
        cr.arc(x + width - radius, y + height - radius, radius, 0, math.pi / 2)
        cr.arc(x + radius, y + height - radius, radius, math.pi / 2, math.pi)
        cr.arc(x + radius, y + radius, radius, math.pi, 3 * math.pi / 2)
        cr.close_path()
