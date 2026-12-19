#!/usr/bin/env python3
"""Tests de régression pour sync_repo() dans install.sh (REV-13).

Vérifie avec Git et SSH simulés (sans réseau ni action sur le vrai compte) :
- clonage HTTPS prioritaire,
- repli SSH avec configuration SSH normale du compte et `-o BatchMode=yes` (jamais `-F "$dir/config"`),
- chemins contenant des espaces,
- mises à jour `--ff-only` ignorant un éventuel fichier `config` dans le dépôt cloné,
- refus de modifier un dépôt ayant des changements locaux,
- préservation d'un dossier non-Git et mode `--dry-run`.
Usage : python3 scripts/test-sync-repo.py [-v]
"""
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent


class SyncRepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="qs-sync-repo-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.repo = self.tmp / "repo"
        shutil.copytree(
            REPO,
            self.repo,
            symlinks=True,
            ignore=shutil.ignore_patterns(".git", ".shots", "__pycache__", "REVUE-QS-DESKTOP.md"),
        )
        self.home = self.tmp / "home"
        self.bin_dir = self.tmp / "bin"
        self.home.mkdir()
        self.bin_dir.mkdir()
        # gh absent/non connecté pour exercer la branche HTTPS -> SSH.
        (self.bin_dir / "gh").write_text("#!/bin/sh\nexit 1\n")
        (self.bin_dir / "gh").chmod(0o755)
        self.real_git = shutil.which("git")
        self.env = {
            "PATH": f"{self.bin_dir}:/usr/bin:/bin",
            "HOME": str(self.home),
            "LANG": "C.UTF-8",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self._prefix = (self.repo / "install.sh").read_text().split('\nif [[ -n "$uninstall" ]]; then\n', 1)[0]

    def run_sync(self, src, dest, *extra_flags, dry=False, extra_env=None):
        extra_decl = " ".join(shlex.quote(str(a)) for a in extra_flags)
        script = (
            self._prefix
            + '\nsync_repo "$TEST_SYNC_SRC" "$TEST_SYNC_DEST" "dépôt test"'
            + (f" {extra_decl}" if extra_decl else "")
            + "\n"
        )
        run_argv = ["bash", "-c", script, str(self.repo / "install.sh"), "--no-system", "--no-packages"]
        if dry:
            run_argv.append("--dry-run")
        env = dict(self.env, TEST_SYNC_SRC=str(src), TEST_SYNC_DEST=str(dest), **(extra_env or {}))
        return subprocess.run(run_argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)

    def make_bare_origin(self, path):
        src = self.tmp / "origin-work"
        if src.exists():
            shutil.rmtree(src)
        src.mkdir(parents=True)
        (src / "fond.txt").write_text("v1\n")
        # Fichier leurre `config` dans le dépôt cloné : ne doit JAMAIS être lu par ssh -F !
        (src / "config").write_text("ProxyCommand false-malicious-repo-config\n")
        for cmd in (
            ["init", "-q", "-b", "master"],
            ["add", "."],
            ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "v1"],
        ):
            subprocess.run([self.real_git, "-C", str(src), *cmd], check=True, capture_output=True, env=self.env)
        subprocess.run([self.real_git, "clone", "--bare", "-q", str(src), str(path)], check=True, capture_output=True, env=self.env)
        return src

    def install_fake_ssh_transport(self, bare_origin, ssh_log):
        """Faux binaire `ssh` : enregistre exactement argv reçu de vrai `git`, et exécute git-upload-pack localement."""
        ssh_stub = self.bin_dir / "ssh"
        ssh_stub.write_text(
            f"""#!/usr/bin/python3
import json, os, shlex, subprocess, sys
argv = sys.argv[1:]
with open({str(ssh_log)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\\n")
# Cherche la commande distante envoyée par git (ex: git-upload-pack 'owner/repo.git').
cmd = argv[-1]
parts = shlex.split(cmd)
assert parts[0] in ("git-upload-pack", "git-receive-pack"), f"unexpected ssh cmd: {{argv}}"
sys.exit(subprocess.call([parts[0], {str(bare_origin)!r}]))
"""
        )
        ssh_stub.chmod(0o755)

    def test_01_https_preferred_and_ssh_fallback_with_spaces(self):
        git_log = self.tmp / "git-calls.log"
        # Faux git : réussit en HTTPS si FAKE_HTTPS_OK=1, sinon échoue HTTPS et enregistre l'appel SSH.
        (self.bin_dir / "git").write_text(
            f"""#!/usr/bin/python3
import json, os, pathlib, sys
argv = sys.argv[1:]
with open({str(git_log)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{
        "argv": argv,
        "prompt": os.environ.get("GIT_TERMINAL_PROMPT"),
        "ssh_cmd": os.environ.get("GIT_SSH_COMMAND"),
    }}) + "\\n")
if "clone" in argv:
    url = argv[-2]
    dest = pathlib.Path(argv[-1])
    if url.startswith("https://") and os.environ.get("FAKE_HTTPS_OK") != "1":
        sys.exit(128)
    (dest / ".git").mkdir(parents=True, exist_ok=True)
sys.exit(0)
"""
        )
        (self.bin_dir / "git").chmod(0o755)

        # 1a. HTTPS prioritaire avec chemin contenant des espaces.
        dest_https = self.home / "My Pictures" / "My Wallpapers"
        r1 = self.run_sync("owner/wallpapers", dest_https, "--depth", "1", extra_env={"FAKE_HTTPS_OK": "1"})
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        calls1 = [json.loads(l) for l in git_log.read_text().splitlines()]
        self.assertEqual(len(calls1), 1)
        self.assertEqual(calls1[0]["argv"][-2:], ["https://github.com/owner/wallpapers.git", str(dest_https)])
        self.assertEqual(calls1[0]["prompt"], "0")

        # 1b. Échec HTTPS -> repli SSH avec BatchMode=yes, sans `-F "$dir/config"`, chemin avec espaces préservé.
        git_log.unlink()
        dest_ssh = self.home / "Work Space" / "Digital Micrograph"
        r2 = self.run_sync("owner/private-repo", dest_ssh, extra_env={"FAKE_HTTPS_OK": "0"})
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        calls2 = [json.loads(l) for l in git_log.read_text().splitlines()]
        self.assertEqual(len(calls2), 2)
        self.assertEqual(calls2[0]["argv"][-2:], ["https://github.com/owner/private-repo.git", str(dest_ssh)])
        self.assertEqual(calls2[1]["argv"][-2:], ["git@github.com:owner/private-repo.git", str(dest_ssh)])
        self.assertEqual(calls2[1]["prompt"], "0")
        ssh_cmd = calls2[1]["ssh_cmd"] or ""
        self.assertIn("BatchMode=yes", ssh_cmd)
        self.assertNotIn("-F", ssh_cmd, f"sync_repo ne doit pas passer -F \"$dir/config\" : {ssh_cmd!r}")

    def test_02_real_git_ssh_clone_and_ff_only_pull_with_spaces_and_decoy_repo_config(self):
        bare = self.tmp / "origin.git"
        work_origin = self.make_bare_origin(bare)
        ssh_log = self.tmp / "ssh-calls.log"
        self.install_fake_ssh_transport(bare, ssh_log)

        # Wrapper git : laisse passer tous les vrais appels git sauf https://github.com/... (échoue pour déclencher le repli SSH).
        (self.bin_dir / "git").write_text(
            f"""#!/usr/bin/python3
import os, subprocess, sys
if "clone" in sys.argv and any(a.startswith("https://github.com/") for a in sys.argv):
    sys.exit(128)
sys.exit(subprocess.call([{self.real_git!r}, *sys.argv[1:]]))
"""
        )
        (self.bin_dir / "git").chmod(0o755)

        dest = self.home / "Dir With Spaces" / "My Repo"
        # Premier clonage par repli SSH : réel `git clone` appelant notre faux `ssh` via GIT_SSH_COMMAND.
        r1 = self.run_sync("owner/demo", dest)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertEqual((dest / "fond.txt").read_text(), "v1\n")
        self.assertTrue((dest / "config").is_file(), "le dépôt cloné contient un fichier leurre config")

        ssh_calls_clone = [json.loads(l) for l in ssh_log.read_text().splitlines()]
        self.assertEqual(len(ssh_calls_clone), 1)
        self.assertIn("BatchMode=yes", " ".join(ssh_calls_clone[0]))
        self.assertNotIn("-F", ssh_calls_clone[0], f"ssh ne doit pas recevoir -F : {ssh_calls_clone[0]}")

        # Nouveau commit sur l'origine puis mise à jour `--ff-only` par `sync_repo`.
        (work_origin / "fond.txt").write_text("v2\n")
        for cmd in (
            ["add", "fond.txt"],
            ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "v2"],
            ["push", "-q", str(bare), "master"],
        ):
            subprocess.run([self.real_git, "-C", str(work_origin), *cmd], check=True, capture_output=True, env=self.env)

        ssh_log.unlink()
        r2 = self.run_sync("owner/demo", dest)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("à jour", r2.stdout)
        self.assertEqual((dest / "fond.txt").read_text(), "v2\n")
        ssh_calls_pull = [json.loads(l) for l in ssh_log.read_text().splitlines()]
        self.assertEqual(len(ssh_calls_pull), 1)
        self.assertIn("BatchMode=yes", " ".join(ssh_calls_pull[0]))
        self.assertNotIn("-F", ssh_calls_pull[0], f"pull ne doit jamais lire $dir/config via -F : {ssh_calls_pull[0]}")

        # Modification locale non committée : refus de mise à jour, aucun appel SSH.
        (dest / "fond.txt").write_text("local-change\n")
        ssh_log.unlink()
        r3 = self.run_sync("owner/demo", dest)
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertIn("modifications locales", r3.stdout)
        self.assertFalse(ssh_log.exists(), "un dépôt modifié ne doit pas lancer git pull / ssh")
        self.assertEqual((dest / "fond.txt").read_text(), "local-change\n")

        # Divergent / non fast-forward : `--ff-only` échoue proprement sans écraser la branche locale.
        (dest / "fond.txt").write_text("v2\n")
        (dest / "local.txt").write_text("local-commit\n")
        for cmd in (
            ["add", "local.txt"],
            ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "local"],
        ):
            subprocess.run([self.real_git, "-C", str(dest), *cmd], check=True, capture_output=True, env=self.env)
        (work_origin / "fond.txt").write_text("v3\n")
        for cmd in (
            ["add", "fond.txt"],
            ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "v3"],
            ["push", "-q", str(bare), "master"],
        ):
            subprocess.run([self.real_git, "-C", str(work_origin), *cmd], check=True, capture_output=True, env=self.env)
        r4 = self.run_sync("owner/demo", dest)
        self.assertEqual(r4.returncode, 0, r4.stderr)
        self.assertIn("mise à jour impossible", r4.stdout)
        self.assertEqual((dest / "fond.txt").read_text(), "v2\n")
        self.assertTrue((dest / "local.txt").is_file())

    def test_03_non_git_dir_preserved_and_dry_run(self):
        non_git = self.home / "Dir With Spaces" / "Plain"
        non_git.mkdir(parents=True)
        (non_git / "keep.txt").write_text("keep\n")
        r1 = self.run_sync("owner/demo", non_git)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertIn("pas un clone", r1.stdout)
        self.assertEqual((non_git / "keep.txt").read_text(), "keep\n")

        missing = self.home / "Dir With Spaces" / "DryClone"
        r2 = self.run_sync("owner/demo", missing, dry=True)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("+ clone de owner/demo", r2.stdout)
        self.assertFalse(missing.exists())

        # Lien symbolique cassé à la destination : préservé tel quel (jamais écrasé).
        broken = self.home / "Dir With Spaces" / "BrokenLink"
        broken.symlink_to(self.tmp / "nonexistent-target")
        r3 = self.run_sync("owner/demo", broken)
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertIn("pas un clone", r3.stdout)
        self.assertTrue(broken.is_symlink() and not broken.exists())

    def test_04_gh_clone_direct_url_partial_cleanup_and_total_failure(self):
        # 4a. Branche `gh repo clone` : transmet GIT_TERMINAL_PROMPT=0 et GIT_SSH_COMMAND avec BatchMode=yes.
        gh_log = self.tmp / "gh-calls.log"
        (self.bin_dir / "gh").write_text(
            f"""#!/usr/bin/python3
import json, os, pathlib, sys
argv = sys.argv[1:]
if argv[:2] == ["auth", "status"]:
    sys.exit(0)
with open({str(gh_log)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{
        "argv": argv,
        "prompt": os.environ.get("GIT_TERMINAL_PROMPT"),
        "ssh_cmd": os.environ.get("GIT_SSH_COMMAND"),
    }}) + "\\n")
(pathlib.Path(argv[3]) / ".git").mkdir(parents=True, exist_ok=True)
sys.exit(0)
"""
        )
        (self.bin_dir / "gh").chmod(0o755)
        dest_gh = self.home / "GH Dir" / "Repo"
        r_gh = self.run_sync("owner/gh-repo", dest_gh, "--depth", "1")
        self.assertEqual(r_gh.returncode, 0, r_gh.stdout + r_gh.stderr)
        gh_calls = [json.loads(l) for l in gh_log.read_text().splitlines()]
        self.assertEqual(len(gh_calls), 1)
        self.assertEqual(gh_calls[0]["argv"][:4], ["repo", "clone", "owner/gh-repo", str(dest_gh)])
        self.assertEqual(gh_calls[0]["prompt"], "0")
        self.assertIn("BatchMode=yes", gh_calls[0]["ssh_cmd"] or "")

        # Désactive gh pour les cas suivants.
        (self.bin_dir / "gh").write_text("#!/bin/sh\nexit 1\n")
        (self.bin_dir / "gh").chmod(0o755)

        # 4b. Clone partiel laissé par HTTPS échoué : nettoyé avant le repli SSH qui réussit.
        git_log = self.tmp / "git-partial.log"
        (self.bin_dir / "git").write_text(
            f"""#!/usr/bin/python3
import json, os, pathlib, sys
argv = sys.argv[1:]
with open({str(git_log)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": argv, "dest_existed": pathlib.Path(argv[-1]).exists()}}) + "\\n")
dest = pathlib.Path(argv[-1])
url = argv[-2]
if url.startswith("https://"):
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "partial").write_text("leftover")
    sys.exit(128)
if os.environ.get("FAIL_ALL") == "1":
    dest.mkdir(parents=True, exist_ok=True)
    sys.exit(128)
assert not dest.exists(), f"clone partiel non nettoyé : {{dest}}"
(dest / ".git").mkdir(parents=True, exist_ok=True)
sys.exit(0)
"""
        )
        (self.bin_dir / "git").chmod(0o755)
        dest_partial = self.home / "Partial Dir" / "Repo"
        r_part = self.run_sync("owner/partial-test", dest_partial)
        self.assertEqual(r_part.returncode, 0, r_part.stdout + r_part.stderr)
        calls = [json.loads(l) for l in git_log.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[1]["dest_existed"], "le dossier partiel HTTPS aurait dû être nettoyé avant SSH")

        # 4c. Échec total HTTPS + SSH : nettoie le dossier partiel, retourne 1, signale via later().
        dest_fail = self.home / "Fail Dir" / "Repo"
        r_fail = self.run_sync("owner/fail-test", dest_fail, extra_env={"FAIL_ALL": "1"})
        self.assertNotEqual(r_fail.returncode, 0)
        self.assertIn("clonage de owner/fail-test impossible", r_fail.stdout)
        self.assertFalse(dest_fail.exists(), "un échec total ne doit pas laisser de dossier partiel")

        # 4d. Source locale avec espaces (branche directe `/*`) avec `--` devant src/dest.
        local_src = self.tmp / "src with spaces" / "origin"
        local_src.mkdir(parents=True)
        dest_local = self.home / "Local Clone" / "Dest"
        git_log.unlink()
        r_loc = self.run_sync(local_src, dest_local)
        self.assertEqual(r_loc.returncode, 0, r_loc.stdout + r_loc.stderr)
        loc_calls = [json.loads(l) for l in git_log.read_text().splitlines()]
        self.assertEqual(loc_calls[0]["argv"][-3:], ["--", str(local_src), str(dest_local)])


if __name__ == "__main__":
    unittest.main()
