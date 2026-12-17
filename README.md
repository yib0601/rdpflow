# RDPFlow

原生 RDP 连接管理器：GTK 4 + libadwaita 做界面，RDP 协议本身交给 FreeRDP。它要解决的具体
问题是 `xfreerdp3` 那串一次几十个开关、记不住也存不下的命令行——把这些开关收进一条能保存、
能搜索、能复用的连接条目；NLA、TLS、证书校验、图形管线、音频、剪贴板与重定向仍然全部由
FreeRDP 负责，本项目不重新实现协议。

发布 RPM / deb / Flatpak / AppImage / 便携包 / Windows 安装包，覆盖 x86_64 与 arm64。

[![CI](https://github.com/yib0601/rdpflow/actions/workflows/ci.yml/badge.svg)](https://github.com/yib0601/rdpflow/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/yib0601/rdpflow)](https://github.com/yib0601/rdpflow/releases)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)

## 技术原理

### 一句话架构：三个职责，一条进程边界

RDPFlow 既不实现 RDP，也不链接 FreeRDP 的库。它只做三件事——**存配置**、**算参数**、
**托管一个 FreeRDP 子进程**——协议栈整个在子进程里。进程边界同时是责任边界：界面侧不需要
任何协议内部状态，FreeRDP 退出时这边只拿到一个退出码和若干行日志，失败处理就只剩「把日志
给用户看」这一种；反过来，RDPFlow 不认识的会话状态也不会被它改坏。

一次连接的完整路径（标出的都是源码里真实存在的函数）：

```
ui.connect_profile
  ├─ keyring.get(id)                      「记住密码」时从桌面密码库取
  └─ ui.start_session
       ├─ layout.primary_screen()         主显示器逻辑尺寸 + 缩放因子
       ├─ freerdp.build_arguments(...)    配置 → argv（画布、缩放、重定向、网关、画质）
       ├─ runtime.handoff_mode()          选参数交接通道：POSIX 用 fd，Windows 用文件
       └─ Popen(xfreerdp3, /args-from:fd:N | /args-from:file:PATH)
            ├─ stdout 与 stderr 合流 → 守护线程逐行读 → GLib.idle_add → 日志面板（密码脱敏）
            └─ 退出码 → ui.session_finished：0 或已知的正常断开码算正常，其余判失败
```

启动子进程之前先跑 `Connection.validate()`：主机、端口、网关端口、共享名不合法就在本进程
里抛 `FreeRDPError`，不启动子进程、也不留一个空转的会话状态。

### 凭据：密码不进 argv，也不进配置文件

两处都得堵，只堵一处等于没堵。

**存**：`keyring.PasswordKeyring` 走 libsecret 的 Secret Service（D-Bus 上的标准密码库
接口，GNOME 会话里就是「密码和密钥」），条目用 schema `io.github.rdpflow.Connection`
加 `connection_id` / `kind` 两个属性索引。配置文件里只留一个 `remember_password: true`——
`Connection.to_dict()` 在序列化前显式 `pop("password")`，所以密码连键都不会出现在
`connections.json` 里。机器上没有密码库时 `available` 为假，界面把「记住密码」开关置灰，
降级成每次手动输入。

**传**：POSIX 上 `os.pipe()` 建匿名管道，子进程只拿读端（`pass_fds=(read_fd,)` 配合
`close_fds=True`），父进程把完整参数表按行写进写端，命令行上只有 `/args-from:fd:N`。
`/p:` 那一行只存在于管道里，`ps` 与 `/proc/<pid>/cmdline` 都看不到。
Windows 上没有这条路：`CreateProcess` 会重排句柄编号，`/args-from:fd:<n>` 拿到的会是别的
句柄，所以退化成 `%LOCALAPPDATA%\rdpflow\run\args-*.txt`——落在该目录而不是 `%TEMP%`
共享根目录，靠目录继承的 ACL 把可读面收窄到当前用户，FreeRDP 解析完由看门狗线程在进程
退出时删除。

**显示**：子进程的 stdout 与 stderr 合流后逐行进日志面板，进面板之前统一过
`sanitize_output()`，把本次密码替换成 `***`——子进程把参数打进错误行也不会泄漏。
缓冲区超过 20 万字符时从头部裁掉。

### 画布与缩放：从显示器尺寸算到 `/size` 与 `/scale-desktop`

`/size:WxH` 不是常量。`resolution = auto`（出厂默认）时走 `models.canvas_for_screen()`：
主显示器逻辑尺寸 × 缩放因子（HiDPI 下换回物理像素，否则远程画面会被放大成糊的）→ 减掉
窗口装饰 24×96 → 夹到下限 1024×640 → 向下取偶数。拿不到屏幕时用 1600×900 兜底，
永远给出一个具体值，`build_arguments()` 里不留猜测分支。

远程 Windows 的字号由 `/scale-desktop` 决定，那是它自己的 DPI。`auto` 时把本机缩放因子
×100 下发（本机 200% → 远程 200%），两边观感才对得上；显式给百分比则原样下发。

窗口适配是一个三态字段而不是两个开关，原因在 FreeRDP 侧：它把「客户端缩放」和「服务端改
分辨率」当互斥项，同时下发会直接拒绝启动并报
`Smart sizing and dynamic resolution are mutually exclusive options`。用两个布尔存一件
三选一的事，就得为「同时开启」这个不可能状态在编辑器联动、提示行、toast 和「未下发」日志
四处各写一遍规则；一个字段让这种状态在结构上就不存在。

| 取值 | 下发参数 | 效果 |
|---|---|---|
| `client`（默认） | `/smart-sizing:on` | 画面等比缩放到窗口。纯客户端侧，任何服务端都兑现；放大是位图放大，略软 |
| `server` | `+dynamic-resolution` | 请求服务端跟随窗口改分辨率，画面原生清晰。要服务端接受 DisplayControl 的重设尺寸请求才兑现 |
| `off` | 都不下发 | 画面 1:1，窗口变化时裁剪或留边 |

出厂默认 `client`。`server` 在把分辨率绑在物理显示器上的实现（如 gnome-remote-desktop）上
兑现不了——实测请求 `/size:1392x784`，服务端回的仍是 `ResetGraphics 1920x1080`，于是窗口
一放大，画面就缩在左上角、其余部分是没画过的纯黑。需要服务端真正跟随窗口改分辨率的场景
（如远程 Windows）才切到 `server`。

### 配置：一份 JSON、四版迁移、原子写入

`~/.config/rdpflow/connections.json`（Windows 是 `%APPDATA%\rdpflow\`）只有三个顶层键：
`version`、`experience_defaults`、`connections`。

- **原子写**：同目录 `mkstemp` 建临时文件 → `json.dump` → `fsync` → `chmod 0600` →
  `os.replace` 覆盖。断电、并发启动、写到一半被 kill 都不会留下半截文件；0600 是因为
  文件里有主机名、账号和共享目录路径。
- **读坏了不覆盖**：JSON 解析失败或结构不对，原文件先改名成
  `connections.json.corrupt-<时间戳>` 再报错，用户的连接列表至少还在磁盘上。
- **默认值单一来源**：`models.EXPERIENCE_DEFAULTS` 八项，新建连接、编辑器「恢复默认」、
  详情页「存为全局默认」全从这里取，不在别处写死。

老配置由 `store.migrate_document()` 按 v1→v2→v3→v4 逐级折算，迁移过的文档立刻回写
（下次启动不必再判断，用户也不会停在「看着没改、其实每次都在升级」的状态里），随后用一条
toast 说明：

- `version: 1` 里等于旧出厂默认的 `1920x1080` 会改写为 `auto`；手选过的其他分辨率
  （如 `2560x1440`）保持原样。
- `version: 2`/`version: 3` 的两个缩放开关按 `(dynamic_resolution, smart_sizing)` 折算成
  `window_fit`：`(true, false)` → `server`，其余开着的组合 → `client`（客户端缩放一直优先），
  两项都关 → `off`。

### 检查更新：一条 GET，按分发形态挑包

`update.fetch_latest()` 只发一个带 6 秒超时的 GET，用标准库 `urllib` 而不是 requests
（Windows 的 PyInstaller 包里没有 requests，为一个请求多带一个纯 Python 依赖不值当）。
GitHub API 在没有 `User-Agent` 时直接回 403，所以请求头固定带项目名。

- **地址随渠道变**：`/releases/latest` 取最新正式版；源码运行时改用
  `/releases?per_page=5` 自己挑版本号最大的那条（可能全是预发布）。
- **版本比较不靠字符串**：`parse_version()` 抽出第一段连续数字成元组，长度不同补 0，
  于是 `0.10.0 > 0.9.9`、`0.4` 与 `0.4.0` 算同一版；读不出数字的 tag 一律判「不是新版本」，
  不拿一个看不懂的标签弹窗打扰用户。
- **先剔异架构，再按渠道 token 打分**，渠道判据全部取自运行时既有事实：`APPIMAGE` 环境
  变量、`/.flatpak-info` 标记文件、冻结 + `os.name == "nt"`、`/etc/redhat-release`。资产名里
  写着 `aarch64` / `arm64` 或 `x86_64` / `amd64` 的按架构互斥，`noarch` / `_all` / `py3-none-any`
  这类通用包两种架构都匹配。渠道之间也互相排除：Linux 便携版只认 `-linux-<arch>.tar.gz`
  （不认 Windows 的 `-portable.zip`），源码运行只认 wheel。校验和与签名文件不参与推荐。
- **出网先解析代理**：`netproxy.py` 一处决定要不要走代理、走哪个代理，检查更新与下载
  都按它的结论发请求。优先级是 `RDPFLOW_PROXY` → `~/.config/rdpflow/network.json` 的
  `proxy` → `http_proxy`/`https_proxy`/`all_proxy` → GNOME 系统代理（`manual` 档，带上
  `ignore-hosts` 直连名单）→ 直连。`urllib` 只认环境变量、不读桌面会话的系统代理，而从
  图标启动的应用拿不到 shell 里那两个变量，于是「系统里开着代理、应用却直连 GitHub」——
  release 资产落在 `release-assets.githubusercontent.com`，国内直连常常几十秒不动，
  `DOWNLOAD_TIMEOUT = 30` 到点就报 `The read operation timed out`。直连时也显式挂一个空
  `ProxyHandler`，保证「解析出来的结论」和「实际怎么出网」是同一件事。
- **线程模型**：查询在守护线程里跑，结果经 `GLib.idle_add` 回主线程，期间按钮置灰；
  网络不通、HTTP 非 200、返回体读不懂三档各给一句可执行文案。
- **立即更新**：`selfupdate.py` 承接下载 → 安装 → 重启的整条链路，也走守护线程 +
  `GLib.idle_add` 回进度。下载流式落盘并核对 `Content-Length`；安装方案由运行时渠道
  决定：AppImage 原子替换自身（先复制到同目录暂存再 `os.replace`，规避跨分区 `EXDEV`）、
  便携包解压后只覆盖 `lib/rdpflow`、deb/rpm/flatpak/wheel 调各自包管理器或 `pip`、
  Windows 安装包交给 Inno Setup 静默安装并自行拉起应用。重启用 `start_new_session`
  让新进程脱离当前进程组；下载器、执行器、启动器都可注入，整条链路无网络无 root 可单测。

### 分发形态：差异只收在一层里

`runtime.py` 是最底层的叶子模块（只依赖标准库），把「跑在哪、资源在哪、FreeRDP 叫什么、
参数走哪条通道」收成四个函数：`bundle_dir()`（PyInstaller 冻结后问 `sys._MEIPASS`）、
`config_dir()`、`freerdp_candidates()`、`handoff_mode()`。上层模块不再各自
`if sys.platform` 一遍，这也是 `models` 与 `runtime` 能在无 GUI 环境里被单测的原因。

AppImage 与 Flatpak 这两处的代价写进了构建脚本，而不是留给用户猜：

- **AppImage**：自带 Python 3.12、GTK 4.14、libadwaita 1.5、FreeRDP 3.32 与整条库闭包
  （约 48 MB），宿主不必装 GTK、也不必装 Flatpak 运行时。代价是宿主 glibc ≥ 2.38——
  这个下限由构建镜像 `ubuntu:24.04` 决定，在 glibc 更新的宿主上直接打出来的包会在老发行版
  上 `GLIBC_2.43 not found` 启动即死。
- **Flatpak**：清单自己编译 FreeRDP（`org.gnome.Platform` 运行时里没有它），只编 X11 客户端
  那一个可执行文件。`--socket=wayland` 与 `--socket=x11` 必须同时给：只给 `fallback-x11`
  时 Wayland 会话下 `$DISPLAY` 被抹成空，`xfreerdp3` 一起来就 `failed to open display`。
  Wayland 给 GTK 用，X11 给 FreeRDP 用。

验收判据是 `--self-check`：解释器、GTK typelib、随包资源、配置目录可写、FreeRDP 可达，
逐项检查并输出 JSON，无显示器也能跑，所以每个包在 CI 里装进目标环境后都拿它当安装检查。
AppImage 另走 `scripts/verify-appimage.sh` 在裸容器里验——开发机上自检会静默用宿主的库，
整套 GTK 都没进包时本机自检依然通过（实测过）。

## 功能

| 能力 | 说明 |
|---|---|
| 连接管理 | 保存 / 编辑 / 搜索连接，记录最近连接时间，支持 `rdp://` 与 IPv6 写法 |
| 凭据安全 | 打开「记住密码」后，密码交给桌面的密码库（libsecret / GNOME Keyring，即「密码和密钥」）保管；配置文件与进程命令行里**都没有明文密码**。机器没有密码库时开关自动置灰，改为每次手动输入 |
| 显示预设 | 分辨率、窗口 / 全屏 / 多显示器、窗口适配（客户端缩放 / 服务端改分辨率 / 关闭） |
| 自适应画布 | 默认 `窗口分辨率 = 自动`：按主显示器尺寸（HiDPI 再乘缩放因子）算远程画布，扣掉窗口边框；`远程桌面缩放 = 自动` 时按本机缩放因子下发 `/scale-desktop`，远程字号与本地观感一致 |
| 默认值 | 「连接配置」八项由 `models.EXPERIENCE_DEFAULTS` 统一定义，新建连接直接套用；详情页与编辑器都能一键恢复默认，编辑器还能把当前配置存为新的全局默认 |
| 画质档位 | `balanced` / `performance` / `quality` / `compatibility`（兼容模式回退 `-gfx` + GDI） |
| 重定向 | 剪贴板、音频输出模式（`/audio-mode`）、麦克风输入（`/microphone`，默认开启；可在连接配置里选本机输入设备，下发 `/microphone:sys:pulse,dev:<输入源>`）、本地共享目录（`/drive`） |
| RD Gateway | 网关地址、端口、网关凭据，`type:auto` |
| 证书策略 | `tofu` / `deny` / `ignore`，对应 FreeRDP `/cert:` |
| 会话诊断 | 实时 FreeRDP 日志面板、一键复制、主动断开 |
| 检查更新 | 菜单「检查更新」或诊断页的「软件更新」卡片，查 GitHub 最新 Release 并与当前版本比较；有新版本时弹窗只给结论（当前版本、建议下载、至多三条更新要点）。点「立即更新」后按本次分发形态（AppImage / Flatpak / deb / rpm / 便携包 / Windows 安装包）自动下载并安装对应安装包，完成后自动重启应用。下载 / 安装全程在后台线程里跑，进度回写诊断页，失败只给一句原因，绝不阻塞窗口 |
| 自动重连 | 可选，最多 5 次重试 |
| 界面语言 | 简体中文与英文，界面文案走 gettext；语言跟着系统 locale，`RDPFLOW_LANG=en` 可单独指定 |

## 安装

每个版本都发布同一组产物，覆盖 7 种分发形态与两个架构：

| 形态 | 文件 | 架构 |
|---|---|---|
| RPM | `rdpflow-<ver>-1.el9.x86_64.rpm` | x86_64（主程序 + 定制 FreeRDP 客户端） |
| APT / deb | `rdpflow_<ver>-1_amd64.deb` | amd64（同上） |
| Flatpak | `io.github.rdpflow.RDPFlow-<ver>-<arch>.flatpak` | x86_64 / aarch64 |
| AppImage | `io.github.rdpflow.RDPFlow-<ver>-<arch>.AppImage` | x86_64 / aarch64，自带 GTK4 与 FreeRDP |
| 便携包 | `rdpflow-<ver>-linux-<arch>.tar.gz` | x86_64 / arm64 |
| Windows | `rdpflow-<ver>-windows-<arch>.exe` + `-portable.zip` | x86_64 / arm64 |
| Python 包 | `rdpflow-<ver>-py3-none-any.whl` + sdist | any |

每个包在 CI 里都装进目标平台实跑过 `rdpflow --self-check`，不是"能构建出来"就算完。

### Fedora / RHEL 系（RPM）

```bash
sudo dnf install ./rdpflow-<version>-1.el9.x86_64.rpm
```

### Debian / Ubuntu（apt）

```bash
sudo apt install ./rdpflow_<version>-1_amd64.deb
```

### Flatpak

```bash
flatpak install --user ./io.github.rdpflow.RDPFlow-<version>-x86_64.flatpak
flatpak run io.github.rdpflow.RDPFlow
```

清单自己编译 FreeRDP（`org.gnome.Platform` 运行时里没有它），只编 X11 客户端
`xfreerdp3` 那一个可执行文件（约 2 MB 的单文件包）。

两个权限细节是有代价换来的，不要随手改：

- `--socket=wayland` 与 `--socket=x11` **同时给**，不能只给 `--socket=fallback-x11`。
  实测 `fallback-x11` 在 Wayland 会话下把 `$DISPLAY` 抹成空，`xfreerdp3` 一起来就报
  `[xf_setup_x11]: failed to open display`。Wayland 给 GTK 用，X11 给 FreeRDP 用。
- `--filesystem=home` 是 `/drive` 共享目录要的：`Gtk.FileDialog` 返回沙箱内的真实
  路径，纯 portal 路径（`/run/user/<uid>/doc/...`）不翻译的话会被
  `freerdp.py` 的 `is_dir()` 判成"目录不存在"。

### AppImage（单文件，自带全部运行时依赖）

```bash
chmod +x io.github.rdpflow.RDPFlow-<version>-x86_64.AppImage
./io.github.rdpflow.RDPFlow-<version>-x86_64.AppImage
./io.github.rdpflow.RDPFlow-<version>-x86_64.AppImage --self-check
```

不需要装 GTK4 / libadwaita / PyGObject / FreeRDP，也不需要 root，**也不需要
Flatpak 运行时**——包里带着自己的 Python 3.12、GTK 4.14、libadwaita 1.5、
FreeRDP 3.32 和它们整条库闭包（约 48 MB）。

两条使用前提：

- 宿主 glibc **≥ 2.38**（Ubuntu 24.04 / Debian 13 / Fedora 39 及更新）。glibc
  不能跟着包走，所以这个下限由构建镜像 `ubuntu:24.04` 决定，`build-appimage.sh`
  每次构建都会把实际需要的最低版本打印出来。
- 需要 FUSE 才能挂载运行。没有 FUSE 的环境（容器、WSL 默认配置）加
  `APPIMAGE_EXTRACT_AND_RUN=1` 前缀即可解包运行，行为一致，只是每次启动多几秒。

不想每次敲完整路径，就给当前用户建一个桌面项（AppImage 没有安装步骤，图标也要自己放）：

```bash
IMG=$PWD/io.github.rdpflow.RDPFlow-<version>-x86_64.AppImage
./"$(basename "$IMG")" --appimage-extract 'io.github.rdpflow.RDPFlow.png' >/dev/null
install -Dm0644 squashfs-root/io.github.rdpflow.RDPFlow.png \
    ~/.local/share/icons/hicolor/256x256/apps/rdpflow-appimage.png
rm -rf squashfs-root
cat > ~/.local/share/applications/rdpflow-appimage.desktop <<EOF
[Desktop Entry]
Type=Application
Name=RDPFlow
Exec=$IMG
Icon=rdpflow-appimage
Terminal=false
Categories=Network;RemoteAccess;
StartupWMClass=io.github.rdpflow.RDPFlow
EOF
update-desktop-database ~/.local/share/applications 2>/dev/null || true
```

### 便携包（解压即用，不需要 root）

```bash
tar xzf rdpflow-<version>-linux-x86_64.tar.gz
cd rdpflow-<version>-linux-x86_64
./self-check.sh          # 先确认这台机器齐不齐依赖
./bin/rdpflow
./install.sh             # 可选：注册进当前用户的应用菜单
```

启动器会自己解析符号链接定位根目录，整个目录可以被移动、软链到 `~/.local/bin`，
卸载就是删目录。

### Windows

下载 `rdpflow-<version>-windows-x86_64.exe` 直接安装（Inno Setup 打包，装完可选
`rdp://` 协议关联）；不想跑安装程序就用 `-portable.zip` 解压后运行 `RDPFlow.exe`。

Windows 版需要系统里有 `wfreerdp.exe`（FreeRDP 3 的 Win32 客户端）。用 MSYS2 装：

```powershell
winget install MSYS2.MSYS2
# 然后在 MSYS2 UCRT64 终端里：
pacman -S mingw-w64-ucrt-x86_64-freerdp
```

或用 `RDPFLOW_FREERDP` 指定它的完整路径。

### 从源码运行

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 freerdp3-x11   # Debian/Ubuntu
sudo dnf install python3-gobject gtk4 libadwaita freerdp                # Fedora

git clone https://github.com/yib0601/rdpflow.git
cd rdpflow
./run-rdpflow.sh
```

## 界面语言

界面文案走标准 gettext：源码里的中文原文就是 msgid，英文译文在 `po/en.po`，编译成
`rdpflow/locale/<lang>/LC_MESSAGES/rdpflow.mo` 随包分发。

| 场景 | 结果 |
|---|---|
| 系统 locale 为 `zh_*` | 简体中文（源语言，不查表，因此也无需 .mo） |
| 系统 locale 为 `en_*` | 英文 |
| `LANGUAGE=en_US:zh_CN` | 按列表顺序取第一个认得的 |
| `RDPFLOW_LANG=en` / `RDPFLOW_LANG=zh_CN` | 强制指定界面语言，压过上面全部变量 |
| 没有 .mo、locale 认不出 | 回退到中文原文，界面照常可用 |

`RDPFLOW_LANG` 存在的理由：`LANGUAGE` 只覆盖 gettext 自己的查表，管不到 GTK/libadwaita
的内建按钮文字。想要「系统是中文、界面全英文」时用它。

## 检查更新

机制见「技术原理 → 检查更新」。各运行形态判据与优先推荐的安装包：

| 运行形态 | 判据 | 优先推荐 |
|---|---|---|
| AppImage | 环境变量 `APPIMAGE` | `*.AppImage` |
| Flatpak | 存在 `/.flatpak-info` | `*flatpak*` |
| Windows 安装包 | 冻结 + `os.name == "nt"` | `rdpflow-<ver>-windows-<arch>.exe` |
| 便携包 | 冻结、非 Windows | `rdpflow-<ver>-linux-<arch>.tar.gz` |
| 系统包 | 装在 site-packages 里 | 按 `/etc/redhat-release` 选 rpm 或 deb |
| 源码运行 | 其余情况 | `*.whl`；版本取自 `/releases` 列表里最高的那条 |

上表每一行都再过一道架构过滤：`aarch64` 的进程不会被推荐 `x86_64` 的包，
一个匹配不上的异架构资产不如不给，让用户去发布页自己挑。

### 代理

检查更新与下载共用一个出网口，按下面的顺序取第一个能用的：

| 顺序 | 来源 | 写法 |
|---|---|---|
| 1 | 环境变量 `RDPFLOW_PROXY` | `http://127.0.0.1:7890`；`off` 表示本次强制直连 |
| 2 | `~/.config/rdpflow/network.json` | `{"proxy": "http://127.0.0.1:7890"}` |
| 3 | 环境变量 | `https_proxy` / `http_proxy` / `all_proxy` |
| 4 | GNOME 系统代理 | 设置 → 网络 → 网络代理，`manual` 档；`ignore-hosts` 里的主机照旧直连 |

都没有就直连。`network.json` 里写 `{"proxy": ""}` 是「就要直连」，此时不再看环境变量与
系统代理；文件不存在、JSON 坏了按「没表态」处理，继续往下找。SOCKS 地址（`socks5://…`）
会被跳过 —— `urllib` 没有 SOCKS 支持，与其发一个注定失败的请求，不如交给下一档。

诊断日志在每次更新开头记一行「更新网络：…」，写明用的是哪个代理、来自哪一档；
报错时先看这一行，再判断是不是网络本身的问题。

改文案的流程：

```bash
# 1. 在源码里直接写 _("原文")，中文即 msgid
# 2. 抽词并编译（同时检查 po 有没有漏翻）
python3 scripts/build-locales.py
# 3. 只校验、不写文件（CI 用）
python3 scripts/build-locales.py --check
```

`--check` 与 `tests/test_i18n.py` 一起把三条门禁钉住：源码里不许有未包 `_()` 的中文字面量、
`po/en.po` 必须覆盖每一条 `_()`、仓库里提交的 `.mo` 必须与 `.po` 一致。

新增语言：复制 `po/en.po` 为 `po/<lang>.po` 并翻译，然后在
`rdpflow/i18n.py` 的 `SUPPORTED_LANGUAGES` 与 `scripts/build-locales.py` 的
`LANGUAGES` 里加上该语言码，重跑 `build-locales.py`。

## 使用

```bash
rdpflow                     # 启动 GUI，连接列表在 ~/.config/rdpflow/connections.json
rdpflow rdp://host:3390     # 直接打开某条连接（预填到快速连接）
rdpflow --version           # 打印版本号
rdpflow --self-check        # 环境体检，输出 JSON，退出码非零 = 环境缺依赖
rdpflow --help
```

`--self-check` 逐项检查 GTK typelib、随包资源、配置目录可写性、系统钥匙串和
FreeRDP，无显示器也能跑——所以 CI 里每个包装完都用它当验收判据。钥匙串缺失
只算降级（只影响"记住密码"），不会让自检失败。

环境变量：

| 变量 | 作用 |
|---|---|
| `RDPFLOW_FREERDP` | 覆盖 FreeRDP 可执行文件（名字或绝对路径），仅在需要强制指定时使用 |
| `RDPFLOW_CONFIG_HOME` | 覆盖配置目录（默认 `~/.config/rdpflow`，Windows 是 `%APPDATA%\rdpflow`） |
| `XDG_CONFIG_HOME` | 同上，XDG 标准方式 |

### FreeRDP 的选取顺序

不必设环境变量。`find_freerdp()` 按以下优先级自动选择，**装了哪个包就用哪个特性**：

1. `RDPFLOW_FREERDP`（显式覆盖，只在你确实要绕开自动探测时用）
2. 随包安装到私有 prefix 的客户端，按 `runtime.FREERDP_PREFIXES` 里的顺序探测：
   - `/opt/freerdp-floatbar/bin/xfreerdp` ← rpm / deb 主包内置的定制客户端
   - `/opt/rdpflow/bin/xfreerdp` ← 预留
3. `PATH` 里的 `xfreerdp3` → `xfreerdp` → `wfreerdp`（系统包管理器装的）

rpm 与 deb 主包现在已经把定制 FreeRDP 客户端一起打进去，装一个包即可，
无需另装 `rdpflow-freerdp-floatbar`（旧的伴随包会被主包替换）。第 2 步只认
真实存在且可执行的文件，源码运行或其他分发形态仍可退回第 3 步。

Linux 上受支持的客户端是第 2 步的定制版：系统 `freerdp` 包不再被依赖，
二者并存时永远是定制版生效，装它没有意义。

需要强制绕开自动探测时：

```bash
RDPFLOW_FREERDP=/usr/local/bin/xfreerdp3 rdpflow
```

## 开发

```bash
python3 -m unittest discover -s tests -t . -v     # 单元测试（无需显示器）
python3 tests/ui_smoke.py                          # GTK 冒烟测试（需要显示会话）
python3 -m rdpflow --self-check                    # 本机环境体检

bash build-rpm.sh        # RPM（需要 rpmbuild）
bash build-deb.sh        # deb（需要 dpkg-deb）
bash build-portable.sh   # 便携包 tar.gz（无依赖）
bash build-flatpak.sh    # Flatpak bundle（需要 flatpak-builder + org.gnome.{Platform,Sdk}//51）
bash build-appimage.sh   # AppImage（用 docker/podman 在 ubuntu:24.04 里装配，无需本机装 GTK）
bash build-windows.sh    # Windows exe（只能在 Windows 的 MSYS2 shell 里跑）
```

`build-appimage.sh` 默认把整个装配过程放进 `ubuntu:24.04` 容器：AppImage 的
兼容性上限由构建机 glibc 决定，在 glibc 更新的宿主（如 Fedora 45 的 2.44）上直接
打出来的包会在老发行版上启动即死（`GLIBC_2.43 not found`）。镜像只影响**能跑多老
的系统**，不影响构建方式；本机调试可以用 `APPIMAGE_NATIVE=1` 跳过容器（产物只保证
本机可用）。打包完成后脚本自己先跑 `AppRun --self-check` 和一次 SVG 图标渲染，
两项都过才出包。

验收要用 `scripts/verify-appimage.sh`，不要在本机直接跑 `--self-check`：开发机上
装着 GTK / PyGObject / FreeRDP，自检会静默用宿主的库，包里少几个 `.so` 也照样绿
（实测过——整套 GTK 都没进包时，本机自检依然通过）。脚本会起一个裸容器，先断言
里面一个相关包都没有，再验 `--version`、`--self-check` 和 GUI 能不能活过 10 秒。

`build-windows.sh` 在非 Windows 上会直接拒绝：PyInstaller 不是交叉编译器，产物里的
`.pyd`/`.dll` 必须是目标平台原生的。Windows 方案是 MSYS2 UCRT64/CLANGARM64 里装
Python + PyGObject + GTK4 + libadwaita + FreeRDP，用 PyInstaller 打 one-dir，再用
Inno Setup 封成安装包。

模块划分（每个模块负责什么、不负责什么写在文件头 docstring 里）：

| 模块 | 职责 |
|---|---|
| `rdpflow/runtime.py` | 宿主平台适配：资源目录、配置目录、FreeRDP 可执行名、参数交接通道 |
| `rdpflow/i18n.py` | 语言探测与 gettext 绑定：locale 标签归一、`_()`、缺译文时回退中文 |
| `rdpflow/layout.py` | 屏幕尺寸这一件事：主显示器逻辑尺寸 + 缩放因子、窗口与对话框该开多大 |
| `rdpflow/__main__.py` | 命令行入口：`--version` / `--self-check` / `rdp://` URL → GUI |
| `rdpflow/models.py` | 领域模型：`Connection`、端点解析、画布与缩放计算、参数校验 |
| `rdpflow/store.py` | 配置文档层：版本迁移、原子写入 + 0600 权限 + 损坏文件自动备份 |
| `rdpflow/keyring.py` | libsecret 封装：把密码写进桌面密码库；密码库缺失时返回可读原因，由界面降级为「每次手动输入」 |
| `rdpflow/freerdp.py` | FreeRDP 参数构建、子进程启动与生命周期管理 |
| `rdpflow/update.py` | 检查更新：版本比较、按分发形态挑资产、三档网络失败；不依赖 GTK |
| `rdpflow/selfupdate.py` | 立即更新：流式下载校验、按渠道生成安装方案、执行安装、拉起新进程；不依赖 GTK，下载/执行/重启皆可注入 |
| `rdpflow/dialogs.py` | 连接编辑 / 密码 / 快速连接对话框 |
| `rdpflow/ui.py` | 主窗口与 libadwaita 装配、会话状态与日志面板 |

依赖方向：`ui` → `dialogs` → `models`；`ui` → `freerdp` / `store` / `keyring` / `update` / `selfupdate`
→ `models`。`runtime` 是最底层的叶子模块（只依赖标准库），`freerdp` / `store` / `ui` /
`__main__` 都向它要平台事实，彼此之间不互相问；`layout` 与 `i18n` 同样只向下依赖
`runtime`，因此 `dialogs` 不必反过来 import 窗口模块。`models`、`runtime`、`update`、
`layout` 都不依赖任何上层模块，可在无 GTK 环境里单独测试——CI 的单测矩阵就故意跑在
没装 PyGObject 的解释器上。

## CI 与发布

流水线全部跑在 GitHub Actions，本机只负责改代码、提交和打标签。

| 工作流 | 触发 | 内容 |
|---|---|---|
| `.github/workflows/ci.yml` | push / PR / 手动 | 静态检查（byte-compile、`rpmspec -P`、`desktop-file-validate`、`appstreamcli validate`、Flatpak 清单解析、版本号四处一致）、单测矩阵（Python 3.10–3.13，跑在无 PyGObject 的解释器上）、Xvfb 里的 GTK 冒烟测试、wheel/sdist 构建与干净 venv 安装、deb 与 rpm 在各自发行版容器里真实安装与卸载 |
| `.github/workflows/release.yml` | 推送 `v*` 标签或手动 | GitHub Release + RPM + deb + Flatpak（x86_64/aarch64）+ AppImage（x86_64/aarch64）+ 便携包（x86_64/arm64）+ Windows exe（x86_64/arm64）+ wheel + sdist + SHA256 |

发布流水线按架构分成四组作业：

| 作业 | runner | 产出 |
|---|---|---|
| `build-linux` | `ubuntu-24.04` / `ubuntu-24.04-arm` | rpm、deb（noarch/all，只产一次）、便携包、wheel |
| `build-flatpak` | `ubuntu-24.04` / `ubuntu-24.04-arm` | `.flatpak` bundle，装进本机再跑自检 |
| `build-appimage` | `ubuntu-24.04` / `ubuntu-24.04-arm` | `.AppImage`，先把 GTK/PyGObject/FreeRDP 全部卸干净再跑自检 |
| `build-windows` | `windows-latest` / `windows-11-arm` | `.exe` 安装包 + 免安装 zip |

每个作业产完都装/解包到目标环境跑 `--self-check`，失败即中止发布。`confirm` 作业最后
对着 GitHub Release 逐个核对期望文件名，缺一个就红。

本机常用命令（只做本地验证，不产出发布物）：

```bash
python3 -m unittest discover -s tests -t . -v          # 单元测试
python3 scripts/check_version.py                       # 版本号三处一致
xvfb-run -a -s "-screen 0 1920x1080x24" \
    env GSK_RENDERER=cairo python3 -m tests.ui_smoke    # 无头 GTK 冒烟
```

发布新版本（全部由 Actions 构建，本机不打任何包）：

```bash
# 1. 定版本号：默认只升补丁位（0.3.3 → 0.3.4）。
#    只有新增功能才动次版本位，0.x 阶段不动主版本位 —— 迭代节奏压小，
#    用户装完只需看最后一位变了。
VERSION=0.3.4

# 2. 四处版本号改齐：__version__、rdpflow.spec 的 Version + %changelog、
#    CHANGELOG.md 的 ## [x.y.z] 小节、metainfo.xml 的 <release>
$EDITOR rdpflow/__init__.py rdpflow.spec CHANGELOG.md \
        io.github.rdpflow.RDPFlow.metainfo.xml
python3 scripts/check_version.py --expect "v$VERSION"   # 四处必须说同一个数

# 3. 提交推送，CI 全绿后再打标签
git commit -am "Release $VERSION"
git push origin main
git tag -a "v$VERSION" -m "RDPFlow $VERSION"
git push origin "v$VERSION"                 # Release 工作流构建并上传全部产物
```

查看进度：`gh run list --workflow=release.yml`，产物齐了用
`gh release view "v$VERSION"` 确认。补丁版本不写长篇发行说明，Release note 只列
「修了什么」的三五行即可。

## 许可

[GPL-3.0-or-later](LICENSE)。RDPFlow 通过子进程调用 FreeRDP，本身不链接 FreeRDP 代码。
