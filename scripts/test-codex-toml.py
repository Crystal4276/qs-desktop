#!/usr/bin/env python3
"""Tests de régression pour l'édition TOML de Codex dans install.sh (REV-03).

Exerce le vrai traitement Codex d'install.sh dans un dossier personnel jetable : fichier absent, section absente,
tableau sur une ligne, tableau multiligne, commentaire sur la section, autres sections/tableaux/chaînes multilignes,
fichier invalide, construction non modifiable en sécurité, idempotence, --dry-run et --uninstall.
Usage : python3 scripts/test-codex-toml.py [-v]
"""
import copy
import math
import pathlib
import shutil
import subprocess
import tempfile
import tomllib
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
WANTED_STATUS_LINE = [
    "model-with-reasoning",
    "current-dir",
    "context-used",
    "five-hour-limit",
    "weekly-limit",
    "context-window-size",
    "used-tokens",
]


class CodexTomlTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="qs-codex-toml-"))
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
        self.run_dir = self.tmp / "run"
        self.home.mkdir()
        self.bin_dir.mkdir()
        self.run_dir.mkdir(mode=0o700)
        # Codex simulé dans le PATH ; claude volontairement absent pour ne tester que la branche Codex.
        (self.bin_dir / "codex").write_text("#!/bin/sh\nexit 99\n")
        (self.bin_dir / "codex").chmod(0o755)
        self.codex_dir = self.home / ".codex"
        self.config = self.codex_dir / "config.toml"
        self.state = self.home / ".local/state/qs-desktop/install"
        self.registry = self.state / "registry"
        self.env = {
            "PATH": f"{self.bin_dir}:/usr/bin:/bin",
            "HOME": str(self.home),
            "LANG": "C.UTF-8",
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "CODEX_HOME": str(self.codex_dir),
            "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "QS_INSTALL_ASSUME_CLOSED": "1",
        }
        self._prefix = (self.repo / "install.sh").read_text().split('\nif [[ -n "$uninstall" ]]; then\n', 1)[0]

    def run_codex_step(self, *args):
        script = (
            self._prefix
            + "\nclaude_bin() { return 1; }\n"
            + "ai_statuslines\n"
        )
        return subprocess.run(
            ["bash", "-c", script, str(self.repo / "install.sh"), "--no-system", "--no-packages", *args],
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def run_uninstall(self):
        return subprocess.run(
            ["bash", str(self.repo / "install.sh"), "--uninstall", "--no-system"],
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def assert_valid_and_only_status_line_changed(self, original_data):
        parsed = tomllib.loads(self.config.read_text(encoding="utf-8"))
        expected = copy.deepcopy(original_data)
        expected.setdefault("tui", {})["status_line"] = WANTED_STATUS_LINE
        self.assertEqual(parsed, expected)
        return parsed

    def test_01_missing_file_creates_valid_toml_and_uninstalls(self):
        r = self.run_codex_step()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.config.is_file())
        self.assert_valid_and_only_status_line_changed({})
        self.assertTrue(self.registry.is_file())
        ru = self.run_uninstall()
        self.assertEqual(ru.returncode, 0, ru.stdout + ru.stderr)
        self.assertFalse(self.config.exists())

    def test_02_missing_section_appends_tui_preserving_other_sections_and_comments(self):
        self.codex_dir.mkdir(parents=True)
        orig = (
            '# En-tête personnel\n'
            'model = "gpt-5"\n\n'
            '[tui.model_availability_nux]\n'
            '"gpt-5" = 4\n\n'
            '[mcp_servers.docs]\n'
            'command = "npx"\n'
            'args = ["-y", "docs"] # commentaire inline\n'
        )
        orig_data = tomllib.loads(orig)
        self.config.write_text(orig, encoding="utf-8")

        r = self.run_codex_step()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.config.read_text(encoding="utf-8")
        self.assertIn("# En-tête personnel", text)
        self.assertIn("# commentaire inline", text)
        self.assert_valid_and_only_status_line_changed(orig_data)

    def test_03_single_line_array_replaced_preserving_comments(self):
        self.codex_dir.mkdir(parents=True)
        orig = (
            'model = "gpt-5"\n\n'
            '[tui]\n'
            'screen_reader_detection_done = true\n'
            'status_line = ["model"] # ma barre\n'
            'theme = "mocha"\n'
        )
        orig_data = tomllib.loads(orig)
        self.config.write_text(orig, encoding="utf-8")

        r = self.run_codex_step()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.config.read_text(encoding="utf-8")
        self.assertIn("# ma barre", text)
        self.assert_valid_and_only_status_line_changed(orig_data)

    def test_04_multiline_array_replaced_cleanly(self):
        self.codex_dir.mkdir(parents=True)
        orig = (
            '[tui]\n'
            'status_line = [\n'
            '    "model",\n'
            '    "current-dir",\n'
            '] # fin tableau\n'
            'screen_reader_detection_done = true\n'
        )
        orig_data = tomllib.loads(orig)
        self.config.write_text(orig, encoding="utf-8")

        r = self.run_codex_step()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.config.read_text(encoding="utf-8")
        self.assertIn("# fin tableau", text)
        self.assert_valid_and_only_status_line_changed(orig_data)

    def test_05_commented_section_header_reused_without_duplicate_table(self):
        self.codex_dir.mkdir(parents=True)
        # 5a. Section commentée avec status_line déjà présent.
        orig = (
            '[tui] # configuration personnelle\n'
            'status_line = ["model"]\n'
        )
        orig_data = tomllib.loads(orig)
        self.config.write_text(orig, encoding="utf-8")

        r = self.run_codex_step()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.config.read_text(encoding="utf-8")
        self.assertIn("[tui] # configuration personnelle", text)
        self.assertEqual(text.count("[tui]"), 1)
        self.assert_valid_and_only_status_line_changed(orig_data)

        # 5b. Section commentée sans status_line -> inséré dans la même section.
        orig2 = (
            '[tui] # configuration personnelle\n'
            'screen_reader_detection_done = true\n\n'
            '[other]\n'
            'enabled = true\n'
        )
        orig2_data = tomllib.loads(orig2)
        self.config.write_text(orig2, encoding="utf-8")
        r2 = self.run_codex_step()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        text2 = self.config.read_text(encoding="utf-8")
        self.assertIn("[tui] # configuration personnelle", text2)
        self.assertEqual(text2.count("[tui]"), 1)
        self.assert_valid_and_only_status_line_changed(orig2_data)

    def test_06_other_sections_arrays_and_multiline_strings_preserved(self):
        self.codex_dir.mkdir(parents=True)
        orig = (
            'model = "gpt-5"\n'
            'instructions = """\n'
            '[tui]\n'
            'status_line = ["leure-dans-une-chaine"]\n'
            '"""\n\n'
            '[[projects]]\n'
            'path = "/tmp/p1"\n'
            'tags = ["a", "b"]\n\n'
            '[[projects]]\n'
            'path = "/tmp/p2"\n\n'
            '[tui]\n'
            'notifications = ["done", "error"]\n\n'
            '[tui.model_availability_nux]\n'
            '"gpt-5" = 4\n'
        )
        orig_data = tomllib.loads(orig)
        self.config.write_text(orig, encoding="utf-8")

        r = self.run_codex_step()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.config.read_text(encoding="utf-8")
        self.assertIn('status_line = ["leure-dans-une-chaine"]', text)
        self.assert_valid_and_only_status_line_changed(orig_data)

    def test_07_invalid_initial_toml_preserved_without_backup_or_registry(self):
        self.codex_dir.mkdir(parents=True)
        broken = '[tui\nstatus_line = ["unclosed"\n'
        self.config.write_text(broken, encoding="utf-8")

        r = self.run_codex_step()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.config.read_text(encoding="utf-8"), broken)
        self.assertIn("!", r.stdout)
        self.assertEqual(list(self.codex_dir.glob("config.toml.bak-*")), [])
        self.assertFalse(self.registry.exists())

    def test_08_unsafe_inline_table_or_dotted_conflict_preserved_with_warning(self):
        self.codex_dir.mkdir(parents=True)
        for content in (
            'tui = { status_line = ["model"], theme = "dark" }\n',
            'tui = "scalar"\n',
            'tui.theme = "dark"\n',
        ):
            self.config.write_text(content, encoding="utf-8")
            self.registry.unlink(missing_ok=True)
            for b in self.codex_dir.glob("config.toml.bak-*"):
                b.unlink()

            r = self.run_codex_step()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.config.read_text(encoding="utf-8"), content, f"fichier altéré pour {content!r}")
            self.assertIn("!", r.stdout, f"avertissement absent pour {content!r}")
            self.assertEqual(list(self.codex_dir.glob("config.toml.bak-*")), [])
            self.assertFalse(self.registry.exists())

    def test_09_consecutive_runs_idempotent_and_dry_run_and_uninstall(self):
        self.codex_dir.mkdir(parents=True)
        orig = (
            'model = "gpt-5"\n\n'
            '[tui] # pers\n'
            'status_line = [\n'
            '  "model",\n'
            ']\n'
            'screen_reader_detection_done = true\n'
        )
        orig_data = tomllib.loads(orig)
        self.config.write_text(orig, encoding="utf-8")

        # --dry-run ne modifie rien et n'enregistre rien.
        rd = self.run_codex_step("--dry-run")
        self.assertEqual(rd.returncode, 0, rd.stdout + rd.stderr)
        self.assertEqual(self.config.read_text(encoding="utf-8"), orig)
        self.assertFalse(self.registry.exists())

        # 1re exécution : met à jour et sauvegarde.
        r1 = self.run_codex_step()
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assert_valid_and_only_status_line_changed(orig_data)
        after_first = self.config.read_bytes()
        mtime_first = self.config.stat().st_mtime_ns

        # 2e exécution : strictement idempotente.
        r2 = self.run_codex_step()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("= ", r2.stdout)
        self.assertEqual(self.config.read_bytes(), after_first)
        self.assertEqual(self.config.stat().st_mtime_ns, mtime_first)

        # Retrait : restaure exactement le fichier TOML d'origine.
        ru = self.run_uninstall()
        self.assertEqual(ru.returncode, 0, ru.stdout + ru.stderr)
        self.assertEqual(self.config.read_text(encoding="utf-8"), orig)

    def test_10_nan_float_and_crlf_and_tricky_array_tokens_and_dotted_key(self):
        self.codex_dir.mkdir(parents=True)
        # 10a. Flottant NaN préservé (NaN != NaN en Python ne doit pas provoquer un faux rejet).
        orig_nan = 'threshold = nan\n[tui]\nstatus_line = ["model"]\n'
        self.config.write_text(orig_nan, encoding="utf-8")
        r_nan = self.run_codex_step()
        self.assertEqual(r_nan.returncode, 0, r_nan.stdout + r_nan.stderr)
        parsed_nan = tomllib.loads(self.config.read_text(encoding="utf-8"))
        self.assertTrue(math.isnan(parsed_nan["threshold"]))
        self.assertEqual(parsed_nan["tui"]["status_line"], WANTED_STATUS_LINE)

        # 10b. CRLF + commentaires contenant ']' et chaînes contenant ']' ou '\"' dans un tableau multiligne.
        orig_tricky = (
            'model = "gpt-5"\r\n'
            '[tui] # pers\r\n'
            'status_line = [\r\n'
            '    "a]b", # commentaire avec ] et [\r\n'
            '    "c\\"d",\r\n'
            '] # fin\r\n'
            'keep = true\r\n'
        )
        orig_tricky_data = tomllib.loads(orig_tricky)
        self.config.write_bytes(orig_tricky.encode("utf-8"))
        r_tricky = self.run_codex_step()
        self.assertEqual(r_tricky.returncode, 0, r_tricky.stdout + r_tricky.stderr)
        text_tricky = self.config.read_text(encoding="utf-8")
        self.assertIn("# fin", text_tricky)
        self.assert_valid_and_only_status_line_changed(orig_tricky_data)

        # 10c. Clé pointée au niveau racine : tui.status_line = ["model"].
        orig_dotted = 'model = "gpt-5"\ntui.status_line = ["model"] # inline\n'
        orig_dotted_data = tomllib.loads(orig_dotted)
        self.config.write_text(orig_dotted, encoding="utf-8")
        r_dot = self.run_codex_step()
        self.assertEqual(r_dot.returncode, 0, r_dot.stdout + r_dot.stderr)
        self.assertIn("# inline", self.config.read_text(encoding="utf-8"))
        self.assert_valid_and_only_status_line_changed(orig_dotted_data)

    def test_11_non_utf8_and_status_line_subtable_refused_cleanly(self):
        self.codex_dir.mkdir(parents=True)
        # 11a. Fichier non-UTF-8 : pas de traceback Python, fichier préservé intact.
        raw_bad = b"[tui]\nstatus_line = [\xff\xfe]\n"
        self.config.write_bytes(raw_bad)
        r_bin = self.run_codex_step()
        self.assertEqual(r_bin.returncode, 0, r_bin.stderr)
        self.assertNotIn("Traceback", r_bin.stderr)
        self.assertIn("!", r_bin.stdout)
        self.assertEqual(self.config.read_bytes(), raw_bad)
        self.assertEqual(list(self.codex_dir.glob("config.toml.bak-*")), [])
        self.assertFalse(self.registry.exists())

        # 11b. Conflit [tui] + [tui.status_line] table : refusé sans altération.
        conflict = '[tui]\nkeep = true\n\n[tui.status_line]\nfoo = 1\n'
        self.config.write_text(conflict, encoding="utf-8")
        r_conf = self.run_codex_step()
        self.assertEqual(r_conf.returncode, 0, r_conf.stderr)
        self.assertIn("!", r_conf.stdout)
        self.assertEqual(self.config.read_text(encoding="utf-8"), conflict)
        self.assertEqual(list(self.codex_dir.glob("config.toml.bak-*")), [])
        self.assertFalse(self.registry.exists())


if __name__ == "__main__":
    unittest.main()
