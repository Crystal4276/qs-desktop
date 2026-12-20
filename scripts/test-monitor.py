"""Membership fixtures, indexing/scale checks, simulated signals, Sway failure refusal, and Monitor QML checks."""
import importlib.util
import io
import json
from unittest.mock import MagicMock, patch
from pathlib import Path
import os
import re
import shutil
import signal
import statistics
import subprocess
import unittest
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.wayland_input import stop_proc_group, unmount_portal_doc

spec = importlib.util.spec_from_file_location('monitor', Path(__file__).with_name('monitor-processes.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def row(pid, args, parent=1, uid=None, start='10', name=None, ticks=1, memory=1024):
    return dict(pid=pid, key=f'{pid}:{start}', start=start, ppid=parent,
                uid=os.getuid() if uid is None else uid,
                name=m.executable(args) if name is None else name,
                args=args, ticks=ticks, memory=memory)

def entry(identity, *args, startup_class=''):
    d = dict(id=identity, name=identity, command=list(args))
    if startup_class:
        d['startupClass'] = startup_class
    return d


def reference_identify(rows, entries, previous, windows=()):
    """Unindexed reference matching algorithm to verify exact equivalence."""
    catalog = []
    for e in entries:
        args = e.get('command', [])
        exe = m.executable(args)
        if exe:
            catalog.append((e, exe, m.options(args)))
    assigned = {}
    bypid = {p['pid']: p for p in rows}
    labels = {}
    uid = os.getuid()
    for p in rows:
        if p['uid'] != uid:
            continue
        args, opts = p['args'], m.options(p['args'])
        exe = m.executable(args)
        if '--type' in opts:
            continue
        candidates = []
        for e, wanted, flags in catalog:
            if exe != wanted and p['name'] != wanted:
                continue
            disc = [k for k in ('--user-data-dir', '--class', '--name', '--app-id', '--app') if k in flags]
            if '--user-data-dir' in flags:
                disc = ['--user-data-dir']
            if any(opts.get(k) != flags[k] for k in disc):
                continue
            if not disc and any(k in opts for k in ('--app', '--app-id', '--user-data-dir')):
                continue
            candidates.append((len(disc), e))
        if candidates:
            score = max(c[0] for c in candidates)
            best = [e for s, e in candidates if s == score]
            if len({e['id'] for e in best}) == 1:
                assigned[p['key']] = best[0]['id']
                labels[best[0]['id']] = best[0]['name']
        if p['key'] not in assigned and ('--app' in opts or '--app-id' in opts) and opts.get('--user-data-dir'):
            ident = 'profile:' + opts['--user-data-dir']
            assigned[p['key']] = ident
            labels[ident] = 'Web app (' + os.path.basename(opts['--user-data-dir']) + ')'
    win_list = () if windows is None else windows
    for w in win_list:
        p = bypid.get(w['pid'])
        if not p or p['uid'] != uid or p['key'] in assigned:
            continue
        app = w['appId']
        matches = [e for e in entries if app.lower() in
                   (e['id'].removesuffix('.desktop').lower(), e.get('startupClass', '').lower())]
        ident = matches[0]['id'] if len(matches) == 1 else 'window:' + app
        assigned[p['key']] = ident
        labels[ident] = matches[0]['name'] if len(matches) == 1 else app
    profiles = {}
    for p in rows:
        profile = m.options(p['args']).get('--user-data-dir')
        if not profile and m.executable(p['args']) == 'chromium':
            profile = str(Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'chromium')
        if profile and p['key'] in assigned:
            profiles[profile] = assigned[p['key']]
    for p in rows:
        opts = m.options(p['args'])
        matches = {ident for profile, ident in profiles.items()
                   if opts.get('--user-data-dir') == profile
                   or opts.get('--database', '').startswith(profile.rstrip('/') + '/')}
        if len(matches) == 1 and p['uid'] == uid and p['key'] not in assigned:
            assigned[p['key']] = matches.pop()
    for p in rows:
        old = previous.get(p['key'])
        if old and p['uid'] == uid and p['key'] not in assigned:
            assigned[p['key']] = old['id']
            labels.setdefault(old['id'], old['name'])
    def owner(p, seen):
        key = p['key']
        if key in assigned:
            return assigned[key]
        if key in seen or p['uid'] != uid:
            return None
        parent = bypid.get(p['ppid'])
        res = owner(parent, seen | {key}) if parent else None
        if res:
            assigned[key] = res
        return res
    for p in rows:
        owner(p, set())
    groups = {}
    for p in rows:
        ident = assigned.get(p['key'])
        if not ident:
            continue
        g = groups.setdefault(ident, dict(id=ident, name=labels[ident], members=[], roots=[]))
        g['members'].append(p['key'])
        parent = bypid.get(p['ppid'])
        if not parent or assigned.get(parent['key']) != ident:
            g['roots'].append(p['key'])
    win_apps = {}
    for w in win_list:
        win_apps.setdefault(w['pid'], set()).add(w['appId'])
    for g in groups.values():
        g['blocked'] = any(len(win_apps.get(bypid[int(k.split(':')[0])]['pid'], set())) > 1 for k in g['members'])
        g['sharingUnverified'] = windows is None
    return list(groups.values())

class MonitorTests(unittest.TestCase):

    def setUp(self):
        self.entries = [entry('browser', 'chromium'), entry('chat', 'chromium', '--user-data-dir=/profiles/chat', '--app=https://chat'), entry('mail', 'chromium', '--user-data-dir=/profiles/mail', '--app=https://mail'), entry('terminal', 'terminal'), entry('editor', 'editor')]
        self.rows = [row(10, ['chromium']), row(11, ['chromium', '--type=renderer'], 10), row(20, ['chromium', '--user-data-dir=/profiles/chat', '--app=https://chat/deep']), row(21, ['chromium', '--type=renderer', '--user-data-dir=/profiles/chat'], 20), row(30, ['chromium', '--user-data-dir=/profiles/mail', '--app=https://mail']), row(40, ['terminal']), row(41, ['editor'], 40), row(42, ['worker'], 41), row(50, ['editor']), row(60, ['daemon']), row(70, ['editor'], uid=os.getuid() + 1)]

    def groups(self, rows=None, previous=None):
        return {g['id']: g for g in m.identify(self.rows if rows is None else rows, self.entries, previous or {})}

    def test_cpu_total_includes_guest_once(self):
        output = io.StringIO()
        with patch.object(m, 'snapshot', return_value=[]), patch.object(m, 'windows', return_value=[]), \
                patch.object(m.Path, 'read_text', return_value='cpu 200 20 30 1000 5 2 3 0 150 10\ncpu0 0'), \
                patch('sys.stdin', io.StringIO('{}')), patch('sys.stdout', output):
            m.main()
        self.assertEqual(json.loads(output.getvalue())['total'], 1260)

    def test_groups_and_boundaries(self):
        groups = self.groups()
        self.assertEqual(groups['browser']['members'], ['10:10', '11:10'])
        self.assertEqual(groups['chat']['members'], ['20:10', '21:10'])
        self.assertEqual(groups['mail']['members'], ['30:10'])
        self.assertEqual(groups['terminal']['members'], ['40:10'])
        self.assertEqual(groups['editor']['members'], ['41:10', '42:10', '50:10'])
        self.assertEqual(groups['editor']['roots'], ['41:10', '50:10'])

    def test_orphan_and_reused_pid(self):
        previous = {'21:10': dict(id='chat', name='chat')}
        self.assertEqual(self.groups([row(21, ['worker'])], previous)['chat']['members'], ['21:10'])
        self.assertEqual(self.groups([row(21, ['worker'], start='11')], previous), {})

    def test_ambiguous_launcher(self):
        self.entries.append(entry('other-browser', 'chromium'))
        self.assertNotIn('browser', self.groups())
        self.assertIn('chat', self.groups())

    def test_unknown_profile(self):
        groups = self.groups([row(80, ['chromium', '--app=https://unknown', '--user-data-dir=/profiles/new'])])
        self.assertEqual(list(groups), ['profile:/profiles/new'])

    def test_open_file_relay(self):
        self.entries.append(entry('word', '/repo/open-file', '--', 'chromium', '--user-data-dir=/profiles/word', '--app=https://word'))
        groups = self.groups([row(80, ['chromium', '--user-data-dir=/profiles/word', '--app=https://word/doc'])])
        self.assertEqual(list(groups), ['word'])

    def test_title_arguments(self):
        self.assertEqual(m.arguments(b'chromium --type=renderer --user-data-dir="/a b"\x00'), ['chromium', '--type=renderer', '--user-data-dir=/a b'])

    def test_window_wrappers_and_shared_host(self):
        rows = [row(80, ['/usr/lib/terminal-server']), row(81, ['worker'], 80)]
        groups = m.identify(rows, self.entries, {}, [dict(pid=80, appId='terminal')])
        self.assertEqual(groups[0]['members'], ['80:10', '81:10'])
        self.assertFalse(groups[0]['blocked'])
        groups = m.identify(rows, self.entries, {}, [dict(pid=80, appId='terminal'), dict(pid=80, appId='editor')])
        self.assertTrue(groups[0]['blocked'])
        self.assertTrue(m.stop(dict(application=groups[0]['id'], members=['80:10'], roots=['80:10']), rows, groups))

    def test_initial_orphan_crash_handler(self):
        rows = self.rows + [row(90, ['crashpad', '--database=/profiles/chat/Crash Reports'])]
        self.assertIn('90:10', self.groups(rows)['chat']['members'])

    def test_confirmation_scope(self):
        request = dict(application='editor', members=['41:10', '42:10'], roots=['41:10'])
        sent = []
        old = m.send_one
        m.send_one = lambda key, force: sent.append(key)
        try:
            rows = self.rows + [row(43, ['new-worker'], 41)]
            m.stop(request, rows, list(self.groups(rows).values()))
            self.assertEqual(set(sent), {'41:10', '42:10', '43:10'})
        finally:
            m.send_one = old

    def test_real_signals_and_identity(self):
        for force in (False, True):
            child = subprocess.Popen(['sleep', '30'])
            try:
                p = next((p for p in m.snapshot() if p['pid'] == child.pid))
                with self.assertRaises(PermissionError):
                    m.send_one(f'{child.pid}:0', force)
                self.assertIsNone(child.poll())
                m.send_one(p['key'], force)
                self.assertEqual(child.wait(timeout=3), -int(signal.SIGKILL if force else signal.SIGTERM))
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()

    def test_indexed_equivalence_and_scale(self):
        uid = os.getuid()
        entries = [entry('browser', 'chromium', startup_class='chromium')]
        for i in range(1, 500):
            if i % 10 == 0:
                entries.append(entry(f'webapp-{i}', '/repo/open-file', '--', 'chromium',
                                     f'--user-data-dir=/profiles/app{i}', f'--app=https://app{i}.example'))
            elif i % 10 == 1:
                entries.append(entry(f'envapp-{i}', 'env', 'FOO=1', f'appbin-{i}', '--flag'))
            else:
                entries.append(entry(f'app-{i}', f'/usr/bin/appbin-{i}', startup_class=f'app-{i}'))
        rows = []
        for idx in range(1000):
            pid = 1000 + idx
            if idx % 20 == 0:
                app_i = ((idx // 20) * 10) % 500
                args = ['chromium'] if app_i == 0 else ['chromium', f'--user-data-dir=/profiles/app{app_i}', f'--app=https://app{app_i}.example/sub']
                rows.append(row(pid, args, name='chromium', ticks=10 + (idx % 7), memory=4096))
            elif idx % 20 == 1:
                rows.append(row(pid, ['chromium', '--type=renderer'], parent=pid - 1, name='chromium', ticks=3, memory=2048))
            elif idx % 5 == 0:
                app_i = (idx % 499) + 1
                args = (['chromium', f'--user-data-dir=/profiles/app{app_i}', f'--app=https://app{app_i}.example']
                        if app_i % 10 == 0 else [f'/usr/bin/appbin-{app_i}'])
                rows.append(row(pid, args, ticks=5, memory=8192))
            elif idx % 5 == 1:
                rows.append(row(pid, ['worker'], parent=pid - 1, ticks=2, memory=1024))
            else:
                rows.append(row(pid, [f'/usr/bin/misc-{idx}'], uid=uid if idx % 2 == 0 else uid + 1, ticks=1, memory=512))
        # Extra edge cases: crashpad orphan, unknown profile, wrapper + child, shared host, process-name-only match, previous orphan.
        rows.extend([
            row(9001, ['crashpad', '--database=/profiles/app10/Crash Reports'], ticks=4, memory=256),
            row(9002, ['chromium', '--user-data-dir=/profiles/new-web', '--app=https://new.example'], name='chromium', ticks=6, memory=512),
            row(9003, ['/usr/lib/wrapper'], name='wrapper', ticks=8, memory=1024),
            row(9004, ['child-worker'], parent=9003, ticks=2, memory=512),
            row(9005, ['/usr/bin/renamed-exec'], name='appbin-2', ticks=9, memory=2048),
            row(9006, ['orphan'], ticks=1, memory=128),
        ])
        wins = [dict(pid=9003, appId='app-3'), dict(pid=9003, appId='app-4')]
        previous = {'9006:10': dict(id='app-5', name='app-5')}

        expected = reference_identify(rows, entries, previous, wins)
        actual = m.identify(rows, entries, previous, wins)
        self.assertEqual(actual, expected)
        bykey = {r['key']: r for r in rows}
        self.assertEqual(
            [(g['id'], len(g['members']), sum(bykey[k]['ticks'] for k in g['members']), sum(bykey[k]['memory'] for k in g['members'])) for g in actual],
            [(g['id'], len(g['members']), sum(bykey[k]['ticks'] for k in g['members']), sum(bykey[k]['memory'] for k in g['members'])) for g in expected],
        )

        # Indexed lookup on 1000 processes x 1000 applications must stay fast.
        entries_1000 = entries + [entry(f'extra-{i}', f'/usr/bin/extra-{i}') for i in range(500)]
        samples = []
        for _ in range(9):
            t0 = time.perf_counter()
            m.identify(rows, entries_1000, previous, wins)
            samples.append((time.perf_counter() - t0) * 1000.0)
        self.assertLess(statistics.median(samples), 35.0, f'Expected indexed identify < 35 ms, got {samples}')

    def test_simulated_signals_and_identity_checks(self):
        uid = os.getuid()
        stat_ok = f'4242 (fake-app) S ' + ' '.join(['0'] * 18 + ['98765'])
        sent = []
        closed = []

        def fake_stat(path_self):
            res = MagicMock()
            res.st_uid = fake_uid[0]
            return res

        fake_uid = [uid]
        with patch.object(m.os, 'pidfd_open', return_value=77) as pidfd_open, \
             patch.object(m.os, 'close', side_effect=lambda fd: closed.append(fd)), \
             patch.object(m.signal, 'pidfd_send_signal', side_effect=lambda fd, sig: sent.append((fd, sig))), \
             patch.object(m.Path, 'stat', fake_stat), \
             patch.object(m.Path, 'read_text', return_value=stat_ok):
            # Matching UID + matching starttime -> SIGTERM then SIGKILL
            m.send_one('4242:98765', False)
            m.send_one('4242:98765', True)
            self.assertEqual(sent, [(77, signal.SIGTERM), (77, signal.SIGKILL)])
            self.assertEqual(closed, [77, 77])
            pidfd_open.assert_called_with(4242)

            # Reused PID (wrong starttime) -> PermissionError, no signal sent, fd still closed
            sent.clear()
            closed.clear()
            with self.assertRaises(PermissionError):
                m.send_one('4242:11111', False)
            self.assertEqual(sent, [])
            self.assertEqual(closed, [77])

            # Different UID -> PermissionError, no signal sent, fd still closed
            fake_uid[0] = uid + 1
            closed.clear()
            with self.assertRaises(PermissionError):
                m.send_one('4242:98765', True)
            self.assertEqual(sent, [])
            self.assertEqual(closed, [77])

    def test_windows_empty_vs_sway_failure_and_grouped_stop_refusal(self):
        # 1. Sway returns valid empty tree -> [] (verified), grouped stop allowed (simulated signals)
        empty_tree = subprocess.CompletedProcess(['swaymsg'], 0, stdout=b'{"type":"root","nodes":[],"floating_nodes":[]}', stderr=b'')
        with patch.dict(os.environ, {'SWAYSOCK': '/tmp/fake-sway.sock'}, clear=False), \
             patch.object(m.subprocess, 'run', return_value=empty_tree):
            w = m.windows({})
            self.assertEqual(w, [])
            self.assertIsNotNone(w)
        groups_ok = m.identify(self.rows, self.entries, {}, [])
        editor_ok = next(g for g in groups_ok if g['id'] == 'editor')
        self.assertFalse(editor_ok['blocked'])
        self.assertFalse(editor_ok['sharingUnverified'])
        sent = []
        with patch.object(m, 'send_one', side_effect=lambda k, f: sent.append((k, f))):
            errs = m.stop(dict(application='editor', members=editor_ok['members'], roots=editor_ok['roots'], force=False),
                          self.rows, groups_ok, windows_verified=True)
        self.assertEqual(errs, [])
        self.assertEqual({k for k, _ in sent}, set(editor_ok['members']))

        # 2. Sway failure modes -> windows() returns None (distinct from [])
        failure_cases = [
            patch.object(m.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['swaymsg'])),
            patch.object(m.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['swaymsg'], 2)),
            patch.object(m.subprocess, 'run', side_effect=OSError('swaymsg missing')),
            patch.object(m.subprocess, 'run', return_value=subprocess.CompletedProcess(['swaymsg'], 0, stdout=b'not-json', stderr=b'')),
            patch.object(m.subprocess, 'run', return_value=subprocess.CompletedProcess(['swaymsg'], 0, stdout=b'[]', stderr=b'')),
        ]
        for cm in failure_cases:
            with patch.dict(os.environ, {'SWAYSOCK': '/tmp/fake-sway.sock'}, clear=False), cm:
                self.assertIsNone(m.windows({}))

        # 3. Unverified window list -> identify marks sharingUnverified=True and stop refuses grouped termination
        groups_unverified = m.identify(self.rows, self.entries, {}, None)
        editor_unverified = next(g for g in groups_unverified if g['id'] == 'editor')
        self.assertFalse(editor_unverified['blocked'])
        self.assertTrue(editor_unverified['sharingUnverified'])
        sent.clear()
        with patch.object(m, 'send_one', side_effect=lambda k, f: sent.append((k, f))):
            # Even 3-arg call refuses via group['sharingUnverified']
            errs = m.stop(dict(application='editor', members=editor_unverified['members'], roots=editor_unverified['roots']),
                          self.rows, groups_unverified)
        self.assertTrue(errs)
        self.assertIn('Unable to verify', errs[0])
        self.assertEqual(sent, [])

        # 4. Single-process termination (no application key) remains allowed with identity check even when Sway fails
        with patch.object(m, 'send_one', side_effect=lambda k, f: sent.append((k, f))):
            errs = m.stop(dict(members=['41:10'], roots=['41:10'], force=False),
                          self.rows, groups_unverified, windows_verified=False)
        self.assertEqual(errs, [])
        self.assertEqual(sent, [('41:10', False)])

        # 5. End-to-end main() on Sway failure refuses grouped stop even for a wrapper-only app missing from groups
        output = io.StringIO()
        sent.clear()
        req = dict(action='stop', application='window:wrapper-app', members=['40:10'], roots=['40:10'], entries=self.entries, previous={})
        with patch.dict(os.environ, {'SWAYSOCK': '/tmp/fake-sway.sock'}, clear=False), \
             patch.object(m.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['swaymsg'])), \
             patch.object(m, 'snapshot', return_value=self.rows), \
             patch.object(m, 'send_one', side_effect=lambda k, f: sent.append((k, f))), \
             patch('sys.stdin', io.StringIO(json.dumps(req))), patch('sys.stdout', output):
            m.main()
        reply = json.loads(output.getvalue())
        self.assertTrue(reply['errors'])
        self.assertIn('Unable to verify', reply['errors'][0])
        self.assertEqual(sent, [])

        # 6. Non-Sway (e.g. Hyprland): explicit windows=None is unverified, windows=[] is verified
        env_no_sway = {k: v for k, v in os.environ.items() if k != 'SWAYSOCK'}
        with patch.dict(os.environ, env_no_sway, clear=True):
            self.assertIsNone(m.windows({'windows': None}))
            self.assertEqual(m.windows({'windows': []}), [])


class MonitorQmlTests(unittest.TestCase):

    def test_qml_index_gpu_dedup_stop_refusal_and_panel_closed(self):
        harness = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services
import qs.modules.monitor

ShellRoot {
    id: root
    MonitorPanel { id: panel }

    function find(item, name) {
        if (!item) return null;
        if (item.objectName === name) return item;
        for (const child of item.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }

    IpcHandler {
        target: "monitor-test"

        function seedIndexed(): string {
            Monitor.processes = [
                { key: "100:10", pid: 100, user: Monitor.me, name: "browser", cpu: 12.5, memory: 1000, gpu: 5, gpuClients: { "0000:00:02.0:7": 3, "0000:00:02.0:8": 2 } },
                { key: "101:10", pid: 101, user: Monitor.me, name: "renderer", cpu: 7.5, memory: 2000, gpu: 3, gpuClients: { "0000:00:02.0:7": 3 } },
                { key: "200:10", pid: 200, user: Monitor.me, name: "chat", cpu: 4.0, memory: 500, gpu: 6, gpuClients: {} }
            ];
            Monitor.applicationGroups = [
                { id: "browser", name: "Browser", members: ["100:10", "101:10", "100:10"], roots: ["100:10"], blocked: false, sharingUnverified: false },
                { id: "chat", name: "Chat", members: ["200:10"], roots: ["200:10"], blocked: false, sharingUnverified: true }
            ];
            const b = Monitor.applications.find(a => a.id === "browser");
            const c = Monitor.applications.find(a => a.id === "chat");
            panel.select("browser");
            const endBtn = root.find(panel.frameItem, "monitor-end-btn");
            const forceBtn = root.find(panel.frameItem, "monitor-force-btn");
            const browserEndEnabled = endBtn?.enabled ?? false;
            const browserForceEnabled = forceBtn?.enabled ?? false;
            panel.select("chat");
            const warn = root.find(panel.frameItem, "monitor-group-warning");
            return JSON.stringify({
                indexSize: Monitor.processByKey.size,
                has100: Monitor.processByKey.get("100:10")?.name ?? "",
                browserCount: b?.count ?? -1,
                browserCpu: b?.cpu ?? -1,
                browserMem: b?.memory ?? -1,
                browserGpu: b?.gpu ?? -1,
                chatGpu: c?.gpu ?? -1,
                chatUnverified: c?.sharingUnverified ?? false,
                browserEndEnabled: browserEndEnabled,
                browserForceEnabled: browserForceEnabled,
                chatEndEnabled: endBtn?.enabled ?? true,
                chatForceEnabled: forceBtn?.enabled ?? true,
                warnVisible: warn?.visible ?? false,
                warnText: warn?.text ?? ""
            });
        }

        function triggerUnverifiedStop(): void {
            Monitor.executeStop({
                application: "chat",
                members: ["200:10"],
                roots: ["200:10"],
                force: false,
                windows: null
            });
        }

        function stopState(): string {
            const errItem = root.find(panel.frameItem, "monitor-stop-error");
            return JSON.stringify({
                stopError: Monitor.stopError,
                errVisible: errItem?.visible ?? false,
                errText: errItem?.text ?? ""
            });
        }

        function openPanel(): void { panel.toggle(null); }
        function closePanel(): void { panel.close(); }

        function samplingState(): string {
            return JSON.stringify({
                users: Monitor.users,
                active: Monitor.active,
                previousTotal: Monitor.previousTotal,
                procCount: Monitor.processes.length,
                gpu: Monitor.gpu,
                requestWindows: Monitor.requestData().windows
            });
        }
    }
}
'''
        with tempfile.TemporaryDirectory(prefix='qs-mon-qml-', dir='/tmp') as tmp:
            work = Path(tmp)
            root = work / 'shell'
            shutil.copytree(REPO, root, ignore=shutil.ignore_patterns('.git', '.shots', '.agents', '.codex', '__pycache__', '*.zip'))
            (root / 'shell.qml').write_text(harness)
            rt = work / 'r'
            rt.mkdir(mode=0o700)
            env = dict(
                os.environ,
                QT_QPA_PLATFORM='offscreen',
                XDG_RUNTIME_DIR=str(rt),
                XDG_STATE_HOME=str(work / 'state'),
                XDG_CACHE_HOME=str(work / 'cache'),
                QS_TEST='1',
                NO_COLOR='1',
                NO_AT_BRIDGE='1',
                GIO_USE_VFS='local',
                GVFS_DISABLE_FUSE='1',
            )
            for k in ('SWAYSOCK', 'I3SOCK', 'HYPRLAND_INSTANCE_SIGNATURE', 'WAYLAND_DISPLAY', 'DISPLAY', 'DBUS_SESSION_BUS_ADDRESS'):
                env.pop(k, None)

            def run_out(*args):
                return subprocess.check_output(args, env=env, text=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15).strip()

            def wait_for(pred, desc, proc):
                deadline = time.monotonic() + 15
                last = None
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        raise RuntimeError(f'qs exited early ({proc.returncode}) while waiting for {desc}: {(work / "qs.log").read_text()}')
                    try:
                        val = pred()
                        if val:
                            return val
                    except Exception as exc:
                        last = exc
                    time.sleep(0.05)
                raise AssertionError(f'Timed out waiting for {desc}: {last}')

            log_path = work / 'qs.log'
            with log_path.open('w') as lf:
                proc = subprocess.Popen(
                    ['dbus-run-session', '--', 'qs', '-p', str(root)],
                    env=env, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True,
                )
            try:
                pid = wait_for(lambda: run_out('pgrep', '-P', str(proc.pid), '-x', 'qs'), 'qs pid', proc)
                wait_for(lambda: 'target monitor-test' in run_out('qs', 'ipc', '--pid', pid, 'show'), 'monitor-test IPC', proc)

                def ipc(method, *args):
                    return run_out('qs', 'ipc', '--pid', pid, 'call', 'monitor-test', method, *map(str, args))

                # 1. Panel starts closed -> sampling inactive; unknown compositor fails closed (windows: null)
                st0 = json.loads(ipc('samplingState'))
                self.assertEqual(st0['users'], 0)
                self.assertFalse(st0['active'])
                self.assertEqual(st0['previousTotal'], 0)
                self.assertIsNone(st0['requestWindows'])

                # 2. PID:start index, duplicate-member guard, DRM GPU deduplication, and sharingUnverified warning
                seeded = json.loads(ipc('seedIndexed'))
                self.assertEqual(seeded['indexSize'], 3)
                self.assertEqual(seeded['has100'], 'browser')
                self.assertEqual(seeded['browserCount'], 2)
                self.assertAlmostEqual(seeded['browserCpu'], 20.0)
                self.assertEqual(seeded['browserMem'], 3000)
                self.assertEqual(seeded['browserGpu'], 5)  # shared client 7 counted once (3 + 2 = 5, not 8)
                self.assertEqual(seeded['chatGpu'], 6)
                self.assertTrue(seeded['chatUnverified'])
                self.assertTrue(seeded['browserEndEnabled'])
                self.assertTrue(seeded['browserForceEnabled'])
                self.assertFalse(seeded['chatEndEnabled'])
                self.assertFalse(seeded['chatForceEnabled'])
                self.assertTrue(seeded['warnVisible'])
                self.assertIn('Unable to verify', seeded['warnText'])

                # 3. Grouped stop refusal via monitor-processes.py surfaces error in Monitor.stopError & MonitorPanel
                ipc('triggerUnverifiedStop')
                stop_st = wait_for(lambda: (s if s['stopError'] else None) if (s := json.loads(ipc('stopState'))) else None,
                                   'stopError populated', proc)
                self.assertIn('Unable to verify', stop_st['stopError'])
                self.assertTrue(stop_st['errVisible'])
                self.assertEqual(stop_st['errText'], stop_st['stopError'])

                # 4. Opening panel starts sampling; closing panel stops sampling & clears baselines with no subsequent reads
                ipc('openPanel')
                wait_for(lambda: json.loads(ipc('samplingState'))['previousTotal'] > 0, 'first monitor snapshot', proc)
                ipc('closePanel')
                closed = json.loads(ipc('samplingState'))
                self.assertEqual(closed['users'], 0)
                self.assertFalse(closed['active'])
                self.assertEqual(closed['previousTotal'], 0)
                self.assertIsNone(closed['gpu'])
                time.sleep(0.6)
                still_closed = json.loads(ipc('samplingState'))
                self.assertFalse(still_closed['active'])
                self.assertEqual(still_closed['previousTotal'], 0)

                log = re.sub(r'\x1b\[[0-9;]*m', '', log_path.read_text(errors='replace'))
                bad = [
                    line for line in log.splitlines()
                    if any(tok in line for tok in ('WARN scene:', 'TypeError', 'ReferenceError', 'Unable to assign', 'Failed to load'))
                    or re.search(r'^\s*(?:ERROR|CRITICAL|FATAL)\b', line)
                ]
                self.assertEqual(bad, [], 'Unexpected QML diagnostics:\n' + '\n'.join(bad))
            finally:
                stop_proc_group(proc)
                unmount_portal_doc(rt)


class ChromiumIntegration(unittest.TestCase):

    @unittest.skipUnless('--chromium' in sys.argv, 'opt in with --chromium (three disposable Chromium profiles)')
    def test_isolated_profiles(self):
        children = []
        try:
            with tempfile.TemporaryDirectory(prefix='qs-monitor-chromium-') as directory:
                entries = []
                for name in ('browser', 'chat', 'mail'):
                    profile = directory + '/' + name
                    args = ['chromium', '--headless=new', '--disable-gpu', '--no-sandbox', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--user-data-dir=' + profile]
                    if name != 'browser':
                        args += ['--app=about:blank']
                    else:
                        args += ['about:blank']
                    child = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                    children.append(child)
                    entries.append(dict(id=name, name=name, command=args))
                time.sleep(3)
                for force in (False, True):
                    rows = m.snapshot()
                    groups = m.identify(rows, entries, {})
                    byid = {g['id']: g for g in groups}
                    assert all((name in byid for name in ('browser', 'chat', 'mail') if name != 'browser' or not force)), byid.keys()
                    name = 'browser' if not force else 'chat'
                    g = byid[name]
                    error = m.stop(dict(application=name, members=g['members'], roots=g['roots'], force=force), rows, groups)
                    assert not error, error
                    time.sleep(1)
                    live = {p['key'] for p in m.snapshot()}
                    assert not live.intersection(g['members']), (name, live.intersection(g['members']))
                    assert children[2].poll() is None
                    if not force:
                        assert children[1].poll() is None
                print('Chromium isolation: TERM browser, KILL chat, mail survives; all selected children exited: OK')
        finally:
            for child in children:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
if __name__ == '__main__':
    if '--chromium' in sys.argv:
        sys.argv.remove('--chromium')
    unittest.main()
