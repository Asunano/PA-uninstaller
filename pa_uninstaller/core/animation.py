"""界面动画配置：Qt 与 GTK 共用同一套时长/帧间隔/缓动曲线。

配置文件：`~/.config/pa-uninstaller/animation.json`
    {"enabled": true, "duration_ms": 200, "interval_ms": 8}

命令行（优先级最高，仅影响本次运行）：
    --no-anim            关闭面板动画
    --anim               强制开启
    --anim-ms=150        改时长（毫秒）
    --anim-interval=8    改帧间隔（毫秒）
"""

import json
import os

CONFIG_PATH = os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
    "pa-uninstaller", "animation.json")

DEFAULTS = {"enabled": True, "duration_ms": 200, "interval_ms": 8}

# 缓动函数名，两个前端都用这里的实现，保证手感一致
EASINGS = {
    "ease-out-cubic": lambda t: 1 - (1 - t) ** 3,
    "linear": lambda t: t,
}

DEFAULT_EASING = "ease-out-cubic"

_current = None


def _clamp(value, low, high, fallback):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, value))


def load():
    """读配置；文件缺失/损坏时返回默认值。"""
    config = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            stored = json.load(fh)
    except (OSError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        if isinstance(stored.get("enabled"), bool):
            config["enabled"] = stored["enabled"]
        config["duration_ms"] = _clamp(stored.get("duration_ms"), 0, 2000,
                                       DEFAULTS["duration_ms"])
        config["interval_ms"] = _clamp(stored.get("interval_ms"), 4, 100,
                                       DEFAULTS["interval_ms"])
    return config


def save(config):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        payload = {
            "enabled": bool(config.get("enabled", DEFAULTS["enabled"])),
            "duration_ms": _clamp(config.get("duration_ms"), 0, 2000, DEFAULTS["duration_ms"]),
            "interval_ms": _clamp(config.get("interval_ms"), 4, 100, DEFAULTS["interval_ms"]),
        }
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp, CONFIG_PATH)
        return payload
    except OSError:
        return None


def apply_argv(argv):
    """解析命令行覆盖项，返回本次生效的配置（并缓存）。"""
    global _current
    config = load()
    for arg in argv:
        if arg == "--no-anim":
            config["enabled"] = False
        elif arg == "--anim":
            config["enabled"] = True
        elif arg.startswith("--anim-ms="):
            config["duration_ms"] = _clamp(arg.split("=", 1)[1], 0, 2000,
                                           config["duration_ms"])
        elif arg.startswith("--anim-interval="):
            config["interval_ms"] = _clamp(arg.split("=", 1)[1], 4, 100,
                                           config["interval_ms"])
    _current = config
    return config


def current():
    global _current
    if _current is None:
        _current = load()
    return _current


def set_enabled(enabled, persist=True):
    global _current
    config = dict(current())
    config["enabled"] = bool(enabled)
    _current = config
    if persist:
        save(config)
    return config


def set_all(config):
    global _current
    _current = dict(config)
    return _current


def enabled():
    return current()["enabled"]


def duration_ms():
    return current()["duration_ms"]


def interval_ms():
    return current()["interval_ms"]


def steps():
    """总帧数（至少 1）。"""
    interval = max(1, interval_ms())
    return max(1, int(round(duration_ms() / float(interval))))


def eased(t, kind=DEFAULT_EASING):
    fn = EASINGS.get(kind, EASINGS[DEFAULT_EASING])
    return fn(max(0.0, min(1.0, t)))
