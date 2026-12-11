# 后端接口与扩展性

> 现状（v1.1.0）：后端接口**已实现**。抽象在 `pa_uninstaller/backends/base.py`，
> pacman 实现在 `pa_uninstaller/backends/pacman.py`；UI 不再直接引用任何 pacman 符号，
> 卸载参数、孤儿包、核心包、残留解析全部由后端提供。加 apt 只需要新增一个文件 + 在
> `backends/__init__.py` 登记。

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

## 5. 接 apt 的工作量

接口已就绪，剩下纯粹是数据适配：

1. `backends/apt.py` 约 250–350 行（含 `autoremove` 二次调用、`apt-mark`、`dpkg -S/-L`）；
2. 测试补 30–50 行（argv 组合、状态过滤、残留解析）；
3. 主要风险在数据而非架构：**安装日期缺失**、`required_by` 要么慢要么不精确。
   如果接受这两列显示 “—”，可以直接上；要和 pacman 版体验一致就要为 apt 做反向依赖索引缓存。
