#!/usr/bin/env python3
"""Origin-based policy, independent of URI scheme, suffix, source workspace or viewer."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tests.bench import (
    assert_clean_log,
    cleanup_bench,
    install_stubs,
    isolated_env,
    qs_ipc,
    start_compositor,
    wait_for,
)

spec=importlib.util.spec_from_file_location('origin',Path(__file__).with_name('open-origin.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class Policy(unittest.TestCase):
    def setUp(self):
        self.rows=[];self.moves=[]
        class Desktop:
            sway=True
            def windows(inner):return self.rows
            def place(inner,window,primary):self.moves.append((window['id'],primary))
        self.policy=m.Policy(Desktop(),lambda:'PRIMARY')
        self.pid=os.getpid()

    def window(self,id='viewer',pid=None,title='video',app='arbitrary-viewer'):
        return dict(id=id,pid=pid or self.pid,title=title,app=app,output='SECONDARY',rank=0)

    def test_hyprland_publishes_before_map_without_late_new_window_move(self):
        self.policy.desktop.sway=False
        publications=[]
        self.policy.publish=lambda:publications.append(dict(self.policy.routed))
        self.policy.track(self.pid,'deluge-gtk')
        self.assertIn(self.pid,publications[0])
        self.rows.append(self.window())
        self.policy.poll()
        self.assertFalse(self.moves)

    def test_hyprland_reused_viewer_moves_at_request_without_title_wait(self):
        self.policy.desktop.sway=False
        self.rows=[self.window()]
        self.policy.track(self.pid,'deluge-gtk')
        self.assertEqual(self.moves,[('viewer','PRIMARY')])
        self.assertFalse(self.policy.pending)

    def test_new_window_of_target_pid_only(self):
        self.rows=[self.window('manual',pid=self.pid+100)]
        self.policy.track(self.pid,'deluge-gtk')
        self.rows.append(self.window())
        self.policy.poll()
        self.assertEqual(self.moves,[('viewer','PRIMARY')])

    def test_reused_video_document_and_other_viewers(self):
        for source,title in [('deluge-gtk','movie.mkv'),('thunderbird','attachment.pdf'),('steam','folder')]:
            self.rows=[self.window('viewer',title='before')]
            self.policy.track(self.pid,source)
            self.rows=[self.window('viewer',title=title)]
            self.policy.poll()
        self.assertEqual(self.moves,[('viewer','PRIMARY')]*3)

    def test_unchanged_existing_window_after_open_request(self):
        self.rows=[self.window()];self.policy.track(self.pid,'deluge-gtk')
        self.policy.pending[0]['begin']-=.3
        self.policy.poll()
        self.assertEqual(self.moves,[('viewer','PRIMARY')])

    def test_unrelated_manual_windows_never_matched(self):
        self.policy.track(self.pid,'steam')
        self.rows=[self.window(pid=self.pid+100)]
        self.policy.poll();self.assertFalse(self.moves)
        self.policy.pending[0]['until']=0;self.policy.poll();self.assertFalse(self.moves)

    def test_source_app_main_window_not_relocated(self):
        for app in m.SOURCE_CLASSES:
            with patch.object(m,'source_of',return_value='thunderbird'):
                self.policy.opened(self.window(app=app))
        self.assertFalse(self.moves)

    def test_direct_children_route_manual_launches_do_not(self):
        with patch.object(m,'source_of',return_value='steam'):
            self.policy.opened(self.window())
        with patch.object(m,'source_of',return_value=''),patch.object(m,'startup_source',return_value=''):
            self.policy.opened(self.window('manual'))
        self.assertEqual(self.moves,[('viewer','PRIMARY')])

    def test_manual_new_window_of_existing_viewer_does_not_inherit_old_origin(self):
        self.rows=[self.window('existing')]
        with patch.object(m,'source_of',return_value='deluge-gtk'):
            self.policy.opened(self.window('manual-new'))
        self.assertFalse(self.moves)

    def test_reused_pid_does_not_inherit_a_pending_open(self):
        self.policy.track(self.pid,'steam');self.rows=[self.window()]
        with patch.object(m,'identity',return_value={'start':'different'}):self.policy.poll()
        self.assertFalse(self.moves)

    def test_uri_context_is_temporary_and_only_selected_sources(self):
        self.policy.remember(['file:///tmp/a.mkv'],'deluge-gtk')
        self.assertEqual(self.policy.request_source(['file:///tmp/a.mkv']),'deluge-gtk')
        self.assertEqual(self.policy.request_source(['file:///tmp/manual.mkv']),'')
        self.assertNotIn('file:///tmp/a.mkv',str(self.policy.requests))
        self.policy.requests={k:(0,v[1]) for k,v in self.policy.requests.items()}
        self.assertEqual(self.policy.request_source(['file:///tmp/a.mkv']),'')

    def test_startup_ipc_diagnostic_is_not_an_output_name(self):
        observer=m.Observer.__new__(m.Observer)
        observer.desktop=self.policy.desktop
        observer.cached_primary=''
        with patch.object(m.subprocess,'check_output',return_value='Not ready to accept queries yet.\n'),patch.object(m,'query',return_value=[{'name':'PRIMARY','active':True}]):
            with self.assertRaises(RuntimeError):observer.primary()
            self.assertEqual(observer.cached_primary,'')

    def test_ancestor_resolution(self):
        rows={10:dict(name='viewer',ppid=11),11:dict(name='gio',ppid=12),12:dict(name='deluge-gtk',ppid=1)}
        with patch.object(m,'identity',side_effect=lambda pid:rows.get(pid)):
            self.assertEqual(m.source_of(10),'deluge-gtk')
            self.assertEqual(m.source_of(999),'')

    def test_steam_games_are_not_opened_content(self):
        rows={20:dict(name='crbrowsermain',ppid=21),21:dict(name='reaper',ppid=22),22:dict(name='steam',ppid=1)}
        with patch.object(m,'identity',side_effect=lambda pid:rows.get(pid)):
            self.assertEqual(m.source_of(20,m.GAME_BARRIERS),'')
            self.assertEqual(m.source_of(20),'steam')  # Links opened by a game keep their origin.

    def test_hyprland_new_window_skips_client_enumeration(self):
        calls={'windows':0,'opened':0,'snapshot_passed':False}
        class FakeDesktop:
            sway=False
            def windows(inner):
                calls['windows']+=1
                return [self.window('0xabc')]
        class FakePolicy:
            def opened(inner,w,windows=None):
                calls['opened']+=1
                calls['snapshot_passed'] = isinstance(windows, list)
        observer=m.Observer.__new__(m.Observer)
        observer.desktop=FakeDesktop()
        observer.policy=FakePolicy()
        self.assertFalse(observer.new_window('0xabc'))
        self.assertEqual(calls,{'windows':0,'opened':0,'snapshot_passed':False})

        # Sway preserves client enumeration and passes the same snapshot to policy.opened().
        observer.desktop.sway=True
        self.assertFalse(observer.new_window('0xabc'))
        self.assertEqual(calls,{'windows':1,'opened':1,'snapshot_passed':True})

    def test_sway_new_window_reads_tree_once_for_new_and_existing_viewers(self):
        windows_calls = 0
        moves = []
        rows = []

        class CountingSwayDesktop:
            sway = True
            def windows(inner):
                nonlocal windows_calls
                windows_calls += 1
                return list(rows)
            def place(inner, window, primary):
                moves.append((window['id'], primary))

        desktop = CountingSwayDesktop()
        policy = m.Policy(desktop, lambda: 'PRIMARY')
        observer = m.Observer.__new__(m.Observer)
        observer.desktop = desktop
        observer.policy = policy

        # 1. Ordinary opened window: single Sway get_tree read, placed on primary.
        rows[:] = [self.window(42, pid=self.pid, app='arbitrary-viewer')]
        with patch.object(m, 'source_of', return_value='thunderbird'):
            self.assertFalse(observer.new_window(42))
        self.assertEqual(windows_calls, 1)
        self.assertEqual(moves, [(42, 'PRIMARY')])

        # 2. Second window of an already-running viewer: still one read, not moved.
        rows[:] = [
            self.window(42, pid=self.pid, app='arbitrary-viewer'),
            self.window(43, pid=self.pid, app='arbitrary-viewer'),
        ]
        with patch.object(m, 'source_of', return_value='thunderbird'):
            self.assertFalse(observer.new_window(43))
        self.assertEqual(windows_calls, 2)
        self.assertEqual(moves, [(42, 'PRIMARY')])

        # 3. Source app's own window: one read, ignored.
        rows[:] = [self.window(44, pid=self.pid, app='thunderbird')]
        with patch.object(m, 'source_of', return_value='thunderbird'):
            self.assertFalse(observer.new_window(44))
        self.assertEqual(windows_calls, 3)
        self.assertEqual(moves, [(42, 'PRIMARY')])

    def test_hyprland_socket2_ignores_openwindow_and_watches_monitors(self):
        with tempfile.TemporaryDirectory(prefix='qsoo-',dir='/tmp') as tmp:
            sig='test-sig'
            sock_dir=Path(tmp)/'hypr'/sig
            sock_dir.mkdir(parents=True)
            sock_path=sock_dir/'.socket2.sock'
            server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(1)
            done=threading.Event()
            def feed():
                conn,_=server.accept()
                try:
                    conn.sendall(
                        b'openwindow>>1234,1,foot,Terminal\n'
                        b'openwindow>>5678,2,firefox,Browser\n'
                        b'monitoradded>>DP-3\n'
                        b'monitorremoved>>DP-3\n'
                        b'configreloaded>>\n'
                    )
                finally:
                    conn.close()
                    done.set()
            feeder=threading.Thread(target=feed,daemon=True)
            feeder.start()
            observer=m.Observer.__new__(m.Observer)
            class FakeDesktop:
                sway=False
                def windows(inner):
                    raise AssertionError('hyprctl clients must not be queried on openwindow')
            observer.desktop=FakeDesktop()
            observer.policy=self.policy
            idle_calls=[]
            timeout_calls=[]
            all_monitors=threading.Event()
            def fake_timeout(ms,cb,*args):
                timeout_calls.append((ms,cb))
                if len(timeout_calls)>=3:
                    all_monitors.set()
                return 1
            try:
                with patch.dict(os.environ,{'XDG_RUNTIME_DIR':tmp,'HYPRLAND_INSTANCE_SIGNATURE':sig}), \
                     patch.object(m.GLib,'idle_add',side_effect=lambda *a: idle_calls.append(a)), \
                     patch.object(m.GLib,'timeout_add',side_effect=fake_timeout):
                    observer.watch_windows()
                    self.assertTrue(done.wait(3))
                    self.assertTrue(all_monitors.wait(3))
                    time.sleep(0.05)
            finally:
                server.close()
                feeder.join(3)
            self.assertEqual(idle_calls,[])
            self.assertEqual(len(timeout_calls),3)
            self.assertTrue(all(ms==1000 and cb==observer.refresh_primary for ms,cb in timeout_calls))


def _query_origin_socket(sock_path, pid):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(0.5)
        client.connect(str(sock_path))
        client.sendall(json.dumps({'pid': pid}).encode())
        return json.loads(client.recv(64))


def _lock_is_free(lock_path):
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def _find_observer_pids(script_path, parent_pid=None):
    target = str(script_path).encode()
    pids = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / 'cmdline').read_bytes().split(b'\0')
            if not any(arg == target for arg in cmd):
                continue
            if parent_pid is not None:
                stat = (entry / 'stat').read_text()
                ppid = int(stat[stat.rindex(')') + 2:].split()[1])
                if ppid != int(parent_pid):
                    continue
            pids.append(int(entry.name))
        except (OSError, ValueError, IndexError):
            continue
    return sorted(pids)


def _find_child_pids(parent_pid):
    pids = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / 'stat').read_text()
            ppid = int(stat[stat.rindex(')') + 2:].split()[1])
            if ppid == int(parent_pid):
                pids.append(int(entry.name))
        except (OSError, ValueError, IndexError):
            continue
    return sorted(pids)


class Lifecycle(unittest.TestCase):
    def test_lock_held_skips_dbus_compositor_and_preserves_owner_files(self):
        with tempfile.TemporaryDirectory(prefix='qsoo-lock-', dir='/tmp') as tmp:
            work = Path(tmp)
            rt = work / 'r'
            rt.mkdir(mode=0o700)
            sock_p = rt / 'qs-open-origin.sock'
            state_p = rt / 'qs-open-origin.state'
            sock_p.write_text('OWNER_SOCKET')
            state_p.write_text('OWNER_STATE\n')
            lock_fd = os.open(rt / 'qs-open-origin.lock', os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            bus = None
            try:
                # 1. Direct Observer() must fail before any D-Bus or compositor call.
                with patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(rt), 'SWAYSOCK': str(rt / 'fake.sock')}), \
                     patch.object(m.Gio, 'bus_get_sync', side_effect=AssertionError('D-Bus must not be touched')), \
                     patch.object(m.Gio, 'dbus_address_get_for_bus_sync', side_effect=AssertionError('D-Bus must not be touched')), \
                     patch.object(m.Observer, 'primary', side_effect=AssertionError('primary() must not be called')):
                    with self.assertRaises(BlockingIOError):
                        m.Observer()
                self.assertEqual(sock_p.read_text(), 'OWNER_SOCKET')
                self.assertEqual(state_p.read_text(), 'OWNER_STATE\n')

                # 1b. acquire_lock closes lock_fd on non-BlockingIOError OSError as well.
                closed_fds = []
                real_close = os.close
                def tracking_close(fd):
                    closed_fds.append(fd)
                    real_close(fd)
                with patch.object(m.fcntl, 'flock', side_effect=OSError(5, 'I/O error')), \
                     patch.object(m.os, 'close', side_effect=tracking_close):
                    with self.assertRaises(OSError):
                        m.acquire_lock(rt / 'other.sock')
                self.assertEqual(len(closed_fds), 1)

                # 1c. Observer.close() still closes lock_fd if unlink() fails and closes child.stdout after wait().
                r_fd, w_fd = os.pipe()
                os.close(w_fd)
                fake_stdout = os.fdopen(r_fd, 'r')
                fake_lock = os.open(rt / 'close-test.lock', os.O_CREAT | os.O_RDWR, 0o600)
                class FakeChild:
                    def __init__(self, stream):
                        self.stdout = stream
                        self.waited = False
                    def terminate(self):
                        pass
                    def wait(self, timeout=None):
                        self.waited = True
                class FailingPath:
                    def unlink(self, missing_ok=False):
                        raise PermissionError('read-only runtime dir')
                    def with_suffix(self, suffix):
                        return self
                obs = m.Observer.__new__(m.Observer)
                obs.child = FakeChild(fake_stdout)
                obs._sway_thread = None
                obs._sock_watch = None
                obs._owner_sub = None
                obs.control = None
                obs.monitor = None
                obs.socket = None
                obs._owns_lock = True
                obs._socket_bound = True
                obs._state_written = True
                obs.path = FailingPath()
                obs.state_path = FailingPath()
                obs.lock = fake_lock
                obs.close()
                self.assertTrue(fake_stdout.closed)
                with self.assertRaises(OSError):
                    os.fstat(fake_lock)

                # 2. Subprocess execution on a private D-Bus: 0 monitors, 0 ipc/sway calls, intact owner files.
                bindir = work / 'bin'
                bindir.mkdir()
                sway_log = work / 'sway.calls'
                (bindir / 'swaymsg').write_text(f'#!/bin/sh\necho "$@" >> {str(sway_log)!r}\nexit 0\n')
                (bindir / 'swaymsg').chmod(0o755)
                stage = work / 'repo'
                (stage / 'scripts').mkdir(parents=True)
                ipc_log = work / 'ipc.calls'
                (stage / 'scripts/ipc.sh').write_text(f'#!/bin/sh\necho "$@" >> {str(ipc_log)!r}\necho HEADLESS-1\n')
                (stage / 'scripts/ipc.sh').chmod(0o755)
                shutil.copy2(REPO / 'scripts/open-origin.py', stage / 'scripts/open-origin.py')

                bus_err_path = work / 'dbus.log'
                with bus_err_path.open('w') as bus_err:
                    bus = subprocess.Popen(
                        ['dbus-daemon', '--session', '--nofork', '--print-address=1'],
                        stdout=subprocess.PIPE, stderr=bus_err, text=True, start_new_session=True,
                    )
                addr = bus.stdout.readline().strip()
                self.assertTrue(addr)
                env = dict(
                    os.environ,
                    XDG_RUNTIME_DIR=str(rt),
                    DBUS_SESSION_BUS_ADDRESS=addr,
                    SWAYSOCK=str(rt / 'fake.sock'),
                    PATH=f"{bindir}:{os.environ['PATH']}",
                )
                env.pop('HYPRLAND_INSTANCE_SIGNATURE', None)
                res = subprocess.run(
                    [sys.executable, str(stage / 'scripts/open-origin.py')],
                    env=env, capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(res.returncode, 1)
                self.assertIn('lock already held', res.stderr)
                self.assertFalse(ipc_log.exists())
                self.assertFalse(sway_log.exists())
                self.assertNotIn('became a monitor', bus_err_path.read_text())
                self.assertEqual(sock_p.read_text(), 'OWNER_SOCKET')
                self.assertEqual(state_p.read_text(), 'OWNER_STATE\n')
            finally:
                if bus is not None and bus.stdout is not None:
                    bus.stdout.close()
                cleanup_bench(None, bus)
                os.close(lock_fd)

    def test_owner_failure_after_lock_releases_lock_before_dbus(self):
        with tempfile.TemporaryDirectory(prefix='qsoo-fail-', dir='/tmp') as tmp:
            rt = Path(tmp) / 'r'
            rt.mkdir(mode=0o700)
            with patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(rt), 'SWAYSOCK': str(rt / 'fake.sock')}), \
                 patch.object(m.Observer, 'primary', side_effect=RuntimeError('not ready')), \
                 patch.object(m.Gio, 'bus_get_sync', side_effect=AssertionError('D-Bus must wait for primary()')):
                with self.assertRaises(RuntimeError):
                    m.Observer()
            self.assertTrue(_lock_is_free(rt / 'qs-open-origin.lock'))
            self.assertFalse((rt / 'qs-open-origin.sock').exists())
            self.assertFalse((rt / 'qs-open-origin.state').exists())

    def test_parent_death_terminates_observer_and_sway_subscriber(self):
        with tempfile.TemporaryDirectory(prefix='qsoo-pdeath-', dir='/tmp') as tmp:
            work = Path(tmp)
            rt = work / 'r'
            rt.mkdir(mode=0o700)
            bindir = work / 'bin'
            bindir.mkdir()
            sub_pid_file = work / 'swaymsg.pid'
            (bindir / 'swaymsg').write_text(
                f'#!/bin/sh\n'
                f'if [ "$1" = "-t" ] && [ "$2" = "get_outputs" ]; then\n'
                f'  echo \'[{{"name":"HEADLESS-1","active":true}}]\'\n'
                f'  exit 0\n'
                f'fi\n'
                f'echo $$ > {str(sub_pid_file)!r}\n'
                f'exec sleep 60\n'
            )
            (bindir / 'swaymsg').chmod(0o755)
            stage = work / 'repo'
            (stage / 'scripts').mkdir(parents=True)
            (stage / 'scripts/ipc.sh').write_text('#!/bin/sh\necho HEADLESS-1\n')
            (stage / 'scripts/ipc.sh').chmod(0o755)
            shutil.copy2(REPO / 'scripts/open-origin.py', stage / 'scripts/open-origin.py')

            bus = parent = None
            try:
                bus = subprocess.Popen(
                    ['dbus-daemon', '--session', '--nofork', '--print-address=1'],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, start_new_session=True,
                )
                addr = bus.stdout.readline().strip()
                self.assertTrue(addr)
                env = dict(
                    os.environ,
                    XDG_RUNTIME_DIR=str(rt),
                    DBUS_SESSION_BUS_ADDRESS=addr,
                    SWAYSOCK=str(rt / 'fake.sock'),
                    PATH=f"{bindir}:{os.environ['PATH']}",
                )
                env.pop('HYPRLAND_INSTANCE_SIGNATURE', None)
                parent = subprocess.Popen(
                    [
                        sys.executable, '-c',
                        'import subprocess, sys, time; '
                        'p = subprocess.Popen(["setpriv", "--pdeathsig", "TERM", sys.executable, sys.argv[1]]); '
                        'print(p.pid, flush=True); time.sleep(60)',
                        str(stage / 'scripts/open-origin.py'),
                    ],
                    env=env, stdout=subprocess.PIPE, text=True, start_new_session=True,
                )
                child_pid = int(parent.stdout.readline().strip())
                sock_p = rt / 'qs-open-origin.sock'
                wait_for(lambda: sock_p.exists() and sub_pid_file.exists(), 'observer socket and swaymsg subscriber', timeout=8)
                sub_pid = int(sub_pid_file.read_text().strip())
                self.assertFalse(_query_origin_socket(sock_p, os.getpid()))
                self.assertFalse(_lock_is_free(rt / 'qs-open-origin.lock'))

                # Abruptly kill parent (SIGKILL): pdeathsig TERM must terminate observer and swaymsg cleanly.
                os.kill(parent.pid, signal.SIGKILL)
                parent.wait(timeout=5)
                wait_for(
                    lambda: not Path(f'/proc/{child_pid}').exists() and not Path(f'/proc/{sub_pid}').exists(),
                    'observer and swaymsg terminated on parent death',
                    timeout=5,
                )
                self.assertFalse(sock_p.exists())
                self.assertTrue(_lock_is_free(rt / 'qs-open-origin.lock'))
            finally:
                for p in (parent, bus):
                    if p is not None and p.stdout is not None:
                        p.stdout.close()
                cleanup_bench(None, parent, bus)

    def test_qml_compositor_reload_backoff_and_steady_state(self):
        with tempfile.TemporaryDirectory(prefix='qsoo-qml-', dir='/tmp') as tmp:
            work = Path(tmp)
            root = work / 'shell'
            (root / 'services').mkdir(parents=True)
            (root / 'scripts').mkdir(parents=True)
            shutil.copy2(REPO / 'services/Compositor.qml', root / 'services/Compositor.qml')
            for name in ('open-origin.py', 'ipc.sh', 'desktop.sh'):
                shutil.copy2(REPO / f'scripts/{name}', root / f'scripts/{name}')
            bindir = install_stubs(work / 'bin')

            shell_qml = root / 'shell.qml'
            shell_qml.write_text('''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

ShellRoot {
    readonly property var comp: Compositor

    IpcHandler {
        target: "outputs"
        function primaryName(): string {
            return Compositor.outputs.length > 0 ? Compositor.outputs[0].name : "";
        }
    }

    IpcHandler {
        target: "probe"
        function state(): string {
            return JSON.stringify({
                enabled: Compositor.externalOpensEnabled,
                failures: Compositor.externalOpensFailures,
                baseMs: Compositor.externalOpensBaseMs,
                maxMs: Compositor.externalOpensMaxMs,
                stableMs: Compositor.externalOpensStableMs,
                delays: [1, 2, 3, 4, 5, 6].map(n => Compositor.externalOpensDelay(n)),
                stopping: Compositor.externalOpensStopping,
                outputs: Compositor.outputs.map(o => o.name)
            });
        }
        function setTimings(baseMs: int, maxMs: int, stableMs: int): string {
            Compositor.externalOpensBaseMs = baseMs;
            Compositor.externalOpensMaxMs = maxMs;
            Compositor.externalOpensStableMs = stableMs;
            return "ok";
        }
        function stopObserver(): string {
            Compositor.stopExternalOpens();
            return "stopped";
        }
    }
}
''')
            env, rt = isolated_env(work, bindir=bindir)
            comp = bus = qs_proc = None
            held_lock_fd = None
            try:
                comp, _ = start_compositor(work, rt, env, compositor='sway')
                bus_log = work / 'dbus.log'
                with bus_log.open('w') as bus_err:
                    bus = subprocess.Popen(
                        ['dbus-daemon', '--session', '--nofork', '--print-address=1'],
                        stdout=subprocess.PIPE, stderr=bus_err, text=True, start_new_session=True,
                    )
                addr = bus.stdout.readline().strip()
                self.assertTrue(addr)
                env['DBUS_SESSION_BUS_ADDRESS'] = addr

                observer_script = root / 'scripts/open-origin.py'
                sock_p = rt / 'qs-open-origin.sock'
                lock_p = rt / 'qs-open-origin.lock'
                session = Path(env['SWAYSOCK']).stem
                pidfile = rt / f'qs-desktop.{session}.pid'

                # 1. Under general QS_TEST=1 without opt-in, observer must stay disabled.
                qs_disabled_log = work / 'qs-disabled.log'
                with qs_disabled_log.open('w') as f:
                    qs_proc = subprocess.Popen(
                        ['qs', '-p', str(root)], env=env, stdin=subprocess.DEVNULL,
                        stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
                    )
                wait_for(lambda: 'Configuration Loaded' in qs_disabled_log.read_text(), 'disabled startup', proc=qs_proc)
                st_disabled = json.loads(qs_ipc(qs_proc.pid, 'probe', 'state', env=env))
                self.assertFalse(st_disabled['enabled'])
                self.assertEqual(st_disabled['baseMs'], 5000)
                self.assertEqual(st_disabled['maxMs'], 60000)
                self.assertEqual(st_disabled['stableMs'], 30000)
                self.assertEqual(st_disabled['delays'], [5000, 10000, 20000, 40000, 60000, 60000])
                time.sleep(0.3)
                self.assertEqual(_find_observer_pids(observer_script, qs_proc.pid), [])
                self.assertFalse(sock_p.exists())
                cleanup_bench(None, qs_proc)
                qs_proc = None
                assert_clean_log(qs_disabled_log)

                # 2. Explicitly enable open-origin on this private bus + isolated Sway.
                env_active = dict(env, QS_OPEN_ORIGIN_TEST='1')
                qs_log = work / 'qs-active.log'
                with qs_log.open('w') as f:
                    qs_proc = subprocess.Popen(
                        ['qs', '-p', str(root)], env=env_active, stdin=subprocess.DEVNULL,
                        stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
                    )
                pidfile.write_text(f'{qs_proc.pid}\n')
                wait_for(lambda: 'Configuration Loaded' in qs_log.read_text(), 'active startup', proc=qs_proc)
                wait_for(
                    lambda: (
                        len(_find_observer_pids(observer_script, qs_proc.pid)) == 1
                        and _query_origin_socket(sock_p, os.getpid()) is False
                    ),
                    'initial observer ownership', timeout=10, proc=qs_proc,
                )
                pid1 = _find_observer_pids(observer_script, qs_proc.pid)[0]
                # Steady state: no relaunch, single owner.
                time.sleep(1.0)
                self.assertEqual(_find_observer_pids(observer_script, qs_proc.pid), [pid1])
                self.assertEqual(_find_observer_pids(observer_script), [pid1])

                # 3. QML reload: old observer terminates, new generation takes single ownership cleanly.
                shell_qml.write_text(shell_qml.read_text() + '\n// reload-1\n')
                wait_for(lambda: qs_log.read_text().count('Configuration Loaded') >= 2, 'reload 1', proc=qs_proc)
                wait_for(
                    lambda: (
                        not Path(f'/proc/{pid1}').exists()
                        and len(_find_observer_pids(observer_script, qs_proc.pid)) == 1
                        and _find_observer_pids(observer_script, qs_proc.pid)[0] != pid1
                        and _query_origin_socket(sock_p, os.getpid()) is False
                    ),
                    'new observer after QML reload',
                    timeout=10,
                    proc=qs_proc,
                )
                pid2 = _find_observer_pids(observer_script, qs_proc.pid)[0]
                # Steady state after reload: still a single owner, no relaunch.
                time.sleep(1.0)
                self.assertEqual(_find_observer_pids(observer_script, qs_proc.pid), [pid2])
                self.assertEqual(_find_observer_pids(observer_script), [pid2])

                # 4. Backoff while lock is held by another owner + 0 D-Bus BecomeMonitor for contenders + reset after stable period.
                qs_ipc(qs_proc.pid, 'probe', 'setTimings', 120, 480, 450, env=env_active)
                os.kill(pid2, signal.SIGTERM)
                wait_for(lambda: not Path(f'/proc/{pid2}').exists() and _lock_is_free(lock_p), 'pid2 stopped cleanly', timeout=5)
                held_lock_fd = os.open(lock_p, os.O_CREAT | os.O_RDWR, 0o600)
                fcntl.flock(held_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                sock_p.write_text('CONTENDER_MUST_NOT_TOUCH')
                monitors_before = sum('became a monitor' in l for l in bus_log.read_text().splitlines())

                # Wait for progressive failures up to >= 4 (120 -> 240 -> 480 -> 480 ms).
                t_backoff_start = time.monotonic()
                wait_for(
                    lambda: json.loads(qs_ipc(qs_proc.pid, 'probe', 'state', env=env_active))['failures'] >= 4,
                    'backoff failures >= 4',
                    timeout=8,
                    proc=qs_proc,
                )
                backoff_elapsed = time.monotonic() - t_backoff_start
                # 120 + 240 + 480 = 840 ms minimum across failures 1..4 (proves spacing, not tight retry).
                self.assertGreaterEqual(backoff_elapsed, 0.70, f'backoff too fast: {backoff_elapsed:.3f}s')
                self.assertEqual(sock_p.read_text(), 'CONTENDER_MUST_NOT_TOUCH')
                monitors_during = sum('became a monitor' in l for l in bus_log.read_text().splitlines())
                self.assertEqual(monitors_during, monitors_before, 'contender must never register D-Bus monitor')

                # Release the external lock: next attempt succeeds, replaces sentinel socket, and resets failures after stableMs.
                os.close(held_lock_fd)
                held_lock_fd = None
                wait_for(
                    lambda: (
                        len(_find_observer_pids(observer_script, qs_proc.pid)) == 1
                        and _query_origin_socket(sock_p, os.getpid()) is False
                    ),
                    'observer recovers after lock release',
                    timeout=5,
                    proc=qs_proc,
                )
                pid3 = _find_observer_pids(observer_script, qs_proc.pid)[0]
                wait_for(
                    lambda: json.loads(qs_ipc(qs_proc.pid, 'probe', 'state', env=env_active))['failures'] == 0,
                    'failures reset after stable period',
                    timeout=5,
                    proc=qs_proc,
                )

                # Isolated crash after stable period: recovers quickly at base delay (~120 ms), not max backoff (480 ms).
                t_crash = time.monotonic()
                os.kill(pid3, signal.SIGTERM)
                wait_for(
                    lambda: (
                        not Path(f'/proc/{pid3}').exists()
                        and len(_find_observer_pids(observer_script, qs_proc.pid)) == 1
                        and _find_observer_pids(observer_script, qs_proc.pid)[0] != pid3
                        and _query_origin_socket(sock_p, os.getpid()) is False
                    ),
                    'quick recovery after isolated stop',
                    timeout=3,
                    proc=qs_proc,
                )
                recovery_elapsed = time.monotonic() - t_crash
                self.assertLess(recovery_elapsed, 0.45, f'isolated recovery took too long: {recovery_elapsed:.3f}s')
                pid4 = _find_observer_pids(observer_script, qs_proc.pid)[0]

                # 5. Explicit stop (Component.onDestruction path): terminates observer and suppresses retries.
                qs_ipc(qs_proc.pid, 'probe', 'stopObserver', env=env_active)
                wait_for(lambda: not Path(f'/proc/{pid4}').exists(), 'explicit stopObserver', timeout=5)
                time.sleep(0.35)
                self.assertEqual(_find_observer_pids(observer_script, qs_proc.pid), [])
                self.assertFalse(sock_p.exists())
                self.assertTrue(_lock_is_free(lock_p))

                # 6. Reload once more, then SIGKILL Quickshell itself: pdeathsig TERM kills observer + swaymsg.
                shell_qml.write_text(shell_qml.read_text() + '\n// reload-2\n')
                wait_for(lambda: qs_log.read_text().count('Configuration Loaded') >= 3, 'reload 2', proc=qs_proc)
                wait_for(
                    lambda: (
                        len(_find_observer_pids(observer_script, qs_proc.pid)) == 1
                        and _query_origin_socket(sock_p, os.getpid()) is False
                    ),
                    'observer active before parent SIGKILL',
                    timeout=10,
                    proc=qs_proc,
                )
                pid5 = _find_observer_pids(observer_script, qs_proc.pid)[0]
                sway_children = wait_for(lambda: _find_child_pids(pid5), 'swaymsg child of observer', timeout=5)
                assert_clean_log(qs_log)

                os.kill(qs_proc.pid, signal.SIGKILL)
                qs_proc.wait(timeout=5)
                wait_for(
                    lambda: not Path(f'/proc/{pid5}').exists() and all(not Path(f'/proc/{p}').exists() for p in sway_children),
                    'observer and swaymsg killed on Quickshell SIGKILL',
                    timeout=5,
                )
                self.assertFalse(sock_p.exists())
                self.assertTrue(_lock_is_free(lock_p))
            finally:
                if held_lock_fd is not None:
                    os.close(held_lock_fd)
                if bus is not None and bus.stdout is not None:
                    bus.stdout.close()
                cleanup_bench(rt, qs_proc, bus, comp)


if __name__=='__main__':unittest.main()
