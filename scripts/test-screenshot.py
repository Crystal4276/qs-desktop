#!/usr/bin/env python3
"""Regression tests for REV-11: Screenshot capture ID, stale/duplicate rejection, timeouts,
output disappearance, lock invalidation, temp file cleanup, and 1/3-screen mixed-scale captures.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.wayland_input import stop_proc_group, unmount_portal_doc


def run(*args, **kwargs) -> str:
    return subprocess.check_output(
        args, text=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15, **kwargs
    ).strip()


def wait_for(predicate, description: str, timeout: float = 15, proc=None):
    deadline = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"Process exited early ({proc.returncode}) while waiting for {description}")
        try:
            value = predicate()
            if value:
                return value
        except (subprocess.SubprocessError, ValueError, AssertionError, KeyError, IndexError) as exc:
            last_err = exc
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}" + (f": {last_err}" if last_err else ""))


def assert_clean_log(log_path: Path) -> None:
    log = re.sub(r"\x1b\[[0-9;]*m", "", log_path.read_text(errors="replace"))
    bad = [
        line
        for line in log.splitlines()
        if (
            "WARN scene:" in line
            or "Unable to assign" in line
            or "TypeError" in line
            or "ReferenceError" in line
            or "Failed to load" in line
            or re.search(r"\b[Bb]inding loop\b", line)
            or re.search(r"^\s*(?:ERROR|CRITICAL|FATAL)\b", line)
        )
    ]
    assert not bad, f"Unexpected QML diagnostics in {log_path.name}:\n" + "\n".join(bad)


def read_png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG header in {path}"
    w = int.from_bytes(data[16:20], "big")
    h = int.from_bytes(data[20:24], "big")
    return w, h


def install_stubs(bindir: Path) -> None:
    for name in ("nordvpn", "wl-copy", "notify-send", "gdbus", "systemctl", "brightnessctl", "gammastep", "hyprsunset"):
        p = bindir / name
        p.write_text("#!/bin/sh\nexit 0\n" if name in ("wl-copy", "notify-send", "gdbus") else "#!/bin/sh\nexit 1\n")
        p.chmod(0o755)


STATE_MACHINE_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

ShellRoot {
    id: root

    property var capturedEvents: []
    property var stitchEvents: []
    property var fakeGrab: QtObject {
        property string url: "image://fake/piece"
        property bool failSave: false
        property string lastSaved: ""
        function saveToFile(path: string): bool {
            lastSaved = path;
            if (failSave)
                return false;
            return true;
        }
    }

    Connections {
        target: Screenshot
        function onCaptureRequested(captureId, rect, screens) {
            root.capturedEvents = [...root.capturedEvents, { captureId, rect, screens }];
        }
        function onStitchRequested(captureId, pieces, stitchScreen) {
            root.stitchEvents = [...root.stitchEvents, { captureId, screens: pieces.map(p => p.screen), stitchScreen }];
        }
    }

    IpcHandler {
        target: "ss-unit"

        function reset(screenNamesCsv: string): void {
            Session.lockActive = false;
            Screenshot.close();
            Screenshot.captureTimeoutMs = 3000;
            root.capturedEvents = [];
            root.stitchEvents = [];
            root.fakeGrab.failSave = false;
            root.fakeGrab.lastSaved = "";
            const names = screenNamesCsv ? screenNamesCsv.split(",") : [];
            MockScreens.screens = names.map(name => ({ name }));
        }

        function setScreens(screenNamesCsv: string): void {
            const names = screenNamesCsv ? screenNamesCsv.split(",") : [];
            MockScreens.screens = names.map(name => ({ name }));
        }

        function setTimeoutMs(ms: int): void {
            Screenshot.captureTimeoutMs = ms;
        }

        function setLock(on: bool): void {
            Session.lockActive = on;
        }

        function openAndSelect(x: real, y: real, w: real, h: real): void {
            Screenshot.open("area");
            Screenshot.selection = { x, y, width: w, height: h };
        }

        function startCapture(): void {
            Screenshot.capture();
        }

        function closeTool(): void {
            Screenshot.close();
        }

        function deliverPiece(captureId: int, screen: string, scale: real): void {
            Screenshot.addPiece(captureId, {
                grab: root.fakeGrab,
                screen: screen,
                scale: scale,
                crop: "100x100",
                x: 0,
                y: 0,
                width: 100,
                height: 100
            });
        }

        function abortId(captureId: int): void {
            Screenshot.abortCapture(captureId);
        }

        function finishId(captureId: int, ok: bool, crop: string, rawFile: string): void {
            Screenshot.finish(captureId, ok, crop, rawFile);
        }

        function state(): string {
            return JSON.stringify({
                active: Screenshot.active,
                capturing: Screenshot.capturing,
                activeCaptureId: Screenshot.activeCaptureId,
                nextCaptureId: Screenshot.nextCaptureId,
                capturePhase: Screenshot.capturePhase,
                captureScreens: Screenshot.captureScreens,
                captureTimeoutMs: Screenshot.captureTimeoutMs,
                rawPath: Screenshot.rawPath,
                piecesCount: Screenshot.pieces.length,
                capturedEvents: root.capturedEvents,
                stitchEvents: root.stitchEvents,
                lastSaved: root.fakeGrab.lastSaved
            });
        }
    }
}
'''


def test_state_machine() -> None:
    """Part A: deterministic state-machine verification of REV-11 edge cases in offscreen Quickshell."""
    with tempfile.TemporaryDirectory(prefix="qss-unit-", dir="/tmp") as tmp:
        work = Path(tmp)
        root = work / "shell"
        for d in ("services", "config"):
            (root / d).mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "config/Theme.qml", root / "config/Theme.qml")
        (root / "assets").symlink_to(REPO / "assets")
        shutil.copy2(REPO / "services/Places.qml", root / "services/Places.qml")
        (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }\n")
        (root / "services/MockScreens.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property var screens: [] }\n")
        (root / "services/Compositor.qml").write_text(
            """pragma Singleton
import QtQuick
QtObject {
    property bool isHyprland: false
    property string focusedOutput: "DP-1"
    property var outputs: [
        { name: "DP-1", x: 0, y: 0, width: 1920, height: 1080, scale: 1.5 },
        { name: "DP-2", x: 1920, y: 0, width: 1920, height: 1080, scale: 1.0 },
        { name: "DP-3", x: 3840, y: 0, width: 1920, height: 1080, scale: 1.5 }
    ]
    function output(name) { return outputs.find(o => o.name === name) ?? null; }
    function nudgeCursor() {}
}
"""
        )
        # Wire Quickshell.screens -> MockScreens.screens in the isolated test copy so screen disconnect is deterministic.
        ss_src = (REPO / "services/Screenshot.qml").read_text()
        assert "target: Quickshell" in ss_src and "Quickshell.screens" in ss_src
        ss_test = ss_src.replace("target: Quickshell", "target: MockScreens").replace("Quickshell.screens", "MockScreens.screens")
        (root / "services/Screenshot.qml").write_text(ss_test)
        (root / "shell.qml").write_text(STATE_MACHINE_SHELL)

        rt = work / "r"
        rt.mkdir(mode=0o700)
        home = work / "home"
        home.mkdir()
        bindir = work / "bin"
        bindir.mkdir()
        install_stubs(bindir)

        env = dict(
            os.environ,
            HOME=str(home),
            QT_QPA_PLATFORM="offscreen",
            XDG_RUNTIME_DIR=str(rt),
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            QS_TEST="1",
            NO_COLOR="1",
            NO_AT_BRIDGE="1",
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
            PATH=f"{bindir}:{os.environ['PATH']}",
        )
        for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            env.pop(k, None)

        log_path = work / "qs.log"
        with log_path.open("w") as lf:
            proc = subprocess.Popen(
                ["dbus-run-session", "--", "qs", "-p", str(root)],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=lf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        try:
            pid = wait_for(lambda: run("pgrep", "-P", str(proc.pid), "-x", "qs"), "qs child pid", proc=proc)
            wait_for(lambda: "target ss-unit" in run("qs", "ipc", "--pid", pid, "show", env=env), "ss-unit IPC", proc=proc)

            def ipc(method, *args):
                return run("qs", "ipc", "--pid", pid, "call", "ss-unit", method, *map(str, args), env=env)

            def st():
                return json.loads(ipc("state"))

            # 1. Default 3000 ms timeout, unique captureId, frozen screens, duplicate rejection, stale rejection.
            ipc("reset", "DP-1,DP-2,DP-3")
            assert st()["captureTimeoutMs"] == 3000
            ipc("openAndSelect", "100", "100", "2500", "400")  # spans DP-1 and DP-2
            ipc("startCapture")
            s1 = st()
            id1 = s1["activeCaptureId"]
            assert s1["capturing"] and id1 >= 1 and s1["capturePhase"] == "grab", s1
            assert s1["captureScreens"] == ["DP-1", "DP-2"], s1
            # Duplicate from DP-1 and unknown DP-3 must be ignored.
            ipc("deliverPiece", id1, "DP-1", "1.5")
            ipc("deliverPiece", id1, "DP-1", "1.5")
            ipc("deliverPiece", id1, "DP-3", "1.5")
            s1_mid = st()
            assert s1_mid["piecesCount"] == 1 and s1_mid["stitchEvents"] == [], s1_mid
            # Stale ID abort must not cancel active capture.
            ipc("abortId", id1 + 99)
            assert st()["capturing"] and st()["activeCaptureId"] == id1

            # 2. Rapid cancel + re-capture: stale piece from id1 rejected during id2.
            raw1 = Path(s1["rawPath"])
            raw1.write_bytes(b"stale-bmp-1")
            ipc("closeTool")
            wait_for(lambda: not raw1.exists(), "raw1 temp bmp deleted on cancel")
            assert not st()["active"] and not st()["capturing"] and st()["activeCaptureId"] == 0

            ipc("openAndSelect", "100", "100", "2500", "400")
            ipc("startCapture")
            s2 = st()
            id2 = s2["activeCaptureId"]
            assert id2 > id1 and s2["capturing"], (id1, s2)
            # Stale piece from id1 must be dropped; valid DP-1 + DP-2 for id2 advance to stitch.
            ipc("deliverPiece", id1, "DP-1", "1.5")
            ipc("deliverPiece", id1, "DP-2", "1.0")
            assert st()["piecesCount"] == 0 and st()["stitchEvents"] == []
            ipc("deliverPiece", id2, "DP-1", "1.5")
            ipc("deliverPiece", id2, "DP-2", "1.0")
            s2_stitch = st()
            assert s2_stitch["capturePhase"] == "stitch" and len(s2_stitch["stitchEvents"]) == 1, s2_stitch
            assert s2_stitch["stitchEvents"][0]["captureId"] == id2 and s2_stitch["stitchEvents"][0]["stitchScreen"] == "DP-1"
            # Late stale finish with a written temp file must clean up that stale temp file without affecting id2!
            stale_bmp = rt / "stale-from-id1.bmp"
            stale_bmp.write_bytes(b"stale")
            ipc("finishId", id1, "true", "10x10", str(stale_bmp))
            wait_for(lambda: not stale_bmp.exists(), "stale bmp cleaned up")
            assert st()["capturing"] and st()["activeCaptureId"] == id2

            # 3. Secondary participating screen disappears during stitch -> aborts cleanly & removes rawPath.
            raw2 = Path(s2_stitch["rawPath"])
            raw2.write_bytes(b"partial-stitch")
            ipc("setScreens", "DP-1,DP-3")  # DP-2 lost while DP-1 (startScreen) still present!
            wait_for(lambda: not st()["capturing"] and not st()["active"], "abort when secondary screen disappears")
            wait_for(lambda: not raw2.exists(), "raw2 temp bmp cleaned up on screen loss")

            # 4. Non-participating screen disappearing does NOT abort a single-screen capture on DP-1.
            ipc("reset", "DP-1,DP-2,DP-3")
            ipc("openAndSelect", "100", "100", "400", "300")  # DP-1 only
            ipc("startCapture")
            id3 = st()["activeCaptureId"]
            ipc("setScreens", "DP-1,DP-2")  # DP-3 not participating
            time.sleep(0.1)
            assert st()["capturing"] and st()["activeCaptureId"] == id3

            # 5. Timeout during grab phase & during stitch phase cleans up temp files.
            ipc("reset", "DP-1,DP-2")
            ipc("setTimeoutMs", "200")
            ipc("openAndSelect", "100", "100", "2500", "400")
            ipc("startCapture")
            raw_grab_to = Path(st()["rawPath"])
            raw_grab_to.write_bytes(b"hung-grab")
            wait_for(lambda: not st()["capturing"] and not st()["active"], "grab phase timeout")
            wait_for(lambda: not raw_grab_to.exists(), "raw_grab_to cleaned up on grab timeout")

            ipc("openAndSelect", "100", "100", "2500", "400")
            ipc("startCapture")
            id_st = st()["activeCaptureId"]
            raw_stitch_to = Path(st()["rawPath"])
            raw_stitch_to.write_bytes(b"hung-stitch")
            ipc("deliverPiece", id_st, "DP-1", "1.5")
            ipc("deliverPiece", id_st, "DP-2", "1.0")
            assert st()["capturePhase"] == "stitch"
            wait_for(lambda: not st()["capturing"] and not st()["active"], "stitch phase timeout")
            wait_for(lambda: not raw_stitch_to.exists(), "raw_stitch_to cleaned up on stitch timeout")

            # 6. Lock during capturing immediately invalidates & cleans temp file.
            ipc("reset", "DP-1,DP-2")
            ipc("openAndSelect", "100", "100", "2500", "400")
            ipc("startCapture")
            raw_lock = Path(st()["rawPath"])
            raw_lock.write_bytes(b"lock-bmp")
            ipc("setLock", "true")
            s_lock = st()
            assert not s_lock["capturing"] and not s_lock["active"] and s_lock["activeCaptureId"] == 0, s_lock
            wait_for(lambda: not raw_lock.exists(), "raw_lock cleaned up on lock")

            # 7. Failed saveToFile (ok=false) cleans up partial temp file.
            ipc("reset", "DP-1,DP-2")
            ipc("openAndSelect", "100", "100", "2500", "400")
            ipc("startCapture")
            id_fail = st()["activeCaptureId"]
            raw_fail = Path(st()["rawPath"])
            raw_fail.write_bytes(b"partial-fail")
            ipc("finishId", id_fail, "false", "100x100", str(raw_fail))
            assert not st()["capturing"] and not st()["active"]
            wait_for(lambda: not raw_fail.exists(), "raw_fail cleaned up on ok=false")

            assert_clean_log(log_path)
            print("PASS Screenshot state machine: unique IDs, duplicate/stale rejection, screen loss, grab & stitch timeouts, lock invalidation, temp cleanup, 0 warnings")
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(rt)


WAYLAND_BENCH_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services
import qs.modules.screenshot

ShellRoot {
    ScreenshotTool {}

    IpcHandler {
        target: "ss-bench"

        function setLock(on: bool): void {
            Session.lockActive = on;
        }

        function setTimeoutMs(ms: int): void {
            Screenshot.captureTimeoutMs = ms;
        }

        function state(): string {
            return JSON.stringify({
                active: Screenshot.active,
                capturing: Screenshot.capturing,
                activeCaptureId: Screenshot.activeCaptureId,
                capturePhase: Screenshot.capturePhase,
                captureScreens: Screenshot.captureScreens,
                startScreen: Screenshot.startScreen,
                cursorHidden: Screenshot.cursorHidden,
                outputs: Compositor.outputs.map(o => ({ name: o.name, x: o.x, y: o.y, width: o.width, height: o.height, scale: o.scale })),
                screens: Quickshell.screens.map(s => s.name)
            });
        }
    }
}
'''


def test_wayland_e2e(compositor: str = "sway") -> None:
    """Part B: real mixed-scale Wayland E2E bench (3-screen 1.5/1.0/1.5 Sway or 2-screen 1.0/1.5 nested Hyprland)."""
    with tempfile.TemporaryDirectory(prefix="qss-", dir="/tmp") as tmp:
        work = Path(tmp)
        root = work / "shell"
        shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", ".shots", ".agents", ".codex", ".aws", "__pycache__"))
        (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }\n")
        (root / "shell.qml").write_text(WAYLAND_BENCH_SHELL)

        # Short isolated runtime directory under /tmp (never touches host $XDG_RUNTIME_DIR; stays well under Hyprland's 108-byte socket limit).
        rt = work / "r"
        rt.mkdir(mode=0o700)
        home = work / "home"
        home.mkdir()
        shots_dir = home / "Pictures/screenshot"
        bindir = work / "bin"
        bindir.mkdir()
        install_stubs(bindir)

        parent_env = dict(os.environ)
        env = dict(
            os.environ,
            HOME=str(home),
            XDG_RUNTIME_DIR=str(rt),
            XDG_CONFIG_HOME=str(work / "config"),
            XDG_DATA_HOME=str(work / "data"),
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            QS_TEST="1",
            NO_COLOR="1",
            NO_AT_BRIDGE="1",
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
            PATH=f"{bindir}:{os.environ['PATH']}",
        )
        for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "WLR_RENDERER"):
            env.pop(k, None)

        comp = None
        shell = None
        try:
            if compositor == "sway":
                cfg = work / "sway.conf"
                cfg.write_text("xwayland disable\noutput * bg #224466 solid_color\n")
                sway_env = dict(env, WLR_BACKENDS="headless", WLR_HEADLESS_OUTPUTS="3", WLR_LIBINPUT_NO_DEVICES="1")
                with (work / "comp.log").open("w") as sl:
                    comp = subprocess.Popen(
                        ["sway", "-c", str(cfg)],
                        env=sway_env,
                        stdin=subprocess.DEVNULL,
                        stdout=sl,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                sock = rt / f"sway-ipc.{os.getuid()}.{comp.pid}.sock"
                wait_for(sock.exists, "Sway IPC socket", proc=comp)
                env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
                run("swaymsg", "exec", f"echo $WAYLAND_DISPLAY > {shlex.quote(str(work / 'wayland'))}", env=env)
                wl_name = wait_for(lambda: (work / "wayland").exists() and (work / "wayland").read_text().strip(), "Sway Wayland display", proc=comp)
                env.update(WAYLAND_DISPLAY=wl_name, QT_QPA_PLATFORM="wayland")

                outs = sorted(o["name"] for o in json.loads(run("swaymsg", "-r", "-t", "get_outputs", env=env)))
                assert len(outs) == 3, outs
                # 3 screens: scale 1.5 (logical 600x400), scale 1.0 (logical 800x400), scale 1.5 (logical 600x400)
                run("swaymsg", f"output {outs[0]} mode 900x600 scale 1.5 pos 0 0", env=env)
                run("swaymsg", f"output {outs[1]} mode 800x400 scale 1 pos 600 0", env=env)
                run("swaymsg", f"output {outs[2]} mode 900x600 scale 1.5 pos 1400 0", env=env)
                expected_outputs = 3
                single_rect = ("100", "100", "200", "100")
                multi_rect = ("400", "50", "1200", "200")
                multi_size = (1800, 300)
                recap_rect = ("500", "50", "400", "120")
                disable_output = lambda: run("swaymsg", f"output {outs[2]} disable", env=env)
            else:
                (work / "hyprland.lua").write_text(
                    "hl.config({misc={disable_hyprland_logo=true,disable_splash_rendering=true,disable_autoreload=true},"
                    "ecosystem={no_update_news=true,no_donation_nag=true},animations={enabled=false},cursor={no_warps=true}})\n"
                )
                parent_disp = str(Path(parent_env["XDG_RUNTIME_DIR"]) / parent_env["WAYLAND_DISPLAY"])
                hypr_env = dict(env, AQ_BACKEND="wayland", WAYLAND_DISPLAY=parent_disp)
                with (work / "comp.log").open("w") as hl:
                    comp = subprocess.Popen(
                        ["Hyprland", "-c", str(work / "hyprland.lua")],
                        env=hypr_env,
                        stdin=subprocess.DEVNULL,
                        stdout=hl,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                sig = wait_for(lambda: [p.parent.name for p in (rt / "hypr").glob("*/.socket.sock")] if (rt / "hypr").exists() else None, "Hyprland socket", proc=comp)[0]
                wl_name = wait_for(lambda: [p.name for p in rt.glob("wayland-*") if p.is_socket()], "Hyprland Wayland display", proc=comp)[0]
                env.update(HYPRLAND_INSTANCE_SIGNATURE=sig, WAYLAND_DISPLAY=wl_name, QT_QPA_PLATFORM="wayland")
                time.sleep(0.8)
                # Tuck the nested Hyprland window into a hidden special workspace on the host compositor.
                if parent_env.get("HYPRLAND_INSTANCE_SIGNATURE"):
                    for w in json.loads(run("hyprctl", "clients", "-j", env=parent_env)):
                        if w.get("pid") == comp.pid:
                            run("hyprctl", "dispatch", f'hl.dsp.window.move({{window="address:{w["address"]}",workspace="special:qs-screenshot-test",follow=false}})', env=parent_env)
                run("hyprctl", "output", "create", "headless", env=env)
                run("hyprctl", "output", "create", "headless", env=env)
                time.sleep(0.4)
                outs = sorted(m["name"] for m in json.loads(run("hyprctl", "monitors", "-j", env=env)) if m["name"].startswith("HEADLESS"))
                assert len(outs) == 2, outs
                # 2 screens: scale 1.0 (logical 800x400 at x=0) + scale 1.5 (logical 600x400 at x=800)
                run(
                    "hyprctl", "eval",
                    f'hl.monitor({{output="{outs[0]}",mode="800x400@60",position="0x0",scale=1}}); '
                    f'hl.monitor({{output="{outs[1]}",mode="900x600@60",position="800x0",scale=1.5}}); '
                    f'hl.monitor({{output="WAYLAND-1",disabled=true}})',
                    env=env,
                )
                time.sleep(0.4)
                expected_outputs = 2
                single_rect = ("900", "100", "200", "100")
                multi_rect = ("400", "50", "800", "200")
                multi_size = (1200, 300)
                recap_rect = ("600", "50", "400", "120")
                disable_output = lambda: run("hyprctl", "eval", f'hl.monitor({{output="{outs[1]}",disabled=true}})', env=env)

            log_path = work / "qs.log"
            with log_path.open("w") as ql:
                shell = subprocess.Popen(
                    ["dbus-run-session", "--", "qs", "-p", str(root)],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=ql,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            pid = wait_for(lambda: run("pgrep", "-P", str(shell.pid), "-x", "qs"), "qs pid", proc=shell)
            wait_for(lambda: "target ss-bench" in run("qs", "ipc", "--pid", pid, "show", env=env), "ss-bench IPC", proc=shell)

            def ss_ipc(method, *args):
                return run("qs", "ipc", "--pid", pid, "call", "screenshot", method, *map(str, args), env=env)

            def bench_ipc(method, *args):
                return run("qs", "ipc", "--pid", pid, "call", "ss-bench", method, *map(str, args), env=env)

            def st():
                return json.loads(bench_ipc("state"))

            wait_for(lambda: len(st()["outputs"]) == expected_outputs and len(st()["screens"]) == expected_outputs, f"{expected_outputs} outputs registered", proc=shell)

            def open_ready():
                ss_ipc("area")
                wait_for(lambda: st()["active"] and st()["cursorHidden"], "screenshot active & cursorHidden", proc=shell)
                time.sleep(0.45)  # allow ScreencopyView to receive initial frozen frame on all screens

            def list_pngs() -> set[Path]:
                return set(shots_dir.glob("*.png")) if shots_dir.exists() else set()

            def wait_encoded(before: set[Path], desc: str) -> Path:
                # Screenshot.encode() removes the .bmp strictly after magick exits, so waiting for 0 .bmp guarantees the PNG is flushed.
                wait_for(lambda: not list(rt.glob("qs-screenshot-*.bmp")), f"{desc} temp bmp removed")
                new_pngs = wait_for(lambda: list_pngs() - before if len(list_pngs() - before) >= 1 else None, f"{desc} PNG encoded")
                assert len(new_pngs) == 1, new_pngs
                return next(iter(new_pngs))

            # 1. Single-screen capture on scale 1.5 output (logical 200x100 -> 300x150 px PNG).
            before1 = list_pngs()
            open_ready()
            ss_ipc("select", *single_rect)
            ss_ipc("capture")
            wait_for(lambda: not st()["active"] and not st()["capturing"], "1-screen capture finished", proc=shell)
            png1 = wait_encoded(before1, "1-screen")
            assert read_png_size(png1) == (300, 150), read_png_size(png1)

            # 2. Multi-screen mixed-scale stitched capture.
            before2 = list_pngs()
            open_ready()
            ss_ipc("select", *multi_rect)
            ss_ipc("capture")
            wait_for(lambda: not st()["active"] and not st()["capturing"], "multi-screen stitched capture finished", proc=shell)
            png2 = wait_encoded(before2, "multi-screen")
            assert read_png_size(png2) == multi_size, read_png_size(png2)

            # 3. Rapid cancel + immediate re-capture across mixed scales (logical 400x120 -> 600x180 px PNG).
            open_ready()
            ss_ipc("select", *recap_rect)
            ss_ipc("capture")
            ss_ipc("close")
            wait_for(lambda: not st()["active"] and not st()["capturing"], "rapid cancel settled", proc=shell)
            wait_for(lambda: not list(rt.glob("qs-screenshot-*.bmp")), "rapid cancel temp bmp settled")
            before3 = list_pngs()
            open_ready()
            ss_ipc("select", *recap_rect)
            ss_ipc("capture")
            wait_for(lambda: not st()["active"] and not st()["capturing"], "re-capture finished", proc=shell)
            png3 = wait_encoded(before3, "re-capture")
            assert read_png_size(png3) == (600, 180), read_png_size(png3)

            # 4. Lock during active screenshot immediately closes tool & leaves no stray bmp.
            open_ready()
            ss_ipc("select", *single_rect)
            bench_ipc("setLock", "true")
            wait_for(lambda: not st()["active"] and not st()["capturing"], "lock closes screenshot tool", proc=shell)
            bench_ipc("setLock", "false")
            assert not list(rt.glob("qs-screenshot-*.bmp"))

            # 5. Output disappearance on real compositor settles cleanly with no stray bmp.
            open_ready()
            ss_ipc("select", *multi_rect)
            disable_output()
            wait_for(lambda: len(st()["screens"]) == expected_outputs - 1, "disabled output removed", proc=shell)
            ss_ipc("capture")
            wait_for(lambda: not st()["active"] and not st()["capturing"], "post-disable capture settled", proc=shell)
            wait_for(lambda: not list(rt.glob("qs-screenshot-*.bmp")), "no stray bmp after output disable")

            assert_clean_log(log_path)
            print(
                f"PASS Screenshot Wayland E2E ({compositor}, {expected_outputs} mixed-scale screens): "
                f"1-screen PNG 300x150, stitched PNG {multi_size[0]}x{multi_size[1]}, rapid cancel+recapture 600x180, lock, output disable, 0 stray bmp, 0 warnings"
            )
        finally:
            stop_proc_group(shell)
            stop_proc_group(comp)
            unmount_portal_doc(rt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unit-only", action="store_true")
    parser.add_argument("--compositor", choices=("sway", "hyprland", "both"), default="sway")
    args = parser.parse_args()
    test_state_machine()
    if not args.unit_only:
        for comp in (("sway", "hyprland") if args.compositor == "both" else (args.compositor,)):
            test_wayland_e2e(comp)
