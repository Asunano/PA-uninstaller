"""包管理器后端注册表。"""

from .apt import AptBackend
from .base import PackageBackend, RemoveOption, normalize_package
from .pacman import PacmanBackend

# 顺序即优先级：Arch 上 pacman 优先，Debian 系落到 apt
BACKENDS = (PacmanBackend, AptBackend)

__all__ = ["APT", "BACKENDS", "AptBackend", "PackageBackend", "PacmanBackend",
           "RemoveOption", "detect_backend"]

APT = AptBackend


def detect_backend():
    """返回当前系统上第一个可用的后端实例；没有则 None。"""
    for cls in BACKENDS:
        try:
            if cls.detect():
                return cls()
        except Exception:  # noqa: BLE001 - 探测器自身出错不应拖垮启动
            continue
    return None
