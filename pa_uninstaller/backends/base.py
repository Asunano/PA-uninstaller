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
import os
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


def locale_name_keys() -> list:
    """当前语言环境对应的 Name[...] 键，按优先级排序。"""
    keys = []
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        for part in (os.environ.get(var) or "").split(":"):
            part = part.split(".")[0].split("@")[0].strip()
            if not part or part in ("C", "POSIX"):
                continue
            if "_" in part:
                keys.append("Name[%s]" % part)
            keys.append("Name[%s]" % part.split("_")[0])
    keys.extend(("Name[zh_CN]", "Name[zh]", "Name"))
    seen, ordered = set(), []
    for key in keys:
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def pick_display_name(info: dict) -> str:
    """从 .desktop 的 [Desktop Entry] 里挑一个人类可读名字（本地化优先）。"""
    for key in locale_name_keys():
        value = (info.get(key) or "").strip()
        if value:
            return value
    return ""


APP_SUFFIXES = ("-bin", "-git", "-stable", "-beta", "-appimage", "-electron", "-desktop")

# 一个包常带多个 .desktop（WPS 的文字/表格/演示/PDF…）。这些词出现在名字里
# 说明是子组件，挑主入口时要排除。
SUBAPP_KEYWORDS = (
    "writer", "spreadsheet", "presentation", "pdf", "flow", "mind",
    "文字", "表格", "演示", "文档", "流程图", "脑图",
)


def _looks_like_subapp(info: dict) -> bool:
    name = (pick_display_name(info) or info.get("Name") or "").lower()
    return any(keyword in name for keyword in SUBAPP_KEYWORDS)


def choose_desktop_entry(package: str, entries):
    """在同一个包的多个 .desktop 里挑主入口，返回 (basename, info) 或 None。

    顺序：同名 → 去后缀同名 → 排除子组件后只剩一个 → 放弃（调用方回退到包名）。
    """
    if not entries:
        return None

    for base, info in entries:
        if base == package:
            return base, info

    stripped = package
    for suffix in APP_SUFFIXES:
        if stripped.endswith(suffix):
            stripped = stripped[: -len(suffix)]
            break
    for base, info in entries:
        if base == stripped:
            return base, info

    mains = [(base, info) for base, info in entries if not _looks_like_subapp(info)]
    if len(mains) == 1:
        return mains[0]
    if len(entries) == 1:
        return entries[0]
    return None


def select_display_name(package: str, entries) -> str:
    """entries 是 [(desktop 文件名去后缀, info)]；返回该包的主显示名，拿不准返回空串。"""
    chosen = choose_desktop_entry(package, entries)
    if chosen is None:
        return ""
    info = chosen[1]
    return pick_display_name(info) or (info.get("Name") or "").strip()


def apply_display_names(packages, names):
    """把 .desktop 里的显示名写进包字典；没有则留空（UI 回退到包名）。"""
    if not names:
        return packages
    for pkg in packages:
        display = names.get(pkg.get("name", ""))
        if display:
            pkg["display_name"] = display
    return packages


def display_name_of(pkg: dict) -> str:
    return pkg.get("display_name") or pkg.get("name", "")


def normalize_package(pkg: dict) -> dict:
    """补齐 UI 需要的派生字段；后端只要提供基础字段即可。"""
    pkg.setdefault("display_name", pkg.get("name", ""))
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
        parts, seen = [], set()
        for part in (pkg.get("name", ""), display_name_of(pkg), pkg["desc"]):
            part = (part or "").strip()
            if part and part not in seen:
                seen.add(part)
                parts.append(part)
        pkg["search_text"] = " ".join(parts).lower()
    if "size_text" not in pkg:
        pkg["size_text"] = human_size(pkg["size"])
    if "date_short" not in pkg:
        pkg["date_short"] = (pkg["install_date"] or "")[:10] or "—"
    if "kind_text" not in pkg:
        pkg["kind_text"] = "显式" if pkg["explicit"] else "依赖"
    if "sort_keys" not in pkg:
        pkg["sort_keys"] = (display_name_of(pkg).lower(), pkg.get("version", ""),
                            pkg["size"], pkg["install_date"], pkg["explicit"],
                            pkg["desc"].lower())
    return pkg
