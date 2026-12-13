#!/usr/bin/env python3
"""Tests isolés du helper sleep-mode, de la policy polkit, de hibernate-setup.sh et du service/carte QML sur banc Sway."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parent.parent
HELPER = REPO / "scripts/sleep-mode.sh"
SETUP = REPO / "scripts/hibernate-setup.sh"
POLICY = REPO / "dotfiles/polkit/org.qs-desktop.sleep-mode.policy"


def test_polkit_policy():
    tree = ET.parse(POLICY)
    root = tree.getroot()
    actions = root.findall("action")
    assert len(actions) == 1
    action = actions[0]
    assert action.attrib["id"] == "org.qs-desktop.sleep-mode.set"
    defaults = action.find("defaults")
    assert defaults.findtext("allow_any") == "no"
    assert defaults.findtext("allow_inactive") == "no"
    assert defaults.findtext("allow_active") == "yes"
    annotations = {el.attrib["key"]: el.text for el in action.findall("annotate")}
    assert annotations["org.freedesktop.policykit.exec.path"] == "/usr/local/lib/qs-desktop/sleep-mode"
    assert annotations["org.freedesktop.policykit.exec.argv1"] == "set"


def make_mocks(bin_dir: Path, calls_file: Path, swap_active_file: Path):
    scripts = {
        "systemctl": f'echo "systemctl $*" >> "{calls_file}"\nexit 0\n',
        "mkswap": f'echo "mkswap $*" >> "{calls_file}"\n'
                  'file="${@: -1}"\nmkdir -p "$(dirname "$file")"\nprintf "SWAP" > "$file"\nchmod 600 "$file"\n',
        "swapon": f'if [[ "$1" == --show=NAME ]]; then\n'
                  f'  [[ -f "{swap_active_file}" ]] && cat "{swap_active_file}"\n  exit 0\nfi\n'
                  f'echo "swapon $*" >> "{calls_file}"\nprintf "%s\\n" "${{@: -1}}" > "{swap_active_file}"\n',
        "swapoff": f'echo "swapoff $*" >> "{calls_file}"\nrm -f "{swap_active_file}"\n',
        "filefrag": 'cat <<EOF\n'
                    'Filesystem type is: ef53\n'
                    'File size of /swapfile is 34359738368 (8388608 blocks of 4096 bytes)\n'
                    ' ext:     logical_offset:        physical_offset: length:   expected: flags:\n'
                    '   0:        0.. 8388607:  197270058.. 205658665: 8388608:             last,eof\n'
                    '/swapfile: 1 extent found\n'
                    'EOF\n',
        "mkinitcpio": f'echo "mkinitcpio $*" >> "{calls_file}"\nexit 0\n',
        "findmnt": 'if [[ "$2" == SOURCE ]]; then echo "/dev/mapper/root"; else echo "ext4"; fi\n',
    }
    for name, body in scripts.items():
        p = bin_dir / name
        p.write_text("#!/usr/bin/env bash\n" + body)
        p.chmod(0o755)


def test_helper():
    with tempfile.TemporaryDirectory(prefix="qs-sleep-helper-") as tmp:
        root = Path(tmp) / "root"
        bin_dir = Path(tmp) / "bin"
        calls_file = Path(tmp) / "calls"
        bin_dir.mkdir()
        root.mkdir()
        make_mocks(bin_dir, calls_file, Path(tmp) / "swap-active")
        env = {k: v for k, v in os.environ.items() if k != "PKEXEC_UID"}
        env["PATH"] = f"{bin_dir}:{env['PATH']}"

        def run(*args, extra_env=None):
            e = dict(env, **(extra_env or {}))
            return subprocess.run(["bash", str(HELPER), *args], env=e, capture_output=True, text=True)

        def calls():
            t = calls_file.read_text() if calls_file.exists() else ""
            calls_file.unlink(missing_ok=True)
            return t

        for bad in [
            ("--root", str(root)),
            ("--root", str(root), "get", "suspend", "2h"),
            ("--root", str(root), "set", "hibernate", "2h"),
            ("--root", str(root), "set", "suspend-then-hibernate", "15min"),
            ("--root", str(root), "set", "suspend-then-hibernate", "2h;id"),
            ("--root", str(root), "set", "suspend", "2h", "extra"),
        ]:
            assert run(*bad).returncode != 0, f"should reject {bad}"

        assert run("--root", str(root), "set", "suspend", "2h", extra_env={"PKEXEC_UID": "1000"}).returncode != 0

        res = run("--root", str(root), "set", "suspend-then-hibernate", "2h")
        assert res.returncode == 0, res.stderr
        logind_f = root / "etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf"
        sleep_f = root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf"
        assert "HandleLidSwitch=suspend-then-hibernate\n" in logind_f.read_text()
        assert "HibernateDelaySec=2h\n" in sleep_f.read_text()
        assert "HibernateOnACPower=no\n" in sleep_f.read_text()
        assert "systemctl kill -s HUP systemd-logind.service" in calls()

        assert run("--root", str(root), "set", "suspend-then-hibernate", "2h").returncode == 0
        assert calls() == ""

        assert run("--root", str(root), "set", "suspend-then-hibernate", "4h").returncode == 0
        assert "HibernateDelaySec=4h\n" in sleep_f.read_text()
        assert calls() == ""

        assert run("--root", str(root), "set", "suspend", "4h").returncode == 0
        assert "HandleLidSwitch=suspend\n" in logind_f.read_text()
        assert "HibernateDelaySec=4h\n" in sleep_f.read_text()
        assert "systemctl kill -s HUP systemd-logind.service" in calls()

        logind_f.unlink()
        logind_f.symlink_to("/tmp/should-not-write")
        assert run("--root", str(root), "set", "suspend-then-hibernate", "2h").returncode != 0


def test_setup():
    with tempfile.TemporaryDirectory(prefix="qs-hibernate-setup-") as tmp:
        root = Path(tmp) / "root"
        bin_dir = Path(tmp) / "bin"
        calls_file = Path(tmp) / "calls"
        swap_active = Path(tmp) / "swap-active"
        bin_dir.mkdir()
        (root / "etc").mkdir(parents=True)
        (root / "etc/fstab").write_text("UUID=root / ext4 rw,relatime 0 1\n")
        orig_mkinitcpio = "MODULES=()\nHOOKS=(base udev autodetect block plymouth encrypt filesystems fsck)\n"
        (root / "etc/mkinitcpio.conf").write_text(orig_mkinitcpio)
        make_mocks(bin_dir, calls_file, swap_active)
        env = {k: v for k, v in os.environ.items() if k != "PKEXEC_UID"}
        env["PATH"] = f"{bin_dir}:{env['PATH']}"

        def run(*args):
            res = subprocess.run(["bash", str(SETUP), "--root", str(root), *args], env=env, capture_output=True, text=True)
            assert res.returncode == 0, res.stdout + res.stderr
            return res.stdout

        def calls():
            t = calls_file.read_text() if calls_file.exists() else ""
            calls_file.unlink(missing_ok=True)
            return t

        run("--dry-run", "install")
        assert calls() == ""
        assert not (root / "swapfile").exists()
        assert not (root / "etc/cmdline.d/60-qs-desktop-resume.conf").exists()
        assert not (root / "var/lib/qs-desktop/hibernate/state").exists()
        assert (root / "etc/mkinitcpio.conf").read_text() == orig_mkinitcpio

        run("install")
        c = calls()
        assert "mkswap -U clear --size 32G --file" in c
        assert "swapon -p 10" in c
        assert "mkinitcpio -P" in c
        assert "systemctl kill -s HUP systemd-logind.service" in c
        assert (root / "swapfile").exists()
        assert "/swapfile\tnone\tswap\tdefaults,pri=10\t0 0\n" in (root / "etc/fstab").read_text()
        assert "encrypt filesystems resume fsck" in (root / "etc/mkinitcpio.conf").read_text()
        assert (root / "etc/cmdline.d/60-qs-desktop-resume.conf").read_text() == "resume=/dev/mapper/root resume_offset=197270058\n"
        assert (root / "usr/local/lib/qs-desktop/sleep-mode").exists()
        assert (root / "usr/share/polkit-1/actions/org.qs-desktop.sleep-mode.policy").exists()
        assert "HandleLidSwitch=suspend-then-hibernate\n" in (root / "etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf").read_text()
        assert "HibernateDelaySec=2h\n" in (root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf").read_text()

        (root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf").write_text("[Sleep]\nHibernateDelaySec=8h\nHibernateOnACPower=no\n")
        run("install")
        c = calls()
        assert "mkswap" not in c and "swapon" not in c and "mkinitcpio" not in c and "HUP" not in c
        assert "HibernateDelaySec=8h\n" in (root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf").read_text()
        assert (root / "etc/fstab").read_text().count("/swapfile") == 1

        run("uninstall")
        c = calls()
        assert "mkinitcpio -P" in c and "swapoff" in c and "systemctl kill -s HUP systemd-logind.service" in c
        assert not (root / "swapfile").exists()
        assert "/swapfile" not in (root / "etc/fstab").read_text()
        assert (root / "etc/mkinitcpio.conf").read_text() == orig_mkinitcpio
        assert not (root / "etc/cmdline.d/60-qs-desktop-resume.conf").exists()
        assert not (root / "usr/local/lib/qs-desktop/sleep-mode").exists()
        assert not (root / "usr/share/polkit-1/actions/org.qs-desktop.sleep-mode.policy").exists()
        assert not (root / "etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf").exists()
        assert not (root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf").exists()

        pre_mkinitcpio = "MODULES=()\nHOOKS=(base udev encrypt filesystems resume fsck)\n"
        (root / "etc/mkinitcpio.conf").write_text(pre_mkinitcpio)
        run("install")
        calls()
        run("uninstall")
        assert (root / "etc/mkinitcpio.conf").read_text() == pre_mkinitcpio


def test_qml_bench(shots_dir: Path | None):
    if not shutil.which("sway") or not shutil.which("qs"):
        print("SKIP QML bench (sway or qs unavailable)")
        return
    with tempfile.TemporaryDirectory(prefix="qs-sleep-bench-") as tmp:
        work = Path(tmp)
        runtime = work / "run"
        runtime.mkdir(mode=0o700)
        bin_dir = work / "bin"
        bin_dir.mkdir()
        sysroot = work / "sysroot"
        (sysroot / "usr/local/lib/qs-desktop").mkdir(parents=True)
        (sysroot / "etc/cmdline.d").mkdir(parents=True)
        shutil.copy2(HELPER, sysroot / "usr/local/lib/qs-desktop/sleep-mode")
        (sysroot / "usr/local/lib/qs-desktop/sleep-mode").chmod(0o755)
        (sysroot / "etc/cmdline.d/60-qs-desktop-resume.conf").write_text("resume=/dev/mapper/root resume_offset=123\n")

        cap_file = work / "cap"
        cap_file.write_text("yes")
        fail_file = work / "fail"
        fail_file.write_text("0")
        suspend_calls = work / "suspend-calls"
        hup_calls = work / "hup-calls"

        # Faux gdbus, pkexec, systemctl (jamais de vraie suspension ni de root).
        (bin_dir / "gdbus").write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$*" == *CanSuspendThenHibernate* ]]; then\n'
            f'  printf "(\x27%s\x27,)\\n" "$(cat "{cap_file}")"\n'
            f'  exit 0\nfi\n'
            f'exec /usr/bin/gdbus "$@"\n'
        )
        (bin_dir / "pkexec").write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$(cat "{fail_file}")" == 1 ]]; then\n'
            f'  echo "Not authorized" >&2\n  exit 126\nfi\n'
            f'[[ "$1" == "/usr/local/lib/qs-desktop/sleep-mode" ]] || {{ echo "unexpected helper $1" >&2; exit 2; }}\n'
            f'shift\n'
            f'exec bash "{HELPER}" --root "{sysroot}" "$@"\n'
        )
        (bin_dir / "systemctl").write_text(
            f'#!/usr/bin/env bash\n'
            f'if [[ "$1" == kill ]]; then\n  echo "$*" >> "{hup_calls}"\nelse\n  echo "$*" >> "{suspend_calls}"\nfi\n'
            f'exit 0\n'
        )
        for name in ("gdbus", "pkexec", "systemctl"):
            (bin_dir / name).chmod(0o755)

        # État initial : suspend-then-hibernate, 2 h.
        env_helper = {k: v for k, v in os.environ.items() if k != "PKEXEC_UID"}
        env_helper["PATH"] = f"{bin_dir}:{env_helper['PATH']}"
        subprocess.run(["bash", str(HELPER), "--root", str(sysroot), "set", "suspend-then-hibernate", "2h"],
                       env=env_helper, check=True)
        hup_calls.unlink(missing_ok=True)

        # Copie minimale du shell pour tester les vrais SleepMode.qml, Session.qml et BatteryPanel.qml.
        shell_dir = work / "shell"
        shutil.copytree(REPO / "config", shell_dir / "config")
        shutil.copytree(REPO / "assets", shell_dir / "assets")
        shutil.copytree(REPO / "modules/bar", shell_dir / "modules/bar")
        (shell_dir / "services").mkdir()
        for name in ("CliRunner.qml", "SleepMode.qml", "Session.qml", "Compositor.qml"):
            shutil.copy2(REPO / "services" / name, shell_dir / "services" / name)
        (shell_dir / "services/Battery.qml").write_text(
            'pragma Singleton\nimport QtQuick\nQtObject {\n'
            '  property bool available: true; property int percent: 68; property bool charging: false\n'
            '  property bool plugged: true; property bool discharging: false; property bool warning: false\n'
            '}\n'
        )
        (shell_dir / "services/Charging.qml").write_text(
            'pragma Singleton\nimport QtQuick\nQtObject {\n'
            '  property bool panelOpen: false; property var details: ({Capacity: 100, Temperature: 29.1, ChargeCycles: 2, EnergyFull: 54.5})\n'
            '  property bool onBattery: false; property string mode: "preserve"; property bool departure: false\n'
            '  property bool applied: true; property bool configured: true; property bool supported: true\n'
            '  property bool loading: false; property bool changing: false; property bool busy: false\n'
            '  property int limit: 80; property string error: ""\n'
            '  function select(d) {}\n  function retry() {}\n  function duration(s) { return ""; }\n'
            '}\n'
        )
        (shell_dir / "services/Screenshot.qml").write_text(
            'pragma Singleton\nimport QtQuick\nQtObject { function open(m) {} }\n'
        )
        (shell_dir / "shell.qml").write_text(
            '//@ pragma NativeTextRendering\n'
            'import QtQuick\nimport Quickshell\nimport Quickshell.Io\nimport qs.config\nimport qs.services\nimport qs.modules.bar\n'
            'ShellRoot {\n'
            '  readonly property var sleepSvc: SleepMode\n'
            '  readonly property var sessSvc: Session\n'
            '  BatteryPanel { id: card; screen: Quickshell.screens[0]; visible: true }\n'
            '  IpcHandler {\n'
            '    target: "bench"\n'
            '    function callSuspend(): void { Session.suspend(); }\n'
            '  }\n'
            '}\n'
        )

        # Lancer un Sway headless isolé.
        sway_cfg = work / "sway.conf"
        sway_cfg.write_text("output * mode 1280x900\n")
        sway_env = {k: v for k, v in os.environ.items()
                    if k not in ("SWAYSOCK", "I3SOCK", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "PKEXEC_UID")}
        sway_env.update(
            XDG_RUNTIME_DIR=str(runtime),
            WLR_BACKENDS="headless",
            WLR_RENDERER="pixman",
            WLR_LIBINPUT_NO_DEVICES="1",
        )
        sway = subprocess.Popen(["sway", "-c", str(sway_cfg)], env=sway_env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        qs_proc = None
        try:
            deadline = time.monotonic() + 10
            sock = None
            wl = None
            while time.monotonic() < deadline:
                socks = list(runtime.glob("sway-ipc.*.sock"))
                wls = [p for p in runtime.glob("wayland-*") if not p.name.endswith(".lock")]
                if socks and wls:
                    sock, wl = socks[0], wls[0].name
                    break
                time.sleep(0.05)
            assert sock and wl, "headless sway failed to start"

            qs_env = dict(sway_env)
            qs_env.update(
                SWAYSOCK=str(sock),
                I3SOCK=str(sock),
                WAYLAND_DISPLAY=wl,
                QS_TEST="1",
                QS_SLEEP_ROOT=str(sysroot),
                XDG_STATE_HOME=str(work / "state"),
                XDG_CACHE_HOME=str(work / "cache"),
                GIO_USE_VFS="local",
                GVFS_DISABLE_FUSE="1",
                PATH=f"{bin_dir}:{os.environ['PATH']}",
            )
            log_file = work / "qs.log"
            with log_file.open("w+") as log_f:
                qs_proc = subprocess.Popen(["dbus-run-session", "--", "qs", "-p", str(shell_dir)],
                                           env=qs_env, stdout=log_f, stderr=log_f, start_new_session=True)

                def wait_for(fn, timeout=10):
                    end = time.monotonic() + timeout
                    while time.monotonic() < end:
                        try:
                            val = fn()
                            if val:
                                return val
                        except Exception:
                            pass
                        time.sleep(0.05)
                    raise AssertionError(f"condition timed out\n{log_file.read_text()}")

                pid = wait_for(lambda: subprocess.check_output(["pgrep", "-P", str(qs_proc.pid), "qs"], text=True).strip())

                def ipc(target, method, *args):
                    return subprocess.check_output(
                        ["qs", "ipc", "--pid", pid, "call", target, method, *args],
                        env=qs_env, text=True, stderr=subprocess.PIPE, timeout=5
                    ).strip()

                def sm_state():
                    return json.loads(ipc("sleepMode", "state"))

                def snap(name):
                    if shots_dir and shutil.which("grim"):
                        shots_dir.mkdir(parents=True, exist_ok=True)
                        time.sleep(0.15)
                        subprocess.run(["grim", str(shots_dir / f"{name}.png")], env=qs_env, check=True)

                s = wait_for(lambda: sm_state() if sm_state()["loaded"] and not sm_state()["busy"] else None)
                assert s["supported"] and s["readyToToggle"] and s["enabled"] and s["active"] and s["delay"] == "2h", s
                snap("sleep-on-2h")

                # Session.suspend() utilise suspend-then-hibernate quand actif.
                ipc("bench", "callSuspend")
                wait_for(lambda: suspend_calls.exists() and "suspend-then-hibernate" in suspend_calls.read_text())
                suspend_calls.unlink()

                # Changement de délai 2h -> 4h (sans SIGHUP à logind).
                ipc("sleepMode", "set", "true", "4h")
                wait_for(lambda: sm_state()["delay"] == "4h" and not sm_state()["busy"])
                assert not hup_calls.exists()

                # Bascule OFF : HandleLidSwitch=suspend + SIGHUP, Session.suspend() -> suspend.
                ipc("sleepMode", "set", "false", "4h")
                wait_for(lambda: not sm_state()["enabled"] and not sm_state()["busy"])
                assert not sm_state()["active"]
                assert hup_calls.exists() and "HUP systemd-logind.service" in hup_calls.read_text()
                snap("sleep-off")

                ipc("bench", "callSuspend")
                wait_for(lambda: suspend_calls.exists() and suspend_calls.read_text().strip() == "suspend")
                suspend_calls.unlink()

                # Re-bascule ON avec 30min.
                ipc("sleepMode", "set", "true", "30min")
                wait_for(lambda: sm_state()["enabled"] and sm_state()["delay"] == "30min" and not sm_state()["busy"])

                # Erreur polkit : message exposé, état conservé, puis récupération.
                fail_file.write_text("1")
                ipc("sleepMode", "set", "false", "30min")
                wait_for(lambda: sm_state()["error"] == "Not authorized" and not sm_state()["busy"])
                assert sm_state()["enabled"] is True
                fail_file.write_text("0")
                ipc("sleepMode", "set", "false", "30min")
                wait_for(lambda: not sm_state()["enabled"] and sm_state()["error"] == "" and not sm_state()["busy"])

                # État "redémarrage requis" (resume configuré mais noyau pas encore redémarré).
                cap_file.write_text("na")
                ipc("sleepMode", "refresh")
                wait_for(lambda: sm_state()["restartRequired"] and not sm_state()["readyToToggle"] and not sm_state()["busy"])
                snap("sleep-restart")

                log_text = re.sub(r"\x1b\[[0-9;]*m", "", log_file.read_text())
                bad_lines = [
                    line for line in log_text.splitlines()
                    if re.search(r"WARN|ERROR|TypeError|ReferenceError", line)
                    and not any(ok in line for ok in (
                        "Quickshell was built against Qt", "qt.qpa.services:", "xdg-desktop-portal",
                        "atk-bridge:", "AT-SPI:", "qt.qpa.wayland.textinput:"
                    ))
                ]
                assert not bad_lines, "Unexpected QML warnings/errors:\n" + "\n".join(bad_lines)
        finally:
            if qs_proc and qs_proc.poll() is None:
                os.killpg(qs_proc.pid, signal.SIGTERM)
                qs_proc.wait(timeout=5)
            if sway.poll() is None:
                os.killpg(sway.pid, signal.SIGTERM)
                sway.wait(timeout=5)
    print("PASS QML SleepMode + Session.suspend() + BatteryPanel on isolated Sway bench")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    test_polkit_policy()
    test_helper()
    test_setup()
    print("PASS sleep-mode helper, polkit policy, and hibernate-setup.sh (validation, install, idempotence, uninstall)")
    test_qml_bench(args.shots.resolve() if args.shots else None)
