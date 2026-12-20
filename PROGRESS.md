# État actuel

## Confidentialité du dépôt public

- Provisioning ZeroTier facultatif via un fichier local ignoré ; profils Samba privés locaux validés avant installation ; profil travail optionnel hors Git.
- Contrôle systématique des commits sortants (`scripts/check-publication.py`). Les journaux publics décrivent uniquement les résultats de validation ; les diagnostics bruts et captures restent hors Git (`.shots/`).

## Révision et machines

- **Dépôt** : branche `master` (consolidation 2026-12-19 en cours de validation locale, non encore poussée vers `origin/master`).
- **Socle cible** : Arch Linux · Quickshell 0.3.2 (Qt 6.12) · Sway · Hyprland 0.57 (config Lua).
- **`terrier`** (desktop de référence) : 3 écrans actifs (`DP-2` 3440×1440 scale 1 central, `DP-3` et `DP-1` 3840×2160 scale 1.5), 9 espaces `1–3 / 4–6 / 7–9`, GPU NVIDIA, bureau Quickshell vivant.
- **Laptop** (`corelabs-laptop`) : installé par `install.sh` (Intel Arrow Lake-U / i915, GRUB + UKI + LUKS, Plymouth, rétroéclairage eDP-1, `suspend-then-hibernate`).

## Dernière modification validée

- **Mutualisation des bancs d'essai et parcours de validation (Phase 7, 2026-12-20)** :
  - `scripts/tests/bench.py` : configuration explicite du thème d'icônes du banc (`Papirus-Dark` par défaut via `XDG_CONFIG_HOME/qt6ct/qt6ct.conf`, `QT_QPA_PLATFORMTHEME=qt6ct` et `gtk-3.0/settings.ini`), neutralisation étendue des commandes sensibles et CLI d'agents (`SENSITIVE_STUBS`), lancement multi-écran Sway/Hyprland avec gardes anti-écrans physiques, cibles IPC multiples (`start_quickshell`), et analyse de journaux (`analyze_log` / `assert_clean_log`) séparant l'écart de version Qt connu (`NOTE`) tout en échouant sur toute vraie erreur/avertissement QML ou runtime.
  - Migration des 4 bancs prioritaires (`scripts/test-bar.py`, `scripts/test-overview.py`, `scripts/test-screenshot.py`, `scripts/test-reminders.py`) et alignement de `scripts/test-overview-layout.py` en conservant 100 % des assertions et options CLI ; alignement du contrôle de journal de `test-cpu.py`, `test-gpu-qml.py` et `test-idle-lock.py` sur `assert_clean_log(..., strict_warnings=True)` (+ démontage FUSE dans `test-idle-lock.py`).
  - `docs/DEVELOPMENT.md` : ajout des 3 parcours de test (`Rapide`, `Fonctionnel`, `Complet`) construits sur les scripts existants et mise à jour de la section Bancs d'essai et de la table par domaine (`test-clirunner.py`).
  - Validation : `test-bench-helpers.py` (9/9, dont résolution réelle d'icônes `Papirus-Dark` vs contre-épreuve `hicolor` et séparation écart Qt / erreur QML), `test-bar.py --mode all` (Sway + Hyprland), `test-overview.py` (Sway 88/88 + Hyprland 95/95), `test-screenshot.py` (`--unit-only` + `--compositor both`), `test-reminders.py` (service + UI + 720p), `test-overview-layout.py`, `test-notifications.py --compositor sway`, `test-wallpapers.py --compositor sway`, `test-cpu.py`, `test-gpu-qml.py`, `test-idle-lock.py`, `test-wayland-input.py`, `test-bench-isolation.py` et `check-publication.py` — 0 processus de test résiduel, bureau réel intact.

## Problèmes ouverts

- **Quickshell / démarrage** : avertissement `Quickshell was built against Qt 6.12.0` sur Qt 6.12.1 (paquet système à recompiler lors d'une mise à jour amont) ; avertissement transitoire `services/Schedule.qml:31` (`Settings.within` lors d'un changement de minute tombant pendant le démontage d'un rechargement à chaud Quickshell 0.3.2) ; avertissement `services/Bluez.qml:31` au démarrage (sans effet connu).
- **Écran de connexion** : « Received unexpected greetd response » journalisé après un mauvais mot de passe (réponse attendue à l'annulation de session Quickshell, sans effet).
- **Calendrier** : après un clic dans la grille, `Échap` et `←/→` ne rendent pas le focus clavier à la barre (limite d'API Qt/Wayland).
- **Veille & média** : sous Hyprland, Chromium conserve un inhibiteur Wayland natif pendant l'audio seul (non contourné) ; Spotify annonce sa pause avec ~260 ms de délai interne (la pastille attend l'état réel, choix conservé).
- **Réseau** : NetworkManager hérite du nom d'hôte DHCP lorsqu'aucun nom fixe n'est configuré (`install.sh` le signale).
- **Multiroom / capture** : le gain de latence réel sous Hyprland après suppression de `hyprctl -j clients` à l'ouverture de fenêtre (`open-origin.py`) et le délai de 3 s par étape de `Screenshot.qml` sur machine lente restent à observer en usage réel.

## Tests actuellement en échec

- **`scripts/test-wallpapers.py --compositor hyprland`** : échec préexistant intermittent de géométrie au redimensionnement à chaud `hl.monitor` sous Hyprland 0.57 (`height=1015` soit `1080-65` au lieu de `1135` attendu pour `1920x1200`) ; passé intégralement lors de la validation Phase 4 (`PASS sidebar` + `PASS Core Lab` sur Sway et Hyprland).
- **`scripts/test-samba-network.py`** : exige des privilèges de namespace réseau (`CAP_SYS_ADMIN` / `/proc/1/ns/net`), non exécuté en utilisateur sans élévation.
- Tous les autres bancs de la campagne de consolidation passent (0 avertissement QML).

## Tests manuels restant à effectuer

### Laptop (`corelabs-laptop`, matériel réel)
- **Actions post-déploiement en attente** : redémarrer une fois sur l'UKI reconstruite pour valider un cycle réel `suspend-then-hibernate` (hibernation + reprise) ; lancer `scripts/greeter-setup.sh install` dans un terminal pour synchroniser `greeter.qml` (`SleepMode`) et le nouvel avatar montagne dans `/usr/local/share/qs-desktop`.
- Écrans dynamiques (seul, externe, capot fermé, dalle interne éteinte, branchement à chaud avec fenêtres ouvertes), rendu Sway à l'échelle 1 et persistance après reconnexion.
- Luminosité & capot : apparition/disparition immédiate de l'icône de luminosité à l'ouverture/fermeture du capot sur dock, OSD, espacement `luminosité → batterie → tray`.
- Batterie & veille : alertes réelles 30 % / 15 %, profils d'énergie, mode avion, verrouillage avant veille et réveil, veille au débranchement du dock capot fermé, extinction/rallumage LED clavier après 5 min sur secteur.
- Réseau & VPN : Wi-Fi (mot de passe, reconnexion, portail captif réel, graphe Wi-Fi principal, bascule câble ↔ Wi-Fi), onglet ZeroTier, profil VPN KAUST (trousseau).
- Interface : barre à largeur variable (titres longs, mises à jour, croissance du tray), vue d'ensemble `Super` en 1 écran (3×3) et 2 écrans (6/3), sélection `Multiroom` vers les deux pièces, tri GPU Intel dans le moniteur.

### `terrier` (desktop de référence)
- **Écran de connexion (`greetd`)** : démarrage à froid (NVIDIA hors initramfs), `OpenRGB` dès l'écran de connexion, connexion Sway (Vulkan + NVIDIA), session X11, mauvais mot de passe, dernière session retenue, éteindre/redémarrer/veille, un essai de retour arrière (`docs/ROLLBACK.md`).
- **Sway & Hyprland** : espaces `1 / 4 / 7`, web apps sur 5, Spotify sur l'écran de gauche sans clic, curseur vert dès la première image, raccourcis (`Super+←/→`, `$mod+w`, `$mod+Escape`, `$mod+s`, `$mod+Ctrl+W` + veilleuse après relance, `$mod+d` HDR, `Print` multi-écran), ressenti du seuil `Super` 300 ms, fermeture fenêtre par croix/molette dans la vue d'ensemble, `Alt+Tab` sous Hyprland, partage d'écran et boîte « Ouvrir » sous Sway.
- **Rappels Thunderbird & réseau/bureautique** : déploiement `0.12.1` + événement test à 1–2 min (son, absence de fenêtre Thunderbird, popup + cloche, percée NPD, repli `×` après synchro Owl, *Snooze*, *Details*, *Dismiss*, repli après arrêt `qs` > 5 s) ; première connexion `OpenConnect` KAUST sur `terrier` ; téléversement automatique Word/Excel.

### Opportuniste (à l'usage)
- Clics de liens depuis Thunderbird / Deluge / Steam / web apps, notification Discord → web app, appairage Bluetooth (code/PIN), clé USB LUKS, mise à jour réelle depuis le module, colonne VRAM en jeu, « Force quit », clic droit sur Night Light, limites des 4 agents dans le centre avec vrai trousseau, VRR à l'œil.

## Décisions en attente

- **Publication Git** : pousser les commits locaux de consolidation sur `origin/master` après validation finale.
- **Jauges d'usage des agents (`AgentUsageCard`)** : valider à l'œil la disposition à 2 jauges par ligne et les seuils de couleur (`peach` ≥ 80 %, `red` ≥ 95 %, marqués `proposés, à valider` dans `config/Theme.qml`).
- **Signalement amont** : ouvrir ou non un ticket Quickshell pour le bogue `I3.focusedMonitor` (`docs/DEVELOPMENT.md`, pièges).
- **Expiration jeton Claude** : observer à l'usage si l'expiration gêne avant d'ajouter un renouvellement automatique (`AgentUsage`).
- **Ménage hors dépôt** : jeton NordVPN en clair dans `~/.config/autostart/nordvpn.desktop` (GNOME uniquement) ; archivage éventuel des anciens dépôts `Crystal4276/sway` et `Crystal4276/hyprland`.

## Prochaine étape

1. Valider la fin de la consolidation et décider du `git push` vers `origin/master`.
2. Poursuivre les vérifications manuelles sur le laptop réel et `terrier`, puis reprendre les sujets choisis dans `BACKLOG.md` un par un.

## Historique récent

- **2026-12-20 — Mutualisation des bancs d'essai et parcours de test (Phase 7)** : enrichissement de `scripts/tests/bench.py` (thème d'icônes explicite `Papirus-Dark` via `qt6ct`/`gtk-3.0`, stubs agents, multi-écran Sway/Hyprland, séparation de l'écart Qt connu vs erreurs QML dans `analyze_log`/`assert_clean_log`), migration de `test-bar.py`, `test-overview.py`, `test-screenshot.py`, `test-reminders.py` (+ alignement `test-overview-layout.py` et contrôle de journal de `test-cpu.py`/`test-gpu-qml.py`/`test-idle-lock.py`), documentation des 3 parcours (`Rapide`, `Fonctionnel`, `Complet`) dans `docs/DEVELOPMENT.md` ; campagne complète avant/après PASS (0 processus résiduel, 0 erreur QML).
- **2026-12-20 — Moniteur indexé, refus arrêt groupé non vérifié et `CliRunner` (Phase 6)** : indexation candidats Python (`identify` 1 000 processus × 100/500/1 000 apps : 9,83→2,66 / 32,24→4,23 / 52,39→6,39 ms, égalité exacte groupes/totaux) et index QML `processByKey` (`PID:démarrage`) avec déduplication GPU et annulation à la fermeture ; distinction liste de fenêtres vide (`[]`) vs lecture Sway/Hyprland échouée (`None`) refusant l'arrêt groupé avec erreur visible tout en gardant les contrôles `pidfd`/UID/`starttime` ; `CliRunner` durci (`requestId`, `normalExit`/`succeeded` après sortie + flux complets, `runWithInput`, `cancel`) appliqué à `Agenda.qml` (exit 7 `[]` garde les 8 événements, seul exit 0 vide la vue) et aux lectures ponctuelles compatibles (`Monitor`, `Updates`, `NmVpn`, `ZeroTier`, `Tailscale`, `Gpu`, `Rfkill`, `Windows`, `Network`) ; tests étendus (`test-monitor.py`, `test-agenda.py`, `test-clirunner.py`) + campagne complète + démarrage `shell.qml` PASS (0 nouvel avertissement QML).
- **2026-12-19 — Helpers `Notifs.qml`, sérialisation par lot et pile bornée `NotificationPopups.qml` (Phase 5c)** : extraction `services/NotifsCodec.js` (texte/markup/liens/rendu, URI/icônes sûres + confinement, préparation/sérialisation/restauration ; `Notifs.qml` 893 → 827 lignes), sérialisation `PersistentProperties` groupée `Qt.callLater` + cache JSON par entrée (`fill(100)` 100→1 écriture, 105 D-Bus NPD 5 550→105 encodages, rechargement 100 % préservé), et pile bornée scrollable `NotificationPopups.qml` (720p 6 rappels + sélecteur + 4 notifs : 930 → 647 px ≤ 655 px, rappels prioritaires accessibles, masque `Region`) ; `test-notifs-icons.py`, `test-notifications.py` (Sway + Hyprland), `test-reminders.py`, `test-bar.py` et démarrage complet `shell.qml` PASS (0 nouvel avertissement QML).
- **2026-12-19 — Client Spotify isolé de `MultiroomHandoff.qml` (Phase 5b)** : extraction `services/SpotifyClient.qml` (`Scope` non-singleton : OAuth PKCE, rotation atomique 0700/0600, 1 réessai 401 par opération, requêtes HTTP, délais, annulation/`onDestruction` et rejet des réponses périmées sur suivi unique d'opération active ; `MultiroomHandoff.qml` 1 405 → 1 075 lignes, interface publique préservée) ; `test-multiroom-handoff.py` (8 auth + 8 unitaires `SpotifyClient` + 47 banc = 63/63), `test-snapcast.py` (23/23), `test-media.py` (7/7), `test-service-mocks.py` et démarrage complet `shell.qml` PASS (0 nouvel avertissement QML).
- **2026-12-19 — Séparation des responsabilités de `Network.qml` (Phase 5a)** : extraction `services/NetworkTraffic.qml` (débit sur temps réel écoulé, re-base propre sur interruption/changement d'interface/rebouclage/erreur `FileView`, suppression du double relevé au démarrage), mutualisation `_beginWifiAttempt` sans rétention de secret, visibilité centralisée des panneaux (`setPanelState` dans `NetworkPanel`/`VpnPanel`/`MonitorPanel` + `vpnTab` dérivé) ; `test-network.py` (setup, unit offscreen, Sway), `test-bar.py`, `test-notifications.py`, `test-openconnect.py`, `test-service-mocks.py` et démarrage complet `shell.qml` PASS (0 nouvel avertissement QML).
- **2026-12-19 — Calculs de la vue d'ensemble et `Compositor.boundsFor` (Phase 4)** : extraction pure vers `modules/overview/OverviewLayout.js` (groupement 1 passage avant tri, `layout`/`scene`/`placementKey` inchangés, indépendant de `query`), `Compositor.boundsFor(outputs)` réutilisé dans `WallpaperView`, `WorkspaceThumb` et `ScreenshotTool` ; comparaison avant/après 7/7 identique (1/2/3 écrans × échelles 1/1,5), `test-overview-layout.py`, `test-overview.py`, `test-outputs.sh`, `test-wallpapers.py` et `test-screenshot.py` PASS sur Sway et Hyprland (0 avertissement QML).
- **2026-12-19 — Contrôles partagés dans `modules/controls/` (Phase 3)** : déplacement (`git mv`) des 7 contrôles autonomes (`PanelButton`, `PanelField`, `ClearButton`, `PanelFrame`, `PanelSwitch`, `QuickButton`, `WheelSteps`), mise à jour des imports et copies minimales de tests ; 109/109 composants compilés, comparaison avant/après identique (dimensions/clavier/souris/Tab/focus) et campagne complète sur Sway isolé (0 avertissement QML).
- **2026-12-19 — Panneaux du tray à la demande (Phase 2)** : `NotificationsPanel`, `NetworkPanel`, `BluetoothPanel` et `VpnPanel` en `LazyLoader` partagés (`Panels.qml`, `TrayButton.qml`, `Tray.qml`, `Panel.qml`, `PreviewArea.qml`), gel + sync incrémentale des 100 lignes de notifications, libération des listes Réseau/BT et garde `TrafficGraph`/`WifiCard`, correction boucle `unlocking` de `DisksPanel` (`test-notifications.py` Sway+Hyprland, `test-reminders.py`, `test-bar.py` Sway+Hyprland, `test-network.py`, `test-openconnect.py`, `test-charging.py`, `test-bluetooth-profiles.py`, 0 avertissement QML).
- **2026-12-19 — Processus en arrière-plan (Phase 1)** : `open-origin.py` et `Compositor.qml` (`setpriv --pdeathsig TERM`, verrou avant D-Bus/compositeur, backoff 5→60 s + reset après 30 s stables, lecture unique Sway `get_tree`) ; alignement `Rfkill.qml`, `Gpu.qml`, `Disks.qml`, `Idle.qml` (`test-open-origin.py` 21/21, `test-browser-links.py` 10/10, `test-sleep.py` PASS).
- **2026-12-19 — Bancs, défilement partagé et documentation** : bibliothèque de bancs `scripts/tests/bench.py` (+ migration `test-notifications.py`, `test-wallpapers.py`), `modules/bar/PanelScrollView.qml`, allègement de `PROGRESS.md` + archive `docs/archive/PROGRESS-2026-11-12.md`, enrichissement `docs/DEVELOPMENT.md`.
- **2026-12-19 — Multiroom et Wi-Fi (`ebf1c94`)** : `MultiroomHandoff.qml` (tolérance AirPlay 5 s limitée aux changements de piste réussis, liée à l'appareil/titres pré-saut, lecteur Spotify commun `_spotifyRequest`/`_fetchSpotifyPlayer` à 1 réessai 401) et suivi des connexions Wi-Fi simples déplacé dans `Network.qml` sans rétention de mot de passe (`test-multiroom-handoff.py` 55/55, `test-network.py` Sway + Hyprland).
- **2026-12-19 — Fenêtres, capture, agenda et notifications (`4a1ca6a`)** : suppression de `hyprctl clients` sur `openwindow` dans `open-origin.py`, cycle de vie `Screenshot.qml`/`ScreenshotTool.qml` (ID unique, délai 3 s/étape, verrouillage, nettoyage `.bmp`), validation stricte + `Process` par requête dans `Agenda.qml`, décodage URI sûr + confinement `pruneIcons()` dans `Notifs.qml`.
- **2026-12-19 — Banc de barre (`7cc5486`)** : banc déterministe et résistant (`test-bar.py --mode deterministic|resilience|all`, Sway + Hyprland), isolation complète PipeWire/D-Bus/matériel (0 erreur PipeWire, 0 avertissement QML).
- **2026-12-19 — Simulations et clavier Wayland (`7a2c9eb`)** : simulations `Media`/`Battery` alignées (`scripts/tests/services/Media.qml`, `test-service-mocks.py`) et clavier Wayland fiabilisé sans terminal (`scripts/tests/wayland_input.py`, `test-wayland-input.py`).
- **2026-12-19 — TOML Codex, publication et SSH (`8bb07f4`)** : écriture TOML Codex par `tomllib`, blocage `hosts/**/*.local*` dans `.gitignore`/`check-publication.py`, et `sync_repo` SSH sur config utilisateur (`test-codex-toml.py`, `test-publication.py`, `test-sync-repo.py`).
- **2026-12-19 — Retrait sûr de l'installateur (`c4567d1`)** : protection des données utilisateur et checkpoint atomique de reprise dans `install.sh --uninstall` (`test-uninstall.py` 17/17).
- **2026-12-19 — Isolation des bancs (`485eabf`)** : isolation complète de `test-install.py` (env/stubs) et de `test-outputs.sh` (bancs Sway/Hyprland privés).

## Index des archives

- [docs/archive/PROGRESS-2026-11-12.md](docs/archive/PROGRESS-2026-11-12.md) : journal détaillé du 2026-11-09 au 2026-12-19 (maintenance laptop, GPU Intel, batterie, vue d'ensemble, multiroom Snapcast/AirPlay, rappels Thunderbird, calendrier, campagne de consolidation).
- [docs/archive/PROGRESS-11-12.md](docs/archive/PROGRESS-11-12.md) : maintenance après bascule (2026-11-05 → 2026-11-09) et phases 11–12 (greetd, portabilité, `install.sh`, VM).
- [docs/archive/PROGRESS.md](docs/archive/PROGRESS.md) : phases 0 à 10 (audit initial jusqu'à la bascule complète sur Quickshell).
