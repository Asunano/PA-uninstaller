"""apt / dpkg 后端。

数据来源全部是 dpkg 的本地数据库，不调用 `apt list`（慢且输出面向人）：
- 包列表、大小、依赖：`dpkg-query -W`（一次调用，记录用 \\x1e 分隔）；
- 显式 / 自动安装：`/var/lib/apt/extended_states`（Auto-Installed: 1）；
- 反向依赖（required_by / optional_for）：由全量 Depends / Recommends 一次建索引；
- 安装日期：dpkg 不记录，用 `/var/lib/dpkg/info/<pkg>.list` 的 mtime 近似；
- 桌面应用与图标：扫 `/var/lib/dpkg/info/*.list`（等价于 pacman 扫本地库的 files）；
- 归属校验：`dpkg -S`；文件列表：直接读 `<pkg>.list`。
"""

import json
import os
import re
import shutil
import subprocess

from ..core.format import human_size
from ..core.paths import APT_CACHE_FILE, APT_CACHE_VERSION, CACHE_HOME
from ..core.tools import _tool
from .base import (PackageBackend, RemoveOption, apply_display_names,
                   choose_desktop_entry, normalize_package, pick_display_name,
                   select_display_name)

APT_GET = _tool("apt-get", "/usr/bin/apt-get")
DPKG = _tool("dpkg", "/usr/bin/dpkg")
DPKG_QUERY = _tool("dpkg-query", "/usr/bin/dpkg-query")

INFO_DIR = "/var/lib/dpkg/info"
STATUS_FILE = "/var/lib/dpkg/status"
EXTENDED_STATES = "/var/lib/apt/extended_states"
LC_ENV = dict(os.environ, LC_ALL="C", LANG="C")

# 删了基本等于毁系统；再叠加 dpkg 里标了 Essential: yes 的包
CORE_PKGS = {"dpkg", "apt", "libc6", "bash", "coreutils", "dash", "systemd",
             "sysvinit-utils", "debianutils", "gcc-12-base", "libgcc-s1", "perl-base"}

# 一次取全：名称 / 版本 / 安装大小(KiB) / 状态 / 依赖 / 推荐 / 提供 / 描述
QUERY_FORMAT = ("${binary:Package}\x1f${Version}\x1f${Installed-Size}\x1f"
                "${db:Status-Abbrev}\x1f${Depends}\x1f${Recommends}\x1f"
                "${Provides}\x1f${Description}\x1e")

RECORD_SEP = "\x1e"
FIELD_SEP = "\x1f"

ICON_EXTS = (".png", ".svg", ".xpm")
ICON_DIR_HINTS = ("usr/share/icons/", "usr/share/pixmaps/", "opt/")

# 卸载时避免 debconf / dpkg 交互卡住（pkexec 下没有 TTY）
DPKG_QUIET = ["-o", "Dpkg::Options::=--force-confdef",
              "-o", "Dpkg::Options::=--force-confold"]


# ---------------------------------------------------------------- 纯解析函数（可单测）


def split_records(output: str) -> list[list[str]]:
    records = []
    for chunk in (output or "").split(RECORD_SEP):
        chunk = chunk.strip("\n")
        if not chunk:
            continue
        fields = chunk.split(FIELD_SEP)
        if len(fields) < 8:
            continue
        records.append(fields)
    return records


def is_installed(status: str) -> bool:
    """`db:Status-Abbrev` 形如 'ii '（已安装）、'rc '（已卸载留配置）、'un '（未装）。"""
    return (status or "").strip().startswith("ii")


def parse_depends(text: str) -> list[str]:
    """'libc6 (>= 2.38), foo | bar, baz:any' -> ['libc6', 'foo', 'bar', 'baz']。"""
    names = []
    for group in (text or "").split(","):
        for alternative in group.split("|"):
            token = re.split(r"[(\[]", alternative.strip())[0].strip()
            if not token:
                continue
            names.append(token.split(":")[0].strip())
    return [name for name in names if name and name != "<none>"]


def parse_extended_states(text: str) -> set[str]:
    """从 extended_states 里挑出 Auto-Installed: 1 的包名。"""
    auto = set()
    name = None
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("Package:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("Auto-Installed:") and name:
            if line.split(":", 1)[1].strip() == "1":
                auto.add(name.split(":")[0])
            name = None
    return auto


def short_description(text: str) -> str:
    """${Description} 的第一行是摘要，其余行是缩进的长描述。"""
    first = (text or "").strip().splitlines()
    return first[0].strip() if first else ""


PLAUSIBLE_EPOCH = 946684800      # 2000-01-01；镜像层里的文件常是 mtime 0，直接显示会变 1970


def format_install_time(path: str) -> str:
    """dpkg 不存安装时间，用 .list 的 mtime 近似；时间戳不可信时留空（UI 显示「—」）。"""
    if not path:
        return ""
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return ""
    if stamp < PLAUSIBLE_EPOCH:
        return ""
    import time as _time

    return _time.strftime("%Y-%m-%d %H:%M", _time.localtime(stamp))


# ---------------------------------------------------------------- 数据读取


def _query_installed() -> list[list[str]]:
    result = subprocess.run([DPKG_QUERY, "-W", "-f", QUERY_FORMAT],
                            capture_output=True, text=True, env=LC_ENV)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "dpkg-query 执行失败")
    return [fields for fields in split_records(result.stdout) if is_installed(fields[3])]


def _list_paths() -> dict[str, str]:
    """包名 -> /var/lib/dpkg/info/<pkg>.list（兼容 :arch 后缀与多架构）。"""
    paths = {}
    try:
        entries = os.listdir(INFO_DIR)
    except OSError:
        return paths
    for entry in entries:
        if not entry.endswith(".list"):
            continue
        stem = entry[:-5]
        name = stem.split(":")[0]
        paths.setdefault(name, os.path.join(INFO_DIR, entry))
    return paths


def _auto_installed(package_names) -> set[str]:
    try:
        with open(EXTENDED_STATES, encoding="utf-8", errors="ignore") as fh:
            return parse_extended_states(fh.read())
    except OSError:
        pass
    # 没有 extended_states 时退回 apt-mark（一次调用，不算慢）
    apt_mark = shutil.which("apt-mark")
    if not apt_mark:
        return set()
    try:
        result = subprocess.run([apt_mark, "showauto"], capture_output=True,
                                text=True, timeout=10, env=LC_ENV)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.strip().split(":")[0] for line in result.stdout.splitlines() if line.strip()}


def _reverse_index(packages) -> tuple[dict, dict]:
    """一次遍历建反向索引：required_by（Depends 反向）与 optional_for（Recommends 反向）。"""
    required: dict[str, list] = {}
    optional: dict[str, list] = {}
    for pkg in packages:
        name = pkg["name"]
        for dep in pkg.get("depends_raw", ()):
            required.setdefault(dep, []).append(name)
        for rec in pkg.get("recommends_raw", ()):
            optional.setdefault(rec, []).append(name)
    return required, optional


def load_packages() -> list:
    records = _query_installed()
    list_paths = _list_paths()
    auto = _auto_installed([fields[0] for fields in records])

    packages = []
    for name, version, size_kib, status, depends, recommends, provides, description in (
            fields[:8] for fields in records):
        bare = name.split(":")[0]
        packages.append({
            "name": bare,
            "version": version,
            "desc": short_description(description),
            "size": int(size_kib or 0) * 1024,
            "explicit": bare not in auto,
            "reason": "显式安装" if bare not in auto else "作为依赖安装",
            "depends_raw": parse_depends(depends),
            "recommends_raw": parse_depends(recommends),
            "provides": [re.split(r"[(\[=]", item)[0].strip()
                         for item in (provides or "").split(",")
                         if item.strip() and re.split(r"[(\[=]", item)[0].strip()],
            "repo": "",                                  # apt-cache policy 每包一次，不值得
            "install_date": format_install_time(list_paths.get(bare, "")),
        })

    required, optional = _reverse_index(packages)
    for pkg in packages:
        pkg["depends"] = pkg.pop("depends_raw")
        pkg["optional_for"] = sorted(set(optional.get(pkg["name"], ())))
        pkg["required_by"] = sorted(set(required.get(pkg["name"], ())))
        pkg.pop("recommends_raw", None)

    packages.sort(key=lambda item: item["name"])
    return [normalize_package(pkg) for pkg in packages]


def read_list_file(name: str) -> list[str]:
    """包名 -> 安装的文件列表（读 dpkg 的 .list，比 dpkg -L 快且不需要子进程）。"""
    if not name:
        return []
    for candidate in (name, name.split(":")[0]):
        for suffix in ("", ":amd64", ":i386", ":arm64"):
            path = os.path.join(INFO_DIR, "%s%s.list" % (candidate, suffix))
            try:
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    files = []
                    for line in fh:
                        line = line.strip().lstrip("/")
                        if not line or line == ".":
                            continue
                        files.append("/" + line)
                    return files
            except OSError:
                continue
    return []


def _desktop_entry_info(path: str) -> dict:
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


def scan_info_dir():
    """扫 /var/lib/dpkg/info/*.list：返回 (图标, 桌面应用集合, 图标索引, 显示名)。"""
    icons, desktop, index, names = {}, set(), {}, {}
    desktops = {}
    for name, path in _list_paths().items():
        try:
            fh = open(path, encoding="utf-8", errors="ignore")
        except OSError:
            continue
        with fh:
            for line in fh:
                line = line.strip().lstrip("/")
                if not line:
                    continue
                if line.startswith("usr/share/applications/") and line.endswith(".desktop"):
                    info = _desktop_entry_info("/" + line)
                    base = os.path.basename(line)[: -len(".desktop")]
                    desktops.setdefault(name, []).append((base, info))
                elif line.endswith(ICON_EXTS) and any(hint in line for hint in ICON_DIR_HINTS):
                    base = os.path.basename(line)
                    index.setdefault(os.path.splitext(base)[0], "/" + line)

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


def db_fingerprint():
    """指纹：.list 文件数 + 最新 mtime + status 文件大小/mtime。装/卸/升级都会变。"""
    try:
        entries = os.listdir(INFO_DIR)
    except OSError:
        return [0, 0, 0, 0]
    newest = 0
    for entry in entries:
        try:
            newest = max(newest, int(os.path.getmtime(os.path.join(INFO_DIR, entry))))
        except OSError:
            continue
    try:
        stat = os.stat(STATUS_FILE)
        status = [stat.st_size, int(stat.st_mtime)]
    except OSError:
        status = [0, 0]
    return [len(entries), newest] + status


def read_db_cache(fingerprint):
    try:
        with open(APT_CACHE_FILE, encoding="utf-8") as fh:
            cached = json.load(fh)
    except (OSError, ValueError):
        return None
    if cached.get("version") != APT_CACHE_VERSION or cached.get("fp") != fingerprint:
        return None
    return {"packages": cached["packages"], "icons": cached["icons"],
            "desktop": set(cached["desktop"]), "index": cached.get("index", {}),
            "names": cached.get("names", {})}


def write_db_cache(fingerprint, packages, icons, desktop, index, names=None):
    try:
        os.makedirs(CACHE_HOME, exist_ok=True)
        tmp = APT_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": APT_CACHE_VERSION, "fp": fingerprint, "packages": packages,
                       "icons": icons, "desktop": sorted(desktop), "index": index,
                       "names": names or {}}, fh)
        os.replace(tmp, APT_CACHE_FILE)
    except OSError:
        pass


# ---------------------------------------------------------------- 后端


class AptBackend(PackageBackend):
    """apt / dpkg（Debian / Ubuntu / Mint / Kali / deepin / 派系发行版）。"""

    id = "apt"
    display_name = "apt"
    force_program = DPKG

    def package_page(self, name):
        return "https://packages.debian.org/search?searchon=names&keywords=" + name

    def __init__(self):
        self.program = APT_GET
        self._cache = None

    @classmethod
    def detect(cls):
        return (shutil.which("dpkg-query") is not None
                and os.path.isdir(INFO_DIR)
                and shutil.which("apt-get") is not None)

    def version(self):
        try:
            result = subprocess.run([APT_GET, "--version"], capture_output=True,
                                    text=True, timeout=5, env=LC_ENV)
        except (OSError, subprocess.SubprocessError):
            return ""
        first = (result.stdout or "").strip().splitlines()
        return first[0].strip() if first else ""

    # ---- 数据 ----

    def fetch(self):
        fingerprint = db_fingerprint()
        cached = read_db_cache(fingerprint)
        if cached and cached.get("packages"):
            apply_display_names(cached["packages"], cached.get("names", {}))
            for pkg in cached["packages"]:
                normalize_package(pkg)
            self._cache = cached
            return cached

        packages = load_packages()
        icons, desktop, index, names = scan_info_dir()
        apply_display_names(packages, names)
        packages = [normalize_package(pkg) for pkg in packages]
        payload = {"packages": packages, "icons": icons, "desktop": desktop,
                   "index": index, "names": names}
        write_db_cache(fingerprint, packages, icons, desktop, index, names)
        self._cache = payload
        return payload

    def package_files(self, name):
        files = read_list_file(name)
        if files:
            return files
        try:
            result = subprocess.run([DPKG, "-L", name], capture_output=True,
                                    text=True, env=LC_ENV)
        except OSError:
            return []
        if result.returncode != 0:
            return []
        return [line for line in result.stdout.splitlines() if line.startswith("/")]

    def owner(self, path):
        try:
            result = subprocess.run([DPKG, "-S", path], capture_output=True,
                                    text=True, env=LC_ENV)
        except OSError:
            return None
        if result.returncode != 0:
            return None
        first = result.stdout.strip().splitlines()
        return first[0] if first else None

    def core_packages(self):
        essential = set(CORE_PKGS)
        try:
            result = subprocess.run(
                [DPKG_QUERY, "-W", "-f", "${binary:Package}\x1f${Essential}\n"],
                capture_output=True, text=True, env=LC_ENV)
            for line in result.stdout.splitlines():
                name, _, flag = line.partition(FIELD_SEP)
                if flag.strip().lower() == "yes":
                    essential.add(name.split(":")[0])
        except (OSError, subprocess.SubprocessError):
            pass
        return essential

    # ---- 卸载 ----

    def remove_options(self):
        return [
            RemoveOption("autoremove", "删依赖 (--autoremove)",
                         "删除不再被需要的自动安装包；注意这也会清掉历史上遗留的孤儿包",
                         "--autoremove 清掉所有不再被需要的自动安装包（不止本次卸载带出的）", True),
            RemoveOption("purge", "purge（删配置）",
                         "apt purge 连同配置文件一起删；不勾选则保留配置",
                         "purge 删除配置文件；不勾选则配置保留", False),
        ]

    def remove_argv(self, names, options):
        argv = ["purge" if "purge" in options else "remove", "-y"]
        if "autoremove" in options:
            argv.append("--autoremove")
        argv.extend(DPKG_QUIET)
        return argv + list(names)

    def force_argv(self, names):
        """强制卸载走 dpkg（apt 不允许破坏依赖）。"""
        return ["--remove", "--force-depends"] + list(names)

    def orphan_names(self):
        """孤儿包 = 自动安装、且没有任何已安装包依赖 / 推荐它。"""
        packages = (self._cache or {}).get("packages") or []
        if not packages:
            self._cache = self.fetch()
            packages = self._cache.get("packages", [])
        orphans = []
        for pkg in packages:
            if pkg.get("explicit"):
                continue
            if pkg.get("required_by") or pkg.get("optional_for"):
                continue
            orphans.append(pkg["name"])
        return sorted(orphans)

    def remove_note(self, options):
        notes = []
        if "purge" not in options:
            notes.append("未勾选 purge：/etc 下的配置文件会保留（重新安装时还会用上）。")
        if "autoremove" in options:
            notes.append("勾选了 --autoremove：所有不再被需要的自动安装包都会被删（比 pacman 的 -Rs 范围更宽，"
                         "会把历史遗留的孤儿包一起清掉）。")
        return notes

    def leftover_extra(self, output):
        """apt/dpkg 删除失败留下的目录会打印 'directory not empty so not removed'。"""
        paths = set()
        for match in re.finditer(r"directory '(/[^']+)' not empty so not removed", output or ""):
            paths.add(match.group(1))
        for match in re.finditer(r"cannot remove '(/[^']+)'", output or ""):
            paths.add(match.group(1))
        return [(path, "system" if path.startswith(("/etc", "/usr", "/var", "/opt")) else "user")
                for path in sorted(paths)]
