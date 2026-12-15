#!/usr/bin/env bash
# Build a .deb package for RDPFlow using plain dpkg-deb (no debhelper, no
# debian/ dir needed). Works on any distro that has dpkg-deb installed.
#
# Environment:
#   VERSION     override the version read from rdpflow/__init__.py
#   REVISION    Debian revision (default 1)
#   ARCH        package architecture (default: dpkg --print-architecture)
#   MAINTAINER  override the maintainer field
#   FREERDP_STAGE  reuse a prebuilt custom FreeRDP prefix (bin/, lib64/)
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"

version="${VERSION:-$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import rdpflow; print(rdpflow.__version__)' "$project_dir")}"
revision="${REVISION:-1}"
arch="${ARCH:-$(dpkg --print-architecture 2>/dev/null || echo amd64)}"
maintainer="${MAINTAINER:-RDPFlow contributors <yib0601@qq.com>}"
dist_dir="$project_dir/dist"
pkg_root="$dist_dir/deb/rdpflow_${version}-${revision}_${arch}"
staging="$pkg_root/DEBIAN"
# 定制 FreeRDP 客户端随主包一起装，来源与 RPM 相同：默认先编到暂存前缀。
freerdp_stage="${FREERDP_STAGE:-$dist_dir/freerdp-floatbar-$arch}"
if [ -z "${FREERDP_STAGE:-}" ]; then
    bash "$project_dir/build-freerdp-floatbar.sh" "$freerdp_stage"
fi
if [ ! -x "$freerdp_stage/bin/xfreerdp" ]; then
    printf '找不到定制 FreeRDP 客户端：%s/bin/xfreerdp\n' "$freerdp_stage" >&2
    exit 1
fi

if ! command -v dpkg-deb >/dev/null 2>&1; then
    printf '缺少 dpkg-deb：Debian/Ubuntu 装 dpkg-dev，Fedora 装 sudo dnf install dpkg\n' >&2
    exit 1
fi

rm -rf "$pkg_root"
mkdir -p "$staging"

# ---- payload -----------------------------------------------------------------
libdir="$pkg_root/usr/lib/rdpflow"
bindir="$pkg_root/usr/bin"
appdir="$pkg_root/usr/share/applications"
icondir="$pkg_root/usr/share/icons/hicolor/scalable/apps"
metainfodir="$pkg_root/usr/share/metainfo"
docdir="$pkg_root/usr/share/doc/rdpflow"

install -d "$libdir/assets" "$bindir" "$appdir" "$icondir" "$metainfodir" "$docdir"
install -m 0644 rdpflow/*.py "$libdir/"
install -m 0644 rdpflow/assets/style.css "$libdir/assets/"
install -m 0644 rdpflow/assets/rdpflow.svg "$libdir/assets/"
install -d "$libdir/locale"
cp -a rdpflow/locale/. "$libdir/locale/"
install -m 0644 README.md CHANGELOG.md "$docdir/"
install -m 0644 LICENSE "$docdir/copyright"
# AppStream 元数据：软件中心靠它显示图标、简介和截图。
install -m 0644 io.github.rdpflow.RDPFlow.metainfo.xml "$metainfodir/"

# 包目录是 /usr/lib/rdpflow（里面就是 __init__.py），所以 sys.path 要插它的**父目录**
# /usr/lib，插 /usr/lib/rdpflow 会让 `import rdpflow` 去找
# /usr/lib/rdpflow/rdpflow/__init__.py 并直接 ModuleNotFoundError。
cat > "$bindir/rdpflow" <<'EOF'
#!/usr/bin/python3
import sys

sys.path.insert(0, "/usr/lib")

from rdpflow.__main__ import main

raise SystemExit(main())
EOF
chmod 0755 "$bindir/rdpflow"

sed -e 's|^Exec=.*|Exec=rdpflow|' \
    io.github.rdpflow.RDPFlow.desktop > "$appdir/io.github.rdpflow.RDPFlow.desktop"
chmod 0644 "$appdir/io.github.rdpflow.RDPFlow.desktop"
# 桌面文件名、Icon= 名、GtkApplication 的 application_id 三处必须同一个字符串：
# Wayland 下 GNOME Shell 拿 xdg_toplevel.set_app_id 去找 <app_id>.desktop，
# 再读它里面的 Icon=。少一处对不上，任务栏/dock 就只有兜底的空图标。
install -m 0644 rdpflow/assets/rdpflow.svg \
    "$icondir/io.github.rdpflow.RDPFlow.svg"

# 定制 FreeRDP 客户端与主程序同包安装：/opt/freerdp-floatbar 下的二进制与库。
install -d "$pkg_root/opt/freerdp-floatbar/bin" "$pkg_root/opt/freerdp-floatbar/lib64"
install -m 0755 "$freerdp_stage/bin/xfreerdp" \
    "$pkg_root/opt/freerdp-floatbar/bin/xfreerdp"
for lib in libfreerdp3.so.3 libfreerdp3.so.3.33.1 \
           libfreerdp-client3.so.3 libfreerdp-client3.so.3.33.1 \
           libwinpr3.so.3 libwinpr3.so.3.33.1; do
    install -m 0755 "$freerdp_stage/lib64/$lib" \
        "$pkg_root/opt/freerdp-floatbar/lib64/$lib"
done

# ---- control metadata --------------------------------------------------------
installed_size="$(du -sk --exclude=DEBIAN "$pkg_root" | cut -f1)"
# 让 dpkg 从二进制与自带库里算运行时库依赖；构建机没装 dpkg-shlibdeps 时留空，
# 仍可安装（只是依赖由用户环境提供）。
shlib_deps=""
if command -v dpkg-shlibdeps >/dev/null 2>&1; then
    shlib_dir="$(mktemp -d)"
    mkdir -p "$shlib_dir/debian"
    cat > "$shlib_dir/debian/control" <<EOF
Source: rdpflow
Section: net
Priority: optional
Maintainer: ${maintainer}
Standards-Version: 4.6.0

Package: rdpflow
Architecture: ${arch}
EOF
    shlib_deps="$(cd "$shlib_dir" && dpkg-shlibdeps -O \
        "$pkg_root/opt/freerdp-floatbar/bin/xfreerdp" \
        "$pkg_root"/opt/freerdp-floatbar/lib64/lib*.so.* 2>/dev/null \
        | sed -n 's/^shlibs:Depends=//p')"
    rm -rf "$shlib_dir"
fi

cat > "$staging/control" <<EOF
Package: rdpflow
Version: ${version}-${revision}
Architecture: ${arch}
Maintainer: ${maintainer}
Installed-Size: ${installed_size}
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, libsecret-1-0${shlib_deps:+, $shlib_deps}
Recommends: gnome-keyring
Replaces: rdpflow-freerdp-floatbar
Conflicts: rdpflow-freerdp-floatbar
Provides: rdpflow-freerdp-floatbar
Section: net
Priority: optional
Homepage: https://github.com/yib0601/rdpflow
Description: Native GTK 4 RDP connection workspace for Linux
 RDPFlow stores RDP connections and hands each session to a FreeRDP child
 process, so the protocol stack never runs inside the UI: passwords stay in
 the system keyring and reach FreeRDP through a pipe instead of the command
 line, display presets are derived from the real monitor, and every session
 gets a live log with one-click disconnect.
EOF

cat > "$staging/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    command -v update-desktop-database >/dev/null 2>&1 && \
        update-desktop-database -q /usr/share/applications || true
    command -v gtk4-update-icon-cache >/dev/null 2>&1 && \
        gtk4-update-icon-cache -f -t /usr/share/icons/hicolor || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && \
        gtk-update-icon-cache -f -t /usr/share/icons/hicolor || true
fi
exit 0
EOF

cat > "$staging/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    command -v update-desktop-database >/dev/null 2>&1 && \
        update-desktop-database -q /usr/share/applications || true
    command -v gtk4-update-icon-cache >/dev/null 2>&1 && \
        gtk4-update-icon-cache -f -t /usr/share/icons/hicolor || true
fi
exit 0
EOF

chmod 0755 "$staging/postinst" "$staging/postrm"

deb_path="$dist_dir/rdpflow_${version}-${revision}_${arch}.deb"
dpkg-deb --root-owner-group --build "$pkg_root" "$deb_path" >/dev/null

printf '\nDEB 包：%s\n' "$deb_path"
sha256sum "$deb_path" | tee "$deb_path.sha256"
