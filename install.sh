#!/usr/bin/env bash
# 把卸载器装到用户目录（不需要 root）：
#   ~/.local/bin/pacman-uninstaller            启动器（先检查 python-pyqt5 / 图形会话）
#   ~/.local/share/applications/*.desktop      KDE / GNOME 应用菜单入口
set -euo pipefail

src_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bin_dir="$HOME/.local/bin"
app_dir="$HOME/.local/share/applications"

mkdir -p "$bin_dir" "$app_dir"
chmod +x "$src_dir/pacman-uninstaller.py"

# 启动器：缺依赖 / 没有图形会话时给出能看懂的提示，而不是抛 traceback
# 注意：先删掉旧文件/符号链接，否则 cat > 会写穿到链接目标（曾因此覆盖源码）
rm -f "$bin_dir/pacman-uninstaller"
cat > "$bin_dir/pacman-uninstaller" <<'LAUNCHER'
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
python3 -c "import PyQt5.QtWidgets" >/dev/null 2>&1 \
    || fail "缺少 PyQt5。请先安装：sudo pacman -S python-pyqt5
（其它发行版同理，包名可能是 python3-pyqt5。）"
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ]; then
    fail "没有检测到图形会话（DISPLAY / WAYLAND_DISPLAY 都是空）。
终端里可以自检：python3 __SRC__ --check"
fi
exec python3 "$src" "$@"
LAUNCHER

sed -i "s|__SRC__|$src_dir/pacman-uninstaller.py|g" "$bin_dir/pacman-uninstaller"
chmod 755 "$bin_dir/pacman-uninstaller"

# 应用菜单入口（Exec 指向启动器）
sed "s|^Exec=.*|Exec=$bin_dir/pacman-uninstaller|" \
    "$src_dir/pacman-uninstaller.desktop" > "$app_dir/pacman-uninstaller.desktop"
chmod 644 "$app_dir/pacman-uninstaller.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$app_dir" >/dev/null 2>&1 || true
fi

echo "已安装："
echo "  命令    : $bin_dir/pacman-uninstaller"
echo "  菜单项  : $app_dir/pacman-uninstaller.desktop"
echo
echo "运行环境检查："
command -v rsvg-convert >/dev/null 2>&1 \
    && echo "  rsvg-convert  可（SVG 图标转 PNG）" \
    || echo "  rsvg-convert  缺（会有 inkscape/ImageMagick 或通用图标兜底）"
command -v pkexec >/dev/null 2>&1 \
    && echo "  pkexec        可（图形授权）" \
    || echo "  pkexec        缺（会用 run0 / 免密 sudo / 终端兜底）"
