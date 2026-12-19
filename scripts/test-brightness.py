#!/usr/bin/env python3
"""Exercise real brightness control with quantized fake sysfs; never change real hardware."""
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]


def check(maximum):
    with tempfile.TemporaryDirectory(prefix='qs-brightness-test-') as tmp:
        work = Path(tmp)
        for name in ('services', 'config', 'modules/bar', 'modules/controls', 'bin', 'runtime', 'sys/class/backlight/test'):
            (work / name).mkdir(parents=True, exist_ok=True)
        (work / 'runtime').chmod(0o700)
        for name in ('services/Brightness.qml', 'config/Theme.qml', 'modules/bar/VolumeSlider.qml',
                     'modules/controls/WheelSteps.qml', 'modules/bar/GradientFill.qml'):
            shutil.copy2(REPO / name, work / name)
        (work / 'assets').symlink_to(REPO / 'assets')
        device = work / 'sys/class/backlight/test'
        (device / 'max_brightness').write_text(str(maximum))
        (device / 'brightness').write_text(str(maximum))
        if maximum == 16:
            # Non-DRM parent (PCI/ACPI backlight): no connector inferred, stays available.
            (device / 'device').symlink_to('../../../0000:00:02.0')
        if maximum == 0:
            shutil.rmtree(device)
        (work / 'delay').write_text('0')
        (work / 'fail').write_text('0')
        (work / 'shell.qml').write_text('''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services
import qs.modules.bar
ShellRoot {
    Timer {
        id: sequence
        property int remaining: 0
        property int points: 0
        repeat: true
        onTriggered: {
            slider.step(points);
            if (--remaining === 0) stop();
        }
    }
    VolumeSlider { id: slider; value: Brightness.percent / 100; stepHandler: points => Brightness.step(points); onMoved: v => Brightness.setPercent(Math.round(v * 100)) }
    VolumeSlider { id: volume; value: .07; onMoved: v => value = v }
    IpcHandler {
        target: "test"
        function state(): string { return JSON.stringify({available: Brightness.available, current: Brightness.current, percent: Brightness.percent, target: Brightness.target, applied: Brightness.applied, volume: volume.value, remaining: sequence.remaining}); }
        function set(p: int): void { Brightness.setPercent(p); }
        function steps(points: int, count: int, viaSlider: bool): void { for (let i=0;i<count;i++) { if (viaSlider) slider.step(points); else Brightness.step(points); } }
        function timed(points: int, count: int): void { sequence.points = points; sequence.remaining = count; sequence.interval = 90; sequence.start(); }
        function mixed(): void { Brightness.setPercent(80); slider.step(-5); Brightness.setPercent(7); slider.step(5); }
        function drag(v: real): void { slider.emit(v); }
        function volumeStep(points: int): void { volume.step(points); }
    }
}''')
        fake = work / 'bin/brightnessctl'
        fake.write_text('''#!/usr/bin/env python3
import json, math, os, sys, time
from pathlib import Path
w = Path(os.environ['BRIGHTNESS_TEST_ROOT'])
time.sleep(float((w/'delay').read_text()))
if (w/'fail').read_text() == '1': sys.exit(1)
d = w/'sys/class/backlight/test'
maximum = int((d/'max_brightness').read_text())
value = sys.argv[-1]
raw = math.floor(float(value[:-1])*maximum/100+.5) if value.endswith('%') else int(value)
if '--min-value=1' in sys.argv: raw = max(1,raw)
raw = max(0,min(maximum,raw))
(d/'brightness').write_text(str(raw))
with (w/'writes').open('a') as f: f.write(json.dumps({'value': raw, 'args': sys.argv[1:]})+'\\n')
''')
        fake.chmod(0o755)
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QS_TEST='1', QS_SYSFS_ROOT=str(work / 'sys'),
                   BRIGHTNESS_TEST_ROOT=tmp, PATH=str(work / 'bin') + ':/usr/bin:/bin',
                   XDG_RUNTIME_DIR=str(work / 'runtime'), XDG_STATE_HOME=str(work / 'state'),
                   XDG_CACHE_HOME=str(work / 'cache'))
        for key in ('SWAYSOCK', 'I3SOCK', 'HYPRLAND_INSTANCE_SIGNATURE', 'WAYLAND_DISPLAY', 'DISPLAY'):
            env.pop(key, None)
        with (work / 'qs.log').open('w') as log:
            proc = subprocess.Popen(['dbus-run-session', '--', 'qs', '-p', str(work)], env=env,
                                    stdout=log, stderr=log, start_new_session=True)
            try:
                def until(predicate):
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        try:
                            value = predicate()
                            if value:
                                return value
                        except (subprocess.SubprocessError, ValueError):
                            pass
                        time.sleep(.025)
                    raise AssertionError((work / 'qs.log').read_text())
                pid = until(lambda: subprocess.check_output(['pgrep', '-P', str(proc.pid), 'qs'], text=True).strip())
                def ipc(method, *args, target='test'):
                    return subprocess.check_output(['qs', 'ipc', '--pid', pid, 'call', target, method, *map(str, args)],
                                                   env=env, text=True, stderr=subprocess.DEVNULL, timeout=3).strip()
                def state():
                    return json.loads(ipc('state'))
                until(state)
                if maximum == 0:
                    assert not state()['available']
                    ipc('set', 50)
                    ipc('steps', 5, 3, 'true')
                    ipc('up', target='brightness')
                    time.sleep(.1)
                    assert not (work / 'writes').exists()
                    print('PASS absent backlight: unavailable, no command')
                    return
                until(lambda: state()['available'])
                def raw(percent):
                    return max(1, math.floor(maximum * percent / 100 + .5))
                def settled():
                    until(lambda: state()['target'] == -1 and state()['remaining'] == 0)
                    return state()['current']
                def setp(value):
                    ipc('set', value)
                    return settled()
                def step(points, count=1, via_slider=False):
                    ipc('steps', points, count, str(via_slider).lower())
                    return settled()
                assert setp(1) == raw(1), f'1% becomes black: {state()}'
                for via_slider in (False, True):
                    setp(1)
                    for expected in range(5, 101, 5):
                        actual = step(5, via_slider=via_slider)
                        assert actual == raw(expected), f'up stuck/skipped at requested {expected}%: {state()}'
                    for expected in list(range(95, 0, -5)) + [1]:
                        actual = step(-5, via_slider=via_slider)
                        assert actual == raw(expected), f'down stuck/skipped at requested {expected}%: {state()}'
                    assert step(-5) == raw(1)
                    setp(100)
                    assert step(5) == maximum
                    setp(7)
                    assert step(5, via_slider=via_slider) == raw(10)
                    setp(7)
                    assert step(-5, via_slider=via_slider) == raw(5)
                    (work / 'delay').write_text('.1')
                    setp(1)
                    assert step(5, 20, via_slider) == maximum
                    assert step(-5, 20, via_slider) == raw(1)
                    (work / 'delay').write_text('0')
                # Separate input events cross command exits and the one-second sysfs poll.
                (work / 'delay').write_text('.13')
                setp(1)
                ipc('timed', 5, 20)
                assert settled() == maximum
                ipc('timed', -5, 20)
                assert settled() == raw(1)
                ipc('mixed')
                assert settled() == raw(10)
                (work / 'delay').write_text('0')
                assert setp(-50) == raw(1)
                assert setp(150) == maximum
                before = (work / 'writes').read_text()
                assert step(0) == maximum
                assert (work / 'writes').read_text() == before
                setp(1)
                ipc('up', target='brightness')
                assert settled() == raw(5)
                ipc('down', target='brightness')
                assert settled() == raw(1)
                ipc('drag', '.07')
                assert settled() == raw(7)
                ipc('volumeStep', 5)
                assert state()['volume'] == .12
                # A different program changes the hardware; the next step must use the observed level.
                setp(25)
                external = max(1, maximum // 2)
                (device / 'brightness').write_text(str(external))
                until(lambda: state()['current'] == external)
                observed = state()['percent']
                assert step(5) == raw((observed // 5 + 1) * 5)
                # A failed write must not poison the base used after recovery.
                setp(25)
                (work / 'fail').write_text('1')
                setp(80)
                (work / 'fail').write_text('0')
                observed = state()['percent']
                assert step(5) == raw((observed // 5 + 1) * 5)
                bad = [line for line in (work / 'qs.log').read_text().splitlines()
                       if ('ERROR' in line or 'WARN' in line) and 'Quickshell was built against Qt' not in line]
                assert not bad, '\n'.join(bad)
                print(f'PASS max={maximum}: full up/down, boundaries, off-grid, rapid steps, IPC, slider, external change, failed write')
            finally:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=5)


def check_panel_visibility():
    """Exercise DRM connector matching against real Wayland screens on isolated Sway headless."""
    with tempfile.TemporaryDirectory(prefix='qs-brightness-lid-') as tmp:
        work = Path(tmp)
        for name in ('services', 'config', 'modules/bar', 'modules/controls', 'bin', 'runtime', 'sys/class/backlight/intel_backlight'):
            (work / name).mkdir(parents=True, exist_ok=True)
        (work / 'runtime').chmod(0o700)
        for name in ('services/Brightness.qml', 'config/Theme.qml', 'modules/bar/Backlight.qml',
                     'modules/controls/WheelSteps.qml'):
            shutil.copy2(REPO / name, work / name)
        (work / 'assets').symlink_to(REPO / 'assets')
        device = work / 'sys/class/backlight/intel_backlight'
        (device / 'max_brightness').write_text('10000')
        (device / 'brightness').write_text('6000')
        (device / 'device').symlink_to('../../card1-HEADLESS-2')
        (work / 'delay').write_text('0')
        (work / 'shell.qml').write_text('''import QtQuick
import Quickshell
import Quickshell.Io
import qs.services
import qs.modules.bar
ShellRoot {
    property int osdCount: 0
    property int availableTrueCount: 0
    Backlight { id: indicator }
    Connections {
        target: Brightness
        function onChangedByKey() { osdCount++; }
        function onAvailableChanged() { if (Brightness.available) availableTrueCount++; }
    }
    IpcHandler {
        target: "test"
        function state(): string {
            return JSON.stringify({
                device: Brightness.device,
                connector: Brightness.connector,
                panelActive: Brightness.panelActive,
                available: Brightness.available,
                shown: indicator.shown,
                current: Brightness.current,
                percent: Brightness.percent,
                target: Brightness.target,
                applied: Brightness.applied,
                osdCount: osdCount,
                availableTrueCount: availableTrueCount,
                screens: Quickshell.screens.map(s => s.name)
            });
        }
        function set(p: int): void { Brightness.setPercent(p); }
        function burst(a: int, b: int): void { Brightness.setPercent(a); Brightness.setPercent(b); }
    }
}''')
        fake = work / 'bin/brightnessctl'
        fake.write_text('''#!/usr/bin/env python3
import json, math, os, sys, time
from pathlib import Path
w = Path(os.environ['BRIGHTNESS_TEST_ROOT'])
time.sleep(float((w/'delay').read_text()))
d = w/'sys/class/backlight/intel_backlight'
maximum = int((d/'max_brightness').read_text())
value = sys.argv[-1]
raw = math.floor(float(value[:-1])*maximum/100+.5) if value.endswith('%') else int(value)
if '--min-value=1' in sys.argv: raw = max(1,raw)
raw = max(0,min(maximum,raw))
(d/'brightness').write_text(str(raw))
with (w/'writes').open('a') as f: f.write(json.dumps({'value': raw, 'args': sys.argv[1:]})+'\\n')
''')
        fake.chmod(0o755)
        env = dict(os.environ, XDG_RUNTIME_DIR=str(work / 'runtime'), WLR_BACKENDS='headless', WLR_RENDERER='pixman',
                   WLR_LIBINPUT_NO_DEVICES='1', QS_TEST='1', QS_SYSFS_ROOT=str(work / 'sys'),
                   BRIGHTNESS_TEST_ROOT=tmp, GIO_USE_VFS='local', GVFS_DISABLE_FUSE='1',
                   XDG_STATE_HOME=str(work / 'state'), XDG_CACHE_HOME=str(work / 'cache'),
                   PATH=str(work / 'bin') + ':/usr/bin:/bin')
        for key in ('SWAYSOCK', 'I3SOCK', 'HYPRLAND_INSTANCE_SIGNATURE', 'WAYLAND_DISPLAY', 'DISPLAY'):
            env.pop(key, None)
        config = work / 'sway.conf'
        config.write_text(
            'xwayland disable\nswaybg_command -\n'
            'output HEADLESS-1 mode 1920x1080 pos 0 0\n'
            'output HEADLESS-2 mode 1920x1200 pos 1920 0 disable\n'
        )
        sway = subprocess.Popen(['sway', '-c', str(config)], env=env,
                                stdout=(work / 'sway.log').open('w'), stderr=subprocess.STDOUT)
        proc = None
        try:
            sock = work / 'runtime' / f'sway-ipc.{os.getuid()}.{sway.pid}.sock'
            for _ in range(60):
                if sock.exists():
                    break
                if sway.poll() is not None:
                    raise AssertionError((work / 'sway.log').read_text())
                time.sleep(.1)
            assert sock.exists(), 'Sway did not start'
            env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
            subprocess.check_call(['swaymsg', 'create_output'], env=env, stdout=subprocess.DEVNULL)
            subprocess.check_call(['swaymsg', 'output', 'HEADLESS-2', 'disable'], env=env, stdout=subprocess.DEVNULL)
            subprocess.check_call(['swaymsg', 'exec', f'echo $WAYLAND_DISPLAY > {work}/wayland'], env=env, stdout=subprocess.DEVNULL)
            for _ in range(60):
                if (work / 'wayland').exists():
                    break
                time.sleep(.1)
            env.update(WAYLAND_DISPLAY=(work / 'wayland').read_text().strip(), QT_QPA_PLATFORM='wayland')
            with (work / 'qs.log').open('w') as log:
                proc = subprocess.Popen(['dbus-run-session', '--', 'qs', '-p', str(work)], env=env,
                                        stdout=log, stderr=log, start_new_session=True)
                def until(predicate):
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        try:
                            value = predicate()
                            if value:
                                return value
                        except (subprocess.SubprocessError, ValueError):
                            pass
                        time.sleep(.025)
                    raise AssertionError((work / 'qs.log').read_text())
                pid = until(lambda: subprocess.check_output(['pgrep', '-P', str(proc.pid), 'qs'], text=True).strip())
                def ipc(method, *args, target='test'):
                    return subprocess.check_output(['qs', 'ipc', '--pid', pid, 'call', target, method, *map(str, args)],
                                                   env=env, text=True, stderr=subprocess.DEVNULL, timeout=3).strip()
                def state():
                    return json.loads(ipc('state'))
                # 1. Startup with internal panel disabled (lid closed on dock): unavailable with zero flicker.
                s = until(lambda: state()['device'] == 'intel_backlight' and state())
                assert s['connector'] == 'HEADLESS-2', s
                assert not s['panelActive'] and not s['available'] and not s['shown'], s
                assert s['availableTrueCount'] == 0, s
                ipc('up', target='brightness')
                ipc('down', target='brightness')
                ipc('set', 30)
                time.sleep(.1)
                assert state()['osdCount'] == 0, state()
                assert not (work / 'writes').exists()
                # 2. External change while closed, then open lid: immediate show + reload + working IPC/OSD.
                (device / 'brightness').write_text('4000')
                subprocess.check_call(['swaymsg', 'output', 'HEADLESS-2', 'enable'], env=env, stdout=subprocess.DEVNULL)
                s = until(lambda: state()['available'] and state()['current'] == 4000 and state())
                assert s['panelActive'] and s['shown'] and s['percent'] == 40, s
                ipc('up', target='brightness')
                s = until(lambda: state()['target'] == -1 and state()['current'] == 4500 and state())
                assert s['osdCount'] == 1, s
                # 3. Idle DPMS power off does NOT hide brightness (screen remains active in Quickshell.screens).
                subprocess.check_call(['swaymsg', 'output', 'HEADLESS-2', 'power', 'off'], env=env, stdout=subprocess.DEVNULL)
                time.sleep(.2)
                s = state()
                assert s['panelActive'] and s['available'] and s['shown'], s
                subprocess.check_call(['swaymsg', 'output', 'HEADLESS-2', 'power', 'on'], env=env, stdout=subprocess.DEVNULL)
                # 4. Closing lid while a slow brightnessctl write is in flight cancels queued writes and resets state.
                writes_before = len((work / 'writes').read_text().splitlines())
                (work / 'delay').write_text('.25')
                ipc('burst', 80, 90)
                time.sleep(.05)
                subprocess.check_call(['swaymsg', 'output', 'HEADLESS-2', 'disable'], env=env, stdout=subprocess.DEVNULL)
                s = until(lambda: not state()['available'] and not state()['shown'] and state())
                until(lambda: state()['target'] == -1 and state()['applied'] == -1)
                time.sleep(.15)
                writes_after = (work / 'writes').read_text().splitlines()
                assert len(writes_after) == writes_before + 1, writes_after
                ipc('down', target='brightness')
                time.sleep(.1)
                assert state()['osdCount'] == 1, state()
                log_text = re.sub(r'\x1b\[[0-9;]*m', '', (work / 'qs.log').read_text())
                bad = [line for line in log_text.splitlines()
                       if re.search(r'\b(?:WARN|ERROR)\b|TypeError|ReferenceError', line)
                       and not any(ok in line for ok in (
                           'Quickshell was built against Qt', 'qt.qpa.services:', 'xdg-desktop-portal',
                           'atk-bridge:', 'AT-SPI:', 'org.a11y.Bus', 'qt.qpa.wayland.textinput:'
                       ))]
                assert not bad, '\n'.join(bad)
                print('PASS lid/panel visibility: closed startup (no flicker, no OSD), open reload, DPMS off kept, in-flight cancel on close')
        finally:
            if proc and proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=5)
            sway.terminate()
            sway.wait(timeout=5)


if __name__ == '__main__':
    import sys
    if sys.argv[1:]:
        for maximum in map(int, sys.argv[1:]):
            check(maximum)
    else:
        for maximum in (10000, 64, 16, 0):
            check(maximum)
        check_panel_visibility()
