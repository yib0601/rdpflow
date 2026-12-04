# FreeRDP floatbar 浅色大号定制（dev 分支实验）

背景：rdpflow 的 Windows mstsc 式连接栏必须和 xfreerdp 同进程（独立 Gtk 窗口会被
XGrabPointer 抓走指针导致按钮点不到）。原生 floatbar 的尺寸/配色是编译期硬编码，
本目录保存把它改成"大 + 浅色扁平"的补丁与构建步骤。

## 改了什么（floatbar.patch，对 FreeRDP 3.33.1 的 client/X11/xf_floatbar.c）
- 去掉固定像素：`FLOATBAR_HEIGHT 26` / `FLOATBAR_BUTTON_WIDTH 24` 改为运行时按会话
  宽度与 DPI 推算（高度取宽度 5%，夹在 `FLOATBAR_MIN_HEIGHT 36` 与
  `FLOATBAR_MAX_HEIGHT 72` 之间；按钮宽 = 高度 - 8）
- **宽度自适应**：`create_floatbar()` 按会话宽度算
  `clamp(attr.width - 2*FLOATBAR_SIDE_MARGIN, FLOATBAR_MIN_WIDTH, FLOATBAR_MAX_WIDTH)`：
  - FLOATBAR_SIDE_MARGIN 120（两侧留白）
  - FLOATBAR_MIN_WIDTH 320、FLOATBAR_MAX_WIDTH 1600
  - 例：1920 宽会话 → 1600 宽 bar（x=160 居中）；1280 宽会话 → 1040
  - `floatbar->width` 一改，按钮布局/绘制/热区全部自动跟随
- 配色：蓝底 RGB:31/6c/a9 → 浅灰白 RGB:F5/F7/FA
- 前景：白字 → 深色 RGB:20/25/30；边框 → 浅灰 RGB:D0/D7/DE
- 字体：固定 "fixed"（Xwayland core font 只有它，DejaVu XLFD 会 XCreateFontSet 失败）
- 标题基线 `title_y = bar_height * 7 / 10`（配合加高）

## 尺寸/字体自适应系统 DPI
所有尺寸（`bar_width`/`height`/按钮/边框/图标/字体/基线）都从 `Xft.dpi` 推算，
不写死像素。`create_floatbar()` 用 `XGetDefault(display, "Xft", "dpi")` 读资源
（纯 Xlib，无需链接 Xft），`dpi_scale = dpi / 96`：
- 96dpi（1x）→ bar 1600×72，字体约 32px
- 192dpi（2x，高分屏/GNOME 缩放 2）→ 所有尺寸自动翻倍

此前把尺寸/字号写成固定像素，高分屏上整条显得比系统 UI 小一半。

## 标题字太小：不要用 "fixed" 字体
Xwayland 的 core "fixed" 字体只有约 12px，放在 48px 高的条里非常小。改用
`-misc-liberation sans-bold-r-normal--24-*-*-*-*-*-*-*`（Fedora 上有），并保留
`FLOATBAR_FONT_FALLBACK "fixed"` 兜底。标题居中用 `XmbTextExtents` 按真实字宽算，
不要用源码原来的 `width/2 - len*2`（那是每字符 4px 的粗暴近似，大字体下严重偏左）。
基线 `FLOATBAR_TITLE_Y` 配合 24pt 调到 34。

## 关窗必须彻底退出
rdpflow 是 Adw 单实例应用，GTK 默认关窗后常驻后台。这样下次从菜单打开只是唤醒
旧进程，而旧进程缓存着启动时的 FreeRDP 路径——如果它是改 wrapper 之前启动的，
就一直用系统 xfreerdp（蓝色小条）。`RDPFlowApplication.do_activate` 给窗口连
`close-request`，关闭时 `destroy()` + `quit()`，保证下次是全新实例重新解析。

## 图标花屏：xbm 尺寸必须匹配
把 `FLOATBAR_BUTTON_WIDTH` 从 24 放大到 40 后，两端图标会花屏。原因：
`XCreateBitmapFromData()` 按 `FLOATBAR_BUTTON_WIDTH` 解析 xbm 位图数据，但内置
xbm 是 24×24，按 40 读会越界读内存。修复：新增 `FLOATBAR_ICON_SIZE=24`，图标按
真实 24×24 绘制，用 `FLOATBAR_ICON_OFFSET=(40-24)/2=8` 居中放进 40 按钮。
`XCreateBitmapFromData` 和 `XCopyPlane` 两处都要用 ICON_SIZE，目标坐标用 OFFSET。

## 必须开 WITH_CAIRO=ON
rdpflow 的默认画质档位下发 `/smart-sizing:on`（客户端智能缩放）。如果定制版
编译时没有 cairo（`WITH_CAIRO=OFF`，这是 FreeRDP 的默认值），窗口模式连真
Windows 会在收到 New Pointer 更新时报 `SmartScaling requested but compiled
without libcairo support!` 然后 1 秒内黑屏退出、退出码 145。编译参数必须带
`-DWITH_CAIRO=ON -DWITH_SWSCALE=OFF`（swscale 需要 ffmpeg-devel，与系统精简版
libswscale-free 冲突；cairo 足以承担缩放）。

## 仅全屏显示
rdpflow/freerdp.py 下发 `show:fullscreen`（不是 `show:always`）：窗口模式下不创建
floatbar，只有全屏会话才显示连接栏。已实测：非全屏会话 X 树里无 bar 窗口。

## 构建（Fedora 45）
```bash
sudo dnf install -y libX11-devel libXext-devel libXrandr-devel libXinerama-devel \
  libXcursor-devel libXi-devel libXdamage-devel libXfixes-devel libxkbfile-devel \
  openssl-devel zlib-devel krb5-devel libicu-devel fuse3-devel libusbx-devel cairo-devel
# 源码：/tmp/FreeRDP-3.33.1（从 3.33.1 tag 解压，解压后根目录就是补丁的 -p1 基准）
cd /tmp/FreeRDP-3.33.1
patch -p1 < /home/yibin/Code/rdpflow/dev-tools/freerdp-floatbar/floatbar.patch
cmake -S /tmp/FreeRDP-3.33.1 -B /tmp/FreeRDP-3.33.1/build-rdpflow -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/freerdp-floatbar \
  -DCMAKE_INSTALL_RPATH=/opt/freerdp-floatbar/lib64 \
  -DWITH_X11=ON -DWITH_SERVER=OFF -DWITH_SAMPLE=OFF -DWITH_CLIENT_SDL=OFF \
  -DBUILD_TESTING=OFF -DWITH_CUPS=OFF -DWITH_PCSC=OFF -DWITH_JPEG=OFF \
  -DWITH_WAYLAND=OFF -DWITH_GTK=OFF -DWITH_DSP_FFMPEG=OFF \
  -DWITH_VIDEO_FFMPEG=OFF -DWITH_FFMPEG=OFF -DWITH_OPENH264=OFF \
  -DWITH_AOM=OFF -DWITH_SWSCALE=OFF -DWITH_CAIRO=ON
ninja -C /tmp/FreeRDP-3.33.1/build-rdpflow -j$(nproc)
sudo cmake --install /tmp/FreeRDP-3.33.1/build-rdpflow
```

## 使用
装到 `/opt/freerdp-floatbar` 就生效，不需要环境变量：`find_freerdp()` 先查
`/opt/freerdp-floatbar/bin/`，再退回 PATH。
```bash
rdpflow --self-check | grep -A2 '"freerdp"'
```
`RDPFLOW_FREERDP` 只在要绕开自动探测时用。

## 分发渠道：flatpak 必须自带这个补丁
flatpak 运行时里没有 FreeRDP，`io.github.rdpflow.RDPFlow.yml` 自己拿 3.33.1
tarball 编一份 `xfreerdp3` 装进 `/app/bin`，而 `find_freerdp()` 的首选候选名正是
`xfreerdp3`。清单里漏打 `floatbar.patch` 时 flatpak 版永远显示上游蓝底小条，且它
的沙箱只有 `--filesystem=home`，看不到 `/opt/freerdp-floatbar`，主机侧装什么都
影响不到它。

## 实测（2026-12-03）
- 自适应宽度：1920 宽会话 → bar `1600x48+160+0`；1280 宽会话 → 1040（clamp 生效）
- 仅全屏：窗口模式（无 /f）下 X 树无 bar 窗口
- 窗口像素：底 #F5F7FA、字 #202530、边 #D0D7DE，浅色扁平生效
- 连接栏按钮仍可点（同进程事件拦截路径 xf_event.c:595/xf_input.c:768 未动）
- 连公司 Windows（10.126.126.2）真实会话截图：rdp-flow-custom-bar.png（项目根目录）

## 未做
- 圆角：需改 shape mask（XShapeCombineMask 的 XFillPolygon → XFillArc + 双缓冲）
- 图标：xbm 24×24 空白边距大，放大到 40 需重画
- 维护：FreeRDP 升级后需 rebase 本补丁
