#!/usr/bin/env python3
"""Tests unitaires et d'intégration isolés de scripts/multiroom-setup.py.

Usage : python3 scripts/test-multiroom-setup.py [-v]
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts/multiroom-setup.py"
TEMPLATES = REPO / "dotfiles/multiroom"
EXAMPLE = REPO / "hosts/multiroom-host.example.json"


def load_module():
    path = REPO / "scripts/multiroom-setup.py"
    spec = importlib.util.spec_from_file_location("qs_multiroom_setup", path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class ConfigAndRenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def _write_cfg(self, td, data):
        p = Path(td) / "host.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_load_example_config(self):
        cfg = self.mod.load_config(EXAMPLE)
        self.assertEqual(cfg.local_sink, "alsa_output.usb-Example_DAC-00.iec958-stereo")
        self.assertEqual(cfg.host_id, "host-bureau")
        self.assertEqual(cfg.remote_ip, "198.51.100.10")
        self.assertEqual(cfg.wait_service, "zerotier-one.service")
        self.assertTrue(cfg.airplay.enabled)
        self.assertEqual(cfg.airplay.name, "Multiroom")
        self.assertEqual(cfg.airplay.interface, "eth0")
        self.assertEqual(cfg.airplay.port, 7002)
        self.assertFalse(cfg.airplay.allow_session_interruption)
        self.assertEqual(cfg.airplay.session_timeout, 60)
        self.assertEqual(cfg.airplay.log_verbosity, 1)
        self.assertEqual(cfg.airplay.tcp_retries2, 7)

    def test_load_minimal_and_airplay_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self.mod.load_config(self._write_cfg(td, {}))
            self.assertIsNone(cfg.local_sink)
            self.assertIsNone(cfg.host_id)
            self.assertIsNone(cfg.remote_ip)
            self.assertIsNone(cfg.wait_service)
            self.assertFalse(cfg.airplay.enabled)

            cfg2 = self.mod.load_config(
                self._write_cfg(td, {"airplay": {"enabled": True, "interface": "br0"}})
            )
            self.assertTrue(cfg2.airplay.enabled)
            self.assertEqual(cfg2.airplay.name, "Multiroom")
            self.assertEqual(cfg2.airplay.port, 7002)
            self.assertFalse(cfg2.airplay.allow_session_interruption)
            self.assertEqual(cfg2.airplay.session_timeout, 60)
            self.assertEqual(cfg2.airplay.log_verbosity, 1)
            self.assertEqual(cfg2.airplay.tcp_retries2, 7)

            cfg3 = self.mod.load_config(
                self._write_cfg(
                    td,
                    {"airplay": {"enabled": True, "interface": "br0", "sessionTimeout": 0}},
                )
            )
            self.assertEqual(cfg3.airplay.session_timeout, 0)

    def test_reject_invalid_configs(self):
        invalid_cases = [
            ("unknown-top-key", {"hostID": "typo"}),
            ("unknown-airplay-key", {"airplay": {"enabled": False, "bogus": 1}}),
            ("sink-without-hostId", {"localSink": "alsa_output.dac"}),
            ("sink-with-empty-hostId", {"localSink": "alsa_output.dac", "hostId": ""}),
            ("airplay-without-interface", {"airplay": {"enabled": True}}),
            ("remoteIp-loopback", {"remoteIp": "127.0.0.1"}),
            ("remoteIp-unspecified", {"remoteIp": "0.0.0.0"}),
            ("remoteIp-multicast", {"remoteIp": "224.0.0.1"}),
            ("remoteIp-ipv6", {"remoteIp": "2001:db8::1"}),
            ("remoteIp-garbage", {"remoteIp": "not-an-ip"}),
            ("port-bool", {"airplay": {"enabled": True, "interface": "eth0", "port": True}}),
            ("port-privileged", {"airplay": {"enabled": True, "interface": "eth0", "port": 80}}),
            ("port-overflow", {"airplay": {"enabled": True, "interface": "eth0", "port": 70000}}),
            ("tcpRetries2-bool", {"airplay": {"enabled": True, "interface": "eth0", "tcpRetries2": True}}),
            ("tcpRetries2-low", {"airplay": {"enabled": True, "interface": "eth0", "tcpRetries2": 4}}),
            ("tcpRetries2-high", {"airplay": {"enabled": True, "interface": "eth0", "tcpRetries2": 16}}),
            ("sessionTimeout-too-small", {"airplay": {"enabled": True, "interface": "eth0", "sessionTimeout": 30}}),
            ("sessionTimeout-bool", {"airplay": {"enabled": True, "interface": "eth0", "sessionTimeout": False}}),
            ("logVerbosity-high", {"airplay": {"enabled": True, "interface": "eth0", "logVerbosity": 4}}),
            ("sink-injection", {"localSink": 'dac"; rm -rf /', "hostId": "ok-id"}),
            ("sink-leading-dash", {"localSink": "-v", "hostId": "ok-id"}),
            ("hostId-space", {"localSink": "alsa_output.dac", "hostId": "bad id"}),
            ("hostId-leading-dash", {"localSink": "alsa_output.dac", "hostId": "-bad"}),
            ("interface-too-long", {"airplay": {"enabled": True, "interface": "a" * 16}}),
            ("interface-leading-dash", {"airplay": {"enabled": True, "interface": "-eth0"}}),
            ("interface-slash", {"airplay": {"enabled": True, "interface": "eth0/1"}}),
            ("name-quote", {"airplay": {"enabled": True, "interface": "eth0", "name": 'Bad"Name'}}),
            ("name-newline", {"airplay": {"enabled": True, "interface": "eth0", "name": "Bad\nName"}}),
            ("waitService-bad", {"remoteIp": "198.51.100.10", "waitService": "bad;rm -rf /"}),
            ("waitService-leading-dash", {"remoteIp": "198.51.100.10", "waitService": "-q.service"}),
            ("waitService-bad-without-remoteIp", {"waitService": "bad;rm -rf /"}),
        ]
        with tempfile.TemporaryDirectory() as td:
            for label, payload in invalid_cases:
                with self.subTest(case=label):
                    p = self._write_cfg(td, payload)
                    with self.assertRaises(self.mod.ConfigError):
                        self.mod.load_config(p)

    def test_render_full_and_partial_combinations(self):
        home = Path("/srv/test-home")
        runtime = Path("/run/user/1234")

        full = self.mod.load_config(EXAMPLE)
        u_full = self.mod.render_user_files(full, home, runtime, TEMPLATES)
        s_full = self.mod.render_system_files(full, TEMPLATES)
        self.assertEqual(len(u_full), 11)
        self.assertEqual(len(s_full), 3)
        for rel, body in {**u_full, **s_full}.items():
            self.assertNotIn("@@", body, f"unsubstituted placeholder in {rel}")

        self.assertIn("/run/user/1234/snapfifo", u_full[".config/pipewire/pipewire.conf.d/60-snapcast-fifo.conf"])
        self.assertIn("alsa_output.usb-Example_DAC-00.iec958-stereo", u_full[".config/pipewire/client.conf.d/60-multiroom.conf"])
        self.assertIn("AirPlayMultiroom", u_full[".config/pipewire/client.conf.d/60-multiroom.conf"])
        self.assertIn("bind_to_address = 198.51.100.10", u_full[".config/snapcast/snapserver.conf"])
        self.assertIn("host = 198.51.100.10", u_full[".config/snapcast/snapserver.conf"])
        self.assertIn("datadir = /srv/test-home/.local/share/snapserver", u_full[".config/snapcast/snapserver.conf"])
        self.assertIn("pipe:///run/user/1234/snapfifo", u_full[".config/snapcast/snapserver.conf"])
        self.assertIn('allow_session_interruption = "no";', u_full[".config/shairport-sync/shairport-sync.conf"])
        self.assertIn("log_verbosity = 1;", u_full[".config/shairport-sync/shairport-sync.conf"])
        self.assertIn("snapclient.service shairport-sync.service pipewire-pulse-multiroom.socket", u_full[".config/systemd/user/snapserver.service"])
        self.assertIn("zerotier-one.service", u_full[".config/systemd/user/snapserver.service"])
        self.assertIn("ListenStream=198.51.100.10:4713", u_full[".config/systemd/user/pipewire-pulse-multiroom.socket"])
        self.assertIn("net.ipv4.tcp_retries2 = 7", s_full["etc/sysctl.d/99-airplay-tcp.conf"])

        with tempfile.TemporaryDirectory() as td:
            # Sans AirPlay
            no_ap = self.mod.load_config(self._write_cfg(td, {
                "localSink": "alsa_output.dac",
                "hostId": "box-local",
                "remoteIp": "198.51.100.10",
                "airplay": {"enabled": False},
            }))
            u_no_ap = self.mod.render_user_files(no_ap, home, runtime, TEMPLATES)
            s_no_ap = self.mod.render_system_files(no_ap, TEMPLATES)
            self.assertEqual(len(u_no_ap), 9)
            self.assertEqual(s_no_ap, {})
            self.assertNotIn(".config/shairport-sync/shairport-sync.conf", u_no_ap)
            self.assertNotIn("AirPlayMultiroom", u_no_ap[".config/pipewire/client.conf.d/60-multiroom.conf"])
            self.assertNotIn("shairport-sync.service", u_no_ap[".config/systemd/user/snapserver.service"])

            # Sans remoteIp
            no_rem = self.mod.load_config(self._write_cfg(td, {
                "localSink": "alsa_output.dac",
                "hostId": "box-local",
                "airplay": {"enabled": True, "interface": "eth0"},
            }))
            u_no_rem = self.mod.render_user_files(no_rem, home, runtime, TEMPLATES)
            self.assertEqual(len(u_no_rem), 7)
            self.assertNotIn(".config/pipewire/pipewire-pulse.conf.d/65-tcp-hardening.conf", u_no_rem)
            self.assertNotIn(".config/wireplumber/wireplumber.conf.d/65-tcp-multiroom-access.conf", u_no_rem)
            self.assertNotIn(".config/systemd/user/pipewire-pulse-multiroom.socket", u_no_rem)
            self.assertNotIn("host =", u_no_rem[".config/snapcast/snapserver.conf"])
            self.assertNotIn("ExecStartPre=", u_no_rem[".config/systemd/user/snapserver.service"])

            # Minimal (sans localSink, sans remoteIp, sans AirPlay)
            minimal = self.mod.load_config(self._write_cfg(td, {}))
            u_min = self.mod.render_user_files(minimal, home, runtime, TEMPLATES)
            self.assertEqual(
                sorted(u_min),
                [
                    ".config/pipewire/pipewire.conf.d/60-snapcast-fifo.conf",
                    ".config/snapcast/snapserver.conf",
                    ".config/systemd/user/snapserver.service",
                ],
            )

    def test_patch_avahi_conf(self):
        sample = (
            "[server]\n"
            "use-ipv4=yes\n"
            "use-ipv6=yes\n"
            "#other=1\n"
            "\n"
            "[publish]\n"
            "#publish-aaaa-on-ipv4=yes\n"
            "publish-hinfo=no\n"
        )
        patched = self.mod.patch_avahi_conf(sample)
        self.assertIn("use-ipv4=yes\nuse-ipv6=no\n#other=1\n", patched)
        self.assertIn("[publish]\npublish-aaaa-on-ipv4=no\npublish-hinfo=no\n", patched)
        self.assertEqual(self.mod.patch_avahi_conf(patched), patched)

        # Sections ou clés absentes
        sparse = "[server]\nuse-ipv4=yes\n"
        patched2 = self.mod.patch_avahi_conf(sparse)
        self.assertIn("[server]\nuse-ipv4=yes\nuse-ipv6=no\n", patched2)
        self.assertIn("[publish]\npublish-aaaa-on-ipv4=no\n", patched2)
        self.assertEqual(self.mod.patch_avahi_conf(patched2), patched2)

        # Clés actives dupliquées : la dernière ne doit pas contredire le patch
        dups = "[server]\nuse-ipv6=no\nuse-ipv6=yes\n[publish]\npublish-aaaa-on-ipv4=no\npublish-aaaa-on-ipv4=yes\n"
        patched3 = self.mod.patch_avahi_conf(dups)
        self.assertEqual(patched3.count("use-ipv6="), 1)
        self.assertIn("use-ipv6=no\n", patched3)
        self.assertEqual(patched3.count("publish-aaaa-on-ipv4="), 1)
        self.assertIn("publish-aaaa-on-ipv4=no\n", patched3)

    def test_single_pass_template_and_path_validation(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self.mod.load_config(self._write_cfg(td, {
                "airplay": {"enabled": True, "interface": "eth0", "name": "Salon @@AIRPLAY_PORT@@"},
            }))
            rendered = self.mod.render_user_files(cfg, Path("/srv/test-home"), Path("/run/user/1234"), TEMPLATES)
            self.assertIn('name = "Salon @@AIRPLAY_PORT@@";', rendered[".config/shairport-sync/shairport-sync.conf"])

            with self.assertRaises(self.mod.SetupError):
                self.mod.render_user_files(cfg, Path("/srv/bad home"), Path("/run/user/1234"), TEMPLATES)
            with self.assertRaises(self.mod.SetupError):
                self.mod.render_user_files(cfg, Path("/srv/test-home"), Path("/run/user/1?x=1"), TEMPLATES)


DEFAULT_AVAHI = (
    "[server]\n"
    "use-ipv4=yes\n"
    "#use-ipv6=yes\n"
    "\n"
    "[publish]\n"
    "publish-hinfo=no\n"
    "#publish-aaaa-on-ipv4=yes\n"
)


class InstallEngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def _make_sandbox(self, td: str, avahi_text: str | None = DEFAULT_AVAHI):
        base = Path(td)
        root = base / "root"
        home = base / "home"
        runtime = base / "run"
        root.mkdir()
        home.mkdir()
        runtime.mkdir(mode=0o700)
        if avahi_text is not None:
            avahi = root / "etc/avahi/avahi-daemon.conf"
            avahi.parent.mkdir(parents=True, exist_ok=True)
            avahi.write_text(avahi_text, encoding="utf-8")
        return root, home, runtime

    def _run_cli(self, *args, env=None):
        run_env = os.environ.copy()
        if env:
            run_env.update(env)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=run_env,
        )

    def test_full_install_idempotent_status_and_uninstall(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg)
            conflict = Path(td) / "no-conflict.local"

            # Dry-run writes nothing
            r = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "--dry-run", "install",
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse((home / ".config/snapcast/snapserver.conf").exists())
            self.assertEqual((root / "etc/avahi/avahi-daemon.conf").read_text(), DEFAULT_AVAHI)

            # Real staged install
            r = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((home / ".config/pipewire/pipewire.conf.d/60-snapcast-fifo.conf").is_file())
            self.assertTrue((home / ".config/pipewire/client.conf.d/60-multiroom.conf").is_file())
            self.assertTrue((home / ".config/pipewire/pipewire-pulse.conf.d/65-tcp-hardening.conf").is_file())
            self.assertTrue((home / ".config/wireplumber/wireplumber.conf.d/65-tcp-multiroom-access.conf").is_file())
            self.assertTrue((home / ".config/snapcast/snapserver.conf").is_file())
            self.assertTrue((home / ".config/shairport-sync/shairport-sync.conf").is_file())
            self.assertTrue((home / ".config/systemd/user/snapserver.service").is_file())
            self.assertTrue((home / ".config/systemd/user/snapclient.service").is_file())
            self.assertTrue((home / ".config/systemd/user/pipewire-pulse-multiroom.socket").is_file())
            self.assertTrue((home / ".config/systemd/user/pipewire-pulse-multiroom.service").is_file())
            self.assertTrue((home / ".config/systemd/user/shairport-sync.service.d/10-multiroom.conf").is_file())
            self.assertTrue((root / "etc/systemd/system/nqptp.service.d/10-restart.conf").is_file())
            self.assertTrue((root / "etc/sysctl.d/99-airplay-tcp.conf").is_file())
            self.assertTrue((root / "etc/systemd/resolved.conf.d/10-no-mdns.conf").is_file())
            avahi_now = (root / "etc/avahi/avahi-daemon.conf").read_text()
            self.assertIn("use-ipv6=no\n", avahi_now)
            self.assertIn("publish-aaaa-on-ipv4=no\n", avahi_now)

            # Status reports clean (exit 0)
            r_st = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "status",
            )
            self.assertEqual(r_st.returncode, 0, r_st.stdout + r_st.stderr)

            # Second install is idempotent (no '+' lines)
            r2 = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertFalse(any(line.startswith("+ ") for line in r2.stdout.splitlines()), r2.stdout)

            # Uninstall restores avahi-daemon.conf byte-for-byte and removes managed files
            r_un = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "uninstall",
            )
            self.assertEqual(r_un.returncode, 0, r_un.stdout + r_un.stderr)
            self.assertEqual((root / "etc/avahi/avahi-daemon.conf").read_text(), DEFAULT_AVAHI)
            self.assertFalse((home / ".config/snapcast/snapserver.conf").exists())
            self.assertFalse((root / "etc/sysctl.d/99-airplay-tcp.conf").exists())
            self.assertFalse((root / "var/lib/qs-desktop/multiroom/state.json").exists())
            self.assertFalse((home / ".local/state/qs-desktop/multiroom/state.json").exists())

    def test_adoption_toggle_off_and_manual_edit_preservation(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg)
            conflict = Path(td) / "no-conflict.local"

            # Pre-existing hand-crafted file (different content) -> adopted with .bak-* backup
            snap_dst = home / ".config/snapcast/snapserver.conf"
            snap_dst.parent.mkdir(parents=True)
            snap_dst.write_text("# hand-crafted old\n", encoding="utf-8")

            r = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            baks = list(snap_dst.parent.glob("snapserver.conf.bak-*"))
            self.assertEqual(len(baks), 1, "pre-existing modified file must be backed up")
            self.assertEqual(baks[0].read_text(), "# hand-crafted old\n")

            # Manual edit on shairport-sync.conf before toggling AirPlay off -> preserved as .uninstall-*
            ap_dst = home / ".config/shairport-sync/shairport-sync.conf"
            ap_dst.write_text(ap_dst.read_text() + "// manual tweak\n", encoding="utf-8")

            # Disable airplay, remoteIp, localSink -> obsolete files removed, Avahi restored, manual tweak saved
            cfg.write_text(json.dumps({"airplay": {"enabled": False}}), encoding="utf-8")
            r_off = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r_off.returncode, 0, r_off.stdout + r_off.stderr)
            self.assertFalse(ap_dst.exists(), "obsolete AirPlay file must be deleted, not resurrected")
            un_copies = list(ap_dst.parent.glob("shairport-sync.conf.uninstall-*"))
            self.assertEqual(len(un_copies), 1, "manual edit must be saved before deletion")
            self.assertIn("// manual tweak", un_copies[0].read_text())
            self.assertFalse((home / ".config/systemd/user/snapclient.service").exists())
            self.assertFalse((home / ".config/systemd/user/pipewire-pulse-multiroom.socket").exists())
            self.assertFalse((root / "etc/sysctl.d/99-airplay-tcp.conf").exists())
            self.assertEqual((root / "etc/avahi/avahi-daemon.conf").read_text(), DEFAULT_AVAHI)
            # Snapserver stays managed without resurrecting "# hand-crafted old"
            self.assertIn("source = pipe://", snap_dst.read_text())

    def test_conflict_file_blocks_install(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg)
            conflict = Path(td) / "multiroom-server.local"
            conflict.write_text("198.51.100.10\n", encoding="utf-8")

            r = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r.returncode, 1)
            self.assertIn("conflit", r.stderr.lower())
            self.assertFalse((home / ".config/snapcast/snapserver.conf").exists())

    def test_symlink_refused_before_writing(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg)
            conflict = Path(td) / "no-conflict.local"
            outside = Path(td) / "outside"
            outside.mkdir()
            (home / ".config").mkdir(parents=True)
            (home / ".config/snapcast").symlink_to(outside)

            r = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "--user-only", "install",
            )
            self.assertEqual(r.returncode, 1)
            self.assertIn("lien symbolique", r.stderr.lower())
            self.assertFalse((outside / "snapserver.conf").exists())

    def test_preflight_missing_packages_exits_3_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = Path(td) / "host.json"
            cfg.write_text(json.dumps({"airplay": {"enabled": False}}), encoding="utf-8")
            conflict = Path(td) / "no-conflict.local"
            empty_bin = Path(td) / "empty-bin"
            empty_bin.mkdir()

            missing = self.mod.check_prereqs(
                self.mod.load_config(cfg),
                root=root,
                scope="user",
                which=lambda cmd: None,
            )
            self.assertTrue(any("snapcast" in item for item in missing), missing)

            # Live-mode preflight via CLI (no --root, --user-only --no-start, empty PATH -> exit 3)
            r = self._run_cli(
                "--config", str(cfg), "--conflict-file", str(conflict),
                "--home", str(home), "--runtime-dir", str(runtime),
                "--user-only", "--no-start", "install",
                env={"PATH": str(empty_bin)},
            )
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertFalse((home / ".config/snapcast/snapserver.conf").exists())

    def test_selective_system_unit_enable_and_restore(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = self.mod.load_config(EXAMPLE)
            commands: list[list[str]] = []

            def fake_run(cmd, check=True):
                commands.append(list(cmd))
                # Pretend avahi-daemon was already enabled & active, while nqptp was disabled & inactive
                if cmd[:2] == ["systemctl", "is-enabled"]:
                    rc = 0 if cmd[-1] == "avahi-daemon.service" else 1
                    return subprocess.CompletedProcess(cmd, rc, "", "")
                if cmd[:2] == ["systemctl", "is-active"]:
                    rc = 0 if cmd[-1] == "avahi-daemon.service" else 3
                    return subprocess.CompletedProcess(cmd, rc, "", "")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=True, runner=fake_run)
            self.assertIn(["systemctl", "enable", "--now", "avahi-daemon.service"], commands)
            self.assertIn(["systemctl", "enable", "--now", "nqptp.service"], commands)
            self.assertIn(["sysctl", "-p", str(root / "etc/sysctl.d/99-airplay-tcp.conf")], commands)
            self.assertIn(["systemctl", "try-restart", "systemd-resolved.service"], commands)
            self.assertNotIn(["systemctl", "restart", "systemd-resolved.service"], commands)

            # Second run with no changes must not restart daemons
            commands.clear()
            self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=True, runner=fake_run)
            self.assertNotIn(["systemctl", "try-restart", "systemd-resolved.service"], commands)
            self.assertNotIn(["systemctl", "restart", "avahi-daemon.service"], commands)

            # Uninstall disables ONLY nqptp (which we enabled) and preserves avahi-daemon enabled
            commands.clear()
            self.mod.uninstall_system(root=root, dry_run=False, apply_runtime=True, runner=fake_run)
            self.assertIn(["systemctl", "disable", "--now", "nqptp.service"], commands)
            self.assertNotIn(["systemctl", "disable", "--now", "avahi-daemon.service"], commands)
            self.assertIn(["systemctl", "restart", "avahi-daemon.service"], commands)
            self.assertIn(["systemctl", "try-restart", "systemd-resolved.service"], commands)
            self.assertEqual((root / "etc/avahi/avahi-daemon.conf").read_text(), DEFAULT_AVAHI)

    def test_user_activation_two_step_order_idempotent_and_disable_obsolete(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = self.mod.load_config(EXAMPLE)
            commands: list[list[str]] = []
            active_units: set[str] = set()
            enabled_units: set[str] = set()

            def fake_run(cmd, check=True):
                commands.append(list(cmd))
                if cmd[:3] == ["systemctl", "--user", "show-environment"]:
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
                    return subprocess.CompletedProcess(cmd, 0 if cmd[-1] in enabled_units else 1, "", "")
                if cmd[:3] == ["systemctl", "--user", "is-active"]:
                    return subprocess.CompletedProcess(cmd, 0 if cmd[-1] in active_units else 3, "", "")
                if cmd[:3] == ["systemctl", "--user", "enable"]:
                    enabled_units.add(cmd[-1])
                elif cmd[:3] == ["systemctl", "--user", "start"] or cmd[:3] == ["systemctl", "--user", "restart"]:
                    for u in cmd[3:]:
                        active_units.add(u)
                elif cmd[:3] == ["systemctl", "--user", "disable"]:
                    enabled_units.discard(cmd[-1])
                elif cmd[:3] == ["systemctl", "--user", "stop"]:
                    active_units.discard(cmd[-1])
                return subprocess.CompletedProcess(cmd, 0, "", "")

            # Step 2 (--no-start): writes files without invoking systemctl --user
            self.mod.apply_user(
                cfg, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, no_start=True, apply_runtime=True, runner=fake_run,
            )
            self.assertEqual(commands, [])
            self.assertTrue((home / ".config/snapcast/snapserver.conf").is_file())

            # Step 6 (--activate-only): replays pending changes -> restarts PipeWire and enables/restarts units
            self.mod.apply_user(
                cfg, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, activate_only=True, apply_runtime=True, runner=fake_run,
            )
            pw_restart = ["systemctl", "--user", "restart", "pipewire.service", "pipewire-pulse.service", "wireplumber.service"]
            self.assertIn(["systemctl", "--user", "daemon-reload"], commands)
            self.assertIn(pw_restart, commands)
            self.assertLess(commands.index(["systemctl", "--user", "daemon-reload"]), commands.index(pw_restart))
            self.assertIn(["systemctl", "--user", "enable", "snapserver.service"], commands)
            self.assertIn(["systemctl", "--user", "enable", "shairport-sync.service"], commands)
            self.assertIn(["systemctl", "--user", "restart", "snapserver.service"], commands)

            # Second full apply_user with no file changes performs ZERO restarts
            commands.clear()
            self.mod.apply_user(
                cfg, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, apply_runtime=True, runner=fake_run,
            )
            self.assertFalse(any("restart" in c for c in commands), commands)

            # Two-step config edit (--no-start -> --activate-only) restarts affected unit
            commands.clear()
            edited = self.mod.HostConfig(
                local_sink=cfg.local_sink,
                host_id=cfg.host_id,
                remote_ip=cfg.remote_ip,
                wait_service=cfg.wait_service,
                airplay=self.mod.AirplayConfig(enabled=True, interface="eth0", name="Salon"),
            )
            self.mod.apply_user(
                edited, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, no_start=True, apply_runtime=True, runner=fake_run,
            )
            self.assertEqual(commands, [])
            self.mod.apply_user(
                edited, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, activate_only=True, apply_runtime=True, runner=fake_run,
            )
            self.assertIn(["systemctl", "--user", "restart", "shairport-sync.service"], commands)
            self.assertNotIn(pw_restart, commands)

            # Two-step toggle-off (--no-start -> --activate-only) disables obsolete units BEFORE restarting PipeWire
            commands.clear()
            minimal = self.mod.HostConfig()
            self.mod.apply_user(
                minimal, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, no_start=True, apply_runtime=True, runner=fake_run,
            )
            self.mod.apply_user(
                minimal, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, activate_only=True, apply_runtime=True, runner=fake_run,
            )
            dis_ap = ["systemctl", "--user", "disable", "shairport-sync.service"]
            stop_ap = ["systemctl", "--user", "stop", "shairport-sync.service"]
            dis_sock = ["systemctl", "--user", "disable", "pipewire-pulse-multiroom.socket"]
            stop_sock = ["systemctl", "--user", "stop", "pipewire-pulse-multiroom.socket"]
            self.assertIn(dis_ap, commands)
            self.assertIn(stop_ap, commands)
            self.assertIn(dis_sock, commands)
            self.assertIn(stop_sock, commands)
            self.assertIn(["systemctl", "--user", "stop", "pipewire-pulse-multiroom.service"], commands)
            self.assertIn(pw_restart, commands)
            self.assertLess(commands.index(["systemctl", "--user", "daemon-reload"]), commands.index(dis_ap))
            self.assertLess(commands.index(stop_ap), commands.index(pw_restart))
            self.assertLess(commands.index(stop_sock), commands.index(pw_restart))

    def test_dry_run_without_avahi_conf_and_all_or_nothing_prereqs(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td, avahi_text=None)
            cfg_path = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg_path)
            conflict = Path(td) / "no-conflict.local"

            # --dry-run succeeds even when /etc/avahi/avahi-daemon.conf does not exist yet
            r = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "--dry-run", "install",
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("avahi-daemon.conf", r.stdout)

            # All-or-nothing preflight: system scope still flags missing snapserver, user scope flags missing avahi conf
            cfg = self.mod.load_config(cfg_path)
            sys_missing = self.mod.check_prereqs(
                cfg, root=root, scope="system",
                which=lambda c: None if c == "snapserver" else f"/usr/bin/{c}",
            )
            self.assertTrue(any("snapserver" in m for m in sys_missing), sys_missing)
            user_missing = self.mod.check_prereqs(
                cfg, root=root, scope="user", which=lambda c: f"/usr/bin/{c}",
            )
            self.assertTrue(any("avahi-daemon.conf" in m for m in user_missing), user_missing)

    def test_avahi_admin_edit_preserved_after_rerun_and_tcp_retries_restored(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            proc_tcp = root / "proc/sys/net/ipv4/tcp_retries2"
            proc_tcp.parent.mkdir(parents=True)
            proc_tcp.write_text("15\n", encoding="utf-8")
            cfg = self.mod.load_config(EXAMPLE)
            commands: list[list[str]] = []

            def fake_run(cmd, check=True):
                commands.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, "", "")

            self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=True, runner=fake_run)
            avahi = root / "etc/avahi/avahi-daemon.conf"
            # Admin adds custom key after install, then re-runs install (idempotent on patched keys)
            avahi.write_text(avahi.read_text() + "host-name=custom-box\n", encoding="utf-8")
            self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=True, runner=fake_run)

            # Uninstall must save admin's edit as .uninstall-* AND restore tcp_retries2=15 live
            commands.clear()
            self.mod.uninstall_system(root=root, dry_run=False, apply_runtime=True, runner=fake_run)
            self.assertEqual(avahi.read_text(), DEFAULT_AVAHI)
            saved = list(avahi.parent.glob("avahi-daemon.conf.uninstall-*"))
            self.assertEqual(len(saved), 1)
            self.assertIn("host-name=custom-box", saved[0].read_text())
            self.assertIn(["sysctl", "-w", "net.ipv4.tcp_retries2=15"], commands)
            self.assertIn(["sysctl", "--system"], commands)
            self.assertLess(commands.index(["sysctl", "-w", "net.ipv4.tcp_retries2=15"]), commands.index(["sysctl", "--system"]))

    def test_xdg_state_home_prefix_collision_and_system_cleanup_with_conflict_file(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "root"
            home = base / "home"
            home2_state = base / "home2/state"
            runtime = base / "run"
            root.mkdir()
            home.mkdir()
            home2_state.mkdir(parents=True)
            runtime.mkdir(mode=0o700)
            avahi = root / "etc/avahi/avahi-daemon.conf"
            avahi.parent.mkdir(parents=True)
            avahi.write_text(DEFAULT_AVAHI, encoding="utf-8")

            # Prefix collision /tmp/.../home vs /tmp/.../home2/state must not fail boundary check
            old_xdg = os.environ.get("XDG_STATE_HOME")
            try:
                os.environ["XDG_STATE_HOME"] = str(home2_state)
                state_dir, boundary = self.mod._user_state_paths(home, explicit_home=False)
                self.assertEqual(boundary, home2_state)
                self.mod._assert_no_symlink(state_dir / "state.json", boundary)
            finally:
                if old_xdg is None:
                    os.environ.pop("XDG_STATE_HOME", None)
                else:
                    os.environ["XDG_STATE_HOME"] = old_xdg

            # Repurposing host -> client: host config deleted, conflict file exists, --system-only install cleans state
            cfg_path = base / "host.json"
            shutil.copy2(EXAMPLE, cfg_path)
            conflict = base / "multiroom-server.local"
            r = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "--system-only", "install",
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            cfg_path.unlink()
            conflict.write_text("198.51.100.10\n", encoding="utf-8")
            r_clean = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "--system-only", "install",
            )
            self.assertEqual(r_clean.returncode, 0, r_clean.stdout + r_clean.stderr)
            self.assertEqual(avahi.read_text(), DEFAULT_AVAHI)
            self.assertFalse((root / "var/lib/qs-desktop/multiroom/state.json").exists())

    def test_uninstall_user_checks_symlinks_before_stopping_units_and_status_checks_extra(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg_path = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg_path)
            conflict = Path(td) / "no-conflict.local"
            r_ok = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)

            # Disabling AirPlay in config without re-running install -> status reports EXTRA
            cfg_path.write_text(json.dumps({"airplay": {"enabled": False}}), encoding="utf-8")
            r_extra = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "status",
            )
            self.assertEqual(r_extra.returncode, 1)
            self.assertIn("EXTRA", r_extra.stdout)

            # Replace managed file with symlink -> uninstall_user refuses BEFORE calling systemctl
            snap = home / ".config/snapcast/snapserver.conf"
            snap.unlink()
            snap.symlink_to(Path(td) / "other")
            commands: list[list[str]] = []
            with self.assertRaises(self.mod.SetupError):
                self.mod.uninstall_user(
                    home=home, explicit_home=True, dry_run=False, apply_runtime=True,
                    runner=lambda cmd, check=True: commands.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
                )
            self.assertEqual(commands, [], "no systemctl command may run before symlink precheck")

    def test_avahi_symlink_refused_and_status_detects_drift(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td, avahi_text=None)
            cfg_path = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg_path)
            conflict = Path(td) / "no-conflict.local"
            outside = Path(td) / "outside-avahi.conf"
            outside.write_text(DEFAULT_AVAHI, encoding="utf-8")
            avahi = root / "etc/avahi/avahi-daemon.conf"
            avahi.parent.mkdir(parents=True, exist_ok=True)
            avahi.symlink_to(outside)

            r = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "--system-only", "install",
            )
            self.assertEqual(r.returncode, 1)
            self.assertIn("lien symbolique", r.stderr.lower())
            self.assertEqual(outside.read_text(), DEFAULT_AVAHI)

            # Replace symlink with real file, install, mutate one file, verify status returns 1 (DIFF)
            avahi.unlink()
            avahi.write_text(DEFAULT_AVAHI, encoding="utf-8")
            r_ok = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
            (home / ".config/snapcast/snapserver.conf").write_text("# drifted\n", encoding="utf-8")
            r_diff = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "status",
            )
            self.assertEqual(r_diff.returncode, 1)
            self.assertIn("DIFF", r_diff.stdout)

    def test_user_activation_partial_failure_tracks_units_and_recovers(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = self.mod.load_config(EXAMPLE)
            state_path = home / ".local/state/qs-desktop/multiroom/state.json"

            # Inactive user session fails BEFORE adding untouched units to state["units"]
            def inactive_run(cmd, check=True):
                if cmd[:3] == ["systemctl", "--user", "show-environment"]:
                    return subprocess.CompletedProcess(cmd, 1, "", "no bus")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with self.assertRaises(self.mod.SetupError):
                self.mod.apply_user(
                    cfg, home=home, runtime_dir=runtime, explicit_home=True,
                    dry_run=False, apply_runtime=True, runner=inactive_run,
                )
            st_inactive = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(st_inactive["units"], [])
            self.assertTrue(st_inactive["pending_changed"])

            # Mid-activation failure on shairport-sync restart (via --activate-only)
            fail_once = {"shairport": True}
            commands: list[list[str]] = []

            def flaky_run(cmd, check=True):
                commands.append(list(cmd))
                if cmd[:3] == ["systemctl", "--user", "show-environment"]:
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                if cmd[:3] in (["systemctl", "--user", "is-enabled"], ["systemctl", "--user", "is-active"]):
                    return subprocess.CompletedProcess(cmd, 1, "", "")
                if cmd == ["systemctl", "--user", "restart", "shairport-sync.service"] and fail_once["shairport"]:
                    fail_once["shairport"] = False
                    raise self.mod.SetupError("shairport failed")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with self.assertRaises(self.mod.SetupError):
                self.mod.apply_user(
                    cfg, home=home, runtime_dir=runtime, explicit_home=True,
                    dry_run=False, activate_only=True, apply_runtime=True, runner=flaky_run,
                )
            st_mid = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(
                set(st_mid["units"]),
                {"snapserver.service", "snapclient.service", "shairport-sync.service", "pipewire-pulse-multiroom.socket"},
            )
            self.assertTrue(st_mid["pending_changed"])
            self.assertEqual(
                self.mod.check_status(cfg, home=home, root=root, runtime_dir=runtime, explicit_home=True, scope="user"),
                1,
            )

            # Retry succeeds, replays restarts, and clears pending_changed
            commands.clear()
            self.mod.apply_user(
                cfg, home=home, runtime_dir=runtime, explicit_home=True,
                dry_run=False, activate_only=True, apply_runtime=True, runner=flaky_run,
            )
            self.assertIn(["systemctl", "--user", "restart", "shairport-sync.service"], commands)
            st_ok = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(st_ok["pending_changed"], [])
            self.assertEqual(
                self.mod.check_status(cfg, home=home, root=root, runtime_dir=runtime, explicit_home=True, scope="user"),
                0,
            )

            # Fresh single-step partial failure followed by uninstall rollback disables & stops already-enabled units
            shutil.rmtree(home)
            home.mkdir()
            fail_once["shairport"] = True
            with self.assertRaises(self.mod.SetupError):
                self.mod.apply_user(
                    cfg, home=home, runtime_dir=runtime, explicit_home=True,
                    dry_run=False, apply_runtime=True, runner=flaky_run,
                )
            commands.clear()
            self.mod.uninstall_user(
                home=home, explicit_home=True, dry_run=False, apply_runtime=True, runner=flaky_run,
            )
            for unit in ("snapserver.service", "snapclient.service", "shairport-sync.service", "pipewire-pulse-multiroom.socket"):
                self.assertIn(["systemctl", "--user", "disable", unit], commands)
                self.assertIn(["systemctl", "--user", "stop", unit], commands)

    def test_system_activation_partial_failure_persists_pending_runtime_and_recovers(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = self.mod.load_config(EXAMPLE)
            state_path = root / "var/lib/qs-desktop/multiroom/state.json"
            fail_avahi = {"flag": True}
            commands: list[list[str]] = []

            def flaky_sys(cmd, check=True):
                commands.append(list(cmd))
                if cmd == ["systemctl", "restart", "avahi-daemon.service"] and fail_avahi["flag"]:
                    fail_avahi["flag"] = False
                    raise self.mod.SetupError("avahi restart failed")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with self.assertRaises(self.mod.SetupError):
                self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=True, runner=flaky_sys)
            st_mid = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertTrue(st_mid["pending_runtime"])
            self.assertEqual(
                self.mod.check_status(cfg, home=home, root=root, runtime_dir=runtime, explicit_home=True, scope="system"),
                1,
            )

            commands.clear()
            self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=True, runner=flaky_sys)
            self.assertIn(["systemctl", "restart", "avahi-daemon.service"], commands)
            self.assertIn(["systemctl", "restart", "nqptp.service"], commands)
            st_ok = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(st_ok["pending_runtime"], [])
            self.assertEqual(
                self.mod.check_status(cfg, home=home, root=root, runtime_dir=runtime, explicit_home=True, scope="system"),
                0,
            )

    def test_missing_config_cleanup_user_and_all_scopes_with_conflict_and_dangling_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg_path = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg_path)
            conflict = Path(td) / "multiroom-server.local"

            # Install full config, delete config, create conflict file -> --user-only install cleans user state
            r = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            cfg_path.unlink()
            conflict.write_text("198.51.100.10\n", encoding="utf-8")

            r_u = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "--user-only", "install",
            )
            self.assertEqual(r_u.returncode, 0, r_u.stdout + r_u.stderr)
            self.assertFalse((home / ".config/snapcast/snapserver.conf").exists())
            self.assertFalse((home / ".local/state/qs-desktop/multiroom/state.json").exists())
            # System state still present until system/all cleanup runs
            self.assertTrue((root / "var/lib/qs-desktop/multiroom/state.json").exists())

            # Re-install full config (remove conflict first), delete config, restore conflict -> full scope cleans both
            conflict.unlink()
            shutil.copy2(EXAMPLE, cfg_path)
            r2 = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            cfg_path.unlink()
            conflict.write_text("198.51.100.10\n", encoding="utf-8")

            # Dangling symlink at cfg_path must NOT silently uninstall; must error instead
            cfg_path.symlink_to(Path(td) / "missing-target.json")
            r_broken = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r_broken.returncode, 1)
            self.assertTrue((home / ".local/state/qs-desktop/multiroom/state.json").exists())
            cfg_path.unlink()

            r_all = self._run_cli(
                "--config", str(cfg_path), "--conflict-file", str(conflict),
                "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                "install",
            )
            self.assertEqual(r_all.returncode, 0, r_all.stdout + r_all.stderr)
            self.assertFalse((home / ".local/state/qs-desktop/multiroom/state.json").exists())
            self.assertFalse((root / "var/lib/qs-desktop/multiroom/state.json").exists())
            self.assertEqual((root / "etc/avahi/avahi-daemon.conf").read_text(), DEFAULT_AVAHI)

    def test_avahi_socket_uninstall_and_nonfatal_daemon_reload(self):
        # Case A: neither avahi-daemon.socket nor avahi-daemon.service enabled/active; daemon-reload fails on uninstall
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            proc_tcp = root / "proc/sys/net/ipv4/tcp_retries2"
            proc_tcp.parent.mkdir(parents=True)
            proc_tcp.write_text("15\n", encoding="utf-8")
            cfg = self.mod.load_config(EXAMPLE)
            commands: list[list[str]] = []

            def run_all_off(cmd, check=True):
                commands.append(list(cmd))
                if cmd[:2] in (["systemctl", "is-enabled"], ["systemctl", "is-active"]):
                    return subprocess.CompletedProcess(cmd, 1, "", "")
                if cmd == ["systemctl", "daemon-reload"] and check:
                    raise self.mod.SetupError("daemon-reload should be check=False in uninstall")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            # Install with working daemon-reload
            self.mod.apply_system(
                cfg, root=root, dry_run=False, apply_runtime=True,
                runner=lambda cmd, check=True: subprocess.CompletedProcess(
                    cmd, 1 if cmd[:2] in (["systemctl", "is-enabled"], ["systemctl", "is-active"]) else 0, "", ""
                ),
            )
            commands.clear()
            self.mod.uninstall_system(root=root, dry_run=False, apply_runtime=True, runner=run_all_off)
            dis_sock = ["systemctl", "disable", "--now", "avahi-daemon.socket"]
            dis_svc = ["systemctl", "disable", "--now", "avahi-daemon.service"]
            self.assertIn(dis_sock, commands)
            self.assertIn(dis_svc, commands)
            self.assertLess(commands.index(dis_sock), commands.index(dis_svc))
            self.assertIn(["sysctl", "-w", "net.ipv4.tcp_retries2=15"], commands)
            self.assertFalse((root / "var/lib/qs-desktop/multiroom/state.json").exists())

        # Case B: avahi-daemon.socket originally enabled & active, avahi-daemon.service disabled & inactive
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg = self.mod.load_config(EXAMPLE)
            commands = []

            def run_socket_preexisting(cmd, check=True):
                commands.append(list(cmd))
                if cmd[:2] in (["systemctl", "is-enabled"], ["systemctl", "is-active"]):
                    rc = 0 if cmd[-1] == "avahi-daemon.socket" else 1
                    return subprocess.CompletedProcess(cmd, rc, "", "")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=True, runner=run_socket_preexisting)
            commands.clear()
            self.mod.uninstall_system(root=root, dry_run=False, apply_runtime=True, runner=run_socket_preexisting)
            self.assertNotIn(["systemctl", "disable", "--now", "avahi-daemon.socket"], commands)
            self.assertNotIn(["systemctl", "stop", "avahi-daemon.socket"], commands)
            self.assertIn(["systemctl", "disable", "--now", "avahi-daemon.service"], commands)
            self.assertIn(["systemctl", "enable", "avahi-daemon.socket"], commands)
            self.assertLess(
                commands.index(["systemctl", "disable", "--now", "avahi-daemon.service"]),
                commands.index(["systemctl", "enable", "avahi-daemon.socket"]),
            )

    def test_cli_incompatible_flags_and_edge_hardening(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, runtime = self._make_sandbox(td)
            cfg_path = Path(td) / "host.json"
            shutil.copy2(EXAMPLE, cfg_path)
            conflict = Path(td) / "no-conflict.local"

            bad_invocations = [
                ("--no-start", "uninstall"),
                ("--no-start", "status"),
                ("--no-start", "install"),
                ("--system-only", "--no-start", "install"),
                ("--activate-only", "uninstall"),
                ("--activate-only", "status"),
                ("--activate-only", "install"),
                ("--system-only", "--activate-only", "install"),
            ]
            for extra in bad_invocations:
                with self.subTest(flags=extra):
                    r = self._run_cli(
                        "--config", str(cfg_path), "--conflict-file", str(conflict),
                        "--root", str(root), "--home", str(home), "--runtime-dir", str(runtime),
                        *extra,
                    )
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

            # _assert_no_symlink rejects '..' traversal segments
            with self.assertRaises(self.mod.SetupError):
                self.mod._assert_no_symlink(home / "../escape", home)

            # Relative XDG_STATE_HOME is ignored per XDG spec
            old_xdg = os.environ.get("XDG_STATE_HOME")
            try:
                os.environ["XDG_STATE_HOME"] = "relative/state"
                st_dir, boundary = self.mod._user_state_paths(home, explicit_home=False)
                self.assertEqual(st_dir, home / ".local/state/qs-desktop/multiroom")
                self.assertEqual(boundary, home)
            finally:
                if old_xdg is None:
                    os.environ.pop("XDG_STATE_HOME", None)
                else:
                    os.environ["XDG_STATE_HOME"] = old_xdg

            # Non-UTF-8 avahi-daemon.conf raises SetupError (not raw UnicodeDecodeError)
            (root / "etc/avahi/avahi-daemon.conf").write_bytes(b"\xff\xfe[server]\n")
            cfg = self.mod.load_config(cfg_path)
            with self.assertRaises(self.mod.SetupError):
                self.mod.apply_system(cfg, root=root, dry_run=False, apply_runtime=False)


if __name__ == "__main__":
    unittest.main()
