# Développement

Savoir-faire pour modifier le bureau sans le casser. Version cible : **Quickshell 0.3.2**, Qt 6.

## Répartition documentaire

| Document | Fonction principale |
|---|---|
| `CLAUDE.md` | Règles permanentes de travail, contraintes et protection |
| `PROGRESS.md` | Reprise immédiate du développement (~150–300 lignes) |
| `BACKLOG.md` | Fonctionnalités et améliorations futures |
| `docs/ARCHITECTURE.md` | Structure et responsabilités du code |
| `docs/DEVELOPMENT.md` | Bureau réel, bancs d'essai, table des tests et pièges |
| `docs/THEME.md` | Règles graphiques (`config/Theme.qml` porte les valeurs) |
| `docs/PERFORMANCE.md` | Mesures et décisions de performance |
| `docs/archive/` | Historique détaillé figé (à n'ouvrir qu'au besoin) |

## Le bureau réel

- `~/.config/quickshell/desktop` → ce dépôt. L'instance de la session est lancée par `scripts/desktop.sh` (autostart de Sway et
  d'Hyprland, `dotfiles/`), qui la relance après un arrêt (abandon après 5 arrêts en une minute).
- **Chaque fichier QML sauvegardé dans le dépôt recharge à chaud le vrai bureau** (barres, fonds, services), **sauf session
  verrouillée** (`LockScreen.qml` : `watchFiles` coupé) : la copie reste sans effet jusqu'au rechargement suivant après
  déverrouillage. Vérifier avec `scripts/ipc.sh lock isLocked` (le `LockedHint` de logind reste à `no`). Une relance
  (`scripts/dev.sh`) pendant le verrouillage reverrouille (`QS_LOCK_STATE`) : vu le 2026-11-18, mais à éviter sans besoin.
- Commandes : `scripts/dev.sh` (= `desktop.sh restart`, affiche les erreurs du démarrage), `scripts/dev.sh stop`, `scripts/dev.sh log`,
  `scripts/desktop.sh pid`. Journal : `$XDG_RUNTIME_DIR/qs-desktop.<session>.log`. Relance au clavier : `$mod+Ctrl+W`.
- Raccourcis → `scripts/ipc.sh <cible> <fonction> [args]` : `qs ipc --pid <instance de la session>`, 2 s au plus, sinon échec et
  repli natif (`$mod+N`).
- **Jamais `-c desktop`** dans un test ou un `kill` : toutes les copies du dépôt portent `//@ pragma ShellId desktop`, `qs list -c desktop`
  les voit toutes (incident du 2026-11-03 : un `kill -SEGV` de test a touché le vrai bureau). Viser par `--pid`.
- Variables du processus : `scripts/qs-env.sh` (sourcé par `desktop.sh`), mesures dans `docs/PERFORMANCE.md`.

## Méthode

1. **Préparer sur une copie du dépôt** (scratchpad), tester sur un banc, puis copier les fichiers d'un seul coup dans le dépôt.
   Jamais d'expérience écrite directement dans le dépôt (incident du 2026-11-04 : un `WeakMap` a planté le bureau 5 fois, abandon
   de la surveillance, ~5 min sans barres ni fonds).
2. Sur le banc, lire **toutes** les lignes WARN/ERROR d'un **démarrage complet**, pas seulement d'un rechargement à chaud (une boucle
   de liaison n'apparaissait qu'au démarrage complet).
3. Après la copie : instance réelle vivante (`scripts/desktop.sh pid`, `qs log --pid`), 3 barres et 3 fonds (captures `scripts/shot.sh`).
   Plusieurs fichiers copiés : le rechargement à chaud peut partir avant la fin de la copie (2026-12-04 : `Vpn is not defined`
   après « Configuration Loaded ») ; toute erreur de ce genre → `scripts/dev.sh` (démarrage complet).
4. Si les écrans ou les espaces sont touchés : `scripts/test-outputs.sh sway` et `scripts/test-outputs.sh hyprland` (0 échec).
5. Un banc ne prouve pas le focus clavier : vérifier l'ouverture des popups sur la vraie session avant d'annoncer un succès.
6. **Revue en boucle** (quand demandée) : revue de code du harness (§ « Revue de code selon le harness ») sur les fichiers entiers, chaque constat reproduit sur banc avant
   correction (contre-épreuve sur l'ancien code), un commit par passe, arrêt quand une passe ne trouve plus que du négligeable.
   Chaque passe juge aussi l'altitude : une solution native ou plus courte remplacerait-elle le code revu (`CLAUDE.md`, règle 6) ?
   Partir de l'usage réel (applications, réglages, chemins vraiment utilisés) ; ignorer les rapports en retard sur du code remplacé.
7. **Jamais d'action `nordvpn`** (connexion, déconnexion, réglage), ni sur le vrai système ni sur banc : faux `nordvpn` qui transmet
   les lectures et simule les actions. Consigne à transmettre à tout sous-agent, avec celles des bancs.
8. Ne pas laisser traîner d'instance de test : l'arrêter avec tout son groupe de processus (bus privés, `gdbus monitor`).

## Revue de code selon le harness

Trois harnesses travaillent sur ce dépôt et lisent les mêmes règles (`CLAUDE.md` ; Codex et Antigravity par `AGENTS.md`). Seul
l'outil de revue change : utiliser celui du harness où l'on tourne. En cas de doute :
`env | grep -oE '^(CLAUDECODE|CODEX_[A-Z_]*|ANTIGRAVITY_[A-Z_]*)=' | sort -u`.

| Harness | Reconnu à | Revue | Revue indépendante (contexte neuf) |
|---|---|---|---|
| Claude Code | `CLAUDECODE` | `/code-review [effort]` intégré (`high`, `xhigh`) | — |
| Codex | variables `CODEX_*` | `/review` intégré (changements non commités, branche de base, commit, consignes libres) | skill système `review-agent` |
| Antigravity | variables `ANTIGRAVITY_*` | skill `/agent-skills:code-review-and-quality` | sous-agent `code-reviewer` |

- Antigravity : plugin `agent-skills` d'Addy Osmani (open source, pas un produit Google), installé hors dépôt, par machine :
  `agy plugin install https://github.com/addyosmani/agent-skills.git` (`~/.gemini/config/plugins/`, aucun hook actif). Son
  raccourci `/review` n'apparaît pas dans agy 1.x (limite connue de la conversion des commandes) : nom complet ci-dessus.
- Quel que soit l'outil : donner la cible exacte (plage de commits `A..B` sur `master`, ou branche contre `master` via `git merge-base`), les fichiers
  entiers et les règles de `CLAUDE.md` (charte, natif d'abord, règle 6) ; la revue ne touche ni au bureau réel ni au compositeur.
  Puis méthode du point 6 : chaque constat reproduit sur banc avant correction.

## Bancs d'essai

Les bancs tournent dans des répertoires temporaires isolés (perdus au redémarrage). Une petite bibliothèque interne,
`scripts/tests/bench.py` (complétée par `scripts/tests/wayland_input.py` pour les périphériques Wayland virtuels et
testée par `scripts/test-bench-helpers.py`), mutualise les étapes communes : copie du dépôt, environnement XDG nettoyé
avec **configuration explicite du thème d'icônes du banc** (`Papirus-Dark` par défaut via `XDG_CONFIG_HOME/qt6ct/qt6ct.conf`,
`QT_QPA_PLATFORMTHEME=qt6ct` et `gtk-3.0/settings.ini`, sans dépendre de `~/.config`), neutralisation des commandes
sensibles et des CLI d'agents (`nordvpn`, `systemctl`, `brightnessctl`, `notify-send`, `agy`, `codex`, `claude`, `grok`),
lancement Sway headless ou Hyprland imbriqué (simple ou multi-écran avec contrôle anti-écrans physiques), démarrage
Quickshell sur bus D-Bus privé avec PID vérifié, IPC par `--pid`, nettoyage des groupes de processus / montages FUSE et
analyse des journaux sans codes ANSI (`analyze_log` / `assert_clean_log` **signale séparément** l'écart de version Qt
connu `Quickshell was built against Qt …` sur une ligne `NOTE` dédiée tout en continuant d'échouer sur toute vraie erreur
ou avertissement QML/runtime). `test-notifications.py`, `test-wallpapers.py`, `test-bar.py`, `test-overview.py`,
`test-screenshot.py`, `test-reminders.py` et `test-overview-layout.py` reposent dessus (et `test-cpu.py`,
`test-gpu-qml.py`, `test-idle-lock.py` utilisent son contrôle de journal strict). Chaque scénario conserve ses propres
interactions, simulations métier et assertions. Reprendre le bloc d'environnement de `scripts/test-outputs.sh` pour les
scripts shell.

**Sway isolé (headless)** — lançable depuis n'importe quelle session :
- `WLR_BACKENDS=headless WLR_RENDERER=pixman sway`, écrans virtuels `swaymsg create_output` puis `output HEADLESS-N pos … res …`.
- Exporter **`SWAYSOCK` et `I3SOCK`** (le même socket) et retirer `HYPRLAND_INSTANCE_SIGNATURE` : `Quickshell.I3` lit `I3SOCK` d'abord ;
  sans lui, l'instance du banc parle au vrai Sway sans que `swaymsg` le montre. Contrôle : `qs ipc --pid $pid call outputs blocks`
  doit lister des `HEADLESS-*`.
- Instance : `QS_TEST=1 XDG_STATE_HOME=… XDG_CACHE_HOME=… GIO_USE_VFS=local GVFS_DISABLE_FUSE=1 dbus-run-session -- qs -p <copie>`.
  `QS_TEST` coupe montage automatique, reconnexion Bluetooth et agent polkit ; état et cache à part (sinon partagés avec le vrai
  bureau par le `ShellId`) ; le PID à viser est celui de `qs`, enfant de `dbus-run-session`. Le bus système reste le vrai.
- La veille de l'instance de test éteint les écrans virtuels et `grim` bloque : `swaymsg output '*' power on` ou inhibition.
  Idem sur les vrais écrans en veille : lire `power` dans `swaymsg -t get_outputs` avant `grim`.

**Hyprland imbriqué** — dans la session Hyprland (sous Nvidia, le mode headless n'alloue aucune image ; imbriqué dans Sway : refusé,
`xdg_wm_base` v5) : une fenêtre s'ouvre le temps du test. Régler le banc comme la vraie config, en particulier `cursor.no_warps` ;
déplacer le pointeur comme un vrai geste (sinon `follow_mouse` rend le focus au dernier écran visé : échecs aléatoires).
Changer position ou échelle d'un écran à chaud (`hl.monitor` par `hyprctl eval`) n'émet ni `monitoradded` ni `configreloaded` :
`Compositor.outputs` garde l'ancienne géométrie ; démarrer le banc avec la disposition voulue.

**Écran de connexion** — sur le Sway headless, `qs -p <copie>/greeter.qml` avec `GREETD_SOCK` (faux greetd) et `QS_GREETER_DIR`
(dossier d'état et fonds exportés, au lieu de `/var/lib/qs-desktop`) ; le bureau du banc exporte ses fonds sous `QS_GREETER_DIR` aussi.
`fakegreet` n'est pas dans le paquet Arch : faux greetd en Python (protocole de `greetd-ipc(7)` : longueur u32 native + JSON ;
`create_session` → `auth_message` secret, réponse « good » → `success`, sinon `auth_error` ; `start_session` journalisé, rien n'est
lancé). Chaîne complète : `scripts/greeter.sh` avec `WLR_BACKENDS=headless WLR_RENDERER=pixman` et
`__EGL_VENDOR_LIBRARY_FILENAMES=…/50_mesa.json` (sinon `qs-env.sh` impose l'EGL Nvidia, sans contexte sur un Sway logiciel). **Toujours
neutraliser `systemctl` de `services/Session.qml` dans la copie** (boutons éteindre / redémarrer / veille de l'écran de connexion et du
verrouillage).

**Entrées et applications factices** (outils hors dépôt, à recréer) :
- clics et frappe : client Wayland `zwlr_virtual_pointer_v1` + `zwp_virtual_keyboard_v1` (pywayland ; liaisons générées par
  `python -m pywayland.scanner` depuis les XML de wlr-protocols, clavier `xkbcli compile-keymap`) ; `swaymsg seat - cursor press`
  n'atteint pas les surfaces Qt. Avec plusieurs écrans, les coordonnées absolues portent sur toute la disposition ; sans périphérique
  de pointage, Sway n'envoie aucun événement de pointeur ; garder le client vivant (sinon le survol tombe) ;
- tray : StatusNotifierItem en Python + `Dbusmenu` ;
- audio : sortie `module-null-sink` ; verrouillage : PAM factice (`pam_exec`, `pam_echo`) ;
- web apps : profil Chromium jetable, page pilotée par DevTools, sites simulés (`--host-resolver-rules`). Ne jamais lancer
  `swaymsg exec chromium` depuis un banc : le `PATH` n'est pas transmis, c'est le vrai Chromium qui s'ouvre.
- mémoire : `MALLOC_CONF=junk:free` révèle les accès à de la mémoire libérée.

## Scripts (`scripts/`)

| Script | Rôle |
|---|---|
| `desktop.sh` | lance et surveille le bureau de la session ; `restart`, `stop`, `log`, `pid` |
| `dev.sh` | raccourci de `desktop.sh restart` / `stop` / `log` |
| `ipc.sh` | `qs ipc call` des raccourcis vers l'instance de la session (par PID) |
| `qs-env.sh` | variables du processus Quickshell (allocateur, atlas…) |
| `test-outputs.sh [sway\|hyprland]` | répartition dynamique des espaces sur banc isolé, ~45 contrôles |
| `test-overview.py [sway\|hyprland] [captures]` | vue d'ensemble (Super) : Super seul / Super+W, recherche + Entrée, clic sur une fenêtre et sur le vide, Tab, Échap ; focus, espace, pointeur au centre |
| `shot.sh <nom> [sortie\|géométrie]` | capture `grim` dans `.shots/` |
| `crop.sh <image> <géométrie>` | recadrage ImageMagick |
| `perf.sh snap\|idle\|ab` | mesures mémoire / CPU (`docs/PERFORMANCE.md`) |

## Parcours de test

Trois parcours graduels construits à partir des scripts existants, sans nouveau lanceur à maintenir :

| Parcours | Quand le lancer | Contenu |
|---|---|---|
| **Rapide** | À chaque modification | Syntaxe, tests ciblés et outils communs du banc |
| **Fonctionnel** | Avant de valider une phase | Parcours utilisateur concerné sur bureau isolé, démarrage complet et rechargement |
| **Complet** | Avant une validation générale | Sway et Hyprland, configurations d’écran, mesures de référence et contrôles matériels pertinents |

**Rapide** (quelques secondes, sans compositeur Wayland) :
```sh
python3 -m py_compile scripts/tests/bench.py scripts/test-*.py
python3 scripts/test-bench-helpers.py
python3 scripts/test-service-mocks.py
# + tests ciblés de la zone touchée (exemples) :
python3 scripts/test-overview-layout.py
python3 scripts/test-screenshot.py --unit-only
python3 scripts/test-clirunner.py
python3 scripts/test-monitor.py
python3 scripts/test-agenda.py
python3 scripts/test-notifs-icons.py
python3 scripts/check-publication.py HEAD <base>
```

**Fonctionnel** (avant de valider une phase — bureau isolé, démarrage complet et rechargement à chaud) :
```sh
# Exécuter les bancs du domaine modifié (ex. barre, vue d'ensemble, captures, rappels, notifications, fonds) :
python3 scripts/test-bar.py --mode all --compositor sway
python3 scripts/test-overview.py sway
python3 scripts/test-screenshot.py --compositor sway
python3 scripts/test-reminders.py
python3 scripts/test-notifications.py --compositor sway
python3 scripts/test-wallpapers.py --compositor sway
# Démarrage complet + rechargements à chaud + isolation :
python3 scripts/test-service-lifecycle.py --compositor sway
python3 scripts/test-bench-isolation.py
python3 scripts/check-publication.py HEAD <base>
```

**Complet** (avant une validation générale — parité Sway + Hyprland, multi-écran/échelles, mesures et matériel) :
```sh
# Parité Sway et Hyprland + configurations d'écran et échelles :
scripts/test-outputs.sh sway && scripts/test-outputs.sh hyprland
python3 scripts/test-bar.py --mode all --compositor sway
python3 scripts/test-bar.py --mode all --compositor hyprland
python3 scripts/test-overview.py sway && python3 scripts/test-overview.py hyprland
python3 scripts/test-screenshot.py --compositor both
python3 scripts/test-notifications.py --compositor sway --scale 1.5 --height 720
python3 scripts/test-notifications.py --compositor hyprland
python3 scripts/test-wallpapers.py --compositor sway --scale 1.5
python3 scripts/test-wallpapers.py --compositor hyprland
python3 scripts/test-reminders.py
python3 scripts/test-charging.py --compositor sway && python3 scripts/test-charging.py --compositor hyprland
python3 scripts/test-service-lifecycle.py --compositor sway && python3 scripts/test-service-lifecycle.py --compositor hyprland
python3 scripts/test-cpu.py && python3 scripts/test-gpu-qml.py && python3 scripts/test-idle-lock.py
# Mesures de référence (docs/PERFORMANCE.md) et contrôles matériels pertinents :
scripts/perf.sh snap
python3 scripts/test-cpu.py --live   # optionnel : sonde thermique CPU requise (arrêt auto à 80 °C)
# + vérifications manuelles ciblées listées dans PROGRESS.md (et VM d'installation si install.sh / boot touchés).
```

## Table des tests par domaine

Sélectionner les tests selon la zone modifiée. **Local** : sans compositeur Wayland ; **Banc isolé** : Sway headless et/ou
Hyprland imbriqué + bus privé ; **Matériel réel** : vérification manuelle sur la machine cible.

| Domaine | Local (sans compositeur) | Banc graphique isolé | Matériel réel |
|---|---|---|---|
| **Média** | `test-service-mocks.py` | `test-media.py`, `test-bar.py`, `test-notifications.py`, `test-reminders.py` | Touches média, players réels |
| **Batterie & charge** | `test-battery.py`, `test-service-mocks.py`, `test-lid-power.py` | `test-charging.py --compositor sway\|hyprland`, `test-bar.py` | Seuils 30 % / 15 %, secteur/dock laptop |
| **Réseau & Wi-Fi** | `test-network.py --setup-only`, `test-openconnect.py --setup-only`, `test-zerotier.py`, `test-samba.py` | `test-network.py`, `test-openconnect.py` (tous deux sous compositeur isolé) | Portail captif réel, Wi-Fi/câble, VPN KAUST |
| **Écrans & vue d'ensemble** | `test-overview-layout.py`, `test-workspace-startup.py` | `test-outputs.sh [sway\|hyprland]`, `test-overview.py [sway\|hyprland]` | Câble physique, capot fermé/ouvert, Super 300 ms |
| **Veille & verrouillage** | `test-sleep.py`, `test-idle-inhibit.py` | `test-idle-lock.py`, `test-sleep-mode.py` | Veille réelle, hibernation, LED clavier, réveil |
| **Luminosité** | — | `test-brightness.py` (offscreen + Sway DRM factice) | Capot laptop sur dock, rétroéclairage eDP |
| **Multiroom & audio** | `test-multiroom-handoff.py --auth-only`, `dbus-run-session -- python3 scripts/test-audio.py` | `test-multiroom-handoff.py`, `test-snapcast.py` | AirPlay 2 iPhone, DAC USB, synchro pièces |
| **Origine des fenêtres** | `test-open-origin.py`, `test-browser-links.py` | — | Clics de liens réels (Thunderbird/Steam/web apps) |
| **Capture d'écran** | `test-screenshot.py --unit-only` | `test-screenshot.py --compositor sway\|hyprland\|both` | Touche Impr. multi-écran réel |
| **Agenda, notifications & agents** | `test-agenda.py`, `test-notifs-icons.py`, `test-agent-usage.py` | `test-notifications.py --compositor sway\|hyprland`, `test-reminders.py` | Événement Thunderbird réel, centre avec trousseau |
| **Barre & fonds d'écran** | `test-service-mocks.py`, `test-bench-helpers.py` | `test-bar.py --mode deterministic\|resilience\|all --compositor sway\|hyprland`, `test-wallpapers.py --compositor sway\|hyprland`, `test-wayland-input.py` | Rendu 1280–3440 px, échelle 1 / 1,5 |
| **Installation & publication** | `test-install.py`, `test-uninstall.py`, `test-codex-toml.py`, `test-publication.py`, `test-sync-repo.py`, `test-bench-isolation.py`, `test-reflector.py`, `test-greeter-cleanup.py`, `check-publication.py` | — | VM Arch vierge / chiffrée / UKI, laptop |
| **Services & matériel** | `test-gpu.py`, `test-monitor.py`, `test-clirunner.py`, `test-desktop-env.py`, `dbus-run-session -- python3 scripts/test-bluetooth-profiles.py` | `test-service-lifecycle.py --compositor sway\|hyprland`, `test-cpu.py`, `test-gpu-qml.py` | Appairage Bluetooth, USB LUKS, VRAM en jeu |

## Compte rendu de fin de phase

Format concis recommandé pour les bilans d'agents (sans recopier l'intégralité des commandes dans tous les documents) :

```markdown
## Phase terminée

- **Révision** : `<hash>`
- **Objectif** : …
- **Cause identifiée** : …
- **Fichiers modifiés** : …
- **Tests réussis** : …
- **Tests en échec** : …
- **Limites restantes** : …
- **État du bureau réel** : …
- **Prochaine étape** : …
```

## Tests ciblés de robustesse

- `python3 scripts/test-openconnect.py [--setup-only] [--shots <dossier>]` : outil root du tunnel (arguments refusés, cookie
  sur l'entrée standard seulement, serveurs de la liste root seulement, sans empreinte imposée, arrière-plan, déconnexion propre, PID étranger jamais tué, interface sans tunnel reconnu, tube fermé), `openconnect-setup.sh` en
  arborescence jetable (idempotence, droits, actions polkit, liste des serveurs tirée de profils de test), puis services OpenConnect et NmVpn réels avec `openconnect`,
  `pkexec`, `ip`, `nmcli`, `notify-send`, `secret-tool` (trousseau dans un fichier du test) et `nordvpn` factices et `Network`
  factice, appelé par son chemin (trousseau : demande, enregistrement, réutilisation, mot de passe changé, plus renvoyé ;
  serveur hors liste ; commande introuvable ; tunnel tombé seul puis reconnexion lente ; mot de passe refusé, annulation, aussi pendant la lecture du trousseau, refus
  polkit, échec du tunnel, connexion, profil lancé retenu (même hôte, redirection, rechargement réel),
  passerelle hors liste, liste lue à l'ouverture du panneau, déconnexion qui ne démarre pas, déconnexion, formulaire, profils relus à chaud, VPN NetworkManager). La
  partie QML demande un compositeur de banc (Sway headless : `SWAYSOCK`, `I3SOCK`, `WAYLAND_DISPLAY` du banc). Aucun VPN réel.

- `python3 scripts/test-notifications.py [--compositor sway|hyprland] [--scale 1.5] [--height 720] [--shots .shots]` :
  panneau et service Notifs réels sur bus privé, média et session factices ; hauteur adaptée, commandes fixes, molette,
  glissement du curseur, dépliage, suppressions, navigation clavier jusqu’à la dernière ligne et Échap, 105 notifications
  D-Bus réelles, limite de 100 entrées, rechargement et aperçu / marquage vu. L’adresse du bus privé est transmise aux
  clients et le PID du serveur est vérifié avant tout envoi ; arrêt explicite si le destinataire diffère du Quickshell du banc.
  Les captures sont factices ; aucun historique réel effacé. QtTest retiré avant le rechargement (singleton non rechargeable).

- `dbus-run-session -- python3 scripts/test-audio.py` : service Audio, PipeWire et WirePlumber privés ; ancienne destination
  persistée puis politique native, deux / trois sorties, rafales paires / impaires, volumes et coupures conservés,
  exception manuelle / réouverture, flux protégé, application suspendue / fermée, retrait de sortie et absence de matériel.
  Icônes des sorties (dont casque/enceintes BlueZ simulés), contenu/volume/muet de la notification, balisage échappé,
  sélections silencieuses et absence de notification pour les rafales sans changement.
  Un faux `pw-metadata` détecte tout retour d’un helper dans le service. Aucun accès à l’audio de la session.

- `python3 scripts/test-wallpapers.py` : service et sélecteur réels sur Sway isolé ; regroupement Core Lab, résolution physique,
  échelle fractionnaire, replis, choix par écran, persistance et changement de profil, dossier ou variante absents.
  `--compositor hyprland` utilise un Hyprland imbriqué et un écran headless 1920×1200 ; aucun autostart réel.
  Les deux bancs vérifient aussi le panneau latéral (placement, seuil 2559/2560 px, écrans étroits, commandes fixes,
  défilement, catégorie vide, panoramas/triptyques et ouverture sur un autre écran), les scans inchangés sans empreinte
  supplémentaire ni remplacement du modèle,
  les fichiers ajoutés / modifiés / supprimés, les écritures de vignettes en cours et le changement de dossier.
  `--scale 1.25|1.5|2` démarre avec un écran logique 1920×1200 ; contrôle des dimensions PNG, callbacks périmés, fermeture
  pendant une capture et régénération d’un cache corrompu. Les bascules chaudes conservent les cellules existantes.
  `--shots .shots` enregistre les vues laptop et ultra-large ; `QS_TEST_WALLPAPERS` peut désigner une bibliothèque existante
  lue seulement depuis le banc (sélection et caches isolés).

- `python3 scripts/test-service-lifecycle.py [--compositor sway|hyprland]` : vrais services Bluez et FileOps,
  BlueZ simulé sur bus système/session privés, fenêtres GTK factices, commandes VPN/alimentation et notifications factices.
  Vérifie absence/apparition/retrait de l’adaptateur, activité et reconnexion silencieuse, appairage non encore suivi par
  `paired`, titre de progression actualisé, question et retrait de sa notification ; puis démarrage complet et six
  rechargements pendant des changements natifs continus. `--source <copie initiale> --expect-warnings` exige les deux
  avertissements d’origine en contre-épreuve. Diagnostics des services absents du bus privé conservés ; avertissement
  préexistant de `Tailscale.qml:176` au démontage signalé séparément, hors du périmètre Bluez/FileOps.

- `python3 scripts/test-bar.py [--mode deterministic|resilience|all] [--compositor sway|hyprland]` : barre réelle sur Sway headless ou Hyprland imbriqué avec services entièrement simulés (`scripts/tests/bar/`), horloge et locale figées ; mode `deterministic` (seuils `compactLevel` au pixel près, écarts bornés, croissance du tray) et mode `resilience` (`1250–3440 px`, 4 régimes d'élision média, mutations matérielles et absence de services) ; 0 erreur PipeWire, 0 avertissement QML.
- `python3 scripts/test-brightness.py` : service réel et curseur hors écran, sysfs et `brightnessctl` factices ; crans,
  arrondis matériels (10000/64/16 niveaux + repli non-DRM), minimum non nul, rafales, changements externes et échecs ; puis banc Sway
  headless avec connecteur DRM factice (démarrage dalle désactivée/capot fermé, réouverture, veille DPMS, annulation en vol). Aucune écriture réelle.

- `dbus-run-session -- python3 scripts/test-bluetooth-profiles.py` : service Bluez réel, appareils et commandes factices ;
  profils disponibles, concurrence, échec/reprise, lancement impossible, déconnexion et réponse invalide. Aucun accès à l’audio réel.

- `python3 scripts/test-charging.py [--compositor sway|hyprland] [--scale 1.5] [--shots DOSSIER]` : carte réelle sur Sway headless ou Hyprland imbriqué, contrôleur simulé ;
  vrais modules batterie/réglages et LazyLoader partagé, clic depuis les deux accès, aperçu au survol / épinglage,
  fenêtre réellement active grâce à un clavier Wayland virtuel, navigation Tab puis Entrée/Espace sans focus forcé,
  clic extérieur, reprise par le bouton Retry, commandes désactivées pendant l’action et données de santé absentes ;
  préservation / départ / retour secteur, départ armé hors secteur, relance complète, refus d’autorisation sans fausse sélection
  ni boucle de reprise, clavier / aperçu / Échap ; installation / retrait dans une racine jetable et contrôle des confirmations
  du client natif. Relectures périodiques : texte, opacité, sélection, focus et géométrie stables ; choix pendant une lecture lente.
  `--no-native-keyboard` permet les contrôles visuels avec touches synthétiques sans pywayland : aucune preuve de focus
  natif ni de navigation Tab dans ce mode. Le mode par défaut conserve ces contrôles.
  Aucun changement de batterie réelle ; un banc qui utilise le client exige un bus système privé.

- `python3 scripts/test-battery.py` : service Battery réel, source de données simulée et `notify-send` factice ;
  couleurs, seuils 30 % / 15 %, urgence, absence de doublons et réarmement en charge. Aucune décharge ni notification réelle.

- `python scripts/test-reflector.py` : amorçage avant les paquets et gestion des miroirs avec sudo/pacman/systemctl factices ;
  simulation, options, échecs, reprise, idempotence, sauvegardes et restauration de l'état du timer. Aucun réseau ni sudo réel.
- `python scripts/test-greeter-cleanup.py` : retrait du greeter sur fichiers temporaires et commandes sudo/systemctl factices ;
  sauvegardes réseau/OpenRGB, fonds utilisateur, service actif, sauvegarde manquante et répétition.
- `python scripts/test-sleep.py` : vrai service Idle sur plateforme Qt offscreen, bus privé, services QML et commandes logind factices ;
  confirmation tardive du verrouillage, libération volontaire, réveil et relance des processus. Aucune suspension ni authentification.

- `python scripts/test-idle-lock.py` : IdleMonitor, verrou Wayland et DPMS réels sur Sway headless ; politiques laptop/desktop,
  confirmation tardive, annulation, refus, inhibitions Wayland/D-Bus et délai désactivé ; clavier éteint / rallumé par un faux
  `brightnessctl`. Aucun verrouillage de la vraie session, aucune écriture sur la vraie LED.

## VM d'installation (`install.sh` sur une machine neuve)

Image officielle Arch « basic » (`geo.mirror.pkgbuild.com/images/latest/`, empreinte `.SHA256` vérifiée ; compte `arch` / `arch`,
sshd actif, sudo sans mot de passe) gardée dans `~/.cache/qs-desktop-vm/` ; chaque essai sur un disque overlay jetable, QEMU lancé
en utilisateur (libvirt non touché) :

```sh
D=~/.cache/qs-desktop-vm; qemu-img create -f qcow2 -b $D/Arch-Linux-x86_64-basic-<date>.qcow2 -F qcow2 $D/test.qcow2
qemu-system-x86_64 -enable-kvm -cpu host -m 8192 -smp 6 -drive file=$D/test.qcow2,if=virtio \
  -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:2222-:22 -device virtio-vga,xres=1920,yres=1080 \
  -display none -vnc 127.0.0.1:15 -qmp unix:<dossier>/qmp.sock,server,nowait -daemonize
```

- SSH sans `sshpass` : `SSH_ASKPASS` (script qui affiche `arch`) + `SSH_ASKPASS_REQUIRE=force`, `setsid -w ssh -p 2222 arch@127.0.0.1`.
- Dépôt : `git bundle create … master` copié dans la VM puis cloné (version committée). Fixer un nom de machine
  (`hostnamectl set-hostname`) avant, comme archinstall : sinon NetworkManager prend celui du DHCP.
- Lancement : `./install.sh --yes --profil travail` en arrière-plan (`setsid`), code de sortie écrit dans un fichier ; ne pas
  surveiller par `pgrep -f "<motif>"` (la commande de surveillance contient le motif) ; ne jamais `pkill -f` un mot présent dans sa
  propre commande SSH.
- Fonds d'écran : `QS_WALLPAPERS_REPO=<bundle du dépôt wallpapers>` évite tout accès GitHub depuis la VM.
- Captures et clavier : socket QMP (`screendump` en PNG, `human-monitor-command` → `sendkey a r c h ret` pour l'écran de connexion).
- Écran : `xres` / `yres` de `virtio-vga` = mode préféré, pris tel quel par Sway, Hyprland et le greeter. Rendu sans 3D (pixman).
- Mémoire : 8 Go pour la VM ; `/tmp` est en RAM (bundles volumineux ailleurs) ; une seconde VM ouverte peut épuiser la mémoire.
- Critères : premier passage code 0 ; second passage **0 ligne `+ `** ; redémarrage → greetd → session Sway ; `--uninstall`.

## VM chiffrée (Plymouth, `docs/PLYMOUTH.md`)

Comme le laptop : ISO officielle (`~/.cache/qs-desktop-vm/archlinux-x86_64.iso`, SHA-256 vérifiée), UEFI (OVMF), archinstall
sans intervention (`--config` / `--creds` / `--silent`), **GRUB**, racine **LUKS** sans clé matérielle → hooks `udev … encrypt`
et `cryptdevice=UUID=…:root` (choix d'archinstall 4.5). Comptes de test : `arch` / `arch`, phrase LUKS `corelab`.

- Outils dans `~/.cache/qs-desktop-vm/plymouth/` : `vm.sh start|shot|type|keys|ssh|wait-ssh|stop` (SSH par clé sur le port 2223,
  VNC :16, QMP), `config.json` / `creds.json` d'archinstall, `cidata.iso` (cloud-init de l'ISO live : clé SSH de root).
- Couches en lecture seule : `plymouth-luks-base.qcow2` (Arch minimal chiffré) → `plymouth-luks-desktop.qcow2` (`install.sh --yes
  --profil travail` passé) → essais sur `plymouth-trial.qcow2` (jetable, avec sa copie `*-vars.fd` d'OVMF).
- Démarrage : `vm.sh start <disque> <vars> [W H]`, puis `vm.sh type corelab` à la demande de phrase de passe, `vm.sh wait-ssh`.
- Arch minimal sans `python3` : `install.sh` s'arrête sans message (code 127) ; python installé à la main dans la VM.
- **Banc Plymouth** : `bench.sh push <dossier du thème>` (copie dans `/usr/share/plymouth/themes/qs-corelab`, sans initramfs),
  `bench.sh show` (greetd arrêté, `plymouthd --kernel-command-line="quiet splash plymouth.debug=file:/tmp/ply.log"` : sans
  `splash`, aucun écran graphique), `bench.sh measure <statut> <s>` (`plymouth update --status=…`, CPU et mémoire de `plymouthd`),
  `bench.sh quit`. Hors démarrage, le texte passe par `label-pango` (fontconfig) ; dans l'initramfs, par `label-freetype`.
- `preview.sh <dossier> [W H]` : tous les états hors démarrage (demande simulée par `plymouth ask-for-password --command=
  /tmp/check-pw.sh`, phrase `corelab`, ~1,2 s de vérification ; touches par QMP), puis rotation et sortie.
- Deux écrans : seconde carte `-device virtio-gpu-pci,xres=…,yres=…,id=gpu1`, capture QMP `screendump` avec `"device":"gpu1"`.
- Installation réelle (étape 4) : overlay `plymouth-step4.qcow2` sur `plymouth-luks-desktop.qcow2`, dépôt par `git bundle`,
  `./install.sh --yes --profil travail` (puis `--profil jeux --no-packages`, `--uninstall`) ; enregistrement du démarrage complet
  (captures QMP toutes les 0,15 s) jusqu'au greeter.
- Vrai démarrage : hook `plymouth` avant `block encrypt`, `splash` dans GRUB, `mkinitcpio -P` ; pour mesurer après le
  démarrage, `plymouth-quit.service` masqué et greetd désactivé **dans l'overlay d'essai seulement** (à recréer depuis
  `plymouth-luks-desktop.qcow2` pour revenir à zéro).

## VM UKI (démarrage du laptop : GRUB + UKI, LUKS)

Construite sur le laptop (2026-11-11) pour `plymouth-setup.sh` en mode UKI, dans `~/.cache/qs-desktop-vm/uki/` (hors dépôt).
- `install-vm.sh`, lancé par SSH dans la session live de l'ISO (clé de root par `cidata.iso`, cloud-init) : GPT, ESP en `/boot`
  (`dmask=0077` comme archinstall), racine LUKS (phrase `corelab`, argon2id 1 s), `pacstrap` (`linux`, `linux-lts`, `grub`,
  `plymouth`, `binutils` pour l'assemblage des UKI…), puis **les fichiers du laptop** (`files/` : presets `default_uki`,
  `HOOKS`, `/etc/default/grub` d'origine, `15_uki`) ; `10_linux` en 644, `grub-install --removable`, compte `arch` (sudo sans
  mot de passe), thème `spinner` comme avant le 2026-11-11.
- Couches en lecture seule : `base.qcow2` (installation) → `laptop-state.qcow2` (ancienne version de `plymouth-setup.sh`
  appliquée, comme le laptop ce jour-là) → essais sur un overlay jetable.
- `vm.sh start <disque> [iso]` (VNC 127.0.0.1:17, SSH 127.0.0.1:2224, QMP), `shot`, `type corelab`, `key down|ret…`, `ssh`,
  `wait-ssh`, `stop`. Le menu GRUB reste 5 s : capturer dès que la ligne du haut s'allume.
- **Piège** : QEMU sans `-serial none` → systemd-stub ajoute `console=uart,io,0x3f8` à la ligne de commande d'une UKI, et
  Plymouth passe en mode texte (le laptop n'est pas concerné). La police Inter n'est pas installée dans cette VM : texte de
  la demande en police de secours.
- Contenu d'une UKI : `objcopy -O binary --only-section=.initrd|.cmdline|.osrel <image>.efi <fichier>`, puis `lsinitcpio`.

## Pièges connus

**Agents de code sur un banc** : jamais les vrais CLI (`agy`, `codex`, `claude`, `grok`) depuis une instance de banc ni sous un
`dbus-run-session`. Sous `QS_TEST`, `services/AgentUsage.qml` ne relève rien, sauf avec un faux script donné par
`QS_AGENT_USAGE_SCRIPT` (même sortie NDJSON — une ligne JSON par agent — que `scripts/agent-usage.py`). Le 2026-12-12, `agy` lancé sans trousseau (bus privé) a écrit
`~/.gemini/antigravity-cli/cache/antigravity-keyring-unavailable` et redemandé une connexion dans le navigateur ; retiré, il relit
le trousseau. Hors banc, un `agy` lancé sans `xdg-open` neutralisé ouvre lui aussi la page de connexion.

**Moteur JavaScript de Qt 6 / QML**
- `WeakMap` : plante le moteur (`QV4::Value::sameValueZero`). Cache à clé texte à la place.
- `flat`, `flatMap`, `Object.fromEntries` : absents (`[].concat(...listes)` à la place de `flat`).
- `grabToImage` multiplie sa taille cible par l'échelle de l'écran (450 px → 675 en scale 1.5) : diviser.
- Bogue de Qt 6.12 au coin des menus (raison parmi d'autres de l'abandon du menu copié de GTK).
- Composant en ligne (`component X: …`) ajouté à un fichier déjà chargé : refusé au **rechargement** à chaud (« X is not a
  type »), accepté au démarrage. Le bureau garde l'ancienne génération, mais un nouveau composant va dans son propre fichier.
- Banc lancé par `qs -p <copie>` : changer la date d'un fichier QML (`touch`, `os.utime`) ne le recharge pas, il faut en
  changer le contenu ; un test attend le rechargement dans le journal (« Configuration Loaded »), sinon il croit l'avoir
  testé. Juste après, `qs ipc` peut répondre vide le temps que les singletons soient recréés.

**Plymouth 26 (plugin `script`)**
- Pas de littéraux hexadécimaux (`0x11`) : l'analyse du script se bloque sans message, écran noir. Décimal seulement, sans
  exposant (`1e-05` : erreur d'analyse) ; pas d'`include`, un seul fichier de script.
- Ni rotation ni échelle de sprite : `Image.Rotate` (angle positif = sens horaire) / `Image.Scale` créent de nouvelles images ;
  `Image.Scale` échantillonne sans moyenne (réduire beaucoup = texte crénelé).
- Le coût d'une image = rectangles des sprites modifiés × calques qui s'y superposent : petits sprites, rien de plein écran ne bouge.
- Pas d'horloge : le temps compte les rafraîchissements (50/s, minuteur réarmé avant le dessin).
- Tous les écrans sont centrés sur une seule toile (largeur et hauteur max) : chaque sprite apparaît sur chaque écran.
- Sans aucun sprite (fond seul), le plugin ne prend pas l'écran : la console reste affichée.
- `Image.Text(…, "Inter 16px")` : taille en pixels entiers (`label-freetype` dans l'initramfs, Pango hors démarrage).
- `plymouth quit --retain-splash` seul : écran noir (l'image disparaît avec `plymouthd`) ; `plymouth deactivate` la garde.
- Écrire dans une variable globale depuis une fonction : `global.x = …` (sinon variable locale créée).

**Quickshell 0.3.2**
- `FileView` dont on change `path` rend encore les données de l'ancien fichier : un `FileView` par fichier. `setData` crée les dossiers.
- `I3.focusedMonitor` n'est pas remis à zéro quand l'écran focalisé disparaît avec un espace qui a des fenêtres : pointeur pendant,
  plantage aléatoire (`lookupSingletonProperty`). Ne pas le relire pendant un changement d'écrans (`Compositor.focusedOutput`).
- L'écran affiché par un espace n'est pas mis à jour quand l'espace change d'écran : relire les sorties après chaque déplacement.
- Aucun jeton d'activation transmis : une fenêtre activée n'est que marquée urgente (d'où `Compositor.focusNextActivation()`).
- `onNotificationChanged` est émis aussi à la création ; au rechargement, les notifications affichées sont réémises *après* la
  restauration de l'historique.
- `qs kill` moins d'une seconde après un rechargement à chaud peut planter (deux générations du moteur) : rapport dans
  `~/.cache/quickshell/crashes/`, sans gravité.
- « Not ready to accept queries yet » qui dure après un rechargement : l'IPC ne répond que s'il ne reste qu'une génération
  (`EngineGeneration::currentGeneration`). Une notification à image de l'historique (`RetainableLock` de `Notifs.qml`) garde
  l'ancienne en vie : tous les raccourcis par `qs ipc` sont alors inopérants. Remède : `scripts/desktop.sh restart` (vide
  l'historique des notifications ; demander d'abord). Éviter les rechargements en rafale sur le bureau réel.
- Pendant le démontage d’un rechargement, Quickshell interrompt l’ancien moteur avant de détruire ses singletons.
  Un signal natif peut encore invalider une liaison : son résultat devient `undefined` sans exécuter son repli `??`.
  Pour les valeurs concernées, `Bluez.busy` et le titre suivi par `FileOps` sont conservés et actualisés par les gestionnaires
  de signaux (`Connections`), qui n’affectent aucune valeur lorsque le moteur est interrompu.
- Le cache disque QML de Qt ne prend pas les chemins `qs:@/` : tout est recompilé à chaque lancement.
- `Hyprland.usingLua` faux : le backend Hyprland n'envoie aucune action (seule la config Lua est prise en charge).
- `Greetd` : après un refus (`auth_error`), Quickshell annule lui-même la session puis journalise « Received unexpected greetd response
  success » (réponse de greetd à cette annulation) : sans effet. Ne pas rappeler `cancelSession()` après `authFailure`.
- `Greetd.launch(…, true)` arrête Quickshell aussitôt la session acceptée : enregistrer l'état (dernier choix) **avant**
  (`blockWrites`).

**greetd 0.10**
- La commande de `start_session` est **recollée avec des espaces** et passée à `sh -c "exec …"` (`session/worker.rs`) : pas
  d'argument à espaces ou guillemets (passer par l'environnement). Le faux greetd du banc ne l'exécute pas : vérifier `cmd` à la main.
- `source_profile` (vrai par défaut) lit `/etc/profile` et `~/.profile` avant la commande.
- Service PAM du greeter : `greetd-greeter`, sinon repli sur `greetd`.

**Qt Quick**
- Un `TapHandler` ne prend qu'une prise passive : un clic sur lui atteint aussi le `TapHandler` d'un élément **dessous** (liste des
  sessions au-dessus des boutons d'alimentation : mise en veille vue sur banc). Un élément posé par-dessus d'autres absorbe ses clics
  avec des `MouseArea` (prise exclusive), fond compris.
- `startx` recoupe aux espaces les arguments de son client (`clientargs` non cité).

**Hyprland 0.57 (config Lua)**
- `hyprctl keyword` n'existe plus ; `hyprctl dispatch` attend une expression Lua (`hl.dsp.focus({ workspace = 4 })`).
- `hl.monitor` **fusionne** les champs avec la règle existante (`disabled = true` reste posé) ; une règle partielle visant le connecteur
  fait perdre échelle et position à un écran déclaré par `desc:` : toujours une règle complète, sur la même clé que la config.
- `hl.dsp.dpms` attend `action`, pas `mode` (avec `mode`, il bascule).
- Les changements d'écran sont appliqués après la réponse de `hyprctl` : attendre l'état réel.
- Au rallumage d'un écran, les espaces reviennent avant la relecture des moniteurs : se fier à `monitoradded` / `monitorremoved`.
- Afficher un espace ne focalise pas sa fenêtre.

**Sway**
- `swaymsg` et `Quickshell.I3` lisent `I3SOCK` avant `SWAYSOCK` (voir Bancs).
- Position du pointeur absente de l'IPC ; `seat - cursor move|set` ne déclenche pas `focus_follows_mouse` sur banc. Mesure : pointeur
  virtuel (`wlr-virtual-pointer`, `scripts/tests/overview/`), dont le passage sur une autre fenêtre la focalise (`test-overview.py`).
  Les dialogues zenity flottent : fenêtres tuilées par `scripts/tests/overview/win.py` (GTK 3).
- `GIO_USE_VFS=local` dans tout banc : sinon son `gvfsd` tente de monter à côté du vrai.

## Vérification des mesures CPU

`python3 scripts/test-monitor.py` vérifie notamment le temps total du collecteur de processus avec des temps VM.
`python3 scripts/test-cpu.py` lance un Sway headless isolé : compteurs factices, valeurs des vrais services,
largeur réelle des jauges et fermeture/réouverture du moniteur. Aucun changement du bureau actif.

Tests matériels facultatifs : `python3 scripts/test-cpu.py --live` (30 s, un processeur logique sans SMT),
`--live --multi` (jusqu’à trois cœurs physiques simultanés), `--live --smt` (premier processeur logique).
Ils vérifient le total et les jauges et arrêtent les travailleurs dès 80 °C ; une sonde CPU lisible est requise.
Captures et relevés, y compris en cas d’arrêt thermique : `.shots/cpu-validation/` (privés, ignorés par Git).
Ces tests ne reproduisent pas à eux seuls une application dans une VM.
