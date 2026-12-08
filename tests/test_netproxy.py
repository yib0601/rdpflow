"""出网口单测：代理解析优先级、直连名单、按解析结果装 opener。

这些测试不连任何代理也不发真请求：gsettings 用打桩代替，环境变量用 patch.dict 临时
改，opener 只检查它被装成了什么样子。真网络行为（直连 GitHub 会不会卡）没法在 CI 里
钉住，能钉住的是「解析出来的那个代理有没有真的被用上」。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from typing import Any
from unittest.mock import patch

from rdpflow import netproxy


class Settings:
    """把配置目录临时指到沙盒，并按需写一份 network.json。"""

    def __init__(self, payload: dict[str, object] | None = None) -> None:
        self.payload = payload

    def __enter__(self) -> Path:
        self.directory = tempfile.TemporaryDirectory()
        path = Path(self.directory.name) / netproxy.SETTINGS_NAME
        if self.payload is not None:
            path.write_text(json.dumps(self.payload), encoding="utf-8")
        self.path = path
        self.patch = patch.object(netproxy, "settings_path", return_value=path)
        self.patch.start()
        return path

    def __exit__(self, *_exc: object) -> None:
        self.patch.stop()
        self.directory.cleanup()


def desktop(proxy: netproxy.Proxy | None):
    return patch.object(netproxy, "from_desktop", return_value=proxy)


class NormalizeTests(unittest.TestCase):
    def test_plain_host_port_gets_a_scheme(self):
        self.assertEqual(netproxy.normalize("127.0.0.1:7890"), "http://127.0.0.1:7890")
        self.assertEqual(netproxy.normalize(" http://10.0.0.2:3128 "), "http://10.0.0.2:3128")

    def test_disabled_spellings_mean_no_proxy(self):
        for value in ("", "  ", "none", "off", "direct", "NO", "0"):
            self.assertIsNone(netproxy.normalize(value), value)

    def test_non_string_values_are_ignored(self):
        self.assertIsNone(netproxy.normalize(None))
        self.assertIsNone(netproxy.normalize(7890))


class ResolveTests(unittest.TestCase):
    def test_explicit_override_beats_every_other_source(self):
        with Settings({"proxy": "http://127.0.0.1:1080"}), desktop(
            netproxy.Proxy("http://127.0.0.1:9999", "desktop")
        ), patch.dict(os.environ, {netproxy.PROXY_ENV: "127.0.0.1:7890"}, clear=True):
            choice = netproxy.resolve()
            self.assertIsNotNone(choice)
            self.assertEqual(choice.url, "http://127.0.0.1:7890")
            self.assertIn(netproxy.PROXY_ENV, choice.source)

    def test_settings_beat_environment(self):
        with Settings({"proxy": "127.0.0.1:1080"}), patch.dict(
            os.environ, {"https_proxy": "http://127.0.0.1:7890"}, clear=True
        ):
            choice = netproxy.resolve()
            self.assertEqual(choice.url, "http://127.0.0.1:1080")
            self.assertIn(netproxy.SETTINGS_NAME, choice.source)

    def test_settings_can_force_direct(self):
        """配置文件写空串是「就要直连」，不是「还没配」。"""
        with Settings({"proxy": ""}), patch.dict(
            os.environ, {"https_proxy": "http://127.0.0.1:7890"}, clear=True
        ), desktop(netproxy.Proxy("http://127.0.0.1:9999", "desktop")):
            self.assertIsNone(netproxy.resolve())

    def test_broken_settings_file_falls_through(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / netproxy.SETTINGS_NAME
            path.write_text("{not json", encoding="utf-8")
            with patch.object(netproxy, "settings_path", return_value=path), patch.dict(
                os.environ, {"https_proxy": "http://127.0.0.1:7890"}, clear=True
            ):
                choice = netproxy.resolve()
                self.assertEqual(choice.url, "http://127.0.0.1:7890")

    def test_environment_https_wins_over_http(self):
        with Settings(), patch.dict(
            os.environ,
            {"https_proxy": "http://127.0.0.1:7890", "http_proxy": "http://127.0.0.1:8080"},
            clear=True,
        ):
            choice = netproxy.resolve()
            self.assertEqual(choice.url, "http://127.0.0.1:7890")
            self.assertIn("https_proxy", choice.source)

    def test_no_proxy_from_environment_is_kept_as_the_bypass_list(self):
        with Settings(), patch.dict(
            os.environ,
            {"https_proxy": "http://127.0.0.1:7890", "no_proxy": "localhost, *.corp.example"},
            clear=True,
        ):
            choice = netproxy.resolve()
        self.assertEqual(choice.ignore, ("localhost", "*.corp.example"))
        self.assertTrue(netproxy.bypassed(choice, "http://ci.corp.example/x"))
        self.assertFalse(netproxy.bypassed(choice, "https://github.com/x"))

    def test_socks_from_environment_is_skipped(self):
        """all_proxy 常写 socks，urllib 用不了；跳过它去找系统代理。"""
        with Settings(), patch.dict(
            os.environ, {"all_proxy": "socks5://127.0.0.1:7890"}, clear=True
        ), desktop(netproxy.Proxy("http://127.0.0.1:1080", "desktop")):
            self.assertEqual(netproxy.resolve().url, "http://127.0.0.1:1080")

    def test_desktop_proxy_is_the_last_resort(self):
        with Settings(), patch.dict(os.environ, {}, clear=True), desktop(
            netproxy.Proxy("http://127.0.0.1:7890", "desktop", ("localhost",))
        ):
            choice = netproxy.resolve()
            self.assertEqual(choice.url, "http://127.0.0.1:7890")
            self.assertEqual(choice.ignore, ("localhost",))

    def test_nothing_configured_means_direct(self):
        with Settings(), patch.dict(os.environ, {}, clear=True), desktop(None):
            self.assertIsNone(netproxy.resolve())
            self.assertEqual(netproxy.summary(), "直连")


class DesktopTests(unittest.TestCase):
    def gsettings(self, values: dict[str, str]):
        """按 ``schema key`` 查表，模拟 gsettings 的输出（子 schema 是独立的一档）。"""

        def read(schema, key):
            name = "mode" if schema == netproxy.DESKTOP_SCHEMA and key == "mode" else f"{schema.split('.')[-1]}.{key}"
            return values.get(name)

        return patch.object(netproxy, "_gvariant", side_effect=read)

    def test_manual_mode_reads_https_host_and_port(self):
        values = {
            "mode": "'manual'",
            "https.host": "'127.0.0.1'",
            "https.port": "7890",
            "http.host": "'127.0.0.1'",
            "http.port": "7891",
            "proxy.ignore-hosts": "['localhost', '127.0.0.0/8']",
        }
        with self.gsettings(values):
            choice = netproxy.from_desktop()
        self.assertEqual(choice.url, "http://127.0.0.1:7890")
        self.assertEqual(choice.ignore, ("localhost", "127.0.0.0/8"))

    def test_non_manual_mode_is_not_a_proxy(self):
        for mode in ("'none'", "'auto'", ""):
            with self.gsettings({"mode": mode}):
                self.assertIsNone(netproxy.from_desktop(), mode)

    def test_port_zero_is_not_a_proxy(self):
        values = {"mode": "'manual'", "https.host": "'127.0.0.1'", "https.port": "0"}
        with self.gsettings(values):
            self.assertIsNone(netproxy.from_desktop())


class BypassTests(unittest.TestCase):
    def setUp(self) -> None:
        self.choice = netproxy.Proxy(
            "http://127.0.0.1:7890", "test", ("localhost", ".corp.example", "10.0.0.0/8")
        )

    def test_listed_hosts_go_direct(self):
        self.assertTrue(netproxy.bypassed(self.choice, "http://localhost:8000/x"))
        self.assertTrue(netproxy.bypassed(self.choice, "https://ci.corp.example/x"))
        self.assertTrue(netproxy.bypassed(self.choice, "http://10.1.2.3/x"))

    def test_other_hosts_use_the_proxy(self):
        self.assertFalse(netproxy.bypassed(self.choice, "https://github.com/x"))
        self.assertFalse(netproxy.bypassed(self.choice, "http://11.0.0.1/x"))

    def test_glob_entries_from_the_desktop_setting_are_honoured(self):
        choice = netproxy.Proxy("http://127.0.0.1:7890", "test", ("127.*", "*.local", "172.2*"))
        self.assertTrue(netproxy.bypassed(choice, "http://127.0.0.1:8000/x"))
        self.assertTrue(netproxy.bypassed(choice, "http://printer.local/x"))
        self.assertTrue(netproxy.bypassed(choice, "http://172.20.1.1/x"))
        self.assertFalse(netproxy.bypassed(choice, "https://github.com/x"))

    def test_empty_list_proxies_everything(self):
        choice = netproxy.Proxy("http://127.0.0.1:7890", "test")
        self.assertFalse(netproxy.bypassed(choice, "http://localhost/x"))


class OpenRequestTests(unittest.TestCase):
    def capture(self):
        seen: list[tuple[Any, ...]] = []
        real = urllib.request.build_opener

        def fake(*handlers):
            seen.append(handlers)
            return real(*handlers)

        return seen, patch.object(urllib.request, "build_opener", side_effect=fake)

    def test_proxy_is_installed_for_both_schemes(self):
        seen, fake = self.capture()
        request = urllib.request.Request("https://github.com/x")
        with Settings({"proxy": "127.0.0.1:7890"}), fake, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(urllib.request.OpenerDirector, "open", return_value="response"):
            self.assertEqual(netproxy.open_request(request, 5.0), "response")
        proxy_handler = seen[0][0]
        self.assertEqual(
            proxy_handler.proxies,
            {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"},
        )

    def test_direct_mode_installs_an_empty_proxy_handler(self):
        """直连也要显式挡住环境变量，否则「解析结论」和实际出网会不一致。"""
        seen, fake = self.capture()
        request = urllib.request.Request("https://github.com/x")
        with Settings(), fake, patch.dict(os.environ, {}, clear=True), desktop(None), patch.object(
            urllib.request.OpenerDirector, "open", return_value="response"
        ):
            self.assertEqual(netproxy.open_request(request, 5.0), "response")
        self.assertEqual(seen[0][0].proxies, {})

    def test_bypassed_host_goes_direct_even_with_a_proxy(self):
        seen, fake = self.capture()
        request = urllib.request.Request("http://localhost:8000/x")
        choice = netproxy.Proxy("http://127.0.0.1:7890", "test", ("localhost",))
        with fake, patch.object(netproxy, "resolve", return_value=choice), patch.object(
            urllib.request.OpenerDirector, "open", return_value="response"
        ):
            netproxy.open_request(request, 5.0)
        self.assertEqual(seen[0][0].proxies, {})

    def test_timeout_is_forwarded(self):
        request = urllib.request.Request("https://github.com/x")
        with Settings(), patch.dict(os.environ, {}, clear=True), desktop(None), patch.object(
            urllib.request.OpenerDirector, "open", return_value="response"
        ) as open_:
            netproxy.open_request(request, 7.5)
        self.assertEqual(open_.call_args.kwargs.get("timeout"), 7.5)


if __name__ == "__main__":
    unittest.main()
