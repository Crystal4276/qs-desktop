# qs-desktop

Bureau Quickshell (barre, notifications, lanceur, menus, verrouillage, écran de connexion) pour Sway et Hyprland, avec les
configurations des compositeurs et des applications de tous les jours. Thème Catppuccin Mocha, accent green.

## Installer sur une nouvelle machine

Prérequis : Arch Linux installé (archinstall convient : noyau, pilote graphique, NetworkManager, zram), un compte utilisateur
membre de `wheel` (sudo), une connexion Internet.

```sh
sudo pacman -S --needed git
git clone https://github.com/Crystal4276/qs-desktop.git ~/qs-desktop
cd ~/qs-desktop
./install.sh --dry-run     # voir tout ce qui sera fait, sans rien modifier
./install.sh               # installer : deux questions au plus (profil de la machine, étapes système)
```

Puis se déconnecter : l'écran de connexion greetd apparaît au prochain démarrage ; choisir Sway ou Hyprland.

`install.sh` est idempotent : le relancer ne refait que ce qui manque ou a changé (après un `git pull`, par exemple).

| Étape | Ce qui est fait |
|---|---|
| Avant les paquets | profil de la machine (question 1) ; étapes système acceptées (question 2) : Reflector installe d'abord ce seul paquet avec les miroirs existants s'il manque, classe jusqu'à 20 miroirs HTTPS mondiaux synchronisés depuis moins de 12 h par débit, puis active le renouvellement hebdomadaire (`reflector.timer`) |
| 1. Paquets | installe `deps/arch-pacman.txt` (le bureau) et `deps/apps.txt` (applications de base), les paquets du profil (`deps/games.txt` avec le dépôt `[multilib]`, ou `deps/work.txt`), ceux de la carte graphique (`deps/gpu.txt`), `brightnessctl` si rétroéclairage détecté ; batterie détectée : `power-profiles-daemon`, `fwupd` et `smartmontools` ; construit `paru-bin`, seul paquet AUR ; installe Claude Code |
| 2. Configs du compte | liens vers le dépôt : `~/.config/quickshell/desktop`, `sway`, `hypr`, `fastfetch`, `mpv`, `starship.toml`, `chromium-flags.conf`, règle WirePlumber ; bloc ajouté à `~/.bashrc` (le reste n'est pas touché) ; identité Git si elle manque, prise du compte GitHub de `gh` (sinon rappel : `gh auth login`, puis relancer) |
| 3. Thème | archives officielles Catppuccin (`deps/themes.txt`, empreintes vérifiées) : GTK 3/4, curseur, Kvantum (Qt), dossiers Papirus lavande, Geany ; mêmes polices et curseur partout |
| 4. Réglages | GSettings (`dotfiles/dconf/`), applications par défaut (`dotfiles/mime/defaults.list`), web apps, liens HTTP vers Chromium ; profils Chromium (navigateur et web apps) en thème GTK, barre de titre du système (sans boutons réduire / agrandir / fermer) ; exception de zoom Bitwarden à 100 % dans le navigateur principal |
| Fonds, DigitalMicrograph | clone les fonds d’écran. Pour le profil travail, renseigner localement `QS_DM_REPO` pour cloner le dépôt optionnel dans `~/DigitalMicrograph`. `QS_DM_DIR` permet de réutiliser un autre dossier. |
| 5. Config machine | crée `hosts/<machine>.json` s'il manque, avec le profil (à committer) |
| 6. Système (sudo / authentification polkit) | compteurs GPU Intel (CAP_PERFMON ciblé et hook de mise à jour), écran de connexion greetd, profil travail : écran de démarrage Plymouth Core Lab (initramfs, `splash`, image de secours sans Plymouth pour une UKI : `docs/PLYMOUTH.md`, retour : `docs/ROLLBACK.md`), garde de GRUB pour les UKI (`10_linux` désactivé après chaque mise à jour de `grub`), sonde des portails captifs, Samba, services (réseau, Bluetooth, énergie, VM), groupes, thème Qt du système, cache d'écriture borné des clés USB, capot fermé sur secteur (`logind` + `udev`) et arrêt propre à 5 % de batterie (`UPower`), extensions de Chromium (`dotfiles/chromium/extensions.txt`, installées depuis le Chrome Web Store au démarrage du navigateur ; pas dans les web apps) |

Sur un laptop, `fwupd` fournit les outils BIOS / firmwares et `smartmontools` le diagnostic du SSD.
`install.sh` installe les outils sans appliquer de firmware ni activer la surveillance `smartd`.
Sur un contrôleur de batterie compatible, son étape système prépare aussi le préréglage UPower **50–80 %**
(`python3 scripts/battery-setup.py install`, dans un terminal ; `--dry-run` et `--root DIR` disponibles).
La carte de l’icône batterie propose **Preserve · 80 %** pour le quotidien et **Full charge · 100 %** avant un départ.
Ce choix temporaire reste actif jusqu’au départ, puis revient à la préservation au rebranchement suivant.
Le pourcentage des réglages ouvre la même carte ; niveau, santé, température, cycles et autonomie sont affichés selon disponibilité.
L’étape ne force aucune décharge ; la charge déjà au-dessus de 80 % peut y rester un moment.
`--no-system` ignore la préparation ; le retrait système restaure la configuration et les valeurs de recharge initiales.
Les clics passent par la permission UPower native de la session locale active, sans règle sudoers ou polkit supplémentaire.
En complément (sur laptop `ext4` + UKI, opt-in : `scripts/hibernate-setup.sh install`, réversible par `uninstall`), la même
carte propose un interrupteur **Hibernate after sleep** (`suspend-then-hibernate`) et cinq paliers de délai (`30 min` à `8 h`),
pilotés sans mot de passe par un micro-helper root autorisé par polkit (`/usr/local/lib/qs-desktop/sleep-mode`).

Tout fichier existant est sauvegardé avant d'être remplacé (`<fichier>.bak-<date>` à côté de l'original ; fichiers système dans
`/var/lib/qs-desktop/`).

Les étapes système (sudo) sont acceptées ou refusées d'un bloc, après la liste affichée ; « non » vaut `--no-system`. Parmi elles,
l'accès **pacman sans mot de passe pour tous les membres de `wheel`**.
Paru se lance normalement, en utilisateur : ses appels sudo à pacman bénéficient de la même règle.
Le fichier `/etc/sudoers.d/90-qs-desktop-pacman` est validé par `visudo`, appartient à root et a le mode `0440`.
Les autres commandes sudo gardent leur authentification habituelle. Activation seule :
`./scripts/system-setup.sh pacman-sudo` (authentification administrateur initiale nécessaire).
`--no-system` ignore ce réglage ; `--no-packages` le permet ; le retrait système restaure l'état précédent.

Options : `--profil jeux|travail`, `--no-packages`, `--no-system`, `--yes` (aucune question : étapes système faites, profil de
`hosts/<machine>.json`, sinon travail), `--uninstall`
(retire liens et copies, remet les sauvegardes et les réglages d'origine, étapes système comprises ; les paquets restent).

Reflector est réservé à Arch Linux. `--no-system` ignore cette étape ; `--no-packages` peut configurer un Reflector déjà présent.
Un échec conserve les miroirs précédents et laisse continuer l'installation ; le récapitulatif invite à relancer le script.
Les relances ne retestent pas les miroirs après une initialisation réussie, sauf changement de configuration ou liste absente.
Le timer renouvelle uniquement les miroirs, sans installer de mises à jour. Pour vérifier : `systemctl list-timers reflector.timer`
et `journalctl -u reflector.service`. Le retrait système restaure la configuration, la liste initiale et l'état antérieur du timer.

Autre distribution qu'Arch : pas encore prévue (paquets à installer soi-même d'après les listes Arch de `deps/`, puis
`./install.sh --no-packages`).

## À faire soi-même ensuite

- Mot de passe Samba (VM et accès par ZeroTier) : `sudo smbpasswd -a $USER`, dans un terminal, une fois par machine. Partager un dossier :
  clic droit dans Nemo → Partager.
- Web apps (WhatsApp, Discord, Word, Excel, PowerPoint, Notion, Copilot, Outlook) : se connecter une fois dans chacune.
- Comptes en ligne : ouvrir « Comptes en ligne » depuis le lanceur (`gnome-online-accounts-gtk`), puis ajouter ses comptes.
- Thème d'Obsidian (rangé dans son profil) : choisir Catppuccin Mocha dans ses réglages. Chromium suit le thème GTK (réglé
  par `install.sh` dans chaque profil) ; Thunderbird reçoit Catppuccin Mocha Green par l'étape système (politique
  `/etc/thunderbird/policies`, tout profil, même neuf ; désactivable dans ses modules, réinstallé au démarrage tant que la
  politique est là).
- nightTab (page Nouvel onglet de Chromium) : ses réglages (favoris, couleurs, icônes, horloge) sont importés par `install.sh`
  depuis `dotfiles/chromium/nighttab.json` (Chromium fermé et extension installée, sinon rappelé à la fin : relancer
  `install.sh`). Réimportés seulement quand ce fichier change. Après un changement sur une machine : nouvel onglet → roue
  dentée → Data → Export data, puis remplacer le fichier du dépôt.
- Stylus (styles des sites, Catppuccin surtout) : ses styles sont importés de la même façon depuis `dotfiles/chromium/stylus.json`
  (sauvegarde de Stylus ; styles déjà là remplacés, autres gardés ; mis à jour ensuite par Stylus lui-même). Après un
  changement : icône de Stylus → Gérer → Exporter, puis remplacer le fichier du dépôt.
- Dossiers du compte : Applications, Desktop, Documents, Downloads, Music, Pictures, Videos ; Modèles, Public et Projets
  désactivés (`~/.config/user-dirs.dirs`), retirés s'ils sont vides.
- Fonds d'écran : `install.sh` propose de cloner le dépôt `Crystal4276/wallpapers` dans `~/Pictures/Wallpapers` (HTTPS, sans
  compte GitHub, dernière version seulement, progression affichée) et le met à jour aux passages suivants. Fond par défaut : `simple/wallhaven-j37lop.png` (celui de l'écran
  central de terrier, `hosts/default.json`) ; autre choix : utilitaire de fonds d'écran du bureau.
- Claude Code : installé par `install.sh` avec le script officiel (`https://claude.ai/install.sh`, dans `~/.local/bin`,
  ajouté au PATH des terminaux ; mises à jour faites par Claude Code), sauf s'il est déjà là. Codex vient des dépôts
  (`openai-codex`). Barres d'état des deux (modèle, contexte, limites 5 h et semaine) réglées comme sur `terrier` :
  `dotfiles/claude/statusline-command.sh` (lié dans `~/.claude`, déclaré dans `settings.json`) et `[tui] status_line` de
  `~/.codex/config.toml` ; le reste de ces fichiers est gardé. Connexion : `claude`, `codex`.
- Logiciels absents des dépôts officiels, avec `paru` (installé par `install.sh`) :

| Logiciel | Commande | Remarque |
|---|---|---|
| NordVPN | `paru -S nordvpn-bin`, puis `sudo systemctl enable --now nordvpnd`, `sudo usermod -aG nordvpn $USER`, `nordvpn login` | NordVPN masqué dans l'onglet VPN du panneau VPN sans lui |
| Plex Media Server | `paru -S plex-media-server`, puis `sudo systemctl enable --now plexmediaserver` | |
| RustDesk | `paru -S rustdesk-bin` | |

## Réglages propres à une machine

Ce qui ne se détecte pas va dans des fichiers par machine (nom : `cat /etc/hostname`), absents = valeurs par défaut :
`hosts/<machine>.json` (barre, écran principal, écran de connexion : `docs/ARCHITECTURE.md` § 4),
`dotfiles/sway/hosts/<machine>.conf`, `dotfiles/hypr/hosts/<machine>.lua` (écrans, matériel),
`dotfiles/mpv/hosts/<machine>.conf`, `dotfiles/chromium/hosts/<machine>.conf` (décodage vidéo),
`dotfiles/dconf/hosts/<machine>.ini`. Données privées (adresses, montages) : `~/.config/qs-desktop.local/`, jamais dans le dépôt.

Les réglages conservés directement dans le BIOS sont documentés dans les notes de `hosts/` lorsqu'elles existent.

## VPN OpenConnect (facultatif)

Onglet VPN du panneau VPN, au-dessus de NordVPN (Cisco AnyConnect, GlobalProtect, Pulse, Fortinet…), sans NetworkManager :

1. `sudo pacman -S openconnect` (tire `vpnc`, dont `vpnc-script` règle routes et DNS) ;
2. profils dans `~/.config/qs-desktop.local/openconnect.json` (privé, jamais dans le dépôt ; relu à chaud), par exemple :

```json
[
  { "name": "Campus", "server": "vpn.example.edu", "user": "alice", "group": "Staff",
    "formEntries": ["main:secondary_password=push"] }
]
```

`name` et `server` obligatoires ; `protocol` (`anyconnect` par défaut, `gp`, `nc`, `pulse`, `f5`, `fortinet`, `array`),
`user`, `group` (groupe d'authentification), `formEntries` (champs du formulaire, syntaxe de `openconnect --form-entry` : ici
la validation Duo par notification) et `gateways` (hôtes des passerelles vers lesquelles le portail renvoie, si ce n'est pas
le serveur lui-même ; le panneau les nomme) facultatifs ;
3. outil du tunnel, actions polkit et liste des serveurs autorisés (ceux des profils) : étape système d'`install.sh`, ou
   `scripts/openconnect-setup.sh install` (retrait : `uninstall`) ; **à relancer après l'ajout d'un profil sur un autre
   serveur** (mot de passe administrateur), le panneau refuse sinon ce serveur.

Champs d'un serveur : `openconnect --authenticate --non-inter <serveur>`
les liste sans rien envoyer. Le mot de passe est demandé une fois, puis gardé dans le trousseau GNOME (`secret-tool`) dès que
le serveur l'accepte ; refusé (changé), il est redemandé, et l'ancien n'est plus envoyé. Connexion et déconnexion sans mot de
passe système (polkit : session locale active), seulement vers les serveurs de la liste et avec un certificat reconnu par le
système (un serveur à certificat auto-signé n'est pas pris en charge). Les VPN de NetworkManager (`nmcli`) s'affichent dans
le même onglet.

## Documentation

`docs/ARCHITECTURE.md` (fonctionnement), `docs/THEME.md` (charte), `docs/DEVELOPMENT.md` (développer sans casser son bureau),
`docs/ROLLBACK.md` (revenir en arrière), `deps/README.md` (dépendances par module), `PROGRESS.md`, `BACKLOG.md`.

Sur Intel, les paquets GPU incluent `intel-gpu-tools`. La charge 3D de la barre et les moteurs du moniteur utilisent ses
compteurs matériels. L'étape système demande l'autorisation ciblée `CAP_PERFMON` pour ce collecteur, conservée après les
mises à jour du paquet. `--no-system` laisse les droits actuels ; `--uninstall` avec retrait système les restaure.

Pour ajouter Windows 11 au menu et au launcher, déclarer `"windows11": {"uri": "qemu:///system", "domain": "win11"}`
dans `hosts/<machine>.json`, puis relancer `install.sh`. Les règles machine du laptop ouvrent la console de virt-manager en
mosaïque sur l’espace du profil (6 en travail, 5 en jeux), sans changer l’espace courant. Fermer sa fenêtre laisse Windows fonctionner.


## Accès SSH au desktop

Après les étapes système, l'installateur prépare l'accès SSH pour les deux profils. Si l'alias
`terrier-zt` est absent, une question facultative demande `utilisateur@hôte` (adresse ZeroTier ou nom,
port SSH standard) ; Entrée ignore cette étape. Elle s'ajoute aux questions du profil et des étapes système.
La destination reste dans `~/.ssh/config`, hors du dépôt ; elle n'est plus redemandée aux relances.

Une paire Ed25519 sans phrase secrète est créée dans `~/.ssh/id_ed25519_terrier` si elle manque.
La clé existante est conservée ; une paire incomplète ou un alias utilisant une autre identité est
signalé sans remplacement. Les autres réglages SSH sont préservés, et la configuration existante est
sauvegardée avant ajout de l'alias. Aucun mot de passe ni clé privée n'est copié vers le desktop.

Si nécessaire, `ssh-copy-id` autorise la clé publique sur le compte distant depuis le terminal :
confirmer l'identité du serveur et saisir son mot de passe SSH. L'accès est ensuite vérifié et s'utilise
avec `ssh terrier-zt`. Un échec réseau ou d'authentification est rappelé en fin d'installation ; la suite
continue. Le desktop doit déjà accepter les connexions SSH ; cette étape n'active ni serveur ni pare-feu.

`--dry-run` ne génère rien et ne contacte pas le desktop. Avec `--yes` ou sans terminal, une destination
existante est réutilisée, sinon l'étape est signalée comme non configurée. La clé locale peut être
préparée, mais aucune autorisation interactive n'est lancée : la commande `ssh-copy-id` est rappelée.
`--no-system` permet cette étape du compte si ses outils sont déjà installés.
`--uninstall` conserve les clés, l'alias et l'autorisation distante.

Une machine où `terrier-zt` est configuré est cliente du desktop : avec les étapes système, l'installateur y active
aussi `sshd` (`scripts/system-setup.sh ssh-server`). Mots de passe acceptés, mais le port 22 n'est ouvert que sur
ZeroTier (`zt+`), par UFW. UFW inactif : l'installateur l'active d'abord, entrant refusé, en ouvrant SSH (22) et SMB (445)
sur `zt+`, UDP 9993 (liaison directe ZeroTier, ci-dessous) et tout l'entrant des VM libvirt (`virbr+` : DHCP, DNS, partages) ; un service entrant hors ZeroTier (jeu en
réseau local, par exemple) demande alors sa propre règle UFW. UFW déjà actif : seules la règle TCP 22 sur `zt+` et UDP 9993
s'ajoutent.
sshd n'est jamais activé sans UFW. `--uninstall` avec retrait système remet UFW (état, politique, règles) et sshd dans
leur état d'origine. Le desktop n'est pas concerné : son sshd reste réglé à la main.

Sur une machine cliente (`system-setup.sh client-retention`), le journal systemd est gardé jusqu'à la veille, pas plus
(`/etc/systemd/journald.conf.d/60-qs-desktop-client.conf` : fichiers d'une heure, effacés au-delà de 2 jours), et le cache
pacman ne garde que la version installée et une seule précédente de chaque paquet (hook `/etc/pacman.d/hooks/90-qs-paccache.hook`,
`paccache -rk2` après chaque transaction). Au premier passage sur une machine déjà utilisée, journald efface en entier chaque
fichier de journal qui contient une entrée de plus de 2 jours (`MaxRetentionSec`) : l'historique d'avant l'installation disparaît,
veille comprise ; la règle ne vaut qu'à partir des fichiers d'une heure. Le retrait système retire ces fichiers ; ce qui a été
effacé ne revient pas.

Sur toute machine (étape système `install`, ou seule : `system-setup.sh removable-writeback`), une règle udev borne à 64 Mio le
cache d'écriture des disques USB et des cartes SD (`/etc/udev/rules.d/60-qs-desktop-removable-writeback.rules`) : la fin d'une
copie vers une clé suit alors l'écriture réelle, comme dans KDE Frameworks 6.32. La même étape installe aussi la gestion du
capot fermé sur secteur (`/etc/systemd/logind.conf.d/60-qs-desktop-lid.conf` et `/etc/udev/rules.d/60-qs-desktop-lid-ac.rules`)
et l'arrêt propre à 5 % de batterie (`/etc/UPower/UPower.conf.d/60-qs-desktop-critical.conf`). Retirés par le retrait système.

Dans bash, `desktop` lance `ssh terrier-zt` et `laptop` lance `ssh laptop-zt`. L'alias `laptop-zt` s'écrit
à la main dans `~/.ssh/config` du desktop (`Host laptop-zt`, `HostName <IP ZeroTier>`, `User <compte>`) ;
`ssh-copy-id laptop-zt` y autorise ensuite la clé du desktop (mot de passe du laptop, une fois).

## Provisioning ZeroTier

Les deux profils installent ZeroTier, les clients SMB/SFTP et iperf3 depuis les dépôts officiels.
Pour demander une jonction, créer `hosts/zerotier-network.local` (ignoré par Git) avec le
Network ID sur une ligne (16 chiffres hexadécimaux), puis accepter les étapes système.
Sans ce fichier, l’installation se poursuit et les adhésions existantes sont conservées.

L'étape système active ZeroTier et conserve l'adhésion dans son répertoire natif.
Une nouvelle adhésion refuse DNS, routes publiques et route Internet par défaut.
Les adhésions préexistantes sont conservées. Autoriser le Node ID affiché dans les membres du réseau
sur ZeroTier Central ; service actif et requête de jonction ne prouvent pas la connectivité.
Sans autorisation ou réseau disponible, l'installateur affiche un rappel et conserve la configuration.
UFW actif : UDP 9993 entrant est autorisé (port de ZeroTier, son protocole chiffré seulement), comme le recommande
ZeroTier pour qu'un pair joigne la machine directement. Sans liaison directe, ZeroTier passe par un relais lointain
(177 ms par aller-retour au lieu de 2 ms) et Samba devient très lent. Contrôle : `zerotier-cli peers` montre `DIRECT`.
Un réseau qui filtre le trafic entre ses machines (celui du campus KAUST : ping seul) l'empêche quand même ; le VPN de
l'établissement peut alors porter la liaison directe. ZeroTier ne la retente pas seul quand un VPN monte : le panneau VPN le
relance à chaque tunnel OpenConnect établi (coupure d'environ deux secondes).
`--no-system` ignore le provisioning ; `--no-packages` nécessite un ZeroTier déjà installé.
Le retrait du bureau conserve actuellement les adhésions et le service ZeroTier.
Les ajouts n'activent ni Avahi ni serveur iperf3 ; sshd seulement sur une machine cliente, par ZeroTier (ci-dessus).

### Partages Samba par ZeroTier

L'étape système configure les partages personnels et Nemo sur les interfaces locales, les ponts
libvirt (`virbr*`) et ZeroTier (`zt*`) uniquement. Aucune adresse de machine n'est codée en dur.
Pour ajouter une interface ou un partage privé, utiliser `dotfiles/samba/hosts/<machine>.local.conf`,
ignoré par Git. Après validation, il est installé dans `/etc/samba/smb.host.conf`. Si le fichier local
est absent, le profil Samba déjà installé est conservé.
Un complément systemd attend l'adresse ZeroTier au démarrage de Samba (30 s maximum),
et propage les arrêts et redémarrages du service ZeroTier à Samba. Les changements d'adresse
sur une interface déjà connue sont suivis nativement par Samba sous Linux.
Si un nouveau réseau reste sans autorisation au-delà de ce délai, relancer la commande `samba`
après autorisation dans Central : une écoute manquante déclenche alors le redémarrage nécessaire.
L'accès exige le compte Samba de la machine distante ; `[homes]` limite chaque dossier à son propriétaire.
Si UFW est actif, TCP 445 est autorisé uniquement sur les interfaces ZeroTier (`zt+`).
L'installateur n'active UFW que sur une machine cliente du desktop (« Accès SSH au desktop ») ;
ailleurs, un autre pare-feu doit autoriser ce même accès.

Sur chaque machine, créer le compte avec `sudo smbpasswd -a $USER` dans un terminal s'il manque.
Les comptes et mots de passe existants sont conservés. Dans Nemo, saisir
`smb://<IP ZeroTier distante>/<compte distant>` (Ctrl+L), puis les identifiants Samba distants.
Le mot de passe Samba est indépendant de l'authentification SSH.

Pour appliquer uniquement ces réglages depuis un clone à jour, sans relancer l'installation complète :
`scripts/system-setup.sh samba` dans un terminal (`--dry-run samba` pour simuler).
La commande ciblée accepte aussi `pkexec /chemin/vers/scripts/system-setup.sh samba`.
`install.sh --no-system` les ignore. Le retrait système restaure la configuration sauvegardée,
réapplique celle-ci au service actif et retire uniquement la règle UFW ajoutée par cette installation.

Validation réelle Arch en VM : installation, relances, redémarrage et panne réseau vérifiés.
Autorisation Central non accordée : aucune IP privée ni connectivité de bout en bout validées.
Détails : [rapport de validation](docs/ZEROTIER-VALIDATION.md).

Le profil travail prépare aussi le **menu GRUB Horizon**, sur les installations GRUB + UKI compatibles : noyaux standard/LTS
et variantes identifiés, menu deux secondes, adaptation au mode vidéo de démarrage. Installation système réversible ; aucun
chargeur installé sur une machine qui n'utilise pas GRUB. Aperçu VM, limites et déploiement : [GRUB Horizon](docs/GRUB-HORIZON.md).

## Multiroom (serveur hôte et laptop)

### Serveur hôte Arch Linux (Snapcast + AirPlay 2)

Les 15 configurations du serveur multiroom (PipeWire `pipe-tunnel` + `Dummy-Driver` `960/48000`, épinglage DAC/`AirPlayMultiroom`, proxy Pulse restreint + règles WirePlumber, `snapserver`, `snapclient`, `shairport-sync`, unités systemd utilisateur et réglages `/etc` Avahi/`nqptp`/`tcp_retries2`/`resolved`) sont versionnées dans `dotfiles/multiroom/` et déployées par `scripts/multiroom-setup.py` (Python 3 stdlib, idempotent et réversible).

1. Installer les paquets optionnels requis selon les fonctions voulues :
   - Snapcast (AUR) : `paru -S snapcast`
   - AirPlay 2 (facultatif, dépôts officiels) : `sudo pacman -S shairport-sync nqptp avahi`
2. Copier `hosts/multiroom-host.example.json` vers `hosts/multiroom-host.local.json` (ignoré par Git et bloqué par `scripts/check-publication.py`) et renseigner les paramètres de la machine (`localSink`, `hostId`, `remoteIp` facultative pour les pièces distantes / laptop, bloc `airplay` facultatif).
3. Déployer (seul ou via `./install.sh`, qui détecte automatiquement `hosts/multiroom-host.local.json`) :
   - Simulation : `python3 scripts/multiroom-setup.py --dry-run install`
   - Installation : `python3 scripts/multiroom-setup.py install`
   - Vérification : `python3 scripts/multiroom-setup.py status`
   - Retrait : `python3 scripts/multiroom-setup.py uninstall`

### Multiroom distant (laptop)

Aucun paquet supplémentaire n'est requis sur le laptop (`pipewire-pulse` de `deps/arch-pacman.txt` fournit déjà
`libpipewire-module-pulse-tunnel`). Pour exposer automatiquement la sortie `Multiroom` sur le laptop dès que le serveur
est joignable sur ZeroTier, créer `hosts/multiroom-server.local` (ignoré par Git) contenant l'IP ZeroTier du serveur
Snapcast sur une ligne, puis lancer `./install.sh` (qui génère `~/.config/pipewire/pipewire.conf.d/60-multiroom-tunnel.conf`).
Hors réseau, la sortie `Multiroom` se masque automatiquement ; aucune IP privée n'est versionnée.
`hosts/multiroom-host.local.json` et `hosts/multiroom-server.local` sont mutuellement exclusifs (conflit bloqué avant écriture).

## Publier sur GitHub

Dans chaque clone de QS Desktop, configurer l’adresse GitHub `noreply` pour ce dépôt
(`git config --local user.email VOTRE_ADRESSE_NOREPLY`), puis activer le contrôle
(`git config --local core.hooksPath .githooks`). Le hook vérifie tous les commits envoyés.
Garder les diagnostics bruts dans `.shots/` et employer des exemples fictifs dans la documentation.
