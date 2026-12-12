"""apt 后端：解析函数单测 + 在真实 dpkg 环境下的集成自检。"""

import os
import shutil
import tempfile
import unittest

from pa_uninstaller.backends import BACKENDS, AptBackend, detect_backend
from pa_uninstaller.backends.apt import (format_install_time, is_installed, parse_depends,
                                         parse_extended_states, short_description,
                                         split_records)

HAVE_DPKG = (shutil.which("dpkg-query") is not None
             and os.path.isdir("/var/lib/dpkg/info"))


class ParseTest(unittest.TestCase):
    def test_split_records_keeps_multiline_description(self):
        raw = ("foo\x1f1.0\x1f100\x1fii \x1fdep1\x1frec1\x1fprov1\x1f"
               "short desc\n long text\n more\x1e"
               "bar\x1f2.0\x1f200\x1frc \x1f\x1f\x1f\x1fbar desc\x1e")
        records = split_records(raw)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0][0], "foo")
        self.assertIn("long text", records[0][7])

    def test_split_records_skips_broken_rows(self):
        self.assertEqual(split_records("garbage\n"), [])

    def test_is_installed(self):
        self.assertTrue(is_installed("ii "))
        self.assertTrue(is_installed("ii"))
        self.assertFalse(is_installed("rc "))       # 已卸载、只剩配置
        self.assertFalse(is_installed("un "))
        self.assertFalse(is_installed(""))

    def test_parse_depends_strips_versions_and_alternatives(self):
        text = "libc6 (>= 2.38), foo | bar, baz:any, qux [amd64]"
        self.assertEqual(parse_depends(text), ["libc6", "foo", "bar", "baz", "qux"])

    def test_parse_depends_handles_empty_and_none(self):
        self.assertEqual(parse_depends(""), [])
        self.assertEqual(parse_depends("<none>"), [])

    def test_parse_extended_states(self):
        text = ("Package: foo\nArchitecture: amd64\nAuto-Installed: 1\n\n"
                "Package: bar\nArchitecture: amd64\nAuto-Installed: 0\n\n"
                "Package: baz:amd64\nAuto-Installed: 1\n")
        self.assertEqual(parse_extended_states(text), {"foo", "baz"})

    def test_short_description_takes_synopsis(self):
        self.assertEqual(short_description("synopsis\n long\n text"), "synopsis")
        self.assertEqual(short_description(""), "")

    def test_format_install_time_rejects_epoch_zero(self):
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            path = handle.name
        try:
            os.utime(path, (0, 0))                  # 镜像层里常见 mtime=0
            self.assertEqual(format_install_time(path), "")
            os.utime(path, None)
            self.assertRegex(format_install_time(path), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        finally:
            os.unlink(path)

    def test_format_install_time_missing_file(self):
        self.assertEqual(format_install_time("/nonexistent/x.list"), "")


class ArgvTest(unittest.TestCase):
    def setUp(self):
        self.backend = AptBackend()

    def test_remove_argv_default(self):
        argv = self.backend.remove_argv(["foo", "bar"], {"autoremove"})
        self.assertEqual(argv[0], "remove")
        self.assertIn("-y", argv)
        self.assertIn("--autoremove", argv)
        self.assertEqual(argv[-2:], ["foo", "bar"])

    def test_remove_argv_purge_without_autoremove(self):
        argv = self.backend.remove_argv(["foo"], {"purge"})
        self.assertEqual(argv[0], "purge")
        self.assertNotIn("--autoremove", argv)
        self.assertEqual(argv[-1], "foo")

    def test_force_argv_uses_dpkg(self):
        self.assertTrue(self.backend.force_program.endswith("dpkg"))
        self.assertIn("--force-depends", self.backend.force_argv(["foo"]))

    def test_remove_options_defaults(self):
        options = {option.key: option for option in self.backend.remove_options()}
        self.assertTrue(options["autoremove"].default)
        self.assertFalse(options["purge"].default)

    def test_remove_note_mentions_missing_purge(self):
        notes = " ".join(self.backend.remove_note({"autoremove"}))
        self.assertIn("purge", notes)

    def test_leftover_extra_parses_dpkg_warning(self):
        output = ("dpkg: warning: while removing foo, directory '/etc/foo' not empty so not removed\n"
                  "dpkg: warning: cannot remove '/var/lib/foo/db': Directory not empty\n")
        found = dict(self.backend.leftover_extra(output))
        self.assertEqual(found.get("/etc/foo"), "system")
        self.assertEqual(found.get("/var/lib/foo/db"), "system")


class RegistryTest(unittest.TestCase):
    def test_apt_is_registered_after_pacman(self):
        self.assertIs(BACKENDS[-1], AptBackend)

    def test_detect_matches_environment(self):
        backend = detect_backend()
        has_pacman = shutil.which("pacman") is not None
        if has_pacman:
            self.assertEqual(backend.id, "pacman")
        elif HAVE_DPKG:
            self.assertEqual(backend.id, "apt")
        else:
            self.assertIsNone(backend)


@unittest.skipUnless(HAVE_DPKG, "需要 dpkg 环境")
class IntegrationTest(unittest.TestCase):
    """在真实 dpkg 数据库上跑一遍：只读，不动系统。"""

    @classmethod
    def setUpClass(cls):
        cls.backend = AptBackend()
        cls.payload = cls.backend.fetch()

    def test_packages_loaded(self):
        self.assertGreater(len(self.payload["packages"]), 10)

    def test_package_fields_are_usable(self):
        pkg = self.payload["packages"][0]
        for key in ("name", "version", "size", "desc", "explicit", "depends",
                    "required_by", "optional_for", "provides", "size_text", "sort_keys"):
            self.assertIn(key, pkg)
        self.assertGreater(pkg["size"], 0)
        self.assertIsInstance(pkg["explicit"], bool)

    def test_reverse_index_finds_dependents(self):
        packages = {pkg["name"]: pkg for pkg in self.payload["packages"]}
        libc = packages.get("libc6")
        if libc is None:
            self.skipTest("本机没有 libc6")
        self.assertGreater(len(libc["required_by"]), 1)

    def test_package_files_are_absolute(self):
        files = self.backend.package_files("dpkg")
        self.assertTrue(files)
        self.assertTrue(all(path.startswith("/") for path in files))
        self.assertNotIn("/.", files)

    def test_core_packages_contain_essentials(self):
        core = self.backend.core_packages()
        self.assertIn("dpkg", core)
        self.assertIn("apt", core)

    def test_owner_resolves_known_file(self):
        self.assertIsNotNone(self.backend.owner("/usr/bin/dpkg"))


if __name__ == "__main__":
    unittest.main()
