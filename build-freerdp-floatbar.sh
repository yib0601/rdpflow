#!/usr/bin/env bash
# Build the RDPFlow custom FreeRDP X11 client (connection bar patch applied) and
# write the files the app packages ship into OUTPUT_PREFIX (bin/, lib64/).
#
# This is the single build entry for the bundled client: the rpm and deb scripts
# call it, so a user installing RDPFlow gets the patched client in the same
# download instead of having to find a second package.
#
# Environment:
#   FREERDP_SRC        extracted FreeRDP source tree (default: build/FreeRDP-3.33.1)
#   FREERDP_BUILD_DIR  CMake build directory (default: build/freerdp-3.33.1-build)
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
prefix_out="${1:?usage: build-freerdp-floatbar.sh OUTPUT_PREFIX}"

freerdp_version="${FREERDP_VERSION:-3.33.1}"
stamp="${RDPFLOW_FLOATBAR_STAMP:-rdpflow-floatbar-stamp:16}"
source_dir="${FREERDP_SRC:-$project_dir/build/FreeRDP-$freerdp_version}"
build_dir="${FREERDP_BUILD_DIR:-$project_dir/build/freerdp-$freerdp_version-build}"
tarball="$project_dir/build/FreeRDP-$freerdp_version.tar.gz"
url="https://github.com/FreeRDP/FreeRDP/archive/refs/tags/${freerdp_version}.tar.gz"
# Pinned like the flatpak manifest: the source URL is mutable, the build must not be.
sha256="6b6da1e7217f924b033da6896e70eb4c4a447c3900d03c0d10179062f0a7d495"

if ! command -v cmake >/dev/null 2>&1 || ! command -v ninja >/dev/null 2>&1; then
    printf '缺少 cmake/ninja：Debian/Ubuntu 用 sudo apt install cmake ninja-build，Fedora 用 sudo dnf install cmake ninja-build\n' >&2
    exit 1
fi

if [ ! -d "$source_dir" ]; then
    mkdir -p "$project_dir/build"
    if [ ! -f "$tarball" ]; then
        curl -fsSL "$url" -o "$tarball"
    fi
    echo "$sha256  $tarball" | sha256sum -c -
    tar -xzf "$tarball" -C "$project_dir/build"
fi

# FreeRDP 的 cmake 版本来自 GetProjectVersion.cmake：优先读源码树的 .source_tag，
# 否则用 git describe --exact-match。源码解压在 rdpflow/build/ 下，向上就能找到
# rdpflow 的 .git；CI 里从 tag 构建时 git describe 返回 v0.3.31，被解析成
# 3.33.1 之外的版本（major=0、so 版本 0.3.31），产出 libfreerdp0.so.0.3.31
# 而非 libfreerdp3.so.3，install 阶段就找不到库。写入 .source_tag 固定版本，
# 彻底隔离宿主 git；无条件写，缓存树也纠正。
printf '%s' "$freerdp_version" > "$source_dir/.source_tag"

# 补丁头是 a/client/X11/... 形式，-p1 直接打。已经打过补丁的缓存源码树跳过。
if ! grep -q 'RDPFLOW_FLOATBAR_STAMP' "$source_dir/client/X11/xf_floatbar.c"; then
    patch -p1 -d "$source_dir" < "$project_dir/dev-tools/freerdp-floatbar/floatbar.patch"
fi

cmake -S "$source_dir" -B "$build_dir" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX=/opt/freerdp-floatbar \
    -DCMAKE_INSTALL_LIBDIR=lib64 \
    -DCMAKE_INSTALL_RPATH=/opt/freerdp-floatbar/lib64 \
    -DWITH_X11=ON -DWITH_SERVER=OFF -DWITH_SAMPLE=OFF -DWITH_CLIENT_SDL=OFF \
    -DBUILD_TESTING=OFF -DWITH_CUPS=OFF -DWITH_PCSC=OFF -DWITH_JPEG=OFF \
    -DWITH_WAYLAND=OFF -DWITH_GTK=OFF -DWITH_DSP_FFMPEG=OFF \
    -DWITH_VIDEO_FFMPEG=OFF -DWITH_FFMPEG=OFF -DWITH_OPENH264=OFF \
    -DWITH_AOM=OFF -DWITH_SWSCALE=OFF -DWITH_CAIRO=ON -DWITH_PULSE=ON -DWITH_OSS=ON \
    -DWITH_UNICODE_BUILTIN=ON -DWITH_FUSE=OFF -DWITH_TIMEZONE_ICU=OFF
# 构建全部目标：cmake --install 还会装 winpr-tools 等辅助库，只编 xfreerdp
# 目标会让 install 因为缺少 libwinpr-tools3.so 失败。
cmake --build "$build_dir" -j "$(nproc)"

install_root="$(mktemp -d)"
trap 'rm -rf "$install_root"' EXIT
DESTDIR="$install_root" cmake --install "$build_dir" --prefix /opt/freerdp-floatbar >/dev/null
installed="$install_root/opt/freerdp-floatbar"

# 和 spec 的 %check 同一个判据：包装进去的二进制必须带当前构建标记，
# 防止缓存树里的旧二进制顶着一个新版本号出门。
# 注意别用 grep -q：它一匹配到就退出，strings 继续写会吃 SIGPIPE 返回非零，
# 在 set -o pipefail 下整个管道失败，明明有 stamp 也会被误判成缺失（容器里
# stamp 靠前时必现，本地靠后时侥幸不触发）。让 grep 读完整段输出即可。
if ! strings -a "$installed/bin/xfreerdp" | grep -F "$stamp" >/dev/null; then
    printf 'ERROR: %s/bin/xfreerdp 不含 %s，补丁没编进二进制\n' "$installed" "$stamp" >&2
    exit 1
fi

rm -rf "$prefix_out"
mkdir -p "$prefix_out/bin" "$prefix_out/lib64"
install -m 0755 "$installed/bin/xfreerdp" "$prefix_out/bin/xfreerdp"
for name in libfreerdp3.so.3 libfreerdp3.so.${freerdp_version} \
            libfreerdp-client3.so.3 libfreerdp-client3.so.${freerdp_version} \
            libwinpr3.so.3 libwinpr3.so.${freerdp_version}; do
    install -m 0755 "$installed/lib64/$name" "$prefix_out/lib64/$name"
done

printf '定制 FreeRDP 客户端：%s\n' "$prefix_out"
