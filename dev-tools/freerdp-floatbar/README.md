# FreeRDP floatbar 浅色大号定制（dev 分支实验）

背景：rdpflow 的 Windows mstsc 式连接栏必须和 xfreerdp 同进程（独立 Gtk 窗口会被
XGrabPointer 抓走指针导致按钮点不到）。原生 floatbar 的尺寸/配色是编译期硬编码，
本目录保存把它改成"大 + 浅色扁平"的补丁与构建步骤。

## 改了什么（floatbar.patch，对 FreeRDP 3.33.1 的 client/X11/xf_floatbar.c）
- FLOATBAR_HEIGHT 26 → 48
- FLOATBAR_DEFAULT_WIDTH 576 → 720
- FLOATBAR_BUTTON_WIDTH 24 → 40
- 配色：蓝底 RGB:31/6c/a9 → 浅灰白 RGB:F5/F7/FA
- 前景：白字 → 深色 RGB:20/25/30；边框 → 浅灰 RGB:D0/D7/DE
- 字体：固定 "fixed"（Xwayland core font 只有它，DejaVu XLFD 会 XCreateFontSet 失败）
- 标题基线 y=15 → 30（配合加高）

## 构建（Fedora 45）
```bash
sudo dnf install -y libX11-devel libXext-devel libXrandr-devel libXinerama-devel \
  libXcursor-devel libXi-devel libXdamage-devel libXfixes-devel libxkbfile-devel \
  openssl-devel zlib-devel krb5-devel libicu-devel fuse3-devel libusbx-devel
# 源码：/tmp/FreeRDP-3.33.1（从 3.33.1 tag 解压）
cp client/X11/xf_floatbar.c client/X11/xf_floatbar.c.orig
patch -p0 < floatbar.patch     # 在 client/X11/ 下执行
cmake -S /tmp/FreeRDP-3.33.1 -B /tmp/FreeRDP-3.33.1/build-rdpflow -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/freerdp-floatbar \
  -DCMAKE_INSTALL_RPATH=/opt/freerdp-floatbar/lib64 \
  -DWITH_X11=ON -DWITH_SERVER=OFF -DWITH_SAMPLE=OFF -DWITH_CLIENT_SDL=OFF \
  -DBUILD_TESTING=OFF -DWITH_CUPS=OFF -DWITH_PCSC=OFF -DWITH_JPEG=OFF \
  -DWITH_WAYLAND=OFF -DWITH_GTK=OFF -DWITH_DSP_FFMPEG=OFF \
  -DWITH_VIDEO_FFMPEG=OFF -DWITH_FFMPEG=OFF -DWITH_OPENH264=OFF \
  -DWITH_AOM=OFF -DWITH_SWSCALE=OFF
ninja -C /tmp/FreeRDP-3.33.1/build-rdpflow -j$(nproc)
sudo cmake --install /tmp/FreeRDP-3.33.1/build-rdpflow
```

## 使用
```bash
RDPFLOW_FREERDP=/opt/freerdp-floatbar/bin/xfreerdp rdpflow
```
rdpflow 侧无需改动（find_freerdp 读 RDPFLOW_FREERDP）。

## 实测（2026-12-03）
- X 窗口树：floatbar `720x48+600+0`（原版 `576x26`）
- 窗口像素：底 #F5F7FA、字 #202530、边 #D0D7DE，浅色扁平生效
- 连接栏按钮仍可点（同进程事件拦截路径 xf_event.c:595/xf_input.c:768 未动）

## 未做
- 圆角：需改 shape mask（XShapeCombineMask 的 XFillPolygon → XFillArc + 双缓冲）
- 图标：xbm 24×24 空白边距大，放大到 40 需重画
- 维护：FreeRDP 升级后需 rebase 本补丁
