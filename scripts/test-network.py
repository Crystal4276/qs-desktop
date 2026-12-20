#!/usr/bin/env python3
"""Portails captifs : installation réversible et service QML avec backend factice.
Le test QML exige Quickshell et un compositeur Wayland de banc (voir DEVELOPMENT.md).
Aucune connexion réelle ni action VPN ; les lancements et nmcli sont factices.
"""
import configparser
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import signal
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / 'scripts') not in sys.path:
    sys.path.insert(0, str(REPO / 'scripts'))
from tests.bench import assert_clean_log, install_stubs, isolated_env, start_quickshell, stop_proc_group, unmount_portal_doc
SETUP = REPO / 'scripts/network-setup.sh'
CONF = Path('etc/NetworkManager/conf.d/90-qs-desktop-connectivity.conf')


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=10, **kwargs).stdout.strip()


def stop_group(proc):
    try: os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError: pass
    try: proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()


def installation_test(work):
    root = work / 'system'
    def setup(*args):
        return run(str(SETUP), '--root', str(root), *args)
    setup('--dry-run', 'install')
    assert not root.exists(), 'dry-run wrote files'
    target = root / CONF
    target.parent.mkdir(parents=True)
    original = b'[connectivity]\nuri=http://original.example/check\n'
    target.write_bytes(original)
    target.chmod(0o640)
    setup('install')
    expected = (REPO / 'dotfiles/NetworkManager/conf.d' / CONF.name).read_bytes()
    assert target.read_bytes() == expected
    setup('install')
    assert (root / 'var/lib/qs-desktop/network-setup/original').read_bytes() == original
    setup('--dry-run', 'uninstall')
    assert target.read_bytes() == expected
    target.write_text('# local edit\n')
    setup('uninstall')
    assert target.read_bytes() == original and target.stat().st_mode & 0o777 == 0o640
    assert next(target.parent.glob('*.before-restore-*')).read_text() == '# local edit\n'
    target.unlink()
    setup('install')
    setup('uninstall')
    assert not target.exists()
    setup('install')
    assert target.read_bytes() == expected
    setup('uninstall')
    state = root / 'var/lib/qs-desktop/network-setup'
    state.mkdir(parents=True)
    result = subprocess.run([str(SETUP), '--root', str(root), 'install'], capture_output=True)
    assert result.returncode != 0 and not target.exists(), 'partial backup must refuse installation'
    parser = configparser.ConfigParser()
    parser.read_string(expected.decode())
    url = re.search(r'captivePortalUrl: "([^"]+)"', (REPO / 'services/Network.qml').read_text())[1]
    assert url == parser['connectivity']['uri'] and url.startswith('http://')
    assert parser['connectivity']['response'] == ''
    print('PASS installation: dry-run, idempotence, backup, restore, local edits, partial state, shared URL')


def concurrent_installation_test(work):
    # Hold the first install just before it creates its backup, then start a second invocation.
    # The old script lets both enter this section and the second overwrites the original backup.
    for existing in (True, False):
        sync = work / ('race-existing' if existing else 'race-new')
        system = sync / 'system'
        bindir = sync / 'bin'
        bindir.mkdir(parents=True)
        target = system / CONF
        target.parent.mkdir(parents=True)
        original = b'original-settings\n'
        if existing: target.write_bytes(original)
        real_install = shlex.quote(shutil.which('install'))
        real_flock = shlex.quote(shutil.which('flock'))
        (bindir / 'install').write_text('''#!/bin/bash
if [[ $1 == -d && ${@: -1} == */network-setup ]]; then
    touch "$SYNC/$SIDE.wait"
    while [[ ! -f $SYNC/$SIDE.go ]]; do sleep 0.01; done
fi
exec ''' + real_install + ' "$@"\n')
        (bindir / 'flock').write_text('#!/bin/bash\ntouch "$SYNC/$SIDE.lockwait"\nexec ' + real_flock + ' "$@"\n')
        for stub in bindir.iterdir(): stub.chmod(0o755)
        processes = []
        def start(side):
            proc = subprocess.Popen([str(SETUP), '--root', str(system), 'install'], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=True,
                                    env=dict(os.environ, SYNC=str(sync), SIDE=side,
                                             PATH=str(bindir) + ':' + os.environ['PATH']))
            processes.append(proc)
            return proc
        def await_marker(*names):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if any((sync / name).exists() for name in names): return
                time.sleep(0.01)
            raise AssertionError('No synchronization marker: ' + str(names))
        try:
            first = start('a'); await_marker('a.wait')
            second = start('b'); await_marker('b.wait', 'b.lockwait')
            (sync / 'a.go').touch()
            output = first.communicate(timeout=5)
            assert first.returncode == 0, output
            (sync / 'b.go').touch()
            output = second.communicate(timeout=5)
            assert second.returncode == 0, output
            run(str(SETUP), '--root', str(system), 'uninstall')
            if existing: assert target.read_bytes() == original, 'concurrent installs overwrote the original backup'
            else: assert not target.exists(), 'concurrent installs saved the managed file as the original'
        finally:
            for proc in processes:
                stop_group(proc)
    print('PASS concurrent installs: original restored / new file removed')


def form_test(ipc, nmcli_log, notify_log, work):
    """Formulaires du panneau réseau : réseau entreprise et réseau WPA. Création sans secret sur la ligne de commande (sortie de
    `nmcli` traduite), TTLS sans domaine refusé, profil d'un nouveau réseau supprimé après un échec, saisie reprise, mot de passe
    enregistré refusé hors panneau (vraie liste surveillée) ou au clic (« expiré »), profil existant gardé, panneau fermé ou en
    aperçu, annulation (de la seule connexion suivie), autre connexion demandée, deux créations rapprochées, garde-fou, réseau
    disparu, échec de `nmcli`."""
    def form(): return json.loads(ipc('form'))
    def calls(): return json.loads(ipc('calls'))
    def settle(seconds=0.1): time.sleep(seconds)
    def fill(**values): ipc('fill', json.dumps({PLACEHOLDERS[k]: v for k, v in values.items()}))
    def new_calls(before): return calls()[len(before):]
    def notified(): return notify_log.read_text().splitlines() if notify_log.exists() else []
    def invocations(): return [line.split('\x1f') for line in nmcli_log.read_text().splitlines()] if nmcli_log.exists() else []
    def added(): return [inv[inv.index('connection.uuid') + 1] for inv in invocations() if inv[1] == 'add']
    def deleted(): return [inv[-1] for inv in invocations() if inv[1] == 'delete']
    def profile(name, uuid, method='ttls', identity='alice@campus.example'):
        ipc('profile', name, uuid, json.dumps({'802-1x': {'eap': [method], 'identity': identity, 'phase2-auth': 'pap'},
                                               'connection': {'autoconnect': False}}))
        settle()
    created_args = ['connection', 'add', 'type', 'wifi', 'con-name', 'Campus', 'ssid', 'Campus', 'connection.autoconnect', 'no',
                    'wifi-sec.key-mgmt', 'wpa-eap', '802-1x.eap', 'ttls', '802-1x.phase2-auth', 'pap',
                    '802-1x.identity', 'alice@campus.example', '802-1x.auth-timeout', '10', '802-1x.system-ca-certs', 'yes',
                    '802-1x.domain-suffix-match', 'radius.campus.example']
    def without_uuid(inv):
        i = inv.index('connection.uuid')
        return inv[:i] + inv[i + 2:]

    ipc('panels', 'false', '0')   # faux panneaux du test du portail : seul le vrai panneau compte ici
    ipc('openForm', 'enterprise'); settle()
    f = form()
    assert f['title'] == ['Sign in to Campus'] and f['passwordFor'] == 'Campus', f
    assert all(f[k]['visible'] for k in ('username', 'password', 'domain')) and f['tabs'] == {'visible': True, 'current': 'peap'}, f
    assert f['connect'] == {'visible': True, 'enabled': False} and not f['holdOpen'], f
    # Identifiant manquant : ni Entrée ni bouton. TTLS sans domaine : refusé (PAP en clair vers un faux point d'accès).
    fill(password='pa ss'); ipc('enter', 'Password'); ipc('click', 'Connect'); settle()
    f = form()
    assert f['passwordFor'] == 'Campus' and f['holdOpen'] and not f['connect']['enabled'] and not invocations(), f
    fill(username=' alice@campus.example '); ipc('pick', 'ttls'); settle()
    f = form()
    assert not f['connect']['enabled'] and f['domain']['placeholder'] == 'Server domain (required with TTLS)', f
    ipc('enter', 'Password'); settle()
    assert form()['passwordFor'] == 'Campus' and not invocations()
    fill(domain=' radius.campus.example '); settle()
    assert form()['connect']['enabled']
    ipc('capturePanel', str(work / 'enterprise-form.png')); settle()
    ipc('click', 'Connect'); settle(0.5)
    f = form()
    # Connexion en cours : le panneau n'est pas retenu (il garderait le clavier) ; l'échec sera notifié puis montré.
    assert f['passwordFor'] == '' and f['signingIn'] and not f['holdOpen'] and f['failText'] == '', f
    # Sortie de `nmcli` traduite (« ajoutée avec succès ») : l'UUID vient de la commande, pas de sa sortie.
    assert [without_uuid(inv) for inv in invocations()] == [created_args], invocations()
    uuid = added()[0]
    assert calls() == [], 'nothing written before the profile appears'
    profile('enterprise', uuid)
    assert calls() == [['write', {'802-1x': {'password': 'pa ss'}}], ['connect', uuid]], calls()

    # Refus : profil créé supprimé (mot de passe jamais gardé), formulaire rouge avec ce qui avait été saisi.
    before = calls()
    ipc('fail', 'enterprise', 'NoSecrets', 'false'); settle()
    assert new_calls(before) == [['forget', uuid]], calls()
    f = form()
    assert f['title'] == ['Wrong username or password for Campus'] and not f['signingIn'] and f['failText'] == '', f
    assert f['username'] == {'visible': True, 'text': 'alice@campus.example', 'error': True}, f
    assert f['password']['text'] == '' and f['password']['error'], f
    assert f['tabs'] == {'visible': True, 'current': 'ttls'} and f['domain']['text'] == 'radius.campus.example', f
    ipc('capturePanel', str(work / 'enterprise-refused.png')); settle()

    # Nouvelle saisie : profil recréé ; connecté, il reçoit la connexion automatique.
    fill(password='good'); ipc('enter', 'Password'); settle(0.5)
    uuid = added()[-1]
    before = calls()
    profile('enterprise', uuid)
    ipc('setState', 'enterprise', 'Connected'); settle()
    assert new_calls(before) == [['write', {'802-1x': {'password': 'good'}}], ['connect', uuid],
                                 ['write', {'connection': {'autoconnect': True}}]], calls()
    assert not form()['signingIn'] and notified() == [], 'no notification while the panel is pinned'
    ipc('setState', 'enterprise', 'Disconnected'); settle()

    # Mot de passe enregistré refusé hors panneau (renouvelé par l'établissement), par la vraie liste surveillée : notification
    # panneau fermé, formulaire rouge à l'ouverture, rien d'effacé ; autre cause hors panneau (réseau perdu) : rien.
    ipc('closePanel'); ipc('destroyPanel'); ipc('list', 'enterprise'); settle()
    before = calls()
    ipc('emitFail', 'enterprise', 'WifiNetworkLost'); settle()
    assert notified() == [] and not form_pending(ipc)
    ipc('emitFail', 'enterprise', 'NoSecrets'); settle()
    assert new_calls(before) == [] and notified() == ['--app-name=Wi-Fi', '--icon=network-wireless-offline', '--',
        'Campus refused the saved password: it may have expired', 'Open the Network panel to enter the new one.'], notified()
    # Connecté depuis (autre moyen) : l'échec en attente est dépassé, rien à montrer. (Réseau du portail retiré : une carte
    # n'a qu'un réseau connecté.)
    ipc('configure', json.dumps({'joined': False})); ipc('setState', 'enterprise', 'Connected'); settle()
    assert not form_pending(ipc)
    ipc('setState', 'enterprise', 'Disconnected'); ipc('configure', json.dumps({'joined': True}))
    ipc('emitFail', 'enterprise', 'NoSecrets'); settle()
    assert form_pending(ipc)
    ipc('list', ''); ipc('reopenPanel'); settle()
    f = form()
    assert f['title'] == ['Sign in to Campus'] and not f['password']['error'], f
    assert f['failText'] == 'Campus refused the saved password: it may have expired', f
    assert f['username']['text'] == 'alice@campus.example' and not f['tabs']['visible'] and not f['domain']['visible'], f
    notify_log.unlink()

    # Réseau enregistré cliqué puis refusé (rien de tapé) : mot de passe enregistré refusé, « expiré » ; identifiant repris.
    before = calls()
    ipc('openForm', 'enterprise'); settle()
    f = form()   # formulaire d'échec affiché, réseau recliqué : refermé, panneau non retenu
    assert f['passwordFor'] == '' and f['signingIn'] and not f['holdOpen'], f
    ipc('fail', 'enterprise', 'NoSecrets', 'false'); settle()
    assert new_calls(before) == [['connect', uuid]], calls()
    f = form()
    assert f['title'] == ['Sign in to Campus'] and f['username']['text'] == 'alice@campus.example', f
    assert f['failText'] == 'Campus refused the saved password: it may have expired', f
    # Échec hors panneau du même réseau, formulaire déjà ouvert et mot de passe commencé : vidé, message mis à jour.
    fill(password='partial'); ipc('background', 'enterprise', 'NoSecrets'); settle()
    f = form()
    assert f['password']['text'] == '' and f['failText'] == 'Campus refused the saved password: it may have expired', f

    # Nouveau mot de passe, échec de signal : rien d'effacé (il est peut-être bon), message.
    before = calls()
    fill(username='alice', password='new'); ipc('click', 'Connect'); settle()
    ipc('fail', 'enterprise', 'WifiClientFailed', 'false'); settle()
    assert new_calls(before) == [['write', {'802-1x': {'identity': 'alice', 'password': 'new', 'password-flags': 0}}],
                                 ['connect', uuid]], calls()
    f = form()
    assert f['title'] == ['Sign in to Campus'] and f['username']['text'] == 'alice', f
    assert f['failText'] == 'Could not connect to Campus — weak signal or wrong username or password', f

    # Refusé : profil existant gardé avec ce mot de passe (l'ancien est déjà remplacé) ; l'échec de la connexion automatique qui
    # suit est signalé, pas ignoré.
    before = calls()
    fill(password='wrong'); ipc('enter', 'Password'); settle()
    ipc('fail', 'enterprise', 'NoSecrets', 'false'); settle()
    assert len(new_calls(before)) == 2 and form()['title'] == ['Wrong username or password for Campus'], calls()
    ipc('background', 'enterprise', 'NoSecrets'); settle()
    assert form()['failText'] == 'Campus refused the saved password: it may have expired', form()
    # Réseau du formulaire connecté entre-temps : formulaire et message refermés ; puis un nouvel échec le rouvre.
    ipc('setState', 'enterprise', 'Connected'); settle()
    f = form()
    assert f['passwordFor'] == '' and f['failText'] == '', f
    ipc('setState', 'enterprise', 'Disconnected'); ipc('openForm', 'enterprise'); settle()
    ipc('fail', 'enterprise', 'NoSecrets', 'false'); settle()
    assert form()['passwordFor'] == 'Campus', form()

    # Panneau fermé, puis simple aperçu au survol pendant la connexion (état avant le signal) : notification, l'aperçu ne
    # consomme pas l'échec ; montré une fois le panneau épinglé.
    fill(password='again'); ipc('enter', 'Password'); settle()
    ipc('closePanel'); settle(); ipc('previewPanel'); settle()
    before = calls()
    ipc('fail', 'enterprise', 'NoSecrets', 'true'); settle(1.2)
    assert new_calls(before) == [], calls()
    assert notified()[3:] == ['Wrong username or password for Campus', 'Open the Network panel to try again.'], notified()
    f = form()
    assert f['passwordFor'] == '' and f['failurePending'], f
    ipc('closePanel'); settle(); ipc('reopenPanel'); settle()
    f = form()
    assert f['title'] == ['Wrong username or password for Campus'] and f['username']['text'] == 'alice', f
    notify_log.unlink()

    # Annulation : rien à montrer (profil existant gardé).
    fill(password='x'); ipc('enter', 'Password'); settle()
    before = calls()
    ipc('cancel'); ipc('setState', 'enterprise', 'Disconnected'); settle(1.2)
    assert new_calls(before) == [], calls()
    f = form()
    assert f['passwordFor'] == '' and f['failText'] == '' and not f['signingIn'], f

    # Retour à « Disconnected » sans échec traduit : message après une seconde, mot de passe (non saisi) gardé.
    before = calls()
    ipc('openForm', 'enterprise'); settle()
    ipc('setState', 'enterprise', 'Disconnected'); settle(0.3)
    assert form()['signingIn'] and form()['passwordFor'] == ''
    settle(1.0)
    f = form()
    assert not f['signingIn'] and f['passwordFor'] == 'Campus' and f['failText'].startswith('Could not connect to Campus —'), f
    assert new_calls(before) == [['connect', uuid]], calls()

    # Autre connexion demandée pendant la tentative (réseau WPA) : abandon sans message.
    fill(password='y'); ipc('enter', 'Password'); settle()
    ipc('openForm', 'personal'); settle(); fill(password='wpa key'); before = calls(); ipc('click', 'Connect'); settle()
    assert new_calls(before) == [['psk', 'wpa key']], calls()
    ipc('setState', 'enterprise', 'Disconnected'); settle(1.2)
    f = form()
    assert not f['signingIn'] and f['failText'] == '' and f['passwordFor'] == '' and not f['failurePending'], f
    ipc('setState', 'personal', 'Connected'); ipc('setState', 'personal', 'Disconnected'); settle()

    # Réseau WPA enregistré en cours, puis réseau entreprise enregistré : l'échec du premier ne se mêle pas au second.
    profile('personal', 'home-uuid', 'none')
    before = calls()
    ipc('openForm', 'personal'); settle(); ipc('openForm', 'enterprise'); settle()
    ipc('fail', 'personal', 'WifiClientDisconnected', 'false'); settle()
    f = form()
    assert f['failText'] == '' and f['passwordFor'] == '' and new_calls(before) == [['connect', ''], ['connect', uuid]], (f, calls())
    # Échec en attente derrière le formulaire d'un autre réseau (panneau épinglé, pas de notification) : montré à sa fermeture.
    ipc('reset', 'personal'); ipc('openForm', 'personal'); settle()
    ipc('fail', 'enterprise', 'NoSecrets', 'false'); settle()
    f = form()
    assert f['title'] == ['Password for Home'] and f['failurePending'] and notified() == [], f
    fill(password='wpa'); ipc('click', 'Connect'); settle()
    f = form()
    assert f['title'] == ['Sign in to Campus'] and f['failText'].startswith('Campus refused the saved password'), f
    assert calls()[-1] == ['psk', 'wpa'], calls()
    # Même attente, puis panneau refermé sans soumettre : notification à la fermeture, formulaire à la réouverture.
    ipc('openForm', 'enterprise'); settle(); ipc('openForm', 'personal'); settle()
    ipc('fail', 'enterprise', 'NoSecrets', 'false'); settle()
    assert form()['title'] == ['Password for Home'] and notified() == [], form()
    ipc('closePanel'); settle()
    assert notified()[3:] == ['Campus refused the saved password: it may have expired',
                              'Open the Network panel to enter the new one.'], notified()
    ipc('reopenPanel'); settle()
    assert form()['title'] == ['Sign in to Campus'], form()
    notify_log.unlink()
    # « Cancel » d'un autre réseau en cours (pas celui suivi) : la connexion suivie continue.
    fill(password='z'); ipc('enter', 'Password'); settle()
    ipc('setState', 'enterprise', 'Disconnected'); ipc('setState', 'personal', 'Connecting'); ipc('cancel'); settle()
    assert form()['signingIn'], form()
    ipc('setState', 'personal', 'Disconnected'); ipc('setState', 'enterprise', 'Connecting'); ipc('cancel'); settle()
    assert not form()['signingIn'] and form()['failText'] == '', form()
    ipc('setState', 'enterprise', 'Disconnected'); settle()

    # Profil tout juste créé, écriture en cours : un nouveau clic sur le réseau ne l'abandonne pas ; Wi-Fi coupé : abandon sans
    # message (profil créé supprimé).
    ipc('reset', 'enterprise'); ipc('silent', 'true'); settle()
    ipc('openForm', 'enterprise'); settle(); fill(username='alice', password='w'); ipc('enter', 'Password'); settle(0.5)
    pending_uuid = added()[-1]
    profile('enterprise', pending_uuid)
    before = calls()
    ipc('openForm', 'enterprise'); settle()
    assert new_calls(before) == [] and form()['signingIn'], calls()
    ipc('wifiOff'); settle()
    f = form()
    assert new_calls(before) == [['forget', pending_uuid]] and not f['signingIn'] and not f['failurePending'], (f, calls())
    assert f['failText'] == '' and notified() == [], f
    ipc('configure', json.dumps({'wifiEnabled': True})); ipc('silent', 'false'); settle()

    # Deux créations rapprochées (nouveau réseau, puis un autre pendant `nmcli`) : la première est abandonnée et son profil
    # supprimé à la fin de `nmcli` ; la seconde suit son cours.
    ipc('reset', 'enterprise'); settle()
    ipc('openForm', 'enterprise'); settle(); fill(username='alice', password='p1'); ipc('enter', 'Password')
    ipc('openForm', 'library'); settle(); fill(username='alice', password='p2'); ipc('enter', 'Password'); settle(0.8)
    first, second = added()[-2:]
    assert first in deleted() and second not in deleted(), invocations()
    before = calls()
    profile('library', second, 'peap')
    assert new_calls(before) == [['write', {'802-1x': {'password': 'p2'}}], ['connect', second]], calls()
    ipc('setState', 'library', 'Connected'); settle(); ipc('setState', 'library', 'Disconnected'); settle()

    # Garde-fou : profil jamais apparu (créé : supprimé), puis écriture sans réponse (mot de passe d'un profil existant gardé).
    ipc('openForm', 'enterprise'); settle(); fill(username='alice', password='p3'); ipc('enter', 'Password'); settle(0.5)
    stuck = added()[-1]
    settle(2.6)
    f = form()
    assert not f['signingIn'] and f['passwordFor'] == 'Campus' and f['failText'] == 'Could not connect to Campus', f
    assert stuck in deleted(), invocations()
    before = calls()
    ipc('openForm', 'library'); settle(); ipc('fail', 'library', 'NoSecrets', 'false'); settle()
    ipc('silent', 'true'); fill(password='p4'); ipc('enter', 'Password'); settle(2.9)
    f = form()
    assert not f['signingIn'] and f['passwordFor'] == 'Library' and f['failText'].startswith('Could not connect'), f
    assert new_calls(before) == [['connect', second],
                                 ['write', {'802-1x': {'identity': 'alice@campus.example', 'password': 'p4',
                                                    'password-flags': 0}}]], calls()
    ipc('silent', 'false')

    # Profil oublié par un autre moyen pendant la tentative (objet détruit) : échec signalé, sans erreur.
    fill(password='p5'); ipc('enter', 'Password'); settle()
    ipc('destroyProfile', 'library'); settle()
    ipc('fail', 'library', 'NoSecrets', 'false'); settle()
    f = form()
    assert f['title'] == ['Wrong username or password for Library'] and not f['signingIn'], f

    # Connexion réussie avant la fin de `nmcli` : profil gardé.
    (work / 'nmcli-delay').write_text('1.0')
    ipc('reset', 'enterprise'); ipc('openForm', 'enterprise'); settle()
    fill(username='alice', password='fast'); ipc('enter', 'Password'); settle(0.2)
    fast = added()[-1]
    profile('enterprise', fast)
    ipc('setState', 'enterprise', 'Connected'); settle(1.2)
    assert fast not in deleted() and calls()[-1] == ['write', {'connection': {'autoconnect': True}}], (invocations(), calls())
    ipc('setState', 'enterprise', 'Disconnected'); settle()
    (work / 'nmcli-delay').write_text('0.3')

    # Réseau disparu (hors de portée) avant l'ouverture du panneau : message seul, sans erreur.
    ipc('makeTemp', 'Lab'); profile('temp', 'lab-uuid', 'peap')
    ipc('openForm', 'temp'); settle(); ipc('closePanel'); settle()
    ipc('fail', 'temp', 'NoSecrets', 'false'); settle(); ipc('destroyTemp'); settle()
    ipc('reopenPanel'); settle()
    f = form()
    assert f['failText'] == 'Lab refused the saved password: it may have expired' and f['passwordFor'] == '', f
    notify_log.unlink()

    # Formulaire d'un réseau qui disparaît (objet détruit) : Qt remet `passwordFor` (propriété `var`) à null, le formulaire se
    # ferme et se vide, rien n'est lancé.
    ipc('makeTemp', 'Annex'); ipc('openForm', 'temp'); settle(); fill(username='alice', password='gone')
    before = invocations()
    ipc('destroyTemp'); settle(); ipc('enter', 'Password'); settle(0.5)
    f = form()
    assert invocations() == before and f['passwordFor'] == '' and not f['password']['visible'], f
    assert f['password']['text'] == '' and not f['holdOpen'], f

    # « Forget » d'un réseau dont l'échec attend (panneau fermé) : l'échec part avec lui.
    ipc('closePanel'); settle(); ipc('background', 'enterprise', 'NoSecrets'); settle()
    assert form_pending(ipc)
    ipc('forget', 'enterprise'); settle()
    assert not form_pending(ipc)
    ipc('reopenPanel'); settle()
    assert form()['passwordFor'] == '' and form()['failText'] == '', form()
    notify_log.unlink()
    profile('enterprise', fast)

    # « Forget » du réseau suivi : abandon voulu, pas un échec.
    before = calls()
    ipc('openForm', 'enterprise'); settle(); ipc('forget', 'enterprise'); settle(1.2)
    f = form()
    assert new_calls(before) == [['connect', fast], ['forgetNetwork', 'Campus']] and not f['signingIn'], (f, calls())
    assert f['failText'] == '' and not f['failurePending'], f

    # `nmcli` en échec (réseau sans profil) : message, saisie reprise, rien d'écrit ; profil éventuellement créé supprimé.
    ipc('reset', 'enterprise'); settle()
    ipc('openForm', 'enterprise'); settle()
    before = calls()
    fill(username='bogus', password='x'); ipc('enter', 'Password'); settle(0.6)
    f = form()
    assert f['failText'] == 'Could not connect to Campus' and f['username']['text'] == 'bogus' and calls() == before, f
    assert added()[-1] in deleted(), invocations()

    # WPA : mot de passe seul, bouton compris.
    ipc('openForm', 'personal'); settle()
    f = form()
    assert f['title'] == ['Password for Home'] and not f['username']['visible'] and not f['domain']['visible'], f
    assert not f['tabs']['visible'] and f['connect'] == {'visible': True, 'enabled': False}, f
    fill(password='wpa key'); ipc('click', 'Connect'); settle()
    f = form()
    assert calls()[-1] == ['psk', 'wpa key'] and f['pending'] == 'Home', (calls(), f)
    assert f['password']['text'] == '' and 'password' not in f['wifiAttempt']['keys'], f

    # --- Consolidation D (§ 5.5) : suivi des connexions Wi-Fi simples dans Network.qml ---
    # 1. Fermeture + destruction du panneau pendant la connexion, puis réouverture immédiate : tentative et état conservés ;
    #    recliquer la ligne déjà en connexion est ignoré (ni formulaire rouvert ni appel dupliqué).
    ipc('closePanel'); ipc('destroyPanel'); settle()
    attempt_closed = json.loads(ipc('wifiAttemptJson'))
    assert attempt_closed and attempt_closed['name'] == 'Home' and 'password' not in attempt_closed['keys'], attempt_closed
    ipc('reopenPanel'); settle()
    f = form()
    assert f['pending'] == 'Home' and f['stateTextPersonal'] == 'Connecting…' and f['failText'] == '', f
    assert f['password']['text'] == '' and not f['wifiFailurePending'], f
    before = calls()
    ipc('openForm', 'personal'); settle()
    f = form()
    assert new_calls(before) == [] and f['pending'] == 'Home' and f['passwordFor'] == '', (calls(), f)

    # 2. Succès pendant que le panneau est fermé/détruit : tentative effacée proprement, aucun échec ni notification.
    ipc('closePanel'); ipc('destroyPanel'); settle()
    ipc('setState', 'personal', 'Connected'); settle()
    assert json.loads(ipc('wifiAttemptJson')) is None and ipc('wifiFailurePending') == 'false' and notified() == []
    ipc('reopenPanel'); settle()
    f = form()
    assert f['pending'] == '' and f['passwordFor'] == '' and f['failText'] == '' and not f['wifiFailurePending'], f
    ipc('setState', 'personal', 'Disconnected'); settle()

    # 3. Refus de clé (NoSecrets, stateFirst=True : Disconnected avant connectionFailed) panneau fermé/détruit :
    #    wifiAttemptEnd annulé, notification envoyée, wifiFailure vérifié NON VIDE sans clé 'password' avant consommation,
    #    puis reprise du formulaire rouge à la réouverture épinglée.
    ipc('openForm', 'personal'); settle()
    fill(password='super-secret-wrong-key'); ipc('click', 'Connect'); settle()
    assert form()['password']['text'] == ''
    ipc('setState', 'personal', 'Connecting'); settle()
    ipc('closePanel'); ipc('destroyPanel'); settle()
    ipc('fail', 'personal', 'NoSecrets', 'true'); settle(1.2)
    wf_pending = json.loads(ipc('wifiFailureJson'))
    assert wf_pending and wf_pending['kind'] == 'psk-refused' and wf_pending['keys'] and 'password' not in wf_pending['keys'], wf_pending
    assert notified()[3:] == ['Wrong password for Home', 'Open the Network panel to enter the password.'], notified()
    assert 'super-secret-wrong-key' not in notify_log.read_text()
    ipc('reopenPanel'); settle()
    f = form()
    assert f['title'] == ['Wrong password for Home'] and f['passwordFor'] == 'Home' and f['failText'] == '', f
    assert f['password']['error'] and f['password']['text'] == '' and not f['wifiFailurePending'], f
    notify_log.unlink()

    # 4. Aperçu temporaire vs panneau épinglé : un échec en aperçu ne consomme pas wifiFailure, n'ouvre pas le champ mot de
    #    passe, affiche un résumé en lecture seule et notifie ; transition directe aperçu -> épinglage (sans closePanel)
    #    consomme l'échec et ouvre le formulaire.
    fill(password='retry-secret'); ipc('click', 'Connect'); settle()
    ipc('closePanel'); settle(); ipc('previewPanel'); settle()
    ipc('fail', 'personal', 'NoSecrets', 'false'); settle()
    f = form()
    assert f['passwordFor'] == '' and not f['password']['visible'] and f['wifiFailurePending'], f
    assert f['wifiFailureKeys'] and 'password' not in f['wifiFailureKeys'], f
    assert f['failText'] == '' and f['displayedFailText'] == 'Wrong password for Home', f
    assert notified()[3:] == ['Wrong password for Home', 'Open the Network panel to enter the password.'], notified()
    ipc('reopenPanel'); settle()   # transition directe aperçu -> épinglage (toggle sur le panneau existant)
    f = form()
    assert f['title'] == ['Wrong password for Home'] and f['passwordFor'] == 'Home' and f['password']['error'], f
    assert not f['wifiFailurePending'], f
    notify_log.unlink()

    # 5. Mot de passe partiellement saisi vidé à la fermeture du panneau (jamais conservé).
    fill(password='partial-never-submitted'); settle()
    ipc('closePanel'); settle(); ipc('reopenPanel'); settle()
    assert form()['password']['text'] == '' and form()['passwordFor'] == '', form()

    # 5b. Réseau WPA enregistré dont le formulaire d'échec est ouvert : un clic direct sur la ligne referme le formulaire,
    #     vide le mot de passe saisi, relâche holdOpen et lance connectWifi().
    profile('personal', 'saved-home-uuid', 'none')
    before = calls()
    ipc('openForm', 'personal'); settle()
    ipc('fail', 'personal', 'NoSecrets', 'false'); settle()
    f = form()
    assert f['passwordFor'] == 'Home' and f['password']['error'], f
    fill(password='half-typed'); settle()
    assert form()['holdOpen']
    before2 = calls()
    ipc('openForm', 'personal'); settle()
    f = form()
    assert new_calls(before2) == [['connect', '']] and f['pending'] == 'Home', (calls(), f)
    assert f['passwordFor'] == '' and f['password']['text'] == '' and not f['holdOpen'], f
    ipc('setState', 'personal', 'Connected'); ipc('setState', 'personal', 'Disconnected'); settle()
    ipc('reset', 'personal'); settle()

    # 5c. wifiFailure arrivé derrière le formulaire d'un autre réseau (panneau épinglé : 0 notification) :
    #     si le panneau est fermé sans soumettre, la notification part à la fermeture ; sinon montré à la fermeture du formulaire.
    ipc('openForm', 'personal'); settle()
    fill(password='behind-form'); ipc('click', 'Connect'); settle()
    ipc('openForm', 'enterprise'); settle()   # ouvre le formulaire de Campus (inconnu : ne lance pas de connexion)
    ipc('fail', 'personal', 'NoSecrets', 'false'); settle()
    f = form()
    assert f['passwordFor'] == 'Campus' and f['wifiFailurePending'] and notified() == [], f
    ipc('closePanel'); settle()
    assert notified()[3:] == ['Wrong password for Home', 'Open the Network panel to enter the password.'], notified()
    ipc('reopenPanel'); settle()
    f = form()
    assert f['title'] == ['Wrong password for Home'] and f['passwordFor'] == 'Home' and not f['wifiFailurePending'], f
    notify_log.unlink()

    # 6. Annulation après fermeture/réouverture : abandon de la seule tentative en cours (un autre réseau en Connecting ne
    #    l'annule pas) ; une erreur ultérieure est ignorée sans notification.
    fill(password='cancel-me'); ipc('click', 'Connect'); settle()
    ipc('setState', 'personal', 'Disconnected'); ipc('setState', 'openNet', 'Connecting'); ipc('cancel'); settle()
    assert form()['pending'] == 'Home', form()
    ipc('setState', 'openNet', 'Disconnected'); ipc('setState', 'personal', 'Connecting'); settle()
    ipc('closePanel'); ipc('destroyPanel'); settle()
    ipc('reopenPanel'); settle()
    assert form()['pending'] == 'Home'
    ipc('cancel'); settle()
    ipc('fail', 'personal', 'WifiClientDisconnected', 'false'); settle()
    f = form()
    assert f['pending'] == '' and f['failText'] == '' and f['passwordFor'] == '' and not f['wifiFailurePending'], f
    assert notified() == [], notified()

    # 6b. Wi-Fi coupé et Forget effacent tentative active et échec en attente sans notification ni erreur.
    ipc('openForm', 'personal'); settle()
    fill(password='off-key'); ipc('click', 'Connect'); settle()
    ipc('wifiOff'); settle()
    f = form()
    assert f['pending'] == '' and not f['wifiFailurePending'] and notified() == [], f
    ipc('configure', json.dumps({'wifiEnabled': True})); settle()
    ipc('openForm', 'personal'); settle()
    fill(password='forget-key'); ipc('click', 'Connect'); settle()
    ipc('closePanel'); settle()
    ipc('fail', 'personal', 'NoSecrets', 'false'); settle()
    assert ipc('wifiFailurePending') == 'true'
    notify_log.unlink()
    ipc('forget', 'personal'); settle()
    assert ipc('wifiFailurePending') == 'false'
    ipc('reopenPanel'); settle()
    assert form()['passwordFor'] == '' and form()['failText'] == '', form()

    # 7. Nouvelle tentative sur un autre réseau (ouvert : Cafe) + clic redondant ignoré + erreur tardive du précédent (Home) :
    #    l'erreur tardive de Home est totalement ignorée, la tentative Cafe suit son cours puis échoue proprement.
    ipc('openForm', 'personal'); settle()
    fill(password='old-attempt'); ipc('click', 'Connect'); settle()
    ipc('closePanel'); ipc('destroyPanel'); settle()
    ipc('reopenPanel'); settle()
    ipc('openForm', 'openNet'); settle()
    f = form()
    assert f['pending'] == 'Cafe' and f['stateTextOpen'] == 'Connecting…', f
    before_open = calls()
    ipc('openForm', 'openNet'); settle()
    assert new_calls(before_open) == [] and form()['pending'] == 'Cafe', (calls(), form())
    # Erreur tardive de l'ancienne tentative Home : doit être ignorée !
    ipc('fail', 'personal', 'NoSecrets', 'false'); settle()
    f = form()
    assert f['pending'] == 'Cafe' and f['failText'] == '' and f['passwordFor'] == '' and not f['wifiFailurePending'], f
    assert notified() == [], notified()
    # Fermeture + échec du réseau ouvert Cafe : message simple (sans formulaire mot de passe) à la réouverture.
    ipc('closePanel'); ipc('destroyPanel'); settle()
    ipc('fail', 'openNet', 'WifiClientFailed', 'false'); settle()
    assert notified()[3:] == ['Could not connect to Cafe', 'Open the Network panel to try again.'], notified()
    ipc('reopenPanel'); settle()
    f = form()
    assert f['pending'] == '' and f['passwordFor'] == '' and f['failText'] == 'Could not connect to Cafe', f
    assert not f['wifiFailurePending'], f
    notify_log.unlink()

    # 8. Déconnexion silencieuse (Connecting -> Disconnected sans connectionFailed) panneau fermé : échec neutre + formulaire.
    ipc('openForm', 'personal'); settle()
    fill(password='weak-signal'); ipc('click', 'Connect'); settle()
    ipc('setState', 'personal', 'Connecting'); settle()
    ipc('closePanel'); ipc('destroyPanel'); settle()
    ipc('setState', 'personal', 'Disconnected'); settle(1.2)
    assert ipc('wifiFailurePending') == 'true'
    assert notified()[3:] == ['Could not connect to Home — weak signal or wrong password',
                              'Open the Network panel to enter the password.'], notified()
    ipc('reopenPanel'); settle()
    f = form()
    assert f['passwordFor'] == 'Home' and not f['password']['error'], f
    assert f['failText'] == 'Could not connect to Home — weak signal or wrong password', f
    notify_log.unlink()

    # 9. Réseau WPA disparu avant la réouverture du panneau : message seul, sans formulaire ni erreur QML.
    ipc('makeTempWpa', 'TempWpa'); ipc('openForm', 'temp'); settle()
    fill(password='vanish-key'); ipc('click', 'Connect'); settle()
    ipc('closePanel'); ipc('destroyPanel'); settle()
    ipc('fail', 'temp', 'NoSecrets', 'false'); settle()
    ipc('destroyTemp'); settle()
    ipc('reopenPanel'); settle()
    f = form()
    assert f['failText'] == 'Wrong password for TempWpa' and f['passwordFor'] == '' and not f['wifiFailurePending'], f
    notify_log.unlink()

    print('PASS QML: enterprise form (Connect button, TTLS needs a domain, translated nmcli, new profile removed on failure, '
          'retry, expired saved password via the watched list or a click, existing profile kept, closed or previewed panel, '
          'cancel of the tracked attempt only, other connection, overlapping creations, watchdog, vanished network, nmcli '
          'failure), WPA & simple Wi-Fi service tracking (close/destroy/reopen, success, failure, preview vs pinned, cancel, '
          'switch + late error ignored, silent disconnect, vanished network, zero password retention)')


def form_pending(ipc):
    return ipc('failurePending') == 'true'


PLACEHOLDERS = {'username': 'Username', 'password': 'Password', 'domain': 'Server domain'}


def traffic_unit_test(work):
    """Tests unitaires offscreen (sans compositeur) : NetworkTraffic.qml (temps réel écoulé, reprise propre après
    interruption/changement d'interface/rebouclage/erreur FileView, routes par métrique, formatage) et façade Network.qml
    (alias/signaux, préparation Wi-Fi mutualisée sans rétention de secret, agrégation de visibilité + Poller)."""
    uwork = work / 'unit'
    uwork.mkdir()
    stage = uwork / 'shell'
    for name in ('services', 'config'):
        shutil.copytree(REPO / name, stage / name)
    network = (stage / 'services/Network.qml').read_text().replace('Networking.', 'Backend.')
    (stage / 'services/Network.qml').write_text(network)
    traffic_src = (stage / 'services/NetworkTraffic.qml').read_text()
    assert 'property bool active: true' in traffic_src
    (stage / 'services/NetworkTraffic.qml').write_text(
        traffic_src.replace('property bool active: true', 'property bool active: false', 1)
    )
    for name in ('Backend', 'FakeWifi', 'FakeProfile'):
        shutil.copy2(REPO / f'scripts/tests/network/{name}.qml', stage / f'services/{name}.qml')
    (stage / 'services/Launch.qml').write_text(
        'pragma Singleton\nimport QtQuick\nQtObject { property var commands: []; function exec(args) { commands = commands.concat([args]); } }\n'
    )

    procdir = uwork / 'proc'
    procdir.mkdir()
    route_file = procdir / 'route'
    dev_file = procdir / 'dev'

    def write_proc(route_text, dev_text):
        route_file.write_text(route_text)
        dev_file.write_text(dev_text)

    route_eth = (
        'Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n'
        'wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n'
        'tun0\t00000000\t00000000\t0001\t0\t0\t10\t00000080\t0\t0\t0\n'
        'eth0\t00000000\t0100A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\n'
    )
    def dev_text(eth_rx, eth_tx, wlan_rx=1000, wlan_tx=500):
        return (
            'Inter-|   Receive                                                |  Transmit\n'
            ' face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n'
            '    lo: 100 1 0 0 0 0 0 0 100 1 0 0 0 0 0 0\n'
            f'  eth0:{eth_rx} 10 0 0 0 0 0 0 {eth_tx} 10 0 0 0 0 0 0\n'
            f' wlan0: {wlan_rx} 5 0 0 0 0 0 0 {wlan_tx} 5 0 0 0 0 0 0\n'
        )
    write_proc(route_eth, dev_text(100000000000, 200000000000))

    (stage / 'shell.qml').write_text(f'''import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Networking as NM
import qs.services

ShellRoot {{
    id: root

    property int ifaceNamesChanges: 0
    property int pollerOpened: 0
    property int pollerClosed: 0

    Connections {{
        target: Network
        function onInterfaceNamesChanged() {{ root.ifaceNamesChanges++; }}
    }}

    Poller {{
        id: tsPoller
        tab: "tailscale"
        active: false
        onPanelOpened: root.pollerOpened++
        onPanelClosed: root.pollerClosed++
    }}

    NetworkTraffic {{
        id: unitTraffic
        active: false
    }}

    NetworkTraffic {{
        id: fileTraffic
        routePath: {json.dumps(str(route_file))}
        devPath: {json.dumps(str(dev_file))}
        interval: 60000
        active: true
    }}

    QtObject {{ id: netA; property bool pinned: false }}
    QtObject {{ id: netB; property bool pinned: true }}
    QtObject {{ id: monA }}
    QtObject {{ id: vpnA }}

    function assertEq(actual, expected, label): void {{
        const a = JSON.stringify(actual), e = JSON.stringify(expected);
        if (a !== e)
            throw new Error(label + ": expected " + e + ", got " + a);
    }}

    function assertNear(actual, expected, eps, label): void {{
        if (!Number.isFinite(actual) || Math.abs(actual - expected) > eps)
            throw new Error(label + ": expected " + expected + " +/- " + eps + ", got " + actual);
    }}

    IpcHandler {{
        target: "unit"

        function runPure(): string {{
            const routeEth = {json.dumps(route_eth)};
            const routeWifi = "Iface\\tDestination\\tGateway\\tFlags\\tRefCnt\\tUse\\tMetric\\tMask\\n"
                + "wlan0\\t00000000\\t0101A8C0\\t0003\\t0\\t0\\t200\\t00000000\\n";
            const routeNone = "Iface\\tDestination\\tGateway\\tFlags\\tRefCnt\\tUse\\tMetric\\tMask\\n";
            const mkDev = (erx, etx, wrx, wtx) =>
                "Inter-| Receive | Transmit\\n"
                + " face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\\n"
                + "    lo: 10 1 0 0 0 0 0 0 10 1 0 0 0 0 0 0\\n"
                + "  eth0:" + erx + " 1 0 0 0 0 0 0 " + etx + " 1 0 0 0 0 0 0\\n"
                + " wlan0: " + wrx + " 1 0 0 0 0 0 0 " + wtx + " 1 0 0 0 0 0 0\\n";

            // 1. Premier échantillon : base propre, débit 0, historique vide, route triée par métrique (/1 ignorée).
            unitTraffic.applySample(routeEth, mkDev(100000000000, 50000000000, 1000, 500), 10000);
            root.assertEq(unitTraffic.interfaceName, "eth0", "lowest metric default route");
            root.assertEq(unitTraffic.defaultRoutes, ["eth0", "wlan0"], "metric sorted routes without /1");
            root.assertEq(unitTraffic.interfaceNames, "lo eth0 wlan0", "interface names");
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "first sample down");
            root.assertEq(unitTraffic.upBytesPerSecond, 0, "first sample up");
            root.assertEq(unitTraffic.history.length, 0, "first sample empty history");

            // 2. Débit constant (10 000 B/s down, 2 500 B/s up) sur intervalles 1 s, 2 s, 0.5 s, 2.5 s -> même taux !
            let rx = 100000000000, tx = 50000000000, t = 10000;
            for (const dt of [1000, 2000, 500, 2500]) {{
                t += dt;
                rx += 10000 * (dt / 1000);
                tx += 2500 * (dt / 1000);
                unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
                root.assertNear(unitTraffic.downBytesPerSecond, 10000, 1e-6, "down rate dt=" + dt);
                root.assertNear(unitTraffic.upBytesPerSecond, 2500, 1e-6, "up rate dt=" + dt);
            }}
            root.assertEq(unitTraffic.history.length, 4, "4 valid samples in history");

            // 3. Interruption longue (> maxElapsed = 10 000 ms) : re-base sans pic (débit 0, historique non pollué).
            t += 15000;
            rx += 9000000;
            tx += 4000000;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "re-base after long gap down");
            root.assertEq(unitTraffic.upBytesPerSecond, 0, "re-base after long gap up");
            root.assertEq(unitTraffic.history.length, 4, "no spike pushed on long gap");
            // Relevé suivant : calcul exact sur la nouvelle base.
            t += 2000;
            rx += 8000;
            tx += 4000;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
            root.assertNear(unitTraffic.downBytesPerSecond, 4000, 1e-6, "post-gap down");
            root.assertNear(unitTraffic.upBytesPerSecond, 2000, 1e-6, "post-gap up");
            root.assertEq(unitTraffic.history.length, 5, "history resumes after re-base");

            // 4. Horloge qui recule (dt < 0) ou stagne (dt == 0) : re-base sans pic.
            rx += 50000;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t - 500);
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "backward clock down");
            root.assertEq(unitTraffic.history.length, 5, "no spike on backward clock");
            rx += 50000;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t - 500);
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "zero dt down");
            root.assertEq(unitTraffic.history.length, 5, "no spike on zero dt");
            t = t + 500;
            rx += 6000;
            tx += 1000;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
            root.assertNear(unitTraffic.downBytesPerSecond, 6000, 1e-6, "post-clock-jump down");

            // 5. Rebouclage / réinitialisation de compteurs (rx < prevRx puis tx < prevTx) : re-base sans pic.
            const histBeforeReset = unitTraffic.history.length;
            t += 1000;
            rx = 100;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "rx counter reset down");
            root.assertEq(unitTraffic.upBytesPerSecond, 0, "rx counter reset up");
            root.assertEq(unitTraffic.history.length, histBeforeReset, "no spike on rx reset");
            t += 1000;
            rx += 3000;
            tx = 50;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "tx counter reset down");
            root.assertEq(unitTraffic.upBytesPerSecond, 0, "tx counter reset up");
            root.assertEq(unitTraffic.history.length, histBeforeReset, "no spike on tx reset");
            t += 1000;
            rx += 5000;
            tx += 2000;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
            root.assertNear(unitTraffic.downBytesPerSecond, 5000, 1e-6, "post-reset down");
            root.assertNear(unitTraffic.upBytesPerSecond, 2000, 1e-6, "post-reset up");

            // 6. Interruption supérieure à la fenêtre de 2 min : historique périmé vidé et re-base propre.
            t += unitTraffic.historyLength * unitTraffic.interval + 5000;
            rx += 999999;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 1000, 500), t);
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "post-suspend down");
            root.assertEq(unitTraffic.history.length, 0, "stale history cleared after >2 min gap");

            // 7. Changement d'interface active (eth0 -> wlan0 -> aucune -> wlan0) : historique remis à zéro, premier échantillon = base.
            t += 1000;
            rx += 12000;
            unitTraffic.applySample(routeEth, mkDev(rx, tx, 20000, 4000), t);
            root.assertEq(unitTraffic.history.length, 1, "1 sample on eth0");
            t += 1000;
            unitTraffic.applySample(routeWifi, mkDev(rx, tx, 900000, 300000), t);
            root.assertEq(unitTraffic.interfaceName, "wlan0", "switched to wlan0");
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "interface switch down = 0");
            root.assertEq(unitTraffic.upBytesPerSecond, 0, "interface switch up = 0");
            root.assertEq(unitTraffic.history.length, 0, "interface switch clears history");
            t += 2000;
            unitTraffic.applySample(routeWifi, mkDev(rx, tx, 920000, 306000), t);
            root.assertNear(unitTraffic.downBytesPerSecond, 10000, 1e-6, "wlan0 down");
            root.assertNear(unitTraffic.upBytesPerSecond, 3000, 1e-6, "wlan0 up");
            root.assertEq(unitTraffic.history.length, 1, "wlan0 history started");
            t += 1000;
            unitTraffic.applySample(routeNone, mkDev(rx, tx, 930000, 307000), t);
            root.assertEq(unitTraffic.interfaceName, "", "no route clears interfaceName");
            root.assertEq(unitTraffic.downBytesPerSecond, 0, "no route down = 0");
            root.assertEq(unitTraffic.history.length, 0, "no route clears history");

            // 8. Plafond d'historique à 48 échantillons.
            let wrx = 1000, wtx = 500;
            for (let i = 0; i < 60; i++) {{
                t += 1000;
                wrx += 1000;
                wtx += 500;
                unitTraffic.applySample(routeWifi, mkDev(rx, tx, wrx, wtx), t);
            }}
            root.assertEq(unitTraffic.history.length, 48, "history capped at 48");

            // 9. Formatage des débits (bornes 3 chiffres significatifs et valeurs invalides).
            root.assertEq(Network.format(0), " 0.00B/s", "format 0");
            root.assertEq(Network.format(9.994), " 9.99B/s", "format 9.994");
            root.assertEq(Network.format(9.996), " 10.0B/s", "format 9.996");
            root.assertEq(Network.format(99.94), " 99.9B/s", "format 99.94");
            root.assertEq(Network.format(99.96), "  100B/s", "format 99.96");
            root.assertEq(Network.format(999.4), "  999B/s", "format 999.4");
            root.assertEq(Network.format(999.5), "1.00kB/s", "format 999.5");
            root.assertEq(Network.format(4320000), "4.32MB/s", "format 4.32MB/s");
            root.assertEq(Network.format(-50), " 0.00B/s", "format negative");
            root.assertEq(Network.format(NaN), " 0.00B/s", "format NaN");

            // 10. Signal interfaceNamesChanged relayé par l'alias Network.interfaceNames.
            const beforeSig = root.ifaceNamesChanges;
            Network.interfaceNames = "lo eth0 openconnect0";
            root.assertEq(root.ifaceNamesChanges, beforeSig + 1, "interfaceNamesChanged forwarded");

            // 11. Mutualisation des tentatives Wi-Fi simples sans aucune rétention de mot de passe.
            Backend.calls = [];
            Network.connectWifiWithPsk(Backend.personal, "ultra-secret-psk-999");
            const attemptPsk = Network.wifiAttempt;
            root.assertEq(attemptPsk.name, "Home", "psk attempt tracked");
            root.assertEq(Object.keys(attemptPsk).sort(), ["id", "name", "network", "secured", "started"], "no secret key in psk attempt");
            if (JSON.stringify({{ id: attemptPsk.id, name: attemptPsk.name, secured: attemptPsk.secured, started: attemptPsk.started }}).includes("ultra-secret"))
                throw new Error("secret leaked in attempt");
            root.assertEq(Backend.calls[Backend.calls.length - 1], ["psk", "ultra-secret-psk-999"], "psk forwarded directly");
            // Deuxième tentative simple (réseau ouvert) : abandonne la précédente, même structure propre.
            Network.connectWifi(Backend.openNet);
            const attemptOpen = Network.wifiAttempt;
            root.assertEq(attemptOpen.name, "Cafe", "open attempt replaced psk attempt");
            root.assertEq(Object.keys(attemptOpen).sort(), ["id", "name", "network", "secured", "started"], "shared attempt shape");
            root.assertEq(attemptOpen.secured, false, "open network not secured");
            root.assertEq(Backend.calls[Backend.calls.length - 1], ["connect", ""], "connect forwarded directly");
            Network.abandonWifiAttempt();
            root.assertEq(Network.wifiAttempt, null, "attempt cleared");

            // 12. Visibilité centralisée des panneaux + Poller (aucune vue ne pilote directement une minuterie).
            Backend.wired = true;
            root.assertEq(Network.openPanels.length, 0, "no panels open initially");
            root.assertEq(Network.networkPanelOpen, false, "network closed");
            root.assertEq(Network.monitorPanelOpen, false, "monitor closed");
            root.assertEq(Network.trafficPanelOpen, false, "traffic panel closed");
            root.assertEq(Network.wifiDetailsPolling, false, "wifi details timer stopped");
            root.assertEq(Network.wiredDetailsPolling, false, "wired details timer stopped");
            root.assertEq(Backend.wifi.scannerEnabled, false, "scanner off");
            root.assertEq(tsPoller.fast, false, "poller slow initially");
            root.assertEq(tsPoller.interval, 60000, "poller interval 60s");

            // Ouverture croisée NetworkPanel (aperçu) + MonitorPanel.
            Network.setPanelState("network", netA, {{ open: true, pinned: false }});
            Network.setPanelState("monitor", monA, {{ open: true }});
            root.assertEq(Network.networkPanelOpen, true, "network open");
            root.assertEq(Network.networkPanelPinned, false, "preview not pinned");
            root.assertEq(Network.monitorPanelOpen, true, "monitor open");
            root.assertEq(Network.trafficPanelOpen, true, "trafficPanelOpen with both");
            root.assertEq(Backend.wifi.scannerEnabled, true, "scanner on while network panel open");
            root.assertEq(Network.wifiDetailsPolling, true, "wifi details timer active");
            root.assertEq(Network.wiredDetailsPolling, true, "wired details timer active");

            // Épinglage direct de netA + deuxième panneau netB.
            Network.setPanelState("network", netA, {{ open: true, pinned: true }});
            root.assertEq(Network.networkPanelPinned, true, "pinned updated via setPanelState");
            Network.setPanelOpen("network", netB, true);
            root.assertEq(Network.openPanels.length, 3, "3 open panels tracked");

            // Fermeture de netA seul : netB maintient scanner/timers actifs.
            Network.setPanelState("network", netA, {{ open: false, pinned: false }});
            root.assertEq(Network.networkPanelOpen, true, "second network panel keeps timers on");
            root.assertEq(Network.networkPanelPinned, true, "netB still pinned");

            // Fermeture de netB : scanner/timers réseau s'arrêtent, monitorPanelOpen et trafficPanelOpen restent actifs.
            Network.setPanelOpen("network", netB, false);
            root.assertEq(Network.networkPanelOpen, false, "all network panels closed");
            root.assertEq(Network.networkPanelPinned, false, "unpinned");
            root.assertEq(Backend.wifi.scannerEnabled, false, "scanner off");
            root.assertEq(Network.wifiDetailsPolling, false, "wifi details timer stopped");
            root.assertEq(Network.wiredDetailsPolling, false, "wired details timer stopped");
            root.assertEq(Network.monitorPanelOpen, true, "monitor still open");
            root.assertEq(Network.trafficPanelOpen, true, "trafficPanelOpen still true via monitor");

            // Panneau VPN : onglet atomique + bascule Poller 5 s / 60 s.
            Network.setPanelState("vpn", vpnA, {{ open: true, tab: "tailscale" }});
            root.assertEq(Network.vpnPanelOpen, true, "vpn open");
            root.assertEq(Network.vpnTab, "tailscale", "vpn tab atomic");
            root.assertEq(tsPoller.fast, true, "poller fast on tailscale tab");
            root.assertEq(tsPoller.interval, 5000, "poller interval 5s");
            root.assertEq(root.pollerOpened, 1, "pollerOpened once");

            Network.setPanelState("vpn", vpnA, {{ open: true, tab: "vpn" }});
            root.assertEq(Network.vpnPanelOpen, true, "vpn stays open on tab switch");
            root.assertEq(Network.vpnTab, "vpn", "vpn tab switched");
            root.assertEq(tsPoller.fast, false, "tailscale poller back to slow");
            root.assertEq(root.pollerOpened, 1, "no duplicate panelOpened on tab switch");

            Network.setPanelState("vpn", vpnA, {{ open: false, tab: "" }});
            Network.setPanelState("monitor", monA, {{ open: false }});
            root.assertEq(Network.vpnPanelOpen, false, "vpn closed");
            root.assertEq(Network.vpnTab, "", "vpnTab cleared on close");
            root.assertEq(root.pollerClosed, 1, "pollerClosed once");
            root.assertEq(Network.monitorPanelOpen, false, "monitor closed");
            root.assertEq(Network.trafficPanelOpen, false, "all traffic panels closed");
            root.assertEq(Network.openPanels.length, 0, "openPanels empty");

            return "OK";
        }}

        function fileState(): string {{
            return JSON.stringify({{
                active: fileTraffic.active,
                iface: fileTraffic.interfaceName,
                routes: fileTraffic.defaultRoutes,
                ifaces: fileTraffic.interfaceNames,
                down: fileTraffic.downBytesPerSecond,
                up: fileTraffic.upBytesPerSecond,
                historyLen: fileTraffic.history.length
            }});
        }}
        function filePoll(): void {{ fileTraffic.poll(); }}
        function fileSetActive(on: bool): void {{ fileTraffic.active = on; }}
    }}
}}
''')

    bindir = install_stubs(uwork / 'bin', names=('nordvpn', 'systemctl', 'brightnessctl', 'notify-send', 'nmcli'))
    env, runtime = isolated_env(uwork, bindir=bindir, extra={'QT_QPA_PLATFORM': 'offscreen'})
    log = uwork / 'unit.log'
    proc = None
    try:
        proc, pid = start_quickshell(stage, env, log, ipc_target='unit', bus_file=uwork / 'bus-addr')

        def ipc(method, *args):
            return run('qs', 'ipc', '--pid', str(pid), 'call', 'unit', method, *args, env=env)

        assert ipc('runPure') == 'OK'

        # Vérification réelle via FileView : premier échantillon -> mesure réelle -> pause/reprise (re-base 0 sans pic) -> erreur FileView.
        def fstate():
            return json.loads(ipc('fileState'))

        for _ in range(40):
            if fstate()['iface'] == 'eth0':
                break
            time.sleep(0.05)
        s0 = fstate()
        assert s0['iface'] == 'eth0' and s0['down'] == 0 and s0['up'] == 0 and s0['historyLen'] == 0, s0

        time.sleep(0.25)
        write_proc(route_eth, dev_text(100000050000, 200000010000))
        ipc('filePoll')
        for _ in range(40):
            if fstate()['historyLen'] == 1:
                break
            time.sleep(0.02)
        s1 = fstate()
        assert s1['historyLen'] == 1 and s1['down'] > 0 and s1['up'] > 0, s1

        # Pause (active=false) pendant que les compteurs bondissent massivement, puis reprise (active=true) -> re-base 0 sans pic.
        ipc('fileSetActive', 'false')
        s_paused = fstate()
        assert not s_paused['active'] and s_paused['down'] == 0 and s_paused['up'] == 0, s_paused
        time.sleep(0.15)
        write_proc(route_eth, dev_text(100999999999, 200999999999))
        ipc('fileSetActive', 'true')
        time.sleep(0.15)
        s_resumed = fstate()
        assert s_resumed['active'] and s_resumed['down'] == 0 and s_resumed['up'] == 0 and s_resumed['historyLen'] == 1, s_resumed

        # Relevé suivant après reprise : débit propre depuis la nouvelle base.
        time.sleep(0.2)
        write_proc(route_eth, dev_text(101000019999, 201000004999))
        ipc('filePoll')
        for _ in range(40):
            if fstate()['historyLen'] == 2:
                break
            time.sleep(0.02)
        s2 = fstate()
        assert s2['historyLen'] == 2 and 1000 <= s2['down'] <= 500000 and s2['up'] > 0, s2

        # Erreur de lecture FileView (dev absent puis recréé avec saut massif) -> re-base propre sans avertissement ni pic.
        dev_file.unlink()
        ipc('filePoll')
        time.sleep(0.1)
        s_err = fstate()
        assert s_err['down'] == 0 and s_err['up'] == 0 and s_err['historyLen'] == 2, s_err
        write_proc(route_eth, dev_text(102000000000, 202000000000))
        ipc('filePoll')
        time.sleep(0.15)
        s_rec = fstate()
        assert s_rec['down'] == 0 and s_rec['up'] == 0 and s_rec['historyLen'] == 2, s_rec

        # Erreur de lecture sur /proc/net/route seul -> re-base sans effacer interfaceName, puis reprise propre.
        route_file.unlink()
        ipc('filePoll')
        time.sleep(0.1)
        s_rerr = fstate()
        assert s_rerr['iface'] == 'eth0' and s_rerr['down'] == 0 and s_rerr['up'] == 0 and s_rerr['historyLen'] == 2, s_rerr
        write_proc(route_eth, dev_text(103000000000, 203000000000))
        ipc('filePoll')
        time.sleep(0.15)
        s_rrec = fstate()
        assert s_rrec['iface'] == 'eth0' and s_rrec['down'] == 0 and s_rrec['up'] == 0 and s_rrec['historyLen'] == 2, s_rrec

        assert_clean_log(log)
        print('PASS unit (offscreen): NetworkTraffic elapsed-time rates, pause/resume/gap/clock/iface/reset/FileView re-base, '
              'format/cap, shared simple Wi-Fi setup without secret retention, centralized panel visibility & Poller')
    finally:
        if proc is not None:
            stop_proc_group(proc)
        unmount_portal_doc(runtime)


def qml_test(work):
    stage = work / 'shell'
    # Actual code, with only the native backend and external effects substituted.
    for name in ('services', 'config', 'modules'):
        shutil.copytree(REPO / name, stage / name)
    (stage / 'assets').symlink_to(REPO / 'assets', target_is_directory=True)
    network = (stage / 'services/Network.qml').read_text().replace('Networking.', 'Backend.')
    # Accelerate the ten-second timer; disable /proc sampling so route changes are deterministic.
    network = network.replace('interval: 10000', 'interval: 100')
    # Garde-fou de la connexion entreprise : 2,5 s avant la connexion, 6 s pendant.
    network = network.replace('signInRequest.connecting ? 90000 : 60000', 'signInRequest.connecting ? 6000 : 2500')
    assert 'signInRequest.connecting ? 6000 : 2500' in network, 'sign-in watchdog not shortened'
    assert 'interval: 100\n' in network, 'portal timer not shortened'
    (stage / 'services/Network.qml').write_text(network)
    traffic = (stage / 'services/NetworkTraffic.qml').read_text()
    assert 'property bool active: true' in traffic, 'NetworkTraffic.active not found'
    (stage / 'services/NetworkTraffic.qml').write_text(
        traffic.replace('property bool active: true', 'property bool active: false', 1)
    )
    for name in ('Backend', 'FakeWifi', 'FakeProfile'):
        shutil.copy2(REPO / f'scripts/tests/network/{name}.qml', stage / f'services/{name}.qml')
    # Mocks inertes pour MonitorPanel et VpnPanel dans ce banc (aucune action NordVPN / processus externe).
    for name in ('Vpn.qml', 'OpenConnect.qml', 'NmVpn.qml'):
        shutil.copy2(REPO / f'scripts/tests/bar/{name}', stage / f'services/{name}')
    (stage / 'services/Monitor.qml').write_text('''pragma Singleton
import QtQuick
QtObject {
    property int users: 0
    readonly property bool active: users > 0
    property int cpuTotal: 0
    property var cores: []
    property int cpuTemperature: -1
    property real memTotal: 1
    property real memUsed: 0
    property real swapTotal: 0
    property real swapUsed: 0
    property var gpu: null
    property var disks: []
    property var processes: []
    property var applications: []
    property string stopError: ""
    property string me: "test"
    function stopProcess(k: string, f: bool): void {}
    function stopApplication(id: string, f: bool, c: var): void {}
}
''')
    (stage / 'services/Tailscale.qml').write_text('''pragma Singleton
import QtQuick
QtObject {
    property bool installed: true
    property bool running: true
    property bool busy: false
    property bool canAct: true
    property bool loggingIn: false
    property string authUrl: ""
    property string state: "Running"
    property var health: []
    property var self: ({ name: "host", ip: "100.64.0.1", dns: "host.ts.net" })
    property string tailnet: "example.ts.net"
    property var exitNode: null
    property string error: ""
    property int onlineCount: 0
    property bool acceptDns: true
    property bool acceptRoutes: false
    property bool shieldsUp: false
    property bool allowLanAccess: false
    property var exitNodes: []
    property var devices: []
    function osIcon(os: string): string { return "computer"; }
    function osName(os: string): string { return "Linux"; }
    function setRunning(v: bool): void {}
    function setExitNode(id: string): void {}
    function setOption(flag: string, on: bool): void {}
    function login(): void {}
    function refresh(): void {}
}
''')
    (stage / 'services/ZeroTier.qml').write_text('''pragma Singleton
import QtQuick
QtObject {
    property bool available: true
    property bool authorized: true
    property bool present: true
    property int connectedCount: 0
    property bool busy: false
    property string error: ""
    property var info: ({ address: "deadbeef01", online: true })
    property var networks: []
    property var interfaces: []
    property bool tokenMissing: false
    property bool readOnce: true
    property bool serviceReady: true
    function statusText(s: string): string { return s; }
    function join(id: string): bool { return false; }
    function leave(id: string): void {}
    function setOption(id: string, k: string, on: bool): void {}
    function clearErrors(): void {}
}
''')
    shutil.copy2(REPO / 'scripts/tests/network/shell.qml', stage / 'shell.qml')
    (stage / 'services/Launch.qml').write_text('pragma Singleton\nimport QtQuick\nQtObject { property var commands: []; function exec(args) { commands = commands.concat([args]); } }\n')
    bindir = work / 'bin'
    bindir.mkdir()
    for tool in ('nordvpn', 'tailscale', 'zerotier-cli', 'openconnect', 'systemctl'):
        stub = bindir / tool
        stub.write_text('#!/bin/sh\nexit 1\n')
        stub.chmod(0o755)
    # `nmcli connection …` : arguments enregistrés (séparés par \x1f) ; `add` lent (0,3 s), sortie traduite, échec si
    # l'identifiant est « bogus ». `nmcli -t -g CAPABILITIES.SPEED,IP4.ADDRESS device show …` renvoie `nmcli-link` si présent.
    nmcli_log = work / 'nmcli.log'
    nmcli_link = work / 'nmcli-link'
    (bindir / 'nmcli').write_text(f'''#!/bin/sh
if [ "$1" = "-t" ] && [ "$2" = "-g" ] && [ "$3" = "CAPABILITIES.SPEED,IP4.ADDRESS" ] && [ "$4" = "device" ] && [ "$5" = "show" ]; then
    [ -f {shlex.quote(str(nmcli_link))} ] && cat {shlex.quote(str(nmcli_link))}
    exit 0
fi
[ "$1" = "connection" ] || exit 0
(IFS=$(printf '\\037'); echo "$*") >> {shlex.quote(str(nmcli_log))}
[ "$2" = "add" ] || exit 0
sleep "$(cat {shlex.quote(str(work / 'nmcli-delay'))} 2>/dev/null || echo 0.3)"
case " $* " in *" bogus "*) echo "Erreur : échec" >&2; exit 1 ;; esac
echo "Connexion « Campus » ajoutée avec succès."
''')
    (bindir / 'nmcli').chmod(0o755)
    # `notify-send` : arguments enregistrés (aucune notification réelle sur la session).
    notify_log = work / 'notify.log'
    (bindir / 'notify-send').write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> {shlex.quote(str(notify_log))}\n")
    (bindir / 'notify-send').chmod(0o755)
    # Rendu logiciel direct : sur un banc sans GPU, Mesa essaie d'abord Zink et journalise son échec.
    env = dict(os.environ, QS_TEST='1', XDG_STATE_HOME=str(work / 'state'), XDG_CACHE_HOME=str(work / 'cache'),
               GIO_USE_VFS='local', GVFS_DISABLE_FUSE='1', LIBGL_ALWAYS_SOFTWARE='1',
               PATH=str(bindir) + ':' + os.environ['PATH'])
    log = work / 'qml.log'
    with log.open('w') as output:
        proc = subprocess.Popen(['qs', '-p', str(stage)], env=env, stdout=output, stderr=subprocess.STDOUT,
                                start_new_session=True)
        try:
            def ipc(method, *args):
                return run('qs', 'ipc', '--pid', str(proc.pid), 'call', 'test', method, *args)
            def snap(): return json.loads(ipc('snapshot'))
            def config(**values):
                ipc('configure', json.dumps(values))
                time.sleep(0.04)
            for _ in range(100):
                if proc.poll() is not None: raise AssertionError(log.read_text())
                try:
                    snap()
                    break
                except subprocess.CalledProcessError:
                    time.sleep(0.05)
            else: raise AssertionError(log.read_text())
            config(interfaceName='test-wifi', connectivity=4)
            assert not snap()['portal'] and not snap()['buttonVisible']
            before = snap()['checks']; time.sleep(0.25)
            assert snap()['checks'] == before, 'normal connectivity must not poll'
            config(connectivity=2)
            assert snap()['portal'] and snap()['buttonVisible'] and not snap()['commands']
            ipc('stale'); assert not snap()['commands']
            before = snap()['checks']; time.sleep(0.25)
            assert snap()['checks'] > before, 'portal must poll with all panels closed'
            ipc('capture', str(work / 'portal.png')); time.sleep(0.15)
            # Exercise the actual NetworkPanel handler, including exclusive keyboard release.
            ipc('openPanel'); time.sleep(0.1)
            ipc('activate'); result = snap()
            assert result['commands'] == [['xdg-open', 'http://ping.omacom.io/nm-check.txt']]
            assert result['closedBeforeLaunch']
            config(connectivity=4)
            before = snap()['checks']; time.sleep(0.25)
            assert not snap()['portal'] and snap()['checks'] == before
            config(connectivity=3)
            assert not snap()['portal']
            before = snap()['checks']; time.sleep(0.25)
            assert snap()['checks'] > before
            config(connectivity=2, connectivityCheckEnabled=False)
            assert not snap()['portal'] and not snap()['limited'] and snap()['connectivity'] == 0
            before = snap()['checks']; time.sleep(0.25)
            assert snap()['checks'] == before
            config(connectivityCheckEnabled=True)
            assert snap()['portal'] and snap()['checks'] > before
            config(canCheckConnectivity=False)
            assert not snap()['portal']
            config(canCheckConnectivity=True, wired=True, interfaceName='test-ethernet')
            assert not snap()['portal'] and not snap()['limited']
            # Connexion principale (icône du tray, graphe) : route par défaut, sinon (VPN) le filaire d'abord.
            assert (snap()['primary'], snap()['primaryWired']) == ('wired', 'test-ethernet'), snap()
            config(interfaceName='nordlynx')
            assert (snap()['primary'], snap()['primaryWired']) == ('wired', 'test-ethernet'), snap()
            config(interfaceName='test-wifi')
            assert (snap()['primary'], snap()['primaryWired']) == ('wifi', ''), snap()
            # VPN porté par le Wi-Fi, câble d'un réseau local sans passerelle : le Wi-Fi, accès limité compris (portail).
            config(defaultRoutes=['tun0', 'test-wifi'])
            assert (snap()['primary'], snap()['primaryWired']) == ('wifi', ''), snap()
            assert snap()['limited'] and not snap()['wiredLimited'], snap()
            config(defaultRoutes=['tun0', 'test-ethernet', 'test-wifi'])
            assert (snap()['primary'], snap()['primaryWired']) == ('wired', 'test-ethernet'), snap()
            assert not snap()['limited'] and snap()['wiredLimited'], snap()
            # Détails du câble lus à sa connexion, panneau fermé (pont de la route) ; port d'un pont : la route du pont. Chaque
            # lecture (sh + nmcli) attendue jusqu'à son résultat : celle de la déconnexion finie avant d'effacer.
            def wait_for(check, timeout=3.0):
                end = time.monotonic() + timeout
                while not check(snap()) and time.monotonic() < end: time.sleep(0.05)
                return snap()
            config(wiredDetails={}); config(wired=False); wait_for(lambda s: 'test-ethernet' in s['details'])
            config(wiredDetails={}); config(wired=True)
            assert 'test-ethernet' in wait_for(lambda s: 'test-ethernet' in s['details'])['details'], snap()
            config(wiredDetails={'test-ethernet': {'ipIface': 'br0'}}, defaultRoutes=['br0', 'test-wifi'])
            assert (snap()['primary'], snap()['primaryWired']) == ('wired', 'test-ethernet'), snap()
            # Entrée périmée (lue câble débranché, avant son pont) : relue à la connexion.
            config(wiredDetails={}); config(wired=False); wait_for(lambda s: 'test-ethernet' in s['details'])
            config(wiredDetails={'test-ethernet': {'ipIface': 'stale0'}}); config(wired=True)
            assert wait_for(lambda s: s['ipIface'] == 'test-ethernet')['ipIface'] == 'test-ethernet', snap()
            config(wiredDetails={}, interfaceName='test-ethernet')
            config(wired=False, joined=False)
            assert not snap()['portal'] and snap()['primary'] == '', snap()
            before = snap()['checks']; config(joined=True)
            assert snap()['portal'] and snap()['checks'] > before
            assert snap()['primary'] == 'wifi', snap()
            config(connectivity=4)
            before = snap()['checks']
            ipc('panels', 'false', '1'); time.sleep(0.04)
            assert snap()['checks'] == before, 'hover preview must not request a check'
            assert snap()['scanner'], 'hover preview must list the networks (scanner on)'
            ipc('panels', 'false', '0'); time.sleep(0.04)
            assert not snap()['scanner'], 'scanner off once the panel is closed'
            ipc('panels', 'false', '1'); time.sleep(0.04)
            ipc('panels', 'true', '1'); time.sleep(0.04)
            assert snap()['checks'] > before
            # Changement de Wi-Fi connecté panneau réseau ouvert : onConnectedWifiChanged doit appeler readLink()
            # (pas linkQuery.running) et rafraîchir wifiBitrate / wifiAddress immédiatement (< 1,5 s, bien avant detailsInterval 5 s).
            config(joined=False)
            nmcli_link.write_text('866 Mbit/s\n192.168.1.42/24\n')
            config(joined=True)
            s = wait_for(lambda cur: cur['wifiBitrate'] == '866 Mbit/s' and cur['wifiAddress'] == '192.168.1.42', timeout=1.5)
            assert s['wifiBitrate'] == '866 Mbit/s' and s['wifiAddress'] == '192.168.1.42', s
            nmcli_link.unlink()
            ipc('panels', 'true', '2')
            config(connectivity=2)
            before = snap()['checks']; time.sleep(0.32)
            assert 2 <= snap()['checks'] - before <= 4, 'one timer across multiple panels'
            form_test(ipc, nmcli_log, notify_log, work)
            # Visibilité croisée réelle : NetworkPanel (aperçu -> épinglage direct) + MonitorPanel + VpnPanel + destruction propre.
            ipc('closePanel'); ipc('destroyPanel'); time.sleep(0.05)
            config(connectivity=4, wifiEnabled=True, wired=True)
            s = snap()
            assert not s['networkPanelOpen'] and not s['monitorPanelOpen'] and not s['vpnPanelOpen'] and s['openPanelsCount'] == 0, s
            assert not s['scanner'] and not s['wifiDetailsPolling'] and not s['wiredDetailsPolling'], s
            ipc('setMonitorOpen', 'true'); time.sleep(0.08)
            s = snap()
            assert s['monitorPanelOpen'] and s['trafficPanelOpen'] and not s['networkPanelOpen'], s
            assert not s['scanner'] and not s['wifiDetailsPolling'] and not s['wiredDetailsPolling'], s
            # NetworkPanel en aperçu puis épinglage direct (sans fermer) pendant que MonitorPanel est ouvert.
            ipc('openPanel'); ipc('closePanel'); time.sleep(0.05)
            before = snap()['checks']
            ipc('previewPanel'); time.sleep(0.08)
            s = snap()
            assert s['networkPanelOpen'] and not s['networkPanelPinned'] and s['monitorPanelOpen'] and s['trafficPanelOpen'], s
            assert s['scanner'] and s['wifiDetailsPolling'] and s['wiredDetailsPolling'], s
            assert s['checks'] == before, s
            ipc('reopenPanel'); time.sleep(0.08)   # transition directe aperçu -> épinglage
            s = snap()
            assert s['networkPanelOpen'] and s['networkPanelPinned'] and s['checks'] > before, s
            # Fermer NetworkPanel pendant que MonitorPanel reste ouvert : minuteries réseau arrêtées, monitorPanelOpen conservé.
            ipc('closePanel'); ipc('destroyPanel'); time.sleep(0.05)
            s = snap()
            assert not s['networkPanelOpen'] and not s['networkPanelPinned'] and not s['scanner'], s
            assert not s['wifiDetailsPolling'] and not s['wiredDetailsPolling'], s
            assert s['monitorPanelOpen'] and s['trafficPanelOpen'], s
            # Fermer MonitorPanel puis ouvrir/détruire sans fuite.
            ipc('setMonitorOpen', 'false'); time.sleep(0.05)
            s = snap()
            assert not s['monitorPanelOpen'] and not s['trafficPanelOpen'] and s['openPanelsCount'] == 0, s
            ipc('setMonitorOpen', 'true'); time.sleep(0.05)
            ipc('destroyMonitor'); time.sleep(0.05)
            s = snap()
            assert not s['monitorPanelOpen'] and s['openPanelsCount'] == 0, s
            # VpnPanel réel : ouverture, changement d'onglet, fermeture et destruction sans fuite.
            ipc('openVpnPanel', 'tailscale'); time.sleep(0.08)
            s = snap()
            assert s['vpnPanelOpen'] and s['vpnTab'] == 'tailscale', s
            ipc('setVpnTab', 'zerotier'); time.sleep(0.05)
            s = snap()
            assert s['vpnPanelOpen'] and s['vpnTab'] == 'zerotier', s
            ipc('closeVpnPanel'); time.sleep(0.05)
            s = snap()
            assert not s['vpnPanelOpen'] and s['vpnTab'] == '' and s['openPanelsCount'] == 0, s
            ipc('openVpnPanel', 'tailscale'); time.sleep(0.08)
            ipc('destroyVpnPanel'); time.sleep(0.05)
            s = snap()
            assert not s['vpnPanelOpen'] and s['vpnTab'] == '' and s['openPanelsCount'] == 0, s
            config(wifiEnabled=False)
            assert not snap()['portal']
            before = snap()['checks']; time.sleep(0.25)
            assert snap()['checks'] == before
            # Journal en couleurs : codes ANSI retirés avant le filtre des catégories.
            lines = [re.sub(r'\x1b\[[0-9;]*m', '', line) for line in log.read_text().splitlines()]
            errors = [line for line in lines if ('WARN' in line or 'ERROR' in line)
                      and 'qt.qpa.services:' not in line and 'qt.qpa.wayland.textinput:' not in line
                      and 'Quickshell was built against Qt ' not in line]
            assert not errors, '\n'.join(errors)
            print('PASS QML: portal/full/limited, guarded click, browser argv, polling, disabled checks/radio, route attribution, primary connection, reconnect, preview/pinned, multiple panels')
            for name in ('portal', 'enterprise-form', 'enterprise-refused'):
                if (work / f'{name}.png').exists():
                    print('Capture:', work / f'{name}.png')
                else:
                    print(f'Capture {name} indisponible : banc sans rendu ou fenêtre masquée.')
        finally:
            stop_group(proc)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--setup-only', action='store_true')
    parser.add_argument('--unit-only', action='store_true')
    parser.add_argument('--keep', type=Path, help='Keep logs and capture in this new directory')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='qs-network-test-') as tmp:
        work = Path(tmp)
        installation_test(work)
        concurrent_installation_test(work)
        try:
            if not args.setup_only:
                traffic_unit_test(work)
                if not args.unit_only:
                    qml_test(work)
        finally:
            if args.keep: shutil.copytree(work, args.keep, symlinks=True)
