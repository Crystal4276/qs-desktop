# Architecture

État actuel du bureau (Quickshell 0.3.2, Sway 1.12, Hyprland 0.57 en config Lua). Le pourquoi détaillé des décisions, avec
leur historique : `docs/archive/ARCHITECTURE.md`. Méthode de travail, bancs et pièges : `docs/DEVELOPMENT.md`.

## 1. Structure

Celle de `CLAUDE.md`, plus :

- `assets/` : images (logo Arch, icônes de session) et polices embarquées (§ 8.3), référencées par chemin relatif au dépôt.
- `dotfiles/sway/`, `dotfiles/hypr/` : configs des compositeurs, liées en `~/.config/sway` et `~/.config/hypr` (retour arrière :
  `docs/ROLLBACK.md`). Partie commune (`config`, `hyprland.lua` + `lua/`) et partie machine (`hosts/<hostname>.conf` inclus par
  `include hosts/$(cat /etc/hostname).conf` ; `hosts/<hostname>.lua` chargé par `lua/host.lua`) : écrans par description, règles
  qui les visent, matériel. Fichier absent : ignoré. Données privées (adresses, identifiants, montages) : jamais dans le dépôt, dans
  `~/.config/qs-desktop.local/` (`sway.conf`, inclus par la config Sway ; absent : ignoré).
- `dotfiles/greetd/` : fichiers système de l'écran de connexion (config greetd, PAM, Sway du greeter), installés par
  `scripts/greeter-setup.sh` (§ 9). Les écrans d'une machine sont à part (`dotfiles/sway/hosts/<hostname>.outputs.conf`), inclus par la
  session et par le greeter.
- `greeter.qml` : point d'entrée de l'écran de connexion (`//@ pragma ShellId greeter`), à côté de `shell.qml` : mêmes `qs.config`,
  `qs.services`, `qs.modules.*` (§ 9).
- Applications de tous les jours, installées par `install.sh` (`README.md`) : `dotfiles/fastfetch`, `starship`, `mpv` et `chromium`
  (partie commune + `hosts/<machine>.conf` pour le décodage vidéo ; extensions `extensions.txt`, réglages de nightTab
  `nighttab.json`, styles de Stylus `stylus.json`), `dconf` (clés GSettings, + `hosts/<machine>.ini`), `mime`
  (applications par défaut), `bash` (bloc ajouté au `~/.bashrc`), `viewnior`, `samba` (fichier système, `scripts/system-setup.sh`).
- `dotfiles/wireplumber/` : règle dont dépend la coupure des sons pendant « ne pas déranger » (§ 4, `doNotDisturb.muteApps`).
  `scripts/stream-full-volume.lua` (+ `60-stream-full-volume.conf`) garde à 100 % le volume principal des flux de lecture,
  invisible dans Quickshell, pactl et wpctl (avertissement dans le journal de WirePlumber s'il est corrigé).
- `dotfiles/webapps/` : extension Chromium `open-links/` (`background.js`, `upload.js`) et son hôte natif `open-link`, relais
  `open-file` et file par profil `office_queue.py`, lanceurs des web apps (`applications/`), manifeste de l'hôte
  (`qs_desktop.open_link.json`) ; développés par `install.sh` (procédure : `deps/README.md`, « Web apps ») (§ 7.10).
- `scripts/desktop.sh` : lancé par l'autostart des deux compositeurs (§ 8.2) ; `scripts/ipc.sh` : `qs ipc call` des raccourcis vers
  l'instance de la session, désignée par son PID (`docs/DEVELOPMENT.md`).
- Le dépôt est désigné par le lien de la config Quickshell (`~/.config/quickshell/desktop`), jamais par un chemin personnel.
- `shell.qml` : `//@ pragma IconTheme Papirus-Dark` (§ 8.1), `//@ pragma ShellId desktop` (même identifiant pour `qs ipc` et les
  dossiers d'état, que la config soit lancée par `-p` ou par `-c`). Imports `qs.config`, `qs.services`, `qs.modules.*`, sans `qmldir`.
- `modules/controls/` : contrôles d'interface autonomes partagés entre la barre, les panneaux, le lanceur, le moniteur, les
  notifications, polkit, la capture et le sélecteur de fonds (`PanelButton`, `PanelField`, `ClearButton`, `PanelFrame`,
  `PanelSwitch`, `QuickButton`, `WheelSteps`). Dépend uniquement de Qt, `config/Theme.qml` et des contrôles du même groupe
  (aucune dépendance sur `services/` ni `modules/bar/`).

Le choix d’une sortie audio (`Audio.setDefaultSink`, panneau ou `$mod+s`) utilise uniquement le défaut natif Quickshell.
WirePlumber fait suivre les applications : `55-playback-follow-default.conf` empêche la restauration d’anciennes destinations
pour les seuls flux de lecture (`state.restore-target = false`). Volumes, coupures et destinations des micros restent retenus.
Les exceptions explicites de la session sont respectées ; aucun helper de routage, aucune file de processus dans Audio.
`Audio.outputIcon(node)` partage la représentation des sorties entre panneaux et notification : métadonnées PipeWire,
type Bluetooth natif associé par adresse, sinon enceintes (DAC compris). Le raccourci et le clic milieu notifient seulement
après confirmation du défaut effectif : départ → destination, volume/muet conservés, icône de destination. Durée 3 s et
étiquette de pile `audio-output` ; les choix dans les panneaux restent silencieux. Une rafale garde son départ et sa dernière
cible ; aucun succès si elle revient au départ.
Le choix en attente sert aux rafales et la notification confirme la sortie globale effective.


## 2. Compositeur

`services/Compositor.qml` (singleton) choisit son backend au démarrage :

| | Sway | Hyprland |
|---|---|---|
| Détection | `SWAYSOCK` | `HYPRLAND_INSTANCE_SIGNATURE` |
| Module | `Quickshell.I3` (`I3.workspaces`, `I3.monitors`, `I3.dispatch()`, `I3IpcListener`) | `Quickshell.Hyprland` (`Hyprland.workspaces`, `.monitors`, `.dispatch()`, `.usingLua`) |

Interface commune : `workspaces` (num, nom, écran, focalisé, visible, urgent, vide), `outputs` (nom, description, x, y, taille
logique, scale, focalisé), `focusedOutput`, `boundsFor(outputs)` (rectangle englobant pur en px logiques, réutilisé par
`WallpaperView`, `WorkspaceThumb` et `ScreenshotTool`, chaque appelant conservant son choix de sorties, son recadrage et son
échelle), et les actions (`focusWorkspace`, `moveWorkspace`, `createWorkspace`,
`moveWindowToWorkspace`, `setPower`, `showAppWindow`, `focusNextActivation`, `exit`…).

- **Hyprland en config Lua uniquement** : `hyprctl keyword` n'existe plus, `dispatch` attend une expression Lua
  (`hl.dsp.focus({ workspace = 4 })`). Avec une config classique (`Hyprland.usingLua` faux), aucune action n'est envoyée (journal).
- **Sway** : l'état de `Quickshell.I3` se périme (espace affiché par un écran jamais mis à jour par un déplacement d'espace, faux
  événements « focus ») : `Compositor` relit `get_workspaces` après chaque événement d'espace et lit focus et visibilité dans l'objet
  IPC de chaque espace. Sorties : seulement celles que `get_outputs` dit `active: true`.
- Ni titre de la fenêtre active ni mode (Sway) / submap (Hyprland) : aucun widget ne les lit (à rétablir avec le widget qui en aura
  besoin, `BACKLOG.md`).
- Commandes de placement écrites dans le journal (`Compositor: placement des espaces : …`).

## 3. Écrans dynamiques

Deux problèmes, deux mécanismes, **un seul** par problème.

### 3.1 Configuration des sorties → le compositeur, écrans identifiés par description

Chaque compositeur configure ses sorties nativement, par **description** d'écran (marque modèle numéro de série), jamais par
connecteur, dans la partie machine de sa config (§ 1). Le reste de la config est commun. Côté Quickshell, la description
(`Compositor.describe`) est la même sous les deux : sans le « Unknown » de Sway pour un champ absent de l'EDID ni les virgules
qu'Hyprland retire (dalle du laptop : `China Star Optoelectronics Technology Co. Ltd 0x1471`). Clé de `hosts/*.json`, des fonds
par écran et des fonds exportés pour l'écran de connexion, qui tourne sous Sway même pour une session Hyprland.

| | Sway 1.12 | Hyprland 0.57 (Lua) |
|---|---|---|
| Identification | `output "LG Electronics 27GN950 207NTLEFY824" …` | `hl.monitor({ output = "desc:…", … })` |
| Mode, position, échelle | `mode`, `pos`, `scale` | `mode`, `position`, `scale` |
| HDR, profondeur | `hdr on/off/toggle`, `render_bit_depth 10` | `cm` (`"hdr"`), `bitdepth` |
| VRR | `adaptive_sync on/off` | `misc.vrr` (le champ `vrr` de `hl.monitor` est sans effet) |
| Désactiver | `disable` | `disabled = true` |
| Écran inconnu | placé à droite, mode préféré | règle de repli `output = ""`, `preferred`, `auto`, échelle `auto` |
| Capot du laptop | `bindswitch --locked --reload lid:on output <desc> disable` / `lid:off … enable` | `hl.bind("switch:on:Lid Switch", …)` → `hl.monitor({ …, disabled = true })`, état relu au chargement |

Pas de Kanshi : il ne transporte ni HDR ni profondeur de couleur (deux sources pour un même écran), le `hyprctl reload` du réveil
écraserait sa configuration, et ses profils conditionnels ne répondent à aucun besoin actuel (réévaluation : `BACKLOG.md`).
Prix : les réglages d'écran d'une machine sont écrits une fois par compositeur, côte à côte dans `dotfiles/*/hosts/`.

Raccourcis Hyprland `$mod+←` / `$mod+→` : voisin géométrique (`hl.get_monitor("l"|"r")`), puis déplacement avec suivi
du focus. Sans voisin ou fenêtre active : aucune action. Ne pas utiliser `+1` / `-1` : ils parcourent l'ordre interne des
écrans, qui peut différer de leur position même avec des identifiants numériques croissants de gauche à droite.

HDR et VRR à l'exécution (`services/Displays.qml`, `$mod+d` = `qs ipc call display toggleHdr`, bascules du panneau de réglages) :
seulement sur les écrans compatibles (Sway `features.hdr` / `features.adaptive_sync` ; Hyprland `hardwareDetails`), sans nom en
dur. Hyprland : la règle posée vise l'écran par la même clé que la config (`desc:…`) et elle est **complète** (mode, position,
échelle, rotation relus sur l'écran), sinon l'écran perd échelle et position ; règles reposées sur `configreloaded` (le `reload`
du réveil les efface) ; arrêt du HDR = retour au mode d'avant (préréglage, 10 bits, blanc SDR à 203 nits).

### 3.2 Répartition des espaces de travail → `services/Outputs.qml`

Quickshell tourne déjà, connaît le compositeur, et la barre a besoin de la même répartition : un seul calcul pour Sway et Hyprland.
Aucune ligne `workspace N output …` dans les configs (sous Sway, la première attribution d'un espace l'emporte et ne pourrait plus
être corrigée). Si Quickshell ne tourne pas, les compositeurs déplacent d'eux-mêmes les espaces d'un écran disparu.

1. Source de vérité : sorties **actives** du compositeur. Hyprland : `FALLBACK` et un moniteur pas encore relu ne comptent pas.
2. Anti-rebond : recalcul 500 ms après le **dernier** changement d'écrans ou de config machine.
3. Répartition imposée par la config machine pour exactement cet ensemble de descriptions, sinon règle générale (§ 3.3).
4. Application en **une seule commande** au compositeur (Hyprland : une fonction Lua dans un seul `hyprctl dispatch`) : chaque
   espace mal placé rejoint l'écran de son bloc ; chaque écran affiche ensuite, parmi ses candidats (recréés s'ils sont vides) :
   l'espace qu'on y a choisi depuis le dernier placement ; sinon la vue de cette configuration d'écrans si elle a déjà existé (un
   écran éteint puis rallumé retrouve sa vue) ; sinon celle d'avant le changement ; sinon le premier espace existant de son bloc,
   sinon le premier de son bloc. Puis l'espace focalisé **avant** le changement est refocalisé.
   Mémoire de vue par configuration (`layoutKey`), relevée 300 ms après chaque changement d'espaces et à chaque placement ;
   Hyprland : suspendue dès `monitoradded` / `monitorremoved` (`Compositor.outputsChanging`), car Hyprland ramène les espaces
   d'un écran rallumé avant la relecture des moniteurs.
5. **Espace créé hors de son écran** (fenêtre envoyée vers un espace inexistant, commande native) : 100 ms plus tard, déplacé sur
   son écran ; focalisé, il le reste, et son écran de départ reprend l'espace qu'il affichait. **Bouche-trou** (écran vidé de son
   seul espace, Sway en crée un au premier numéro libre) : jamais déplacé (boucle sinon) ; l'écran affiche le premier espace de son
   bloc qui n'est pas ailleurs, le bouche-trou vide disparaît.
6. Un espace déplacé à la main reste où il est jusqu'au prochain changement d'écrans.

**Vérification Hyprland (Quickshell 0.3.2)** : une réponse initiale arrivée après une création peut supprimer ce nouvel espace
du modèle natif ; `refreshWorkspaces()` ne recrée pas les éléments manquants. Avant une répartition et après une rafale de
créations, `Compositor` lit `hyprctl -j workspaces` (délai maximal 2 s, trois tentatives espacées de 500 ms en cas d'échec).
La lecture complète seulement les espaces absents ou sans écran du modèle natif ; les autres conservent leurs données natives.
Un événement structurel pendant la lecture invalide sa réponse et impose une nouvelle lecture. Les créations restent en attente
pendant cette vérification et la stabilisation des écrans ; après déplacement, fenêtres et moniteurs natifs sont rafraîchis.
Aucune scrutation au repos, aucun délai supplémentaire dans les lancements automatiques. Test de régression :
`python3 scripts/test-workspace-startup.py` (Quickshell réel, sockets Hyprland et commande de lecture factices, bus privé).

Raccourcis : `$mod+N` et `$mod+Ctrl+N` → `scripts/ipc.sh outputs focus|moveWindow N` (~45 ms de plus ; commande native si
Quickshell ne répond pas) : un espace inexistant naît directement sur l'écran de son bloc (Sway : `focus output X; workspace number N` ;
Hyprland : créé sur l'écran focalisé puis déplacé, dans la même requête, sinon `follow_mouse` reprend le focus).

**Début de session** : `scripts/desktop.sh` passe `QS_DESKTOP_HOME=<secondes de /proc/uptime>` au premier lancement ; `Outputs` le
lit à sa création (une fois par processus, dans la minute) : chaque écran affiche le premier espace de son bloc (1 / 4 / 7), focus
sur l'écran principal, pour toutes les répartitions des 10 s suivantes, sauf si l'utilisateur change d'espace entre-temps.
`qs ipc call outputs home` reste pour les tests.

### 3.3 Règle générale

- Ordre des écrans : **écran principal d'abord**, puis les autres de gauche à droite (x, puis y).
- Écran principal : celui qui a l'espace 1 si une répartition imposée s'applique (§ 4), sinon celui de la config machine
  (`primaryOutput`), sinon le plus grand en surface logique (égalité : le plus à gauche).
  Sans compositeur reconnu : le premier écran.
- Blocs : `floor(9 / n)` chacun, le reste (+1) aux premiers écrans dans cet ordre ; blocs contigus.

| Écrans | Résultat |
|---|---|
| 1 | 1-9 |
| 2 | principal 1-5, autre 6-9 |
| 3 | principal 1-3, gauche 4-6, droite 7-9 (ce desktop : DP-2 = 1-3, DP-1 = 4-6, DP-3 = 7-9) |
| 4 | principal 1-3, puis 4-5, 6-7, 8-9 de gauche à droite |
| 5 | 1-2, 3-4, 5-6, 7-8, 9 |

### 3.4 Tests

`scripts/test-outputs.sh [sway|hyprland]` : session isolée (Sway headless ; Hyprland imbriqué dans la session Hyprland), sa propre
instance Quickshell sur ce dépôt, trois écrans comme le desktop, fenêtres `zenity` sur les espaces 1, 2, 4–9. Scénarios : ajout
d'écrans, désactivation / réactivation, débranchement, 2 puis 1 écran, aucun écran actif, écran principal et focalisé éteint puis
rallumé, fenêtre envoyée vers un espace inexistant (avec et sans focus), `$mod+N` / `$mod+Ctrl+N` depuis un autre écran, bouche-trou,
début de session. Contrôles : répartition recalculée indépendamment (jq), espaces sur le bon écran, focus et vue conservés, aucune
fenêtre perdue, nombre de commandes de placement borné.
Limites : les écrans virtuels portent tous la description « Unknown Unknown Unknown » (la répartition imposée par description se
teste sur les vrais écrans) ; un écran virtuel créé pendant la veille hérite de `power off`.

## 4. Config par machine

`hosts/default.json` + `hosts/<hostname>.json` (hostname lu dans `/proc/sys/kernel/hostname`). `config/Settings.qml` charge
`default.json` puis superpose le fichier de la machine **au premier niveau** (une clé remplace entièrement celle de `default.json`).
Relu à chaud (`FileView.watchChanges`).

Tout ce qui se détecte n'y figure pas : batterie (`UPower`, batterie de laptop seulement — l'alimentation USB-C `ucsi-source-psy`
de ce desktop n'en est pas une), rétroéclairage (`/sys/class/backlight`), GPU (§ 7.16), interface réseau, `checkupdates`.

`hosts/terrier.json` (ce desktop ; `terminal`, `mediaPlayer`, `notificationsOutput`, `nightLight` viennent de `default.json`) :

```json
{
  "profile": "jeux",
  "updateCommand": "paru -Syu",
  "agendaCommand": "PYTHONPATH=$HOME/mcp-thunderbird exec python3 -m mcp_thunderbird.agenda",
  "wallpaper": { "kind": "triptych", "path": "triptych/green-storm" },
  "doNotDisturb": { "muteApps": ["discord", "whatsapp"] },
  "primaryOutput": "Dell Inc. Dell AW3418DW #ASPFPBQwWjbd",
  "greeter": { "defaultSession": "wayland/sway-vulkan" },
  "bars": {
    "primary":   { "left": [["menu"], ["workspaces"], ["mpris", "volume", "slider"]],
                   "right": [["updates"], ["gpu", "cpu", "memory"], ["clockDate"], ["tray", "settings"]] },
    "secondary": { "left": [["workspaces"], ["volume", "slider"]], "right": [["gpu", "cpu", "memory"], ["clock"]] },
    "LG Electronics 27GN950 207NTHMFY841": { "left": [["workspaces"], ["volume", "slider"]], "right": [["network"], ["clock"]] }
  }
}
```

- `profile` : `jeux` ou `travail` (défaut, `default.json`). Seule clé lue hors de Quickshell : `scripts/profile.sh` la donne à Sway
  (`include profiles/<profil>.conf`), à Hyprland (`lua/profile.lua` → `profiles/<profil>.lua`) et à `install.sh`. **jeux** : règles
  et démarrage de Steam, de ses jeux (EVE, gamescope) et de Deluge (espaces 9 et 7), Discord-WhatsApp sur 5, Spotify sur 6,
  paquets `deps/games.txt`. **travail** : DigitalMicrograph sur 5 (Wine : app_id ou classe X11 `digitalmicrograph.exe`), Windows sur 6,
  Thunderbird sur 7, Discord-WhatsApp sur 8, Spotify sur 9 ; paquets `deps/work.txt`. Les espaces de Discord-WhatsApp et de Spotify viennent du
  profil (`$ws_chat` / `$ws_music` sous Sway, `workspaces.chat` / `.music` sous Hyprland), leurs règles restent communes.
  Thunderbird et la console Windows suivent aussi le profil (`$ws_mail` / `$ws_windows`, `workspaces.mail` / `.windows`). Glyphes
  des espaces : `Theme.icon.workspaces[Settings.profile]`. Changement : éditer la clé (ou `install.sh --profil …`), puis recharger le
  compositeur.
- `primaryOutput` : écran principal, par description. `workspaceLayouts` (facultatif, absent ici : la règle générale tombe juste) :
  liste de répartitions imposées, chacune `{ "<description>": [1, 2, 3], … }`, appliquée quand l'ensemble des écrans actifs est
  exactement celui-là (la première qui correspond). Au plus une clé `"*"` : un seul autre écran, quel qu'il soit. L'écran de
  l'espace 1 devient le principal (barre `primary`, focus de début de session, écran de connexion). Chaque numéro 1–9 une fois,
  sinon la répartition est ignorée avec un avertissement. Laptop (`hosts/corelabs-laptop.json`) : dalle + un écran externe
  quelconque → externe 1-6 (principal), dalle 7-9 (mails, Discord, Spotify du profil travail) ; capot fermé ou deux écrans
  externes : règle générale.

- `bars` : l'écran principal reçoit `primary` ; les autres, leur entrée par description, sinon `secondary` (un écran inconnu a
  toujours une barre ; un écran qui a sa propre entrée mais devient principal garde tray et réglages). Chaque côté est une liste de
  **pilules**, chaque pilule une liste de modules. Modules : `menu`, `workspaces`, `mpris`, `volume`, `slider`, `updates`, `gpu`,
  `cpu`, `memory`, `clock`, `clockDate`, `network`, `tray`, `settings`, `battery`, `backlight`. Module sans donnée ou sans matériel :
  masqué ; pilule entièrement masquée : retirée. Sans écran décrit au bout de 10 s : disposition par défaut.
- `terminal` : préfixe qui lance une commande dans un terminal **et attend sa fin** (liste : chaque terminal a sa syntaxe).
- `mediaPlayer` : lecteur préféré (nom D-Bus après `org.mpris.MediaPlayer2.`) : suivi s'il joue, sinon un lecteur qui joue, sinon lui ;
  un lecteur arrêté n'est plus suivi.
- `updateCommand` : absente → `paru`, sinon `yay`, sinon `sudo pacman -Syu`.
- `agendaCommand` : commande shell qui imprime les prochains rendez-vous en JSON (§ 7.17) ; absente : pas de rendez-vous. Ici et sur le
  laptop : `PYTHONPATH=$HOME/mcp-thunderbird exec python3 -m mcp_thunderbird.agenda` (dépôt `mcp-thunderbird` cloné à part).
- `remindersSocket` : chemin du socket Unix des rappels calendrier de Thunderbird (relatif à `$XDG_RUNTIME_DIR` ou absolu ;
  `"mcp-thunderbird.sock"` sur `terrier` et `corelabs-laptop`, vide : désactivé) (§ 7.2).
- `nightLight` : horaire de départ `{ "schedule": true, "from": "20:00", "to": "06:00" }`, ensuite réglé depuis le panneau (état local),
  comme `doNotDisturb` ; `"temperature": 3239` (kelvins), aussi valeur de départ, ensuite réglée au curseur du panneau (1700 à 4700 K).
- `doNotDisturb` : horaire de départ `{ "schedule": true, "from": "21:00", "to": "07:00" }`, ensuite réglé depuis le panneau (état local).
- `doNotDisturb.muteApps` : applications qui jouent elles-mêmes le son de leurs notifications, coupées pendant « ne pas déranger », par
  `application.id` du flux (web apps : `env PULSE_PROP_OVERRIDE=application.id=whatsapp chromium …` dans leur lanceur) ou par
  binaire ; ici `["discord", "whatsapp"]`. Va avec `dotfiles/wireplumber/wireplumber.conf.d/50-dnd-no-restore.conf` (WirePlumber ne
  retient ni volume ni coupure de ces flux).
- `idle` : `timeout` (300 s par défaut), `lockOnIdle` et `lockBeforeSleep` (null : machine avec batterie ; true/false : choix explicite).
- `wallpaper`, `wallpapersDir` : fond par défaut et dossier des fonds (§ 7.11).
- `greeter.defaultSession` : session proposée par l'écran de connexion tant que l'utilisateur n'en a choisi aucune,
  `wayland/<fichier .desktop sans extension>` ou `x11/…` ; `wayland/sway` par défaut, `wayland/sway-vulkan` ici (§ 9).
- Les icônes d'espaces de travail font partie de la charte → `Theme.qml`, pas de la config machine.

## 5. Thème

`config/Theme.qml` porte toutes les valeurs (palette Catppuccin Mocha statique, aucun générateur), `docs/THEME.md` les règles et
les usages. Aucune couleur, police ou taille hors de `Theme.qml`.

## 6. Services

Singletons de `services/`. Les widgets ne lisent que les services ; aucun `Process` dans l'UI.

| Service | Rôle | Source |
|---|---|---|
| `Compositor` | interface commune Sway / Hyprland (§ 2) | `Quickshell.I3` / `Quickshell.Hyprland` |
| `Outputs` | écrans actifs, principal, répartition des espaces (§ 3) | `Compositor`, `Settings` |
| `Displays` | HDR et VRR | `Compositor` |
| `Audio` | sortie et entrées, volumes, coupure « ne pas déranger » | `Quickshell.Services.Pipewire` ; `pw-dump`, `wpctl` (profils Bluetooth) |
| `Media` | lecteur suivi par le module média et les touches | `Quickshell.Services.Mpris` |
| `SystemStats` | CPU, mémoire (5 s) | `/proc` (`FileView`) |
| `Gpu` | utilisation et température (5 s) | `nvidia-smi` (`CliRunner`) ou sysfs (§ 7.16) |
| `Monitor` | statistiques détaillées, panneau ouvert seulement (processus indexés `PID:démarrage`, annulation à la fermeture) | `/proc`, `/sys`, `nvidia-smi`, `df`, `scripts/monitor-processes.py` (`CliRunner`) |
| `Network` | coordination NetworkManager, visibilité des panneaux, façade de débit | `NetworkTraffic` (`/proc/net`, débit sur temps écoulé, re-base propre), `Quickshell.Networking`, `nmcli` (`CliRunner` pour détails Wi-Fi/filaire, création des profils Wi-Fi entreprise) |
| `Tailscale`, `ZeroTier` | onglets du panneau VPN | `tailscale`, `zerotier-cli`, `ip` ; `Poller`, `CliRunner` |
| `Vpn` | NordVPN | `nordvpn` (une seule file de commandes, `CliRunner`) |
| `OpenConnect` | profils OpenConnect (onglet VPN du panneau VPN) | `openconnect --authenticate` sans droits, `pkexec` + outil root `openconnect-tunnel`, interface du tunnel (`Network`), `ip` |
| `NmVpn` | VPN de NetworkManager (onglet VPN) | `nmcli` ; `Poller`, `CliRunner` |
| `Bluez` | Bluetooth | `Quickshell.Bluetooth` ; `bluetoothctl` (appairage) |
| `Disks` | disques amovibles | `busctl`, `gdbus monitor`, `udisksctl` |
| `Notifs` | serveur de notifications (files actives, actions, ordre, délais, rétention d'images `RetainableLock`, sérialisation groupée `Qt.callLater` + cache JSON par entrée pour le rechargement) | `Quickshell.Services.Notifications`, `NotifsCodec.js` (texte/markup/liens/rendu, URI/icônes sûres et confinement `pruneIcons`, préparation/sérialisation/restauration) |
| `Reminders` | rappels calendrier Thunderbird en direct (instantanés, replis gardés au rechargement, actions *Snooze* / *Dismiss* / *Details* / lien) (§ 7.2) | socket Unix `Settings.remindersSocket` (`Quickshell.Io.Socket` + `SplitParser`), `mcp-thunderbird` |
| `FileOps` | fin et questions des copies de Nemo, notifiées | `ToplevelManager` (titres des fenêtres de Nemo), `notify-send`, `gettext` (traduction de Nemo), fichiers ouverts en écriture par Nemo (`/proc`, dossier d'arrivée) |
| `Updates` | mises à jour en attente | `checkupdates` (`CliRunner`) |
| `AgentUsage` | limites 5 h / semaine des agents de code (relève 10 s après le démarrage, puis centre de notifications ouvert ou en aperçu seulement ; jeton expiré : dès que son fichier change, `FileView`) | `scripts/agent-usage.py` : `codex app-server`, `agy -p /usage`, API d'usage de Claude Code et de Grok (jeton lu, jamais réécrit) |
| `Snapcast` | clients multiroom (connecté/hors ligne, muet, volume ; pièce locale liée 1:1 à son sink matériel PipeWire ; serveur local ou distant via propriété `snapcast.url` d'un sink tunnel ; panneau audio ouvert sur sortie Multiroom seulement) | HTTP JSON-RPC (`127.0.0.1:1780/jsonrpc` ou `snapcast.url`, `XMLHttpRequest` natif, aucun script externe) ; serveur hôte déployable via `scripts/multiroom-setup.py` + `dotfiles/multiroom/` (`hosts/multiroom-host.local.json`) |
| `MultiroomHandoff` | décision de transfert et coordination des lecteurs : bascule auto AirPlay (`ShairportSync`) → `Multiroom` au démarrage de la lecture ; au passage `Multiroom` → sortie locale, coupe AirPlay (`systemctl --user restart shairport-sync`) et transfère Spotify Connect en local si Spotify est ouvert et en cours sur un autre appareil ; à la reprise AirPlay depuis l'iPhone juste après Spotify local, relance la lecture distante si iOS l'a laissée en pause ; relaie les contrôles média (`Media.qml` : pause/lecture/suivant/précédent) sur AirPlay 2 avec tolérance post-saut 5 s et repli coupure AirPlay sur pause (`IpcHandler` `handoff`) | `SpotifyClient` (`services/SpotifyClient.qml`, `Scope` interne non-singleton : API Web Spotify OAuth PKCE via `XMLHttpRequest`, identifiants dans `~/.config/qs-desktop.local/spotify.json` créés une fois par `scripts/spotify-auth.py`, rotation atomique dans `$XDG_STATE_HOME/qs-desktop/spotify-token.json`, suivi unique d'opération active, 1 seul réessai 401, délais, annulation et rejet des réponses périmées), `Audio`, `Quickshell.Services.Mpris`, `systemctl --user restart shairport-sync` (borné par `timeout 5s`), `busctl --user get-property` (`org.gnome.ShairportSync.Active`) |
| `Battery`, `Brightness` | laptop | `UPower` ; `/sys/class/backlight` (suivi du connecteur DRM dans `Quickshell.screens`, masqué dalle désactivée / capot fermé) + `brightnessctl` |
| `Charging` | préservation / départ, détails de batterie | API UPower par client Gio ponctuel (`batteryctl.py`), confirmation sysfs ; aucun démon ajouté |
| `SleepMode` | veille puis hibernation (`suspend-then-hibernate`) et délai depuis `BatteryPanel` | `gdbus` (`CanSuspendThenHibernate`), drop-ins `logind`/`sleep`, helper root + polkit (`scripts/hibernate-setup.sh`) ; aucun démon ajouté |
| `Profiles` | profils d'énergie | `PowerProfiles` (power-profiles-daemon) |
| `Rfkill` | mode avion | `rfkill` (`CliRunner` + écoute `rfkill event`) |
| `NightLight` | veilleuse : état, horaire (`Schedule`), température | `Hyprsunset` sous Hyprland (`hyprsunset`, `hyprctl`), `Gammastep` sous Sway (`gammastep`) |
| `Idle` | veille des écrans | `IdleMonitor`, `systemd-inhibit`, `gdbus monitor` (`PrepareForSleep`) |
| `Polkit` | agent polkit | `Quickshell.Services.Polkit` |
| `Session` | verrouiller, déconnexion, redémarrage, extinction | `Compositor`, `systemctl` |
| `Screenshot` | outil de capture | `ScreencopyView`, `Toplevel`, `wl-copy` |
| `Wallpapers` | fonds d'écran | `FileView`, cache |
| `Apps` | applications (lanceur, menu), historique, favoris | `DesktopEntries` + filtres `find`/`awk` |
| `Windows` | fenêtres ouvertes, géométrie (vue d'ensemble), focus et pointeur | `Quickshell.Hyprland` ; `swaymsg -t get_tree` (`CliRunner`) ; `DesktopEntries` |
| `Places` | dossiers XDG, fichiers récents | `xdg-user-dir`, `recently-used.xbel`, `xdg-open` |
| `Icons` | icônes du tray et des types MIME, choisies comme GTK | thème Papirus-Dark |
| `Launch` | lancement d'applications sans l'environnement propre au processus (`qs-env.sh`) | `Quickshell.execDetached` |
| `Agenda` | rendez-vous Thunderbird de la carte calendrier (§ 7.17) | `Settings.agendaCommand` via `CliRunner` (remplacement après succès normal 0, flux complets et jeton courant) |
| `CliRunner` | lanceur partagé des commandes ponctuelles (`run`, `runCommand`, `runWithInput`, `cancel`) | `Process` par requête avec jeton monotone (`requestId`), attente fin de processus + `stdout`/`stderr` complets (`normalExit`, `succeeded`) |
| `WidthTexts` | largeurs fixes des modules, mesurées une fois pour toutes les barres | — |

Restent hors Quickshell, faute d'équivalent : `nvidia-smi`, `checkupdates`, `agent-usage.py` (ni client HTTP ni JSON-RPC sur stdin en QML), `nordvpn`, `tailscale`, `zerotier-cli`, `openconnect`, `busctl` / `gdbus` /
`udisksctl` (pas d'accès D-Bus générique en QML), `bluetoothctl` (pas d'agent d'appairage dans Quickshell), `nmcli` (détails, VPN),
`notify-send`, `wl-copy` (le presse-papiers de Quickshell ne gère que du texte, et seulement avec un appui récent), `xdg-open`,
`brightnessctl`, `gammastep`, `hyprsunset` (pas de réglage gamma ni de matrice de couleur dans Quickshell), `rfkill`, `pavucontrol` et `nm-connection-editor` (boutons « avancé »).

## 7. Composants

### 7.1 Barre et popups

- Une barre par écran actif (`Variants { model: Quickshell.screens }`), créée et détruite à chaud, disposition de la config machine
  (§ 4). Au démarrage, le contenu attend que chaque écran affiche son fond (au plus 3 s) ; pas au rechargement à chaud.
- Aucun tooltip dans la barre ; les modules du tray et l'engrenage ont un **aperçu au survol** (carte, 150 ms), épinglé au clic.
- **Contrôles partagés** (`modules/controls/`) : `PanelButton`, `PanelField`, `ClearButton`, `PanelFrame`, `PanelSwitch`,
  `QuickButton` et `WheelSteps` sont autonomes (Qt, `config/Theme.qml` et entre eux uniquement), tandis que `BarState`,
  `OverlayPopup`, `TrayButton`, `PreviewArea` et la coordination des popups restent dans `modules/bar/`.
- **Popups** : surfaces Overlay à clavier exclusif (`modules/bar/OverlayPopup.qml`, base du lanceur, du menu, du panneau de
  réglages, des cartes du tray, de polkit) — un popup Wayland « grab » ouvert depuis une barre ne reçoit jamais le clavier sous Sway.
  Fermeture : Échap, appui à côté (non transmis à ce qui est dessous), sur une barre, sur un autre écran (`OutsideClick.qml`, surfaces
  transparentes créées après l'affichage). Un seul popup à la fois (`BarState.closePopups`). Un appui sur le bouton d'un popup ouvert
  le ferme. Écran ou bouton disparu : popup fermé. Pendant le verrouillage, aucun `OverlayPopup` ne s'ouvre.
- Menu d'applications, réglages, batterie et panneaux natifs du tray (notifications, réseau, Bluetooth, VPN) : **un seul exemplaire**
  partagé entre toutes les barres, chargé à la première ouverture sous le bouton qui l'ouvre ; le raccourci le ferme s'il est ouvert,
  sinon l'ouvre sous le bouton de l'écran focalisé (`BarState.toggleFromShortcut`). Créés par `modules/menus/Panels.qml`, qui inscrit
  leurs `LazyLoader` dans `BarState` (pas d'import circulaire). `NotificationsPanel` gèle ses lignes panneau fermé (synchronisation
  incrémentale `ScriptModel` à la réouverture, vidage immédiat si l'historique devient vide) ; `NetworkPanel`, `BluetoothPanel` et
  `VpnPanel` libèrent leurs listes/vues dynamiques à la fermeture. `DisksPanel` (ouverture automatique sur disque chiffré) et
  `AppMenuPanel` (un par application du tray) restent locaux à `Tray.qml`.
- **Menus des applications du tray** : cartes (`AppMenuPanel.qml`) — titre = nom de l'application, entrées dbusmenu en lignes,
  sous-menus en sections ; clics gauche et droit ouvrent la carte. Steam : après une entrée autre qu'un jeu ou « Exit Steam », sa
  fenêtre et son espace sont affichés (`Compositor.showAppWindow` ; Sway : `mouse_warping none` le temps de ce focus).
  L'icône d'une application remplacée par un module natif (nm-applet, blueman, udiskie, NordVPN) est masquée si le module existe.
- **OSD** (`modules/osd/`) : volume, micro, luminosité, déclenché par `qs ipc`.

### 7.2 Notifications

- `services/Notifs.qml` (assisté par le module pur `services/NotifsCodec.js` pour le texte/balisage/liens/rendu, la résolution URI/icônes sûres + confinement `pruneIcons`, et la préparation/sérialisation incrémentale/restauration), comportement de Dunst 1.13 : délais (celui de l'application, sinon 10 s ; jamais pour une critique),
  suspendus sous le pointeur ; tri urgence puis arrivée ; doublons « (N) » ; étiquettes de pile (`x-dunst-stack-tag`,
  `x-canonical-private-synchronous`) ; remplacement par identifiant ; indicateurs `(A)` `(U)` ; âge au-delà de 60 s ; markup Pango
  traduit pour Qt. Capacités annoncées : celles de Dunst. La sérialisation vers `PersistentProperties` (`history`, `live`,
  `iconFiles`) est groupée par tour de boucle (`Qt.callLater(flushPersist)`) avec cache JSON par entrée figée afin d'éviter la
  resérialisation complète d'un lot tout en conservant la restauration intégrale après rechargement.
- Écran : `notificationsOutput` (`primary` ou description), l'écran principal à défaut.
- Souris : gauche ferme ; milieu lance l'action `default` (ou l'unique action, ou ouvre l'unique lien) ; droit ferme tout ; boutons
  pour les actions nommées. Ouvrir une notification affiche l'espace et la fenêtre de l'application (`focusNextActivation` : Quickshell
  ne transmet pas de jeton d'activation, la fenêtre n'est que marquée urgente).
- Icônes en fichier temporaire (Chromium) copiées à la réception dans `<cacheDir>/notification-icons/` (vidé au démarrage).
- Centre de notifications (cloche du tray) : 100 dernières fermées, carte média ; « ne pas déranger » (clic droit sur la cloche) :
  seules les critiques et les réponses à ton geste (capture enregistrée, copie terminée) s'affichent, sons des `muteApps` coupés ; horaire réglable.
- Le centre grandit selon son contenu jusqu’à la marge basse de l’écran (10 px) ; seule la liste défile, avec une barre
  native Qt Quick Controls dans la charte du menu d’applications. Titre, carte média et commandes restent au-dessus.
- Limites des agents de code (`AgentUsageCard.qml`, sous la carte média) : Claude Code, Codex, Antigravity, Grok ; par agent, offre et
  jauges 5 h / semaine (Grok : semaine et/ou mois) avec l'heure de remise à zéro. `services/AgentUsage.qml` (créé au démarrage,
  `shell.qml`) lance `scripts/agent-usage.py` (un seul processus Python, les quatre agents en threads parallèles émettant une ligne
  JSON chacun au fil de l'arrivée) 10 s après le
  démarrage du bureau, pour que la première ouverture soit immédiate, puis à l'ouverture du centre et toutes les 2 min tant qu'il
  est affiché, au plus une relève par minute ; rien centre fermé. Limites gardées au rechargement (`PersistentProperties`) ; un
  rechargement avant toute réponse relance la relève. Les délégués QML et leurs logos SVG sont conservés entre relèves (`ScriptModel`
  sur `agentIds`). Sous `QS_TEST` : rien, sauf faux script (`QS_AGENT_USAGE_SCRIPT`). Sources reprises d'Omarchy (`bin/omarchy-agent-usage-*`) :
  Codex et Antigravity par leur CLI (`codex app-server` → `account/rateLimits/read`, `agy -p /usage --output-format json`), Claude
  Code et Grok par leur API d'usage avec le jeton de leur CLI (`~/.claude/.credentials.json`, `~/.grok/auth.json`), lu seulement,
  jamais rafraîchi, envoyé en en-tête à son seul hôte, sans suivre de redirection. Jeton expiré : rien n'est envoyé, le CLI le
  renouvelle à son prochain lancement. Relève ratée : dernières limites gardées, estompées.
- Affiché seulement avec un **abonnement actif** (`subscribed`, ta demande du 2026-12-12) : Claude, `subscriptionType` de ses
  identifiants ; Codex, `chatgpt_plan_type` de son jeton d'identité puis `planType` de sa réponse (offre gratuite : Codex n'est pas
  lancé) ; Grok, l'offre mise en cache par son CLI, sinon une réponse de facturation portant une limite (connexion expirée : non
  confirmé) ; Antigravity, rien ne distingue son offre localement : une réponse portant des quotas Gemini. Inconnu (pas de
  réponse) : l'état déjà établi ; jamais établi : masqué. `agy` n'est lancé que si le trousseau (`org.freedesktop.secrets`) est
  sur le bus de session (`gdbus`, sans l'activer) : sans lui, il écrit `cache/antigravity-keyring-unavailable` et redemande une
  connexion. Trousseau activable seulement (pas encore lancé) ou verrouillé (propriété `Locked` de la collection par défaut) :
  Antigravity pas relevé ; activé ou déverrouillé depuis une relève, il demanderait son mot de passe sans raison visible.
  Tests : `python3 scripts/test-agent-usage.py` (faux CLI, serveur local).
- Historique et « ne pas déranger » conservés au rechargement (`PersistentProperties`), pas au redémarrage.
- IPC `notifications` : `close`, `closeAll`, `historyPop`, `count` ; `notificationCentre toggle` ouvre ou ferme le centre (cloche de
  l'écran focalisé, `BarState.toggleFromShortcut`).
- **Rappels calendrier Thunderbird** :
  - `services/Reminders.qml` (`shell.qml`, actif dès le démarrage) : attend `PersistentProperties.onLoaded` puis s'abonne à `Settings.remindersSocket` (`subscribeReminders`, backoff `[2, 2, 4, 8, 15, 30]` s réinitialisé sur trame `reminders` valide) aux rappels `DISPLAY` de `mcp-thunderbird`, garde les replis au rechargement à chaud (`PersistentProperties`, nettoyés dès le premier instantané actif), lit les trames via `SplitParser { splitMarker: "" }` + tampon `O(N)` `_rxParts` borné à 2 Mio (en s'appuyant sur `ensure_ascii=True` côté pont), déduplique les instantanés identiques et les clés en double, applique un délai d'expiration de 35 s par action en vol (`_inFlight` en `Map`, pas de collisions de clés prototypes), enchaîne les actions groupées par lots séquentiels de 200 clés (`_bulkQueue`), filtre `locationUrl` (`http(s)://` sans espace ni caractère de contrôle C0/C1 à la réception et dans `openUrl`), et expose `dismiss`, `snooze`, `dismissAll`, `snoozeAll`, `open` (`Compositor.showAppWindow("org.mozilla.Thunderbird")`) et `tuck` / `tuckAll`.
  - `modules/bar/PanelScrollView.qml` : zone défilante étroite partagée entre `NotificationsPanel.qml` et `RemindersList.qml` (recalage `clampPosition()`, gouttière constante et barre de défilement sur `Theme.notificationCentre` exclusivement).
  - `modules/bar/SnoozePicker.qml` et `modules/bar/RemindersList.qml` : vue partagée avec pastille de couleur du calendrier (`Theme.calendar.calendars`), horaire en chiffres tabulaires et délai relatif (minuteur 30 s actif seulement si `visible && windowShown && items.length > 0 && now <= 0 && !Session.lockActive`), lieu aplati sur une ligne (`.trim()`, `Text.PlainText`, clic qui ferme aussi le panneau), gouttière de barre de défilement constante (`Theme.notificationCentre.scrollbarWidth`), *Snooze* / *Dismiss* / *Details*, *Snooze all* / *Dismiss all* si plusieurs rappels, et `SnoozePicker` chargé paresseusement via `Loader` (`5m`–`1d` ou saisie libre validée par `/[0-9]{0,4}/` et `<= 5 256 000` min avec `Entrée` / `Échap` et reprise du focus après erreur).
  - `modules/notifications/NotificationPopups.qml` : pile complète bornée à `availableHeight` (sous `Theme.bar.exclusiveZone` et marges `Theme.notification.offset`) avec masque d'entrée `Region` limité aux surfaces visibles (clics passants dans les zones vides). Le popup groupé critique (`Theme.notification`) reste prioritaire en tête (`RemindersList` chargé paresseusement via `Loader`, liste bornée acycliquement à `min(Theme.notification.maxHeight, max(0, maxReminderHeight - reminderChrome))` où `maxReminderHeight = min(availableHeight, max(reminderChrome + Theme.notification.iconSize, floor(availableHeight * 0.6)))`), **perce le mode « ne pas déranger »**, bascule `WlrLayershell.keyboardFocus` sur `WlrKeyboardFocus.OnDemand` pendant la saisie d'un report (`(remindersLoader.item?.editing ?? false) && !Session.lockActive`), intercepte `Échap` sur le popup, et se replie par `×` ou clic milieu (`tuckAll()`) ou clic droit (`Notifs.closeAll()` + `tuckAll()`). Les `NotificationCard` normales occupent l'espace restant (`maxNotifsHeight`) dans un `Flickable` borné (`clampPosition()`, barre `Theme.notificationCentre` affichée seulement en débordement, sans gouttière au repos) pour garder rappels et notifications prioritaires accessibles.
  - `modules/bar/NotificationsPanel.qml` : `PanelCard` (masquée si vide) au-dessus de `MediaCard` chargeant `RemindersList` paresseusement via `Loader` (`active: root.visible && Reminders.active.length > 0`) pour tous les rappels actifs (repliés compris), `holdOpen: remindersExpanded`, reprise du focus clavier via `keepKeyboard()` + interception `Échap` sur `remindersLoader`, liste plafonnée à `min(Theme.panel.maxListHeight, max(Theme.notification.iconSize, floor(availableContentHeight / 3)))` et plancher de l'historique à `floor(Theme.panel.maxListHeight / 2)` quand des rappels sont actifs (avec `clampPosition()` sur la liste).
  - `Tray.qml` : la cloche passe à `notification-active` tant que `Reminders.active.length > 0` (sauf en « ne pas déranger », où `notification-disabled` reste prioritaire).
  - IPC `reminders` : `state` (JSON `connected`, `count`, `popupCount`, `tuckedCount`, `lastError`) et `tuckAll`.

### 7.3 Lanceur (`modules/launcher/`)

- Comportement de `rofi -show drun` (Rofi 2.0) : `DesktopEntries.applications` + filtres que Quickshell n'applique pas (`OnlyShowIn` /
  `NotShowIn` selon `XDG_CURRENT_DESKTOP`, `TryExec` introuvable, `Exec` absent).
- Ordre : historique (le plus lancé d'abord, 25 entrées, `launcher.json` dans l'état local), puis par nom. Recherche : tous les mots,
  sans casse, dans nom, nom générique, `Exec`, catégories, mots-clés, commentaire ; « -mot » exclut.
- Lancement dans `Settings.terminal` si `Terminal=true`. Texte sans résultat ou Ctrl+Entrée : commande `sh -c` ; Maj+Entrée sans
  résultat, Ctrl+Maj+Entrée : dans un terminal.
- Surface couvrant la zone utile de l'écran focalisé ; clavier de Rofi (Entrée, Ctrl+J/M, Haut/Bas, Ctrl+P/N, Tab, Pages, Début/Fin,
  Ctrl+Haut/Bas = textes précédents, Maj+Suppr = retirer de l'historique, édition Emacs, Échap) ; souris : clic sélectionne, double clic
  lance. Hauteur bornée à l'écran. IPC `launcher toggle|open|close`.

### 7.3b Vue d'ensemble des fenêtres (`modules/overview/`, Super)

Façon « Activités » de GNOME, tout dans Quickshell (conception : `docs/superpowers/specs/2026-12-11-overview-design.md`).

- **Appui court sur Super relâché seul (≤ 300 ms)** ouvre et ferme (Hyprland : `/proc/uptime` en Lua sur `SUPER_L` + `SUPER + SUPER_L`,
  `release = true`, zéro timer alloué ; Sway : `bindsym --no-repeat Super_L nop overview-super-down` et `--release Super_L nop overview-super-up`
  reçus en FIFO par l'`I3IpcListener` déjà ouvert de `services/Compositor.qml` + un `Timer` statique dans `Overview.qml`, annulé
  aussitôt sur tout autre raccourci ; note Sway : `bindsym --no-repeat Super_L` absorbe l'appui `Super_L` pour les clients qui
  n'inhibent pas les raccourcis, contrairement au `non_consuming = true` d'Hyprland) ; un appui prolongé relâché seul (hésitation
  sur un raccourci) ou Super+touche ne l'ouvre pas. Échap ou clic à côté des miniatures : fermeture. Rien pendant le verrouillage ; les autres popups se
  ferment (`OverlayPopup`). IPC `overview toggle|open|close|isOpen|rects` (`rects` : géométrie, pour le test).
- Plein écran sur l'écran focalisé, barres comprises (couche Overlay, `ExclusionMode.Ignore`) : fond d'écran flouté sous un voile
  (comme le verrouillage), recherche en haut, une colonne par écran dans l'ordre physique, en-têtes de position calculés
  (aucun nom d'écran : 2 écrans Left/Right, 3 Left/Center/Right, plus : Center 1…N ; écrans pas en rangée, empilés par
  exemple : pas d'en-têtes). Espaces de chaque écran d'après
  `Outputs.blocks`, vides compris, empilés ; une seule échelle, la plus grande qui fait tout tenir.
- Miniature d'espace (`WorkspaceThumb.qml`) : fond d'écran de son écran (part d'un panorama comprise), pastille du numéro (verte
  pour l'espace affiché sur chaque écran) ; clic sur le vide : l'espace est affiché (`Outputs.focus`). Pendant un glisser-déposer,
  seul l'espace cible survolé porte le cadre vert.
- Fenêtre (`WindowThumb.qml`) à sa géométrie réelle, réduite à son espace ; maximisée ou plein écran parmi des tuiles : à sa
  place de tuile, déduite de ce que les autres ne couvrent pas (aucun des deux compositeurs ne la donne), aperçu à l'échelle
  des autres et coupé à cette place (Sway, espace affiché donc capturé : fenêtre ou conteneur plein écran gardé entier, les autres à sa place, cachées dessous
  comme des onglets) ; onglet ou membre de
  groupe caché sous celui affiché ; icône à cheval sur le bas ; survol ou sélection : cadre vert, grossissement, titre dessous
  (gardé dans la largeur de l'espace). Clic-glisser à la souris (seuil `Qt.styleHints.startDragDistance`) : déplace la fenêtre vers
  un autre espace sans fermer la vue ni changer les espaces affichés (`Windows.moveToWorkspace` ; aperçu flottant en direct sous
  Hyprland, tuile sous Sway ; si l'espace affiché de l'écran de la vue change sous Sway, passage en tuiles au lieu de l'image figée).
  Échap ou relâchement hors d'un espace annule le geste sans fermer la vue. Aperçus : Hyprland, `ScreencopyView` du `Toplevel` (espaces cachés compris), en direct
  pendant l'ouverture seulement ; Sway (Quickshell 0.3.2 ne capture pas une fenêtre, `ext-image-capture-source` non géré) :
  l'espace affiché sur son écran montre la capture de l'écran (figée pour l'écran de la vue, prise juste avant l'affichage),
  fenêtres des espaces cachés en tuiles (icône, titre).
- Clavier : la frappe cherche (titre, nom, app_id ; « -mot » exclut ; fenêtres non trouvées atténuées, sélection sur la première
  trouvée) ; Tab / Maj+Tab ; flèches : la plus proche dans la direction ; Entrée ou clic : focus, espace affiché, pointeur au
  centre (Sway : `seat - cursor set`, `mouse_warping` intact ; Hyprland : `hl.dsp.cursor.move`, `no_warps` gardé). À
  l'ouverture : la fenêtre focalisée sélectionnée.
- `services/Windows.qml` : fenêtres des espaces numérotés (ni scratchpad ni espaces spéciaux ; un espace hors des 9 de
  `Outputs.blocks`, créé à la main, n'a pas de miniature), géométrie relative à l'écran ; nom et icône par
  `DesktopEntries.heuristicLookup(app_id)` (idée du dock d'Omarchy). Sous Sway, arbre relu à l'ouverture et, vue ouverte, sur
  les événements de fenêtres, titres compris (`swaymsg -t get_tree` : `Quickshell.I3` ne suit pas les fenêtres) ; sous
  Hyprland, `Quickshell.Hyprland`, géométrie relue sur les événements de fenêtres même vue fermée (à jour dès l'ouverture).
- `modules/overview/OverviewLayout.js` (`.pragma library`, sur le modèle de `services/CpuUsage.js`) : calculs purs de grille,
  clé de placement et projection des fenêtres (`sortOutputs`, `outputLabels`, `placementKey`, `parsePlacement`, `canonicalGrids`,
  `computeLayout`, `computeScene`), recevant explicitement sorties, répartition des espaces, dimensions et mesures du thème ;
  regroupe les fenêtres par espace en un passage avant le tri, préserve l'ordre de navigation et reste indépendant du texte
  recherché. Clavier, souris, glisser-déposer et rendu restent dans `OverviewWindow.qml`.
- `ScriptModel` (clés : numéro d'espace, id de fenêtre) : miniatures, images et captures gardées quand la disposition est
  recalculée ; fond flouté gardé chargé après la première ouverture. Tests : `scripts/test-overview-layout.py` (unitaire sans
  compositeur) et `scripts/test-overview.py` (Sway et Hyprland).

### 7.4 Menu d'applications (`modules/menus/AppMenu.qml`, bouton Arch)

- Disposition du menu Cinnamon, style de nwg-menu ; code propre, catégories tirées des `.desktop`.
- Colonne de gauche : dossier personnel et dossiers XDG, favoris (clic droit sur une application ; `app-menu.json`), verrouiller,
  se déconnecter, redémarrer, éteindre (sans confirmation). Colonne 270 px au plus.
- Catégories au survol : « All Applications », catégories freedesktop non vides (première déclarée dans l'ordre Administration,
  Preferences, Programming, Games, Graphics, Sound & Video, Internet, Office, Education, Science, Accessories ; sinon « Other »),
  « Recent Files » (`recently-used.xbel`, lu à l'affichage).
- Visée : un pointeur qui file vers la liste ne change pas de catégorie en traversant les autres (30 ms d'arrêt) ; le survol ne vole
  pas la sélection clavier si la souris n'a pas bougé.
- Recherche en bas (même filtre que le lanceur) ; le survol ne l'efface jamais. Clavier : Haut/Bas, Pages, Gauche = catégories,
  Droite / Entrée = retour, Échap. Hauteur bornée à l'écran (chaque colonne défile).
- Fermeture automatique : pointeur dehors 2 s (pas pendant une recherche, ni s'il n'est jamais entré). IPC `menu toggle`.

### 7.5 Panneau de réglages (engrenage, `$mod+Escape`)

- Remplace le power menu. Modèle : réglages rapides de GNOME.
- Ligne du haut : batterie (laptop), capture d'écran, verrouiller / se déconnecter / redémarrer / éteindre (pas de veille, pas de
  confirmation). Curseurs : sortie son (flèche → choix de la sortie), luminosité (laptop). Bouton du sélecteur de fond.
- Bascules : profil d'énergie (trois boutons), ne pas déranger (clic droit : horaire), garder l'écran allumé (`IdleInhibitor`), VRR et
  HDR (écrans compatibles), veilleuse (horaire comme « ne pas déranger » : allumée au début, éteinte à la fin, libre à la main
  entre les deux ; clic droit : heures, interrupteur, curseur de température avec sa valeur en kelvins, appliquée au relâcher ;
  Hyprland : `hyprsunset`, fondu de 500 ms de Hyprland à chaque changement ; Sway : `gammastep`, fondu de ~4 s à l'allumage et à
  l'extinction, saut net au changement de température), mode avion (dès qu'il y a une radio).
- Aperçu au survol de l'engrenage. Réseau, Bluetooth, NordVPN, disques, cloche restent dans le tray (pas de doublon). IPC `settings toggle`.

### 7.6 Réseau (tray)

- Une icône, celle de la **connexion principale** (`Network.primary` : première route par défaut, par métrique, qui passe par le
  Wi-Fi ou un câble connectés ; sous un VPN, la connexion qui le porte) : câble, ou glyphe Wi-Fi ; sans connexion, l'état du
  câble s'il est branché, sinon celui du Wi-Fi. L'accès limité est attribué à cette même connexion. Connexion limitée
  signalée (`Networking.connectivity`).
- **Trafic et routes (`services/NetworkTraffic.qml`)** : composant non-singleton instancié par `Network` (un `FileView` par
  fichier pour `/proc/net/route` et `/proc/net/dev`, aucun processus supplémentaire). Le débit est calculé sur le temps
  réellement écoulé entre deux relevés et repart d'un premier échantillon sans pic après une interruption (veille, pause/reprise,
  saut d'horloge, erreur de lecture), un changement d'interface active ou un rebouclage de compteurs.
- **Visibilité centralisée des panneaux** : `NetworkPanel`, `VpnPanel` et `MonitorPanel` signalent uniquement leur état via
  `Network.setPanelState(kind, panel, state)` (ouvert, épinglé, onglet VPN) et nettoient à la destruction ; `Network`, `Poller`,
  `Vpn` et `OpenConnect` en dérivent leurs minuteries et sondes sans pilotage direct par les vues.
- Panneau réseau (`NetworkPanel.qml`) : Ethernet (une carte par câble dès qu'un port existe, détails `nmcli`), puis Wi-Fi ; graphe
  du trafic sur la carte de la connexion principale seulement. Tailscale et ZeroTier : panneau VPN (§ 7.9).
- Wi-Fi : `Quickshell.Networking` (interrupteur, réseaux, mot de passe, oubli ; recherche des réseaux dès
  l'aperçu au survol : sans elle, seuls les réseaux enregistrés à portée sont listés), réseau courant déplié, niveaux de
  signal GNOME (20 / 40 / 50 / 80 %), glyphe animé dessiné en QML (`WifiIcon.qml`). Les tentatives simples (`connectWifi` et
  `connectWifiWithPsk`) partagent la même préparation interne (`_beginWifiAttempt`) sans jamais recevoir ni stocker de mot de
  passe. Détails absents de l'API (bande, canal, débit,
  IPv4) : `nmcli`, toutes les 5 s panneau ouvert. Portail captif : bouton vers le navigateur par défaut ; sonde native relancée
  toutes les 10 s pendant un accès limité, même panneau fermé. Sonde et navigateur partagent une adresse HTTP ; configuration
  système reproductible et retour arrière : `docs/NETWORK.md`. Sondes désactivées : résultats périmés ignorés.
- Wi-Fi entreprise (WPA / WPA2 802.1X) : formulaire du panneau (PEAP + MSCHAPv2 ou TTLS + PAP, identifiant, mot de passe,
  domaine du serveur : autorités du système + `domain-suffix-match` ; facultatif avec PEAP, exigé avec TTLS dont PAP livrerait le
  mot de passe en clair à un faux point d'accès). WPA3 192 bits, LEAP, WEP : éditeur.
  - Création : Quickshell ne crée que des profils WPA-PSK. Profil créé par `nmcli connection add` (UUID choisi par le service,
    un processus par création), sans secret ni connexion automatique, `802-1x.auth-timeout` à 10 s (25 s par défaut) ; mot de
    passe écrit par `NMSettings.write` dès que le profil apparaît dans `nmSettings` (déjà lu) ; connexion par
    `connectWithSettings` après `settingsChanged`. `802-1x.eap` (liste) n'est pas converti par `write` : méthode fixée à la
    création. Profil existant : identifiant, mot de passe et `password-flags` 0 réécrits (profil « pour cet utilisateur » :
    sans agent, NetworkManager jetterait le mot de passe).
  - Suivi par `Network` jusqu'au bout, panneau ouvert ou non, avec un garde-fou par étape (60 s avant la connexion, le temps
    d'une autorisation polkit ; 90 s pendant). Une autre connexion demandée, « Cancel » de la connexion suivie, « Forget » de
    son réseau (`forgetNetwork`, qui retire aussi son échec en attente) ou le Wi-Fi inutilisable (interrupteur, mode avion,
    `nmcli radio`) l'abandonne ; un clic sur le réseau suivi (`isSigningIn`) est ignoré. Le panneau n'est pas retenu pendant la tentative (il garderait le
    clavier). Réussie : connexion automatique écrite (écriture sans secret : le mot de passe est gardé). Échec ou abandon :
    profil créé pour l'occasion supprimé (aucun mot de passe non vérifié gardé) ; profil existant gardé avec le dernier mot de
    passe tapé (l'ancien est déjà remplacé ; s'il est faux, l'échec de la connexion automatique le signalera).
  - Mauvais identifiant : `NoSecrets` à la fin du délai d'authentification (le serveur refuse aussitôt, mais sans agent
    NetworkManager attend). Hors panneau (connexion automatique, mot de passe renouvelé par l'établissement), le refus du mot
    de passe enregistré est signalé de même : `connectionFailed` des réseaux entreprise, suivis ou non (nm-applet ouvrirait
    une fenêtre de mot de passe ; Quickshell n'a pas d'agent de secrets).
  - Échec (`signInFailure`, texte par `failureText`) : pris par le panneau épinglé (`takeSignInFailure`, pas en aperçu, sans
    autre formulaire ouvert), qui rouvre le formulaire rempli de la saisie ; notification sans panneau épinglé, ou à sa
    fermeture si l'échec attendait derrière un autre formulaire ; oublié, formulaire compris, si le réseau se connecte
    entre-temps. Formulaire d'un réseau qui disparaît : Qt remet `passwordFor` (propriété `var`) à null, le
    formulaire se ferme (une référence d'objet détruit rangée dans un objet JS, elle, reste, propriétés indéfinies).
- Édition complète des connexions : `nm-connection-editor`. Copies : `wl-copy`.

### 7.7 Bluetooth (tray)

- `Quickshell.Bluetooth` pour lister, connecter, oublier. Quickshell n'a **pas d'agent d'appairage** (`org.bluez.Agent1`) : pendant
  un appairage seulement, `bluetoothctl` est lancé comme agent (`agent KeyboardDisplay`, sans `default-agent`) ; ses demandes
  (`[agent] Confirm passkey`, `Enter PIN code`) sont affichées dans le panneau, **jamais acceptées automatiquement**. Seules les lignes
  `[agent] …` et les résultats de `pair` en début de ligne sont lus (un nom d'appareil pourrait imiter une question).
- Lignes : état, type, batterie (glyphe du laptop partagé, horizontal, suivi du pourcentage pour les appareils connectés) ; détails dépliables (adresse copiable, renommage, reconnexion automatique) ; ordre figé panneau ouvert.
- Notifications de connexion / déconnexion (« Connected 80% » quand la batterie arrive) ; batterie faible à 30 % puis 15 %, réarmée
  au-dessus de 40 %.
- Reconnexion automatique des appareils choisis (`bluetooth.json`, état local) : démarrage, allumage, apparition, toutes les 60 s.
- Profil audio d'un casque : `pw-dump` / `wpctl set-profile` (non exposé par Pipewire dans Quickshell).
- Veille suspendue tant qu'une manette est connectée. Icône animée pendant les actions.

### 7.8 Disques amovibles (tray, remplace udiskie)

- État : `busctl --system --json=short call org.freedesktop.UDisks2 … GetManagedObjects` ; branchements : `gdbus monitor --system`
  (sans droits) ; actions : `udisksctl mount | unmount | power-off | unlock` (phrase de passe passée en fichier de clé sur l'entrée
  standard).
- Montage automatique et notifications comme udiskie ; volumes système (`HintSystem`, `HintIgnore`) ignorés.
- Icône visible seulement avec un disque branché ; disque LUKS branché : le panneau s'ouvre avec le champ prêt (pas au démarrage).

### 7.9 VPN (tray) : VPN (OpenConnect, NetworkManager, NordVPN), Tailscale, ZeroTier

- Un bouton (icône NordVPN connecté, en connexion ou en pause ; sinon bouclier `nf-md-shield_lock`, vert de la charte avec un
  tunnel OpenConnect ou NetworkManager, atténué sans, alternant pendant une connexion : Tailscale et ZeroTier, toujours
  allumés, n'y comptent pas ; ta demande du 2026-12-04), un panneau à onglets des services présents ;
  à l'ouverture, l'onglet choisi à la main, sinon le premier VPN actif.
- Tailscale (`status --json`, `debug prefs` ; actions grâce à `--operator=$USER`, à faire à la main) / ZeroTier (`zerotier-cli -j`
  avec le jeton copié dans `~/.zeroTierOneAuthToken` par l'étape ZeroTier d'`install.sh` ; sinon interfaces `zt*` en lecture
  seule) : relus toutes les 5 s onglet affiché, 60 s sinon (onglet choisi à l'ouverture).
- NordVPN : commande `nordvpn` (pas d'API ni de flux d'événements) : `status` (lignes `Clé: valeur`) lu périodiquement et après chaque action ;
  **une seule file** pour toutes les commandes (une lecture suit chaque action et voit son effet).
- Onglet VPN (ta demande du 2026-12-04 : un onglet plus compact que NordVPN et Profiles séparés) : profils OpenConnect, puis VPN
  de NetworkManager, puis NordVPN ; affiché si `openconnect` est installé avec un profil (ou un tunnel monté), si NetworkManager
  a des profils VPN ou si NordVPN est là.
- NordVPN : carte (état, interrupteur qui reconnecte à la dernière entrée, détails, pause), puis Recent (historique local
  `vpn.json`, pays et ville) / All countries, recherche (focus à l'ouverture). IPC `vpn connect [pays]` (vide : dernier pays) /
  `vpn disconnect` (`$mod+u` / `$mod+i`).
- NordVPN masqué si `nordvpn` est absent ou le compte non connecté (bouton VPN masqué sans aucun service VPN). **Jamais d'action réelle en test** (`docs/DEVELOPMENT.md`).
- OpenConnect (`services/OpenConnect.qml`), **indépendant de NetworkManager** (ni `networkmanager-openconnect`, ni profil NM) :
  - Profils privés : `~/.config/qs-desktop.local/openconnect.json` (liste ; `name`, `server`, `protocol`, `user`, `group`,
    `formEntries` au format de `--form-entry`, `gateways` : passerelles où le portail renvoie ; README.md), relus à chaud,
    entrées invalides ignorées avec un avertissement.
  - Mot de passe (ta demande du 2026-12-03) : demandé une fois dans la carte du profil, enregistré dans le trousseau (Secret
    Service par `secret-tool` : gnome-keyring, déverrouillé à la connexion par PAM ; entrée par serveur et utilisateur) dès
    que le serveur l'accepte, relu aux connexions suivantes. Refusé (« Login failed » ou autre message de mot de passe) : la
    carte le redemande, « mot de passe enregistré refusé : peut-être changé » ou « mauvais mot de passe » (notification
    panneau fermé) ; le trousseau garde l'ancien jusqu'à ce qu'un nouveau soit accepté. Sans `secret-tool` : demandé à chaque
    connexion. Jamais dans un fichier en clair ni en argument (`secret-tool store` le lit sur l'entrée standard ; `lookup` lu
    par `SplitParser` sans séparateur, rien de retenu). Refusé une fois : plus relu du trousseau pour cette entrée (serveur et
    utilisateur, donc aussi pour un autre profil du même compte) avant qu'un nouveau soit accepté **et enregistré**
    (`secret-tool store` réussi ; trousseau verrouillé : l'ancien y reste), même après un rechargement (état local) : un
    ancien mot de passe renvoyé à chaque essai peut verrouiller le compte.
  - Authentification **sans droits** : `openconnect --authenticate --non-inter --passwd-on-stdin` ; mot de passe par l'entrée
    standard ; autres champs (groupe, Duo `push`…) par le profil. Sortie
    (cookie, adresse, résolution) lue ligne à ligne (`SplitParser`, rien de retenu), en mémoire jusqu'au tunnel.
    Bornée à 180 s (attente de la validation MFA), annulable (lecture du trousseau aussi) : l'étape reste en cours jusqu'à la fin
    du processus (`running` reste vrai jusque-là, mesuré sur 0.3.2), aucune connexion ne part avant et sa réponse n'est
    jamais reprise par un autre profil. Commande qui ne démarre pas (`secret-tool`, `openconnect`, `pkexec` retirés) :
    Quickshell n'émet que `running` faux, sans `exited` ; échec affiché (comme `services/CliRunner.qml`).
  - Tunnel : `pkexec /usr/local/lib/qs-desktop/openconnect-tunnel connect <protocole> <adresse> [hôte:IP]`, cookie sur
    l'entrée standard. Outil root copié par `scripts/openconnect-setup.sh` (étape système d'`install.sh`) : un fichier modifiable
    par ton compte ne doit jamais être lancé en root. Il vérifie chaque argument puis lance `openconnect --cookie-on-stdin
    --interface=openconnect0 --background --syslog --pid-file=/run/qs-openconnect/pid` ; ses messages jusqu'au
    tunnel monté (fichier effacé à la sortie de l'outil, même interrompue, renvoyés à Quickshell), le journal ensuite (`journalctl -t openconnect`). En
    arrière-plan, le tunnel ne dépend plus de Quickshell : un rechargement du bureau ne le coupe pas (un tube fermé le
    tuerait sans remettre routes et DNS). Routes et DNS : `vpnc-script` (paquet `vpnc`).
    Tunnel monté : `systemctl --no-block try-restart zerotier-one.service` (ZeroTier relancé seulement s'il tourne) ; seul,
    ZeroTier ne retente pas de liaison directe par le VPN et reste sur un relais lointain (2026-12-04 : 177 ms au lieu de 2 ms,
    le réseau du campus filtrant le trafic entre machines).
  - Polkit (`dotfiles/polkit/org.qs-desktop.openconnect.policy`, `exec.argv1`) : connexion et déconnexion autorisées à la
    session locale active, sans mot de passe (ta demande du 2026-12-03 ; comme NetworkManager pour ses VPN) ; session inactive
    ou distante : refusé. pkexec ne vérifie pas les arguments, et l'action vaut pour tout programme de la session : l'outil
    vérifie chaque argument, n'accepte que les serveurs de la liste root `/etc/qs-desktop/openconnect-servers` (hôtes et
    passerelles des profils que le panneau accepte, ceux de ton compte même par sudo ou pkexec ; écrite par
    `openconnect-setup.sh`, relancé après l'ajout d'un profil, mot de passe administrateur ; relue à l'ouverture du panneau ;
    le panneau refuse un serveur ou une passerelle du profil absents avant le mot de passe, une passerelle inattendue
    avant pkexec) et laisse OpenConnect vérifier le certificat par les autorités
    du système : pas d'empreinte venue de l'appelant (`--servercert` désactive cette vérification : un faux serveur
    derrière `hôte:IP`, avec son empreinte, serait accepté ; ta décision du 2026-12-03). Reste possible pour un programme de
    la session : te connecter à ton propre VPN (cookie valide : ton mot de passe et ta validation MFA) ou te déconnecter.
    Serveur à certificat auto-signé : non pris en charge (`BACKLOG.md`). Déconnexion : SIGINT au seul tunnel lancé par l'outil (PID vérifié par sa ligne de commande et
    son exécutable, même remplacé par une mise à jour ; fin de session, `vpnc-script` remet routes et DNS) ; interface
    présente sans tunnel reconnu (lancé ailleurs) : échec affiché, rien supprimé.
  - État : présence de l'interface `openconnect0` (`Network.interfaceNames`, relue toutes les 2,5 s) ; serveur (ligne de
    commande d'OpenConnect), adresse (`ip`) et début (fichier PID) lus à son apparition et à l'ouverture du panneau ; un seul
    tunnel à la fois. Profil du tunnel : celui qui l'a lancé d'ici, avec son adresse (état local de Quickshell,
    `openconnect.json` : retrouvé au rechargement ; deux profils sur un même hôte, passerelle qui redirige), sinon par l'hôte. Échec panneau fermé (validation attendue sur le téléphone) : notification.
- VPN de NetworkManager (`services/NmVpn.qml`) : profils `vpn` et `wireguard` de `nmcli -t … connection show` (Quickshell.Networking
  0.3.2 n'expose pas les VPN), relus toutes les 5 s onglet affiché, 60 s sinon et à chaque changement d'interfaces ;
  `nmcli --wait 60 connection up|down`. Sans agent de secrets dans Quickshell, un profil dont le secret n'est pas enregistré
  échoue avec le message de `nmcli`. Création et réglages : éditeur de connexions.

### 7.10 Web apps

- WhatsApp, Discord, Word, Excel, PowerPoint, Notion, Copilot, Outlook : `chromium --app … --user-data-dir=<profil isolé> --load-extension=…/open-links`.
- Un lien ouvert dans un nouvel onglet ou une nouvelle fenêtre part dans le profil Chromium principal (onglet ajouté, navigateur
  démarré s'il ne tourne pas), sauf s'il reste dans les domaines de l'app (liste `SITES` de l'extension : Microsoft 365, Notion) ; les
  popups (OAuth) restent dans la web app. L'hôte `open-link` appelle `qs ipc call compositor focusNextWindowOf chromium` avant Chromium, après nettoyage de l'environnement :
  la fenêtre qui reçoit le lien et son espace sont affichés.
- Règles d'espace : Discord (deux `app_id` : `…@me-Default` et `…@me_<salon>-Default`) et WhatsApp sur l'espace 5.
- Word, Excel, PowerPoint dans « Ouvrir avec » (`MimeType` des lanceurs, LibreOffice gardé par défaut dans `dotfiles/mime/defaults.list`) :
  le lanceur passe par `open-file %f -- chromium …`, qui met le fichier en file privée par profil (`$XDG_RUNTIME_DIR/qs-desktop/office-upload/`,
  `0700`/`0600`, TTL `120 s`, plafond `250 Mio`, module `office_queue.py`) et lance la web app sans le fichier (le moniteur saute ce relais
  comme `env`). L'extension `open-links` (`upload.js`, limitée aux origines `{powerpoint,word,excel}.cloud.microsoft`) interroge `open-link`
  (qui identifie le `--user-data-dir` appelant via `/proc` sans jamais accepter de chemin depuis JS), récupère les octets par blocs de 512 Kio,
  déclenche le bouton d'import natif (`button[data-testid="0301"]` ou repli libellé), intercepte l'ouverture du sélecteur GTK dans `world: "MAIN"`
  puis injecte le `File` via `DataTransfer` + `change` sans toucher au presse-papiers. En cas d'échec ou de fichier > 250 Mio : repli 1 clic
  (interception armée 2 min) + copie du chemin (`wl-copy`) et notification (`notify-send`).

### 7.11 Fond d'écran (`modules/wallpaper/`, `services/Wallpapers.qml`)

- Une surface par écran sur la couche Background, sans zone d'entrée (un clic va au compositeur, comme `swaybg`). Image simple :
  couvre l'écran, décodée à sa taille. Panorama : rectangle englobant tous les écrans, chaque écran en montre sa part. Triptyque :
  gauche / centre / droite à 3 écrans, sinon le centre partout. Panorama sur un seul écran : image simple. L'ancien fond reste
  affiché pendant le décodage du nouveau.
- Choix : état local `wallpaper.json` (un fond pour tous, ou une image par écran, clé = description). Rien de choisi : `wallpaper` de
  la config machine, sinon aucune image. Dossier : `wallpapersDir`, sinon « Wallpapers » dans le dossier Images XDG.
- Profil travail : `corelab/<design>/<design>_<L>x<H>.png`, regroupés en designs dans l'onglet **Core Lab**. Choix global
  `{ kind: "corelab", path: "corelab/<design>" }` ; choix par écran : même chemin de design dans `overrides`. Résolution physique
  exacte (échelle comprise), sinon rapport le plus proche puis plus petite taille suffisante, ou plus grande disponible.
  Le même design s'adapte à chaque écran et aux changements de mode. Images / Panoramas / Triptychs restent disponibles.
  Profil jeux : Core Lab masqué, choix mémorisé conservé mais remplacé à l'affichage par le repli habituel.
- Sélecteur (`PickerWindow.qml`, `qs ipc call wallpaper-picker toggle`) : panneau à droite, hauteur utile sous la barre moins les
  marges du thème ; commandes fixes puis grille défilante. Images / Core Lab : une colonne, trois dès 2560 px logiques. Panoramas / Triptychs : un aperçu par rangée sur toute la largeur. Groupes de boutons
  séparés, avec retour à la ligne. Onglets Images / Panoramas / Triptychs, vignettes en cache
  (`wallpaper-thumbs/`), appliqué au clic, rangée « All screens » / un écran. Empreintes mémorisées par version de fichier ;
  un scan identique conserve les objets du modèle et les images décodées. Les écritures pendant un scan sont fusionnées
  avec son résultat. Les réservations de capture sont annulables et les callbacks obsolètes ignorés.
  Une grille est chargée à la première visite de chaque onglet puis conservée ; sa position clavier et son défilement restent d'un
  onglet à l'autre, et reviennent au fond actuel à l'ouverture et au « Reset » (onglet affiché), quand son modèle est remplacé
  (dossier relu, onglets cachés compris) et quand la hauteur de l'écran change ; une autre largeur (nombre de colonnes) garde
  la vignette du clavier en vue. Tab passe des boutons aux vignettes et inversement ;
  un clic sur une vignette leur rend aussi les flèches.
  Ouverture : rangée remise sur « All screens » (les flèches appliquent tout de suite).
  Ouverture et « Reset » : onglet et vignette du fond actuel (choisie au clavier, centrée). Flèches : restent sur les vignettes ;
  la voisine du fond actuel est appliquée tout de suite, la première sur un onglet sans fond actuel. Molette : une rangée par cran
  (`MouseArea` sur la grille, d'après `angleDelta` ; le défilement de Flickable s'arrêtait à une demi-rangée quelle que soit la
  vitesse). Sous Wayland, la molette arrive aussi avec `pixelDelta` (15 px par cran) et un périphérique « touchpad » : seule la
  phase distingue le pavé tactile, laissé au défilement natif. « Reset » (actif après un changement) revient aux choix de
  l'ouverture (`Wallpapers.snapshot` / `restore`).
  `Thumbnail.qml` attend une taille physique valide, capture à la taille logique et régénère un cache illisible depuis
  l’original. Seules les cellules virtualisées des onglets visités sont retenues ; aucun préchargement des 252 variantes. Les noms des caches disque sont inchangés.
- **Copie à la taille de l'écran** (démarrage plus rapide) : chaque fond simple affiché est enregistré en BMP tel qu'affiché dans
  `~/.cache/quickshell/by-shell/desktop/wallpaper-screens/` (3 s après l'affichage ; 28 ms au lieu de 125–165 ms ; sans perte). Seules
  restent les copies des fonds choisis ou affichés ; une copie sans entrée n'est effacée qu'après un jour (une autre instance peut
  partager le cache) ; original modifié : copie refaite ; copie absente : original relu. Panorama sur plusieurs écrans : pas de copie.
  Les deux dossiers de cache peuvent être supprimés sans risque.
- **Copie pour l'écran de connexion** : 3 s après l'affichage, le rendu de chaque écran (image, panorama, triptyque) est enregistré en
  JPEG dans `/var/lib/qs-desktop/<utilisateur>/<md5(description)>.jpg`, lisible par l'utilisateur `greeter` (§ 9). Dossier créé par
  `scripts/greeter-setup.sh`, vérifié au démarrage de Quickshell (absent : aucun rendu). Écriture ratée : retentée au fond affiché
  suivant. Banc : seulement sous `QS_GREETER_DIR`. Aucun fond exporté pour cet écran (aucune session ouverte
  encore, écran inconnu du bureau) : `default.png|jpg`, fond de la config machine copié par `install.sh` (étape système).
- IPC de test : `wallpaper state`, `wallpaper set <kind> <chemin>` (dont `corelab corelab/<design>`). `state` inclut les noms de designs `corelab`.

### 7.12 Verrouillage (`modules/lock/`)

- `WlSessionLock` (ext-session-lock) + `PamContext` (config `login`). Fond de chaque écran flouté et assombri, horloge, date ;
  avatar, nom et champ sur l'écran principal ; saisie prise quel que soit l'écran qui a le clavier ; majuscules verrouillées
  déduites des lettres tapées ; Entrée valide, Échap efface, Ctrl+Retour arrière efface tout (`PasswordEntry.qml`, commun avec
  l'écran de connexion) ; messages de PAM (faillock). Sous le champ : éteindre, redémarrer, veille (`PowerRow.qml`, sans confirmation).
- Vue (`LockContent.qml`) partagée avec l'écran de connexion (§ 9), qui y ajoute la pastille de session et son propre fond.
- Verrouiller : panneau de réglages, menu d'applications, `qs ipc call lock lock`, veille. **Aucun déverrouillage par IPC.**
- Verrou refusé ou perdu (autre client ext-session-lock) : `locked` repasse à faux. Un « 1 » resté dans l'état n'est lu qu'une fois
  par processus.
- **Sûreté** : si Quickshell s'arrête verrouillé, le compositeur garde la session verrouillée. Reprise depuis un autre TTY :
  `WAYLAND_DISPLAY=wayland-1 qs -c desktop &` puis `qs ipc call lock lock` ; la nouvelle instance reprend le verrou.

### 7.13 Veille des écrans (`services/Idle.qml`)

- `IdleMonitor` (inhibitions du compositeur, « Keep Screen On », vidéos Wayland respectées) : après `idle.timeout`, écrans éteints
  (`Compositor.setPower` : Sway `output * power off` ; Hyprland `hl.dsp.dpms({ action = … })`), tous rallumés d'un coup à la reprise
  (un rallumage par écran refait un modeset sous Sway). Quickshell relancé écrans éteints : rallumés 2 s après le démarrage.
- Laptop : rétroéclairage du clavier éteint dès la veille, même sur secteur, et remis à son niveau à la reprise
  (`brightnessctl -s` / `-r` sur `*::kbd_backlight`, écriture par logind ; une seule sauvegarde par veille). Les délais du BIOS
  restent en place hors veille (`hosts/laptop-bios.md`).
- Sur laptop, `idle.lockOnIdle` demande le verrouillage et attend la confirmation du compositeur avant extinction.
  Une reprise d’activité annule l’extinction différée, sans annuler le verrouillage ; un verrou refusé laisse les écrans allumés.
  Le délai reste de 300 s, sur secteur comme sur batterie ; les inhibitions ci-dessous restent respectées.
- Inhibitions D-Bus : `scripts/idle-inhibit.py` (Python/Gio) publie `org.freedesktop.ScreenSaver`, objets
  `/org/freedesktop/ScreenSaver` et `/ScreenSaver`, méthodes `Inhibit(ss) → u`, `UnInhibit(u)`. Cookies propres à leur appelant,
  libérés à sa déconnexion ; identifiants uint32 non nuls tirés au hasard, sans collision parmi les demandes actives,
  pour éviter la réutilisation déterministe des cookies retenus après un plantage. Méthodes enregistrées avant la publication du nom, aucun nom existant remplacé. Chromium demande cette inhibition pendant la lecture vidéo,
  y compris sans focus ; plein écran et Picture-in-Picture ne bloquent plus à eux seuls la veille sous Sway.
- `desktop.sh` garde ce service en dehors du moteur QML : cookies conservés au rechargement et à la relance automatique du shell,
  arrêt avec la surveillance (TERM, puis KILL après 1 s au plus si bloqué), cinq tentatives au plus. Socket privé `QS_IDLE_SOCKET` dans le runtime de la session,
  état JSON par ligne `{ready:true,count:N}` à la connexion puis aux changements. `Idle` désactive son suivi tant que N > 0,
  puis redémarre le délai ; déconnexion du socket → compteur nul et reconnexion chaque seconde. `idle state` expose
  `dbusReady` et `dbusInhibitors`. Journal séparé `qs-idle.<session>.log`. Après une relance **manuelle** complète du bureau,
  ou un plantage du service lui-même, les cookies D-Bus sont perdus : pause/reprise pour renouveler une lecture déjà en cours.
- Test du contrat sans compositeur : `python scripts/test-idle-inhibit.py` (bus privé). Les demandes de suspension manuelle
  et les inhibiteurs Wayland restent indépendants ; aucune déduction depuis MPRIS, aucune inhibition audio ajoutée.
- Verrouillage avant la veille du système (`idle.lockBeforeSleep`) : verrou « delay » de logind (`systemd-inhibit` sous
  `setpriv --pdeathsig`), `PrepareForSleep` suivi par `gdbus monitor`. Libération après confirmation du verrouillage par le compositeur,
  sans échéance QML de 2 s : logind plafonne déjà l’attente (`InhibitDelayMaxSec`). Au réveil, inhibition réarmée. Les deux processus
  sont relancés après 5 s s’ils s’arrêtent alors qu’ils sont attendus, jamais après une libération volontaire. Hyprland :
  `PrepareForSleep` suivi aussi pour le `reload` du réveil. Cette attente ne garantit pas le verrouillage si le shell est figé ou si le verrou est refusé.
- Animation `fadeDpms` coupée dans la config Hyprland (rallumage lent sinon). IPC de test : `idle state`.

### 7.13.1 Capot du laptop

- Veille : **logind** (capot fermé → veille sur batterie ; ignoré sur secteur, chargeur ou dock USB-C, par
  `HandleLidSwitchExternalPower=ignore`, `dotfiles/logind/`, étape système d'`install.sh` ; ignoré avec un écran externe ;
  30 s de répit après un réveil ; veille aussi au retrait du dernier externe capot fermé sur batterie, ou du secteur capot
  fermé). Comme `logind` ne surveille pas le sous-système `power_supply`, la règle udev `dotfiles/udev/60-qs-desktop-lid-ac.rules`
  réveille sa boucle par une lecture D-Bus dès que le secteur/USB-C passe à `online=0` (débranchement du dock ou chargeur capot
  déjà fermé) afin de déclencher sa revérification native du capot (`button_recheck`). Verrouillage avant veille : § 7.13.
- Veille puis hibernation (`services/SleepMode.qml`, section *Sleep & hibernation* de `modules/bar/BatteryPanel.qml`) :
  préparée sur laptop ext4 + UKI par `scripts/hibernate-setup.sh install` (swapfile chiffré sur `/`, priorité 10 sous `zram0`,
  hook `resume` dans `/etc/mkinitcpio.conf`, drop-in `/etc/cmdline.d/60-qs-desktop-resume.conf`, reconstruction UKI, helper root
  `/usr/local/lib/qs-desktop/sleep-mode` et policy polkit `dotfiles/polkit/org.qs-desktop.sleep-mode.policy` en `allow_active=yes`).
  L'interrupteur et les 5 paliers (`30 min`, `1 h`, `2 h`, `4 h`, `8 h`) pilotent nativement `HandleLidSwitch` dans
  `/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf` (relu par `SIGHUP`) et `HibernateDelaySec` + `HibernateOnACPower=no`
  dans `/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf`, sans mot de passe au clic. `Session.suspend()` utilise aussi
  `systemctl suspend-then-hibernate` quand l'option est active.
- Batterie critique : `dotfiles/upower/60-qs-desktop-critical.conf` (étape système d'`install.sh`) fixe `CriticalPowerAction=PowerOff`
  à 5 % (`PercentageCritical=10.0`, `PercentageAction=5.0`) : sans hibernation configurée, la valeur `Auto` d'UPower 1.91+ choisissait
  `Sleep` (`s2idle` via `logind.CanSleep()`), entraînant une coupure brutale à 2 %.
- Un écran éteint par la veille a son connecteur détaché (sysfs `enabled`, vérifié sous Hyprland) : logind ne voit plus
  l'externe et mettrait en veille un laptop branché capot fermé. `Idle.qml` bloque donc `handle-lid-switch` tant qu'un écran
  externe est **actif** dans `Compositor.outputs` (veille des écrans comprise ; connecteurs `DP`/`HDMI`/`DVI`/`VGA`, ceux que
  compte logind ; laptop seulement, `Battery.available` comme `lockBeforeSleep` ; pas sous `QS_TEST`).
- Dalle : éteinte capot fermé, rallumée à l'ouverture par le compositeur (§ 3.1, `dotfiles/*/hosts/<laptop>`) ; état initial
  du capot donné par libinput (capot réputé fiable par défaut depuis libinput 1.21 : pas de quirk). Hyprland relit en plus
  l'état au chargement (`/proc/acpi/button/lid/LID0/state` dans son fichier machine) : le `hyprctl reload` du réveil
  rallumerait la dalle. Espaces repris par `Outputs.qml`.

### 7.14 Agent polkit (`services/Polkit.qml`, `modules/polkit/`)

- `PolkitAgent` ; fenêtre `OverlayPopup` centrée sur l'écran focalisé : icône, message (texte brut), champ, erreur, Cancel /
  Authenticate. Échap, clic à côté ou sur une barre : annulent (pas un clic sur un autre écran).
- Identité affichée seulement si ce n'est pas l'utilisateur ; pas de choix d'identité (relancer la session PAM est risqué en 0.3.2).
- Fermée sans l'utilisateur (écran retiré, verrouillage) : demande gardée, rouverte. Jamais affichée pendant le verrouillage.
- Enregistrement raté : agent recréé (5 s, puis de plus en plus rarement, 5 min au plus).
- Limite de Quickshell 0.3.2 : une demande arrivée pendant une autre la remplace ; la première est annulée une fois l'agent libre.
  Chaque annulation compte comme un échec pour faillock.

### 7.15 Outil de capture (`modules/screenshot/`, `Print`)

- Modèle de l'outil de GNOME : image figée de chaque écran (`ScreencopyView` jusqu'à la première image), voile et cadre ; capture dès
  le choix fait — zone tracée, écran cliqué, fenêtre cliquée (rectangles donnés par le compositeur, empilement réel, espace spécial
  d'Hyprland compris). Entrée / Espace : écran présélectionné ; Échap ferme.
- Zone sur plusieurs écrans : le bouton tenu, le pointeur reste à la surface de départ (prise implicite de Wayland), qui suit le tracé
  au-dessus des autres écrans ; borne : rectangle englobant les écrans.
- Découpe à la résolution réelle (`grabToImage` corrigé de l'échelle) par chaque écran touché ; plusieurs parts : assemblées par
  l'écran de départ à l'échelle la plus haute (comme grim ; trou entre écrans noir). Écrite brute (BMP dans
  `XDG_RUNTIME_DIR`, ~10 ms), encodée en PNG hors de Quickshell (`magick`, compression 3 ; l'encodeur de Qt bloquait le shell
  1,5 s par écran entier) dans `Images/screenshot/AAAA-MM-JJ-HHMMSS.png`, copiée (`wl-copy`), annoncée par `notify-send` (aperçu en `image-path`, icône
  `accessories-screenshot` en repli) ; clic (action `default`) : `org.freedesktop.FileManager1.ShowItems` (Nemo : dossier ouvert,
  fichier sélectionné). Fermé au verrouillage. IPC `screenshot area|screen|window` ; test : `select x y w h`, `capture`, `isActive`.
- Robustesse d'ouverture (saturation VRAM / échec EGL) : `ScreenshotTool` surveille la `QQuickWindow` réelle (`sceneGraphError`
  et `Window.active`, c'est-à-dire `wl_keyboard.enter` que Wayland n'envoie qu'après mappage d'un buffer valide) ; l'écran de départ
  n'est prêt qu'une fois l'image figée reçue **et** la couche activée. Un échec `sceneGraphError` ou l'absence d'activation
  (800 ms après réception de l'image, ou 3 s + marge curseur côté service) sur l'écran de départ ferme proprement l'outil
  (`active = false`, `Screenshot.failOpen`) et envoie une notification « Screenshot unavailable » afin de ne jamais bloquer `Print` ;
  sur un écran secondaire, seul cet écran passe en `stalled`. `ShaderEffectSource` (`crop`) n'attache `view` que le temps de
  `grabToImage`.
- `ScreencopyView` ne reçoit aucune image en rendu logiciel : l'outil se teste sur de vrais écrans ou sur le banc Hyprland imbriqué
  (rendu GPU, écrans virtuels).

### 7.16 GPU et statistiques système

- Module GPU : cartes `/sys/class/drm/card*/device/vendor` (`0x10de` NVIDIA, `0x1002` AMD, `0x8086` Intel ; plusieurs : `boot_vga=1`).
  Affiche l'**utilisation** : `nvidia-smi --query-gpu=utilization.gpu` (NVIDIA, aucun capteur hwmon), `device/gpu_busy_percent` (AMD) ;
  Intel : compteur matériel Render/3D via `intel_gpu_top` (module masqué si outil/droits absents). Aucune somme des moteurs ni estimation. Un échec de `nvidia-smi` ne masque pas le module définitivement.
- Moniteur de statistiques (`modules/monitor/`, ouvert par CPU, mémoire, GPU, `qs ipc call monitor toggle`) : fenêtre native
  `FloatingWindow`, fermable par Super+Q et Échap, clic extérieur sans fermeture. Le compositeur gère bordures et coins
  (pas d’arrondis QML sur le cadre). Taille du contenu bornée par l’écran ; même écran d’ouverture et centrage dans la zone utile.
  `Compositor` vise seulement le PID Quickshell courant + titre `System Monitor — Quickshell`, puis l’identifiant natif exact :
  Sway via événement de fenêtre, Hyprland via attente bornée de la liste native. Recentrage après changement de dimensions,
  sans reprendre le focus ; aucun changement de raccourci ni règle globale de fenêtres. Fermeture au verrouillage.
  Calcul CPU commun à la barre et au moniteur (`services/CpuUsage.js`) : deltas des huit premiers compteurs
  `/proc/stat`, `idle + iowait` exclus de la charge ; `guest` et `guest_nice` déjà inclus dans user/nice.
  Total sur 0–100 % pour tous les processeurs logiques, jauges individuelles par processeur logique (pas par cœur physique).
  Barre à 5 s, moniteur à 1 s : leurs moyennes ne couvrent pas nécessairement le même intervalle.
  Relevés chaque seconde panneau ouvert ; CPU (total, température coretemp / k10temp / zenpower, cœurs), mémoire et swap, réseau, GPU (NVIDIA : charge, VRAM,
  température, consommation, ventilateur, fréquence, VRAM par processus via `nvidia-smi pmon` ; AMD : sysfs ; Intel :
  compteurs PMU ci-dessous ou sysfs en repli). `Gpu.cardPath` identifie la carte indépendamment d'un capteur de température.
  Intel avec droits : un seul `intel_gpu_top -J -s 5000` persistant, partagé entre barre et moniteur via `Gpu.intelStats`.
  `services/IntelGpu.js` extrait les objets du flux JSON ; première mesure de démarrage ignorée. Barre : Render/3D ; moniteur :
  3D, Copy, Video, Video+, Compute selon disponibilité, fréquence réelle moyenne sur l'intervalle (libellé `avg`), consommation
  GPU (pas celle du CPU), mémoire résidente par processus/application. Aucun total physique déduit de la mémoire partagée.
  Le moniteur réutilise le flux natif sans deuxième collecte Python Intel. Échec ou flux figé : anciennes mesures effacées,
  nouvelle tentative ; droits restaurés après mise à jour par le hook pacman (`scripts/intel-gpu-setup.sh`).
  Sans PMU et pour AMD : `scripts/gpu-stats.py` lit sysfs et les fdinfo des processus lisibles, panneau ouvert ; mémoire Intel
  de repli ~10 s, fréquence native de repli à 1 s. Identité PID + démarrage, filtre PCI et déduplication par client DRM.
  Mémoire Intel partagée signalée, aucune charge estimée ni température CPU présentée comme GPU.
  Disques (`df`),
  processus (charge comme top, tri, recherche), arrêt de ses propres processus avec confirmation (SIGTERM / SIGKILL).
- Vue par défaut à chaque ouverture : Applications, y compris les applications identifiables en arrière-plan ; bascule compacte
  à gauche de la recherche vers Processes (clic sur toute la pilule : inversion, pastille animée sur 250 ms). CPU/RSS/VRAM additionnés par application et nombre de processus à la place du PID.
  `Monitor.applications`, `stopApplication(id, force, confirmation)` ; `stopProcess(key, force)` garde l’identité choisie,
  `stop(pid, force)` conservé pour les appelants existants.
- `scripts/monitor-processes.py` : catalogue natif DesktopEntries transmis sur stdin JSON et indexé par exécutable et nom de processus (et par `appId`/`startupClass` pour les fenêtres), relevé `/proc` (PID + starttime),
  fenêtres Hyprland natives / arbre IPC Sway pour les lanceurs indirects. Les applications reconnues forment des frontières dans
  l’arbre ; appartenance des orphelins conservée. Chromium : profils des lanceurs avant le nom d’exécutable, rapports de plantage
  rattachés par profil ; une webapp inconnue reste séparée par profil. Une liste de fenêtres vide (`[]`) est distinguée d’une lecture
  compositeur échouée (`None` sous Sway ou métadonnées incomplètes sous Hyprland) : plusieurs `app_id` sur un même hôte ou un
  partage invérifiable (`sharingUnverified`) désactivent et refusent l’arrêt groupé avec une erreur explicite (`Monitor.stopError`),
  tout en conservant les contrôles d’identité UID + `PID:starttime` via `pidfd` avant tout signal. Côté QML (`services/Monitor.qml`),
  les processus sont indexés par clé `PID:démarrage` (`processByKey`) à chaque relevé avec déduplication mémoire GPU par client DRM,
  et les commandes ponctuelles (`CliRunner`) sont annulées dès la fermeture du panneau.
- Confirmation : instances figées, descendants actuels de ces instances inclus ; nouvelles instances indépendantes exclues.
  UID et starttime revérifiés, signaux par pidfd, erreurs affichées ; aucun droit supplémentaire. Mémoire = somme des RSS,
  donc les pages partagées peuvent être comptées plusieurs fois. Processus non attribuables : vue Processes.
- Tests : `python scripts/test-monitor.py` ; ajouter `--chromium` pour trois profils headless jetables et les vrais signaux.
  Fixture QML `scripts/tests/monitor/shell.qml` à copier à la racine de la copie de test, puis lancer sur banc isolé :
  `MONITOR_TEST_PASS` vérifie sommes, tris, sélection, transitions, retour par défaut à Applications et compteur de visibilité.
  Pour le test natif, copier `scripts/tests/monitor/window-shell.qml` à la racine de la copie et le lancer sur banc QS_TEST=1,
  puis `python scripts/tests/monitor/window-check.py <PID_QS> sway|hyprland` avec le même environnement. Sway : démarrer avec
  un écran HEADLESS-1 de 1600x1200, le test ajoute HEADLESS-2. Vérifie flottement, focus, fermeture native sans cible (action
  de Super+Q), fenêtre jetable derrière conservée, réouverture et relevés arrêtés. Le script refuse une instance hors QS_TEST.

### 7.17 Calendrier (horloge)

Carte comme les autres (`CalendarPanel.qml` sur `Panel.qml`) : aperçu du mois au survol de l'horloge ; un clic l'épingle (flèches,
molette, ←/→ ; clic sur le titre : mois en cours) ; fermeture : Échap, clic sur l'horloge ou à côté, pointeur dehors 2 s ; 10 px de
marge au bord de l'écran. Limite : après un clic dans le calendrier, Échap et ←/→ ne répondent plus (pas d'API pour rendre le clavier
à la barre).

Rendez-vous de Thunderbird (`CalendarEventRow.qml`, `services/Agenda.qml`) : `Settings.agendaCommand` est lancée à chaque ouverture de la carte (aucun processus permanent) et son JSON lu. La commande vient du projet
`mcp-thunderbird` (`python3 -m mcp_thunderbird.agenda`), qui lit déjà le cache du calendrier de Thunderbird (copie privée, récurrences,
fuseaux) : rien n'est réécrit ici. Tous les calendriers activés, 30 jours avant et après ; annulés et refusés écartés. Chaque
calendrier a sa couleur de la palette, par son rang dans l'agenda. Au-dessus du mois (ta demande du 2026-12-15), la section `Today` affiche les rendez-vous en cours et à venir d'aujourd'hui (`Agenda.end(e) > minutes.date`, relus chaque minute ; heure seule, `All day` ou `Until HH:mm` ; `Nothing planned` s'il n'y en a aucun), séparée du mois par un filet fin `Theme.panel.border` en `Theme.panel.borderColor` et masquée tant qu'aucun agenda chargé ne couvre aujourd'hui. Sous chaque jour occupé, un point par calendrier (`Agenda.days` : du jour de début à celui de fin, fin à minuit exclue). Sous le mois (séparés par le même filet, masqué s'il n'y a rien à afficher), les trois prochains rendez-vous commençant à partir de demain (`Agenda.start(e) >= tomorrowStart`, sans doublonner un événement multi-jours déjà affiché dans `Today`), au format jour abrégé `ddd d` (sans `Tomorrow`) et heure (ou jour seul pour une journée entière). Clic sur un jour : ses rendez-vous complets (y compris déjà terminés si l'on clique aujourd'hui) remplacent la liste du bas sans déplacer la grille (« Nothing planned » s'il n'y en a pas) ; nouveau clic, changement de mois, clic sur le titre ou fermeture : retour aux prochains. Rendez-vous commencé avant le jour affiché : « Until HH:mm » s'il y finit, sinon « All day ». Lecture une fois par minute au plus (survols répétés, réussie ou non), arrêtée
au bout de 30 s ; exécutée via `CliRunner`, une lecture ne remplace les rendez-vous existants qu’après sortie normale 0, réception complète des données et validation du jeton de demande courante (une sortie non nulle imprimant `events: []` conserve les rendez-vous précédents ; un changement ou retrait de commande annule toute lecture en vol). La commande donne aussi les jours lus : hors d'eux, un jour n'est pas cliquable (la carte n'en sait rien). Un calendrier CalDAV n'est en cache qu'avec « Support
hors ligne » coché dans Thunderbird. Titre en `Text.PlainText` (donnée d'une invitation). Sans commande, ou si elle échoue : rien.

## 8. Choix structurants

### 8.1 Quickshell hérite de qt6ct

`QT_QPA_PLATFORMTHEME=qt6ct` (`/etc/environment`) s'applique à Quickshell : style, police par défaut, thème d'icônes `breeze` (non
installé). Parades : `Theme.qml` nomme toujours famille **et** taille ; `//@ pragma IconTheme Papirus-Dark` (indispensable : sans lui,
seules les icônes de `hicolor` s'affichent) ; aucun contrôle Qt Quick Controls stylé par la plateforme.

### 8.2 Un seul processus pour tout le bureau

Barre, notifications, verrouillage, polkit, agent Bluetooth et veille vivent dans le même `qs`. `scripts/desktop.sh`, lancé par
l'`exec` de Sway et le `hyprland.start` d'Hyprland, le relance s'il s'arrête tant que le compositeur répond (abandon et message après
5 arrêts en une minute). Pas de service systemd : l'environnement systemd est commun aux sessions Sway et Hyprland (un `SWAYSOCK`
resté d'une session Sway tromperait `Compositor`), et rien ne lierait le service à la vie du compositeur. `$mod+Ctrl+W` =
`desktop.sh restart` (une relance voulue ne compte pas parmi les arrêts). Variables du processus : `scripts/qs-env.sh`, jamais
transmises aux applications lancées (`services/Launch.qml`). Fenêtre « config rechargée » de Quickshell gardée.

### 8.3 Polices embarquées

`Symbols Nerd Font Mono`, `HackNerdFont-Regular`, Font Awesome 7 Free / Brands et Font Awesome 4.7 sont versionnées dans
`assets/fonts/` (licences MIT, Bitstream Vera, SIL OFL : `assets/fonts/README.md`) et chargées par Quickshell lui-même (`FontLoader`
de `config/Theme.qml`) : version exacte pour la barre, quelle que soit la machine. Les applications et compositeurs utilisent les
paquets officiels des mêmes polices (`deps/arch-pacman.txt`) ; rien n'est copié dans `~/.local/share/fonts`. `install.sh` vérifie
avec `fc-list` les polices de `THEME.md`.

### 8.4 Polices Microsoft

Dépôt privé séparé `Crystal4276/fonts-ms` (polices propriétaires, jamais dans `qs-desktop`), cloné en option par `install.sh` dans
`~/.local/share/fonts/MS_Fonts`. Le bureau n'en dépend pas (`noto-fonts-cjk` en repli). Alternative : AUR `ttf-ms-win11-auto`.

## 9. Écran de connexion (phase 11)

**greetd** remplace SDDM ; l'écran de connexion est le **design de l'écran de verrouillage** (§ 7.12) augmenté des fonctions de SDDM
(choix décidé le 2026-11-04, à la place du thème SDDM `catppuccin-mocha-green`, gardé seulement comme référence dans
`docs/reference/`).

- **Chaîne** : greetd (VT 1, `/etc/greetd/config.toml`) lance `scripts/greeter.sh` sous l'utilisateur `greeter` → Sway minimal
  (`dotfiles/greetd/sway.conf` + écrans de la machine `dotfiles/sway/hosts/<hostname>.outputs.conf` ; Nvidia : `--unsupported-gpu`, et
  rendu Vulkan si c'est la seule carte) → `qs -p greeter.qml` → session choisie lancée par greetd, Quickshell s'arrête, Sway aussi.
- **Écran** (`modules/greeter/GreeterScreen.qml`, `LockContent.qml`) : une surface par écran (couche Overlay), clavier à l'écran principal
  (`Settings.primaryOf`, sans `Outputs` qui placerait des espaces de travail). Fond flouté : la copie du bureau (§ 7.11), sinon uni.
  Sur l'écran principal : horloge, date, avatar et nom (clic : compte suivant s'il y en a plusieurs), champ, message, **pastille de
  session** (clic : liste au style des panneaux ; ↑/↓ : précédente, suivante), éteindre / redémarrer / veille.
- **Service** (`services/Greeter.qml`) : comptes de `/etc/passwd` (UID 1000–59999, shell de connexion) ; sessions des fichiers
  `.desktop` de `wayland-sessions` puis `xsessions` (`XDG_DATA_DIRS`), sans ceux dont `TryExec` manque, X11 suffixées « (X11) » ; dernier
  compte et dernière session par compte dans `/var/lib/qs-desktop/greeter/state.json`, sinon `greeter.defaultSession` (§ 4).
  Une seule variante par bureau connu : GNOME standard, Hyprland standard, Qtile Wayland ; Sway selon `greeter.defaultSession`
  (sinon standard). Variante préférée absente : première disponible dans l'ordre de préférence ; sessions inconnues conservées.
  Les anciens choix mémorisés des variantes regroupées sont réassociés à la variante retenue sans changer le format d'état.
  Connexion : `Greetd.createSession` → mot de passe → `launch` de `scripts/greeter-session.sh wayland|x11` avec `XDG_SESSION_TYPE`,
  `XDG_SESSION_DESKTOP`, `XDG_CURRENT_DESKTOP` (`DesktopNames`) et `GREETER_SESSION_EXEC` (= `Exec`) : greetd recolle la commande avec
  des espaces pour `sh -c`, `Exec` ne peut donc pas y figurer tel quel.
- **Lancement de la session** (`scripts/greeter-session.sh`, sous l'utilisateur) : shell de connexion de l'utilisateur (profil lu, comme
  SDDM ; shell non POSIX : `/bin/sh` de connexion), puis `Exec` ; X11 : `startx` sur le terminal virtuel de la session (`xorg-xinit` ;
  sessions X11 masquées sans lui), le script lui-même comme client (`startx` recoupe les arguments aux espaces). Profil lu une seule
  fois (`source_profile = false` côté greetd). Sway Nvidia : session `sway-vulkan.desktop` (`env WLR_RENDERER=vulkan sway
  --unsupported-gpu`), versionnée dans `dotfiles/greetd/` (avec `DesktopNames=sway;wlroots`, absent de la version faite pour SDDM : portails), installée dans
  `/usr/local/share/wayland-sessions/` si Nvidia est la seule carte graphique.
- **PAM** : `/etc/pam.d/greetd` (celui du paquet + `pam_gnome_keyring.so` en `auth`, `password`, `session auto_start`, comme
  `/etc/pam.d/sddm`) ; `/etc/pam.d/greetd-greeter` pour la session du greeter lui-même (comme `sddm-greeter` : sans lui, greetd
  reprend `greetd` et lancerait le trousseau pour `greeter`).
- **Fichiers lisibles par `greeter`** (le dossier personnel ne l'est pas) : copie du dépôt dans `/usr/local/share/qs-desktop` (version
  committée, `git archive`) ; `/var/lib/qs-desktop/greeter/` (état, caches : `greeter` n'a pas de dossier personnel) ;
  `/var/lib/qs-desktop/<utilisateur>/` (fonds exportés par le bureau ; 750, groupe `greeter`, ACL par défaut `g:greeter:r` : lisibles quel que soit l'umask). Chemin : `Settings.greeterDir`.
- **Mise en place** : `scripts/greeter-setup.sh [--dry-run] install|enable|uninstall` (sudo par commande, sauvegardes
  dans `/var/lib/qs-desktop/backup/` — pas à côté : une copie dans `/etc/pam.d` serait un service PAM —, notées dans
  `/var/lib/qs-desktop/backups`, ancien gestionnaire noté dans `previous-dm`). `install` ne touche à aucun
  service et se relance après chaque changement du greeter ; `enable` : greetd au prochain démarrage. Repris par `install.sh` (phase 12).
- **Retour arrière** : `docs/ROLLBACK.md` ; SDDM reste installé jusqu'à ta décision.

### 9.1 Écran de démarrage Plymouth (profil travail)

Avant l'écran de connexion, sur les machines au profil travail : thème Plymouth `qs-corelab` (`dotfiles/plymouth/`, spécification
`docs/PLYMOUTH.md`) au design des fonds Core Lab, demande de phrase de passe LUKS comprise.

- **Thème** : plugin `script` ; images préparées par `scripts/plymouth-assets.py` (un jeu par échelle, anneaux découpés en arcs ;
  données dans le bloc généré du script). Plusieurs écrans : une seule scène (contrainte de Plymouth), à l'échelle de l'écran 1440p.
- **Installation** : `scripts/plymouth-setup.sh` (étape système d'`install.sh`) : hook de l'initramfs et `splash`. Deux modes :
  **UKI** (archinstall, le laptop : ligne de commande intégrée à l'image, `/etc/kernel/cmdline` + `/etc/cmdline.d`, GRUB non
  touché, image de secours sans Plymouth par noyau, `<image>~rescue.efi`) et **GRUB classique** (`splash` dans
  `/etc/default/grub`, `grub-mkconfig`). Mises à jour du noyau : le hook pacman de mkinitcpio refait les images ; machine
  GRUB + UKI : hook `90-qs-grub-uki.hook` (garde `10_linux` désactivé). Détail : `docs/ROLLBACK.md`.
- **Passage au greeter** : greetd attend `plymouth-quit-wait.service`, surchargé pour jouer la sortie du thème (statut
  `qs-corelab-exit`, 3,4 s) puis `plymouth deactivate` (image crust gardée) ; `plymouth-quit.service` ne quitte qu'après greetd.
  Le Sway du greeter part sur fond noir (~1 s, pas de `swaybg` : accepté).

## 10. Couverture de l'API Quickshell

Revue complète des types (documentation 0.3.0, `qmltypes` de 0.3.2, code source) ; à tenir à jour.

| Module | Utilisé | Écarté (raison) |
|---|---|---|
| `Quickshell` | `ShellRoot`, `Singleton`, `Variants`, `PanelWindow`, `FloatingWindow`, `Region`, `PopupAnchor`, `SystemClock`, `QsMenuOpener`, `DesktopEntries`, `LazyLoader`, `ScriptModel`, `PersistentProperties` (JSON en texte : un tableau JS ne passe pas d'un moteur à l'autre), `RetainableLock`, `execDetached`, `cachePath`, `statePath`, `clipboardText` | `QsMenuAnchor` (menus dessinés), `ColorQuantizer` (couleurs inventées), `ElapsedTimer` ; `EasingCurve` au besoin (animations : `BACKLOG.md`) |
| `Quickshell.Io` | `Process`, `FileView`, `SplitParser`, `StdioCollector`, `IpcHandler`, `JsonAdapter` (`vpn.json`) | `Socket*`, `DataStream*` (raccourcis par `IpcHandler`) |
| `Quickshell.I3`, `Quickshell.Hyprland` | tout le nécessaire à `Compositor` | `HyprlandFocusGrab` (`OutsideClick` commun aux deux), `GlobalShortcut` (raccourcis par `qs ipc`) |
| `Quickshell.WindowManager` | — | en réserve : `ext-workspace` n'indique ni focus ni état vide, ne crée pas d'espace |
| `Quickshell.Wayland` | `WlrLayershell`, `WlSessionLock`, `IdleMonitor`, `IdleInhibitor`, `ScreencopyView`, `ToplevelManager`, `Toplevel` | `ShortcutInhibitor` (le verrou bloque déjà), `BackgroundEffect` (flou hors charte, absent de Sway) |
| `Quickshell.Widgets` | `IconImage`, `ClippingRectangle` | — |
| `Quickshell.DBusMenu`, `.Services.SystemTray` | menus et icônes du tray | — |
| `Quickshell.Bluetooth`, `.Networking` | Bluetooth, réseau, Wi-Fi | `NMSettings.write` : secret des profils Wi-Fi entreprise ; `802-1x.eap` (liste) non converti |
| `Quickshell.Services.Mpris`, `.Notifications`, `.UPower` (+ `PowerProfiles`), `.Polkit`, `.Pam` | tous | — |
| `Quickshell.Services.Pipewire` | `Pipewire`, `PwNode`, `PwNodeAudio`, `PwObjectTracker`, `PwNodePeakMonitor` | `PwLink*` (pas de routage audio) |
| `Quickshell.Services.Greetd` | `Greetd`, `GreetdState` (écran de connexion, § 9) | — |
| `Quickshell.X11` | — | sans objet sous Wayland |

Écartés aussi : réponse directe dans les notifications (Chromium ne la propose pas), historique du presse-papiers (`clipboardText`
lisible seulement avec le focus), disposition des écrans à la `wdisplays` (pas d'API de configuration des sorties).


### Contenu ouvert par application d'origine

Le processus `scripts/open-origin.py` appartient à `Compositor` (`setpriv --pdeathsig TERM`, comme son abonnement `swaymsg` sous
Sway) : démarrage en session, arrêt explicite au démontage QML, reprise rapide après un arrêt isolé (5 s) puis espacement jusqu'à
60 s en cas d'échecs persistants avec retour au délai normal après 30 s stables. Le verrou exclusif est acquis avant l'import
GObject, la découverte D-Bus et les requêtes compositeur ; seul son propriétaire remplace ou nettoie le socket et l'état.
Sous Sway, `new_window` transmet son relevé `get_tree` à `Policy.opened` (une seule lecture par nouvelle fenêtre). Désactivé sur
les bancs généraux `QS_TEST=1` (activable explicitement sur banc dédié par `QS_OPEN_ORIGIN_TEST=1`).
La politique suit les origines Deluge / Thunderbird / Steam par identité de processus et les chemins natifs GIO, GApplication,
GTK CommandLine, FileManager1, portail et MPRIS. Les programmes enfants directs sont aussi suivis à la création de leur fenêtre.
Les jeux lancés par Steam (`reaper` dans l'ascendance) n'en sont pas : leurs règles de compositeur s'appliquent.
Sous Hyprland, `lua/openorigin.lua` intervient synchroniquement dans `window.open`, à la fin du mapping mais avant le rendu.
Le suivi publie atomiquement les identités PID/démarrage et l'écran principal dans `$XDG_RUNTIME_DIR/qs-open-origin.state`
(mode 600, supprimé à l'arrêt). Requêtes limitées à 5 s ; l'ascendance native couvre les enfants directs. Les nouveaux clients
sont placés par ce hook uniquement, sans rattrapage IPC après affichage ; l'animation de transfert est temporairement suspendue
puis la règle configurée restaurée. Un lecteur existant est placé dès sa demande D-Bus, sans attendre le titre ou le contenu.
Sway conserve le suivi IPC après création : placement fonctionnel identique, sans garantie avant le premier rendu.
Le contenu ouvert est placé sur `Outputs.primary` et affiché, même avec un lecteur déjà ouvert. Une fenêtre de destination
est ciblée, les fenêtres manuelles sans requête correspondante ne sont pas déplacées ; aucun renvoi global de workspace.
Aucun chemin ni URI n'est écrit dans les logs ou l'état ; les requêtes et empreintes sont éphémères en mémoire.

`outputs primaryName` expose le nom de sortie détecté/configuré. Pour HTTP/HTTPS, la surcharge utilisateur de `chromium.desktop`
conserve l'identité du navigateur et utilise `browser-link.py` : l'origine est vérifiée auprès du suivi ; pour les trois sources,
réutiliser une fenêtre Chromium centrale, sinon en créer une. Les autres sources et les lancements sans URL restent natifs.
Les web apps conservent leur hôte `open-link` et le focus de la fenêtre qui reçoit leur lien.

### 7.18 Carte batterie et politique de recharge

- Une carte `BatteryPanel`, chargée à la demande par `Panels.qml`, partagée entre les barres. Icône batterie : aperçu / clic
  comme les autres panneaux ; pourcentage des réglages : même carte ; `qs ipc call battery toggle`.
- Icône (barre, carte, réglages : `BatteryIcon`) : `Battery.charging` (état UPower `Charging`) donne l'éclair ; `Battery.plugged`
  (`UPower.onBattery` faux) sans charge donne la prise en badge, dessinée dans un `Canvas` (découpe sans shaders, juste aussi
  sur un rendu logiciel).
- État d’alimentation distinct du choix de recharge. `Charging` sélectionne le préréglage UPower par `EnableChargeThreshold` :
  préservation 50–80 %, ou pleine charge en mode standard. Le client ponctuel `batteryctl.py` découvre la batterie réelle
  (`Type=Battery`, `PowerSupply`, `IsPresent`), lit les propriétés D-Bus, puis vérifie les seuils et le mode natif dans sysfs.
  Le module UPower de Quickshell 0.3.2 ne fournit pas cette méthode ni tous les détails de santé. Aucun nouveau service permanent.
- Départ choisi sur batterie : armé pour le prochain branchement. Départ choisi branché : la pleine charge reste prioritaire.
  Débranchement après préparation : état « away » ; rebranchement suivant : préservation. Choix / dernière alimentation dans
  `Quickshell.statePath("battery-charging.json")`, conservés après relance. Les transitions d’alimentation sont suivies pendant
  l’exécution du bureau ; des débranchements / rebranchements entièrement effectués bureau arrêté ne peuvent être reconstruits.
- Sélection verte seulement après confirmation du contrôleur. Erreur visible et bouton de reprise, pas de boucle d’authentification.
  Transitions natives traitées immédiatement, indépendamment des commandes en cours ; erreurs de lecture et d’action distinctes.
  Lectures : événements UPower et 60 s en fond / 5 s carte ouverte, sans changement visuel pendant une relecture.
  Un choix fait pendant une lecture est appliqué après son succès ; les commandes restent sérialisées.
  Chargement initial et changement de mode seuls affichent un état occupé. Sans batterie, aucune commande ; sans préparation, lecture seule.
- `battery-setup.py`, appelé par l’étape système d’`install.sh` sur laptop, prépare les seuils et le préréglage matériel UPower
  (`61-qs-desktop-battery.hwdb`). Nécessaire pour conserver 50–80 % après une pleine charge et une relance du démon : UPower
  mémorise le choix et charge les seuils au démarrage. Sauvegarde initiale dans `/var/lib/qs-desktop/battery-setup`, relance ciblée
  d’UPower ; sauvegarde complète publiée atomiquement et manifeste des fichiers d’origine, restauration incomplète refusée
  (anciens états finalisés compatibles) ; réinstallation inchangée : mode courant conservé ; retrait : valeurs / configuration initiales restaurées.
- Permission native UPower réservée à la session locale active ; aucune permission administrative générale ajoutée.
  Le bureau doit être lancé par le compositeur de la session graphique, y compris après une maintenance via SSH.
- Santé, température et cycles omis si absents. Autonomie estimée uniquement en décharge ; durée de pleine charge uniquement en
  mode 100 %, aucune estimation artificielle à 80 %. Aucune décharge ni aucun cycle profond provoqué pour tester la limite.
