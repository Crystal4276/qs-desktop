#!/usr/bin/env python3
"""Unit tests for the shared isolated bench library scripts/tests/bench.py."""
from __future__ import annotations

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
                env, rt = bench.isolated_env(work, bindir=bindir, extra={"CUSTOM_FLAG": "yes"})
            finally:
                for k, old in saved.items():
                    if old is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = old

            self.assertEqual(rt, work / "r")
            self.assertEqual(stat.S_IMODE(rt.stat().st_mode), 0o700)
            self.assertEqual(env["XDG_RUNTIME_DIR"], str(rt))
            self.assertEqual(env["XDG_STATE_HOME"], str(work / "state"))
            self.assertEqual(env["XDG_CACHE_HOME"], str(work / "cache"))
            self.assertEqual(env["QS_TEST"], "1")
            self.assertEqual(env["NO_COLOR"], "1")
            self.assertEqual(env["GIO_USE_VFS"], "local")
            self.assertEqual(env["GVFS_DISABLE_FUSE"], "1")
            self.assertEqual(env["CUSTOM_FLAG"], "yes")
            self.assertTrue(env["PATH"].startswith(f"{bindir}:"))
            for k in poison:
                self.assertNotIn(k, env)
            for name in bench.SENSITIVE_STUBS:
                stub = bindir / name
                self.assertTrue(stub.exists() and os.access(stub, os.X_OK), name)
                res = subprocess.run([str(stub)], stdin=subprocess.DEVNULL, capture_output=True)
                self.assertEqual(res.returncode, 1)

    def test_copy_repo_excludes_private_and_vcs_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qsbh-", dir="/tmp") as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            for rel in ("services/Audio.qml", ".git/HEAD", ".shots/a.png", "__pycache__/x.pyc", ".codex/secret"):
                p = src / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
            bench.copy_repo(dst, repo=src)
            self.assertTrue((dst / "services/Audio.qml").exists())
            for excluded in (".git", ".shots", "__pycache__", ".codex"):
                self.assertFalse((dst / excluded).exists(), excluded)

    def test_qs_ipc_rejects_non_numeric_pid(self) -> None:
        for bad in ("desktop", "", "-c desktop", "123abc"):
            with self.assertRaises(ValueError):
                bench.qs_ipc(bad, "outputs", "blocks")

    def test_find_log_issues_strips_ansi_and_respects_filters(self) -> None:
        log = "\n".join([
            "\x1b[33m  WARN\x1b[0m: Quickshell was built against Qt 6.12.0 but the system has updated to Qt 6.12.1",
            "\x1b[33m  WARN\x1b[97m scene\x1b[0m: @modules/bar/Bar.qml[10:5]: Unable to assign [undefined] to bool",
            "\x1b[31m ERROR\x1b[0m quickshell.service.pipewire.loop: Failed to connect pipewire context",
            "  WARN scene: Cannot open: /tmp/corrupt.png",
            "  INFO: Configuration Loaded",
        ])
        all_issues = bench.find_log_issues(log)
        self.assertEqual(len(all_issues), 3, all_issues)
        self.assertTrue(all("\x1b" not in line for line in all_issues))

        filtered = bench.find_log_issues(log, ignore_patterns=("Cannot open:",), allow_pipewire=True)
        self.assertEqual(len(filtered), 1, filtered)
        self.assertIn("Unable to assign", filtered[0])

    def test_wait_for_detects_early_process_exit(self) -> None:
        proc = subprocess.Popen(["sh", "-c", "exit 7"], stdin=subprocess.DEVNULL)
        proc.wait(timeout=5)
        with self.assertRaises(RuntimeError) as ctx:
            bench.wait_for(lambda: False, "never ready", timeout=2, proc=proc)
        self.assertIn("code 7", str(ctx.exception))

    def test_assert_clean_log_raises_with_stripped_ansi_and_accepts_clean(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qsbh-", dir="/tmp") as tmp:
            log = Path(tmp) / "qs.log"
            log.write_text(
                "\x1b[33m  WARN\x1b[0m: Quickshell was built against Qt 6.12.0\n"
                "  INFO: Configuration Loaded\n"
            )
            bench.assert_clean_log(log)

            log.write_text("\x1b[31m  WARN\x1b[0m scene: Binding loop detected\n")
            with self.assertRaises(AssertionError) as ctx:
                bench.assert_clean_log(log)
            msg = str(ctx.exception)
            self.assertIn("Binding loop detected", msg)
            self.assertNotIn("\x1b", msg)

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
