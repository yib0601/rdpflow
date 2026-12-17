from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from . import runtime

from .i18n import _
from .models import WINDOW_FIT_CLIENT, WINDOW_FIT_SERVER, Connection, resolve_desktop_scale


class FreeRDPError(RuntimeError):
    pass


# 会话进程的环境变量标记。FreeRDP 的命令行只有 ``/args-from:fd:N``，目标地址和
# 连接名都不在 argv 里，所以"上次没退干净的那一条"没法靠 pgrep 认领；只能在子进程
# 环境里打一个记号，靠 /proc/<pid>/environ 找回来。
SESSION_ENV = "RDPFLOW_SESSION"

# 断开时留给 FreeRDP 的退场时间。SIGTERM 之后它要拆通道、向服务端发断开、关文件
# 句柄，实测 70ms 就退完；而**服务端要靠这次断开把会话释放掉**。客户端被 SIGKILL
# 掐死时，Windows 的 LogonUI 会留在"锁屏 → 欢迎"的过渡态里，下一次连这个会话就
# 一直卡在那一帧（rdpflow 连 Windows 时"第一次连卡住、断开重连就好"就是这么来的）。
# 服务端判定旧连接失效要几十秒，客户端这边多等 5 秒没有任何代价。
STOP_GRACE_SECONDS = 5.0

# 清理残留会话时，等它自己退出的时间；超时才补 SIGKILL。
REAP_GRACE_SECONDS = 2.0


def _spawn_flags() -> int:
    """Windows 上不要把子进程的控制台窗口显示出来。

    实测 MSYS2 的 wfreerdp.exe 是 CUI 子系统（PE Subsystem=3），从 GUI 父进程
    启动时会带出一个黑色控制台窗口盖在有会话画面上。CREATE_NO_WINDOW 抑制它，
    且不影响它的 stdout 重定向（我们用管道读日志）。
    """
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return subprocess.CREATE_NO_WINDOW
    return 0


def find_freerdp() -> str:
    """按「显式指定 → 随包安装 → PATH」的顺序决定用哪个 FreeRDP。

    随包安装的定制客户端（``/opt/freerdp-floatbar``）排在 PATH 之前：用户装了
    那个包就是要用它的连接栏，让他再去写环境变量才算生效是多余的。PATH 只作
    兜底，覆盖"系统包管理器装的 freerdp"这种最常见情况。
    """
    override = os.environ.get("RDPFLOW_FREERDP")
    if override:
        resolved = shutil.which(override) or (
            override if Path(override).is_file() else None
        )
        if not resolved:
            raise FreeRDPError(
                _("找不到 RDPFLOW_FREERDP 指定的程序：{path}").format(path=override)
            )
        return resolved
    packaged = runtime.freerdp_preferred_paths()
    if packaged:
        return packaged[0]
    for candidate in runtime.freerdp_candidates():
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise FreeRDPError(
        _("未找到 FreeRDP，{hint}").format(hint=install_hint())
    )


def install_hint() -> str:
    """FreeRDP 缺失时该去装什么。

    「可执行文件叫什么」与「装哪个包」是同一台机器上的同一份知识，所以两者一起放在
    本模块：runtime 只回答平台事实，不写需要翻译的用户文案。
    """
    if runtime.IS_WINDOWS:
        return _("请把 wfreerdp.exe 放进 PATH，或用 RDPFLOW_FREERDP 指定它的完整路径")
    return _("请安装 rdpflow-freerdp-floatbar（定制客户端装到 /opt/freerdp-floatbar）")


def freerdp_version(executable: str | None = None) -> str:
    executable = executable or find_freerdp()
    try:
        result = subprocess.run(
            [executable, "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise FreeRDPError(str(error)) from error
    output = (result.stdout or result.stderr).strip()
    return output.splitlines()[0] if output else _("版本未知")


def window_title(connection: Connection) -> str:
    """会话窗口的标题，也是"在窗口列表里找回这个会话"的唯一凭据。"""
    return f"RDPFlow - {connection.name}"


# 定制客户端在 create_floatbar() 里写进二进制的构建标记。原版 FreeRDP、以及打了旧
# 补丁的定制版都没有它 —— 而"主包已升级、客户端还是旧版"正是 200% 缩放下
# XCreateBitmapFromData 越界段错误的来源，光看 --version 两版都是 3.33.1，分不出来。
FLOATBAR_STAMP_PREFIX = "rdpflow-floatbar-stamp:"


def floatbar_stamp(executable: str | None = None) -> str | None:
    """读出定制客户端的 build stamp；不是定制客户端（或读不到）时返回 None。"""
    executable = executable or find_freerdp()
    try:
        data = Path(executable).read_bytes()
    except OSError:
        return None
    marker = FLOATBAR_STAMP_PREFIX.encode()
    index = data.find(marker)
    if index < 0:
        return None
    tail = data[index : index + 64].split(b"\x00", 1)[0]
    return tail.decode("ascii", "replace")


# 会话收场的四种来历。界面按它选提示语，日志按它写"谁先松的手"。
EXIT_USER = "user"
EXIT_SERVER = "server"
EXIT_CRASHED = "crashed"
EXIT_FAILED = "failed"

# 判断退出原因只看末尾这么多行：FreeRDP 收到断开原因后立刻就把这几行打出来，
# 而前面几千行是逐帧的 gfx/音频告警，留着只会把信号挤掉。
EXIT_TAIL_LINES = 200

# 服务端结束会话时 FreeRDP 打印的断开原因（rdp_set_error_info）。
SERVER_DISCONNECT_MARKERS = (
    "ERRINFO_RPC_INITIATED_DISCONNECT",
    "ERRINFO_DISCONNECTED_BY_OTHER_CONNECTION",
    "ERRINFO_LOGOFF_BY_USER",
)

# 客户端自己收场的痕迹。ERRCONNECT_CONNECT_CANCELLED 是"连接上下文被中止"的
# 通用收尾，xfreerdp 正常退出也会打；窗口先失效说明停的是客户端这一侧
# （点了连接栏的 CLOSE、关了会话窗口，或收到 SIGTERM）。
CLIENT_DISCONNECT_MARKERS = (
    "ERRCONNECT_CONNECT_CANCELLED",
    "xf_Pointer: Invalid window",
)

# 这两个非零码一直按"正常收场"处理，不升级成报错 —— 分类要沿用同一份判断，
# 否则会把以前静默结束的会话变成红字提示。
QUIET_EXIT_CODES = (11, 145)


def classify_exit(
    code: int, stop_requested: bool, recent_output: Iterable[str] = ()
) -> str:
    """一次会话是被谁结束的。

    只看退出码分不清"用户点断开"和"服务端把人踢了"：两者都是 0，日志里也都有
    一行 ``ERRCONNECT_CONNECT_CANCELLED``。差别在最后几行 —— 服务端侧会带一条
    ``ERRINFO_*`` 断开原因，客户端侧只有窗口销毁的痕迹。把 0 一律当成功会漏报
    "被踢"，把 0 一律当失败又会在每次主动断开时弹错，所以按证据顺序判：
    负退出码（信号）→ 本进程请求的断开 → 日志里的服务端原因 → 客户端收场。
    """
    if code < 0:
        return EXIT_CRASHED
    if stop_requested:
        return EXIT_USER
    # 服务端原因优先于客户端痕迹，与行序无关：ERRCONNECT_CONNECT_CANCELLED 是
    # 每条会话的收尾，被踢的会话也有它，只看"最后一行"会把服务端断开读成本机断开。
    lines = list(recent_output)
    if any(marker in line for line in lines for marker in SERVER_DISCONNECT_MARKERS):
        return EXIT_SERVER
    if any(marker in line for line in lines for marker in CLIENT_DISCONNECT_MARKERS):
        return EXIT_USER
    if code == 0 or code in QUIET_EXIT_CODES:
        return EXIT_USER
    return EXIT_FAILED


def _session_environment(connection_id: str) -> dict[str, str]:
    """给子进程的环境，额外带上"这条会话属于哪个连接"。"""
    environment = dict(os.environ)
    environment[SESSION_ENV] = connection_id
    return environment


def _send_signal(pid: int, number: int) -> None:
    try:
        os.kill(pid, number)
    except (ProcessLookupError, PermissionError):
        pass


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def stale_session_pids(connection_id: str) -> list[int]:
    """列出属于这条连接、但已经没人管的 FreeRDP 进程。

    ``/proc/<pid>/environ`` 只有同用户可读，正好把清理面收窄到"自己的残留"；
    会话进程是我们自己起的，标记一定带得上。
    """
    if runtime.IS_WINDOWS:
        return []
    marker = f"{SESSION_ENV}={connection_id}".encode()
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return []
    pids: list[int] = []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            environ = (entry / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if marker in environ:
            pids.append(int(entry.name))
    return pids


def reap_stale_sessions(connection_id: str, timeout: float = REAP_GRACE_SECONDS) -> int:
    """把上一条同连接没退干净的会话收掉，返回收掉几个。

    必须发生在建连之前：服务端还认为旧连接活着时，新连接会被它当成一次"接管"
    去抢会话，Windows 的登录界面就卡在过渡态。等用户去任务管理器手动杀进程，
    等于把这个问题丢回给用户。
    """
    pids = stale_session_pids(connection_id)
    if not pids:
        return 0
    for pid in pids:
        _send_signal(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    remaining = pids
    while remaining and time.monotonic() < deadline:
        time.sleep(0.05)
        remaining = [pid for pid in remaining if _process_alive(pid)]
    for pid in remaining:
        _send_signal(pid, signal.SIGKILL)
    return len(pids)


def build_arguments(
    connection: Connection,
    password: str | None,
    screen: tuple[int, int] | None = None,
    scale_factor: int = 1,
    session_bar: bool = False,
) -> list[str]:
    """拼 FreeRDP 参数。

    screen / scale_factor 是本机显示器信息，只用来把"自动"画布算成具体尺寸；
    显式给了分辨率（如 2560x1440）时它们不参与，参数与本机屏幕无关。

    session_bar 参数保留以兼容调用方，但从 0.3.14 起不再绘制自绘连接条：
    自绘条是独立 Gtk 窗口，全屏下与 xfreerdp 的鼠标抓取无法共存（抓则按钮
    点不到、不抓则整个远程窗口点不到），已弃用。连接栏统一交给 FreeRDP 原生
    floatbar——它与 xfreerdp 同进程，事件在转发远程前被拦截，抓取态下按钮
    照样可点，这正是 mstsc 的实现方式。
    """
    errors = connection.validate()
    if errors:
        raise FreeRDPError("；".join(errors.values()))

    width, height = connection.canvas(screen, scale_factor)
    arguments = [
        f"/v:{connection.endpoint}",
        f"/port:{connection.port}",
        f"/size:{width}x{height}",
        f"/t:{window_title(connection)}",
        "/gfx",
        f"/cert:{connection.certificate_mode}",
    ]
    if connection.username:
        arguments.append(f"/u:{connection.username}")
    if connection.domain:
        arguments.append(f"/d:{connection.domain}")
    if password is not None:
        arguments.append(f"/p:{password}")

    if connection.display_mode == "fullscreen":
        arguments.append("/f")
    elif connection.display_mode == "monitors":
        arguments.append("/multimon")
    # 窗口适配只认一个字段，因此这里一次最多带一个开关：FreeRDP 把这两个选项
    # 当互斥项，同时下发会直接拒绝启动：
    #   [ERROR] [parse_smart_sizing_options]: Smart sizing and dynamic resolution
    #   are mutually exclusive options
    # client（智能缩放）只做客户端侧缩放，任何服务端都兑现；
    # server（动态分辨率）要服务端接受 DisplayControl 重设尺寸，gnome-remote-desktop
    # 之类绑死物理显示器的实现会无视它（实测请求 /size:1392x784，服务端回
    # ResetGraphics 1920x1080），窗口一放大就只剩左上角一块画面。
    if connection.window_fit == WINDOW_FIT_CLIENT:
        arguments.append("/smart-sizing:on")
    elif connection.window_fit == WINDOW_FIT_SERVER:
        arguments.append("+dynamic-resolution")
    # 远程 Windows 端自己的桌面缩放（DPI）。auto 时按本机缩放折算，
    # 让远程字号与本地观感一致 —— 高分屏上远程字小一半，主因就是这里没下发。
    desktop_scale = resolve_desktop_scale(connection.desktop_scale, scale_factor)
    if desktop_scale:
        arguments.append(f"/scale-desktop:{desktop_scale}")
    if connection.fullscreen_bar:
        # 统一用 FreeRDP 原生 floatbar：贴会话窗口顶部，与 xfreerdp 同进程，
        # 事件在转发远程前被拦截，抓取态下按钮依然可点；绝不再关鼠标抓取，
        # 否则远程窗口整个收不到点击（0.3.10-0.3.13 的回归根因）。
        # show:fullscreen 而非 show:always：窗口模式（非全屏）下不显示连接栏。
        #
        # sticky:off + default:hidden：连接栏平时收起，鼠标碰到屏幕顶端才滑出，
        # 移开约 0.4 秒后自动收回；条上的固定按钮（图钉）让它在本次会话里常驻。
        # 上游的 hover 显隐靠 core MotionNotify，全屏抓指针后可能收不到，所以定制
        # 客户端另外从 XI2 的 root 坐标喂位置，并把 1px 步进换成带缓动的整段滑动
        # （见 dev-tools/freerdp-floatbar/floatbar.patch）。
        arguments.append("/floatbar:sticky:off,default:hidden,show:fullscreen,position:center")
    if connection.clipboard:
        arguments.append("+clipboard")
    if connection.audio_mode != "none":
        arguments.append(f"/audio-mode:{connection.audio_mode}")
    # 音频输入与音频输出是两条独立通道：/audio-mode 只管远程声音往哪播，
    # 远程 Windows 能不能看到「远程音频输入」这台录音设备只看有没有 /microphone。
    # 不下发这一项时，远程「设置 → 系统 → 声音 → 输入」里就是"无法找到输入设备"。
    # 没选设备时保持裸 /microphone：FreeRDP 自己按可用后端依次尝试
    # （Linux: pulse → oss → alsa，Windows: winmm），用系统默认输入源，且本机
    # 一个录音设备都没有时它只记一行日志、不注册通道，会话照常建立。
    # 选了设备就显式走 pulse 后端：audin 的 dev: 参数就是输入源名称，
    # 由 libpulse 按名字连接（PipeWire 的 pulse 兼容层同样认）。Windows 的
    # winmm 后端固定用 WAVE_MAPPER、忽略 dev，所以只在 Linux 下发。
    if connection.microphone:
        if connection.microphone_device and sys.platform.startswith("linux"):
            arguments.append(
                f"/microphone:sys:pulse,dev:{connection.microphone_device}"
            )
        else:
            arguments.append("/microphone")
    if connection.wallpaper:
        arguments.append("+wallpaper")
    else:
        arguments.append("-wallpaper")
    if connection.auto_reconnect:
        arguments.extend(["+auto-reconnect", "/auto-reconnect-max-retries:5"])

    if connection.quality == "performance":
        arguments.extend(["/bpp:16", "-themes", "/compression-level:2"])
    elif connection.quality == "quality":
        arguments.extend(["/jpeg-quality:95", "/bpp:32"])
    elif connection.quality == "compatibility":
        arguments.extend(["-gfx", "/gdi:sw", "/bpp:16", "-themes", "-aero", "-wallpaper"])
    else:
        arguments.append("/bpp:32")

    if connection.shared_folder:
        folder = str(Path(connection.shared_folder).expanduser())
        if not Path(folder).is_dir():
            raise FreeRDPError(_("共享目录不存在：{path}").format(path=folder))
        arguments.append(f"/drive:{connection.share_name},{folder}")

    if connection.gateway_host:
        gateway_host = connection.gateway_host
        if ":" in gateway_host and not gateway_host.startswith("["):
            gateway_host = f"[{gateway_host}]"
        gateway = [
            f"/gateway:g:{gateway_host}:{connection.gateway_port}",
        ]
        gateway_username = connection.gateway_username or connection.username
        gateway_domain = connection.gateway_domain or connection.domain
        if gateway_username:
            gateway.append(f"u:{gateway_username}")
        if gateway_domain:
            gateway.append(f"d:{gateway_domain}")
        if password is not None:
            gateway.append(f"p:{password}")
        gateway.append("type:auto")
        arguments.append(",".join(gateway))

    if any("\n" in argument or "\r" in argument for argument in arguments):
        raise FreeRDPError(_("连接参数不能包含换行符"))
    return arguments


@dataclass
class SessionHandle:
    process: subprocess.Popen[str]
    connection: Connection
    stop_requested: bool = False
    reaped: int = 0
    # 采集线程顺手留下的末尾输出，退出后交给 classify_exit 判断"谁先松的手"。
    recent_output: deque[str] = field(
        default_factory=lambda: deque(maxlen=EXIT_TAIL_LINES)
    )

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    def stop(
        self,
        timeout: float = STOP_GRACE_SECONDS,
        on_forced: Callable[[], None] | None = None,
    ) -> None:
        """让 FreeRDP 自己退场；超时才强制结束。

        on_forced 在"没等到它自己退、只能 kill"时调用 —— 这个状态值得说给用户看，
        因为被掐死的会话有概率让服务端把下一次连接卡在登录界面。
        """
        if not self.running:
            return
        self.stop_requested = True
        try:
            self.process.terminate()
        except ProcessLookupError:
            return

        def enforce_timeout() -> None:
            try:
                self.process.wait(timeout=timeout)
                return
            except subprocess.TimeoutExpired:
                pass
            try:
                self.process.kill()
            except ProcessLookupError:
                return
            if on_forced is not None:
                on_forced()

        threading.Thread(target=enforce_timeout, name="rdpflow-stop", daemon=True).start()


class FreeRDPLauncher:
    def __init__(self, executable: str | None = None) -> None:
        self.executable = executable or find_freerdp()

    def launch(
        self,
        connection: Connection,
        password: str | None,
        on_output: Callable[[str], None],
        on_exit: Callable[[int], None],
        screen: tuple[int, int] | None = None,
        scale_factor: int = 1,
        session_bar: bool = False,
    ) -> SessionHandle:
        arguments = build_arguments(
            connection, password, screen, scale_factor, session_bar
        )
        reaped = reap_stale_sessions(connection.id)
        if runtime.handoff_mode() == "fd":
            process = self._spawn_with_fd(arguments, connection.id)
        else:
            process = self._spawn_with_file(arguments, connection.id)

        recent: deque[str] = deque(maxlen=EXIT_TAIL_LINES)

        def collect() -> None:
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    text = line.rstrip("\n")
                    recent.append(text)
                    on_output(text)
            finally:
                process.stdout.close()
                on_exit(process.wait())

        handle = SessionHandle(
            process=process,
            connection=connection,
            reaped=reaped,
            recent_output=recent,
        )
        threading.Thread(target=collect, name="rdpflow-session", daemon=True).start()
        return handle

    def _spawn_with_fd(self, arguments: list[str], session_id: str) -> subprocess.Popen[str]:
        """POSIX：匿名管道 + /args-from:fd:<n>，密码不落盘、不进 argv。"""
        read_fd, write_fd = os.pipe()
        try:
            process = subprocess.Popen(
                [self.executable, f"/args-from:fd:{read_fd}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                pass_fds=(read_fd,),
                close_fds=True,
                env=_session_environment(session_id),
                creationflags=_spawn_flags(),
            )
        except OSError as error:
            os.close(read_fd)
            os.close(write_fd)
            raise FreeRDPError(_("无法启动 FreeRDP：{error}").format(error=error)) from error
        os.close(read_fd)
        try:
            with os.fdopen(write_fd, "w", encoding="utf-8") as pipe:
                pipe.write("\n".join(arguments) + "\n")
        except (OSError, BrokenPipeError) as error:
            process.terminate()
            raise FreeRDPError(_("无法传递连接参数：{error}").format(error=error)) from error
        return process

    def _spawn_with_file(self, arguments: list[str], session_id: str) -> subprocess.Popen[str]:
        """Windows：写 0600 临时文件 + /args-from:file:<path>，进程退出即删。

        Windows 的 CreateProcess 会重排 fd 编号，FreeRDP 的 fd: 通道拿不到我们
        写端，所以只能落盘。文件放在 %LOCALAPPDATA%\\rdpflow\\run 下而不是 %TEMP%
        共享根目录，靠目录继承的 ACL 把可读面收窄到当前用户。
        """
        import tempfile

        directory = runtime.secret_dir()
        directory.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(arguments) + "\n"
        try:
            descriptor, name = tempfile.mkstemp(
                prefix="args-", suffix=".txt", dir=directory
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
        except OSError as error:
            raise FreeRDPError(_("无法写入连接参数文件：{error}").format(error=error)) from error
        path = Path(name)
        try:
            process = subprocess.Popen(
                [self.executable, f"/args-from:file:{path}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                close_fds=True,
                env=_session_environment(session_id),
                creationflags=_spawn_flags(),
            )
        except OSError as error:
            _unlink_quietly(path)
            raise FreeRDPError(_("无法启动 FreeRDP：{error}").format(error=error)) from error
        # 解析发生在子进程启动的瞬间；留一个短命看门狗，进程一退就擦掉。
        threading.Thread(
            target=_erase_after_exit, args=(path, process), name="rdpflow-args", daemon=True
        ).start()
        return process


def _erase_after_exit(path: Path, process: subprocess.Popen[str]) -> None:
    try:
        process.wait()
    except Exception:
        pass
    _unlink_quietly(path)


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass
