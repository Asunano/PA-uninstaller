"""--ui 参数解析：启动器固化的值必须能被命令行覆盖。"""

import unittest

from pa_uninstaller.app import requested_ui


class RequestedUiTests(unittest.TestCase):
    def test_none(self):
        self.assertIsNone(requested_ui(["pa-uninstaller"]))
        self.assertIsNone(requested_ui(["--check"]))

    def test_single(self):
        self.assertEqual(requested_ui(["--ui=gtk"]), "gtk")
        self.assertEqual(requested_ui(["--ui=qt"]), "qt")

    def test_last_wins(self):
        self.assertEqual(requested_ui(["--ui=gtk", "--ui=qt"]), "qt")
        self.assertEqual(requested_ui(["--ui=qt", "--ui=gtk"]), "gtk")


if __name__ == "__main__":
    unittest.main()
