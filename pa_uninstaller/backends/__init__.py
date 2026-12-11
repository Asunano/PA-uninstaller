"""包管理器后端注册表。"""

from .base import PackageBackend, RemoveOption, normalize_package
from .pacman import PacmanBackend

BACKENDS = (PacmanBackend,)

__all__ = ["BACKENDS", "PackageBackend", "PacmanBackend", "RemoveOption", "detect_backend"]


def detect_backend():
    """返回当前系统上第一个可用的后端实例；没有则 None。"""
    for cls in BACKENDS:
        try:
            if cls.detect():
                return cls()
        except Exception:  # noqa: BLE001 - 探测器自身出错不应拖垮启动
            continue
    return None
