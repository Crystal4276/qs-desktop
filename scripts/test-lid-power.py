#!/usr/bin/env python3
"""Règle udev de revérification du capot au débranchement secteur et action batterie critique UPower : test isolé."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

REPO = Path(__file__).resolve().parent.parent
LID_CONF = 'dotfiles/logind/60-qs-desktop-lid.conf'
LID_RULE = 'dotfiles/udev/60-qs-desktop-lid-ac.rules'
UPOWER_CONF = 'dotfiles/upower/60-qs-desktop-critical.conf'

subprocess.run(['udevadm', 'verify', str(REPO / LID_RULE)], check=True, capture_output=True)

with tempfile.TemporaryDirectory(prefix='qs-lid-power-test-') as tmp:
    root = Path(tmp)
    (root / 'scripts').mkdir()
    (root / 'bin').mkdir()
    for folder in ('dotfiles/logind', 'dotfiles/udev', 'dotfiles/upower'):
        shutil.copytree(REPO / folder, root / folder)
    t_lid = root / 'logind.conf.d/60-qs-desktop-lid.conf'
    t_rule = root / 'rules.d/60-qs-desktop-lid-ac.rules'
    t_upower = root / 'UPower.conf.d/60-qs-desktop-critical.conf'

    source = (REPO / 'scripts/system-setup.sh').read_text()
    source = source.replace('/var/lib/qs-desktop/system-setup', str(root / 'state'))
    source = source.replace('/etc/systemd/logind.conf.d/60-qs-desktop-lid.conf', str(t_lid))
    source = source.replace('/etc/udev/rules.d/60-qs-desktop-lid-ac.rules', str(t_rule))
    source = source.replace('/etc/UPower/UPower.conf.d/60-qs-desktop-critical.conf', str(t_upower))
    helper = root / 'scripts/system-setup.sh'
    helper.write_text(source)

    for name, body in {
        'sudo': 'echo "sudo $*" >> "$TEST_ROOT/calls"\nexec env "$@"',
        'udevadm': 'echo "udevadm $*" >> "$TEST_ROOT/calls"',
        'systemctl': 'echo "systemctl $*" >> "$TEST_ROOT/calls"\n[[ "$1" == is-active ]] && exit 0\nexit 0',
        'install': 'args=()\nwhile (( $# )); do case "$1" in -o|-g) shift 2;; *) args+=("$1"); shift;; esac; done\n'
                   'exec /usr/bin/install "${args[@]}"',
    }.items():
        file = root / 'bin' / name
        file.write_text('#!/bin/bash\n' + body + '\n')
        file.chmod(0o755)

    env = dict(os.environ, TEST_ROOT=tmp, PATH=str(root / 'bin') + ':' + os.environ['PATH'])

    def run(*args):
        result = subprocess.run(['bash', str(helper), *args], env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr

    def calls():
        text = (root / 'calls').read_text() if (root / 'calls').exists() else ''
        (root / 'calls').unlink(missing_ok=True)
        return text

    # Dry-run : aucune écriture ni appel sudo.
    run('--dry-run', 'lid')
    run('--dry-run', 'upower-critical')
    c = calls()
    assert 'sudo ' not in c and not t_lid.exists() and not t_rule.exists() and not t_upower.exists()

    # Installation : fichiers copiés, logind/udev/upower relus.
    run('lid')
    c = calls()
    assert t_lid.read_text() == (REPO / LID_CONF).read_text()
    assert t_rule.read_text() == (REPO / LID_RULE).read_text()
    assert 'systemctl kill -s HUP systemd-logind.service' in c
    assert 'udevadm control --reload' in c

    run('upower-critical')
    c = calls()
    assert t_upower.read_text() == (REPO / UPOWER_CONF).read_text()
    assert 'systemctl restart upower.service' in c

    # Idempotence : second passage sans rechargement.
    run('lid')
    run('upower-critical')
    c = calls()
    assert 'udevadm' not in c and 'kill -s HUP' not in c and 'restart upower.service' not in c

    # Retrait complet : fichiers supprimés, services rechargés.
    run('uninstall')
    c = calls()
    assert not t_lid.exists() and not t_rule.exists() and not t_upower.exists()
    assert 'udevadm control --reload' in c
    assert 'systemctl kill -s HUP systemd-logind.service' in c
    assert 'systemctl restart upower.service' in c

print('PASS capot/secteur (udev + logind) et batterie critique (UPower) : syntaxe, simulation, installation, idempotence, retrait')
