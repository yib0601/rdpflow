"""全屏会话期间的大号连接条。

负责：会话跑到全屏（或铺满多屏）时，在屏幕顶部给出一条看得清、点得中的控制条，
      上面只有两个动作 —— 退出全屏、断开连接。
不负责：会话本身怎么起、FreeRDP 参数怎么拼、何时算"会话结束" —— 那些在 ui / freerdp。

为什么要这一条：FreeRDP 的 X11 客户端把浮条尺寸写死了 ——
``client/X11/xf_floatbar.c`` 里 ``FLOATBAR_HEIGHT`` 26、``FLOATBAR_BUTTON_WIDTH`` 24，
命令行只有 sticky / default / show / position 四个开关，没有任何尺寸参数。1440p 以上
的画面上那三个图标只有指甲盖大小，且贴在屏幕上沿、鼠标不动就缩回去，实际摸不到。

能不能压在全屏会话上，取决于窗口管理器而不是本模块：
- X11 会话（真的 Xorg，或 Xwayland 里的 X11 会话）：窗口可被提到普通窗口之上，
  本控制条启用；
- GNOME Wayland：mutter 把全屏窗口放进独立的层，普通顶层窗口压不上去，此时
  ``session_bar_supported()`` 返回 False，会话继续用 FreeRDP 自带的浮条。

为什么不用 ``wmctrl -e`` 摆位置：被窗口管理器收下的窗口，位置由 WM 说了算。
实测（Fedora 45 / mutter）``wmctrl -e`` 与 ``xdotool windowmove`` 都完全无效，
窗口永远停在 WM 随手摆的角落，unmap 重 map 后还会跳到另一个角落。唯一确定生效
的做法是把窗口改成 override-redirect（``XChangeWindowAttributes`` 设
``CWOverrideRedirect``）—— 改成 overrideredirect 后 WM 不再管理它，``XMoveWindow``
立刻精确到位；mutter 把这类窗口放在 ``META_LAYER_OVERRIDE_REDIRECT`` 层，正好在
全屏会话之上。代价是 WM 也不再管它的叠放/任务栏，那本来也是我们要的。
"""

from __future__ import annotations

import ctypes
import os
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from .i18n import _

# 条本体的尺寸。按"手指能点到"给：按钮 44px 是触摸下限，图标 22px 在 1440p 上
# 也能一眼认出。整条高度比按钮多一圈留白。
# BAR_MARGIN_TOP 取 32 是为了落在 GNOME 顶栏下沿 —— 条压在时间/托盘上就算看得见
# 也挡事。别家 WM 的顶栏更矮，这里会往下多让几像素，不值得为此去读 _NET_WORKAREA。
BAR_WIDTH = 460
BAR_HEIGHT = 60
BAR_MARGIN_TOP = 32
BUTTON_SIZE = 44
ICON_SIZE = 22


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
    """顶部常驻的控制条。

    两个回调都由 ui 提供：``on_restore`` 退出全屏，``on_disconnect`` 结束会话。
    条本身不管会话状态，会话结束由 ui 调 ``close_bar()`` 销毁。
    """

    def __init__(
        self,
        title: str,
        on_restore: Callable[[], None],
        on_disconnect: Callable[[], None],
    ) -> None:
        # 窗口标题同时是"找到自己"的钥匙：GTK4 不对外给 X11 window id，
        # 只能靠一个唯一的窗口标题让 X11 那边反查（见 _locate）。
        self._lookup_title = f"RDPFlow Session Bar {os.getpid()}"
        super().__init__(title=self._lookup_title)
        self._on_restore = on_restore
        self._on_disconnect = on_disconnect
        self._window_id: str | None = None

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
        """显示并把窗口提到全屏会话之上。

        用 ``set_visible`` 而不是 ``present``：present 会抢键盘焦点，而会话刚建立时
        焦点在 xfreerdp 窗口里，抢一下等于吞掉用户第一个按键。
        """
        self.set_visible(True)
        GLib.timeout_add(120, self._locate, 0)

    def close_bar(self) -> None:
        self.destroy()

    def _locate(self, attempt: int) -> bool:
        """等窗口被 WM 收下后找它的 X11 id，找到就提层、去边框、摆位置。"""
        if self._window_id is not None:
            return False
        self._window_id = self._find_window()
        if self._window_id is not None:
            self._place(self._window_id)
            return False
        if attempt < 20:
            GLib.timeout_add(120, self._locate, attempt + 1)
        return False

    def _find_window(self) -> str | None:
        return window_id_for_title(self._lookup_title)

    def _place(self, window_id: str) -> None:
        # 边框不归我们管：GTK 的 set_decorated(False) 已经把 _MOTIF_WM_HINTS 写成
        # decorations=0（实测 0x3,0x1,0x0,0x0,0x0），mutter 据此不加标题栏。
        # 手工再写一次反而会把 flags 写坏，边框又回来 —— 别碰它。
        x, y, width, _height = _monitor_geometry()
        left = x + max(0, (width - BAR_WIDTH) // 2)
        # y 给多少都会被 mutter 夹到顶栏下沿（实测请求 0 / 8 都落回 32），
        # 所以这里只管贴顶，夹多少由 WM 决定，不去猜顶栏高度。
        top = y + BAR_MARGIN_TOP

        x11 = _shared_x11()
        if x11 is None:
            return
        # 顺序要紧：先脱管再摆，反过来的话位置会被 mutter 改回去。
        x11.make_override_redirect(window_id)
        x11.move(window_id, left, top)

