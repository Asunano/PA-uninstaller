"""前端选择：显式参数 > 配置文件 > 自动探测。"""

import os
import tempfile
import unittest

from pa_uninstaller.core import ui_choice


class UiChoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pa-ui-")
        self.original = ui_choice.CONFIG_PATH
        ui_choice.CONFIG_PATH = os.path.join(self.tmp, "ui")

    def tearDown(self):
        ui_choice.CONFIG_PATH = self.original

    def test_read_without_config(self):
        self.assertIsNone(ui_choice.read_config())

    def test_write_read_roundtrip(self):
        ui_choice.write_config("gtk")
        self.assertEqual(ui_choice.read_config(), "gtk")
        ui_choice.write_config("qt")
        self.assertEqual(ui_choice.read_config(), "qt")

    def test_invalid_config_is_ignored(self):
        with open(ui_choice.CONFIG_PATH, "w", encoding="utf-8") as fh:
            fh.write("kde\n")
        self.assertIsNone(ui_choice.read_config())

    def test_explicit_overrides_config(self):
        ui_choice.write_config("gtk")
        self.assertEqual(ui_choice.selected_ui(["--ui=qt"]), "qt")
        self.assertEqual(ui_choice.selected_ui([]), "gtk")

    def test_requested_ui_last_wins(self):
        self.assertEqual(ui_choice.requested_ui(["--ui=gtk", "--ui=qt"]), "qt")

    def test_unknown_ui_falls_back_to_config(self):
        ui_choice.write_config("qt")
        self.assertEqual(ui_choice.selected_ui(["--ui=bad"]), "qt")

    def test_write_rejects_invalid(self):
        with self.assertRaises(ValueError):
            ui_choice.write_config("kde")


if __name__ == "__main__":
    unittest.main()
