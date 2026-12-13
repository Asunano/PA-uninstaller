"""pacman 后端：读本地库、解析 pacman -Qi、扫描桌面应用与图标名、缓存。"""

import json
import os
import re
import shutil
import subprocess

from ..core.format import format_date, human_size, parse_size, split_names
from ..core.paths import CACHE_HOME, DB_CACHE_FILE, DB_CACHE_VERSION
from ..core.tools import _tool
from .base import (PackageBackend, RemoveOption, apply_display_names,
                   choose_desktop_entry, normalize_package, pick_display_name,
                   select_display_name)

PACMAN = _tool("pacman", "/usr/bin/pacman")
LOCAL_DB = "/var/lib/pacman/local"
LC_ENV = dict(os.environ, LC_ALL="C", LANG="C")

CORE_PKGS = {"pacman", "glibc", "systemd", "bash", "filesystem", "coreutils", "linux", "pacman-mirrors"}


def load_packages() -> list:
    result = subprocess.run([PACMAN, "-Qi"], capture_output=True, text=True, env=LC_ENV)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "pacman -Qi 执行失败")

    packages = []
    for block in re.split(r"\n[ \t]*\n", result.stdout.strip()):
        info = {}
        for line in block.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                info[key.strip()] = value.strip()
        name = info.get("Name")
        if not name:
            continue
        reason = info.get("Install Reason", "")
        installed_from = (info.get("Installed From") or "").strip()
        packages.append(
            {
                "name": name,
                "version": info.get("Version", ""),
                "desc": info.get("Description", ""),
                "size": parse_size(info.get("Installed Size", "")),
                "reason": reason,
                "explicit": reason.startswith("Explicitly"),
                "required_by": split_names(info.get("Required By", "")),
                "optional_for": split_names(info.get("Optional For", "")),
                "depends": split_names(info.get("Depends On", "")),
                "provides": split_names(info.get("Provides", "")),
                "repo": "本地/未知" if installed_from in ("", "None") else installed_from,
                "install_date": format_date(info.get("Install Date", "")),
            }
        )
        # 预计算：搜索串、显示串、排序键（避免每次按键/每帧/每次比较重复算）
        pkg = packages[-1]
        pkg["search_text"] = (pkg["name"] + " " + pkg["desc"]).lower()
        pkg["size_text"] = human_size(pkg["size"])
        pkg["date_short"] = pkg["install_date"][:10]
        pkg["kind_text"] = "显式" if pkg["explicit"] else "依赖"
        pkg["sort_keys"] = (pkg["name"].lower(), pkg["version"], pkg["size"],
                            pkg["install_date"], pkg["explicit"], pkg["desc"].lower())
    packages.sort(key=lambda p: p["name"])
    return packages


def local_db_index() -> dict:
    index = {}
    try:
        entries = os.listdir(LOCAL_DB)
    except OSError:
        return index
    for entry in entries:
        if os.path.isdir(os.path.join(LOCAL_DB, entry)):
            index.setdefault(entry.rsplit("-", 2)[0], os.path.join(LOCAL_DB, entry))
    return index


def package_files(name: str, index=None) -> list:
    index = index or local_db_index()
    entry = index.get(name)
    if not entry:
        return []
    files = []
    try:
        with open(os.path.join(entry, "files"), encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if line.startswith("%"):
                    if line == "%FILES%":
                        continue
                    break
                if line:
                    files.append("/" + line)
    except OSError:
        pass
    return files


def _desktop_entry_info(path: str) -> dict:
    """读 [Desktop Entry] 段里的键值（Icon/Type/Terminal/NoDisplay/Hidden/Name）。"""
    info = {}
    in_entry = False
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("["):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if in_entry and "=" in line and not line.startswith("#"):
                    key, _, value = line.partition("=")
                    info.setdefault(key.strip(), value.strip())
    except OSError:
        return {}
    return info


def _is_desktop_app(info: dict) -> bool:
    """判定“桌面应用”：GUI 程序，排除 NoDisplay/Hidden 和只能在终端里跑的。"""
    if info.get("Type") != "Application":
        return False
    if info.get("NoDisplay", "").lower() == "true":
        return False
    if info.get("Hidden", "").lower() == "true":
        return False
    if not info.get("Name"):
        return False
    if info.get("Terminal", "false").lower() == "true":
        return False
    return True


ICON_EXTS = (".png", ".svg", ".xpm")


ICON_DIR_HINTS = ("usr/share/icons/", "usr/share/pixmaps/", "opt/")


def _db_fingerprint(entries):
    """本地库指纹：条目数 + 最新 mtime。安装/升级/卸载都会让它变化。"""
    newest = 0
    for entry in entries:
        try:
            newest = max(newest, os.path.getmtime(os.path.join(LOCAL_DB, entry)))
        except OSError:
            continue
    return [len(entries), int(newest)]


def _db_entries():
    try:
        return [e for e in os.listdir(LOCAL_DB) if os.path.isdir(os.path.join(LOCAL_DB, e))]
    except OSError:
        return []


def read_db_cache(fingerprint):
    """读缓存；指纹不匹配或文件坏了返回 None。"""
    try:
        with open(DB_CACHE_FILE, encoding="utf-8") as fh:
            cached = json.load(fh)
    except (OSError, ValueError):
        return None
    if cached.get("version") != DB_CACHE_VERSION or cached.get("fp") != fingerprint:
        return None
    return {
        "packages": cached["packages"],
        "icons": cached["icons"],
        "desktop": set(cached["desktop"]),
        "index": cached.get("index", {}),
        "names": cached.get("names", {}),
    }


def write_db_cache(fingerprint, packages, icons, desktop, index, names=None):
    try:
        os.makedirs(CACHE_HOME, exist_ok=True)
        tmp = DB_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": DB_CACHE_VERSION, "fp": fingerprint, "packages": packages,
                       "icons": icons, "desktop": sorted(desktop), "index": index,
                       "names": names or {}}, fh)
        os.replace(tmp, DB_CACHE_FILE)
    except OSError:
        pass


def scan_local_db():
    """扫 pacman 本地库（带缓存）：返回 (图标, 桌面应用集合, 图标索引, 显示名)。"""
    entries = _db_entries()
    if not entries:
        return {}, set(), {}, {}
    fingerprint = _db_fingerprint(entries)
    cached = read_db_cache(fingerprint)
    if cached is not None:
        return cached["icons"], cached["desktop"], cached["index"], cached.get("names", {})
    icons, desktop, index, names = _scan_local_db_uncached(entries)
    write_db_cache(fingerprint, [], icons, desktop, index, names)
    return icons, desktop, index, names


def _scan_local_db_uncached(entries):
    """扫描本地库里的 /files：收集桌面入口、图标与图标文件索引。"""
    icons = {}
    desktop = set()
    index = {}
    names = {}
    desktops = {}

    for entry in entries:
        entry_path = os.path.join(LOCAL_DB, entry)
        if not os.path.isdir(entry_path):
            continue
        name = entry.rsplit("-", 2)[0]
        try:
            with open(os.path.join(entry_path, "files"), encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    line = line.rstrip()
                    if line.startswith("%"):
                        if line == "%FILES%":
                            continue
                        break
                    if line.startswith("usr/share/applications/") and line.endswith(".desktop"):
                        info = _desktop_entry_info("/" + line)
                        base = os.path.basename(line)[: -len(".desktop")]
                        desktops.setdefault(name, []).append((base, info))
                    elif line.endswith(ICON_EXTS) and any(hint in line for hint in ICON_DIR_HINTS):
                        base = os.path.basename(line)
                        index.setdefault(os.path.splitext(base)[0], "/" + line)
        except OSError:
            continue

    for name, entries in desktops.items():
        apps = [(base, info) for base, info in entries if _is_desktop_app(info)]
        chosen = apps or entries
        # 图标与显示名都取「主入口」，避免拿到 WPS 表格之类的子组件图标
        main = choose_desktop_entry(name, chosen) if chosen else None
        icon_source = [main] if main else chosen
        for _base, info in icon_source:
            if info.get("Icon"):
                icons[name] = info["Icon"]
                break
        if apps:
            desktop.add(name)
            display = select_display_name(name, apps)
            if display and display != name:
                names[name] = display
    return icons, desktop, index, names


def scan_package_icons():
    """兼容自检用：只要图标字典。"""
    return scan_local_db()[0]


def package_owner(path: str):
    try:
        result = subprocess.run([PACMAN, "-Qo", path], capture_output=True, text=True, env=LC_ENV)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


class PacmanBackend(PackageBackend):
    """pacman（Arch / CachyOS / Manjaro / EndeavourOS）。"""

    id = "pacman"
    display_name = "pacman"

    def package_page(self, name):
        return "https://archlinux.org/packages/?q=" + name

    def __init__(self):
        self._db_index = None
        self.program = PACMAN

    @classmethod
    def detect(cls):
        return shutil.which("pacman") is not None

    def version(self):
        try:
            result = subprocess.run([PACMAN, "-V"], capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            return ""
        import re as _re
        match = _re.search(r"Pacman v([\d.]+)", (result.stdout or "") + (result.stderr or ""))
        return "pacman " + match.group(1) if match else "pacman"

    # ---- 数据 ----

    def fetch(self):
        entries = _db_entries()
        fingerprint = _db_fingerprint(entries) if entries else [0, 0]
        cached = read_db_cache(fingerprint) if entries else None
        if cached and cached.get("packages"):
            apply_display_names(cached["packages"], cached.get("names", {}))
            for pkg in cached["packages"]:
                normalize_package(pkg)
            return cached

        packages = load_packages()
        icons, desktop, index, names = _scan_local_db_uncached(entries)
        apply_display_names(packages, names)
        packages = [normalize_package(pkg) for pkg in packages]
        payload = {"packages": packages, "icons": icons, "desktop": desktop,
                   "index": index, "names": names}
        if entries:
            write_db_cache(fingerprint, packages, icons, desktop, index, names)
        return payload

    def package_files(self, name):
        if self._db_index is None:
            self._db_index = local_db_index()
        return package_files(name, self._db_index)

    def owner(self, path):
        try:
            result = subprocess.run([PACMAN, "-Qo", path], capture_output=True,
                                    text=True, env=LC_ENV)
        except OSError:
            return None
        if result.returncode != 0:
            return None
        return result.stdout.strip() or None

    def core_packages(self):
        return set(CORE_PKGS)

    # ---- 卸载 ----

    def remove_options(self):
        return [
            RemoveOption("deps", "删依赖 (-Rs)",
                         "pacman 会顺带删除只被这些包依赖的包",
                         "-Rs 顺带删除不再需要的依赖", True),
            RemoveOption("config", "删配置 (-n)",
                         "默认会留 .pacsave 备份；勾选后直接删除配置文件",
                         "-n 删除配置文件，不留 .pacsave", False),
            RemoveOption("cascade", "级联 (-Rc)",
                         "连带删除依赖这些包的其他包，危险",
                         "-Rc 连带删除依赖它们的包（危险）", False),
        ]

    def remove_argv(self, names, options):
        flags = "R"
        if "deps" in options:
            flags += "s"
        if "config" in options:
            flags += "n"
        if "cascade" in options:
            flags += "c"
        return ["-" + flags, "--noconfirm"] + list(names)

    def force_argv(self, names):
        return ["-Rdd", "--noconfirm"] + list(names)

    def orphan_names(self):
        try:
            result = subprocess.run([PACMAN, "-Qtdq"], capture_output=True, text=True, env=LC_ENV)
        except OSError:
            return []
        return result.stdout.split()

    def remove_note(self, options):
        return ["已勾选 -n，配置文件会被直接删除且不留 .pacsave。"] if "config" in options else []

    def leftover_extra(self, output):
        paths = sorted({p for p in __import__("re").findall(r"(/[^\s\"']+\.pacsave)\b", output)})
        return [(path, "system" if path.startswith(("/etc", "/usr", "/var", "/opt")) else "user")
                for path in paths]
