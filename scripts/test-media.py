#!/usr/bin/env python3
"""Isolated Sway + private D-Bus bench for services/Media.qml (ShairportSync filter, playerctld, selected/recent)."""
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

FAKE_MPRIS = r'''import sys
import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

XML = """<node>
  <interface name="org.mpris.MediaPlayer2">
    <property name="Identity" type="s" access="read"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
    <method name="PlayPause"/>
    <method name="Play"/>
    <method name="Pause"/>
    <method name="Next"/>
    <method name="Previous"/>
  </interface>
  <interface name="org.test.Ctl">
    <method name="SetStatus"><arg name="s" type="s" direction="in"/></method>
    <method name="GetCalls"><arg name="c" type="s" direction="out"/></method>
  </interface>
</node>"""

bus_name, identity, init_status = sys.argv[1], sys.argv[2], sys.argv[3]
status = [init_status]
calls = []
conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
node = Gio.DBusNodeInfo.new_for_xml(XML)


def get_prop(c, sender, path, iface, prop):
    if prop == "Identity":
        return GLib.Variant("s", identity)
    if prop == "PlaybackStatus":
        return GLib.Variant("s", status[0])
    if prop == "Metadata":
        if status[0] == "Stopped":
            return GLib.Variant("a{sv}", {})
        return GLib.Variant("a{sv}", {"xesam:title": GLib.Variant("s", f"{identity} Track")})
    return GLib.Variant("b", True)


def on_call(c, sender, path, iface, method, params, inv):
    if method == "SetStatus":
        status[0] = params.unpack()[0]
        c.emit_signal(
            None,
            "/org/mpris/MediaPlayer2",
            "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            GLib.Variant(
                "(sa{sv}as)",
                ("org.mpris.MediaPlayer2.Player", {"PlaybackStatus": GLib.Variant("s", status[0])}, []),
            ),
        )
        inv.return_value(None)
    elif method == "GetCalls":
        inv.return_value(GLib.Variant("(s)", (",".join(calls),)))
    elif method in ("PlayPause", "Play", "Pause", "Next", "Previous"):
        calls.append(method)
        inv.return_value(None)


for inf in node.interfaces:
    conn.register_object("/org/mpris/MediaPlayer2", inf, on_call, get_prop, None)
Gio.bus_own_name_on_connection(conn, bus_name, Gio.BusNameOwnerFlags.NONE, None, None)
GLib.MainLoop().run()
'''

TEST_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

ShellRoot {
    IpcHandler {
        target: "media-test"
        function shift(up: bool): void { Media.shift(up); }
        function state(): string {
            return JSON.stringify({
                players: Media.players.map(p => p.dbusName),
                player: Media.player ? Media.player.dbusName : "",
                selected: Media.selected,
                recent: Media.recent,
                paused: Media.paused,
                playerName: Media.playerName,
                canTogglePlaying: Media.canTogglePlaying,
                canGoNext: Media.canGoNext,
                canGoPrevious: Media.canGoPrevious
            });
        }
    }
}
'''


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=10, **kwargs).strip()


def wait_for(pred, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            v = pred()
            if v:
                return v
        except Exception:
            pass
        time.sleep(0.05)
    raise AssertionError("Timed out waiting for predicate")


def main():
    work = Path(tempfile.mkdtemp(prefix="qs-media-bench-"))
    procs = []
    logs = []
    failures = []

    def spawn(cmd, name, env):
        log = (work / f"{name}.log").open("w")
        logs.append(log)
        p = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        procs.append(p)
        return p

    try:
        root = work / "shell"
        shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", ".shots", "__pycache__"))
        (root / "shell.qml").write_text(TEST_SHELL)

        runtime = work / "r"
        runtime.mkdir(mode=0o700)
        bindir = work / "bin"
        bindir.mkdir()
        for name in ("nordvpn", "systemctl", "brightnessctl", "notify-send"):
            t = bindir / name
            t.write_text("#!/bin/sh\nexit 1\n")
            t.chmod(0o755)

        bus_path = runtime / "bus"
        env = dict(
            os.environ,
            HOME=str(work),
            XDG_RUNTIME_DIR=str(runtime),
            XDG_CONFIG_HOME=str(work / "config"),
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            DBUS_SESSION_BUS_ADDRESS=f"unix:path={bus_path}",
            WLR_BACKENDS="headless",
            WLR_RENDERER="pixman",
            WLR_LIBINPUT_NO_DEVICES="1",
            QS_TEST="1",
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
            PATH=str(bindir) + ":" + os.environ["PATH"],
        )
        for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "QS_IDLE_SOCKET", "QS_LOCK_STATE"):
            env.pop(k, None)

        spawn(["dbus-daemon", "--session", "--nofork", f"--address=unix:path={bus_path}"], "dbus", env)
        wait_for(lambda: bus_path.exists())

        helper = work / "fake_mpris.py"
        helper.write_text(FAKE_MPRIS)
        spawn(["python3", str(helper), "org.mpris.MediaPlayer2.playerctld", "playerctld", "Playing"], "playerctld", env)
        spawn(["python3", str(helper), "org.mpris.MediaPlayer2.ShairportSync", "Shairport Sync", "Stopped"], "shairport", env)
        wait_for(lambda: "org.mpris.MediaPlayer2.ShairportSync" in run("busctl", "--user", "list", env=env))
        wait_for(lambda: "org.mpris.MediaPlayer2.playerctld" in run("busctl", "--user", "list", env=env))

        cfg = work / "sway.conf"
        cfg.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode 1920x1080 scale 1\n")
        sway = spawn(["sway", "-c", str(cfg)], "sway", env)
        sock = runtime / f"sway-ipc.{os.getuid()}.{sway.pid}.sock"
        wait_for(lambda: sock.exists())
        env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
        display = wait_for(lambda: next((p for p in runtime.glob("wayland-*") if p.is_socket()), None))
        env.update(WAYLAND_DISPLAY=display.name, QT_QPA_PLATFORM="wayland")

        qs = spawn(["qs", "-p", str(root)], "qs", env)
        pid = str(qs.pid)
        wait_for(lambda: "target media-test" in run("qs", "ipc", "--pid", pid, "show", env=env))

        def st():
            return json.loads(run("qs", "ipc", "--pid", pid, "call", "media-test", "state", env=env))

        def set_status(bus_name, value):
            run("busctl", "--user", "call", bus_name, "/org/mpris/MediaPlayer2", "org.test.Ctl", "SetStatus", "s", value, env=env)

        def check(name, cond, detail=""):
            if cond:
                print(f"PASS {name}")
            else:
                print(f"FAIL {name}: {detail}")
                failures.append(f"{name}: {detail}")

        # 1. Both playerctld (Playing) and ShairportSync (Stopped) are excluded -> no player shown.
        time.sleep(0.3)
        s0 = st()
        check("1-idle-shairport-and-playerctld-excluded", s0["players"] == [] and s0["player"] == "", s0)

        # 2. ShairportSync Playing -> shown, Paused -> still shown, Stopped -> hidden again & recent cleared.
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Playing")
        s_play = wait_for(lambda: (lambda s: s if s["player"] == "org.mpris.MediaPlayer2.ShairportSync" and not s["paused"] else None)(st()))
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Paused")
        s_pause = wait_for(lambda: (lambda s: s if s["player"] == "org.mpris.MediaPlayer2.ShairportSync" and s["paused"] else None)(st()))
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Stopped")
        s_stop = wait_for(lambda: (lambda s: s if s["players"] == [] and s["player"] == "" and s["recent"] == "" else None)(st()))
        check("2-shairport-lifecycle-visibility", bool(s_play and s_pause and s_stop), f"play={s_play}, pause={s_pause}, stop={s_stop}")

        # 3. Stale `selected` cleared when ShairportSync stops: later Paused reconnect must NOT steal from playing Spotify!
        spawn(["python3", str(helper), "org.mpris.MediaPlayer2.spotify", "Spotify", "Playing"], "spotify", env)
        wait_for(lambda: st()["player"] == "org.mpris.MediaPlayer2.spotify")
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Paused")
        wait_for(lambda: len(st()["players"]) == 2)
        run("qs", "ipc", "--pid", pid, "call", "media-test", "shift", "true", env=env)
        s_sel = wait_for(lambda: (lambda s: s if s["selected"] == "org.mpris.MediaPlayer2.ShairportSync" and s["player"] == "org.mpris.MediaPlayer2.ShairportSync" else None)(st()))
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Stopped")
        s_after_stop = wait_for(lambda: (lambda s: s if s["selected"] == "" and s["player"] == "org.mpris.MediaPlayer2.spotify" else None)(st()))
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Paused")
        wait_for(lambda: len(st()["players"]) == 2)
        time.sleep(0.2)
        s_reconn = st()
        check(
            "3-stale-selected-cleared-on-stop",
            bool(s_sel and s_after_stop) and s_reconn["selected"] == "" and s_reconn["player"] == "org.mpris.MediaPlayer2.spotify",
            f"reconn={s_reconn}",
        )

        # 4. Stale `recent` cleared when ShairportSync stops: later Paused reconnect must NOT steal from paused preferred Spotify!
        set_status("org.mpris.MediaPlayer2.spotify", "Paused")
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Playing")
        wait_for(lambda: st()["recent"] == "org.mpris.MediaPlayer2.ShairportSync")
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Stopped")
        wait_for(lambda: st()["recent"] == "" and st()["player"] == "org.mpris.MediaPlayer2.spotify")
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Paused")
        wait_for(lambda: len(st()["players"]) == 2)
        time.sleep(0.2)
        s_recent = st()
        check(
            "4-stale-recent-cleared-on-stop",
            s_recent["recent"] == "" and s_recent["player"] == "org.mpris.MediaPlayer2.spotify",
            s_recent,
        )

        # 5. Wheel shift does not land on stopped ShairportSync.
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Stopped")
        wait_for(lambda: st()["players"] == ["org.mpris.MediaPlayer2.spotify"])
        run("qs", "ipc", "--pid", pid, "call", "media-test", "shift", "true", env=env)
        time.sleep(0.15)
        s_shift = st()
        check("5-shift-ignores-stopped-shairport", s_shift["player"] == "org.mpris.MediaPlayer2.spotify", s_shift)

        # 6. When MultiroomHandoff is inactive (QS_TEST=1), Media playPause/next/previous fall back to native MPRIS.
        set_status("org.mpris.MediaPlayer2.ShairportSync", "Playing")
        wait_for(lambda: st()["player"] == "org.mpris.MediaPlayer2.ShairportSync")
        s_cap = st()
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        run("qs", "ipc", "--pid", pid, "call", "media", "previous", env=env)
        calls_out = wait_for(lambda: (
            lambda out: out if any(p in out for p in ("PlayPause,Next,Previous", "Pause,Next,Previous")) else None
        )(run("busctl", "--user", "call", "org.mpris.MediaPlayer2.ShairportSync", "/org/mpris/MediaPlayer2", "org.test.Ctl", "GetCalls", env=env)))
        check(
            "6-mpris-fallback-when-handoff-inactive",
            s_cap["canTogglePlaying"] and s_cap["canGoNext"] and s_cap["canGoPrevious"] and any(p in calls_out for p in ("PlayPause,Next,Previous", "Pause,Next,Previous")),
            f"cap={s_cap} calls={calls_out}",
        )

        log = (work / "qs.log").read_text()
        qs_bad = [l for l in log.splitlines() if any(k in l for k in ("Media.qml", "ReferenceError", "TypeError", "Binding loop"))]
        check("7-zero-qml-warnings", not qs_bad, qs_bad)

        if failures:
            raise SystemExit(f"{len(failures)} FAILED")
        print("ALL 7 CHECKS PASSED!")
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                    p.wait(timeout=5)
                except Exception:
                    try:
                        os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                    except Exception:
                        pass
        for log in logs:
            try:
                log.close()
            except Exception:
                pass
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
