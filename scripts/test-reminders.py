#!/usr/bin/env python3
"""Service and UI tests for Thunderbird calendar reminders on isolated Sway benches."""
import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

SERVICE_SHELL_QML = """import QtQuick
import Quickshell
import Quickshell.Io
import qs.config
import qs.services

ShellRoot {
    readonly property var background: [Settings, Reminders]

    IpcHandler {
        target: "reminder-test"

        function settingsSocket(): string {
            return Settings.remindersSocket;
        }

        function serviceState(): string {
            return JSON.stringify({
                socketPath: Reminders.socketPath,
                connected: Reminders.connected,
                active: Reminders.active,
                popups: Reminders.popups,
                defaultSnoozeMinutes: Reminders.defaultSnoozeMinutes,
                maxSnoozeMonths: Reminders.maxSnoozeMonths,
                lastError: Reminders.lastError,
                busyAll: Reminders.busyAll
            });
        }

        function isPending(key: string): bool {
            return Reminders.isPending(key);
        }

        function dismiss(key: string): void {
            Reminders.dismiss(key);
        }

        function snooze(key: string, minutes: int): void {
            Reminders.snooze(key, minutes);
        }

        function dismissAllCsv(keysCsv: string): void {
            Reminders.dismissAll(keysCsv === "" ? [] : keysCsv.split(","));
        }

        function dismissAllOmitted(): void {
            Reminders.dismissAll(undefined);
        }

        function snoozeAllCsv(minutes: int, keysCsv: string): void {
            Reminders.snoozeAll(minutes, keysCsv === "" ? [] : keysCsv.split(","));
        }

        function snoozeAllOmitted(minutes: int): void {
            Reminders.snoozeAll(minutes, undefined);
        }

        function open(key: string): void {
            Reminders.open(key);
        }

        function openUrl(url: string): void {
            Reminders.openUrl(url);
        }

        function tuck(key: string): void {
            Reminders.tuck(key);
        }

        function tuckAll(): void {
            Reminders.tuckAll();
        }

        function clearError(): void {
            Reminders.clearError();
        }
    }
}
"""


class FakeReminderServer:
    """Thread-safe fake mcp-thunderbird Unix socket server."""

    def __init__(self, sock_path: Path, mode: str = 'v012'):
        self.sock_path = sock_path
        self.mode = mode
        self._lock = threading.Lock()
        self._stop = False
        self._srv = None
        self._accept_thread = None
        self.connections = 0
        self.subscriptions = 0
        self.disconnects = 0
        self.frames = []
        self._current_conn = None
        self.auto_reply = False

    def start(self) -> None:
        if self.sock_path.exists():
            self.sock_path.unlink()
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(str(self.sock_path))
        os.chmod(self.sock_path, 0o600)
        self._srv.listen(8)
        self._srv.settimeout(0.2)
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def stop(self) -> None:
        self._stop = True
        self.close_client()
        if self._srv is not None:
            try:
                self._srv.close()
            except OSError:
                pass
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2)
        if self.sock_path.exists():
            try:
                self.sock_path.unlink()
            except OSError:
                pass

    def set_mode(self, mode: str) -> None:
        with self._lock:
            self.mode = mode

    def close_client(self) -> None:
        with self._lock:
            conn = self._current_conn
            self._current_conn = None
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass

    def push_raw(self, raw: bytes) -> None:
        with self._lock:
            conn = self._current_conn
        if conn is None:
            raise AssertionError('No active subscriber connection')
        conn.sendall(raw)

    def push_json(self, obj: dict) -> None:
        self.push_raw(json.dumps(obj).encode('utf-8') + b'\n')

    def _accept_loop(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self.connections += 1
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(0.2)
        buf = bytearray()
        subscribed = False
        try:
            while not self._stop:
                while b'\n' in buf:
                    nl = buf.index(b'\n')
                    line = bytes(buf[:nl])
                    del buf[:nl + 1]
                    if not line:
                        continue
                    msg = json.loads(line.decode('utf-8'))
                    with self._lock:
                        self.frames.append(msg)
                        mode = self.mode
                    if not subscribed and msg.get('op') == 'subscribeReminders':
                        if mode == 'legacy':
                            conn.sendall(
                                b'{"ok":false,"bridge":true,"error":"unexpected request (unknown or malformed)"}\n'
                            )
                            return
                        subscribed = True
                        with self._lock:
                            if self._current_conn is not None and self._current_conn is not conn:
                                try:
                                    self._current_conn.close()
                                except OSError:
                                    pass
                            self._current_conn = conn
                            self.subscriptions += 1
                    elif subscribed and self.auto_reply and 'id' in msg:
                        reply = {'kind': 'reply', 'id': msg['id'], 'ok': True}
                        conn.sendall(json.dumps(reply).encode('utf-8') + b'\n')
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
        finally:
            with self._lock:
                if self._current_conn is conn:
                    self._current_conn = None
                if subscribed:
                    self.disconnects += 1
            try:
                conn.close()
            except OSError:
                pass


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=10, **kwargs).strip()


def wait_for(predicate, description='condition', timeout=15):
    deadline = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except (subprocess.SubprocessError, ValueError, AssertionError) as exc:
            last_err = exc
        time.sleep(0.08)
    raise AssertionError(f'Timed out waiting for {description}' + (f': {last_err}' if last_err else ''))


def start_bench(work: Path):
    runtime = work / 'r'
    runtime.mkdir(mode=0o700, exist_ok=True)
    bindir = work / 'bin'
    bindir.mkdir(exist_ok=True)
    for name in ('nordvpn', 'systemctl', 'brightnessctl', 'notify-send', 'agy', 'codex', 'claude', 'grok'):
        p = bindir / name
        p.write_text('#!/bin/sh\nexit 1\n')
        p.chmod(0o755)
    xdg_log = work / 'xdg-open.jsonl'
    xdg_stub = bindir / 'xdg-open'
    xdg_stub.write_text(
        '#!/usr/bin/python3\n'
        'import json, os, sys\n'
        'with open(os.environ["QS_TEST_XDG_OPEN_LOG"], "a") as f:\n'
        '    f.write(json.dumps({"argv": sys.argv[1:]}) + "\\n")\n'
    )
    xdg_stub.chmod(0o755)

    env = dict(
        os.environ,
        XDG_RUNTIME_DIR=str(runtime),
        XDG_STATE_HOME=str(work / 'state'),
        XDG_CACHE_HOME=str(work / 'cache'),
        WLR_BACKENDS='headless',
        WLR_RENDERER='pixman',
        WLR_LIBINPUT_NO_DEVICES='1',
        QS_TEST='1',
        GIO_USE_VFS='local',
        GVFS_DISABLE_FUSE='1',
        QS_TEST_XDG_OPEN_LOG=str(xdg_log),
        PATH=str(bindir) + ':' + os.environ['PATH'],
        NO_COLOR='1',
        NO_AT_BRIDGE='1',
    )
    for key in (
        'SWAYSOCK',
        'I3SOCK',
        'HYPRLAND_INSTANCE_SIGNATURE',
        'WAYLAND_DISPLAY',
        'DISPLAY',
        'QS_IDLE_SOCKET',
        'QS_LOCK_STATE',
        'QS_REMINDERS_SOCKET',
    ):
        env.pop(key, None)

    config = work / 'sway.conf'
    config.write_text('xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode 1280x800\n')
    sway = subprocess.Popen(
        ['sway', '-c', str(config)],
        env=env,
        stdout=(work / 'sway.log').open('w'),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    sock = runtime / f'sway-ipc.{os.getuid()}.{sway.pid}.sock'
    wait_for(sock.exists, 'isolated Sway socket')
    env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
    run('swaymsg', 'exec', f'echo $WAYLAND_DISPLAY > {work}/wayland', env=env)
    wait_for(lambda: (work / 'wayland').exists() and (work / 'wayland').read_text().strip(), 'Wayland display')
    env.update(WAYLAND_DISPLAY=(work / 'wayland').read_text().strip(), QT_QPA_PLATFORM='wayland')
    return sway, env, runtime, xdg_log


def start_qs(root: Path, env: dict, log_path: Path):
    bus_proc = subprocess.Popen(
        ['dbus-run-session', '--', 'sh', '-c', 'exec qs -p "$1"', 'sh', str(root)],
        env=env,
        stdout=log_path.open('w'),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    pid = wait_for(lambda: run('pgrep', '-P', str(bus_proc.pid), 'qs'), 'qs child pid')
    wait_for(lambda: 'target reminder-test' in run('qs', 'ipc', '--pid', pid, 'show', env=env), 'reminder-test IPC')
    wait_for(lambda: 'target reminders' in run('qs', 'ipc', '--pid', pid, 'show', env=env), 'reminders IPC')
    return bus_proc, pid


def stop_proc_group(proc):
    if proc is None:
        return
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=5)


def make_reminder(key, title='Point projet', can_snooze=True, location='Room 101', location_url=''):
    return {
        'key': key,
        'title': title,
        'start': '2026-12-15T14:30:00.000Z',
        'end': '2026-12-15T15:00:00.000Z',
        'alarmTime': '2026-12-15T14:15:00.000Z',
        'allDay': False,
        'isTodo': False,
        'location': location,
        'locationUrl': location_url,
        'calendar': 0,
        'calendarName': 'Work',
        'canSnooze': can_snooze,
    }


def assert_clean_log(log_path: Path) -> None:
    log = log_path.read_text()
    bad = re.findall(r'^.*(?:WARN scene:|ERROR|TypeError|ReferenceError|Failed to load|[Bb]inding loop).*$', log, re.M)
    assert not bad, f'Unexpected QML diagnostics in {log_path.name}:\n' + '\n'.join(bad)


def test_service_only(work: Path) -> None:
    root = work / 'shell'
    shutil.copytree(
        REPO,
        root,
        ignore=shutil.ignore_patterns('.git', '.shots', '.agents', '.codex', '.aws', '.superpowers', '__pycache__', 'qs-grub-horizon-kit.zip'),
    )
    (root / 'shell.qml').write_text(SERVICE_SHELL_QML)
    hostname = Path('/proc/sys/kernel/hostname').read_text().strip()
    host_file = root / 'hosts' / f'{hostname}.json'
    host_cfg = json.loads(host_file.read_text()) if host_file.exists() else {}
    host_cfg['remindersSocket'] = 'mcp-thunderbird.sock'
    host_file.write_text(json.dumps(host_cfg, indent=2) + '\n')

    sway = None
    qs_proc = None
    decoy = None
    server = None
    try:
        sway, base_env, runtime, xdg_log = start_bench(work)

        # 1. QS_TEST=1 with QS_REMINDERS_SOCKET unset must NEVER touch $XDG_RUNTIME_DIR/mcp-thunderbird.sock.
        decoy = FakeReminderServer(runtime / 'mcp-thunderbird.sock', mode='v012')
        decoy.start()
        qs_proc, pid = start_qs(root, base_env, work / 'qs-decoy.log')
        got_sock = run('qs', 'ipc', '--pid', pid, 'call', 'reminder-test', 'settingsSocket', env=base_env)
        assert got_sock == 'mcp-thunderbird.sock', repr(got_sock)
        time.sleep(0.5)
        st = json.loads(run('qs', 'ipc', '--pid', pid, 'call', 'reminders', 'state', env=base_env))
        assert st == {'connected': False, 'count': 0, 'popupCount': 0, 'tuckedCount': 0, 'lastError': ''}, st
        assert decoy.connections == 0, f'Decoy socket received {decoy.connections} connections under QS_TEST=1'
        assert_clean_log(work / 'qs-decoy.log')
        stop_proc_group(qs_proc)
        qs_proc = None
        decoy.stop()
        decoy = None

        # 2. Start BEFORE QS_REMINDERS_SOCKET exists, then bind socket -> auto-reconnect within 4s.
        sock_path = work / 'reminders.sock'
        env = dict(base_env, QS_REMINDERS_SOCKET=str(sock_path))
        qs_proc, pid = start_qs(root, env, work / 'qs.log')

        def ipc(method, *args):
            return run('qs', 'ipc', '--pid', pid, 'call', 'reminder-test', method, *map(str, args), env=env)

        def rem_ipc(method, *args):
            return run('qs', 'ipc', '--pid', pid, 'call', 'reminders', method, *map(str, args), env=env)

        def svc():
            return json.loads(ipc('serviceState'))

        def rstate():
            return json.loads(rem_ipc('state'))

        assert not svc()['connected']
        server = FakeReminderServer(sock_path, mode='v012')
        server.start()
        wait_for(lambda: server.subscriptions >= 1 and svc()['connected'], 'reconnect within 4s', timeout=4.5)
        assert server.frames[0] == {'op': 'subscribeReminders'}, server.frames

        # Snapshot -> count == 2, popupCount == 2.
        snap1 = {
            'kind': 'reminders',
            'defaultSnoozeMinutes': 10,
            'maxSnoozeMonths': 3,
            'reminders': [make_reminder('k1', 'First'), make_reminder('k2', 'Second', can_snooze=False)],
        }
        server.push_json(snap1)
        wait_for(lambda: rstate()['count'] == 2, 'initial snapshot')
        s = svc()
        assert s['defaultSnoozeMinutes'] == 10 and s['maxSnoozeMonths'] == 3, s
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 2, 'tuckedCount': 0, 'lastError': ''}

        # 3. Malformed JSON line & invalid snapshot shape -> ignored, count stays 2, no errors.
        server.push_raw(b'{not valid json\n')
        server.push_json({'kind': 'reminders', 'reminders': 'invalid'})
        time.sleep(0.2)
        assert rstate()['count'] == 2
        assert_clean_log(work / 'qs.log')

        # 4. tuckAll() -> count 2, popupCount 0, tuckedCount 2, zero dismiss/snooze sent.
        frames_before = len(server.frames)
        rem_ipc('tuckAll')
        wait_for(lambda: rstate()['popupCount'] == 0, 'tuckAll')
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 0, 'tuckedCount': 2, 'lastError': ''}
        assert len(server.frames) == frames_before

        # Real hot-reload -> old socket closes cleanly, new generation reconnects, tuckedKeys persists.
        loaded_count = (work / 'qs.log').read_text().count('Configuration Loaded')
        prev_subs = server.subscriptions
        prev_disc = server.disconnects
        qml = root / 'shell.qml'
        qml.write_text(qml.read_text() + '\n// reload\n')
        wait_for(lambda: (work / 'qs.log').read_text().count('Configuration Loaded') > loaded_count, 'hot-reload')
        wait_for(lambda: 'target reminder-test' in run('qs', 'ipc', '--pid', pid, 'show', env=env), 'IPC after reload')
        wait_for(lambda: server.disconnects > prev_disc, 'old socket release on reload')
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect after reload', timeout=4.5)
        server.push_json(snap1)
        wait_for(lambda: rstate()['count'] == 2, 'snapshot after reload')
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 0, 'tuckedCount': 2, 'lastError': ''}

        # New key k3 -> popupCount == 1, tuckedCount == 2; dropping k1 -> tuckedCount == 1.
        server.push_json({
            'kind': 'reminders',
            'defaultSnoozeMinutes': 10,
            'maxSnoozeMonths': 3,
            'reminders': [make_reminder('k1'), make_reminder('k2'), make_reminder('k3', 'Third')],
        })
        wait_for(lambda: rstate()['count'] == 3, 'k3 added')
        assert rstate() == {'connected': True, 'count': 3, 'popupCount': 1, 'tuckedCount': 2, 'lastError': ''}

        server.push_json({
            'kind': 'reminders',
            'defaultSnoozeMinutes': 10,
            'maxSnoozeMonths': 3,
            'reminders': [make_reminder('k2'), make_reminder('k3', 'Third')],
        })
        wait_for(lambda: rstate()['count'] == 2, 'k1 dropped')
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 1, 'tuckedCount': 1, 'lastError': ''}

        # 5. Action in flight when socket disconnects -> clears pending/active while preserving tuckedCount.
        frame_idx = len(server.frames)
        ipc('dismiss', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'dismiss sent')
        assert server.frames[frame_idx]['op'] == 'dismissReminder' and server.frames[frame_idx]['key'] == 'k2'
        assert ipc('isPending', 'k2') == 'true'
        assert ipc('isPending', 'k3') == 'false'
        assert not svc()['busyAll']

        # Also test legacy 0.11.0 bridge during disconnect -> reconnect -> no lastError and 0 warnings.
        server.set_mode('legacy')
        prev_conns = server.connections
        server.close_client()
        wait_for(lambda: not svc()['connected'] and rstate()['count'] == 0, 'state cleared on disconnect')
        assert ipc('isPending', 'k2') == 'false'
        assert rstate()['tuckedCount'] == 1, 'tuckedCount must survive disconnect'

        # Wait for one legacy 0.11.0 handshake rejecting subscribeReminders cleanly.
        wait_for(lambda: server.connections > prev_conns, 'legacy 0.11.0 reconnect attempt', timeout=4.5)
        time.sleep(0.2)
        assert rstate()['lastError'] == ''
        assert not svc()['connected']
        assert_clean_log(work / 'qs.log')

        # Switch back to v012 and wait for automatic reconnect.
        server.set_mode('v012')
        prev_subs = server.subscriptions
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect in v012 mode', timeout=4.5)
        server.push_json({'kind': 'reminders', 'reminders': [make_reminder('k2'), make_reminder('k3')]})
        wait_for(lambda: rstate()['count'] == 2, 'snapshot after v012 reconnect')

        # 6. Error reply sets lastError; next snapshot clears lastError; snooze >= 1 passes through, < 1 blocked.
        frame_idx = len(server.frames)
        ipc('snooze', 'k2', '0')
        ipc('snooze', 'k2', '-5')
        time.sleep(0.15)
        assert len(server.frames) == frame_idx, 'snooze < 1 must not send'

        ipc('snooze', 'k2', '9999999')
        wait_for(lambda: len(server.frames) > frame_idx, 'snooze >= 1 sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeReminder' and req['key'] == 'k2' and req['minutes'] == 9999999
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': False, 'error': 'Too far'})
        wait_for(lambda: rstate()['lastError'] == 'Too far', 'lastError set from reply')
        assert ipc('isPending', 'k2') == 'false'

        server.push_json({'kind': 'reminders', 'reminders': [make_reminder('k2'), make_reminder('k3')]})
        wait_for(lambda: rstate()['lastError'] == '', 'next snapshot clears lastError')

        # clearError()
        frame_idx = len(server.frames)
        ipc('dismiss', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'second dismiss sent')
        server.push_json({'kind': 'reply', 'id': server.frames[frame_idx]['id'], 'ok': False, 'error': 'Boom'})
        wait_for(lambda: rstate()['lastError'] == 'Boom', 'Boom error')
        ipc('clearError')
        assert rstate()['lastError'] == ''

        # 7. openUrl validation -> http/https opens xdg-open stub; javascript:/file: do NOT.
        ipc('openUrl', 'https://meet.example/abc')
        ipc('openUrl', 'javascript:alert(1)')
        ipc('openUrl', 'file:///etc/passwd')
        wait_for(lambda: xdg_log.exists() and len(xdg_log.read_text().splitlines()) >= 1, 'xdg-open invoked')
        time.sleep(0.2)
        opened_urls = [json.loads(line)['argv'] for line in xdg_log.read_text().splitlines()]
        assert opened_urls == [['https://meet.example/abc']], opened_urls

        # 8. open(), tuck(key), dismissAll/snoozeAll with explicit vs empty vs omitted keys.
        frame_idx = len(server.frames)
        ipc('tuck', 'k3')
        wait_for(lambda: rstate()['popupCount'] == 0, 'tuck single key')
        assert rstate()['tuckedCount'] == 2
        assert len(server.frames) == frame_idx, 'tuck must not send socket frames'

        ipc('dismissAllCsv', '')
        ipc('snoozeAllCsv', '5', '')
        time.sleep(0.15)
        assert len(server.frames) == frame_idx, 'empty keys must send nothing'

        ipc('snoozeAllCsv', '15', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'snoozeAll sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeAllReminders' and req['minutes'] == 15 and req['keys'] == ['k2'], req
        assert svc()['busyAll'] and ipc('isPending', 'k2') == 'true'
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'snoozed': 1, 'minutes': 15})
        wait_for(lambda: not svc()['busyAll'], 'busyAll cleared')

        frame_idx = len(server.frames)
        ipc('dismissAllCsv', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'dismissAll explicit keys sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'dismissAllReminders' and req['keys'] == ['k2'], req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'dismissed': 1})
        wait_for(lambda: not svc()['busyAll'], 'dismissAll explicit reply cleared')

        frame_idx = len(server.frames)
        ipc('snoozeAllOmitted', '15')
        wait_for(lambda: len(server.frames) > frame_idx, 'snoozeAll omitted keys sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeAllReminders' and req['minutes'] == 15 and 'keys' not in req, req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'snoozed': 2, 'minutes': 15})
        wait_for(lambda: not svc()['busyAll'], 'snoozeAll omitted reply cleared')

        frame_idx = len(server.frames)
        ipc('dismissAllOmitted')
        wait_for(lambda: len(server.frames) > frame_idx, 'dismissAll omitted keys sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'dismissAllReminders' and 'keys' not in req, req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'dismissed': 2})
        wait_for(lambda: not svc()['busyAll'], 'dismissAll reply cleared')

        frame_idx = len(server.frames)
        ipc('open', 'k3')
        wait_for(lambda: len(server.frames) > frame_idx, 'openReminder sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'openReminder' and req['key'] == 'k3', req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'opened': True})
        wait_for(lambda: ipc('isPending', 'k3') == 'false', 'open reply cleared')

        assert_clean_log(work / 'qs.log')
        stop_proc_group(qs_proc)
        qs_proc = None

        # 9. Full shell.qml cold startup + hot-reload verifies Reminders loads in background cleanly.
        full_root = work / 'shell-full'
        shutil.copytree(
            REPO,
            full_root,
            ignore=shutil.ignore_patterns('.git', '.shots', '.agents', '.codex', '.aws', '.superpowers', '__pycache__', 'qs-grub-horizon-kit.zip'),
        )
        (full_root / 'services/Session.qml').write_text(
            'pragma Singleton\nimport QtQuick\n'
            'QtObject { property bool lockActive: false; property bool locked: false; signal lockRequested() }'
        )
        (full_root / 'services/Media.qml').write_text('pragma Singleton\nimport QtQuick\nQtObject { property var player: null; property real length: 0; property real position: 0; function refreshPosition() {} }')
        prev_subs = server.subscriptions
        qs_proc = subprocess.Popen(
            ['dbus-run-session', '--', 'sh', '-c', 'exec qs -p "$1"', 'sh', str(full_root)],
            env=env,
            stdout=(work / 'qs-full.log').open('w'),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        full_pid = wait_for(lambda: run('pgrep', '-P', str(qs_proc.pid), 'qs'), 'full shell qs child pid')
        wait_for(lambda: 'target reminders' in run('qs', 'ipc', '--pid', full_pid, 'show', env=env), 'full shell reminders IPC')
        wait_for(lambda: server.subscriptions > prev_subs, 'full shell connected to reminders socket', timeout=4.5)
        full_st = json.loads(run('qs', 'ipc', '--pid', full_pid, 'call', 'reminders', 'state', env=env))
        assert full_st['connected'] is True and full_st['lastError'] == '', full_st
        loaded_full = (work / 'qs-full.log').read_text().count('Configuration Loaded')
        full_qml = full_root / 'shell.qml'
        full_qml.write_text(full_qml.read_text() + '\n// full reload\n')
        wait_for(lambda: (work / 'qs-full.log').read_text().count('Configuration Loaded') > loaded_full, 'full shell hot-reload')
        wait_for(lambda: 'target reminders' in run('qs', 'ipc', '--pid', full_pid, 'show', env=env), 'full shell IPC after reload')
        time.sleep(0.25)
        full_log = (work / 'qs-full.log').read_text()
        full_bad = re.findall(
            r'^.*(?:Failed to load|TypeError|ReferenceError|[Bb]inding loop|(?:WARN scene:|ERROR).*(?:Reminders|Settings|shell\.qml)).*$',
            full_log,
            re.M,
        )
        assert not full_bad, 'Unexpected diagnostics in qs-full.log:\n' + '\n'.join(full_bad)

        print('PASS service-only: decoy isolation, reconnect, 0.11.0 compat, malformed lines, tuck/hot-reload, disconnect-in-flight, error reply, openUrl, bulk actions, full shell startup/reload, 0 warnings')
    finally:
        if server is not None:
            server.stop()
        if decoy is not None:
            decoy.stop()
        stop_proc_group(qs_proc)
        stop_proc_group(sway)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service-only', action='store_true', help='Run only service-level contract tests')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='qsr-', dir='/tmp') as tmp:
        work = Path(tmp)
        try:
            test_service_only(work)
            if not args.service_only:
                raise AssertionError('Full UI suite not implemented yet (Task 4)')
        except Exception:
            for name in ('qs-decoy.log', 'qs.log', 'qs-full.log', 'sway.log'):
                log = work / name
                if log.exists():
                    print(f'=== {name} ===')
                    print(log.read_text()[-15000:])
            raise


if __name__ == '__main__':
    main()
