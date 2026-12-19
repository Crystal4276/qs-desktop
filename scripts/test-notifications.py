#!/usr/bin/env python3
"""Notification panel geometry and interaction on isolated Wayland benches."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from tests.bench import (
    assert_clean_log,
    cleanup_bench,
    copy_repo,
    install_stubs,
    isolated_env,
    qs_ipc,
    run_cmd,
    start_compositor,
    start_quickshell,
    wait_for,
)


def test(work: Path, compositor: str, scale: float, shots: Path | None, height: int) -> None:
    root = copy_repo(work / "shell", repo=REPO)
    shutil.copy2(REPO / "scripts/tests/notifications/shell.qml", root / "shell.qml")
    p = root / "modules/bar/NotificationsPanel.qml"
    p.write_text(
        p.read_text().replace(
            "    id: root",
            "    id: root\n    readonly property alias testList: historyList\n"
            "    readonly property alias testControls: controls\n"
            "    readonly property alias testScrollbar: historyList.scrollBar",
            1,
        )
    )
    (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }")
    shutil.copy2(REPO / "scripts/tests/services/Media.qml", root / "services/Media.qml")

    bindir = install_stubs(work / "bin")
    env, runtime = isolated_env(work, bindir=bindir)
    shell = None
    sway = None
    try:
        sway, _ = start_compositor(
            work,
            runtime,
            env,
            compositor=compositor,
            width=1920,
            height=height,
            scale=scale,
            workspace_tag="qs-notification-test",
        )
        qs_log = work / "qs.log"
        shell, pid = start_quickshell(
            root,
            env,
            qs_log,
            ipc_target="notification-test",
            bus_file=work / "bus-address",
        )

        def ipc(method: str, *args: object) -> str:
            return qs_ipc(pid, "notification-test", method, *args, env=env)

        def state() -> dict:
            time.sleep(0.12)
            return json.loads(ipc("state"))

        ipc("open")
        ipc("fill", 1)
        short = state()
        assert short["height"] < short["max"] and not short["scrollbar"], short
        for media in ("true", "false"):
            ipc("media", media)
            for quiet in ("true", "false"):
                ipc("quiet", quiet)
                ipc("fill", 100)
                s = state()
                assert abs(s["height"] - s["max"]) < 1 and s["listHeight"] > 100 and s["scrollbar"], s
                assert s["outerY"] == 0, s
                ipc("wheel")
                t = state()
                assert t["y"] > 0 and t["controlsY"] == s["controlsY"], t
                ipc("end")
                ipc("remove")
                t = state()
                assert t["y"] <= t["content"] - t["listHeight"] + 1, t
        before = state()
        ipc("expand")
        expanded = state()
        assert expanded["content"] > before["content"], expanded
        ipc("close")
        ipc("open")
        assert state()["y"] == 0
        ipc("drag")
        assert state()["y"] > 0, state()
        ipc("fill", 101)
        s = state()
        assert s["count"] == 100 and s["first"] == "Message 1", s
        ipc("tab")
        assert state()["focus"]
        assert ipc("keyboardEnd") == "true", state()
        s = state()
        assert s["y"] > 0 and s["outerY"] == 0, s
        ipc("pressEscape")
        assert not state()["visible"], state()
        ipc("open")
        assert state()["y"] == 0, state()

        # Overflow also works with native D-Bus notifications, including live quiet entries.
        ipc("clear")
        ipc("quiet", "true")
        owner = run_cmd(
            "/usr/bin/gdbus",
            "call",
            "--session",
            "--dest",
            "org.freedesktop.DBus",
            "--object-path",
            "/org/freedesktop/DBus",
            "--method",
            "org.freedesktop.DBus.GetConnectionUnixProcessID",
            "org.freedesktop.Notifications",
            env=env,
        )
        if not re.search(rf"uint32 {pid}\b", owner):
            raise RuntimeError("Notification server is not the isolated Quickshell: " + owner)
        for i in range(105):
            run_cmd(
                "/usr/bin/gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.Notifications",
                "--object-path",
                "/org/freedesktop/Notifications",
                "--method",
                "org.freedesktop.Notifications.Notify",
                "Review",
                "0",
                "dialog-information",
                f"Native {i}",
                "Native body",
                "[]",
                "{}",
                "4000",
                env=env,
            )
        s = state()
        assert s["count"] == 100 and s["first"] == "Native 5" and s["popups"] == 0, s
        assert s["quiet"] <= 100, s
        ipc("clear")
        assert state()["quiet"] == 0, state()
        ipc("quiet", "false")
        ipc("fill", 100)
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            ipc("shot", str(shots / f"notifications-{compositor}-{scale}.png"))
            time.sleep(0.4)

        # PersistentProperties retain the history through a real reload.
        qml = root / "shell.qml"
        text = qml.read_text().replace("import QtTest", "").replace("TestCase { id: events; parent: panel.frameItem; when: false }", "")
        # QtTest cannot instantiate its singleton across a Quickshell reload.
        text = text[: text.index("        function wheel()")] + text[text.index("        function shot(") :]
        loaded = qs_log.read_text().count("Configuration Loaded")
        qml.write_text(text + "\n// reload\n")
        wait_for(lambda: qs_log.read_text().count("Configuration Loaded") > loaded, "reload complete", proc=shell)
        wait_for(lambda: "target notification-test" in run_cmd("qs", "ipc", "--pid", pid, "show", env=env), "IPC after reload", proc=shell)
        assert state()["count"] == 100, state()
        ipc("preview")
        ipc("close")
        assert not state()["seen"], state()
        ipc("open")
        ipc("close")
        assert state()["seen"], state()
        ipc("open")
        ipc("end")
        ipc("clear")
        s = state()
        assert s["count"] == 0 and s["y"] == 0 and not s["scrollbar"] and s["height"] < s["max"], s

        assert_clean_log(qs_log)
        print(
            f"PASS {compositor} scale {scale}: geometry, wheel/drag, expansion, keyboard to last row/Escape, "
            "105 native notifications on verified private bus, cap/eviction/clear, reload, preview/seen"
        )
    finally:
        cleanup_bench(runtime, shell, sway)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compositor", choices=["sway", "hyprland"], default="sway")
    p.add_argument("--scale", type=float, default=1)
    p.add_argument("--shots", type=Path)
    p.add_argument("--height", type=int, default=1200)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="qsn-", dir="/tmp") as tmp:
        try:
            test(Path(tmp), args.compositor, args.scale, args.shots, args.height)
        except Exception:
            for name in ("qs.log", "sway.log"):
                log = Path(tmp) / name
                if log.exists():
                    print(log.read_text()[-15000:])
            raise
