"""自更新链路：下载新版本资产、按分发形态安装、再重启应用。

负责：流式下载发布资产并校验大小、按本次进程的分发形态生成安装命令、
      执行安装或文件替换、给出能重新启动本应用的命令。
不负责：线程调度与任何 GTK 控件 —— 进度通过回调交给 ui，任务在 ui 的后台线程里跑。

网络同样只用标准库 ``urllib``（与 update.py 一致，冻结包里没有 requests）。
下载、执行、重启三处都留了注入点（``opener`` / ``runner`` / ``launcher``），
因此整条链路能在无网络、无 root、无图形会话的 CI 里单测。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import runtime
from .update import Asset, detect_channel

CHUNK_SIZE = 64 * 1024
DOWNLOAD_TIMEOUT = 30.0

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
    return urllib.request.urlopen(request, timeout=timeout)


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
        command = _privileged("rpm", "-Uvh", "--replacepkgs", str(downloaded))
        return UpdatePlan(channel, asset, "package", downloaded, commands=(command,))
    # source / wheel：强制重装 wheel，不动依赖，免得把系统里其它包一起升级。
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
    with tempfile.TemporaryDirectory() as scratch:
        _safe_extract(plan.downloaded, Path(scratch))
        candidates = sorted(Path(scratch).rglob("lib/rdpflow"))
        if not candidates:
            raise InstallError("no lib/rdpflow in portable archive")
        destination = plan.target / "lib" / "rdpflow"
        shutil.rmtree(destination, ignore_errors=True)
        shutil.copytree(candidates[0], destination)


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
