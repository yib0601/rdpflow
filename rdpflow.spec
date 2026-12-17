# 这个宏只有 Fedora 系的 rpm macros 定义它。Debian 打包的 rpm 没有，构建时它原样
# 留在 files 列表里，被 "File must begin with /" 拒掉（CI 的 ubuntu runner 实测）。
# 缺的时候就地补成应用商店约定路径；已有定义时下面这行是空操作，Fedora 上仍用原值。
%{!?_metainfodir:%global _metainfodir %{_datadir}/metainfo}
# 内置的定制 xfreerdp 是预编译产物，不产 debuginfo/debugsource 子包：
# Fedora 的 find-debuginfo 会为它生成空的 debugsourcefiles.list 并让构建失败。
%global debug_package %{nil}

Name:           rdpflow
# 版本号可被 build-rpm.sh 的 --define "version <v>" 覆盖；未传时用这里的默认值。
# 写死会导致「源码已经 0.3.20、打出来的包还是 0.3.17」，装完行为与源码不符。
Version:        %{!?version:0.3.33}%{?version}
# 构建号由 build-rpm.sh 通过 --define build_release=<n> 传入（RELEASE 环境变量），
# 未传时回到 1。用自定义宏名而不是 rpm 内建的 release 宏：后者被 --define 时
# 直接报「宏中存在空内容」，构建中断。
# 注：spec 注释里的宏也会被展开，所以这里一律不写带花括号的宏引用。
Release:        %{!?build_release:1}%{?build_release}%{?dist}
Summary:        Native Linux RDP connection workspace

# 定制 FreeRDP 客户端的构建输出（bin/ 与 lib64/），由 build-freerdp-floatbar.sh
# 生成后通过 --define "freerdp_prefix <目录>" 传入；未传时沿用已安装的 /opt 前缀。
%{!?freerdp_prefix:%global freerdp_prefix /opt/freerdp-floatbar}
%global floatbar_version 3.33.1-16

License:        GPL-3.0-or-later
URL:            https://github.com/yib0601/rdpflow
Source0:        %{name}-%{version}.tar.gz
# 主包内置定制 xfreerdp 与它的三个库，因此按目标架构构建，不再是 noarch。

# 只有 desktop-file-utils 是构建期真的要用的（%install 里跑 desktop-file-validate）。
# appstreamcli 只在 %post 里尽力刷新缓存，缺了静默跳过，不该进 BuildRequires。
BuildRequires:  desktop-file-utils

Requires:       python3 >= 3.10
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       libsecret
# 定制客户端随主包安装，不再依赖单独的伴随包；旧伴随包由本包替换掉，
# 否则两个包会同时拥有 /opt/freerdp-floatbar 下的同一批文件。
Provides:       rdpflow-freerdp-floatbar = %{floatbar_version}
Obsoletes:      rdpflow-freerdp-floatbar <= %{floatbar_version}
Requires:       hicolor-icon-theme
# PyGObject 在 import Gtk 时要 cairo-1.0.typelib，gtk4 并不把它当硬依赖拉进来
# （实测 fedora:44 上装完 gtk4 + python3-gobject 仍报
#   ImportError: Typelib file for namespace 'cairo', version '1.0' not found）；
# 提供该 typelib 的包是 gobject-introspection。
Requires:       gobject-introspection
Recommends:     gnome-keyring

%description
RDPFlow is a native GTK 4 remote desktop workspace for Linux. It stores RDP
connections and hands each session to a FreeRDP child process, so the
protocol stack never runs inside the UI: passwords stay in the system keyring
and reach FreeRDP through a pipe rather than the command line, display
presets are derived from the real monitor, and every session gets a live log
with one-click disconnect.

%prep
%autosetup -n %{name}-%{version}

%build

%install
install -d %{buildroot}%{_libexecdir}/rdpflow/assets
install -m 0644 rdpflow/*.py %{buildroot}%{_libexecdir}/rdpflow/
install -m 0644 rdpflow/assets/style.css %{buildroot}%{_libexecdir}/rdpflow/assets/
install -m 0644 rdpflow/assets/rdpflow.svg %{buildroot}%{_libexecdir}/rdpflow/assets/
# 界面翻译：.mo 按 <lang>/LC_MESSAGES/ 铺进包内 locale/，i18n 从包目录找它，
# 所以不需要额外的编译期工具（spec 里也就不必 BuildRequires gettext）。
install -d %{buildroot}%{_libexecdir}/rdpflow/locale
cp -a rdpflow/locale/. %{buildroot}%{_libexecdir}/rdpflow/locale/

install -d %{buildroot}%{_bindir}
cat > rdpflow-launcher <<'EOF'
#!/usr/bin/python3
import sys

sys.path.insert(0, "%{_libexecdir}")

from rdpflow.__main__ import main

raise SystemExit(main())
EOF
install -m 0755 rdpflow-launcher %{buildroot}%{_bindir}/rdpflow

install -d %{buildroot}%{_datadir}/applications
sed -e 's|^Exec=.*|Exec=rdpflow|' \
    io.github.rdpflow.RDPFlow.desktop > %{buildroot}%{_datadir}/applications/io.github.rdpflow.RDPFlow.desktop
chmod 0644 %{buildroot}%{_datadir}/applications/io.github.rdpflow.RDPFlow.desktop
%{_bindir}/desktop-file-validate %{buildroot}%{_datadir}/applications/io.github.rdpflow.RDPFlow.desktop

# 桌面文件名与图标名都跟 application_id 取同一个字符串：GNOME Shell 在 Wayland 下按
# xdg_toplevel 的 app_id 找 <app_id>.desktop，再读其中的 Icon=。名字不一致时窗口照常
# 起来，但 dock / 任务栏只能画兜底的 image-missing 图标。
install -d %{buildroot}%{_datadir}/icons/hicolor/scalable/apps
install -m 0644 rdpflow/assets/rdpflow.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.rdpflow.RDPFlow.svg

install -d %{buildroot}%{_docdir}/%{name}
install -m 0644 README.md CHANGELOG.md %{buildroot}%{_docdir}/%{name}/

# AppStream 元数据：软件中心（GNOME Software / KDE Discover）靠它显示应用信息。
install -d %{buildroot}%{_metainfodir}
install -m 0644 io.github.rdpflow.RDPFlow.metainfo.xml \
    %{buildroot}%{_metainfodir}/io.github.rdpflow.RDPFlow.metainfo.xml

# 定制 FreeRDP 客户端与主程序同包安装：/opt/freerdp-floatbar 下的二进制和
# 三个共享库由 build-freerdp-floatbar.sh 预编译好，find_freerdp() 自动优先选它。
install -d %{buildroot}/opt/freerdp-floatbar/bin %{buildroot}/opt/freerdp-floatbar/lib64
install -m 0755 %{freerdp_prefix}/bin/xfreerdp \
    %{buildroot}/opt/freerdp-floatbar/bin/xfreerdp
for lib in libfreerdp3.so.3 libfreerdp3.so.3.33.1 \
           libfreerdp-client3.so.3 libfreerdp-client3.so.3.33.1 \
           libwinpr3.so.3 libwinpr3.so.3.33.1; do
    install -m 0755 "%{freerdp_prefix}/lib64/$lib" \
        "%{buildroot}/opt/freerdp-floatbar/lib64/$lib"
done

%check
python3 -m unittest discover -s tests -p 'test_*.py' -v
# 装箱前确认二进制确实带当前补丁的构建标记，防止旧二进制冒名顶替。
strings -a %{buildroot}/opt/freerdp-floatbar/bin/xfreerdp | grep -F 'rdpflow-floatbar-stamp:16' >/dev/null || {
    echo 'ERROR: 内置 xfreerdp 不含 rdpflow-floatbar-stamp:16，先重编定制客户端' >&2
    exit 1
}
# 自检只读环境、不开窗口，能在 %check 里跑：比装完才发现缺 typelib 便宜得多。
python3 -m rdpflow --version

%post
%{_bindir}/update-desktop-database %{_datadir}/applications >/dev/null 2>&1 || :
%{_bindir}/gtk4-update-icon-cache -f -t %{_datadir}/icons/hicolor >/dev/null 2>&1 || :
# appstreamcli 在部分版本里不在默认 PATH 前缀下，缺了就静默跳过而不是让安装失败。
if command -v appstreamcli >/dev/null 2>&1; then
    appstreamcli refresh-cache --force >/dev/null 2>&1 || :
fi

%postun
%{_bindir}/update-desktop-database %{_datadir}/applications >/dev/null 2>&1 || :
%{_bindir}/gtk4-update-icon-cache -f -t %{_datadir}/icons/hicolor >/dev/null 2>&1 || :
if command -v appstreamcli >/dev/null 2>&1; then
    appstreamcli refresh-cache --force >/dev/null 2>&1 || :
fi

%files
%license LICENSE
%doc %{_docdir}/%{name}/README.md
%doc %{_docdir}/%{name}/CHANGELOG.md
%{_bindir}/rdpflow
%{_libexecdir}/rdpflow/
%{_datadir}/applications/io.github.rdpflow.RDPFlow.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.rdpflow.RDPFlow.svg
%{_metainfodir}/io.github.rdpflow.RDPFlow.metainfo.xml
/opt/freerdp-floatbar/bin/xfreerdp
/opt/freerdp-floatbar/lib64/libfreerdp3.so.3
/opt/freerdp-floatbar/lib64/libfreerdp3.so.3.33.1
/opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3
/opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3.33.1
/opt/freerdp-floatbar/lib64/libwinpr3.so.3
/opt/freerdp-floatbar/lib64/libwinpr3.so.3.33.1

%changelog
* Thu Dec 17 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.33-1
- Add a per-connection microphone input device selector. "Auto" keeps the bare
  /microphone (system default input); a pinned device sends
  /microphone:sys:pulse,dev:<source> on Linux (PulseAudio / PipeWire). The stored
  device survives reopen even when it is currently unavailable, and names with
  delimiters or control characters are rejected.
- Make the fullscreen connection-bar reveal smooth: render the bar once at its
  visible position and only move/blit it while sliding, and replace the 180 ms
  ease-out cubic with a critically damped spring on a 16 ms cadence. Requires
  rdpflow-freerdp-floatbar >= 3.33.1-16 (rdpflow-floatbar-stamp:16).

* Tue Dec 15 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.32-1
- Fix dependency-resolution failure on Fedora/el9: the bundled xfreerdp was
  built on Ubuntu 24.04 with FUSE clipboard file copy and system ICU enabled,
  so libfreerdp-client3 required libfuse3.so.3 and libwinpr3 required
  libicuuc.so.74, neither present on the target systems. Build the bundled
  client with WITH_FUSE=OFF, WITH_UNICODE_BUILTIN=ON and WITH_TIMEZONE_ICU=OFF
  so both version-sensitive dependencies disappear.

* Tue Dec 15 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.31-1
- Bundle the patched custom FreeRDP client (xfreerdp plus libfreerdp3,
  libfreerdp-client3, libwinpr3) into the main RPM/DEB. Installing the main
  package now installs and enables the adaptive connection bar client without a
  separate rdpflow-freerdp-floatbar package; the old companion package is
  obsoleted/replaced to avoid file conflicts. Packages are now arch-specific.

* Mon Dec 15 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.30-1
- Frosted-glass pill connection bar with vector-drawn icons: buttons and glyphs are
  rendered with cairo instead of fixed bitmaps, staying crisp at high DPI.
- Fix a 2x DPI segfault and garbled connection-bar icons: the built-in 24x24 xbm
  icons were read past their mapped buffer when scaled up; icons are now scaled
  into a correctly sized heap buffer before being handed to Xlib.
- Fix "package not verified: no signature" on Fedora updates: rpm 6 rejects
  unsigned packages by default, so the updater now probes for a signature and
  only passes --nosignature when there is genuinely none to verify.
- Remove the promotional eyebrow/title/subtitle block from the start page.
  Requires rdpflow-freerdp-floatbar >= 3.33.1-15.
* Wed Dec 10 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.29-1
- Keep the reconnect notice attached to the session: FreeRDP used to open a bare
  420x90 root window at 0,0 while the client thread was blocked retrying, so any
  other window could cover it and the frozen session looked like a hard hang. The
  notice is now a centered child of the session window, scales with Xft.dpi, and
  shows "Connection lost", the attempt counter and a cancel hint.
- Make clicking it or pressing Esc actually cancel: the old close handler only
  aborted the attempt, and the retry loop neither checked the abort event nor kept
  it (freerdp_reconnect clears it). Cancelling now disables auto reconnect, which
  the wait loop checks every 10 ms, so the client exits immediately instead of
  waiting out the 15 s TCP timeout. Normal auto reconnect is unchanged.
  Requires rdpflow-freerdp-floatbar >= 3.33.1-13.
* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.28-1
- Make the connection bar usable on a real desktop: the bar was created while the session
  window was still at its pre-fullscreen size, so it cached that width and origin and
  never followed the window; core MotionNotify then translated the pointer with the stale
  origin and overwrote the correct XI2 value, so the top edge never matched. Origin and
  metrics are recomputed on fullscreen switches, on the session's ConfigureNotify and
  every 250 ms (which also samples the real pointer with XQueryPointer). Requires
  rdpflow-freerdp-floatbar >= 3.33.1-10.
- Stop remote repaints from punching through the bar: the session window's XRender
  picture used IncludeInferiors, so every scaled blit of the parent drew over the floatbar
  child. The window picture now uses ClipByChildren; the offscreen primary keeps
  IncludeInferiors. Requires rdpflow-freerdp-floatbar >= 3.33.1-12.
- Shrink the bar to 800x30 logical pixels (1600x60 at 2x), size the buttons as height-4
  and map the cropped XBM ink bounding box onto 70% of the button; slide in 180 ms at one
  frame per 16 ms and cache the trapezoid shape mask per size.
- Do not mistake a system install for an unpacked portable bundle: /usr/libexec/rdpflow
  has /usr as its parent, where the system /usr/bin/rdpflow already lives, so "parent has
  bin/rdpflow" classified rpm installs as portable and "Update now" would write a tarball
  into /usr/lib/rdpflow. A portable root now has to be <root>/lib with <root> outside the
  system prefixes, and _apply_portable refuses system paths outright.
* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.27-1
- Bring back a connection bar that hides: it now starts hidden, slides out when the
  pointer touches the top edge, slides away 420 ms after the pointer leaves, and has a
  pin that keeps it on screen. Requires rdpflow-freerdp-floatbar >= 3.33.1-8, where the
  window/value desync that made hover a no-op is fixed, the 1 px walk is replaced by a
  150 ms ease-out slide driven by the client loop, and the icons stop rendering as
  solid black squares.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.26-1
- Find the update channel of a system-package install: RPM puts the package in
  /usr/libexec/rdpflow and deb in /usr/lib/rdpflow, neither of which is site-packages,
  so the old check took them for a source tree and offered a wheel -- while a minimal
  python3 on Debian/openSUSE has no pip at all, so "Update now" died on `No module named
  pip`. The package family now comes from /etc/os-release (ID and ID_LIKE), and an
  unpacked portable bundle is recognised by its bin/rdpflow launcher wherever it lives.
- Install wheels without pip: a pure-Python wheel is a zip, and unpacking it into
  site-packages gives the same result as `pip install --force-reinstall --no-deps`.
  The fallback only runs when pip itself is unusable (`No module named pip`, PEP 668
  externally-managed-environment); errors about the package are still reported as-is.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.25-1
- Keep the connection bar on screen instead of letting it hover-hide: a fullscreen
  session grabs the pointer, so the MotionNotify the floatbar used to follow never
  arrives and the bar only replayed its 1 px walk -- flicker plus jitter. It now
  starts at sticky:on,default:visible and requires rdpflow-freerdp-floatbar >= 3.33.1-6,
  which also shrinks the bar to 1000x40 inside a 1920-wide session.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.24-1
- Tell the four ways a session can end apart: user disconnect, server-side disconnect, client crash and connection failure. FreeRDP prints the same `ERRCONNECT_CONNECT_CANCELLED` line with exit code 0 whichever side let go first, so being kicked used to look exactly like clicking Disconnect; the launch thread now keeps the last 200 output lines and the UI names the reason. Requires rdpflow-freerdp-floatbar >= 3.33.1-6 for remote audio.

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.23-1
- Stop the connection bar from shivering half hidden: jump straight to the target position instead of one pixel per event, key the show/hide trigger off the bar height with a hysteresis band, and release the shape pixmap that every repaint leaked. Requires rdpflow-freerdp-floatbar >= 3.33.1-5.

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.22-1
- Report the custom client's build stamp in `rdpflow --self-check`: `--version` is 3.33.1 for both the fixed and the pre-fix client, so a stale client (the one that segfaults at 200% DPI) was invisible in diagnostics.

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.21-1
- Require the custom client to be at least 3.33.1-3: an unbounded "Recommends" let dnf keep an older client when only rdpflow was upgraded, so a machine could run 0.3.20 with a client that still segfaults at 200% DPI.

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.20-1
- Point the client at rdpflow-freerdp-floatbar 3.33.1-3, which fixes the SIGSEGV when the connection bar icons scale with a 2x DPI (the icon bitmap was read past its 24x24 source array).

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.19-2
- Drop the hard dependency on the distribution freerdp package so the system client can be removed entirely; the custom /opt/freerdp-floatbar build is the supported client and is now only recommended.

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.19-1
- Use a FreeRDP client installed by a companion package under /opt/freerdp-floatbar before falling back to PATH.
- Make the RPM Version field follow the source version instead of a hardcoded value.
* Thu Dec 03 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.9-1
- Anchor the session bar to its own X11 window ID instead of a title lookup, so a rewritten or duplicated title no longer leaves it stuck in the middle of the screen and always visible.
- Disable FreeRDP's mouse grab while the drawn bar is active so its buttons respond to clicks instead of sending them to the remote session.

* Wed Dec 02 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.8-1
- Replace Open release page with Update now: download, install and restart in the background with progress on the diagnostics page.
- Add selfupdate.py with streamed download verification, per-channel install plans and injectable download/execute/restart steps.

* Wed Dec 02 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.7-1
- Attach the session bar to the RDP window's top edge, centred and shown only on hover, in both windowed and fullscreen sessions.
- Follow the session window instead of a fixed screen position, and hide by moving the window offscreen to keep its XID stable.
- Extract bar_position() and pointer_over_bar() as pure functions with unit tests.

* Wed Dec 02 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.6-1
- Show only the conclusion in the update dialog: current version, recommended download and up to three points, with the full notes left on the release page.
- Stop a first connect from sticking on the Windows logon screen by giving FreeRDP five seconds to exit and reaping stale session processes before connecting.
- Add a "Reconnect" action to the session diagnostics that disconnects, waits for the old process to leave and connects again.

* Wed Dec 02 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.5-1
- Draw a 460x60 session bar while the session fills the screen, replacing FreeRDP's fixed 26px floatbar.
- Place the bar as an override-redirect X11 window so it stays above a fullscreen session, and drop the wmctrl dependency in favour of libX11.
- Switch GTK to the X11 backend automatically in a Wayland session, and stop passing /floatbar once the drawn bar is available.

* Mon Nov 30 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.4-1
- Add a check-for-updates action: query the latest GitHub release and compare it with the running version.
- Pick the installer that matches the distribution form (AppImage, Flatpak, Windows, portable, deb/rpm) and offer to open the release page.
- Run the query on a worker thread with a six second timeout, reporting network, HTTP and parse failures as one actionable line each.

* Sat Nov 28 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.2-1
- Replace the mutually exclusive scaling switches with a single three-state window fit option.
- Migrate configurations to version 4, dropping the two legacy scaling booleans.

* Fri Nov 27 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.1-1
- Default to smart sizing so resizing the window no longer leaves the canvas in the top-left corner.
- Migrate configurations to version 3, mapping the old default scaling pair onto smart sizing.

* Fri Nov 27 2026 RDPFlow contributors <yib0601@qq.com> - 0.3.0-1
- Ship an English UI through gettext, with RDPFLOW_LANG to override the locale.
- Add Flatpak, AppImage, portable tarball and Windows installer distributions, on x86_64 and arm64.
- Fix the desktop identity so the dock shows the real icon instead of the fallback.

* Fri Nov 27 2026 RDPFlow contributors <yib0601@qq.com> - 0.2.0-1
- Size windows and dialogs from the real monitor instead of hardcoded pixels.
- Default canvas follows the local screen; /scale-desktop follows the local scale factor.
- Move the whole pipeline to GitHub Actions, including containerized deb/rpm install checks.

* Thu Nov 26 2026 RDPFlow contributors <yib0601@qq.com> - 0.1.0-1
- Publish the first public release of RDPFlow.
