#!/usr/bin/env python3
"""Tests de régression du retrait d'install.sh (REV-02) dans un dossier personnel jetable.

Vérifie la protection des données remplacées ou ambiguës (dossier, lien symbolique, lien Stow redirigé, ancien registre),
la conservation des fichiers modifiés, la persistance des entrées non résolues, la reprise après interruption ou sauvegarde
manquante et l'idempotence de deux désinstallations successives. Hors ligne, sans sudo ni action sur le vrai compte.
Usage : python3 scripts/test-uninstall.py [-v]
"""
import hashlib
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent


class UninstallSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="qs-uninstall-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.repo = self.tmp / "repo"
        shutil.copytree(
            REPO,
            self.repo,
            symlinks=True,
            ignore=shutil.ignore_patterns(".git", ".shots", "__pycache__", "REVUE-QS-DESKTOP.md"),
        )
        self.home = self.tmp / "home"
        self.run_dir = self.tmp / "run"
        self.bin_dir = self.tmp / "bin"
        self.home.mkdir()
        self.run_dir.mkdir(mode=0o700)
        self.bin_dir.mkdir()
        self.cfg = self.home / ".config"
        self.state = self.home / ".local/state/qs-desktop/install"
        self.registry = self.state / "registry"
        self.external = self.tmp / "external-user-data"
        self.external.mkdir()
        self.env = {
            "PATH": f"{self.bin_dir}:/usr/bin:/bin",
            "HOME": str(self.home),
            "LANG": "C.UTF-8",
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "CODEX_HOME": str(self.home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
            "QS_DM_DIR": str(self.home / "DigitalMicrograph"),
            "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"),
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIO_USE_VFS": "local",
            "GVFS_DISABLE_FUSE": "1",
            "QS_INSTALL_ASSUME_CLOSED": "1",
        }
        self._prefix = (self.repo / "install.sh").read_text().split('\nif [[ -n "$uninstall" ]]; then\n', 1)[0]

    def run_helpers(self, script, extra_env=None):
        env = dict(self.env, **(extra_env or {}))
        r = subprocess.run(
            ["bash", "-c", self._prefix + "\n" + script, str(self.repo / "install.sh"), "--no-system", "--no-packages"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(r.returncode, 0, f"setup failed:\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        return r

    def run_uninstall(self, *args, extra_env=None):
        env = dict(self.env, **(extra_env or {}))
        return subprocess.run(
            ["bash", str(self.repo / "install.sh"), "--uninstall", "--no-system", *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def write_written_mark(self, target_path, content_bytes):
        mark_dir = self.state / "written"
        mark_dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(str(target_path).encode()).hexdigest()[:16]
        digest = hashlib.sha256(content_bytes).hexdigest()
        (mark_dir / key).write_text(f"{digest}  -\n")

    def test_01_unchanged_seed_file_removed_without_uninstall_copy(self):
        target = self.cfg / "viewnior/viewnior.conf"
        self.run_helpers(f'seed dotfiles/viewnior/viewnior.conf "{target}"')
        self.assertTrue(target.is_file() and not target.is_symlink())
        self.assertIn("\tfile", self.registry.read_text(), "le registre doit noter la nature file d'un seed")

        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(target.exists() or target.is_symlink())
        self.assertEqual(list(target.parent.glob("*.uninstall-*")), [])
        self.assertFalse(self.registry.exists())

    def test_02_modified_seed_and_edit_files_keep_uninstall_backup(self):
        seed_target = self.cfg / "viewnior/viewnior.conf"
        edit_target = self.cfg / "app/settings.ini"
        edit_target.parent.mkdir(parents=True)
        edit_target.write_text("[General]\ncolor=blue\n")

        self.run_helpers(
            f'seed dotfiles/viewnior/viewnior.conf "{seed_target}"\n'
            f'ini_set "{edit_target}" General theme mocha\n'
        )
        seed_target.write_text("[prefs]\nzoom-mode=3\n")
        edit_target.write_text("[General]\ncolor=blue\ntheme=mocha\nuser_key=keep\n")

        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(seed_target.exists())
        seed_kept = list(seed_target.parent.glob("viewnior.conf.uninstall-*"))
        self.assertEqual(len(seed_kept), 1)
        self.assertIn("zoom-mode=3", seed_kept[0].read_text())

        self.assertEqual(edit_target.read_text(), "[General]\ncolor=blue\n")
        edit_kept = list(edit_target.parent.glob("settings.ini.uninstall-*"))
        self.assertEqual(len(edit_kept), 1)
        self.assertIn("user_key=keep", edit_kept[0].read_text())
        self.assertFalse(self.registry.exists())

    def test_03_seed_and_edit_replaced_by_directory_with_sentinel_preserved(self):
        seed_target = self.cfg / "viewnior/viewnior.conf"
        edit_target = self.cfg / "app/settings.ini"
        edit_target.parent.mkdir(parents=True)
        edit_target.write_text("[General]\norig=1\n")

        self.run_helpers(
            f'seed dotfiles/viewnior/viewnior.conf "{seed_target}"\n'
            f'ini_set "{edit_target}" General theme mocha\n'
        )
        # Scénario A : les deux fichiers sont remplacés par des dossiers contenant des témoins utilisateur.
        seed_target.unlink()
        seed_target.mkdir()
        seed_sentinel = seed_target / "donnees-personnelles.txt"
        seed_sentinel.write_text("ne-jamais-supprimer-seed\n")

        edit_target.unlink()
        edit_target.mkdir()
        edit_sentinel = edit_target / "donnees-personnelles.txt"
        edit_sentinel.write_text("ne-jamais-supprimer-edit\n")

        r = self.run_uninstall()
        self.assertTrue(seed_target.is_dir() and seed_sentinel.read_text() == "ne-jamais-supprimer-seed\n",
                        "le dossier remplaçant un fichier seed a été supprimé ou altéré !")
        self.assertTrue(edit_target.is_dir() and edit_sentinel.read_text() == "ne-jamais-supprimer-edit\n",
                        "le dossier remplaçant un fichier edit a été supprimé ou altéré !")
        self.assertNotEqual(r.returncode, 0, "un retrait avec objets ambigus doit signaler l'incomplétude")
        self.assertIn("gardé tel quel", r.stdout)
        # Sauvegarde d'origine et entrées non résolues conservées.
        self.assertEqual(len(list(edit_target.parent.glob("settings.ini.bak-*"))), 1)
        self.assertTrue(self.registry.is_file())
        reg_text = self.registry.read_text()
        self.assertIn(str(seed_target), reg_text)
        self.assertIn(str(edit_target), reg_text)

    def test_04_seed_and_edit_replaced_by_symlink_to_external_file_preserved(self):
        seed_target = self.cfg / "viewnior/viewnior.conf"
        edit_target = self.cfg / "app/settings.ini"
        edit_target.parent.mkdir(parents=True)
        edit_target.write_text("[General]\norig=1\n")

        self.run_helpers(
            f'seed dotfiles/viewnior/viewnior.conf "{seed_target}"\n'
            f'ini_set "{edit_target}" General theme mocha\n'
        )
        ext_seed = self.external / "secret-seed.txt"
        ext_seed.write_text("secret-seed-intact\n")
        ext_edit = self.external / "secret-edit.txt"
        ext_edit.write_text("secret-edit-intact\n")

        # Scénario B : les fichiers créés/édités sont remplacés par des liens vers des fichiers tiers.
        seed_target.unlink()
        seed_target.symlink_to(ext_seed)
        edit_target.unlink()
        edit_target.symlink_to(ext_edit)

        r = self.run_uninstall()
        self.assertTrue(ext_seed.is_file() and ext_seed.read_text() == "secret-seed-intact\n",
                        "le fichier cible d'un lien remplaçant un seed a été supprimé !")
        self.assertTrue(ext_edit.is_file() and ext_edit.read_text() == "secret-edit-intact\n",
                        "le fichier cible d'un lien remplaçant un edit a été écrasé !")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(seed_target.is_symlink() and os.readlink(seed_target) == str(ext_seed))
        self.assertTrue(edit_target.is_symlink() and os.readlink(edit_target) == str(ext_edit))
        self.assertIn("gardé tel quel", r.stdout)
        self.assertTrue(self.registry.is_file())
        self.assertIn(str(seed_target), self.registry.read_text())
        self.assertIn(str(edit_target), self.registry.read_text())

    def test_05_stow_symlink_existing_dangling_and_repointed(self):
        dots = self.home / "dots"
        dots.mkdir()
        # 5a. Lien Stow vers un fichier existant (edit) -> restauré à travers le lien, lien conservé.
        stow_existing_src = dots / "existing.ini"
        stow_existing_src.write_text("[Appearance]\nstyle=Fusion\n")
        stow_existing_link = self.cfg / "stow/existing.ini"
        stow_existing_link.parent.mkdir(parents=True)
        stow_existing_link.symlink_to(stow_existing_src)

        # 5b. Lien Stow cassé vers un fichier encore absent (seed) -> fichier créé puis retiré au retrait, lien conservé.
        stow_dangling_src = dots / "dangling.ini"
        stow_dangling_link = self.cfg / "stow/dangling.ini"
        stow_dangling_link.symlink_to(stow_dangling_src)

        # 5c. Deux liens Stow qui seront redirigés vers des fichiers tiers après l'installation -> jamais supprimés ni écrasés.
        stow_repoint_seed_src = dots / "repoint-seed.ini"
        stow_repoint_seed_link = self.cfg / "stow/repoint-seed.ini"
        stow_repoint_seed_link.symlink_to(stow_repoint_seed_src)

        stow_repoint_edit_src = dots / "repoint-edit.ini"
        stow_repoint_edit_src.write_text("[General]\na=1\n")
        stow_repoint_edit_link = self.cfg / "stow/repoint-edit.ini"
        stow_repoint_edit_link.symlink_to(stow_repoint_edit_src)

        self.run_helpers(
            f'ini_set "{stow_existing_link}" Appearance style kvantum\n'
            f'ini_set "{stow_dangling_link}" General theme mocha\n'
            f'ini_set "{stow_repoint_seed_link}" General theme mocha\n'
            f'ini_set "{stow_repoint_edit_link}" General theme mocha\n'
        )
        self.assertTrue(stow_dangling_src.is_file())
        self.assertTrue(stow_repoint_seed_src.is_file())
        self.assertIn("symlink-target", self.registry.read_text())

        # Redirection ultérieure des deux derniers liens vers des témoins extérieurs.
        ext1 = self.external / "repointed-seed-sentinel.txt"
        ext1.write_text("ne-pas-supprimer\n")
        ext2 = self.external / "repointed-edit-sentinel.txt"
        ext2.write_text("ne-pas-ecraser\n")
        stow_repoint_seed_link.unlink()
        stow_repoint_seed_link.symlink_to(ext1)
        stow_repoint_edit_link.unlink()
        stow_repoint_edit_link.symlink_to(ext2)

        r = self.run_uninstall()
        self.assertNotEqual(r.returncode, 0)
        # 5a : contenu d'origine rétabli, lien Stow gardé.
        self.assertTrue(stow_existing_link.is_symlink() and os.readlink(stow_existing_link) == str(stow_existing_src))
        self.assertEqual(stow_existing_src.read_text(), "[Appearance]\nstyle=Fusion\n")
        # 5b : fichier créé retiré, lien Stow gardé.
        self.assertTrue(stow_dangling_link.is_symlink() and os.readlink(stow_dangling_link) == str(stow_dangling_src))
        self.assertFalse(stow_dangling_src.exists())
        # 5c : témoins extérieurs strictement intacts et entrées conservées dans le registre.
        self.assertTrue(ext1.is_file() and ext1.read_text() == "ne-pas-supprimer\n")
        self.assertTrue(ext2.is_file() and ext2.read_text() == "ne-pas-ecraser\n")
        reg = self.registry.read_text()
        self.assertNotIn(str(stow_existing_link), reg)
        self.assertNotIn(str(stow_dangling_link), reg)
        self.assertIn(str(stow_repoint_seed_link), reg)
        self.assertIn(str(stow_repoint_edit_link), reg)

    def test_06_legacy_registry_format_compatibility_and_safety(self):
        self.state.mkdir(parents=True, exist_ok=True)
        # 6a. Ancien seed : fichier simple inchangé -> retiré.
        leg_ok = self.cfg / "legacy/ok.conf"
        leg_ok.parent.mkdir(parents=True)
        leg_ok.write_bytes(b"unchanged\n")
        self.write_written_mark(leg_ok, b"unchanged\n")

        # 6b. Ancien seed : fichier simple modifié -> copie .uninstall- puis retiré.
        leg_mod = self.cfg / "legacy/mod.conf"
        leg_mod.write_bytes(b"modified-by-user\n")
        self.write_written_mark(leg_mod, b"original-written\n")

        # 6c. Ancien seed remplacé par un dossier -> conservé intact !
        leg_dir = self.cfg / "legacy/was-file-now-dir"
        leg_dir.mkdir()
        (leg_dir / "keep.txt").write_text("legacy-dir-sentinel\n")

        # 6d. Ancien seed devenu lien symbolique (destination initiale inconnue) -> conservé par prudence !
        ext_leg = self.external / "legacy-sym-target.txt"
        ext_leg.write_text("legacy-sym-sentinel\n")
        leg_sym = self.cfg / "legacy/was-file-now-sym"
        leg_sym.symlink_to(ext_leg)

        # 6e. Ancien link vers le dépôt -> retiré ; ancien link redirigé hors dépôt -> conservé !
        leg_link_repo = self.cfg / "legacy/link-repo"
        leg_link_repo.symlink_to(self.repo / "dotfiles/mpv")
        leg_link_ext = self.cfg / "legacy/link-ext"
        leg_link_ext.symlink_to(ext_leg)

        # 6f. Ancien link dossier thème marqué .qs-desktop -> retiré ; dossier non marqué -> conservé !
        leg_theme = self.cfg / "legacy/theme-dir"
        leg_theme.mkdir()
        (leg_theme / ".qs-desktop").write_text("sha\n")
        leg_plain_dir = self.cfg / "legacy/plain-dir"
        leg_plain_dir.mkdir()
        (leg_plain_dir / "user.txt").write_text("keep-me\n")

        # Registre au format historique strict (3 colonnes séparées par tabulations).
        self.registry.write_text(
            "\n".join(
                [
                    f"seed\t{leg_ok}\t-",
                    f"seed\t{leg_mod}\t-",
                    f"seed\t{leg_dir}\t-",
                    f"seed\t{leg_sym}\t-",
                    f"link\t{leg_link_repo}\t-",
                    f"link\t{leg_link_ext}\t-",
                    f"link\t{leg_theme}\t-",
                    f"link\t{leg_plain_dir}\t-",
                ]
            )
            + "\n"
        )

        r = self.run_uninstall()
        self.assertTrue(leg_dir.is_dir() and (leg_dir / "keep.txt").read_text() == "legacy-dir-sentinel\n")
        self.assertTrue(ext_leg.is_file() and ext_leg.read_text() == "legacy-sym-sentinel\n")
        self.assertTrue(leg_sym.is_symlink() and os.readlink(leg_sym) == str(ext_leg))
        self.assertTrue(leg_link_ext.is_symlink() and os.readlink(leg_link_ext) == str(ext_leg))
        self.assertTrue(leg_plain_dir.is_dir() and (leg_plain_dir / "user.txt").read_text() == "keep-me\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(leg_ok.exists())
        self.assertEqual(list(leg_ok.parent.glob("ok.conf.uninstall-*")), [])
        self.assertFalse(leg_mod.exists())
        self.assertEqual(len(list(leg_mod.parent.glob("mod.conf.uninstall-*"))), 1)
        self.assertFalse(leg_link_repo.exists() or leg_link_repo.is_symlink())
        self.assertFalse(leg_theme.exists())

        reg_lines = self.registry.read_text().splitlines()
        self.assertEqual(len(reg_lines), 4, f"seules les 4 entrées non résolues doivent rester : {reg_lines}")

    def test_07_missing_backup_keeps_entry_and_resumes_once_restored(self):
        ok_seed = self.cfg / "app/seed-ok.conf"
        edit_target = self.cfg / "app/settings.ini"
        edit_target.parent.mkdir(parents=True)
        edit_target.write_text("[General]\norig=1\n")

        self.run_helpers(
            f'ini_set "{edit_target}" General theme mocha\n'
            f'write_setting "{ok_seed}" "seeded\n" test\n'
        )
        backups = list(edit_target.parent.glob("settings.ini.bak-*"))
        self.assertEqual(len(backups), 1)
        backup = backups[0]
        saved_backup = self.tmp / "stashed.bak"
        shutil.move(backup, saved_backup)

        # 1er retrait : ok_seed est retiré, edit_target est laissé intact et son entrée + written_mark restent.
        r1 = self.run_uninstall()
        self.assertNotEqual(r1.returncode, 0)
        self.assertIn("introuvable", r1.stdout)
        self.assertFalse(ok_seed.exists())
        self.assertIn("theme=mocha", edit_target.read_text())
        self.assertEqual(list(edit_target.parent.glob("settings.ini.uninstall-*")), [])
        self.assertTrue(self.registry.is_file())
        self.assertEqual(len(self.registry.read_text().splitlines()), 1)
        self.assertIn(str(edit_target), self.registry.read_text())
        # Le marqueur written d'edit_target est conservé pour la reprise.
        mark_key = hashlib.sha256(str(edit_target).encode()).hexdigest()[:16]
        self.assertTrue((self.state / "written" / mark_key).is_file())

        # On remet la sauvegarde en place et on relance le retrait : seule l'entrée restante est traitée.
        shutil.move(saved_backup, backup)
        r2 = self.run_uninstall()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(edit_target.read_text(), "[General]\norig=1\n")
        self.assertFalse(backup.exists())
        self.assertFalse(self.registry.exists())
        self.assertFalse((self.state / "written").exists())
        self.assertEqual(list(edit_target.parent.glob("settings.ini.uninstall-*")), [])

    def test_08_interrupted_uninstall_resumes_only_remaining_entries(self):
        # 3 entrées dans l'ordre a, b, c (dépilées en LIFO : c, puis b, puis a).
        fa = self.cfg / "resume/a.conf"
        fb = self.cfg / "resume/b.conf"
        fc = self.cfg / "resume/c.conf"
        fa.parent.mkdir(parents=True)
        fa.write_text("[s]\nk=orig-a\n")
        fb.write_text("[s]\nk=orig-b\n")
        fc.write_text("[s]\nk=orig-c\n")

        self.run_helpers(
            f'ini_set "{fa}" s k new-a\n'
            f'ini_set "{fb}" s k new-b\n'
            f'ini_set "{fc}" s k new-c\n'
        )
        # Wrapper `cp` qui laisse passer le 1er appel (restauration de c), puis tue le processus (interruption brutale) sur b.
        real_cp = shutil.which("cp")
        count_file = self.tmp / "cp-count"
        count_file.write_text("0")
        cp_stub = self.bin_dir / "cp"
        cp_stub.write_text(
            f"""#!/usr/bin/python3
import os, pathlib, signal, subprocess, sys
cfile = pathlib.Path({str(count_file)!r})
n = int(cfile.read_text()) + 1
cfile.write_text(str(n))
if n == 2:
    os.kill(os.getppid(), signal.SIGTERM)
    sys.exit(143)
sys.exit(subprocess.call([{real_cp!r}, *sys.argv[1:]]))
"""
        )
        cp_stub.chmod(0o755)

        r1 = self.run_uninstall()
        self.assertNotEqual(r1.returncode, 0)
        # c a déjà été restauré et retiré du registre ; a et b restent dans le registre avec leurs sauvegardes.
        self.assertEqual(fc.read_text(), "[s]\nk=orig-c\n")
        self.assertTrue(self.registry.is_file())
        rem_lines = self.registry.read_text().splitlines()
        self.assertEqual(len(rem_lines), 2, f"c devrait être déjà retiré du registre : {rem_lines}")
        self.assertNotIn(str(fc), self.registry.read_text())
        self.assertIn(str(fa), self.registry.read_text())
        self.assertIn(str(fb), self.registry.read_text())

        # Relance sans interruption : reprend uniquement b et a, sans toucher à c ni échouer sur la sauvegarde de c déjà supprimée.
        cp_stub.unlink()
        fc.write_text("[s]\nk=edited-after-first-pass\n")
        r2 = self.run_uninstall()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(fa.read_text(), "[s]\nk=orig-a\n")
        self.assertEqual(fb.read_text(), "[s]\nk=orig-b\n")
        self.assertEqual(fc.read_text(), "[s]\nk=edited-after-first-pass\n", "c déjà retiré ne doit pas être retraité")
        self.assertFalse(self.registry.exists())

    def test_09_two_consecutive_uninstalls_and_dconf_retry(self):
        # 9a. Deux désinstallations propres successives.
        target = self.cfg / "viewnior/viewnior.conf"
        self.run_helpers(f'seed dotfiles/viewnior/viewnior.conf "{target}"')
        r1 = self.run_uninstall()
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertFalse(target.exists())
        self.assertFalse(self.registry.exists())

        r2 = self.run_uninstall()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("rien à retirer", r2.stdout)

        # 9b. Échec dconf-old.ini au 1er retrait (dconf en panne) -> conservé dans $state, réussi au 2e retrait.
        self.state.mkdir(parents=True, exist_ok=True)
        dconf_old = self.state / "dconf-old.ini"
        dconf_old.write_text("[org/gnome/desktop/interface]\naccent-color = @unset\n")
        dconf_written = self.state / "dconf-old.ini.written"
        dconf_written.write_text("[org/gnome/desktop/interface]\naccent-color = 'green'\n")
        dconf_stub = self.bin_dir / "dconf"
        dconf_stub.write_text("#!/bin/sh\nexit 1\n")
        dconf_stub.chmod(0o755)

        r3 = self.run_uninstall()
        self.assertNotEqual(r3.returncode, 0)
        self.assertTrue(dconf_old.is_file(), "dconf-old.ini doit être conservé après un échec de restauration")
        self.assertTrue(dconf_written.is_file(), "dconf-old.ini.written doit être conservé après un échec de restauration")

        # 2e retrait avec dconf fonctionnel : reprend dconf-old.ini et le nettoie une fois restauré.
        dconf_calls = self.tmp / "dconf-calls.log"
        dconf_stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {str(dconf_calls)!r}\nexit 0\n')
        dconf_stub.chmod(0o755)
        r4 = self.run_uninstall()
        self.assertEqual(r4.returncode, 0, r4.stdout + r4.stderr)
        self.assertFalse(dconf_old.exists())
        self.assertFalse(dconf_written.exists())
        self.assertIn("reset /org/gnome/desktop/interface/accent-color", dconf_calls.read_text())

    def test_10_dry_run_uninstall_writes_nothing(self):
        target = self.cfg / "viewnior/viewnior.conf"
        self.run_helpers(f'seed dotfiles/viewnior/viewnior.conf "{target}"')
        reg_before = self.registry.read_bytes()
        content_before = target.read_bytes()

        r = self.run_uninstall("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(target.read_bytes(), content_before)
        self.assertEqual(self.registry.read_bytes(), reg_before)

    def test_11_block_and_json_pref_replaced_by_symlink_or_stow(self):
        # 11a. block (~/.bashrc) et json-pref (~/.claude/settings.json) remplacés par des liens vers des témoins extérieurs.
        bashrc = self.home / ".bashrc"
        bashrc.write_text("alias ll='ls -l'\n")
        claude_cfg = self.home / ".claude/settings.json"
        claude_cfg.parent.mkdir(parents=True)
        claude_cfg.write_text('{\n  "note": "ok"\n}\n')
        # Lien Stow légitime pour block : doit être nettoyé proprement sans supprimer le lien.
        dots = self.home / "dots"
        dots.mkdir()
        stow_rc_src = dots / "bashrc"
        stow_rc_src.write_text("alias a='b'\n")
        stow_rc_link = self.home / ".bashrc-stow"
        stow_rc_link.symlink_to(stow_rc_src)

        self.run_helpers(
            f'touch_bashrc\n'
            f'block "{stow_rc_link}" "# qs-stow-marker" "echo ok"\n'
            f'content="$(json_merge "{claude_cfg}" \'{{"statusLine": {{"type": "command", "command": "true"}}}}\' pretty)"\n'
            f'content="${{content%.}}"\n'
            f'json_write "{claude_cfg}" "$content" json-pref test\n'
        )
        ext_rc = self.external / "ext-bashrc"
        ext_rc.write_text("# qs-desktop (install.sh) : starship, EDITOR, BROWSER\nkeep-this-line\n")
        ext_json = self.external / "ext-settings.json"
        ext_json.write_text('{"statusLine": {"type": "command", "command": "user-own"}}\n')

        bashrc.unlink()
        bashrc.symlink_to(ext_rc)
        claude_cfg.unlink()
        claude_cfg.symlink_to(ext_json)

        # Même en --dry-run, les liens substitués doivent être rejetés.
        rdry = self.run_uninstall("--dry-run")
        self.assertNotEqual(rdry.returncode, 0)
        self.assertIn("lien symbolique", rdry.stdout)

        r = self.run_uninstall()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(ext_rc.read_text(), "# qs-desktop (install.sh) : starship, EDITOR, BROWSER\nkeep-this-line\n")
        self.assertEqual(ext_json.read_text(), '{"statusLine": {"type": "command", "command": "user-own"}}\n')
        self.assertTrue(bashrc.is_symlink() and os.readlink(bashrc) == str(ext_rc))
        self.assertTrue(claude_cfg.is_symlink() and os.readlink(claude_cfg) == str(ext_json))
        # Le lien Stow légitime a bien eu son bloc retiré tout en gardant le lien.
        self.assertTrue(stow_rc_link.is_symlink())
        self.assertEqual(stow_rc_src.read_text(), "alias a='b'\n")

    def test_12_parent_directory_symlink_swap_refused(self):
        # 12a. Répertoire parent d'un fichier seed remplacé par un lien vers un dossier externe.
        seed_target = self.cfg / "viewnior/viewnior.conf"
        self.run_helpers(f'seed dotfiles/viewnior/viewnior.conf "{seed_target}"')
        ext_dir = self.external / "fake-viewnior"
        ext_dir.mkdir()
        ext_file = ext_dir / "viewnior.conf"
        ext_file.write_text("user-external-file\n")
        shutil.rmtree(seed_target.parent)
        seed_target.parent.symlink_to(ext_dir)

        # 12b. Répertoire parent d'un theme-dir remplacé par un lien vers un dossier externe contenant un .qs-desktop.
        src_theme = self.tmp / "src-theme"
        src_theme.mkdir()
        (src_theme / "a.txt").write_text("theme\n")
        theme_dst = self.cfg / "Kvantum/catppuccin-mocha-green"
        self.run_helpers(f'put_dir "{src_theme}" "{theme_dst}" kvantum')
        ext_kv = self.external / "fake-kvantum"
        (ext_kv / "catppuccin-mocha-green").mkdir(parents=True)
        (ext_kv / "catppuccin-mocha-green/.qs-desktop").write_text("spoof\n")
        (ext_kv / "catppuccin-mocha-green/keep.txt").write_text("keep-kv\n")
        shutil.rmtree(theme_dst.parent)
        theme_dst.parent.symlink_to(ext_kv)

        # 12c. Ancien format 3 colonnes avec parent remplacé par un lien vers un dossier externe.
        leg_dir_parent = self.cfg / "legacy-parent"
        ext_leg_dir = self.external / "ext-legacy-dir"
        ext_leg_dir.mkdir()
        ext_leg_file = ext_leg_dir / "a.conf"
        ext_leg_file.write_text("keep-legacy-parent\n")
        leg_dir_parent.symlink_to(ext_leg_dir)
        with self.registry.open("a") as f:
            f.write(f"seed\t{leg_dir_parent / 'a.conf'}\t-\n")

        r = self.run_uninstall()
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(ext_file.is_file() and ext_file.read_text() == "user-external-file\n")
        self.assertTrue((ext_kv / "catppuccin-mocha-green/keep.txt").read_text() == "keep-kv\n")
        self.assertTrue(ext_leg_file.is_file() and ext_leg_file.read_text() == "keep-legacy-parent\n")

    def test_13_unreadable_file_without_written_mark_preserved(self):
        target = self.cfg / "viewnior/viewnior.conf"
        self.run_helpers(f'seed dotfiles/viewnior/viewnior.conf "{target}"')
        # Supprime le marqueur written et rend le fichier illisible (chmod 000) : ne doit jamais être supprimé !
        mark_key = hashlib.sha256(str(target).encode()).hexdigest()[:16]
        (self.state / "written" / mark_key).unlink(missing_ok=True)
        target.write_text("user-secret-unreadable\n")
        target.chmod(0o000)
        self.addCleanup(lambda: target.chmod(0o600) if target.exists() else None)

        r = self.run_uninstall()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("illisible", r.stdout)
        self.assertTrue(target.exists(), "un fichier illisible sans marqueur a été supprimé sans sauvegarde !")
        target.chmod(0o600)
        self.assertEqual(target.read_text(), "user-secret-unreadable\n")
        self.assertTrue(self.registry.is_file())

    def test_14_backup_replaced_by_dir_or_symlink_and_symlink_theme_marker(self):
        # 14a. Sauvegarde d'un edit remplacée par un lien symbolique -> refusé, cible intacte.
        edit_target = self.cfg / "app/settings.ini"
        edit_target.parent.mkdir(parents=True)
        edit_target.write_text("[General]\norig=1\n")
        self.run_helpers(f'ini_set "{edit_target}" General theme mocha')
        backup = list(edit_target.parent.glob("settings.ini.bak-*"))[0]
        ext_bak = self.external / "ext-bak.ini"
        ext_bak.write_text("wrong-backup\n")
        backup.unlink()
        backup.symlink_to(ext_bak)

        # 14b. Marqueur .qs-desktop remplacé par un lien symbolique -> refusé au retrait et lors d'un put_dir.
        src_theme = self.tmp / "src-theme2"
        src_theme.mkdir()
        (src_theme / "x.txt").write_text("v1\n")
        theme_dst = self.cfg / "Kvantum/catppuccin-mocha-green"
        self.run_helpers(f'put_dir "{src_theme}" "{theme_dst}" kvantum')
        ext_mark = self.external / "fake-mark"
        ext_mark.write_text("fake\n")
        (theme_dst / ".qs-desktop").unlink()
        (theme_dst / ".qs-desktop").symlink_to(ext_mark)
        (theme_dst / "user-added.txt").write_text("keep-theme\n")

        r = self.run_uninstall()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("theme=mocha", edit_target.read_text())
        self.assertTrue((theme_dst / "user-added.txt").read_text() == "keep-theme\n")
        self.assertTrue(self.registry.is_file())

    def test_15_registry_checkpoint_failure_and_blank_lines_cleaned(self):
        # 15a. Échec de mktemp lors du checkpoint : $registry ne doit jamais être tronqué ni supprimé !
        f1 = self.cfg / "chk/a.conf"
        f2 = self.cfg / "chk/b.conf"
        self.run_helpers(
            f'write_setting "{f1}" "a\n" test\n'
            f'write_setting "{f2}" "b\n" test\n'
        )
        reg_before = self.registry.read_text()
        mktemp_stub = self.bin_dir / "mktemp"
        mktemp_stub.write_text("#!/bin/sh\nexit 1\n")
        mktemp_stub.chmod(0o755)
        r = self.run_uninstall()
        mktemp_stub.unlink()
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.registry.is_file(), "un échec mktemp a supprimé le registre !")
        self.assertEqual(self.registry.read_text(), reg_before)

        # 15b. Des lignes vides dans le registre ne doivent pas laisser de registre résiduel après retrait propre.
        self.registry.write_text("\n" + reg_before + "\n")
        r2 = self.run_uninstall()
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertFalse(self.registry.exists(), "un registre avec lignes vides n'a pas été supprimé")

    def test_16_relinked_source_updates_origin_and_uninstalls_cleanly(self):
        dest = self.cfg / "chromium-flags.conf"
        self.run_helpers(
            f'link dotfiles/chromium/chromium-flags.conf "{dest}"\n'
            f'link dotfiles/starship/starship.toml "{dest}"\n'
        )
        self.assertTrue(dest.is_symlink() and os.readlink(dest) == str(self.repo / "dotfiles/starship/starship.toml"))
        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(dest.exists() or dest.is_symlink())
        self.assertFalse(self.registry.exists())

    def test_17_put_dir_over_preexisting_symlink_restores_symlink(self):
        old_theme = self.external / "my-old-theme"
        old_theme.mkdir()
        (old_theme / "custom.kvconfig").write_text("mine\n")
        theme_dst = self.cfg / "Kvantum/catppuccin-mocha-green"
        theme_dst.parent.mkdir(parents=True)
        theme_dst.symlink_to(old_theme)

        src_theme = self.tmp / "src-theme3"
        src_theme.mkdir()
        (src_theme / "catppuccin.kvconfig").write_text("installed\n")
        self.run_helpers(f'put_dir "{src_theme}" "{theme_dst}" kvantum')
        self.assertTrue(theme_dst.is_dir() and not theme_dst.is_symlink())
        self.assertTrue((theme_dst / ".qs-desktop").is_file())

        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(theme_dst.is_symlink() and os.readlink(theme_dst) == str(old_theme))
        self.assertEqual((old_theme / "custom.kvconfig").read_text(), "mine\n")
        self.assertFalse(self.registry.exists())


if __name__ == "__main__":
    unittest.main()
