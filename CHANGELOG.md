# Changelog

本文件格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [0.3.33] - 2026-12-17

### Added

- **可选择本机麦克风输入设备**：连接配置新增「麦克风输入设备」，默认「自动」跟随
  系统默认输入源；选定设备后 Linux 下发
  `/microphone:sys:pulse,dev:<输入源名称>`（PulseAudio / PipeWire 兼容层均认），
  关闭共享麦克风时不下发。设备名只跟连接走，不进全局默认；当前枚举不到已保存的
  设备时仍保留原选择并显式标出，不会因重开配置悄悄丢失。设备名含 `,`、引号或
  控制字符时拒绝保存，避免破坏 FreeRDP 参数解析。

### Fixed

- **全屏连接栏悬停滑出卡顿**：滑出/收起的每一帧都在重新 `XGetImage` 采样条下方的
  远端桌面、做两遍盒式模糊，再以 2× 画布重栅格化并缩回窗口；2x DPI 下条是
  1600×60，单帧耗时高到整段动画只剩两三跳（3072×1920、dpi=2 实测只有
  `-60 → -45 → -5 → 0`，帧间隔 80–100ms）。现在整条在可见静止位置渲染一次并
  缓存，滑动时窗口只移动、Expose 只从缓存 blit；动画从 180ms ease-out cubic
  改为按时间解析求解的临界阻尼弹簧（`omega=24/s`，16ms 固定节拍），悬停打断时
  按当前位移与速度反向，不再跳位，条窗口也不再由服务器清背景。2x 下实测
  帧间隔约 16ms、全程约 270ms。需要 `rdpflow-freerdp-floatbar >= 3.33.1-16`
  （内置客户端构建号 `rdpflow-floatbar-stamp:16`）。

## [0.3.32] - 2026-12-15

### Fixed

- **0.3.31 的 RPM 在 Fedora/el9 上「依赖检测失败」装不上**：主包内置的定制
  `xfreerdp` 是在 Ubuntu 24.04 上编译的，默认打开了 FUSE 剪贴板文件复制与
  系统 ICU 字符转换，于是 `libfreerdp-client3` 依赖 `libfuse3.so.3`、
  `libwinpr3` 依赖 `libicuuc.so.74()`（Ubuntu 24.04 的 ICU 74）。目标系统没有
  这些 soname，dnf 直接拒绝安装。现在编译内置客户端时显式关闭
  `WITH_FUSE`、改用内置 Unicode 转换（`WITH_UNICODE_BUILTIN=ON`）并关掉
  `WITH_TIMEZONE_ICU`，这两个版本敏感依赖从二进制里消失，RPM/DEB 的依赖
  只剩各发行版都有的通用库。

## [0.3.31] - 2026-12-15

### Changed

- **Linux 主包内置定制 FreeRDP 客户端**：RPM/DEB 现在自带打了连接栏补丁的
  `xfreerdp` 与 `libfreerdp3` / `libfreerdp-client3` / `libwinpr3`，装主包就
  一起装好并自动启用，不再依赖单独的 `rdpflow-freerdp-floatbar` 包。旧伴随包由
  主包 `Obsoletes` / `Replaces` 替换，避免文件冲突。新增
  `build-freerdp-floatbar.sh` 作为单一构建入口，release 与 CI 会先编译补丁版
  FreeRDP 再打包。RPM 从 `noarch`、DEB 从 `all` 改为按架构构建与命名。

## [0.3.30] - 2026-12-15

### Changed

- **连接栏换成毛玻璃胶囊观感，图标改为矢量绘制**：连接栏由原先的浅灰实心条改为带背景模糊的
  半透明胶囊；按钮图标从位图改成 cairo 矢量绘制（圆角矩形、描边文字），高分屏下不再有锯齿。
  对应定制客户端 `rdpflow-freerdp-floatbar >= 3.33.1-15`。
- **首页去掉营销文案区**：启动页的 eyebrow、大标题与副标题整块移除，只保留连接入口，界面更紧凑。

### Fixed

- **Fedora 上「立即更新」报「软件包未核验：没有签名」并以状态码 2 失败**：更新器内联
  执行 `rpm -Uvh`，而 rpm 6 起的默认策略 `_pkgverify_level all` 拒绝未签名包，发布出去的
  rpm 又都没有签名。现在先用 `rpm -qp --qf '[%{RSAHEADER:pgpsig}]…'` 探一次包内签名，
  只有确实没有签名可校验时才补 `--nosignature`；带签名的包照旧验签，读不出签名状态时
  也按带签名处理。
- **高分屏下连接栏图标花屏、2x DPI 段错误**：内置 xbm 图标是 24×24，但 `XCreateBitmapFromData`
  按传入尺寸读数据，DPI 放大后越界读越过 `.data` 映射末尾触发段错误。现在用最近邻把图标缩放
  到目标尺寸的堆缓冲区再交给 Xlib，任何 DPI 都不会越界。

## [0.3.29] - 2026-12-10

### Fixed

- **断线重连时多弹一个框、会话和连接栏全都失去响应**：自动重连期间 FreeRDP 在根窗口
  `0,0` 另建一个 420×90 的裸 X 窗口，既不是会话窗口的子窗口，也没有 transient-for
  关系；主线程这时阻塞在重试里，提示框一旦被别的窗口盖住，远程画面就一直冻着，用户
  只能判定为卡死。现在提示改成会话窗口内的居中遮罩（460×124 逻辑像素，按 `Xft.dpi`
  缩放），随会话窗口移动/关闭，显示 `Connection lost`、第几次重试和取消提示，不会再
  和远程画面分离。
- **点提示框或按 Esc 取消后还要等满 15 秒**：取消原先只置 abort 事件，而自动重连的
  等待循环不检查它，下一轮 `freerdp_reconnect()` 还会把 abort 清掉。现在取消时关闭
  `AutoReconnectionEnabled`，等待循环每 10ms 检查一次，点击后立即结束；正常断线重连
  照旧重试。全屏会话抓指针时，落在遮罩矩形内的点击也会被识别（`owner_events=False`
  会把点击送到会话窗口）。需要 `rdpflow-freerdp-floatbar >= 3.33.1-13`。

## [0.3.28] - 2026-12-08

### Changed

- **连接栏收小，按钮与图标跟着条一起放大**：条宽上限 1000 → 800 逻辑像素，高度取
  宽度的 3.8%、夹在 30..36 逻辑像素（1920 宽 1x 会话 → 800×30，2x 的 3072 宽会话 →
  1600×60）；按钮由「条高-7」改成「条高-4」，图标占按钮 70%。xbm 里的图形只占 24×24
  位图的中间约 9×9，之前整张缩放所以怎么调都显得小，现在先裁出图形包围盒再映射到
  图标区。显隐滑动 150ms → 180ms、每 16ms 一帧并显式 flush，shape 掩码按尺寸缓存。
  需要 `rdpflow-freerdp-floatbar >= 3.33.1-12`。

### Fixed

- **真实桌面上连接栏仍然不出来**：条是在会话窗口还停在建连初期尺寸（实测 1024×768、
  窗口 y=646）时创建的，宽度和窗口原点被一起固化；窗口随后拉成 3072×1920 全屏，条
  却仍是 640 宽，core MotionNotify 又用陈旧原点把 root y=675 算成 1321、覆盖掉 XI2
  算对的 29，顶部判定永远不成立。现在全屏切换、会话窗口 ConfigureNotify、250ms 轮询
  三处都重排原点与尺寸，并且每 250ms 用 XQueryPointer 取真实指针位置兜底 —— 全屏抓
  指针后 core/XI2 motion 与 ConfigureNotify 都可能不到。需要
  `rdpflow-freerdp-floatbar >= 3.33.1-10`。
- **连接栏被远端重绘「咬掉一块」**：会话窗口的 XRender picture 用了
  `IncludeInferiors`，缩放后的每帧合成会连子窗口一起覆盖，而连接栏正是它的子窗口；
  远端在条下面重绘什么（GNOME 顶部时钟、提示气泡）就会把条那块抹掉。窗口 picture
  改用 `ClipByChildren`，离屏 primary 保持不变。需要
  `rdpflow-freerdp-floatbar >= 3.33.1-12`。
- **系统包被误判成便携包，更新时往 `/usr` 里写**：rpm 的 `/usr/libexec/rdpflow`
  上一级是 `/usr`，那里本来就有系统装的 `/usr/bin/rdpflow`，只看「父目录里有
  bin/rdpflow」于是把系统包认成解开的便携包，点「立即更新」会拿 tar.gz 覆盖
  `/usr/lib/rdpflow` —— 非 root 报一个看不出所以然的 EACCES，root 则绕过包管理器改
  系统文件。现在只认 `<root>/lib/rdpflow` 且 `<root>` 不是 `/`、`/usr` 或系统前缀，
  `_apply_portable` 也拒绝覆盖系统路径。

## [0.3.27] - 2026-12-08

### Fixed

- **全屏会话里鼠标移到顶部调不出连接栏**：连接栏窗口创建时被放在 `y=0`，而状态里的
  `y` 按「默认隐藏」记成 `-height`，之后每次显隐都判定「已经在目标位置」，一次
  `XMoveWindow` 都不发 —— 条要么永远贴在顶部，要么再也回不来。现在窗口位置与状态
  同步初始化，并且整套显隐改成 150ms 的 ease-out 滑动：鼠标碰到屏幕上边缘滑出、离开
  420ms 后滑回，图钉按钮固定后常驻（按钮填蓝、图标转白），会话开始时先露 1.4 秒提示
  位置。动画由客户端主循环按帧唤醒，不再依赖「来一个事件挪 1 像素」，所以不会闪。
  尺寸按逻辑像素算一次再乘 DPI（此前 2x 屏上宽度被重复缩放）；图标改为浅底深色
  （xbm 的 1 位是外框，之前把前景/背景弄反，按钮成了黑方块）。需要
  `rdpflow-freerdp-floatbar >= 3.33.1-8`。

- **点「立即更新」报 `The read operation timed out`**：更新链路只用标准库 `urllib`，而它
  只认 `http_proxy` / `https_proxy` / `all_proxy` 环境变量，不读桌面会话里的系统代理设置。
  从图标启动的应用拿不到 shell 里那两个变量（本仓库的 `.bashrc` 也刻意不往整个会话注入），
  于是系统里明明开着代理，更新却直连 GitHub —— release 资产落在
  `release-assets.githubusercontent.com`，国内直连经常几十秒不动，`DOWNLOAD_TIMEOUT = 30`
  到点就是这句读超时（日志里 09:28:48 开始、09:29:18 失败，正好 30 秒）。
  新增 `netproxy.py` 统一解析代理：`RDPFLOW_PROXY` → `~/.config/rdpflow/network.json` 的
  `proxy` → 环境变量 → GNOME 系统代理（`manual` 档，连 `ignore-hosts` 直连名单一起认）
  → 直连。检查更新与下载都按这个结论发请求，直连时显式挂空 `ProxyHandler`，免得解析结论
  和实际出网是两回事。诊断日志多一行「更新网络：…」，写明本次用的代理与来源。

## [0.3.26] - 2026-12-04

### Added

- **wheel 的安装不再依赖 pip**：纯 Python 的 wheel 就是一个 zip，解进 site-packages
  与 `pip install --force-reinstall --no-deps` 结果一致（顶层模块目录 + `.dist-info`）。
  只在「pip 本身用不了」时降级：`No module named pip`、PEP 668 的
  `externally-managed-environment`、`pip is not installed`；pip 报的是包本身的问题
  （依赖解不出、文件损坏）时照原样抛给界面，那才是用户要看的根因。系统
  site-packages 不可写就退到用户 site-packages —— 它本来在 `sys.path` 上，重启后
  照样导入新版本，也不必为了写系统目录去提权。安装前按新 wheel 的文件清单删掉上一版
  留下的模块与 `.dist-info`，并拒绝 `../` 逃逸成员和被裁掉 `.dist-info` 的包。

### Fixed

- **系统包安装的机器点「立即更新」，死在 `No module named pip`**：RPM 把包放进
  `/usr/libexec/rdpflow`、deb 放进 `/usr/lib/rdpflow`，两者都不在 site-packages 下，
  旧判据于是把整棵树当成源码树、推荐了 wheel。现在先读 `/etc/os-release` 的 `ID` 与
  `ID_LIKE` 判断是 rpm 系还是 deb 系（认不出来按 deb，猜错会让用户拿 rpm 命令装 deb），
  系统路径据此给 `.rpm`/`.deb`。
- **解压在 `/opt`、`/usr/local` 的便携包被当成系统包**：现在靠 `<root>/bin/rdpflow`
  启动器认出来，判成 portable，不再按路径前缀误判。

## [0.3.25] - 2026-12-04

### Fixed

- **连接栏一直闪、一直抖**：全屏会话会把指针抓走，上游靠 core `MotionNotify` 驱动的
  hover 显隐因此收不到坐标 —— 连接栏既不跟随也不消失，只剩"每个事件移 1 像素"的残影，
  看上去就是闪加抖。现在连接栏常驻（`sticky:on,default:visible`），`hide_and_show()`
  整段跳过，没有任何移动；尺寸同时从 1600×72 收到 1000×40（1920 宽的会话里从 83%
  缩到 52%）。

## [0.3.24] - 2026-12-04

### Added

- **会话收场的原因分成本机断开 / 服务端断开 / 客户端崩溃 / 连接失败四类**：以前只看
  退出码，而 FreeRDP 无论谁先松手都打同一行 `ERRCONNECT_CONNECT_CANCELLED`、退出码
  0 —— 被服务端踢下线在界面上和"自己点断开"一模一样。现在采集线程留下末尾 200 行，
  按 `ERRINFO_*` 断开原因判服务端（并说明可能是别处登录接管或被管理员注销）、按
  `xf_Pointer: Invalid window` 判客户端收场、负退出码判崩溃，三者都不占的才报连接失败。

### Fixed

- **远程声音与麦克风一直没生效**：定制客户端 3.33.1-5 及更早是在没装
  `pulseaudio-libs-devel` 的机器上配置的，cmake 于是把 PulseAudio 后端静默关掉，
  rdpsnd 只剩 `fake` 与 `oss`（日志里 `Loaded fake backend for rdpsnd`、
  `oss entry returns error 20`），`/audio-mode:redirect` 和 `/microphone` 下发什么都没用。
  现按 `WITH_PULSE=ON` 重编为 3.33.1-6，主包 `Recommends` 与 dev 元包的客户端下限
  一并提到 `>= 3.33.1-6`。

## [0.3.23] - 2026-12-04

从 0.3.20 直升的机器这一版一次拿全：0.3.21（`Recommends` 加版本下限、客户端
`%check` 断言 build stamp）、0.3.22（`--self-check` 报出 `floatbar_stamp`）与下面的
连接栏修复。

### Fixed

- **全屏会话里连接栏一直闪、位置抖，鼠标一动就半隐半现、标题被切**：
  `xf_floatbar_hide_and_show()` 沿用上游的 10px 顶部触发区，而那个值是按 stock 26px
  的条调的；本补丁的条是 72px（2x DPI 下 144px），鼠标还停在条上就已经被判成"离开"，
  每来一次鼠标移动 `y` 就减 1，几十步后停在半隐状态，鼠标落回顶部 10px 内又反向爬回
  —— 来回穿越阈值就是"闪"，而每个 ±1px 都是 `XMoveWindow` 加一次全量重绘。现在直接
  移到目标位置（mstsc 行为），触发区按条高算并带滞回（`show_zone = height + 6`、
  `hide_zone = height + 28`），鼠标真在条上或正在拖动/缩放时保持不动，
  `last_motion_y_root` 播种成窗口高度让 `default:hidden` 仍然初始隐藏。
- **每重绘一次泄漏一个 X shape pixmap**：`xf_floatbar_event_expose()` 每次重绘都新建
  shape pixmap 且从不释放，滑几十次就是几十 KB 的 X 资源；现在暴露完即释放。
- **定制客户端的构建标记升到 5**：`rdpflow-freerdp-floatbar` 的 `%check` 断言
  `rdpflow-floatbar-stamp:5`，主包与 `rdpflow-dev` 都要求 `>= 3.33.1-5`，避免升了主包
  却留着仍在抖动的旧客户端。

## [0.3.22] - 2026-12-04

### Added

- **`rdpflow --self-check` 报出定制客户端的 build stamp**（`floatbar_stamp`）：
  修好的与没修的定制客户端 `--version` 都是 `FreeRDP version 3.33.1`，光看版本号
  分不出来；打补丁时会写一行 `rdpflow-floatbar-stamp:4`，自检直接读二进制里的它。

## [0.3.21] - 2026-12-04

### Fixed

- **只升 rdpflow 不升客户端，200% 缩放下照样一连就段错误**：`Recommends:
  rdpflow-freerdp-floatbar` 没有版本下限，dnf 认为机器上已有的 3.33.1-2 已满足
  建议，于是主包升到 0.3.20、客户端却还是没修复的那版 —— 表现就是
  `XPutImage ← XCreateBitmapFromData ← xf_floatbar_button_event_expose`、
  退出码 -11，和 0.3.20 修掉的那个完全一样。现态 `Recommends: ... >= 3.33.1-3`。
- **定制客户端包的"新构建号发旧二进制"**：`rdpflow-freerdp-floatbar.spec` 的
  `%install` 直接从已装的 `/opt/freerdp-floatbar` 取件，源码树的补丁改了却没重编
  时，打出来的包仍是旧代码。补丁现在在 `create_floatbar()` 里带一行
  `rdpflow-floatbar-stamp:4`（`strings` 与客户端日志都能看到），spec 的 `%check`
  装箱前断言它在，否则构建失败。

## [0.3.20] - 2026-12-04

### Fixed

- **高分屏（系统缩放 200%）下全屏会话一连就段错误**：定制 `xfreerdp` 把连接栏
  图标盒按 `Xft.dpi` 放大（192dpi → 163px），而 `XCreateBitmapFromData()` 拿到的
  仍是固定 24×24、72 字节的 xbm 数组，它按传入尺寸去读 3.4KB —— 一路读过 `.data`
  段末尾的未映射页，死在 `XPutImage` 里（`Caught signal '段错误' [11]`、退出码
  -11，调用栈 `XPutImage ← XCreateBitmapFromData ← xf_floatbar_button_event_expose`）。
  现在先把 xbm 用最近邻放大成 `icon_size×icon_size` 的堆缓冲区再建位图，传多大就
  只读多大；同一处也就是上一版"图标花屏"的越界读。
- **2x DPI 下连接栏按钮被二次放大**：`btn_width = (bar_height - 8) * dpi_scale`，
  而 `bar_height` 本身已经乘过 `dpi_scale`，144px 高的条里塞进 272px 的按钮。
  改为只在 8px 内边距上乘 DPI。

## [0.3.19] - 2026-12-04

### Fixed

- **Flatpak 版永远显示上游蓝底小连接栏**：`io.github.rdpflow.RDPFlow.yml` 自己
  从 3.33.1 tarball 编一份 `xfreerdp3` 装进 `/app/bin`，但清单里没打
  `floatbar.patch`，编出来就是上游默认配色（`RGB:31/6c/a9` 蓝底白字）；而
  `find_freerdp()` 的首选候选名正是 `xfreerdp3`，所以 flatpak 版一定用自带的那个。
  叠加沙箱只有 `--filesystem=home`、看不到 `/opt/freerdp-floatbar`，主机侧怎么装
  定制客户端都影响不到它。现在清单把补丁作为 patch 源应用。
- **系统 freerdp 再也卸不掉**：`rdpflow` 原来硬依赖发行版的 `freerdp` 包，而它
  正是"连接栏还是蓝色小框"的来源。RPM/DEB 都改成不再依赖（`Recommends`），
  唯一受支持的客户端是 `rdpflow-freerdp-floatbar` 装进 `/opt/freerdp-floatbar`
  的定制版；缺客户端时的提示文案也改成指向该包。
- **`floatbar.patch` 无法直接用于打包**：补丁头原来是不带路径的裸文件名，只能在
  `client/X11/` 里 `patch -p0`。改成 `a/client/X11/...` 形式，从解压后的源码根
  目录 `patch -p1` 即可，flatpak-builder 与手工构建共用同一份补丁。

## [0.3.18] - 2026-12-04

### Fixed

- **装了定制 FreeRDP 包却不生效，必须手设环境变量**：`find_freerdp()` 原来只认
  `RDPFLOW_FREERDP` 和 `PATH` 里的裸名字，而 `rdpflow-freerdp-floatbar` 把客户端
  装在 `/opt/freerdp-floatbar/bin/`（不在 PATH），装完仍回退到系统 `xfreerdp`，
  连接栏还是原生蓝条。现在按「显式指定 → 随包安装 → PATH」三级解析：新增
  `runtime.freerdp_preferred_paths()` 探测 `FREERDP_PREFIXES` 下真实可执行的
  客户端，装了什么包就用什么特性，环境变量降级为「临时绕开自动探测」。
  没装定制包时该探测返回空元组，行为与之前完全一致。

## [0.3.17] - 2026-12-04

### Changed

- **连接栏尺寸/字体自适应系统 DPI**：所有度量（宽度/高度/按钮/边框/图标/字体/
  基线）从 `Xft.dpi` 推算，`dpi_scale = Xft.dpi / 96`。高 DPI 屏（192dpi，
  GNOME 缩放 2）整条和字号自动翻倍，不再写死像素。此前高分屏上整条比系统 UI
  小一半。改用 `XGetDefault(display, "Xft", "dpi")`（纯 Xlib，无需 Xft 库）。

### Fixed

- **更新安装失败只报退出码，界面拿不到根因**：`selfupdate._run` 原来用
  `subprocess.run(check=True)`，pip/dpkg/rpm 的有效诊断在 stderr，异常里却只剩
  退出码。现在捕获输出，失败时把 stderr（回退 stdout）末尾 2000 字符连同退出码
  一起抛进 `InstallError`，超长日志截断避免撑爆界面文案。
- **pip --user 装的包被误判成 rpm 通道**：`detect_channel` 原来把源码树和系统
  site-packages 都归到 `/site-packages` 分支，按发行版猜成 rpm。`~/.local/…/site-packages`
  的 `pip --user` 安装现在优先判为 source，走 wheel 更新。

## [0.3.16-dev] - 2026-12-03

### Fixed

- **连接栏标题字太小**：定制 floatbar 用 X core "fixed" 字体（约 12px），在 48px
  高的条里几乎看不清。改用 liberation-sans 24pt（带 fixed 兜底），标题居中改用
  `XmbTextExtents` 按真实字宽算，不再用 `len*2` 近似。
- **点关闭没彻底退出**：Adw 单实例应用默认关窗后常驻后台，导致下次从菜单打开
  只是唤醒旧进程、缓存着旧的 FreeRDP 路径（系统 xfreerdp、蓝色小条）。窗口
  `close-request` 现在 `quit()`，下次启动是全新实例重新解析。

## [0.3.15-dev] - 2026-12-03

### Changed

- **dev 分支测试包**：连接栏交给定制编译的 FreeRDP floatbar（浅色扁平、大尺寸、
  宽度自适应、仅全屏显示），需配合 `rdpflow-freerdp-floatbar` 包使用。main 分支
  仍是 0.3.14 稳定版（原生 floatbar）。详见 dev-tools/freerdp-floatbar/README.md。

## [0.3.14] - 2026-12-03

### Fixed

- **远程窗口整个点不了的回归**：自绘连接栏是独立 Gtk 窗口，全屏下与 xfreerdp
  的鼠标抓取无法共存——抓鼠标则按钮点不到，关抓取（`/mouse:grab:off`，0.3.9
  引入）则远程窗口所有点击都被本地系统吃掉。彻底弃用自绘条，连接栏统一交给
  FreeRDP 原生 floatbar：它与 xfreerdp 同进程，事件在转发远程前被拦截处理，
  抓取态下按钮照样可点（这正是 Windows mstsc 的实现方式）。同时恢复鼠标抓取，
  远程窗口恢复可点击。floatbar 参数用
  `/floatbar:sticky:off,default:hidden,show:always,position:center`：不粘滞、
  默认隐藏、悬停屏幕顶部滑出、贴会话窗口顶居中。外观尺寸/配色是 FreeRDP
  编译期常量（576×26），如需更大更美观须单独定制 FreeRDP，见后续工程。

## [0.3.13] - 2026-12-03

### Fixed

- **浅色连接栏仍卡在屏幕正中**：Gtk.Application 路径下（GUI 进程走这条），
  `set_visible(True)` 让窗口 map 后，mutter 在 override-redirect 生效前把条摆到
  默认位置（多屏大桌面上就是屏幕正中），覆盖了 `_place` 同一帧的
  `move_to(OFFSCREEN)`。此后 `_track` 每 150ms 以 `should_show=False` 调
  `_set_visible(False)`，但它开头 `if visible == self._visible: return`：初始
  `_visible` 就是 False，于是直接返回、再也不纠正位置 —— 条永久卡在正中且
  常驻可见。现在隐藏状态下即使状态没变也每次 `move_to(OFFSCREEN)` 压回屏幕外，
  直到会话窗口出现、指针进热区才滑出。Gtk.Application 复现验证：修复前
  `geom=(600,510)`，修复后稳定 `(-10000,-10000)`。

## [0.3.12] - 2026-12-03

### Changed

- **自绘连接栏改成浅色扁平大尺寸，贴近 mstsc 观感**：0.3.11 换用的 FreeRDP 原生
  floatbar 尺寸（576×26）和配色都是编译期常量，太小也不好看。改回自绘条并做
  外观大改版：条 720×92、按钮 64px、图标 32px、热区 72px，白底深字圆角扁平
  配浅灰描边与柔和阴影，标题 22px。`wants_session_bar()` 恢复启用自绘条，
  `build_arguments()` 恢复"自绘条启用时下发 `/mouse:grab:off`（否则按钮被全屏
  XGrabPointer 挡住点不到）、未启用时回退原生 `/floatbar:default:visible`"。
  0.3.9/0.3.10 的 `get_xid` 定位与 `present_bar()` 同步藏屏外修复保留。

## [0.3.11] - 2026-12-03

### Changed

- **连接条改用 FreeRDP 原生 floatbar，实现 Windows 自带 mstsc 那种体验**：原来的
  自绘控制条是独立 Gtk 窗口，三个毛病都出在这个架构上 —— ①全屏 RDP 时 xfreerdp
  用 `XGrabPointer` 抓走指针，所有鼠标事件都送给它，独立小窗收不到点击（按钮点了
  没反应，看起来像"映射成远程电脑的按键"）；②窗口位置由 WM 摆，多屏大桌面上落到
  屏幕正中；③它作为另一个进程/窗口存在。现在改用 xfreerdp 自带的 floatbar：
  它是 xfreerdp 自己在 root 上创建的窗口，按钮事件在前端事件循环里先于远程输入
  转发被拦截处理，全屏抓鼠标时照样能点；贴会话窗口顶部、水平居中。参数
  `/floatbar:sticky:off,default:hidden,show:always,position:center` 实现"非粘滞、
  默认隐藏、鼠标移到屏幕顶部才滑出、离开即收回"。`wants_session_bar()` 恒 False，
  不再创建自绘窗口；旧的 `session_bar` 参数与 `/mouse:grab:off` 一并停用。

## [0.3.10] - 2026-12-03

### Fixed

- **多屏/HIDPI 下控制条仍卡在屏幕正中**：0.3.9 里 `present_bar()` 先 `set_visible(True)`
  让窗口 map，WM 立刻把条摆到默认位置（多屏大虚拟桌面上就是屏幕正中），随后那句
  `move_to(OFFSCREEN)` 因为 `self._window_id` 还是 None 直接空转 —— 真正的隐藏要等
  120ms 后的 `_locate`。这段空窗期里条露在屏幕中央、还不是 override-redirect，
  点击就穿透到全屏 RDP。现在 `present_bar()` 在 `set_visible(True)` 后同步跑一次
  `_locate(0)`：GDK surface map 后同步就绪，`get_xid` 立即可用，拿到 XID 后 `_place`
  立刻设 override-redirect 并挪到屏幕外，从第一帧起不露面、不穿透；surface 尚未
  就绪时 `_locate` 内部照旧安排 120ms 重试窗口。公司机多屏（虚拟屏 6528×2304、
  HiDPI scale=2）SSH 实测钉住该根因。

## [0.3.9] - 2026-12-03

### Fixed

- **全屏控制条吸附失效、点不中按钮**：控制条定位原来只靠"按窗口标题反查 XID"，
  标题被 WM 改写或重名时反查失败，`_window_id` 一直是 None，于是
  `move_to`/`_place`/`_track` 全部空转 —— 条停在 GTK 默认位置（屏幕正中）且一直
  可见，override-redirect 与悬停显隐都不生效。现在优先从 `GdkX11.X11Surface.get_xid()`
  直接拿本窗口 XID，标题反查退为回退路径；拿到 XID 后立刻脱管并开始跟随。
  同时自绘条启用时下发 `/mouse:grab:off`，关掉 FreeRDP 的鼠标抓取，否则指针事件
  全被 xfreerdp 转给远程，条上的按钮点不动（表现为"映射成远程电脑的按键"）。

## [0.3.8] - 2026-12-02

### Added

- **「检查更新」弹窗改为立即更新**：原来的「打开发布页」按钮换成「立即更新」，
  点击后自动下载对应发行包 → 安装 → 重启应用，全程在后台线程里跑、进度回写诊断页。
  新增 `selfupdate.py` 承接整条链路：流式下载并核对长度、按运行时渠道生成安装方案
  （AppImage 原子替换自身、便携包覆盖 `lib/rdpflow`、deb/rpm/flatpak/wheel 调包管理器、
  Windows 安装包交给 Inno Setup 静默安装并自行拉起）、新进程脱离当前进程组后重启。
  下载/执行/重启皆可注入，`tests/test_selfupdate.py` 在无网络无 root 下钉住每一步。

## [0.3.7] - 2026-12-02

### Changed

- **连接条改成吸附会话窗口、悬停才出现的控制条**。之前的控制条是一块独立窗口，
  永远钉在屏幕顶部（还被 WM 夹到顶栏下沿），跟远程桌面窗口没有任何视觉关联，
  用户分不清它管的是哪个会话。现在控制条贴在 xfreerdp 会话窗口上沿内侧、水平
  居中，平时藏在屏幕外，鼠标移到窗口顶部热区（或条本体）才滑出来，移开就收回；
  跟随会话窗口的位置走，而不是钉死在屏幕某处。视觉上与远程窗口是一体的。
- 控制条不再按 display_mode 限制 —— 吸附条贴的是会话窗口本身，窗口模式和全屏
  模式都适用；藏在顶部、悬停才出现，不会挡住普通窗口里的远程内容。只在 X11
  （含 Xwayland）下启用，GNOME Wayland 下继续用 FreeRDP 自带浮条。
- 显隐靠把窗口挪进/挪出屏幕，而不是 `set_visible(False)`：GTK4 隐藏顶层窗口会
  销毁它的原生 X surface，再显示重建一个新 XID，override-redirect 与摆位全丢。
  条一直映射着、只在屏幕内外之间移动，XID 保持稳定。
- 控制条高度 54px（原 60px），上下内边距收紧，44px 按钮 + 22px 图标不变。

### Added

- `sessionbar_geometry.bar_position()` / `pointer_over_bar()` 作为纯几何函数，
  配套单测覆盖居中、窗口窄于条、指针在热区/条本体/窗口外/无指针等情形。几何计算
  单独成模块、不 import gi，测试才能在 CI 那套无 PyGObject 的裸解释器里跑。

## [0.3.6] - 2026-12-02

### Changed

- **「检查更新」弹窗只给结论，不再塞发布说明原文**。之前把 GitHub Release 的
  Markdown 正文整段塞进模态框（截到 1200 字符），而发布说明常常整篇是各形态的
  安装命令——弹窗一屏 `flatpak install ...`，既读不完也读不出"这版改了什么"。
  现在正文只有当前版本与建议下载的包，更新要点走 `update.summarize_notes()`：
  只取列表项（代码块、小标题、纯粗体分节行都丢掉），合并 Markdown 折行，每条
  按字数在标点处截断、不切断英文标识符；整篇全是安装步骤时宁可空着，也不把
  `**Flatpak (x86_64)**` 当要点。完整说明留在发布页。

### Fixed

- **连 Windows 时"第一次连卡在登录画面、断开重连就好"**。卡住的那一帧是 LogonUI
  从锁屏切到欢迎界面的过渡态：认证早就过了（日志里 `Logon Info V2` 已下发），剩下
  的是服务端还认为「上一条连接」活着，于是新连接被当成一次接管去抢会话，登录界面
  就停在半路。客户端侧的两条诱因都已处理：
  - 断开时给 FreeRDP 的退场宽限从 1 秒提到 5 秒（`STOP_GRACE_SECONDS`），少走
    SIGKILL 那条"把服务端丢在半死状态"的路。实测它收到 SIGTERM 后 30ms 就退完。
  - 建连前先清掉同一条连接没退干净的旧会话进程（`reap_stale_sessions`）：子进程
    环境里打 `RDPFLOW_SESSION=<连接 id>` 标记，靠 `/proc/<pid>/environ` 认领 ——
    FreeRDP 的命令行只有 `/args-from:fd:N`，目标地址不在 argv 里，pgrep 找不到。
  - 强制结束时在会话日志里写明原因与后果，别再让用户对着一个静止画面猜。

### Added

- 详情页「会话诊断」新增「重新连接」：断开、等旧进程真的退场、再连一次，一步到位。
  这就是卡在登录界面时唯一确定有效的动作，顺手避开了"先 kill 再连"。

## [0.3.5] - 2026-12-02

### Added

- **全屏会话控制条**：会话铺满屏幕（全屏 / 多屏）时，在屏幕顶部居中给一条 460×60
  的自绘控制条，44px 按钮 + 22px 图标，左侧是连接名，右侧「退出全屏」「断开连接」。
  取代 FreeRDP 自带浮条 —— 那个尺寸在源码里写死（`xf_floatbar.c` 的
  `FLOATBAR_HEIGHT` 26 / `FLOATBAR_BUTTON_WIDTH` 24），命令行只有
  sticky / default / show / position 四个开关，没有尺寸参数，1440p 以上只剩指甲盖大。
- 控制条走 override-redirect：mutter 把这类窗口放进 `META_LAYER_OVERRIDE_REDIRECT`
  层，才能压在全屏会话之上。被正常管理的窗口做不到 —— 实测 `wmctrl -e` 与
  `xdotool windowmove` 都被 WM 忽略，窗口只会停在它随手摆的角落。
- 找窗口、退全屏、摆位置全走 libX11（`_NET_WM_NAME` 查标题、EWMH 客户端消息退
  全屏），不再依赖 `wmctrl` —— 少一个用户不装就静默失效的外部工具。

### Changed

- **Wayland 会话下自动走 X11 后端**：`main()` 在导入 GTK 之前，若检测到
  `WAYLAND_DISPLAY` 与 `DISPLAY` 同时存在且用户没设 `GDK_BACKEND`，就设成 `x11`。
  Wayland 原生窗口既不能自定位也越不过全屏层，mutter 又不实现 layer-shell —— 不切
  后端，上述控制条直接不可用。xfreerdp 本来就是 X11 程序，整条链路反而更一致。
- 全屏时不再叠 FreeRDP 的浮条（`/floatbar` 只在画不出控制条时才下发），窗口标题
  统一为 `RDPFlow - <连接名>`，退出全屏与断开都靠它反查窗口。

## [0.3.4] - 2026-11-30

### Added

- **检查更新**：菜单新增「检查更新」，诊断页新增「软件更新」卡片，两处走同一个
  `update.fetch_latest()`。向 GitHub Releases 要最新一版，把 tag 与 `__version__`
  按数字段比较后给出「已是最新」或「发现新版本 0.4.0（当前 0.3.3）」。
- 有新版本时按本次分发形态挑安装包：AppImage 认 `APPIMAGE` 环境变量、Flatpak 认
  `/.flatpak-info`、Windows 认冻结 + `nt`、系统包按 `/etc/redhat-release` 分 rpm/deb，
  源码运行改为查 `/releases` 列表取最高版本。校验和与签名文件不会被当成安装包推荐。
- 挑包先剔异架构再比渠道：`aarch64` 的用户不会被推荐 `x86_64` 的 AppImage，
  `noarch` / `_all` 这类通用包仍然两种架构都匹配。Linux 便携版拿 `-linux-<arch>.tar.gz`
  而不是 Windows 的 `-portable.zip`，源码运行拿 wheel 而不是某个 exe。
- 查询在守护线程里跑、结果经 `GLib.idle_add` 回主线程，期间按钮置灰；网络不通 /
  HTTP 非 200 / 返回体读不懂三档各自给一句可执行的文案，不再是一个 traceback。
- `rdpflow/update.py` 不依赖 GTK，版本比较、资产挑选、三档失败全部可单测
  （`tests/test_update.py`，25 条，架构与渠道互斥都在里面）；`tests/ui_smoke.py`
  增加诊断页更新面板的呈现验证。

### Changed

- **README 补「技术原理」一节**：一句话架构（存配置 / 算参数 / 托管子进程，协议栈全在子
  进程侧）、一次连接的调用路径、凭据的两处堵法（keyring 存、匿名管道传）、画布与
  `/scale-desktop` 的换算、配置的四版迁移与原子写、检查更新的版本比较与渠道打分、
  分发形态差异为何只收在 `runtime` 一层。模块表补上 `i18n` / `layout` / `update`。
- metainfo、deb 与 rpm 的长描述同步改写：从「列出功能」改成说明它不实现协议、凭据怎么
  交接、画布怎么算——同一段话在三处安装界面里一致。

## [0.3.3] - 2026-11-30

### Added

- **麦克风默认注入**：出厂 `microphone: true`，每条连接默认下发 `/microphone`，
  远程 Windows 的「设置 → 系统 → 声音 → 输入」里从此有「远程音频输入」这台设备。
  此前只下发了音频**输出**（`/audio-mode`），输入通道完全缺失，远程会议只能听、不能说。
  编辑器与详情页的「连接配置」新增「共享麦克风」开关（进入 `EXPERIENCE_DEFAULTS`，
  可「恢复全局默认」、可存为全局默认），关掉即不下发该参数。
- 下发用裸 `/microphone`，后端优先级交给 FreeRDP 自己试（Linux `pulse` → `oss` → `alsa`，
  Windows `winmm`）；写死 `sys:alsa` 会在纯 PipeWire / Flatpak 环境直接失败。
  本机没有任何录音设备时 FreeRDP 只记一行日志、不注册通道，会话照常建立。
- 「音频」下拉改名为「音频输出」，与新增的输入开关区分（远程声音往哪播 vs 本机麦克风共享）。

## [0.3.2] - 2026-11-28

### Changed

- **「动态分辨率」与「智能缩放」合并成一个三态「窗口适配」下拉**（客户端缩放 / 服务端改分辨率 /
  关闭）。FreeRDP 只接受三种组合，用两个布尔开关存一件三选一的事，就得为「同时开启」这个
  不可能的状态维护联动关闭、提示行、toast 和「未下发」日志四处代码。合并后互斥关系由结构保证：
  模型里只有一个 `window_fit` 字段，下发时最多带一个开关。
- 消掉的代码：`models.conflicting_switch` / `toggle_switch` / `effective_scaling` /
  `overridden_switches` 与 `EXCLUSIVE_SWITCHES`；`dialogs.ExperienceRows` 的联动回写与
  `_update_hint`；详情页的「已联动关闭」toast 与「未下发」日志。出厂默认仍是客户端缩放，
  行为与前一个版本一致。
- `ExperienceRows.set_option` 不再有联动返回值，`Connection.set_experience_option` 同理。
- 配置升到 `version: 4`：`version: 2`/`3` 的两个缩放开关按
  `(dynamic_resolution, smart_sizing)` 折算成 `window_fit`（`(true, false)` → `server`，
  其余开着的组合 → `client`，两项都关 → `off`），迁移后老字段从配置文件里删除。

## [0.3.1] - 2026-11-27

### Fixed

- **窗口放大后画面只占左上角、其余是纯黑**。根因是出厂默认下发 `+dynamic-resolution`，
  而动态分辨率要服务端接受 DisplayControl 的重设尺寸请求才兑现：gnome-remote-desktop
  把 RDP 分辨率绑在物理显示器上，实测请求 `/size:1392x784` 时它回的仍是
  `ResetGraphics 1920x1080`，客户端于是把 1392×784 的画面按 1:1 贴在左上角，
  余下区域（用户截图里 1992×1133 的客户区）从未被绘制，表现为黑边。
  出厂默认改为只开**智能缩放**（纯客户端侧缩放，不依赖服务端），并让
  `freerdp.build_arguments` 与 `models.effective_scaling` 都以智能缩放优先；
  需要在服务端真正跟随窗口改分辨率的场景（如远程 Windows）仍可手动打开动态分辨率。
- 配置迁移升到 `version: 3`：`version: 2` 里两个缩放开关**都为 true** 的连接
  （即没动过开关、吃默认值的那批）改成只开智能缩放；主动只开其一的配置保持原样。
- 两个缩放开关的 tooltip 说明改成真实差异（「不挑服务端」vs「服务端不支持时留黑边」），
  不再宣称「同时开启时以动态分辨率生效」。

## [0.3.0] - 2026-11-27

### Added

- **英文界面**：界面文案改走 gettext，源码中文原文即 msgid，英文译文在 `po/en.po` 并编译成
  `rdpflow/locale/en/LC_MESSAGES/rdpflow.mo` 随包分发。语言默认跟着系统 locale，
  也可用新增的 `RDPFLOW_LANG=en` 单独指定（`LANGUAGE` 管不到 GTK 自身的按钮文字，
  所以另设这一个变量）。认不出的 locale 与缺 .mo 的环境都回退到中文原文，界面照常可用。
- `rdpflow/i18n.py`：语言解析与 `_()` 的唯一出处；`runtime.locale_dir()` 回答译文目录在哪，
  `RDPFLOW_LOCALE_DIR` 可覆盖。
- `scripts/build-locales.py`：纯 Python 抽词 + 编译 `.mo`（Windows 包与 CI 解释器上都没有
  gettext 工具链），`--check` 供 CI 校验。
- `tests/test_i18n.py`：把三条门禁钉成回归项 —— 源码不许有未包 `_()` 的中文字面量、
  `po/en.po` 必须覆盖每条 `_()`、提交的 `.mo` 必须与 `.po` 一致。
- `--self-check` 增加 `locales` 一项，报告界面语言、译文目录与已编译语言，用来证明
  每种分发形态里译文真的装进去了。
- **新增分布形态**：Flatpak bundle、AppImage、便携包（可重定位 tar.gz）、Windows 安装包
  （Inno Setup + 免安装 zip），以及 ARM 架构上的全部产物。
- **AppImage**：单文件、自带 Python 3.12 + GTK 4 + libadwaita + FreeRDP 及整条库闭包，
  不需要 root、不需要 Flatpak 运行时，也不要求宿主装任何 GTK 组件。用 `ubuntu:24.04`
  容器装配把兼容性下限钉在 glibc 2.38；构建完先跑 `AppRun --self-check` 与一次 SVG
  图标渲染，两项都过才出包。
- `rdpflow --self-check`：逐项检查 GTK typelib、随包资源、配置目录可写性、系统钥匙串
  与 FreeRDP，输出 JSON 并以退出码表示结果，无显示器也能跑。每个打包形态产完都拿它
  当验收判据。
- `rdpflow --version` / `--help`：不需要拉起 GTK 就回答。
- `rdpflow/runtime.py`：平台适配层，收拢「资源在哪、配置写哪、FreeRDP 叫什么、
  参数走哪条通道」这四个随分发形态变化的事实。
- AppStream 元数据 `io.github.rdpflow.RDPFlow.metainfo.xml`，RPM/deb/Flatpak 都装它。

### Changed

- Windows 上没有 POSIX 匿名管道：连接参数改走 `%LOCALAPPDATA%\rdpflow\run` 下的
  0600 短命文件 + `/args-from:file:`，进程退出即删；Linux 仍走 `fd:`，密码不落盘。
- 配置目录从硬编码 `~/.config` 改为问 `runtime`：Windows 用 `%APPDATA%`，并新增
  `RDPFLOW_CONFIG_HOME` 覆盖。
- 随包资源路径改用 `runtime.bundle_dir()`，PyInstaller 冻结后从 `sys._MEIPASS` 取。
- FreeRDP 可执行名按平台排序：Windows 优先 `wfreerdp`，Linux 优先 `xfreerdp3`。
- `arch` 命名统一成 `x86_64` / `arm64`（原便携包用 `amd64`）。
- 编辑连接里的开关由「保存到系统钥匙串」改为**「记住密码」**，并且不写副标题——这本来就是
  人人都会的开关，解释只是噪音。快速连接的「保存为常用连接」同样去掉副标题。
  密码实际存进桌面密码库、配置文件与命令行都没有明文，这条保证只写在 README 里。
- 只有密码库缺失时才多写一行原因「这台机器没有可用的密码库，密码只能每次手动输入。」，
  同时编辑器里的「记住密码」置灰（开关已失效，不能让人打开后才在保存时被 toast 打回）；
  诊断信息由「系统钥匙串：可用/不可用」改为带原因的「密码库」一行。
- 密码输入框提示语改为「留空表示不改动已记住的密码」/「可以先留空，连接时再输入」，
  说清留空的后果，而不是复述"已保存"这个状态。
- 错误提示统一口径：「密码未保存」改为「密码没记住」，并带上具体原因
  （`密码库写入失败：…` / `密码库拒绝了这次写入，密码没有保存` / 没有密码库时的说明）。
- 删除连接的确认文案按是否记住密码区分，记住密码时明确提示密码会从「密码和密钥」里一起删掉。
- 首页去掉那排功能说明卡（画面体验 / 安全凭据 / 稳定排障）：它们是宣传文案，占掉首屏
  一整行却不产生任何操作，首页只留快速直连和常用连接。
- 详情页去掉那五张摘要卡片（登录账户 / 显示方式 / 画面预设 / 远程画布 / RD 网关）：
  这些值在同一页下面就能直接改，重复一份只读副本既占半屏又容易和真实配置对不上。
  账户与网关并入标题下的副标题行，网关未启用时不占位。
- 「连接体验」改名为「连接配置」，详情页与编辑器同步；文案与注释一并改口径。
- 去掉「连接配置」里每行的「默认：…」副标题与组标题那句「每项的副标题就是它的默认值」：
  开关的当前值就在开关上、下拉的当前项就在下拉里，默认值由「恢复全局默认」负责，
  每行再复述一遍只是把同一件事说两遍。确实需要说明的两条（动态分辨率/智能缩放互斥、
  重连最多 5 次）改挂 tooltip，鼠标停上去才出现，不占版面。

### Fixed

- Flatpak 启动器改用 `python3 -c` + 显式 `sys.path.insert(0, "/app/lib")`：原
  `python3 -m rdpflow` 会把当前工作目录排在最前，从源码检出目录启动时 import 到的
  是检出里的那份，而不是装进 `/app` 的。
- Flatpak 清单给 FreeRDP 传 `-DCMAKE_INSTALL_LIBDIR=lib`：这套工具链默认选 `lib64`，
  而 Flatpak 只把 `/app/lib` 加进库搜索路径，装 `lib64` 会运行期找不到 so。
- 任务栏与 dock 不再显示兜底的空图标。根因是桌面身份三处不一致：应用的
  `application_id` 是 `io.github.rdpflow.RDPFlow`，而 rpm/deb/便携包装的是
  `rdpflow.desktop` + `Icon=rdpflow` + `StartupWMClass=rdpflow`。Wayland 下 GNOME Shell
  按 `xdg_toplevel` 的 app_id 找 `<app_id>.desktop` 再读 `Icon=`，名字对不上就只能画
  `image-missing`。现在桌面文件名、`Icon=`、图标文件名统一取 `application_id`，
  `StartupWMClass` 取 `prgname`（`ui.py` 启动时固定成 `rdpflow`），并加回归测试
  `tests/test_desktop_identity.py` 钉住这三处。

## [0.2.0] - 2026-11-27

### Changed

- 「连接体验」七项（画面预设、窗口分辨率、显示方式、动态分辨率、智能缩放、共享剪贴板、
  断线自动重连）统一由 `models.EXPERIENCE_DEFAULTS` 定义默认值：新建连接、快速连接、
  首页直连都直接套用，不再各自写死。
- 默认画面改为按本机屏幕自适应：`窗口分辨率` 出厂值由固定 `1920x1080` 改为 `auto`，
  启动时按主显示器尺寸（扣掉窗口边框，全屏则不扣）算出远程画布，HiDPI 屏 × 缩放因子
  换回物理像素。1366×768 得 1342×672，2560×1440 得 2536×1344，不再拿 1080p 硬顶大屏。
- 新增「远程桌面缩放」（`/scale-desktop`）默认项：`auto` 时按本机缩放因子折算
  （本机 100% 不下发，HiDPI 200% 下发 200），修掉「画布给对了但远程字只有一半大」。
- 主窗口与三个对话框尺寸改为按屏幕夹取（92% 上限 + 最小尺寸兜底），不再硬编码
  1180×780 / 680×760 这类在大屏上偏小、在 768 高屏幕上出界的固定值。
- 配置文档升级到 v2：老配置里等于旧出厂默认的 `1920x1080`（连接与 `experience_defaults`
  两处）自动改写为 `auto`，迁移后立即回写，启动时用 toast 告知。
- 详情页与连接编辑器共用 `ExperienceRows`，每行副标题直接显示该项当前默认值，并新增
  「恢复默认」（把这一组还原成全局默认）与编辑器里的「保存为新的全局默认」。
- 全局默认保存在 `connections.json` 的 `experience_defaults` 字段里，随连接列表一起原子写入。
- 动态分辨率与智能缩放确认为 FreeRDP 互斥项（同时下发会报
  `Smart sizing and dynamic resolution are mutually exclusive options` 并拒绝启动）：
  界面开启其一时自动关闭另一项并提示，下发参数始终只带一个，会话日志写明让位原因。
- CI 全量搬到 GitHub Actions，本机不再承担任何构建与发布：
  - 静态检查（byte-compile、`rpmspec -P`、`desktop-file-validate`、版本号三处一致）；
  - 单测矩阵 Python 3.10–3.13，且刻意跑在**没有 PyGObject** 的解释器上；
  - GTK 冒烟测试在 Xvfb 里跑完整界面流程并回传四张截图；
  - wheel/sdist 构建后装进干净 venv 验证包内资源齐全；
  - deb 与 rpm 各自在 `ubuntu:24.04` / `fedora:latest` 容器里真实安装、导入、
    卸载各走一遍。
- 新增 `scripts/check_version.py`：包版本、`rdpflow.spec` 的 `Version`、CHANGELOG 小节
  必须说同一个数；发布工作流也用它比对 tag，避免"改了版本号忘了改 spec"中途失败。

### Added

- `rdpflow/layout.py`：屏幕尺寸与窗口/对话框尺寸的唯一来源（`primary_screen`、
  `window_default_size`、`window_min_size`、`dialog_width/height`）。

### Fixed

- `rdpflow.layout` 不再在 import 期强制 `gi.require_version("Gdk", "4.0")`：没有 PyGObject
  的环境（CI 单测矩阵、纯打包机）拿到 `(None, 1)` 退回保守尺寸，模块可被正常导入与测试。

## [0.1.0] - 2026-11-26

### Added

- GTK 4 + libadwaita 主界面：连接列表、连接卡片、搜索、最近连接排序。
- 连接编辑器：主机/端口解析（含 `rdp://` 与 IPv6）、域、用户名、分辨率、显示模式、
  画质档位、动态分辨率、smart sizing、剪贴板、音频模式、共享目录、RD Gateway、证书策略。
- 密码存储走系统钥匙串（libsecret），配置文件只保存非敏感字段。
- FreeRDP 参数构建与会话管理：`/args-from:fd:` 传参、输出流式采集、优雅终止并超时升级为 `SIGKILL`。
- 会话诊断面板：实时日志、复制、主动断开。
- 连接配置原子写入、0600 权限、损坏文件自动备份。
- RPM 打包（`build-rpm.sh` + `rdpflow.spec`）。
- 单元测试与 GTK 冒烟测试。

[Unreleased]: https://github.com/yib0601/rdpflow/compare/v0.3.8...HEAD
[0.3.8]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.8
[0.3.7]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.7
[0.3.6]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.6
[0.3.5]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.5
[0.3.4]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.4
[0.3.3]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.3
[0.3.2]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.2
[0.3.1]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.1
[0.3.0]: https://github.com/yib0601/rdpflow/releases/tag/v0.3.0
[0.2.0]: https://github.com/yib0601/rdpflow/releases/tag/v0.2.0
[0.1.0]: https://github.com/yib0601/rdpflow/releases/tag/v0.1.0
