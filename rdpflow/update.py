"""检查更新这件事：问一次 GitHub Releases，说清"有没有新版本、新版本该下哪个包"。

负责：拼查询地址、发一次带超时的 HTTP 请求、把响应解析成 ``Release``、
      比较版本号、按本次进程的分发形态与架构挑出最该下载的资产。
不负责：线程调度、任何 GTK 控件、界面文案的排版 —— 线程与呈现都在 ui。

为什么单独一层：这条链路有三个各自独立的判断（版本比较、资产匹配、网络降级），
每一个都值得单测，而它们与 GTK 一点关系都没有。塞进 ui 就只能靠开窗口去验，
CI 里没有图形会话，等于没有测试。

网络只用标准库 ``urllib``：Windows 的 PyInstaller 包里没有 requests，而多带一个
纯 Python 依赖只为发一个 GET 请求，不值当。
"""

from __future__ import annotations

import json
import os
import platform
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from . import netproxy
from .i18n import _

API_ROOT = "https://api.github.com/repos/yib0601/rdpflow/releases"
PROJECT_URL = "https://github.com/yib0601/rdpflow"
# 没有 User-Agent 时 GitHub API 直接回 403；带项目名也让服务端日志能认出调用方。
USER_AGENT = "RDPFlow-update-check"
DEFAULT_TIMEOUT = 6.0

# 版本号的比较目标：任意形态的 "1.2.3"，允许前缀 v 与后缀 +build / -rc1 之类。
_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")


# 校验和/签名/说明文件不该被当成安装包推荐给用户。
SKIP_SUFFIXES = (".sha256", ".sha512", ".asc", ".sig", ".txt")

# 系统包安装的位置：RPM 把包放进 /usr/libexec/rdpflow，deb 放进 /usr/lib/rdpflow，
# 都不在 site-packages 下。只按 site-packages 判断会把这些安装认成源码树，进而推荐
# wheel —— Debian/openSUSE 的最小 python3 连 pip 都没有，点「立即更新」会死在
# `No module named pip`，而用户本来只需要一个 .rpm/.deb。
SYSTEM_PREFIXES = ("/usr/libexec", "/usr/lib", "/usr/lib64", "/usr/share")
# 便携包的根目录也不会是系统根本身：deb 的 /usr/lib/rdpflow 往上两级正好落在 /usr。
SYSTEM_ROOTS = frozenset({"/", "/usr"})

# /etc/os-release 里属于 rpm 系的 ID；认不出来的一律按 deb 处理，猜错等于让用户
# 拿 rpm 命令去装 deb。
RPM_OS_IDS = frozenset(
    {
        "fedora",
        "rhel",
        "centos",
        "rocky",
        "almalinux",
        "ol",
        "oracle",
        "amzn",
        "opensuse",
        "opensuse-leap",
        "opensuse-tumbleweed",
        "suse",
        "sles",
        "mageia",
    }
)

# 各架构在资产名里可能出现的样子。发布页上同一渠道按架构分文件，推荐错架构
# 等于让用户下载一个装不上的包，所以这里既要认得出自己的，也要认得出别人的。
# 同一条发布线上并存多种形态，光靠正向 token 会串台：Linux 便携版会挑到 Windows 的
# portable.zip，源码运行会挑到某个 exe。这里按渠道排除明显不属于它的资产。
_CHANNEL_EXCLUDES = {
    "portable": ("windows", ".zip", ".exe"),
    "source": ("windows", ".exe", ".zip", "appimage", "flatpak", ".deb", ".rpm"),
    "appimage": ("windows", ".deb", ".rpm", ".flatpak"),
    "flatpak": ("windows", ".deb", ".rpm", "appimage"),
    "deb": ("windows", "appimage", "flatpak", ".rpm"),
    "rpm": ("windows", "appimage", "flatpak", ".deb"),
    "windows": ("appimage", "flatpak", ".deb", ".rpm", "linux-"),
}

ARCH_TOKENS = {
    "x86_64": ("x86_64", "amd64", "x64"),
    "aarch64": ("aarch64", "arm64"),
}

# 发布说明是 Markdown，而且常常整篇都是安装步骤（代码块 + 各形态小标题）。弹窗只有
# 几行位置，把原文塞进去等于让用户读一屏 `flatpak install ...`。摘要只取列表项：
# 代码块、标题、纯粗体小标题（`**Flatpak (x86_64)**`）都不是「这次改了什么」。
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_BOLD_LINE_RE = re.compile(r"^\s*(?:\*\*|__)(.+?)(?:\*\*|__)\s*$")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


class UpdateError(RuntimeError):
    """这一次检查没能得到结论。``kind`` 让界面决定说的是哪句话。"""

    NETWORK = "network"
    HTTP = "http"
    PAYLOAD = "payload"

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(detail or kind)
        self.kind = kind
        self.detail = detail


def parse_version(text: str) -> tuple[int, ...]:
    """把一个版本字符串收敛成可比较的数字元组。

    只取第一段连续数字：``v0.4.0`` → ``(0, 4, 0)``，``0.4.0-rc1`` 仍是 ``(0, 4, 0)``
    （预发布版不被当成新版本，正是想要的行为），认不出来时返回空元组。
    """
    match = _VERSION_RE.search(text or "")
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(candidate: str, current: str) -> bool:
    """``candidate`` 是否比 ``current`` 新。

    元组长度不同时用 0 补齐比较，``0.4`` 与 ``0.4.0`` 视为同一版；任一方解析
    不出数字就一律判否 —— 一个读不懂的标签不该弹「有新版本」打扰用户。
    """
    left, right = parse_version(candidate), parse_version(current)
    if not left or not right:
        return False
    width = max(len(left), len(right))
    return left + (0,) * (width - len(left)) > right + (0,) * (width - len(right))


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int = 0

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Asset | None":
        name = str(raw.get("name") or "").strip()
        url = str(raw.get("browser_download_url") or "").strip()
        if not name or not url:
            return None
        try:
            size = int(raw.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        return cls(name=name, url=url, size=size)


@dataclass(frozen=True)
class Release:
    """一次检查的结论。没有更新时 ``tag`` 为空，界面只需看 ``has_update``。"""

    tag: str = ""
    name: str = ""
    notes: str = ""
    page_url: str = PROJECT_URL
    published_at: str = ""
    assets: tuple[Asset, ...] = ()
    current: str = ""

    @property
    def version(self) -> str:
        return self.tag.lstrip("vV")

    @property
    def has_update(self) -> bool:
        return is_newer(self.tag, self.current)

    def asset_for(self, channel: str | None = None, machine: str | None = None) -> Asset | None:
        """挑最贴合本次进程的那一个下载资产。

        先按架构剔除异架构的包（一个 aarch64 的 AppImage 装不到 x86_64 上），
        再按分发形态打分，同分时优先架构写明的那个，最后才比文件名长短。
        一个都匹配不上就返回 None —— 界面改为只给发布页链接，让用户自己挑。
        """
        if not self.assets:
            return None
        own_arch = detect_arch(machine)
        excluded = _CHANNEL_EXCLUDES.get((channel or detect_channel()).lower(), ())
        wanted = [token for token in asset_tokens(channel, own_arch) if token]
        scored: list[tuple[int, int, int, Asset]] = []
        for asset in self.assets:
            lowered = asset.name.lower()
            if lowered.endswith(SKIP_SUFFIXES):
                continue
            if any(token in lowered for token in excluded):
                continue
            arch = _asset_arch(lowered)
            if arch is not None and arch != own_arch:
                continue
            score = sum(10 - index for index, token in enumerate(wanted) if token in lowered)
            if not score:
                continue
            # 架构写明的资产排在 noarch / _all 前面：同一渠道下前者才是本机真装得上的。
            scored.append((score, 0 if arch == own_arch else 1, len(asset.name), asset))
        if not scored:
            return None
        scored.sort(key=lambda item: (-item[0], item[1], item[2]))
        return scored[0][3]


def detect_arch(machine: str | None = None) -> str:
    """把 ``platform.machine()`` 收敛成发布页上用的两个架构名。"""
    machine = (machine or platform.machine() or "").lower()
    return "aarch64" if machine.startswith(("arm", "aarch")) else "x86_64"


def _asset_arch(name: str) -> str | None:
    """资产名里写明的架构；``noarch`` / ``_all`` 这类通用包返回 None。"""
    lowered = name.lower()
    for arch, tokens in ARCH_TOKENS.items():
        if any(token in lowered for token in tokens):
            return arch
    return None


def asset_tokens(channel: str | None = None, machine: str | None = None) -> tuple[str, ...]:
    """把「我是哪个渠道、什么架构」翻译成资产名里该出现的子串，按优先级排列。

    名字取自各打包脚本实际产出的文件名（``RDPFlow-<ver>-x86_64.AppImage``、
    ``rdpflow_<ver>-1_all.deb``、``RDPFlow-Setup-<ver>-x64.exe`` 等）。
    """
    channel = (channel or detect_channel()).lower()
    arch = detect_arch(machine)
    by_channel = {
        "appimage": ("appimage",),
        "flatpak": ("flatpak",),
        "deb": ("deb",),
        "rpm": ("rpm",),
        # 便携包有两套：Linux 是 -linux-<arch>.tar.gz，Windows 是 -windows-<arch>-portable.zip。
        # 只看 "portable" 会把 Windows 的 zip 推荐给 Linux 便携版用户。
        "portable": ("linux-", "tar.gz"),
        "windows": ("setup", "windows", ".exe"),
        # 源码运行装不了 AppImage / exe，只有 wheel 是照着跑的。
        "wheel": ("whl",),
        "source": ("whl",),
    }
    tokens = list(by_channel.get(channel, ()))
    # 架构与通用包只作补充：名字里没有渠道关键词时靠它们兜底。
    tokens.extend((arch, "all"))
    return tuple(token for token in tokens if token)


def is_system_path(head: str) -> bool:
    """``head`` 是不是系统包管理器安装的位置（``/usr/libexec``、``/usr/lib`` 等）。

    ``/`` 与 ``/usr`` 本身也算：它们不是任何应用的安装目录，便携包不能以它们为根。
    """
    stripped = head.rstrip(os.sep) or os.sep
    if stripped in SYSTEM_ROOTS:
        return True
    return any(stripped == prefix or stripped.startswith(prefix + os.sep) for prefix in SYSTEM_PREFIXES)


def _os_release_ids() -> set[str]:
    """``/etc/os-release`` 里的 ``ID`` 与 ``ID_LIKE``，小写；读不到就返回空集。"""
    ids: set[str] = set()
    try:
        with open("/etc/os-release", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                key, _, value = line.partition("=")
                if key.strip() in ("ID", "ID_LIKE"):
                    ids.update(part.strip().strip('"').lower() for part in value.split())
    except OSError:
        return set()
    return {item for item in ids if item}


def _package_family() -> str:
    """系统包属于 rpm 还是 deb —— 问发行版标识，认不出来才退回文件标记。"""
    if _os_release_ids() & RPM_OS_IDS:
        return "rpm"
    if os.path.exists("/etc/redhat-release"):
        return "rpm"
    return "deb"


def detect_channel() -> str:
    """本次进程属于哪种分发形态，决定优先推荐哪一类产物。

    判据取自运行时的既有事实而不是猜：冻结后缀（Windows exe -> ``.exe``）、
    Flatpak 的 ``/.flatpak-info`` 标记文件、AppImage 的 ``APPIMAGE`` 环境变量、
    便携包的 ``bin/rdpflow`` 启动器，最后按可执行路径判系统包。
    """
    from . import runtime

    if runtime.IS_FROZEN and runtime.IS_WINDOWS:
        return "windows"
    if os.environ.get("APPIMAGE"):
        return "appimage"
    if os.path.exists("/.flatpak-info"):
        return "flatpak"
    if runtime.IS_FROZEN:
        return "portable"
    head = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    home = os.path.realpath(os.path.expanduser("~")) + os.sep
    if head.startswith(home):
        # 源码树，或 pip --user 装进 ~/.local/…/site-packages 的包；都该走 wheel。
        return "source"
    if os.path.basename(head) == "lib":
        # 解开的便携包是 ``<root>/lib/rdpflow`` + ``<root>/bin/rdpflow``，所以 head
        # 必须正是 ``<root>/lib``。同时排除 root 落在系统前缀下的情况：rpm 的
        # ``/usr/libexec/rdpflow`` 上一级是 ``/usr``，那里本来就有系统装的
        # ``/usr/bin/rdpflow``；只看父目录有没有 bin/rdpflow 会把系统包认成便携包，
        # 更新时拿 tar.gz 往 ``/usr/lib/rdpflow`` 写，非 root 直接 EACCES。
        root = os.path.dirname(head)
        if not is_system_path(root) and os.path.exists(os.path.join(root, "bin", "rdpflow")):
            return "portable"
    if is_system_path(head) or "/site-packages" in head or "/dist-packages" in head:
        return _package_family()
    return "source"


def api_url(channel: str | None = None) -> str:
    """查询地址。``channel`` 只影响 ``source`` 时是否包含预发布版。"""
    if (channel or detect_channel()) == "source":
        return f"{API_ROOT}?per_page=5"
    return f"{API_ROOT}/latest"


def _open(url: str, timeout: float) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    return netproxy.open_request(request, timeout)


def parse_release(raw: dict[str, Any], current: str) -> Release:
    """把一段 GitHub Release JSON 翻成 ``Release``；缺 tag 视为坏数据。"""
    tag = str(raw.get("tag_name") or raw.get("tag") or "").strip()
    if not tag:
        raise UpdateError(UpdateError.PAYLOAD, "release without tag_name")
    assets = [asset for asset in (Asset.from_json(item) for item in raw.get("assets") or [] if isinstance(item, dict)) if asset]
    return Release(
        tag=tag,
        name=str(raw.get("name") or tag).strip(),
        notes=str(raw.get("body") or "").strip(),
        page_url=str(raw.get("html_url") or PROJECT_URL).strip(),
        published_at=str(raw.get("published_at") or "").strip(),
        assets=tuple(assets),
        current=current,
    )


def fetch_latest(
    current: str,
    channel: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    opener: Callable[[str, float], Any] | None = None,
) -> Release:
    """查一次并返回结论。网络/HTTP/解析失败一律抛 ``UpdateError``，由界面转成文案。

    ``opener`` 只为测试存在：注入一个返回假响应的可调用对象即可在无网络环境里
    覆盖「有新版本 / 已是最新 / 各档失败」全部分支。
    """
    url = api_url(channel)
    open_ = opener or _open
    try:
        response = open_(url, timeout)
        try:
            payload = response.read()
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
    except urllib.error.HTTPError as error:
        # 404 常见于「一个 release 都没发过」或仓库改名，说得具体一点。
        if error.code == 404:
            raise UpdateError(UpdateError.HTTP, "404") from error
        raise UpdateError(UpdateError.HTTP, f"HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise UpdateError(UpdateError.NETWORK, str(getattr(error, "reason", error))) from error

    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateError(UpdateError.PAYLOAD, str(error)) from error

    # /releases 返回数组（源码运行，取最新一条），/releases/latest 返回对象。
    if isinstance(data, list):
        candidates = [item for item in data if isinstance(item, dict)]
        if not candidates:
            raise UpdateError(UpdateError.PAYLOAD, "empty release list")
        newest = _newest(candidates)
    elif isinstance(data, dict):
        newest = data
    else:
        raise UpdateError(UpdateError.PAYLOAD, "unexpected payload")
    return parse_release(newest, current)


def _newest(items: list[dict[str, Any]]) -> dict[str, Any]:
    """列表里挑版本号最大的那条，比较规则与 ``is_newer`` 一致。"""
    best = items[0]
    for item in items[1:]:
        if is_newer(str(item.get("tag_name") or ""), str(best.get("tag_name") or "")):
            best = item
    return best


def describe_error(error: UpdateError) -> str:
    """把 ``UpdateError`` 翻成一句能照着做的话。"""
    if error.kind == UpdateError.NETWORK:
        return _("网络不通，检查更新失败：{detail}").format(detail=error.detail or _("未知原因"))
    if error.kind == UpdateError.HTTP:
        if error.detail == "404":
            return _("发布页上没有可用的 Release，检查更新失败")
        return _("发布页返回了 {detail}，稍后再试").format(detail=error.detail)
    return _("发布页的数据读不懂：{detail}").format(detail=error.detail or _("未知格式"))


def describe_result(release: Release, channel: str | None = None) -> str:
    """给一句检查结论的标题文案。"""
    if not release.has_update:
        return _("已是最新版本（{version}）").format(version=release.current)
    return _("发现新版本 {version}（当前 {current}）").format(
        version=release.version, current=release.current
    )


def _plain(text: str) -> str:
    """抹掉行内 Markdown 记号，只留读得出来的字。"""
    text = _IMAGE_RE.sub("", text)
    text = _LINK_RE.sub(r"\1", text)
    text = re.sub(r"\*\*|__|~~|`+", "", text)
    # 余下的单星号是斜体或列表符号的残渣，成对出现时也能剥干净。
    text = re.sub(r"(^|\s)\*+", r"\1", text)
    text = re.sub(r"\*+(\s|$)", r"\1", text)
    return " ".join(text.split())


def _join_wrapped(head: str, tail: str) -> str:
    """把 Markdown 列表项的折行接回去：中文之间不加空格，西文之间加。"""
    if not head or not tail:
        return head or tail
    wide = head[-1] > "\u2e80" or tail[0] > "\u2e80"
    return head + ("" if wide else " ") + tail


def _clip(text: str, width: int) -> str:
    """按字数裁一行，尽量切在标点上，切不断英文单词，实在不行才加省略号。"""
    if len(text) <= width:
        return text
    head = text[: width - 1]
    cut = max(head.rfind(mark) for mark in "。；！？，、;")
    if cut >= width // 2:
        return head[: cut + 1] + "…"
    # 半个标识符（META_LAYE…）比少几个字更难读，退回上一个词边界。
    if head[-1].isascii() and head[-1].isalnum():
        space = max(head.rfind(" "), head.rfind("—"), head.rfind("："), head.rfind("）"))
        if space >= width // 3:
            head = head[:space]
    return head.rstrip(" ，、,：") + "…"


def summarize_notes(notes: str, limit: int = 3, width: int = 60) -> str:
    """把发布说明压成几行「这次改了什么」，给弹窗那种没有滚动条的位置用。

    只收列表项：安装步骤、代码块、小标题都不是更新内容。整篇没有列表项时退一步
    取开头几段正文，但只在这个说明确实没有代码块时才这么干 —— 满屏安装命令的说明
    （``**Flatpak (x86_64)**`` 那段）取出来的首段是安装形态名，比空着更误导。

    返回每行一项、已截断到 ``width`` 的纯文本；一条可用的都没有就返回空串，
    由调用方决定是只给发布页链接还是干脆省略这一段。
    """
    text = _HTML_COMMENT_RE.sub("", notes or "")
    bullets: list[str] = []
    prose: list[str] = []
    in_fence = False
    has_fence = False
    # Markdown 的列表项常被折行，续行没有列表标记；不接回去就只剩半句话。
    wrapping = False
    for raw in text.splitlines():
        if _FENCE_RE.match(raw):
            in_fence = not in_fence
            has_fence = True
            wrapping = False
            continue
        if in_fence:
            continue
        line = raw.strip()
        if not line:
            wrapping = False
            continue
        if _HEADING_RE.match(line) or line.startswith("|") or _BOLD_LINE_RE.match(line):
            # 标题、表格、纯粗体小标题（各安装形态的名字）都不是要点。
            wrapping = False
            continue
        item = _BULLET_RE.match(line)
        if item:
            cleaned = _plain(item.group(1))
            if cleaned:
                bullets.append(cleaned)
                wrapping = True
            continue
        cleaned = _plain(line)
        if not cleaned:
            continue
        if wrapping and bullets:
            bullets[-1] = _join_wrapped(bullets[-1], cleaned)
            continue
        prose.append(cleaned)
    picked = bullets or ([] if has_fence else prose)
    lines: list[str] = []
    seen: set[str] = set()
    for item in picked:
        if item in seen:
            continue
        seen.add(item)
        lines.append(_clip(item, width))
        if len(lines) >= limit:
            break
    return "\n".join(lines)
