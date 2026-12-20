#!/usr/bin/env python3
"""Regression tests for REV-11: Screenshot capture ID, stale/duplicate rejection, timeouts,
output disappearance, lock invalidation, temp file cleanup, and 1/3-screen mixed-scale captures.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.bench import (
    SENSITIVE_STUBS,
    assert_clean_log,
    cleanup_bench,
    copy_repo,
    install_stubs as bench_install_stubs,
    isolated_env,
    qs_ipc,
    run_cmd,
    start_compositor,
    start_quickshell,
    wait_for,
)
from tests.wayland_input import attach_virtual_devices, compile_keymap, disconnect_display


def read_png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG header in {path}"
    w = int.from_bytes(data[16:20], "big")
    h = int.from_bytes(data[20:24], "big")
    return w, h


def setup_stubs(bindir: Path, notify_log: Path | None = None) -> Path:
    bench_install_stubs(bindir, names=(*SENSITIVE_STUBS, "gammastep", "hyprsunset"), exit_code=1)
    bench_install_stubs(bindir, names=("wl-copy", "gdbus"), exit_code=0)
    if notify_log is None:
        bench_install_stubs(bindir, names=("notify-send",), exit_code=0)
    else:
        script = bindir / "notify-send"
        script.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            f"with open({str(notify_log)!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        )
        script.chmod(0o755)
    return bindir


def read_notify_calls(notify_log: Path) -> list[list[str]]:
    if not notify_log.exists():
        return []
    return [json.loads(line) for line in notify_log.read_text(encoding="utf-8").splitlines() if line.strip()]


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
            Screenshot.openTimeoutMs = 3000;
            Screenshot.renderTimeoutMs = 800;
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

        function setOpenTimeoutMs(ms: int): void {
            Screenshot.openTimeoutMs = ms;
        }

        function markReady(sessionId: int): void {
            Screenshot.markReady(sessionId);
        }

        function failOpen(sessionId: int, message: string): void {
            Screenshot.failOpen(sessionId, message);
        }

        function openMode(mode: string): void {
            Screenshot.open(mode);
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
                ready: Screenshot.ready,
                activeSessionId: Screenshot.activeSessionId,
                openTimeoutMs: Screenshot.openTimeoutMs,
                renderTimeoutMs: Screenshot.renderTimeoutMs,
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

        notify_log = work / "notify.log"
        bindir = setup_stubs(work / "bin", notify_log=notify_log)
        env, rt = isolated_env(
            work,
            bindir=bindir,
            isolate_home=True,
            extra={"QT_QPA_PLATFORM": "offscreen"},
        )

        log_path = work / "qs.log"
        proc = None
        try:
            proc, pid = start_quickshell(root, env, log_path, ipc_target="ss-unit")

            def ipc(method, *args):
                return qs_ipc(pid, "ss-unit", method, *args, env=env)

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

            # 8. Open with no active screens refuses cleanly and notifies instead of wedging active=true.
            notify_before = len(read_notify_calls(notify_log))
            ipc("reset", "")
            ipc("openMode", "area")
            s_empty = st()
            assert not s_empty["active"] and not s_empty["ready"] and s_empty["activeSessionId"] == 0, s_empty
            calls = wait_for(
                lambda: read_notify_calls(notify_log)[notify_before:] if len(read_notify_calls(notify_log)) > notify_before else None,
                "error notification on empty screens",
            )
            assert any(
                "--app-name=Screenshot" in c and "--icon=accessories-screenshot" in c and "Screenshot unavailable" in c
                for c in calls
            ), calls

            # 9. Open watchdog closes cleanly if overlay never reports ready (prevents permanent Print wedge).
            notify_before = len(read_notify_calls(notify_log))
            ipc("reset", "DP-1,DP-2")
            ipc("setOpenTimeoutMs", "150")
            ipc("openMode", "area")
            s_open = st()
            assert s_open["active"] and not s_open["ready"] and s_open["activeSessionId"] >= 1, s_open
            wait_for(lambda: not st()["active"] and st()["activeSessionId"] == 0, "open timeout resets active")
            calls = wait_for(
                lambda: read_notify_calls(notify_log)[notify_before:] if len(read_notify_calls(notify_log)) > notify_before else None,
                "error notification on open timeout",
            )
            assert any(
                "--app-name=Screenshot" in c and "--icon=accessories-screenshot" in c and "Screenshot unavailable" in c
                for c in calls
            ), calls
            # Subsequent open succeeds immediately.
            ipc("setOpenTimeoutMs", "3000")
            ipc("openMode", "area")
            assert st()["active"]
            ipc("closeTool")
            assert not st()["active"]

            # 10. markReady disarms openTimeout (past full margin); stale & wildcard (0) failOpen ignored; current failOpen closes + notifies + allows reopen.
            notify_before = len(read_notify_calls(notify_log))
            ipc("reset", "DP-1,DP-2")
            ipc("setOpenTimeoutMs", "150")
            ipc("openMode", "area")
            sid = st()["activeSessionId"]
            ipc("markReady", str(sid))
            assert st()["ready"]
            time.sleep(1.5)
            assert st()["active"] and st()["ready"], "ready session must not expire past openTimeout + margin"
            ipc("failOpen", "0", "wildcard error")
            assert st()["active"] and st()["ready"], "failOpen(0) must NOT act as wildcard"
            ipc("failOpen", str(sid + 99), "stale error")
            assert st()["active"] and st()["ready"], "stale failOpen must be ignored"
            ipc("failOpen", str(sid), "Failed to initialize graphics backend for OpenGL.")
            assert not st()["active"] and not st()["ready"] and st()["activeSessionId"] == 0
            calls = wait_for(
                lambda: read_notify_calls(notify_log)[notify_before:] if len(read_notify_calls(notify_log)) > notify_before else None,
                "error notification on failOpen",
            )
            assert any(
                "--app-name=Screenshot" in c
                and "--icon=accessories-screenshot" in c
                and "Screenshot unavailable" in c
                and "Failed to initialize graphics backend for OpenGL." in c
                for c in calls
            ), calls
            ipc("setOpenTimeoutMs", "3000")
            ipc("openMode", "area")
            assert st()["active"]
            ipc("closeTool")

            assert_clean_log(log_path, ignore_patterns=("Screenshot: ouverture impossible",))
            print("PASS Screenshot state machine: unique IDs, duplicate/stale rejection, screen loss, grab/stitch/open timeouts, failOpen recovery, lock invalidation, temp cleanup, 0 warnings")
        finally:
            cleanup_bench(rt, proc)


WAYLAND_BENCH_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.services
import qs.modules.screenshot

ShellRoot {
    Variants {
        model: Quickshell.screens
        PanelWindow {
            required property ShellScreen modelData
            screen: modelData
            WlrLayershell.layer: WlrLayer.Background
            exclusionMode: ExclusionMode.Ignore
            anchors { top: true; bottom: true; left: true; right: true }
            color: "#224466"
        }
    }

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
                ready: Screenshot.ready,
                activeSessionId: Screenshot.activeSessionId,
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
        root = copy_repo(work / "shell", repo=REPO)
        (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }\n")
        (root / "shell.qml").write_text(WAYLAND_BENCH_SHELL)

        # Short isolated runtime directory under /tmp (never touches host $XDG_RUNTIME_DIR; stays well under Hyprland's 108-byte socket limit).
        keymap = compile_keymap()
        notify_log = work / "notify.log"
        bindir = setup_stubs(work / "bin", notify_log=notify_log)
        env, rt = isolated_env(work, bindir=bindir, isolate_home=True)
        env.pop("WLR_RENDERER", None)
        shots_dir = Path(env["HOME"]) / "Pictures/screenshot"

        comp = None
        shell = None
        kbd_display = None
        _kbd = None
        try:
            if compositor == "sway":
                # 3 screens: scale 1.5 (logical 600x400), scale 1.0 (logical 800x400), scale 1.5 (logical 600x400)
                comp, _ = start_compositor(
                    work,
                    rt,
                    env,
                    compositor="sway",
                    outputs=(
                        {"mode": "900x600", "scale": 1.5, "x": 0, "y": 0},
                        {"mode": "800x400", "scale": 1, "x": 600, "y": 0},
                        {"mode": "900x600", "scale": 1.5, "x": 1400, "y": 0},
                    ),
                    renderer=None,
                    swaybg_command=None,
                    extra_sway_conf="output * bg #224466 solid_color",
                    log_name="comp.log",
                )
                outs = sorted(o["name"] for o in json.loads(run_cmd("swaymsg", "-r", "-t", "get_outputs", env=env)))
                assert len(outs) == 3, outs
                expected_outputs = 3
                single_rect = ("100", "100", "200", "100")
                multi_rect = ("400", "50", "1200", "200")
                multi_size = (1800, 300)
                recap_rect = ("500", "50", "400", "120")
                disable_output = lambda: run_cmd("swaymsg", f"output {outs[2]} disable", env=env)
            else:
                # 2 screens: scale 1.0 (logical 800x400 at x=0) + scale 1.5 (logical 600x400 at x=800)
                comp, _ = start_compositor(
                    work,
                    rt,
                    env,
                    compositor="hyprland",
                    outputs=(
                        {"mode": "800x400", "scale": 1, "x": 0, "y": 0},
                        {"mode": "900x600", "scale": 1.5, "x": 800, "y": 0},
                    ),
                    workspace_tag="qs-screenshot-test",
                    log_name="comp.log",
                )
                outs = sorted(m["name"] for m in json.loads(run_cmd("hyprctl", "monitors", "-j", env=env)) if m["name"].startswith("HEADLESS"))
                assert len(outs) == 2, outs
                expected_outputs = 2
                single_rect = ("900", "100", "200", "100")
                multi_rect = ("400", "50", "800", "200")
                multi_size = (1200, 300)
                recap_rect = ("600", "50", "400", "120")
                disable_output = lambda: run_cmd("hyprctl", "eval", f'hl.monitor({{output="{outs[1]}",disabled=true}})', env=env)

            kbd_display, _kbd = attach_virtual_devices(work, rt / env["WAYLAND_DISPLAY"], keymap=keymap)
            log_path = work / "qs.log"
            shell, pid = start_quickshell(root, env, log_path, ipc_target="ss-bench")

            def ss_ipc(method, *args):
                return qs_ipc(pid, "screenshot", method, *args, env=env)

            def bench_ipc(method, *args):
                return qs_ipc(pid, "ss-bench", method, *args, env=env)

            def st():
                return json.loads(bench_ipc("state"))

            wait_for(lambda: len(st()["outputs"]) == expected_outputs and len(st()["screens"]) == expected_outputs, f"{expected_outputs} outputs registered", proc=shell)

            def open_ready():
                ss_ipc("area")
                wait_for(lambda: st()["active"] and st()["cursorHidden"] and st()["ready"], "screenshot active, cursorHidden & ready (wl_keyboard.enter)", proc=shell)
                time.sleep(0.15)  # allow secondary screens to settle initial frozen frame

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
            pixel = run_cmd("magick", str(png1), "-format", "%[hex:p{150,75}]", "info:", env=env)
            assert pixel.upper().startswith("224466"), f"Expected solid #224466 pixel from detached-at-rest crop, got {pixel!r}"

            # 2. Multi-screen mixed-scale stitched capture.
            before2 = list_pngs()
            open_ready()
            ss_ipc("select", *multi_rect)
            ss_ipc("capture")
            wait_for(lambda: not st()["active"] and not st()["capturing"], "multi-screen stitched capture finished", proc=shell)
            png2 = wait_encoded(before2, "multi-screen")
            assert read_png_size(png2) == multi_size, read_png_size(png2)
            pixel2 = run_cmd("magick", str(png2), "-format", "%[hex:p{100,100}]", "info:", env=env)
            assert pixel2.upper().startswith("224466"), f"Expected solid #224466 pixel from stitched crop, got {pixel2!r}"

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
            pixel3 = run_cmd("magick", str(png3), "-format", "%[hex:p{300,90}]", "info:", env=env)
            assert pixel3.upper().startswith("224466"), f"Expected solid #224466 pixel after rapid cancel+recapture, got {pixel3!r}"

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

            assert not any("Screenshot unavailable" in c for c in read_notify_calls(notify_log)), read_notify_calls(notify_log)
            assert_clean_log(log_path)
            print(
                f"PASS Screenshot Wayland E2E ({compositor}, {expected_outputs} mixed-scale screens): "
                f"1-screen PNG 300x150, stitched PNG {multi_size[0]}x{multi_size[1]}, rapid cancel+recapture 600x180, lock, output disable, 0 stray bmp, 0 warnings"
            )
        finally:
            disconnect_display(kbd_display)
            cleanup_bench(rt, shell, comp)


RENDER_FAILURE_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services
import qs.modules.screenshot

ShellRoot {
    id: root

    property int homeFrameSwappedCount: 0
    ScreenshotTool { id: tool }

    function toolWindows() {
        const out = [];
        const variants = tool.item;
        if (!variants || !variants.instances)
            return out;
        for (let i = 0; i < variants.instances.length; i++)
            out.push(variants.instances[i]);
        return out;
    }

    function homeQwin() {
        for (const w of toolWindows()) {
            if (w.home && w.contentItem)
                return w.contentItem.Window.window;
        }
        return null;
    }

    Connections {
        target: root.homeQwin()
        function onFrameSwapped() {
            root.homeFrameSwappedCount += 1;
        }
    }

    IpcHandler {
        target: "ss-render-fail"

        function setTimeouts(openMs: int, renderMs: int): void {
            Screenshot.openTimeoutMs = openMs;
            Screenshot.renderTimeoutMs = renderMs;
        }

        function emitSceneGraphError(isHome: bool, message: string): bool {
            for (const w of toolWindows()) {
                if (w.home !== isHome)
                    continue;
                const qwin = w.contentItem ? w.contentItem.Window.window : null;
                if (!qwin)
                    return false;
                qwin.sceneGraphError(1, message);
                return true;
            }
            return false;
        }

        function state(): string {
            const wins = toolWindows().map(w => ({
                screen: w.modelData ? w.modelData.name : "",
                home: !!w.home,
                sessionId: w.sessionId,
                windowActive: !!w.windowActive,
                presented: !!w.presented,
                stalled: !!w.stalled,
                renderFailed: !!w.renderFailed,
                ready: !!w.ready
            }));
            return JSON.stringify({
                active: Screenshot.active,
                ready: Screenshot.ready,
                activeSessionId: Screenshot.activeSessionId,
                startScreen: Screenshot.startScreen,
                homeFrameSwappedCount: root.homeFrameSwappedCount,
                windows: wins
            });
        }
    }
}
'''


def test_render_failure_recovery() -> None:
    """Part C: real ScreenshotTool.qml on Sway verifying sceneGraphError (home & secondary) and frameSwapped-without-Window.active."""
    # Subtest 1: real virtual keyboard (wl_keyboard.enter -> Window.active) + real QQuickWindow.sceneGraphError.
    with tempfile.TemporaryDirectory(prefix="qss-sg-", dir="/tmp") as tmp:
        work = Path(tmp)
        keymap = compile_keymap()
        root = copy_repo(work / "shell", repo=REPO)
        (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }\n")
        (root / "shell.qml").write_text(RENDER_FAILURE_SHELL)
        notify_log = work / "notify.log"
        bindir = setup_stubs(work / "bin", notify_log=notify_log)
        env, rt = isolated_env(work, bindir=bindir, isolate_home=True)
        env.pop("WLR_RENDERER", None)

        comp = None
        shell = None
        kbd_display = None
        _kbd = None
        try:
            comp, _ = start_compositor(
                work, rt, env, compositor="sway",
                outputs=(
                    {"mode": "800x400", "scale": 1, "x": 0, "y": 0},
                    {"mode": "800x400", "scale": 1, "x": 800, "y": 0},
                ),
                renderer=None, swaybg_command=None,
                extra_sway_conf="output * bg #224466 solid_color",
                log_name="comp.log",
            )
            kbd_display, _kbd = attach_virtual_devices(work, rt / env["WAYLAND_DISPLAY"], keymap=keymap)
            log_path = work / "qs.log"
            shell, pid = start_quickshell(root, env, log_path, ipc_target="ss-render-fail")

            def ss_ipc(method, *args):
                return qs_ipc(pid, "screenshot", method, *args, env=env)

            def rf_ipc(method, *args):
                return qs_ipc(pid, "ss-render-fail", method, *args, env=env)

            def st():
                return json.loads(rf_ipc("state"))

            ss_ipc("area")
            wait_for(
                lambda: st()["active"] and st()["ready"] and len(st()["windows"]) == 2 and all(w["ready"] for w in st()["windows"]),
                "2 screenshot overlay windows ready (home Window.active)",
                proc=shell,
            )
            s_ready = st()
            home_ready = [w for w in s_ready["windows"] if w["home"]][0]
            assert home_ready["windowActive"] and home_ready["presented"] and home_ready["sessionId"] == s_ready["activeSessionId"], s_ready

            # Secondary screen sceneGraphError -> only secondary stalls, home stays active & ready, no error notification.
            notify_before = len(read_notify_calls(notify_log))
            assert rf_ipc("emitSceneGraphError", "false", "secondary EGL failure") == "true"
            s_sec = st()
            assert s_sec["active"] and s_sec["ready"], s_sec
            sec_wins = [w for w in s_sec["windows"] if not w["home"]]
            home_wins = [w for w in s_sec["windows"] if w["home"]]
            assert len(sec_wins) == 1 and sec_wins[0]["stalled"] and sec_wins[0]["renderFailed"], sec_wins
            assert len(home_wins) == 1 and home_wins[0]["ready"] and not home_wins[0]["stalled"], home_wins
            time.sleep(0.1)
            assert len(read_notify_calls(notify_log)) == notify_before

            # Home screen sceneGraphError -> immediate close + notification + Print immediately usable again.
            t0 = time.monotonic()
            assert rf_ipc("emitSceneGraphError", "true", "Failed to initialize graphics backend for OpenGL.") == "true"
            wait_for(lambda: not st()["active"] and not st()["ready"], "home sceneGraphError closes overlay", proc=shell)
            assert time.monotonic() - t0 < 1.0, "home sceneGraphError must fail fast"
            calls = wait_for(
                lambda: read_notify_calls(notify_log)[notify_before:] if len(read_notify_calls(notify_log)) > notify_before else None,
                "error notification after home sceneGraphError",
            )
            assert any("Screenshot unavailable" in c and "Failed to initialize graphics backend for OpenGL." in c for c in calls), calls

            # Next Print opens cleanly and becomes ready again.
            ss_ipc("area")
            wait_for(lambda: st()["active"] and st()["ready"], "reopen succeeds after sceneGraphError", proc=shell)
            ss_ipc("close")
            wait_for(lambda: not st()["active"], "close after reopen", proc=shell)
            assert_clean_log(
                log_path,
                ignore_patterns=(
                    "Screenshot: ouverture impossible",
                    "Failed to create graphics context for qs::wayland::layershell::WlrLayershell",
                ),
            )
        finally:
            disconnect_display(kbd_display)
            cleanup_bench(rt, shell, comp)

    # Subtest 2: exact EGL_BAD_SURFACE (surface: 0x0) behavior on unmodified ScreenshotTool.qml:
    # Qt still emits frameSwapped() AND view.hasContent becomes true, yet Window.active (wl_keyboard.enter) stays false.
    with tempfile.TemporaryDirectory(prefix="qss-noactive-", dir="/tmp") as tmp:
        work = Path(tmp)
        root = copy_repo(work / "shell", repo=REPO)
        (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }\n")
        (root / "shell.qml").write_text(RENDER_FAILURE_SHELL)
        notify_log = work / "notify.log"
        bindir = setup_stubs(work / "bin", notify_log=notify_log)
        env, rt = isolated_env(work, bindir=bindir, isolate_home=True)
        env.pop("WLR_RENDERER", None)

        comp = None
        shell = None
        try:
            comp, _ = start_compositor(
                work, rt, env, compositor="sway",
                outputs=({"mode": "800x400", "scale": 1, "x": 0, "y": 0},),
                renderer=None, swaybg_command=None,
                extra_sway_conf="output * bg #224466 solid_color",
                log_name="comp.log",
            )
            log_path = work / "qs.log"
            shell, pid = start_quickshell(root, env, log_path, ipc_target="ss-render-fail")

            def ss_ipc(method, *args):
                return qs_ipc(pid, "screenshot", method, *args, env=env)

            def rf_ipc(method, *args):
                return qs_ipc(pid, "ss-render-fail", method, *args, env=env)

            def st():
                return json.loads(rf_ipc("state"))

            rf_ipc("setTimeouts", "4000", "250")
            t0 = time.monotonic()
            ss_ipc("area")
            wait_for(lambda: not st()["active"] and not st()["ready"], "unmapped overlay (frameSwapped without Window.active) triggers renderTimeout", timeout=3.0, proc=shell)
            elapsed = time.monotonic() - t0
            s_after = st()
            assert s_after["homeFrameSwappedCount"] >= 1, f"Expected Qt frameSwapped to have fired (proving it cannot disarm watchdog), got {s_after}"
            assert elapsed < 3.0, f"Expected fast renderTimeout recovery (<3s, well below 4s openTimeout), took {elapsed:.2f}s"
            calls = wait_for(
                lambda: read_notify_calls(notify_log) if read_notify_calls(notify_log) else None,
                "error notification when layer never maps/activates",
            )
            assert any("Screenshot unavailable" in c and "insufficient GPU memory" in " ".join(c) for c in calls), calls
            assert_clean_log(log_path, ignore_patterns=("Screenshot: ouverture impossible",))
        finally:
            cleanup_bench(rt, shell, comp)

    print("PASS Screenshot render-failure recovery: secondary stall, immediate home sceneGraphError, frameSwapped-without-Window.active watchdog, error notification, clean reopen, 0 warnings")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unit-only", action="store_true")
    parser.add_argument("--compositor", choices=("sway", "hyprland", "both"), default="sway")
    args = parser.parse_args()
    test_state_machine()
    if not args.unit_only:
        if args.compositor in ("sway", "both"):
            test_render_failure_recovery()
        for comp in (("sway", "hyprland") if args.compositor == "both" else (args.compositor,)):
            test_wayland_e2e(comp)
