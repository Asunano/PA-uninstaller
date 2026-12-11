# PA-uninstaller

CachyOS / Arch 上用来**图形化卸载已安装软件包**的小工具，交互参照 HiBit Uninstaller / Geek Uninstaller：
带图标的包列表、可排序列、右键菜单、详情面板、强制卸载、卸载后的残留扫描。

底层仍然是 `pacman`，只是把「查哪些包装了、多大、装在哪、被谁依赖、删完有什么残留」变成能点的事。

仓库：<https://github.com/Asunano/PA-uninstaller>　（`关于` 里可以检查更新、直接打开仓库）

## 用法

```bash
./install.sh          # 装到 ~/.local/bin + 应用菜单（不需要 root）
pa-uninstaller    # 或从菜单搜「PA-uninstaller」
```

| 操作 | 说明 |
|---|---|
| 搜索框 | 关键词空格分隔，匹配包名或描述（`Ctrl+F` 聚焦） |
| 下拉筛选 | **桌面应用（默认，GUI 程序）** / 全部包（含 yay、zip 等命令行工具）/ 仅显式安装 / 仅依赖 |
| 勾选 | 点方框，或双击整行；`全选当前列表` 只作用于当前筛选结果 |
| 看详情 | 点一行：大小、仓库、安装原因、**依赖它**（红色 = 别的包还用它）、依赖、提供 |
| 右键菜单 | 卸载 / 强制卸载(-dd) / 打开安装目录 / 查看包内文件 / 复制包名 / 打开 Arch 包页面 / 导出 CSV |
| `清理孤儿包` | 相当于 `pacman -Qtdq \| xargs pacman -Rns` |
| `关于` | 版本、Python/Qt 版本、仓库地址；`检查更新` 走 GitHub API 比对最新 release/tag |

底部三个复选框直接对应 pacman 参数：

| 选项 | 参数 | 默认 |
|---|---|---|
| 同时删掉不再需要的依赖 | `-Rs` | 开 |
| 不保留配置文件 | `-n` | 关（默认留 `.pacsave` 备份） |
| 级联删除 | `-Rc` | 关，危险 |

快捷键：`Ctrl+F` 搜索、`Ctrl+R` 刷新、`Ctrl+Enter` 卸载选中。

## 卸载流程

1. 勾包 → `卸载选中（N）`
2. 确认框里会打出完整命令（含 `--noconfirm`），以及被依赖/核心包的红色警告
3. polkit 弹授权框输密码 → 输出窗口实时显示 pacman 输出（事务进行中不允许关窗）
4. 成功后询问「要不要扫残留」：
   - 扫描 `~/.config/<包名>`、`~/.cache/<包名>`、`/etc/<包名>`、`/opt/<包名>`、`/usr/{lib,share}/<包名>` 等位置
   - 剔除仍被其他包占用的路径（`pacman -Qo` 校验），列出大小、可勾选删除
   - 用户目录直接删；系统目录再走一次授权（`pkexec`/`run0`/`sudo`，按可用性自动选）`rm -rf -- <路径>`
   - pacman 输出里出现的 `.pacsave` 备份也会一并列进清单

## 启动速度与默认视图

窗口先画出来（首帧 0.02 s），数据在后台线程里读。
本地库解析结果整体缓存（含包列表）：**热启动 58 ms** 到列表可交互；冷启动 0.6 s
（`pacman -Qi` 334 ms + 扫本地库 150 ms + 写缓存 38 ms）；
默认只列**桌面应用**（图形程序：带 .desktop、非 NoDisplay/Hidden、非 Terminal=true；本机 1695 个包里 60 个），
库、编译依赖这些不挡路，需要时切「全部包」。
判定规则（不靠包名猜，读的是包里的 `.desktop`）：`Type=Application`、无 `NoDisplay`/`Hidden`、且 `Terminal` 不是 `true`。
所以 `linuxqq` / `google-chrome` / `wechat-bin` 会出现在默认视图，`yay` / `zip` / `git` / `btop` / `pacseek` / `kded`
只在「全部包」里出现。

之前那版窗口黑屏 ~3 s，原因是 `QTableWidget` 上逐格 `setIcon` 把主线程占住了；
现在换成 `QAbstractTableModel` + `QSortFilterProxyModel` + `QTableView`：
不预建 1696×6 个 widget、图标按需取、搜索和排序都在模型层完成。

## 交互性能（1694 个包实测）

| 操作 | 耗时 |
|---|---|
| 搜索每按一键（过滤 + 状态栏 + 重绘） | 1–3 ms |
| 点表头排序（C 层 `sorted(key=)` 重排模型） | 1.1 ms；20 000 行 15 ms（改前 ~300 ms） |
| 勾选一行 → 状态栏刷新 | 0.01 ms（增量计数，改前 2.5 ms/1694 行） |

过滤不再触发重排：`QSortFilterProxyModel` 关掉 `dynamicSortFilter`，排序由源模型负责，
所以打字时只做过滤这一件事。

## 界面与自动缩放

所有尺寸都由一个缩放系数派生，系数 = 屏幕可用宽度 / 1700，钳在 0.9–1.45：

| 屏幕宽 | 系数 | 行高 | 控件高 | 字号 |
|---|---|---|---|---|
| 1366 | 0.90 | 29 px | 29 px | 9.0 pt |
| 1700 | 1.00 | 32 px | 32 px | 10.0 pt |
| 1920 | 1.13 | 36 px | 36 px | 11.3 pt |
| 2560+ | 1.45 | 46 px | 46 px | 14.5 pt |

- 输入框、下拉框、刷新、底部按钮**统一高度**（同一套 `px()` 计算），不再一高一矮；
- 行高、图标、表头、复选框指示器、分隔条、对话框尺寸、等宽字体统统跟着缩放；
- 默认窗口约屏幕的 58% × 66%（1080p 上 1114×713），不再铺满；手动拉过之后会记住这个尺寸；
- 窄窗口自动让位：宽度 < 920 隐藏「安装日期」，< 780 再隐藏「类型」，< 680 再隐藏「版本」；
  包名和描述始终保留；
- 底部标签压短（删依赖 / 删配置 / 级联 / 全选 / 清空 / 孤儿包），说明放 tooltip；
- 窗口大小、分隔条、列宽存 `QSettings`（`~/.config/pa-uninstaller/ui.conf`），下次原样恢复；
- 开了 `AA_EnableHighDpiScaling` / `AA_UseHighDpiPixmaps`，系统缩放 125% / 150% 不会糊。

## 三个踩过的坑（现在都修了）

- **卡在 `[Y/n]`**：pacman 在等回车，而 GUI 的子进程 stdin 是一根没人写的管道，于是一直挂着。
  现在所有操作都带 `--noconfirm`（确认已经在对话框里做过），并且把子进程 stdin 指到 `/dev/null`，
  即使出现意外提问也是立即 EOF，不会永久阻塞。
- **关窗时崩溃（core dump）**：图标转换线程还没结束就被析构会 abort，
  现在 `closeEvent` / `aboutToQuit` 都会等线程退出。
- **图标全空白**：这台机器的 Qt5 只有 jpeg/gif/ico 图像插件，没有 `libqsvg.so`，
  而 Breeze 主题又只有 SVG 图标。现在优先找 PNG，找不到就用 `rsvg-convert` 把 SVG 转成 PNG
  缓存在 `~/.cache/pa-uninstaller/icons/`（95 个带图标的包，首次转换约 0.3 s，之后走缓存）。

## 实现要点

- 数据只取一次：`LC_ALL=C pacman -Qi`（约 0.34 s，1695 个包，含「依赖它」字段），
  之后搜索/筛选/排序全在内存完成，不会每敲一个字 fork 一个 pacman。
- 每行在加载时预计算了搜索串（小写 `名字+描述`）、显示串和排序键，
  所以过滤/排序/绘制都不再重复拼字符串：1695 行下搜索每次按键 2–6 ms、勾选 0.06 ms。
- 日期解析不用 `strptime`：它按进程 locale 解析 `%a/%b`，中文环境下必然失败。
- 提权后端自动探测：`pkexec`（图形授权）→ `run0`（systemd）→ 免密 `sudo` → 手动兜底；
  密码不经过本程序。授权失败（比如没有 polkit 认证代理）时会弹出「复制命令 / 在终端中运行」，
  自动挑当前桌面存在的终端（konsole / alacritty / gnome-terminal / xfce4-terminal / kitty / foot …）。
- 图标主题按机器配置探测：先读 KDE `kdeglobals`，再读 GTK3/GTK4 `settings.ini`，最后试 `gsettings`；
  搜索路径来自 `XDG_DATA_DIRS`，所以 GNOME/XFCE 的 `Adwaita`/`Papirus` 也能用。
  光栅化依次尝试 `rsvg-convert` / `inkscape` / ImageMagick `convert`，都没有就退化成通用图标。
- 删除采用 `pacman -Rs`（可切换），不做任何绕过依赖检查的操作——除显式的「强制卸载 -dd」，
  那个入口带强烈警告，且默认按钮是「取消」。

## 缓存

- `~/.cache/pa-uninstaller/localdb.json`：本地库解析结果（包列表 + 图标名 + 桌面应用集合 + 图标文件索引，约 3.3 MB）。
  指纹是「条目数 + 最新 mtime」，装/卸/升级包会自动失效重建；删掉它只会让下次启动慢 0.6 s。
- `~/.cache/pa-uninstaller/icons/`：SVG 光栅化出来的 PNG（95 个图标约 200 KB）。

## 后端与扩展性

后端接口在 `pa_uninstaller/backends/base.py`（`PackageBackend` / `RemoveOption`），
当前实现为 pacman（Arch / CachyOS / Manjaro / EndeavourOS）。卸载选项、命令行参数、
孤儿包、核心包、残留解析全部由后端提供，UI 只消费接口；接 apt / dnf 只需新增
`backends/<x>.py` 并在 `backends/__init__.py` 登记。字段映射与坑点见
[docs/BACKENDS.md](docs/BACKENDS.md)。

## 代码结构

```
pa-uninstaller                 源码入口（也可 python3 -m pa_uninstaller）
pa_uninstaller/
├── __init__.py                版本与仓库常量
├── __main__.py                python -m pa_uninstaller
├── app.py                     QApplication、UI 缩放、主窗口
├── updates.py                 GitHub 更新检查（QThread + urllib）
├── core/
│   ├── format.py              大小/日期/依赖串格式化（无 Qt 依赖）
│   ├── metrics.py             UI 缩放系数：px() / pt()
│   ├── tools.py               外部命令路径探测（pacman/pkexec/run0/sudo/rm）
│   ├── fs.py                  目录大小统计
│   ├── leftovers.py           残留路径模板
│   ├── privilege.py           提权后端 + 终端兜底
│   └── workers.py             后台线程（包加载、图标预热）
├── backends/
│   ├── base.py                后端接口：PackageBackend / RemoveOption / normalize_package
│   └── pacman.py              pacman 实现：pacman -Qi 解析、本地库扫描、JSON 缓存
└── ui/
    ├── icons.py               图标主题探测、PNG 优先、SVG 光栅化
    ├── models.py              表格模型 + 过滤/排序代理
    ├── dialogs.py             执行输出 / 关于 / 包内文件 / 残留对话框
    └── main_window.py         主窗口与卸载流程
pa-uninstaller.desktop         应用菜单入口模板
install.sh                     安装到 ~/.local/bin + ~/.local/share/applications
docs/BACKENDS.md               后端接口与 apt 映射（设计稿）
```

模块边界：`core/` 不依赖 Qt Widgets（`metrics` 只用到 `QApplication.primaryScreen`），
`backends/` 不依赖 UI，`ui/` 依赖 core 与 backends；接新包管理器只需新增 `backends/<x>.py`。

测试（不依赖 Qt）：`python3 -m unittest discover -s tests`。

## 发布

改 `pa_uninstaller/__init__.py` 里的 `APP_VERSION`，然后：

```bash
git tag v1.0.1 && git push origin v1.0.1
```

GitHub Actions 的 `Release` workflow 会校验 tag 与 `APP_VERSION` 一致、跑测试、
构建 `pa-uninstaller-vX.Y.Z.pyz`（zipapp，依赖系统 PyQt5）与源码 tar.gz，并自动创建 Release。
普通 push / PR 走 `CI` workflow（compileall + unittest + import 冒烟）。

## 依赖

、`polkit` + `polkit-kde-agent`（KDE 自带）、`librsvg`（`rsvg-convert`，仅用于 SVG 图标转换；
缺失时退回 PNG/主题图标，功能不受影响）。

卸载这个工具本身：删掉 `~/.local/bin/pa-uninstaller`、`~/.local/share/applications/pa-uninstaller.desktop`
和 `~/.cache/pa-uninstaller/` 即可。
