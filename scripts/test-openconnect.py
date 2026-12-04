#!/usr/bin/env python3
"""OpenConnect et VPN NetworkManager du panneau VPN : outil root, installation et services QML, sans aucun VPN réel.
openconnect, pkexec, ip, nmcli et notify-send sont factices ; aucun tunnel, aucune route, aucun appel à polkit.
La partie QML exige Quickshell et un compositeur Wayland de banc (docs/DEVELOPMENT.md) ; --setup-only s'en passe.
"""
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
HELPER_PATH = '/usr/local/lib/qs-desktop/openconnect-tunnel'
CERT = 'pin-sha256:' + 'A' * 43 + '='   # sortie de --authenticate : jamais transmise à l'outil root
COOKIE = 'webvpn=0123456789ABCDEF'
# Faux tunnel en arrière-plan : interface créée, SIGINT / SIGTERM notés comme fin propre.
TUNNEL = '''
import os, pathlib, shutil, signal, sys, time
w = pathlib.Path(os.environ['W'])
def stop(sig, _):
    (w / 'oc-stopped').write_text('clean' if sig == signal.SIGINT else f'signal {sig}')
    shutil.rmtree(w / 'net/openconnect0', ignore_errors=True)
    sys.exit(0)
signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
(w / 'net/openconnect0').mkdir(parents=True, exist_ok=True)
while True:
    time.sleep(0.1)
'''


def write_exe(path, body):
    path.write_text('#!/bin/bash\n' + body)
    path.chmod(0o755)


def stop_group(proc):
    try: os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError: pass
    try: proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()


def wait_for(check, timeout=5.0, what='condition'):
    end = time.time() + timeout
    while time.time() < end:
        value = check()
        if value: return value
        time.sleep(0.05)
    raise AssertionError(f'timeout: {what}')


def fake_openconnect(bindir, work):
    # Tunnel : lit le cookie, enregistre ses arguments, passe en arrière-plan (Python, qui garde les arguments dans sa ligne de commande) et
    # écrit le PID ; SIGINT : fin propre notée. --authenticate : mot de passe « good » accepté, « slow » attend.
    write_exe(bindir / 'openconnect', f'''W={shlex.quote(str(work))}
printf '%s\\n' "$@" >> "$W/oc-args"
if [[ " $* " == *" --authenticate "* ]]; then
    read -r password; echo "$password" > "$W/oc-password"
    case "$password" in
        good) echo "This banner mentions an error but is not one" >&2
              gw=vpn; [[ -e $W/oc-gateway ]] && gw=gw1   # portail qui renvoie vers une autre passerelle
              echo "COOKIE='{COOKIE}'"; echo "HOST='192.0.2.1'"; echo "CONNECT_URL='https://$gw.example.org/'"
              echo "FINGERPRINT='{CERT}'"; echo "RESOLVE='$gw.example.org:192.0.2.1'"; exit 0 ;;
        slow) sleep 30; exit 1 ;;
        *) echo "Login failed." >&2; echo "User input required in non-interactive mode" >&2; exit 1 ;;
    esac
fi
read -r cookie; echo "$cookie" > "$W/oc-cookie"
[[ -e $W/oc-127 ]] && exit 127
[[ -e $W/oc-fail ]] && {{ echo "Got inappropriate HTTP CONNECT response: HTTP/1.1 401 Unauthorized" >&2; exit 1; }}
echo "Configured as 10.0.0.2"
for a in "$@"; do [[ $a == --pid-file=* ]] && pidfile=${{a#--pid-file=}}; done
# Python : un `&` de bash ignorerait SIGINT ; arguments repris pour que la ligne de commande porte --pid-file.
W="$W" python3 -c {shlex.quote(TUNNEL)} "$@" </dev/null >/dev/null 2>&1 &
# PID écrit une fois le tunnel prêt (interface créée, signaux pris), comme OpenConnect.
for _ in $(seq 100); do [[ -d $W/net/openconnect0 ]] && break; sleep 0.05; done
echo $! > "$pidfile"
''')


def helper_test(work):
    bindir = work / 'bin'
    bindir.mkdir()
    fake_openconnect(bindir, work)
    # systemctl factice : jamais de vrai service relancé.
    write_exe(bindir / 'systemctl', f'echo "$*" >> {shlex.quote(str(work))}/systemctl.log\n')
    run = work / 'run'
    source = (REPO / 'scripts/openconnect-tunnel.sh').read_text()
    # Chemins système vers le dossier de test ; contrôle du binaire remplacé (le faux openconnect est un script bash) ;
    # celui de la ligne de commande (--pid-file) est gardé.
    exe_check = '[[ ${exe% (deleted)} == "$(command -v openconnect)" ]] || return 1'
    assert exe_check in source
    for old, new in [('PATH=/usr/local/sbin:/usr/local/bin:/usr/bin', f'PATH={bindir}:/usr/local/sbin:/usr/local/bin:/usr/bin'),
                     ('run=/run/qs-openconnect', f'run={run}'), ('/sys/class/net/$iface', f'{work}/net/$iface'),
                     ('allowed=/etc/qs-desktop/openconnect-servers', f'allowed={work}/servers'),
                     (exe_check, 'true')]:
        assert old in source, old
        source = source.replace(old, new)
    helper = work / 'openconnect-tunnel'
    write_exe(helper, source.split('\n', 1)[1])

    def call(*args, stdin=COOKIE + '\n'):
        return subprocess.run([str(helper), *args], input=stdin, capture_output=True, text=True, timeout=20)

    (work / 'servers').write_text('vpn.example.org\n')
    good = ['connect', 'anyconnect', 'https://vpn.example.org/']
    for bad in (['connect'], ['connect', 'ssh', 'https://vpn.example.org/'],
                ['connect', 'anyconnect', 'http://vpn.example.org/'],
                ['connect', 'anyconnect', 'https://vpn.example.org/;reboot'],
                ['connect', 'anyconnect', '--script=/tmp/x'],
                ['connect', 'anyconnect', 'https://vpn.example.org/', 'vpn.example.org 192.0.2.1'],
                # Empreinte venue de l'appelant : refusée (certificat vérifié par le système).
                ['connect', 'anyconnect', 'https://vpn.example.org/', CERT, 'vpn.example.org:192.0.2.1'],
                # Résolution pour un autre hôte que le serveur.
                ['connect', 'anyconnect', 'https://vpn.example.org/', 'evil.example.net:192.0.2.1'],
                ['disconnect', 'extra'], ['status'], []):
        result = call(*bad)
        assert result.returncode == 2, (bad, result)
        assert not (work / 'oc-args').exists(), f'openconnect started with {bad}'
    # Serveur hors de la liste root (aussi sans liste) : refusé.
    result = call('connect', 'anyconnect', 'https://evil.example.net/')
    assert result.returncode == 5 and 'Server not allowed: evil.example.net' in result.stderr, result
    (work / 'servers').rename(work / 'servers.off')
    assert call(*good).returncode == 5
    (work / 'servers.off').rename(work / 'servers')
    assert not (work / 'oc-args').exists()
    assert call('connect', 'anyconnect', 'https://VPN.example.org/').returncode == 0   # hôte sans casse
    call('disconnect', stdin='')
    (work / 'oc-args').unlink()
    assert call(*good).returncode == 0
    args = (work / 'oc-args').read_text().splitlines()
    for expected in ('--protocol=anyconnect', '--cookie-on-stdin', '--interface=openconnect0',
                     '--background', '--syslog', f'--pid-file={run}/pid', '--non-inter', '--', 'https://vpn.example.org/'):
        assert expected in args, expected
    assert not any(a.startswith('--servercert') for a in args), 'certificate must be checked by the system'
    assert args[-2:] == ['--', 'https://vpn.example.org/'], 'server must follow --'
    assert COOKIE not in '\n'.join(args), 'cookie on the command line'
    assert (work / 'oc-cookie').read_text().strip() == COOKIE
    assert not list(run.glob('connect.*')), 'connection log left on disk'
    assert (run / 'pid').exists()
    # Tunnel monté : ZeroTier relancé s'il tourne, sans attendre (liaison directe retentée par le VPN).
    assert (work / 'systemctl.log').read_text().splitlines()[-1] == '--no-block try-restart zerotier-one.service'
    (work / 'systemctl.log').unlink()
    result = call(*good)
    assert result.returncode == 3 and 'Already connected' in result.stderr, result
    result = call('disconnect', stdin='')
    assert result.returncode == 0, result
    assert (work / 'oc-stopped').read_text().strip() == 'clean' and not (run / 'pid').exists(), (work / 'oc-stopped').read_text()
    result = call('disconnect', stdin='')
    assert result.returncode == 0 and 'Not connected' in result.stdout
    # Fichier PID qui désigne un autre processus : jamais tué.
    other = subprocess.Popen(['sleep', '30'])
    try:
        (run / 'pid').write_text(f'{other.pid}\n')
        assert call('disconnect', stdin='').returncode == 0
        assert other.poll() is None, 'unrelated process killed'
    finally:
        other.kill()
    # Interface du tunnel présente sans tunnel reconnu (lancé ailleurs, exécutable remplacé…) : échec visible, rien supprimé
    # (sinon le panneau attendrait la fin d'un tunnel qui ne s'arrête pas).
    other = subprocess.Popen(['sleep', '30'])
    try:
        (work / 'net/openconnect0').mkdir(parents=True)
        (run / 'pid').write_text(f'{other.pid}\n')
        result = call('disconnect', stdin='')
        assert result.returncode == 4 and (run / 'pid').exists() and other.poll() is None, result
    finally:
        other.kill()
        shutil.rmtree(work / 'net/openconnect0')
        (run / 'pid').unlink(missing_ok=True)
    # Sortie fermée pendant la mise en place (rechargement du bureau) : aucun message laissé sur disque.
    proc = subprocess.Popen([str(helper), *good], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    proc.stdout.close()
    proc.stdin.write(COOKIE + '\n')
    proc.stdin.close()
    proc.wait(timeout=20)
    assert not list(run.glob('connect.*')), 'connection log left on disk after a closed pipe'
    assert (run / 'pid').exists() and call('disconnect', stdin='').returncode == 0
    # openconnect introuvable (code 127 de timeout) : échec ordinaire, pas un code de pkexec.
    (work / 'oc-127').touch()
    result = call(*good)
    assert result.returncode == 1, result
    (work / 'oc-127').unlink()
    (work / 'oc-fail').touch()
    (work / 'oc-args').unlink()
    result = call(*good, 'vpn.example.org:192.0.2.1')
    assert result.returncode == 1 and '401 Unauthorized' in result.stdout, result
    assert '--resolve=vpn.example.org:192.0.2.1' in (work / 'oc-args').read_text().splitlines()
    assert not list(run.glob('connect.*'))
    # Tunnel refusé ou déjà monté : ZeroTier laissé tranquille.
    assert not (work / 'systemctl.log').exists(), (work / 'systemctl.log').read_text()
    print('PASS helper: argument checks, allowed servers, system certificate check, cookie on stdin only, background tunnel, '
          'ZeroTier restarted once the tunnel is up, clean disconnect, foreign PID, failure')


def setup_test(work):
    root = work / 'system'
    setup = REPO / 'scripts/openconnect-setup.sh'
    profiles = work / 'setup-profiles.json'
    # Seuls les profils que le panneau accepte (nom, protocole, adresse https, passerelles valides).
    profiles.write_text(json.dumps([
        {'name': 'A', 'server': 'https://VPN.Example.org/admin'}, {'name': 'B', 'server': 'vpn.example.org'},
        {'name': 'C', 'server': 'lab.example.net:8443'}, {'name': 'D', 'server': 'x;y'}, {'name': 'no server'},
        {'server': 'noname.example'}, {'name': 'E', 'server': 'http://evil.example'},
        {'name': 'F', 'server': 'evil2.example', 'protocol': 'ssh'},
        {'name': 'G', 'server': 'portal.example.com', 'protocol': 'gp', 'gateways': ['GW1.example.com']},
        {'name': 'H', 'server': 'badgw.example', 'gateways': ['bad host']},
        {'name': 'U', 'server': 'user5.example', 'user': 5}, {'name': 'FE', 'server': 'fe.example', 'formEntries': ['--script=/x']},
        {'name': 'A', 'server': 'dup.example'}]))
    def call(*args):
        return subprocess.run([str(setup), '--root', str(root), '--profiles', str(profiles), *args],
                              capture_output=True, text=True, timeout=10)
    assert call('--dry-run', 'install').returncode == 0 and not root.exists(), 'dry-run wrote files'
    assert call('install').returncode == 0
    helper = root / HELPER_PATH.lstrip('/')
    policy = root / 'usr/share/polkit-1/actions/org.qs-desktop.openconnect.policy'
    assert helper.read_bytes() == (REPO / 'scripts/openconnect-tunnel.sh').read_bytes() and helper.stat().st_mode & 0o777 == 0o755
    assert policy.stat().st_mode & 0o777 == 0o644
    servers = root / 'etc/qs-desktop/openconnect-servers'
    assert servers.read_text() == 'gw1.example.com\nlab.example.net\nportal.example.com\nvpn.example.org\n' \
        and servers.stat().st_mode & 0o777 == 0o644, servers.read_text()
    again = call('install')
    assert again.returncode == 0 and '+' not in again.stdout, 'second install changed something'
    # Profil ajouté : liste mise à jour à la relance ; profils illisibles : aucun serveur.
    profiles.write_text(json.dumps([{'name': 'A', 'server': 'vpn.example.org'}, {'name': 'B', 'server': 'new.example.com'}]))
    assert call('install').returncode == 0 and servers.read_text() == 'new.example.com\nvpn.example.org\n'
    profiles.write_text('{bad')
    result = call('install')
    assert result.returncode == 0 and 'illisibles' in result.stderr and servers.read_text() == '', result
    profiles.write_text(json.dumps({'x': {'name': 'A', 'server': 'vpn.other.org'}}))   # pas une liste : aucun profil
    assert call('install').returncode == 0 and servers.read_text() == ''
    actions = {a.get('id'): a for a in ET.parse(policy).getroot().iter('action')}
    expected = {'org.qs-desktop.openconnect.connect': ('connect', 'yes'),
                'org.qs-desktop.openconnect.disconnect': ('disconnect', 'yes')}
    assert set(actions) == set(expected)
    for name, (argv1, active) in expected.items():
        notes = {n.get('key'): n.text for n in actions[name].iter('annotate')}
        assert notes['org.freedesktop.policykit.exec.path'] == HELPER_PATH
        assert notes['org.freedesktop.policykit.exec.argv1'] == argv1
        defaults = actions[name].find('defaults')
        assert defaults.findtext('allow_any') == 'no' and defaults.findtext('allow_inactive') == 'no'
        assert defaults.findtext('allow_active') == active
    service = (REPO / 'services/OpenConnect.qml').read_text()
    assert f'"{HELPER_PATH}"' in service, 'service and policy disagree on the helper path'
    # Sans --profiles, hors sudo et pkexec : profils de $HOME (dossier de test respecté).
    home = work / 'setup-home'
    (home / '.config/qs-desktop.local').mkdir(parents=True)
    (home / '.config/qs-desktop.local/openconnect.json').write_text(json.dumps([{'name': 'H', 'server': 'home.example'}]))
    result = subprocess.run([str(setup), '--root', str(root), 'install'], capture_output=True, text=True, timeout=10,
                            env={k: v for k, v in dict(os.environ, HOME=str(home)).items() if k not in ('SUDO_UID', 'PKEXEC_UID')})
    assert result.returncode == 0 and servers.read_text() == 'home.example\n', result
    assert call('uninstall').returncode == 0 and not helper.exists() and not policy.exists() and not servers.parent.exists()
    assert '= rien à retirer' in call('uninstall').stdout
    print('PASS setup: dry-run, idempotence, modes, polkit actions, allowed servers, uninstall')


def qml_test(work, keep_shot):
    stage = work / 'shell'
    for name in ('services', 'config', 'modules'):
        shutil.copytree(REPO / name, stage / name)
    (stage / 'assets').symlink_to(REPO / 'assets', target_is_directory=True)
    shutil.copy2(REPO / 'scripts/tests/openconnect/shell.qml', stage / 'shell.qml')
    shutil.copy2(REPO / 'scripts/tests/openconnect/Network.qml', stage / 'services/Network.qml')
    bindir = work / 'qbin'
    bindir.mkdir()
    run = work / 'qrun'
    run.mkdir()
    fake_helper = bindir / 'openconnect-tunnel'
    service = (stage / 'services/OpenConnect.qml').read_text()
    servers = work / 'etc/servers'   # dossier créé plus tard, comme /etc/qs-desktop par une installation après le démarrage
    for old, new in [(f'"{HELPER_PATH}"', json.dumps(str(fake_helper))), ('/run/qs-openconnect', str(run)),
                     ('"/etc/qs-desktop/openconnect-servers"', json.dumps(str(servers))),
                     # Faux trousseau par son chemin : jamais le vrai secret-tool (plus loin dans PATH), même retiré.
                     ('["secret-tool", "lookup"', f'[{json.dumps(str(bindir / "secret-tool"))}, "lookup"'),
                     ('["secret-tool", "store"', f'[{json.dumps(str(bindir / "secret-tool"))}, "store"')]:
        # pkexec factice par son chemin : jamais le vrai (fenêtre polkit), même retiré.
        service = service.replace('["pkexec", ', f'[{json.dumps(str(bindir / "pkexec"))}, ', 2)
        assert old in service, old
        service = service.replace(old, new)
    (stage / 'services/OpenConnect.qml').write_text(service)
    fake_openconnect(bindir, work)
    W = shlex.quote(str(work))
    # pkexec : refus si « deny » existe (code 126 comme une fenêtre annulée), sinon exécution directe.
    write_exe(bindir / 'pkexec', f'echo "$*" >> {W}/pkexec.log\n[[ -e {W}/deny ]] && exit 126\nexec "$@"\n')
    # Outil root factice : tunnel = processus dont la ligne de commande porte l'adresse du serveur.
    write_exe(fake_helper, f'''case "$1" in
connect) read -r cookie; echo "$cookie" > {W}/helper-cookie; printf '%s\\n' "$@" > {W}/helper-args
         [[ -e {W}/tunnel-fail ]] && {{ echo "Banner line"; echo "Failed to connect to host vpn.example.org"; exit 1; }}
         setsid python3 -c 'import time; time.sleep(300)' "$3" </dev/null >/dev/null 2>&1 &
         echo $! > {shlex.quote(str(run))}/pid
         [[ -e {W}/helper-slow ]] && sleep "$(cat {W}/helper-slow)"; exit 0 ;;
disconnect) kill "$(cat {shlex.quote(str(run))}/pid)"; rm -f {shlex.quote(str(run))}/pid; touch {W}/disconnected ;;
esac
''')
    # nordvpn : jamais le vrai, même en lecture (CLAUDE.md, règle 7) ; « non connecté au compte » masque son onglet.
    write_exe(bindir / 'nordvpn', 'echo "You are not logged in." >&2\nexit 1\n')
    write_exe(bindir / 'ip', 'echo "7: openconnect0    inet 10.0.0.2/32 scope global openconnect0"\n')
    write_exe(bindir / 'notify-send', f"printf '%s\\n' \"$@\" >> {W}/notify.log\n")
    # secret-tool : trousseau factice (un fichier par serveur et utilisateur) ; arguments notés (jamais de mot de passe).
    write_exe(bindir / 'secret-tool', f'''echo "$*" >> {W}/secret.log
key={W}/secret-$(printf '%s' "$*" | sed -E 's/.*server ([^ ]+) user ?([^ ]*).*/\\1_\\2/')
case "$1" in
store) [[ -e {W}/secret-store-fail ]] && {{ cat >/dev/null; exit 1; }}; cat > "$key" ;;   # échec : trousseau verrouillé
lookup) [[ -e {W}/secret-slow ]] && sleep 1; [[ -e $key ]] || exit 1; cat "$key" ;;
esac
''')
    # nmcli : liste lue dans nm-list ; « up » d'un profil sans secret échoue comme NetworkManager.
    (work / 'nm-list').write_text('Wired connection 1:11111111-1111-1111-1111-111111111111:802-3-ethernet:activated\n'
                                 'Office\\: Paris:22222222-2222-2222-2222-222222222222:vpn:\n'
                                 'Home WG:33333333-3333-3333-3333-333333333333:wireguard:activated\n'
                                 'Lab:44444444-4444-4444-4444-444444444444:vpn:\n')
    write_exe(bindir / 'nmcli', f'''echo "$*" >> {W}/nmcli.log
if [[ "$*" == "-t -f NAME,UUID,TYPE,STATE connection show" ]]; then cat {W}/nm-list; exit; fi
if [[ "$1 $2 $3" == "--wait 60 connection" ]]; then
    [[ $6 == 44444444-4444-4444-4444-444444444444 ]] && {{ echo "Error: Connection activation failed: Secrets were required, but not provided." >&2; exit 4; }}
    state=$([[ $4 == up ]] && echo activated)
    sed -i -E "s/^(.*:$6:[a-z0-9-]+):.*/\\1:$state/" {W}/nm-list; exit 0
fi
exit 0
''')
    home = work / 'home'
    (home / '.config/qs-desktop.local').mkdir(parents=True)
    profiles = home / '.config/qs-desktop.local/openconnect.json'
    profiles.write_text(json.dumps([
        {'name': 'Campus', 'server': 'vpn.example.org', 'user': 'alice', 'group': 'Staff',
         'formEntries': ['main:secondary_password=push']},
        {'name': 'Lab', 'server': 'https://lab.example.net/group', 'protocol': 'gp'},
        {'name': 'Admin', 'server': 'https://vpn.example.org/admin'},
        {'name': 'Outside', 'server': 'other.example.com'},
        {'name': 'Campus2', 'server': 'https://vpn.example.org/staff', 'user': 'alice'},   # même entrée du trousseau
        {'name': 'Portal', 'server': 'lab.example.net', 'protocol': 'gp', 'gateways': ['gw2.example.org']},
        {'name': 'Bad protocol', 'server': 'x.example.org', 'protocol': 'ssh'},
        {'name': 'Bad entry', 'server': 'y.example.org', 'formEntries': ['--script=/tmp/x']},
    ]))
    env = dict(os.environ, QS_TEST='1', HOME=str(home), XDG_STATE_HOME=str(work / 'state'), XDG_CACHE_HOME=str(work / 'cache'),
               GIO_USE_VFS='local', GVFS_DISABLE_FUSE='1', LIBGL_ALWAYS_SOFTWARE='1', PATH=f'{bindir}:{os.environ["PATH"]}')
    log = work / 'qml.log'
    with log.open('w') as output:
        proc = subprocess.Popen(['qs', '-p', str(stage)], env=env, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            def ipc(method, *args):
                return subprocess.run(['qs', 'ipc', '--pid', str(proc.pid), 'call', 'test', method, *args],
                                      check=True, capture_output=True, text=True, timeout=10).stdout.strip()
            def snap(): return json.loads(ipc('snapshot'))
            def texts(): return json.loads(ipc('texts'))
            # Rechargement du bureau (fichier QML modifié) : attendu dans le journal, puis service prêt.
            def reload_desktop():
                loaded = log.read_text().count('Configuration Loaded')
                with (stage / 'services/OpenConnect.qml').open('a') as f: f.write('// reload\n')   # contenu modifié
                wait_for(lambda: log.read_text().count('Configuration Loaded') > loaded, timeout=10, what='desktop reloaded')
                def ready():   # réponse vide pendant la recréation du service
                    try: return snap()['ready']
                    except (json.JSONDecodeError, subprocess.CalledProcessError): return False
                wait_for(ready, what='ready after reload')
            for _ in range(100):
                if proc.poll() is not None: raise AssertionError(log.read_text())
                try:
                    if snap()['ready']: break
                except subprocess.CalledProcessError: pass
                time.sleep(0.1)
            s = snap()
            assert s['available'] and s['ready']
            assert [p['name'] for p in s['profiles']] == ['Campus', 'Lab', 'Admin', 'Outside', 'Campus2', 'Portal'], s['profiles']
            assert s['profiles'][1]['protocol'] == 'gp' and s['profiles'][0]['protocol'] == 'anyconnect'
            assert any('profil ignoré' in l for l in log.read_text().splitlines())

            # Liste root créée après le démarrage, dans un dossier absent jusque-là (écrite comme `install` : nouveau fichier) :
            # lue à l'ouverture du panneau.
            assert s['keyring'] and s['allowed'] == [], s
            servers.parent.mkdir()
            (work / 'servers.new').write_text('vpn.example.org\nlab.example.net\n')
            os.replace(work / 'servers.new', servers)
            ipc('setPanel', 'true', 'vpn')
            wait_for(lambda: snap()['allowed'] == ['vpn.example.org', 'lab.example.net'], what='allowed servers read on panel open')
            ipc('setPanel', 'false', '')
            secret = work / 'secret-vpn.example.org_alice'

            # Serveur hors de la liste root : refusé avant le trousseau et le mot de passe ; liste relue à chaud.
            for call in (('start', 'Outside'), ('connect', 'Outside', 'good')):
                ipc(*call)
                s = snap()
                assert s['phase'] == '' and s['askProfile'] == '' and 'other.example.com is not allowed yet' in s['error'], s
            # Passerelle déclarée par le profil mais absente de la liste : refusée aussi avant le mot de passe.
            ipc('start', 'Portal')
            s = snap()
            assert s['phase'] == '' and 'gw2.example.org is not allowed yet' in s['error'], s
            assert not (work / 'secret.log').exists() and not (work / 'oc-args').exists()
            servers.write_text('vpn.example.org\nlab.example.net\nother.example.com\n')
            wait_for(lambda: 'other.example.com' in snap()['allowed'], what='allowed servers reloaded')
            servers.write_text('vpn.example.org\nlab.example.net\n')
            wait_for(lambda: 'other.example.com' not in snap()['allowed'], what='allowed servers reloaded again')

            # Commande qui ne démarre pas (secret-tool retiré) : échec affiché, pas d'étape bloquée.
            (bindir / 'secret-tool').rename(bindir / 'secret-tool.off')
            ipc('start', 'Campus')
            s = wait_for(lambda: (x := snap())['phase'] == '' and x['error'] and x, what='secret-tool missing')
            assert s['error'] == 'secret-tool: could not start', s['error']
            (bindir / 'secret-tool.off').rename(bindir / 'secret-tool')
            # Premier allumage, rien dans le trousseau : mot de passe demandé dans la carte, aucun openconnect lancé.
            ipc('start', 'Campus')
            s = wait_for(lambda: (x := snap())['askProfile'] == 'Campus' and x, what='password asked')
            assert s['askReason'] == '' and s['phase'] == '' and not (work / 'oc-args').exists()

            # Mot de passe saisi refusé : redemandé (« wrong »), notification panneau fermé, rien enregistré ni passé à pkexec.
            ipc('connect', 'Campus', 'wrong')
            s = wait_for(lambda: (x := snap())['phase'] == '' and x['askReason'] and x, what='auth failure')
            assert s['askProfile'] == 'Campus' and s['askReason'] == 'wrong' and s['error'] == '', s
            assert 'password refused' in (work / 'notify.log').read_text()
            assert not secret.exists() and not (work / 'pkexec.log').exists()
            args = (work / 'oc-args').read_text().splitlines()
            for expected in ('--authenticate', '--non-inter', '--passwd-on-stdin', '--protocol=anyconnect', '--user=alice',
                             '--authgroup=Staff', '--form-entry=main:secondary_password=push', '--', 'vpn.example.org'):
                assert expected in args, expected
            assert 'wrong' not in args, 'password on the command line'
            assert (work / 'oc-password').read_text().strip() == 'wrong'

            # Annulation pendant l'attente (validation MFA) : processus arrêté, aucune erreur.
            ipc('setPanel', 'true', 'vpn')
            ipc('connect', 'Campus', 'slow')
            wait_for(lambda: snap()['phase'] == 'auth', what='auth phase')
            ipc('cancel')
            s = wait_for(lambda: (x := snap())['phase'] == '' and x, what='auth cancelled')   # étape gardée jusqu'à la fin du processus
            assert s['error'] == '' and s['working'] == '', s
            wait_for(lambda: subprocess.run(['pgrep', '-f', f'{bindir}/openconnect'], capture_output=True).returncode != 0,
                     what='auth process stopped')

            # Autorisation polkit refusée.
            (work / 'deny').touch()
            ipc('connect', 'Campus', 'good')
            s = wait_for(lambda: (x := snap())['phase'] == '' and x['error'] and x, what='polkit denial')
            assert s['error'] == 'Authorization cancelled', s['error']
            (work / 'deny').unlink()

            # Échec du tunnel : ligne d'échec affichée, pas la bannière.
            (work / 'tunnel-fail').touch()
            ipc('connect', 'Campus', 'good')
            s = wait_for(lambda: (x := snap())['phase'] == '' and x['error'] and x, what='tunnel failure')
            assert s['error'] == 'Failed to connect to host vpn.example.org', s['error']
            (work / 'tunnel-fail').unlink()

            # Connexion : cookie seulement sur l'entrée standard de l'outil, tunnel vu à l'apparition de l'interface.
            ipc('connect', 'Campus', 'good')
            wait_for(lambda: (work / 'helper-args').exists() and snap()['phase'] == 'tunnel', what='tunnel phase')
            helper_args = (work / 'helper-args').read_text().splitlines()
            assert helper_args == ['connect', 'anyconnect', 'https://vpn.example.org/', 'vpn.example.org:192.0.2.1'], helper_args
            assert (work / 'helper-cookie').read_text().strip() == COOKIE
            assert COOKIE not in (work / 'pkexec.log').read_text()
            texts_before = texts()
            assert 'Starting the tunnel…' in texts_before, texts_before
            ipc('setInterfaces', 'lo eth0 openconnect0')
            s = wait_for(lambda: (x := snap())['active'] == 'Campus' and x['address'] and x, what='connected')
            assert s['phase'] == '' and s['connected'] and s['server'] == 'https://vpn.example.org/' and s['address'] == '10.0.0.2'
            assert abs(s['since'] / 1000 - time.time()) < 60
            shown = texts()
            assert 'Connected · 10.0.0.2' in shown and 'Disconnected · lab.example.net' in shown, shown
            # Un seul tunnel : l'autre profil ne peut pas se connecter.
            ipc('connect', 'Lab', 'good')
            assert snap()['phase'] == ''
            if keep_shot: shot(proc, work, 'openconnect-connected', keep_shot)

            # Rechargement du bureau : l'état vient du système (interface, PID), pas de la mémoire du service.
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: not snap()['connected'], what='interface gone')
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['active'] == 'Campus', what='connection found again')

            # Déconnexion sans mot de passe : outil appelé, état « stop » jusqu'à la disparition de l'interface.
            ipc('disconnect')
            wait_for(lambda: (work / 'disconnected').exists(), what='helper disconnect')
            assert snap()['phase'] == 'stop'
            ipc('setInterfaces', 'lo eth0')
            s = wait_for(lambda: (x := snap())['phase'] == '' and not x['connected'] and x, what='disconnected')
            assert s['server'] == '' and s['address'] == '' and s['error'] == ''

            # Mot de passe accepté plus haut : enregistré tel quel (sans fin de ligne), jamais en argument de secret-tool.
            assert secret.read_text() == 'good', secret.read_text()
            assert 'good' not in (work / 'secret.log').read_text()

            # Connexion suivante : mot de passe du trousseau, sans formulaire.
            (work / 'oc-password').unlink()
            ipc('start', 'Campus')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='tunnel from keyring')
            assert (work / 'oc-password').read_text().strip() == 'good' and snap()['askProfile'] == ''
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['active'] == 'Campus', what='connected from keyring')
            ipc('disconnect')
            wait_for(lambda: snap()['phase'] == 'stop', what='stopping')
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: snap()['phase'] == '' and not snap()['connected'], what='disconnected again')

            # Mot de passe changé sur le serveur : celui du trousseau refusé, formulaire rouvert avec la raison ; le nouveau,
            # accepté, remplace l'ancien.
            secret.write_text('old')
            ipc('start', 'Campus')
            s = wait_for(lambda: (x := snap())['askReason'] and x, what='saved password refused')
            assert s['askProfile'] == 'Campus' and s['askReason'] == 'changed' and s['phase'] == '' and s['error'] == '', s
            shown = texts()
            assert any(t.startswith('The saved password was refused') for t in shown) and 'Password for alice' in shown, shown
            if keep_shot: shot(proc, work, 'openconnect-password', keep_shot)
            # Refusé une fois : plus renvoyé au serveur (verrouillage du compte), formulaire rouvert avec la même raison.
            lookups = (work / 'secret.log').read_text().count('lookup ')
            ipc('dismissAsk')
            ipc('start', 'Campus')
            s = wait_for(lambda: (x := snap())['askProfile'] == 'Campus' and x, what='refused password not resent')
            assert s['askReason'] == 'changed' and (work / 'secret.log').read_text().count('lookup ') == lookups, s
            # Même entrée du trousseau (serveur et utilisateur) par un autre profil, puis après un rechargement : pas renvoyé.
            ipc('dismissAsk')
            ipc('start', 'Campus2')
            s = wait_for(lambda: (x := snap())['askProfile'] == 'Campus2' and x, what='refused password, same keyring entry')
            assert s['askReason'] == 'changed' and (work / 'secret.log').read_text().count('lookup ') == lookups, s
            ipc('dismissAsk')
            reload_desktop()
            ipc('start', 'Campus')
            s = wait_for(lambda: (x := snap())['askProfile'] == 'Campus' and x, what='refused password after reload')
            assert s['askReason'] == 'changed' and (work / 'secret.log').read_text().count('lookup ') == lookups, s
            ipc('dismissAsk')
            # Nouveau mot de passe accepté mais pas enregistré (trousseau verrouillé, fenêtre fermée) : refus gardé, l'ancien
            # resté dans le trousseau n'est jamais renvoyé.
            (work / 'secret-store-fail').touch()
            ipc('connect', 'Campus', 'good')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='tunnel, password not saved')
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['active'] == 'Campus' and snap()['phase'] == '', what='connected')
            ipc('disconnect')
            wait_for(lambda: snap()['phase'] == 'stop', what='stopping')
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: snap()['phase'] == '' and not snap()['connected'], what='disconnected')
            assert secret.read_text() == 'old'
            ipc('start', 'Campus')
            s = wait_for(lambda: (x := snap())['askProfile'] == 'Campus' and x, what='refusal kept when not saved')
            assert s['askReason'] == 'changed' and (work / 'secret.log').read_text().count('lookup ') == lookups, s
            ipc('dismissAsk')
            (work / 'secret-store-fail').unlink()
            ipc('connect', 'Campus', 'good')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='tunnel with new password')
            wait_for(lambda: secret.read_text() == 'good', what='new password saved')
            state = next((work / 'state').rglob('openconnect.json'))
            wait_for(lambda: json.loads(state.read_text())['refused'] == [], what='refusal forgotten once accepted')
            assert snap()['askProfile'] == ''
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['active'] == 'Campus', what='connected with new password')
            ipc('disconnect')
            wait_for(lambda: snap()['phase'] == 'stop', what='stopping')
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: snap()['phase'] == '' and not snap()['connected'], what='disconnected')

            # Interface vue avant la fin de l'outil : aucun délai d'attente relancé. Sinon, tunnel tombé seul peu après
            # (réseau perdu) et reconnexion dont l'outil est plus lent (fenêtre polkit) : échec annoncé à tort.
            (work / 'helper-slow').write_text('1')
            ipc('start', 'Campus')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='slow helper')
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['phase'] == '' and snap()['connected'], what='connected before the helper ends')
            time.sleep(1.5)
            ipc('setInterfaces', 'lo eth0')   # tunnel tombé seul
            wait_for(lambda: not snap()['connected'], what='tunnel dropped')
            (work / 'helper-slow').write_text('12')
            ipc('start', 'Campus')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='slower helper')
            time.sleep(10)
            s = snap()
            assert s['phase'] == 'tunnel' and s['error'] == '', s
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['phase'] == '' and snap()['connected'], what='connected')
            (work / 'helper-slow').unlink()
            wait_for(lambda: subprocess.run(['pgrep', '-f', str(fake_helper)], capture_output=True).returncode != 0,
                     timeout=15, what='slow helper ended')
            ipc('disconnect')
            wait_for(lambda: snap()['phase'] == 'stop', what='stopping')
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: snap()['phase'] == '' and not snap()['connected'], what='disconnected')

            # Portail qui renvoie vers une passerelle hors de la liste : refus clair avant pkexec (l'outil root refuserait après
            # la validation MFA) ; passerelle ajoutée à la liste : tunnel vers elle.
            (work / 'oc-gateway').touch()
            pkexec_calls = (work / 'pkexec.log').read_text().count('\n')
            ipc('start', 'Campus')
            s = wait_for(lambda: (x := snap())['phase'] == '' and x['error'] and x, what='gateway refused')
            assert s['error'].startswith('Gateway gw1.example.org is not allowed'), s['error']
            assert (work / 'pkexec.log').read_text().count('\n') == pkexec_calls
            servers.write_text('vpn.example.org\nlab.example.net\ngw1.example.org\n')
            wait_for(lambda: 'gw1.example.org' in snap()['allowed'], what='gateway allowed')
            ipc('start', 'Campus')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='tunnel to the gateway')
            assert (work / 'helper-args').read_text().splitlines()[2] == 'https://gw1.example.org/'
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['active'] == 'Campus' and snap()['phase'] == '', what='connected through the gateway')
            # Déconnexion qui ne démarre pas (pkexec retiré), panneau fermé : erreur, pas d'échec de connexion annoncé.
            ipc('setPanel', 'false', '')
            notes = (work / 'notify.log').read_text()
            (bindir / 'pkexec').rename(bindir / 'pkexec.off')
            ipc('disconnect')
            s = wait_for(lambda: (x := snap())['phase'] == '' and x['error'] and x, what='disconnect could not start')
            assert s['error'] == 'pkexec: could not start' and (work / 'notify.log').read_text() == notes, s
            (bindir / 'pkexec.off').rename(bindir / 'pkexec')
            ipc('disconnect')
            wait_for(lambda: snap()['phase'] == 'stop', what='stopping')
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: snap()['phase'] == '' and not snap()['connected'], what='disconnected')
            (work / 'oc-gateway').unlink()
            servers.write_text('vpn.example.org\nlab.example.net\n')

            # Interrupteur de la carte sans mot de passe enregistré : champ de la carte ouvert, sans raison.
            secret.unlink()
            ipc('toggle', '0')
            wait_for(lambda: snap()['askProfile'] == 'Campus', what='form from switch')
            shown = texts()
            assert 'Password for alice' in shown and 'Connect' in shown and snap()['askReason'] == '', shown

            # Formulaire refermé : texte effacé (pas de mot de passe resté dans un champ masqué).
            ipc('setField', 'typed-secret')
            ipc('toggle', '0')
            wait_for(lambda: snap()['askProfile'] == '', what='form closed by switch')
            ipc('toggle', '0')
            wait_for(lambda: snap()['askProfile'] == 'Campus', what='form reopened')
            assert ipc('fieldText') == '', ipc('fieldText')

            # Un autre profil lancé par le trousseau : le formulaire ouvert se ferme (sa saisie serait ignorée).
            lab_secret = work / 'secret-lab.example.net_'
            lab_secret.write_text('good')
            ipc('start', 'Lab')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='Lab tunnel')
            assert snap()['askProfile'] == '', snap()

            # Deux profils sur le même hôte : le profil lancé est celui marqué connecté, même après un rechargement.
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['active'] == 'Lab', what='Lab connected (gateway redirect: other host)')
            ipc('disconnect')
            wait_for(lambda: snap()['phase'] == 'stop', what='stopping Lab')
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: snap()['phase'] == '' and not snap()['connected'], what='Lab disconnected')
            ipc('connect', 'Admin', 'good')
            wait_for(lambda: snap()['phase'] == 'tunnel', what='Admin tunnel')
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['connected'] and snap()['server'] != '', what='Admin connected')
            assert snap()['active'] == 'Admin', snap()['active']
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: not snap()['connected'], what='interface gone')
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['connected'] and snap()['server'] != '', what='Admin found again')
            assert snap()['active'] == 'Admin', snap()['active']
            # Rechargement du bureau, tunnel monté : profil retrouvé (état local), pas l'autre profil du même hôte.
            reload_desktop()
            ipc('setInterfaces', 'lo eth0 openconnect0')
            wait_for(lambda: snap()['connected'] and snap()['server'] != '', what='Admin after reload')
            assert snap()['active'] == 'Admin', snap()['active']
            ipc('disconnect')
            wait_for(lambda: snap()['phase'] == 'stop', what='stopping Admin')
            ipc('setInterfaces', 'lo eth0')
            wait_for(lambda: snap()['phase'] == '' and not snap()['connected'], what='Admin disconnected')

            # Annulation pendant la lecture du trousseau, puis un autre profil : jamais le mot de passe du premier ailleurs.
            lab_secret.unlink()
            secret.write_text('good')
            (work / 'oc-password').unlink(missing_ok=True)
            (work / 'secret-slow').touch()
            ipc('start', 'Campus')
            wait_for(lambda: snap()['phase'] == 'auth', what='keyring lookup')
            ipc('cancel')
            ipc('start', 'Lab')
            time.sleep(1.5)
            (work / 'secret-slow').unlink()
            assert not (work / 'oc-password').exists(), 'saved password of Campus sent for Lab'
            if snap()['askProfile'] != 'Lab':
                ipc('start', 'Lab')   # clic ignoré tant que l'ancienne lecture finissait
            wait_for(lambda: snap()['askProfile'] == 'Lab' and snap()['phase'] == '', what='Lab asks its own password')
            ipc('dismissAsk')

            # Profils relus à chaud.
            profiles.write_text(json.dumps([{'name': 'Other', 'server': 'other.example.org'}]))
            wait_for(lambda: [p['name'] for p in snap()['profiles']] == ['Other'], what='profiles reloaded')

            # NetworkManager : profils VPN et WireGuard seulement, noms désescapés, actions et erreur de secret.
            s = wait_for(lambda: (x := snap())['nmPresent'] and x, what='nm profiles')
            assert [(p['name'], p['type'], p['state']) for p in s['nm']] == [
                ('Home WG', 'wireguard', 'activated'), ('Lab', 'vpn', ''), ('Office: Paris', 'vpn', '')], s['nm']
            assert s['nmActive'] == 1
            ipc('setPanel', 'true', 'vpn')
            ipc('nmSet', '22222222-2222-2222-2222-222222222222', 'true')
            wait_for(lambda: snap()['nmActive'] == 2, what='nm up')
            assert '--wait 60 connection up uuid 22222222-2222-2222-2222-222222222222' in (work / 'nmcli.log').read_text()
            ipc('nmSet', '44444444-4444-4444-4444-444444444444', 'true')
            s = wait_for(lambda: (x := snap())['nmError'] and not x['nmBusy'] and x, what='nm secret error')
            assert 'Secrets were required' in s['nmError'], s['nmError']
            time.sleep(0.3)
            shown = texts()
            assert 'NetworkManager connections · 2 active' in shown and 'Office: Paris' in shown, shown
            if keep_shot: shot(proc, work, 'nm-vpn', keep_shot)
            if keep_shot:
                ipc('openPanel')
                shot(proc, work, 'vpn-panel', keep_shot)
            ipc('nmSet', '33333333-3333-3333-3333-333333333333', 'false')
            wait_for(lambda: snap()['nmActive'] == 1, what='nm down')
            ipc('setPanel', 'false', '')
            wait_for(lambda: snap()['nmError'] == '', what='error cleared on close')

            # Écarts admis : Quickshell compilé contre une autre version de Qt (paquet à recompiler, hors du dépôt) ; le faux
            # secret-tool retiré exprès.
            issues = [l for l in log.read_text().splitlines() if ('WARN' in l or 'ERROR' in l)
                      and 'profil ignoré' not in l and 'without rebuilding the package' not in l
                      and 'mot de passe non enregistré dans le trousseau' not in l   # échec voulu (secret-store-fail)
                      and not ('Process failed to start' in l and (f'"{bindir}/secret-tool", "lookup"' in l
                                                                   or f'"{bindir}/pkexec", ' in l))]
            assert not issues, '\n'.join(issues)
            print('PASS qml: profiles, allowed servers (read on panel open, gateway), keyring (ask, save, reuse, changed password '
                  'not resent, also after reload and for the same entry), command missing, auth failure, cancel, polkit denial, '
                  'tunnel failure, connect, slow helper, reload, disconnect (also when it cannot start), form, NetworkManager')
        finally:
            stop_group(proc)
            subprocess.run(['pkill', '-f', "import time; time.sleep(300)"], capture_output=True)


def shot(proc, work, name, directory):
    # Capture de la fenêtre du banc (grim sur la sortie du compositeur de banc).
    time.sleep(0.4)
    directory.mkdir(parents=True, exist_ok=True)
    subprocess.run(['grim', str(directory / f'{name}.png')], check=True, timeout=10)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--setup-only', action='store_true', help='helper and installation tests only (no Wayland)')
    parser.add_argument('--shots', type=Path, help='save captures of the tab in this directory (bench compositor)')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='qs-openconnect-test-') as tmp:
        work = Path(tmp)
        (work / 'helper').mkdir()
        helper_test(work / 'helper')
        setup_test(work)
        if not args.setup_only:
            (work / 'qml').mkdir()
            qml_test(work / 'qml', args.shots)
