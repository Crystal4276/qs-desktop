#!/usr/bin/env python3
"""Tests de régression d'isolation des bancs scripts/test-install.py (REV-01) et scripts/test-outputs.sh (REV-04).

Exécution rapide, hors ligne et totalement isolée : faux compte témoin, faux compositeurs et faux Quickshell dans des
répertoires temporaires courts. Ne touche jamais au compte réel, au bureau réel ni à NordVPN.
Usage : python3 scripts/test-bench-isolation.py [-v]
"""
import importlib.util
import json
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent

STUBBED_COMMANDS = (
    "nordvpn",
    "systemctl",
    "systemd-inhibit",
    "brightnessctl",
    "rfkill",
    "nmcli",
    "bluetoothctl",
    "udisksctl",
    "wpctl",
    "pw-dump",
    "pkexec",
    "tailscale",
    "zerotier-cli",
    "openconnect",
    "secret-tool",
    "busctl",
    "gdbus",
    "nvidia-smi",
    "intel_gpu_top",
    "gammastep",
    "hyprsunset",
    "notify-send",
    "xdg-open",
    "wl-copy",
    "checkupdates",
)


def load_test_install():
    spec = importlib.util.spec_from_file_location("qs_test_install", REPO / "scripts/test-install.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tree_snapshot(root):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        for name in list(dirnames) + filenames:
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out[rel] = ("link", os.readlink(p))
                if name in dirnames:
                    dirnames.remove(name)
            elif os.path.isfile(p):
                out[rel] = ("file", pathlib.Path(p).read_bytes())
            else:
                out[rel] = ("dir", None)
    return out


def make_decoy_account(decoy):
    (decoy / ".codex").mkdir(parents=True)
    (decoy / ".codex/config.toml").write_text('model = "decoy-sentinel"\n')
    (decoy / ".claude").mkdir(parents=True)
    (decoy / ".claude/settings.json").write_text('{\n  "sentinel": "decoy-claude"\n}\n')
    (decoy / ".gitconfig").write_text("[user]\n\tname = decoy-user\n\temail = decoy@example.invalid\n")
    (decoy / "system-gitconfig").write_text("[user]\n\tname = sys-decoy\n\temail = sys@example.invalid\n")
    (decoy / ".config/gtk-3.0").mkdir(parents=True)
    (decoy / ".config/gtk-3.0/settings.ini").write_text("[Settings]\ngtk-theme-name=Decoy\n")
    (decoy / ".local/share/applications").mkdir(parents=True)
    (decoy / ".local/share/applications/sentinel.desktop").write_text("[Desktop Entry]\nName=Sentinel\n")
    (decoy / ".local/state/qs-desktop/install").mkdir(parents=True)
    (decoy / ".local/state/qs-desktop/install/registry").write_text("seed\t/decoy/keep\t-\n")
    (decoy / ".cache").mkdir(parents=True)
    (decoy / ".cache/sentinel.bin").write_bytes(b"decoy-cache")
    (decoy / ".bashrc").write_text("# decoy bashrc\n")
    (decoy / "runtime").mkdir(mode=0o700)


def poisoned_parent_env(decoy, base_path):
    return {
        "PATH": base_path,
        "HOME": str(decoy),
        "LANG": "C.UTF-8",
        "CODEX_HOME": str(decoy / ".codex"),
        "CLAUDE_CONFIG_DIR": str(decoy / ".claude"),
        "QS_DM_DIR": str(decoy / "DigitalMicrograph"),
        "QS_WALLPAPERS_REPO": str(decoy / "wrong-wallpapers"),
        "QS_DM_REPO": str(decoy / "wrong-dm"),
        "QS_PAPIRUS_DIR": str(decoy / "wrong-papirus"),
        "QS_GREETER_DIR": str(decoy / "greeter"),
        "QS_LOCK_STATE": str(decoy / "lock"),
        "QS_IDLE_SOCKET": str(decoy / "idle.sock"),
        "GIT_CONFIG_GLOBAL": str(decoy / ".gitconfig"),
        "GIT_CONFIG_SYSTEM": str(decoy / "system-gitconfig"),
        "GIT_CONFIG_PARAMETERS": "'user.name=poison-param'",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "user.email",
        "GIT_CONFIG_VALUE_0": "poison@example.invalid",
        "GIT_DIR": str(decoy / ".git"),
        "GIT_WORK_TREE": str(decoy),
        "XDG_CONFIG_HOME": str(decoy / ".config"),
        "XDG_DATA_HOME": str(decoy / ".local/share"),
        "XDG_STATE_HOME": str(decoy / ".local/state"),
        "XDG_CACHE_HOME": str(decoy / ".cache"),
        "XDG_RUNTIME_DIR": str(decoy / "runtime"),
        "DCONF_PROFILE": str(decoy / "dconf-profile"),
        "GH_CONFIG_DIR": str(decoy / ".config/gh"),
        "GNUPGHOME": str(decoy / ".gnupg"),
        "SSH_AUTH_SOCK": str(decoy / "ssh.sock"),
        "SUDO_UID": "0",
        "PKEXEC_UID": "0",
        "PYTHONPATH": str(decoy / "pylib"),
        "PYTHONHOME": str(decoy / "pyhome"),
        "BASH_ENV": str(decoy / "bash-env"),
        "ENV": str(decoy / "sh-env"),
        "GSETTINGS_BACKEND": "memory",
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/decoy/dbus",
        "WAYLAND_DISPLAY": "wayland-decoy",
        "HYPRLAND_INSTANCE_SIGNATURE": "decoy-sig",
        "SWAYSOCK": str(decoy / "sway.sock"),
        "I3SOCK": str(decoy / "i3.sock"),
        "DISPLAY": ":99",
    }


def make_unix_socket(path):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    sock.listen(1)
    return sock


def wait_for(predicate, timeout=10.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    return None


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat_text = pathlib.Path(f"/proc/{pid}/stat").read_text()
        state = stat_text.rsplit(")", 1)[1].split()[0]
        return state != "Z"
    except OSError:
        return False


class TestInstallIsolation(unittest.TestCase):
    def test_build_test_env_isolates_destinations_and_keeps_only_explicit_cache(self):
        mod = load_test_install()
        self.assertTrue(hasattr(mod, "build_test_env"), "scripts/test-install.py doit exposer build_test_env()")
        with tempfile.TemporaryDirectory(prefix="qsbi-env-") as td:
            root = pathlib.Path(td)
            decoy = root / "decoy"
            make_decoy_account(decoy)
            tmp = root / "bench"
            home, run, bindir, icons = tmp / "home", tmp / "run", tmp / "bin", tmp / "icons"
            for d in (home, run, bindir, icons):
                d.mkdir(parents=True)
            parent = poisoned_parent_env(decoy, "/usr/bin:/bin")

            env = mod.build_test_env(
                parent,
                tmp=tmp,
                home=home,
                run=run,
                bindir=bindir,
                icons=icons,
                wallpapers_repo=str(tmp / "src/wp"),
                dm_repo=str(tmp / "src/dm"),
            )
            self.assertEqual(env["HOME"], str(home))
            self.assertEqual(env["XDG_CONFIG_HOME"], str(home / ".config"))
            self.assertEqual(env["XDG_DATA_HOME"], str(home / ".local/share"))
            self.assertEqual(env["XDG_STATE_HOME"], str(home / ".local/state"))
            self.assertEqual(env["XDG_CACHE_HOME"], str(tmp / "cache"))
            self.assertEqual(env["XDG_RUNTIME_DIR"], str(run))
            self.assertEqual(env["CODEX_HOME"], str(home / ".codex"))
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(home / ".claude"))
            self.assertEqual(env["QS_DM_DIR"], str(home / "DigitalMicrograph"))
            self.assertEqual(env["GIT_CONFIG_GLOBAL"], str(home / ".gitconfig"))
            self.assertEqual(env["GIT_CONFIG_SYSTEM"], "/dev/null")
            self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
            for forbidden in (
                "GIT_CONFIG_PARAMETERS",
                "GIT_CONFIG_COUNT",
                "GIT_CONFIG_KEY_0",
                "GIT_CONFIG_VALUE_0",
                "GIT_DIR",
                "GIT_WORK_TREE",
                "DCONF_PROFILE",
                "SUDO_UID",
                "PKEXEC_UID",
                "PYTHONPATH",
                "PYTHONHOME",
                "BASH_ENV",
                "ENV",
                "GSETTINGS_BACKEND",
                "DBUS_SESSION_BUS_ADDRESS",
                "WAYLAND_DISPLAY",
                "HYPRLAND_INSTANCE_SIGNATURE",
                "SWAYSOCK",
                "I3SOCK",
                "DISPLAY",
                "QS_GREETER_DIR",
                "QS_LOCK_STATE",
                "QS_IDLE_SOCKET",
                "SSH_AUTH_SOCK",
            ):
                self.assertNotIn(forbidden, env, f"{forbidden} ne doit pas fuiter")
            for key, value in env.items():
                self.assertNotIn(str(decoy), value, f"{key}={value!r} pointe vers le faux compte")

            explicit_cache = root / "explicit-cache"
            env_cached = mod.build_test_env(
                dict(parent, QS_TEST_CACHE=str(explicit_cache)),
                tmp=tmp,
                home=home,
                run=run,
                bindir=bindir,
                icons=icons,
                wallpapers_repo=str(tmp / "src/wp"),
                dm_repo=str(tmp / "src/dm"),
            )
            self.assertEqual(env_cached["XDG_CACHE_HOME"], str(explicit_cache))
            self.assertEqual(env_cached["CODEX_HOME"], str(home / ".codex"))
            self.assertEqual(env_cached["CLAUDE_CONFIG_DIR"], str(home / ".claude"))
            self.assertEqual(env_cached["QS_DM_DIR"], str(home / "DigitalMicrograph"))

    def test_install_five_scenarios_leave_external_decoy_untouched(self):
        mod = load_test_install()
        self.assertTrue(hasattr(mod, "build_test_env"), "scripts/test-install.py doit exposer build_test_env()")
        self.assertTrue(hasattr(mod, "install_cli_stubs"), "scripts/test-install.py doit exposer install_cli_stubs()")
        with tempfile.TemporaryDirectory(prefix="qsbi-inst-") as td:
            root = pathlib.Path(td)
            decoy = root / "decoy"
            make_decoy_account(decoy)
            decoy_before = tree_snapshot(decoy)

            repo = root / "repo"
            shutil.copytree(REPO, repo, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", ".shots", "__pycache__", "REVUE-QS-DESKTOP.md"))
            (repo / "hosts/multiroom-server.local").unlink(missing_ok=True)
            (repo / "dotfiles/mpv/host.conf").unlink(missing_ok=True)
            host_json = repo / "hosts" / (pathlib.Path("/proc/sys/kernel/hostname").read_text().strip() + ".json")
            if host_json.exists():
                hc = json.loads(host_json.read_text())
                hc.pop("wallpapersDir", None)
                host_json.write_text(json.dumps(hc))

            tmp = root / "bench"
            home, run, bindir, icons = tmp / "home", tmp / "run", tmp / "bin", tmp / "icons"
            for d in (home, run, bindir, icons):
                d.mkdir(parents=True)
            run.chmod(0o700)
            (home / ".claude").mkdir()
            (home / ".claude/settings.json").write_text('{\n  "note": "bench"\n}\n')
            (home / ".codex").mkdir()
            (home / ".codex/config.toml").write_text('model = "gpt-5"\n\n[tui]\nscreen_reader_detection_done = true\n')
            (home / ".bashrc").write_text("alias ll='ls -l'\n")
            mod.fake_papirus(icons)
            mod.install_cli_stubs(bindir, has_chromium=False)
            # Hors ligne : curl échoue proprement (step_theme ignore les archives et poursuit).
            (bindir / "curl").write_text("#!/bin/sh\nexit 1\n")
            (bindir / "curl").chmod(0o755)
            # PATH sans claude/codex réels de l'hôte : prouve l'indépendance des outils installés.
            clean_sys_bin = root / "sysbin"
            clean_sys_bin.mkdir()
            for d in os.environ["PATH"].split(":"):
                dp = pathlib.Path(d)
                if not dp.is_dir():
                    continue
                for exe in dp.iterdir():
                    if exe.name in ("claude", "codex", "chromium"):
                        continue
                    dst = clean_sys_bin / exe.name
                    if not os.path.lexists(dst):
                        dst.symlink_to(exe)

            parent = poisoned_parent_env(decoy, str(clean_sys_bin))
            env = mod.build_test_env(
                parent,
                tmp=tmp,
                home=home,
                run=run,
                bindir=bindir,
                icons=icons,
                wallpapers_repo=mod.git_repo(tmp / "src/wallpapers", "fond.png"),
                dm_repo=mod.git_repo(tmp / "src/dm", "install-all.sh"),
            )

            def run_install(*args):
                cmd = [
                    "dbus-run-session", "--", "bash", str(repo / "install.sh"),
                    "--no-packages", "--no-system", *args,
                ]
                return subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                      timeout=90, start_new_session=True)

            # 1. Installation simulée.
            r1 = run_install("--dry-run", "--profil", "travail")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(tree_snapshot(decoy), decoy_before, "dry-run a altéré le faux compte")
            self.assertFalse((home / "DigitalMicrograph").exists())

            # 2. Première installation.
            r2 = run_install("--profil", "travail")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(tree_snapshot(decoy), decoy_before, "1re installation a altéré le faux compte")
            self.assertTrue((home / ".claude/statusline-command.sh").is_symlink())
            self.assertIn("statusLine", (home / ".claude/settings.json").read_text())
            self.assertIn("status_line", (home / ".codex/config.toml").read_text())
            self.assertTrue((home / "DigitalMicrograph/install-all.sh").is_file())
            self.assertIn("42+test-login@users.noreply.github.com", (home / ".gitconfig").read_text())

            # 3. Deuxième installation.
            r3 = run_install("--profil", "travail")
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertEqual(tree_snapshot(decoy), decoy_before, "2e installation a altéré le faux compte")

            # 4. Échec intermédiaire (install.sh s'interrompt en cours de route).
            (repo / "hosts/multiroom-server.local").write_text("198.51.100.10 invalid extra\n")
            r4 = run_install("--profil", "travail")
            self.assertNotEqual(r4.returncode, 0, "l'échec intermédiaire attendu n'a pas échoué")
            self.assertEqual(tree_snapshot(decoy), decoy_before, "échec intermédiaire a altéré le faux compte")
            (repo / "hosts/multiroom-server.local").unlink()

            # 5. Désinstallation.
            r5 = run_install("--uninstall")
            self.assertEqual(r5.returncode, 0, r5.stderr)
            self.assertEqual(tree_snapshot(decoy), decoy_before, "désinstallation a altéré le faux compte")
            self.assertFalse((home / ".claude/statusline-command.sh").exists())
            self.assertNotIn("statusLine", (home / ".claude/settings.json").read_text())
            self.assertNotIn("status_line", (home / ".codex/config.toml").read_text())


class TestOutputsIsolation(unittest.TestCase):
    def setUp(self):
        # Chemin court dans /tmp pour respecter la limite 108 octets des sockets AF_UNIX.
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="qsbo-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.parent_run = self.tmp / "pr"
        self.parent_run.mkdir(mode=0o700)
        (self.parent_run / "hypr/real-parent").mkdir(parents=True)
        (self.parent_run / "hypr/real-parent/keep.txt").write_text("parent-ok\n")
        (self.parent_run / "hypr/sentinel-instance").mkdir(parents=True)
        (self.parent_run / "hypr/sentinel-instance/keep.txt").write_text("sentinel-ok\n")
        self.parent_wl_sock = make_unix_socket(self.parent_run / "wayland-parent")
        self.parent_hypr_sock = make_unix_socket(self.parent_run / "hypr/real-parent/.socket.sock")
        self.addCleanup(self.parent_wl_sock.close)
        self.addCleanup(self.parent_hypr_sock.close)

    def _base_env(self, fake_bin, extra=None):
        env = {
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.parent_run),
            "HYPRLAND_INSTANCE_SIGNATURE": "real-parent",
            "WAYLAND_DISPLAY": "wayland-parent",
            "WAYLAND_SOCKET": "99",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/decoy/session-bus",
            "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/decoy/system-bus",
            "SWAYSOCK": str(self.parent_run / "sway-parent.sock"),
            "I3SOCK": str(self.parent_run / "i3-parent.sock"),
            "QS_LOCK_STATE": str(self.parent_run / "real.locked"),
            "QS_IDLE_SOCKET": str(self.parent_run / "qs-idle.real.sock"),
            "QS_DESKTOP_HOME": "99999",
            "QS_GREETER_DIR": str(self.tmp / "greeter"),
            "QS_SNAPCAST_URL": "http://127.0.0.1:1780/jsonrpc",
            "QS_HANDOFF_TEST": "1",
            "QS_REMINDERS_SOCKET": str(self.parent_run / "reminders.sock"),
        }
        if extra:
            env.update(extra)
        return env

    def test_inherited_cleanup_vars_never_delete_parent_paths(self):
        decoy_work = self.tmp / "decoy-work"
        decoy_rt = self.tmp / "decoy-rt"
        decoy_work.mkdir()
        decoy_rt.mkdir()
        (decoy_work / "keep.txt").write_text("w\n")
        (decoy_rt / "keep.txt").write_text("r\n")
        fake_bin = self.tmp / "bin-fail"
        fake_bin.mkdir()
        for prog in ("sway", "Hyprland"):
            p = fake_bin / prog
            p.write_text("#!/bin/sh\nexit 1\n")
            p.chmod(0o755)
        bystander = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (bystander.kill(), bystander.wait()) if bystander.poll() is None else None)
        inherited = {
            "instance": "sentinel-instance",
            "work": str(decoy_work),
            "runtime_dir": str(decoy_rt),
            "bus_pid": str(bystander.pid),
            "session_pid": str(bystander.pid),
        }
        for mode in ("sway", "hyprland"):
            r = subprocess.run(
                ["bash", str(REPO / "scripts/test-outputs.sh"), mode],
                env=self._base_env(fake_bin, inherited),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(pid_alive(bystander.pid), f"{mode}: PID hérité tué par le nettoyage")
            self.assertTrue((self.parent_run / "hypr/sentinel-instance/keep.txt").exists(),
                            f"{mode}: instance héritée supprimée dans le runtime parent")
            self.assertTrue((self.parent_run / "hypr/real-parent/keep.txt").exists())
            self.assertTrue((decoy_work / "keep.txt").exists())
            self.assertTrue((decoy_rt / "keep.txt").exists())

    def test_missing_sockets_abort_before_output_commands(self):
        # 1. Hyprland : socket Wayland parente absente -> arrêt immédiat sans lancer Hyprland ni hyprctl.
        fake_bin = self.tmp / "bin-nosock"
        fake_bin.mkdir()
        calls = self.tmp / "nosock-calls.log"
        for prog in ("Hyprland", "hyprctl"):
            p = fake_bin / prog
            p.write_text(f"#!/bin/sh\necho {prog} \"$@\" >> {str(calls)!r}\nexit 0\n")
            p.chmod(0o755)
        r = subprocess.run(
            ["bash", str(REPO / "scripts/test-outputs.sh"), "hyprland"],
            env=self._base_env(fake_bin, {"WAYLAND_DISPLAY": "wayland-missing"}),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(calls.exists(), f"commandes exécutées malgré socket parent absente : {calls.read_text() if calls.exists() else ''}")

        # 2. Hyprland : socket Wayland enfant absente -> aucune commande de sortie envoyée.
        fake_bin2 = self.tmp / "bin-nochildwl"
        fake_bin2.mkdir()
        calls2 = self.tmp / "nochildwl-calls.log"
        (fake_bin2 / "Hyprland").write_text("""#!/usr/bin/python3
import os, pathlib, socket, time
rt = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
d = rt / "hypr" / f"child_{os.getpid()}"
d.mkdir(parents=True, exist_ok=True)
(d / "hyprland.lock").write_text(f"{os.getpid()}\\nwayland-absent\\n")
s1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s1.bind(str(d / ".socket.sock")); s1.listen(1)
s2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s2.bind(str(d / ".socket2.sock")); s2.listen(1)
time.sleep(20)
""")
        (fake_bin2 / "Hyprland").chmod(0o755)
        (fake_bin2 / "hyprctl").write_text(f"""#!/usr/bin/python3
import json, os, sys
with open({str(calls2)!r}, "a") as f:
    f.write(json.dumps({{"sig": os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"), "argv": sys.argv[1:]}}) + "\\n")
if sys.argv[1:] == ["instances", "-j"]:
    print("[]")
else:
    print("ok")
""")
        (fake_bin2 / "hyprctl").chmod(0o755)
        r2 = subprocess.run(
            ["bash", str(REPO / "scripts/test-outputs.sh"), "hyprland"],
            env=self._base_env(fake_bin2),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(r2.returncode, 0)
        recorded = [json.loads(l) for l in calls2.read_text().splitlines()] if calls2.exists() else []
        mutating = [c for c in recorded if c["argv"][:1] in (["output"], ["eval"], ["dispatch"])]
        self.assertEqual(mutating, [], f"commandes de sortie envoyées sans socket Wayland enfant : {mutating}")

        # 3. Sway : WAYLAND_DISPLAY renvoyé ne correspond pas à une socket existante -> aucune commande output mode.
        fake_bin3 = self.tmp / "bin-sway-nowl"
        fake_bin3.mkdir()
        calls3 = self.tmp / "sway-nowl.log"
        (fake_bin3 / "sway").write_text("""#!/usr/bin/python3
import os, pathlib, socket, time
rt = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
sock = rt / f"sway-ipc.{os.getuid()}.{os.getpid()}.sock"
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(str(sock)); s.listen(1)
time.sleep(20)
""")
        (fake_bin3 / "sway").chmod(0o755)
        (fake_bin3 / "swaymsg").write_text(f"""#!/usr/bin/python3
import json, os, re, sys
args = sys.argv[1:]
with open({str(calls3)!r}, "a") as f:
    f.write(json.dumps(args) + "\\n")
if args and args[0].startswith("exec "):
    m = re.search(r">\\s*(\\S+)", args[0])
    if m:
        open(m.group(1), "w").write("wayland-nonexistent\\n")
elif args == ["-t", "get_outputs"]:
    print(json.dumps([{{"name": f"HEADLESS-{{i}}", "active": True, "rect": {{"x": 0, "y": 0, "width": 1920, "height": 1080}}}} for i in (1, 2, 3)]))
""")
        (fake_bin3 / "swaymsg").chmod(0o755)
        r3 = subprocess.run(
            ["bash", str(REPO / "scripts/test-outputs.sh"), "sway"],
            env=self._base_env(fake_bin3),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(r3.returncode, 0)
        recorded3 = [json.loads(l) for l in calls3.read_text().splitlines()] if calls3.exists() else []
        mutating3 = [c for c in recorded3 if c and c[0] == "output"]
        self.assertEqual(mutating3, [], f"commandes output envoyées malgré socket Wayland Sway absente : {mutating3}")

    def test_physical_monitor_detected_aborts_before_output_commands(self):
        fake_bin = self.tmp / "bin-phys"
        fake_bin.mkdir()
        calls = self.tmp / "phys-calls.log"
        (fake_bin / "Hyprland").write_text("""#!/usr/bin/python3
import os, pathlib, socket, time
rt = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
d = rt / "hypr" / f"child_{os.getpid()}"
d.mkdir(parents=True, exist_ok=True)
(d / "hyprland.lock").write_text(f"{os.getpid()}\\nwayland-child\\n")
socks = []
for sp in (d / ".socket.sock", d / ".socket2.sock", rt / "wayland-child"):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(str(sp)); s.listen(1); socks.append(s)
time.sleep(20)
""")
        (fake_bin / "Hyprland").chmod(0o755)
        (fake_bin / "hyprctl").write_text(f"""#!/usr/bin/python3
import json, os, pathlib, sys
rt = os.environ.get("XDG_RUNTIME_DIR", "")
argv = sys.argv[1:]
with open({str(calls)!r}, "a") as f:
    f.write(json.dumps(argv) + "\\n")
if argv == ["instances", "-j"]:
    hypr_dir = pathlib.Path(rt) / "hypr"
    out = []
    if hypr_dir.is_dir():
        for d in sorted(hypr_dir.iterdir()):
            lines = (d / "hyprland.lock").read_text().splitlines()
            out.append({{"instance": d.name, "pid": int(lines[0]), "wl_socket": lines[1]}})
    print(json.dumps(out))
elif argv[:2] == ["monitors", "all"]:
    print(json.dumps([{{"name": "DP-1", "disabled": False, "x": 0, "y": 0, "width": 3840, "height": 2160, "scale": 1.5}}]))
else:
    print("ok")
""")
        (fake_bin / "hyprctl").chmod(0o755)
        r = subprocess.run(
            ["bash", str(REPO / "scripts/test-outputs.sh"), "hyprland"],
            env=self._base_env(fake_bin),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(r.returncode, 0)
        recorded = [json.loads(l) for l in calls.read_text().splitlines()] if calls.exists() else []
        mutating = [c for c in recorded if c[:1] in (["output"], ["eval"], ["dispatch"])]
        self.assertEqual(mutating, [], f"commandes de sortie envoyées malgré un écran physique DP-1 : {mutating}")

        # Cas symétrique Sway : un écran physique DP-1 doit stopper avant toute commande `output`.
        fake_bin_sway = self.tmp / "bin-phys-sway"
        fake_bin_sway.mkdir()
        calls_sway = self.tmp / "phys-sway-calls.log"
        (fake_bin_sway / "sway").write_text("""#!/usr/bin/python3
import os, pathlib, socket, time
rt = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
socks = []
for sp in (rt / f"sway-ipc.{os.getuid()}.{os.getpid()}.sock", rt / "wayland-sway"):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(str(sp)); s.listen(1); socks.append(s)
time.sleep(20)
""")
        (fake_bin_sway / "sway").chmod(0o755)
        (fake_bin_sway / "swaymsg").write_text(f"""#!/usr/bin/python3
import json, re, sys
args = sys.argv[1:]
with open({str(calls_sway)!r}, "a") as f:
    f.write(json.dumps(args) + "\\n")
if args and args[0].startswith("exec "):
    m = re.search(r">\\s*(\\S+)", args[0])
    if m:
        open(m.group(1), "w").write("wayland-sway\\n")
elif args == ["-t", "get_outputs"]:
    print(json.dumps([{{"name": "DP-1", "active": True, "rect": {{"x": 0, "y": 0, "width": 3840, "height": 2160}}}}]))
""")
        (fake_bin_sway / "swaymsg").chmod(0o755)
        r_sway = subprocess.run(
            ["bash", str(REPO / "scripts/test-outputs.sh"), "sway"],
            env=self._base_env(fake_bin_sway),
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(r_sway.returncode, 0)
        recorded_sway = [json.loads(l) for l in calls_sway.read_text().splitlines()] if calls_sway.exists() else []
        mutating_sway = [c for c in recorded_sway if c and c[0] == "output"]
        self.assertEqual(mutating_sway, [], f"commandes output Sway envoyées malgré un écran physique DP-1 : {mutating_sway}")

    def test_hyprland_concurrent_instance_targets_only_child_and_stubs_services(self):
        fake_bin = self.tmp / "bin-hypr-ok"
        fake_bin.mkdir()
        hypr_env_file = self.tmp / "hypr-env.json"
        qs_probe_file = self.tmp / "qs-probe.json"
        calls_file = self.tmp / "hypr-calls.log"
        # Dossier concurrent préexistant dans le runtime parent : ne doit jamais être touché.
        (self.parent_run / "hypr/aaa_parent_concurrent").mkdir(parents=True)
        (self.parent_run / "hypr/aaa_parent_concurrent/keep.txt").write_text("keep\n")

        (fake_bin / "Hyprland").write_text(f"""#!/usr/bin/python3
import json, os, pathlib, socket, time
rt = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
pathlib.Path({str(hypr_env_file)!r}).write_text(json.dumps({{
    "pid": os.getpid(),
    "runtime": str(rt),
    "runtime_mode": oct(rt.stat().st_mode & 0o777),
    "wayland": os.environ.get("WAYLAND_DISPLAY"),
    "wayland_socket": os.environ.get("WAYLAND_SOCKET"),
    "dbus_session": os.environ.get("DBUS_SESSION_BUS_ADDRESS"),
    "dbus_system": os.environ.get("DBUS_SYSTEM_BUS_ADDRESS"),
    "aq_backend": os.environ.get("AQ_BACKEND"),
    "qs_lock": os.environ.get("QS_LOCK_STATE"),
    "qs_idle": os.environ.get("QS_IDLE_SOCKET"),
    "qs_home": os.environ.get("QS_DESKTOP_HOME"),
}}))
socks = []
# Instance concurrente qui trie alphabétiquement AVANT l'enfant dans le même runtime privé !
for name, pid, wl in [("aaa_concurrent_decoy", 999999, "wayland-decoy"), (f"zzz_child_{{os.getpid()}}", os.getpid(), "wayland-child")]:
    d = rt / "hypr" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "hyprland.lock").write_text(f"{{pid}}\\n{{wl}}\\n")
    for sp in (d / ".socket.sock", d / ".socket2.sock", rt / wl):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(str(sp)); s.listen(1); socks.append(s)
time.sleep(30)
""")
        (fake_bin / "Hyprland").chmod(0o755)
        state_file = self.tmp / "headless-count"
        state_file.write_text("0")
        (fake_bin / "hyprctl").write_text(f"""#!/usr/bin/python3
import json, os, pathlib, sys
sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
rt = os.environ.get("XDG_RUNTIME_DIR", "")
argv = sys.argv[1:]
with open({str(calls_file)!r}, "a") as f:
    f.write(json.dumps({{"sig": sig, "rt": rt, "argv": argv}}) + "\\n")
if argv == ["instances", "-j"]:
    out = []
    hypr_dir = pathlib.Path(rt) / "hypr"
    if hypr_dir.is_dir():
        for d in sorted(hypr_dir.iterdir()):
            lock = d / "hyprland.lock"
            if lock.is_file():
                lines = lock.read_text().splitlines()
                out.append({{"instance": d.name, "pid": int(lines[0]), "wl_socket": lines[1]}})
    print(json.dumps(out))
elif argv == ["clients", "-j"]:
    print("[]")
elif argv[:2] == ["output", "create"]:
    n = int(pathlib.Path({str(state_file)!r}).read_text()) + 1
    pathlib.Path({str(state_file)!r}).write_text(str(n))
    print("ok")
elif argv[:2] == ["monitors", "all"]:
    n = int(pathlib.Path({str(state_file)!r}).read_text())
    mons = [{{"name": f"HEADLESS-{{i}}", "disabled": False, "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0}} for i in range(1, n + 1)]
    print(json.dumps(mons))
else:
    print("ok")
""")
        (fake_bin / "hyprctl").chmod(0o755)
        (fake_bin / "qs").write_text(f"""#!/usr/bin/python3
import json, os, pathlib, shutil, sys
if sys.argv[1:2] == ["-p"]:
    stubs = {{cmd: shutil.which(cmd) for cmd in {STUBBED_COMMANDS!r}}}
    pathlib.Path({str(qs_probe_file)!r}).write_text(json.dumps({{
        "env": dict(os.environ),
        "stubs": stubs,
    }}))
sys.exit(1)
""")
        (fake_bin / "qs").chmod(0o755)

        r = subprocess.run(
            ["bash", str(REPO / "scripts/test-outputs.sh"), "hyprland"],
            env=self._base_env(fake_bin),
            capture_output=True,
            text=True,
            timeout=30,
        )
        # qs retourne 1 exprès après avoir enregistré son environnement : le script s'arrête proprement.
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(hypr_env_file.exists(), r.stderr)
        henv = json.loads(hypr_env_file.read_text())
        self.assertNotEqual(henv["runtime"], str(self.parent_run), "Hyprland doit utiliser un XDG_RUNTIME_DIR privé")
        self.assertEqual(henv["runtime_mode"], "0o700")
        self.assertEqual(henv["wayland"], str(self.parent_run / "wayland-parent"))
        self.assertIsNone(henv["wayland_socket"])
        self.assertIsNone(henv["dbus_session"])
        self.assertIsNone(henv["dbus_system"])
        self.assertEqual(henv["aq_backend"], "wayland")
        self.assertIsNone(henv["qs_lock"])
        self.assertIsNone(henv["qs_idle"])
        self.assertIsNone(henv["qs_home"])

        child_sig = f"zzz_child_{henv['pid']}"
        calls = [json.loads(l) for l in calls_file.read_text().splitlines()]
        # Aucune commande vers l'instance concurrente !
        self.assertEqual([c for c in calls if c["sig"] == "aaa_concurrent_decoy"], [])
        # Aucune commande de sortie vers real-parent !
        parent_mut = [c for c in calls if c["sig"] == "real-parent" and c["argv"][:1] in (["output"], ["eval"])]
        self.assertEqual(parent_mut, [])
        # La vérification d'identité (instances -j) précède la première commande modifiant les sorties.
        child_calls = [c for c in calls if c["sig"] == child_sig]
        first_verify = next((i for i, c in enumerate(child_calls) if c["argv"] == ["instances", "-j"]), None)
        first_mut = next((i for i, c in enumerate(child_calls) if c["argv"][:1] in (["output"], ["eval"])), None)
        self.assertIsNotNone(first_verify, "vérification instances -j manquante sur l'instance enfant")
        self.assertIsNotNone(first_mut, "commandes de sortie attendues sur l'instance enfant")
        self.assertLess(first_verify, first_mut, "l'identité doit être vérifiée avant toute modification de sortie")

        self.assertTrue(qs_probe_file.exists(), f"qs n'a pas été lancé : {r.stderr}")
        qprobe = json.loads(qs_probe_file.read_text())
        qenv = qprobe["env"]
        self.assertEqual(qenv.get("XDG_RUNTIME_DIR"), henv["runtime"])
        self.assertEqual(qenv.get("HYPRLAND_INSTANCE_SIGNATURE"), child_sig)
        self.assertEqual(qenv.get("WAYLAND_DISPLAY"), "wayland-child")
        self.assertEqual(qenv.get("QS_TEST"), "1")
        for forbidden in ("QS_LOCK_STATE", "QS_IDLE_SOCKET", "QS_DESKTOP_HOME", "QS_GREETER_DIR",
                          "QS_SNAPCAST_URL", "QS_HANDOFF_TEST", "QS_REMINDERS_SOCKET", "SWAYSOCK", "I3SOCK"):
            self.assertNotIn(forbidden, qenv, f"{forbidden} ne doit pas atteindre Quickshell")
        for cmd, resolved in qprobe["stubs"].items():
            self.assertIsNotNone(resolved, f"{cmd} doit être simulé dans PATH")
            self.assertFalse(resolved.startswith(("/usr/", "/bin/")), f"{cmd} résout vers le vrai binaire : {resolved}")

        # Nettoyage : runtime privé supprimé, processus enfant tué, runtime parent intact.
        self.assertFalse(pathlib.Path(henv["runtime"]).exists(), "runtime privé non supprimé au nettoyage")
        self.assertFalse(pid_alive(henv["pid"]), "Hyprland enfant encore vivant après nettoyage")
        self.assertTrue((self.parent_run / "hypr/real-parent/keep.txt").exists())
        self.assertTrue((self.parent_run / "hypr/aaa_parent_concurrent/keep.txt").exists())

    def test_sway_isolation_and_service_stubs(self):
        fake_bin = self.tmp / "bin-sway-ok"
        fake_bin.mkdir()
        sway_env_file = self.tmp / "sway-env.json"
        qs_probe_file = self.tmp / "sway-qs-probe.json"
        (fake_bin / "sway").write_text(f"""#!/usr/bin/python3
import json, os, pathlib, socket, time
rt = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
pathlib.Path({str(sway_env_file)!r}).write_text(json.dumps({{
    "pid": os.getpid(),
    "runtime": str(rt),
    "runtime_mode": oct(rt.stat().st_mode & 0o777),
    "wayland_socket": os.environ.get("WAYLAND_SOCKET"),
    "dbus_session": os.environ.get("DBUS_SESSION_BUS_ADDRESS"),
    "dbus_system": os.environ.get("DBUS_SYSTEM_BUS_ADDRESS"),
    "qs_lock": os.environ.get("QS_LOCK_STATE"),
    "qs_idle": os.environ.get("QS_IDLE_SOCKET"),
}}))
socks = []
for sp in (rt / f"sway-ipc.{{os.getuid()}}.{{os.getpid()}}.sock", rt / "wayland-sway"):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(str(sp)); s.listen(1); socks.append(s)
time.sleep(30)
""")
        (fake_bin / "sway").chmod(0o755)
        (fake_bin / "swaymsg").write_text("""#!/usr/bin/python3
import json, re, sys
args = sys.argv[1:]
if args and args[0].startswith("exec "):
    m = re.search(r">\\s*(\\S+)", args[0])
    if m:
        open(m.group(1), "w").write("wayland-sway\\n")
elif args == ["-t", "get_outputs"]:
    print(json.dumps([{"name": f"HEADLESS-{i}", "active": True, "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080}} for i in (1, 2, 3)]))
""")
        (fake_bin / "swaymsg").chmod(0o755)
        (fake_bin / "qs").write_text(f"""#!/usr/bin/python3
import json, os, pathlib, shutil, sys
if sys.argv[1:2] == ["-p"]:
    stubs = {{cmd: shutil.which(cmd) for cmd in {STUBBED_COMMANDS!r}}}
    pathlib.Path({str(qs_probe_file)!r}).write_text(json.dumps({{"env": dict(os.environ), "stubs": stubs}}))
sys.exit(1)
""")
        (fake_bin / "qs").chmod(0o755)

        r = subprocess.run(
            ["bash", str(REPO / "scripts/test-outputs.sh"), "sway"],
            env=self._base_env(fake_bin, {"instance": "sentinel-instance"}),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(r.returncode, 0)
        senv = json.loads(sway_env_file.read_text())
        self.assertNotEqual(senv["runtime"], str(self.parent_run))
        self.assertEqual(senv["runtime_mode"], "0o700")
        self.assertIsNone(senv["wayland_socket"])
        self.assertIsNone(senv["dbus_session"])
        self.assertIsNone(senv["dbus_system"])
        self.assertIsNone(senv["qs_lock"])
        self.assertIsNone(senv["qs_idle"])
        qprobe = json.loads(qs_probe_file.read_text())
        qenv = qprobe["env"]
        expected_sock = f"{senv['runtime']}/sway-ipc.{os.getuid()}.{senv['pid']}.sock"
        self.assertEqual(qenv.get("XDG_RUNTIME_DIR"), senv["runtime"])
        self.assertEqual(qenv.get("SWAYSOCK"), expected_sock)
        self.assertEqual(qenv.get("I3SOCK"), expected_sock)
        self.assertEqual(qenv.get("WAYLAND_DISPLAY"), "wayland-sway")
        for forbidden in ("HYPRLAND_INSTANCE_SIGNATURE", "QS_LOCK_STATE", "QS_IDLE_SOCKET", "QS_DESKTOP_HOME", "QS_GREETER_DIR"):
            self.assertNotIn(forbidden, qenv)
        for cmd, resolved in qprobe["stubs"].items():
            self.assertIsNotNone(resolved, f"{cmd} doit être simulé dans PATH")
            self.assertFalse(resolved.startswith(("/usr/", "/bin/")), f"{cmd} résout vers le vrai binaire : {resolved}")
        self.assertFalse(pathlib.Path(senv["runtime"]).exists())
        self.assertFalse(pid_alive(senv["pid"]))
        self.assertTrue((self.parent_run / "hypr/sentinel-instance/keep.txt").exists())

    def test_interrupted_startup_cleans_up_process_group_and_private_dirs(self):
        for sig, mode in ((signal.SIGTERM, "sway"), (signal.SIGINT, "hyprland")):
            fake_bin = self.tmp / f"bin-int-{mode}"
            fake_bin.mkdir()
            info_file = self.tmp / f"int-{mode}.json"
            prog = "sway" if mode == "sway" else "Hyprland"
            (fake_bin / prog).write_text(f"""#!/usr/bin/python3
import json, os, pathlib, subprocess, time
child = subprocess.Popen(["sleep", "60"])
tmp_info = pathlib.Path({str(info_file) + ".tmp"!r})
tmp_info.write_text(json.dumps({{
    "pid": os.getpid(),
    "child_pid": child.pid,
    "runtime": os.environ.get("XDG_RUNTIME_DIR"),
}}))
os.replace(tmp_info, {str(info_file)!r})
time.sleep(60)
""")
            (fake_bin / prog).chmod(0o755)
            proc = subprocess.Popen(
                ["bash", str(REPO / "scripts/test-outputs.sh"), mode],
                env=self._base_env(fake_bin, {"instance": "sentinel-instance"}),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            info = None
            try:
                self.assertTrue(wait_for(info_file.exists, timeout=10.0), f"{mode}: faux compositeur non lancé")
                info = json.loads(info_file.read_text())
                proc.send_signal(sig)
                proc.wait(timeout=10)
                self.assertNotEqual(proc.returncode, 0)
                self.assertTrue(wait_for(lambda: not pid_alive(info["pid"]) and not pid_alive(info["child_pid"]), timeout=5.0),
                                f"{mode}/{sig.name}: processus orphelins après interruption")
                self.assertNotEqual(info["runtime"], str(self.parent_run))
                self.assertFalse(pathlib.Path(info["runtime"]).exists(), f"{mode}/{sig.name}: runtime privé restant")
                self.assertTrue((self.parent_run / "hypr/sentinel-instance/keep.txt").exists())
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=5)
                if info:
                    for stray in (info.get("pid"), info.get("child_pid")):
                        if stray and pid_alive(stray):
                            try:
                                os.kill(stray, signal.SIGKILL)
                            except OSError:
                                pass


if __name__ == "__main__":
    unittest.main()
