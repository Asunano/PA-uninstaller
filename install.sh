#!/usr/bin/env bash
# 把卸载器装到用户目录（不需要 root）：
#   ~/.local/bin/pa-uninstaller            启动器（先检查图形工具包 / 图形会话）
#   ~/.local/share/applications/*.desktop      KDE / GNOME 应用菜单入口
#
# 可选：./install.sh --ui=gtk 或 --ui=qt，把前端选择写入
#       ~/.config/pa-uninstaller/ui（之后可在「关于」里切换）
set -euo pipefail

src_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bin_dir="$HOME/.local/bin"
app_dir="$HOME/.local/share/applications"

ui_arg=""
for arg in "$@"; do
    case "$arg" in
        --ui=qt|--ui=gtk) ui_arg="$arg" ;;
        "") ;;
        *) echo "未知参数：$arg（可用：--ui=qt / --ui=gtk）" >&2; exit 2 ;;
    esac
done

mkdir -p "$bin_dir" "$app_dir"
chmod +x "$src_dir/pa-uninstaller"

# 启动器：缺依赖 / 没有图形会话时给出能看懂的提示，而不是抛 traceback
# 注意：先删掉旧文件/符号链接，否则 cat > 会写穿到链接目标（曾因此覆盖源码）
rm -f "$bin_dir/pa-uninstaller"
cat > "$bin_dir/pa-uninstaller" <<'LAUNCHER'
#!/bin/sh
src="__SRC__"
fail() {
    msg="$1"
    if [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
        if command -v kdialog >/dev/null 2>&1; then
            kdialog --error "$msg" >/dev/null 2>&1 && exit 1
        fi
        if command -v zenity >/dev/null 2>&1; then
            zenity --error --no-wrap --text="$msg" >/dev/null 2>&1 && exit 1
        fi
    fi
    printf '%s\n' "$msg" >&2
    exit 1
}
command -v python3 >/dev/null 2>&1 || fail "找不到 python3。"
if python3 -c "import PyQt5.QtWidgets" >/dev/null 2>&1; then
    ui_kind="qt"
elif python3 -c "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk" >/dev/null 2>&1; then
    ui_kind="gtk"
else
    fail "缺少图形工具包，二者装一个即可：
  Arch  ：sudo pacman -S python-pyqt5      # Qt5
          sudo pacman -S python-gobject gtk3   # GTK3
  Debian：sudo apt install python3-pyqt5   # Qt5
          sudo apt install python3-gi gir1.2-gtk-3.0   # GTK3"
fi
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ]; then
    fail "没有检测到图形会话（DISPLAY / WAYLAND_DISPLAY 都是空）。
终端里可以自检：__SRC__ --check"
fi
exec python3 "$src" "$@"
LAUNCHER

sed -i "s|__SRC__|$src_dir/pa-uninstaller|g" "$bin_dir/pa-uninstaller"
chmod 755 "$bin_dir/pa-uninstaller"

# 前端选择写入配置（不固化进启动器，便于在「关于」里切换）
if [ -n "$ui_arg" ]; then
    mkdir -p "$HOME/.config/pa-uninstaller"
    printf '%s\n' "${ui_arg#--ui=}" > "$HOME/.config/pa-uninstaller/ui"
fi

# 应用图标（菜单/任务栏用）：按常用尺寸各生成一份，小图标才清晰
if command -v rsvg-convert >/dev/null 2>&1; then
    for size in 16 22 24 32 48 64 128 256; do
        icon_dir="$HOME/.local/share/icons/hicolor/${size}x${size}/apps"
        mkdir -p "$icon_dir"
        rsvg-convert -w "$size" -h "$size" \
            -o "$icon_dir/pa-uninstaller.png" "$src_dir/assets/app-icon.svg" 2>/dev/null \
            || cp -f "$src_dir/pa_uninstaller/assets/app-icon.png" "$icon_dir/pa-uninstaller.png"
    done
else
    icon_dir="$HOME/.local/share/icons/hicolor/256x256/apps"
    mkdir -p "$icon_dir"
    cp -f "$src_dir/pa_uninstaller/assets/app-icon.png" "$icon_dir/pa-uninstaller.png"
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

# 应用菜单入口（Exec 指向启动器）
sed "s|^Exec=.*|Exec=$bin_dir/pa-uninstaller|" \
    "$src_dir/pa-uninstaller.desktop" > "$app_dir/pa-uninstaller.desktop"
chmod 644 "$app_dir/pa-uninstaller.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$app_dir" >/dev/null 2>&1 || true
fi

if python3 -c "import PyQt5.QtWidgets" >/dev/null 2>&1; then
    ui_kind="qt"
elif python3 -c "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk" >/dev/null 2>&1; then
    ui_kind="gtk"
else
    ui_kind="缺失"
fi

echo "已安装："
echo "  命令    : $bin_dir/pa-uninstaller"
echo "  菜单项  : $app_dir/pa-uninstaller.desktop"
echo
echo "运行环境检查："
command -v rsvg-convert >/dev/null 2>&1 \
    && echo "  rsvg-convert  可（SVG 图标转 PNG）" \
    || echo "  rsvg-convert  缺（会有 inkscape/ImageMagick 或通用图标兜底）"
if [ -n "$ui_arg" ]; then
    echo "  界面           ${ui_arg#--ui=}（已写入 ~/.config/pa-uninstaller/ui）"
else
    echo "  界面           $ui_kind（自动选择：有 Qt 用 Qt，否则 GTK）"
fi
command -v pkexec >/dev/null 2>&1 \
    && echo "  pkexec        可（图形授权）" \
    || echo "  pkexec        缺（会用 run0 / 免密 sudo / 终端兜底）"
