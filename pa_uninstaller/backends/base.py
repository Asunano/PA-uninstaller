"""后端抽象层：UI 只依赖这里的接口，不直接碰具体包管理器。

新增后端（apt/dnf/…）要做的事：
1. 继承 `PackageBackend`，实现 `detect / fetch / package_files / owner /
   core_packages / remove_options / remove_argv / force_argv / orphan_names`；
2. 需要的话覆盖 `remove_note / leftover_extra / version`；
3. 在 `pa_uninstaller/backends/__init__.py` 的 `BACKENDS` 里登记。

包字典的最小字段（`fetch()` 返回的 packages 里的每一项）：
    name, version, size(bytes), desc, explicit(bool), repo,
    install_date(字符串，可为空), depends, required_by, optional_for, provides
派生字段（search_text / size_text / date_short / kind_text / sort_keys）
由 `normalize_package()` 补齐，后端不填也能用。
"""

from __future__ import annotations

import abc
from dataclasses import dataclass

from ..core.format import human_size


@dataclass(frozen=True)
class RemoveOption:
    """一个卸载选项：UI 按它渲染复选框，后端按 key 决定实际参数。"""

    key: str
    label: str
    tooltip: str
    hint: str
    default: bool = False


class PackageBackend(abc.ABC):
    id = "base"
    display_name = "unknown"
    program = ""          # 实际执行的可执行文件（不含提权前缀）
    force_program = None  # 强制卸载用另一个程序时填（apt 用 dpkg）；None = program

    # ------------------------------------------------------------------ 探测

    @classmethod
    @abc.abstractmethod
    def detect(cls) -> bool:
        """当前系统上是否可用（通常是检查命令/数据库是否存在）。"""

    def version(self) -> str:
        """给「关于」页显示的版本串，可为空。"""
        return ""

    # ------------------------------------------------------------------ 数据

    @abc.abstractmethod
    def fetch(self) -> dict:
        """返回 {packages, icons, desktop, index}。允许内部缓存。"""

    @abc.abstractmethod
    def package_files(self, name: str) -> list[str]:
        """包安装的文件列表（用于「打开安装目录」「查看包内文件」）。"""

    def package_page(self, name: str):
        """包的在线主页 URL；后端没有对应页面时返回 None（前端隐藏入口）。"""
        return None

    @abc.abstractmethod
    def owner(self, path: str):
        """路径属于哪个包；没有则返回 None（残留清理前校验用）。"""

    @abc.abstractmethod
    def core_packages(self) -> set[str]:
        """删了会破坏系统的包名集合（确认框里给红色提示）。"""

    # ------------------------------------------------------------------ 卸载

    @abc.abstractmethod
    def remove_options(self) -> list[RemoveOption]:
        """卸载选项；UI 会按顺序生成复选框，默认值来自 default。"""

    @abc.abstractmethod
    def remove_argv(self, names, options) -> list[str]:
        """构造卸载命令参数（不含提权前缀）。options 是选中的 key 集合。"""

    @abc.abstractmethod
    def force_argv(self, names) -> list[str]:
        """强制卸载（跳过依赖检查）的参数。"""

    @abc.abstractmethod
    def orphan_names(self) -> list[str]:
        """孤儿包（没人依赖、也不是显式安装的残留）。"""

    # ------------------------------------------------------------------ 可选

    def remove_note(self, options) -> list[str]:
        """确认框里的后端专属说明（例如 -n 的副作用）。"""
        return []

    def leftover_extra(self, output: str) -> list[tuple[str, str]]:
        """从卸载输出里提取后端特有的残留文件，返回 [(path, scope)]。"""
        return []


def normalize_package(pkg: dict) -> dict:
    """补齐 UI 需要的派生字段；后端只要提供基础字段即可。"""
    pkg.setdefault("repo", "")
    pkg.setdefault("install_date", "")
    pkg.setdefault("explicit", False)
    pkg.setdefault("depends", [])
    pkg.setdefault("required_by", [])
    pkg.setdefault("optional_for", [])
    pkg.setdefault("provides", [])
    pkg.setdefault("size", 0)
    pkg.setdefault("desc", "")
    if "search_text" not in pkg:
        pkg["search_text"] = (pkg.get("name", "") + " " + pkg["desc"]).lower()
    if "size_text" not in pkg:
        pkg["size_text"] = human_size(pkg["size"])
    if "date_short" not in pkg:
        pkg["date_short"] = (pkg["install_date"] or "")[:10] or "—"
    if "kind_text" not in pkg:
        pkg["kind_text"] = "显式" if pkg["explicit"] else "依赖"
    if "sort_keys" not in pkg:
        pkg["sort_keys"] = (pkg.get("name", "").lower(), pkg.get("version", ""),
                            pkg["size"], pkg["install_date"], pkg["explicit"],
                            pkg["desc"].lower())
    return pkg
