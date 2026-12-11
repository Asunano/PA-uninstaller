<div align="center">

# PA-uninstaller

**面向 Arch 系的图形化软件卸载器**

查清楚装了哪些包、多大、被谁依赖，再让 `pacman` 干净地删掉。

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PyQt5](https://img.shields.io/badge/UI-PyQt5-41CD52?logo=qt&logoColor=white)](https://pypi.org/project/PyQt5/)
[![Arch Linux](https://img.shields.io/badge/OS-Arch%20%2F%20CachyOS%20%2F%20Manjaro-1793D1?logo=archlinux&logoColor=white)](https://archlinux.org/)
[![pacman](https://img.shields.io/badge/backend-pacman-1793D1)](https://wiki.archlinux.org/title/pacman)
[![Release](https://img.shields.io/github/v/release/Asunano/PA-uninstaller?color=blue)](https://github.com/Asunano/PA-uninstaller/releases)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[为什么](#为什么是-pa-uninstaller) · [特性](#特性) · [架构](#架构) · [安装](#安装) · [使用](#使用) · [后端](#后端) · [开发](#从源码运行) · [文档](#文档)

</div>

<div align="center">
  <img src="docs/screenshot.png" alt="PA-uninstaller 主界面" width="860">
</div>

---

## 为什么是 PA-uninstaller

Arch 系卸载软件包的标准做法是 `pacman -Rns <包名>`。命令本身没有问题，问题在于**执行之前**：包名要靠记忆或 `pacman -Q | grep`，大小、安装日期、反向依赖要一条条 `pacman -Qi` 去翻，删完还剩哪些配置要再跑一遍 `find`。

现成的图形前端（Octopi、pamac）确实存在，但它们都是“全功能包管理器”：需要拉 `qtermwidget`、`qt-sudo`、`libpamac-full`、`vala`、`cmake` 之类一长串依赖，为了卸载而安装它们并不划算。

PA-uninstaller 只做一件事：**把卸载前需要判断的信息和卸载后的收尾放到一个窗口里**。它不实现自己的删除逻辑，最终执行的仍然是 `pacman`：

- 依赖检查、事务冲突、`.pacsave` 备份策略全部沿用 pacman 的语义；
- 提示和错误来自 pacman 原文，不是二次翻译；
- 提权走系统 polkit，密码不经过本程序。

取舍同样明确：

- **做**：包列表与筛选、详情、批量勾选、卸载参数、孤儿包、卸载后残留扫描、多后端接口。
- **不做**：仓库同步、系统升级、AUR 构建、Flatpak/Snap 管理——这些交给 `pacman -Syu`、AUR helper 和各自的工具。

## 特性

### 1. 默认只显示桌面应用

`pacman -Q` 在本机返回 1694 个包，其中绝大多数是库和构建依赖。默认视图按包内 `.desktop` 判定图形程序（`Type=Application`、非 `NoDisplay`/`Hidden`、非 `Terminal=true`），本机为 59 个；切到「全部包」可以看到完整的 1694 项。

筛选器：`桌面应用` / `全部包` / `仅显式安装` / `仅依赖`。搜索匹配包名与描述，多关键词以空格分隔。

### 2. 删之前先看清

选中任意一行，详情面板给出：版本、仓库、安装大小、安装时间、**依赖它的包**（红色表示别的软件仍在使用，正常卸载会被 pacman 拒绝）、依赖、提供的虚拟包。

列表列：包名、版本、大小、安装日期、类型（显式/依赖）、描述。表头可点击排序。

### 3. 卸载流程可核对

- 三个选项对应 pacman 语义：`-Rs` 顺带删除不再被需要的依赖（默认开）、`-n` 直接删除配置文件而不留 `.pacsave`、`-Rc` 级联删除（危险）。
- 确认框里打印将要执行的完整命令，并对核心包、被依赖包给出红色提示。
- 执行时附带 `--noconfirm`：确认已经在对话框里做过，pacman 不会在无人值守的 stdin 上等待 `[Y/n]`。
- 输出窗口流式显示 pacman 原文，事务进行中禁止关闭；失败可直接「复制命令」到终端用 `sudo` 重跑。

### 4. 卸载后清理残留

删除完成后可选择扫描残留：

- 通用路径模板：`~/.config/<包名>`、`~/.cache/<包名>`、`/etc/<包名>`、`/opt/<包名>`、`/usr/{lib,share}/<包名>` 等；
- 后端报告的额外残留：pacman 输出中的 `.pacsave` 备份；
- 删除前先以 `pacman -Qo` 校验归属，仍被其他包使用的路径直接跳过；
- 用户目录直接删除，系统目录再次走授权；被删清单可逐项取消。

### 5. 为日常使用优化过的响应速度

| 操作 | 实测（1694 个包） |
|---|---|
| 冷启动到列表可用 | 0.6 s（`pacman -Qi` 334 ms + 扫描本地库 150 ms + 写缓存） |
| 热启动到列表可用 | 58 ms（本地库解析结果整体缓存） |
| 搜索每按一键 | 1–3 ms |
| 点击表头排序 | 1.1 ms（C 层 `sorted(key=)` 重排模型） |
| 勾选一行 → 状态栏刷新 | 0.01 ms（增量计数） |

缓存位于 `~/.cache/pa-uninstaller/localdb.json`，指纹为「本地库条目数 + 最新 mtime」，安装、升级、卸载后自动失效重建。

### 6. 界面随屏幕缩放

所有尺寸由一个缩放系数派生：屏幕可用宽度 / 1700，钳制在 0.9–1.45。

| 屏幕宽 | 系数 | 行高 / 控件高 | 字号 |
|---|---|---|---|
| 1366 | 0.90 | 29 px | 9.0 pt |
| 1920 | 1.13 | 36 px | 11.3 pt |
| 2560+ | 1.45 | 46 px | 14.5 pt |

输入框、下拉框、按钮统一高度；窗口默认约占屏幕 58% × 66%，最小 620 × 400；窄窗口下按 1000 / 880 / 740 逐级隐藏次要列，包名与描述始终保留。表头左对齐并预留排序箭头宽度，切换排序列时文字位置不动，滚动位置与当前行也会保留。

### 7. 后端接口

卸载参数、孤儿包、核心包、残留解析都由 `PackageBackend` 提供，UI 只消费接口。当前实现为 pacman；新增 apt / dnf 只需在 `backends/` 下新增一个文件并登记，不需要改动列表、模型、图标、对话框或提权逻辑。

## 架构

```text
                    ┌──────────────────────────────┐
                    │           ui/                │
                    │  主窗口 · 表格模型 · 对话框   │
                    └──────────────┬───────────────┘
                                   │  只依赖接口
                    ┌──────────────▼───────────────┐
                    │      backends/base.py        │
                    │  PackageBackend / Option     │
                    └──────────────┬───────────────┘
                                   │
        ┌──────────────────────────┼──────────────────────────┐
        ▼                          ▼                          ▼
┌───────────────┐        ┌─────────────────┐        ┌───────────────┐
│ backends/     │        │ core/workers.py │        │ core/         │
│ pacman.py     │◀───────│ 后台加载/预热    │        │ 格式化、提权   │
│ -Qi 解析/缓存  │        └─────────────────┘        │ 路径、缩放     │
└───────┬───────┘                                   └───────────────┘
        │
        ▼
   pacman · /var/lib/pacman · pkexec
```

技术基线：

| 层 | 选择 |
|---|---|
| 语言 | Python 3.9+，单进程，无第三方运行时框架 |
| UI | PyQt5（Qt Widgets），`QAbstractTableModel` + `QSortFilterProxyModel` |
| 数据 | `LC_ALL=C pacman -Qi` 一次性解析；本地库直接读取；JSON 缓存 |
| 提权 | `pkexec` → `run0` → 免密 `sudo` → 终端兜底 |
| 图标 | 主题探测（KDE/GTK/gsettings）+ PNG 优先 + SVG 经 `rsvg-convert` 光栅化 |
| 发布 | GitHub Actions：测试、zipapp 与源码包，tag 触发 Release |

## 安装

### 环境要求

| 项 | 要求 |
|---|---|
| 系统 | Arch Linux / CachyOS / Manjaro / EndeavourOS |
| 运行时 | `python`（3.9+）、`python-pyqt5` |
| 授权 | `polkit` + 桌面认证代理（KDE/GNOME 自带） |
| 可选 | `librsvg`（SVG 图标转换）、`inkscape` 或 ImageMagick（备用光栅化） |

### 方式一：仓库内安装（推荐）

```bash
git clone https://github.com/Asunano/PA-uninstaller.git
cd PA-uninstaller
./install.sh
```

安装脚本把启动器写入 `~/.local/bin/pa-uninstaller`、菜单项写入 `~/.local/share/applications/pa-uninstaller.desktop`，并在安装前检查 `python3`、`PyQt5` 与图形会话，缺失时给出明确提示。

### 方式二：发布包

在 [Releases](https://github.com/Asunano/PA-uninstaller/releases) 下载 `pa-uninstaller-vX.Y.Z.pyz`：

```bash
chmod +x pa-uninstaller-vX.Y.Z.pyz
./pa-uninstaller-vX.Y.Z.pyz
```

zipapp 需要系统已安装 `python-pyqt5`；也可以解压源码包后执行 `./install.sh`。

### 安装脚本不会做的事

不安装包、不改 `pacman.conf`、不添加 polkit 规则、不动仓库与镜像配置。卸载本程序只需删除启动器、桌面项与 `~/.cache/pa-uninstaller`。

## 使用

| 操作 | 说明 |
|---|---|
| 搜索 | 包名或描述，空格分隔多个关键词；`Ctrl+F` 聚焦 |
| 筛选 | 桌面应用 / 全部包 / 仅显式安装 / 仅依赖 |
| 勾选 | 点击复选框，或双击整行；`全选` 作用于当前筛选结果 |
| 详情 | 单击一行查看依赖关系与安装信息 |
| 右键 | 卸载、强制卸载、打开安装目录、查看包内文件、复制包名、打开 Arch 包页面、导出 CSV |
| 孤儿包 | 等价于 `pacman -Qtdq` 后批量 `-Rns` |
| 关于 | 版本、运行环境、仓库地址、检查更新 |

卸载选项：

| 选项 | pacman 参数 | 默认 |
|---|---|---|
| 删依赖 | `-Rs` | 开 |
| 删配置 | `-n` | 关（默认保留 `.pacsave`） |
| 级联 | `-Rc` | 关，危险 |

快捷键：`Ctrl+F` 搜索、`Ctrl+R` 刷新、`Ctrl+Enter` 卸载选中。

## 后端

当前仅实现 pacman。接口定义在 `pa_uninstaller/backends/base.py`：

```python
class PackageBackend(abc.ABC):
    id: str; display_name: str; program: str

    @classmethod
    def detect(cls) -> bool: ...
    def version(self) -> str: ...
    def fetch(self) -> dict: ...          # packages / icons / desktop / index

    def package_files(self, name) -> list[str]: ...
    def owner(self, path) -> str | None: ...
    def core_packages(self) -> set[str]: ...

    def remove_options(self) -> list[RemoveOption]: ...
    def remove_argv(self, names, options) -> list[str]: ...
    def force_argv(self, names) -> list[str]: ...
    def orphan_names(self) -> list[str]: ...

    def remove_note(self, options) -> list[str]: ...      # 可选
    def leftover_extra(self, output) -> list[tuple[str, str]]: ...  # 可选
```

接入新后端的步骤、包字段约定，以及 pacman → apt 的逐项映射（含 apt 没有安装日期、`required_by` 需要自建索引两个已知限制）见 [`docs/BACKENDS.md`](docs/BACKENDS.md)。

## 从源码运行

```bash
python3 pa-uninstaller            # 源码入口
python3 -m pa_uninstaller         # 等价
python3 pa-uninstaller --check    # 不打开界面，输出后端与包数量
python3 -m unittest discover -s tests
```

## 项目结构

```text
pa-uninstaller                  源码入口
pa_uninstaller/
├── app.py                      QApplication、缩放、启动
├── updates.py                  GitHub 更新检查
├── core/                       格式化、缩放、提权、路径、线程
├── backends/                   base.py 接口 + pacman.py 实现
└── ui/                         模型、图标、对话框、主窗口
pa-uninstaller.desktop          菜单项模板
install.sh                      用户级安装脚本
docs/BACKENDS.md                后端接口与 apt 映射
.github/workflows/              CI 与 tag 触发的 Release
LICENSE                         MIT
```

## 发布

1. 修改 `pa_uninstaller/__init__.py` 中的 `APP_VERSION`；
2. `git tag vX.Y.Z && git push origin vX.Y.Z`；
3. `Release` workflow 会校验 tag、运行测试、构建 `pa-uninstaller-vX.Y.Z.pyz` 与源码包，并创建 Release。

## 已知限制

- 仅支持 pacman 后端，暂未实现 apt / dnf；
- 需要系统 PyQt5，未打包为独立二进制；
- 「桌面应用」判定依赖包内 `.desktop`，个别发行版打包方式不同可能漏判；
- `-Rc` 级联删除会连带删除依赖这些包的其他软件，仅建议在理解后果时使用。

## 文档

- [`docs/BACKENDS.md`](docs/BACKENDS.md)：后端接口、字段映射、接入 apt 的步骤与风险。

## 许可

本项目采用 [MIT 许可证](LICENSE)。
