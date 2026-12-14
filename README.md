<div align="center">

# PA-uninstaller

**适用于大多数 Linux 发行版的图形化软件卸载器**

查清楚装了哪些包、多大、被谁依赖，再让 `pacman` / `apt` 干净地删掉。

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PyQt5](https://img.shields.io/badge/UI-PyQt5-41CD52?logo=qt&logoColor=white)](https://pypi.org/project/PyQt5/)
[![GTK3](https://img.shields.io/badge/UI-GTK3-7FE719?logo=gtk&logoColor=white)](https://www.gtk.org/)
[![Linux](https://img.shields.io/badge/OS-Linux-FCC624?logo=linux&logoColor=black)](https://www.kernel.org/)
[![pacman](https://img.shields.io/badge/backend-pacman-1793D1)](https://wiki.archlinux.org/title/pacman)
[![apt](https://img.shields.io/badge/backend-apt-E95420)](https://wiki.debian.org/Apt)
[![Release](https://img.shields.io/github/v/release/Asunano/PA-uninstaller?color=blue)](https://github.com/Asunano/PA-uninstaller/releases)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[为什么](#为什么是-pa-uninstaller) · [特性](#特性) · [架构](#架构) · [安装](#安装) · [使用](#使用) · [后端](#后端) · [开发](#从源码运行) · [文档](#文档)

</div>

<div align="center">
  <img src="docs/screenshot.png" alt="PA-uninstaller 主界面" width="860">
</div>

---

## 为什么是 PA-uninstaller

卸载软件包的标准做法是 `pacman -Rns <包名>`（Arch 系）或 `apt remove <包名>`（Debian 系）。命令本身没有问题，问题在于**执行之前**：包名要靠记忆或 `pacman -Q | grep`，大小、安装日期、反向依赖要一条条 `pacman -Qi` / `apt show` 去翻，删完还剩哪些配置要再跑一遍 `find`。

现成的图形前端（Octopi、pamac、Synaptic）确实存在，但它们多是"全功能包管理器"：需要拉 `qtermwidget`、`qt-sudo`、`libpamac-full`、`vala`、`cmake` 之类一长串依赖，为了卸载而安装它们并不划算。

PA-uninstaller 只做一件事：**把卸载前需要判断的信息和卸载后的收尾放到一个窗口里**。它不实现自己的删除逻辑，最终执行的仍然是系统的包管理器——Arch 系上 `pacman`，Debian 系上 `apt`/`dpkg`，启动时自动探测：

- 依赖检查、事务冲突、残留策略全部沿用包管理器自身的语义；
- 提示和错误来自 pacman / apt 原文，不是二次翻译；
- 提权走系统 polkit，密码不经过本程序。

取舍同样明确：

- **做**：包列表与筛选、详情、批量勾选、卸载参数、孤儿包、卸载后残留扫描、多后端接口。
- **不做**：仓库同步、系统升级、AUR 构建、Flatpak/Snap 管理——这些交给 `pacman -Syu` / `apt upgrade`、AUR helper 和各自的工具。

## 特性

### 1. 默认只显示桌面应用

`pacman -Q` 在本机返回 1694 个包，其中绝大多数是库和构建依赖。默认视图按包内 `.desktop` 判定图形程序（`Type=Application`、非 `NoDisplay`/`Hidden`、非 `Terminal=true`），本机为 59 个；切到「全部包」可以看到完整的 1694 项。

筛选器：`桌面应用` / `全部包` / `仅显式安装` / `仅依赖`。搜索匹配包名、应用名与描述，多关键词以空格分隔。

列表的「名称」列显示应用在 `.desktop` 里声明的名字（按 `LANG` 取本地化条目），
例如 `wechat-bin` 显示为「微信」、`linuxqq` 显示为「QQ」；悬浮提示与详情面板里仍保留真实包名。
一个包带多个 `.desktop`（如 WPS 的文字/表格/演示）时不猜主入口，直接回退到包名。

### 2. 删之前先看清

点击任意一行，底部展开详情面板（展开/收起带 180 ms 缓动，且会自动把选中行滚进可视区），内容左右分栏：左栏是版本、描述、仓库、大小、安装方式与时间、软件包主页链接；右栏是**依赖它的包**（红色表示别的软件仍在使用，正常卸载会被拒绝）、依赖、可选依赖与提供的虚拟包。面板右上角 `×` 可收起，高度可拖动并记忆。

列表列：包名、版本、大小、安装日期、类型（显式/依赖）、描述。表头可点击排序。

### 3. 卸载流程可核对

- 三个选项（pacman 后端）：`-Rs` 顺带删除不再被需要的依赖（默认开）、`-n` 直接删除配置文件而不留 `.pacsave`、`-Rc` 级联删除（危险）。apt 后端对应 `remove`/`autoremove`（默认开）与 `purge`，并附 `Dpkg::Options` 防止无人值守时 debconf 卡住；`-Rc` 无对应语义，自动禁用。
- 确认框里打印将要执行的完整命令，并对核心包、被依赖包给出红色提示。
- 执行时附带 `--noconfirm`：确认已经在对话框里做过，包管理器不会在无人值守的 stdin 上等待 `[Y/n]`。
- 输出窗口流式显示 pacman / apt 原文，事务进行中禁止关闭；失败可直接「复制命令」到终端用 `sudo` 重跑。

### 4. 卸载后清理残留

删除完成后可选择扫描残留：

- 通用路径模板：`~/.config/<包名>`、`~/.cache/<包名>`、`/etc/<包名>`、`/opt/<包名>`、`/usr/{lib,share}/<包名>` 等；
- 后端报告的额外残留：pacman 的 `.pacsave` 备份、dpkg 的 "directory not empty" 目录；
- 删除前先以 `pacman -Qo` / `dpkg -S` 校验归属，仍被其他包使用的路径直接跳过；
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

### 6. 两个前端一致的图标

工具栏的刷新/关于、详情面板的关闭按钮都是内联 SVG（刷新图标取自 Tabler Icons），
按当前主题前景色光栅化，浅色和深色主题下都不会出现“白底白图标”。GTK 的勾选框是自绘的，
选中行（蓝底）上也能看清状态。

### 7. 界面随屏幕缩放

所有尺寸由一个缩放系数派生：屏幕可用宽度 / 1700，钳制在 0.9–1.45。

| 屏幕宽 | 系数 | 行高 / 控件高 | 字号 |
|---|---|---|---|
| 1366 | 0.90 | 29 px | 9.0 pt |
| 1920 | 1.13 | 36 px | 11.3 pt |
| 2560+ | 1.45 | 46 px | 14.5 pt |

输入框、下拉框、按钮统一高度；窗口默认约占屏幕 58% × 66%，最小 620 × 400；窄窗口下按 1000 / 880 / 740 逐级隐藏次要列，包名与描述始终保留。表头左对齐并预留排序箭头宽度，切换排序列时文字位置不动，滚动位置与当前行也会保留。

### 8. 后端接口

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
| 系统 | Arch 系（pacman）：Arch / CachyOS / Manjaro / EndeavourOS<br>Debian 系（apt + dpkg）：Debian / Ubuntu / Mint / Kali / deepin |
| 运行时 | `python`（3.9+），以及下列**任一个**界面工具包：<br>`python-pyqt5`（Qt5，观感更好）<br>`python-gobject` + `gtk3`（GTK3 兜底） |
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

在 [Releases](https://github.com/Asunano/PA-uninstaller/releases) 下载对应产物：

| 产物 | 装法 | 适用 |
|---|---|---|
| `pa-uninstaller-X.Y.Z-1-any.pkg.tar.zst` | `sudo pacman -U pa-uninstaller-X.Y.Z-1-any.pkg.tar.zst` | Arch 系，系统级安装 |
| `pa-uninstaller_X.Y.Z_all.deb` | `sudo apt install ./pa-uninstaller_X.Y.Z_all.deb` | Debian / Ubuntu（pacman 后端在那边只会提示"没有受支持的后端"） |
| `pa-uninstaller-X.Y.Z.pyz` | `chmod +x` 后直接运行 | 免安装，需要 python3 + 任一界面工具包 |
| `pa-uninstaller-X.Y.Z.tar.gz` | 解压后 `./install.sh` | 用户级安装（不碰系统目录） |

包只写 `/usr/bin/pa-uninstaller`、`/usr/lib/pa-uninstaller/`、一个 `.desktop` 与文档；`pacman -R pa-uninstaller` 即可干净移除。

### 界面：Qt5 与 GTK3 双前端

两个前端共用同一套后端与核心逻辑，界面代码互不引用：

```bash
pa-uninstaller                 # 自动：有 PyQt5 用 Qt5，否则用 GTK3
pa-uninstaller --ui=qt         # 强制 Qt5
pa-uninstaller --ui=gtk        # 强制 GTK3
pa-uninstaller --check         # 不开界面，只自检后端（会打印选中的前端）
```

Qt5 与 GTK3 都缺失时启动器会明确提示该装哪个包，而不是崩在 traceback 里。

### 安装脚本不会做的事

不安装包、不改 `pacman.conf`、不添加 polkit 规则、不动仓库与镜像配置。卸载本程序只需删除启动器、桌面项与 `~/.cache/pa-uninstaller`。

## 使用

| 操作 | 说明 |
|---|---|
| 搜索 | 包名、应用名或描述，空格分隔多个关键词；`Ctrl+F` 聚焦 |
| 筛选 | 桌面应用 / 全部包 / 仅显式安装 / 仅依赖 |
| 勾选 | 点击复选框，或双击整行；`全选` 作用于当前筛选结果 |
| 详情 | 点击一行后在底部展开：左栏基础信息，右栏依赖关系；`×` 收起 |
| 右键 | 卸载、强制卸载、打开安装目录、查看包内文件、复制包名、打开软件包页面（pacman → archlinux.org，apt → packages.debian.org）、导出 CSV |
| 孤儿包 | pacman：`pacman -Qtdq` 后批量 `-Rns`；apt：自动安装且无人依赖的包，批量 `remove --autoremove` |
| 关于 | 版本、运行环境、仓库地址、检查更新、**Qt / GTK 界面切换** |

卸载选项：

| 选项 | pacman 参数 | 默认 |
|---|---|---|
| 删依赖 | `-Rs` | 开 |
| 删配置 | `-n` | 关（默认保留 `.pacsave`） |
| 级联 | `-Rc` | 关，危险 |

快捷键：`Ctrl+F` 搜索、`Ctrl+R` 刷新、`Ctrl+Enter` 卸载选中。

面板动画（Qt 与 GTK 共用同一套参数）：`--no-anim` 关闭、`--anim-ms=150` 改时长、
`--anim-interval=10` 改帧间隔；持久配置在 `~/.config/pa-uninstaller/animation.json`
（`{"enabled": true, "duration_ms": 200, "interval_ms": 8}`），「关于」页也有勾选框。
缓动曲线固定在 `core/animation.py` 的 `ease-out-cubic`，两个前端调用同一个实现。

前端选择：`--ui=qt` / `--ui=gtk` 临时指定；不带参数时读取
`~/.config/pa-uninstaller/ui`，没有配置则自动选择（Qt 优先）。「关于」里的切换按钮会写入这份配置并重启程序。

## 后端

已实现 **pacman** 与 **apt/dpkg** 两个后端，界面与逻辑完全一致；接口定义在 `pa_uninstaller/backends/base.py`：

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

| | pacman | apt / dpkg |
|---|---|---|
| 包列表 / 大小 | `pacman -Qi` | `dpkg-query -W`（一次调用，`\x1e` 分记录） |
| 显式 / 依赖 | `Install Reason` | `/var/lib/apt/extended_states`（`Auto-Installed: 1`） |
| 反向依赖 | 自带 | 由全量 `Depends` / `Recommends` 一次建索引 |
| 安装日期 | 有 | **无**：用 `<pkg>.list` 的 mtime 近似，时间戳不可信时显示「—」 |
| 仓库 | `Installed From` | 留空（`apt-cache policy` 每包一次，不值得） |
| 卸载 | `-R` / `-Rs` / `-n` / `-Rc` | `apt-get remove` / `purge` / `--autoremove` |
| 强制卸载 | `pacman -Rdd` | `dpkg --remove --force-depends`（apt 不允许破坏依赖） |
| 孤儿包 | `pacman -Qtdq` | 自算：自动安装且无人依赖 |
| 文件列表 / 归属 | 本地库 `files` / `-Qo` | 直读 `<pkg>.list` / `dpkg -S` |

接入新后端的步骤、包字段约定与逐项映射见 [`docs/BACKENDS.md`](docs/BACKENDS.md)。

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
├── core/                       格式化、缩放、提权、路径、线程（与 toolkit 无关）
├── backends/                   base.py 接口 + pacman.py 实现
├── ui/                         Qt5 前端：模型、图标、对话框、主窗口
└── ui_gtk/                     GTK3 前端：同等功能的 PyGObject 实现
pa-uninstaller.desktop          菜单项模板
install.sh                      用户级安装脚本
packaging/build.sh              生成 pyz / Arch 包 / deb / 源码包
packaging/verify.sh             产物结构与安装自检
docs/BACKENDS.md                后端接口与 apt 映射
.github/workflows/              CI 与 tag 触发的 Release
LICENSE                         MIT
```

## 发布

1. 修改 `pa_uninstaller/__init__.py` 中的 `APP_VERSION`；
2. `git tag vX.Y.Z && git push origin vX.Y.Z`；
3. `Release` workflow 会校验 tag、运行测试、构建 `pa-uninstaller-vX.Y.Z.pyz` 与源码包，并创建 Release。

## 已知限制

- 后端只有 pacman 与 apt；dnf/zypper 未实现；
- apt 后端没有「安装日期」与「仓库」的可靠来源：日期是 `.list` 文件 mtime 的近似值，仓库列留空；
- 两个前端都要求系统里有 Python 与对应工具包（Qt5 或 GTK3），不做自包含打包——Qt5 自包含约 30 MB，GTK3 更依赖系统库；
- GTK3 的表头没有「双击分隔线自适应列宽」信号，自动列宽改为：筛选/模式变化时贴合包名列，另在右键菜单提供「自适应列宽」；
- GTK3 前端的详情区链接需点击文字本身，Qt5 版为富文本浏览器，交互略有差异；
- 「桌面应用」判定依赖包内 `.desktop`，个别发行版打包方式不同可能漏判；
- `-Rc` 级联删除会连带删除依赖这些包的其他软件，仅建议在理解后果时使用。

## 文档

- [`docs/BACKENDS.md`](docs/BACKENDS.md)：后端接口、字段映射、接入 apt 的步骤与风险。

## 许可

本项目采用 [MIT 许可证](LICENSE)。
