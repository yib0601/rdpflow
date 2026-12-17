"""枚举本机音频输入设备（PulseAudio / PipeWire 的录音源）。

FreeRDP 的 audin（麦克风）通道只暴露一台「远程音频输入」设备给远程端，
要让远程会议 / 录音用本机指定的麦克风，只能在启动参数里用
``/microphone:sys:pulse,dev:<输入源名称>`` 挑设备。这里负责把当前可见的
输入源列出来，供连接配置里的下拉框选择。

优先 ``pactl``（PulseAudio 与 PipeWire 的 pulse 兼容层都提供），没有就退回
``pw-dump`` 读 PipeWire 原生节点；两者都拿不到时返回空列表，界面只剩
「自动」，启动参数仍是裸 ``/microphone``，行为与旧版一致。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 自动 = 不指定设备，让 FreeRDP 自己挑后端并用系统默认输入源。
AUTO_MICROPHONE_DEVICE = ""


@dataclass(frozen=True)
class AudioInputDevice:
    """一个可选的录音源；name 是 PulseAudio / PipeWire 的稳定标识。"""

    name: str
    description: str
    is_default: bool = False

    @property
    def label(self) -> str:
        return self.description or self.name


def _run_command(argv: list[str], timeout: float = 2.0) -> str | None:
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout


def _run_json(argv: list[str], timeout: float = 2.0) -> Any:
    output = _run_command(argv, timeout)
    if not output:
        return None
    try:
        return json.loads(output)
    except ValueError:
        return None


def _sort_devices(devices: list[AudioInputDevice]) -> list[AudioInputDevice]:
    # 系统默认设备排最前：下拉框里「自动」之后第一项就是它，最常用。
    return sorted(
        devices,
        key=lambda device: (not device.is_default, device.label.casefold(), device.name),
    )


def parse_pactl_sources(data: Any, default_source: str = "") -> list[AudioInputDevice]:
    """解析 ``pactl -f json list sources`` 的输出。"""
    if not isinstance(data, list):
        return []
    devices: list[AudioInputDevice] = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name or name in seen:
            continue
        properties = item.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        # 声卡输出会把回放内容镜像成 <sink>.monitor 源，它不是麦克风，排除掉。
        is_monitor = (
            name.endswith(".monitor")
            or properties.get("device.class") == "monitor"
            or bool(item.get("monitor_of_sink_name"))
        )
        if is_monitor:
            continue
        description = item.get("description")
        if not isinstance(description, str) or not description.strip():
            description = name
        seen.add(name)
        devices.append(
            AudioInputDevice(
                name=name,
                description=description.strip(),
                is_default=name == default_source,
            )
        )
    return _sort_devices(devices)


def parse_pipewire_dump(data: Any) -> list[AudioInputDevice]:
    """解析 ``pw-dump`` 的 JSON：Audio/Source 节点 + 默认源元数据。"""
    if not isinstance(data, list):
        return []
    default_source = ""
    for obj in data:
        if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Metadata":
            continue
        props = obj.get("props")
        if not isinstance(props, dict) or props.get("metadata.name") != "default":
            continue
        for entry in obj.get("metadata") or []:
            if not isinstance(entry, dict):
                continue
            key = entry.get("key")
            if key not in ("default.audio.source", "default.configured.audio.source"):
                continue
            value = entry.get("value")
            if isinstance(value, dict):
                candidate = value.get("name")
            elif isinstance(value, str):
                candidate = value
            else:
                candidate = None
            if not isinstance(candidate, str) or not candidate:
                continue
            # default.audio.source 是当前实际默认源，优先于配置里的回退值。
            if key == "default.audio.source" or not default_source:
                default_source = candidate

    devices: list[AudioInputDevice] = []
    seen: set[str] = set()
    for obj in data:
        if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info")
        if not isinstance(info, dict):
            continue
        props = info.get("props")
        if not isinstance(props, dict) or props.get("media.class") != "Audio/Source":
            continue
        name = props.get("node.name")
        if not isinstance(name, str) or not name or name in seen or name.endswith(".monitor"):
            continue
        description = (
            props.get("node.description")
            or props.get("media.name")
            or props.get("node.nick")
        )
        if not isinstance(description, str) or not description.strip():
            description = name
        seen.add(name)
        devices.append(
            AudioInputDevice(
                name=name,
                description=description.strip(),
                is_default=name == default_source,
            )
        )
    return _sort_devices(devices)


def _pactl_default_source() -> str:
    output = _run_command(["pactl", "get-default-source"])
    if output:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if lines:
            return lines[0]
    # 老版本 pactl 没有 get-default-source，退回解析 info 文本。
    info = _run_command(["pactl", "info"])
    if info:
        for line in info.splitlines():
            label, _, value = line.partition(":")
            if label.strip() == "Default Source" and value.strip():
                return value.strip()
    return ""


def _pulse_socket_available() -> bool:
    if os.environ.get("PULSE_SERVER"):
        return True
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return (Path(runtime_dir) / "pulse" / "native").exists()


def list_audio_input_devices() -> list[AudioInputDevice]:
    """当前可选的录音源列表；非 Linux 或没有音频服务时返回空。"""
    if not sys.platform.startswith("linux"):
        return []
    if shutil.which("pactl"):
        sources = _run_json(["pactl", "-f", "json", "list", "sources"])
        if sources is not None:
            return parse_pactl_sources(sources, _pactl_default_source())
    # 只有 PipeWire 在跑、pulse 兼容层没起来时，pw-dump 仍能列出节点，
    # 但 FreeRDP 的 sys:pulse 后端连不上 —— 没有 pulse socket 就不列。
    if shutil.which("pw-dump") and _pulse_socket_available():
        dump = _run_json(["pw-dump"])
        if dump is not None:
            return parse_pipewire_dump(dump)
    return []
