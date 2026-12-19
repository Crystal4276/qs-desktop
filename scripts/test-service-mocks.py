#!/usr/bin/env python3
"""Regression tests for REV-06: Media & Battery mock interface parity and UI state matrix.

Verifies:
1. Static property/method parity between real services/{Media,Battery}.qml and their test mocks.
2. Real MediaCard.qml, Mpris.qml, and BatteryModule.qml rendered in isolated offscreen Quickshell
   across every required state (player absent/playing/paused, capability flags true/false, minimal
   player object, battery absent/plugged-not-charging/charging/discharging) with zero QML warnings.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.wayland_input import stop_proc_group, unmount_portal_doc

MEDIA_INTERNAL = {"lastPlaying"}
BATTERY_INTERNAL = {"check"}

PROP_RE = re.compile(r"^[ ]{4}(?:readonly\s+)?property\s+\S+\s+([A-Za-z_][A-Za-z0-9_]*)\s*:", re.M)
FUNC_RE = re.compile(r"^[ ]{4}function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.M)

PROBE_SHELL = r'''import QtQuick
import QtQuick.Window
import Quickshell
import Quickshell.Io
import qs.config
import qs.services
import qs.modules.bar

ShellRoot {
    id: root

    Window {
        visible: true
        width: 420
        height: 240

        MediaCard {
            id: mediaCard
            width: 360
        }

        Mpris {
            id: mpris
            extraWidth: 240
        }

        BatteryModule {
            id: batteryModule
        }
    }

    function collectButtons(item) {
        let out = [];
        if (!item)
            return out;
        if (typeof item.glyph === "string" && typeof item.enabled === "boolean")
            out.push({ glyph: item.glyph, enabled: item.enabled, filled: !!item.filled });
        for (const child of item.children ?? [])
            out = out.concat(collectButtons(child));
        return out;
    }

    IpcHandler {
        target: "mock-probe"

        function setPlayerJson(raw: string): void {
            Media.player = JSON.parse(raw);
        }

        function setPaused(value: bool): void {
            Media.paused = value;
        }

        function setExtraIcons(count: int): void {
            Media.extraIcons = count;
        }

        function setBattery(available: bool, charging: bool, plugged: bool, percent: int): void {
            Battery.available = available;
            Battery.charging = charging;
            Battery.plugged = plugged;
            Battery.percent = percent;
        }

        function state(): string {
            const buttons = root.collectButtons(mediaCard);
            const icon = batteryModule.children[0];
            return JSON.stringify({
                mediaCardVisible: mediaCard.visible,
                mprisShown: mpris.shown,
                mprisPrefixCount: mpris.prefixSegments.length,
                mediaPaused: Media.paused,
                mediaCanGoPrevious: Media.canGoPrevious,
                mediaCanTogglePlaying: Media.canTogglePlaying,
                mediaCanGoNext: Media.canGoNext,
                mediaLength: Media.length,
                buttons: buttons,
                playGlyph: Theme.icon.mediaPlay,
                pauseGlyph: Theme.icon.mediaPause,
                batteryShown: batteryModule.shown,
                batteryReady: Battery.ready,
                batteryCharging: Battery.charging,
                batteryPlugged: Battery.plugged,
                batteryDischarging: Battery.discharging,
                batteryWarning: Battery.warning,
                batteryBadge: icon.badge,
                batteryGlyph: icon.children[0].text,
                chargingGlyph: Theme.icon.batteryCharging,
                batteryColor: icon.color.toString(),
                batteryLevelOf: [Battery.levelOf(10), Battery.levelOf(25), Battery.levelOf(50)],
                warningColor: Theme.module.batteryWarning.toString(),
                normalColor: Theme.module.battery.toString()
            });
        }
    }
}
'''


def extract_interface(path: Path, excluded: set[str]) -> tuple[set[str], set[str]]:
    text = path.read_text()
    props = {m.group(1) for m in PROP_RE.finditer(text) if not m.group(1).startswith("_") and m.group(1) not in excluded}
    funcs = {m.group(1) for m in FUNC_RE.finditer(text) if not m.group(1).startswith("_") and m.group(1) not in excluded}
    return props, funcs


def check_static_parity() -> None:
    real_media_props, real_media_funcs = extract_interface(REPO / "services/Media.qml", MEDIA_INTERNAL)
    assert {"canTogglePlaying", "canGoPrevious", "canGoNext", "player", "paused", "length"} <= real_media_props
    for mock_rel in ("scripts/tests/services/Media.qml", "scripts/tests/bar/Media.qml"):
        mock_props, mock_funcs = extract_interface(REPO / mock_rel, set())
        missing_props = sorted(real_media_props - mock_props)
        missing_funcs = sorted(real_media_funcs - mock_funcs)
        assert not missing_props, f"{mock_rel} missing properties from services/Media.qml: {missing_props}"
        assert not missing_funcs, f"{mock_rel} missing functions from services/Media.qml: {missing_funcs}"

    real_bat_props, real_bat_funcs = extract_interface(REPO / "services/Battery.qml", BATTERY_INTERNAL)
    assert {"available", "ready", "percent", "charging", "plugged", "discharging", "warning"} <= real_bat_props
    mock_bat_props, mock_bat_funcs = extract_interface(REPO / "scripts/tests/bar/Battery.qml", set())
    missing_bat_props = sorted(real_bat_props - mock_bat_props)
    missing_bat_funcs = sorted(real_bat_funcs - mock_bat_funcs)
    assert not missing_bat_props, f"scripts/tests/bar/Battery.qml missing properties: {missing_bat_props}"
    assert not missing_bat_funcs, f"scripts/tests/bar/Battery.qml missing functions: {missing_bat_funcs}"
    print("PASS static interface parity: services/{Media,Battery}.qml match all mocks")


def run_cmd(*args, **kwargs) -> str:
    return subprocess.check_output(
        args, text=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15, **kwargs
    ).strip()


def wait_for(predicate, description: str, timeout: float = 15):
    deadline = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except Exception as exc:
            last_err = exc
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}: {last_err}")


def launch_probe(work: Path, media_mock: Path, battery_mock: Path):
    root = work / "shell"
    for d in ("services", "config", "modules/bar", "modules/controls"):
        (root / d).mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO / "config/Theme.qml", root / "config/Theme.qml")
    (root / "assets").symlink_to(REPO / "assets")
    for qml in (REPO / "modules/bar").glob("*.qml"):
        shutil.copy2(qml, root / "modules/bar" / qml.name)
    for qml in (REPO / "modules/controls").glob("*.qml"):
        shutil.copy2(qml, root / "modules/controls" / qml.name)
    shutil.copy2(media_mock, root / "services/Media.qml")
    shutil.copy2(battery_mock, root / "services/Battery.qml")
    (root / "shell.qml").write_text(PROBE_SHELL)

    runtime = work / "r"
    runtime.mkdir(mode=0o700)
    bindir = work / "bin"
    bindir.mkdir()
    for name in ("nordvpn", "systemctl", "brightnessctl", "notify-send"):
        stub = bindir / name
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)

    env = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        XDG_RUNTIME_DIR=str(runtime),
        XDG_STATE_HOME=str(work / "state"),
        XDG_CACHE_HOME=str(work / "cache"),
        QS_TEST="1",
        NO_COLOR="1",
        NO_AT_BRIDGE="1",
        GIO_USE_VFS="local",
        GVFS_DISABLE_FUSE="1",
        PATH=str(bindir) + ":" + os.environ["PATH"],
    )
    for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "QS_IDLE_SOCKET", "QS_LOCK_STATE"):
        env.pop(k, None)

    log_path = work / "qs.log"
    with log_path.open("w") as log_file:
        proc = subprocess.Popen(
            ["dbus-run-session", "--", "qs", "-p", str(root)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        pid = wait_for(lambda: run_cmd("pgrep", "-P", str(proc.pid), "qs"), "qs child pid")
        wait_for(lambda: "target mock-probe" in run_cmd("qs", "ipc", "--pid", pid, "show", env=env), "mock-probe IPC")
    except BaseException:
        stop_proc_group(proc)
        unmount_portal_doc(runtime)
        if log_path.exists():
            print(log_path.read_text())
        raise
    return proc, pid, env, log_path


def assert_clean_log(log_path: Path) -> None:
    log = re.sub(r"\x1b\[[0-9;]*m", "", log_path.read_text())
    bad = [
        line for line in log.splitlines()
        if any(tok in line for tok in ("WARN scene:", "Unable to assign", "TypeError", "ReferenceError", "Failed to load"))
        or re.search(r"\b[Bb]inding loop\b", line)
        or re.search(r"^\s*ERROR\b", line)
    ]
    assert not bad, f"Unexpected QML diagnostics in {log_path}:\n" + "\n".join(bad)


def test_shared_mock_states() -> None:
    with tempfile.TemporaryDirectory(prefix="qs-mocks-shared-", dir="/tmp") as tmp:
        work = Path(tmp)
        proc, pid, env, log_path = launch_probe(
            work,
            REPO / "scripts/tests/services/Media.qml",
            REPO / "scripts/tests/bar/Battery.qml",
        )
        try:
            def ipc(method, *args):
                return run_cmd("qs", "ipc", "--pid", pid, "call", "mock-probe", method, *map(str, args), env=env)

            def st():
                return json.loads(ipc("state"))

            # 1. Player absent
            s = st()
            assert not s["mediaCardVisible"] and not s["mprisShown"], s
            assert not s["mediaPaused"] and not s["mediaCanGoPrevious"] and not s["mediaCanTogglePlaying"] and not s["mediaCanGoNext"], s
            assert len(s["buttons"]) == 3 and all(not b["enabled"] for b in s["buttons"]), s["buttons"]

            # 2. Playing with all capabilities enabled
            ipc("setPlayerJson", json.dumps({
                "dbusName": "org.mpris.MediaPlayer2.spotify",
                "trackTitle": "Around the Fur",
                "trackArtist": "Deftones",
                "trackAlbum": "Around the Fur",
                "isPlaying": True,
                "canGoPrevious": True,
                "canTogglePlaying": True,
                "canGoNext": True,
                "canSeek": True,
                "lengthSupported": True,
                "length": 210,
                "position": 42,
            }))
            s = st()
            assert s["mediaCardVisible"] and s["mprisShown"] and not s["mediaPaused"], s
            assert s["mprisPrefixCount"] == 1 and s["mediaLength"] == 210, s
            assert [b["enabled"] for b in s["buttons"]] == [True, True, True], s["buttons"]
            assert s["buttons"][1]["glyph"] == s["pauseGlyph"], s["buttons"]

            # 3. Paused
            ipc("setPlayerJson", json.dumps({
                "dbusName": "org.mpris.MediaPlayer2.spotify",
                "trackTitle": "Around the Fur",
                "trackArtist": "Deftones",
                "isPlaying": False,
                "canGoPrevious": True,
                "canTogglePlaying": True,
                "canGoNext": True,
            }))
            s = st()
            assert s["mediaCardVisible"] and s["mediaPaused"] and s["mprisPrefixCount"] == 2, s
            assert s["buttons"][1]["glyph"] == s["playGlyph"], s["buttons"]

            # 4-6. Capability combinations: previous/next/toggle available or unavailable
            for prev_ok, toggle_ok, next_ok in [
                (False, True, True),
                (True, True, False),
                (True, False, True),
                (False, False, False),
            ]:
                ipc("setPlayerJson", json.dumps({
                    "trackTitle": "Track",
                    "trackArtist": "Artist",
                    "isPlaying": True,
                    "canGoPrevious": prev_ok,
                    "canTogglePlaying": toggle_ok,
                    "canGoNext": next_ok,
                }))
                s = st()
                assert [s["mediaCanGoPrevious"], s["mediaCanTogglePlaying"], s["mediaCanGoNext"]] == [prev_ok, toggle_ok, next_ok], s
                assert [b["enabled"] for b in s["buttons"]] == [prev_ok, toggle_ok, next_ok], s["buttons"]

            # Minimal plain player object (like test-notifications.py)
            ipc("setPlayerJson", json.dumps({"trackTitle": "Example track", "trackArtist": "Artist", "trackAlbum": "Album"}))
            s = st()
            assert s["mediaCardVisible"] and [b["enabled"] for b in s["buttons"]] == [False, False, False], s

            # Back to absent
            ipc("setPlayerJson", "null")
            s = st()
            assert not s["mediaCardVisible"] and not s["mprisShown"], s

            # 7. Battery absent
            ipc("setBattery", "false", "false", "false", "0")
            s = st()
            assert not s["batteryShown"] and not s["batteryReady"] and not s["batteryDischarging"] and not s["batteryWarning"], s

            # 8. Battery plugged without charging (plug badge active, not red)
            ipc("setBattery", "true", "false", "true", "80")
            s = st()
            assert s["batteryShown"] and s["batteryPlugged"] and not s["batteryCharging"] and s["batteryBadge"], s
            assert not s["batteryDischarging"] and not s["batteryWarning"] and s["batteryColor"] == s["normalColor"], s

            # 9. Battery charging (no plug badge, charging icon)
            ipc("setBattery", "true", "true", "true", "55")
            s = st()
            assert s["batteryShown"] and s["batteryPlugged"] and s["batteryCharging"] and not s["batteryBadge"], s
            assert s["batteryGlyph"] == s["chargingGlyph"] and s["batteryLevelOf"] == [15, 30, 101], s
            assert not s["batteryDischarging"] and not s["batteryWarning"], s

            # Discharging below warning threshold -> red warning
            ipc("setBattery", "true", "false", "false", "25")
            s = st()
            assert s["batteryShown"] and s["batteryDischarging"] and not s["batteryPlugged"] and s["batteryWarning"], s
            assert s["batteryColor"] == s["warningColor"], s

            assert_clean_log(log_path)
            print("PASS shared Media + Battery mocks: all 9 REV-06 states verified with 0 QML warnings")
        except Exception:
            if log_path.exists():
                print(log_path.read_text())
            raise
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(work / "r")


def test_bar_variant_mock() -> None:
    with tempfile.TemporaryDirectory(prefix="qs-mocks-bar-", dir="/tmp") as tmp:
        work = Path(tmp)
        proc, pid, env, log_path = launch_probe(
            work,
            REPO / "scripts/tests/bar/Media.qml",
            REPO / "scripts/tests/bar/Battery.qml",
        )
        try:
            def ipc(method, *args):
                return run_cmd("qs", "ipc", "--pid", pid, "call", "mock-probe", method, *map(str, args), env=env)

            def st():
                return json.loads(ipc("state"))

            # Startup state: player present & paused, capabilities defined booleans, battery available & not plugged
            s = st()
            assert s["mediaCardVisible"] and s["mprisShown"] and s["mediaPaused"], s
            assert [b["enabled"] for b in s["buttons"]] == [True, True, True], s["buttons"]
            assert s["batteryShown"] and not s["batteryPlugged"] and not s["batteryCharging"], s

            # Bar probe-style plain configure + paused toggle + extraIcons + absent
            ipc("setPlayerJson", json.dumps({"trackArtist": "Ren", "trackTitle": "Hi Ren"}))
            ipc("setPaused", "false")
            ipc("setExtraIcons", "3")
            s = st()
            assert s["mediaCardVisible"] and not s["mediaPaused"] and s["mprisPrefixCount"] == 1, s
            assert [b["enabled"] for b in s["buttons"]] == [False, False, False], s["buttons"]

            ipc("setPlayerJson", "null")
            ipc("setBattery", "false", "false", "false", "70")
            s = st()
            assert not s["mediaCardVisible"] and not s["mprisShown"] and not s["batteryShown"], s

            assert_clean_log(log_path)
            print("PASS bar variant Media + Battery mocks: startup, configure, extraIcons, absent with 0 QML warnings")
        except Exception:
            if log_path.exists():
                print(log_path.read_text())
            raise
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(work / "r")


if __name__ == "__main__":
    check_static_parity()
    test_shared_mock_states()
    test_bar_variant_mock()
