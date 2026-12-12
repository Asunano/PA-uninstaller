"""GTK 列表模型的单元测试（不需要图形界面：只用 Gtk.ListStore，不开窗口）。"""

import unittest

try:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk  # noqa: F401

    HAVE_GTK = True
except (ImportError, ValueError):       # 没装 PyGObject / GTK3
    HAVE_GTK = False

if HAVE_GTK:
    from pa_uninstaller.ui_gtk.model import (COL_KIND, MODE_ALL, MODE_DEP, MODE_DESKTOP,
                                             MODE_EXPLICIT, PackageStore)


class FakeIcons:
    """替身：不碰主题，直接返回 None —— 模型只把它当值存着。"""

    generic = None
    size = 22

    def for_package(self, name, spec):
        return None


def make_pkg(name, explicit=True, size=1024, desc=""):
    from pa_uninstaller.backends.base import normalize_package

    return normalize_package({
        "name": name, "version": "1.0-1", "desc": desc or (name + " package"),
        "size": size, "explicit": explicit, "repo": "extra",
        "install_date": "2026-01-02 03:04", "depends": [], "required_by": [],
    })


@unittest.skipUnless(HAVE_GTK, "需要 PyGObject + GTK3")
class PackageStoreTest(unittest.TestCase):
    def setUp(self):
        self.store = PackageStore(FakeIcons())
        self.packages = [
            make_pkg("alpha", True, 3 * 1024 * 1024),
            make_pkg("beta", False, 1024),
            make_pkg("gamma", True, 2048, "gamma libreoffice"),
        ]
        self.store.set_desktop({"alpha", "gamma"})
        self.store.set_packages(self.packages)

    def test_store_holds_all_packages(self):
        self.assertEqual(len(self.store.store), 3)

    def test_desktop_mode_filters(self):
        self.store.set_filters([], MODE_DESKTOP)
        self.assertEqual(sorted(self.store.visible_names()), ["alpha", "gamma"])

    def test_explicit_and_dep_modes_are_complementary(self):
        self.store.set_filters([], MODE_EXPLICIT)
        explicit = self.store.visible_count()
        self.store.set_filters([], MODE_DEP)
        dep = self.store.visible_count()
        self.assertEqual(explicit + dep, 3)

    def test_keyword_matches_description(self):
        self.store.set_filters(["libre"], MODE_ALL)
        self.assertEqual(self.store.visible_names(), ["gamma"])

    def test_toggle_keeps_state_across_filters(self):
        self.store.toggle("beta")
        self.store.set_filters([], MODE_DESKTOP)     # beta 被过滤掉
        self.assertIn("beta", self.store.checked)
        self.assertEqual(self.store.visible_checked_count(), 0)
        self.store.set_filters([], MODE_ALL)
        self.assertEqual(self.store.visible_checked_count(), 1)

    def test_set_all_only_visible(self):
        self.store.set_filters([], MODE_DESKTOP)
        self.store.set_all(True, only_visible=True)
        self.assertEqual(sorted(self.store.checked), ["alpha", "gamma"])

    def test_set_all_everything(self):
        self.store.set_all(True, only_visible=False)
        self.assertEqual(len(self.store.checked), 3)
        self.store.set_all(False, only_visible=False)
        self.assertEqual(len(self.store.checked), 0)

    def test_checked_size_sums_bytes(self):
        self.store.set_all(True, only_visible=False)
        self.assertEqual(self.store.checked_size(), 3 * 1024 * 1024 + 1024 + 2048)

    def test_kind_column_distinguishes_dependency(self):
        kinds = {}
        for row in self.store.store:
            kinds[row[2]] = row[COL_KIND]
        self.assertEqual(kinds["alpha"], "显式")
        self.assertEqual(kinds["beta"], "依赖")


if __name__ == "__main__":
    unittest.main()
