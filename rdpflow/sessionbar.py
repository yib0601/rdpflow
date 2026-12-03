"""吸附在 RDP 会话窗口内部的悬停控制条。

负责：给 xfreerdp 会话窗口配一条看得清、点得中的控制条，贴在会话窗口上沿内侧、
      水平居中，鼠标移到窗口顶部才滑出来、移开就收回，视觉上跟远程窗口是一体的。
      上面只有两个动作 —— 退出全屏、断开连接。
不负责：会话本身怎么起、FreeRDP 参数怎么拼、何时算"会话结束" —— 那些在 ui / freerdp。

为什么要这一条：FreeRDP 的 X11 客户端把浮条尺寸写死了 ——
``client/X11/xf_floatbar.c`` 里 ``FLOATBAR_HEIGHT`` 26、``FLOATBAR_BUTTON_WIDTH`` 24，
命令行只有 sticky / default / show / position 四个开关，没有任何尺寸参数。1440p 以上
的画面上那三个图标只有指甲盖大小，且贴在屏幕上沿、鼠标不动就缩回去，实际摸不到。

为什么要"吸附 + 悬停"而不是独立窗口：独立窗口飘在屏幕别处，跟远程桌面没有关系，
用户分不清哪个才是会话的控制。把条贴进会话窗口、平时藏起来、鼠标靠近顶部才出现，
才像是远程窗口自带的控件。

能不能做到，取决于窗口管理器：
- X11 会话（真的 Xorg，或 Xwayland 里的 X11 会话）：可以把窗口改成
  override-redirect 精确摆位、叠在 xfreerdp 窗口之上，本控制条启用；
- GNOME Wayland：mutter 把窗口分到独立层，普通顶层窗口压不上去，此时
  ``session_bar_supported()`` 返回 False，会话继续用 FreeRDP 自带的浮条。

为什么不用 ``wmctrl -e`` 摆位置：被窗口管理器收下的窗口，位置由 WM 说了算。
实测（Fedora 45 / mutter）``wmctrl -e`` 与 ``xdotool windowmove`` 都完全无效，
窗口永远停在 WM 随手摆的角落，unmap 重 map 后还会跳到另一个角落。唯一确定生效
的做法是把窗口改成 override-redirect（``XChangeWindowAttributes`` 设
``CWOverrideRedirect``）—— 改成 overrideredirect 后 WM 不再管理它，``XMoveWindow``
立刻精确到位；mutter 把这类窗口放在 ``META_LAYER_OVERRIDE_REDIRECT`` 层，正好在
会话窗口之上。代价是 WM 也不再管它的叠放/任务栏，那本来也是我们要的。

显隐为什么用"挪出屏幕"而不是 ``set_visible(False)``：GTK4 隐藏顶层窗口会销毁它的
原生 X surface，再显示重建一个新 XID，override-redirect 和摆位全丢。窗口一直映射
着、只在屏幕内外之间移动，XID 就稳定了。
"""

from __future__ import annotations

import ctypes
import os
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

# 直接向 GDK 要本窗口的 X11 XID，比"按标题反查"可靠得多：标题会被 WM 改写、
# 会重名，反查一失败这条就永远停在 GTK 默认位置（屏幕中央）且点击穿透。
# 非 X11 环境（Wayland-only 机器）typelib 可能缺失，保护起来别让 import 挂掉。
try:
    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11
except (ValueError, ImportError):  # pragma: no cover - 取决于运行平台
    GdkX11 = None

from .i18n import _
from .sessionbar_geometry import (
    BAR_HEIGHT,
    BAR_MARGIN_INNER,
    BAR_WIDTH,
    HOVER_STRIP_HEIGHT,
    bar_position,
    pointer_over_bar,
)

# BAR_MARGIN_TOP 取 32 是为了落在 GNOME 顶栏下沿 —— 条压在时间/托盘上就算看得见
# 也挡事。别家 WM 的顶栏更矮，这里会往下多让几像素，不值得为此去读 _NET_WORKAREA。
BAR_MARGIN_TOP = 32
BUTTON_SIZE = 64
ICON_SIZE = 32
TRACK_INTERVAL_MS = 150
# 收起控制条不是 set_visible(False)：GTK4 在隐藏顶层窗口时会销毁它的原生
# X surface，再显示会重建一个新 XID， override-redirect 和摆位全丢。改成把
# 窗口挪到屏幕外，XID 一直在，显隐只是挪进挪出。
OFFSCREEN_X = -10000
OFFSCREEN_Y = -10000


def is_x11_session() -> bool:
    """当前 GTK 是不是跑在 X11 显示上。

    GTK4 的 ``GdkDisplay.get_name()`` 在 Wayland 下是 ``wayland-0``，X11 下是
    ``:0`` / ``:0.0`` 这类。只认前缀，不猜后端类型 —— 判断错会让控制条变成
    "创建了但永远看不见"的幽灵窗口。
    """
    display = Gdk.Display.get_default()
    if display is None:
        return False
    name = display.get_name() or ""
    return not name.startswith("wayland")


def session_bar_supported() -> bool:
    """这台机器上自绘控制条能不能真的压在全屏会话上。

    X11 后端就够：找窗口、退全屏、改 override-redirect 全是 libX11 调用，
    不靠 wmctrl / xdotool 这类要用户另外装的工具 —— 少一个装不上就静默失效的
    依赖，功能才敢默认开着。
    """
    return is_x11_session()


def window_id_for_title(title: str) -> str | None:
    """按窗口标题反查 X11 window id。

    GTK4 不对外暴露 XID，只能回到 X11 里按 ``_NET_WM_NAME`` 找；标题是唯一的
    钥匙，所以调用方给的必须是完整标题（xfreerdp 的 ``RDPFlow - <名称>``、本条的
    ``RDPFlow Session Bar <pid>``）。
    """
    x11 = _shared_x11()
    if x11 is None:
        return None
    window = x11.find_window(title)
    return hex(window) if window is not None else None


def leave_fullscreen(title: str) -> bool:
    """把指定窗口的 _NET_WM_STATE_FULLSCREEN 摘掉。

    走 EWMH 的 _NET_WM_STATE 客户端消息而不是给 xfreerdp 发 Ctrl+Alt+Enter：
    合成的按键要经过焦点，而全屏会话里焦点在 xfreerdp 手里，发不发得进去不由
    我们决定；客户端消息由窗口管理器直接受理。
    """
    x11 = _shared_x11()
    if x11 is None:
        return False
    window = x11.find_window(title)
    if window is None:
        return False
    return x11.remove_fullscreen(window)


def _monitor_geometry() -> tuple[int, int, int, int]:
    """主显示器的 (x, y, width, height)；问不到时按 1920x1080 兜底。"""
    display = Gdk.Display.get_default()
    if display is not None:
        monitors = display.get_monitors()
        monitor = monitors.get_item(0) if monitors.get_n_items() else None
        if monitor is not None:
            geometry = monitor.get_geometry()
            if geometry.width > 0 and geometry.height > 0:
                return (geometry.x, geometry.y, geometry.width, geometry.height)
    return (0, 0, 1920, 1080)


class _XSetWindowAttributes(ctypes.Structure):
    """``XSetWindowAttributes`` 的 ctypes 镜像。

    字段顺序与宽度照 ``libX11`` 的 Xlib.h 抄，少一个字段后面就全错位 ——
    override_redirect 读成别的位，改出来的窗口不是我们要的那种。
    """

    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


_CW_OVERRIDE_REDIRECT = 1 << 9

# EWMH 里用得到的几个常量。写成字面量而不是去 import 某个 X11 binding：
# 这条路径只依赖 libX11，不引 python-xlib 之类的运行时依赖。
_XA_STRING = 31
_CLIENT_MESSAGE = 33
_SUBSTRUCTURE_NOTIFY = 1 << 19
_SUBSTRUCTURE_REDIRECT = 1 << 20
_NET_WM_STATE_REMOVE = 0
# XSendEvent 要整个 XEvent（64 位上是 24 个 long = 192 字节），我们只用其中
# XClientMessageEvent 那一段，其余留零。
_XEVENT_LONGS = 24


class _XClientMessageEvent(ctypes.Structure):
    """``XClientMessageEvent`` 的 ctypes 镜像；字段顺序与宽度照 Xlib.h。"""

    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", ctypes.c_long * 5),
    ]


class _X11:
    """把窗口改成 override-redirect 并自己摆位置需要的那几个 Xlib 调用。

    只用 libX11 的四个函数，因此不引依赖、不装包；libX11 找不到（比如纯 Wayland
    机器）时构造失败，``_shared_x11()`` 返回 None，控制条与退出全屏都按不可用处理。
    """

    def __init__(self, display_name: str) -> None:
        self._lib = ctypes.CDLL("libX11.so.6")
        lib = self._lib
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XInternAtom.restype = ctypes.c_ulong
        lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.XDefaultRootWindow.restype = ctypes.c_ulong
        lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        lib.XQueryTree.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
            ctypes.POINTER(ctypes.c_uint),
        ]
        lib.XGetWindowProperty.restype = ctypes.c_int
        lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
        ]
        lib.XFree.argtypes = [ctypes.c_void_p]
        lib.XSendEvent.restype = ctypes.c_int
        lib.XSendEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_long,
            ctypes.c_void_p,
        ]
        lib.XChangeWindowAttributes.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.POINTER(_XSetWindowAttributes),
        ]
        lib.XMoveWindow.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
        ]
        lib.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XFlush.argtypes = [ctypes.c_void_p]
        lib.XGetGeometry.restype = ctypes.c_int
        lib.XGetGeometry.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
        ]
        lib.XQueryPointer.restype = ctypes.c_int
        lib.XQueryPointer.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint),
        ]
        self._display = lib.XOpenDisplay((display_name or ":0").encode())
        if not self._display:
            raise OSError(f"XOpenDisplay({display_name!r}) failed")
        self._root = lib.XDefaultRootWindow(self._display)
        self._atoms: dict[str, int] = {}

    def _atom(self, name: str) -> int:
        atom = self._atoms.get(name)
        if atom is None:
            atom = self._lib.XInternAtom(self._display, name.encode(), False)
            self._atoms[name] = atom
        return atom

    def make_override_redirect(self, window_id: str) -> None:
        attributes = _XSetWindowAttributes()
        attributes.override_redirect = 1
        self._lib.XChangeWindowAttributes(
            self._display,
            int(window_id, 16),
            _CW_OVERRIDE_REDIRECT,
            ctypes.byref(attributes),
        )
        self._lib.XFlush(self._display)

    def move(self, window_id: str, x: int, y: int) -> None:
        self._lib.XMoveWindow(self._display, int(window_id, 16), x, y)
        self._lib.XRaiseWindow(self._display, int(window_id, 16))
        self._lib.XFlush(self._display)

    def geometry(self, window_id: str) -> tuple[int, int, int, int] | None:
        """窗口相对 root 的 (x, y, width, height)；读不到时 None。"""
        root = ctypes.c_ulong()
        x = ctypes.c_int()
        y = ctypes.c_int()
        width = ctypes.c_uint()
        height = ctypes.c_uint()
        border = ctypes.c_uint()
        depth = ctypes.c_uint()
        status = self._lib.XGetGeometry(
            self._display,
            int(window_id, 16),
            ctypes.byref(root),
            ctypes.byref(x),
            ctypes.byref(y),
            ctypes.byref(width),
            ctypes.byref(height),
            ctypes.byref(border),
            ctypes.byref(depth),
        )
        if not status:
            return None
        return (x.value, y.value, width.value, height.value)

    def pointer(self) -> tuple[int, int] | None:
        """指针相对 root 的位置 ``(root_x, root_y)``；问不到时 None。

        用 XQueryPointer 查的是 server 侧全局指针位置 —— xfreerdp 抓取指针后
        依然能问到，比依赖 GTK 的 enter/leave 事件可靠（浮层平时是没映射的，
        根本收不到 hover 事件）。
        """
        root = ctypes.c_ulong()
        child = ctypes.c_ulong()
        root_x = ctypes.c_int()
        root_y = ctypes.c_int()
        win_x = ctypes.c_int()
        win_y = ctypes.c_int()
        mask = ctypes.c_uint()
        status = self._lib.XQueryPointer(
            self._display,
            self._root,
            ctypes.byref(root),
            ctypes.byref(child),
            ctypes.byref(root_x),
            ctypes.byref(root_y),
            ctypes.byref(win_x),
            ctypes.byref(win_y),
            ctypes.byref(mask),
        )
        if not status:
            return None
        return (root_x.value, root_y.value)

    def children(self, window: int | None = None) -> list[int]:
        parent = self._root if window is None else window
        root = ctypes.c_ulong()
        parent_out = ctypes.c_ulong()
        kids = ctypes.POINTER(ctypes.c_ulong)()
        count = ctypes.c_uint()
        if not self._lib.XQueryTree(
            self._display,
            parent,
            ctypes.byref(root),
            ctypes.byref(parent_out),
            ctypes.byref(kids),
            ctypes.byref(count),
        ):
            return []
        try:
            return [kids[i] for i in range(count.value)]
        finally:
            if kids:
                self._lib.XFree(kids)

    def window_name(self, window: int) -> str | None:
        """窗口的 ``_NET_WM_NAME``（UTF-8）；没设或读不到就 None。

        不用 ``XFetchName``：那个拿的是 WM_NAME，中文会按 WM_LOCALE_NAME 的编码
        出来，连接名里的中文直接变乱码，标题比对就再也对不上了。
        """
        actual_type = ctypes.c_ulong()
        actual_format = ctypes.c_int()
        count = ctypes.c_ulong()
        remaining = ctypes.c_ulong()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        status = self._lib.XGetWindowProperty(
            self._display,
            window,
            self._atom("_NET_WM_NAME"),
            0,
            1024,
            False,
            self._atom("UTF8_STRING"),
            ctypes.byref(actual_type),
            ctypes.byref(actual_format),
            ctypes.byref(count),
            ctypes.byref(remaining),
            ctypes.byref(data),
        )
        if status != 0 or not data or not count.value:
            if data:
                self._lib.XFree(data)
            return None
        try:
            raw = bytes(data[i] for i in range(count.value))
        finally:
            self._lib.XFree(data)
        return raw.decode("utf-8", "replace")

    def find_window(self, title: str) -> int | None:
        """按标题找窗口：先精确匹配，再退到唯一的前缀匹配。

        xfreerdp 有时会往自己设的标题后面挂服务器名，精确匹配就落空了；但前缀
        匹配只认唯一命中 —— 两个都像的时候宁可不动，也别把别的窗口全屏摘了。
        """
        exact: int | None = None
        prefixed: list[int] = []
        # 顶层窗口可能被窗口管理器包了一层框架，客户窗口在框架里面，所以看到没有
        # 名字的顶层窗口要再往下找一层。
        for window in self.children():
            candidates = [window]
            name = self.window_name(window)
            if name is None:
                candidates = self.children(window) or [window]
            for candidate in candidates:
                label = name if candidate == window else self.window_name(candidate)
                if label is None:
                    continue
                if label == title:
                    exact = candidate
                elif label.startswith(title):
                    prefixed.append(candidate)
        if exact is not None:
            return exact
        return prefixed[0] if len(prefixed) == 1 else None

    def remove_fullscreen(self, window: int) -> bool:
        """给窗口管理器发 _NET_WM_STATE 客户端消息，把全屏状态摘掉。"""
        event = (ctypes.c_long * _XEVENT_LONGS)()
        message = _XClientMessageEvent.from_buffer(event)
        message.type = _CLIENT_MESSAGE
        message.serial = 0
        message.send_event = 1
        message.display = self._display
        message.window = window
        message.message_type = self._atom("_NET_WM_STATE")
        message.format = 32
        message.data[0] = _NET_WM_STATE_REMOVE
        message.data[1] = self._atom("_NET_WM_STATE_FULLSCREEN")
        message.data[2] = 0
        message.data[3] = 1  # source indication: application
        sent = self._lib.XSendEvent(
            self._display,
            self._root,
            False,
            _SUBSTRUCTURE_REDIRECT | _SUBSTRUCTURE_NOTIFY,
            ctypes.byref(event),
        )
        self._lib.XFlush(self._display)
        return bool(sent)


_shared: _X11 | None = None
_shared_failed = False


def _shared_x11() -> _X11 | None:
    """模块级共用的一条 X11 连接；建不出来就记下来，不反复试。"""
    global _shared, _shared_failed
    if _shared is not None:
        return _shared
    if _shared_failed:
        return None
    display = Gdk.Display.get_default()
    name = (display.get_name() if display is not None else "") or ":0"
    try:
        _shared = _X11(name)
    except (OSError, AttributeError):
        _shared_failed = True
        return None
    return _shared


class SessionBar(Gtk.Window):
    """吸附在 RDP 会话窗口内部的悬停控制条。

    不再是独立窗口摆到屏幕顶：这条始终贴着会话窗口上沿内侧、水平居中，只有
    鼠标移到会话窗口顶部（或条本身）时才滑出来，移开就挪到屏幕外藏起来。
    视觉上就跟远程窗口是一体的。

    两个回调都由 ui 提供：``on_restore`` 退出全屏，``on_disconnect`` 结束会话。
    条本身不管会话状态，会话结束由 ui 调 ``close_bar()`` 销毁。
    """

    def __init__(
        self,
        title: str,
        session_title: str,
        on_restore: Callable[[], None],
        on_disconnect: Callable[[], None],
    ) -> None:
        # 窗口标题同时是"找到自己"的钥匙：GTK4 不对外给 X11 window id，
        # 只能靠一个唯一的窗口标题让 X11 那边反查（见 _locate）。
        self._lookup_title = f"RDPFlow Session Bar {os.getpid()}"
        super().__init__(title=self._lookup_title)
        self._session_title = session_title
        self._on_restore = on_restore
        self._on_disconnect = on_disconnect
        self._window_id: str | None = None
        self._track_source_id: int | None = None
        self._visible = False
        self._left = OFFSCREEN_X
        self._top = OFFSCREEN_Y

        self.add_css_class("session-bar-window")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_can_focus(False)
        self.set_default_size(BAR_WIDTH, BAR_HEIGHT)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        box.add_css_class("session-bar")

        label = Gtk.Label(label=title)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_xalign(0)
        label.set_hexpand(True)
        label.add_css_class("session-bar-title")
        box.append(label)

        box.append(self._button("view-restore-symbolic", _("退出全屏"), self._restore))
        box.append(self._button("window-close-symbolic", _("断开连接"), self._disconnect))

        self.set_child(box)

    def _button(self, icon_name: str, tooltip: str, handler: Callable[[], None]) -> Gtk.Button:
        image = Gtk.Image.new_from_icon_name(icon_name)
        image.set_pixel_size(ICON_SIZE)
        button = Gtk.Button()
        button.set_child(image)
        button.set_tooltip_text(tooltip)
        button.set_size_request(BUTTON_SIZE, BUTTON_SIZE)
        button.add_css_class("session-bar-button")
        button.connect("clicked", lambda _button: handler())
        return button

    def _restore(self) -> None:
        self._on_restore()

    def _disconnect(self) -> None:
        self._on_disconnect()

    def present_bar(self) -> None:
        """建好窗口并开始跟随会话窗口；一开始藏在屏幕外，等悬停再滑出来。"""
        x11 = _shared_x11()
        if x11 is None:
            return
        self.set_visible(True)
        # set_visible 触发 map，WM 会立刻把条摆到它的默认位置 —— 多屏大虚拟桌面
        # 上往往就是屏幕正中。GDK surface 在 map 后同步就绪，get_xid 立即可用，
        # 所以这里同步跑一次 _locate：拿到 XID 后 _place 会先设 override-redirect
        # 再挪到屏幕外，从第一帧起就不会露在屏幕中央、也不会被点击穿透到全屏 RDP。
        # 不能再只靠 120ms 定时器：那段空窗期里 _window_id 还是 None，move_to
        # 全部空转，条会卡在屏幕正中且非 override-redirect。
        # _locate 拿不到 XID 时内部会安排重试窗口，无需在这里另设定时器。
        self._locate(0)

    def close_bar(self) -> None:
        """停掉轮询再销毁，别让定时器打到已销毁的窗口上。"""
        if self._track_source_id is not None:
            GLib.source_remove(self._track_source_id)
            self._track_source_id = None
        self.destroy()

    def _locate(self, attempt: int) -> bool:
        """等窗口被 WM map 后拿它的 X11 id，拿到就脱管、开始跟随。

        优先从 GDK surface 直接取 XID（最可靠）；surface 还没就绪时退回按标题
        反查，直到 try 完整个重试窗口。任何一步拿到 id 都立刻停掉重试。
        """
        if self._window_id is not None:
            return False
        window_id = self._find_window()
        if window_id is not None:
            self._window_id = window_id
            self._place(window_id)
            self._track_source_id = GLib.timeout_add(TRACK_INTERVAL_MS, self._track)
            return False
        if attempt < 20:
            GLib.timeout_add(120, self._locate, attempt + 1)
        return False

    def _find_window(self) -> str | None:
        # 首选：GDK 的 X11 surface 直接给 XID，不依赖窗口标题。
        surface = self.get_surface()
        if surface is not None and GdkX11 is not None and isinstance(surface, GdkX11.X11Surface):
            try:
                xid = surface.get_xid()
            except (AttributeError, TypeError):
                xid = 0
            if xid:
                # _X11.* 内部用 int(window_id, 16) 解析，必须给十六进制串。
                return hex(xid)
        # 回退：GTK4 没暴露 XID 的旧版本上仍按唯一标题反查。
        return window_id_for_title(self._lookup_title)

    def _place(self, window_id: str) -> None:
        # 边框不归我们管：GTK 的 set_decorated(False) 已经把 _MOTIF_WM_HINTS 写成
        # decorations=0（实测 0x3,0x1,0x0,0x0,0x0），mutter 据此不加标题栏。
        # 手工再写一次反而会把 flags 写坏，边框又回来 —— 别碰它。
        x11 = _shared_x11()
        if x11 is None:
            return
        # 顺序要紧：先脱管再摆，反过来的话位置会被 mutter 改回去。
        x11.make_override_redirect(window_id)
        self.move_to(OFFSCREEN_X, OFFSCREEN_Y)

    def move_to(self, x: int, y: int) -> None:
        x11 = _shared_x11()
        if x11 is None or self._window_id is None:
            return
        x11.move(self._window_id, x, y)

    def _track(self) -> bool:
        """每 150ms 读一次会话窗口几何和指针位置，更新条的位置与显隐。"""
        x11 = _shared_x11()
        if x11 is None or self._window_id is None:
            return True  # 还没准备好，下个 tick 再试

        session_id = x11.find_window(self._session_title)
        geometry = (
            x11.geometry(hex(session_id)) if session_id is not None else None
        )
        if geometry is None:
            # 会话窗口还没起来或已经关了，藏起来等它出现。
            self._set_visible(False)
            return True

        left, top = bar_position(geometry)
        self._left, self._top = left, top
        pointer = x11.pointer()
        should_show = pointer_over_bar(pointer, geometry, left, top)
        self._set_visible(should_show)
        if should_show:
            self.move_to(left, top)
        return True

    def _set_visible(self, visible: bool) -> None:
        """显隐靠挪进挪出屏幕，而不是 set_visible —— 保住 XID 不被重建。"""
        if visible == self._visible:
            # 状态没变也要纠正位置：WM 会在 set_visible(True) map 之后把 override-
            # redirect 之前的窗口摆回默认位置（多屏大桌面上就是屏幕正中），而
            # _place 里那一次 move_to(OFFSCREEN) 发生在 map 同一帧，会被 WM 覆盖。
            # 此后 _track 每 150ms 都以 should_show=False 调到这里，如果因为状态
            # 没变就直接 return，条就永远卡在屏幕正中、常驻可见。所以隐藏状态下
            # 每次 tick 都重新压回屏幕外，直到会话窗口出现、指针进热区才滑出。
            if not visible:
                self.move_to(OFFSCREEN_X, OFFSCREEN_Y)
            return
        self._visible = visible
        if visible:
            self.move_to(self._left, self._top)
        else:
            self.move_to(OFFSCREEN_X, OFFSCREEN_Y)

