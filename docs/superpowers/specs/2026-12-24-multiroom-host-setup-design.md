# Déploiement reproductible du serveur Multiroom & AirPlay 2 — conception

Date : 2026-12-24.

## Intention et pourquoi

L'interface Quickshell du multiroom (`services/Snapcast.qml`, `services/MultiroomHandoff.qml`, `services/SpotifyClient.qml`, `modules/bar/AudioPanel.qml`) et le client distant laptop (`step_multiroom_tunnel()` dans `install.sh`) sont déjà versionnés dans ce dépôt, mais toute la partie **serveur hôte** (15 fichiers de configuration PipeWire, WirePlumber, Snapcast, Shairport-Sync, systemd et `/etc`) n'existe qu'en local sur la machine de référence.

L'objectif est de consolider l'intégralité de cette configuration serveur dans le dépôt afin de pouvoir la **redéployer de façon idempotente et réversible sur une autre machine Arch Linux**, sans exposer aucune donnée privée ou spécifique à une machine dans ce dépôt public.

## Objectifs, hors périmètre, anti-objectifs

- **Objectifs** :
  1. Versionner les 15 configurations du serveur hôte sous forme de fichiers statiques et de gabarits paramétrés lisibles dans `dotfiles/multiroom/`, couvrant :
     - **PipeWire / WirePlumber (4)** : sink `SnapcastMultiroom` via `libpipewire-module-pipe-tunnel` + `Dummy-Driver` verrouillé à `960/48000` (`60-snapcast-fifo.conf`), épinglage `Snapclient` → DAC local et `AirPlayMultiroom` → `SnapcastMultiroom` (`60-multiroom.conf`), durcissement du socket Pulse restreint (`65-tcp-hardening.conf`), et permissions WirePlumber restreintes (`65-tcp-multiroom-access.conf`).
     - **Snapcast + AirPlay 2 (2)** : `snapserver.conf` (`pipe://`, `pcm`, `48000:16:2`, `chunk_ms = 20`, `buffer = 200`, `dryout_ms = 500`, mDNS désactivé) et `shairport-sync.conf` (`pipewire`, `avahi`, `vernier`, `volume_range_db = 40`, `dasl_tapered`, D-Bus/MPRIS de session, `sessioncontrol`, `log_verbosity = 1`).
     - **Unités systemd utilisateur (5)** : `snapserver.service`, `snapclient.service`, `pipewire-pulse-multiroom.socket`, `pipewire-pulse-multiroom.service`, et drop-in `shairport-sync.service.d/10-multiroom.conf`.
     - **Réglages système `/etc` (4, lorsque AirPlay 2 est activé)** : ajustement ciblé de `/etc/avahi/avahi-daemon.conf` (`use-ipv6=no`, `publish-aaaa-on-ipv4=no`), `/etc/systemd/system/nqptp.service.d/10-restart.conf`, `/etc/sysctl.d/99-airplay-tcp.conf` (`net.ipv4.tcp_retries2 = 7`), et `/etc/systemd/resolved.conf.d/10-no-mdns.conf` (`MulticastDNS=no`).
  2. Isoler strictement les paramètres machine/privés dans un fichier local ignoré par Git (`hosts/multiroom-host.local.json`), accompagné d'un exemple commenté (`hosts/multiroom-host.example.json`).
  3. Fournir un outil idempotent et réversible `scripts/multiroom-setup.py` (`install`, `uninstall`, `status`, `--dry-run`, `--user-only`, `--system-only`, `--root DIR`, `--home DIR`, `--config FILE`) utilisable seul et appelé opt-in par `install.sh` **uniquement** si `hosts/multiroom-host.local.json` est présent.
  4. Permettre d'activer/désactiver proprement les sous-blocs optionnels selon le fichier local :
     - **Pièce locale (`localSink`)** : si renseignée, déploie `snapclient.service` et sa règle d'épinglage ; si omise/nulle (serveur sans sortie locale), les omet.
     - **Exposition réseau privé (`remoteIp`)** : si renseignée (ex. IP ZeroTier), lie `snapserver` sur loopback + `remoteIp`, active le proxy Pulse restreint (`pipewire-pulse-multiroom.{socket,service}`, `65-tcp-hardening.conf`, `65-tcp-multiroom-access.conf`) et l'attente d'adresse dans `snapserver.service` ; si omise/nulle, `snapserver` n'écoute que sur `127.0.0.1` et aucun socket réseau distant n'est ouvert.
     - **AirPlay 2 (`airplay`)** : si activé (avec `interface`), déploie `shairport-sync.conf`, son drop-in systemd et les 4 fichiers `/etc` ; si désactivé, n'installe ni `shairport-sync` ni les réglages Avahi/`nqptp`/sysctl/`resolved`.
  5. Couvrir l'ensemble par des tests isolés hors ligne (`scripts/test-multiroom-setup.py`), étendre `scripts/test-install.py` et `scripts/test-publication.py`, et mettre à jour `README.md`, `deps/README.md`, `docs/ARCHITECTURE.md` et `PROGRESS.md`.

- **Hors périmètre** :
  - Mode « client satellite » pour des machines non-Arch (ex. pièce distante Linux Mint/Debian) — **décision explicite de l'utilisateur** (serveur hôte Arch uniquement).
  - Installation automatique des paquets optionnels ou AUR (`snapcast`, `shairport-sync`, `nqptp`, `avahi`) par `install.sh` (contraire à la règle dépôts officiels de `CLAUDE.md` ; `README.md` et le script indiquent les paquets manquants).
  - Règles pare-feu (`nftables`) ou filtrage MAC AirPlay (hors périmètre de cette phase ; à traiter séparément si souhaité).
  - Modifications QML (`services/Snapcast.qml`, `services/MultiroomHandoff.qml`) : aucun changement d'interface.

- **Anti-objectifs** :
  - **Aucune fuite de données privées** dans Git : aucune IP privée, aucun nom de DAC réel, aucun chemin de compte personnel, aucun nom d'interface machine en dur.
  - **Zéro impact sur un poste sans `hosts/multiroom-host.local.json`** (ex. laptop ou nouvelle machine standard) : `install.sh` reste totalement silencieux et n'installe rien.
  - **Ne jamais écraser un fichier `/etc/avahi/avahi-daemon.conf` entier** : patch ciblé de ses deux clés avec sauvegarde préalable pour restauration exacte au retrait.
  - **Ne jamais laisser un poste serveur hybride se boucler sur lui-même** : refus explicite si `hosts/multiroom-host.local.json` et `hosts/multiroom-server.local` coexistent sur la même machine.
  - **Ne jamais perturber la session audio en cours sur relance idempotente** : aucun redémarrage de PipeWire/WirePlumber/`systemd-resolved`/`avahi-daemon`/`shairport-sync`/`snapserver` si les fichiers n'ont pas changé.

## Contraintes

- **Dépôt public** : validation systématique par `scripts/check-publication.py` ; extension de `private_path()` pour bloquer explicitement `multiroom-host`, `multiroom-host.local`, `multiroom-host.json` et `multiroom-host.local.json` en plus de la règle générique `hosts/**/*.local*`.
- **Zéro nouvelle dépendance** : `scripts/multiroom-setup.py` en Python 3 stdlib pur (comme `scripts/battery-setup.py`, `scripts/browser-links-setup.py`, `scripts/grub-horizon-setup.py`).
- **Sécurité des entrées** : aucune exécution shell du fichier local (`json.load` strict + validation par liste blanche de chaque champ : IPv4 via `ipaddress.IPv4Address`, nom d'interface Linux `^[a-zA-Z0-9_.:-]{1,15}$`, port TCP `1024..65535`, `hostId` / `localSink` / `airplay.name` sans caractères de contrôle, guillemets ni retours ligne, `allowInterruption` booléen, `tcpRetries2` entier borné `5..15`). Aucun suivi de lien symbolique à l'écriture des fichiers d'état ou sauvegardes.
- **Portabilité UID / chemin** : le chemin du FIFO PipeWire/Snapcast (`/run/user/<uid>/snapfifo`) est calculé à l'exécution depuis l'UID réel du compte cible (ou `--runtime-dir` en test), jamais figé à `1000` ; `$HOME` passe par `%h` dans les unités systemd et par le chemin cible résolu dans les fichiers qui n'expansent pas `%h` (`snapserver.conf`, `shairport-sync.conf`).
- **Élévation** : les opérations utilisateur s'exécutent sans privilèges ; les opérations `/etc` passent par `sudo` (ou sans élévation lorsque `--root` pointe vers un bac à sable jetable, comme `scripts/hibernate-setup.sh` et `scripts/battery-setup.py`).

## Approches envisagées

1. **Approche A — Gabarits dans `dotfiles/multiroom/` + `scripts/multiroom-setup.py` + `hosts/multiroom-host.local.json` (+ intégration opt-in `install.sh`)** *(retenue par l'utilisateur)* :
   - Fichiers statiques et gabarits `.in` lisibles et diffables directement dans `dotfiles/multiroom/`, alignés sur le modèle des autres scripts `*-setup.*` du dépôt (`--dry-run`, `uninstall`, `--root`).
   - Paramètres privés centralisés dans `hosts/multiroom-host.local.json` (miroir de `hosts/multiroom-server.local` sur le laptop).
   - Compromis : quelques fichiers gabarits à maintenir en phase avec l'hôte, mais relecture, audit de sécurité et tests isolés triviaux.
2. **Approche B — Script monolithique tout-en-un par flags CLI, hors `dotfiles/` et hors `install.sh`** *(écartée)* :
   - Moins de fichiers mais 15 configurations noyées en heredocs, peu lisibles/diffables, paramètres à ressaisir à chaque relance et déploiement déconnecté d'`install.sh`.
3. **Approche C — Dépôt privé séparé pour le serveur audio** *(écartée)* :
   - Évite le fichier `.local`, mais scinde en deux dépôts une architecture qui évolue conjointement avec `services/Snapcast.qml`, `services/MultiroomHandoff.qml` et `install.sh`.

## Décisions actées et choix proposés

### Décisions prises par l'utilisateur
- **Périmètre** : serveur hôte Arch Linux uniquement (pas de mode client satellite Mint/Debian).
- **Approche** : Approche A (gabarits `dotfiles/multiroom/`, script dédié + fichier local privé hors Git + intégration opt-in `install.sh`).
- **Réglages AirPlay sur réseau partagé** : `allow_session_interruption = "no"` par défaut, `session_timeout = 60`, `log_verbosity = 1`, `net.ipv4.tcp_retries2 = 7` (~51 s), `MulticastDNS=no` dans `systemd-resolved`.

### Choix proposés par l'auteur *(à confirmer à la relecture)*
- **Langage du script** : **Python 3 stdlib** (`scripts/multiroom-setup.py`) plutôt que Bash, pour une validation JSON/IP/regex stricte sans risque d'injection dans les fichiers INI/PipeWire/libconfig et un patch chirurgical fiable de `/etc/avahi/avahi-daemon.conf`.
- **Format du fichier local** : **JSON** (`hosts/multiroom-host.local.json`, exemple versionné `hosts/multiroom-host.example.json`) cohérent avec `hosts/<hostname>.json` et `~/.config/qs-desktop.local/*.json` :
  ```json
  {
    "localSink": "alsa_output.usb-Example_DAC-00.iec958-stereo",
    "hostId": "host-bureau",
    "remoteIp": "198.51.100.10",
    "waitService": "zerotier-one.service",
    "airplay": {
      "enabled": true,
      "name": "Multiroom",
      "interface": "eth0",
      "port": 7002,
      "allowSessionInterruption": false,
      "sessionTimeout": 60,
      "logVerbosity": 1,
      "tcpRetries2": 7
    }
  }
  ```
  - `localSink` : optionnel (`null`/absent → pas de `snapclient.service` local). Si présent, `hostId` est **obligatoire** (pas de valeur par défaut silencieuse, afin d'éviter de créer un client fantôme dans `server.json` en cas d'oubli ou de faute de frappe).
  - `remoteIp` : optionnel (`null`/absent → `snapserver` sur `127.0.0.1` uniquement, pas de proxy Pulse TCP ni règles WirePlumber restreintes). `waitService` (optionnel, défaut `"zerotier-one.service"` quand `remoteIp` est défini) indique le service système à vérifier avant l'attente d'IP de `snapserver.service`.
  - `airplay.enabled` : optionnel (défaut `false` ; si `true`, `airplay.interface` est requis). `allowSessionInterruption` (défaut `false`, commutable à `true` sur réseau strictement privé), `tcpRetries2` (défaut `7`).
- **Contrôle des prérequis (paquets optionnels / AUR) et contrat de sortie** :
  - Avant toute écriture (hors `--root`), `scripts/multiroom-setup.py install` vérifie uniquement les binaires/fichiers correspondant aux blocs activés : toujours `snapserver`, `pipewire` (`libpipewire-module-pipe-tunnel.so`), `wireplumber` ; `snapclient` si `localSink` est défini ; `pipewire-pulse` et `/usr/lib/systemd/systemd-socket-proxyd` si `remoteIp` est défini ; `shairport-sync`, `/usr/lib/systemd/user/shairport-sync.service`, `nqptp`, `avahi-daemon` et `/etc/avahi/avahi-daemon.conf` si `airplay.enabled` est vrai.
  - En cas de prérequis manquant (hors `--root` et hors `--dry-run`) : **aucun fichier n'est écrit** (tout-ou-rien, évite tout sink orphelin ou conflit `pacman` sur `avahi-daemon.conf`), le script affiche les paquets manquants (`paru -S snapcast`, `sudo pacman -S shairport-sync nqptp avahi`…) et quitte avec le **code `3`** (convention déjà utilisée par `install.sh` / `plymouth-setup.sh`). En `--dry-run`, il signale les manques en avertissement tout en simulant les actions.
- **Ordre d'exécution et intégration `install.sh`** :
  - En appel autonome `scripts/multiroom-setup.py install`, la **phase système (`/etc` + `avahi-daemon`/`nqptp`) s'exécute avant la phase utilisateur**, afin que les prérequis d'`ExecStartPre` de `shairport-sync` soient actifs avant le démarrage des unités utilisateur.
  - Dans `install.sh` :
    - À l'étape 2 (`step_configs`, utilisateur) : si `hosts/multiroom-host.local.json` existe, bloque immédiatement en cas de conflit avec `hosts/multiroom-server.local`, puis exécute `scripts/multiroom-setup.py --user-only --no-start install` (écrit les fichiers utilisateur sans démarrer de service dont les prérequis système/ZeroTier ne sont pas encore prêts, ce qui fonctionne aussi sous `--no-system`, en TTY neuf et dans `scripts/test-install.py`). Sur code `3`, enregistre un rappel `later` clair sans interrompre `install.sh`.
    - À la fin de l'étape 6 (`step_system`, `sudo`, **après `step_zerotier`**) : si `hosts/multiroom-host.local.json` existe **ou** si `/var/lib/qs-desktop/multiroom/state.json` existe (pour prendre en charge la transition `airplay.enabled: true → false`), exécute `scripts/multiroom-setup.py --system-only install`, puis active/recharge les unités utilisateur (`--user-only --activate-only`) si une session `systemd --user` est joignable (sinon note `later` pour la prochaine session). Sur code `3`, enregistre un rappel `later`.
    - Au `--uninstall` : défait la partie utilisateur si `$XDG_STATE_HOME/qs-desktop/multiroom/state.json` existe, et la partie système dans le bloc de retrait système si `/var/lib/qs-desktop/multiroom/state.json` existe.
- **Activation des services système (`avahi-daemon`, `nqptp`) et politique de redémarrage** :
  - Quand `airplay.enabled` est vrai, `--system-only install` mémorise une fois dans `/var/lib/qs-desktop/multiroom/state.json` l'état initial (`enabled`/`active`) d'`avahi-daemon.service` et `nqptp.service`, puis exécute `systemctl enable --now` sur les deux (indispensable sur un Arch neuf pour éviter que `shairport-sync` échoue au redémarrage). Au retrait ou au passage `airplay.enabled: true → false`, ne désactive/arrête **que** les services que le script avait lui-même activés (préserve un `avahi-daemon` préexistant).
  - Si un fichier PipeWire/WirePlumber a changé lors d'un `install` réel (hors `--dry-run`, `--root` et `--no-start`), redémarre `pipewire.service` / `pipewire-pulse.service` / `wireplumber.service` puis active/recharge les unités multiroom ; si rien n'a changé, aucun redémarrage (idempotence sans coupure audio).
  - Côté système, ne redémarre `systemd-resolved` / `avahi-daemon` / `nqptp` et n'exécute `sysctl -p` que si les fichiers correspondants ont été créés ou modifiés (ou si le service requis n'est pas encore actif).
- **Adoption de fichiers préexistants, modifications manuelles et repli propre (`uninstall` / désactivation d'option)** :
  - Registre d'état séparé côté utilisateur (`$XDG_STATE_HOME/qs-desktop/multiroom/state.json`) et côté système (`/var/lib/qs-desktop/multiroom/state.json`), distinguant deux catégories :
    1. **Fichier partagé** (`/etc/avahi/avahi-daemon.conf`) : sauvegardé avant premier patch dans `/var/lib/qs-desktop/multiroom/backups/`, et **restauré exactement** à son contenu d'origine lors de `uninstall` ou du passage `airplay.enabled: true → false`.
    2. **Fichiers dédiés multiroom** (les 11 fichiers utilisateur + `nqptp.service.d/10-restart.conf`, `99-airplay-tcp.conf`, `10-no-mdns.conf`) : `hosts/multiroom-host.local.json` fait foi. Si un fichier existe déjà non géré (ex. adoption initiale sur la machine de référence) ou a été modifié manuellement depuis la dernière installation (empreinte SHA-256 différente) et diffère du rendu cible, une copie de sauvegarde horodatée (`<fichier>.bak-<date>`) est créée à côté avant écriture.
  - Lors d'un retrait (`uninstall`) ou d'une mise à jour désactivant une option (`remoteIp: IP → null`, `airplay.enabled: true → false`, `localSink: sink → null`), les fichiers dédiés devenus obsolètes sont **supprimés** (avec copie `<fichier>.uninstall-<date>` préalable uniquement s'ils ont été modifiés manuellement après installation, comme `keep_current()` d'`install.sh`) et leurs unités désactivées — sans jamais ressusciter d'anciennes configurations pré-adoption.

## Laissé à l'implémentation

- Arborescence exacte sous `dotfiles/multiroom/` (`user/` et `system/`, ou par composant `pipewire/`, `wireplumber/`, `snapcast/`, `shairport-sync/`, `systemd-user/`, `etc/`).
- Syntaxe exacte des marqueurs de gabarit (`@@KEY@@` ou `string.Template`) et gestion des blocs conditionnels (ex. deuxième `bind_to_address` dans `snapserver.conf`, clause `ExecStartPre` ZeroTier dans `snapserver.service`, `Wants=` dynamique).
- Format de sortie détaillé de la sous-commande `status` (comparaison fichier par fichier entre le rendu attendu et les fichiers présents + état des unités/sysctl).
- Conception des tests unitaires et d'intégration dans `scripts/test-multiroom-setup.py` (mode complet, sans AirPlay, sans `remoteIp`, sans `localSink`, idempotence au second passage, transition d'activation/désactivation d'option, préservation des modifications utilisateur au retrait, patch + restauration exacte d'`avahi-daemon.conf`, rejets de validation/injection/symlink, conflit `multiroom-host.local.json` + `multiroom-server.local`).
- Mise à jour de `README.md`, `deps/README.md`, `docs/ARCHITECTURE.md` et `PROGRESS.md` (incluant la trace des 3 correctifs locaux d'aujourd'hui et le retrait de la mention obsolète « non encore poussée »).
