import json
import os
import subprocess
import signal
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from rdpflow import runtime
from rdpflow.freerdp import (
    EXIT_CRASHED,
    EXIT_FAILED,
    EXIT_SERVER,
    EXIT_USER,
    SESSION_ENV,
    STOP_GRACE_SECONDS,
    FreeRDPError,
    FreeRDPLauncher,
    SessionHandle,
    build_arguments,
    classify_exit,
    find_freerdp,
    floatbar_stamp,
    reap_stale_sessions,
    stale_session_pids,
)
from rdpflow.models import WINDOW_FIT_CLIENT, WINDOW_FIT_OFF, WINDOW_FIT_SERVER, Connection


class ArgumentTests(unittest.TestCase):
    def test_default_window_fit_scales_on_the_client(self):
        """出厂默认下发智能缩放。

        动态分辨率要服务端接受 DisplayControl 重设尺寸才兑现，
        gnome-remote-desktop 这类绑死物理显示器的实现会无视它
        （实测请求 /size:1392x784，服务端回 ResetGraphics 1920x1080），
        窗口一放大画面就缩在左上角、其余是没画过的纯黑。智能缩放纯客户端侧，
        不依赖服务端，因此它是默认。
        """
        profile = Connection(host="192.0.2.10", username="alice")
        arguments = build_arguments(profile, "secret")
        self.assertIn("/v:192.0.2.10", arguments)
        self.assertIn("/p:secret", arguments)
        self.assertIn("/smart-sizing:on", arguments)
        self.assertNotIn("+dynamic-resolution", arguments)
        self.assertIn("+clipboard", arguments)
        self.assertIn("/cert:tofu", arguments)

    def test_server_fit_asks_the_server_for_a_new_resolution(self):
        profile = Connection(host="192.0.2.10", window_fit=WINDOW_FIT_SERVER)
        arguments = build_arguments(profile, None)
        self.assertIn("+dynamic-resolution", arguments)
        self.assertNotIn("/smart-sizing:on", arguments)

    def test_window_fit_never_sends_both_switches(self):
        """三态值让「同时下发」在结构上不可能出现，这里钉成回归项。"""
        for value in (WINDOW_FIT_CLIENT, WINDOW_FIT_SERVER, WINDOW_FIT_OFF):
            arguments = build_arguments(Connection(host="192.0.2.10", window_fit=value), None)
            sent = [item for item in arguments if "sizing" in item or "dynamic-resolution" in item]
            self.assertLessEqual(len(sent), 1, f"{value} 下发了多个缩放开关：{sent}")

    def test_off_window_fit_sends_no_scaling_switch(self):
        profile = Connection(host="192.0.2.10", window_fit=WINDOW_FIT_OFF)
        arguments = build_arguments(profile, None)
        self.assertNotIn("/smart-sizing:on", arguments)
        self.assertNotIn("+dynamic-resolution", arguments)

    def test_compatibility_mode_disables_graphics_pipeline(self):
        profile = Connection(host="192.0.2.10", quality="compatibility")
        arguments = build_arguments(profile, None)
        self.assertIn("-gfx", arguments)
        self.assertIn("/gdi:sw", arguments)
        self.assertIn("/bpp:16", arguments)
        self.assertNotIn("/bpp:32", arguments)

    def test_gateway_arguments(self):
        profile = Connection(
            host="192.0.2.10",
            username="alice",
            gateway_host="gateway.example",
            gateway_port=444,
        )
        arguments = build_arguments(profile, "secret")
        gateway = next(item for item in arguments if item.startswith("/gateway:"))
        self.assertIn("g:gateway.example:444", gateway)
        self.assertIn("u:alice", gateway)
        self.assertIn("p:secret", gateway)

    def test_rejects_newlines(self):
        profile = Connection(host="192.0.2.10", username="alice")
        with self.assertRaises(FreeRDPError):
            build_arguments(profile, "line1\nline2")

    def test_rejects_missing_shared_directory(self):
        profile = Connection(host="192.0.2.10", shared_folder="/definitely/missing/rdpflow")
        with self.assertRaises(FreeRDPError):
            build_arguments(profile, None)

    def test_auto_canvas_uses_local_screen(self):
        profile = Connection(host="192.0.2.10")
        arguments = build_arguments(profile, None, (1920, 1080), 1)
        self.assertIn("/size:1896x984", arguments)

    def test_explicit_resolution_ignores_screen(self):
        profile = Connection(host="192.0.2.10", resolution="2560x1440")
        arguments = build_arguments(profile, None, (1366, 768), 1)
        self.assertIn("/size:2560x1440", arguments)

    def test_hidpi_desktop_scale_is_forwarded(self):
        profile = Connection(host="192.0.2.10")
        self.assertIn("/scale-desktop:200", build_arguments(profile, None, (1920, 1080), 2))
        plain = build_arguments(profile, None, (1920, 1080), 1)
        self.assertFalse([item for item in plain if item.startswith("/scale-desktop:")])

    def test_explicit_desktop_scale_wins_over_auto(self):
        profile = Connection(host="192.0.2.10", desktop_scale="150")
        self.assertIn("/scale-desktop:150", build_arguments(profile, None, (1920, 1080), 2))

    def test_auto_reconnect_arguments(self):
        profile = Connection(host="192.0.2.10", auto_reconnect=True)
        arguments = build_arguments(profile, None)
        self.assertIn("+auto-reconnect", arguments)
        self.assertIn("/auto-reconnect-max-retries:5", arguments)

    def test_auto_reconnect_can_be_disabled(self):
        profile = Connection(host="192.0.2.10", auto_reconnect=False)
        arguments = build_arguments(profile, None)
        self.assertNotIn("+auto-reconnect", arguments)
        self.assertNotIn("/auto-reconnect-max-retries:5", arguments)

    def test_microphone_is_injected_by_default(self):
        """麦克风默认注入：远程「声音 → 输入」里那台远程音频输入设备就靠 /microphone。

        不下发时远程 Windows 的输入列表是"无法找到输入设备"，会议和录音只能听不能说。
        音频输出（/audio-mode）与音频输入是两条独立通道，这里钉住默认同时下发。
        """
        profile = Connection(host="192.0.2.10")
        arguments = build_arguments(profile, None)
        self.assertIn("/microphone", arguments)
        self.assertIn("/audio-mode:redirect", arguments)

    def test_microphone_can_be_disabled(self):
        profile = Connection(host="192.0.2.10", microphone=False)
        self.assertNotIn("/microphone", build_arguments(profile, None))

    def test_microphone_survives_shared_defaults(self):
        """全局默认里关掉麦克风后，走 with_defaults 新建的连接也要跟着关。"""
        profile = Connection.with_defaults({"microphone": False}, host="192.0.2.10")
        self.assertFalse(profile.microphone)
        self.assertNotIn("/microphone", build_arguments(profile, None))

    def test_native_floatbar_is_always_used_for_session_bar(self):
        """连接栏统一用原生 floatbar；session_bar 参数不再改变这一行为。"""
        profile = Connection(host="192.0.2.10")
        expected = "/floatbar:sticky:off,default:hidden,show:fullscreen,position:center"
        self.assertIn(expected, build_arguments(profile, None))
        self.assertIn(expected, build_arguments(profile, None, session_bar=True))

    def test_floatbar_hides_until_hovered(self):
        """连接栏默认收起，鼠标到顶部才滑出；固定按钮在会话内由客户端自己管。"""
        profile = Connection(host="192.0.2.10")
        arg = next(a for a in build_arguments(profile, None) if a.startswith("/floatbar:"))
        self.assertIn("sticky:off", arg)
        self.assertIn("default:hidden", arg)

    def test_floatbar_only_shows_in_fullscreen(self):
        """连接栏只在全屏模式显示：show:fullscreen，窗口模式不显示。"""
        profile = Connection(host="192.0.2.10")
        arg = next(a for a in build_arguments(profile, None) if a.startswith("/floatbar:"))
        self.assertIn("show:fullscreen", arg)
        self.assertNotIn("show:always", arg)

    def test_session_bar_respects_the_floatbar_switch(self):
        """用户关掉连接条时一条浮条都不发。"""
        profile = Connection(host="192.0.2.10", fullscreen_bar=False)
        self.assertFalse(any("/floatbar:" in arg for arg in build_arguments(profile, None)))

    def test_mouse_grab_is_never_disabled(self):
        """绝不关鼠标抓取：否则远程窗口整个收不到点击（0.3.10-0.3.13 回归）。"""
        profile = Connection(host="192.0.2.10")
        self.assertNotIn("/mouse:grab:off", build_arguments(profile, None))
        self.assertNotIn("/mouse:grab:off", build_arguments(profile, None, session_bar=True))
        self.assertNotIn("/mouse:grab:off", build_arguments(profile, None, session_bar=False))

    def test_session_bar_param_no_longer_changes_arguments(self):
        """session_bar 只为兼容旧调用方保留，传与不传参数一致。"""
        profile = Connection(host="192.0.2.10")
        self.assertEqual(
            build_arguments(profile, None), build_arguments(profile, None, session_bar=True)
        )

    def test_window_title_carries_the_profile_name(self):
        """标题是退出全屏时反查窗口的唯一钥匙，格式钉死。"""
        profile = Connection(name="公司机器", host="192.0.2.10")
        self.assertIn("/t:RDPFlow - 公司机器", build_arguments(profile, None))

    def test_microphone_is_a_plain_switch_without_value(self):
        """裸 /microphone 最稳：后端优先级交给 FreeRDP（Linux pulse→oss→alsa，Windows winmm）。

        写死 sys:alsa 会在没有 ALSA 的机器（纯 PipeWire / Flatpak）上直接失败。
        """
        arguments = build_arguments(Connection(host="192.0.2.10"), None)
        sent = [item for item in arguments if item.startswith("/microphone")]
        self.assertEqual(sent, ["/microphone"])

    def test_selected_microphone_device_uses_pulse_source(self):
        """选了输入设备就显式走 pulse 后端，dev: 是输入源名称。"""
        profile = Connection(
            host="192.0.2.10",
            microphone_device="alsa_input.pci-0000_03_00.6.analog-stereo",
        )
        arguments = build_arguments(profile, None)
        sent = [item for item in arguments if item.startswith("/microphone")]
        self.assertEqual(
            sent, ["/microphone:sys:pulse,dev:alsa_input.pci-0000_03_00.6.analog-stereo"]
        )

    def test_microphone_device_is_ignored_when_microphone_is_off(self):
        profile = Connection(
            host="192.0.2.10", microphone=False, microphone_device="mic_denoise"
        )
        sent = [item for item in build_arguments(profile, None) if item.startswith("/microphone")]
        self.assertEqual(sent, [])

    def test_invalid_microphone_device_is_rejected(self):
        profile = Connection(host="192.0.2.10", microphone_device="mic,dev:other")
        with self.assertRaises(FreeRDPError):
            build_arguments(profile, None)


class LauncherTests(unittest.TestCase):
    def test_stop_escalates_to_kill_after_timeout(self):
        process = Mock()
        process.poll.return_value = None
        killed = threading.Event()

        def wait(timeout):
            raise subprocess.TimeoutExpired("xfreerdp", timeout)

        def kill():
            killed.set()

        process.wait.side_effect = wait
        process.kill.side_effect = kill
        handle = SessionHandle(process=process, connection=Connection(host="192.0.2.10"))
        handle.stop(timeout=0.01)
        self.assertTrue(killed.wait(2), "stop watchdog did not kill the stuck process")
        process.terminate.assert_called_once_with()
        process.kill.assert_called_once_with()
        self.assertTrue(handle.stop_requested)

    def test_password_is_not_in_process_argv(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "fake-xfreerdp"
            fake.write_text(
                "#!/usr/bin/python3\n"
                "import json, os, sys\n"
                "fd = int(sys.argv[1].rsplit(':', 1)[1])\n"
                "with os.fdopen(fd, encoding='utf-8') as handle:\n"
                "    args = handle.read().splitlines()\n"
                "print(json.dumps({'argv': sys.argv, 'args': args}))\n",
                encoding="utf-8",
            )
            fake.chmod(0o700)
            output = []
            finished = threading.Event()
            result = {}

            def on_exit(code):
                result["code"] = code
                finished.set()

            launcher = FreeRDPLauncher(str(fake))
            handle = launcher.launch(
                Connection(host="192.0.2.10", username="alice"),
                "topsecret",
                output.append,
                on_exit,
            )
            self.assertTrue(finished.wait(5), "fake FreeRDP did not exit")
            handle.process.wait(timeout=5)
            payload = json.loads("\n".join(output))
            self.assertEqual(result["code"], 0)
            self.assertEqual(len(payload["argv"]), 2)
            self.assertNotIn("topsecret", " ".join(payload["argv"]))
            self.assertIn("/p:topsecret", payload["args"])
            self.assertTrue(payload["argv"][1].startswith("/args-from:fd:"))

class SessionHygieneTests(unittest.TestCase):
    """会话的进场与退场：退场要等够，进场要先清掉没退干净的旧进程。"""

    def test_stop_waits_long_enough_for_the_server(self):
        """断开是发给服务端的信号，掐得太快服务端就把会话丢在登录过渡态。

        实测 FreeRDP 收到 SIGTERM 后 70ms 就退完，5 秒宽限不会拖慢用户。
        """
        process = Mock()
        process.poll.return_value = None
        handle = SessionHandle(process=process, connection=Connection(host="192.0.2.10"))
        handle.stop()
        self.assertGreaterEqual(process.wait.call_args.kwargs["timeout"], 5.0)
        self.assertEqual(
            process.wait.call_args.kwargs["timeout"], STOP_GRACE_SECONDS
        )

    def test_forced_stop_is_reported(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired("xfreerdp", 0.01)
        forced = threading.Event()
        handle = SessionHandle(process=process, connection=Connection(host="192.0.2.10"))
        handle.stop(timeout=0.01, on_forced=forced.set)
        self.assertTrue(forced.wait(2), "强制结束没有被通知出去")

    @unittest.skipIf(os.name == "nt", "标记靠 /proc 读，Windows 上没有")
    def test_stale_session_is_found_by_its_marker(self):
        marker = Connection(host="192.0.2.10").id
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            env={**os.environ, SESSION_ENV: marker},
        )
        try:
            self.assertEqual(stale_session_pids(marker), [child.pid])
            self.assertEqual(stale_session_pids("another-connection"), [])
            self.assertEqual(reap_stale_sessions(marker), 1)
            self.assertEqual(child.wait(timeout=5), -signal.SIGTERM)
            self.assertEqual(stale_session_pids(marker), [])
        finally:
            if child.poll() is None:
                child.kill()

    @unittest.skipIf(os.name == "nt", "标记靠 /proc 读，Windows 上没有")
    def test_launch_reclaims_a_leftover_and_marks_the_new_session(self):
        connection = Connection(host="192.0.2.10", username="alice")
        leftover = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            env={**os.environ, SESSION_ENV: connection.id},
        )
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "fake-xfreerdp"
            fake.write_text(
                "#!/usr/bin/python3\n"
                "import os, sys\n"
                "fd = int(sys.argv[1].rsplit(':', 1)[1])\n"
                "with os.fdopen(fd, encoding='utf-8') as handle:\n"
                "    handle.read()\n"
                "print(os.environ.get('RDPFLOW_SESSION', ''))\n",
                encoding="utf-8",
            )
            fake.chmod(0o700)
            output: list[str] = []
            finished = threading.Event()
            launcher = FreeRDPLauncher(str(fake))
            handle = launcher.launch(
                connection,
                "pw",
                output.append,
                lambda code: finished.set(),
            )
            self.assertTrue(finished.wait(5), "fake FreeRDP 没退出")
            self.assertEqual(handle.reaped, 1)
            self.assertEqual([line for line in output if line.strip()], [connection.id])
            self.assertEqual(leftover.wait(timeout=5), -signal.SIGTERM)
        if leftover.poll() is None:
            leftover.kill()


class FindFreeRDPTests(unittest.TestCase):
    """选择可执行文件的优先级：显式指定 → 随包安装 → PATH。"""

    def test_packaged_client_wins_over_path(self):
        """装了 rdpflow-freerdp-floatbar 就该用它的连接栏。

        这是「安装什么版本就用对应特性」的实现前提：包管理器把定制客户端放进
        私有 prefix 后，用户不该再写环境变量才算生效。
        """
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RDPFLOW_FREERDP", None)
            with patch.object(
                runtime, "freerdp_preferred_paths", return_value=("/opt/probe/xfreerdp3",)
            ):
                self.assertEqual(find_freerdp(), "/opt/probe/xfreerdp3")

    def test_explicit_override_still_beats_the_packaged_client(self):
        with patch.dict(os.environ, {"RDPFLOW_FREERDP": "/opt/explicit/xfreerdp"}):
            with patch.object(
                runtime, "freerdp_preferred_paths", return_value=("/opt/probe/xfreerdp3",)
            ):
                with patch.object(Path, "is_file", return_value=True):
                    self.assertEqual(find_freerdp(), "/opt/explicit/xfreerdp")

    def test_path_is_the_fallback_when_no_packaged_client_exists(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RDPFLOW_FREERDP", None)
            with patch.object(runtime, "freerdp_preferred_paths", return_value=()):
                with patch("shutil.which", return_value="/usr/bin/xfreerdp"):
                    self.assertEqual(find_freerdp(), "/usr/bin/xfreerdp")


class FloatbarStampTests(unittest.TestCase):
    """定制客户端的 build stamp：光看 --version 分不出打没打补丁。"""

    def test_reads_the_marker_out_of_the_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "xfreerdp"
            binary.write_bytes(
                b"\x7fELF junk\x00rdpflow-floatbar-stamp:4\x00more junk"
            )
            self.assertEqual(floatbar_stamp(str(binary)), "rdpflow-floatbar-stamp:4")

    def test_upstream_binary_has_no_stamp(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "xfreerdp"
            binary.write_bytes(b"\x7fELF stock FreeRDP 3.33.1")
            self.assertIsNone(floatbar_stamp(str(binary)))

    def test_unreadable_path_is_not_an_error(self):
        self.assertIsNone(floatbar_stamp("/nonexistent/xfreerdp"))


class ExitReasonTests(unittest.TestCase):
    """会话是怎么结束的：退出码 0 既可能是用户点断开，也可能是被服务端踢了。"""

    def test_floatbar_close_is_a_local_disconnect(self):
        """实机日志：点连接栏 CLOSE 后 FreeRDP 打这两行，退出码 0。"""
        tail = [
            "[ERROR][com.freerdp.core] - [freerdp_abort_connect_context]: ERRCONNECT_CONNECT_CANCELLED [0x0002000B]",
            "[WARN][com.freerdp.client.x11] - [xf_Pointer_get_window]: xf_Pointer: Invalid window",
        ]
        self.assertEqual(classify_exit(0, False, tail), EXIT_USER)

    def test_server_side_disconnect_wins_over_the_cancelled_noise(self):
        tail = [
            "[ERROR][com.freerdp.core.rdp] - [rdp_set_error_info]: ERRINFO_DISCONNECTED_BY_OTHER_CONNECTION [0x00000008]",
            "[ERROR][com.freerdp.core] - [freerdp_abort_connect_context]: ERRCONNECT_CONNECT_CANCELLED [0x0002000B]",
        ]
        self.assertEqual(classify_exit(0, False, tail), EXIT_SERVER)

    def test_signal_death_is_a_crash(self):
        self.assertEqual(classify_exit(-11, False, ()), EXIT_CRASHED)

    def test_requested_stop_stays_local_even_if_the_server_also_logged(self):
        tail = ["[ERROR][com.freerdp.core.rdp] - ERRINFO_LOGOFF_BY_USER [0x0000000C]"]
        self.assertEqual(classify_exit(0, True, tail), EXIT_USER)

    def test_unknown_nonzero_code_without_evidence_is_a_failure(self):
        self.assertEqual(classify_exit(1, False, ["[ERROR] something broke"]), EXIT_FAILED)

    def test_quiet_codes_keep_the_old_behaviour(self):
        for code in (0, 11, 145):
            self.assertEqual(classify_exit(code, False, ()), EXIT_USER)

    def test_launch_keeps_the_tail_for_the_verdict(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "fake-xfreerdp"
            fake.write_text(
                "#!/usr/bin/python3\n"
                "print('ERRINFO_DISCONNECTED_BY_OTHER_CONNECTION [0x00000008]')\n",
                encoding="utf-8",
            )
            fake.chmod(0o700)
            finished = threading.Event()
            result = {}
            launcher = FreeRDPLauncher(str(fake))
            handle = launcher.launch(
                Connection(host="192.0.2.10"),
                None,
                lambda line: None,
                lambda code: (result.setdefault("code", code), finished.set()),
            )
            self.assertTrue(finished.wait(5), "fake FreeRDP did not exit")
            handle.process.wait(timeout=5)
            self.assertEqual(
                classify_exit(result["code"], False, handle.recent_output), EXIT_SERVER
            )


if __name__ == "__main__":
    unittest.main()
