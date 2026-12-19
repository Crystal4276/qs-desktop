#!/usr/bin/env python3
"""Regression tests for REV-08: xkbcli stdin independence, compile-before-Wayland, and error cleanup."""
import os
from pathlib import Path
import pty
import select
import socket
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


def test_compile_keymap_all_stdin_modes() -> None:
    snippet = (
        f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); "
        "from tests.wayland_input import compile_keymap; "
        "km = compile_keymap(); "
        "assert km.startswith(b'xkb_keymap {') and km.endswith(b'\\x00') and len(km) > 1000, len(km); "
        "print('OK', len(km))"
    )
    cmd = [sys.executable, "-c", snippet]

    # 1. Automated empty closed pipe (previously caused xkbcli exit 1)
    r_pipe = subprocess.run(cmd, input=b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    assert r_pipe.returncode == 0 and b"OK " in r_pipe.stdout, (r_pipe.returncode, r_pipe.stdout, r_pipe.stderr)

    # 2. Explicit /dev/null
    r_null = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    assert r_null.returncode == 0 and b"OK " in r_null.stdout, (r_null.returncode, r_null.stdout, r_null.stderr)

    # 3. Non-empty garbage on parent stdin (must be ignored)
    r_junk = subprocess.run(cmd, input=b"not valid xkb input\n", stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    assert r_junk.returncode == 0 and b"OK " in r_junk.stdout, (r_junk.returncode, r_junk.stdout, r_junk.stderr)

    # 4. Interactive PTY stdin (simulates terminal execution)
    master_fd, slave_fd = pty.openpty()
    try:
        proc = subprocess.Popen(cmd, stdin=slave_fd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        os.close(slave_fd)
        slave_fd = -1
        out, err = proc.communicate(timeout=20)
        assert proc.returncode == 0 and b"OK " in out, (proc.returncode, out, err)
    finally:
        if slave_fd >= 0:
            os.close(slave_fd)
        os.close(master_fd)

    print("PASS compile_keymap stdin modes: empty pipe, /dev/null, piped junk, interactive PTY")


def test_compile_before_wayland_open() -> None:
    """When xkbcli fails, attach_virtual_devices must fail BEFORE connecting to Wayland."""
    with tempfile.TemporaryDirectory(prefix="qs-wli-pre-", dir="/tmp") as tmp:
        work = Path(tmp)
        bindir = work / "bin"
        bindir.mkdir()
        fake_xkb = bindir / "xkbcli"
        fake_xkb.write_text("#!/bin/sh\necho 'simulated xkbcli failure' >&2\nexit 1\n")
        fake_xkb.chmod(0o755)

        sock_path = work / "fake-wl.sock"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(4)
        srv.setblocking(False)
        try:
            env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
            snippet = (
                f"import sys; from pathlib import Path; sys.path.insert(0, {str(SCRIPTS)!r}); "
                "from tests.wayland_input import attach_virtual_devices; "
                f"attach_virtual_devices(Path({str(work)!r}), Path({str(sock_path)!r}))"
            )
            res = subprocess.run(
                [sys.executable, "-c", snippet],
                input=b"",
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
            )
            assert res.returncode == 1, (res.returncode, res.stderr.decode())
            assert b"CalledProcessError" in res.stderr, res.stderr.decode()
            readable, _, _ = select.select([srv], [], [], 0.1)
            assert not readable, "Wayland socket received a connection despite xkbcli failing first"
        finally:
            srv.close()
    print("PASS compile-before-Wayland: failing xkbcli aborts cleanly before Display.connect()")


def test_error_cleanup_no_segfault_and_reuse() -> None:
    """Mid-setup failure after Display.connect() must clean up without SIGSEGV (-11) or orphan Sway."""
    helper_code = r'''
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch

scripts_dir = sys.argv[1]
mode = sys.argv[2]
pid_file = Path(sys.argv[3])
sys.path.insert(0, scripts_dir)
from tests.wayland_input import attach_virtual_devices, compile_keymap, disconnect_display, stop_proc_group

with tempfile.TemporaryDirectory(prefix="qs-wli-sway-", dir="/tmp") as tmp:
    work = Path(tmp)
    rt = work / "r"
    rt.mkdir(mode=0o700)
    env = dict(os.environ, XDG_RUNTIME_DIR=str(rt), WLR_BACKENDS="headless", WLR_RENDERER="pixman", WLR_LIBINPUT_NO_DEVICES="1")
    for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY"):
        env.pop(k, None)
    cfg = work / "sway.conf"
    cfg.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode 800x600\n")
    sway = subprocess.Popen(["sway", "-c", str(cfg)], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    pid_file.write_text(str(sway.pid))
    display = None
    try:
        sock = rt / f"sway-ipc.{os.getuid()}.{sway.pid}.sock"
        for _ in range(80):
            if sock.exists():
                break
            time.sleep(0.05)
        assert sock.exists(), "isolated sway did not start"
        wl = None
        for _ in range(80):
            wl = next((p for p in rt.glob("wayland-*") if p.is_socket()), None)
            if wl:
                break
            time.sleep(0.05)
        assert wl is not None, "no wayland socket"
        km = compile_keymap()

        if mode == "fail_after_proxy":
            # Force failure AFTER Display.connect() + virtual keyboard/pointer creation.
            with patch("tempfile.TemporaryFile", side_effect=RuntimeError("injected keymap upload failure")):
                attach_virtual_devices(work / "a", wl, with_pointer=True, keymap=km)
        elif mode == "reuse_across_dirs":
            display, kb1 = attach_virtual_devices(work / "first", wl, with_pointer=False, keymap=km)
            disconnect_display(display)
            display = None
            del kb1
            shutil.rmtree(work / "first")
            display, kb2, pt2 = attach_virtual_devices(work / "second", wl, with_pointer=True, keymap=km)
            disconnect_display(display)
            display = None
            del kb2, pt2
            print("REUSE_OK")
        else:
            raise ValueError(mode)
    finally:
        disconnect_display(display)
        stop_proc_group(sway)
'''
    with tempfile.TemporaryDirectory(prefix="qs-wli-run-", dir="/tmp") as tmp:
        pid_file = Path(tmp) / "sway.pid"

        # Case A: injected failure after proxy creation -> clean Python exception (rc == 1, NOT -11 SIGSEGV!)
        res_fail = subprocess.run(
            [sys.executable, "-c", helper_code, str(SCRIPTS), "fail_after_proxy", str(pid_file)],
            input=b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        assert res_fail.returncode == 1, f"Expected clean Python exit 1 (no SIGSEGV), got {res_fail.returncode}: {res_fail.stderr.decode()}"
        assert b"injected keymap upload failure" in res_fail.stderr, res_fail.stderr.decode()
        sway_pid = int(pid_file.read_text().strip())
        time.sleep(0.1)
        assert not Path(f"/proc/{sway_pid}").exists(), f"Orphan sway process {sway_pid} survived failure"

        # Case B: repeated attach_virtual_devices across separate dirs (keyboard-only then keyboard+pointer)
        pid_file.unlink()
        res_reuse = subprocess.run(
            [sys.executable, "-c", helper_code, str(SCRIPTS), "reuse_across_dirs", str(pid_file)],
            input=b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        assert res_reuse.returncode == 0 and b"REUSE_OK" in res_reuse.stdout, (res_reuse.returncode, res_reuse.stdout, res_reuse.stderr)
        sway_pid2 = int(pid_file.read_text().strip())
        time.sleep(0.1)
        assert not Path(f"/proc/{sway_pid2}").exists(), f"Orphan sway process {sway_pid2} survived reuse test"

    print("PASS error cleanup & reuse: mid-setup Wayland error exits cleanly (no SIGSEGV, no orphan sway)")


def test_overview_fail_fast_cleanup() -> None:
    """test-overview.py with failing xkbcli exits cleanly before creating temp dirs or starting Sway."""
    with tempfile.TemporaryDirectory(prefix="qs-wli-ov-", dir="/tmp") as tmp:
        work = Path(tmp)
        bindir = work / "bin"
        bindir.mkdir()
        fake_xkb = bindir / "xkbcli"
        fake_xkb.write_text("#!/bin/sh\nexit 1\n")
        fake_xkb.chmod(0o755)

        scratch_tmp = work / "tmp"
        scratch_tmp.mkdir()
        scratch_rt = work / "rt"
        scratch_rt.mkdir(mode=0o700)
        env = dict(
            os.environ,
            PATH=f"{bindir}:{os.environ['PATH']}",
            TMPDIR=str(scratch_tmp),
            XDG_RUNTIME_DIR=str(scratch_rt),
        )
        res = subprocess.run(
            [sys.executable, str(SCRIPTS / "test-overview.py"), "sway"],
            input=b"",
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
        )
        assert res.returncode == 1, (res.returncode, res.stdout.decode(), res.stderr.decode())
        assert b"CalledProcessError" in res.stderr, res.stderr.decode()
        assert list(scratch_tmp.iterdir()) == [], f"Leaked temp dirs: {list(scratch_tmp.iterdir())}"
        assert list(scratch_rt.iterdir()) == [], f"Leaked runtime dirs: {list(scratch_rt.iterdir())}"
    print("PASS test-overview.py fail-fast: failing xkbcli exits cleanly with zero leaked temp/runtime dirs")


if __name__ == "__main__":
    test_compile_keymap_all_stdin_modes()
    test_compile_before_wayland_open()
    test_error_cleanup_no_segfault_and_reuse()
    test_overview_fail_fast_cleanup()
