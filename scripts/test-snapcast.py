#!/usr/bin/env python3
"""Isolated Sway headless bench for services/Snapcast.qml and AudioPanel Multiroom UI."""
import argparse
import http.server
import json
import os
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
        self.requests = []
        self.playing = True
        self.clients = [
            {"id": "room-b", "name": "Living room", "host": "host-b", "connected": True, "percent": 55, "muted": False},
            {"id": "room-a", "name": "Office", "host": "host-a", "connected": True, "percent": 70, "muted": False},
        ]
        self._set_done = threading.Event()
        self._status_started = threading.Event()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                method, rid = req.get("method"), req.get("id")
                with parent.lock:
                    parent.requests.append(req)
                    mode, delay = parent.mode, parent.delay
                if delay > 0:
                    time.sleep(delay)
                if mode == "fail_all":
                    self.send_response(503)
                    self.end_headers()
                    return
                if mode == "empty_body_once":
                    with parent.lock:
                        parent.mode = "ok"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if mode == "hang_status" and method == "Server.GetStatus":
                    time.sleep(5.2)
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
                    if mode in ("race_snapback", "race_fail_during_status"):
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
                                    "muted": False,
                                    "stream_id": "Spotify",
                                    "clients": [
                                        {
                                            "id": c["id"],
                                            "connected": c["connected"],
                                            "host": {"name": c["host"]},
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
                        p = req.get("params", {})
                        cid, vol = p.get("id"), p.get("volume", {})
                        with parent.lock:
                            for c in parent.clients:
                                if c["id"] == cid:
                                    c["percent"] = int(vol.get("percent", c["percent"]))
                                    c["muted"] = bool(vol.get("muted", c["muted"]))
                                    break
                        payload = {"jsonrpc": "2.0", "id": rid, "result": {"volume": vol}}
                        if mode == "race_snapback":
                            parent._set_done.set()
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

    def stop(self):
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
    Connections {
        target: Snapcast
        function onByIdChanged() { byIdChanges++; }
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

    IpcHandler {
        target: "snap-test"
        function open(): void { panel.toggle(button, Qt.RightButton); }
        function close(): void { panel.close(); }
        function refresh(): void { Snapcast.refresh(); }
        function setVol(id: string, p: int): void { Snapcast.setVolume(id, p); }
        function setMute(id: string, m: bool): void { Snapcast.setMuted(id, m); }
        function burst(id: string): void {
            for (let p = 10; p <= 85; p += 5)
                Snapcast.setVolume(id, p);
        }
        function focusLastSlider(): bool {
            const sliders = [];
            function walk(it) {
                if (!it || !it.visible) return;
                if (it.toString().indexOf("VolumeSlider") === 0) sliders.push(it);
                const kids = it.children || [];
                for (let i = 0; i < kids.length; i++) walk(kids[i]);
            }
            walk(panel.frameItem);
            if (sliders.length === 0) return false;
            sliders[sliders.length - 1].forceActiveFocus();
            return sliders[sliders.length - 1].activeFocus;
        }
        function pressEscape(): void { events.keyClick(Qt.Key_Escape); }
        function shot(path: string): void { panel.frameItem.grabToImage(r => r.saveToFile(path)); }
        function state(): string {
            return JSON.stringify({
                visible: panel.visible,
                height: panel.frameItem.height,
                available: Snapcast.available,
                playing: Snapcast.playing,
                ids: Array.from(Snapcast.clientIds),
                byId: Snapcast.byId,
                byIdChanges: byIdChanges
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
    work = Path(tempfile.mkdtemp(prefix="qs-snap-bench-"))
    sway = None
    shell = None
    failures = []
    try:
        root = work / "shell"
        shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", ".shots", "__pycache__"))
        (root / "shell.qml").write_text(TEST_SHELL)
        (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }\n")

        runtime = work / "r"
        runtime.mkdir(mode=0o700)
        bindir = work / "bin"
        bindir.mkdir()
        for name in ("nordvpn", "systemctl", "brightnessctl", "notify-send"):
            t = bindir / name
            t.write_text("#!/bin/sh\nexit 1\n")
            t.chmod(0o755)

        env = dict(
            os.environ,
            XDG_RUNTIME_DIR=str(runtime),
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
        for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "QS_IDLE_SOCKET", "QS_LOCK_STATE"):
            env.pop(k, None)

        cfg = work / "sway.conf"
        cfg.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode 1920x1080 scale 1\n")
        sway = subprocess.Popen(["sway", "-c", str(cfg)], env=env, stdout=(work / "sway.log").open("w"), stderr=subprocess.STDOUT)
        sock = runtime / f"sway-ipc.{os.getuid()}.{sway.pid}.sock"
        wait_for(lambda: sock.exists())
        env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
        run("swaymsg", "exec", f"echo $WAYLAND_DISPLAY > {work}/wayland", env=env)
        wait_for(lambda: (work / "wayland").exists())
        env.update(WAYLAND_DISPLAY=(work / "wayland").read_text().strip(), QT_QPA_PLATFORM="wayland")

        shell = subprocess.Popen(
            ["dbus-run-session", "--", "qs", "-p", str(root)],
            env=env,
            stdout=(work / "qs.log").open("w"),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        pid = wait_for(lambda: run("pgrep", "-P", str(shell.pid), "qs"))
        wait_for(lambda: "target snap-test" in run("qs", "ipc", "--pid", pid, "show", env=env))

        def ipc(fn, *a):
            return run("qs", "ipc", "--pid", pid, "call", "snap-test", fn, *map(str, a), env=env)

        def state():
            return json.loads(ipc("state"))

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

        srv.mode = "fail_all"
        ipc("open")
        time.sleep(0.25)
        s = state()
        check("1-unavailable", s["visible"] and not s["available"] and s["ids"] == [], s)
        h_hidden = s["height"]
        grab("unavailable")

        srv.mode = "ok"
        ipc("refresh")
        s = wait_for(lambda: (lambda st: st if st["available"] and len(st["ids"]) == 2 else None)(state()))
        check("2-online-sorted", s["ids"] == ["room-b", "room-a"] and s["playing"] and s["height"] > h_hidden, s)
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

        srv.delay = 0.05
        before_reqs = len(srv.requests)
        ipc("burst", "room-a")
        wait_for(lambda: any(c["id"] == "room-a" and c["percent"] == 85 for c in srv.clients), timeout=5)
        set_reqs = [r for r in srv.requests[before_reqs:] if r.get("method") == "Client.SetVolume"]
        srv.delay = 0.0
        check("5-burst-coalesced", len(set_reqs) <= 4 and state()["byId"]["room-a"]["percent"] == 85, f"reqs={len(set_reqs)}")

        srv.reset_events()
        srv.mode = "race_snapback"
        ipc("setVol", "room-a", "60")
        ipc("refresh")
        time.sleep(0.35)
        check("6-no-snapback-race", state()["byId"]["room-a"]["percent"] == 60, state()["byId"]["room-a"])

        srv.reset_events()
        srv.mode = "race_fail_during_status"
        ipc("refresh")
        assert srv._status_started.wait(timeout=2.0)
        ipc("setVol", "room-a", "15")
        time.sleep(0.35)
        check("7-reconcile-during-inflight-status", state()["byId"]["room-a"]["percent"] == 60, state()["byId"]["room-a"])

        srv.mode = "empty_set"
        ipc("setVol", "room-a", "25")
        time.sleep(0.25)
        srv.mode = "ok"
        time.sleep(0.25)
        check("8-reject-empty-jsonrpc", state()["byId"]["room-a"]["percent"] == 60, state()["byId"]["room-a"])

        srv.clients.append({"id": "toString", "name": "Studio", "host": "h", "connected": True, "percent": 40, "muted": False})
        srv.clients.append({"id": "__proto__", "name": "Garage", "host": "h2", "connected": True, "percent": 30, "muted": False})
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
        srv.clients.pop()
        srv.clients.pop()
        ipc("refresh")
        wait_for(lambda: len(state()["ids"]) == 2, timeout=3)

        focused_ok = ipc("focusLastSlider") == "true"
        srv.clients[0]["connected"] = False
        srv.playing = False
        ipc("refresh")
        wait_for(lambda: not state()["byId"]["room-b"]["connected"], timeout=3)
        time.sleep(0.15)
        grab("offline")
        ipc("pressEscape")
        time.sleep(0.15)
        s_esc = state()
        check("10-escape-after-offline-focus-loss", focused_ok and not s_esc["visible"], s_esc)
        if not s_esc["visible"]:
            ipc("open")
            wait_for(lambda: state()["visible"], timeout=3)

        srv.mode = "hang_status"
        ipc("refresh")
        wait_for(lambda: not state()["available"], timeout=6)
        srv.mode = "ok"
        srv.clients[0]["connected"] = True
        srv.playing = True
        ipc("refresh")
        wait_for(lambda: state()["available"] and state()["byId"]["room-b"]["connected"], timeout=5)
        check("11-timeout-and-recovery", True)

        # Check 13: Snapserver keep-alive empty HTTP 200 -> retried once transparently, card never vanishes!
        srv.mode = "empty_body_once"
        ipc("refresh")
        time.sleep(0.25)
        s_retry = state()
        check("13-retry-empty-http-200", s_retry["available"] and len(s_retry["ids"]) == 2, s_retry)

        ipc("close")
        time.sleep(0.2)
        log = (work / "qs.log").read_text()
        qs_bad = [l for l in log.splitlines() if any(k in l for k in ("Snapcast", "AudioPanel", "ReferenceError", "TypeError", "Binding loop"))]
        check("12-zero-qml-warnings", not qs_bad, qs_bad)

        if failures:
            raise SystemExit(f"{len(failures)} FAILED")
        print("ALL 13 CHECKS PASSED!")
    finally:
        if shell:
            try:
                os.killpg(os.getpgid(shell.pid), signal.SIGTERM)
                shell.wait(timeout=5)
            except Exception:
                pass
        if sway:
            try:
                sway.terminate()
                sway.wait(timeout=5)
            except Exception:
                pass
        srv.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
