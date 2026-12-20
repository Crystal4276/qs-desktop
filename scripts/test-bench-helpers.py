#!/usr/bin/env python3
"""Unit tests for the shared isolated bench library scripts/tests/bench.py."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from tests import bench


class BenchHelpersTest(unittest.TestCase):
    def test_isolated_env_scrubs_host_session_vars_and_sets_private_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qsbh-", dir="/tmp") as tmp:
            work = Path(tmp)
            bindir = bench.install_stubs(work / "bin")
            saved = {}
            poison = {k: f"host-sentinel-{k}" for k in bench.HOST_SESSION_VARS}
            for k, v in poison.items():
                saved[k] = os.environ.get(k)
                os.environ[k] = v
            try:
                env, rt = bench.isolated_env(work, bindir=bindir, isolate_home=True, extra={"CUSTOM_FLAG": "yes"})
            finally:
                for k, old in saved.items():
                    if old is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = old

            self.assertEqual(rt, work / "r")
            self.assertEqual(stat.S_IMODE(rt.stat().st_mode), 0o700)
            self.assertEqual(env["HOME"], str(work / "home"))
            self.assertTrue((work / "home").is_dir())
            self.assertEqual(env["XDG_RUNTIME_DIR"], str(rt))
            self.assertEqual(env["XDG_CONFIG_HOME"], str(work / "config"))
            self.assertEqual(env["XDG_DATA_HOME"], str(work / "data"))
            self.assertEqual(env["XDG_STATE_HOME"], str(work / "state"))
            self.assertEqual(env["XDG_CACHE_HOME"], str(work / "cache"))
            self.assertEqual(env["QT_QPA_PLATFORMTHEME"], "qt6ct")
            self.assertEqual(env["QS_TEST"], "1")
            self.assertEqual(env["NO_COLOR"], "1")
            self.assertEqual(env["GIO_USE_VFS"], "local")
            self.assertEqual(env["GVFS_DISABLE_FUSE"], "1")
            self.assertEqual(env["CUSTOM_FLAG"], "yes")
            self.assertTrue(env["PATH"].startswith(f"{bindir}:"))
            qt6ct_conf = work / "config/qt6ct/qt6ct.conf"
            self.assertTrue(qt6ct_conf.is_file())
            self.assertIn(f"icon_theme={bench.DEFAULT_ICON_THEME}", qt6ct_conf.read_text())
            gtk3_conf = work / "config/gtk-3.0/settings.ini"
            self.assertTrue(gtk3_conf.is_file())
            self.assertIn(f"gtk-icon-theme-name={bench.DEFAULT_ICON_THEME}", gtk3_conf.read_text())
            for k in poison:
                self.assertNotIn(k, env)
            for name in bench.SENSITIVE_STUBS:
                stub = bindir / name
                self.assertTrue(stub.exists() and os.access(stub, os.X_OK), name)
                res = subprocess.run([str(stub)], stdin=subprocess.DEVNULL, capture_output=True)
                self.assertEqual(res.returncode, 1)

            # icon_theme=None scrubs inherited QT_QPA_PLATFORMTHEME unless overridden via extra.
            prev_qpa = os.environ.get("QT_QPA_PLATFORMTHEME")
            os.environ["QT_QPA_PLATFORMTHEME"] = "gtk3"
            try:
                env_no_theme, _ = bench.isolated_env(work / "no-theme", icon_theme=None)
                self.assertNotIn("QT_QPA_PLATFORMTHEME", env_no_theme)
                env_extra_theme, _ = bench.isolated_env(
                    work / "extra-theme", icon_theme=None, extra={"QT_QPA_PLATFORMTHEME": "qt6ct"}
                )
                self.assertEqual(env_extra_theme["QT_QPA_PLATFORMTHEME"], "qt6ct")
            finally:
                if prev_qpa is None:
                    os.environ.pop("QT_QPA_PLATFORMTHEME", None)
                else:
                    os.environ["QT_QPA_PLATFORMTHEME"] = prev_qpa

    def test_isolated_env_icon_theme_override_and_real_quickshell_resolution(self) -> None:
        probe_qml = (
            "import QtQuick\n"
            "import Quickshell\n"
            "ShellRoot {\n"
            '    Image { id: img; source: Quickshell.iconPath("blueman-tray-active", true) }\n'
            "    Timer {\n"
            "        interval: 120; running: true\n"
            "        onTriggered: {\n"
            '            console.log("ICON_PATH=" + Quickshell.iconPath("blueman-tray-active", true) + " STATUS=" + img.status);\n'
            "            Qt.quit();\n"
            "        }\n"
            "    }\n"
            "}\n"
        )

        def run_probe(theme: str | None) -> str:
            with tempfile.TemporaryDirectory(prefix="qsbh-icon-", dir="/tmp") as tmp:
                work = Path(tmp)
                root = work / "shell"
                root.mkdir()
                (root / "shell.qml").write_text(probe_qml)
                env, rt = bench.isolated_env(
                    work,
                    icon_theme=theme,
                    extra={"QT_QPA_PLATFORM": "offscreen"},
                )
                try:
                    res = subprocess.run(
                        ["dbus-run-session", "--", "qs", "-p", str(root)],
                        env=env,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    return res.stdout + res.stderr
                finally:
                    bench.cleanup_bench(rt)

        # Default explicit Papirus-Dark resolves a Papirus-specific icon even without //@ pragma IconTheme.
        out_papirus = run_probe(bench.DEFAULT_ICON_THEME)
        self.assertIn("ICON_PATH=image://icon/blueman-tray-active STATUS=1", out_papirus)

        # Counter-proof: switching the explicit bench theme to hicolor does not resolve the Papirus-only icon.
        out_hicolor = run_probe("hicolor")
        self.assertIn("ICON_PATH= STATUS=0", out_hicolor)

    def test_copy_repo_excludes_private_and_vcs_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qsbh-", dir="/tmp") as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            for rel in (
                "services/Audio.qml",
                ".git/HEAD",
                ".shots/a.png",
                "__pycache__/x.pyc",
                ".codex/secret",
                ".superpowers/plan.md",
                "archive.zip",
            ):
                p = src / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
            bench.copy_repo(dst, repo=src)
            self.assertTrue((dst / "services/Audio.qml").exists())
            for excluded in (".git", ".shots", "__pycache__", ".codex", ".superpowers", "archive.zip"):
                self.assertFalse((dst / excluded).exists(), excluded)

    def test_qs_ipc_rejects_non_numeric_pid(self) -> None:
        for bad in ("desktop", "", "-c desktop", "123abc"):
            with self.assertRaises(ValueError):
                bench.qs_ipc(bad, "outputs", "blocks")

    def test_analyze_log_separates_qt_mismatch_and_detects_qml_errors(self) -> None:
        log = "\n".join([
            "\x1b[33m  WARN\x1b[0m: Quickshell was built against Qt 6.12.0 but the system has updated to Qt 6.12.1",
            "\x1b[33m  WARN\x1b[0m: Quickshell was built against Qt 6.12.0 but the system has updated to Qt 6.12.1",
            "\x1b[33m  WARN\x1b[97m scene\x1b[0m: @modules/bar/Bar.qml[10:5]: Unable to assign [undefined] to bool",
            "\x1b[31m ERROR\x1b[0m quickshell.service.pipewire.loop: Failed to connect pipewire context",
            "  WARN quickshell.service.pipewire.loop: Transient pipewire warning",
            "  WARN scene: Cannot open: /tmp/corrupt.png",
            "  WARN qml: General non-scene warning",
            "  INFO: Configuration Loaded",
        ])
        analysis = bench.analyze_log(log)
        self.assertEqual(len(analysis.qt_mismatches), 1, analysis.qt_mismatches)
        self.assertIn("Quickshell was built against Qt 6.12.0", analysis.qt_mismatches[0])
        self.assertNotIn("\x1b", analysis.qt_mismatches[0])
        self.assertEqual(len(analysis.issues), 4, analysis.issues)
        self.assertTrue(all("\x1b" not in line for line in analysis.issues))

        filtered = bench.analyze_log(log, ignore_patterns=("Cannot open:",), allow_pipewire=True)
        self.assertEqual(len(filtered.qt_mismatches), 1)
        self.assertEqual(len(filtered.issues), 1, filtered.issues)
        self.assertIn("Unable to assign", filtered.issues[0])

        strict = bench.analyze_log(log, ignore_patterns=("Cannot open:",), allow_pipewire=True, strict_warnings=True)
        self.assertEqual(len(strict.qt_mismatches), 1)
        self.assertEqual(len(strict.issues), 2, strict.issues)
        self.assertTrue(any("General non-scene warning" in line for line in strict.issues))

        # Backwards-compatible helper matches analyze_log().issues.
        self.assertEqual(
            bench.find_log_issues(log, ignore_patterns=("Cannot open:",), allow_pipewire=True),
            list(filtered.issues),
        )

    def test_wait_for_detects_early_process_exit(self) -> None:
        proc = subprocess.Popen(["sh", "-c", "exit 7"], stdin=subprocess.DEVNULL)
        proc.wait(timeout=5)
        with self.assertRaises(RuntimeError) as ctx:
            bench.wait_for(lambda: False, "never ready", timeout=2, proc=proc)
        self.assertIn("code 7", str(ctx.exception))

    def test_assert_clean_log_reports_qt_mismatch_separately_and_still_fails_on_qml_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qsbh-", dir="/tmp") as tmp:
            log = Path(tmp) / "qs.log"
            log.write_text(
                "\x1b[33m  WARN\x1b[0m: Quickshell was built against Qt 6.12.0 but the system has updated to Qt 6.12.1\n"
                "  INFO: Configuration Loaded\n"
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                analysis = bench.assert_clean_log(log)
            self.assertTrue(analysis.ok)
            self.assertEqual(len(analysis.qt_mismatches), 1)
            self.assertIn("NOTE (qs.log): known Qt version mismatch", buf.getvalue())
            self.assertIn("Qt 6.12.0", buf.getvalue())

            # Qt mismatch banner alongside a real QML warning still reports the mismatch AND fails on the QML error.
            log.write_text(
                "\x1b[33m  WARN\x1b[0m: Quickshell was built against Qt 6.12.0\n"
                "\x1b[31m  WARN\x1b[0m scene: Binding loop detected\n"
            )
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                with self.assertRaises(AssertionError) as ctx:
                    bench.assert_clean_log(log)
            self.assertIn("NOTE (qs.log): known Qt version mismatch", buf2.getvalue())
            msg = str(ctx.exception)
            self.assertIn("Binding loop detected", msg)
            self.assertNotIn("Quickshell was built against Qt", msg)
            self.assertNotIn("\x1b", msg)

            # A real QML warning/error mentioning the mismatch string (even prefixed with "WARN: ") must never be swallowed.
            for fake_line in (
                f"  WARN scene: {bench.QT_MISMATCH_BANNER}6.12.0\n",
                f"  WARN scene: WARN: {bench.QT_MISMATCH_BANNER}6.12.0\n",
                f"  ERROR qml: WARN: {bench.QT_MISMATCH_BANNER}6.12.0\n",
            ):
                quoted = bench.analyze_log(fake_line)
                self.assertEqual(quoted.qt_mismatches, (), fake_line)
                self.assertEqual(len(quoted.issues), 1, fake_line)

            # Timestamped Quickshell log files with the real Qt mismatch banner are still separated cleanly.
            ts_log = f"2026-12-20 04:29:37.794  WARN: {bench.QT_MISMATCH_BANNER}6.12.0\n"
            ts_analysis = bench.analyze_log(ts_log)
            self.assertEqual(len(ts_analysis.qt_mismatches), 1)
            self.assertTrue(ts_analysis.ok)

    def test_parse_output_mode_normalizes_and_validates(self) -> None:
        self.assertEqual(bench.parse_output_mode("1920x1200"), ("1920x1200@60", 1920, 1200))
        self.assertEqual(bench.parse_output_mode("1920x1200@60"), ("1920x1200@60", 1920, 1200))
        self.assertEqual(bench.parse_output_mode("3440x1440@144"), ("3440x1440@144", 3440, 1440))
        self.assertEqual(bench.parse_output_mode(" 2560x1440@59.95Hz "), ("2560x1440@59.95", 2560, 1440))
        for bad in ("", "0x1080", "1920x0", "1920x1080@", "1920x1080@0", "1920x1080@0.0Hz", "1920x1080@60@60", "invalid"):
            with self.assertRaises(ValueError, msg=bad):
                bench.parse_output_mode(bad)

        # Exact integer-divisor scales must match tightly; non-divisor fractional scales tolerate Hyprland snapping.
        self.assertTrue(bench.hyprland_scale_matches(1.5, 1.5, 900, 600))
        self.assertFalse(bench.hyprland_scale_matches(1.0, 1.5, 900, 600))
        self.assertTrue(bench.hyprland_scale_matches(1.6, 1.5, 2560, 1440))
        self.assertFalse(bench.hyprland_scale_matches(1.0, 1.5, 2560, 1440))
        self.assertFalse(bench.hyprland_scale_matches(1.0, 0.0, 1920, 1080))
        self.assertFalse(bench.hyprland_scale_matches(1.0, -1.5, 1920, 1080))
        self.assertFalse(bench.hyprland_scale_matches(0.0, 1.0, 1920, 1080))

    def test_start_compositor_rejects_unknown_name(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qsbh-", dir="/tmp") as tmp:
            work = Path(tmp)
            env, rt = bench.isolated_env(work)
            with self.assertRaises(ValueError) as ctx:
                bench.start_compositor(work, rt, env, compositor="kwin")
            self.assertIn("kwin", str(ctx.exception))

    def test_cleanup_bench_stops_process_group_and_tolerates_none(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qsbh-", dir="/tmp") as tmp:
            rt = Path(tmp) / "r"
            rt.mkdir(mode=0o700)
            child_pid_file = Path(tmp) / "child.pid"
            proc = subprocess.Popen(
                ["sh", "-c", f'sleep 30 & echo $! > "{child_pid_file}"; wait'],
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                child_pid = int(
                    bench.wait_for(
                        lambda: child_pid_file.read_text().strip() if child_pid_file.exists() else "",
                        "spawned child PID",
                        timeout=5,
                    )
                )
            finally:
                bench.cleanup_bench(rt, None, proc)
            self.assertIsNotNone(proc.poll())

            def _child_gone() -> bool:
                try:
                    os.kill(child_pid, 0)
                    return False
                except ProcessLookupError:
                    return True

            bench.wait_for(_child_gone, "spawned child process termination", timeout=2, interval=0.05)
            bench.cleanup_bench(None, None)


if __name__ == "__main__":
    unittest.main()
