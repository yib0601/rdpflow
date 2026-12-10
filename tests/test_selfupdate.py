"""自更新链路单测：下载校验、各渠道安装方案、执行与重启命令。

这些测试刻意不碰网络、不装包、不起图形会话 —— 下载器注入 opener，安装器注入
runner，重启只算命令不改进程。这样在 CI 里也能把「点一下立即更新」背后的
每一步钉住，避免某天改了打包形态却没人发现更新按钮悄悄失效。
"""

import io
import os
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from rdpflow import selfupdate
from rdpflow.update import Asset


def make_asset(name="rdpflow-0.3.7-x86_64.AppImage", size=None, url=None):
    payload = b"x" * 128
    return Asset(
        name=name,
        url=url or f"https://example.invalid/{name}",
        size=len(payload) if size is None else size,
    ), payload


class FakeResponse:
    def __init__(self, payload, content_length=None):
        self.stream = io.BytesIO(payload)
        self.headers = {}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)
        self.closed = False

    def read(self, size=-1):
        return self.stream.read(size)

    def close(self):
        self.closed = True


class DownloadTests(unittest.TestCase):
    def test_download_streams_and_reports_progress(self):
        asset, payload = make_asset()
        events = []

        def opener(url, timeout):
            self.assertIn(asset.name, url)
            return FakeResponse(payload, content_length=len(payload))

        with tempfile.TemporaryDirectory() as scratch:
            target = selfupdate.download(
                asset, scratch, progress=lambda done, total: events.append((done, total)), opener=opener
            )
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(events[-1], (len(payload), len(payload)))
            self.assertTrue(all(total == len(payload) for _, total in events))

    def test_download_uses_asset_size_when_no_header(self):
        asset, payload = make_asset()
        events = []
        with tempfile.TemporaryDirectory() as scratch:
            selfupdate.download(
                asset,
                scratch,
                progress=lambda done, total: events.append((done, total)),
                opener=lambda url, timeout: FakeResponse(payload),
            )
        self.assertEqual(events[-1], (len(payload), len(payload)))

    def test_download_rejects_size_mismatch_and_removes_partial(self):
        asset, payload = make_asset(size=999)
        with tempfile.TemporaryDirectory() as scratch:
            with self.assertRaises(selfupdate.InstallError):
                selfupdate.download(asset, scratch, opener=lambda url, timeout: FakeResponse(payload))
            self.assertEqual(list(Path(scratch).iterdir()), [])

    def test_download_wraps_network_error(self):
        asset, _ = make_asset()

        def opener(url, timeout):
            raise OSError("connection refused")

        with tempfile.TemporaryDirectory() as scratch:
            with self.assertRaises(selfupdate.InstallError) as caught:
                selfupdate.download(asset, scratch, opener=opener)
            self.assertIn("connection refused", caught.exception.detail)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.asset, _ = make_asset()
        self.downloaded = Path("/tmp/rdpflow-test-asset")

    def test_appimage_plan_targets_current_binary(self):
        plan = selfupdate.make_plan(self.asset, "appimage", self.downloaded, appimage_path="/opt/RDPFlow.AppImage")
        self.assertEqual(plan.kind, "appimage")
        self.assertEqual(str(plan.target), "/opt/RDPFlow.AppImage")

    def test_portable_plan_targets_bundle_root(self):
        plan = selfupdate.make_plan(self.asset, "portable", self.downloaded)
        self.assertEqual(plan.kind, "portable")
        self.assertIsNotNone(plan.target)

    def test_windows_installer_command(self):
        plan = selfupdate.make_plan(self.asset, "windows", self.downloaded)
        self.assertEqual(plan.kind, "installer")
        self.assertTrue(plan.restarts_installer)
        command = plan.commands[0]
        self.assertEqual(command[1:], (
            "/VERYSILENT", "/SUPPRESSMSGBOXES", "/RESTARTAPPLICATIONS", "/CLOSEAPPLICATIONS"
        ))

    @staticmethod
    def _has_sequence(command, sequence):
        """提权前缀长短随环境变（pkexec 一段，sudo -n 两段），只钉住动作片段。"""
        width = len(sequence)
        return any(
            command[i:i + width] == sequence
            for i in range(len(command) - width + 1)
        )

    def test_package_and_flatpak_commands(self):
        deb = selfupdate.make_plan(self.asset, "deb", self.downloaded)
        self.assertTrue(self._has_sequence(deb.commands[0], ("dpkg", "-i")))
        rpm = selfupdate.make_plan(self.asset, "rpm", self.downloaded)
        self.assertTrue(self._has_sequence(rpm.commands[0], ("rpm", "-Uvh")))
        flatpak = selfupdate.make_plan(self.asset, "flatpak", self.downloaded)
        self.assertEqual(flatpak.commands[0][:2], ("flatpak", "install"))
        wheel = selfupdate.make_plan(self.asset, "source", self.downloaded)
        self.assertIn("pip", wheel.commands[0])

    def test_unsigned_rpm_skips_signature_check(self):
        """CI 打出的 rpm 不签名，rpm 6 默认策略会拒装，方案必须自带 --nosignature。"""
        with patch.object(selfupdate, "rpm_signatures", return_value=()):
            plan = selfupdate.make_plan(self.asset, "rpm", self.downloaded)
        self.assertIn("--nosignature", plan.commands[0])
        self.assertTrue(self._has_sequence(plan.commands[0], ("rpm", "-Uvh")))

    def test_signed_rpm_keeps_signature_check(self):
        """包里有签名（哪怕密钥不在本机）就不能跳过验签，让 rpm 自己报错。"""
        with patch.object(selfupdate, "rpm_signatures", return_value=("RSA/SHA256, Key ID abc",)):
            plan = selfupdate.make_plan(self.asset, "rpm", self.downloaded)
        self.assertNotIn("--nosignature", plan.commands[0])

    def test_unknown_signature_state_keeps_signature_check(self):
        """读不出签名时按「有签名」处理：放松验签的代价比多报一次错误大。"""
        with patch.object(selfupdate, "rpm_signatures", return_value=None):
            plan = selfupdate.make_plan(self.asset, "rpm", self.downloaded)
        self.assertNotIn("--nosignature", plan.commands[0])

    def test_rpm_signatures_reads_query_output(self):
        unsigned = subprocess.CompletedProcess(args=("rpm",), returncode=0, stdout="", stderr="")
        signed = subprocess.CompletedProcess(
            args=("rpm",), returncode=0, stdout="RSA/SHA256, Key ID 1\n\n", stderr=""
        )
        broken = subprocess.CompletedProcess(args=("rpm",), returncode=1, stdout="", stderr="no such file")
        with patch("rdpflow.selfupdate.subprocess.run", return_value=unsigned):
            self.assertEqual(selfupdate.rpm_signatures(Path("/tmp/a.rpm")), ())
        with patch("rdpflow.selfupdate.subprocess.run", return_value=signed):
            self.assertEqual(selfupdate.rpm_signatures(Path("/tmp/a.rpm")), ("RSA/SHA256, Key ID 1",))
        with patch("rdpflow.selfupdate.subprocess.run", return_value=broken):
            self.assertIsNone(selfupdate.rpm_signatures(Path("/tmp/a.rpm")))
        with patch("rdpflow.selfupdate.subprocess.run", side_effect=OSError("no rpm")):
            self.assertIsNone(selfupdate.rpm_signatures(Path("/tmp/a.rpm")))

    def test_package_falls_back_to_sudo_without_pkexec(self):
        # CI runner 没有 pkexec，提权前缀变成 sudo -n 两段；动作片段不能跟着错位。
        with patch.object(selfupdate.shutil, "which", return_value=None):
            deb = selfupdate.make_plan(self.asset, "deb", self.downloaded)
        self.assertEqual(deb.commands[0][:2], ("sudo", "-n"))
        self.assertTrue(self._has_sequence(deb.commands[0], ("dpkg", "-i")))

    def test_channel_detected_when_not_given(self):
        with patch.object(selfupdate, "detect_channel", return_value="appimage"):
            plan = selfupdate.make_plan(self.asset, None, self.downloaded, appimage_path="/tmp/app.AppImage")
        self.assertEqual(plan.kind, "appimage")


class ExecuteTests(unittest.TestCase):
    def setUp(self):
        self.asset, _ = make_asset()

    def test_wheel_runs_command_through_runner(self):
        asset, _ = make_asset(name="rdpflow-0.3.7-py3-none-any.whl")
        plan = selfupdate.make_plan(asset, "source", Path("/tmp/pkg.whl"))
        seen = []
        selfupdate.execute(plan, runner=lambda command: seen.append(command))
        self.assertEqual(seen, list(plan.commands))

    def test_run_surfaces_command_stderr_on_failure(self):
        """安装失败时界面必须拿到命令的真实报错，而不只是退出码。"""
        failed = subprocess.CompletedProcess(
            args=("python3", "-m", "pip", "install"),
            returncode=1,
            stdout="",
            stderr="ERROR: No matching distribution found for rdpflow",
        )
        # pip 是否存在与被测逻辑无关，这里钉住「走 pip 且 pip 报错」这条路径。
        with patch.object(selfupdate, "pip_available", return_value=True):
            with patch("rdpflow.selfupdate.subprocess.run", return_value=failed):
                with self.assertRaises(selfupdate.InstallError) as caught:
                    selfupdate.execute(
                        selfupdate.make_plan(self.asset, "source", Path("/tmp/pkg.whl"))
                    )
        self.assertIn("exited with status 1", caught.exception.detail)
        self.assertIn("No matching distribution found", caught.exception.detail)

    def test_run_truncates_long_output(self):
        """超长日志只留末尾，避免把界面文案撑爆。"""
        failed = subprocess.CompletedProcess(args=("x",), returncode=1, stdout="", stderr="E" * 5000)
        with patch.object(selfupdate, "pip_available", return_value=True):
            with patch("rdpflow.selfupdate.subprocess.run", return_value=failed):
                with self.assertRaises(selfupdate.InstallError) as caught:
                    selfupdate.execute(
                        selfupdate.make_plan(self.asset, "source", Path("/tmp/pkg.whl"))
                    )
        self.assertLessEqual(len(caught.exception.detail), 2100)
        self.assertIn("…" + "E" * 2000, caught.exception.detail)

    def test_appimage_replaces_target_and_sets_executable(self):
        with tempfile.TemporaryDirectory() as scratch:
            downloaded = Path(scratch) / "new.AppImage"
            downloaded.write_bytes(b"new")
            target = Path(scratch) / "RDPFlow.AppImage"
            target.write_bytes(b"old")
            plan = selfupdate.make_plan(self.asset, "appimage", downloaded, appimage_path=str(target))
            selfupdate.execute(plan)
            self.assertEqual(target.read_bytes(), b"new")
            self.assertTrue(target.stat().st_mode & 0o111)

    def test_portable_replaces_lib_source(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "bundle"
            old = root / "lib" / "rdpflow"
            old.mkdir(parents=True)
            (old / "old.txt").write_text("old")

            archive = Path(scratch) / "pack.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                payload = Path(scratch) / "payload" / "lib" / "rdpflow"
                payload.mkdir(parents=True)
                (payload / "new.txt").write_text("new")
                tar.add(payload, arcname="rdpflow-0.3.7/lib/rdpflow")

            plan = selfupdate.make_plan(self.asset, "portable", archive)
            with patch.object(selfupdate, "portable_root", return_value=root):
                # make_plan 在 patch 之外已把 target 定成真的便携根；这里直接重建方案。
                plan = selfupdate.make_plan(self.asset, "portable", archive)
                plan = selfupdate.UpdatePlan(
                    plan.channel, plan.asset, plan.kind, plan.downloaded, target=root
                )
                selfupdate.execute(plan)
            self.assertEqual((root / "lib" / "rdpflow" / "new.txt").read_text(), "new")
            self.assertFalse((root / "lib" / "rdpflow" / "old.txt").exists())

    def test_portable_refuses_system_install_target(self):
        """误判成便携包时也不能动系统目录：宁可直接拒绝，也不要 EACCES 或绕过包管理器。"""
        for target in ("/usr/lib/rdpflow", "/usr", "/"):
            with self.subTest(target=target):
                plan = selfupdate.UpdatePlan(
                    "portable", self.asset, "portable", Path("/nonexistent.tar.gz"),
                    target=Path(target),
                )
                with self.assertRaises(selfupdate.InstallError) as caught:
                    selfupdate.execute(plan)
                self.assertIn("system-managed", caught.exception.detail)

    def test_portable_rejects_unsafe_archive(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "bundle"
            archive = Path(scratch) / "evil.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                payload = Path(scratch) / "lib" / "rdpflow"
                payload.mkdir(parents=True, exist_ok=True)
                (payload / "x").write_text("x")
                tar.add(payload, arcname="../lib/rdpflow")
            plan = selfupdate.UpdatePlan("portable", self.asset, "portable", archive, target=root)
            with self.assertRaises(selfupdate.InstallError):
                selfupdate.execute(plan)


def make_wheel(directory, files=None, dist="rdpflow", version="0.3.25", extra=()):
    """造一个够真的 wheel：顶层模块目录 + ``.dist-info``，内容按需追加。

    真 wheel 也就是这个骨架，因此不必为了测「不用 pip 也能装」去拉一个真包。
    """
    path = Path(directory) / f"{dist}-{version}-py3-none-any.whl"
    payload = dict(files or {f"{dist}/__init__.py": f'__version__ = "{version}"\n'})
    payload[f"{dist}-{version}.dist-info/METADATA"] = f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n"
    payload.update(dict(extra))
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in payload.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o644 << 16
            archive.writestr(info, body)
    return path


class WheelFallbackTests(unittest.TestCase):
    """没有 pip 也要能把 wheel 装上：纯 Python 的 wheel 就是一个 zip。"""

    def setUp(self):
        self.asset, _ = make_asset(name="rdpflow-0.3.25-py3-none-any.whl")

    def test_unpacks_module_and_metadata(self):
        with tempfile.TemporaryDirectory() as scratch:
            target = Path(scratch) / "site-packages"
            selfupdate.install_wheel(make_wheel(scratch), target)
            self.assertEqual(
                (target / "rdpflow" / "__init__.py").read_text().strip(),
                '__version__ = "0.3.25"',
            )
            self.assertTrue((target / "rdpflow-0.3.25.dist-info" / "METADATA").is_file())

    def test_missing_pip_falls_back_instead_of_failing(self):
        """用户的真实故障：/usr/bin/python3 没有 pip 模块，更新死在这里。"""
        with tempfile.TemporaryDirectory() as scratch:
            wheel = make_wheel(scratch)
            target = Path(scratch) / "site-packages"
            plan = selfupdate.make_plan(self.asset, "source", wheel)
            with patch.object(selfupdate, "pip_available", return_value=False):
                with patch.object(selfupdate, "wheel_site_dir", return_value=target):
                    selfupdate.execute(plan)
            self.assertTrue((target / "rdpflow" / "__init__.py").is_file())

    def test_externally_managed_pip_falls_back(self):
        """PEP 668 的系统解释器：pip 存在但拒绝写 site-packages。"""
        failed = subprocess.CompletedProcess(
            args=("python3", "-m", "pip", "install"),
            returncode=1,
            stdout="",
            stderr="error: externally-managed-environment",
        )
        with tempfile.TemporaryDirectory() as scratch:
            wheel = make_wheel(scratch)
            target = Path(scratch) / "site-packages"
            plan = selfupdate.make_plan(self.asset, "source", wheel)
            with patch.object(selfupdate, "pip_available", return_value=True):
                with patch.object(selfupdate, "wheel_site_dir", return_value=target):
                    with patch("rdpflow.selfupdate.subprocess.run", return_value=failed):
                        selfupdate.execute(plan)
            self.assertTrue((target / "rdpflow" / "__init__.py").is_file())

    def test_previous_version_files_are_removed(self):
        """新 wheel 的文件清单就是最终状态，上一版多出来的模块必须消失。"""
        with tempfile.TemporaryDirectory() as scratch:
            target = Path(scratch) / "site-packages"
            (target / "rdpflow").mkdir(parents=True)
            (target / "rdpflow" / "gone.py").write_text("old")
            (target / "rdpflow-0.3.24.dist-info").mkdir()
            selfupdate.install_wheel(make_wheel(scratch), target)
            self.assertFalse((target / "rdpflow" / "gone.py").exists())
            self.assertFalse((target / "rdpflow-0.3.24.dist-info").exists())
            self.assertTrue((target / "rdpflow" / "__init__.py").is_file())

    def test_wheel_data_purelib_lands_in_site_packages(self):
        with tempfile.TemporaryDirectory() as scratch:
            wheel = make_wheel(
                scratch,
                extra={"rdpflow-0.3.25.data/purelib/rdpflow/extra.py": "x = 1\n"},
            )
            target = Path(scratch) / "site-packages"
            selfupdate.install_wheel(wheel, target)
            self.assertTrue((target / "rdpflow" / "extra.py").is_file())
            self.assertFalse((target / "rdpflow-0.3.25.data").exists())

    def test_untrusted_wheel_member_is_refused(self):
        with tempfile.TemporaryDirectory() as scratch:
            wheel = make_wheel(scratch, extra={"../escape.py": "x = 1\n"})
            with self.assertRaises(selfupdate.InstallError):
                selfupdate.install_wheel(wheel, Path(scratch) / "site-packages")

    def test_wheel_without_dist_info_is_refused(self):
        with tempfile.TemporaryDirectory() as scratch:
            wheel = Path(scratch) / "bad.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("rdpflow/__init__.py", "")
            with self.assertRaises(selfupdate.InstallError):
                selfupdate.install_wheel(wheel, Path(scratch) / "site-packages")

    def test_unwritable_system_site_falls_back_to_user_site(self):
        """系统 site-packages 不可写时退到用户目录，同样在 sys.path 上。"""
        with tempfile.TemporaryDirectory() as scratch:
            user_site = Path(scratch) / "user-site"
            with patch.object(selfupdate.sysconfig, "get_path", return_value=str(Path(scratch) / "ro")):
                with patch.object(selfupdate, "_writable", side_effect=[False, True]):
                    with patch.object(selfupdate.site, "getusersitepackages", return_value=str(user_site)):
                        self.assertEqual(selfupdate.wheel_site_dir(), user_site)


class RestartTests(unittest.TestCase):
    def test_restart_launches_command_with_new_session(self):
        asset, _ = make_asset()
        plan = selfupdate.make_plan(asset, "source", Path("/tmp/pkg.whl"))
        seen = []
        selfupdate.restart(plan, launcher=lambda command, env: seen.append((command, env)))
        self.assertEqual(len(seen), 1)
        self.assertIn("rdpflow", seen[0][0])
        self.assertIn("PYTHONPATH", seen[0][1])

    def test_appimage_restart_launches_target(self):
        asset, _ = make_asset()
        plan = selfupdate.make_plan(asset, "appimage", Path("/tmp/new.AppImage"), appimage_path="/opt/RDPFlow.AppImage")
        command, _ = selfupdate.restart_command(plan)
        self.assertEqual(command, ["/opt/RDPFlow.AppImage"])


if __name__ == "__main__":
    unittest.main()
