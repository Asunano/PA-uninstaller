"""Qt 前端的冒烟测试：选中一行后详情要真的渲染出来。

这类测试能抓住「槽函数里抛异常导致 PyQt 直接 abort」的问题
（例如 1.6.3 里 `_render_details` 引用了已删除的 ANIM_MS）。
"""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtWidgets import QApplication

    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "需要 PyQt5")
class QtSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_window(self):
        from pa_uninstaller.backends.base import normalize_package
        from pa_uninstaller.ui.main_window import Uninstaller

        backend = _FakeBackend()
        window = Uninstaller(backend)
        window.show()          # 不显示的话子控件 isVisible() 恒为 False
        return window

    def _wait_rows(self, window, expected=2, timeout=5.0):
        deadline = time.monotonic() + timeout
        while window.model.rowCount() < expected and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        return window.model.rowCount()

    def test_selecting_row_renders_details(self):
        window = self._make_window()
        try:
            self.assertEqual(self._wait_rows(window), 2)
            window.table.setCurrentIndex(window.proxy.index(0, 0))
            for _ in range(10):
                self.app.processEvents()
                time.sleep(0.01)
            text = window.details.toPlainText()
            self.assertIn("alpha", text)
            self.assertTrue(window.details_panel.isVisible())
        finally:
            window.shutdown()
            window.close()


class _FakeBackend:
    """最小后端：两个包，避免测试依赖真实 pacman。"""

    id = "fake"
    display_name = "fake"
    program = "/bin/false"

    def __init__(self):
        from pa_uninstaller.backends.base import normalize_package

        self._packages = [
            normalize_package({"name": "alpha", "version": "1.0", "size": 1024,
                               "desc": "first", "explicit": True}),
            normalize_package({"name": "beta", "version": "2.0", "size": 2048,
                               "desc": "second", "explicit": False}),
        ]

    def detect(self):
        return True

    def version(self):
        return "fake 1"

    def fetch(self):
        return {"packages": self._packages, "icons": {"alpha": "x"},
                "desktop": {"alpha"}, "index": {}}

    def remove_options(self):
        from pa_uninstaller.backends.base import RemoveOption

        return [RemoveOption("deps", "删依赖 (-Rs)", "tip", "hint", True)]

    def remove_argv(self, names, options):
        return ["-Rs"] + list(names)

    def force_argv(self, names):
        return ["-Rdd"] + list(names)

    def orphan_names(self):
        return []

    def core_packages(self):
        return set()

    def package_files(self, name):
        return []

    def owner(self, path):
        return None

    def package_page(self, name):
        return ""

    def remove_note(self, options):
        return []

    def leftover_extra(self, output):
        return []


if __name__ == "__main__":
    unittest.main()
