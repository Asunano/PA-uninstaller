"""不依赖 Qt 的纯逻辑测试：python3 -m unittest discover -s tests"""

import unittest

from pa_uninstaller import APP_VERSION
from pa_uninstaller.core.format import format_date, human_size, parse_size, split_names
from pa_uninstaller.updates import is_newer, version_tuple


class FormatTests(unittest.TestCase):
    def test_human_size(self):
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1023), "1023 B")
        self.assertEqual(human_size(1024), "1.0 KiB")
        self.assertEqual(human_size(6_961_000), "6.6 MiB")
        self.assertEqual(human_size(3_768_000_000), "3.5 GiB")

    def test_parse_size(self):
        self.assertEqual(parse_size("6.48 MiB"), int(6.48 * 1024 ** 2))
        self.assertEqual(parse_size("0 B"), 0)
        self.assertEqual(parse_size("None"), 0)

    def test_format_date(self):
        self.assertEqual(format_date("Fri Dec 11 18:12:34 2026"), "2026-12-11 18:12")
        self.assertEqual(format_date("Fri Nov  6 12:20:11 2026"), "2026-11-06 12:20")
        self.assertEqual(format_date("garbage"), "garbage")

    def test_split_names(self):
        self.assertEqual(split_names("None"), [])
        self.assertEqual(split_names("glibc  zlib"), ["glibc", "zlib"])


class VersionTests(unittest.TestCase):
    def test_version_tuple(self):
        self.assertEqual(version_tuple("1.2.3"), (1, 2, 3))
        self.assertEqual(version_tuple("v1.2.3"), ("v1", 2, 3))

    def test_is_newer(self):
        self.assertFalse(is_newer(APP_VERSION))
        self.assertTrue(is_newer("9.9.9"))

    def test_version_format(self):
        self.assertRegex(APP_VERSION, r"^\d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()
