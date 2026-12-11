# 后端与扩展性检查

> 结论先行：目前代码**只实现 pacman 后端**（代码已按 core/backends/ui 拆包，但后端接口还没抽象）。要接 apt / dnf，需要先把
> pacman 知识收进一个后端类，再把 UI 里的卸载选项改成由后端声明。下面是现状审计、
> 建议接口，以及 pacman → apt 的逐项映射（含两个真正的坑）。

## 1. 现状：pacman 知识散落在哪

| 位置（pa_uninstaller/…） | 作用 | 换成别的包管理器要替换什么 |
|---|---|---|
| `PACMAN` / `RM` / `PKEXEC` / `RUN0` / `SUDO` 常量 | 工具路径探测 | 命令名（`apt-get`、`dnf`）与子命令差异 |
| `load_packages()` | 解析 `LC_ALL=C pacman -Qi` 的 12 个字段 | 列表来源：`dpkg-query -W -f=...`、`dnf list` |
| `LOCAL_DB` + `local_db_index()` + `package_files()` | 直接读 `/var/lib/pacman/local/<pkg>/files` | apt：`/var/lib/dpkg/info/<pkg>.list`；或 `dpkg -L` |
| `_scan_local_db_uncached()` | 从包内 `usr/share/applications/*.desktop` 判定「桌面应用」、收集图标名 | 机制通用，只是数据来源要换 |
| `_db_fingerprint()` | 本地库「条目数 + 最新 mtime」做缓存指纹 | apt：`/var/lib/dpkg/status` + `/var/lib/dpkg/info` 的 mtime |
| `package_owner()` | `pacman -Qo <path>`（残留清理前校验归属） | apt：`dpkg -S <path>` |
| `scan_leftovers()` | 通用路径模板 + **`.pacsave` 正则**（pacman 专有） | `.pacsave` 只在 pacman 存在；apt 用 `--purge` 语义 |
| `CORE_PKGS` | 删了会炸系统的包集合 | 每个发行版不同（apt：`libc6`、`dpkg`、`systemd`…） |
| `current_flags()` / `confirm()` / `_do_remove()` | `-Rs` / `-n` / `-Rc`、`--noconfirm`，强删 `-Rdd` | apt 没有一一对应（见下） |
| `clean_orphans()` | `pacman -Qtdq` | apt：`apt-get autoremove --dry-run` 解析 |
| UI 文案 | “pacman 会拒绝删除”等 | 应改成后端提供的说明 |

好消息：**GUI 层本身是通用的**——列表/排序/搜索/勾选/详情/右键菜单/残留对话框都不含 pacman 逻辑，
它们只消费「包的字典列表」和「一个 argv」。

## 2. 建议的接口（设计稿，尚未实现）

```python
Package = dict  # name, version, size, desc, explicit, repo, install_date,
                # depends, required_by  —— 缺的字段填 None，UI 自动隐藏/显示 “—”

class PackageBackend:
    id: str                     # "pacman" / "apt" / "dnf"
    display_name: str           # "pacman"（用于 UI 文案）

    def available(self) -> bool: ...
    def list_packages(self) -> list[Package]: ...
    def package_files(self, name) -> list[str]: ...
    def desktop_entries(self, name) -> list[str]: ...      # 用于「桌面应用」判定 + 图标
    def fingerprint(self) -> list: ...                     # 缓存失效判断
    def owner(self, path) -> str | None: ...               # dpkg -S / pacman -Qo

    # 卸载：选项由后端声明，UI 动态渲染复选框
    def remove_options(self) -> list[dict]: ...            # flag/label/tooltip/default
    def remove_argv(self, names, options) -> list[str]: ...
    def force_argv(self, names) -> list[str]: ...
    def orphans(self) -> list[str]: ...
    def leftover_paths(self, names, output) -> list[tuple[str, str]]: ...
    def core_packages(self) -> set[str]: ...
    def remove_note(self) -> str: ...                      # 确认框里的后端专属说明
```

UI 侧改动点：`current_flags()` 改成遍历 `backend.remove_options()` 生成复选框；
`scan_leftovers()` 里的 `.pacsave` 正则挪进后端；`CORE_PKGS`、确认框文案从后端取。

## 3. pacman → apt 逐项映射

| 能力 | pacman 来源 | apt 对应 | 差距 / 风险 |
|---|---|---|---|
| 包列表 | `pacman -Qi` | `dpkg-query -W -f='${Package}\t${Version}\t${Installed-Size}\t${binary:Summary}\t${db:Status-Abbrev}\n'` | 需过滤 `ii ` 状态；`apt list --installed` 输出是给人看的，不建议解析 |
| 安装大小 | `Installed Size` | `${Installed-Size}`（KiB） | 单位换算即可 |
| **安装日期** | `Install Date` | **dpkg/apt 没有这个字段** | 只能拿 `dpkg -L` 文件 mtime 粗估，或该列留空 |
| 显式 / 依赖 | `Install Reason` | `apt-mark showmanual` / `showauto` | 语义接近 |
| **依赖它（Required By）** | `pacman -Qi` 自带 | 无直接字段：`apt-cache rdepends`（每包一次，慢）或自己由 `${Depends}` 建反向索引 | 这是第二个坑：要么慢，要么自己算（忽略版本约束/虚拟包会有误差） |
| 仓库 | `Installed From` | `apt-cache policy`（每包一次） | 建议留空或只对选中行懒查询 |
| 卸载 | `-R`（+ `-s`/`-n`/`-c`） | `apt-get remove -y`；`--purge` 对应 `-n` | 没有 `-Rs` 等价物：需要 `remove` 后再 `autoremove`；`-Rc` 无对应 |
| 强制卸载 | `-Rdd` | `dpkg --remove --force-depends` | 语义不同，要单独文案 |
| 孤儿包 | `pacman -Qtdq` | `apt-get -y autoremove --dry-run` | 需要解析 “The following packages will be REMOVED” |
| 文件列表 | 本地库 `files` | `dpkg -L <pkg>` | 直接可用 |
| 归属校验 | `pacman -Qo` | `dpkg -S <path>` | 直接可用 |
| 缓存指纹 | 本地库目录 mtime | `/var/lib/dpkg/status` + `/var/lib/dpkg/info` mtime | 可行 |
| 桌面应用判定 | 包内 `usr/share/applications/*.desktop` | `dpkg -L` 同样能列出 | 通用 |
| 提权 | `pkexec pacman ...` | `pkexec env DEBIAN_FRONTEND=noninteractive apt-get ...` | 需要多传环境变量、`-y` 免交互 |

## 4. 其它后端备注

- **dnf / rpm**：`rpm -qa --qf '%{NAME}\t%{VERSION}\t%{SIZE}\t%{INSTALLTIME}\t%{SUMMARY}\n'`
  字段最全（**有安装时间**），依赖用 `dnf repoquery --installed --whatrequires`；卸载 `dnf remove -y`。
- **zypper**：`zypper --xmlout se -i` 可解析，卸载 `zypper rm -y`。
- **flatpak / snap**：另一层语义（用户级安装、沙箱路径、无 `-Rs`），建议单独后端而不是塞进系统后端。

## 5. 接 apt 的工作量与顺序

1. 抽后端（把第 1 节的函数搬进 `backends/pacman.py`，UI 只依赖接口）——约 150 行移动，风险低；
2. UI 卸载选项改为后端声明——约 80–120 行；
3. 写 `backends/apt.py`——约 250–350 行（含 `autoremove` 二次调用、`apt-mark` 解析、`dpkg -S/-L`）；
4. 逐项补测试：列表字段、桌面应用集合、卸载 argv、孤儿包、残留。

**主要风险不在架构，而在数据**：apt 没有「安装日期」，`required_by` 要么慢要么不精确。
如果目标只是「在 Debian 系上也能用得舒服」，可以接受这两列留空；如果要和 pacman 版体验一致，
就得为 apt 单独做反向依赖索引（一次全量解析，约 1–2 秒，可放后台线程 + 缓存）。

---

## 6. 当前预留情况（检查结论）

拆包之后，**数据层已经隔离，UI 层仍直接依赖 pacman**。按「接一个新后端需要改哪里」逐项核对：

| 能力 | 现状 | 位置 |
|---|---|---|
| 包列表 / 字段 | ✅ 已隔离成 `list_packages()` 返回统一字典（name/version/size/desc/explicit/repo/install_date/depends/required_by/optional_for/provides） | `backends/pacman.py` |
| 本地库扫描、桌面应用判定、图标名 | ✅ 已隔离，返回值统一（icons/desktop/index） | `backends/pacman.py` |
| 缓存指纹与缓存读写 | ⚠️ 接口形态已固定（fingerprint → payload），但实现写死 pacman 库路径 | `backends/pacman.py` |
| 归属查询 `owner(path)` | ⚠️ 逻辑在 backend 里，但 UI 直接 `from ..backends.pacman import package_owner` | `ui/main_window.py` |
| 包文件列表 `package_files()` | ⚠️ 同上，UI 直接 import | `ui/main_window.py` |
| 卸载命令与参数 | ❌ UI 里写死 `-Rs/-n/-Rc`、强删 `-Rdd`、`--noconfirm` | `ui/main_window.py:current_flags/force_remove` |
| 孤儿包 | ❌ UI 里直接 `subprocess.run([PACMAN, "-Qtdq"])` | `ui/main_window.py:clean_orphans` |
| 核心包名单 | ❌ UI 直接 import `CORE_PKGS` | `ui/main_window.py:confirm` |
| `.pacsave` 残留识别 | ❌ UI 里用正则从输出里刮 `.pacsave` | `ui/main_window.py:_do_remove` |
| 界面文案 | ❌ 关于页写死「当前后端 pacman」；确认框写「pacman 会拒绝删除」 | `ui/dialogs.py`、`ui/main_window.py` |
| 启动检查 | ❌ `app.py` 里写死 `shutil.which("pacman")` 与错误文案 | `app.py` |
| 后台加载线程 | ⚠️ 直接调用 pacman 的 `load_packages/scan_local_db/read_db_cache` | `core/workers.py` |

**结论**：数据层（列表、桌面应用、图标、缓存、文件、归属）预留充足，UI 层还差一层 `Backend` 对象。
按第 5 节的顺序做「抽接口 + 卸载选项后置声明」即可，estimate 仍是 150–200 行改动，不需要动模型/图标/对话框结构。

具体缺口（接 apt 前必须补）：

1. `PackageBackend` 对象化，替换 UI 里的 `from ..backends.pacman import ...`；
2. `remove_options()` 返回 `[{flag,label,tooltip,default}]`，UI 按它渲染复选框（当前是三个写死的 QCheckBox）；
3. `remove_argv(names, options)` / `force_argv(names)` / `orphans()`；
4. `remove_note()` 与 `backend.display_name` 用于确认框和关于页文案；
5. `leftover_extra(output)` 把 `.pacsave` 解析从 UI 挪回后端；
6. `app.py` 用 `detect_backend()` 代替 `shutil.which("pacman")`。
