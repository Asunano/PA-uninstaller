# 后端接口与扩展性

> 现状（v1.3.0）：后端接口**已实现**，pacman 与 apt/dpkg 两个后端都已落地。
> 抽象在 `pa_uninstaller/backends/base.py`；实现见 `backends/pacman.py`、
> `backends/apt.py`；UI 不直接引用任何包管理器符号，卸载参数、孤儿包、核心包、
> 残留解析全部由后端提供。`BACKENDS` 元组的顺序即探测优先级（pacman 先，apt 后）。

## 1. 接口

```python
class PackageBackend(abc.ABC):
    id: str                  # "pacman" / "apt"
    display_name: str        # 给 UI 显示
    program: str             # 实际执行的文件，如 /usr/bin/pacman

    @classmethod
    def detect(cls) -> bool: ...          # 本机是否可用
    def version(self) -> str: ...         # 关于页显示
    def fetch(self) -> dict: ...          # {packages, icons, desktop, index}

    def package_files(self, name) -> list[str]: ...
    def owner(self, path) -> str | None: ...
    def core_packages(self) -> set[str]: ...

    def remove_options(self) -> list[RemoveOption]: ...
    def remove_argv(self, names, options) -> list[str]: ...
    def force_argv(self, names) -> list[str]: ...
    def orphan_names(self) -> list[str]: ...

    # 可选钩子
    def remove_note(self, options) -> list[str]: ...
    def leftover_extra(self, output) -> list[tuple[str, str]]: ...
```

`RemoveOption(key, label, tooltip, hint, default)` 描述一个卸载复选框；UI 完全按它渲染，
后端按选中的 key 决定实际参数，所以 apt 的 `--purge` / `autoremove` 不需要改 UI。

包字典的基础字段：

```
name, version, size(bytes), desc, explicit(bool), repo,
install_date(可空字符串), depends, required_by, optional_for, provides
```

`normalize_package()` 会补齐 `search_text / size_text / date_short / kind_text / sort_keys`，
所以新后端只填基础字段也能直接跑（缺 `install_date` 会显示 “—”，排序仍可用）。

## 2. 加一个后端要做的

1. 新建 `pa_uninstaller/backends/apt.py`，继承 `PackageBackend`；
2. 实现 `detect / fetch / package_files / owner / core_packages / remove_options /
   remove_argv / force_argv / orphan_names`；
3. 需要的话覆盖 `remove_note()`（确认框说明）和 `leftover_extra()`（`.pacsave` 之类）；
4. 在 `backends/__init__.py` 的 `BACKENDS` 里加一行；
5. 加对应测试（参考 `tests/test_backends.py`，不依赖真实命令）。

UI、模型、图标、缓存、线程、提权、残留对话框都不需要改。

## 3. pacman → apt 逐项映射

| 能力 | pacman 来源 | apt 对应 | 差距 / 风险 |
|---|---|---|---|
| 包列表 | `pacman -Qi` | `dpkg-query -W -f='${Package}\t${Version}\t${Installed-Size}\t${binary:Summary}\t${db:Status-Abbrev}\n'` | 过滤 `ii ` 状态；别解析 `apt list --installed` |
| 安装大小 | `Installed Size` | `${Installed-Size}`（KiB） | 换算即可 |
| **安装日期** | `Install Date` | **dpkg/apt 没有** | 只能留空（UI 显示 “—”）或用文件 mtime 粗估 |
| 显式 / 依赖 | `Install Reason` | `apt-mark showmanual` / `showauto` | 语义接近 |
| **依赖它（required_by）** | `pacman -Qi` 自带 | 无直接字段：`apt-cache rdepends`（每包一次）或自行建反向索引 | 自算约 1–2 秒，可缓存到后台；忽略版本约束会有误差 |
| 仓库 | `Installed From` | `apt-cache policy` | 每包一次调用，建议留空或懒查询 |
| 卸载 | `-R/-Rs/-n/-Rc` | `apt-get remove -y`；`--purge` 对应 `-n` | 没有 `-Rs` 等价物，需 `remove` + `autoremove` 两步；`-Rc` 无对应 |
| 强制卸载 | `-Rdd` | `dpkg --remove --force-depends` | 语义不同，文案由后端给 |
| 孤儿包 | `pacman -Qtdq` | `apt-get -y autoremove --dry-run` 解析 | 需要解析 “The following packages will be REMOVED” |
| 文件列表 | 本地库 `files` | `dpkg -L <pkg>` | 直接可用 |
| 归属校验 | `pacman -Qo` | `dpkg -S <path>` | 直接可用 |
| 缓存指纹 | 本地库目录 mtime | `/var/lib/dpkg/status` + `/var/lib/dpkg/info` mtime | 可行 |
| 桌面应用判定 | 包内 `usr/share/applications/*.desktop` | `dpkg -L` 同样能列出 | 通用 |
| 提权 | `pkexec pacman …` | `pkexec env DEBIAN_FRONTEND=noninteractive apt-get …` | 需要环境变量 + `-y` |

## 4. 其它后端

- **dnf / rpm**：`rpm -qa --qf '%{NAME}\t%{VERSION}\t%{SIZE}\t%{INSTALLTIME}\t%{SUMMARY}\n'`
  字段最全（**有安装时间**）；依赖用 `dnf repoquery --installed --whatrequires`；卸载 `dnf remove -y`。
- **zypper**：`zypper --xmlout se -i`；卸载 `zypper rm -y`。
- **flatpak / snap**：用户级安装、沙箱路径、无 `-Rs`，建议单独后端。

## 5. apt 后端（v1.3.0 已实现）

实现文件 `backends/apt.py`，约 400 行；全部数据来自 dpkg 本地数据库，**不调用 `apt list --installed`**。

| 数据 | 实现 |
|---|---|
| 包列表 / 大小 / 依赖 / 提供 | 一次 `dpkg-query -W -f` 调用，字段用 `\x1f`、记录用 `\x1e` 分隔（`${Description}` 里有换行，不能用行分隔） |
| 只保留已安装 | `db:Status-Abbrev` 以 `ii` 开头（`rc` 是卸载后残留配置，`un` 是未安装） |
| 显式 / 自动 | 读 `/var/lib/apt/extended_states` 的 `Auto-Installed: 1`，缺失时退回 `apt-mark showauto` |
| `required_by` / `optional_for` | 遍历全量 `Depends` / `Recommends` 建反向索引（一次 O(n)，比每包 `apt-cache rdepends` 快两个数量级） |
| 安装日期 | dpkg 不记录：用 `/var/lib/dpkg/info/<pkg>.list` 的 mtime；**mtime < 2000-01-01 视为不可信，留空**（镜像层里常是 1970） |
| 仓库 | 留空，不查 `apt-cache policy` |
| 桌面应用 / 图标 | 扫 `/var/lib/dpkg/info/*.list`，解析 `usr/share/applications/*.desktop`（与 pacman 扫本地库同构） |
| 文件列表 | 直读 `<pkg>.list`（比 `dpkg -L` 快，无子进程），失败再退回 `dpkg -L` |
| 归属校验 | `dpkg -S` |
| 核心包 | 固定集合 + `Essential: yes`（`dpkg-query` 查） |
| 卸载 | `apt-get remove -y [--autoremove]` / `purge -y`（**注意**：`--autoremove` 作用域是全系统的自动包，比 pacman `-Rs` 宽），附 `-o Dpkg::Options::=--force-confdef/--force-confold`（pkexec 下没有 TTY，防 debconf 卡住） |
| 强制卸载 | `force_program = dpkg` + `--remove --force-depends`（界面已支持 `force_program`，确认框显示的程序名也会跟着变） |
| 孤儿包 | 自算：自动安装且 `required_by` / `optional_for` 都为空（不跑 `apt-get --dry-run`） |
| 残留 | 解析 dpkg 的 `directory '...' not empty so not removed` 与 `cannot remove '...'` |

测试：`tests/test_apt.py`，23 个用例（解析函数单测 + 真实 dpkg 环境的集成自检，无 dpkg 时自动跳过）。
