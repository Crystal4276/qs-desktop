#!/usr/bin/env python3
"""Tests isolés du helper sleep-mode, de la policy polkit et de hibernate-setup.sh (aucun accès système réel)."""
import os
from pathlib import Path
import subprocess
import tempfile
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

        # Validation stricte des arguments et refus de --root sous pkexec.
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

        # Écriture atomique des deux drop-ins + SIGHUP logind.
        res = run("--root", str(root), "set", "suspend-then-hibernate", "2h")
        assert res.returncode == 0, res.stderr
        logind_f = root / "etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf"
        sleep_f = root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf"
        assert "HandleLidSwitch=suspend-then-hibernate\n" in logind_f.read_text()
        assert "HibernateDelaySec=2h\n" in sleep_f.read_text()
        assert "HibernateOnACPower=no\n" in sleep_f.read_text()
        assert "systemctl kill -s HUP systemd-logind.service" in calls()

        # Idempotence : même mode + même délai -> aucun SIGHUP redondant.
        assert run("--root", str(root), "set", "suspend-then-hibernate", "2h").returncode == 0
        assert calls() == ""

        # Changement de délai seul : sleep.conf mis à jour, aucun SIGHUP à logind.
        assert run("--root", str(root), "set", "suspend-then-hibernate", "4h").returncode == 0
        assert "HibernateDelaySec=4h\n" in sleep_f.read_text()
        assert calls() == ""

        # Passage en suspend : HandleLidSwitch mis à jour, SIGHUP envoyé, délai gardé.
        assert run("--root", str(root), "set", "suspend", "4h").returncode == 0
        assert "HandleLidSwitch=suspend\n" in logind_f.read_text()
        assert "HibernateDelaySec=4h\n" in sleep_f.read_text()
        assert "systemctl kill -s HUP systemd-logind.service" in calls()

        # Lien symbolique refusé sur la cible.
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

        # Dry-run : aucune modification.
        run("--dry-run", "install")
        assert calls() == ""
        assert not (root / "swapfile").exists()
        assert not (root / "etc/cmdline.d/60-qs-desktop-resume.conf").exists()
        assert not (root / "var/lib/qs-desktop/hibernate/state").exists()
        assert (root / "etc/mkinitcpio.conf").read_text() == orig_mkinitcpio

        # Installation complète.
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

        # L'utilisateur change le délai en 8h : un second install le préserve et reste idempotent.
        (root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf").write_text("[Sleep]\nHibernateDelaySec=8h\nHibernateOnACPower=no\n")
        run("install")
        c = calls()
        assert "mkswap" not in c and "swapon" not in c and "mkinitcpio" not in c and "HUP" not in c
        assert "HibernateDelaySec=8h\n" in (root / "etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf").read_text()
        assert (root / "etc/fstab").read_text().count("/swapfile") == 1

        # Retrait complet : tout ce que nous avons créé est proprement défait.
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

        # Hook resume préexistant : préservé au retrait.
        pre_mkinitcpio = "MODULES=()\nHOOKS=(base udev encrypt filesystems resume fsck)\n"
        (root / "etc/mkinitcpio.conf").write_text(pre_mkinitcpio)
        run("install")
        calls()
        run("uninstall")
        assert (root / "etc/mkinitcpio.conf").read_text() == pre_mkinitcpio


if __name__ == "__main__":
    test_polkit_policy()
    test_helper()
    test_setup()
    print("PASS sleep-mode helper, polkit policy, and hibernate-setup.sh (validation, install, idempotence, uninstall)")
