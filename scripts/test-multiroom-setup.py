#!/usr/bin/env python3
"""Tests unitaires et d'intégration isolés de scripts/multiroom-setup.py.

Usage : python3 scripts/test-multiroom-setup.py [-v]
"""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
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
            ("hostId-space", {"localSink": "alsa_output.dac", "hostId": "bad id"}),
            ("interface-too-long", {"airplay": {"enabled": True, "interface": "a" * 16}}),
            ("interface-slash", {"airplay": {"enabled": True, "interface": "eth0/1"}}),
            ("name-quote", {"airplay": {"enabled": True, "interface": "eth0", "name": 'Bad"Name'}}),
            ("name-newline", {"airplay": {"enabled": True, "interface": "eth0", "name": "Bad\nName"}}),
            ("waitService-bad", {"remoteIp": "198.51.100.10", "waitService": "bad;rm -rf /"}),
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


if __name__ == "__main__":
    unittest.main()
