"""GTK 前端模块可导入性测试（捕获 Gdk/Gtk 版本冲突这类启动期错误）。"""

import unittest

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    HAVE_GTK = True
except (ImportError, ValueError):
    HAVE_GTK = False


@unittest.skipUnless(HAVE_GTK, "需要 GTK3 / python3-gi")
class GtkImportTests(unittest.TestCase):
    def test_window_module_imports(self):
        from pa_uninstaller.ui_gtk.window import Window

        self.assertTrue(issubclass(Window, object))

    def test_dialogs_module_imports(self):
        from pa_uninstaller.ui_gtk import dialogs

        self.assertTrue(dialogs.__name__)

    def test_icons_module_imports(self):
        from pa_uninstaller.ui_gtk import icons

        self.assertTrue(icons.__name__)


if __name__ == "__main__":
    unittest.main()
