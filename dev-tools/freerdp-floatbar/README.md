# FreeRDP floatbar 浅色大号定制（dev 分支实验）

背景：rdpflow 的 Windows mstsc 式连接栏必须和 xfreerdp 同进程（独立 Gtk 窗口会被
XGrabPointer 抓走指针导致按钮点不到）。原生 floatbar 的尺寸/配色是编译期硬编码，
本目录保存把它改成"大 + 浅色扁平"的补丁与构建步骤。

## 改了什么（floatbar.patch，对 FreeRDP 3.33.1 的 client/X11）
- 去掉固定像素：`FLOATBAR_HEIGHT 26` / `FLOATBAR_BUTTON_WIDTH 24` 改为运行时按会话
  宽度与 DPI 推算（高度取宽度 3.8%，夹在 30..36 逻辑像素；按钮宽 = 高度 - 4，图标 = 按钮的 70%）
- **宽度自适应**：`create_floatbar()` 先把会话宽度换算成逻辑像素，再算
  `clamp(logical_width - 2*FLOATBAR_SIDE_MARGIN, FLOATBAR_MIN_WIDTH, FLOATBAR_MAX_WIDTH)`：
  - FLOATBAR_SIDE_MARGIN 120（两侧留白，逻辑像素）
  - FLOATBAR_MIN_WIDTH 320、FLOATBAR_MAX_WIDTH 800
  - 例：1920 宽 1x 会话 → 800 宽 bar（x=560 居中）；1728 逻辑宽 2x 会话 → 800 逻辑宽（1600 物理像素）
  - `floatbar->width` 一改，按钮布局/绘制/热区全部自动跟随
- 配色：蓝底 RGB:31/6c/a9 → 浅灰白 RGB:F5/F7/FA；字 RGB:20/25/30；边 RGB:D0/D7/DE
- 按钮：悬停填 RGB:E4/E9/F0，固定态填 RGB:2F/6F/EB（图钉图标转白）
- 字体：XLFD 按条高生成，回退 "fixed"；标题用 XmbTextExtents 真宽居中
- 显隐：默认隐藏，鼠标碰屏幕顶边滑出，离开 420ms 后滑回；图钉固定后常驻

## 尺寸/字体自适应系统 DPI
所有尺寸（`bar_width`/`height`/按钮/边框/图标/字体/基线）都从 `Xft.dpi` 推算，
不写死像素。`create_floatbar()` 用 `XGetDefault(display, "Xft", "dpi")` 读资源
（纯 Xlib，无需链接 Xft），`dpi_scale = dpi / 96`：
- 96dpi（1x）→ bar 800×30、按钮 26、图标 18，字体约 13px
- 192dpi（2x，高分屏/GNOME 缩放 2）→ 所有尺寸自动翻倍（1600×60 物理像素）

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

## 图标花屏 / 2x DPI 段错误：xbm 尺寸必须与传入尺寸一致
内置 `resource/*.xbm` 是 24×24（72 字节）。`XCreateBitmapFromData()` 不看 xbm 自报
尺寸，它按传入的 `width×height` 从数据指针读 `bytes_per_line*height` 字节。

图标盒随 DPI 变（`icon_size = btn_width*6/10`：96dpi → 38，192dpi → 76）。把 24×24
的数组按这个尺寸直接传进去就是越界读。上一版还叠了「按钮宽度再乘一次 dpi_scale」
的错，192dpi 下 `icon_size` 是 163，要读 3.4KB —— 直接越过 `.data` 映射末尾
（`0x4cf000`）撞进未映射页：`Caught signal '段错误' [11]`，栈
`XPutImage ← XCreateBitmapFromData ← xf_floatbar_button_event_expose`，退出码 -11，
也就是"高分屏一连就崩"。96dpi 只越界 118 字节，`.bss` 垫着不崩，但图标花屏。

现态：`xf_floatbar_scale_icon()` 用最近邻把 24×24 放成 `icon_size×icon_size` 的堆
缓冲区，再交给 `XCreateBitmapFromData`；`XCopyPlane` 按 `icon_size` 拷、按
`icon_offset` 居中。传多大就只读多大，任何 DPI 都不会再越界。

复现/验证（不动真实会话，Xvfb 里 3072×1920）：
```bash
# 伪装 XGetDefault("Xft","dpi")=="192"，等价于 GNOME 200%
cat > /tmp/dpishim.c <<'EOF'
#include <string.h>
const char* XGetDefault(void* d, const char* p, const char* n);
const char* XGetDefault(void* d, const char* p, const char* n)
{ (void)d; return (p && n && !strcmp(p,"Xft") && !strcmp(n,"dpi")) ? "192" : 0; }
EOF
gcc -shared -fPIC -o /tmp/dpishim.so /tmp/dpishim.c
Xvfb :99 -screen 0 3072x1920x24 &
DISPLAY=:99 LD_PRELOAD=/tmp/dpishim.so xfreerdp ... /f    # 修复前 exit 139，修复后正常
```
判据：图标暗像素高度在 96dpi 是 14px、192dpi 是 28px（正好 2×），且进程不退。

## 按钮比条还高：btn_width 不要二次乘 dpi_scale
`bar_height` 已经乘过 `dpi_scale`，`btn_width = (bar_height - 8) * dpi_scale` 在
192dpi 下会给出 272px 的按钮塞进 144px 的条。只在 8px 内边距上乘 DPI：
`btn_width = bar_height - (int)(8 * dpi_scale)`。

## 悬停显隐：坐标、位移与动画

现象：全屏会话里鼠标移到屏幕顶部，连接栏不出来；偶尔出来也是一跳一顿。

根因有四层，缺一层都不成：

1. **窗口位置与状态值脱节**。`create_floatbar()` 把窗口建在 `y=0`，而
   `floatbar->y` 按 `default:hidden` 记成 `-height`。之后 `hide_and_show()`
   算出同样的目标值，判定"已经在那儿"，一次 `XMoveWindow` 都不发 —— 条永远停在
   顶部可见位置，任何显隐都无效。
2. **会话窗口的几何在创建时被固化**。xfreerdp 先按远端桌面尺寸建窗（实测
   1024×768），连接栏在那一刻创建，缓存了当时的窗口原点（y=646）和宽度
   （算出的条只有 640 宽）；之后窗口才被拉成全屏 3072×1920。后果：
   - 条不会跟着窗口变宽（640 停在 3072 的会话里）
   - core `MotionNotify` 给的是窗口坐标，加上陈旧原点，把 root y=675 算成 1321；
     XI2 路径算出正确的 29，但紧接着被 core 路径覆盖（两条都写
     `last_motion_y_root`），顶部判定永远不成立
   现态：`xf_floatbar_relayout()` 重算原点/宽高/字体/按钮位置与大小，全屏切换、
   会话窗口 ConfigureNotify、以及 250ms 轮询三处都会触发。
3. **事件源都不保证送达**。全屏抓指针后 core `MotionNotify`、XI2 `XI_Motion`、
   会话窗口的 `ConfigureNotify` 都可能不到（实测三者都出现过缺失）。现态每
   250ms 用 `XQueryPointer` 取一次真实指针位置、用 `XGetWindowAttributes` 取一次
   会话尺寸兜底；事件到达时仍会即时更新。相对鼠标模式（远程隐藏光标）下
   `XQueryPointer` 返回的是被 warp 的点，但那种模式不存在"鼠标贴屏幕顶部"的语义，
   桌面会话都是绝对模式。
4. **位移方式**。上游每个事件把条挪 1px，每个事件都 `XMoveWindow` + 全量重绘，
   看上去就是闪 + 抖。现态是对临界阻尼弹簧的解析解
   `y(t) = target + (a + b t) * exp(-omega t)`（`omega = 24/s`）：从静止出发、无过冲，
   悬停目标中途翻转时按当前位移和速度续算，不会跳变。帧由客户端主循环的
   `xf_floatbar_next_timeout()` 按 16ms 节拍唤醒（空闲 250ms 轮询）；事件回调只改
   目标，不在中途抢帧。只有整数像素变化时才 `XMoveWindow` + `XFlush`。
5. **每帧重绘太重**。每一帧都 `XGetImage` 采样会话窗口下面的远端桌面、两遍盒式
   模糊、再以 2× 画布重栅格化并缩回窗口；2x DPI 下条是 1600×60，单帧成本让
   滑动只剩几次跳变（Xvfb + shadow 3072×1920、dpi=2 实测：`-60 → -45 → -5 → 0`，
   间隔 80–100ms）。现态把整条（玻璃背景、标题、按钮）在可见静止位置渲染一次，
   缓存成 ARGB32 图像；滑出/收起时窗口只 `XMoveWindow`，Expose 只做缓存 blit。
   标题、按钮状态、尺寸、悬停态、桌面在条下重绘时让缓存失效并重画一次；滑出前
   用当前桌面先渲染一次，滑动途中远端重绘只做标记，停稳后再补画。条窗口不设
   X 背景（`background_pixmap=None`），新露出的行不会被服务器先清成黑色。

现态行为：
- `sticky:off,default:hidden`：创建后先露 1.4 秒（让用户知道有这条），然后滑回
  `y=-height`；鼠标 `root_y <= hot_zone`（6 逻辑像素）滑出
- 鼠标在条上（Enter）或拖拽/缩放中保持显示；离开后 420ms 滑回
- 图钉按钮切 `locked`：固定时条常驻，按钮填蓝、图标转白；再点恢复自动隐藏
- 判据（Xvfb + shadow，3072×1920、Xft.dpi=192）：条 `1600x60+736`，悬停时 y
  从 `-60` 逐帧走到 `0`，帧间隔约 16ms（偶有 30ms 调度延迟），全程约 270ms；
  离开 420ms 后逐帧回到 `-60`；隐藏途中把指针移回顶部，y 在 `-40` 处反向连续
  回到 `0`，无跳位。对照旧版同一环境只有 `-60 → -45 → -5 → 0` 三跳
- 判据：会话从 1024×768 变到 3072×1920 后，`--self-check` 日志里应出现
  `relayout 1600x60 at 736`（debug 级）
- 暴露时释放 shape pixmap（上游每次重绘都泄漏一个 width×height 位图）

## 条上“缺一块”：XRender 的 IncludeInferiors

现象：远端桌面在条下面重绘任何东西（GNOME 顶部时钟、提示气泡、通知），条对应那块就被
抹掉，标题缺一截。

根因：`xf_client.c` 给会话窗口建的 XRender picture 用了
`pa.subwindow_mode = IncludeInferiors`，缩放后的每帧 `XRenderComposite(PictOpSrc)` 会
**连子窗口一起覆盖**；连接栏正是该窗口的子窗口。判据（Xvfb 上 30 行小程序即可复现）：
同样一次 `XRenderComposite`，`IncludeInferiors` 时子窗口像素被父窗口的绿色覆盖，
`ClipByChildren` 时子窗口保持原样。

现态：窗口 picture 用 `ClipByChildren`（离屏 primary 仍是 `IncludeInferiors`，它没有
子窗口，不受影响）。代价是父窗口绘制多一层子窗口裁剪，面积只有条那么大。

## 视觉：磨砂玻璃胶囊（模糊真实桌面 + 矢量图标 + 抗锯齿标题）
早先的条用 X core 原语（梯形底 + 1px 线框 + 24×24 xbm 点阵图标 + core X 字体），
接着改成 cairo 纯色胶囊；到 1x 96 dpi 屏幕上，平涂底、细笔画和小字号仍显得颗粒重。

现态是磨砂玻璃材质（`xf_floatbar_draw_surface`）：
- 背景：按 bar 窗口坐标从 `xfc->primary`（离屏远程桌面）采样，两遍可分离盒式模糊
  后叠半透明白 tint（0.78→0.58 垂直渐变）+ 顶部高光渐隐 + 底部压暗，透出模糊的桌面。
  仅在 `SmartSizing` / `MultiTouchGestures` 打开时采样（此时 gfx 先写 primary 再
  `xf_draw_screen`）；两者都关时退回纯色 `#F8FAFD`。
- 刷新：`xf_client.c` 的 `xf_draw_screen_scaled` / `xf_draw_screen_` 画完调用
  `xf_floatbar_notify_paint()`；与条矩形相交则置 dirty，主循环按约 30ms 节流重画
  （动画帧不节流）。primary 还没就绪时同样画纯色回退。
- 抗锯齿：整条先画到 2× ARGB32 image surface，再用 `CAIRO_FILTER_GOOD` 缩到窗口；
  标题用 `CAIRO_ANTIALIAS_GRAY` + `CAIRO_HINT_STYLE_SLIGHT` + 关闭 hint metrics，
  并加 0.8px 白色字底阴影。图标是 cairo 矢量（圆头线帽、1.5–1.7 线宽）。
- 圆角：窗口的 `ShapeBounding` 为整矩形（圆角外先画真实桌面原始像素），用 cairo
  clip 画抗锯齿圆角；`ShapeInput` 仍是胶囊 1-bit mask，圆角外的点击穿透到远程桌面。
  没有 backdrop 时退回 `ShapeBounding` 胶囊 mask。
- 按钮：不再创建 X 子窗口，四个按钮画进条的同一个 cairo surface（玻璃与半透明
  悬停圆盘需要连续底图）；hover/click 改由坐标命中测试（`xf_floatbar_button_at`）。
  悬停为半透明白圆盘，图钉固定态为蓝色渐变圆 + 白色图标。
- 布局对称：图钉在左（8 逻辑像素边距），关闭/还原/最小化在右，按钮 26 逻辑像素、
  间距 2；标题居中并限制在两组按钮之间，过长自动减字号。
- 依赖：`cairo-xlib`（CMake `find_package(Cairo REQUIRED)` +
  `pkg_check_modules(CAIRO_XLIB REQUIRED cairo-xlib)`）；flatpak 清单同步加
  `-DWITH_CAIRO=ON`。

判据：彩色桌面上能透出模糊后的背景色，桌面在条下变化时 30 ms 内随之变化；圆角边缘
平滑、点击圆角外不会拖动条；悬停按钮出现半透明圆盘；点图钉后整圆变蓝并保持显示。

## 打包：客户端随主包一起装，且要断言补丁真在里面
定制客户端不再是独立的伴随包：RPM/DEB 主包内置定制 xfreerdp 与三个共享库，
由 `build-freerdp-floatbar.sh` 从打了 `floatbar.patch` 的 FreeRDP 3.33.1 编出，
装主包即装好并自动启用。旧伴随包由主包 `Obsoletes` / `Replaces` 替换。

判据：
```bash
rpm -q rdpflow                                  # 主包（DEB 用 dpkg -s rdpflow）
strings -a /opt/freerdp-floatbar/bin/xfreerdp | grep rdpflow-floatbar-stamp
# rdpflow-floatbar-stamp:16
rdpflow --self-check | grep floatbar_stamp      # "rdpflow-floatbar-stamp:16"
ldd /opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3 | grep libpulse   # 3.33.1-6 起有
```
客户端日志里同一行带尺寸，可直接判断 dpi 有没有生效：
`[create_floatbar]: rdpflow-floatbar-stamp:16 bar=1600x60 button=52 dpi=2.00`

## 必须开 WITH_CAIRO=ON
rdpflow 的默认画质档位下发 `/smart-sizing:on`（客户端智能缩放）。如果定制版
编译时没有 cairo（`WITH_CAIRO=OFF`，这是 FreeRDP 的默认值），窗口模式连真
Windows 会在收到 New Pointer 更新时报 `SmartScaling requested but compiled
without libcairo support!` 然后 1 秒内黑屏退出、退出码 145。编译参数必须带
`-DWITH_CAIRO=ON -DWITH_SWSCALE=OFF`（swscale 需要 ffmpeg-devel，与系统精简版
libswscale-free 冲突；cairo 足以承担缩放）。

## 声音后端必须显式开 WITH_PULSE
`WITH_PULSE` 的默认值是 `${PulseAudio_FOUND}`：构建机上没装 `pulseaudio-libs-devel`
时 cmake 只打印一行 `pulse not found`，然后**静默**编出一个没有 pulse 后端的客户端，
`WITH_OSS=ON` 顶上。结果在 PipeWire/PulseAudio 的机器上 rdpsnd 只剩 fake
（日志：`[static] Loaded fake backend for rdpsnd` + `OSS device /dev/dsp not available`），
audin 也挂在同一个不存在的 `/dev/dsp` 上 —— 远程声音被丢弃、Windows 那头永远看不到
麦克风，而 `/audio-mode:redirect` 与 `/microphone` 下发什么都没用。`ldd` 全绿也发现不了，
只能看 `ldd …/libfreerdp-client3.so.3 | grep libpulse` 或日志里的后端名。
编译参数带 `-DWITH_PULSE=ON`，并在构建机装 `pulseaudio-libs-devel`（3.33.1-6 起）。

## 仅全屏显示
rdpflow/freerdp.py 下发 `show:fullscreen`（不是 `show:always`）：窗口模式下不创建
floatbar，只有全屏会话才显示连接栏。已实测：非全屏会话 X 树里无 bar 窗口。

## 断线重连：提示必须挂在会话窗口里

现象：网络一断，会多出一个框；框被别的窗口盖住后，远程画面和连接栏都像卡死，等很久
才退出。

根因两层：
- `client/X11/xf_reconnect.c` 的 `xf_retry_dialog()` 在根窗口 `0,0` 建一个 420×90 的
  top-level，没有 `XSetTransientForHint`，也不是会话窗口的子窗口。重连期间客户端主
  线程阻塞在 `client_auto_reconnect_do()`，会话不处理输入；提示框被盖住就只剩冻结画面。
- 取消链路是坏的：WM_DELETE 只让 `xf_process_x_events()` 返回 FALSE，进而置 abort
  事件；但网络断开本身也会置这个事件，下一轮 `freerdp_reconnect()` 又先
  `utils_reset_abort()` 把它清掉，等待循环也不看它。于是点关闭后仍会把 5 次、每次
  15 秒的重试跑完。

现态：
- 提示是会话窗口的**子窗口**，居中，尺寸按 `Xft.dpi` 缩放；父窗口 ConfigureNotify
  时重新居中，父窗口关闭/最小化时一起消失。顶部黑条白字 `Connection lost`，正文是
  `Reconnecting: attempt N of M`，底部提示点击或 Esc 取消。
- 取消时把 `FreeRDP_AutoReconnectionEnabled` 置 FALSE；`client_auto_reconnect_do()`
  的等待循环每 10ms 读一次，命中就返回。`xf_retry_dialog()` 下一次也不会再建提示。
- 全屏抓指针时 `XGrabPointer(..., owner_events=False)` 会把点击送到会话窗口，所以
  `xf_reconnect_event()` 另外用遮罩矩形判断会话窗口坐标里的 ButtonPress；Esc 走
  会话窗口的 KeyPress。

判据（Xvfb + `freerdp-shadow-cli`，见下）：
```bash
# 断线后：遮罩是会话窗口的子窗口，居中
xwininfo -root -tree
#   0x... "FreeRDP: ..."  1280x800+0+0
#     0x... (has no name): ()  460x124+410+338
# 点击遮罩或按 Esc：进程 1 秒内退出，日志出现
#   [client_auto_reconnect_do]: Auto reconnect cancelled
# 服务端恢复：继续重试并重连，日志不应出现 Auto reconnect cancelled
```
构建号 `rdpflow-floatbar-stamp:16`，`%check` 会断言它真的在二进制里。

## 构建（Fedora 45）
```bash
sudo dnf install -y libX11-devel libXext-devel libXrandr-devel libXinerama-devel \
  libXcursor-devel libXi-devel libXdamage-devel libXfixes-devel libxkbfile-devel \
  openssl-devel zlib-devel krb5-devel libicu-devel fuse3-devel libusbx-devel cairo-devel \
  pulseaudio-libs-devel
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
  -DWITH_AOM=OFF -DWITH_SWSCALE=OFF -DWITH_CAIRO=ON -DWITH_PULSE=ON -DWITH_OSS=ON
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

## 实测（Xvfb + freerdp-shadow-cli；2026-12-17 测弹簧+缓存版）
- 自适应：1920 宽 1x → bar `800x30+560`；Xft.dpi=192 时 3072 宽 → `1600x60+736`
- 默认隐藏：会话起来先显示 1.4s，随后 `xwininfo` 读到 y=-30/-60
- 悬停：y 每 15–17ms 前进一步，1x 下 -30→0 约 240ms，2x 下 -60→0 约 270ms；
  隐藏途中指针回到顶部时在 -40（2x）反向连续回 0
- 离开：鼠标离开后 420ms 内保持 0，随后逐帧回到 -30/-60
- 固定：点图钉后鼠标移开 1.2s 仍为 0；再点一次 1.2s 后回到 -56
- 抓指针后照样生效：先在远程区点击（触发 XGrabPointer）再悬停，显隐一致
- 仅全屏：窗口模式（无 /f）下 X 树无 bar 窗口
- 像素：底 #F5F7FA、字 #202530、悬停 #E4E9F0、固定 #2F6FEB

## 未做
- 圆角：需改 shape mask（XShapeCombineMask 的 XFillPolygon → XFillArc + 双缓冲）
- 图标：xbm 24×24 空白边距大，现在是最近邻放大成方块像素；想要细腻边缘要重画位图
- 维护：FreeRDP 升级后需 rebase 本补丁
