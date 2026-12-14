#!/usr/bin/env python3
"""Verify desktop.sh strips ephemeral proxy and agent env vars on an isolated supervisor."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


SCRIPT = Path(__file__).with_name('desktop.sh')

STRIPPED_VARS = {
    'http_proxy': 'http://127.0.0.1:35007',
    'https_proxy': 'http://127.0.0.1:35007',
    'ftp_proxy': 'http://127.0.0.1:35007',
    'all_proxy': 'socks5://127.0.0.1:35007',
    'no_proxy': 'localhost,127.0.0.1',
    'HTTP_PROXY': 'http://127.0.0.1:35007',
    'HTTPS_PROXY': 'http://127.0.0.1:35007',
    'FTP_PROXY': 'http://127.0.0.1:35007',
    'ALL_PROXY': 'socks5://127.0.0.1:35007',
    'NO_PROXY': 'localhost,127.0.0.1',
    'ANTIGRAVITY_AGENT': '1',
    'ANTIGRAVITY_CSRF_TOKEN': 'synthetic-token',
    'CLAUDECODE': '1',
    'CLAUDE_CODE_ENTRYPOINT': 'cli',
}


def run_watch_and_capture_env(extra_env):
    with tempfile.TemporaryDirectory(prefix='qs-env-test-') as tmp:
        directory = Path(tmp)
        runtime = directory / 'runtime'
        runtime.mkdir(mode=0o700)
        binaries = directory / 'bin'
        binaries.mkdir()
        captured = directory / 'qs-env.json'

        # desktop.sh checks readlink /proc/$pid/exe ends with qs or quickshell.
        shutil.copy2(shutil.which('bash'), binaries / 'qs')
        startup = directory / 'bash-startup'
        startup.write_text(
            f'desktop() {{\n'
            f'  {sys.executable} -c "import json, os; from pathlib import Path; '
            f'Path({str(captured)!r}).write_text(json.dumps(dict(os.environ)))"\n'
            f'  while :; do sleep .2; done\n'
            f'}}\n'
        )
        hyprctl = binaries / 'hyprctl'
        hyprctl.write_text('#!/bin/sh\nexit 0\n')
        hyprctl.chmod(0o755)

        env = {
            'PATH': f'{binaries}:{os.environ["PATH"]}',
            'HOME': os.environ['HOME'],
            'DBUS_SESSION_BUS_ADDRESS': os.environ['DBUS_SESSION_BUS_ADDRESS'],
            'BASH_ENV': str(startup),
            'XDG_RUNTIME_DIR': str(runtime),
            'XDG_CURRENT_DESKTOP': 'Hyprland',
            'WAYLAND_DISPLAY': 'wayland-test',
            'HYPRLAND_INSTANCE_SIGNATURE': 'test-desktop-env',
            'PERF_NO_ENV': '1',
            'CODEX_HOME': str(directory / 'codex-home'),
            'CLAUDE_CONFIG_DIR': str(directory / 'claude-config'),
            **extra_env,
        }
        log_path = directory / 'supervisor.log'
        with log_path.open('w') as log:
            supervisor = subprocess.Popen(
                [str(SCRIPT), 'watch'],
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not captured.exists():
                    if supervisor.poll() is not None:
                        raise AssertionError(f'supervisor exited early ({supervisor.returncode}): {log_path.read_text()}')
                    time.sleep(0.02)
                if not captured.exists():
                    raise AssertionError(f'timed out waiting for fake qs: {log_path.read_text()}')
                qs_env = json.loads(captured.read_text())
            finally:
                subprocess.run([str(SCRIPT), 'stop'], env=env, stdout=log, stderr=log, timeout=5)
                try:
                    os.killpg(supervisor.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    supervisor.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(supervisor.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    supervisor.wait(timeout=2)
        return qs_env, directory


class DesktopEnvSanitization(unittest.TestCase):
    def test_strips_ephemeral_proxy_and_agent_vars(self):
        qs_env, directory = run_watch_and_capture_env(STRIPPED_VARS)
        leaked = sorted(k for k in STRIPPED_VARS if k in qs_env)
        self.assertEqual(leaked, [])
        self.assertEqual(qs_env.get('WAYLAND_DISPLAY'), 'wayland-test')
        self.assertEqual(qs_env.get('XDG_CURRENT_DESKTOP'), 'Hyprland')
        self.assertEqual(qs_env.get('CODEX_HOME'), str(directory / 'codex-home'))
        self.assertEqual(qs_env.get('CLAUDE_CONFIG_DIR'), str(directory / 'claude-config'))

    def test_succeeds_without_proxy_or_agent_vars(self):
        qs_env, _ = run_watch_and_capture_env({})
        self.assertEqual(qs_env.get('WAYLAND_DISPLAY'), 'wayland-test')


if __name__ == '__main__':
    if '--private' in sys.argv:
        sys.argv.remove('--private')
        unittest.main()
    else:
        sys.exit(subprocess.call(['dbus-run-session', '--', sys.executable, __file__, '--private', *sys.argv[1:]]))
