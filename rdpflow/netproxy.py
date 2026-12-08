"""更新链路的出网口：决定走不走代理、走哪个代理，并按它发请求。

负责：把代理来源收成一处（显式覆盖 → 配置文件 → 环境变量 → 桌面系统代理）、
      按解析结果构造 urllib opener、给诊断日志一行结论。
不负责：重试与超时策略、下载落盘、安装方案、界面文案排版 —— 那些在
      update / selfupdate / ui。

为什么单独一层：urllib 只认 ``http_proxy`` / ``https_proxy`` / ``all_proxy`` 环境变量，
不读 GNOME 的系统代理设置。从桌面启动的应用拿不到 shell 里那两个变量（本仓库的
.bashrc 也刻意不往整个会话里注入），于是系统里明明开着代理、应用却直连 GitHub：
release 资产落在 release-assets.githubusercontent.com，国内直连经常几十秒一动不动，
表现就是下载到一半 ``The read operation timed out``。
"""

from __future__ import annotations

import fnmatch
import ipaddress
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import runtime
from .i18n import _

# 显式覆盖压过一切：排查「到底是不是代理的问题」时只改一个环境变量。
PROXY_ENV = "RDPFLOW_PROXY"
# 用户级设置，与 connections.json 同目录、各自管各自的事（这份只管出网）。
SETTINGS_NAME = "network.json"
DESKTOP_SCHEMA = "org.gnome.system.proxy"
# 代理主机/端口/直连名单挂在可重定位的子 schema 上，取法必须是
# ``gsettings get org.gnome.system.proxy.https host``，写成 ``...proxy https.host`` 会报没有该键。
DESKTOP_GROUPS = ("https", "http")
# 认得出「别走代理」的写法，与空值同义。
DISABLED = frozenset({"", "none", "off", "direct", "no", "0"})
_GVARIANT_QUOTED = re.compile(r"'((?:[^'\\]|\\.)*)'")


@dataclass(frozen=True)
class Proxy:
    """一次解析的结果。``source`` 是给诊断日志看的来源说明，``ignore`` 是直连名单。"""

    url: str
    source: str
    ignore: tuple[str, ...] = ()


def settings_path() -> Path:
    return runtime.config_dir() / SETTINGS_NAME


def normalize(value: Any) -> str | None:
    """把配置里的一串文本洗成代理 url；空值与「关掉」都返回 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.lower() in DISABLED:
        return None
    if "://" not in text:
        text = "http://" + text
    return text


def _is_socks(url: str) -> bool:
    """urllib 没有 SOCKS 支持，这类地址拿去装 ProxyHandler 只会让请求更难成功。"""
    return urllib.parse.urlsplit(url).scheme.lower().startswith("socks")


def _settings_choice() -> tuple[bool, str | None]:
    """配置文件有没有明确表态；有就返回 ``(True, 代理 url 或 None)``。

    文件不存在、读不动、JSON 坏、没有 ``proxy`` 键都算「没表态」，继续往下找；
    明确写成 ``""`` / ``"off"`` 才是「就要直连」，此时不再问环境变量与系统代理。
    """
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, None
    if not isinstance(raw, dict) or "proxy" not in raw:
        return False, None
    return True, normalize(raw.get("proxy"))


def _env_ignore_hosts() -> tuple[str, ...]:
    """``no_proxy`` 的直连名单：逗号或空格分隔，允许 ``*.corp`` 这样的 glob。"""
    raw = os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""
    return tuple(item for item in re.split(r"[,\s]+", raw) if item)


def from_environment() -> Proxy | None:
    """shell 里导出的那份代理。``all_proxy`` 常写成 socks，跳过它继续找下一个。"""
    proxies = urllib.request.getproxies()
    for key in ("https", "http", "all"):
        url = normalize(proxies.get(key))
        if url and not _is_socks(url):
            return Proxy(
                url,
                _("环境变量 {name}_proxy").format(name=key),
                _env_ignore_hosts(),
            )
    return None


def _gvariant(schema: str, key: str) -> str | None:
    """读一个 gsettings 键的原始输出；没有 gsettings、没有该键都返回 None。"""
    try:
        result = subprocess.run(
            ("gsettings", "get", schema, key),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return None
    return result.stdout.strip()


def _string(schema: str, key: str) -> str:
    """gsettings 的 string/uint 值：GVariant 会给字符串带一层单引号。"""
    raw = _gvariant(schema, key) or ""
    match = _GVARIANT_QUOTED.search(raw)
    return (match.group(1) if match else raw).strip()


def _ignore_hosts() -> tuple[str, ...]:
    """系统代理的直连名单（GVariant 的字符串数组）。"""
    raw = _gvariant(DESKTOP_SCHEMA, "ignore-hosts") or ""
    return tuple(
        item for item in (match.group(1) for match in _GVARIANT_QUOTED.finditer(raw)) if item
    )


def from_desktop() -> Proxy | None:
    """桌面会话里配的代理（GNOME 写 gsettings）。

    只认 http/https 那一档：urllib 没有 SOCKS 支持，拿 socks 档去发请求只会多一种
    失败方式，不如退回直连，让环境变量与配置文件兜底。Windows 的 urllib 自己读
    注册表，这里不必也不该再查一遍。
    """
    if runtime.IS_WINDOWS:
        return None
    if _string(DESKTOP_SCHEMA, "mode") != "manual":
        return None
    ignore = _ignore_hosts()
    for group in DESKTOP_GROUPS:
        schema = f"{DESKTOP_SCHEMA}.{group}"
        host = _string(schema, "host")
        port = _string(schema, "port")
        if host and port.isdigit() and int(port) > 0:
            return Proxy(f"http://{host}:{port}", _("桌面系统代理"), ignore)
    return None


def resolve() -> Proxy | None:
    """按优先级解析一次代理；返回 None 表示直连。"""
    override = normalize(os.environ.get(PROXY_ENV))
    if override and not _is_socks(override):
        return Proxy(override, _("环境变量 {name}").format(name=PROXY_ENV))
    configured, value = _settings_choice()
    if configured:
        if value is None or _is_socks(value):
            return None
        return Proxy(value, _("配置文件 {name}").format(name=SETTINGS_NAME))
    for candidate in (from_environment(), from_desktop()):
        if candidate is not None:
            return candidate
    return None


def summary() -> str:
    """一行结论，给诊断日志用。"""
    choice = resolve()
    if choice is None:
        return _("直连")
    return _("{url}，来自{source}").format(url=choice.url, source=choice.source)


def bypassed(choice: Proxy, url: str) -> bool:
    """目标主机是否命中直连名单。

    名单是 GNOME 那套写法：``*.local``、``127.*``、``10.0.0.0/8`` 混着来，
    所以按 glob 匹配，命中 CIDR 的再按网段比一次。
    """
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host:
        return False
    for entry in choice.ignore:
        item = entry.strip().lower()
        if not item:
            continue
        if item == host or fnmatch.fnmatchcase(host, item):
            return True
        if host.endswith("." + item.lstrip("*.")):
            return True
        try:
            if ipaddress.ip_address(host) in ipaddress.ip_network(item, strict=False):
                return True
        except ValueError:
            continue
    return False


def open_request(request: urllib.request.Request, timeout: float) -> Any:
    """按当前解析结果发一次请求。

    直连时显式挂一个空 ``ProxyHandler``：``build_opener`` 默认会把环境变量里的代理
    再捡回来，而这里的解析结果才是唯一口径。
    """
    choice = resolve()
    if choice is not None and bypassed(choice, request.full_url):
        choice = None
    if choice is None:
        handlers: tuple[Any, ...] = (urllib.request.ProxyHandler({}),)
    else:
        handlers = (
            urllib.request.ProxyHandler({"http": choice.url, "https": choice.url}),
        )
    return urllib.request.build_opener(*handlers).open(request, timeout=timeout)
