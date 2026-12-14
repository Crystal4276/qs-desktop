#!/usr/bin/env python3
"""Isolated Sway + private PipeWire headless bench for Snapcast.qml and AudioPanel Multiroom UI."""
import argparse
import http.server
import json
import os
import select
import shutil
import signal
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class FakeSnapserver:
    def __init__(self):
        self.lock = threading.Lock()
        self.mode = "ok"
        self.delay = 0.0
        self.empty_responses = 0
        self.empty_method = None
        self.empty_hits = 0
        self.requests = []
        self.playing = True
        self.group_muted = False
        self.clients = [
            {"id": "room-b", "name": "Living room", "host": "host-b", "ip": "10.0.0.2", "connected": True, "percent": 55, "muted": False},
            {"id": "room-a", "name": "Office", "host": "host-a", "ip": "127.0.0.1", "connected": True, "percent": 100, "muted": False},
        ]
        self._set_done = threading.Event()
        self._status_started = threading.Event()
        self._hang_release = threading.Event()
        self._group_failed = threading.Event()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                method, rid = req.get("method"), req.get("id")
                send_empty = False
                with parent.lock:
                    parent.requests.append(req)
                    mode, delay = parent.mode, parent.delay
                    if parent.empty_responses > 0 and (parent.empty_method is None or parent.empty_method == method):
                        parent.empty_responses -= 1
                        parent.empty_hits += 1
                        send_empty = True
                if delay > 0:
                    time.sleep(delay)
                if send_empty:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if mode == "fail_all":
                    self.send_response(503)
                    self.end_headers()
                    return
                if mode == "hang_status" and method == "Server.GetStatus":
                    parent._hang_release.wait(timeout=15.0)
                    try:
                        self.send_response(504)
                        self.end_headers()
                    except OSError:
                        pass
                    return
                if mode == "hang_set" and method == "Client.SetVolume":
                    parent._hang_release.wait(timeout=15.0)
                    try:
                        self.send_response(504)
                        self.end_headers()
                    except OSError:
                        pass
                    return
                if mode == "hang_group" and method == "Group.SetMute":
                    parent._hang_release.wait(timeout=15.0)
                    try:
                        self.send_response(504)
                        self.end_headers()
                    except OSError:
                        pass
                    return
                if method == "Server.GetStatus":
                    with parent.lock:
                        snap_clients = [dict(c) for c in parent.clients]
                        snap_playing = parent.playing
                        snap_group_muted = parent.group_muted
                    if mode in ("race_snapback", "race_fail_during_status"):
                        parent._status_started.set()
                        parent._set_done.wait(timeout=3.0)
                        time.sleep(0.08)
                        with parent.lock:
                            if parent.mode == mode:
                                parent.mode = "ok"
                    elif mode == "race_group_fail_client_ok":
                        parent._status_started.set()
                        parent._set_done.wait(timeout=3.0)
                        time.sleep(0.08)
                        with parent.lock:
                            if parent.mode == mode:
                                parent.mode = "ok"
                    payload = {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "server": {
                                "groups": [{
                                    "id": "g1",
                                    "muted": snap_group_muted,
                                    "stream_id": "Spotify",
                                    "clients": [
                                        {
                                            "id": c["id"],
                                            "connected": c["connected"],
                                            "host": {"name": c["host"], "ip": c.get("ip", "")},
                                            "config": {
                                                "name": c["name"],
                                                "volume": {"percent": c["percent"], "muted": c["muted"]},
                                            },
                                        }
                                        for c in snap_clients
                                    ],
                                }],
                                "streams": [{"id": "Spotify", "status": "playing" if snap_playing else "idle"}],
                            }
                        },
                    }
                elif method == "Client.SetVolume":
                    if mode == "fail_set":
                        payload = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "boom"}}
                    elif mode == "empty_set":
                        payload = {}
                    elif mode == "race_fail_during_status":
                        parent._status_started.wait(timeout=2.0)
                        payload = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "denied"}}
                        parent._set_done.set()
                    else:
                        if mode == "race_snapback":
                            parent._status_started.wait(timeout=2.0)
                        elif mode == "race_group_fail_client_ok":
                            parent._status_started.wait(timeout=2.0)
                        p = req.get("params", {})
                        cid, vol = p.get("id"), p.get("volume", {})
                        with parent.lock:
                            for c in parent.clients:
                                if c["id"] == cid:
                                    c["percent"] = int(vol.get("percent", c["percent"]))
                                    c["muted"] = bool(vol.get("muted", c["muted"]))
                                    break
                        payload = {"jsonrpc": "2.0", "id": rid, "result": {"volume": vol}}
                        if mode in ("race_snapback", "race_group_fail_client_ok"):
                            parent._set_done.set()
                elif method == "Group.SetMute":
                    if mode in ("fail_group", "race_group_fail_client_ok"):
                        payload = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "group denied"}}
                        parent._group_failed.set()
                    else:
                        p = req.get("params", {})
                        with parent.lock:
                            if p.get("id") == "g1":
                                parent.group_muted = bool(p.get("mute", False))
                        payload = {"jsonrpc": "2.0", "id": rid, "result": {"mute": bool(p.get("mute", False))}}
                else:
                    payload = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "unknown"}}
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

        class ThreadedHTTP(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.httpd = ThreadedHTTP(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def reset_events(self):
        self._set_done.clear()
        self._status_started.clear()
        self._hang_release.clear()
        self._group_failed.clear()

    def stop(self):
        self._hang_release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


TEST_SHELL = r'''import QtQuick
import QtTest
import Quickshell
import Quickshell.Io
import qs.config
import qs.services
import qs.modules.bar

ShellRoot {
    property int byIdChanges: 0
    property int availableChanges: 0
    Connections {
        target: Snapcast
        function onByIdChanged() { byIdChanges++; }
        function onAvailableChanged() { availableChanges++; }
    }

    PanelWindow {
        id: bar
        anchors { top: true; left: true; right: true }
        implicitHeight: Theme.bar.exclusiveZone
        exclusiveZone: height
        Item { id: button; property bool hovered: false; x: 600; width: 32; height: 32 }
    }

    AudioPanel { id: panel; holdOpen: true }
    TestCase { id: events; parent: panel.frameItem; when: false }

    function findRoom(id) {
        let found = null;
        function walk(it) {
            if (!it || found) return;
            if (it.modelData === id && it.client !== undefined) { found = it; return; }
            const kids = it.children || [];
            for (let i = 0; i < kids.length; i++) walk(kids[i]);
        }
        walk(panel.frameItem);
        return found;
    }

    function findDescendant(rootIt, prefix) {
        let found = null;
        function walk(it) {
            if (!it || found) return;
            if (it.toString().indexOf(prefix) === 0) { found = it; return; }
            const kids = it.children || [];
            for (let i = 0; i < kids.length; i++) walk(kids[i]);
        }
        walk(rootIt);
        return found;
    }

    IpcHandler {
        target: "snap-test"
        function open(): void { panel.toggle(button, Qt.RightButton); }
        function close(): void { panel.close(); }
        function refresh(): void { Snapcast.refresh(); }
        function setVol(id: string, p: int): void { Snapcast.setVolume(id, p); }
        function setMute(id: string, m: bool): void { Snapcast.setMuted(id, m); }
        function selectSink(name: string): void {
            const s = Audio.sinks.find(n => n.name === name);
            if (s) Audio.setDefaultSink(s);
        }
        function moveRoom(id: string, v: real): bool {
            const r = findRoom(id);
            const sl = r ? findDescendant(r, "VolumeSlider") : null;
            if (!sl) return false;
            sl.moved(v);
            return true;
        }
        function stepRoom(id: string, points: int): bool {
            const r = findRoom(id);
            const sl = r ? findDescendant(r, "VolumeSlider") : null;
            if (!sl) return false;
            sl.step(points);
            return true;
        }
        function toggleRoom(id: string, checked: bool): bool {
            const r = findRoom(id);
            const sw = r ? findDescendant(r, "PanelSwitch") : null;
            if (!sw) return false;
            sw.toggled(checked);
            return true;
        }
        function roomUi(id: string): string {
            const r = findRoom(id);
            if (!r) return "null";
            const sl = findDescendant(r, "VolumeSlider");
            const sw = findDescendant(r, "PanelSwitch");
            const lbl = findDescendant(r, "PercentLabel");
            return JSON.stringify({
                local: r.local,
                online: r.online,
                muted: r.muted,
                volume: r.volume,
                sliderValue: sl ? sl.value : -1,
                switchChecked: sw ? sw.checked : false,
                percentText: lbl ? lbl.text : ""
            });
        }
        function burst(id: string): void {
            for (let p = 10; p <= 85; p += 5)
                Snapcast.setVolume(id, p);
        }
        function focusRoomSlider(id: string): bool {
            const r = findRoom(id);
            const sl = r ? findDescendant(r, "VolumeSlider") : null;
            if (!sl || !sl.visible) return false;
            sl.forceActiveFocus();
            return sl.activeFocus;
        }
        function focusStreamSlider(mediaName: string): bool {
            let found = null;
            function walk(it) {
                if (!it || found) return;
                if (it.modelData && it.modelData.properties && it.modelData.properties["media.name"] === mediaName) {
                    found = it;
                    return;
                }
                const kids = it.children || [];
                for (let i = 0; i < kids.length; i++) walk(kids[i]);
            }
            walk(panel.frameItem);
            const sl = found ? findDescendant(found, "VolumeSlider") : null;
            if (!sl || !sl.visible) return false;
            sl.forceActiveFocus();
            return sl.activeFocus;
        }
        function pressEscape(): void { events.keyClick(Qt.Key_Escape); }
        function shot(path: string): void { panel.frameItem.grabToImage(r => r.saveToFile(path)); }
        function state(): string {
            return JSON.stringify({
                visible: panel.visible,
                height: panel.frameItem.height,
                available: Snapcast.available,
                playing: Snapcast.playing,
                snapcastUrl: Snapcast.url,
                multiroomActive: panel.multiroomActive,
                multiroomVisible: panel.multiroomVisible,
                localClientId: Snapcast.localClientId,
                localSnapSink: panel.localSnapSink ? panel.localSnapSink.name : "",
                appStreams: panel.appStreams.map(n => n.properties["application.name"] || n.name),
                defaultSink: Audio.sink ? Audio.sink.name : "",
                sinkVol: panel.localSnapSink?.audio ? panel.localSnapSink.audio.volume : -1,
                sinkMuted: panel.localSnapSink?.audio ? panel.localSnapSink.audio.muted : false,
                ids: Array.from(Snapcast.clientIds),
                byId: Snapcast.byId,
                byIdChanges: byIdChanges,
                availableChanges: availableChanges,
                focusedIsFrame: panel.frameItem.focusedItem === panel.frameItem,
                focusedInfo: panel.frameItem.focusedItem ? `${panel.frameItem.focusedItem} (vis=${panel.frameItem.focusedItem.visible})` : "null"
            });
        }
    }
}
'''


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=10, **kwargs).strip()


def wait_for(pred, timeout=15):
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
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path, default=None, help="Directory to save panel screenshots")
    args = ap.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)

    srv = FakeSnapserver()
    remote_srv = FakeSnapserver()
    remote_srv.clients = [
        {"id": "remote-room", "name": "Den", "host": "host-r", "ip": "127.0.0.1", "connected": True, "percent": 64, "muted": False},
    ]
    work = Path(tempfile.mkdtemp(prefix="qs-snap-bench-"))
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
        (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }\n")

        runtime = work / "r"
        runtime.mkdir(mode=0o700)
        wp_dir = work / "config/wireplumber/wireplumber.conf.d"
        wp_dir.mkdir(parents=True, exist_ok=True)
        (wp_dir / "90-test.conf").write_text(
            "wireplumber.profiles = { main = {\n"
            "  monitor.alsa = disabled\n  monitor.bluez = disabled\n"
            "  monitor.bluez-midi = disabled\n  monitor.v4l2 = disabled\n"
            "  monitor.libcamera = disabled\n} }\n"
        )
        bindir = work / "bin"
        bindir.mkdir()
        for name in ("nordvpn", "systemctl", "brightnessctl", "notify-send"):
            t = bindir / name
            t.write_text("#!/bin/sh\nexit 1\n")
            t.chmod(0o755)

        bus_path = runtime / "bus"
        env = dict(
            os.environ,
            XDG_RUNTIME_DIR=str(runtime),
            PIPEWIRE_RUNTIME_DIR=str(runtime),
            XDG_CONFIG_HOME=str(work / "config"),
            DBUS_SESSION_BUS_ADDRESS=f"unix:path={bus_path}",
            WLR_BACKENDS="headless",
            WLR_RENDERER="pixman",
            WLR_LIBINPUT_NO_DEVICES="1",
            QS_TEST="1",
            QS_SNAPCAST_URL=f"http://127.0.0.1:{srv.port}/jsonrpc",
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            PATH=str(bindir) + ":" + os.environ["PATH"],
        )
        for k in ("PIPEWIRE_REMOTE", "PULSE_SERVER", "PULSE_PROP", "SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "QS_IDLE_SOCKET", "QS_LOCK_STATE"):
            env.pop(k, None)

        spawn(["dbus-daemon", "--session", "--nofork", f"--address=unix:path={bus_path}"], "dbus", env)
        wait_for(lambda: bus_path.exists())

        pw_env = dict(env, HOME=str(work))
        spawn(["pipewire"], "pipewire", pw_env)
        wait_for(lambda: (runtime / "pipewire-0").exists())
        spawn(["pipewire-pulse"], "pipewire-pulse", pw_env)
        wait_for(lambda: (runtime / "pulse/native").exists())
        spawn(["wireplumber"], "wireplumber", pw_env)
        wait_for(lambda: run("pw-metadata", "-l", env=pw_env) is not None)

        def pw_node(name):
            for n in json.loads(run("pw-dump", env=pw_env)):
                if n.get("info", {}).get("props", {}).get("node.name") == name:
                    return n
            return None

        run("pw-cli", "create-node", "adapter",
            '{ factory.name=support.null-audio-sink node.name=dac node.description="USB Audio DAC" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }',
            env=pw_env)
        run("pw-cli", "create-node", "adapter",
            '{ factory.name=support.null-audio-sink node.name=SnapcastMultiroom node.description="Multiroom" application.name="Snapcast" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }',
            env=pw_env)
        run("pw-cli", "create-node", "adapter",
            f'{{ factory.name=support.null-audio-sink node.name=MultiroomRemote node.description="Remote Multiroom" application.name="Snapcast" snapcast.url="http://127.0.0.1:{remote_srv.port}/jsonrpc" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }}',
            env=pw_env)
        run("pw-cli", "create-node", "adapter",
            '{ factory.name=support.null-audio-sink node.name=MultiroomBadUrl node.description="Bad Url Multiroom" application.name="Snapcast" snapcast.url="file:///etc/passwd" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }',
            env=pw_env)
        dac_node = wait_for(lambda: pw_node("dac"))
        wait_for(lambda: pw_node("SnapcastMultiroom"))
        wait_for(lambda: pw_node("MultiroomRemote"))
        wait_for(lambda: pw_node("MultiroomBadUrl"))
        run("wpctl", "set-default", str(dac_node["id"]), env=pw_env)
        run("wpctl", "set-volume", str(dac_node["id"]), "20%", env=pw_env)
        snap_pw = spawn([
            "pw-cat", "--playback", "--raw", "--rate", "48000", "--channels", "2", "--format", "s16",
            "-P", "{ node.name=Snapcast application.id=snapcast application.name=Snapclient target.object=dac }",
            "/dev/zero",
        ], "snapclient-pw", pw_env)
        wait_for(lambda: pw_node("Snapcast"))
        app_pw = spawn([
            "pw-cat", "--playback", "--raw", "--rate", "48000", "--channels", "2", "--format", "s16",
            "-P", "{ node.name=MusicApp application.name=MusicApp target.object=SnapcastMultiroom }",
            "/dev/zero",
        ], "music-app-pw", pw_env)
        wait_for(lambda: pw_node("MusicApp"))

        cfg = work / "sway.conf"
        cfg.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode 1920x1080 scale 1\n")
        sway = spawn(["sway", "-c", str(cfg)], "sway", env)
        sock = runtime / f"sway-ipc.{os.getuid()}.{sway.pid}.sock"
        wait_for(lambda: sock.exists())
        env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
        run("swaymsg", "exec", f"echo $WAYLAND_DISPLAY > {work}/wayland", env=env)
        wait_for(lambda: (work / "wayland").exists())
        env.update(WAYLAND_DISPLAY=(work / "wayland").read_text().strip(), QT_QPA_PLATFORM="wayland")

        shell = spawn(["qs", "-p", str(root)], "qs", env)
        pid = str(shell.pid)
        wait_for(lambda: "target snap-test" in run("qs", "ipc", "--pid", pid, "show", env=env))

        def ipc(fn, *a):
            return run("qs", "ipc", "--pid", pid, "call", "snap-test", fn, *map(str, a), env=env)

        def state():
            return json.loads(ipc("state"))

        def room_ui(cid):
            return json.loads(ipc("roomUi", cid))

        def grab(name):
            if not args.shots:
                return
            out = args.shots / f"snapcast-{name}.png"
            if out.exists():
                out.unlink()
            ipc("shot", str(out))
            wait_for(lambda: out.exists() and out.stat().st_size > 100)

        def check(name, cond, detail=""):
            if cond:
                print(f"PASS {name}")
            else:
                print(f"FAIL {name}: {detail}")
                failures.append(f"{name}: {detail}")

        # Check 1a: When a regular sink (dac) is selected, Multiroom section stays hidden and makes zero Snapcast requests.
        ipc("open")
        wait_for(lambda: state()["visible"] and state()["defaultSink"] == "dac", timeout=5)
        time.sleep(0.25)
        s_dac = state()
        with srv.lock:
            reqs_when_dac = len(srv.requests)
        check(
            "1a-hidden-when-not-multiroom",
            s_dac["visible"] and not s_dac["multiroomActive"] and not s_dac["multiroomVisible"] and reqs_when_dac == 0,
            f"state={s_dac}, reqs={reqs_when_dac}",
        )
        grab("default-dac")

        # Select Multiroom sink while snapserver is down -> still hidden cleanly.
        with srv.lock:
            srv.mode = "fail_all"
        ipc("selectSink", "SnapcastMultiroom")
        wait_for(lambda: state()["multiroomActive"], timeout=5)
        time.sleep(0.25)
        s = state()
        check(
            "1b-unavailable",
            s["visible"] and s["multiroomActive"] and not s["available"] and not s["multiroomVisible"] and s["ids"] == [] and s["localClientId"] == "",
            s,
        )
        h_hidden = s["height"]
        grab("unavailable")

        with srv.lock:
            srv.mode = "ok"
        ipc("refresh")
        s = wait_for(lambda: (lambda st: st if st["available"] and st["multiroomVisible"] and len(st["ids"]) == 2 and st["localSnapSink"] == "dac" else None)(state()))
        ui_local = room_ui("room-a")
        ui_remote = room_ui("room-b")
        check(
            "2-online-sorted-and-local-bound",
            s["ids"] == ["room-b", "room-a"] and s["playing"] and s["height"] > h_hidden
            and s["localClientId"] == "room-a" and s["localSnapSink"] == "dac"
            and "MusicApp" in s["appStreams"] and "Snapclient" not in s["appStreams"] and "Snapcast" not in s["appStreams"]
            and ui_local["local"] and abs(ui_local["sliderValue"] - 0.20) < 0.02 and ui_local["percentText"] == "20 %"
            and not ui_remote["local"] and abs(ui_remote["sliderValue"] - 0.55) < 0.02 and ui_remote["percentText"] == "55 %",
            f"state={s}, local={ui_local}, remote={ui_remote}",
        )
        h_playing = s["height"]
        time.sleep(0.12)
        grab("playing")

        c0 = state()["byIdChanges"]
        ipc("refresh")
        time.sleep(0.25)
        check("3-no-idle-byId-churn", state()["byIdChanges"] == c0, f"{c0} -> {state()['byIdChanges']}")

        ipc("setMute", "room-b", "true")
        time.sleep(0.2)
        s = state()
        check("4-mute-no-jump", s["byId"]["room-b"]["muted"] and s["height"] == h_playing, s)
        grab("muted")
        ipc("setMute", "room-b", "false")
        time.sleep(0.2)

        with srv.lock:
            srv.delay = 0.05
            before_reqs = len(srv.requests)
        ipc("burst", "room-a")
        wait_for(lambda: any(c["id"] == "room-a" and c["percent"] == 85 for c in srv.clients), timeout=5)
        with srv.lock:
            set_reqs = [r for r in srv.requests[before_reqs:] if r.get("method") == "Client.SetVolume"]
            srv.delay = 0.0
        check("5-burst-coalesced", len(set_reqs) <= 4 and state()["byId"]["room-a"]["percent"] == 85, f"reqs={len(set_reqs)}")

        srv.reset_events()
        with srv.lock:
            srv.mode = "race_snapback"
        ipc("setVol", "room-a", "60")
        ipc("refresh")
        time.sleep(0.35)
        check("6-no-snapback-race", state()["byId"]["room-a"]["percent"] == 60, state()["byId"]["room-a"])

        srv.reset_events()
        with srv.lock:
            srv.mode = "race_fail_during_status"
        ipc("refresh")
        assert srv._status_started.wait(timeout=2.0)
        ipc("setVol", "room-a", "15")
        time.sleep(0.35)
        check("7-reconcile-during-inflight-status", state()["byId"]["room-a"]["percent"] == 60, state()["byId"]["room-a"])

        with srv.lock:
            srv.mode = "empty_set"
        ipc("setVol", "room-a", "25")
        time.sleep(0.25)
        with srv.lock:
            srv.mode = "ok"
        time.sleep(0.25)
        check("8-reject-empty-jsonrpc", state()["byId"]["room-a"]["percent"] == 60, state()["byId"]["room-a"])

        with srv.lock:
            srv.clients.append({"id": "toString", "name": "Studio", "host": "h", "ip": "10.0.0.3", "connected": True, "percent": 40, "muted": False})
            srv.clients.append({"id": "__proto__", "name": "Garage", "host": "h2", "ip": "10.0.0.4", "connected": True, "percent": 30, "muted": False})
        ipc("refresh")
        time.sleep(0.2)
        s = state()
        c_before = s["byIdChanges"]
        ipc("refresh")
        time.sleep(0.2)
        s2 = state()
        ipc("setVol", "__proto__", "45")
        time.sleep(0.2)
        s3 = state()
        check(
            "9-prototype-id-safe",
            "toString" in s["ids"] and "__proto__" in s["ids"]
            and s2["byIdChanges"] == c_before
            and any(c["id"] == "__proto__" and c["percent"] == 45 for c in srv.clients)
            and s3["byId"]["__proto__"]["percent"] == 45,
            s3["byId"].get("__proto__"),
        )
        with srv.lock:
            srv.clients.pop()
            srv.clients.pop()
        ipc("refresh")
        wait_for(lambda: len(state()["ids"]) == 2, timeout=3)

        # Check 10: focus room-a ("Office") slider -> take room-a offline -> focus must return to frameItem and Escape closes!
        focused_ok = ipc("focusRoomSlider", "room-a") == "true"
        with srv.lock:
            srv.clients[1]["connected"] = False
            srv.playing = False
        ipc("refresh")
        wait_for(lambda: not state()["byId"]["room-a"]["connected"], timeout=3)
        time.sleep(0.15)
        grab("offline")
        s_before_esc = state()
        ipc("pressEscape")
        time.sleep(0.15)
        s_esc = state()
        check(
            "10-escape-after-offline-focus-loss",
            focused_ok and s_before_esc["localClientId"] == "" and s_before_esc["focusedIsFrame"] and not s_esc["visible"],
            f"focused_ok={focused_ok}, localId={s_before_esc['localClientId']}, focusedIsFrame={s_before_esc['focusedIsFrame']}, focused={s_before_esc['focusedInfo']}, visible={s_esc['visible']}",
        )
        if not s_esc["visible"]:
            ipc("open")
            wait_for(lambda: state()["visible"], timeout=3)

        srv.reset_events()
        with srv.lock:
            srv.mode = "hang_status"
        ipc("refresh")
        wait_for(lambda: not state()["available"], timeout=5.5)
        srv._hang_release.set()
        with srv.lock:
            srv.mode = "ok"
            srv.clients[1]["connected"] = True
            srv.playing = True
        ipc("refresh")
        wait_for(lambda: state()["available"] and state()["byId"]["room-a"]["connected"], timeout=5)
        check("11-timeout-and-recovery", state()["localClientId"] == "room-a")

        # Check 12: Server.GetStatus empty HTTP 200 retried once transparently, card never drops, new data applied
        s0 = state()
        with srv.lock:
            srv.clients[0]["percent"] = 77
            reqs0 = len(srv.requests)
            hits0 = srv.empty_hits
            srv.empty_method = "Server.GetStatus"
            srv.empty_responses = 1
        ipc("refresh")
        s1 = wait_for(lambda: (lambda st: st if st["byId"].get("room-b", {}).get("percent") == 77 else None)(state()), timeout=3)
        with srv.lock:
            status_reqs = [r for r in srv.requests[reqs0:] if r.get("method") == "Server.GetStatus"]
            hits1 = srv.empty_hits
        check(
            "12-getstatus-retry-empty-http-200",
            s1["available"] and s1["availableChanges"] == s0["availableChanges"]
            and hits1 == hits0 + 1 and len(status_reqs) >= 2,
            f"availChg={s0['availableChanges']}->{s1['availableChanges']}, hits={hits0}->{hits1}, reqs={len(status_reqs)}",
        )

        # Check 13: Client.SetVolume empty HTTP 200 retried once transparently, applied on server without rollback
        with srv.lock:
            reqs0 = len(srv.requests)
            hits0 = srv.empty_hits
            srv.empty_method = "Client.SetVolume"
            srv.empty_responses = 1
        ipc("setVol", "room-b", "42")
        wait_for(lambda: any(c["id"] == "room-b" and c["percent"] == 42 for c in srv.clients), timeout=3)
        time.sleep(0.15)
        with srv.lock:
            set_reqs = [r for r in srv.requests[reqs0:] if r.get("method") == "Client.SetVolume"]
            hits1 = srv.empty_hits
        check(
            "13-setvolume-retry-empty-http-200",
            state()["byId"]["room-b"]["percent"] == 42 and hits1 == hits0 + 1 and len(set_reqs) == 2,
            f"vol={state()['byId']['room-b']['percent']}, hits={hits0}->{hits1}, reqs={len(set_reqs)}",
        )

        # Check 14: Two consecutive empty HTTP 200s cap retry at 1 (no infinite loop), clear cleanly, then recover
        with srv.lock:
            srv.empty_method = "Server.GetStatus"
            srv.empty_responses = 2
            hits0 = srv.empty_hits
        ipc("refresh")
        wait_for(lambda: not state()["available"], timeout=3)
        with srv.lock:
            hits1 = srv.empty_hits
            srv.empty_method = None
        ipc("refresh")
        wait_for(lambda: state()["available"] and len(state()["ids"]) == 2, timeout=3)
        check("14-empty-http-200-cap-and-recover", hits1 == hits0 + 2, f"hits={hits0}->{hits1}")

        # Check 15: Local room UI <-> PipeWire hardware sink bidirectional lockstep + attenuation fold + group mute + timer stop
        # Currently room-a is at 60% in Snapserver and dac is at 20% in PipeWire -> effective volume is 12% (no hidden attenuation!).
        ui_attenuated = room_ui("room-a")
        attenuated_shown = abs(ui_attenuated["sliderValue"] - 0.12) < 0.02 and ui_attenuated["percentText"] == "12 %"
        # Moving Office slider to 42% must set dac=0.42 AND reset Snapserver room-a to 100% (no double attenuation).
        ipc("moveRoom", "room-a", "0.42")
        wait_for(lambda: abs(state()["sinkVol"] - 0.42) < 0.02 and any(c["id"] == "room-a" and c["percent"] == 100 for c in srv.clients), timeout=3)
        # Moving dac externally via wpctl must reflect in Office UI with zero extra SetVolume RPC.
        with srv.lock:
            reqs0 = len(srv.requests)
        run("wpctl", "set-volume", str(dac_node["id"]), "33%", env=pw_env)
        wait_for(lambda: abs(room_ui("room-a")["sliderValue"] - 0.33) < 0.02, timeout=3)
        with srv.lock:
            extra_sets = [r for r in srv.requests[reqs0:] if r.get("method") == "Client.SetVolume"]
        # Overamplification (>100%) displays exact % and stepping down decrements smoothly without snapping to 100%.
        run("wpctl", "set-volume", str(dac_node["id"]), "120%", env=pw_env)
        wait_for(lambda: room_ui("room-a")["percentText"] == "120 %", timeout=3)
        ipc("stepRoom", "room-a", "-5")
        wait_for(lambda: room_ui("room-a")["percentText"] == "115 %", timeout=3)
        run("wpctl", "set-volume", str(dac_node["id"]), "50%", env=pw_env)
        wait_for(lambda: room_ui("room-a")["percentText"] == "50 %", timeout=3)
        # Remote room UI controls still go through Snapcast JSON-RPC without touching dac.
        ipc("moveRoom", "room-b", "0.61")
        wait_for(lambda: any(c["id"] == "room-b" and c["percent"] == 61 for c in srv.clients), timeout=3)
        ipc("toggleRoom", "room-b", "false")
        wait_for(lambda: any(c["id"] == "room-b" and c["muted"] for c in srv.clients), timeout=3)
        ipc("toggleRoom", "room-b", "true")
        wait_for(lambda: any(c["id"] == "room-b" and not c["muted"] for c in srv.clients), timeout=3)
        # Muting Office locally must mute dac in PipeWire WITHOUT muting Snapserver (so unmuting dac restores sound).
        ipc("toggleRoom", "room-a", "false")
        wait_for(lambda: state()["sinkMuted"] and room_ui("room-a")["muted"], timeout=3)
        snap_not_muted = not next(c for c in srv.clients if c["id"] == "room-a")["muted"]
        run("wpctl", "set-mute", str(dac_node["id"]), "0", env=pw_env)
        wait_for(lambda: not state()["sinkMuted"] and not room_ui("room-a")["muted"], timeout=3)
        # Failed setClientVolume during local fold must restore DAC volume (no irreversible multiplicative decay!)
        run("wpctl", "set-volume", str(dac_node["id"]), "50%", env=pw_env)
        wait_for(lambda: room_ui("room-a")["percentText"] == "50 %", timeout=3)
        with srv.lock:
            srv.clients[1]["muted"] = True
            srv.clients[1]["percent"] = 40
            srv.mode = "fail_set"
        ipc("refresh")
        wait_for(lambda: room_ui("room-a")["muted"] and room_ui("room-a")["percentText"] == "20 %", timeout=3)
        ipc("toggleRoom", "room-a", "true")
        wait_for(lambda: room_ui("room-a")["muted"] and abs(state()["sinkVol"] - 0.50) < 0.02, timeout=3)
        fold_rollback_ok = abs(state()["sinkVol"] - 0.50) < 0.02
        with srv.lock:
            srv.mode = "ok"
        # Now with server OK: toggling ON folds 40% into dac (20%) with ZERO jump and sends ONE atomic Client.SetVolume RPC!
        with srv.lock:
            reqs_unmute0 = len(srv.requests)
        ipc("toggleRoom", "room-a", "true")
        wait_for(
            lambda: not room_ui("room-a")["muted"]
            and abs(state()["sinkVol"] - 0.20) < 0.02
            and any(c["id"] == "room-a" and not c["muted"] and c["percent"] == 100 for c in srv.clients),
            timeout=3,
        )
        time.sleep(0.15)
        with srv.lock:
            unmute_sets = [r for r in srv.requests[reqs_unmute0:] if r.get("method") == "Client.SetVolume"]
        # snapPercent === 0 on local unmute must fold to 0% (no jump to full DAC volume!).
        run("wpctl", "set-volume", str(dac_node["id"]), "80%", env=pw_env)
        wait_for(lambda: room_ui("room-a")["percentText"] == "80 %", timeout=3)
        with srv.lock:
            srv.clients[1]["muted"] = True
            srv.clients[1]["percent"] = 0
        ipc("refresh")
        wait_for(lambda: room_ui("room-a")["muted"] and room_ui("room-a")["percentText"] == "0 %", timeout=3)
        ipc("toggleRoom", "room-a", "true")
        wait_for(
            lambda: not room_ui("room-a")["muted"]
            and abs(state()["sinkVol"]) < 0.02
            and any(c["id"] == "room-a" and not c["muted"] and c["percent"] == 100 for c in srv.clients),
            timeout=3,
        )
        zero_fold_ok = abs(state()["sinkVol"]) < 0.02 and room_ui("room-a")["percentText"] == "0 %"
        # Moving local VolumeSlider while client.muted === true and snapPercent < 100 keeps muted === true and resets percent=100.
        with srv.lock:
            srv.clients[1]["muted"] = True
            srv.clients[1]["percent"] = 50
        ipc("refresh")
        wait_for(lambda: room_ui("room-a")["muted"], timeout=3)
        ipc("moveRoom", "room-a", "0.33")
        wait_for(
            lambda: abs(state()["sinkVol"] - 0.33) < 0.02
            and any(c["id"] == "room-a" and c["muted"] and c["percent"] == 100 for c in srv.clients),
            timeout=3,
        )
        muted_slide_ok = room_ui("room-a")["muted"] and abs(state()["sinkVol"] - 0.33) < 0.02
        ipc("toggleRoom", "room-a", "true")
        wait_for(lambda: not room_ui("room-a")["muted"], timeout=3)
        # Shared group mute externally with an online AND an offline peer:
        # (a) if muting a peer fails, Group.SetMute(false) is NEVER sent (group stays muted!);
        # (b) when all peers succeed (including offline room-c!), Group.SetMute(false) runs AFTER all Client.SetVolume RPCs!
        with srv.lock:
            srv.group_muted = True
            srv.clients.append({"id": "room-c", "name": "Bedroom", "host": "host-c", "ip": "10.0.0.5", "connected": False, "percent": 50, "muted": False})
        ipc("refresh")
        wait_for(lambda: room_ui("room-a")["muted"] and room_ui("room-b")["muted"] and "room-c" in state()["ids"], timeout=3)
        with srv.lock:
            srv.mode = "fail_set"
            reqs_grp_fail0 = len(srv.requests)
        ipc("toggleRoom", "room-a", "true")
        time.sleep(0.25)
        with srv.lock:
            grp_sent_on_fail = any(r.get("method") == "Group.SetMute" for r in srv.requests[reqs_grp_fail0:])
            srv.mode = "ok"
            reqs_grp_ok0 = len(srv.requests)
        shared_group_fail_safe = (not grp_sent_on_fail) and srv.group_muted
        ipc("toggleRoom", "room-a", "true")
        wait_for(
            lambda: not srv.group_muted and not room_ui("room-a")["muted"]
            and room_ui("room-b")["muted"]
            and any(c["id"] == "room-b" and c["muted"] for c in srv.clients)
            and any(c["id"] == "room-c" and c["muted"] for c in srv.clients),
            timeout=3,
        )
        with srv.lock:
            grp_seq = [r.get("method") for r in srv.requests[reqs_grp_ok0:] if r.get("method") in ("Client.SetVolume", "Group.SetMute")]
            srv.clients = [c for c in srv.clients if c["id"] != "room-c"]
        shared_group_ok = (
            shared_group_fail_safe
            and not room_ui("room-a")["muted"] and room_ui("room-b")["muted"]
            and grp_seq[-1:] == ["Group.SetMute"] and grp_seq.count("Client.SetVolume") >= 2
        )
        ipc("refresh")
        wait_for(lambda: "room-c" not in state()["ids"], timeout=3)
        ipc("toggleRoom", "room-b", "true")
        wait_for(lambda: not room_ui("room-b")["muted"], timeout=3)
        # Switching default output back to dac must hide Multiroom, restore focus, keep dac at 33%, and stop polling.
        focused_before_leave = ipc("focusRoomSlider", "room-a") == "true"
        ipc("selectSink", "dac")
        wait_for(lambda: state()["defaultSink"] == "dac" and not state()["multiroomVisible"], timeout=3)
        time.sleep(0.15)
        s_back = state()
        with srv.lock:
            status_before = sum(1 for r in srv.requests if r.get("method") == "Server.GetStatus")
        time.sleep(2.3)
        with srv.lock:
            status_after = sum(1 for r in srv.requests if r.get("method") == "Server.GetStatus")
        check(
            "15-local-room-sink-lockstep",
            attenuated_shown and fold_rollback_ok and len(unmute_sets) == 1
            and zero_fold_ok and muted_slide_ok and shared_group_ok
            and not extra_sets and snap_not_muted and focused_before_leave
            and not s_back["multiroomActive"] and not s_back["multiroomVisible"]
            and s_back["focusedIsFrame"] and abs(s_back["sinkVol"] - 0.33) < 0.02
            and status_after == status_before,
            f"attenuated={attenuated_shown}, fold_rb={fold_rollback_ok}, unmute_sets={len(unmute_sets)}, zero={zero_fold_ok}, mslide={muted_slide_ok}, sgrp={shared_group_ok}, extra_sets={len(extra_sets)}, snap_not_muted={snap_not_muted}, focused={focused_before_leave}, polls={status_before}->{status_after}, s={s_back}",
        )

        # Check 16: Loopback detection clears on non-loopback and matches ::1, ::ffff:127.0.0.1, and 127.0.1.1
        ipc("selectSink", "SnapcastMultiroom")
        wait_for(lambda: state()["multiroomVisible"], timeout=3)
        for ip in ("::1", "::ffff:127.0.0.1", "127.0.1.1"):
            with srv.lock:
                srv.clients[1]["ip"] = "10.0.0.99"
            ipc("refresh")
            wait_for(lambda: state()["localClientId"] == "", timeout=3)
            with srv.lock:
                srv.clients[1]["ip"] = ip
            ipc("refresh")
            wait_for(lambda: state()["localClientId"] == "room-a", timeout=3)
        check("16-loopback-variants-and-clear", state()["localClientId"] == "room-a", state()["localClientId"])

        # Check 17: Remote Multiroom sink with snapcast.url (tested while snap_pw is STILL alive!):
        # (a) switches cleanly even while a hanging status request is in flight on local srv,
        # (b) does NOT falsely flag remote loopback client as localClientId / room.local,
        # (c) fails closed on non-HTTP snapcast.url (no silent fallback to local server),
        # (d) restores local rooms and localClientId when switching back to SnapcastMultiroom.
        srv.reset_events()
        with srv.lock:
            srv.mode = "hang_status"
        ipc("refresh")
        time.sleep(0.15)
        ipc("selectSink", "MultiroomRemote")
        wait_for(lambda: state()["ids"] == ["remote-room"], timeout=3)
        srv._hang_release.set()
        s_rem = state()
        ui_rem = room_ui("remote-room")
        ipc("moveRoom", "remote-room", "0.73")
        wait_for(lambda: any(c["id"] == "remote-room" and c["percent"] == 73 for c in remote_srv.clients), timeout=3)
        ipc("selectSink", "MultiroomBadUrl")
        wait_for(lambda: state()["defaultSink"] == "MultiroomBadUrl" and state()["snapcastUrl"] == "" and not state()["multiroomVisible"], timeout=3)
        s_bad = state()
        with srv.lock:
            srv.mode = "ok"
        ipc("selectSink", "SnapcastMultiroom")
        wait_for(lambda: state()["defaultSink"] == "SnapcastMultiroom" and state()["localClientId"] == "room-a" and state()["multiroomVisible"], timeout=3)
        s_back_local = state()
        check(
            "17-remote-snapcast-url",
            s_rem["snapcastUrl"] == f"http://127.0.0.1:{remote_srv.port}/jsonrpc"
            and s_rem["localClientId"] == "" and not ui_rem["local"] and ui_rem["percentText"] == "64 %"
            and s_bad["snapcastUrl"] == "" and not s_bad["multiroomVisible"]
            and s_back_local["localClientId"] == "room-a" and room_ui("room-a")["local"],
            f"rem={s_rem}, ui={ui_rem}, bad={s_bad}, back={s_back_local}",
        )

        # Check 18: Dropping and reconnecting Snapclient PipeWire stream degrades cleanly and rebinds automatically
        os.killpg(os.getpgid(snap_pw.pid), signal.SIGTERM)
        snap_pw.wait(timeout=5)
        wait_for(lambda: state()["localSnapSink"] == "" and not room_ui("room-a")["local"], timeout=3)
        ipc("moveRoom", "room-a", "0.52")
        wait_for(lambda: any(c["id"] == "room-a" and c["percent"] == 52 for c in srv.clients), timeout=3)
        disconnected_ok = not room_ui("room-a")["local"] and state()["byId"]["room-a"]["percent"] == 52
        # Reconnect stream using only node.name=Snapcast to also verify the aligned predicate!
        snap_pw2 = spawn([
            "pw-cat", "--playback", "--raw", "--rate", "48000", "--channels", "2", "--format", "s16",
            "-P", "{ node.name=Snapcast target.object=dac }",
            "/dev/zero",
        ], "snapclient-pw-rebind", pw_env)
        wait_for(lambda: state()["localSnapSink"] == "dac" and room_ui("room-a")["local"], timeout=4)
        rebound_ok = "Snapcast" not in state()["appStreams"] and room_ui("room-a")["local"]
        check("18-local-sink-disconnect-and-rebind", disconnected_ok and rebound_ok, f"disc={disconnected_ok}, rebound={rebound_ok}")

        # Check 19: Real watchdog timeout (handler blocked on Event) on Client.SetVolume & Group.SetMute + concurrent rollback race + URL switch cancel
        srv.reset_events()
        with srv.lock:
            srv.mode = "hang_set"
        ipc("setVol", "room-b", "91")
        time.sleep(0.15)
        optimistic_ok = state()["byId"]["room-b"]["percent"] == 91
        wait_for(lambda: state()["byId"]["room-b"]["percent"] == 61, timeout=5.5)
        srv._hang_release.set()
        with srv.lock:
            srv.mode = "ok"
        set_wd_ok = optimistic_ok and state()["byId"]["room-b"]["percent"] == 61

        # Group.SetMute watchdog timeout reconciles groupMuted back to true before handler is ever released!
        srv.reset_events()
        with srv.lock:
            srv.group_muted = True
        ipc("refresh")
        wait_for(lambda: state()["byId"]["room-a"]["groupMuted"], timeout=3)
        with srv.lock:
            srv.mode = "hang_group"
        ipc("toggleRoom", "room-a", "true")
        time.sleep(0.15)
        grp_opt_ok = not state()["byId"]["room-a"]["groupMuted"]
        wait_for(lambda: state()["byId"]["room-a"]["groupMuted"], timeout=5.5)
        srv._hang_release.set()
        with srv.lock:
            srv.mode = "ok"
        grp_wd_ok = grp_opt_ok and state()["byId"]["room-a"]["groupMuted"]

        # Concurrent Group.SetMute failure + Client.SetVolume success must NOT drop the rollback refresh!
        srv.reset_events()
        with srv.lock:
            srv.group_muted = True
            srv.clients[0]["muted"] = True
            srv.clients[0]["percent"] = 61
            srv.mode = "ok"
        ipc("refresh")
        wait_for(lambda: state()["byId"]["room-a"]["groupMuted"] and state()["byId"]["room-b"]["muted"], timeout=3)
        with srv.lock:
            srv.mode = "race_group_fail_client_ok"
        t0 = time.monotonic()
        ipc("toggleRoom", "room-a", "true")
        ipc("setVol", "room-b", "45")
        wait_for(lambda: state()["byId"]["room-a"]["groupMuted"] and state()["byId"]["room-b"]["percent"] == 45, timeout=1.5)
        race_reconcile_ok = (time.monotonic() - t0) < 1.5
        with srv.lock:
            srv.group_muted = False
            srv.clients[0]["muted"] = False
            srv.clients[0]["percent"] = 61
            srv.mode = "ok"
        ipc("refresh")
        wait_for(lambda: not state()["byId"]["room-a"]["groupMuted"] and not state()["byId"]["room-b"]["muted"], timeout=3)

        # Double-clicking unmute on a shared muted group while peer Client.SetVolume is hung must NOT send Group.SetMute!
        srv.reset_events()
        with srv.lock:
            srv.group_muted = True
            srv.clients[0]["muted"] = False
            srv.mode = "ok"
        ipc("refresh")
        wait_for(lambda: state()["byId"]["room-a"]["groupMuted"] and not state()["byId"]["room-b"]["muted"], timeout=3)
        with srv.lock:
            srv.mode = "hang_set"
            reqs_dbl0 = len(srv.requests)
        ipc("toggleRoom", "room-a", "true")
        time.sleep(0.1)
        ipc("toggleRoom", "room-a", "true")
        time.sleep(0.25)
        with srv.lock:
            grp_during_hang = any(r.get("method") == "Group.SetMute" for r in srv.requests[reqs_dbl0:])
        wait_for(lambda: not state()["byId"]["room-b"]["muted"], timeout=5.5)
        with srv.lock:
            grp_after_timeout = any(r.get("method") == "Group.SetMute" for r in srv.requests[reqs_dbl0:])
            srv.group_muted = False
            srv.mode = "ok"
        srv._hang_release.set()
        ipc("refresh")
        wait_for(lambda: not state()["byId"]["room-a"]["groupMuted"], timeout=3)
        dbl_click_safe = (not grp_during_hang) and (not grp_after_timeout)

        # Switching serverUrl while local fold setClientVolume is hung must invoke onDone(false) and restore DAC prevVol!
        run("wpctl", "set-volume", str(dac_node["id"]), "50%", env=pw_env)
        wait_for(lambda: abs(state()["sinkVol"] - 0.50) < 0.02, timeout=3)
        srv.reset_events()
        with srv.lock:
            srv.clients[1]["muted"] = True
            srv.clients[1]["percent"] = 40
            srv.mode = "ok"
        ipc("refresh")
        wait_for(lambda: room_ui("room-a")["muted"] and room_ui("room-a")["percentText"] == "20 %", timeout=3)
        with srv.lock:
            srv.mode = "hang_set"
        ipc("toggleRoom", "room-a", "true")
        wait_for(lambda: abs(state()["sinkVol"] - 0.20) < 0.02, timeout=3)
        ipc("selectSink", "MultiroomRemote")
        wait_for(lambda: state()["ids"] == ["remote-room"] and abs(state()["sinkVol"] - 0.50) < 0.02, timeout=3)
        cancel_fold_rb_ok = abs(state()["sinkVol"] - 0.50) < 0.02
        srv._hang_release.set()
        with srv.lock:
            srv.clients[1]["muted"] = False
            srv.clients[1]["percent"] = 100
            srv.mode = "ok"
        ipc("selectSink", "SnapcastMultiroom")
        wait_for(lambda: state()["localClientId"] == "room-a" and not state()["byId"]["room-a"]["muted"], timeout=3)

        # Switching serverUrl while Group.SetMute is hung cancels cleanly without leaking into remote server
        srv.reset_events()
        with srv.lock:
            srv.group_muted = True
        ipc("refresh")
        wait_for(lambda: state()["byId"]["room-a"]["groupMuted"], timeout=3)
        with srv.lock:
            srv.mode = "hang_group"
        ipc("toggleRoom", "room-a", "true")
        time.sleep(0.15)
        ipc("selectSink", "MultiroomRemote")
        wait_for(lambda: state()["ids"] == ["remote-room"], timeout=3)
        srv._hang_release.set()
        with srv.lock:
            srv.group_muted = False
            srv.mode = "ok"
        ipc("selectSink", "SnapcastMultiroom")
        wait_for(lambda: state()["localClientId"] == "room-a" and not state()["byId"]["room-a"]["groupMuted"], timeout=3)
        url_cancel_ok = not state()["byId"]["room-a"]["groupMuted"]

        check(
            "19-watchdogs-and-group-races",
            set_wd_ok and grp_wd_ok and race_reconcile_ok and dbl_click_safe and cancel_fold_rb_ok and url_cancel_ok,
            f"set_wd={set_wd_ok}, grp_wd={grp_wd_ok}, race={race_reconcile_ok}, dbl={dbl_click_safe}, cancel_fold_rb={cancel_fold_rb_ok}, url_cancel={url_cancel_ok}",
        )

        # Check 20: Polling timer automatically recovers after Snapserver outage without manual ipc("refresh")
        with srv.lock:
            srv.mode = "fail_all"
        ipc("refresh")
        wait_for(lambda: not state()["available"], timeout=3)
        with srv.lock:
            srv.mode = "ok"
        wait_for(lambda: state()["available"] and state()["multiroomVisible"], timeout=7)
        check("20-timer-auto-recovery", state()["available"] and state()["multiroomVisible"], state())

        # Check 21: Remote PipeWire tunnel stream is hidden while corked (idle), appears when uncorked (playing),
        # hides again when recorked, AND restores keyboard focus to frameItem so Escape still closes the panel!
        tunnel_helper = work / "tunnel_cork.py"
        tunnel_helper.write_text(
            "import ctypes, select, sys, time\n"
            "pa = ctypes.CDLL('libpulse.so.0')\n"
            "class SS(ctypes.Structure):\n"
            "    _fields_ = [('f', ctypes.c_int), ('r', ctypes.c_uint32), ('c', ctypes.c_uint8)]\n"
            "pa.pa_mainloop_new.restype = pa.pa_mainloop_get_api.restype = pa.pa_proplist_new.restype = ctypes.c_void_p\n"
            "pa.pa_context_new_with_proplist.restype = pa.pa_stream_new_with_proplist.restype = pa.pa_stream_cork.restype = ctypes.c_void_p\n"
            "pa.pa_mainloop_get_api.argtypes = [ctypes.c_void_p]\n"
            "pa.pa_mainloop_iterate.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]\n"
            "pa.pa_proplist_sets.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]\n"
            "pa.pa_context_new_with_proplist.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]\n"
            "pa.pa_context_connect.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]\n"
            "pa.pa_context_get_state.argtypes = [ctypes.c_void_p]\n"
            "pa.pa_stream_new_with_proplist.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(SS), ctypes.c_void_p, ctypes.c_void_p]\n"
            "pa.pa_stream_connect_playback.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]\n"
            "pa.pa_stream_get_state.argtypes = [ctypes.c_void_p]\n"
            "pa.pa_stream_cork.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]\n"
            "pa.pa_operation_unref.argtypes = [ctypes.c_void_p]\n"
            "ml = pa.pa_mainloop_new()\n"
            "pl = pa.pa_proplist_new()\n"
            "pa.pa_proplist_sets(pl, b'application.id', b'org.pipewire.PipeWire')\n"
            "pa.pa_proplist_sets(pl, b'application.name', b'PipeWire')\n"
            "ctx = pa.pa_context_new_with_proplist(pa.pa_mainloop_get_api(ml), b'PipeWire', pl)\n"
            "if not ctx: sys.exit(2)\n"
            "pa.pa_context_connect(ctx, None, 0, None)\n"
            "while True:\n"
            "    s = pa.pa_context_get_state(ctx)\n"
            "    if s == 4: break\n"
            "    if s >= 5: sys.exit(3)\n"
            "    pa.pa_mainloop_iterate(ml, 1, None)\n"
            "spl = pa.pa_proplist_new()\n"
            "pa.pa_proplist_sets(spl, b'media.name', b'Tunnel pour user@laptop')\n"
            "ss = SS(3, 48000, 2)\n"
            "st = pa.pa_stream_new_with_proplist(ctx, b'Tunnel pour user@laptop', ctypes.byref(ss), None, spl)\n"
            "if not st: sys.exit(4)\n"
            "pa.pa_stream_connect_playback(st, b'SnapcastMultiroom', None, 1, None, None)\n"  # PA_STREAM_START_CORKED=1
            "while True:\n"
            "    s = pa.pa_stream_get_state(st)\n"
            "    if s == 2: break\n"
            "    if s >= 3: sys.exit(5)\n"
            "    pa.pa_mainloop_iterate(ml, 1, None)\n"
            "for _ in range(10): pa.pa_mainloop_iterate(ml, 0, None)\n"
            "print('READY', flush=True)\n"
            "while True:\n"
            "    if select.select([sys.stdin], [], [], 0.02)[0]:\n"
            "        line = sys.stdin.readline()\n"
            "        if not line: break\n"
            "        cmd = line.strip()\n"
            "        op = pa.pa_stream_cork(st, 0 if cmd == 'uncork' else 1, None, None)\n"
            "        if op: pa.pa_operation_unref(op)\n"
            "        for _ in range(20): pa.pa_mainloop_iterate(ml, 0, None); time.sleep(0.01)\n"
            "        print('OK', flush=True)\n"
            "    pa.pa_mainloop_iterate(ml, 0, None)\n"
        )
        t_log = (work / "tunnel-helper.log").open("w")
        logs.append(t_log)
        t_env = dict(pw_env, PULSE_SERVER=f"unix:{runtime}/pulse/native")
        t_proc = subprocess.Popen(
            ["python3", str(tunnel_helper)], env=t_env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=t_log,
            text=True, start_new_session=True,
        )
        procs.append(t_proc)

        def t_readline(timeout=5.0):
            if not select.select([t_proc.stdout], [], [], timeout)[0]:
                raise AssertionError("Timed out waiting for tunnel_helper")
            return t_proc.stdout.readline().strip()

        assert t_readline() == "READY"
        wait_for(lambda: any(o.get("info", {}).get("props", {}).get("media.name") == "Tunnel pour user@laptop" for o in json.loads(run("pw-dump", env=pw_env))), timeout=3)
        time.sleep(0.25)
        hidden_corked = "PipeWire" not in state()["appStreams"]
        t_proc.stdin.write("uncork\n"); t_proc.stdin.flush()
        assert t_readline() == "OK"
        wait_for(lambda: "PipeWire" in state()["appStreams"], timeout=3)
        shown_playing = "PipeWire" in state()["appStreams"]
        tunnel_focused = ipc("focusStreamSlider", "Tunnel pour user@laptop") == "true"
        t_proc.stdin.write("cork\n"); t_proc.stdin.flush()
        assert t_readline() == "OK"
        wait_for(lambda: "PipeWire" not in state()["appStreams"], timeout=3)
        time.sleep(0.1)
        hidden_recorked = "PipeWire" not in state()["appStreams"]
        focus_restored = state()["focusedIsFrame"]
        ipc("pressEscape")
        time.sleep(0.15)
        esc_closed = not state()["visible"]
        t_proc.stdin.close()
        t_proc.stdout.close()
        t_proc.wait(timeout=5)
        check(
            "21-idle-tunnel-stream-visibility",
            hidden_corked and shown_playing and tunnel_focused and hidden_recorked and focus_restored and esc_closed,
            f"corked={hidden_corked}, playing={shown_playing}, focused={tunnel_focused}, recorked={hidden_recorked}, focus_restored={focus_restored}, esc_closed={esc_closed}",
        )

        if state()["visible"]:
            ipc("close")
            time.sleep(0.2)
        log = (work / "qs.log").read_text()
        qs_bad = [l for l in log.splitlines() if any(k in l for k in ("Snapcast", "AudioPanel", "StatusIcon", "ReferenceError", "TypeError", "Binding loop"))]
        check("22-zero-qml-warnings", not qs_bad, qs_bad)

        if failures:
            raise SystemExit(f"{len(failures)} FAILED")
        print("ALL 23 CHECKS PASSED!")
    finally:
        for p in reversed(procs):
            for pipe in (p.stdin, p.stdout, p.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except Exception:
                        pass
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
        srv.stop()
        remote_srv.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
