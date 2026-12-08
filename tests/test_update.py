"""检查更新：版本比较、发布页解析、资产挑选、各档失败的降级。

为什么值得单测：这条链路有一半是纯判断（比较语义、资产匹配），另一半是网络
（GitHub API 的三种失败：连不上、HTTP 错、返回体读不懂）。判断错会让用户被一个
假「新版本」打扰，或者被推荐一个装不上的包；网络错的文案如果回退成异常栈，
用户看到的是一段 traceback 而不是「检查更新失败」。这里两部分都钉住。
"""

import io
import json
import os
import unittest
import urllib.error
from unittest.mock import patch

from rdpflow import netproxy, update


def release_json(tag="v0.4.0", assets=(), notes="新增检查更新。", page=None):
    return {
        "tag_name": tag,
        "name": f"Release {tag}",
        "body": notes,
        "html_url": page or f"https://github.com/yib0601/rdpflow/releases/tag/{tag}",
        "published_at": "2026-12-01T10:00:00Z",
        "assets": [
            {
                "name": name,
                "browser_download_url": f"https://example.invalid/{name}",
                "size": size,
            }
            for name, size in assets
        ],
    }


class FakeResponse:
    """够用的假响应：read() 给字节，close() 记一笔。"""

    def __init__(self, payload, status=200):
        self._payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.status = status
        self.closed = False

    def read(self):
        return self._payload

    def close(self):
        self.closed = True


class VersionTests(unittest.TestCase):
    def test_parses_the_numeric_core(self):
        self.assertEqual(update.parse_version("v0.4.0"), (0, 4, 0))
        self.assertEqual(update.parse_version("0.4.0-rc1"), (0, 4, 0))
        self.assertEqual(update.parse_version("nightly"), ())

    def test_newer_compares_numerically_not_lexically(self):
        self.assertTrue(update.is_newer("v0.4.0", "0.3.3"))
        self.assertTrue(update.is_newer("v0.10.0", "0.9.9"))
        self.assertFalse(update.is_newer("v0.3.3", "0.3.3"))

    def test_trailing_zeros_do_not_count_as_newer(self):
        self.assertFalse(update.is_newer("0.4", "0.4.0"))
        self.assertFalse(update.is_newer("0.4.0.0", "0.4"))

    def test_unparseable_tags_never_announce_an_update(self):
        self.assertFalse(update.is_newer("nightly", "0.3.3"))
        self.assertFalse(update.is_newer("v0.4.0", "unknown"))
        self.assertFalse(update.is_newer("", "0.3.3"))


class AssetSelectionTests(unittest.TestCase):
    def setUp(self):
        self.assets = (
            ("RDPFlow-0.4.0-x86_64.AppImage", 80_000_000),
            ("RDPFlow-0.4.0-aarch64.AppImage", 78_000_000),
            ("RDPFlow-0.4.0-x86_64.AppImage.sha256", 120),
            ("rdpflow-0.4.0-1.noarch.rpm", 400_000),
            ("rdpflow_0.4.0-1_all.deb", 390_000),
            ("RDPFlow-Setup-0.4.0-x64.exe", 30_000_000),
        )

    def _release(self):
        return update.parse_release(release_json(assets=self.assets), current="0.3.3")

    def test_prefers_the_channel_it_runs_from(self):
        # 架构显式传进来：默认值取的是本机 platform.machine()，CI 的 arm64
        # 容器里跑同一条用例会挑到 aarch64 的包，那属于环境差异而不是回归。
        release = self._release()
        self.assertEqual(
            release.asset_for("appimage", "x86_64").name,
            "RDPFlow-0.4.0-x86_64.AppImage",
        )
        self.assertEqual(release.asset_for("deb", "x86_64").name, "rdpflow_0.4.0-1_all.deb")
        self.assertEqual(release.asset_for("rpm", "x86_64").name, "rdpflow-0.4.0-1.noarch.rpm")
        self.assertEqual(
            release.asset_for("windows", "x86_64").name, "RDPFlow-Setup-0.4.0-x64.exe"
        )

    def test_arm_machine_gets_the_arm_asset(self):
        release = self._release()
        self.assertEqual(
            release.asset_for("appimage", "aarch64").name,
            "RDPFlow-0.4.0-aarch64.AppImage",
        )

    def test_foreign_architecture_asset_is_never_recommended(self):
        # 发布页只有 arm 包时，x86_64 的用户该拿到 None（去发布页自己挑），
        # 而不是一个装不上的 aarch64 包。
        release = update.parse_release(
            release_json(assets=(("RDPFlow-0.4.0-aarch64.AppImage", 1),)), current="0.3.3"
        )
        self.assertIsNone(release.asset_for("appimage", "x86_64"))

    def test_portable_never_gets_the_windows_zip(self):
        # Linux 便携包是 -linux-<arch>.tar.gz，Windows 便携版是 -windows-<arch>-portable.zip；
        # 只看 "portable" 这个词会把 Windows 的 zip 推荐给 Linux 用户。
        release = update.parse_release(
            release_json(
                assets=(
                    ("rdpflow-0.4.0-windows-x86_64-portable.zip", 1),
                    ("rdpflow-0.4.0-linux-x86_64.tar.gz", 2),
                )
            ),
            current="0.3.4",
        )
        self.assertEqual(
            release.asset_for("portable", "x86_64").name,
            "rdpflow-0.4.0-linux-x86_64.tar.gz",
        )

    def test_source_run_is_offered_the_wheel(self):
        # 源码运行装不了 AppImage / exe，照着跑的那份是 wheel。
        release = update.parse_release(
            release_json(
                assets=(
                    ("rdpflow-0.4.0-windows-x86_64.exe", 1),
                    ("io.github.rdpflow.RDPFlow-0.4.0-x86_64.AppImage", 2),
                    ("rdpflow-0.4.0-py3-none-any.whl", 3),
                )
            ),
            current="0.3.4",
        )
        self.assertEqual(
            release.asset_for("source", "x86_64").name, "rdpflow-0.4.0-py3-none-any.whl"
        )

    def test_noarch_packages_still_match_every_architecture(self):
        release = self._release()
        for machine in ("x86_64", "aarch64"):
            with self.subTest(machine=machine):
                self.assertEqual(
                    release.asset_for("rpm", machine).name, "rdpflow-0.4.0-1.noarch.rpm"
                )

    def test_checksum_files_are_never_recommended(self):
        release = update.parse_release(
            release_json(assets=(("RDPFlow-0.4.0-x86_64.AppImage.sha256", 120),)), current="0.3.3"
        )
        self.assertIsNone(release.asset_for("appimage", "x86_64"))

    def test_no_matching_asset_falls_back_to_the_page(self):
        release = update.parse_release(release_json(assets=()), current="0.3.3")
        self.assertIsNone(release.asset_for("appimage", "x86_64"))

    def test_unrelated_assets_are_not_recommended(self):
        # 只有 Fedora 的 rpm 和校验和时，AppImage 用户该拿到 None 而不是随便一个包。
        release = update.parse_release(
            release_json(assets=(("rdpflow-0.4.0-1.noarch.rpm", 1),)), current="0.3.3"
        )
        self.assertIsNone(release.asset_for("flatpak", "x86_64"))

    def test_arm_machine_gets_the_arm_token(self):
        self.assertIn("aarch64", update.asset_tokens("appimage", "aarch64"))
        self.assertIn("aarch64", update.asset_tokens("appimage", "arm64"))
        self.assertIn("x86_64", update.asset_tokens("appimage", "x86_64"))


class FetchTests(unittest.TestCase):
    def test_latest_release_becomes_a_release_object(self):
        response = FakeResponse(release_json(assets=(("RDPFlow-0.4.0-x86_64.AppImage", 1),)))
        release = update.fetch_latest("0.3.3", channel="appimage", opener=lambda url, timeout: response)
        self.assertTrue(release.has_update)
        self.assertEqual(release.version, "0.4.0")
        self.assertEqual(release.assets[0].name, "RDPFlow-0.4.0-x86_64.AppImage")
        self.assertTrue(response.closed)

    def test_same_version_is_not_an_update(self):
        response = FakeResponse(release_json(tag="v0.3.3"))
        release = update.fetch_latest("0.3.3", channel="rpm", opener=lambda url, timeout: response)
        self.assertFalse(release.has_update)

    def test_list_payload_picks_the_highest_tag(self):
        payload = [release_json(tag="v0.3.2"), release_json(tag="v0.10.0"), release_json(tag="v0.4.0")]
        release = update.fetch_latest(
            "0.3.3", channel="source", opener=lambda url, timeout: FakeResponse(payload)
        )
        self.assertEqual(release.tag, "v0.10.0")

    def test_404_is_reported_as_a_missing_release(self):
        def opener(url, timeout):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))

        with self.assertRaises(update.UpdateError) as caught:
            update.fetch_latest("0.3.3", channel="rpm", opener=opener)
        self.assertEqual(caught.exception.kind, update.UpdateError.HTTP)
        self.assertIn("Release", update.describe_error(caught.exception))

    def test_network_failure_is_reported_as_network(self):
        def opener(url, timeout):
            raise urllib.error.URLError("proxy refused")

        with self.assertRaises(update.UpdateError) as caught:
            update.fetch_latest("0.3.3", channel="rpm", opener=opener)
        self.assertEqual(caught.exception.kind, update.UpdateError.NETWORK)
        self.assertIn("网络不通", update.describe_error(caught.exception))

    def test_garbage_payload_is_reported_as_payload(self):
        with self.assertRaises(update.UpdateError) as caught:
            update.fetch_latest(
                "0.3.3", channel="rpm", opener=lambda url, timeout: FakeResponse(b"<html>")
            )
        self.assertEqual(caught.exception.kind, update.UpdateError.PAYLOAD)

    def test_release_without_a_tag_is_rejected(self):
        with self.assertRaises(update.UpdateError):
            update.fetch_latest(
                "0.3.3", channel="rpm", opener=lambda url, timeout: FakeResponse({"name": "x"})
            )

    def test_request_carries_the_headers_github_demands(self):
        """没有 User-Agent 时 GitHub 直接 403，这里钉住真正发出去的请求。"""
        captured = {}

        def fake_open(request, timeout=None):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse(release_json())

        with patch.object(netproxy, "open_request", fake_open):
            update.fetch_latest("0.3.3", channel="rpm")

        request = captured["request"]
        self.assertEqual(request.get_header("User-agent"), update.USER_AGENT)
        self.assertEqual(request.get_header("Accept"), "application/vnd.github+json")
        self.assertEqual(captured["timeout"], update.DEFAULT_TIMEOUT)
        self.assertTrue(request.full_url.endswith("/releases/latest"))


class ChannelTests(unittest.TestCase):
    def test_appimage_env_var_wins(self):
        with patch.dict(update.os.environ, {"APPIMAGE": "/tmp/RDPFlow.AppImage"}, clear=False):
            self.assertEqual(update.detect_channel(), "appimage")

    def test_flatpak_marker_file_is_honoured(self):
        with patch.dict(update.os.environ, {"APPIMAGE": ""}, clear=False):
            with patch.object(update.os.path, "exists", return_value=True):
                self.assertEqual(update.detect_channel(), "flatpak")

    def test_user_site_packages_is_source_not_rpm(self):
        """pip --user 装的包在 ~/.local/…/site-packages，必须走 wheel，不是 rpm。"""
        fake = os.path.join(os.path.expanduser("~"), ".local", "lib", "python3.15", "site-packages", "rdpflow", "update.py")
        with patch.dict(update.os.environ, {"APPIMAGE": ""}, clear=False):
            with patch.object(update.os.path, "exists", return_value=False):
                with patch.object(update, "__file__", fake):
                    self.assertEqual(update.detect_channel(), "source")

    def test_system_package_in_libexec_is_rpm(self):
        """RPM 把包放在 /usr/libexec/rdpflow：不在 home、也不在 site-packages 下，
        按老判据会退成 source，于是给用户推荐 wheel（Debian 的最小 python3 没有 pip）。"""
        with patch.dict(update.os.environ, {"APPIMAGE": ""}, clear=False):
            with patch.object(update, "__file__", "/usr/libexec/rdpflow/update.py"):
                with patch.object(update, "_os_release_ids", return_value={"fedora"}):
                    with patch.object(update.os.path, "exists", return_value=False):
                        self.assertEqual(update.detect_channel(), "rpm")

    def test_system_package_in_usr_lib_is_deb(self):
        with patch.dict(update.os.environ, {"APPIMAGE": ""}, clear=False):
            with patch.object(update, "__file__", "/usr/lib/rdpflow/update.py"):
                with patch.object(update, "_os_release_ids", return_value={"ubuntu", "debian"}):
                    with patch.object(update.os.path, "exists", return_value=False):
                        self.assertEqual(update.detect_channel(), "deb")

    def test_rpm_install_with_system_launcher_is_not_portable(self):
        """RPM 的 /usr/libexec/rdpflow 上一级是 /usr，而 /usr/bin/rdpflow 正是它
        自己的启动器；据此判成便携包会拿 tar.gz 去覆盖 /usr/lib/rdpflow。"""
        def exists(path):
            return str(path) == "/usr/bin/rdpflow"

        with patch.dict(update.os.environ, {"APPIMAGE": ""}, clear=False):
            with patch.object(update, "__file__", "/usr/libexec/rdpflow/update.py"):
                with patch.object(update, "_os_release_ids", return_value={"fedora"}):
                    with patch.object(update.os.path, "exists", side_effect=exists):
                        self.assertEqual(update.detect_channel(), "rpm")

    def test_deb_install_with_system_launcher_is_not_portable(self):
        """deb 的 /usr/lib/rdpflow 上一级恰好是 /usr/lib：root 是 /usr，不能算便携包。"""
        def exists(path):
            return str(path) == "/usr/bin/rdpflow"

        with patch.dict(update.os.environ, {"APPIMAGE": ""}, clear=False):
            with patch.object(update, "__file__", "/usr/lib/rdpflow/update.py"):
                with patch.object(update, "_os_release_ids", return_value={"ubuntu"}):
                    with patch.object(update.os.path, "exists", side_effect=exists):
                        self.assertEqual(update.detect_channel(), "deb")

    def test_unpacked_bundle_in_opt_is_portable(self):
        """便携包 <root>/lib/rdpflow + <root>/bin/rdpflow 解在 /opt 也得认成 portable。"""
        def exists(path):
            return str(path) == "/opt/rdpflow/bin/rdpflow"

        with patch.dict(update.os.environ, {"APPIMAGE": ""}, clear=False):
            with patch.object(update, "__file__", "/opt/rdpflow/lib/rdpflow/update.py"):
                with patch.object(update.os.path, "exists", side_effect=exists):
                    self.assertEqual(update.detect_channel(), "portable")

    def test_package_family_reads_os_release(self):
        with patch.object(update, "_os_release_ids", return_value={"opensuse-tumbleweed"}):
            self.assertEqual(update._package_family(), "rpm")
        with patch.object(update, "_os_release_ids", return_value={"debian"}):
            with patch.object(update.os.path, "exists", return_value=False):
                self.assertEqual(update._package_family(), "deb")

    def test_query_url_differs_for_source_runs(self):
        self.assertTrue(update.api_url("source").endswith("?per_page=5"))
        self.assertTrue(update.api_url("rpm").endswith("/latest"))


class NoteSummaryTests(unittest.TestCase):
    """弹窗位置只有几行：摘要必须短、必须是「改了什么」，且不能把安装命令带出来。"""

    def test_list_items_become_the_summary(self):
        notes = (
            "## 更新内容\n\n"
            "- **全屏会话控制条**，铺满屏幕时也能退出全屏\n"
            "- 修复 `RDPFLOW_SESSION` 残留进程\n\n"
            "## 安装\n\n```bash\nflatpak install ./RDPFlow.flatpak\n```\n"
        )
        summary = update.summarize_notes(notes)
        self.assertEqual(
            summary,
            "全屏会话控制条，铺满屏幕时也能退出全屏\n修复 RDPFLOW_SESSION 残留进程",
        )

    def test_install_guides_alone_yield_nothing(self):
        """整篇都是安装步骤时宁可空着，也不要把 `**Flatpak (x86_64)**` 当成要点。"""
        notes = (
            "**Flatpak (x86_64 / aarch64)**\n\n```bash\nflatpak install --user ./x.flatpak\n```\n\n"
            "**AppImage**\n\n```bash\nchmod +x ./x.AppImage\n```\n"
        )
        self.assertEqual(update.summarize_notes(notes), "")

    def test_prose_only_release_falls_back_to_its_paragraphs(self):
        self.assertEqual(
            update.summarize_notes("这一版只修了一个崩溃。\n\n顺手调了图标。"),
            "这一版只修了一个崩溃。\n顺手调了图标。",
        )

    def test_summary_is_capped_and_deduplicated(self):
        notes = "- " + "很长的一条" * 40 + "\n- 重复项\n- 重复项\n- 第三条\n- 第四条"
        summary = update.summarize_notes(notes, limit=3, width=20)
        lines = summary.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(len(line) <= 20 for line in lines), lines)
        self.assertEqual(lines[1], "重复项")

    def test_markdown_link_keeps_its_text_and_drops_the_url(self):
        self.assertEqual(
            update.summarize_notes("- 见 [安装说明](https://example.invalid/x)"),
            "见 安装说明",
        )


if __name__ == "__main__":
    unittest.main()
