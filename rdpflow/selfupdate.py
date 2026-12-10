"""自更新链路：下载新版本资产、按分发形态安装、再重启应用。

负责：流式下载发布资产并校验大小、按本次进程的分发形态生成安装命令、
      执行安装或文件替换、给出能重新启动本应用的命令。
不负责：线程调度与任何 GTK 控件 —— 进度通过回调交给 ui，任务在 ui 的后台线程里跑。

网络同样只用标准库 ``urllib``（与 update.py 一致，冻结包里没有 requests）。
下载、执行、重启三处都留了注入点（``opener`` / ``runner`` / ``launcher``），
因此整条链路能在无网络、无 root、无图形会话的 CI 里单测。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import site
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import netproxy, runtime
from .update import Asset, detect_channel, is_system_path

CHUNK_SIZE = 64 * 1024
DOWNLOAD_TIMEOUT = 30.0

# pip 不是装 wheel 的前提条件。下面这些报错都只说明这个解释器用不了 pip，换条路
# 就能装成，不该让更新停在原地：Debian/openSUSE 的最小 python3 不带 pip
# （`No module named pip`），系统解释器被 PEP 668 标记时 pip 又会拒绝写 site-packages。
PIP_UNUSABLE_MARKERS = (
    "no module named pip",
    "externally-managed-environment",
    "pip is not installed",
)

Progress = Callable[[int, int], None]
Runner = Callable[[tuple[str, ...]], object]
Launcher = Callable[[list[str], dict[str, str]], object]


class InstallError(RuntimeError):
    """下载或安装没能完成。``detail`` 是给界面拼文案用的原始原因。"""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _opener(url: str, timeout: float):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "RDPFlow-updater", "Accept": "application/octet-stream"},
    )
    return netproxy.open_request(request, timeout)


def download(
    asset: Asset,
    dest_dir: str | Path,
    progress: Progress | None = None,
    opener: Callable[[str, float], object] | None = None,
) -> Path:
    """把 ``asset`` 流式下载到 ``dest_dir``，返回落盘文件。

    ``progress(done, total)`` 每写完一块回调一次；``total`` 优先取 HTTP 的
    Content-Length，其次取 ``asset.size``，都没有时为 0（界面按不确定进度显示）。
    下载中断或长度不符时抛 ``InstallError``，并清掉半成品。
    """
    directory = Path(dest_dir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / Path(asset.name).name
    open_ = opener or _opener
    try:
        response = open_(asset.url, DOWNLOAD_TIMEOUT)
    except Exception as error:  # noqa: BLE001 —— opener 可能抛各种网络异常，统一转成 InstallError
        raise InstallError(str(getattr(error, "reason", error))) from error

    try:
        headers = getattr(response, "headers", None)
        total = 0
        if headers is not None:
            try:
                total = int(headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
        total = total or asset.size or 0
        done = 0
        with target.open("wb") as stream:
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                stream.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
    except (OSError, urllib.error.URLError) as error:
        target.unlink(missing_ok=True)
        raise InstallError(str(getattr(error, "reason", error))) from error
    finally:
        close = getattr(response, "close", None)
        if close is not None:
            close()

    if total and done != total:
        target.unlink(missing_ok=True)
        raise InstallError(f"size mismatch: downloaded {done}, expected {total}")
    return target


def _privileged(*command: str) -> tuple[str, ...]:
    """需要 root 的安装命令：优先 pkexec（有图形授权框），否则退回 sudo -n。"""
    if shutil.which("pkexec"):
        return ("pkexec", *command)
    return ("sudo", "-n", *command)


def pip_available() -> bool:
    """当前解释器里有没有 pip 模块。

    命令行那一层跑的是 ``sys.executable -m pip``，问的必须是同一个解释器 ——
    `/home/x/.local/bin/pip` 存在也好、别的 python 有 pip 也好，都不代表这个能跑。
    """
    return importlib.util.find_spec("pip") is not None


def pip_unusable(detail: str) -> bool:
    """pip 的这条报错是否只说明「没有可用的 pip」，换条路就能装成。"""
    lowered = (detail or "").lower()
    return any(marker in lowered for marker in PIP_UNUSABLE_MARKERS)


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return os.access(path, os.W_OK)


def wheel_site_dir() -> Path:
    """wheel 该解到哪：解释器自己的 site-packages 可写就用它，否则用用户目录。

    与 ``pip`` 的选择一致：写不进系统目录时退到用户 site-packages —— 它本来就在
    ``sys.path`` 上，重启后照样 ``import rdpflow`` 得到新版本，不必改启动方式。
    往系统目录写要 root，那是「用系统包管理器装」该干的事，不该在这里悄悄提权。
    """
    candidates = [Path(sysconfig.get_path("purelib")), Path(site.getusersitepackages())]
    for candidate in candidates:
        if _writable(candidate):
            return candidate
    raise InstallError(
        "no writable site-packages: " + ", ".join(str(item) for item in candidates)
    )


def _wheel_layout(wheel: Path) -> tuple[list[str], str, str]:
    """读 wheel 的目录骨架：顶层导入名、``.dist-info`` 目录名、dist 名。"""
    try:
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
    except (OSError, zipfile.BadZipFile) as error:
        raise InstallError(f"not a readable wheel: {error}") from error
    tops: list[str] = []
    dist_info = ""
    for name in names:
        parts = Path(name).parts
        if not parts:
            continue
        if name.startswith("/") or ".." in parts:
            raise InstallError(f"unsafe wheel member: {name}")
        head = parts[0]
        if head.endswith(".dist-info"):
            dist_info = dist_info or head
        elif head.endswith(".data"):
            continue
        elif head not in tops:
            tops.append(head)
    if not dist_info:
        raise InstallError("wheel without .dist-info")
    dist = dist_info[: -len(".dist-info")].rsplit("-", 1)[0]
    return tops, dist_info, dist


def _clear_previous(target: Path, tops: list[str], dist: str) -> None:
    """删掉上一版留下的模块与 dist-info。

    wheel 里的文件清单就是最终状态：留下上一版有、这一版没有的文件，等于让新代码
    ``import`` 到已经删掉的模块，而这个错误要到用户点某个菜单才炸出来。
    """
    for name in tops:
        victim = target / name
        if victim.is_dir() and not victim.is_symlink():
            shutil.rmtree(victim, ignore_errors=True)
        elif victim.exists() or victim.is_symlink():
            victim.unlink(missing_ok=True)
    for entry in target.glob("*.dist-info"):
        stem = entry.name[: -len(".dist-info")].rsplit("-", 1)[0]
        if stem.replace("-", "_") == dist.replace("-", "_"):
            shutil.rmtree(entry, ignore_errors=True)


def install_wheel(wheel: Path, destination: str | Path | None = None) -> Path:
    """不经过 pip，把 wheel 当 zip 解进 site-packages，返回落盘目录。

    纯 Python 的 wheel 解出来的结果与 ``pip install --force-reinstall --no-deps``
    一致：顶层模块目录 + ``.dist-info``。因此这一条不需要任何外部程序，也不需要
    联网装 pip，是最不容易被环境卡住的安装方式。

    只处理导入需要的部分：顶层模块、``.dist-info``、以及 ``.data/purelib``、
    ``.data/platlib``（在 wheel 里它们的内容就是相对 site-packages 的）。``.data``
    的其余子目录不处理 —— 启动靠 ``python -m rdpflow``，不需要 console script，
    头文件与系统数据目录本应用也不写。
    """
    target = Path(destination) if destination is not None else wheel_site_dir()
    tops, dist_info, dist = _wheel_layout(wheel)
    target.mkdir(parents=True, exist_ok=True)
    _clear_previous(target, tops, dist)
    try:
        with zipfile.ZipFile(wheel) as archive:
            for member in archive.infolist():
                parts = Path(member.filename).parts
                if not parts:
                    continue
                if parts[0].endswith(".data"):
                    if len(parts) < 3 or parts[1] not in ("purelib", "platlib"):
                        continue
                    parts = parts[2:]
                destination_path = target.joinpath(*parts)
                if member.is_dir():
                    destination_path.mkdir(parents=True, exist_ok=True)
                    continue
                destination_path.parent.mkdir(parents=True, exist_ok=True)
                destination_path.write_bytes(archive.read(member))
                mode = (member.external_attr >> 16) & 0o777
                if mode:
                    destination_path.chmod(mode)
    except (OSError, zipfile.BadZipFile) as error:
        raise InstallError(f"unpacking wheel failed: {error}") from error
    if not (target / dist_info).is_dir():
        raise InstallError(f"incomplete wheel: missing {dist_info}")
    return target


@dataclass(frozen=True)
class UpdatePlan:
    """一次更新的执行方案。``kind`` 决定 ``execute`` 怎么落地。"""

    channel: str
    asset: Asset
    kind: str  # appimage | portable | package | flatpak | installer | wheel
    downloaded: Path
    target: Path | None = None
    commands: tuple[tuple[str, ...], ...] = ()

    @property
    def restarts_installer(self) -> bool:
        """Windows 安装包会由 Inno Setup 自行拉起应用，UI 不必再启一份。"""
        return self.kind == "installer"


def portable_root() -> Path:
    """便携包的根目录（含 lib/ 与 bin/）。从 runtime.py 的位置反推。"""
    # runtime.py -> rdpflow/ -> lib/ -> <root>
    return Path(runtime.__file__).resolve().parent.parent.parent


# rpm 6 起，默认策略是 `_pkgverify_level all`：连本地 `rpm -Uvh` 都拒绝未签名的包，
# 报「软件包未核验：没有签名」并以状态码 2 退出。本项目的 CI 不签名，发布出去的
# 每个 rpm 签名位都是空的，所以更新时内联的 `rpm -Uvh` 必然失败。补 `--nosignature`
# 只在「包里本来就没有签名可校验」时才允许，签过名的包仍照常校验。
RPM_SIGNATURE_TAGS = ("RSAHEADER", "SIGPGP", "SIGGPG", "DSAHEADER")
RPM_SIGNATURE_QUERY = "".join(f"[%{{{tag}:pgpsig}}]" for tag in RPM_SIGNATURE_TAGS)


def rpm_signatures(package: Path) -> tuple[str, ...] | None:
    """包里带哪几种 OpenPGP 签名；``None`` 表示判断不了（查不到或 rpm 读不开）。

    ``[%{tag:pgpsig}]`` 的方括号只输出实际存在的签名，因此未签名的包拿到空串。
    判断不了时按「有签名」处理：老版本 rpm 默认不强制验签，收紧不会让更新失败，
    放松却等于让一个可能被篡改的包过关。
    """
    try:
        result = subprocess.run(
            ("rpm", "-qp", "--qf", RPM_SIGNATURE_QUERY, str(package)),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return None
    if result.returncode:
        return None
    return tuple(line.strip() for line in (result.stdout or "").splitlines() if line.strip())


def make_plan(
    asset: Asset,
    channel: str | None,
    downloaded: Path,
    appimage_path: str | None = None,
) -> UpdatePlan:
    """按渠道与资产形态生成安装方案。

    AppImage 与便携包是「替换文件」，没有系统级命令；deb/rpm/flatpak/wheel 走包管理；
    Windows 安装包交给 Inno Setup 静默安装并自行重启。
    """
    channel = (channel or detect_channel()).lower()
    if channel == "appimage":
        # 运行时替换掉当前 AppImage：Linux 允许覆盖正在执行的文件，当前进程继续用旧的，
        # 重启时自然加载新文件。下一次检查更新也还是同一个路径。
        current = appimage_path or os.environ.get("APPIMAGE") or str(downloaded)
        return UpdatePlan(channel, asset, "appimage", downloaded, target=Path(current))
    if channel == "portable":
        return UpdatePlan(channel, asset, "portable", downloaded, target=portable_root())
    if channel == "windows":
        command = (
            str(downloaded),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/RESTARTAPPLICATIONS",
            "/CLOSEAPPLICATIONS",
        )
        return UpdatePlan(channel, asset, "installer", downloaded, commands=(command,))
    if channel == "flatpak":
        command = (
            "flatpak",
            "install",
            "--user",
            "--noninteractive",
            "--reinstall",
            str(downloaded),
        )
        return UpdatePlan(channel, asset, "flatpak", downloaded, commands=(command,))
    if channel == "deb":
        command = _privileged("dpkg", "-i", str(downloaded))
        return UpdatePlan(channel, asset, "package", downloaded, commands=(command,))
    if channel == "rpm":
        flags = ["-Uvh", "--replacepkgs"]
        # 只在包确实没有签名可用时才跳过验签；有签名（哪怕密钥不在本机）就让 rpm
        # 自己报错，那才是真的不该装。
        if rpm_signatures(downloaded) == ():
            flags.append("--nosignature")
        command = _privileged("rpm", *flags, str(downloaded))
        return UpdatePlan(channel, asset, "package", downloaded, commands=(command,))
    # source / wheel：强制重装 wheel，不动依赖，免得把系统里其它包一起升级。
    # 这条命令只是首选途径：解释器里没有 pip 时 ``execute`` 会改成直接解 wheel。
    command = (
        sys.executable,
        "-m",
        "pip",
        "install",
        "--force-reinstall",
        "--no-deps",
        str(downloaded),
    )
    return UpdatePlan(channel, asset, "wheel", downloaded, commands=(command,))


def _safe_extract(archive: Path, dest: Path) -> None:
    """解 tar.gz，拒绝绝对路径、``..`` 与链接成员，防止恶意资产越界写盘。"""
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            parts = Path(member.name).parts
            if member.name.startswith("/") or ".." in parts or member.issym() or member.islnk():
                raise InstallError(f"unsafe archive member: {member.name}")
        tar.extractall(dest)


def _apply_portable(plan: UpdatePlan) -> None:
    """用新包里的 lib/rdpflow 覆盖当前便携包的源码与资源。

    bin/rdpflow 启动器是通用的（只负责把 lib/ 挂进 sys.path），无需替换；
    只覆盖 lib 就能让重启后的进程加载新版本。
    """
    if plan.target is None:
        raise InstallError("portable target missing")
    # 便携包只该覆盖解开的 <root>/lib/rdpflow。target 落在 /usr 这类系统前缀下，
    # 说明渠道判错了（或有人手工拼了方案）：把它交给 rmtree + copytree，非 root 会
    # 报一个看不出所以然的 EACCES，root 则会绕过包管理器覆盖系统文件。
    if is_system_path(str(plan.target)):
        raise InstallError(f"refusing to overwrite system-managed install at {plan.target}")
    with tempfile.TemporaryDirectory() as scratch:
        _safe_extract(plan.downloaded, Path(scratch))
        candidates = sorted(Path(scratch).rglob("lib/rdpflow"))
        if not candidates:
            raise InstallError("no lib/rdpflow in portable archive")
        destination = plan.target / "lib" / "rdpflow"
        shutil.rmtree(destination, ignore_errors=True)
        shutil.copytree(candidates[0], destination)


def _install_wheel(plan: UpdatePlan, runner: Runner | None = None) -> None:
    """装 wheel：pip 能跑就用 pip，跑不了就直接解压 —— 结果等价，不依赖外部工具。

    降级只发生在「pip 本身不可用」这一种情况：pip 报的是包的问题（依赖、文件损坏）
    时照原样抛给界面，那才是用户需要看到的根因。
    """
    command = plan.commands[0] if plan.commands else ()
    if runner is not None:
        # 注入了 runner 就是「只算命令、不真装」，测试与界面预览都走这条路。
        if not command:
            raise InstallError("wheel install command missing")
        runner(command)
        return
    if command and pip_available():
        try:
            _run(command)
            return
        except InstallError as error:
            if not pip_unusable(error.detail):
                raise
    install_wheel(plan.downloaded)


def execute(plan: UpdatePlan, runner: Runner | None = None) -> None:
    """执行安装。``runner(command)`` 可注入以在测试里替代 ``subprocess.run``。"""
    if plan.kind == "appimage":
        if plan.target is None:
            raise InstallError("appimage target missing")
        # 下载落在临时目录，可能与 AppImage 本体不在同一分区；os.replace 跨设备会
        # 抛 EXDEV。先复制到目标同目录的暂存文件，再原子替换，两处都保证可执行位。
        plan.downloaded.chmod(0o755)
        staged = plan.target.with_name(plan.target.name + ".new")
        shutil.copy2(plan.downloaded, staged)
        staged.chmod(0o755)
        os.replace(staged, plan.target)
        return
    if plan.kind == "portable":
        _apply_portable(plan)
        return
    if plan.kind == "wheel":
        _install_wheel(plan, runner)
        return

    run = runner or _run
    for command in plan.commands:
        run(command)


def _tail(text: str, limit: int = 2000) -> str:
    """只留命令输出的末尾 —— 包管理器的有效报错总在最后几行。"""
    return text if len(text) <= limit else "…" + text[-limit:]


def _run(command: tuple[str, ...]) -> None:
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        # pip/dpkg/rpm 的诊断信息在 stderr；只报退出码会让界面和日志都失去根因。
        detail = (result.stderr or result.stdout or "").strip()
        label = f"{Path(command[0]).name} exited with status {result.returncode}"
        raise InstallError(f"{label}: {_tail(detail)}" if detail else label)


def restart_command(plan: UpdatePlan) -> tuple[list[str], dict[str, str]]:
    """给出重启命令与环境。

    AppImage 直接起新文件；冻结的 Windows exe 起自身；其余用 ``python -m rdpflow``，
    并把当前包所在的 lib/ 放进 PYTHONPATH —— 这样源码运行、系统包与便携包共用一条
    命令，便携包也不必知道自己的启动脚本在哪。
    """
    env = dict(os.environ)
    if plan.kind == "appimage" and plan.target is not None:
        return [str(plan.target)], env
    if runtime.IS_WINDOWS:
        return [sys.executable], env
    package_parent = Path(runtime.__file__).resolve().parent.parent
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(package_parent), env.get("PYTHONPATH", "")) if part
    )
    return [sys.executable, "-m", "rdpflow"], env


def restart(plan: UpdatePlan, launcher: Launcher | None = None) -> None:
    """拉起新进程。调用方随后应退出当前应用。"""
    command, env = restart_command(plan)
    (launcher or _popen)(command, env)


def _popen(command: list[str], env: dict[str, str]) -> None:
    # start_new_session 让新进程脱离当前进程组，主进程退出时不会被一起带走。
    subprocess.Popen(command, env=env, cwd=os.getcwd(), start_new_session=True)
