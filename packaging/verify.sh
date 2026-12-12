#!/usr/bin/env bash
# 验证 dist/ 里的产物：结构、自检、真实安装、GUI 启动
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

fail=0
say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
ok()   { printf '  [ok]   %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; fail=1; }

# 自带一个最小假 pacman（CI 上没有真 pacman，也没有本机的 /tmp/fakepacman）
fake_dir="$(mktemp -d)"
cat > "$fake_dir/pacman" <<'STUB'
#!/bin/sh
case "$1" in
  -Qi)
    for n in alpha beta gamma; do
      cat <<PKG
Name            : $n
Version         : 1.0-1
Description     : stub package $n
Installed Size  : 1.00 MiB
Install Reason  : Explicitly installed
Depends On      : None
Required By     : None
Optional For    : None
Provides        : None
Install Date    : Fri Dec 12 10:00:00 2026
Install Script  : No
Install Reason  : Explicitly installed
PKG
      printf '\n'
    done
    ;;
  -Qtdq) ;;
  -Qo) shift; echo "alpha 1.0-1"; echo "    $* is owned by alpha 1.0-1" ;;
  -V) echo " .--.                  Pacman v7.0.0 - libalpm v15.0.0" ;;
  *) exit 0 ;;
esac
STUB
chmod 755 "$fake_dir/pacman"
trap 'rm -rf "$fake_dir"' EXIT
export PATH="$fake_dir:$PATH"
version=$(python3 -c 'import re;print(re.search(r"APP_VERSION = \"([^\"]+)\"",open("pa_uninstaller/__init__.py").read()).group(1))')

say "1) pyz 直接运行"
out=$(python3 "dist/pa-uninstaller-$version.pyz" --check 2>&1); code=$?
[ $code -eq 0 ] && ok "$out" || bad "pyz --check 退出码 $code: $out"
out=$(python3 "dist/pa-uninstaller-$version.pyz" --check --ui=gtk 2>&1)
echo "$out" | grep -q "ui=gtk" && ok "pyz 可强制 GTK 前端" || bad "pyz --ui=gtk: $out"

say "2) Arch 包结构"
pkg="dist/pa-uninstaller-$version-1-any.pkg.tar.zst"
files=$(bsdtar -tf "$pkg"); printf "%s\n" "$files" | grep -qx ".PKGINFO" && ok "含 .PKGINFO" || bad "缺 .PKGINFO"
printf "%s\n" "$files" | grep -qx ".MTREE" && ok "含 .MTREE" || bad "缺 .MTREE"
printf "%s\n" "$files" | grep -q "usr/lib/pa-uninstaller/pa_uninstaller/app.py" && ok "含 Python 包" || bad "缺 Python 包"
printf "%s\n" "$files" | grep -qx "usr/bin/pa-uninstaller" && ok "含启动器" || bad "缺启动器"
for field in pkgname pkgver arch depend; do
    bsdtar -xOf "$pkg" .PKGINFO | grep -q "^$field = " && ok ".PKGINFO 有 $field" || bad ".PKGINFO 缺 $field"
done

say "3) Arch 包解包后自检"
rm -rf /tmp/stage-arch && mkdir -p /tmp/stage-arch
bsdtar -xf "$pkg" -C /tmp/stage-arch
out=$(PYTHONPATH=/tmp/stage-arch/usr/lib/pa-uninstaller python3 -m pa_uninstaller --check 2>&1); code=$?
[ $code -eq 0 ] && ok "$out" || bad "解包后 --check: $out"

say "4) Debian 包结构"
deb="dist/pa-uninstaller_${version}_all.deb"
listing=$(dpkg-deb -c "$deb"); printf "%s\n" "$listing" | grep -q "./usr/bin/pa-uninstaller" && ok "含启动器" || bad "缺启动器"
dpkg-deb -f "$deb" Package Version Architecture Depends | tr '\n' ' ' | sed 's/^/     /'
echo
rm -rf /tmp/stage-deb && mkdir -p /tmp/stage-deb
dpkg-deb -x "$deb" /tmp/stage-deb
out=$(PYTHONPATH=/tmp/stage-deb/usr/lib/pa-uninstaller python3 -m pa_uninstaller --check 2>&1); code=$?
[ $code -eq 0 ] && ok "$out" || bad "deb 解包后 --check: $out"

say "5) 真正安装到系统（Arch 包内容）"
if [ "$(id -u)" -eq 0 ]; then
    cp -a /tmp/stage-arch/usr/. /usr/
    [ -x /usr/bin/pa-uninstaller ] && ok "/usr/bin/pa-uninstaller 可执行" || bad "启动器未落位"
    out=$(/usr/bin/pa-uninstaller --check 2>&1); code=$?
    [ $code -eq 0 ] && ok "系统启动器 --check: $out" || bad "系统启动器: $out"
    [ -f /usr/share/applications/pa-uninstaller.desktop ] && ok ".desktop 已安装" || bad ".desktop 缺失"
else
    echo "    跳过（非 root；解包结构已在第 3 步验证）"
fi

say "6) 源码包"
tb="dist/pa-uninstaller-$version.tar.gz"
src=$(tar -tzf "$tb"); printf "%s\n" "$src" | grep -q "pa-uninstaller-$version/install.sh" && ok "含 install.sh" || bad "缺 install.sh"
printf "%s\n" "$src" | grep -q "pa-uninstaller-$version/pa_uninstaller/ui_gtk/window.py" && ok "含 GTK 前端" || bad "缺 GTK 前端"

say "7) 校验和"
(cd dist && sha256sum -c SHA256SUMS.txt >/dev/null 2>&1) && ok "SHA256SUMS 全部匹配" || bad "校验和不匹配"

exit $fail
