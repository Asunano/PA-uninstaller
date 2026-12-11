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
        self.assertEqual(pkg["search_text"], "foo ")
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
