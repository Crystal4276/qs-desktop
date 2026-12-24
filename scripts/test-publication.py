#!/usr/bin/env python3
"""Tests de régression du contrôle de publication scripts/check-publication.py et .gitignore (REV-05).

Vérifie la détection des fichiers privés locaux (dont hosts/multiroom-server.local et hosts/*.local*), la cohérence
avec les exclusions Git privées, le rejet d'un ajout forcé dans un dépôt Git temporaire (données fictives) et la
préservation des configurations publiques attendues.
Usage : python3 scripts/test-publication.py [-v]
"""
import importlib.util
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent


def load_check_publication():
    spec = importlib.util.spec_from_file_location("qs_check_pub", REPO / "scripts/check-publication.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def clean_git_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_SYSTEM="/dev/null",
        GIT_CONFIG_NOSYSTEM="1",
    )
    return env


class PublicationCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_check_publication()

    def test_private_paths_blocked(self):
        private_samples = (
            "hosts/multiroom-server.local",
            "hosts/multiroom-host.local.json",
            "hosts/multiroom-host.local",
            "hosts/multiroom-host",
            "hosts/multiroom-host.json",
            "hosts/zerotier-network.local",
            "hosts/custom-box.local",
            "hosts/custom-box.local.json",
            "hosts/sub/secret.local",
            "hosts/secret.local/config.json",
            "hosts/sub/box.local.d/token",
            "hosts/box.LOCAL",
            "/hosts/custom.local",
            "hosts\\custom.local",
            "hosts/multiroom-server",
            "hosts/zerotier-network",
            "./hosts/multiroom-server.local",
            "dotfiles/samba/hosts/workstation.local.conf",
            "dotfiles/samba/hosts/box.conf",
            "./dotfiles/samba/hosts/box.local.conf",
            "/dotfiles/samba/hosts/box.conf",
            ".env",
            ".env.local",
            ".env.local/secret",
            ".ssh/id_ed25519",
            ".aws/credentials",
            ".shots/preview.png",
            "certs/client.pem",
            "certs/KEY.PEM",
            "certs/client.key",
            "vpn/office.ovpn",
            "vault.kdbx",
            "debug.log",
            "authtoken.secret",
            "identity.secret",
        )
        for sample in private_samples:
            with self.subTest(path=sample):
                self.assertTrue(self.mod.private_path(sample), f"{sample} doit être reconnu comme fichier privé")

    def test_public_paths_allowed(self):
        public_samples = (
            "hosts/default.json",
            "hosts/multiroom-host.example.json",
            "hosts/terrier.json",
            "hosts/corelabs-laptop.json",
            "hosts/laptop-bios.md",
            "install.sh",
            "config/Theme.qml",
            "dotfiles/sway/config",
            "dotfiles/hypr/hyprland.conf",
            "scripts/check-publication.py",
            "README.md",
            "PROGRESS.md",
        )
        for sample in public_samples:
            with self.subTest(path=sample):
                self.assertFalse(self.mod.private_path(sample), f"{sample} doit rester publiable")

        # Aucun fichier actuellement suivi du dépôt ne doit être rejeté à tort.
        tracked = subprocess.check_output(["git", "-C", str(REPO), "ls-files"], text=True, env=clean_git_env()).splitlines()
        false_positives = [p for p in tracked if self.mod.private_path(p)]
        self.assertEqual(false_positives, [], f"fichiers publics bloqués à tort : {false_positives}")

    def test_gitignore_private_provisioning_coherence(self):
        gitignore_lines = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
        in_private = False
        patterns = []
        for raw in gitignore_lines:
            line = raw.strip()
            if line == "# Provisioning privé":
                in_private = True
                continue
            if not in_private:
                continue
            if not line or line.startswith("#"):
                continue
            patterns.append(line)
        self.assertTrue(patterns, "section '# Provisioning privé' absente de .gitignore")

        # Chaque règle privée de .gitignore doit à la fois être ignorée par git et bloquée par private_path().
        def sample_for(pattern):
            if pattern.endswith("/"):
                return pattern + "sample.txt"
            return pattern.replace("*", "synthetic")

        env = clean_git_env()
        for pat in patterns:
            sample = sample_for(pat)
            with self.subTest(pattern=pat, sample=sample):
                ignored = subprocess.run(
                    ["git", "-C", str(REPO), "check-ignore", "-q", "--no-index", sample],
                    env=env,
                    capture_output=True,
                )
                self.assertEqual(ignored.returncode, 0, f"{sample} (motif {pat}) non ignoré par .gitignore")
                self.assertTrue(self.mod.private_path(sample), f"{sample} (motif {pat}) non protégé par private_path()")

        # Vérifie aussi des fichiers/répertoires locaux arbitraires dans hosts/ et .env*.
        for extra in (
            "hosts/future-secret.local",
            "hosts/future-secret.local.json",
            "hosts/secret.local/config.json",
            "hosts/sub/box.local.d/token",
            ".env.local/secret",
        ):
            with self.subTest(extra=extra):
                ignored = subprocess.run(
                    ["git", "-C", str(REPO), "check-ignore", "-q", "--no-index", extra],
                    env=env,
                    capture_output=True,
                )
                self.assertEqual(ignored.returncode, 0, f"{extra} doit être ignoré par .gitignore")
                self.assertTrue(self.mod.private_path(extra), f"{extra} doit être bloqué par private_path()")

    def test_forced_add_private_file_rejected_and_public_accepted(self):
        env = clean_git_env()
        with tempfile.TemporaryDirectory(prefix="qs-pub-test-") as td:
            repo = pathlib.Path(td) / "repo"
            repo.mkdir()
            shutil.copy2(REPO / ".gitignore", repo / ".gitignore")
            (repo / "hosts").mkdir()
            (repo / "hosts/default.json").write_text('{"profile": "travail"}\n', encoding="utf-8")

            def git(*args):
                return subprocess.run(
                    ["git", "-C", str(repo), *args],
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                )

            git("init", "-q")
            git("config", "user.name", "test-login")
            git("config", "user.email", "42+test-login@users.noreply.github.com")
            git("add", ".gitignore", "hosts/default.json")
            git("commit", "-qm", "init public config")
            base_sha = git("rev-parse", "HEAD").stdout.strip()

            # Commit public : accepté.
            (repo / "hosts/sample-host.json").write_text('{"profile": "jeux"}\n', encoding="utf-8")
            git("add", "hosts/sample-host.json")
            git("commit", "-qm", "add public host config")
            pub_sha = git("rev-parse", "HEAD").stdout.strip()
            r_pub = subprocess.run(
                ["python3", str(REPO / "scripts/check-publication.py"), pub_sha, base_sha],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_pub.returncode, 0, r_pub.stdout + r_pub.stderr)

            # Ajout forcé de hosts/multiroom-server.local et d'un hosts/custom.local non codé en dur : rejetés sans fuite.
            for rel, secret_value in (
                ("hosts/multiroom-server.local", "198.51.100.42"),
                ("hosts/multiroom-host.local.json", '{"remoteIp": "198.51.100.43"}'),
                ("hosts/custom-box.local", "198.51.100.99"),
                ("hosts/secret.local/config.json", "198.51.100.77"),
            ):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(secret_value + "\n", encoding="utf-8")
                git("add", "-f", rel)
                git("commit", "-qm", f"accidental forced add {rel}")
                bad_sha = git("rev-parse", "HEAD").stdout.strip()
                r_bad = subprocess.run(
                    ["python3", str(REPO / "scripts/check-publication.py"), bad_sha, pub_sha],
                    cwd=repo,
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(r_bad.returncode, 1, f"un ajout forcé de {rel} doit être rejeté")
                self.assertIn(rel, r_bad.stdout)
                self.assertIn("fichier privé", r_bad.stdout)
                self.assertNotIn(secret_value, r_bad.stdout + r_bad.stderr)
                pub_sha = bad_sha


if __name__ == "__main__":
    unittest.main()
