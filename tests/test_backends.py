"""后端接口测试：不依赖 pacman 是否真的安装。"""

import unittest

from pa_uninstaller.backends.base import PackageBackend, normalize_package
from pa_uninstaller.backends.pacman import PacmanBackend


class PacmanArgvTests(unittest.TestCase):
    def setUp(self):
        self.backend = PacmanBackend()

    def test_remove_options(self):
        options = self.backend.remove_options()
        self.assertEqual([o.key for o in options], ["deps", "config", "cascade"])
        self.assertTrue(options[0].default)
        self.assertFalse(options[1].default)
        self.assertTrue(all(o.label and o.hint for o in options))

    def test_remove_argv_default(self):
        self.assertEqual(self.backend.remove_argv(["foo"], {"deps"}),
                         ["-Rs", "--noconfirm", "foo"])
        self.assertEqual(self.backend.remove_argv(["foo"], set()),
                         ["-R", "--noconfirm", "foo"])

    def test_remove_argv_all(self):
        self.assertEqual(self.backend.remove_argv(["a", "b"], {"deps", "config", "cascade"}),
                         ["-Rsnc", "--noconfirm", "a", "b"])

    def test_force_argv(self):
        self.assertEqual(self.backend.force_argv(["foo"]), ["-Rdd", "--noconfirm", "foo"])

    def test_remove_note(self):
        self.assertEqual(self.backend.remove_note({"deps"}), [])
        self.assertEqual(len(self.backend.remove_note({"config"})), 1)

    def test_leftover_extra(self):
        output = "警告：/etc/foo.conf 已保存为 /etc/foo.conf.pacsave\n"
        self.assertEqual(self.backend.leftover_extra(output),
                         [("/etc/foo.conf.pacsave", "system")])
        self.assertEqual(self.backend.leftover_extra(""), [])

    def test_core_packages(self):
        self.assertIn("pacman", self.backend.core_packages())


class NormalizeTests(unittest.TestCase):
    def test_fills_derived_fields(self):
        pkg = normalize_package({"name": "foo", "version": "1.0", "size": 2048})
        self.assertEqual(pkg["search_text"], "foo")
        self.assertEqual(pkg["size_text"], "2.0 KiB")
        self.assertEqual(pkg["date_short"], "—")
        self.assertEqual(pkg["kind_text"], "依赖")
        self.assertEqual(len(pkg["sort_keys"]), 6)

    def test_idempotent(self):
        pkg = {"name": "foo", "version": "1.0", "size": 0, "install_date": "2026-01-01 10:00"}
        once = normalize_package(dict(pkg))
        twice = normalize_package(dict(once))
        self.assertEqual(once, twice)


class InterfaceTests(unittest.TestCase):
    def test_abstract_base_cannot_instantiate(self):
        with self.assertRaises(TypeError):
            PackageBackend()

    def test_program_attribute_default(self):
        self.assertEqual(PackageBackend.program, "")


if __name__ == "__main__":
    unittest.main()


class DisplayNameTests(unittest.TestCase):
    """从 .desktop 里挑显示名：本地化优先，多入口时不要乱猜。"""

    def test_prefers_localized_name(self):
        from pa_uninstaller.backends.base import pick_display_name

        info = {"Name": "wechat", "Name[zh_CN]": "微信"}
        self.assertEqual(pick_display_name(info), "微信")

    def test_falls_back_to_plain_name(self):
        from pa_uninstaller.backends.base import pick_display_name

        self.assertEqual(pick_display_name({"Name": "Firefox"}), "Firefox")
        self.assertEqual(pick_display_name({}), "")

    def test_single_entry_used(self):
        from pa_uninstaller.backends.base import select_display_name

        entries = [("wechat", {"Name": "wechat", "Name[zh_CN]": "微信"})]
        self.assertEqual(select_display_name("wechat-bin", entries), "微信")

    def test_exact_match_wins(self):
        from pa_uninstaller.backends.base import select_display_name

        entries = [
            ("wechat", {"Name": "wechat"}),
            ("wechat-desktop", {"Name": "微信"}),
        ]
        self.assertEqual(select_display_name("wechat-desktop", entries), "微信")

    def test_picks_main_entry_among_subapps(self):
        from pa_uninstaller.backends.base import select_display_name

        entries = [
            ("wps-office-wps", {"Name": "WPS Writer"}),
            ("wps-office-pdf", {"Name": "WPS PDF"}),
            ("wps-office-prometheus", {"Name": "WPS Office"}),
        ]
        # 排除子组件后只剩 WPS Office，应取它而不是回退到包名
        self.assertEqual(select_display_name("wps-office-cn", entries), "WPS Office")

    def test_normalize_uses_display_name_for_sort(self):
        from pa_uninstaller.backends.base import normalize_package

        pkg = normalize_package({"name": "wechat-bin", "display_name": "微信", "size": 0})
        self.assertEqual(pkg["sort_keys"][0], "微信")
        self.assertIn("微信", pkg["search_text"])


class DesktopEntryChoiceTests(unittest.TestCase):
    """一个包带多个 .desktop 时，主入口（WPS 这类）要挑对。"""

    WPS_ENTRIES = [
        ("wps-office-et", {"Name": "WPS Spreadsheets", "Name[zh_CN]": "WPS 表格", "Icon": "et"}),
        ("wps-office-pdf", {"Name": "WPS PDF", "Icon": "pdf"}),
        ("wps-office-prometheus", {"Name": "WPS Office", "Name[zh_CN]": "WPS Office",
                                   "Icon": "prometheus"}),
        ("wps-office-wpp", {"Name": "WPS Presentation", "Icon": "wpp"}),
        ("wps-office-wps", {"Name": "WPS Writer", "Name[zh_CN]": "WPS 文字", "Icon": "wps"}),
    ]

    def test_subapps_are_skipped(self):
        from pa_uninstaller.backends.base import choose_desktop_entry

        base, info = choose_desktop_entry("wps-office-cn", self.WPS_ENTRIES)
        self.assertEqual(base, "wps-office-prometheus")
        self.assertEqual(info["Icon"], "prometheus")

    def test_display_name_matches_main_entry(self):
        from pa_uninstaller.backends.base import select_display_name

        self.assertEqual(select_display_name("wps-office-cn", self.WPS_ENTRIES), "WPS Office")

    def test_all_subapps_returns_none(self):
        from pa_uninstaller.backends.base import choose_desktop_entry

        entries = [("a", {"Name": "WPS Writer"}), ("b", {"Name": "WPS PDF"})]
        self.assertIsNone(choose_desktop_entry("wps-office-cn", entries))
