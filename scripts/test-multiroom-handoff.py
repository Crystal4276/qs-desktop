#!/usr/bin/env python3
"""Tests for scripts/spotify-auth.py and isolated bench for services/MultiroomHandoff.qml."""
import argparse
import base64
import hashlib
import http.server
import importlib.util
import json
import os
import re
import select
import shutil
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.bench import assert_clean_log, cleanup_bench, install_stubs, isolated_env, qs_ipc, start_quickshell


def load_auth_module():
    path = REPO / "scripts" / "spotify-auth.py"
    if not path.exists():
        raise FileNotFoundError(f"Missing {path}")
    spec = importlib.util.spec_from_file_location("spotify_auth", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=10, **kwargs).strip()


def wait_for(pred, timeout=15):
    end = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < end:
        try:
            v = pred()
            if v:
                return v
        except Exception as e:
            last_err = e
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for predicate (last_err={last_err})")


def run_auth_tests():
    mod = load_auth_module()
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"PASS {name}")
        else:
            print(f"FAIL {name}: {detail}")
            failures.append(f"{name}: {detail}")

    verifier, challenge = mod.generate_pkce()
    expected_challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    check(
        "auth-1-pkce-s256",
        43 <= len(verifier) <= 128 and challenge == expected_challenge and "=" not in challenge,
        f"len={len(verifier)} ch={challenge} exp={expected_challenge}",
    )

    url = mod.build_authorize_url("cid123", "http://127.0.0.1:8888/callback", challenge, "st999")
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    scopes = set(qs.get("scope", [""])[0].split())
    check(
        "auth-2-authorize-url",
        parsed.scheme == "https"
        and parsed.netloc == "accounts.spotify.com"
        and qs.get("client_id") == ["cid123"]
        and qs.get("response_type") == ["code"]
        and qs.get("redirect_uri") == ["http://127.0.0.1:8888/callback"]
        and qs.get("code_challenge_method") == ["S256"]
        and qs.get("code_challenge") == [challenge]
        and qs.get("state") == ["st999"]
        and scopes == {"user-read-playback-state", "user-modify-playback-state"},
        f"url={url}",
    )

    work = Path(tempfile.mkdtemp(prefix="qs-spotify-auth-test-"))
    try:
        victim = work / "victim.json"
        victim.write_text("do-not-touch")
        link = work / "creds.json"
        link.symlink_to(victim)
        refused = False
        try:
            mod.save_credentials(link, "cid", "rtok")
        except (OSError, ValueError):
            refused = True
        check("auth-3-refuse-symlink-target", refused and victim.read_text() == "do-not-touch", f"refused={refused}")

        # Symlink parent dir refusal
        real_dir = work / "real_dir"
        real_dir.mkdir()
        link_dir = work / "link_dir"
        link_dir.symlink_to(real_dir)
        parent_refused = False
        try:
            mod.save_credentials(link_dir / "spotify.json", "cid", "rtok")
        except (OSError, ValueError):
            parent_refused = True
        check("auth-4-refuse-symlink-parent", parent_refused and not (real_dir / "spotify.json").exists(), f"refused={parent_refused}")

        # Endpoint URL and --port validation
        bad_urls_rejected = True
        for bad in ("file:///etc/passwd", "http://evil.example/api/token", "ftp://127.0.0.1/x"):
            try:
                mod.validate_endpoint_url(bad)
                bad_urls_rejected = False
            except ValueError:
                pass
        bad_port_rc = mod.main(["--client-id", "cid", "--port", "0", "--no-browser"])
        check("auth-5-validate-url-and-port", bad_urls_rejected and bad_port_rc == 1, f"bad_urls={bad_urls_rejected} rc={bad_port_rc}")

        # XSS escaping on error callback & 404 on unknown path
        err_port = free_port()
        srv_err, res_err = mod.create_callback_server(err_port, "st-xss")
        t_err = threading.Thread(target=lambda: _swallow(mod.wait_for_callback, srv_err, res_err, 5.0), daemon=True)
        t_err.start()
        st_404 = 0
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{err_port}/other", timeout=5)
        except urllib.error.HTTPError as e:
            st_404 = e.code
        xss_body = ""
        st_xss = 0
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{err_port}/callback?error=%3Cscript%3Ealert(1)%3C/script%3E&state=st-xss",
                timeout=5,
            )
        except urllib.error.HTTPError as e:
            st_xss = e.code
            xss_body = e.read().decode("utf-8")
        t_err.join(timeout=5)
        check(
            "auth-6-xss-escaped-and-404",
            st_404 == 404 and st_xss == 400 and "<script>" not in xss_body and "&lt;script&gt;" in xss_body,
            f"st_404={st_404} st_xss={st_xss} body={xss_body}",
        )

        # Full loopback OAuth callback + state mismatch rejection + token exchange + 0700/0600 save
        token_requests = []

        class FakeTokenHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8")
                form = urllib.parse.parse_qs(body)
                token_requests.append(form)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                payload = json.dumps({
                    "access_token": "acc-1",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "refresh_token": "ref-1",
                    "scope": "user-read-playback-state user-modify-playback-state",
                }).encode("utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        token_port = free_port()
        cb_port = free_port()
        out_path = work / "private" / "spotify.json"

        class ReuseTCPServer(socketserver.TCPServer):
            allow_reuse_address = True

        token_srv = ReuseTCPServer(("127.0.0.1", token_port), FakeTokenHandler)
        threading.Thread(target=token_srv.serve_forever, daemon=True).start()
        cli_proc = None
        try:
            cli_proc = subprocess.Popen(
                [
                    sys.executable,
                    str(REPO / "scripts" / "spotify-auth.py"),
                    "--client-id", "my-client-id",
                    "--device-name", "my-pc",
                    "--port", str(cb_port),
                    "--output", str(out_path),
                    "--no-browser",
                    "--token-url", f"http://127.0.0.1:{token_port}/api/token",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            auth_line = ""
            stdout_buf = b""
            stdout_fd = cli_proc.stdout.fileno()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                remaining = max(0.05, deadline - time.monotonic())
                ready, _, _ = select.select([stdout_fd], [], [], remaining)
                if not ready:
                    break
                chunk = os.read(stdout_fd, 4096)
                if not chunk:
                    break
                stdout_buf += chunk
                for line in stdout_buf.decode("utf-8", errors="replace").splitlines():
                    if "https://accounts.spotify.com/authorize?" in line:
                        auth_line = line.strip()
                        break
                if auth_line:
                    break
            auth_qs = urllib.parse.parse_qs(urllib.parse.urlparse(auth_line).query)
            state = auth_qs.get("state", [""])[0]
            expected_challenge = auth_qs.get("code_challenge", [""])[0]

            # Callback listener MUST already be bound by the time the URL was printed.
            bad_status = 0
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cb_port}/callback?code=bad&state=wrong", timeout=5)
            except urllib.error.HTTPError as e:
                bad_status = e.code

            with urllib.request.urlopen(f"http://127.0.0.1:{cb_port}/callback?code=goodcode&state={state}", timeout=5) as resp:
                good_status = resp.status
                cb_headers = {k.lower(): v for k, v in resp.headers.items()}

            rc = cli_proc.wait(timeout=10)
        finally:
            if cli_proc and cli_proc.poll() is None:
                cli_proc.terminate()
                try:
                    cli_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    cli_proc.kill()
            token_srv.shutdown()
            token_srv.server_close()

        saved = json.loads(out_path.read_text()) if out_path.exists() else {}
        dir_mode = stat.S_IMODE(out_path.parent.stat().st_mode) if out_path.exists() else 0
        file_mode = stat.S_IMODE(out_path.stat().st_mode) if out_path.exists() else 0
        verifier_sent = token_requests[0].get("code_verifier", [""])[0] if token_requests else ""
        computed_challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier_sent.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
            if verifier_sent
            else ""
        )
        verifier_matches = bool(verifier_sent) and computed_challenge == expected_challenge

        check(
            "auth-7-loopback-pkce-flow",
            rc == 0
            and bad_status == 400
            and good_status == 200
            and cb_headers.get("cache-control") == "no-store"
            and cb_headers.get("x-content-type-options") == "nosniff"
            and cb_headers.get("content-security-policy") == "default-src 'none'"
            and len(token_requests) == 1
            and verifier_matches
            and token_requests[0].get("grant_type") == ["authorization_code"]
            and token_requests[0].get("code") == ["goodcode"]
            and token_requests[0].get("client_id") == ["my-client-id"]
            and saved.get("client_id") == "my-client-id"
            and saved.get("refresh_token") == "ref-1"
            and saved.get("device_name") == "my-pc"
            and bool(saved.get("created_at"))
            and dir_mode == 0o700
            and file_mode == 0o600,
            f"rc={rc} bad={bad_status} good={good_status} hdrs={cb_headers} vmatch={verifier_matches} reqs={token_requests} saved={saved} dir={oct(dir_mode)} file={oct(file_mode)}",
        )

        # auth-8: exchange_code refuses HTTP 307 redirects (RFC 9700 defense-in-depth)
        class RedirectHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                self.send_response(307)
                self.send_header("Location", "http://127.0.0.1:1/steal")
                self.end_headers()

        redir_port = free_port()
        redir_srv = ReuseTCPServer(("127.0.0.1", redir_port), RedirectHandler)
        threading.Thread(target=redir_srv.serve_forever, daemon=True).start()
        redir_blocked = False
        try:
            mod.exchange_code("cid", "code", "http://127.0.0.1:8888/callback", "v" * 64, token_url=f"http://127.0.0.1:{redir_port}/api/token")
        except RuntimeError as e:
            redir_blocked = "HTTP 307" in str(e)
        finally:
            redir_srv.shutdown()
            redir_srv.server_close()
        check("auth-8-exchange-refuses-307-redirect", redir_blocked)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if failures:
        raise SystemExit(f"{len(failures)} auth test(s) FAILED")
    print("ALL AUTH TESTS PASSED!")


def _swallow(fn, *args):
    try:
        fn(*args)
    except Exception:
        pass


FAKE_SHAIRPORT = r'''import sys, time
import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

MPRIS_XML = """<node>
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
    <property name="CanControl" type="b" access="read"/>
  </interface>
  <interface name="org.test.Ctl">
    <method name="SetStatus"><arg name="s" type="s" direction="in"/></method>
    <method name="SetActive"><arg name="a" type="b" direction="in"/></method>
    <method name="SetTitle"><arg name="t" type="s" direction="in"/></method>
    <method name="GetDrops"><arg name="n" type="i" direction="out"/></method>
  </interface>
</node>"""

SPS_XML = """<node>
  <interface name="org.gnome.ShairportSync">
    <method name="DropSession"/>
    <property name="Active" type="b" access="read"/>
  </interface>
</node>"""

event_log_path = sys.argv[1]
status = ["Stopped"]
active_override = [None]
title = ["AirPlay Song"]
drops = [0]
conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)


def emit_status():
    meta = {} if status[0] == "Stopped" else {"xesam:title": GLib.Variant("s", title[0])}
    conn.emit_signal(
        None,
        "/org/mpris/MediaPlayer2",
        "org.freedesktop.DBus.Properties",
        "PropertiesChanged",
        GLib.Variant(
            "(sa{sv}as)",
            ("org.mpris.MediaPlayer2.Player", {"PlaybackStatus": GLib.Variant("s", status[0]), "Metadata": GLib.Variant("a{sv}", meta)}, []),
        ),
    )


def mpris_get(c, sender, path, iface, prop):
    if prop == "Identity":
        return GLib.Variant("s", "Shairport Sync")
    if prop == "PlaybackStatus":
        return GLib.Variant("s", status[0])
    if prop == "Metadata":
        return GLib.Variant("a{sv}", {} if status[0] == "Stopped" else {"xesam:title": GLib.Variant("s", title[0])})
    return GLib.Variant("b", True)


def mpris_call(c, sender, path, iface, method, params, inv):
    if method == "SetStatus":
        status[0] = params.unpack()[0]
        active_override[0] = None
        emit_status()
        inv.return_value(None)
    elif method == "SetActive":
        active_override[0] = bool(params.unpack()[0])
        inv.return_value(None)
    elif method == "SetTitle":
        title[0] = params.unpack()[0]
        emit_status()
        inv.return_value(None)
    elif method == "GetDrops":
        inv.return_value(GLib.Variant("(i)", (drops[0],)))


def sps_get(c, sender, path, iface, prop):
    if prop == "Active":
        val = (status[0] != "Stopped") if active_override[0] is None else active_override[0]
        return GLib.Variant("b", val)
    return None


def sps_call(c, sender, path, iface, method, params, inv):
    if method == "DropSession":
        drops[0] += 1
        with open(event_log_path, "a") as f:
            f.write(f"{time.monotonic():.6f} DROP\n")
        status[0] = "Stopped"
        active_override[0] = None
        emit_status()
        inv.return_value(None)


for inf in Gio.DBusNodeInfo.new_for_xml(MPRIS_XML).interfaces:
    conn.register_object("/org/mpris/MediaPlayer2", inf, mpris_call, mpris_get, None)
for inf in Gio.DBusNodeInfo.new_for_xml(SPS_XML).interfaces:
    conn.register_object("/org/gnome/ShairportSync", inf, sps_call, sps_get, None)

Gio.bus_own_name_on_connection(conn, "org.mpris.MediaPlayer2.ShairportSync", Gio.BusNameOwnerFlags.NONE, None, None)
Gio.bus_own_name_on_connection(conn, "org.gnome.ShairportSync", Gio.BusNameOwnerFlags.NONE, None, None)
GLib.MainLoop().run()
'''


FAKE_SPOTIFY_MPRIS = r'''import sys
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
    <property name="CanControl" type="b" access="read"/>
  </interface>
  <interface name="org.test.Ctl">
    <method name="SetStatus"><arg name="s" type="s" direction="in"/></method>
  </interface>
</node>"""

status = [sys.argv[1] if len(sys.argv) > 1 else "Playing"]
conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
node = Gio.DBusNodeInfo.new_for_xml(XML)


def get_prop(c, sender, path, iface, prop):
    if prop == "Identity":
        return GLib.Variant("s", "Spotify")
    if prop == "PlaybackStatus":
        return GLib.Variant("s", status[0])
    if prop == "Metadata":
        return GLib.Variant("a{sv}", {"xesam:title": GLib.Variant("s", "Spotify Song")})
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


for inf in node.interfaces:
    conn.register_object("/org/mpris/MediaPlayer2", inf, on_call, get_prop, None)
Gio.bus_own_name_on_connection(conn, "org.mpris.MediaPlayer2.spotify", Gio.BusNameOwnerFlags.NONE, None, None)
GLib.MainLoop().run()
'''


TEST_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

ShellRoot {
    readonly property var bg: [Audio, Media, MultiroomHandoff]

    IpcHandler {
        target: "bench"
        function sinkName(): string { return Audio.sink ? Audio.sink.name : ""; }
        function sinkNames(): string { return JSON.stringify(Audio.sinks.map(s => s.name)); }
        function mediaPlayer(): string { return Media.player ? Media.player.dbusName : ""; }
        function selectSink(name: string): bool {
            const s = Audio.sinks.find(n => n.name === name);
            if (!s) return false;
            Audio.setDefaultSink(s);
            return true;
        }
    }
}
'''


class FakeSpotifyServer:
    def __init__(self, event_log_path: Path):
        self.lock = threading.Lock()
        self.event_log_path = event_log_path
        self.reset()
        self.player_started = threading.Event()
        self.player_release = threading.Event()
        self.player_release.set()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _write_json(self, code, payload):
                try:
                    if payload is None:
                        self.send_response(code)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def _log_event(self, label):
                with open(parent.event_log_path, "a") as f:
                    f.write(f"{time.monotonic():.6f} {label}\n")

            def do_POST(self):
                parsed = urllib.parse.urlsplit(self.path)
                qs_params = urllib.parse.parse_qs(parsed.query)
                has_cl = "Content-Length" in self.headers
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length).decode("utf-8") if length > 0 else ""
                if parsed.path in ("/v1/me/player/next", "/v1/me/player/previous"):
                    auth = self.headers.get("Authorization", "")
                    with parent.lock:
                        valid_tok = parent.valid_token
                        put_mode = parent.put_mode
                        fail_put_401 = parent.fail_next_put_401
                        if fail_put_401:
                            parent.fail_next_put_401 = False
                        entry = {"device_id": qs_params.get("device_id", [""])[0], "has_cl": has_cl}
                        if parsed.path.endswith("/next"):
                            parent.next_calls.append(entry)
                        else:
                            parent.prev_calls.append(entry)
                    self._log_event(f"POST {parsed.path}")
                    if not has_cl:
                        self._write_json(411, {"error": "length_required"})
                        return
                    if fail_put_401 or auth != f"Bearer {valid_tok}":
                        self._write_json(401, {"error": "unauthorized"})
                        return
                    if put_mode == "fail":
                        self._write_json(500, {"error": "control_failed"})
                        return
                    self._write_json(204, None)
                    return
                form = urllib.parse.parse_qs(raw)
                with parent.lock:
                    parent.token_calls.append(form)
                    mode = parent.token_mode
                    rotate_to = parent.rotate_refresh_to
                    parent.rotate_refresh_to = None
                    parent.token_counter += 1
                    tok = f"acc-{parent.token_counter}"
                    parent.valid_token = tok
                self._log_event("POST /api/token")
                if mode == "fail":
                    self._write_json(500, {"error": "server_error"})
                    return
                if mode == "hold_fail":
                    parent.player_started.set()
                    parent.player_release.wait(timeout=10.0)
                    self._write_json(500, {"error": "server_error"})
                    return
                if mode == "hang":
                    parent.player_started.set()
                    parent.player_release.wait(timeout=10.0)
                    self._write_json(504, {"error": "timeout"})
                    return
                resp = {"access_token": tok, "token_type": "Bearer", "expires_in": 3600}
                if rotate_to:
                    resp["refresh_token"] = rotate_to
                self._write_json(200, resp)

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                qs_params = urllib.parse.parse_qs(parsed.query)
                auth = self.headers.get("Authorization", "")
                with parent.lock:
                    valid_tok = parent.valid_token
                    fail_401 = parent.fail_next_401
                    if fail_401:
                        parent.fail_next_401 = False
                    always_401 = parent.always_401
                    player_mode = parent.player_mode
                    player_payload = dict(parent.player_payload)
                    devices = [dict(d) for d in parent.devices]
                self._log_event(f"GET {parsed.path}")
                if always_401 or fail_401 or auth != f"Bearer {valid_tok}":
                    self._write_json(401, {"error": {"status": 401, "message": "expired"}})
                    return
                if parsed.path == "/v1/me/player":
                    with parent.lock:
                        parent.player_calls += 1
                        parent.player_queries.append(qs_params.get("additional_types", [""])[0])
                    if player_mode == "hold":
                        parent.player_started.set()
                        parent.player_release.wait(timeout=10.0)
                    if player_mode == "fail":
                        self._write_json(500, {"error": "boom"})
                        return
                    if player_mode == "empty":
                        self._write_json(204, None)
                        return
                    self._write_json(200, player_payload)
                    return
                if parsed.path == "/v1/me/player/devices":
                    with parent.lock:
                        parent.devices_calls += 1
                    self._write_json(200, {"devices": devices})
                    return
                self._write_json(404, {"error": "not_found"})

            def do_PUT(self):
                has_cl = "Content-Length" in self.headers
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length).decode("utf-8") if length > 0 else ""
                body = json.loads(raw) if raw else {}
                auth = self.headers.get("Authorization", "")
                parsed = urllib.parse.urlsplit(self.path)
                qs_params = urllib.parse.parse_qs(parsed.query)
                with parent.lock:
                    valid_tok = parent.valid_token
                    put_mode = parent.put_mode
                    fail_put_401 = parent.fail_next_put_401
                    if fail_put_401:
                        parent.fail_next_put_401 = False
                    if parsed.path == "/v1/me/player/play":
                        parent.play_calls.append({"device_id": qs_params.get("device_id", [""])[0], "body": body})
                    elif parsed.path == "/v1/me/player/pause":
                        parent.pause_calls.append({"device_id": qs_params.get("device_id", [""])[0], "has_cl": has_cl})
                    else:
                        parent.put_calls.append(body)
                self._log_event(f"PUT {parsed.path}")
                if not has_cl:
                    self._write_json(411, {"error": "length_required"})
                    return
                if fail_put_401 or auth != f"Bearer {valid_tok}":
                    self._write_json(401, {"error": "unauthorized"})
                    return
                if put_mode == "fail":
                    self._write_json(500, {"error": "transfer_failed"})
                    return
                self._write_json(204, None)

        class ThreadedHTTP(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.httpd = ThreadedHTTP(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def reset(self):
        with self.lock:
            self.token_calls = []
            self.player_calls = 0
            self.player_queries = []
            self.devices_calls = 0
            self.put_calls = []
            self.play_calls = []
            self.pause_calls = []
            self.next_calls = []
            self.prev_calls = []
            self.token_mode = "ok"
            self.player_mode = "ok"
            self.put_mode = "ok"
            self.fail_next_401 = False
            self.always_401 = False
            self.fail_next_put_401 = False
            self.rotate_refresh_to = None
            self.token_counter = 0
            self.valid_token = ""
            self.player_payload = {
                "is_playing": True,
                "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            }
            self.devices = [
                {"id": "iphone-1", "name": "iPhone", "is_active": True, "is_restricted": False},
                {"id": "pc-local-1", "name": "TestHost", "is_active": False, "is_restricted": False},
            ]

    def stop(self):
        self.player_release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def run_qml_bench(source: Path):
    auth_mod = load_auth_module()
    work = Path(tempfile.mkdtemp(prefix="qs-handoff-bench-"))
    event_log = work / "events.log"
    event_log.write_text("")
    srv = FakeSpotifyServer(event_log)
    procs = []
    logs = []
    failures = []

    def spawn(cmd, name, env):
        log = (work / f"{name}.log").open("w")
        logs.append(log)
        p = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        procs.append(p)
        return p

    def stop_proc(p):
        if p and p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                p.wait(timeout=5)
            except Exception:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                except Exception:
                    pass

    try:
        root = work / "shell"
        shutil.copytree(source, root, ignore=shutil.ignore_patterns(".git", ".shots", "__pycache__"))
        (root / "shell.qml").write_text(TEST_SHELL)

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
        for name in ("nordvpn", "brightnessctl", "notify-send"):
            t = bindir / name
            t.write_text("#!/bin/sh\nexit 1\n")
            t.chmod(0o755)
        drop_hold = work / "drop.hold"
        drop_started = work / "drop.started"
        sc = bindir / "systemctl"
        sc.write_text(
            "#!/bin/sh\n"
            "if [ \"$#\" -eq 3 ] && [ \"$1\" = \"--user\" ] && [ \"$2\" = \"restart\" ] && [ \"$3\" = \"shairport-sync\" ]; then\n"
            f"  if [ -f '{drop_hold}' ]; then\n"
            f"    touch '{drop_started}'\n"
            f"    while [ -f '{drop_hold}' ]; do sleep 0.05; done\n"
            "  fi\n"
            "  exec busctl --user call org.gnome.ShairportSync /org/gnome/ShairportSync org.gnome.ShairportSync DropSession\n"
            "fi\n"
            "exit 1\n"
        )
        sc.chmod(0o755)

        # Start WITHOUT spotify.json to verify absent-at-startup creation & reload!
        spotify_cfg = work / "local-private" / "spotify.json"
        spotify_state = work / "state" / "qs-desktop" / "spotify-token.json"

        bus_path = runtime / "bus"
        env = dict(
            os.environ,
            HOME=str(work),
            XDG_RUNTIME_DIR=str(runtime),
            PIPEWIRE_RUNTIME_DIR=str(runtime),
            XDG_CONFIG_HOME=str(work / "config"),
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            DBUS_SESSION_BUS_ADDRESS=f"unix:path={bus_path}",
            WLR_BACKENDS="headless",
            WLR_RENDERER="pixman",
            WLR_LIBINPUT_NO_DEVICES="1",
            QS_TEST="1",
            QS_HANDOFF_TEST="1",
            QS_SPOTIFY_CONFIG=str(spotify_cfg),
            QS_SPOTIFY_STATE=str(spotify_state),
            QS_SPOTIFY_ACCOUNTS_URL=f"http://127.0.0.1:{srv.port}/api/token",
            QS_SPOTIFY_API_URL=f"http://127.0.0.1:{srv.port}/v1",
            QS_HANDOFF_COOLDOWN_MS="550",
            QS_HANDOFF_TIMEOUT_MS="1400",
            QS_HANDOFF_RESUME_MS="200",
            QS_HANDOFF_CONFIRM_MS="160",
            QS_HANDOFF_RELEASE_MS="350",
            QS_HANDOFF_GRACE_MS="1200",
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
            PATH=str(bindir) + ":" + os.environ["PATH"],
        )
        for k in ("PIPEWIRE_REMOTE", "PULSE_SERVER", "PULSE_PROP", "SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "QS_IDLE_SOCKET", "QS_LOCK_STATE"):
            env.pop(k, None)

        spawn(["dbus-daemon", "--session", "--nofork", f"--address=unix:path={bus_path}"], "dbus", env)
        wait_for(lambda: bus_path.exists())

        spawn(["pipewire"], "pipewire", env)
        wait_for(lambda: (runtime / "pipewire-0").exists())
        spawn(["pipewire-pulse"], "pipewire-pulse", env)
        wait_for(lambda: (runtime / "pulse/native").exists())
        spawn(["wireplumber"], "wireplumber", env)
        wait_for(lambda: run("pw-metadata", "-l", env=env) is not None)

        def pw_node(name):
            for n in json.loads(run("pw-dump", env=env)):
                if n.get("info", {}).get("props", {}).get("node.name") == name:
                    return n
            return None

        run("pw-cli", "create-node", "adapter",
            '{ factory.name=support.null-audio-sink node.name=local_dac node.description="USB DAC" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }',
            env=env)
        run("pw-cli", "create-node", "adapter",
            '{ factory.name=support.null-audio-sink node.name=local_headset node.description="Headset" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }',
            env=env)
        dac_node = wait_for(lambda: pw_node("local_dac"))
        wait_for(lambda: pw_node("local_headset"))
        run("wpctl", "set-default", str(dac_node["id"]), env=env)

        sps_script = work / "fake_shairport.py"
        sps_script.write_text(FAKE_SHAIRPORT)
        spawn(["python3", str(sps_script), str(event_log)], "shairport", env)
        wait_for(lambda: "org.gnome.ShairportSync" in run("busctl", "--user", "list", env=env))

        sp_script = work / "fake_spotify.py"
        sp_script.write_text(FAKE_SPOTIFY_MPRIS)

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
        wait_for(lambda: "target handoff" in run("qs", "ipc", "--pid", pid, "show", env=env))
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "sinkName", env=env) == "local_dac")
        # Wait past startupSettle (150ms in testMode)
        time.sleep(0.25)

        def sink():
            return run("qs", "ipc", "--pid", pid, "call", "bench", "sinkName", env=env)

        def select_sink(name):
            assert run("qs", "ipc", "--pid", pid, "call", "bench", "selectSink", name, env=env) == "true"
            wait_for(lambda: sink() == name)

        def handoff_status():
            return json.loads(run("qs", "ipc", "--pid", pid, "call", "handoff", "status", env=env))

        def set_airplay(state):
            run("busctl", "--user", "call", "org.mpris.MediaPlayer2.ShairportSync", "/org/mpris/MediaPlayer2", "org.test.Ctl", "SetStatus", "s", state, env=env)

        def set_airplay_active(val):
            run("busctl", "--user", "call", "org.mpris.MediaPlayer2.ShairportSync", "/org/mpris/MediaPlayer2", "org.test.Ctl", "SetActive", "b", "true" if val else "false", env=env)

        def set_airplay_title(val):
            run("busctl", "--user", "call", "org.mpris.MediaPlayer2.ShairportSync", "/org/mpris/MediaPlayer2", "org.test.Ctl", "SetTitle", "s", val, env=env)

        def set_spotify(state):
            run("busctl", "--user", "call", "org.mpris.MediaPlayer2.spotify", "/org/mpris/MediaPlayer2", "org.test.Ctl", "SetStatus", "s", state, env=env)

        def drop_count():
            out = run("busctl", "--user", "call", "org.mpris.MediaPlayer2.ShairportSync", "/org/mpris/MediaPlayer2", "org.test.Ctl", "GetDrops", env=env)
            return int(out.split()[-1])

        def check(name, cond, detail=""):
            if cond:
                print(f"PASS {name}")
            else:
                print(f"FAIL {name}: {detail}")
                failures.append(f"{name}: {detail}")

        # 0. Dormant without SnapcastMultiroom sink
        set_airplay("Playing")
        time.sleep(0.25)
        check("0-dormant-without-multiroom-sink", sink() == "local_dac" and drop_count() == 0 and not handoff_status()["canControlAirplay"], f"sink={sink()} st={handoff_status()}")
        set_airplay("Stopped")
        wait_for(lambda: not handoff_status()["airplayActive"])

        # Add SnapcastMultiroom sink (non-default while Audio.sink is still local_dac -> canControlAirplay must hydrate to True!)
        run("pw-cli", "create-node", "adapter",
            '{ factory.name=support.null-audio-sink node.name=SnapcastMultiroom node.description="Multiroom" application.name="Snapcast" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }',
            env=env)
        wait_for(lambda: "SnapcastMultiroom" in json.loads(run("qs", "ipc", "--pid", pid, "call", "bench", "sinkNames", env=env)))
        wait_for(lambda: handoff_status()["canControlAirplay"] is True and sink() == "local_dac", timeout=5)

        # 1. AirPlay starts from local_dac -> switches to SnapcastMultiroom
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        check("1-airplay-from-dac-switches-to-multiroom", sink() == "SnapcastMultiroom", sink())

        # 2. Switch Multiroom -> local_dac with Spotify CLOSED -> DropSession called, ZERO Spotify HTTP
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1)
        time.sleep(0.2)
        st = handoff_status()
        check(
            "2-drop-when-spotify-closed-zero-http",
            drop_count() == drops_before + 1 and len(srv.token_calls) == 0 and srv.player_calls == 0 and len(srv.put_calls) == 0 and st["lastAction"] == "drop-only",
            f"drops={drop_count()} tokens={len(srv.token_calls)} st={st}",
        )

        # 3. Anti-loop cooldown: immediate ShairportSync Playing flicker right after DropSession does NOT bounce back
        set_airplay("Playing")
        time.sleep(0.15)
        bounced = sink() == "SnapcastMultiroom"
        set_airplay("Stopped")
        wait_for(lambda: not handoff_status()["airplayActive"])
        check("3-cooldown-blocks-flicker-bounce", not bounced and sink() == "local_dac", f"sink={sink()}")
        time.sleep(0.55)

        # 4. AirPlay starts while on local_headset -> switches to SnapcastMultiroom
        select_sink("local_headset")
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        check("4-airplay-from-headset-switches-to-multiroom", sink() == "SnapcastMultiroom", sink())

        # Start fake Spotify MPRIS while spotify.json is STILL absent -> drop-only, 0 HTTP
        spotify_proc = spawn(["python3", str(sp_script), "Playing"], "spotify-mpris", env)
        wait_for(lambda: handoff_status()["spotifyOpen"])
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        check("5-absent-config-drops-cleanly", not handoff_status()["configured"] and len(srv.token_calls) == 0, handoff_status())

        # Now create spotify.json AFTER startup via save_credentials() (atomic os.replace)
        auth_mod.save_credentials(spotify_cfg, "test-cid", "ref-init", device_name="testhost")
        time.sleep(0.55)

        # 6. Non-Spotify AirPlay (204) with Spotify open & freshly created config -> DropSession, NO PUT
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.reset()
        srv.player_mode = "empty"
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        st = handoff_status()
        check(
            "6-created-after-startup-and-non-spotify-204",
            st["configured"] and srv.player_calls == 1 and len(srv.put_calls) == 0 and st["lastAction"] == "drop-non-spotify",
            f"put={srv.put_calls} st={st}",
        )

        # 7. Switch local_dac -> Multiroom -> NO DropSession, NO Spotify HTTP
        time.sleep(0.55)
        drops_before = drop_count()
        p_before = srv.player_calls
        select_sink("SnapcastMultiroom")
        time.sleep(0.2)
        check("7-local-to-multiroom-no-drop-no-http", drop_count() == drops_before and srv.player_calls == p_before, f"drops={drop_count()}")

        # 8. Spotify playing on iPhone over AirPlay + click local_dac:
        #    GET /v1/me/player BEFORE DropSession, then DropSession, then GET devices + PUT /v1/me/player (play: true)
        #    Also tests PKCE refresh_token rotation -> persisted 0600 in 0700 dir without touching spotify.json!
        select_sink("local_dac")
        time.sleep(0.1)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.reset()
        srv.rotate_refresh_to = "ref-rotated-2"
        event_log.write_text("")
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "transferred")
        events = [l.split(" ", 1)[1] for l in event_log.read_text().splitlines() if l.strip()]
        idx_player = events.index("GET /v1/me/player") if "GET /v1/me/player" in events else -1
        idx_drop = events.index("DROP") if "DROP" in events else -1
        idx_put = events.index("PUT /v1/me/player") if "PUT /v1/me/player" in events else -1
        wait_for(lambda: spotify_state.exists())
        state_data = json.loads(spotify_state.read_text())
        state_dir_mode = stat.S_IMODE(spotify_state.parent.stat().st_mode)
        state_file_mode = stat.S_IMODE(spotify_state.stat().st_mode)
        orig_cfg = json.loads(spotify_cfg.read_text())
        check(
            "8-spotify-handoff-order-and-pkce-rotation",
            drop_count() == drops_before + 1
            and 0 <= idx_player < idx_drop < idx_put
            and srv.put_calls == [{"device_ids": ["pc-local-1"], "play": True}]
            and state_data.get("refresh_token") == "ref-rotated-2"
            and bool(state_data.get("source_hash"))
            and state_dir_mode == 0o700
            and state_file_mode == 0o600
            and orig_cfg["refresh_token"] == "ref-init",
            f"events={events} puts={srv.put_calls} state={state_data} modes={oct(state_dir_mode)}/{oct(state_file_mode)}",
        )

        # 9. 401 token expired retry uses rotated refresh_token ("ref-rotated-2") and succeeds
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.token_calls.clear()
        srv.put_calls.clear()
        srv.fail_next_401 = True
        select_sink("local_headset")
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "transferred")
        used_refresh = srv.token_calls[-1].get("refresh_token", [""])[0] if srv.token_calls else ""
        check(
            "9-401-refresh-uses-rotated-token",
            used_refresh == "ref-rotated-2" and srv.put_calls == [{"device_ids": ["pc-local-1"], "play": True}],
            f"token_calls={srv.token_calls} puts={srv.put_calls}",
        )

        # 10. HTTP timeout (> dropCooldownMs) + mid-busy Playing flicker + post-DropSession flicker:
        #     Must NOT bounce back to Multiroom during busy OR after DropSession, and MUST still drop AirPlay!
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.token_mode = "hang"
        srv.fail_next_401 = True
        srv.player_started.clear()
        srv.player_release.clear()
        srv.put_calls.clear()
        drops_before = drop_count()
        select_sink("local_dac")
        assert srv.player_started.wait(timeout=5.0), "Hanging token request did not start"
        # Wait past dropCooldownMs (550ms) while still busy (< httpTimeoutMs=1400ms), then trigger Playing flicker
        time.sleep(0.65)
        still_busy = handoff_status()["busy"]
        set_airplay("Paused")
        time.sleep(0.05)
        set_airplay("Playing")
        time.sleep(0.1)
        bounced_during_busy = sink() == "SnapcastMultiroom"
        # Wait for httpTimeoutMs (1400ms) to trigger -> DropSession runs and restarts dropCooldown
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        # Flicker right after DropSession must ALSO be blocked by restarted dropCooldown
        set_airplay("Playing")
        time.sleep(0.15)
        bounced_after_drop = sink() == "SnapcastMultiroom"
        set_airplay("Stopped")
        srv.player_release.set()
        srv.token_mode = "ok"
        wait_for(lambda: not handoff_status()["airplayActive"])
        check(
            "10-http-timeout-drops-and-blocks-busy-and-post-drop-flickers",
            still_busy and not bounced_during_busy and not bounced_after_drop and drop_count() == drops_before + 1 and handoff_status()["lastError"] == "timeout",
            f"still_busy={still_busy} during={bounced_during_busy} after={bounced_after_drop} st={handoff_status()}",
        )

        # 11. 200 with is_playing=false, then 200 with active device already local -> drop-non-spotify (no PUT)
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.player_mode = "ok"
        srv.player_payload = {"is_playing": False, "device": {"id": "iphone-1", "name": "iPhone"}}
        srv.put_calls.clear()
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        ok_not_playing = handoff_status()["lastAction"] == "drop-non-spotify" and len(srv.put_calls) == 0

        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.player_payload = {"is_playing": True, "device": {"id": "pc-local-1", "name": "TestHost"}}
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        ok_already_local = handoff_status()["lastAction"] == "drop-non-spotify" and len(srv.put_calls) == 0
        check("11-200-not-playing-and-already-local-skip-transfer", ok_not_playing and ok_already_local, handoff_status())

        # 12. Device missing & PUT 500 error -> DropSession still ran, clean status
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.player_payload = {"is_playing": True, "device": {"id": "iphone-1", "name": "iPhone"}}
        saved_devices = list(srv.devices)
        srv.devices = [{"id": "iphone-1", "name": "iPhone", "is_restricted": False}]
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        ok_missing = handoff_status()["lastAction"] == "drop-device-missing"

        srv.devices = saved_devices
        srv.put_mode = "fail"
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        ok_put_fail = handoff_status()["lastAction"] == "drop-transfer-failed"
        srv.put_mode = "ok"
        check("12-device-missing-and-put-500", ok_missing and ok_put_fail, handoff_status())

        # 13. Mid-handoff switch back to Multiroom -> aborts stale handoff, NO DropSession, NO PUT
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        srv.put_calls.clear()
        drops_before = drop_count()
        select_sink("local_dac")
        assert srv.player_started.wait(timeout=5.0), "GET /v1/me/player did not start"
        select_sink("SnapcastMultiroom")
        srv.player_release.set()
        time.sleep(0.3)
        st = handoff_status()
        check(
            "13-mid-handoff-cancel-on-return-to-multiroom",
            drop_count() == drops_before and len(srv.put_calls) == 0 and not st["busy"] and st["airplayOwned"],
            f"drops={drop_count()} puts={srv.put_calls} st={st}",
        )

        # 14. Atomic os.replace() via save_credentials() + Paused AirPlay drop + rotate to ref-rotated-4
        srv.player_mode = "ok"
        srv.token_calls.clear()
        srv.put_calls.clear()
        srv.fail_next_401 = True
        srv.rotate_refresh_to = "ref-rotated-4"
        auth_mod.save_credentials(spotify_cfg, "test-cid", "ref-atomic-3", device_name="testhost")
        set_airplay("Paused")
        wait_for(lambda: handoff_status()["airplayActive"] and not handoff_status()["airplayPlaying"])
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "transferred")
        first_refresh = srv.token_calls[0].get("refresh_token", [""])[0] if srv.token_calls else ""
        second_refresh = srv.token_calls[-1].get("refresh_token", [""])[0] if len(srv.token_calls) >= 2 else ""
        wait_for(lambda: spotify_state.exists() and json.loads(spotify_state.read_text()).get("refresh_token") == "ref-rotated-4")
        check(
            "14-atomic-os-replace-and-paused-airplay-handoff",
            first_refresh == "ref-atomic-3" and second_refresh == "ref-rotated-4" and srv.put_calls == [{"device_ids": ["pc-local-1"], "play": True}],
            f"token_calls={srv.token_calls} puts={srv.put_calls}",
        )

        # 15. Hot-reload while default sink IS SnapcastMultiroom & ShairportSync is Playing:
        #     Verifies PipeWire hydration + teardown-safe Connections + persisted rotated token ("ref-rotated-4") loaded by stateFile!
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom")
        log_before = (work / "qs.log").read_text().count("Configuration Loaded")
        (root / "shell.qml").write_text(TEST_SHELL + "\n// hot-reload marker\n")
        wait_for(lambda: (work / "qs.log").read_text().count("Configuration Loaded") > log_before)
        wait_for(lambda: handoff_status()["multiroomActive"] and handoff_status()["airplayPlaying"])
        # Now leave Multiroom after hot-reload -> MUST still trigger DropSession + transfer using persisted ref-rotated-4!
        srv.token_calls.clear()
        srv.put_calls.clear()
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "transferred")
        reload_refresh = srv.token_calls[-1].get("refresh_token", [""])[0] if srv.token_calls else ""
        check(
            "15-hot-reload-on-multiroom-preserves-handoff-and-rotated-token",
            reload_refresh == "ref-rotated-4" and srv.put_calls == [{"device_ids": ["pc-local-1"], "play": True}],
            f"token_calls={srv.token_calls} puts={srv.put_calls}",
        )

        def make_local_spotify():
            set_airplay("Stopped")
            set_airplay_active(False)
            wait_for(lambda: not handoff_status()["airplayActive"] and not handoff_status()["airplayOwned"])
            set_spotify("Playing")
            wait_for(lambda: handoff_status()["localSpotifyActive"])

        # 16. Real-world Step 4 (shairport-sync 5.0.4 quirk!): ShairportSync enters MPRIS Playing FIRST (and stays
        #     stuck at Playing when iOS pauses & emits "Not Available"), desktop Spotify pauses, GET /v1/me/player =
        #     is_playing:false on iPhone with matching track -> MUST still send PUT /v1/me/player/play?device_id=iphone-1
        #     and switch sink to SnapcastMultiroom! Also verifies no duplicate HTTP on Stopped -> Paused after resume.
        time.sleep(0.55)
        select_sink("local_dac")
        set_airplay_title("Courez Courez")
        make_local_spotify()
        srv.play_calls.clear()
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "pc-local-1", "name": "TestHost"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom" and handoff_status()["airplayPlaying"])
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_spotify("Paused")
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "resumed-airplay")
        # Immediate disconnect/reconnect to Paused must NOT re-trigger (_airplayOwned=true, _localSpotifyActive=false)
        p_after_resume = srv.player_calls
        set_airplay("Stopped")
        wait_for(lambda: not handoff_status()["airplayActive"])
        set_airplay("Paused")
        time.sleep(0.45)
        check(
            "16-step4-shairport-playing-stuck-still-auto-resumes-once-and-switches-sink",
            srv.play_calls == [{"device_id": "iphone-1", "body": {}}]
            and srv.player_calls == p_after_resume
            and handoff_status()["airplayOwned"]
            and not handoff_status()["localSpotifyActive"]
            and sink() == "SnapcastMultiroom",
            f"play_calls={srv.play_calls} extra_player={srv.player_calls - p_after_resume} st={handoff_status()} sink={sink()}",
        )

        # 17. Manual pause on terrier (AirPlay NOT active, AND AirPlay Active=true but device is TestHost) -> ZERO PUT /play
        make_local_spotify()
        srv.play_calls.clear()
        set_spotify("Paused")
        time.sleep(1.0)
        ok_inactive = len(srv.play_calls) == 0

        make_local_spotify()
        set_airplay_active(True)
        srv.player_payload = {"is_playing": False, "device": {"id": "pc-local-1", "name": "TestHost"}}
        set_spotify("Paused")
        time.sleep(1.0)
        ok_local_dev = len(srv.play_calls) == 0
        check(
            "17-manual-local-pause-does-not-auto-resume",
            ok_inactive and ok_local_dev,
            f"play_calls={srv.play_calls} inactive={ok_inactive} local_dev={ok_local_dev}",
        )

        # 18. Delayed iOS pause (1st GET /v1/me/player still sees is_playing:true, 2nd sees is_playing:false) -> caught by retry!
        make_local_spotify()
        srv.play_calls.clear()
        srv.player_calls = 0
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        set_spotify("Paused")
        wait_for(lambda: srv.player_calls >= 1)
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        wait_for(lambda: not handoff_status()["busy"] and len(srv.play_calls) == 1)
        check(
            "18-step4-delayed-ios-pause-caught-by-retry",
            srv.play_calls == [{"device_id": "iphone-1", "body": {}}] and handoff_status()["lastAction"] == "resumed-airplay",
            f"play_calls={srv.play_calls} player_calls={srv.player_calls} st={handoff_status()}",
        )

        # 19. CRITICAL 11:37 regression — Spotify desktop MIRRORS iPhone playback over MPRIS (`Playing`/`Paused`)!
        #     Repeated manual Pause/Play/Pause on iPhone (both within and after `airplayReleaseMs`, even if Spotify
        #     MPRIS flickers `Playing` right before `ShairportSync`) MUST NEVER auto-resume (0 PUT /play, 0 GET /player)!
        srv.play_calls.clear()
        p_before = srv.player_calls
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        # Mirror iPhone Playing in desktop Spotify MPRIS (just like real Linux Spotify client at 11:37:07!)
        set_airplay("Playing")
        set_spotify("Playing")
        time.sleep(0.15)
        # Pause #1 on iPhone -> desktop Spotify mirrors Paused, ShairportSync drops to Stopped with Active=true
        set_spotify("Paused")
        set_airplay("Stopped")
        set_airplay_active(True)
        time.sleep(0.55)
        ok_pause1 = len(srv.play_calls) == 0 and srv.player_calls == p_before

        # Resume on iPhone within airplayReleaseMs, then Pause #2 -> MUST NOT auto-resume!
        set_airplay("Playing")
        set_spotify("Playing")
        time.sleep(0.15)
        set_spotify("Paused")
        set_airplay("Stopped")
        set_airplay_active(True)
        time.sleep(0.55)
        ok_pause2 = len(srv.play_calls) == 0 and srv.player_calls == p_before

        # Wait past airplayReleaseMs (airplayOwned -> false), then user hits Play on iPhone where desktop
        # Spotify mirrors Playing 30ms BEFORE ShairportSync (< localConfirmMs=80ms!), then Pause #3!
        set_airplay_active(False)
        wait_for(lambda: not handoff_status()["airplayOwned"])
        set_spotify("Playing")
        time.sleep(0.03)
        set_airplay("Playing")
        time.sleep(0.15)
        set_spotify("Paused")
        set_airplay("Stopped")
        set_airplay_active(True)
        time.sleep(0.55)
        ok_pause3 = len(srv.play_calls) == 0 and srv.player_calls == p_before
        check(
            "19-manual-pause-with-spotify-mpris-mirroring-never-loops",
            ok_pause1 and ok_pause2 and ok_pause3,
            f"p1={ok_pause1} p2={ok_pause2} p3={ok_pause3} play_calls={srv.play_calls} extra_player={srv.player_calls - p_before} st={handoff_status()}",
        )

        # 20. Non-Spotify AirPlay title mismatch (via onTrackTitleChanged + cached _lastAirplayTitle even after
        #     ShairportSync drops to Stopped with Active=true, AND short substring "You" must not match "YouTube") -> ZERO PUT /play;
        #     then after Active=false clears stale cache, a later local-Spotify -> AirPlay resume succeeds!
        set_airplay_title("")
        make_local_spotify()
        srv.play_calls.clear()
        p_before = srv.player_calls
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "You"},
        }
        set_airplay("Playing")
        wait_for(lambda: handoff_status()["airplayPlaying"])
        set_airplay_title("YouTube Tech Talk")
        time.sleep(0.05)
        set_airplay("Stopped")
        set_airplay_active(True)
        wait_for(lambda: not handoff_status()["airplayActive"])
        set_spotify("Paused")
        wait_for(lambda: srv.player_calls > p_before and not handoff_status()["busy"])
        time.sleep(0.3)
        ok_mismatch_cached = srv.player_calls > p_before and len(srv.play_calls) == 0

        # Clear cache via airplayReleaseMs + Active=false, then verify stale "YouTube Tech Talk" does NOT block next session!
        make_local_spotify()
        srv.play_calls.clear()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay_active(True)
        set_spotify("Paused")
        wait_for(lambda: not handoff_status()["busy"] and len(srv.play_calls) == 1)
        ok_cache_cleared = srv.play_calls == [{"device_id": "iphone-1", "body": {}}]
        check(
            "20-title-mismatch-cached-blocks-and-clears-on-inactive",
            ok_mismatch_cached and ok_cache_cleared,
            f"mismatch={ok_mismatch_cached} cleared={ok_cache_cleared} play_calls={srv.play_calls}",
        )

        # 21. `airplayJustConnected` Order-2 path (desktop Spotify stopped 1s ago, then user picks AirPlay Multiroom)
        set_airplay_title("Courez Courez")
        make_local_spotify()
        set_spotify("Paused")
        time.sleep(1.0)  # initial localSpJustPaused checks finish with Active=false (0 HTTP)
        srv.play_calls.clear()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        wait_for(lambda: not handoff_status()["busy"] and len(srv.play_calls) == 1)
        check(
            "21-order2-airplay-connect-after-local-stop-auto-resumes",
            srv.play_calls == [{"device_id": "iphone-1", "body": {}}] and handoff_status()["lastAction"] == "resumed-airplay",
            f"play_calls={srv.play_calls} st={handoff_status()}",
        )

        # 22. In-flight Step 4 sink-switch races:
        #     (a) Leaving Multiroom while Step 4 HTTP is in flight (MPRIS Stopped) MUST abort Step 4 & stay on local_dac.
        #     (b) Manually clicking Multiroom from local_dac while Step 4 HTTP is in flight MUST NOT cancel Step 4.
        select_sink("SnapcastMultiroom")
        make_local_spotify()
        srv.play_calls.clear()
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay_active(True)
        set_spotify("Paused")
        assert srv.player_started.wait(timeout=5.0), "Step 4 GET /v1/me/player did not start (22a)"
        select_sink("local_dac")
        srv.player_release.set()
        time.sleep(0.35)
        ok_abort_leave = sink() == "local_dac" and len(srv.play_calls) == 0 and not handoff_status()["busy"]

        #     (b) From local_dac, start Step 4, then manually select SnapcastMultiroom while in flight -> still resumes!
        set_spotify("Playing")
        wait_for(lambda: handoff_status()["localSpotifyActive"])
        srv.play_calls.clear()
        srv.player_started.clear()
        srv.player_release.clear()
        set_spotify("Paused")
        assert srv.player_started.wait(timeout=5.0), "Step 4 GET /v1/me/player did not start (22b)"
        select_sink("SnapcastMultiroom")
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and len(srv.play_calls) == 1)
        srv.player_mode = "ok"
        ok_keep_on_multi = handoff_status()["lastAction"] == "resumed-airplay" and len(srv.play_calls) == 1
        check(
            "22-step4-in-flight-sink-switch-races",
            ok_abort_leave and ok_keep_on_multi,
            f"abort_leave={ok_abort_leave} keep_multi={ok_keep_on_multi} sink={sink()} play_calls={srv.play_calls} st={handoff_status()}",
        )

        # 23. Exact real-world 11:20 trace + local-resume abort:
        #     (a) ShairportSync enters Playing ("Courez Courez • Orelsan"), attempt #1 sees TestHost playing,
        #         desktop Spotify pauses, attempt #2 starts GET /v1/me/player, AND ShairportSync drops to
        #         MPRIS Stopped mid-flight while Active stays true -> MUST NOT abort, MUST match substring
        #         title and send PUT /v1/me/player/play?device_id=iphone-1!
        #     (b) Desktop Spotify resuming (!wasSpPlaying && spPlaying) mid-flight MUST abort Step 4 (0 PUT /play).
        set_airplay_title("Courez Courez • Orelsan")
        make_local_spotify()
        srv.play_calls.clear()
        srv.player_calls = 0
        srv.player_mode = "ok"
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "pc-local-1", "name": "TestHost"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        wait_for(lambda: srv.player_calls >= 1)
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_spotify("Paused")
        assert srv.player_started.wait(timeout=5.0), "Step 4 attempt #2 GET /v1/me/player did not start (23a)"
        # AirPlay 2 pause -> ShairportSync emits MPRIS Stopped while Active stays true for active_state_timeout!
        set_airplay("Stopped")
        set_airplay_active(True)
        wait_for(lambda: not handoff_status()["airplayActive"])
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and len(srv.play_calls) == 1)
        ok_survives_mpris_stopped = (
            srv.play_calls == [{"device_id": "iphone-1", "body": {}}]
            and handoff_status()["lastAction"] == "resumed-airplay"
        )

        #     (b) Desktop Spotify resuming mid-flight MUST abort Step 4!
        make_local_spotify()
        srv.play_calls.clear()
        srv.player_started.clear()
        srv.player_release.clear()
        set_airplay("Paused")
        wait_for(lambda: handoff_status()["airplayActive"])
        set_spotify("Paused")
        assert srv.player_started.wait(timeout=5.0), "Step 4 GET /v1/me/player did not start (23b)"
        set_spotify("Playing")
        wait_for(lambda: not handoff_status()["busy"])
        srv.player_release.set()
        time.sleep(0.3)
        srv.player_mode = "ok"
        ok_abort_sp_resume = len(srv.play_calls) == 0 and not handoff_status()["busy"]
        check(
            "23-step4-survives-mpris-stopped-on-pause-and-aborts-on-local-resume",
            ok_survives_mpris_stopped and ok_abort_sp_resume,
            f"survives_stopped={ok_survives_mpris_stopped} sp_resume={ok_abort_sp_resume} play_calls={srv.play_calls}",
        )

        # 24. Adversarial Critical #1 (no permanent _airplayOwned wedge when airplayReleaseTimer expires during
        #     in-flight Step 4 followed by abort OR token 500) + Critical #2 (manual pause within retry window when
        #     AirPlay + iPhone already confirmed playing -> 0 PUT /play)!
        make_local_spotify()
        set_airplay_title("Courez Courez")
        srv.play_calls.clear()
        srv.player_calls = 0
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        wait_for(lambda: srv.player_calls >= 1 and not handoff_status()["busy"])
        # User manually pauses iPhone right after Step 4 confirmed playing on remote -> MUST NOT auto-resume!
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_spotify("Paused")
        set_airplay("Stopped")
        set_airplay_active(True)
        time.sleep(0.55)
        ok_early_manual_pause = len(srv.play_calls) == 0

        # Critical #1a: airplayReleaseTimer (350ms) expires while Step 4 GET is held, then aborted by desktop Play ->
        # _airplayOwned MUST NOT stay wedged true!
        make_local_spotify()
        srv.play_calls.clear()
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        set_spotify("Paused")
        assert srv.player_started.wait(timeout=5.0), "Step 4 GET did not start (24a)"
        set_airplay("Stopped")
        set_airplay_active(True)
        time.sleep(0.45)  # past airplayReleaseMs=350ms while _busyKind=="airplay"
        set_spotify("Playing")
        wait_for(lambda: not handoff_status()["busy"])
        srv.player_release.set()
        srv.player_mode = "ok"
        wait_for(lambda: not handoff_status()["airplayOwned"] and handoff_status()["localSpotifyActive"])
        ok_no_wedge_abort = not handoff_status()["airplayOwned"] and handoff_status()["localSpotifyActive"]

        # Critical #1b: token 500 held PAST airplayReleaseMs while airplayActive==false -> _airplayOwned MUST NOT wedge!
        make_local_spotify()
        srv.token_mode = "hold_fail"
        srv.fail_next_401 = True
        srv.player_started.clear()
        srv.player_release.clear()
        set_airplay("Playing")
        set_spotify("Paused")
        assert srv.player_started.wait(timeout=5.0), "Step 4 token_mode=hold_fail did not start (24b)"
        set_airplay("Stopped")
        set_airplay_active(True)
        time.sleep(0.45)  # past airplayReleaseMs=350ms while token refresh is in flight!
        srv.player_release.set()
        wait_for(lambda: handoff_status()["lastError"] == "token-http-500" and not handoff_status()["busy"])
        srv.token_mode = "ok"
        wait_for(lambda: not handoff_status()["airplayOwned"])
        ok_no_wedge_tok_err = not handoff_status()["airplayOwned"]
        check(
            "24-early-manual-pause-and-no-airplay-owned-wedge",
            ok_early_manual_pause and ok_no_wedge_abort and ok_no_wedge_tok_err,
            f"early_pause={ok_early_manual_pause} abort={ok_no_wedge_abort} tok_err={ok_no_wedge_tok_err} st={handoff_status()}",
        )

        # 25. Critical #3B: Step 2 with non-Spotify AirPlay ("YouTube Tech Talk") while Spotify plays on 3rd device
        #     (SHIELD) -> drops AirPlay (`drop-non-spotify`), ZERO PUT /v1/me/player (must NOT steal from SHIELD)!
        set_airplay_title("YouTube Tech Talk")
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom" and handoff_status()["airplayPlaying"])
        srv.put_calls.clear()
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "shield-1", "name": "SHIELD"},
            "item": {"name": "Courez Courez"},
        }
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"])
        check(
            "25-step2-non-spotify-airplay-does-not-steal-3rd-device-spotify",
            len(srv.put_calls) == 0 and handoff_status()["lastAction"] == "drop-non-spotify",
            f"puts={srv.put_calls} st={handoff_status()}",
        )

        # 26. Step 4 PUT /v1/me/player/play 401 retry + 500 error handling
        time.sleep(0.55)
        set_airplay_title("Courez Courez")
        make_local_spotify()
        srv.play_calls.clear()
        srv.fail_next_put_401 = True
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        set_spotify("Paused")
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "resumed-airplay")
        ok_play_401_retry = len(srv.play_calls) == 2

        make_local_spotify()
        srv.play_calls.clear()
        srv.put_mode = "fail"
        set_airplay("Playing")
        set_spotify("Paused")
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastError"] == "resume-http-500")
        srv.put_mode = "ok"
        ok_play_500 = handoff_status()["lastError"] == "resume-http-500"
        check(
            "26-step4-play-401-retry-and-500-error",
            ok_play_401_retry and ok_play_500,
            f"retry401={ok_play_401_retry} err500={ok_play_500} play_calls={srv.play_calls} st={handoff_status()}",
        )

        # 27. Step 2 drops paused AirPlay session within airplayOwned window + "Not Available" title placeholder ignored
        make_local_spotify()
        set_airplay_title("Not Available")
        srv.play_calls.clear()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone"},
            "item": {"name": "Courez Courez"},
        }
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom" and handoff_status()["airplayPlaying"])
        set_spotify("Paused")
        wait_for(lambda: len(srv.play_calls) >= 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "resumed-airplay")
        ok_not_avail_title = len(srv.play_calls) == 1

        # AirPlay pauses (MPRIS Stopped) while still _airplayOwned -> leaving Multiroom MUST still drop AirPlay!
        set_airplay("Stopped")
        wait_for(lambda: not handoff_status()["airplayActive"] and handoff_status()["airplayOwned"])
        drops_before = drop_count()
        select_sink("local_dac")
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["airplayOwned"])
        ok_drop_paused_owned = drop_count() == drops_before + 1
        check(
            "27-not-available-title-and-step2-drops-paused-owned-airplay",
            ok_not_avail_title and ok_drop_paused_owned,
            f"not_avail={ok_not_avail_title} drop_paused={ok_drop_paused_owned} drops={drop_count()}",
        )

        # 28. Real ShairportSync D-Bus unregister/re-register (simulates real systemd restart) + hot-reload with active XHR/timers!
        time.sleep(0.6)
        sps_proc_old = next(p for p in procs if p.args and str(sps_script) in str(p.args))
        stop_proc(sps_proc_old)
        wait_for(lambda: "org.gnome.ShairportSync" not in run("busctl", "--user", "list", env=env))
        sps_new = spawn(["python3", str(sps_script), str(event_log)], "shairport-restarted", env)
        wait_for(lambda: "org.gnome.ShairportSync" in run("busctl", "--user", "list", env=env))
        time.sleep(0.15)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom" and handoff_status()["airplayPlaying"])
        ok_rebind = sink() == "SnapcastMultiroom"

        # Hot-reload while GET /v1/me/player is held in-flight (Component.onDestruction cleans XHR + all timers cleanly!)
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        srv.put_calls.clear()
        drops_before = drop_count()
        select_sink("local_dac")
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start before hot-reload (28)"
        log_before = (work / "qs.log").read_text().count("Configuration Loaded")
        (root / "shell.qml").write_text(TEST_SHELL + "\n// hot-reload active-xhr marker\n")
        wait_for(lambda: (work / "qs.log").read_text().count("Configuration Loaded") > log_before)
        srv.player_release.set()
        srv.player_mode = "ok"
        time.sleep(0.3)
        ok_reload_abort = drop_count() == drops_before and len(srv.put_calls) == 0
        check(
            "28-shairport-dbus-restart-rebind-and-hot-reload-active-xhr-teardown",
            ok_rebind and ok_reload_abort,
            f"rebind={ok_rebind} reload_abort={ok_reload_abort} drops={drop_count()} puts={srv.put_calls}",
        )

        # 29. Media bar/key control during AirPlay 2 (ShairportSync Playing/Paused, Spotify MPRIS Paused/desynced)
        set_spotify("Paused")
        set_airplay("Playing")
        set_airplay_title("Mezzanine")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        srv.player_mode = "ok"
        srv.put_mode = "ok"
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        srv.pause_calls.clear()
        srv.play_calls.clear()
        srv.next_calls.clear()
        srv.prev_calls.clear()
        srv.player_queries.clear()
        drops_before = drop_count()
        toks_before = len(srv.token_calls)

        # (a) Pause via `media playPause` (with 401 retry on PUT /pause, strict count == 2 + token refresh)
        srv.fail_next_put_401 = True
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-pause", timeout=5)
        ok_pause_api = (
            len(srv.pause_calls) == 2
            and len(srv.token_calls) == toks_before + 2  # 1 initial post-hot-reload (test 28) + 1 on 401 retry
            and srv.pause_calls[-1]["device_id"] == "iphone-1"
            and srv.pause_calls[-1]["has_cl"] is True
            and srv.player_queries[-1] == "track,episode"
            and drop_count() == drops_before
        )
        # Simulate iPhone pausing -> ShairportSync goes Stopped (while Active=true); Step 4 must NOT re-resume!
        set_airplay_active(True)
        set_airplay("Stopped")
        time.sleep(0.35)
        set_airplay_active(False)
        ok_no_resume_after_pause = len(srv.play_calls) == 0 and not handoff_status()["busy"]
        check(
            "29a-media-pause-controls-airplay-spotify-without-drop-or-resume",
            ok_pause_api and ok_no_resume_after_pause,
            f"pause_calls={srv.pause_calls} toks={len(srv.token_calls)}/{toks_before} queries={srv.player_queries[-2:]} play_calls={srv.play_calls} drops={drop_count()}/{drops_before} st={handoff_status()}",
        )

        # (b) Next / Previous via `media next` / `media previous` (including 401 retry on POST /next & GET /me/player)
        set_airplay("Playing")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        toks_before = len(srv.token_calls)
        srv.fail_next_put_401 = True
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-next", timeout=5)
        srv.fail_next_401 = True
        run("qs", "ipc", "--pid", pid, "call", "media", "previous", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-previous", timeout=5)
        check(
            "29b-media-next-previous-control-airplay-spotify-with-401-retries",
            len(srv.next_calls) == 2
            and srv.next_calls[-1]["device_id"] == "iphone-1"
            and srv.next_calls[-1]["has_cl"] is True
            and len(srv.prev_calls) == 1
            and srv.prev_calls[0]["device_id"] == "iphone-1"
            and srv.prev_calls[0]["has_cl"] is True
            and len(srv.token_calls) == toks_before + 2
            and drop_count() == drops_before,
            f"next={srv.next_calls} prev={srv.prev_calls} toks={len(srv.token_calls)}/{toks_before} drops={drop_count()}/{drops_before}",
        )

        # (c) Non-Spotify AirPlay (204): next skips without dropping; pause falls back to dropping AirPlay
        srv.player_mode = "empty"
        srv.next_calls.clear()
        srv.pause_calls.clear()
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_next_no_drop = drop_count() == drops_before and len(srv.next_calls) == 0
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-drop", timeout=5)
        check(
            "29c-media-control-non-spotify-next-skips-pause-drops",
            ok_next_no_drop and drop_count() == drops_before + 1 and len(srv.pause_calls) == 0,
            f"next_no_drop={ok_next_no_drop} drops={drop_count()}/{drops_before} pause={srv.pause_calls} st={handoff_status()}",
        )

        # (d) Spotify API 500 on PUT /pause -> falls back to dropping AirPlay with pause-http-500 & 1 pause attempt
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        srv.player_mode = "ok"
        srv.put_mode = "fail"
        srv.pause_calls.clear()
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"], timeout=5)
        srv.put_mode = "ok"
        st_d = handoff_status()
        check(
            "29d-media-pause-api-error-falls-back-to-drop",
            drop_count() == drops_before + 1 and len(srv.pause_calls) == 1 and st_d["lastAction"] == "control-drop" and st_d["lastError"] == "pause-http-500",
            f"drops={drop_count()}/{drops_before} pause={srv.pause_calls} st={st_d}",
        )

        # (e) Unconfigured (missing spotify.json): pause falls back to drop with 0 HTTP calls; next skips with 0 drops
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        saved_cfg = spotify_cfg.read_text()
        spotify_cfg.unlink()
        toks_before = len(srv.token_calls)
        pcalls_before = srv.player_calls
        srv.pause_calls.clear()
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_unconf_next = drop_count() == drops_before and not handoff_status()["configured"]
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-drop", timeout=5)
        st_e = handoff_status()
        spotify_cfg.write_text(saved_cfg)
        check(
            "29e-media-pause-unconfigured-falls-back-to-drop-zero-http",
            ok_unconf_next
            and drop_count() == drops_before + 1
            and not st_e["configured"]
            and st_e["lastError"] == ""
            and len(srv.token_calls) == toks_before
            and srv.player_calls == pcalls_before
            and len(srv.pause_calls) == 0,
            f"unconf_next={ok_unconf_next} drops={drop_count()}/{drops_before} toks={len(srv.token_calls)}/{toks_before} pcalls={srv.player_calls}/{pcalls_before} st={st_e}",
        )

        # (f) Rapid double-press: double-Previous queues both; double-Pause deduplicates (0 drops); Pause preempts held Next
        time.sleep(0.55)
        set_airplay("Playing")
        set_airplay_title("Mezzanine")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        srv.prev_calls.clear()
        srv.next_calls.clear()
        srv.pause_calls.clear()
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "previous", env=env)
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start (29f-prev)"
        run("qs", "ipc", "--pid", pid, "call", "media", "previous", env=env)
        time.sleep(0.1)
        srv.player_mode = "ok"
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and len(srv.prev_calls) == 2, timeout=5)
        ok_double_prev = len(srv.prev_calls) == 2 and drop_count() == drops_before

        # Double-Pause dedup: 2nd Pause while 1st Pause is in flight -> only 1 PUT /pause and 0 drops
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start (29f-pause)"
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        time.sleep(0.1)
        srv.player_mode = "ok"
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and len(srv.pause_calls) == 1, timeout=5)
        time.sleep(0.2)
        ok_double_pause = len(srv.pause_calls) == 1 and drop_count() == drops_before

        # Pause preempts held Next -> Next aborted (0 POST /next), Pause runs (1 PUT /pause)
        srv.pause_calls.clear()
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start (29f-next)"
        srv.player_mode = "ok"
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-pause", timeout=5)
        ok_pause_preempts = len(srv.next_calls) == 0 and len(srv.pause_calls) == 1 and drop_count() == drops_before
        check(
            "29f-rapid-double-press-queue-dedup-and-pause-preemption",
            ok_double_prev and ok_double_pause and ok_pause_preempts,
            f"double_prev={ok_double_prev}({len(srv.prev_calls)}) double_pause={ok_double_pause}({len(srv.pause_calls)}) preempt={ok_pause_preempts}(next={len(srv.next_calls)} pause={len(srv.pause_calls)}) drops={drop_count()}/{drops_before}",
        )

        # (g) AirPlay 2 ~2 s metadata lag right after Next: Spotify immediately moves to "Risingson" while ShairportSync
        #     still shows "Mezzanine" -> follow-up Next & Pause still target iphone-1 without false mismatch/drop!
        srv.next_calls.clear()
        srv.pause_calls.clear()
        drops_before = drop_count()
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 1, timeout=5)
        # Spotify API updates immediately to "Risingson", while ShairportSync MPRIS trackTitle lags at "Mezzanine"
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Risingson"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 2, timeout=5)
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.pause_calls) == 1, timeout=5)
        check(
            "29g-post-skip-airplay-metadata-lag-tolerated-for-same-device",
            len(srv.next_calls) == 2 and len(srv.pause_calls) == 1 and drop_count() == drops_before and handoff_status()["lastAction"] == "airplay-pause",
            f"next={len(srv.next_calls)} pause={len(srv.pause_calls)} drops={drop_count()}/{drops_before} st={handoff_status()}",
        )

        # (h) controlAirplay("play") when ShairportSync is Paused (transition Playing -> Paused keeps Media.recent):
        #     is_playing=false -> PUT /play {}; is_playing=true -> early airplay-play (0 PUT); 204 -> control-skip (0 drop)
        set_airplay("Playing")
        set_airplay_title("Risingson")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        set_airplay("Paused")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync" and not handoff_status()["airplayPlaying"])
        srv.play_calls.clear()
        drops_before = drop_count()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Risingson"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-play", timeout=5)
        ok_play_put = srv.play_calls == [{"device_id": "iphone-1", "body": {}}]
        srv.play_calls.clear()
        srv.player_payload["is_playing"] = True
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-play", timeout=5)
        ok_play_already = len(srv.play_calls) == 0
        srv.player_mode = "empty"
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        srv.player_mode = "ok"
        check(
            "29h-media-play-on-paused-shairport",
            ok_play_put and ok_play_already and drop_count() == drops_before,
            f"put={ok_play_put} already={ok_play_already} drops={drop_count()}/{drops_before} st={handoff_status()}",
        )

        # (i) Title mismatch (3rd device SHIELD) & local device (!isRemote) guards:
        #     next skips without touching 3rd/local device; pause drops AirPlay with 0 PUT /pause!
        set_airplay("Stopped")
        time.sleep(0.1)
        set_airplay("Playing")
        set_airplay_title("YouTube Tech Talk")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        srv.next_calls.clear()
        srv.pause_calls.clear()
        drops_before = drop_count()
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "shield-1", "name": "SHIELD", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_mismatch_next = len(srv.next_calls) == 0 and drop_count() == drops_before
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-drop", timeout=5)
        ok_mismatch_pause = len(srv.pause_calls) == 0 and drop_count() == drops_before + 1

        # Local device (!isRemote): Spotify active on TestHost -> pause drops AirPlay without pausing local Spotify
        time.sleep(0.55)
        set_airplay("Playing")
        set_airplay_title("Mezzanine")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "pc-local-1", "name": "TestHost", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-drop", timeout=5)
        ok_local_guard = len(srv.pause_calls) == 0 and drop_count() == drops_before + 1
        check(
            "29i-title-mismatch-and-local-device-guards-on-control",
            ok_mismatch_next and ok_mismatch_pause and ok_local_guard,
            f"mm_next={ok_mismatch_next} mm_pause={ok_mismatch_pause} local={ok_local_guard} pause={srv.pause_calls} next={srv.next_calls}",
        )

        # (j) Leaving Multiroom aborts in-flight control & transitions to local handoff; control during local handoff is ignored
        time.sleep(0.55)
        set_airplay("Playing")
        set_airplay_title("Mezzanine")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        srv.next_calls.clear()
        srv.put_calls.clear()
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start (29j-control)"
        # Switch to local_dac while control is in flight -> aborts control, starts local handoff (also held on GET)
        srv.player_started.clear()
        select_sink("local_dac")
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "transferred", timeout=5)
        ok_sink_aborts_control = len(srv.next_calls) == 0 and drop_count() == drops_before + 1 and len(srv.put_calls) == 1

        # Now test control ignored while `_busyKind === "local"` is in flight
        time.sleep(0.55)
        set_airplay("Playing")
        wait_for(lambda: sink() == "SnapcastMultiroom" and handoff_status()["airplayPlaying"])
        srv.put_calls.clear()
        srv.pause_calls.clear()
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        select_sink("local_dac")
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start (29j-local)"
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        time.sleep(0.1)
        srv.player_mode = "ok"
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "transferred", timeout=5)
        ok_local_blocks_control = len(srv.put_calls) == 1 and len(srv.pause_calls) == 0 and len(srv.next_calls) == 0
        check(
            "29j-control-vs-local-handoff-preemption-and-isolation",
            ok_sink_aborts_control and ok_local_blocks_control,
            f"abort_ctrl={ok_sink_aborts_control} local_blocks={ok_local_blocks_control} next={srv.next_calls} pause={srv.pause_calls} put={srv.put_calls}",
        )

        # (k) Clicking Pause cancels an in-flight Step 4 resume & airplayReleaseTimer expiring mid-control doesn't wedge _airplayOwned
        time.sleep(0.55)
        set_spotify("Playing")
        wait_for(lambda: handoff_status()["localSpotifyActive"])
        srv.play_calls.clear()
        srv.pause_calls.clear()
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        set_airplay("Playing")
        set_spotify("Paused")
        # Step 4 resume starts and holds on GET /me/player; user clicks Pause immediately!
        assert srv.player_started.wait(timeout=5.0), "Held Step 4 GET did not start (29k)"
        srv.player_mode = "ok"
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-pause", timeout=5)
        set_airplay_active(True)
        set_airplay("Stopped")
        time.sleep(0.35)
        set_airplay_active(False)
        ok_cancel_step4 = len(srv.play_calls) == 0 and len(srv.pause_calls) == 1

        # airplayReleaseTimer expires while control is held -> releases _airplayOwned cleanly after control finishes!
        set_airplay("Playing")
        wait_for(lambda: handoff_status()["airplayOwned"])
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start (29k-release)"
        set_airplay("Stopped")
        time.sleep(0.75)  # > airplayReleaseMs (350 ms) while control is still held
        srv.player_mode = "ok"
        srv.player_release.set()
        wait_for(lambda: not handoff_status()["busy"], timeout=5)
        wait_for(lambda: not handoff_status()["airplayOwned"], timeout=3)
        ok_no_wedge = not handoff_status()["airplayOwned"]
        check(
            "29k-pause-cancels-step4-and-mid-control-release-no-wedge",
            ok_cancel_step4 and ok_no_wedge,
            f"cancel_step4={ok_cancel_step4}(play={srv.play_calls} pause={srv.pause_calls}) no_wedge={ok_no_wedge}",
        )

        # (l) Double-401 exhaustion doesn't loop; non-pause actions during dropProc.running are ignored cleanly
        set_airplay("Playing")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        srv.always_401 = True
        srv.next_calls.clear()
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        st_401 = handoff_status()
        srv.always_401 = False
        ok_401 = (
            st_401["lastAction"] == "control-skip"
            and st_401["lastError"] == "player-http-401"
            and drop_count() == drops_before
            and len(srv.next_calls) == 0
        )

        # Hold dropProc (triggered via non-Spotify 204 pause) and send media next + playPause -> 0 extra HTTP & 1 drop only
        srv.player_mode = "empty"
        drop_started.unlink(missing_ok=True)
        drop_hold.write_text("1")
        drops_before = drop_count()
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: drop_started.exists(), timeout=5)
        srv.player_mode = "ok"
        pcalls_before = srv.player_calls
        srv.next_calls.clear()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        time.sleep(0.15)
        drop_hold.unlink(missing_ok=True)
        wait_for(lambda: drop_count() == drops_before + 1, timeout=5)
        time.sleep(0.15)
        ok_drop_blocks_control = (
            srv.player_calls == pcalls_before
            and len(srv.next_calls) == 0
            and drop_count() == drops_before + 1
        )
        check(
            "29l-double-401-exhaustion-and-drop-running-blocks-control",
            ok_401 and ok_drop_blocks_control,
            f"ok_401={ok_401}({st_401}) drop_blocks={ok_drop_blocks_control}(pcalls={srv.player_calls}/{pcalls_before} next={srv.next_calls} drops={drop_count()}/{drops_before})",
        )

        # (m) REV-10: controlAirplay("play") while already playing MUST NOT grant skip-grace to a different AirPlay content!
        time.sleep(0.55)
        set_airplay("Playing")
        set_airplay_title("Mezzanine")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        set_airplay("Paused")
        wait_for(lambda: not handoff_status()["airplayPlaying"])
        srv.player_mode = "ok"
        srv.put_mode = "ok"
        srv.next_calls.clear()
        srv.pause_calls.clear()
        srv.play_calls.clear()
        drops_before = drop_count()
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        # Play request confirms iphone-1 is already playing (early return airplay-play).
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-play", timeout=5)
        # Immediately switch AirPlay to a video (incompatible title) within the 5 s window!
        set_airplay("Playing")
        set_airplay_title("YouTube Tech Talk")
        wait_for(lambda: handoff_status()["airplayPlaying"])
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_play_no_grace_next = len(srv.next_calls) == 0 and drop_count() == drops_before
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: drop_count() == drops_before + 1 and not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-drop", timeout=5)
        ok_play_no_grace_pause = len(srv.pause_calls) == 0 and drop_count() == drops_before + 1
        check(
            "29m-rev10-play-when-already-playing-grants-no-skip-grace",
            ok_play_no_grace_next and ok_play_no_grace_pause,
            f"next_ok={ok_play_no_grace_next} pause_ok={ok_play_no_grace_pause} next={srv.next_calls} pause={srv.pause_calls} drops={drop_count()}/{drops_before}",
        )

        # (n) REV-10: PUT /play resume AND failed POST /next (HTTP 500) MUST NOT open skip-grace!
        time.sleep(0.55)
        set_airplay("Playing")
        set_airplay_title("Mezzanine")
        wait_for(lambda: run("qs", "ipc", "--pid", pid, "call", "bench", "mediaPlayer", env=env) == "org.mpris.MediaPlayer2.ShairportSync")
        set_airplay("Paused")
        wait_for(lambda: not handoff_status()["airplayPlaying"])
        srv.play_calls.clear()
        srv.next_calls.clear()
        drops_before = drop_count()
        srv.player_payload = {
            "is_playing": False,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-play", timeout=5)
        assert len(srv.play_calls) == 1
        srv.player_payload["is_playing"] = True
        set_airplay("Playing")
        set_airplay_title("Different Video Clip")
        wait_for(lambda: handoff_status()["airplayPlaying"])
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_resume_play_no_grace = len(srv.next_calls) == 0 and drop_count() == drops_before

        # Failed POST /next (HTTP 500) must NOT open skip-grace either.
        set_airplay_title("Mezzanine")
        srv.put_mode = "fail"
        srv.next_calls.clear()
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        srv.put_mode = "ok"
        assert len(srv.next_calls) == 1 and handoff_status()["lastError"] == "next-http-500"
        srv.next_calls.clear()
        srv.player_payload["item"] = {"name": "Risingson"}
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_failed_next_no_grace = len(srv.next_calls) == 0 and drop_count() == drops_before
        # Successful pause must NOT open skip-grace either.
        set_airplay_title("Risingson")
        srv.pause_calls.clear()
        srv.next_calls.clear()
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "airplay-pause", timeout=5)
        assert len(srv.pause_calls) == 1
        set_airplay_title("Podcast Episode")
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_pause_no_grace = len(srv.next_calls) == 0 and drop_count() == drops_before
        check(
            "29n-rev10-resumed-play-pause-and-failed-next-grant-no-skip-grace",
            ok_resume_play_no_grace and ok_failed_next_no_grace and ok_pause_no_grace,
            f"resume_play={ok_resume_play_no_grace} failed_next={ok_failed_next_no_grace} pause={ok_pause_no_grace} next={srv.next_calls}",
        )

        # (o) REV-10: incompatible title switch, device switch, session restart, and grace expiry cancel skip-grace,
        #     while rapid double-skip with intermediate lagging title and follow-up pause remain allowed!
        srv.next_calls.clear()
        srv.pause_calls.clear()
        drops_before = drop_count()
        set_airplay_title("Mezzanine")
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Mezzanine"},
        }
        # (o1) Rapid double-skip + intermediate title lag ("Risingson" while Spotify already moved to "Angel") + pause
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 1, timeout=5)
        srv.player_payload["item"] = {"name": "Risingson"}
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 2, timeout=5)
        srv.player_payload["item"] = {"name": "Angel"}
        set_airplay_title("Risingson")  # delayed intermediate track from skip #1 arrives!
        time.sleep(0.08)
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 3, timeout=5)
        srv.player_payload["item"] = {"name": "Teardrop"}
        run("qs", "ipc", "--pid", pid, "call", "media", "playPause", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.pause_calls) == 1, timeout=5)
        ok_double_skip_and_pause = len(srv.next_calls) == 3 and len(srv.pause_calls) == 1 and drop_count() == drops_before

        # (o1b) previous ALSO opens skip-grace (follow-up previous during metadata lag succeeds!)
        srv.prev_calls.clear()
        set_airplay_title("Teardrop")
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Teardrop"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "previous", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.prev_calls) == 1, timeout=5)
        srv.player_payload["item"] = {"name": "Angel"}
        run("qs", "ipc", "--pid", pid, "call", "media", "previous", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.prev_calls) == 2, timeout=5)
        ok_prev_grace = len(srv.prev_calls) == 2 and drop_count() == drops_before

        # (o2) Incompatible content switch within grace cancels grace immediately!
        srv.next_calls.clear()
        set_airplay_title("Teardrop")
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Teardrop"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 1, timeout=5)
        srv.player_payload["item"] = {"name": "Inertia Creeps"}
        set_airplay_title("YouTube Cooking Show")
        time.sleep(0.08)
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_incompat_title = len(srv.next_calls) == 1

        # (o3) Different remote device ID cancels grace!
        srv.next_calls.clear()
        set_airplay_title("Inertia Creeps")
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 1, timeout=5)
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "ipad-2", "name": "iPad", "is_active": True},
            "item": {"name": "Exchange"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_diff_device = len(srv.next_calls) == 1

        # (o4) Session change (AirPlay Stopped -> Playing) cancels grace even if title stayed identical!
        srv.next_calls.clear()
        set_airplay_title("Exchange")
        srv.player_payload = {
            "is_playing": True,
            "device": {"id": "iphone-1", "name": "iPhone", "is_active": True},
            "item": {"name": "Exchange"},
        }
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 1, timeout=5)
        srv.player_payload["item"] = {"name": "Dissolved Girl"}
        set_airplay("Stopped")
        wait_for(lambda: not handoff_status()["airplayActive"])
        set_airplay("Playing")
        wait_for(lambda: handoff_status()["airplayPlaying"])
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_session_change = len(srv.next_calls) == 1

        # (o5) Grace expiry (> QS_HANDOFF_GRACE_MS=1200 ms) rejects lagging mismatch!
        srv.next_calls.clear()
        set_airplay_title("Dissolved Girl")
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and len(srv.next_calls) == 1, timeout=5)
        srv.player_payload["item"] = {"name": "Man Next Door"}
        time.sleep(1.35)
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        ok_grace_expiry = len(srv.next_calls) == 1
        check(
            "29o-rev10-skip-grace-invalidation-and-double-skip-preservation",
            ok_double_skip_and_pause and ok_prev_grace and ok_incompat_title and ok_diff_device and ok_session_change and ok_grace_expiry,
            f"double={ok_double_skip_and_pause} prev={ok_prev_grace} incompat={ok_incompat_title} dev={ok_diff_device} sess={ok_session_change} exp={ok_grace_expiry}",
        )

        # (p) § 5.4 Consolidation C: shared auth-retry budget caps token refresh to 1 across GET /me/player + POST /next
        set_airplay_title("Man Next Door")
        srv.next_calls.clear()
        toks_before = len(srv.token_calls)
        srv.fail_next_401 = True      # GET /me/player returns 401 -> consumes the single auth retry
        srv.fail_next_put_401 = True  # POST /next ALSO returns 401 -> must NOT refresh a 2nd time!
        run("qs", "ipc", "--pid", pid, "call", "media", "next", env=env)
        wait_for(lambda: not handoff_status()["busy"] and handoff_status()["lastAction"] == "control-skip", timeout=5)
        st_p = handoff_status()
        check(
            "29p-shared-single-auth-retry-budget-across-player-and-action",
            len(srv.token_calls) == toks_before + 1
            and len(srv.next_calls) == 1
            and st_p["lastAction"] == "control-skip"
            and st_p["lastError"] == "next-http-401",
            f"toks={len(srv.token_calls)}/{toks_before} next={srv.next_calls} st={st_p}",
        )

        # 30. Multi-host remote-tunnel sink (`snapcast.url`) is ignored when local SnapcastMultiroom is destroyed!
        multi_node = pw_node("SnapcastMultiroom")
        run("pw-cli", "create-node", "adapter",
            '{ factory.name=support.null-audio-sink node.name=RemoteTunnel node.description="Multiroom (remote)" application.name="Snapcast" snapcast.url="http://10.0.0.1:1780/jsonrpc" media.class=Audio/Sink object.linger=true audio.position=[ FL FR ] }',
            env=env)
        wait_for(lambda: "RemoteTunnel" in json.loads(run("qs", "ipc", "--pid", pid, "call", "bench", "sinkNames", env=env)))
        run("pw-cli", "destroy", str(multi_node["id"]), env=env)
        wait_for(lambda: "SnapcastMultiroom" not in json.loads(run("qs", "ipc", "--pid", pid, "call", "bench", "sinkNames", env=env)))
        select_sink("local_dac")
        set_airplay("Stopped")
        time.sleep(0.6)
        set_airplay("Playing")
        time.sleep(0.25)
        check(
            "30-remote-snapcast-url-tunnel-ignored-on-laptop",
            sink() == "local_dac" and not handoff_status()["canControlAirplay"],
            f"sink={sink()} st={handoff_status()}",
        )

        # 31. Zero QML warnings and ZERO leaked tokens (checking every minted access & refresh token)
        stop_proc(spotify_proc)
        log = (work / "qs.log").read_text()
        qs_bad = [
            l for l in log.splitlines()
            if any(k in l for k in ("MultiroomHandoff.qml", "SpotifyClient.qml", "Media.qml", "ReferenceError", "TypeError", "Binding loop", "Unable to assign"))
        ]
        all_secrets = ["ref-init", "ref-rotated-2", "ref-atomic-3", "ref-rotated-4"] + [f"acc-{i}" for i in range(1, srv.token_counter + 1)]
        leaked = [t for t in all_secrets if t in log]
        check("31-zero-qml-warnings-and-no-token-leak", not qs_bad and not leaked, f"bad={qs_bad} leaked={leaked}")

        if failures:
            raise SystemExit(f"{len(failures)} bench check(s) FAILED")
        print("ALL 47 HANDOFF BENCH CHECKS PASSED!")
    finally:
        srv.stop()
        for p in reversed(procs):
            stop_proc(p)
        for log in logs:
            try:
                log.close()
            except Exception:
                pass
        shutil.rmtree(work, ignore_errors=True)


CLIENT_UNIT_SHELL = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

ShellRoot {
    id: root

    property var results: []
    property int tempCallbacks: 0

    function record(tag, opId, res) {
        results = results.concat([{ tag: tag, opId: opId, res: res }]);
    }

    SpotifyClient {
        id: client
        enabled: true
        allowLoopbackHttp: true
        configPath: Quickshell.env("QS_SPOTIFY_CONFIG")
        tokenStatePath: Quickshell.env("QS_SPOTIFY_STATE")
        accountsUrl: Quickshell.env("QS_SPOTIFY_ACCOUNTS_URL")
        apiBaseUrl: Quickshell.env("QS_SPOTIFY_API_URL")
        timeoutMs: 300
    }

    SpotifyClient {
        id: strictClient
        enabled: true
        allowLoopbackHttp: false
    }

    LazyLoader {
        id: tempLoader
        active: false

        SpotifyClient {
            enabled: true
            allowLoopbackHttp: true
            configPath: Quickshell.env("QS_SPOTIFY_CONFIG")
            tokenStatePath: Quickshell.env("QS_SPOTIFY_STATE")
            accountsUrl: Quickshell.env("QS_SPOTIFY_ACCOUNTS_URL")
            apiBaseUrl: Quickshell.env("QS_SPOTIFY_API_URL")
            timeoutMs: 300
            Component.onCompleted: {
                const op = beginOperation();
                reloadConfig(op, () => fetchPlayer(op, {}, () => { root.tempCallbacks++; }));
            }
        }
    }

    IpcHandler {
        target: "client-unit"

        function endpointChecks(): string {
            return JSON.stringify({
                httpsOk: strictClient.validEndpoint("https://api.spotify.com/v1"),
                strictRejectsLoopback: strictClient.validEndpoint("http://127.0.0.1:8080/v1"),
                strictRejectsEvilHttp: strictClient.validEndpoint("http://evil.example/v1"),
                strictRejectsFile: strictClient.validEndpoint("file:///etc/passwd"),
                testAllowsIpv4: client.validEndpoint("http://127.0.0.1:8080/v1"),
                testAllowsIpv6: client.validEndpoint("http://[::1]:8080/v1"),
                testRejectsEvilHttp: client.validEndpoint("http://evil.example/v1")
            });
        }

        function state(): string {
            return JSON.stringify({
                configured: client.configured,
                deviceNameOverride: client.deviceNameOverride,
                activeOpId: client.activeOpId,
                busy: client.busy,
                results: root.results
            });
        }

        function clearResults(): void { root.results = []; }
        function beginOp(): string { return String(client.beginOperation()); }
        function cancel(): void { client.cancel(); }
        function isCurrent(opId: int): string { return client.isCurrent(opId) ? "true" : "false"; }
        function setTimeoutMs(ms: int): void { client.timeoutMs = ms; }

        function reloadAndCheck(opId: int, tag: string): void {
            client.reloadConfig(opId, () => root.record(tag, opId, {
                configured: client.configured,
                device: client.deviceNameOverride
            }));
        }

        function fetchPlayer(opId: int, tag: string): void {
            client.fetchPlayer(opId, {}, res => root.record(tag, opId, res));
        }

        function fetchPlayerGuarded(opId: int, tag: string, allow: bool): void {
            client.fetchPlayer(opId, { guard: () => allow }, res => root.record(tag, opId, res));
        }

        function fetchDevices(opId: int, tag: string): void {
            client.fetchDevices(opId, {}, res => root.record(tag, opId, res));
        }

        function playerAction(opId: int, action: string, deviceId: string, tag: string): void {
            client.playerAction(opId, action, deviceId, {}, res => root.record(tag, opId, res));
        }

        function transfer(opId: int, deviceId: string, play: bool, tag: string): void {
            client.transferPlayback(opId, deviceId, play, {}, res => root.record(tag, opId, res));
        }

        function startTempFetch(): void {
            root.tempCallbacks = 0;
            tempLoader.active = true;
        }

        function destroyTemp(): void {
            tempLoader.active = false;
        }

        function tempState(): string {
            return JSON.stringify({ active: tempLoader.active, callbacks: root.tempCallbacks });
        }
    }
}
'''

EXPECTED_HANDOFF_PROPS = {
    "accountsUrl", "airplayActive", "airplayPlaying", "airplayReleaseMs", "apiBaseUrl",
    "busy", "canControlAirplay", "configPath", "configured", "deviceName",
    "dropCooldownMs", "enabled", "fastResumeMs", "httpTimeoutMs", "lastAction",
    "lastError", "localConfirmMs", "multiroomActive", "resumeDelayMs", "shairportState",
    "skipGraceMs", "spotifyOpen", "spotifyPlaying", "tokenStatePath",
}
EXPECTED_HANDOFF_FUNCS = {"controlAirplay", "isMultiroomSink"}


def run_spotify_client_unit_tests(source: Path):
    """Isolated offscreen unit tests for services/SpotifyClient.qml and MultiroomHandoff public API parity."""
    auth_mod = load_auth_module()
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"PASS {name}")
        else:
            print(f"FAIL {name}: {detail}")
            failures.append(f"{name}: {detail}")

    # 0. Static public interface preservation of MultiroomHandoff.qml & isolation of SpotifyClient.qml
    handoff_src = (source / "services" / "MultiroomHandoff.qml").read_text()
    client_src = (source / "services" / "SpotifyClient.qml").read_text()
    prop_re = re.compile(r"^[ ]{4}(?:readonly\s+)?property\s+\S+\s+([A-Za-z_][A-Za-z0-9_]*)\s*:", re.M)
    func_re = re.compile(r"^[ ]{4}function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.M)
    actual_props = {m.group(1) for m in prop_re.finditer(handoff_src) if not m.group(1).startswith("_")}
    actual_funcs = {m.group(1) for m in func_re.finditer(handoff_src) if not m.group(1).startswith("_")}
    has_ipc = 'target: "handoff"' in handoff_src and "function status(): string" in handoff_src
    isolated = (
        "pragma Singleton" not in client_src
        and "SpotifyClient {" in handoff_src
        and "XMLHttpRequest" not in handoff_src
        and "stateWriter" not in handoff_src
    )
    check(
        "client-0-public-interface-and-isolation",
        EXPECTED_HANDOFF_PROPS <= actual_props
        and EXPECTED_HANDOFF_FUNCS <= actual_funcs
        and has_ipc
        and isolated,
        f"missing_props={sorted(EXPECTED_HANDOFF_PROPS - actual_props)} missing_funcs={sorted(EXPECTED_HANDOFF_FUNCS - actual_funcs)} ipc={has_ipc} isolated={isolated}",
    )

    work = Path(tempfile.mkdtemp(prefix="qs-spotify-client-unit-"))
    event_log = work / "events.log"
    event_log.write_text("")
    srv = FakeSpotifyServer(event_log)
    proc = None
    runtime = None
    try:
        stage = work / "shell"
        (stage / "services").mkdir(parents=True)
        shutil.copy2(source / "services" / "SpotifyClient.qml", stage / "services" / "SpotifyClient.qml")
        (stage / "shell.qml").write_text(CLIENT_UNIT_SHELL)

        spotify_cfg = work / "private" / "spotify.json"
        spotify_state = work / "state" / "qs-desktop" / "spotify-token.json"
        bindir = install_stubs(work / "bin")
        env, runtime = isolated_env(
            work,
            bindir=bindir,
            extra={
                "HOME": str(work),
                "QT_QPA_PLATFORM": "offscreen",
                "QS_SPOTIFY_CONFIG": str(spotify_cfg),
                "QS_SPOTIFY_STATE": str(spotify_state),
                "QS_SPOTIFY_ACCOUNTS_URL": f"http://127.0.0.1:{srv.port}/api/token",
                "QS_SPOTIFY_API_URL": f"http://127.0.0.1:{srv.port}/v1",
            },
        )
        log_path = work / "unit.log"
        proc, pid = start_quickshell(stage, env, log_path, ipc_target="client-unit", bus_file=work / "bus")

        def ipc(method, *args):
            return qs_ipc(pid, "client-unit", method, *args, env=env)

        def st():
            return json.loads(ipc("state"))

        def find_res(tag):
            for entry in st()["results"]:
                if entry["tag"] == tag:
                    return entry
            return None

        # 1. Endpoint validation + unconfigured missing spotify.json (0 HTTP)
        ep = json.loads(ipc("endpointChecks"))
        op0 = int(ipc("beginOp"))
        ipc("fetchPlayer", op0, "unconf")
        r_unconf = wait_for(lambda: find_res("unconf"), timeout=3)
        check(
            "client-1-endpoint-validation-and-unconfigured",
            ep["httpsOk"] == "https://api.spotify.com/v1"
            and ep["strictRejectsLoopback"] == ""
            and ep["strictRejectsEvilHttp"] == ""
            and ep["strictRejectsFile"] == ""
            and ep["testAllowsIpv4"] == "http://127.0.0.1:8080/v1"
            and ep["testAllowsIpv6"] == "http://[::1]:8080/v1"
            and ep["testRejectsEvilHttp"] == ""
            and not st()["configured"]
            and r_unconf["res"]["tokenFailed"] is True
            and r_unconf["res"]["err"] == "not-configured"
            and len(srv.token_calls) == 0
            and srv.player_calls == 0,
            f"ep={ep} r={r_unconf} toks={len(srv.token_calls)} pcalls={srv.player_calls}",
        )

        # Write spotify.json and reload via single operation tracker
        auth_mod.save_credentials(spotify_cfg, "unit-cid", "ref-unit-1", device_name="unit-pc")
        ipc("clearResults")
        op_cfg = int(ipc("beginOp"))
        ipc("reloadAndCheck", op_cfg, "cfg")
        r_cfg = wait_for(lambda: find_res("cfg"), timeout=3)
        assert r_cfg["res"]["configured"] is True and r_cfg["res"]["device"] == "unit-pc", r_cfg

        # 2. Cancel in-flight request + reject stale response + reject stale opId calls after cancel
        ipc("clearResults")
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        op1 = int(ipc("beginOp"))
        ipc("fetchPlayer", op1, "cancelled-op")
        assert srv.player_started.wait(timeout=5.0), "Held GET /v1/me/player did not start (client-2)"
        st_busy = st()
        ipc("cancel")
        st_after_cancel = st()
        op1_curr = ipc("isCurrent", op1)
        srv.player_release.set()
        time.sleep(0.2)
        pcalls_after_cancel = srv.player_calls
        # Calling fetchPlayer / reloadConfig with the stale cancelled op1 must be silently ignored (0 HTTP, 0 callbacks)
        ipc("reloadAndCheck", op1, "stale-reload-after-cancel")
        ipc("fetchPlayer", op1, "stale-after-cancel")
        time.sleep(0.15)
        check(
            "client-2-cancel-inflight-and-reject-stale",
            st_busy["busy"] is True
            and st_busy["activeOpId"] == op1
            and st_after_cancel["busy"] is False
            and st_after_cancel["activeOpId"] == 0
            and op1_curr == "false"
            and st()["results"] == []
            and srv.player_calls == pcalls_after_cancel,
            f"busy={st_busy} after={st_after_cancel} curr={op1_curr} res={st()['results']} pcalls={srv.player_calls}/{pcalls_after_cancel}",
        )

        # 3. Starting a new operation preempts in-flight request and rejects stale old op response
        ipc("clearResults")
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        op_old = int(ipc("beginOp"))
        ipc("fetchPlayer", op_old, "old-op")
        assert srv.player_started.wait(timeout=5.0), "Held GET did not start (client-3)"
        op_new = int(ipc("beginOp"))
        ipc("fetchDevices", op_new, "new-op")
        srv.player_release.set()
        r_new = wait_for(lambda: find_res("new-op"), timeout=3)
        time.sleep(0.2)
        pcalls_before_stale = srv.player_calls
        ipc("fetchPlayer", op_old, "stale-during-new")
        time.sleep(0.1)
        all_tags = [e["tag"] for e in st()["results"]]
        check(
            "client-3-new-operation-preempts-and-rejects-old",
            op_new > op_old
            and r_new["res"]["status"] == 200
            and len(r_new["res"]["data"]["devices"]) == 2
            and all_tags == ["new-op"]
            and srv.player_calls == pcalls_before_stale
            and ipc("isCurrent", op_new) == "true",
            f"ops={op_old}->{op_new} tags={all_tags} r_new={r_new}",
        )

        # 4. Single 401 refresh: transient succeeds, persistent caps at 1 (no loop), shared across multi-step op
        ipc("clearResults")
        srv.player_mode = "ok"
        toks0 = len(srv.token_calls)
        srv.fail_next_401 = True
        op_t401 = int(ipc("beginOp"))
        ipc("fetchPlayer", op_t401, "transient-401")
        r_t401 = wait_for(lambda: find_res("transient-401"), timeout=3)
        ok_transient = r_t401["res"]["status"] == 200 and len(srv.token_calls) == toks0 + 1

        toks1 = len(srv.token_calls)
        srv.always_401 = True
        op_p401 = int(ipc("beginOp"))
        ipc("fetchPlayer", op_p401, "persistent-401")
        r_p401 = wait_for(lambda: find_res("persistent-401"), timeout=3)
        srv.always_401 = False
        ok_persistent = (
            r_p401["res"]["status"] == 401
            and r_p401["res"]["tokenFailed"] is False
            and len(srv.token_calls) == toks1 + 1
            and not st()["busy"]
        )

        toks2 = len(srv.token_calls)
        srv.next_calls.clear()
        srv.fail_next_401 = True
        srv.fail_next_put_401 = True
        op_shared = int(ipc("beginOp"))
        ipc("fetchPlayer", op_shared, "shared-step1")
        r_s1 = wait_for(lambda: find_res("shared-step1"), timeout=3)
        ipc("playerAction", op_shared, "next", "iphone-1", "shared-step2")
        r_s2 = wait_for(lambda: find_res("shared-step2"), timeout=3)
        ok_shared = (
            r_s1["res"]["status"] == 200
            and r_s2["res"]["status"] == 401
            and len(srv.token_calls) == toks2 + 1
            and len(srv.next_calls) == 1
        )
        check(
            "client-4-single-401-refresh-no-infinite-loop",
            ok_transient and ok_persistent and ok_shared,
            f"transient={ok_transient} persistent={ok_persistent}(toks={len(srv.token_calls)}/{toks1}) shared={ok_shared}(toks={len(srv.token_calls)}/{toks2} next={srv.next_calls})",
        )

        # 5. Timeout expiry (token refresh & API call) + no duplicate callback after late release + recovery
        ipc("clearResults")
        ipc("setTimeoutMs", 300)
        srv.token_mode = "hang"
        srv.fail_next_401 = True
        srv.player_started.clear()
        srv.player_release.clear()
        op_tto = int(ipc("beginOp"))
        ipc("fetchPlayer", op_tto, "tok-timeout")
        assert srv.player_started.wait(timeout=5.0), "Hanging token request did not start (client-5a)"
        r_tto = wait_for(lambda: find_res("tok-timeout"), timeout=3)
        srv.player_release.set()
        srv.token_mode = "ok"
        time.sleep(0.2)
        tok_timeout_count = sum(1 for e in st()["results"] if e["tag"] == "tok-timeout")
        ok_tok_timeout = (
            r_tto["res"]["tokenFailed"] is True
            and r_tto["res"]["status"] == 0
            and r_tto["res"]["err"] == "timeout"
            and tok_timeout_count == 1
            and not st()["busy"]
        )

        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        op_ato = int(ipc("beginOp"))
        ipc("fetchPlayer", op_ato, "api-timeout")
        assert srv.player_started.wait(timeout=5.0), "Hanging API request did not start (client-5b)"
        r_ato = wait_for(lambda: find_res("api-timeout"), timeout=3)
        srv.player_release.set()
        srv.player_mode = "ok"
        time.sleep(0.2)
        api_timeout_count = sum(1 for e in st()["results"] if e["tag"] == "api-timeout")
        ok_api_timeout = (
            r_ato["res"]["tokenFailed"] is False
            and r_ato["res"]["status"] == 0
            and r_ato["res"]["err"] == "timeout"
            and api_timeout_count == 1
            and not st()["busy"]
        )

        op_rec = int(ipc("beginOp"))
        ipc("fetchPlayer", op_rec, "recover")
        r_rec = wait_for(lambda: find_res("recover"), timeout=3)
        check(
            "client-5-timeout-expiry-and-recovery",
            ok_tok_timeout and ok_api_timeout and r_rec["res"]["status"] == 200,
            f"tok={ok_tok_timeout}({r_tto}) api={ok_api_timeout}({r_ato}) rec={r_rec}",
        )

        # 6. Guard abort (0 HTTP) + atomic PKCE refresh_token rotation persistence (0700/0600)
        ipc("clearResults")
        pcalls_g = srv.player_calls
        op_guard = int(ipc("beginOp"))
        ipc("fetchPlayerGuarded", op_guard, "guarded", "false")
        r_guard = wait_for(lambda: find_res("guarded"), timeout=3)
        ok_guard = r_guard["res"]["aborted"] is True and st()["activeOpId"] == 0 and srv.player_calls == pcalls_g

        srv.put_calls.clear()
        srv.rotate_refresh_to = "ref-unit-rot-2"
        srv.fail_next_put_401 = True
        op_rot = int(ipc("beginOp"))
        ipc("transfer", op_rot, "pc-local-1", "true", "rot")
        r_rot = wait_for(lambda: find_res("rot"), timeout=3)
        wait_for(lambda: spotify_state.exists(), timeout=5)
        st_json = json.loads(spotify_state.read_text())
        ok_rot = (
            r_rot["res"]["status"] == 204
            and srv.put_calls[-1] == {"device_ids": ["pc-local-1"], "play": True}
            and st_json.get("refresh_token") == "ref-unit-rot-2"
            and stat.S_IMODE(spotify_state.parent.stat().st_mode) == 0o700
            and stat.S_IMODE(spotify_state.stat().st_mode) == 0o600
            and json.loads(spotify_cfg.read_text())["refresh_token"] == "ref-unit-1"
        )
        check("client-6-guard-abort-and-token-rotation", ok_guard and ok_rot, f"guard={ok_guard}({r_guard}) rot={ok_rot}({st_json})")

        # 7. Cold start picks up rotated token from stateFile AND Component.onDestruction cancels in-flight XHR & timer cleanly
        srv.player_mode = "hold"
        srv.player_started.clear()
        srv.player_release.clear()
        toks_before_temp = len(srv.token_calls)
        ipc("startTempFetch")
        assert srv.player_started.wait(timeout=5.0), "Temp SpotifyClient GET did not start (client-7)"
        temp_refresh = srv.token_calls[-1].get("refresh_token", [""])[0] if len(srv.token_calls) > toks_before_temp else ""
        ipc("destroyTemp")
        time.sleep(0.45)  # past timeoutMs=300 ms
        srv.player_release.set()
        srv.player_mode = "ok"
        time.sleep(0.15)
        ts = json.loads(ipc("tempState"))
        assert_clean_log(log_path)
        log_text = log_path.read_text(errors="replace")
        secrets = ["ref-unit-1", "ref-unit-rot-2"] + [f"acc-{i}" for i in range(1, srv.token_counter + 1)]
        leaked = [s for s in secrets if s in log_text]
        check(
            "client-7-destruction-cancels-inflight-and-clean-log",
            temp_refresh == "ref-unit-rot-2" and ts["active"] is False and ts["callbacks"] == 0 and not leaked,
            f"refresh={temp_refresh} temp={ts} leaked={leaked}",
        )

        if failures:
            raise SystemExit(f"{len(failures)} client unit test(s) FAILED")
        print("ALL 8 SPOTIFY CLIENT UNIT TESTS PASSED!")
    finally:
        srv.stop()
        cleanup_bench(runtime, proc)
        shutil.rmtree(work, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--auth-only", action="store_true")
    parser.add_argument("--client-only", action="store_true")
    parser.add_argument("--bench-only", action="store_true")
    parser.add_argument("--source", type=Path, default=REPO)
    args = parser.parse_args()
    if args.auth_only:
        run_auth_tests()
        return
    if args.client_only:
        run_spotify_client_unit_tests(args.source)
        return
    if not args.bench_only:
        run_auth_tests()
    run_spotify_client_unit_tests(args.source)
    run_qml_bench(args.source)


if __name__ == "__main__":
    main()
