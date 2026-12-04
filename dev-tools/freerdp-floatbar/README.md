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
- 96dpi（1x）→ bar 1000×40，字体约 18px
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

## 连接栏闪 + 抖：全屏抓指针后 hover 显隐这套机制根本不工作
现象：全屏会话里连接栏一直闪、位置抖，鼠标稍动它就半隐半现、标题被切掉一截。

根因不是阈值大小，而是**坐标根本没送进来**。上游 `xf_floatbar_hide_and_show()`
靠 `xf_event_MotionNotify()` 里一行 `xf_floatbar_set_root_y(event->y)` 喂位置，
那条路走的是 core `MotionNotify`；全屏会话把指针抓走之后，这个事件不再送到
客户端，`last_motion_y_root` 永远停在种子值上，于是：
- 显隐判定与鼠标实际位置无关，bar 既不跟随也不收起
- 剩下的只有"每个事件循环移动 1 像素"的残影 + 每次 `XMoveWindow` 后的全量重绘
  （`XShapeCombineMask` + 整条位图），看上去就是闪加抖
- 触发区写死 `10`，本来就是按 stock bar 的 26px 高度调的，与本 bar 的高度无关

现态（三条一起才成立）：
- **常驻**：rdpflow 下发 `sticky:on,default:visible`，`floatbar->locked` 为真，
  `hide_and_show()` 整段跳过 —— 没有任何 `XMoveWindow`，也就没有抖动来源
- **尺寸收小**：`FLOATBAR_MAX_WIDTH 1000`、高度取宽度 4%、夹在 28..44，
  1920 宽的会话里是 1000×40（旧值 1600×72 占 83% 宽、按屏幕缩放折合约 115px 高）
- **坐标照样接满**：新增 `xf_floatbar_set_root_position()`，在
  `xf_generic_MotionNotify_()`（core/XI 两条路最终都经过它）和 `xf_input.c` 的
  `XI_Motion` 分支里都喂一次绝对坐标；将来若关掉指针抓取、或改用 hover 显隐，
  位置是现成的，不用再从事件链上游找
- 判据：`XQueryPointer` 取到的是**被 xfreerdp warp 之后**的位置，不能拿来做
  hover 判定（实测它停在被 warp 的点上不动），所以不采用
- 暴露时释放 shape pixmap（上游每次重绘都泄漏一个 width×height 位图）

判据：全屏会话里 bar 的 y 恒为 0，`xwininfo` 连续采样看不到位置变化；
鼠标在远程区任意移动都不产生 `ConfigureNotify`。

## 打包：客户端必须跟主包一起升，且要断言补丁真在里面
现象：主包已经是 0.3.20，公司机照样 200% 缩放下 `-11`，栈还是
`XPutImage ← XCreateBitmapFromData ← xf_floatbar_button_event_expose`。

两个根因，各自都能让"修好的版本"变成没修：
- `Recommends: rdpflow-freerdp-floatbar` 没有版本下限 → dnf 认为机器上已有的
  `3.33.1-2` 已满足建议，只升主包不升客户端。现态下限 `>= 3.33.1-3`（dev 元包
  本来就带下限，裸装主包才踩）。
- `rdpflow-freerdp-floatbar.spec` 的 `%install` 直接从已装的 `/opt` 取件：源码树的
  补丁改了却没重编 FreeRDP，打出来的包仍是旧二进制，却顶着新构建号。补丁现在在
  `create_floatbar()` 里带一行 stamp，spec 的 `%check` 装箱前断言它存在。

判据（两台机器都该一致）：
```bash
rpm -q rdpflow rdpflow-freerdp-floatbar          # 主包 ≥ 0.3.21，客户端 ≥ 3.33.1-6
strings -a /opt/freerdp-floatbar/bin/xfreerdp | grep rdpflow-floatbar-stamp
# rdpflow-floatbar-stamp:7
ldd /opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3 | grep libpulse   # 3.33.1-6 起有
sha256sum /opt/freerdp-floatbar/bin/xfreerdp     # 与本地验证过的一致
```
客户端日志里同一行带尺寸，可直接判断 dpi 有没有生效：
`[create_floatbar]: rdpflow-floatbar-stamp:7 bar=1440x88 button=72 icon=43 dpi=2.00`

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

## 实测（2026-12-03）
- 自适应宽度：1920 宽会话 → bar `1600x48+160+0`；1280 宽会话 → 1040（clamp 生效）
- 仅全屏：窗口模式（无 /f）下 X 树无 bar 窗口
- 窗口像素：底 #F5F7FA、字 #202530、边 #D0D7DE，浅色扁平生效
- 连接栏按钮仍可点（同进程事件拦截路径 xf_event.c:595/xf_input.c:768 未动）
- 连公司 Windows（10.126.126.2）真实会话截图：rdp-flow-custom-bar.png（项目根目录）

## 未做
- 圆角：需改 shape mask（XShapeCombineMask 的 XFillPolygon → XFillArc + 双缓冲）
- 图标：xbm 24×24 空白边距大，现在是最近邻放大成方块像素；想要细腻边缘要重画位图
- 维护：FreeRDP 升级后需 rebase 本补丁
