Name:           rdpflow-freerdp-floatbar
Version:        3.33.1
Release:        16%{?dist}
Summary:        Custom FreeRDP X11 client with light flat oversized floatbar for RDPFlow
License:        Apache-2.0
URL:            https://github.com/FreeRDP/FreeRDP
BuildArch:      x86_64

%description
Custom-built xfreerdp 3.33.1 with patched X11 floatbar:
- frosted-glass pill: the remote desktop behind the bar is sampled, blurred and
  tinted with translucent white; anti-aliased rounded corners over real pixels
- adaptive width: clamp(session_width - 2*120, 320, 800) logical px
- adaptive height: 3.8% of bar width, clamped to 30..36 logical px
- all metrics and the title font scale with Xft.dpi (dpi_scale = dpi/96)
- hidden by default: slides in when the pointer touches the top edge, slides
  away 0.4 s after it leaves, pin button keeps it on screen
- reconnect notice is a centered child of the session window (DPI aware); click it
  or press Esc to cancel, and cancellation takes effect within 10 ms
Installed under /opt/freerdp-floatbar, isolated from the system freerdp.
rdpflow >= 0.3.18 picks it up on its own; RDPFLOW_FREERDP is only an override.

%install
mkdir -p %{buildroot}/opt/freerdp-floatbar/bin
mkdir -p %{buildroot}/opt/freerdp-floatbar/lib64
install -m 0755 /opt/freerdp-floatbar/bin/xfreerdp %{buildroot}/opt/freerdp-floatbar/bin/xfreerdp
for f in libfreerdp3.so.3 libfreerdp3.so.3.33.1 libfreerdp-client3.so.3 \
         libfreerdp-client3.so.3.33.1 libwinpr3.so.3 libwinpr3.so.3.33.1; do
  install -m 0755 /opt/freerdp-floatbar/lib64/$f %{buildroot}/opt/freerdp-floatbar/lib64/$f
done

%check
# 这个包的 %%install 直接从已装好的 /opt 取件：只要 /opt 里还是上次没重编的
# 二进制，打出来的包就会顶着新构建号发旧代码（公司机 3.33.1-2 就是这么漏的）。
# 补丁在 create_floatbar() 里打了一行 stamp，装箱前先确认它真的在。
strings -a %{buildroot}/opt/freerdp-floatbar/bin/xfreerdp | grep -q 'rdpflow-floatbar-stamp:16' || {
  echo 'ERROR: /opt/freerdp-floatbar/bin/xfreerdp 不含 floatbar stamp 16，先在源码树里重编再打包' >&2
  exit 1
}

%files
/opt/freerdp-floatbar/bin/xfreerdp
/opt/freerdp-floatbar/lib64/libfreerdp3.so.3
/opt/freerdp-floatbar/lib64/libfreerdp3.so.3.33.1
/opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3
/opt/freerdp-floatbar/lib64/libfreerdp-client3.so.3.33.1
/opt/freerdp-floatbar/lib64/libwinpr3.so.3
/opt/freerdp-floatbar/lib64/libwinpr3.so.3.33.1

%changelog
* Thu Dec 17 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-16
- Make the connection-bar reveal smooth: cache the rendered bar (glass
  backdrop, title, buttons) at its visible position and only move/blit it while
  it slides, instead of re-sampling XGetImage, blurring and re-rasterising at 2x
  on every frame. The 2x DPI slide now runs at ~60 fps instead of a few jumps.
- Replace the 180 ms ease-out cubic with a critically damped spring evaluated
  from wall-clock time: frames keep a steady 16 ms cadence, an interrupted show
  or hide keeps position and velocity instead of jumping, and the window has no
  server-side background erase so newly exposed rows do not flash black.
- Bump the build stamp to rdpflow-floatbar-stamp:16 and assert it in %check.
* Tue Dec 15 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-15
- Give the connection bar a frosted-glass material: sample the remote desktop
  pixels behind the bar from the offscreen primary pixmap, blur them (separable
  box blur, twice) and tint them with translucent white plus a specular sheen,
  rim highlight and bottom shade. The glass refreshes when the client paints a
  region under the bar, throttled to ~30 ms.
- Paint the bar at 2x into an image surface and downscale with CAIRO_FILTER_GOOD,
  and render the title with gray antialiasing + slight hinting: the 1x raster
  text and thin icon strokes were what read as grainy.
- Draw the four buttons into the bar's single cairo surface (no child windows):
  the glass and translucent hover discs need one continuous surface. Hover and
  click are hit-tested by coordinates; the bar window is rectangular with the
  pill as ShapeInput, so the rounded corners are anti-aliased into the real
  desktop pixels while clicks outside the pill still pass through.
- Refresh the glass when the bar slides or is dragged.
- Bump the build stamp to rdpflow-floatbar-stamp:15 and assert it in %check.
* Tue Dec 15 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-14
- Redraw the connection bar with cairo instead of X core primitives: a rounded
  pill (height/2 corners) with a hairline border and soft top highlight, vector
  window/pin icons with round caps instead of the blocky 24x24 xbm bitmaps, and
  real anti-aliased outline text through the toy font API instead of the core X
  bitmap fonts. Button layout is now symmetric (pin left, three window buttons
  right), each with a circular hover disc; the pinned pin turns accent blue.
- Title is centred on the bar and clamped away from the buttons; long session
  names shrink to fit.
- Build the 1-bit shape mask from an A8 cairo surface thresholded at 50%:
  cairo maps any coverage to opaque when drawing directly into a 1-bit X bitmap,
  so rounded corners came out square.
- Bump the build stamp to rdpflow-floatbar-stamp:14 and assert it in %check.
* Wed Dec 10 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-13
- Put the reconnect notice inside the session window. It used to be a 420x90
  top-level window at 0,0 with no transient relation to the session, so another
  window could cover it while the client thread was blocked retrying; all the
  user saw was a frozen picture and a connection bar that did not react. It is
  now a centered child of the session window, moves/closes with it, scales with
  Xft.dpi and can no longer be separated from the remote screen.
- Make cancel actually cancel. The old WM_DELETE handler only set the abort
  event, which a network disconnect also sets, and the next freerdp_reconnect
  reset it; the retry loop then slept out the full TCP connect timeout before
  trying again. Clicking the notice or pressing Esc now disables auto reconnect,
  and client_auto_reconnect_do checks that setting every 10 ms, so the client
  exits immediately. A normal disconnect still retries and reconnects.
- Bump the build stamp to rdpflow-floatbar-stamp:13 and assert it in %check.

* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-12
- Stop remote updates from punching through the connection bar. The XRender
  picture used for the session window was created with IncludeInferiors, so every
  scaled blit drew over the floatbar (a child of that window): whatever the remote
  desktop repainted in that area -- e.g. a GNOME clock tooltip -- erased that part
  of the bar. The window picture now uses ClipByChildren; the offscreen primary
  keeps IncludeInferiors (it has no children).

* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-11
- Make the bar buttons and their glyphs scale with the bar: the button box is
  now height-4 instead of height-7, and the icon is 70% of it. The bundled xbm
  glyphs only occupy about 9x9 of their 24x24 bitmap, so scaling the bitmap left
  a tiny mark; the ink bounding box is cropped first and then mapped onto the
  icon area, which makes the glyph fill the button at every DPI.
- 800x30 logical bar at 1x, 1600x60 at 2x on a 1536-wide desktop.

* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-10
- Fix "the bar never comes out on the real desktop" (it worked in Xvfb): the bar
  is created while the session window is still at its pre-fullscreen size, so it
  cached an 880 px width and a 646 px window origin. After the window went
  fullscreen, core MotionNotify translated the pointer with the stale origin
  (lasty=1321 for root y=675) and overwrote the correct XI2 value, so the top
  edge never matched. The origin and the metrics are now recomputed on relayout,
  and the bar is resized (1600x56 at 2x on a 3072 px session) when the window
  reaches fullscreen.
- Poll the real pointer position and the session geometry every 250 ms as a
  fallback: in a grabbed fullscreen session neither MotionNotify nor XI2 motion
  nor the session's ConfigureNotify can be relied on.
- Log the relayout at debug level so a future size/origin regression is visible.

* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-9
- Shrink the bar again: 800x28 logical instead of 1000x35, with the height range
  tightened to 28..34. On a 2x 1728-wide desktop the bar goes from 1488x72 to
  800x28 logical pixels.
- Cache the trapezoid shape mask per size; a slide frame no longer rebuilds it
  (XShapeCombineMask was a server round trip on every expose).
- Flush the X connection after each animation step so a frame cannot sit in the
  Xlib buffer until the next unrelated request.

* Mon Dec 08 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-8
- Hidden-by-default connection bar with a real slide animation: the pointer
  touching the top edge reveals it, leaving it hides it after 420 ms, and the
  pin button keeps it visible for the rest of the session.
- Fix the window/value desync that stopped show/hide from working at all: the
  bar window was created at y=0 while the state said -height, so every later
  move was skipped as "already there".
- Drive the animation from the client loop (timeout wakes per frame; ease-out
  cubic over 150 ms) instead of one pixel per event, which both looked like
  flicker and depended on event timing.
- Icons: the xbm marks the box with 1 bits, so foreground must carry the button
  fill; the previous colour swap painted every icon as a solid dark square, and
  the button windows inherited the session's black background.
- Redraw the pin as an accent-filled button when locked, and give buttons a
  hover fill.
- Compute metrics in logical pixels and scale once; the old formula multiplied
  an already-scaled width by dpi_scale again on 2x screens.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-7
- Shrink the bar: 1000x40 max inside a 1920-wide session instead of 1600x72.
  At the session's scale that was 83% of the screen width and 115 px tall.
- Drive show/hide from every absolute pointer position (xf_generic_MotionNotify) and
  from the XI2 XI_Motion path, not only from the core MotionNotify hook upstream uses:
  a fullscreen session grabs the pointer and that hook never fires, so the bar could
  neither follow nor hide and kept replaying its 1 px walk.
- Bump the build stamp to rdpflow-floatbar-stamp:7 and assert it in %check.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-6
- Build the client with the PulseAudio backend (WITH_PULSE=ON). The previous
  build was configured on a host without pulseaudio-libs-devel, so cmake silently
  dropped the backend: at runtime rdpsnd fell back to the fake sink ("Loaded fake
  backend for rdpsnd") and audin loaded oss against a /dev/dsp that does not exist
  on a PipeWire/PulseAudio system. Remote audio was discarded and the remote
  Windows never saw a microphone, no matter what /audio-mode or /microphone said.
- Bump the client floor to 3.33.1-6 in rdpflow.spec and the dev meta package, so
  an upgrade actually pulls this build instead of a client without audio.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-5
- Stop the connection bar from shivering half hidden. Upstream's show/hide
  animation moves the window one pixel per event loop iteration and only reveals
  it while the pointer sits in the top 10 px of the session window -- a trigger
  sized for the stock 26 px bar. This bar is 72 px tall at 1x (144 px at 2x), so
  the pointer leaves the trigger while still on the bar: the bar retreats a pixel
  per motion, parks half revealed and creeps back, which reads as flicker plus
  jitter. Move straight to the target position (mstsc behaviour), drive the
  trigger off the bar height with a hysteresis band, seed last_motion_y_root so
  default:hidden still starts hidden, and release the shape pixmap that every
  repaint used to leak in the X server.
- Bump the build stamp to rdpflow-floatbar-stamp:5 and assert that in %check.
* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-4
- Add RDPFlow floatbar build stamp and assert it in %check: this package copies the
  already-installed /opt binary, so without a stamp a stale build could ship under a
  newer release number (the 200% DPI SIGSEGV survived on a machine whose client was
  still 3.33.1-2 while rdpflow itself was already 0.3.20).

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-3
- Fix SIGSEGV on 2x DPI: the icon box scaled with Xft.dpi (163 px at 192 dpi) but XCreateBitmapFromData still read the fixed 24x24 xbm array, running ~3.4 KB past the end of .data and faulting inside XPutImage.
- Scale the source bitmap into a buffer of exactly the icon box size before creating it.
- Stop scaling the button width by dpi a second time: bar height already carries dpi_scale, so a 144 px bar got 272 px buttons.

* Thu Dec 04 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-2
- Rebuild from the DPI-adaptive client: height/font now follow Xft.dpi instead of fixed pixels.

* Wed Dec 03 2026 RDPFlow contributors <yib0601@qq.com> - 3.33.1-1
- Custom floatbar build for RDPFlow dev branch.
