"""动画配置：默认值、持久化、命令行覆盖、缓动与帧数。"""

import json
import os
import tempfile
import unittest

from pa_uninstaller.core import animation


class AnimationConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pa-anim-")
        self.original_path = animation.CONFIG_PATH
        animation.CONFIG_PATH = os.path.join(self.tmp, "animation.json")
        animation.set_all(dict(animation.DEFAULTS))

    def tearDown(self):
        animation.CONFIG_PATH = self.original_path
        animation.set_all(dict(animation.DEFAULTS))

    def test_defaults(self):
        config = animation.load()
        self.assertTrue(config["enabled"])
        self.assertEqual(config["duration_ms"], 200)
        self.assertEqual(config["interval_ms"], 8)

    def test_save_and_load(self):
        animation.save({"enabled": False, "duration_ms": 120, "interval_ms": 16})
        config = animation.load()
        self.assertFalse(config["enabled"])
        self.assertEqual(config["duration_ms"], 120)
        self.assertEqual(config["interval_ms"], 16)
        with open(animation.CONFIG_PATH, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["duration_ms"], 120)

    def test_invalid_file_falls_back(self):
        with open(animation.CONFIG_PATH, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertTrue(animation.load()["enabled"])

    def test_out_of_range_values_are_clamped(self):
        animation.save({"enabled": True, "duration_ms": 99999, "interval_ms": 1})
        config = animation.load()
        self.assertEqual(config["duration_ms"], 2000)
        self.assertEqual(config["interval_ms"], 4)

    def test_argv_overrides(self):
        animation.apply_argv(["--no-anim", "--anim-ms=120", "--anim-interval=16"])
        self.assertFalse(animation.enabled())
        self.assertEqual(animation.duration_ms(), 120)
        self.assertEqual(animation.interval_ms(), 16)
        animation.apply_argv(["--anim"])
        self.assertTrue(animation.enabled())

    def test_set_enabled_updates_cache(self):
        animation.set_enabled(False)
        self.assertFalse(animation.enabled())
        animation.set_enabled(True)
        self.assertTrue(animation.enabled())


class EasingTests(unittest.TestCase):
    def test_easing_endpoints(self):
        self.assertAlmostEqual(animation.eased(0.0), 0.0)
        self.assertAlmostEqual(animation.eased(1.0), 1.0)

    def test_easing_is_monotonic(self):
        values = [animation.eased(i / 20) for i in range(21)]
        self.assertEqual(values, sorted(values))

    def test_ease_out_is_fast_at_start(self):
        self.assertGreater(animation.eased(0.25), 0.25)

    def test_steps_follow_duration_and_interval(self):
        animation.set_all({"enabled": True, "duration_ms": 200, "interval_ms": 8})
        self.assertEqual(animation.steps(), 25)
        animation.set_all({"enabled": True, "duration_ms": 0, "interval_ms": 8})
        self.assertEqual(animation.steps(), 1)


if __name__ == "__main__":
    unittest.main()
