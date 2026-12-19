# Journal d'avancement

## Confidentialité du dépôt public

- Provisioning ZeroTier facultatif via un fichier local ignoré. Profils Samba privés locaux,
  validés avant installation, et dépôt optionnel du profil travail fourni hors Git.
- Contrôle des commits sortants et vérification GitHub. Les journaux publics décrivent le
  résultat des validations. Les diagnostics bruts sont conservés localement.

Écran courant seulement. Historique figé : phases 0 à 10 dans `docs/archive/PROGRESS.md`, maintenance du 2026-11-05 au 2026-11-09
et phases 11-12 dans `docs/archive/PROGRESS-11-12.md` (à n'ouvrir qu'en cas de besoin).

## MultiroomHandoff (tolérance AirPlay & lecteur Spotify commun) et suivi Wi-Fi dans le service (2026-12-19)

- Constats reproduits sur clone isolé avant correction :
  - `services/MultiroomHandoff.qml` accordait une tolérance de 5 s sur l'écart de titre AirPlay/Spotify après `controlAirplay("play")` (y compris lorsque Spotify jouait déjà) et `pause`, autorisant une commande `next` sur Spotify alors qu'AirPlay diffusait déjà un autre contenu (ex. vidéo) ; les séquences jeton + `GET /me/player` + réessai 401 + garde `_gen` étaient dupliquées entre reprise AirPlay, contrôle média et transfert local.
  - `modules/bar/NetworkPanel.qml` suivait les connexions Wi-Fi simples (`pending`, `failText`, `Connections { target: root.pending }`) en local : fermer ou détruire le panneau pendant une tentative faisait disparaître l'état de connexion et l'échec (`NoSecrets`, délai, erreur réseau) à la réouverture.
- Correctifs :
  - `services/MultiroomHandoff.qml` : tolérance de 5 s (`skipGraceMs`) ouverte uniquement après un changement de piste (`next` / `previous`) réussi (HTTP 200/204), liée à l'identifiant d'appareil distant et aux titres pré-saut connus (`_skipGraceDeviceId`, `_skipGraceTitles`, anneau borné à 4 titres tolérant les doubles sauts rapides avec titre intermédiaire retardé), annulée immédiatement sur changement de contenu incompatible (`_observeAirplayTitle`), changement d'appareil, changement de session, sortie du multiroom, `pause` ou `play` ; extraction interne de `_spotifyRequest()` et `_fetchSpotifyPlayer()` centralisant l'obtention du jeton et la limitation à un seul rafraîchissement 401 par opération (`authBudget.retried`) tout en préservant `_gen`, HTTP 204, les erreurs réseau et `requireLocalOutput`.
  - `services/Network.qml` & `modules/bar/NetworkPanel.qml` (+ alignement de `scripts/tests/bar/Network.qml`) : suivi complet des tentatives Wi-Fi simples confié à `Network.qml` (`wifiAttemptId`, `wifiAttempt`, `wifiFailure`, `pendingFailureSummary`, `isConnectingWifi()`, `connectWifi()`, `connectWifiWithPsk()`, `abandonWifiAttempt()`, `abandonWifiAttemptFor()`, `takeWifiFailure()`, garde-fous `wifiAttemptEnd`/`wifiAttemptTimeout`) ; le panneau fermé/détruit puis reconstruit retrouve la tentative en cours, le succès ou l'échec ; distinction stricte entre aperçu temporaire (résumé en lecture seule sans consommation ni champ de mot de passe, notification conservée) et panneau épinglé (consommation de l'échec et ouverture du formulaire) ; annulation ciblée, rejet des erreurs tardives d'une tentative remplacée, et aucune rétention de mot de passe (`password.text` vidé à la soumission/fermeture/destruction, jamais stocké dans `wifiAttempt`/`wifiFailure`/notifications, `delete request.password` dans `findCreatedProfile()` et `finishSignIn()`).
- Tests de régression :
  - `scripts/test-multiroom-handoff.py` : 4 nouvelles suites simulées (`29m`–`29p`, 47 vérifications banc + 8 OAuth) couvrant `play`/`pause`/`next` en échec sans tolérance, `previous` et doubles sauts rapides avec titre intermédiaire retardé, invalidation sur titre incompatible / changement d'appareil / redémarrage de session / expiration, et budget unique 401 partagé entre `GET /me/player` et l'action ;
  - `scripts/test-network.py` (+ `scripts/tests/network/{Backend,shell}.qml`) : 9 scénarios supplémentaires couvrant fermeture/destruction/réouverture pendant connexion, clic redondant ignoré, succès, `NoSecrets` avec `stateFirst=True`, transition directe aperçu → épinglage, formulaire WPA enregistré rouvert, échec derrière le formulaire d'un autre réseau, annulation sélective / `wifiOff` / `forget`, changement de réseau avec erreur tardive ignorée, déconnexion silencieuse, réseau disparu et absence vérifiée de mot de passe dans `wifiAttempt`/`wifiFailure` avant consommation.
- Revue de code indépendante (`code-reviewer`, 2 passes) : passe 1 (0 bloquant, 4 importants : garde `isConnectingWifi()` et fermeture du formulaire WPA enregistré dans `activate()`, suppression du joker `null` dans `abandonWifiAttemptFor()`, contrôle non vacuitaire de `wifiFailureJson` + cas limites dans `test-network.py` ; 3 mineurs) → tous corrigés ; passe 2 : **APPROVE** (0 bloquant, 0 important, 0 mineur).
- Vérifié (entrée par tube vide) :
  - `python3 -m py_compile scripts/test-multiroom-handoff.py scripts/test-network.py` ;
  - `scripts/test-multiroom-handoff.py` (**8/8 auth + 47/47 banc PASS**, 0 avertissement QML, 0 fuite de jeton) ;
  - `scripts/test-network.py` sous **Sway** isolé (**PASS**, 0 avertissement) et **Hyprland** isolé (**PASS**, 0 avertissement) ;
  - tests voisins : `scripts/test-media.py` (**7/7 PASS**), `scripts/test-service-mocks.py` (**PASS**), `scripts/test-bar.py --mode deterministic` (**PASS**, 0 erreur PipeWire, 0 avertissement) ;
  - rechargement à chaud du bureau réel sain (`PID 2107072`, 3 écrans `DP-1`/`DP-3`/`DP-2`, `ipc outputs blocks` et `ipc handoff status` OK, 0 avertissement QML).

## Fenêtres Hyprland, capture multi-écran, agenda et URI de notifications (2026-12-19)

- Constats reproduits sur clone isolé avant correction :
  - `scripts/open-origin.py` déclenchait une énumération `hyprctl -j clients` sur chaque événement `openwindow>>` sous Hyprland alors que `policy.opened()` n'agit que sous Sway et que le placement des nouvelles fenêtres Hyprland est assuré par `dotfiles/hypr/lua/openorigin.lua`.
  - `services/Screenshot.qml` / `modules/screenshot/ScreenshotTool.qml` n'identifiaient pas les captures : une contribution dupliquée du même écran atteignait `stitchRequested`, la perte d'un écran secondaire participant ou un `grabToImage` muet pouvait laisser `capturing` bloqué, et `Session.lockActive = true` n'invalidait pas immédiatement une capture en cours.
  - `services/Agenda.qml` propageait un événement antérieur à la période dans le premier jour couvert (recalage suivi d'une boucle `do ... while`), lançait une `TypeError` sur un élément `null`, ne filtrait pas les dates invalides (débordements calendaires `2026-02-30` ou bornes inversées) ni les réponses en vol d'une ancienne commande.
  - `services/Notifs.qml` lançait `URIError: malformed URI sequence` sur `decodeURIComponent()` dès qu'une notification D-Bus portait une URI de fichier mal encodée (ex. `file:///tmp/100%.png` dans `image-path` ou `app_icon`), interrompant `keepIcons()` avant la pose du repli `fallbackIcon`.
- Correctifs :
  - `scripts/open-origin.py` : suppression du traitement `openwindow>>` côté Hyprland dans `watch_windows()` (avec fermeture propre du socket via gestionnaire de contexte) et garde `if not self.desktop.sway: return False` dans `new_window()`, tout en préservant Sway, la surveillance `monitoradded>>`/`monitorremoved>>`/`configreloaded>>`, le suivi des fenêtres réutilisées (`Policy.track()`) et la politique Lua Hyprland.
  - `services/Screenshot.qml` & `modules/screenshot/ScreenshotTool.qml` : identifiant croissant unique (`activeCaptureId`), phase explicite (`grab` / `stitch`), liste figée et dédupliquée des écrans participants (`captureScreens`), refus des contributions obsolètes/inconnues/dupliquées, annulation dès la disparition d'un écran participant, délai maximal de 3 s par étape (`captureTimeoutMs: 3000`, réarmé entre `grab` et `stitch`), invalidation immédiate au verrouillage (`Session.onLockActiveChanged`) et à la fermeture, nettoyage systématique des `.bmp` temporaires (`rm -f --`, y compris en échec, annulation ou `finish` obsolète), garde `!win.output` et préservation intégrale de l'encodage PNG hors Quickshell (`magick`) et des échelles fractionnaires.
  - `services/Agenda.qml` : validation stricte des dates locales (`parseLocalDate`) et horodatées ISO (`parseTimedDate`, refus des débordements calendaires et plages inversées), `intersectsWindow()` partagé entre `applyPayload()` (`Agenda.events` et `CalendarPanel.bottomEvents`) et `days`, pas journalier sûr face au changement d'heure, conservation des conventions journée entière (dernier jour inclus) / fin exclusive / durée nulle (instant ponctuel si dans `[first, last + 1 j)`), `covers()` aligné sur `[first, last + 1 j)`, conservation des dernières données valides sur réponse inexploitable, et `Process` dédié par requête avec jeton/commande immuables détruit une fois `streamDone && exited`.
  - `services/Notifs.qml` : `safeDecodeUri()` et `safeFileUrl()` protégeant tous les appels `decodeURIComponent()` (`iconSource`, `keepIcon`, `pruneIcons`), dégradation propre vers `appIcon` ou le repli graphique sur URI `file://` ou `image://icon/<nom>` invalide tout en conservant le texte/historique et la prise en charge des chemins POSIX bruts avec `%` (`image://icon//...`), et confinement de `pruneIcons()` au dossier `iconRoot/`.
- Tests de régression : `scripts/test-open-origin.py` (16 tests), `scripts/test-screenshot.py` (machine à états hors écran + banc Wayland réel Sway 3 écrans `1,5 / 1 / 1,5` et Hyprland imbriqué 2 écrans `1 / 1,5`), `scripts/test-agenda.py` (dates, intersections, durées nulles, journées entières, rétention, réponses obsolètes non vides) et `scripts/test-notifs-icons.py` (parcours D-Bus complet `org.freedesktop.Notifications` avec accents, espaces, `%25`, `%` isolé, icônes absentes, historique et confinement `pruneIcons()`).
- Revue de code indépendante (`code-reviewer`, 2 passes) : passe 1 (1 bloquant : `Process` unique réutilisé dans `Agenda.qml` et test de réponse obsolète non vide ; 3 importants : filtrage hors fenêtre de `Agenda.events`, borne de `covers()` sur le dernier jour, attente `.bmp` avant lecture PNG dans `test-screenshot.py` ; 6 mineurs) → tous corrigés ; passe 2 : **APPROVE** (0 bloquant, 0 important, 0 mineur).
- Vérifié (entrée par tube vide) :
  - `python3 -m py_compile` sur tous les scripts Python modifiés/ajoutés ;
  - `scripts/test-open-origin.py -v` (**16/16 OK**), `scripts/test-agenda.py` (**PASS**, 0 avertissement), `scripts/test-notifs-icons.py` (**PASS**, 0 `URIError`/avertissement), `scripts/test-screenshot.py --compositor both` (**PASS** machine à états + Sway 3 écrans + Hyprland 2 écrans, 0 `.bmp` résiduel, 0 avertissement) ;
  - tests voisins : `scripts/test-notifications.py` (**PASS**), `scripts/test-reminders.py` (**PASS** service + UI + rechargement complet, 0 avertissement), `scripts/test-bar.py --mode deterministic` (**PASS**, 0 erreur PipeWire, 0 avertissement) ;
  - rechargement à chaud du bureau réel sain (`PID 2107072`, 3 écrans `DP-1`/`DP-3`/`DP-2` actifs, `ipc outputs blocks` OK, 0 avertissement QML).

## Banc de barre : mesures déterministes, résistance et isolation PipeWire (2026-12-19)

- Constats reproduits sur clone isolé avant correction :
  - `scripts/test-bar.py` échouait à `1480 px` (`level == 2` au lieu de `1` : `fixed = [1687.03, 1568.03, 1247.03]`) parce que le banc laissait fuir l'état réel de la machine dans la barre : 4 icônes du tray selon les services/outils de l'hôte (`155 px` au lieu de `44 px` pour 1 icône), GPU réel (`+101 px`), mémoire totale `/proc/meminfo`, horloge/locale système (`ddd-dd`), inhibiteur `Idle.qml` (`systemd-inhibit`/`gdbus` sur `logind`) et `Charging.qml` (`UPower`/`batteryctl.py`). La décision `compactLevel == 2` de `modules/bar/Bar.qml` était cohérente avec ces mesures.
  - `ERROR quickshell.service.pipewire.loop: Failed to connect pipewire context. Errno: 112` subsistait malgré la simulation `Audio.qml` parce que `shell.qml` instancie `services/MultiroomHandoff.qml` (`Connections { target: Pipewire }`) et `Tray.qml`/`Bar.qml` instancient `services/Bluez.qml`.
- Correctifs (aucun fichier QML de production modifié) :
  - Simulations complètes dans `scripts/tests/bar/` (`MultiroomHandoff.qml`, `Bluez.qml`, `Gpu.qml`, `SystemStats.qml`, `Disks.qml`, `Network.qml`, `Charging.qml`, `Idle.qml`, `Vpn.qml`, `Tailscale.qml`, `ZeroTier.qml`, `OpenConnect.qml`, `NmVpn.qml`) et garde statique `check_mock_isolation()` interdisant tout import `Pipewire`/`UPower`/`Mpris`/`Bluetooth`/`Networking` dans ces fixtures ; horloge figée (`2026-01-14 14:35 UTC`, `LC_ALL=C.UTF-8`) dans la copie temporaire de `Clock.qml` et nettoyage complet des variables XDG/D-Bus/PipeWire/`QS_*`.
  - `scripts/test-bar.py` et `scripts/tests/bar/probe.qml.inc` scindés en deux catégories explicites (`--mode deterministic|resilience|all`, support `--compositor sway|hyprland`) :
    - **Dimensionnement déterministe** : nombre d'icônes du tray maîtrisé (`+37 px/icône` vérifié sur `extraIcons` et boutons natifs), contre-vérification des deltas `fixedWidth()` contre les largeurs réellement rendues (`clockDate`, `gpu+cpu+memory`, `updates`), seuils `compactLevel` `0 ↔ 1 ↔ 2` testés au pixel près (`ceil(fixed + 20)`) avec contrôle serré de l'écart rendu (`9,99 <= gap <= 14,0 px`) sur profils 1 icône et 4 icônes, et transitions `0 → 1 → 2` par croissance du tray à largeur fixe.
    - **Résistance en environnement variable** : largeurs `1250..3440 px` sur deux profils réalistes (portable 1 icône sans GPU / bureau 4 icônes avec GPU), balayage serré `1250..1350 px` par pas de `5 px` + balayage ancré au plancher niveau 2 prouvant les 4 régimes d'élision média (icônes seules, artiste abrégé ≥ 3 lettres, artiste entier + titre abrégé, texte entier), maintien des contrôles essentiels, absence de chevauchement, mutations tray/matériel et absence média/batterie/GPU.
  - Suppression de l'exemption PipeWire dans `assert_clean_log()` : **0 `ERROR`/`CRITICAL`/`FATAL`**, **0 `quickshell.service.pipewire`** et **0 avertissement QML**.
- Revue de code indépendante (`code-reviewer`, 2 passes) : passe 1 (0 bloquant, 6 importants : fuite D-Bus système `Idle`/`Charging`, contre-vérification anti-circularité des deltas/écarts limites, balayage serré non vacuitaire + `1250 px`, seuil `Deftones` relevé à `extra >= 220`, liste complète `check_mock_isolation()` + variables d'env, durcissement démarrage Hyprland + préfixe court `qsb-`, et 7 mineurs) → tous corrigés ; passe 2 : **APPROVE** (0 bloquant, 0 important, 0 mineur).
- Vérifié (tous lancés avec entrée par tube vide) :
  - `python3 -m py_compile scripts/test-bar.py` ;
  - `scripts/test-bar.py` sous **Sway** (avec locale/fuseau/`QS_HANDOFF_TEST` empoisonnés) : **PASS** (`deterministic` + `resilience`, 0 erreur PipeWire, 0 avertissement QML) ;
  - `scripts/test-bar.py --compositor hyprland` : **PASS** (`deterministic` + `resilience`, 0 erreur PipeWire, 0 avertissement QML) ;
  - tests voisins : `scripts/test-service-mocks.py` (**PASS**), `scripts/test-media.py` (**7/7 PASS**), `scripts/test-battery.py` (**PASS**), `scripts/test-charging.py --compositor sway` (**PASS**), `scripts/test-notifications.py` (**PASS**) ;
  - bureau réel inchangé (`PID 2107072`, 3 écrans intacts, `ipc outputs blocks` OK, aucun QML de production modifié, aucun montage FUSE résiduel).

## Bancs de test : simulations Media/Battery et fiabilité clavier Wayland (2026-12-19)

- Constats reproduits sur clone isolé avant correction :
  - Les simulations `Media` (`test-notifications.py`, `test-reminders.py`, `scripts/tests/bar/Media.qml`) et `Battery` (`scripts/tests/bar/Battery.qml`) avaient divergé de `services/Media.qml` (`canGoPrevious`, `canTogglePlaying`, `canGoNext`) et `services/Battery.qml` (`plugged`), déclenchant `Unable to assign [undefined] to bool` dans `MediaCard.qml` et `BatteryModule.qml` ; de plus, les séquences ANSI de Quickshell contournaient les assertions `WARN scene:` dans `test-notifications.py`, `test-bar.py` et le filtre `qt.qpa.services:` dans `test-charging.py`.
  - `xkbcli compile-keymap` dans `test-reminders.py`, `test-overview.py` et `test-charging.py` échouait (code 1) avec entrée par tube vide (processus automatisé sans terminal), et l'échec après `Display.connect()` dans `test-reminders.py` provoquait un `SIGSEGV` (`-11`) au ramasse-miettes CFFI de `pywayland` faute de `display.disconnect()` avant libération des proxies enfants.
- Correctifs (aucun fichier QML de production modifié) :
  - `scripts/tests/services/Media.qml` : simulation minimale mutualisée alignée sur l'interface complète de `services/Media.qml`, utilisée par `test-notifications.py` et `test-reminders.py`.
  - `scripts/tests/bar/Media.qml` et `scripts/tests/bar/Battery.qml` : variantes configurables conservées pour les tests de dimensionnement de la barre et complétées avec l'ensemble des propriétés/méthodes exposées (`canGoPrevious`, `canTogglePlaying`, `canGoNext`, `plugged`, `ready`, `discharging`, `criticalLevel`, `levelOf`, etc.).
  - `scripts/tests/wayland_input.py` (+ `scripts/tests/__init__.py`) : `compile_keymap()` avec `stdin=subprocess.DEVNULL` exécuté avant l'ouverture du compositeur/de Wayland, `attach_virtual_devices()` avec contrôle de `display.roundtrip()` et `disconnect_display()` garanti sous `BaseException` (avec repli détruisant les proxies avant `wl_display`), `stop_proc_group()` et `unmount_portal_doc()` (avec repli `fusermount3 -uz`) intégrés dans `test-reminders.py`, `test-overview.py` et `test-charging.py` ; nettoyage ANSI (`NO_COLOR=1` + suppression des codes ANSI) dans les vérifications de journaux.
- Tests de régression : `scripts/test-service-mocks.py` (parité statique des interfaces `services/{Media,Battery}.qml` + rendu réel `MediaCard.qml`/`Mpris.qml`/`BatteryModule.qml` sur les 9 états requis et variante barre, 0 avertissement QML) et `scripts/test-wayland-input.py` (4 modes d'entrée standard dont tube vide et PTY interactif, compilation avant `Display.connect()`, erreur post-proxy sans `SIGSEGV` ni Sway orphelin, fail-fast de `test-overview.py`).
- Revue de code indépendante (`code-reviewer`, 2 passes) : passe 1 (0 bloquant, 5 importants : `BaseException` + démontage `r/doc` en échec de démarrage, repli `fusermount3 -uz`, `Unable to assign` + ANSI dans `test-reminders.py`, `scripts/tests/__init__.py`, imports inutilisés, et 7 mineurs) → tous corrigés ; passe 2 : **APPROVE** (0 bloquant, 0 important, 0 mineur).
- Vérifié (tous lancés avec entrée par tube vide) :
  - `python3 -m py_compile` sur tous les scripts créés/modifiés ;
  - `scripts/test-service-mocks.py` (**PASS**, 0 avertissement QML), `scripts/test-wayland-input.py` (**PASS**) ;
  - `scripts/test-notifications.py` (**PASS**, 0 avertissement), `scripts/test-reminders.py` (**PASS** service + UI, 0 avertissement), `scripts/test-charging.py --compositor sway` (**PASS** clavier natif, 0 avertissement QML), `scripts/test-overview.py sway` (**87/87 PASS**) ;
  - `scripts/test-bar.py` (**0 avertissement QML** `MediaCard`/`BatteryModule`/`Mpris` ; seule l'assertion de largeur `1480` préexistante, hors périmètre de cette étape, subsiste) ;
  - tests voisins : `scripts/test-media.py` (**7/7 PASS**), `scripts/test-battery.py` (**PASS**) ;
  - bureau réel inchangé (`PID 2107072`, 3 écrans intacts, `ipc outputs blocks` OK, aucun QML de production modifié, aucun montage FUSE résiduel).

## Installateur & publication : TOML Codex, fichiers privés `hosts/` et SSH `sync_repo` (2026-12-19)

- Constats reproduits sur clone isolé avant correction :
  - `ini_set()` corrompait les tableaux TOML multilignes et dupliquait `[tui]` sur un en-tête commenté dans `~/.codex/config.toml`, sans validation `tomllib` ;
  - `scripts/check-publication.py` (`private_path()`) ne bloquait pas `hosts/multiroom-server.local` ni les fichiers/répertoires `hosts/*.local*` en cas d'ajout forcé ;
  - `sync_repo()` passait `GIT_SSH_COMMAND="ssh -F "$dir/config" -o BatchMode=yes"` (fichier appartenant au dépôt ou absent, et cassé par les espaces dans `$dir`).
- Correctifs :
  - `install.sh` (`toml_set_status_line()` appelée par `ai_statuslines()`) : traitement TOML séparé d'`ini_set()` utilisant uniquement `tomllib` (stdlib Python, zéro nouvelle dépendance) pour analyser le fichier initial, ne modifier que `tui.status_line` en préservant les autres valeurs/sections/commentaires/chaînes multilignes/CRLF, et post-valider le résultat (`toml_equal()` gérant `NaN` et l'égalité stricte des types) avant toute sauvegarde, écriture ou entrée de registre ; toute entrée invalide, non-UTF-8 ou non modifiable en sécurité (table inline `tui = {...}`, conflit `[tui.status_line]`, clé pointée concurrente) laisse le fichier intact avec avertissement.
  - `.gitignore` et `scripts/check-publication.py` : alignement sur `hosts/**/*.local` et `hosts/**/*.local.*`, normalisation des chemins (`\`, `/`, `.`, casse) dans `private_path()` et couverture des sous-répertoires `.local`/`.local.*` sous `hosts/` ainsi que `.env`/`.env.*`, tout en préservant les configurations publiques attendues.
  - `install.sh` (`sync_repo()`) : utilisation de la configuration SSH habituelle du compte avec `GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="ssh -o BatchMode=yes"` (pull `--ff-only`, clone direct, `gh repo clone` et repli SSH après HTTPS), séparation d'options `--`, conservation des liens symboliques cassés et nettoyage d'un répertoire partiel en cas d'échec de clonage.
- Tests de régression : `scripts/test-codex-toml.py` (11 tests), `scripts/test-publication.py` (4 tests + cohérence `.gitignore`/`git check-ignore`/ajout forcé) et `scripts/test-sync-repo.py` (4 tests dont chemins avec espaces, fichier leurre `config` dans le dépôt, `gh`, nettoyage partiel et refus sur dépôt modifié).
- Revue de code indépendante (`code-reviewer`, 2 passes) : passe 1 (1 bloquant sur les répertoires `.local`/`.env.*` et la normalisation dans `private_path()`, 5 importants : `NaN`, `UnicodeDecodeError`, `gh repo clone`, lien cassé/nettoyage partiel/`--` dans `sync_repo()`, cas limites TOML, et 4 mineurs) → tous corrigés ; passe 2 : **APPROVE** (0 bloquant, 0 important, 0 mineur).
- Vérifié :
  - `bash -n install.sh`, `python3 -m py_compile scripts/check-publication.py scripts/test-codex-toml.py scripts/test-publication.py scripts/test-sync-repo.py` ;
  - `scripts/test-codex-toml.py` (**11/11 OK**), `scripts/test-publication.py` (**4/4 OK**), `scripts/test-sync-repo.py` (**4/4 OK**) ;
  - `scripts/test-install.py` (**0 échec**), `scripts/test-uninstall.py` (**17/17 OK**), `scripts/test-bench-isolation.py` (**8/8 OK**), `scripts/test-windows11.py` (**PASS**), `scripts/test-ssh-desktop.py` (**PASS**) ;
  - bureau réel inchangé (`PID 2107072`, 3 écrans intacts, `ipc outputs blocks` OK, aucun QML modifié).

## Installateur : protection des données et reprise partielle lors du retrait (2026-12-19)

- Constats reproduits sur clone isolé avant correction :
  - `install.sh --uninstall` pouvait exécuter `rm -rf` sur une entrée `seed` remplacée par un dossier utilisateur, supprimer ou écraser la cible d'un lien symbolique substitué après installation (`seed`, `edit`, `block`, `json-pref`/`chromium-pref`) ou d'un répertoire parent remplacé par un lien ;
  - le registre et les marqueurs (`$state/written`, `$state/dconf-old.ini`) étaient supprimés même après un retrait partiel ou interrompu, empêchant la reprise des opérations restantes.
- Correctifs (`install.sh`) :
  - Enregistrement rétrocompatible de la nature (`file`, `symlink-target`, `symlink`, `theme-dir`) et de la destination canonique initiale (`origin`) dans le registre (`record()`, `backup_once()`, `link()`, `seed()`, `put_dir()`, `before_write()`, `block()`, `json_write()`, plus mise à jour atomique de `origin` lors d'un reliage dans `link()`).
  - Vérification stricte avant toute modification ou suppression (`verify_mutable_file_target()`, `uninstall_plain_file()`, `uninstall_symlink_target()`, `uninstall_link()`, `has_symlink_parent()`) : aucune suppression récursive sur un fichier `seed`/`edit`/`symlink`, conservation explicite des objets ambigus ou remplacés (y compris en ancien format 3 colonnes et en `--dry-run`), protection `keep_current()` contre un fichier illisible sans marqueur `written`, et validation `! -L "$mark"` pour les dossiers de thème.
  - Checkpoint atomique du registre par entrée résolue (`checkpoint_registry()`), suppression du marqueur `written` seulement après succès du checkpoint, conservation des entrées non résolues, de leurs sauvegardes et de `dconf-old.ini` jusqu'à réussite complète, et code de retour non nul tant que des opérations restent en attente.
- Tests de régression (`scripts/test-uninstall.py`) : 17 scénarios isolés couvrant les 9 cas obligatoires (fichier inchangé, modifié, remplacé par dossier ou lien, lien Stow existant/cassé/redirigé, ancien registre 3 colonnes, sauvegarde manquante + reprise, interruption `SIGTERM` + reprise, deux retraits successifs + reprise `dconf`), plus `--dry-run`, `block`/`json-pref`, substitution de répertoire parent, fichier illisible, sauvegarde/marqueur lien symbolique, échec `mktemp` de checkpoint, reliage et `put_dir` sur lien préexistant.
- Revue de code adversariale indépendante (`code-reviewer`, 3 passes) : passe 1 (4 bloquants : `block`/`json-pref` + `--dry-run`, erreurs `mktemp`/`printf` au checkpoint, substitution de répertoire parent, `keep_current()` sur fichier illisible ; 4 importants ; 3 mineurs) → passe 2 (1 important : canonicalisation parent+nom dans `put_dir()` sur lien préexistant) → passe 3 : **APPROVE** (0 bloquant, 0 important, 0 mineur).
- Vérifié :
  - `bash -n install.sh`, `python3 -m py_compile scripts/test-uninstall.py` ;
  - `python3 -W default scripts/test-uninstall.py -v` (**17/17 OK**, 0 avertissement) ;
  - `python3 scripts/test-install.py` (**0 échec**) ;
  - tests voisins : `scripts/test-bench-isolation.py` (**8/8 OK**), `scripts/test-windows11.py` (**PASS**), `scripts/test-ssh-desktop.py` (**PASS**), `scripts/test-browser-links.py` (**10/10 OK**) ;
  - bureau réel inchangé (`PID 2107072`, 3 écrans intacts, `ipc outputs blocks` OK, aucun QML modifié).

## Bancs de test : isolation de `test-install.py` et `test-outputs.sh` (2026-12-19)

- Constats reproduits sur copie isolée avant correction :
  - `scripts/test-install.py` héritait de `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `QS_DM_DIR` et `GIT_CONFIG_GLOBAL`, pouvant écrire ou cloner dans un compte extérieur au `HOME` jetable, et sautait les vérifications Claude Code / Codex si ces outils manquaient sur l'hôte.
  - `scripts/test-outputs.sh` partageait le `XDG_RUNTIME_DIR` parent, sélectionnait une instance Hyprland concurrente par différence de répertoire (`comm -13 | head -1`) avant validation des sockets, pouvait supprimer un répertoire désigné par une variable `instance` héritée au nettoyage, n'effaçait pas `QS_IDLE_SOCKET` / `DBUS_*` et ne simulait pas les commandes matérielles ou services système côté Quickshell.
- Correctifs :
  - `scripts/test-install.py` : `build_test_env()`, `clean_git_env()` et `install_cli_stubs()` neutralisent les variables de redirection (`CODEX_*`, `CLAUDE_*`, `QS_*`, `GIT_*`, `XDG_*`, `DCONF_*`, `GH_*`, `SSH_*`, `SUDO_*`, `PKEXEC_*`, `PYTHONPATH`/`BASH_ENV`/`GSETTINGS_BACKEND`), définissent explicitement toutes les destinations modifiables dans l'arborescence temporaire (seule exception de cache conservée : `QS_TEST_CACHE`), retirent `wallpapersDir` de la copie de config machine, simulent `claude` et `codex` dans le `PATH` du banc et vérifient inconditionnellement les branches présentes et absentes.
  - `scripts/test-outputs.sh` : `XDG_RUNTIME_DIR` privé court (`0700`, compatible limite 108 octets `AF_UNIX`), adresse absolue du serveur Wayland parent conservée séparément pour Hyprland imbriqué, identification de l'enfant par PID + `hyprland.lock` + sockets vérifiées (`verify_child_session`, garde-fou anti-écrans physiques avant toute commande modifiant les sorties), initialisation explicite de toutes les variables de nettoyage, pièges `INT`/`TERM` non ré-entrants + arrêt de groupe de processus avec contrôle anti-zombie (`pid_alive`/`kill_group`), neutralisation des variables de verrouillage/veille/D-Bus et simulation des commandes matérielles/services dans le `PATH` de Quickshell.
  - `scripts/test-bench-isolation.py` : suite de régression isolée (8 tests : 5 scénarios installateur contre compte témoin empoisonné, exception `QS_TEST_CACHE`, variables héritées + survie PID tiers, sockets absentes, écrans physiques, instance Hyprland concurrente, isolation Sway/stubs, démarrages interrompus `SIGTERM`/`SIGINT`).
- Revue de code indépendante (`code-reviewer`, 2 passes) : passe 1 (1 bloquant dans l'ordre du `finally:` du test d'interruption, 4 importants : `DBUS_*`/`WAYLAND_SOCKET`, ré-entrance `cleanup()`, `wallpapersDir`/`PYTHONPATH`/`BASH_ENV`, `pid_alive` anti-zombie, et 4 mineurs) → tous corrigés ; passe 2 : **APPROVE** (0 bloquant, 0 important, 0 mineur).
- Vérifié :
  - `bash -n scripts/test-outputs.sh`, `python3 -m py_compile scripts/test-install.py scripts/test-bench-isolation.py` ;
  - `python3 -W default scripts/test-bench-isolation.py -v` (**8/8 OK**, 0 avertissement) ;
  - `python3 scripts/test-install.py` sous environnement empoisonné (**0 échec**, compte témoin strictement identique) ;
  - `scripts/test-outputs.sh sway` (**0 échec**) et `scripts/test-outputs.sh hyprland` (**0 échec**), 0 nouvel avertissement QML ;
  - tests voisins : `scripts/test-desktop-env.py` (**2/2 OK**), `scripts/test-browser-links.py` (**10/10 OK**), `scripts/test-ssh-desktop.py` (**PASS**) ;
  - bureau réel inchangé (`PID 2107072`, 3 écrans et focus conservés, `ipc outputs blocks` OK, aucun processus ni répertoire temporaire résiduel).

## Vue d'ensemble : appui court uniquement sur Super (≤ 300 ms) (2026-12-19)

- Ta demande : ne déclencher la vue d'ensemble (`overview toggle`) que sur un appui court intentionnel de `Super`, pour qu'un appui prolongé suivi d'un relâchement sans raccourci (hésitation) n'ouvre pas la vue.
- Revue de code indépendante en boucle (`code-reviewer` + `security-auditor`, contexte frais) :
  - **Passe 1** : 1 bloquant (course asynchrone `down`/`up` et double-appui sur le fichier d'état de `scripts/super-tap.sh`), 5 importants (3 durcissements `super-tap.sh` reproduits : octal `08`, injection `-c` sur `exec`, suivi de symlink ; allocation `hl.timer` à chaque appui `SUPER_L` + réveil inutile sous Hyprland ; liaisons dupliquées dans `test-overview.py` au lieu de charger les vrais dotfiles), 3 mineurs → résolus à la racine par simplification native (règle 6) :
    - **Sway** : suppression complète de `scripts/super-tap.sh` et de tout fichier d'état ; `dotfiles/sway/config` passe à `bindsym --no-repeat Super_L nop overview-super-down` / `--release Super_L nop overview-super-up`, reçus en FIFO sur l'`I3IpcListener` déjà connecté de `services/Compositor.qml` (`"binding"` → signal `swayBinding`), filtrés par un unique `Timer` statique `300 ms` dans `modules/overview/Overview.qml` (zéro fork, zéro fichier d'état, zéro course, annulation immédiate sur tout autre raccourci).
    - **Hyprland** (`dotfiles/hypr/lua/binds.lua`) : horloge monotone `/proc/uptime` parsée en entiers (`(%d+)%.(%d%d)`, indépendante de `LC_NUMERIC`), zéro `hl.timer` créé par appui, zéro réveil inutile après `Super+<touche>`.
    - **Tests** (`scripts/test-overview.py`) : chargement direct des vraies lignes `Super_L` de `dotfiles/sway/config` et du vrai `dotfiles/hypr/lua/binds.lua` (`dofile` + wrapper IPC validé `pid.isdigit()`/`shlex.quote`), ajout des cas appui très court (10 ms), double appui rapide (10 ms + 40 ms + 10 ms), `Super+Z` non lié, `Super+W` suivi aussitôt de `Shift+Super_L`.
    - `docs/ARCHITECTURE.md` (§ 7.3b) et `deps/README.md` mis à jour.
  - **Passe 2** (`code-reviewer`, contexte frais sur `d307cfb..cd57177`) : **APPROVE** (0 bloquant, 0 important, 0 mineur ; 2 remarques négligeables dans `scripts/test-overview.py` : `ensure_ascii=False` pour les chaînes Lua et `0o700` sur `bench-ipc.sh`, appliquées).
- Vérifié :
  - `luac -p dotfiles/hypr/lua/binds.lua`, `hyprctl configerrors` vide, liaisons `SUPER_L` actives dans la session Hyprland réelle ;
  - `python3 scripts/test-overview.py sway` (**87/87 PASS**, 0 nouvel avertissement QML) ;
  - vrai `dotfiles/hypr/lua/binds.lua` sous `LC_NUMERIC=fr_FR.UTF-8` sur Hyprland imbriqué (**9/9 PASS** : 100 ms, 10 ms, double appui rapide, 450 ms, 750 ms, court après long, `Super+W`, `Super+Z`, `Super+W` + `Shift+Super_L`) ;
  - bureau réel rechargé à chaud au même PID (`2107072`), 0 avertissement QML, 3 écrans intacts.
- À tester à la main : ressenti du seuil `300 ms` au quotidien (ajustable via `superTapMs` dans `binds.lua` et `swaySuperTap.interval` dans `Overview.qml`).

## Multiroom : bascule automatique AirPlay ↔ Multiroom ↔ local (Spotify Connect) (2026-12-18)

- Ta demande : quand AirPlay démarre sur l'iPhone, le poste bascule automatiquement sa sortie en `Multiroom` (même depuis le casque) ; quand on repasse sur une sortie locale (`SMSL`, casque…), AirPlay se coupe aussitôt (Salon silencieux) et, uniquement si Spotify est déjà ouvert sur le poste et en cours de lecture sur un autre appareil, la lecture Spotify est transférée en local via l'API Web Spotify (OAuth PKCE).
- Correctifs préalables hors Git sur `terrier` :
  - Retrait de l'épinglage forcé de Spotify sur `SnapcastMultiroom` (`~/.config/pipewire/client.conf.d/60-multiroom.conf`, suppression de `pipewire-pulse.conf.d/60-spotify-multiroom.conf`) afin que Spotify suive librement la sortie active (`SMSL` / casque / `Multiroom`) tandis que `Snapclient`, `SnapcastMultiroom` et `AirPlayMultiroom` restent épinglés.
  - Fiabilisation AirPlay 2 (`nqptp` + Avahi) : redémarrage de `nqptp` (n'écoutait plus que sur `127.0.0.1:9000` alors que `shairport-sync` envoie ses commandes sur `[::1]:9000` ; écoute maintenant sur `[::1]:9000` et `127.0.0.1:9000`), désactivation d'IPv6/`publish-aaaa-on-ipv4` dans `/etc/avahi/avahi-daemon.conf` et métrique `100` sur `fe80::/64` de `bridge0` (avant `tailscale0`).
- Spec et plan : `docs/superpowers/specs/2026-12-18-multiroom-handoff-design.md` et `docs/superpowers/plans/2026-12-18-multiroom-handoff.md`.
- Implémentation (zéro démon, zéro paquet supplémentaire, zéro nom machine/DAC en dur, zéro changement UI/`Theme.qml`) :
  - `services/MultiroomHandoff.qml` (enregistré dans `shell.qml`) : observe `Audio.sink`/`Audio.sinks` et `Mpris.players` via `Connections` (sûr au démontage Quickshell 0.3.2), bascule sur `Multiroom` au démarrage de `ShairportSync`, coupe AirPlay par `busctl --user --timeout=3s call … DropSession` avant tout transfert Spotify, interroge `GET /v1/me/player` avant `DropSession` pour ne jamais démarrer Spotify sur une autre source AirPlay ni l'ouvrir s'il est fermé, rafraîchit et persiste en `0700`/`0600` (via `stdin` + `python3 -I`, jamais en `argv`) toute rotation de `refresh_token` PKCE sans toucher à `~/.config/qs-desktop.local/spotify.json`, isole strictement les surcharges de test derrière `QS_TEST` + `QS_HANDOFF_TEST=1`.
  - `scripts/spotify-auth.py` : assistant OAuth 2.0 PKCE S256 ponctuel (Python stdlib seul, `127.0.0.1:8888/callback`, écoute liée avant ouverture navigateur, `hmac.compare_digest` sur `state`, échappement HTML, écriture atomique `0700`/`0600` refusant les liens symboliques).
  - `docs/ARCHITECTURE.md` et `deps/README.md` mis à jour.
- Revue de code indépendante (`code-reviewer`, contexte frais, 2 passes) :
  - Passe 1 : 5 bloquants + 5 importants + 5 mineurs (race cooldown/timeout HTTP, hydratation `PwNode`, isolation env production, `Connections` anti-démontage, bind-before-open/timeout/XSS dans `spotify-auth.py`, rechargement après `os.replace()`) → tous corrigés et couverts par tests.
  - Passe 2 : **APPROVE** (0 bloquant, 0 important) + 5 mineurs et 4 négligeables appliqués et retestés.
- Vérifié :
  - `python3 scripts/test-multiroom-handoff.py` : **24/24 PASS** (7 tests PKCE/sécurité + 17 scénarios sur banc Sway/PipeWire/D-Bus/Spotify isolé dont rechargement à chaud sur `Multiroom` avec reprise de jeton rotatif, timeout HTTP + soubresauts, `os.replace()`, 0 avertissement QML, 0 fuite de jeton) ;
  - `python3 scripts/test-media.py` (**6/6 PASS**), `python3 scripts/test-install.py` (**0 échec**) ;
  - bureau réel relancé (`scripts/dev.sh`, PID `1822077`, `scripts/ipc.sh handoff status` OK, 0 avertissement QML).
- Retour de test réel (étapes 1–4 validées, 2 correctifs appliqués) :
  - **Coupure AirPlay sans crash** : `busctl --user call … DropSession` provoquait un `SIGSEGV` amont dans `shairport-sync 5.0.4` (`rtsp.c:412` sur `conn == NULL`, coredump + 3 s d'indisponibilité) ; remplacé par `timeout 5s systemctl --user restart shairport-sync` (~0,2 s, zéro crash).
  - **Reprise continue à l'étape 4 (Spotify local → AirPlay iPhone) sans boucle de pause** : deux réalités mesurées dans `log.qslog` ont dicté la machine d'états finale : (1) `shairport-sync 5.0.4` émet `PlaybackStatus = "Stopped"` dès qu'iOS met AirPlay en pause tout en gardant `org.gnome.ShairportSync.Active == true` pendant 10 s ; (2) Spotify Linux recopie sur son MPRIS local l'état `Playing`/`Paused` de la lecture distante sur iPhone. `MultiroomHandoff` suit désormais une propriété explicite (`_airplayOwned` libéré 12 s après arrêt AirPlay ou immédiatement sur bascule locale, `_localSpotifyActive` confirmé sur transfert étape 2 ou après 1,5 s sans AirPlay) avec reprise **strictement en coup unique** (consommée dès l'arrivée d'AirPlay, coupure immédiate des retries dès que l'iPhone est confirmé en lecture, garde `_airplayTitleMismatch` partagée étapes 2 & 4 contre YouTube/3e appareil).
  - Revue adversariale complète sur tout le fichier (`code-reviewer`, 2 passes) : 3 défauts critiques (`_airplayOwned` bloqué si `airplayReleaseTimer` expire en vol, pause manuelle dans les 3 s après une étape 4 fluide, vol d'un 3e appareil à l'étape 2) + 6 points de durcissement corrigés et couverts.
  - **Réduction de latence étape 4 + migration `pipewire://` → `libpipewire-module-pipe-tunnel` (`pipe://`)** :
    - `services/MultiroomHandoff.qml` : accélère immédiatement le timer d'étape 4 déjà armé à `150 ms` (au lieu d'attendre `800 ms`) dès que Spotify desktop passe en `Paused`, réduisant la coupure perçue à la reprise AirPlay.
    - **Bug amont prouvé dans `snapserver 0.35.0` (`pipewire_stream.cpp`)** : même avec `Dummy-Driver` verrouillé à `960/48000`, `pipewire://` ne recale **jamais** `tvEncodedChunk_` tant que le flux reste `playing` ; un test isolé (`SIGSTOP` 200 ms sur `snapserver`) prouve que l'âge des paquets passe de `+19,9 ms` à `+199,9 ms` **définitivement** — après seulement 5 cycles manqués en 50 min de jeu (`5 × 20 ms + ~60 ms > 160 ms`), tous les paquets arrivent périmés (`Not enough frames available`).
    - **Correctif définitif hors Git sur `terrier`** : remplacement de `pipewire://` par le module natif `libpipewire-module-pipe-tunnel` (`~/.config/pipewire/pipewire.conf.d/60-snapcast-fifo.conf`, FIFO `/run/user/1000/snapfifo`, `node.group = "pipewire.dummy"`, `node.force-quantum = 960`, `node.lock-quantum = true`, `session.suspend-timeout-seconds = 1`) + `source = pipe:///run/user/1000/snapfifo?name=SnapcastMultiroom&mode=create&dryout_ms=500` (`buffer = 200`) dans `~/.config/snapcast/snapserver.conf`. Retrait de l'ancien bloc `node.always-process` dans `60-multiroom.conf`.
    - **Vérifié** : en bac à sable isolé, après un gel de `250 ms` sur `snapserver` **et** un gel de `250 ms` sur `PipeWire`, l'âge des paquets revient instantanément à **`+20,03 ms`** (`PosixStream`/`onResync`) ; en direct sur `terrier`, `Dummy-Driver` + `SnapcastMultiroom` à `960/48000` (`0` xrun), cycle `idle → playing → idle` confirmé, `terrier-bureau` (`diff 0,001 ms`) + `caverne-salon` connectés, `qs-desktop` sain (`PID 1822077`).
  - **Série de revues de robustesse & sécurité (3 agents indépendants : `code-reviewer`, `security-auditor`, `test-engineer`, puis passe de validation `APPROVE`)** :
    - `services/MultiroomHandoff.qml` : exclusion des tunnels distants (`snapcast.url`) dans `_findMultiroomSink()` et garde `sps !== null` (portabilité multi-hôtes), élimination du blocage résiduel de `_airplayOwned` en cas d'annulation en vol de `activeCheckProc`, coupure d'une session AirPlay en pause encore possédée lors du retour en local, rejet du titre sentinelle `"Not Available"`, gardes `>= 0` contre les sauts d'horloge système, prise en charge des instances MPRIS Spotify suffixées, `timeout 5s` sur `stateWriter`, journalisation des erreurs `dropProc`.
    - `modules/bar/AudioPanel.qml` : chaînage optionnel systématique sur `node?.properties?.[...]` lors de l'hydratation/démontage des nœuds PipeWire.
    - `scripts/spotify-auth.py` : refus des redirections HTTP (`_NoRedirect`) lors de l'échange de jeton et en-têtes de sécurité (`Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'`) sur la page de retour OAuth.
    - Durcissement local hors Git sur `terrier` : `flags = [ ifexists nofail ]` sur `libpipewire-module-pipe-tunnel` (`60-snapcast-fifo.conf`), `mode=read` dans `snapserver.conf` (PipeWire propriétaire unique du FIFO), `is-enabled` + `exit 1` sur timeout ZeroTier + `StartLimitIntervalSec=0` + `PartOf=pipewire.service` + `UMask=0077`/`NoNewPrivileges=yes` dans `snapserver.service`, attente bornée `5 s` du DAC USB dans `snapclient.service`, `StartLimitIntervalSec=0` + `NoNewPrivileges=yes` dans `shairport-sync.service.d/10-multiroom.conf`, `max-clients = 8` et `block-sink-volume`/`block-source-volume` dans `65-tcp-hardening.conf`.
    - `scripts/test-multiroom-handoff.py` : lecture non bloquante `select`+`os.read`, vérification PKCE `code_verifier` S256 et en-têtes OAuth, refus 307 (`auth-8`), vrai maintien de l'erreur token-500 au-delà de `airplayReleaseMs`, et 3 nouveaux scénarios (titre `"Not Available"` + coupure AirPlay en pause possédé, redémarrage réel D-Bus `ShairportSync` + rechargement à chaud XHR/timers actifs, tunnel distant `snapcast.url` ignoré sur portable).
  - **Contrôle média AirPlay 2 depuis la barre / carte média / touches clavier** :
    - Constat : impossible d'arrêter la musique depuis la pilule média lorsque l'iPhone diffuse en AirPlay 2 (`StreamType = "Realtime"`) et que Spotify desktop est désynchronisé/en pause : `shairport-sync 5.0.4` expose `CanPause = true` sur MPRIS alors que `org.gnome.ShairportSync.RemoteControl.Available` vaut `false` (pas de DACP en AirPlay 2) et ignore silencieusement `PlayPause`/`Next`/`Previous`.
    - Correctif : `services/Media.qml` délègue `togglePlaying()`, `next()` et `previous()` sur `org.mpris.MediaPlayer2.ShairportSync` à `MultiroomHandoff.controlAirplay()` et expose `canTogglePlaying`/`canGoNext`/`canGoPrevious` (utilisés par `modules/bar/MediaCard.qml`) ; `services/MultiroomHandoff.qml` pilote Spotify distant via l'API Web (`GET /v1/me/player?additional_types=track,episode`, `PUT /v1/me/player/pause|play`, `POST /v1/me/player/next|previous`, `xhr.send("")` garantissant `Content-Length: 0` anti-411, réessai 401, garde titre/appareil distant), et sur `pause` se replie sur la coupure AirPlay (`_dropAirplay`) en cas de source non-Spotify (`204`/titre différent), d'erreur API ou d'absence de config — sans jamais réarmer la reprise automatique étape 4.
    - Durcissement après revue de code indépendante (`code-reviewer` + `test-engineer`) : file bornée (`_controlQueue`) et déduplication pour les appuis rapides (double `Précédent`/`Suivant` conservés, double `Pause` dédupliqué sans coupure AirPlay, `Pause` prioritaire sur `Suivant`/`Précédent`), tolérance de 5 s sur l'appareil distant vérifié après changement de piste (décalage ~2 s des métadonnées AirPlay 2), blocage de toute commande pendant `dropProc.running`, exposition `canControlAirplay`.
    - Vérifié : `python3 scripts/test-multiroom-handoff.py` (**51/51 PASS** : 8 OAuth/sécurité + 43 scénarios isolés dont `29a`–`29l`, 0 avertissement QML, 0 fuite de jeton), `python3 scripts/test-media.py` (**7/7 PASS**, incluant repli MPRIS hors multiroom), `python3 scripts/test-snapcast.py` (**23/23 PASS**), rechargement à chaud sur le bureau actif (`scripts/desktop.sh pid`, `scripts/ipc.sh handoff status` OK, 0 avertissement QML).

## Multiroom : découplage d'horloge PipeWire pour Snapcast (`Dummy-Driver`) (2026-12-17)

- Constat : coupure nette du son en lecture AirPlay après ~5 min alors que `shairport-sync` et `snapserver` continuaient de tourner (`snapclient` rejetait tous les paquets avec `No chunks available`).
- Cause racine (vérifiée sur le protocole binaire `snapserver` et le code `pipewire_stream.cpp` de `snapcast 0.35.0`) :
  - `SnapcastMultiroom` partageait le pilote du DAC USB (`SMSL`) avec les applications locales (dont Chromium à quantum `512/48000`) ; les xruns/recalculs de graphe faisaient dériver `tvEncodedChunk_` dans le passé (jamais recalé tant que le flux reste `playing`) jusqu'à dépasser `buffer = 160 ms` (`-260 ms` mesuré).
  - En outre, sans maintien actif du nœud, PipeWire suspendait `SnapcastMultiroom` immédiatement à la pause avant `idle_threshold`, figeant `snapserver` en `playing` et faisant repartir la lecture suivante à `-1533 ms` (silence total dès la reprise).
- Correctif sur `terrier` (configs hors Git) :
  - `pipewire/client.conf.d/60-spotify-multiroom.conf` : ajout de `node.group = "pipewire.dummy"` et `node.always-process = true` sur `SnapcastMultiroom` (horloge monotone `clock.system.monotonic` alignée sur `steady_clock` de `snapserver`, isolée du DAC USB et des autres flux ; maintien du flux de silence au repos pour garantir le retour en `idle`).
  - `snapcast/snapserver.conf` : `idle_threshold` ramené de `2000` à `500` ms pour recaler `tvEncodedChunk_` dès ≥ 0,5 s de silence numérique (pause ou changement de piste), sans trafic réseau au repos (`send_silence` inactif).
- Vérifié : bac à sable isolé avec `snapserver 0.35.0` (pause 1,5 s → `idle` atteint → reprise à `-18 ms` au lieu de `-1533 ms`), direct (`SnapcastMultiroom` sur `Dummy-Driver`, 0 xrun, `Bureau` + `Salon` connectés, tunnel distant reconnecté en une fois sans boucle), revues de code indépendantes → **APPROVE** (0 bloquant, 0 important).

## Rappels calendrier Thunderbird dans les notifications (2026-12-15)

- Ta demande : remplacer la fenêtre de rappels Thunderbird (`calendar-alarm-dialog.xhtml`, qui s'ouvrait en tuile plein cadre) par un popup groupé critique et une carte active dans le centre de notifications de `qs-desktop`, avec parité des actions Thunderbird (*Snooze* préréglé ou libre, *Dismiss*, *Details*, lien cliquable, *Snooze all* / *Dismiss all*), percée du mode « ne pas déranger » et repli local persistant au rechargement à chaud.
- Spec et plan : `docs/superpowers/specs/2026-12-15-calendar-reminders-design.md` et `docs/superpowers/plans/2026-12-15-calendar-reminders.md`.
- Commits : `d3480f0` (service + config machine), `218c9be` (popup groupé + carte de la cloche + point d'icône), `4286316` (garde `modelData` null), `eb10ba9` (recalage `clampPosition()`, validation `locationUrl`, validation `RegularExpressionValidator` + `Entrée`).
- Fichiers :
  - `config/Settings.qml`, `hosts/terrier.json`, `hosts/corelabs-laptop.json`, `shell.qml`, `services/Reminders.qml` : option `remindersSocket` (`"mcp-thunderbird.sock"`), singleton abonné dès le démarrage via `Quickshell.Io.Socket` + `SplitParser`, persistance des replis (`PersistentProperties`), `IpcHandler` `reminders` (`state`, `tuckAll`), filtrage `isSafeUrl` sur `locationUrl`.
  - `modules/bar/SnoozePicker.qml`, `modules/bar/RemindersList.qml`, `modules/notifications/NotificationPopups.qml`, `modules/bar/NotificationsPanel.qml`, `modules/bar/Tray.qml` : popup critique groupé (`WlrKeyboardFocus.OnDemand` pendant la saisie du report, clic milieu/droit pour replier), carte active au-dessus de `MediaCard` avec `holdOpen` pendant l'édition et plancher d'historique, point bleu sur la cloche hors « ne pas déranger » ; **0 nouveau jeton dans `Theme.qml`**.
  - `docs/ARCHITECTURE.md` (§ 4, § 6, § 7.2) et `docs/THEME.md` (§ 4).
- Revues indépendantes : revues par tâche + revue finale de la branche complète + vague de correctifs (7/7 constats traités, 0 bloquant/important ouvert).
- Vérifié (bancs Sway isolés sur `eb10ba9`) :
  - `python3 scripts/test-reminders.py` : **PASS** (suites service + UI complètes : isolation leurre, reconnexion, compat `0.11.0`, lignes malformées, repli et rechargement à chaud, déconnexion en vol, réponse d'erreur, `openUrl`, actions groupées, démarrage/rechargement complet, popup et carte de cloche, `Text.PlainText` et sûreté des URLs, percée NPD, `keyboardFocus`, validation/reset/erreur `SnoozePicker`, acquit distant, *Details*, cohabitation clic droit, défilement 720p, **0 avertissement QML**).
  - `python3 scripts/test-notifications.py` : **PASS** (`PASS sway scale 1: geometry, wheel/drag, expansion, keyboard to last row/Escape, 105 native notifications on verified private bus, cap/eviction/clear, reload, preview/seen`).
  - Captures inspectées visuellement : `.shots/reminders-popup.png`, `.shots/reminders-popup-snooze.png`, `.shots/reminders-panel.png`.
- Vérifications manuelles différées :
  - Relance initiale du bureau (`PID 1444553`) et de Thunderbird (`0.12.0`, `PID 1441641`) validée (`lock isLocked` = `true`, `lock isSecure` = `true`, `reminders state` → `{"connected":true,"count":0,"popupCount":0,"tuckedCount":0,"lastError":""}`, poussé jusqu'à `009b261`).
- **Durcissement et performance après 4 tours de revues indépendantes (2026-12-15)** :
  - Commits : `719921f` (chargement paresseux `Loader`, backoff reconnexion `[2, 2, 4, 8, 15, 30]` s, timeout 35 s des actions en vol, `Set`/`Map` sans collision prototype/`"__all__"`, attente `PersistentProperties.onLoaded`, déduplication des instantanés et des clés, tampon borné 2 Mio, fermeture du panneau sur clic `locationUrl`, lots de 200 clés filtrant la lecture seule, borne 5 256 000 min, gouttière constante, hauteur popup 720p/800p incluant le chrome, `windowShown` + `!Session.lockActive`, `location` 1 ligne), `b875f69` (file séquentielle `_bulkQueue` évitant la collision `Semaphore(8)` au-delà de 1 600 rappels, reprise du focus clavier, tampon `_rxParts` en `O(N)`), `7250d07` (interception `Échap` sur `remindersLoader` quand `Dismiss all` focalisé se désactive, simplification `handleChunk`).
  - Convergence des revues : R1 (`4 HIGH`, `12 MEDIUM`) → R2 (`0 CRITICAL/HIGH`, `3 MEDIUM`) → R3 (`0 CRITICAL/HIGH`, `1 MEDIUM`) → R4 (`0 CRITICAL/HIGH/MEDIUM`, approuvé sur `7250d07`).
  - Mesures QML (items/objets) : `NotificationsPanel` fermé `N=0` `125/151 → 58/71`, `N=10` `755/941 → 58/71` (**−92,5 %**, 0 `SnoozePicker`/`RemindersList` chargés) ; `NotificationPopups` `N=0` `73/92 → 7/12`, `N=10` `703/882 → 210/283` (**−67,9 %**). `ScriptModel { objectProp: "key" }` vérifié en direct sur Quickshell 0.3.2 (mises à jour sur place sans perdre la saisie `SnoozePicker` ni le scroll).
  - Vérifié (bancs Sway isolés sur `7250d07`) : `test-reminders.py` (**PASS** service + UI, 0 warning), `test-notifications.py` défaut et `--height 720` (**PASS**), captures régénérées et inspectées dans `.shots/`, `check-publication.py 7250d07 64338a0` OK.
  - En attente : rechargement du bureau `PID 1444553` (actuellement verrouillé, `watchFiles` suspendu — fichiers déjà copiés atomiquement), déploiement Thunderbird `0.12.1`, `git push`, puis test manuel sur un événement à 1–2 min (son, pas de fenêtre Thunderbird, popup + cloche, percée NPD, repli `×` après synchro Owl de 2 min, *Snooze* préréglé/libre, *Details*, *Dismiss*, fenêtre de repli après arrêt de `qs` > 5 s).

## Calendrier : rendez-vous du jour au-dessus et prochains à partir de demain (2026-12-15)

- Ta demande : déplacer les rendez-vous d'aujourd'hui (en cours et à venir uniquement) au-dessus du mois avec l'en-tête `Today`, garder en dessous les trois prochains événements à partir de demain, et remplacer `Tomorrow` par le jour abrégé (plus court, au même format `ddd d` que les jours suivants).
- Changements (aucune nouvelle valeur dans `Theme.qml`, aucune modification de `services/Agenda.qml`, `mcp-thunderbird` ni `deps/`) :
  - `modules/bar/CalendarEventRow.qml` : ligne de rendez-vous extraite dans son propre fichier (évite le blocage des composants en ligne au rechargement à chaud) ; heure seule / `All day` / `Until HH:mm` pour un jour précis, `ddd d` (+ heure hors journée entière) pour les prochains, titre en `Text.PlainText` avec ellipse à la largeur de la grille.
  - `modules/bar/CalendarPanel.qml` : bloc `Today` (`PanelSection`) au-dessus du titre du mois (`Agenda.days[today]` filtré sur `Agenda.end(e) > minutes.date`, `Nothing planned` si vide, masqué tant qu'`Agenda.covers(todayStart)` est faux) ; sous la grille, les 3 prochains commençant à `tomorrowStart` ou après (`Agenda.start(e) >= tomorrowStart`, sans doublonner les événements multi-jours déjà en cours), ou les rendez-vous complets du jour cliqué (la grille reste fixe sous le curseur ; cliquer aujourd'hui permet toujours de voir aussi les rendez-vous terminés) ; filets `1 px` `Theme.panel.borderColor` (comme `AppMenuPanel.qml`) masqués quand la section correspondante est absente.
  - `docs/THEME.md` § 3 et `docs/ARCHITECTURE.md` § 7.17 mis à jour.
- Vérifié :
  - banc Sway headless isolé (`QS_TEST=1`, faux `agendaCommand`) : **14/14 PASS** (sans agenda, jeu complet avec passés masqués / en cours / à venir / multi-jours / nuit à cheval / HTML brut / troncature / plafond à 3 / `ddd d` sans `Tomorrow`, sélection futur / lendemain / aujourd'hui / vide sans saut de grille `gridY=223`, changement de mois, journée vide, absence de prochains sans filet orphelin, fermeture, fenêtre d'agenda périmée masquée, mode aperçu, bornes minuit et événement commencé la veille) + test de rechargement à chaud depuis l'ancienne version (`Configuration Loaded`, `frameW=310`, `dividers=2`) ; **0** nouvel avertissement QML (seuls les avertissements préexistants Qt 6.12.1, PipeWire et portail sur bus privé) ; captures vérifiées dans `.shots/cal-today/`.
  - `python3 scripts/test-bar.py` : échec préexistant identique avant et après modification (`width == 1480`, `level == 2` au lieu de `1`, hors périmètre calendrier).
  - bureau réel (Hyprland sur `DP-8`) rechargé à chaud au même PID (`491204`) sans aucun `WARN`/`ERROR`, IPC actif (`lock isLocked`, `outputs blocks`).
- **Validé à la main par toi (2026-12-15)** : OK.

## Multiroom : AirPlay 2 (iPhone) et correctif du tunnel PipeWire (2026-12-14)

- **AirPlay 2 vers `SnapcastMultiroom` (`terrier`, configs hors Git)** :
  - Installation des paquets officiels `shairport-sync` et `nqptp` (documentés dans `deps/optional.txt` et `deps/README.md`, non installés par `install.sh`).
  - `shairport-sync.conf` : nom `Multiroom`, sortie PipeWire native (`48000` Hz, `S16_LE`, 2 canaux, sans rééchantillonnage) vers `SnapcastMultiroom`, annonce Avahi sur l'interface locale, port dédié, interpolation `vernier` (évite le crash `SIGSEGV` de `libsoxr` à l'arrêt rapide), courbe de volume calibrée (`volume_range_db = 40`, `volume_control_profile = "dasl_tapered"`), MPRIS/D-Bus de session actif sans FIFO `/tmp` (`metadata.enabled = "no"`, cache pochettes `0700`).
  - Drop-ins systemd `shairport-sync.service.d/10-multiroom.conf` (attente bornée `avahi-daemon` + `nqptp`, `Wants`/`After`/`PartOf` avec `pipewire`/`snapserver`) et `/etc/systemd/system/nqptp.service.d/10-restart.conf` (`Restart=on-failure`) ; `60-spotify-multiroom.conf` épingle `AirPlayMultiroom` sur `SnapcastMultiroom` (`node.dont-fallback`, `node.dont-move`, `state.restore-props = false`).
  - `services/Media.qml` : masque `org.mpris.MediaPlayer2.ShairportSync` tant qu'il est `Stopped` et purge `selected`/`recent` dans `onPlayersChanged`. Nouveau banc isolé `scripts/test-media.py` (bus D-Bus privé + Sway headless, **6/6 PASS**, 0 avertissement QML).
- **Correctif de la réapparition intermittente du tunnel PipeWire distant (`terrier`, configs hors Git)** :
  - Cause racine identifiée par analyse du trafic et du binaire `libpipewire-module-pulse-tunnel.so` (bug amont PipeWire 1.6.12) : si un flux échoue (`PA_STREAM_FAILED`) alors que le contexte reste `PA_CONTEXT_READY` (par exemple lors d'un redémarrage de `snapserver` où `SnapcastMultiroom` disparaît), `cleanup_streams()` appelle `pa_context_disconnect()` sans poser le drapeau d'arrêt, ce qui déclenche `PA_CONTEXT_TERMINATED` et réarme en boucle infinie le minuteur de reconnexion toutes les 5 s.
  - Second bug découvert et corrigé dans `65-tcp-hardening.conf` : `pulse.rules` doit correspondre sur `pipewire.client.access = "restricted"` (et non `pipewire.access`), rendant effectifs `block-record-stream` (vérifié même avec usurpation `PULSE_PROP`) et `node.dont-fallback`/`node.dont-move`.
  - Contournement serveur dans `pipewire-pulse-multiroom.{socket,service}` et `snapserver.service` : `BindsTo=snapserver.service` + `After=snapserver.service` (`DefaultDependencies=no`, `WantedBy=snapserver.service` sur `.socket`) et `ExecStartPre` attendant l'apparition de `SnapcastMultiroom` avant le lancement de `systemd-socket-proxyd` — tout arrêt, redémarrage ou crash (`SIGKILL`) de `snapserver` coupe immédiatement la connexion TCP (`PA_CONTEXT_FAILED`), empêchant définitivement la boucle infinie.
- **Revue de code indépendante en boucle (`code-reviewer`, contexte frais, 4 passes)** :
  - Passes 1–3 : `volume_range_db`/`dasl_tapered`, `ExecStartPre` borné + `nqptp` `Restart=on-failure`, purge `selected`/`recent`, TOCTOU `WAYLAND_DISPLAY` dans `test-media.py`, `BindsTo=snapserver.service` couvrant aussi `SIGKILL`, entrée `test-media.py` dans `deps/README.md`.
  - **Passe 4 : `APPROVE`** (0 bloquant, 0 important, 0 mineur).
- **Vérifié** : `python3 scripts/test-media.py` (**6/6 PASS**), `python3 scripts/test-snapcast.py` (**23/23 PASS**), `python3 scripts/test-audio.py` (**PASS**), `python3 scripts/test-install.py` (**0 échec**), `systemd-analyze --user verify` (0 erreur), preuves en bac à sable isolé (`block-record-stream` anti-usurpation, prévention de la boucle de reconnexion et propagation `SIGKILL` `BindsTo=`), tunnel distant stable sans déconnexion, bureau réel vivant (`scripts/desktop.sh pid`).

## Panneau audio : fiabilisation multiroom Snapcast et audit en 5 passes (2026-12-14)

- Constat initial : la pièce locale `Bureau` apparaissait `Offline` alors que son DAC matériel était actif. Cause : `snapclient.service` déclarait `PartOf=snapserver.service` sans réciproque dans `snapserver.service`, laissant le client mort après un `stop` + `start` du serveur.
- Revue de code indépendante en boucle (`code-reviewer`, contexte frais, **5 passes** couvrant les unités systemd utilisateur, les configs PipeWire/WirePlumber/Snapcast et le code QML) jusqu'à **APPROVE** (0 bloquant, 0 important, 0 mineur) :
  - **Configs locales `terrier` (hors Git)** :
    - `snapserver.service` : `Wants=snapclient.service` (conserve l'arrêt manuel de `snapclient`, relance propre sur `stop` + `start` / `restart`), suppression du chargement `pactl` à chaud ;
    - `pipewire-pulse.conf.d/65-tcp-hardening.conf` + `pipewire-pulse-multiroom.{socket,service}` : socket Unix local dédié (`client.access = "restricted"`, non usurpable via `PULSE_PROP`), `pulse.allow-module-loading = false`, `quirks = [ block-record-stream ]`, épinglage `target.object = "SnapcastMultiroom"` (`node.dont-fallback`, `node.dont-move`), relayé par `systemd-socket-proxyd` sur socket `FreeBind=yes` (supprime la course au démarrage à froid avec le tunnel privé) ;
    - `wireplumber.conf.d/65-tcp-multiroom-access.conf` : filtrage sur `pipewire.access = "restricted"` masquant `Audio/Source`, `Audio/Duplex`, `Video/`, tous les flux locaux (`~^Stream/`) et tous les sinks hors `SnapcastMultiroom`, tout en gardant `rx` sur les flux de lecture restreints (`Stream/Output/Audio` + `pipewire.client.access = "restricted"`) ;
    - `pipewire/client.conf.d/60-spotify-multiroom.conf` : remplacement de `node.dont-reconnect = true` par `node.linger = true` + `state.restore-props = false` sur `Snapclient` (reconnexion à chaud au retour du DAC sans jamais reboucler sur `Multiroom`).
  - **Code Quickshell (`services/Snapcast.qml`, `modules/bar/AudioPanel.qml`)** :
    - `AudioPanel.qml` : prédicat unifié `isSnapclientStream` (incluant `node.name === "Snapcast"`) excluant `Snapclient` de `Applications` (`appStreams`) ; masquage réactif des tunnels PipeWire distants tant qu'ils sont au repos (`pulse.corked`, détection indépendante de la locale) avec restauration du focus clavier (`onAppStreamsChanged`) ; minuteur de sondage maintenu actif sur perte temporaire de connexion (`2 s` / `5 s`) pour reprise automatique ; volume effectif `sinkVol × snapPercent` évitant tout saut brutal à la baisse ou au démutage (y compris `snapPercent === 0`) avec repli atomique sur le DAC et restauration `prevVol` en cas d'échec ou d'annulation RPC.
    - `Snapcast.qml` : `setClientVolume` atomique avec file de callbacks honorée sur succès, échec, fusion `_queued`, expiration watchdog et changement d'URL (`_cancelAll(true)`) ; gestion `groupId`/`groupMuted` et `unmuteGroupFor` (mute tous les autres pairs du groupe, y compris hors ligne, et n'envoie `Group.SetMute(false)` qu'après confirmation `ok` de tous, y compris sur double-clic concurrent) ; relance `refresh()` si `rev !== _statusRev` pour ne jamais avaler un rollback concurrent ; ordre anti-réentrance dans `_sendVolume`.
- Vérifié : `python3 scripts/test-snapcast.py` (**23/23 PASS**, 0 avertissement QML — watchdogs réellement bloqués sur `threading.Event`, double-clic groupe partagé, pair hors ligne, rollback `prevVol` sur changement d'URL, reprise automatique par minuteur, exclusion `Applications`, visibilité réactive `cork → uncork → recork` + focus clavier des tunnels PipeWire), `python3 scripts/test-audio.py` (**PASS**), tests en direct d'usurpation `PULSE_PROP` / `load-module` / `parec` (tous refusés) et lecture `paplay` + tunnel stable sans déconnexion, bureau réel vivant au même PID (`scripts/desktop.sh pid`), et revues `code-reviewer` → **APPROVE**.

## Web apps Office : import automatique depuis « Ouvrir avec » (2026-12-14)

- Ta demande : remplacer la routine manuelle (`Upload`, `Ctrl+L`, `Ctrl+V`, `Entrée`) lors d'un « Ouvrir avec → Powerpoint / Word / Excel » par un import automatique dans Microsoft 365 Online (zéro clic, zéro sélecteur GTK).
- Spec et plan : `docs/superpowers/specs/2026-12-14-office-auto-upload-design.md` et `docs/superpowers/plans/2026-12-14-office-auto-upload.md`.
- Constat vérifié avant implémentation (copies jetables de profils, requêtes d'upload bloquées) : `powerpoint.cloud.microsoft`, `word.cloud.microsoft` et `excel.cloud.microsoft` partagent le même mécanisme (`button[data-testid="0301"]` → `<input type="file">` ajouté à `document.body` → `dispatchEvent(new MouseEvent("click"))` → `PUT https://graph.microsoft.com/v1.0/me/drive/root:/<nom>:/content` sur `change`).
- Implémentation (zéro nouveau paquet, zéro démon, zéro port réseau, zéro QML, aucun changement des `.desktop` ni d'`install.sh`) :
  - `dotfiles/webapps/office_queue.py` : file FIFO privée par profil dans `$XDG_RUNTIME_DIR/qs-desktop/office-upload/` (`0700`/`0600`, écriture et prise atomiques, TTL `120 s` en attente / `300 s` pris, plafond `250 Mio`, vérification `O_NOFOLLOW` + UID + mode `0700` en écriture comme en lecture, extraction `/proc` du dernier `--user-data-dir` avec espaces et arrêt sur `--` / Chromium principal).
  - `dotfiles/webapps/open-file` : relais Python conservant `open-file [%f] -- <commande>` ; chemin nominal silencieux (n'écrase plus le presse-papiers), repli `wl-copy` + `notify-send --` si `> 250 Mio` ou file indisponible, `execvp` garanti même sur entrée malformée.
  - `dotfiles/webapps/open-link` : conserve le routage `{ "url": … }` et ajoute `peek_upload` (non destructif pour survivre aux redirections SSO), `claim_upload` (flux par blocs de 512 Kio sous la limite 1 Mio de Chromium, `O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC` + `fstat` + écriture brute sans bruit `BrokenPipeError`), `complete_upload` et `fallback_upload` (sans jamais accepter de chemin depuis JS).
  - `dotfiles/webapps/open-links/` (`manifest.json`, `background.js`, `upload.js`) : permissions et script de contenu strictement limités à `{powerpoint,word,excel}.cloud.microsoft/*`, garde ponctuel `world: "MAIN"` (jeton privé en fermeture, restauration immédiate des prototypes, prise en charge des `<input>` détachés / Shadow DOM via `composedPath()`), boucle FIFO en cas d'onglets concurrents, et repli 1 clic armé 2 min + copie/notification si le bouton d'import est introuvable au bout de 15 s.
  - Mise à niveau des profils existants (`refresh_stale_service_worker` dans `office_queue.py`, appelé par `open-file`) : sur un profil déjà existant chargé via `--load-extension`, Chromium conserve en cache l'ancien service worker `1.0` tant que le chemin de l'extension ne change pas (constaté au premier essai réel) ; si le profil est arrêté (aucun `SingletonLock` vivant) et que `service_worker_registration_info.version != manifest.version`, seul `Default/Service Worker` est purgé une fois (cookies et session Microsoft 365 intacts).
- Documentation mise à jour : `docs/ARCHITECTURE.md` § 7.10 et `deps/README.md`.
- Revue de code indépendante en boucle (`code-reviewer`, contexte frais, 3 passes) :
  - **Passe 1** : 1 bloquant (deux fichiers ouverts coup sur coup pouvaient laisser le second bloqué sur `claim=none`), 9 importants (TOCTOU FIFO sans `O_NONBLOCK`, `BrokenPipeError`, regex de libellé non ancrée + `aria-label` + observer d'attributs, `notify-send --` + `wl-copy` détaché, résilience `open-file`, vérification de propriété `/tmp`, dernier `--user-data-dir` `/proc`, notification d'erreur `claim`, jeton privé + `<input>` détaché), 6 mineurs — tous reproduits en tests rouge → vert (`e862940`).
  - **Passe 2** : 1 bloquant (vérification de propriété/non-lien manquante côté lecture `create=False`), 1 important (`OSError` sur parcours de file), 5 mineurs (dont `BrokenPipeError` sur petits blocs `<= 8 Kio` et garde `isVisibleEnabled`) — tous reproduits en tests rouge → vert (`c766e14`).
  - **Passe 3** : **APPROVE** — 0 bloquant, 0 important, 0 mineur (2 remarques négligeables seulement).
- Vérifié :
  - `python3 scripts/test-office-upload.py -v` : **28/28 PASS** (file FIFO, isolation de profil, liens symboliques/`0777`, FIFO/symlink TOCTOU, `BrokenPipeError` gros et petits blocs, `PYTHONSAFEPATH=1`, garde `refresh_stale_service_worker` avec `SingletonLock`/liens, et 7 tests bout en bout dans un Chromium isolé avec `--load-extension` : import 1,2 Mio fragmenté, mise à niveau d'un profil ayant mis en cache `v1.0`, onglets concurrents, bouton leurre `Charger plus` + `aria-label` + `<input>` détaché, redirection SSO, repli 1 clic, inactif si file vide ; essai complémentaire 80 Mio vérifié en 1,93 s bit à bit) ;
  - `python3 scripts/test-install.py` (**0 échec**), `python3 scripts/test-monitor.py` (**PASS**), `python3 scripts/test-browser-links.py` (**PASS**), bureau réel vivant (`scripts/desktop.sh pid`).
- **Validé à la main par toi (2026-12-14)** : OK sur PowerPoint (fichier `.pptx` ~79 Mo depuis un partage SMB GVFS, import automatique sans dialogue GTK ni `Ctrl+L`/`Ctrl+V`). Reste à vérifier à l'occasion sur Word et Excel.

## Supervision bureau : nettoyage des proxys et variables d'agents éphémères (2026-12-14)

- Cause : une relance de `scripts/dev.sh` depuis un bac à sable d'agent transmettait son proxy HTTP/HTTPS local éphémère (et `ANTIGRAVITY_*`) à `qs -c desktop`, puis à toute application lancée depuis le bureau, coupant leurs connexions HTTPS dès la fermeture de la session appelante.
- Correctif : `prepare()` dans `scripts/desktop.sh` retire désormais `http_proxy`, `https_proxy`, `ftp_proxy`, `all_proxy`, `no_proxy` (et variantes majuscules), `CLAUDECODE`, `ANTIGRAVITY_*` et `CLAUDE_CODE_*`, tout en conservant l'environnement de session (`WAYLAND_DISPLAY`, `XDG_CURRENT_DESKTOP`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR`).
- Vérifié : `bash -n scripts/desktop.sh`, `scripts/test-desktop-env.py` (**2/2 OK**, rouge avant correctif puis vert sur bus D-Bus privé), `scripts/test-idle-inhibit.py` (**PASS**), bureau réel vivant (`scripts/desktop.sh pid`).

## Barre : espacements batterie/luminosité et horloge (2026-12-13)

- Ta demande : corriger l'écart excessif entre l'icône de batterie et l'icône suivante dans la pilule de droite (19 px mesurés contre 7–11 px entre les icônes du tray) et celui entre le glyphe de l'horloge et l'heure (24 px sur `17:31`, contre 8 px entre le calendrier et `Sun-13`).
- Causes identifiées :
  1. `BatteryModule.qml` et `Backlight.qml` appliquaient `2 * Theme.bar.modulePadding` (10 px des deux côtés), s'ajoutant aux `6 px` de `trayPadding` à gauche de `Tray.qml` (16 px de padding, 20 px entre luminosité et batterie capot ouvert), alors que `SettingsButton.qml` n'a pas de padding gauche (`x: 0`).
  2. `Clock.qml` réservait `WidthTexts.times` (`" 00:00"`, 81 px en Inter proportionnel) avec alignement à droite dans `InfoModule.qml`, rejetant 15 à 24 px de blanc à gauche devant les heures à chiffres étroits (`17:31`, `11:11`).
- Correctifs (zéro nouvelle valeur dans `Theme.qml`, choix chiffres tabulaires `tnum` validé par toi) :
  - `modules/bar/BatteryModule.qml` & `modules/bar/Backlight.qml` : liaisons `leading` / `trailing` déjà fournies par `Bar.qml` (`leftPadding: leading ? Theme.bar.modulePadding : Theme.bar.traySpacing`, `rightPadding: trailing ? Theme.bar.modulePadding : 0`, icône placée à `x: root.leftPadding`).
  - `modules/bar/InfoModule.qml`, `modules/bar/Clock.qml`, `services/WidthTexts.qml` : prise en charge de `font.features` par segment (`{ "tnum": 1 }` sur l'heure), retrait de `WidthTexts.times` devenu inutile (`docs/THEME.md` § 3 mis à jour).
- Vérifié :
  - banc Sway headless isolé : `00:00`, `11:11`, `17:31`, `23:59` tous à largeur fixe `250 px` et écart horloge → heure de `8–9 px` (identique au calendrier `9 px`) ; pilule droite capot fermé/ouvert, sur secteur et en décharge (`battery → shield` ramené de 19 px à `9 px` sur secteur / `13 px` en décharge, `backlight → battery` à `7–9 px`, bureau sans batterie inchangé) ; démarrage complet sans aucun `WARN scene:` ;
  - `python3 scripts/test-battery.py` PASS, `python3 scripts/test-brightness.py` PASS ;
  - bureau réel (Hyprland sur `DP-8`) rechargé à chaud au même PID (`186483`) sans nouvel avertissement QML ; captures avant/après (`.shots/spacing-before-bar-crop.png`, `.shots/spacing-after-bar-crop.png`) confirmant l'alignement (`17:43` : 18 px → `9 px`, batterie → bouclier : 19 px → `9 px`).
- À tester à la main : vérifier l'espacement luminosité → batterie → tray capot ouvert sur le laptop.

## Panneau audio : contrôle multiroom Snapcast (2026-12-13)

- Ta demande : lecture Spotify synchronisée sur deux pièces Linux via Snapcast + capture PipeWire native, avec contrôle intégré dans le panneau audio seul (`AudioPanel.qml`) ; code minimal, revue de code en boucle jusqu'au négligeable et captures vérifiées.
- `services/Snapcast.qml` (singleton, `XMLHttpRequest` natif vers `http://127.0.0.1:1780/jsonrpc`, aucun script ni processus externe) :
  - interrogé uniquement panneau audio ouvert (toutes les 2 s si disponible) ; absent (ex. laptop) → `available` reste faux et la section se masque totalement sans minuteur ni trafic de fond ;
  - coalescing par client des glissements de curseur (`_inFlight` / `_queued`), garde de révision `_statusRev` contre le retour en arrière d'un `GetStatus` concurrent, reprise `_refreshPending` après erreur `SetVolume`, dictionnaires `Object.create(null)` sans collision de prototype, diff `_sameClients` / `clientIds` (zéro recréation de délégué ni churn `byId` au repos), watchdog monotone > 3 s et abandon propre des requêtes dans `Component.onDestruction` ;
  - isolé sous `QS_TEST=1` (sauf `QS_SNAPCAST_URL` pour le banc).
- `modules/bar/AudioPanel.qml` & `modules/bar/StatusIcon.qml` :
  - section `Multiroom` (ou `Multiroom · Playing`) dans une `PanelCard` utilisant uniquement les composants et jetons de `Theme.qml` (`Theme.audio.speakersIcon`, `StatusIcon` avec `borderColor` optionnel harmonisé sur `Theme.panel.card`, `PanelSwitch`, `VolumeSlider`, `PercentLabel`) ;
  - pièce muette : nom passé de `green` à `text`, bascule coupée, pourcentage atténué, curseur opaque sans artefact de transparence ni saut de hauteur ; pièce hors ligne : pastille grise, libellé `Offline`, bascule et curseur masqués, focus clavier rendu au cadre (`restoreFocus`).
- Documentation : `deps/README.md` (optionnel `snapcast` AUR, hors `install.sh`), `docs/ARCHITECTURE.md` (table des services).
- Revue de code en boucle (`code-reviewer` indépendant, 3 passes) :
  - **Passe 1** : 2 bloquants (callbacks périmés après `abort` du watchdog, course `GetStatus`/`SetVolume`), 5 importants (`_refreshPending`, `Component.onDestruction`, ordre d'enregistrement `_statusXhr`, perte de focus clavier hors ligne, `Theme.audio.speakersIcon`), 6 mineurs (interrupteur masqué hors ligne, validation JSON-RPC stricte, normalisation d'ID, zéro churn `byId`, `Text.PlainText`) — reproduits sur banc en contre-épreuve (5/5 échecs reproduits) puis corrigés ; rejet documenté du seul constat #8 (curseur opaque au mute, cohérent avec `VolumeLine.qml` et sans chevauchement alpha dans le bouton).
  - **Passe 2** : 0 bloquant, 0 important, 1 mineur (`Object.create(null)` pour `__proto__` / `toString`) + 2 négligeables → corrigés et vérifiés.
  - **Passe 3** : **APPROVE** — 0 bloquant, 0 important, 0 mineur (2 remarques négligeables seulement).
- Vérifié : `scripts/test-snapcast.py --shots .shots` **12/12 PASS** sur banc Sway headless (0 avertissement QML ; captures `.shots/snapcast-{playing,muted,offline,unavailable}.png`), bureau réel rechargé au même PID sans avertissement nouveau ; `snapserver` (service utilisateur, capture PipeWire native `48000:16:2`, lié uniquement sur loopback + tunnel privé, mDNS désactivé) et les deux clients `snapclient` vérifiés bout en bout en lecture réelle Spotify (`Spotify` → sink Snapcast → deux DACs actifs en parallèle) ; `librespot` retiré (inutile).
- Correctifs après essai réel (2026-12-13) :
  - **Carte Multiroom qui disparaissait/réapparaissait** : `snapserver 0.35` renvoie parfois un `HTTP 200` vide (`Content-Length: 0`) sur une connexion HTTP/1.1 keep-alive réutilisée par Qt (`QQmlXMLHttpRequest` interdit l'en-tête `Connection: close`) ; reproduit sur `127.0.0.1:1780` (3/40 requêtes) puis corrigé dans `services/Snapcast.qml` par un unique nouvel essai transparent sur `HTTP 200` vide (40/40 OK, 0 échec ; contre-épreuve `13-retry-empty-http-200` dans `scripts/test-snapcast.py`, 13/13 PASS).
  - **Écho infini lors du choix de la sortie `Multiroom`** : `snapclient` suivait la sortie par défaut et réinjectait son flux dans `Multiroom` (+1 s par boucle) ; épinglé sur le DAC matériel avec `node.dont-reconnect = true` (vérifié en basculant la sortie par défaut sur `Multiroom` : aucune boucle, son sur les deux DACs).
  - **Affichage conditionnel et liaison 1:1 de la pièce locale** :
    - la section `Multiroom` et le sondage HTTP 2 s ne s'activent plus que lorsque la sortie PipeWire par défaut est la sortie `Snapcast` (`multiroomActive`), gardant le panneau compact hors multiroom et sans requête réseau ;
    - la pièce locale (détectée par `host.ip` loopback IPv4/IPv6 dans `Snapcast.qml`) pilote directement le volume et le muet de sa sortie matérielle PipeWire cible (`localSnapSink` dans `AudioPanel.qml`, détectée par `target.object` du flux `Snapclient`), avec réinitialisation Snapcast à 100 % / démuté sur action utilisateur : même volume exact entre le DAC local et la pièce locale, aucun saut au changement de sortie et aucune double atténuation ;
    - revue de code (`code-reviewer`, 2 passes) → **APPROVE** (0 bloquant, 0 important, 0 mineur) ; `scripts/test-snapcast.py` (PipeWire + WirePlumber + Sway isolés) : **19/19 PASS**, `scripts/test-audio.py` : **PASS**, bureau réel rechargé sans avertissement QML.
  - **Latence multiroom réduite** : balayage systématique du `buffer` Snapcast en `pcm` sans perte (`48000:16:2`, identique bit pour bit au FLAC sans bloc d'encodage ~85 ms) + ALSA direct `buffer_time=40 ms` côté client distant → plancher mesuré ~80 ms, réglé à `160 ms` (marge ×2, vérifié 25 s en continu : 0 décrochage sur les deux machines).
  - **Sortie `Multiroom` sur le laptop (tunnel PipeWire natif sur réseau privé)** :
    - `terrier` expose `module-native-protocol-tcp` uniquement sur son IP de tunnel privé (chargé/déchargé de façon idempotente par `snapserver.service`, vérifié avec `systemd-analyze --user verify`) ;
    - le laptop crée dynamiquement une sortie `Multiroom` via `libpipewire-module-pulse-tunnel` (`reconnect.interval.ms = 5000`, `priority.session = 0`, `application.name = "Snapcast"`, `snapcast.url` en propriété du sink) : apparaît automatiquement sur le réseau privé, disparaît hors réseau, zéro son sur les enceintes du laptop, flux vérifié bout en bout vers les deux DACs à 160 ms sans décrochage ;
    - `services/Snapcast.qml` & `modules/bar/AudioPanel.qml` : prise en charge de `snapcast.url` (validation stricte HTTP(S) côté service, fail-closed si invalide, isolation `QS_TEST=1` préservée, `_isLocalServer` empêchant de confondre un client loopback distant avec la pièce locale, anti-flash `multiroomVisible`) ; revue de code 2 passes + `scripts/test-snapcast.py` **20/20 PASS** (0 avertissement QML).
- À tester à la main : sur le laptop (après `git pull`), sélectionner `Multiroom` dans le panneau audio pour envoyer Spotify vers les deux pièces et vérifier les curseurs `Bureau` et `Salon`.

## Vue d'ensemble : pastilles carrées arrondies et fermeture de fenêtres (2026-12-13)

- Ta demande : passer les pastilles de glyphes d'espaces de la vue d'ensemble (`Super`) en carrés aux coins arrondis (`8 px`, `0 px` sous Sway) et permettre de fermer des fenêtres depuis cet écran (bouton croix visible uniquement sur la fenêtre survolée/sélectionnée, variante A « Jumeau niché » choisie sur maquette, + clic molette).
- Spec et plan : `docs/superpowers/specs/2026-12-13-overview-badges-and-close-design.md` et `docs/superpowers/plans/2026-12-13-overview-badges-and-close.md`.
- `config/Theme.qml` (`Theme.overview`) & `docs/THEME.md` § 5b : jetons dérivés strictement de valeurs existantes (`badgeRadius: windowRadius` = `8 px` / `0 px` sous Sway, `closeGlyphPx: panel.smallFontSize` = `16 px`, `closeSize: closeGlyphPx + 2 * (iconPadding + badgeBorderWidth)` = `30 px`, `closeHoverBackground: panel.warning`, `closeHoverText: module.highlightText`), aucune valeur inventée.
- `services/Windows.qml` (`closeWindow(w)`) : fermeture propre sans changer le focus ni fermer la vue (`hl.dsp.window.close` avec `hyprlandNoAnim` sur la fenêtre fermée et ses voisines du même espace sous Hyprland ; `[con_id=…] kill` sous Sway).
- `modules/overview/OverviewWindow.qml`, `WindowThumb.qml`, `Overview.qml` :
  - Pastilles d'espaces (`workspaceBadges`) au rayon `Theme.overview.badgeRadius` (`8 px` / `0 px` sous Sway).
  - Bouton croix `30 × 30 px` niché en haut à droite de la miniature sélectionnée (`12 px` fenêtre seule, `8 px` si plusieurs, borné sur miniature très petite ; `Theme.icon.close` centré sur sa boîte d'encre via `TextMetrics` ; fond `crust` + bord `overlay1` au repos, bascule `red` / glyphe `mantle` au survol direct ; masqué pendant un glisser-déposer et sur les fenêtres cachées `hidden`).
  - Clic molette (`Qt.MiddleButton`) sur la fenêtre ou son icône d'application ; `MouseArea` tampon absorbant les autres boutons / appuis imbriqués ; recalage de `hoverFrom` à la position du clic de fermeture et vidage de `selectedId` à la disparition (évite qu'une fenêtre voisine qui s'agrandit sous le pointeur immobile n'hérite de la sélection) ; invalidation de `frozenNumber` sous Sway si la fenêtre fermée était sur l'espace figé.
- Revue indépendante (`code-reviewer`, contexte frais) : 4 points traités et vérifiés par test (`!entry.window.hidden` sur `closeVisible` contre toute croix fantôme sous onglet/plein écran Sway, garde complète sur les appuis imbriqués molette+gauche avec `mouse.buttons === Qt.NoButton` et absorption des boutons secondaires, lecture directe du `radius` rendu de `workspaceBadges` dans `Overview.rects()`, tests fenêtre seule `12 px`, onglet caché et appui imbriqué).
- Vérifié :
  - `scripts/test-overview.py sway` (**78/78 PASS**, 0 nouvel avertissement QML) ;
  - `scripts/test-overview.py hyprland` (**85/85 PASS**, 0 coupure screencopy avec animations activées, 0 nouvel avertissement QML) ;
  - captures banc Sway & Hyprland (`overview-*-open.png`, `overview-*-close-hover.png`) et bureau réel Hyprland rechargé à chaud au même PID sans avertissement (`badgeRadius: 8`, `closeButtons: 1`, `missingPreviews: []`, capture `.shots/overview-badges-close-real.png`).
- À tester à la main : `Super` puis fermeture d'une fenêtre au bouton croix (survol rouge + clic) et au clic molette sur le vrai bureau.

## Vue d'ensemble : mosaïque adaptative par écran (2026-12-13)

- Ta demande : sur un écran seul (laptop ou dock capot fermé), l'empilement strict d'une colonne par écran écrasait les 9 espaces en une ligne verticale de ~90 px de haut ; passer en mosaïque qui optimise l'espace tout en gardant les 9 espaces affichés, remplis **par colonnes** (`1 4 7 / 2 5 8 / 3 6 9`).
- Spec et plan : `docs/superpowers/specs/2026-12-13-overview-mosaic-design.md` et `docs/superpowers/plans/2026-12-13-overview-mosaic.md`.
- `modules/overview/OverviewWindow.qml` (`canonicalGrids`, `layout`) :
  - Tout écran portant 1 à 3 espaces conserve 1 colonne (`terrier` 3/3/3 et configs 4+ écrans inchangés au pixel près).
  - Tout écran portant ≥ 4 espaces énumère ses grilles canoniques sans colonne vide (`cols = ceil(k / r)`) et retient la combinaison qui maximise l'échelle globale `s` (départage à `1e-6` sur le plus petit nombre total de sous-colonnes) : 1 écran (9) → **3×3**, laptop 2 écrans `6 / 3` → **2×3 + 1×3**, 2 écrans asymétriques `5 / 4` → **2×3 + 1×4** ou **2×3 + 2×2** selon les proportions.
  - Remplissage par colonnes (`col = floor(j / r)`, `row = j % r`), écarts existants de `Theme.qml` (`workspaceGap` 24 px intra-écran H/V, `columnGap` 40 px entre écrans, aucune nouvelle valeur de thème), en-têtes `LEFT`/`RIGHT` centrés sur toute la largeur du groupe, mosaïque et en-têtes centrés verticalement dans la zone utile.
- `modules/overview/Overview.qml` (`rects()`) : ajout de `headerY` et `columns` pour la vérification automatisée ; `docs/THEME.md` § 5b mis à jour.
- Revue indépendante (`code-reviewer`, contexte frais) : 3 points importants reproduits puis corrigés (un écran actif à 0 espace n'est plus compté dans `layout`, évitant une colonne fantôme et un rétrécissement de 12 % ; assertion du cas `k = 0` renforcée sur `workspace_output`, `len(columns) == 1` et hauteur pleine échelle `> 360 px` ; centrage vertical de `headerY > 120` et largeur d'en-tête `Center` vérifiés sur le cas `2/4/3` limité en largeur).
- Vérifié :
  - `scripts/test-overview.py sway` (**63/63 PASS**, 0 nouvel avertissement) : 3 écrans `3/3/3` inchangés, déplacement `2/4/3` en `2×2`, 2 écrans `6/3` en `2×3 + 1×3`, écran secondaire à 0 espace sans `NaN`, 1 écran `1920×1200` en `3×3` + glisser-déposer entre colonnes, captures vérifiées ;
  - `scripts/test-overview.py hyprland` (**69/69 PASS**, 0 nouvel avertissement) : 2 écrans `3440×1440@1 + 2560×1440@1.5` (`5/4`) en `2×3 + 1×4` avec départage `totalCols` et en-tête `LEFT` centré, capture vérifiée ;
  - bureau réel (Hyprland sur `DP-8` 1920×1200, 1 écran) rechargé à chaud au même PID sans avertissement (`543 × 321 px` par miniature au lieu de `154 × 91 px`, `missingPreviews: []`, capture `.shots/overview-mosaic-real.png`).
- À tester à la main : Super sur 1 écran (laptop seul / dock capot fermé) et en 2 écrans capot ouvert (`6 / 3`), navigation clavier (`Tab`, flèches) et glisser-déposer entre colonnes.

## Luminosité masquée quand la dalle interne est désactivée / capot fermé (2026-12-13)

- Ta demande : sur le laptop branché au dock capot fermé, ne pas afficher l'indicateur de luminosité de la dalle interne dans la barre.
- `services/Brightness.qml` : lors de la découverte du rétroéclairage dans `/sys/class/backlight/*`, lecture du lien symbolique `device` pour en extraire le connecteur DRM (`card1-eDP-1` → `eDP-1`). Tant que ce connecteur est connu, `panelActive` suit réactivement sa présence dans `Quickshell.screens` (sans démon ni sonde supplémentaire ; repli sur `true` pour un rétroéclairage non-DRM). Quand la dalle est désactivée (capot fermé sous Sway et Hyprland), `Brightness.available` passe à `false` :
  - l'icône `Backlight.qml` dans la barre et le curseur luminosité de `SettingsPanel.qml` se masquent aussitôt ;
  - le minuteur sysfs (1 s) s'arrête et `currentFile` est relu dès la réouverture ;
  - les appels IPC `brightness up|down` restent sans effet (aucun OSD, aucune écriture `brightnessctl`) et une écriture en attente est annulée.
  - La veille DPMS (`output … power off`) laisse l'écran dans `Quickshell.screens`, donc n'altère pas l'affichage.
- Vérifié :
  - `python3 scripts/test-brightness.py` PASS (quantifications 10000/64/16 + repli lien PCI non-DRM, absence de rétroéclairage, et nouveau banc Sway headless : démarrage capot fermé sans scintillement ni OSD, réouverture avec relecture sysfs immédiate, veille DPMS conservée, annulation d'une écriture en cours à la fermeture) ;
  - banc Sway headless complet (`shell.qml`) : captures barre fermée / ouverte / refermée conformes, aucun nouvel avertissement QML ;
  - bureau réel (Hyprland, capot fermé sur `DP-8`) rechargé à chaud au même PID sans avertissement (`Brightness: intel_backlight (eDP-1)`), captures avant/après confirmant la disparition propre de l'icône.
- À tester à la main : ouvrir puis refermer le capot du laptop branché au dock et vérifier l'apparition puis la disparition immédiate de l'icône de luminosité (barre et panneau de réglages).

## Carte batterie : bascule `suspend-then-hibernate` et délai réglable (2026-12-13)

- Ta demande : ajouter dans `BatteryPanel.qml` un interrupteur pour activer/désactiver `suspend-then-hibernate` et choisir le délai avant hibernation (paliers rapides `30 min`, `1 h`, `2 h`, `4 h`, `8 h`), back-end natif et cosmétique soignée.
- Spec et plan : `docs/superpowers/specs/2026-12-13-suspend-then-hibernate-design.md` et `docs/superpowers/plans/2026-12-13-suspend-then-hibernate.md`.
- Back-end natif `systemd` :
  - `scripts/hibernate-setup.sh` (`install` / `uninstall`, `--dry-run`, `--root`, `--swap-size`) : crée `/swapfile` (32 Gio, `pri=10` dans `/etc/fstab` sous `zram0` à `pri=100`), ajoute `resume` après `filesystems` dans `/etc/mkinitcpio.conf`, écrit `/etc/cmdline.d/60-qs-desktop-resume.conf` (`resume=/dev/mapper/root resume_offset=…`), reconstruit les UKI (`mkinitcpio -P`), et installe le helper root `/usr/local/lib/qs-desktop/sleep-mode` (`scripts/sleep-mode.sh`, liste blanche stricte, refus de `--root` en root/pkexec) + la policy polkit `dotfiles/polkit/org.qs-desktop.sleep-mode.policy` (`allow_active=yes`).
  - Drop-ins séparés de `60-qs-desktop-lid.conf` : `/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf` (`HandleLidSwitch=…`, relu par `SIGHUP`) et `/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf` (`HibernateDelaySec=…`, `HibernateOnACPower=no`).
- Service & UI Quickshell :
  - `services/SleepMode.qml` (chargé au démarrage dans `shell.qml` et `greeter.qml`, zéro démon, isolé sous `QS_TEST=1`, file d'attente `pending` pendant une lecture lente, erreurs lecture/action séparées) + intégration `Session.suspend()` (`systemctl suspend-then-hibernate` quand actif, sinon `suspend`).
  - Section *Sleep & hibernation* dans `modules/bar/BatteryPanel.qml` (`PanelCard`, `PanelSwitch`, 5 `PanelButton` en largeur égale, verrouillage sur `changing` uniquement, erreur/Retry unifiés au bas de la carte, strictement sur `Theme.qml`).
- Revue de code itérative (3 passes indépendantes `code-reviewer`) :
  - Passe 1 (`88b1c6b`) : routage de toutes les opérations privilégiées de `hibernate-setup.sh` via `priv()`/`run()`, sortie propre hors `if`/`||` dans `sleep-mode.sh` (préserve `set -e`), garde `rc <= 1` sur `grep` dans `fstab`, pré-vérifications UKI/`udev`, marqueur de reconstruction `mkinitcpio`, `SIGHUP` immédiat au retrait, préchargement `SleepMode` dans `greeter.qml`, isolation `QS_TEST=1`, file d'attente `pending` et séparation `readError`/`actionError`, extension des tests (répertoires lecture seule, `QS_TEST_SUDO` en sysroot lecture seule, clics réels UI/lecture lente/erreur de lecture).
  - Passe 2 (`abdb795`) : remplacement atomique sur le même système de fichiers dans `install_file()`, élimination des risques `SIGPIPE` sous `pipefail` (`read_offset()`, `has_hook()` en un seul `awk` avec égalité exacte de jeton), écriture de `sleep.conf.d` avant `logind.conf.d` + `#!/usr/bin/bash` dans `sleep-mode.sh`, tests anti-`SIGPIPE` (2000 extents `filefrag`, `mkinitcpio.conf` >100 Ko, jetons à tirets) et `--dry-run uninstall`.
  - Passe 3 : **APPROVE** (0 critique, 0 important, 3 détails négligeables).
- Vérifié :
  - `python3 scripts/test-sleep-mode.py` PASS (helper, sécurité, policy XML, `hibernate-setup.sh` install/idempotence/reprise/uninstall/sudo, banc Sway isolé avec clics UI réels et captures ON 2 h / OFF / redémarrage requis, 0 nouvel avertissement QML).
  - Déployé sur le laptop via `pkexec bash scripts/hibernate-setup.sh install` : 4 UKI reconstruites avec `[resume]`, `swapon --show` (`/dev/zram0` prio 100, `/swapfile` 32G prio 10), `/usr/local/lib/qs-desktop/sleep-mode` resynchronisé atomiquement (`0755 root:root`), `HandleLidSwitch="suspend-then-hibernate"`, `CanHibernate=yes`, `CanSuspendThenHibernate=yes`, bascule polkit sans mot de passe validée en direct (`2h → 4h → 2h` via `scripts/ipc.sh sleepMode set`), bureau vivant (`scripts/desktop.sh pid`).
  - À noter : redémarrer une fois sur l'UKI reconstruite pour valider un cycle réel d'hibernation/reprise ; relancer `scripts/greeter-setup.sh install` pour synchroniser `greeter.qml` dans la copie greetd (`/usr/local/share/qs-desktop`).

## Laptop : veille fiable au débranchement du dock capot fermé et arrêt propre à batterie critique (2026-12-13)

- Constat : après un débranchement du dock capot déjà fermé le 2026-12-10 à 17h46, le laptop est resté éveillé à ~4,5 W
  pendant 4 h 47 jusqu'à 2 % (22h33), puis a subi une coupure brutale (`crash` dans `wtmp`, journaux système/utilisateur
  corrompus, `/boot` non démonté).
- Causes vérifiées :
  1. `systemd-logind` (`src/login/logind.c`) ne surveille que `input`, `graphics` et `drm`, jamais `power_supply` : au
     débranchement du dock USB-C capot déjà fermé, si les périphériques écran/USB disparaissent avant que l'EC/UCSI ne
     passe `AC`/`ucsi-source-psy` à `online=0`, `button_recheck()` voit encore le secteur (`HandleLidSwitchExternalPower=ignore`)
     puis ne se relance plus jamais.
  2. `/etc/UPower/UPower.conf` (`CriticalPowerAction=Auto`, `PercentageAction=2.0`) : avec systemd 262 (`CanSleep()=yes`
     via `SleepOperation`), UPower 1.91.5 résout `Auto` en `Sleep` (`s2idle`) sans hibernation configurée, d'où une coupure
     brutale à 2 %.
- Correctifs natifs (`scripts/system-setup.sh`, sous-commandes `lid` et `upower-critical`, intégrées à `install` et `uninstall`) :
  - `dotfiles/udev/60-qs-desktop-lid-ac.rules` → `/etc/udev/rules.d/60-qs-desktop-lid-ac.rules` : dès qu'une alimentation
    `Mains|USB*` passe à `online=0`, une lecture D-Bus (`busctl --timeout=2 get-property … OnExternalPower`) réveille la boucle
    de `systemd-logind` et déclenche `button_recheck()`.
  - `dotfiles/upower/60-qs-desktop-critical.conf` → `/etc/UPower/UPower.conf.d/60-qs-desktop-critical.conf` :
    `PercentageCritical=10.0`, `PercentageAction=5.0`, `CriticalPowerAction=PowerOff`.
  - Documentation mise à jour : `docs/ARCHITECTURE.md` § 7.13.1.
- Vérifié : `udevadm verify`, `python3 scripts/test-lid-power.py` PASS, `python3 scripts/test-removable-writeback.py` PASS,
  `python3 scripts/test-install.py` (`0 échec(s)`). Appliqué sur le laptop via `pkexec` : `udevadm test --action=change`
  correspond bien sur `online=0` (`ucsi-source-psy-USBC000:001`) et reste muet sur `online=1` (`AC`) ; `upower -d` affiche
  `critical-action: PowerOff` sans erreur dans `journalctl -u upower` ; bureau vivant (`scripts/desktop.sh pid`) et verrous
  Quickshell intacts.
- **Test physique du 2026-12-13 (cause complémentaire sur ce Dell Pro 14)** : au premier essai de débranchement du dock capot
  fermé, la règle udev a bien réveillé `logind` et Quickshell a relâché son verrou, mais `logind` (passé en `debug`) a révélé
  que `/sys/class/power_supply/ucsi-source-psy-USBC000:002/online` restait figé à `1` même 10 s après débranchement (bug firmware
  Dell UCSI sur `con2` dès le boot : `duplicate partner altmode`, `VDO mismatch`, `GET_CURRENT_CAM command failed`), faisant
  croire à `logind` que le PC était toujours sur secteur (`AC` était pourtant `offline` et `BAT0` `discharging`).
  - Contournement propre à cette machine : `/etc/modprobe.d/60-dell-ucsi-acpi.conf` (`blacklist ucsi_acpi`, documenté dans
    `hosts/laptop-bios.md`, hors `install.sh`).
  - **Validé en réel** après `modprobe -r ucsi_acpi` : débranchement du dock capot fermé → veille `s2idle` immédiate (`10:48:00`
    → `10:48:47`, `suspend_stats/success=1`, `slp_s0_residency_usec=44,08 s` en `S0i2.1` sur `pmc0`/`pmc1`, soit ~94 % de
    sommeil matériel profond, 0 réveil spontané) ; réveil propre au rebranchement, écran `DP-8` et verrous Quickshell rétablis ;
    `systemd-logind` remis en niveau `info`.
- **Revue de code en boucle (2 passes, sous-agent `code-reviewer` à contexte frais)** :
  - Passe 1 : 0 critique, 3 importants (`deps/README.md` et `deps/arch-pacman.txt`, mentions dans `install.sh` et `README.md`,
    couverture de `scripts/test-lid-power.py` sur `upower` inactif et mises à jour partielles) + 2 mineurs (`sed -n '5,34p'`
    dans `system-setup.sh`, garde `TEST=="/run/dbus/system_bus_socket"` dans `60-qs-desktop-lid-ac.rules`). Tous corrigés,
    règle udev resynchronisée sur le laptop via `pkexec`, `test-lid-power.py` et `test-install.py` (`0 échec(s)`) verts.
  - Passe 2 (`d9ddd9c..101ad56`) : **APPROVE** — 0 critique, 0 important, 2 remarques négligeables (arrêt).

## Dépendances de développement : ajout de `nodejs` (2026-12-13)

- `nodejs` installé sur le laptop et ajouté à `deps/apps.txt` (section « Développement, IA ») ainsi qu'à `deps/README.md`, afin
  qu'`install.sh` l'installe automatiquement sur toute machine et que les tests unitaires JavaScript (dont ceux de l'extension
  `mcp-thunderbird`) s'exécutent sans être ignorés.
- Vérifié : `python3 scripts/test-install.py` (`0 échec`), `./install.sh --dry-run --no-system` reconnaît `nodejs` installé,
  bureau réel vivant.

## Détection MIME pour `xdg-open` sous Sway et Hyprland (2026-12-12)

- Bug signalé : certaines vidéos `.mp4` (en-tête ISO BMFF à *major brand* non standard, par ex. `ftypvr1d`) ouvertes depuis
  Deluge lançaient Geany au lieu de Celluloid, alors que Nemo les ouvrait normalement.
- Cause : sous Sway et Hyprland, `xdg-open` passe par `open_generic()` → `xdg-mime query filetype` qui, sans `mimetype`
  (`perl-file-mimeinfo`), se rabat sur `file --mime-type` ; `file` ignore l'extension et renvoie `application/octet-stream` sur
  un *major brand* inconnu, que `~/.config/mimeapps.list` (et `dotfiles/mime/defaults.list`) associait à `geany.desktop`.
- Correctif :
  - `perl-file-mimeinfo` installé sur la machine et ajouté à `deps/arch-pacman.txt`, `deps/README.md` et `step_check()` dans
    `install.sh` (avec `/usr/bin/vendor_perl` dans le `PATH` de contrôle pour une première installation avant reconnexion) ;
  - `application/octet-stream` retiré de `~/.config/mimeapps.list` et de `dotfiles/mime/defaults.list` (vérifié dans
    `scripts/test-install.py`).
- Vérifié : `xdg-mime query filetype` passe désormais par `mimetype --brief --dereference` et renvoie `video/mp4`,
  `xdg-mime query default application/octet-stream` est vide, `python3 scripts/test-install.py` PASS.

## Centre de notifications : limites des agents de code (2026-12-12)

- Ta demande : entre la carte musique et les notifications, les limites 5 h et semaine de Claude Code, Codex, Antigravity et
  (ajouté en cours) Grok. Repris d'Omarchy (`basecamp/omarchy`, `bin/omarchy-agent-usage-{claude,codex,agy,grok}`) : seulement
  les sources des limites et la lecture des réponses (pas les statistiques locales, ni les comptes multiples, ni les caches).
- `scripts/agent-usage.py <agent>` (bibliothèque standard) : un enregistrement JSON par agent. Codex et Antigravity par leur CLI
  (`codex app-server`, RPC `account/rateLimits/read` ; `agy -p /usage --output-format json`, `xdg-open` neutralisé) ; Claude Code
  et Grok par leur API d'usage avec le jeton de leur CLI, lu seulement (ton accord), jamais rafraîchi, envoyé en en-tête à son
  seul hôte, redirections refusées. Jeton expiré : rien n'est envoyé (« start Claude Code to renew it »).
- `services/AgentUsage.qml` : un processus par agent, en parallèle, à l'ouverture du centre puis toutes les 2 min tant qu'il est
  affiché, au plus une relève par minute ; dernière réponse gardée après une relève ratée (estompée, « checked HH:mm »), jamais
  après un refus de connexion. `modules/bar/AgentUsageCard.qml` : une carte, par agent logo + nom + offre, deux jauges (fenêtre,
  %, remise à zéro) au trait de la carte média ; agent absent ou non connecté masqué. Logos dans leurs couleurs d'origine
  (LobeHub Icons, MIT, `assets/agents/` ; d'abord ceux d'Omarchy teints en `text`) ; `Theme.agentUsage` reprend des valeurs
  existantes, sauf les seuils d'alerte des jauges (peach 80 %, red 95 %), proposés, à valider.
- Vérifié : `python3 scripts/test-agent-usage.py` (16 cas au départ, 21 avec l'abonnement) (faux CLI, serveur local : normal, jeton expiré / en pause, 401, 403,
  429, 500, redirection non suivie, hors ligne, absent, fenêtre passée, Grok semaine + mois, jeton jamais dans les sorties) ;
  relève réelle des quatre agents (trois avec limites, Grok : connexion réellement expirée) ; banc Sway headless : démarrage
  complet sans avertissement nouveau, captures normales, seuils `peach` / `red`, limites gardées estompées, messages d'erreur
  (Antigravity n'y répond pas : le bus privé du banc n'a pas de trousseau de clés). Bureau réel relancé (`scripts/dev.sh` : le
  rechargement à chaud était parti avant la fin de la copie), sans avertissement nouveau.
- **Abonnement actif seulement** (ta demande en cours de route) : champ `subscribed` établi par le script (Claude :
  `subscriptionType` ; Codex : `chatgpt_plan_type` du jeton d'identité, puis la réponse ; Grok : offre en cache ou réponse de
  facturation avec une limite ; Antigravity : quotas présents). Sans abonnement ou non confirmé : masqué. Après ta reconnexion à
  Grok, son API répond sans limite : masqué. Tests **21/21**.
- **Incident Antigravity** (mon erreur, réparé) : `agy` lancé sur le banc (bus privé, sans trousseau) a écrit
  `cache/antigravity-keyring-unavailable`, puis un `agy -p /usage` lancé à la main sans neutraliser `xdg-open` a ouvert la page de
  connexion dans Chromium. Marqueur mis de côté (copie dans le scratchpad de session) : `agy` relit le trousseau, connexion intacte.
  Prévention : le script vérifie le trousseau avant `agy` ; bancs avec un faux script seulement (`docs/DEVELOPMENT.md`, pièges).
- **Suite (même jour, tes retours)** :
  - **Logos d'origine** : LobeHub Icons (MIT, source des SVG d'Omarchy) : Claude orange, Codex (carré blanc, dégradé bleu),
    Antigravity (dégradé Google, filtres SVG bien rendus par Qt), Grok monochrome blanc ; `LICENSE-omarchy` remplacé par
    `LICENSE-lobe-icons`.
  - **Première ouverture lente** : mesuré par relève (ta session) Claude 0,4 s, Grok 1,2 s, Antigravity 2,5 s, Codex 0,8 à
    2,8 s (démarrage de `codex app-server`) ; Python 10 à 60 ms. Cause : rien n'était relevé avant la première ouverture, et un
    agent n'apparaît qu'une fois son abonnement confirmé. Corrigé : relève 10 s après le démarrage du bureau (`AgentUsage` créé
    au démarrage dans `shell.qml`), limites gardées au rechargement (`PersistentProperties` ; créé à la demande, le singleton
    manquait la passation de l'état : constaté sur banc), `ScriptModel` (seule la ligne relevée est recréée). Banc (faux script
    aux latences mesurées) : carte complète 0,3 s après l'ouverture ; après rechargement, limites restaurées sans relève.
  - **IPC** `notificationCentre toggle` (cloche de l'écran focalisé) : centre ouvert sur le vrai bureau, carte complète dès
    l'ouverture, sous la carte musique, Grok masqué (`.shots/agent-usage-real-centre.png`).
- **Revue en boucle, passe 1** (`/code-review high`, `cd30fa0..`) : 10 constats, chacun reproduit avant correction.
  - Corrigés : Grok sans chiffre d'usage affiché « abonné » avec une jauge 0 % inventée (test) ; refus d'Antigravity en texte
    brut lu comme « indisponible » au lieu de « reconnexion » (test) ; `payload` objet du cache de Grok (test) ; CLI orphelins si
    Quickshell arrête la relève (SIGTERM → sortie par les nettoyages ; test : Codex tué avec la relève) ; remise à zéro lointaine
    (mois de Grok, ou même jour de la semaine suivante) affichée comme un jour de la semaine → « 19 Dec 08:09 » (banc et vrai
    bureau) ; rechargement dans les 10 premières secondes : plus de relève de démarrage (banc : 0 appel) → relancée si rien n'est
    restauré ; instances de test (`QS_TEST`) qui relevaient les vrais agents → rien, sauf faux script `QS_AGENT_USAGE_SCRIPT` ;
    raccourci `notificationCentre toggle` qui déplaçait vers l'écran focalisé un centre ouvert sur un autre écran (config du
    laptop : tray sur deux barres ; banc à deux écrans) → fermé.
  - Trouvé en vérifiant : jauge seule (Grok) en boucle de mise en page (`Detected recursive rearrange`) et sur toute la largeur →
    moitié de la ligne de l'agent, `Layout.fillWidth: false`.
  - Rejeté : noms d'offres Codex (`team` → Business, `business` → Enterprise : l'affichage de Codex lui-même). En attente de toi :
    seuils de couleur (règle 2).
  - Tests **25/25** ; banc sans avertissement nouveau ; vrai bureau rechargé, carte gardée.
- **Passe 2** : 10 constats.
  - Corrigés : pourcentage d'un point trop bas (`0.29 * 100 = 28.999…`, `floor` → « 28% » ; banc : 29 % et 57 % justes) ;
    adresse de test `http://127.0.0.1:1@autre.hôte/` qui aurait envoyé le jeton à `autre.hôte` (analysée, plus un préfixe ;
    test) ; offre « Free » du cache de Grok comptée comme abonnement (test) ; « checked HH:mm » sans le jour pour une relève
    d'un autre jour (même format que les remises à zéro) ; relève en `python3 -I` comme les autres services (vrai bureau :
    relève OK) ; tableau des services d'ARCHITECTURE (relève au démarrage).
  - Documentés : l'aperçu au survol relève aussi (il montre la carte, au plus une fois par minute) ; trousseau seulement
    activable → Antigravity masqué jusqu'à son lancement (activé par une relève, il démarrerait verrouillé et demanderait son
    mot de passe sans raison).
  - Rejetés : noms d'offres de Codex (vérifié : noms de `/status` de Codex, commentaire ajouté) ; seuils de couleur (à toi).
  - Tests **26/26**, et les nouveaux échouent sur l'ancien script.
- **Passe 3** : 6 constats. Corrigés : relève ancienne de plus de 6 jours affichée avec un simple jour de la semaine (régression
  de la passe 2 : écart négatif) ; relève hors ligne au démarrage → la prochaine ouverture relève aussitôt (banc : 4 → 8 appels,
  puis plus rien de trop) ; horloge qui recule n'arrête plus les relèves ; THEME.md (formats d'heure). Rejeté : offre Codex
  inconnue comptée comme abonnement (une liste fermée masquerait une nouvelle offre payante). Seuils de couleur : à toi.
- **Passe 4** : 7 constats. Corrigés : rattrapage hors ligne de la passe 3 sans limite (Antigravity sans trousseau, Codex
  muet : chaque ouverture relançait les quatre relèves) → une seule fois (banc : une relève + un rattrapage, puis bloqué) ;
  trousseau lancé mais **verrouillé** : `agy` aurait fait surgir la demande de mot de passe → `Locked` lu avant (test ; ta
  session : déverrouillé, relevé) ; enregistrement de repli sans nom ; Codex avec limites mais sans offre nommée masqué →
  affiché (test) ; rechargement pendant la relève de démarrage → agents manquants relevés (banc : 4 → 8 appels) ; puce
  périmée de ce fichier (logos, seuils). Seuils : à toi. Tests **26/26** (les nouveaux cas échouent sur l'ancien script).
- **Passe 5** : 7 constats. Corrigés : Grok à l'offre « Free » en cache avec un jeton valide → masqué sans même envoyer le
  jeton (test) ; Grok à l'offre payante en cache et réponse de facturation sans limite → reste affiché, limites gardées
  estompées (test) ; `codex app-server` arrêté par SIGTERM puis tué s'il traîne (relève réelle : 0,83 s, aucun orphelin) ;
  panne réseau d'Antigravity ou de Codex (« no such host », « timeout ») prise pour une reconnexion, limites jetées →
  « hors ligne » (test) ; trousseau absent ou verrouillé en « indisponible », plus « hors ligne » (il consommait le rattrapage
  de démarrage des autres). Rejetés : Antigravity sans groupe Gemini (seul signal d'abonnement) ; trousseau sans alias
  `default` (spéculatif, l'alias est dans la spécification Secret Service). Tests **28/28**.
- **Passe 6** : 5 constats. Corrigés : reconnexion demandée sur toute erreur contenant « auth » (Codex : « OAuth token refresh
  failed: 503 ») ou « login » (Antigravity), limites jetées → seulement sur un refus net (`unauthorized`, `401`, `not logged
  in`…), sinon « indisponible », limites gardées (test) ; Claude à une offre inconnue de la liste masqué pour de bon → la
  réponse d'usage décide, comme Codex (test) ; CLI lent (Codex, Antigravity) en « indisponible », plus « hors ligne » (il
  consommait le rattrapage du réseau) ; enregistrement sans `limits` → repli (banc : aucune erreur). Tests **30/30**.
- **Boucle arrêtée après la passe 6** : les passes 5 et 6 ne trouvent plus que des cas limites du classement des erreurs
  (statut affiché après un échec), aucun défaut sur le chemin normal ni sur la performance ; environ 150 000 jetons de ton quota
  Claude par passe. Une passe 7 si tu veux.
- **Revue croisée performance & simplification (Antigravity, `code-reviewer` indépendant, `cd30fa0..e03a14f`)** :
  - **Performance** : un seul processus `python3 -I scripts/agent-usage.py` (4 agents en threads parallèles, sortie NDJSON via
    `SplitParser`, import paresseux d'`urllib`, arrêt propre des CLI enfants sur `SIGTERM`) remplace les 4 processus parallèles
    (pic RSS 92,1 → 16,8–23,1 Mio, −75 % de spawns, 55,0 → 36,5 ms) ; `ScriptModel` sur `AgentUsage.agentIds` (clés texte) et
    jauges indexées par `limits.length` : **0 destruction/recréation** de délégués, logos SVG ni jauges sur 3 relèves (contre
    6 lignes et 10 jauges détruites avant, mesuré sur banc Sway headless) ; `auth.json` lu une seule fois, `parse_time` sans
    aller-retour ISO, `today` calculé une fois sur la carte, minuteur `startup` non armé sous `QS_TEST` sans faux script.
  - **Corrections & durcissement** : Grok non abonné sans cache renvoie désormais `status: ""` (plus `"unavailable"`) ; offres Codex
    insensibles à la casse ; `formatTime` accepte ISO ou epoch ms avec garde `isNaN` (plus de `RangeError` si `fetchedAt` manque) ;
    `host()` canonique sans chemin/requête, lecture HTTP bornée à 1 Mio, `refreshTokenExpiresAt == 0` traité comme expiré, `BROWSER`
    neutralisé avec `xdg-open`, table `deps/README.md` mise à jour.
  - **Simplification** : 1 044 → 771 lignes sur les 4 fichiers (−26,1 % : `agent-usage.py` 426 → 318, `AgentUsage.qml` 103 → 83,
    `AgentUsageCard.qml` 157 → 111, `test-agent-usage.py` 358 → 259). Vérifié : `test-agent-usage.py` PASS (plus les 30 tests
    d'origine intacts), `test-notifications.py` PASS, banc A/B Sway headless 0 avertissement, bureau réel rechargé au même PID sans
    avertissement nouveau.
- **Arrondi des pourcentages** (`AgentUsageCard.qml`) : `Math.floor(used * 100 + 1e-6)` tronquait 0,87 % → `0 %` et 14,90 % → `14 %`
  sur Antigravity (faisant même redescendre `1 % / 15 %` à `0 % / 14 %` selon la réplique Google). Remplacé par
  `used > 0 ? Math.max(1, Math.round(used * 100)) : 0` (0 % uniquement si vraiment à 0 ; vérifié sur banc Sway : `0.002 → 1%`,
  `0.0 → 0%`, `0.0087 → 1%`, `0.149 → 15%`, `0.29 → 29%`, `0.57 → 57%` ; bureau réel rechargé au même PID sans avertissement).
- **Jeton expiré alors que Claude Code est ouvert** (ta capture du soir) : Claude Code ne renouvelle son jeton (8 h) qu'au
  moment où on s'en sert ; ouvert mais inactif, il le laisse expirer. La carte disait « start Claude Code to renew it », faux
  s'il tourne déjà, et ne voyait le renouvellement qu'à la relève suivante (ouverture du centre ou 2 min, au plus 1/min).
  Corrigé : message « Token expired: Claude Code renews it on its next use. » (Grok aussi) ; dans cet état, le script donne le
  chemin du fichier de connexion (`watch`) et `AgentUsage.qml` le surveille (`FileView.watchChanges`, sans processus) : relève
  immédiate dès qu'il change, sans attendre la minute ; surveillance retirée une fois le jeton valide. Le jeton reste lu, jamais
  rafraîchi. Vérifié : `FileView` voit un remplacement par renommage, répété, sans `reload()` (instance jetable) ;
  `test-agent-usage.py` 7/7 (`watch` vérifié pour Claude et Grok) ; banc Sway headless avec faux script : expiré → fichier
  remplacé → relève immédiate puis plus aucune, jauge à jour ; bureau réel rechargé au même PID sans avertissement nouveau.
  - **Observé la nuit suivante** : une session Claude Code ouverte mais inactive a renouvelé le jeton seule, 30 s après son
    expiration (06:04:48 → 06:05:20) ; le `claude -p` de `ai-session-warmup` (04:00, jeton encore valide) n'a rien renouvelé. Le
    jeton n'expire donc vraiment que sans aucune session ouverte. Durée fixée par le serveur (8 h ; connexion 30 jours).
  - **En attente (ta décision : observer d'abord)** : si l'expiration gêne au quotidien, faire renouveler le jeton par Claude
    Code lui-même quand il a expiré (`claude auth status` ? non vérifié), sinon jeton d'un an (`claude setup-token`, droit
    `user:profile` douteux). Écarté : rafraîchir nous-mêmes (rotation du jeton de renouvellement, risque de déconnexion).
- **À valider** : seuils et couleurs des jauges (`peach` dès 80 %, `red` dès 95 %), disposition (une rangée de deux jauges par agent).
- **À tester à la main** : ouvrir le centre sur le vrai bureau (les quatre agents, Antigravity compris avec le vrai trousseau),
  rafraîchissement après 2 min centre ouvert, Grok absent (pas d'abonnement), Claude Code après expiration de son jeton
  (jauges estompées, puis à jour dans la seconde quand on se resert de `claude`, centre ouvert).

## Vue d'ensemble : survol unique, miniatures sans bande vide, bascule d'agrandissement (2026-12-11)

- Tes trois demandes sur la vue d'ensemble (`modules/overview/`, `services/Windows.qml`) :
  1. **Un seul highlight à la fois** : passer du survol d'une fenêtre (ou d'un espace à une fenêtre) vers un espace vide laissait deux
     cadres verts en même temps (`emptyArea.containsMouse` local dans `WorkspaceThumb` ne désélectionnait pas `selectedId`).
     Corrigé : `hoveredWorkspace` dans `OverviewWindow.qml` est mutuellement exclusif avec `selectedId` (même garde de mouvement
     `hoverFrom` contre un pointeur immobile à l'ouverture ; Entrée sur un espace vide survolé y mène aussi).
  2. **Miniatures sans bande vide au-dessus des fenêtres** : la zone réservée de la barre créait une bande de fond d'écran au-dessus
     de chaque fenêtre. Deux cas nets désormais : un espace avec fenêtres n'affiche plus que ses fenêtres (pas de fond d'écran ni de
     cadre d'espace dessous ; emprise utile mappée sur toute la miniature, hauteur calculée sans `Theme.bar.exclusiveZone`, capture
     d'écran Sway recadrée de même ; rayon `Theme.overview.radius` pour une fenêtre pavée seule afin de rester alignée avec les
     espaces vides), un espace vide n'affiche que son fond d'écran (recadré sous la barre).
  3. **Clic sur une fenêtre non maximisée dans un espace avec une fenêtre maximisée (Hyprland)** : `Windows.show` détecte la fenêtre
     maximisée (`fullscreen == 1`) du même espace et transfère atomiquement l'agrandissement vers la fenêtre pavée choisie
     (restauration, focus, agrandissement, pointeur au centre de la zone maximisée ; une fenêtre flottante cliquée prend le focus sans
     être maximisée). Sous Hyprland, `OverviewWindow.accept` attend le retrait effectif de la surface Overlay (clavier exclusif,
     `!Window.active`) avant d'envoyer le lot IPC, supprimant la course sur le même écran où `hl.dsp.window.fullscreen` n'avait plus
     de fenêtre active.
  4. **Pastilles de glyphes d'espaces** : remplacement des numéros par les glyphes du profil (`Theme.icon.workspaces[Settings.profile]`,
     `Symbols Nerd Font Mono`, `Theme.overview.glyphPx` = 24 px centré sur la boîte d'encre réelle via `TextMetrics.tightBoundingRect`
     pour corriger le décalage gauche de Discord `\uf1ff`, pastille circulaire opaque `crust` de diamètre fixe 38 px avec bordure
     constante 1 px `overlay1` — bordure de fenêtre active du compositeur — et glyphe `green` pour les affichés / `text` pour les
     autres ; repli sur le numéro hors 1–9 ; `THEME.md` § 5b mis à jour).
  5. **Réorganisation des fenêtres au sein d'une miniature** : glisser-déposer une fenêtre pavée sur une autre fenêtre pavée du même
     espace les échange sur place sans fermer la vue ni changer les espaces affichés (`Windows.swapWindows` : `hl.dsp.window.swap`
     avec garde `no_anim` 100 ms factorisée dans `hyprlandNoAnim` sous Hyprland, `[con_id=…] swap container with con_id …` sous Sway,
     relecture 30 ms plus tard car aucun des deux compositeurs n'émet d'événement `move` sur un swap ; cadre vert `swapTarget` sur
     la fenêtre cible pendant le glisser, Échap annule).
- Revue de code en boucle (`cf39f9f..54219f8`, 3 passes sur sous-agents `code-reviewer` indépendants) :
  - **Passe 1 (`3aa342e`)** — reproduits sur `80b4299` puis corrigés : décodage inutile des fonds d'écran vue fermée (`showWallpaper`
    conditionné à `active && !loading`), attente de `Windows.loading` avant `tryShow()` sous Sway, survol d'un espace vide ignoré
    pendant une recherche active (ne détourne plus `Entrée`), `hoverFrom = dragPos` dans `cancelDrag()` (plus de vol de highlight sur
    `Échap` sans mouvement), `clearPendingShow()` + réutilisation d'`OverlayPopup.keyboardActive` (suppression de `focusProbe`
    dupliqué) et vérification d'existence dans `Windows.show`, garde `pendingDropId` sur le survol et `held` sur la saisie, emprise
    tuilée conditionnée à ≥ 85 % de `validArea` (fenêtre pseudo-tuilée `Super+P` plus étirée), filet `Windows.sync()` dans
    `dropHoldTimer`, tests étendus (échange asymétrique 3 fenêtres avec animations, recherche + survol vide, Échap sans mouvement,
    fenêtre pseudo-tuilée). Sway **58/58 PASS**, Hyprland **68/68 PASS**.
  - **Passe 2 (`54219f8`)** — reproduits sur `3aa342e` puis corrigés : `Windows.refreshing` dédié à la lecture initiale `refresh()`
    (supprime le clignotement / déchargement des 8 espaces vides à chaque `windowEvent` sous Sway : 17 chutes → 0), `pressActive`
    dans `WindowThumb` (évite un clic ou faux glisser après appui pendant `held`), `frozenNumber` filtré sur `!w.empty` (évite une
    capture récursive de la vue si une fenêtre apparaît sur un espace vide affiché sous Sway). Sway **58/58 PASS**, Hyprland **68/68
    PASS**.
  - **Passe 3** : **APPROVE** — 0 défaut bloquant, important ou mineur (2 remarques négligeables seulement).
- Vérifié sur banc (`scripts/test-overview.py`, `on_focus_under_fullscreen = 0` aligné sur `dotfiles/hypr/lua/input.lua`) : Sway
  **58/58 PASS**, Hyprland **68/68 PASS** (0 coupure screencopy sur déplacements et échanges avec animations activées, test de
  robustesse 10/10 bascules maximisées consécutives, captures vérifiées sur les deux compositeurs), 0 avertissement QML nouveau.
  Bureau réel (Hyprland) rechargé au même PID sans avertissement, IPC vérifiée.
- À tester à la main : passage du pointeur d'une fenêtre vers un espace vide, rendu des espaces occupés/vides et des pastilles de
  glyphes, clic sur la fenêtre non maximisée dans un espace avec une fenêtre maximisée (`Super+Tab`), glisser-déposer pour échanger
  deux fenêtres dans une même miniature.

## Vue d'ensemble : glisser-déposer entre espaces (2026-12-11)

- Ta demande : déplacer une fenêtre vers un autre espace à la souris depuis la vue d'ensemble (choix : option A, ouverture habituelle
  par Super seul puis simple clic-glisser sans maintenir Super, pour éviter les conflits avec `Super+clic` et `Super+touche`).
- Interface (`modules/overview/OverviewWindow.qml`, `WorkspaceThumb.qml`, `WindowThumb.qml`) : seuil natif
  `Qt.styleHints.startDragDistance` pour distinguer clic (focus + fermeture) et glisser-déposer (fenêtre source atténuée à
  `unmatchedOpacity`, aperçu flottant en direct sous Hyprland ou tuile sous Sway, cadre vert sur le seul espace cible). La vue reste
  ouverte après le dépôt (plusieurs réorganisations d'affilée possibles) ; relâcher sur l'espace d'origine, dans la marge ou appuyer
  sur Échap pendant le geste annule sans fermer la vue. Sous Sway, un déplacement depuis ou vers l'espace figé de l'écran de la vue
  bascule cet espace en tuiles au lieu de laisser une capture périmée. Aucune valeur graphique ajoutée (`Theme.overview` existant).
- Compositeurs (`services/Windows.qml`, `moveToWorkspace`) : déplacement silencieux sans changer les espaces affichés ni le focus
  (Hyprland : `hl.dsp.window.move({ …, follow = false })` ; Sway : `[con_id=…] move container to workspace number N`). Si l'espace
  cible n'existe pas encore sur un autre écran, focalisation brève de cet écran dans la même commande atomique (avec `mouse_warping none`
  et rétablissement de l'espace affiché sous Sway) : l'espace naît directement sur le bon écran avec la bonne géométrie des fenêtres
  sous Hyprland (un `workspace.move` après coup laissait les coordonnées sur l'écran de départ).
- Vérifié sur banc (`scripts/test-overview.py`) : Sway **39/39 PASS**, Hyprland **36/36 PASS** (espace existant, espace vide sur un
  autre écran, espace vide sur le même écran, marge, Échap en cours puis fermeture, espaces affichés inchangés, vue à jour, reprise
  des aperçus sans aucune coupure screencopy avec l'animation `windows` réelle de `looknfeel.lua`), aucun avertissement QML nouveau ;
  captures en cours de glisser et après dépôt vérifiées sur les deux compositeurs. Bureau réel (Hyprland) rechargé au même PID sans
  avertissement, IPC vérifiée.
- Correctifs (signalés par toi sous Hyprland) :
  1. Aperçus disparus après glisser-déposer : pendant l'animation `windows` (479 ms), `hyprland-toplevel-export` rejetait les trames
     et Quickshell 0.3.2 coupait définitivement la capture (`hasContent` à `false`, sans émettre `stopped`). Relance bornée (250 ms,
     12 essais max) ajoutée en filet de sécurité dans `WindowThumb.qml` et `OverviewWindow.qml` (`ghost`).
  2. Clignotement pendant les 479 ms de l'animation : la relance rallumait l'aperçu avant l'image suivante de l'animation. Corrigé à
     la source dans `services/Windows.qml` (`moveToWorkspace`) : `no_anim = true` posé sur les fenêtres des deux espaces le temps du
     déplacement puis `unset` 100 ms plus tard via `hl.timer` côté Hyprland (même mécanisme que `dotfiles/hypr/lua/openorigin.lua`,
     timers suivis par fenêtre dans `_G._qsNoAnim` pour les déplacements en rafale). Sur banc avec l'animation réelle : passage de
     21 coupures screencopy à **0** (vérifié par le test).
  3. Latence d'apparition de l'image au dépôt : avant, chaque `WorkspaceThumb` avait son propre `Repeater` de `WindowThumb`, et
     un déplacement détruisait puis recréait `WindowThumb` + `ScreencopyView` (+ texture GPU / FBO), jusqu'à 2 fois lors d'un
     changement d'écran (19–35 ms de vide sur banc, bien plus sur 3440×1440 NVIDIA). Tous les `WindowThumb` vivent désormais dans
     un seul `Repeater` d'`OverviewWindow.qml` trié par `key` stable (id de fenêtre) : la miniature se soulève directement pendant
     le glisser (plus de second `ScreencopyView` fantôme) et garde sa texture GPU intacte au dépôt ; `Windows.qml` soustrait
     l'origine de `ipc.monitor` pour éviter une sortie transitoire de la vue sur changement d'écran. Mesuré sur banc Hyprland (4
     déplacements, animations activées) : 5 recréations + 19–35 ms de vide → **0 recréation, 0 coupure `hasContent=false`** ;
     Sway **39/39 PASS**, Hyprland **36/36 PASS**.
  4. Artefacts de transition filmés image par image (fenêtres bicolores haut/bas sur banc Hyprland, 5 scénarios : `2 → 1`, `1 → 2`,
     split vertical dans les deux sens, fenêtre agrandie `Super+Tab`) : deux défauts capturés sur les trames `+0` à `+50 ms` :
     (a) aller-retour éclair d'une trame vers l'ancien espace au relâchement avant `movewindowv2`, corrigé par un maintien sur place
     (`pendingDropId` / `dropHoldTimer`, 250 ms max) dans `OverviewWindow.qml` ; (b) tampon `screencopy` gardant 1–2 trames l'ancienne
     taille pendant qu'Hyprland rend déjà la fenêtre redimensionnée dans le coin haut-gauche (vignette tassée au quart dans le coin
     ou centrée en bande étroite), corrigé par une réinitialisation immédiate du contexte `ScreencopyView` dans `WindowThumb.qml` dès
     que `expectedW` ou `expectedH` varie de plus de 16 px (avec fond `Theme.overview.tile` pendant la ~20 ms de réallocation). Les
     5 films après correction confirment l'absence totale de déformation et d'aller-retour ; Sway **39/39 PASS**, Hyprland **36/36 PASS**.
  5. Flash de fond uni sombre (`Theme.color.crust`) à l'ouverture de la vue (reproduit sur 3/8 cycles Super sur banc Hyprland 2 écrans
     avec animations `layersIn` / `fadeLayersIn`) : `WallpaperView.qml` conditionnait `source` à `visible` (visibilité effective Qt
     Quick, fausse dès que `OverviewWindow` se cache, ce qui déchargeait le fond à chaque fermeture) et le `Loader` d'`OverviewWindow`
     utilisait `anchors.fill: parent` (qui passait par `0×0` au réaffichage), imposant ~210 ms de redécodage BMP à chaque ouverture.
     Corrigé : `WallpaperView.qml` s'appuie sur `isImage` / `isPanorama` et expose `ready` ; `OverviewWindow.qml` dimensionne le fond
     sur `viewWidth × viewHeight` et attend `bgReady` / `onDisplayed` (300 ms au plus) sur la 1re ouverture ou un changement d'écran.
     Vérifié sur les 8 cycles + films plein écran (0/8 flash uni) ; `test-wallpapers.py` PASS, Sway **39/39 PASS**, Hyprland **36/36 PASS**.
  6. Curseur « main fermée » (`Qt.ClosedHandCursor`, présent dans `catppuccin-mocha-green-cursors`) ajouté sur les zones souris de
     `WindowThumb.qml` pendant le glisser-déposer (ta demande).
- Revue de code et performance en boucle (`867a8ec..HEAD`, 3 passes sur sous-agents frais) :
  - **Passe 1 (`9d09a0c`)** :
    - Ordre Z des fenêtres flottantes (`WindowThumb.qml`, contre-épreuve ajoutée sur Sway et Hyprland).
    - Lecture atomique de `workspace`, `monitor`, `at`, `size` dans `lastIpcObject` (`services/Windows.qml`) pour éviter toute sortie transitoire d'une fenêtre lors d'un déplacement d'un écran large (`3440×1440`) vers un plus étroit (`2560×1440@1.5`).
    - Remplacement des ombres `layer.enabled` + `MultiEffect` (9 + N FBO et re-floutage à chaque trame live de `ScreencopyView`) par `RectangularShadow` analytique natif (`QtQuick.Effects`) sur `WorkspaceThumb.qml` et `WindowThumb.qml` (rendu vérifié identique sur captures Sway et Hyprland, 0 FBO).
    - `WallpaperView.qml` : `saveCopy: false` par défaut (`true` sur `Background.qml` seul), `onCopyNameChanged` pour éviter un `keptName` périmé, et fond `bgOutput`/`bgShown` figé vue fermée dans `OverviewWindow.qml`.
    - Chemins chauds : `dragPos`/`dragOffset` court-circuités sur les N−1 miniatures non déplacées, `matches` sorti de `entries` (frappe en recherche sans reconstruire ni retrier `entries`), `visibleCounts` précalculé en O(N), bord vert de l'espace source maintenu sur la cible pendant `pendingDrop`, `checkResize` sensible à l'échelle DPI et au double redimensionnement, `dragId` dérivé, panorama partagé dans `QPixmapCache` via `viewScale`, `onCaptureReadyChanged` → `tryShow()` sous Sway, garde `show()` contre verrouillage/débranchement d'écran.
    - Tests étendus dans `scripts/test-overview.py` (écrans Hyprland hétérogènes `3440×1440@1` + `2560×1440@1.5`, fenêtre flottante d'id inférieur, dépôt sur même espace, fermeture en cours de glisser, glisser d'une fenêtre maximisée) : Sway **43/43 PASS**, Hyprland **43/43 PASS** (0 coupure screencopy), `test-wallpapers.py` PASS, film 8 cycles Super **0/8 flash uni**.
  - **Passe 2 (`817355c`)** :
    - Empilement Z corrigé pour qu'une tuile survolée/sélectionnée ne passe jamais devant une fenêtre flottante (`hidden` 11 < `tiled` 12–13 < `floating` 14–15 < pastilles 20 < titre 30 < déplacée 100 ; contre-épreuve ajoutée en survolant la tuile avant de cliquer la flottante).
    - Glisser depuis la pastille d'icône sous Sway (espace affiché `underCapture → tile`) : `icon` gardé `visible` tant que `iconArea.pressed` (masqué par `opacity: 0`), évitant l'annulation immédiate et la boucle de liaison sur `dragged` (contre-épreuve ajoutée sur Sway).
    - Élimination des derniers décodages en arrière-plan vue fermée : `WorkspaceThumb.wallpaper` figé quand `!active`, `WallpaperView.loadedCopy` empêchant `pruneCopies()` de recharger l'original 4K en arrière-plan, et clé texte `OverviewWindow.placementKey` coupant la cascade `placed → layout → 18 délégués` sur les événements `Compositor.workspaces` sans changement d'écran.
    - Coins carrés stricts sur les cadres de sélection sous Sway (`squareSurfaceCorners`), sortie rapide `query === ""` dans `Windows.matches`, garde `root.active` sur `swayTree.onExited`.
    - Vérifié sur banc : Sway **44/44 PASS**, Hyprland **43/43 PASS** (0 coupure screencopy), `test-wallpapers.py` PASS, 0 avertissement QML nouveau.
  - **Passe 3** : **APPROVE** — 0 défaut bloquant, 0 régression de performance restante (seuls 2 gardes défensives mineures et 1 détail cosmétique).
- À tester à la main : Super (plusieurs ouvertures/fermetures sur le même écran et en changeant d'écran : plus de flash de fond uni),
  glisser-déposer d'une fenêtre (curseur main fermée pendant le geste, apparition propre, fenêtres flottantes devant les tuiles), clic simple, Échap.

## Indicateur d'agrandissement, Hyprland (2026-12-11)

- Ta demande : sous Hyprland, rien ne montrait qu'une fenêtre était agrandie (`Super+Tab`) ; sous Sway, les onglets du mode
  `tabbed` le montrent déjà. Maquettes A à G comparées dans Chromium ; choix : **B** (mosaïque ↔ fenêtre), glyphe agrandi
  `nf-cod-window`, couleur `text` pour les deux états, pas de clic.
- Dans la pilule des espaces, à gauche, sur chaque barre : état de l'espace affiché sur cet écran. Source native :
  `HyprlandWorkspace.hasFullscreen` (`Compositor.workspaces[].maximized`) ; Quickshell 0.3.2 ne le remet pas à jour quand une
  fenêtre agrandie change d'espace : relecture des espaces sur `movewindowv2`. Halo partagé avec les espaces
  (`modules/bar/GlowGlyph.qml`, ex-Canvas de `Workspaces.qml`). Charte : `THEME.md` § 3.
- Vérifié sur banc (Hyprland imbriqué, 2 écrans) : 12 situations comparées à `hyprctl workspaces` (agrandir, changer d'espace et
  revenir, deux écrans, restaurer, fermer la fenêtre agrandie, la déplacer vers un espace caché, vers l'autre écran, la ramener) ;
  halo des espaces identique à l'ancien code ; aucun avertissement nouveau.
- Revue (Antigravity, sous-agent `code-reviewer`, `docs/DEVELOPMENT.md` § « Revue de code selon le harness ») : aucun défaut
  bloquant. Constats de fraîcheur testés sur banc avant toute correction, non reproduits (Quickshell suit bien ces cas) :
  client qui s'agrandit lui-même puis se ferme sur l'écran non focalisé, plein écran fermé hors focus, rafale de deux
  déplacements, fenêtre ramenée puis restaurée aussitôt. Retenus : repaint du halo simplifié, couleur renommée
  `Theme.module.layoutIndicator`, commentaire du `clip` corrigé. Passe croisée (Gemini Neon, `code-reviewer`) : constat sur
  l'espace de repli (`workspaceSnapshot` non relu sur `fullscreen`) reproduit sur banc (simulation d'un espace perdu au
  démarrage) puis corrigé (`Compositor.qml`) ; garde `if (visible)` ajoutée dans `GlowGlyph.qml`, commentaires mis à jour.
- À tester à la main : `Super+Tab` sur les trois écrans, en mosaïque puis agrandi.

## Alt+Tab dans l'espace (2026-12-11)

- Ta demande : Alt+Tab (Alt+Maj+Tab à rebours) passe à la fenêtre suivante de l'espace ; si la fenêtre active est agrandie,
  la suivante prend l'agrandissement. Natif, sans script ni Quickshell.
- Hyprland (`dotfiles/hypr/lua/binds.lua`) : `hl.dsp.window.cycle_next` dans un `hl.bind` en fonction. Sous une fenêtre agrandie,
  `cycle_next` seul ne convient pas (première version refusée par toi : mes essais utilisaient des dialogues flottants) :
  focus refusé avec `misc.on_focus_under_fullscreen = 0`, agrandissement perdu avec 1 ou 2 (vérifié sur banc, 0.57.2). Pas
  d'action native : la fonction `cycle(forward)` restaure la fenêtre agrandie, passe à la fenêtre pavée suivante puis
  réagrandit ; groupes à onglets et option à 2 écartés (ton choix). Plein écran (`Super+F`) laissé à `cycle_next` natif.
- Sway (`dotfiles/sway/config`) : `focus tiling; focus next` / `focus prev`, sans répétition ; en onglets (`$mod+Tab`,
  l'agrandissement de Sway), onglet suivant, disposition conservée. `focus_wrapping workspace` (option globale ; aucun autre
  focus directionnel dans la config ni dans Quickshell) : au bord, bouclage dans l'espace au lieu de passer à l'écran voisin.
  Limites de Sway : depuis un conteneur imbriqué, les autres fenêtres de l'espace sont inaccessibles par Alt+Tab ; les
  flottantes ne sont jamais atteintes (on en sort vers la pavée qui suit la dernière active ; espace sans pavée : sans effet) ;
  en plein écran (`$mod+f`), Alt+Tab peut passer à l'écran voisin (Sway ignore alors `focus_wrapping`, sans parade native).
  Espace vide : reste en place (banc).
- Revue en boucle (Antigravity, sous-agent `code-reviewer`), passe 1 — reproduits puis corrigés : sous Sway multi-écran,
  `focus prev` depuis la première fenêtre passait à l'écran voisin ; sous Hyprland, une flottante de l'espace recevait
  l'agrandissement (cycle limité aux pavées quand une fenêtre est agrandie) ; la première version retirait puis rendait aussi
  le plein écran, seul l'agrandissement est désormais transmis (ta demande). Non reproduits : focus bloqué depuis une flottante
  au-dessus d'une fenêtre agrandie ; focus rendu par un mouvement de souris après Alt+Tab (`follow_mouse`, au pointeur simulé
  seulement). Passe 2 — reproduits : sous Sway, Alt+Tab sans effet depuis une flottante (corrigé : `focus tiling` d'abord) ;
  en plein écran, passage à l'écran voisin (limite notée ci-dessus). Passe 3 : plus que du négligeable (formulations corrigées ;
  espace vide sous Sway vérifié sur banc : aucun saut d'écran). Passe croisée (Gemini Neon, `code-reviewer`) : 6 combinaisons
  flottante au-dessus d'une pavée agrandie (A/B/C × Alt+Tab et Alt+Maj+Tab) testées sur banc, non reproduites (`cycle_next`
  saute nativement les pavées cachées et cible la fenêtre agrandie). Revue close.
- Vérifié sur banc : Hyprland imbriqué, 3 fenêtres GTK pavées et une flottante (mosaïque, agrandie avec tour complet dans les deux
  sens, focus sur la flottante, plein écran, fenêtre seule agrandie qui le reste, espace vide) ; Sway headless à 1 et 2 sorties
  (mosaïque, onglets, bords, flottante, plein écran, dans les deux sens) ; vraies touches par clavier virtuel
  (`zwp_virtual_keyboard_v1`) sur les deux bancs, avec les lignes mêmes des configs (Alt+Tab, Alt+Maj+Tab, enchaînement
  `focus tiling; focus next`) ; `luac -p`, `sway -C`. Hyprland réel : config rechargée sans erreur.
- À tester à la main : Alt+Tab et Alt+Maj+Tab sous Hyprland (mosaïque puis agrandi ; puis bouger la souris : le focus doit
  rester) et sous Sway (mosaïque puis onglets, au bord de l'écran central).

## Vue d'ensemble des fenêtres, Super (2026-12-11)

- Ta demande (`BACKLOG.md`, vue des fenêtres). Première version (mode fenêtres du lanceur, Alt+Tab, `8d2dc6c`) refusée : trop
  simple, trop proche du lanceur. Refaite façon « Activités » de GNOME, conçue ensemble (maquettes) :
  `docs/superpowers/specs/2026-12-11-overview-design.md`. Le lanceur revient à son état d'avant, Alt+Tab est retiré.
- **Super relâché seul** : plein écran sur l'écran focalisé ; une colonne par écran (en-têtes Left / Center / Right calculés depuis
  la disposition physique, rien en dur), ses espaces empilés, vides compris ; fenêtres à leur place avec icône, titre au survol ou
  à la sélection. Frappe : recherche (les autres s'atténuent) ; Tab, flèches, Entrée ; clic sur une fenêtre : focus, espace,
  pointeur au centre ; clic sur le vide d'un espace : l'espace. Échap, Super ou clic à côté : fermeture. Tout dans Quickshell
  (`modules/overview/`, `services/Windows.qml`) ; valeurs `Theme.overview` (`THEME.md` § 5b).
- Aperçus : Hyprland, en direct pour toutes les fenêtres (espaces cachés compris). Sway : Quickshell 0.3.2 ne capture pas une
  fenêtre ; l'espace affiché de chaque écran montre la capture de l'écran, les fenêtres des espaces cachés sont des tuiles (icône,
  titre). Plus tard (`BACKLOG.md`) : animations, glisser-déposer, aperçus Sway.
- Omarchy (dépôt du 2026-12-11) : pas de sélecteur de fenêtres ; repris de son dock l'association app_id → entrée de bureau
  (`DesktopEntries.heuristicLookup`). Web apps Outlook et Copilot alignées sur leur app_id (`StartupWMClass`, `8d2dc6c`).
- Vérifié : `scripts/test-overview.py sway` 15/15 (Super seul / Super+W avec la vraie liaison, recherche + Entrée, pointeur au
  centre avec contre-épreuve, clic sur une fenêtre et sur le vide, sélection initiale, Tab, Échap), `hyprland` 14/14 ; aucun
  avertissement hors banc (sous Sway headless, la capture d'écran est impossible : « no recording context »). Configs
  validées (`sway -C`, `luac -p`), `test-install.py` 0 échec. Bureau réel (Hyprland) rechargé sans avertissement nouveau,
  `SUPER_L` en relâchement dans `hyprctl binds`, vue ouverte par IPC : aperçus en direct des 12 fenêtres, fenêtre focalisée
  sélectionnée (`.shots/overview-real.png`).
- Lanceurs Discord et WhatsApp installés sur terrier : anciens (`StartupWMClass=WebApp-…`, Discord sur l'URL d'un salon), d'où
  pas d'icône. Régénérés depuis les modèles du dépôt comme le ferait `install.sh` (sans le lancer, à ta demande), anciens
  fichiers en `.bak-20261211-121318` à côté : WhatsApp a son icône ; Discord ouvre désormais `channels/@me` et l'aura une fois
  relancé (l'app_id de Chromium vient de l'URL au lancement).
- Revue (2026-12-11), corrigé : ouverture en attente (Sway) annulée par Super, `overview close` ou un autre popup ; survol
  d'une fenêtre écartée par la recherche sans effet ; la fenêtre apparue sous le pointeur immobile ne prend plus la sélection ;
  espace déplacé à la main dans la colonne de son écran (test Sway) ; disposition calculée d'après l'écran, avant l'affichage,
  et vue Sway affichée quand l'image de son écran est prête (300 ms au plus) ; bordures dans `Theme.overview`. Passe 2 : clic sur l'icône (sous la fenêtre) ; place du titre sous le dernier
  espace d'une colonne ; captures Sway seulement vue ouverte (image de l'écran de la vue forcément neuve) ; survols
  synthétiques de Qt sans effet ; « - » seul ignoré ; Maj+Tab sans sélection : la dernière ; banc Hyprland lançable hors
  d'Hyprland. Passe 3 : sélection à la frappe d'après la nouvelle recherche ; survol lent pris en compte ; titre cliquable ;
  liste des fenêtres calculée vue ouverte seulement ; fonds décodés à l'échelle de l'écran. Gardé : un clic sur une fenêtre
  atténuée par la recherche y va (choix explicite). Passe 4 : sélection en attente sous Sway seulement ; sur l'écran de
  la vue, seul l'espace affiché à l'ouverture est capturé (Super+N vue ouverte : tuiles) ; pas d'entrée de bureau devinée pour
  un app_id vide ; liste relue sur les événements de fenêtres vue ouverte (Sway : signal `Compositor.windowEvent` de
  l'écoute existante ; test « fenêtre nouvelle ajoutée ») ; espaces hors des 9 notés comme limite. Gardé : l'icône d'une
  fenêtre au bas d'un espace déborde de 2 px sur le suivant (écart de 24 px validé). Passe 5 : fenêtre focalisée lue avant l'affichage et
  attendue (Hyprland) tant que la relecture ne l'a pas ajoutée ; relecture aussi au plein écran, au changement d'écran d'un
  espace, à l'ajout ou au retrait d'un écran ; relance Sway par `Qt.callLater`. Ta demande : espace survolé (hors fenêtres)
  entouré du vert de sélection ; cadre de sélection ramené de 3 à 2 px ; fenêtre seule de son espace : sélection
  montrée sur le bord de l'espace (ni cadre ni grossissement) ; plusieurs fenêtres : sélection sur les fenêtres seulement, pas
  de bord d'espace au survol du vide ; plus de bord vert pour l'espace focalisé, pastille verte pour l'espace
  affiché sur chaque écran ; fenêtre maximisée parmi des tuiles montrée à sa place de tuile (déduite, ni Sway ni Hyprland
  ne la donnent ; test « place de tuile » ; aperçu à l'échelle des autres, coupé à la place, plus écrasé). Passe 6 : onglets Sway et groupes Hyprland, l'onglet affiché au-dessus (test
  « onglets ») ; titre gardé dans la largeur de l'espace ; fond flouté gardé chargé (plus de fond uni à l'ouverture) ;
  géométrie Hyprland relue même vue fermée ; titres Sway suivis vue ouverte ; pointeur Sway placé par `seat - cursor set`
  (`mouse_warping` de la config plus touché) ; en-têtes seulement pour des écrans en rangée. Passe 7 : `cursor set` compté
  depuis l'origine de la disposition (écran de gauche éteint ; banc Sway décalé de 500 px, contre-épreuve négative) ; onglet
  affiché trouvé malgré une fenêtre flottante focalisée ; relecture Hyprland aux changements de groupe ; pas de bande
  d'en-têtes sans en-têtes ; coût mémoire du fond gardé noté (`PERFORMANCE.md`). Gardé : redimensionnement et membre actif
  d'un groupe sous Hyprland sans événement, relus à l'ouverture (un instant à l'ancienne place). Passe 8 : Sway, plein écran
  sur l'espace affiché (capture de l'écran) gardé entier, voisines dessous (tests « plein écran, espace affiché »,
  contre-épreuve négative) ; le reste vérifié sans défaut Ta remarque : bord de l'espace survolé dessiné autour de
  l'espace et sous les fenêtres (l'icône d'une fenêtre seule passe devant). Passe 9 : voisines d'un plein écran Sway (fenêtre
  ou conteneur) à sa place, cachées dessous comme des onglets (plus d'icône sur l'image, Tab ne les montre plus ailleurs) ;
  bord d'espace et cadre d'après les fenêtres visibles. Gardé : espace affiché après l'ouverture sur l'écran de la vue
  (montré en tuiles) avec un plein écran : voisines cachées quand même (rare). Passe 10 : plus aucun défaut important ;
  plein écran global de Sway de nouveau compté. Gardés, négligeables : l'ombre d'une fenêtre qui touche presque le bord
  assombrit un peu le bord vert de l'espace (Hyprland, tuiles Sway) ; le bord vert d'un espace survolé croise de 2 px le
  bas d'une icône de l'espace au-dessus (déjà accepté pour l'icône elle-même). Après ces rechargements, IPC bloquée par une
  notification à image retenue (piège connu, `DEVELOPMENT.md`) : bureau redémarré avec ton accord. Mesuré et
  accepté tel quel (ta décision) : Super relâché après Super+clic (Sway) ou Super+molette (Sway, Hyprland) ouvre la vue,
  les compositeurs n'annulant « Super seul » que sur une autre touche.
- À tester à la main : Super seul et Super+touche sous Hyprland et sous Sway ; sous Sway, capture des écrans (figée pour l'écran
  de la vue : la vue ne doit pas s'y voir) et tuiles des espaces cachés ; clic sur une fenêtre d'un autre écran (pointeur
  amené dessus) ; recherche « Outlook », flèches ; fenêtres XWayland (classe comme nom) ; fluidité à l'ouverture ; fenêtre
  maximisée (Super+Tab sous Hyprland) à côté d'autres : à sa place de tuile, grossie au survol sans couvrir l'espace.

## ZeroTier : liaison directe, Samba lent (2026-12-04)

- Constat (ta question) : Samba du laptop très lent par ZeroTier. Les deux machines se voyaient en `RELAY` : relais ZeroTier
  lointain, 177 ms par aller-retour (2 ms en direct). Cause : le réseau du campus filtre le trafic entre ses machines
  (ping seul ; UDP et TCP du laptop vers terrier perdus, pare-feu de terrier ouvert, vérifié le 2026-12-04). Le laptop sort
  aussi par plusieurs adresses publiques (NAT qui change de port) et son UFW refusait l'UDP 9993 entrant. Par le VPN KAUST,
  Samba ne répond pas sur l'adresse du campus (écoute sur `zt*` seulement, voulu) ; le routage était bon.
- Correction : UDP 9993 entrant sur le laptop (`ufw allow 9993/udp`, à la main, ton accord) ; ZeroTier relancé sur terrier
  par `pkexec` ; `DIRECT` par l'adresse filaire du laptop **à travers le VPN KAUST**, ping ZeroTier ~2 ms. VPN déconnecté :
  retour au relais (filtrage du campus) ; rôle exact de la règle UFW non isolé (posée juste avant la relance). Une
  indication `try` dans `local.conf` a été essayée puis retirée : inutile.
- Dépôt : `scripts/system-setup.sh` ouvre UDP 9993 si UFW est actif (étape zerotier) ou quand l'étape ssh-server l'active,
  retrait par `--uninstall` ; `test-ssh-server.py`, `test-zerotier.py` (contre-épreuves sur l'ancien script), `test-samba.py`,
  `test-install.py` : 0 échec. README.md à jour. La règle du laptop, posée à la main, n'est pas dans son registre (laissée
  au retrait).
- Reconnexion du VPN : ZeroTier, déjà lié à la nouvelle adresse, est resté plus de 4 min sur le relais (aucune liaison
  retentée, alors que l'UDP passait par le VPN) ; relancé, `DIRECT` en quelques secondes, 2 ms par le filaire. Choix (ta
  décision : rien à la main) : l'outil root `openconnect-tunnel` relance ZeroTier une fois le tunnel monté
  (`systemctl --no-block try-restart`, seulement s'il tourne) ; `test-openconnect.py` (contre-épreuve sur l'ancien outil).
- Vérifié le 2026-12-04 : déconnexion puis connexion KAUST depuis le panneau ; ZeroTier relancé au tunnel monté, `DIRECT`
  par le filaire du laptop en une seconde, 2,6 ms, sans mot de passe. Reste : vitesse de Samba ressentie ; laptop
  (`git pull` puis `scripts/openconnect-setup.sh install`).
- Revue (3 passes) : seul écart, la simulation de l'étape zerotier n'annonçait pas la règle UDP 9993 (corrigé, testé).
  Vérifié dans le source d'ufw : `ufw show added` rend `ufw allow 9993/udp comment '…'` (motif reconnu) et
  `ufw delete allow 9993/udp` retire la règle commentée. Relance de ZeroTier silencieuse (aucune notification), code de
  retour de l'outil inchangé. Limite connue : laptop redémarré ou changé de réseau pendant que terrier reste sur le VPN,
  liaison directe peut-être pas retrouvée seule (reconnecter le VPN la rétablit).

## VPN : onglet unique et icône du tray (2026-12-04)

- Ta demande : profils (OpenConnect, NetworkManager) et NordVPN dans un même onglet **VPN**, profils en haut ; trois onglets
  (VPN, Tailscale, ZeroTier). En-tête « OpenConnect » retiré (la carte du profil suffit). NordVPN construit seulement s'il
  est présent ; recherche des pays focalisée à l'ouverture, comme avant.
- Icône du tray sans NordVPN actif : bouclier `nf-md-shield_lock` (`Theme.icon.vpn`, ton choix), vert de la charte
  (`Theme.panel.accent`) avec un tunnel OpenConnect ou NetworkManager, atténué sans, alternant pendant une connexion (rythme
  du Bluetooth). Tailscale et ZeroTier, toujours allumés sur terrier, n'y comptent plus : c'est ce qui rendait l'ancienne
  icône pleine en permanence. NordVPN actif : son icône, comme avant.
- Vérifié sur banc (Sway headless, faux `nordvpn` en lecture seule, faux tunnel) : onglets, panneau déconnecté / tunnel /
  NordVPN connecté, alternance de l'icône, démarrage complet sans nouvel avertissement ; `test-openconnect.py` PASS.
- Bureau réel : le rechargement à chaud pendant la copie a laissé `Vpn` indéfini (erreurs `Vpn is not defined`) ; relancé
  par `scripts/dev.sh` : démarrage propre, trois barres (piège noté dans `docs/DEVELOPMENT.md`).
- Revue en boucle (ta demande) :
  - passe 1 : sans profil, `openconnect` seul ne montre plus l'onglet ni de note « No profile » sans titre au-dessus de NordVPN
    (`OpenConnect.present` : un profil ou un tunnel ; note supprimée, README.md) ; statut NordVPN relu toutes les 5 s onglet
    ouvert seulement s'il est présent ; textes et `deps/README.md` (police du bouclier). Écartés après essai sur banc : focus
    pris par la recherche NordVPN quand un mot de passe est demandé (le champ garde le focus : ouverture, aperçu épinglé,
    changement d'onglet) ; bas de l'onglet hors d'atteinte sur un écran bas (le cadre défile, écran de 700 px).
  - passe 2 : bouclier qui clignotait jusqu'à 60 s sur un état NetworkManager « activating » périmé (alternance : actions
    lancées d'ici seulement) ; erreur OpenConnect masquée quand la liste des profils devient vide (`present` compte aussi
    une connexion ou une erreur en cours) ; échec non notifié panneau ouvert sur un autre onglet (notification sauf onglet
    VPN affiché, défaut antérieur) ; texte d'ARCHITECTURE. Écartés : `nordlynx` vu comme profil WireGuard de NetworkManager
    (absent de `nmcli` NordVPN connecté) ; focus perdu quand NordVPN disparaît panneau ouvert (focus resté dans le cadre,
    Échap et flèches remontent au cadre). Constat noté : NordVPN connecté, le tray garde son icône (test à la main précisé).
  - passe 3 : plus que des défauts négligeables, laissés en l'état : `openconnect` installé après le démarrage sans autre VPN
    (pas de bouton jusqu'à une relance, défaut antérieur) ; bouclier faux le temps de relire `nmcli` après une action ;
    erreur OpenConnect sans nom de service si le profil a disparu ; échec non notifié si un aperçu au survol est ouvert à
    cet instant (défaut antérieur) ; vue NordVPN construite à chaque ouverture de l'onglet ; pas de test automatique des
    règles de la passe 2 (vérifiées sur banc).
- À tester à la main, NordVPN déconnecté (sinon le tray garde son icône) : connexion KAUST depuis l'onglet VPN (bouclier qui
  alterne puis vert), déconnexion (atténué).

## VPN : OpenConnect et VPN de NetworkManager (2026-12-03)

- Validation préalable en ligne de commande (AnyConnect, MFA Duo `push`) : authentification sans droits, tunnel par `pkexec`
  avec le cookie sur l'entrée standard, tunnel complet IPv4, DNS du VPN, résolution et trafic par le tunnel ; Ctrl+C :
  routes et `resolv.conf` remis, aucun processus restant. `openconnect` installé sur le laptop (ton accord).
- Onglet **Profiles** du panneau VPN (ton choix : cinq onglets débordaient) : profils OpenConnect (cartes, mot de passe
  demandé à chaque connexion, état, détails), puis VPN de NetworkManager par `nmcli`. OpenConnect indépendant de
  NetworkManager ; profils privés dans `~/.config/qs-desktop.local/openconnect.json` (README.md). Architecture :
  `ARCHITECTURE.md` § 7.9 ; limites (IPv6 hors tunnel, DNS réécrit par NetworkManager, code MFA saisi) : `BACKLOG.md`.
- Outil root `openconnect-tunnel` et actions polkit (`scripts/openconnect-setup.sh`, étape système d'`install.sh` si
  `openconnect` est présent) ; installés sur le laptop par `pkexec`, déconnexion sans mot de passe vérifiée.
- Tests : `test-openconnect.py` (outil, installation, services QML avec faux `openconnect` / `pkexec` / `nmcli` / `nordvpn`)
  PASS ; `test-install.py` 0 échec ; démarrage complet sur Sway headless sans nouvel avertissement (seul celui de Qt 6.12.0,
  déjà reporté) ; captures du vrai `VpnPanel` sur banc conformes à la charte. Bureau réel rechargé, vivant, sans avertissement.
- Ensuite (ta demande) : mot de passe gardé dans le trousseau GNOME (`secret-tool`) une fois accepté, redemandé avec « peut-être
  changé » s'il est refusé ; connexion sans mot de passe système (polkit : session locale active). Profil réel créé à ta
  demande dans `~/.config/qs-desktop.local/openconnect.json` (600). Tests : `test-openconnect.py` PASS (scénarios du trousseau
  ajoutés), démarrage complet du banc sans nouvel avertissement.
- Bureau relancé à 13:06 par une demande IPC (« Exiting due to IPC request », sans plantage ni action de ma part).
- Vérifié à la main (toi, 2026-12-03) : connexion depuis le panneau (mot de passe une fois, Duo, plus de polkit), tunnel
  complet IPv4, DNS du VPN, trafic par le tunnel, rien sur disque ; déconnexion par l'interrupteur (routes et DNS remis) ;
  reconnexion avec le seul Duo (mot de passe du trousseau).
- Revue de code en boucle (`/code-review high`, fichiers entiers), chaque constat reproduit sur banc avant correction :
  - passe 1 : annulation pendant la lecture du trousseau puis autre profil → mot de passe du premier envoyé au serveur du
    second (étape gardée jusqu'à la fin du processus, `secret-tool` sans `sh`) ; déconnexion bloquée sur « Disconnecting… »
    si l'outil ne reconnaît plus le tunnel (`openconnect` mis à jour : exécutable « (deleted) » toléré ; interface sans
    tunnel reconnu : échec) ; profil connecté reconnu par l'hôte seul (deux profils d'un hôte, passerelle qui redirige :
    profil lancé retenu dans l'état local) ; champ du formulaire prérempli ou saisie perdue ; messages de connexion laissés
    dans `/run` si le tube est fermé (`trap`) ; étape d'`install.sh` ajoutée à `test-install.py`.
  - risque signalé par la passe 1, ta décision : connexion sans mot de passe limitée aux serveurs des profils (liste root
    `/etc/qs-desktop/openconnect-servers`, écrite par `openconnect-setup.sh`), certificat vérifié par le système (plus
    d'empreinte venue de l'appelant : `--servercert` coupait la vérification par les autorités ; certificat du serveur
    réel vérifié par GnuTLS et par OpenConnect sans empreinte, poignée TLS seulement).
  - passe 2 : délai d'attente du tunnel relancé à tort (tunnel tombé seul puis reconnexion lente : échec annoncé) ;
    commande qui ne démarre pas (étape bloquée jusqu'au rechargement) ; mot de passe enregistré refusé renvoyé à chaque
    essai (verrouillage du compte) ; codes 126/127 de `timeout` pris pour un refus polkit ; interrupteurs `locked` (focus
    clavier) ; test d'annulation qui n'attendait pas la fin du processus. Le banc appelle désormais le faux `secret-tool`
    par son chemin : une version intermédiaire du test a lancé une fois le vrai (recherche d'une entrée fictive, rien lu
    ni écrit).
  - passe 3 : passerelle différente du serveur (portail GlobalProtect, redirection) refusée après le mot de passe et la
    MFA (champ `gateways` du profil, ajouté à la liste ; vérifié avant pkexec) ; liste créée après le démarrage jamais
    relue (relue à l'ouverture du panneau) ; mot de passe refusé renvoyé après un rechargement ou par un autre profil du
    même compte (refus par entrée du trousseau, dans l'état local) ; liste tirée aussi des profils que le panneau ignore
    (même validation par `jq`) ; installation en root sans sudo ni pkexec qui vidait la liste (refusée) ; `jq` vérifié
    avant toute copie ; déconnexion impossible annoncée comme échec de connexion ; `test-install.py` lisait tes vrais
    profils (`$HOME` du test désormais ; l'hôte n'est apparu que dans une sortie capturée, rien envoyé ni écrit). Le
    « rechargement » du banc ne rechargeait rien (date du fichier seule) : attendu désormais dans le journal, et ce
    scénario passé à tort en passe 1 est maintenant réel.
  - passe 4 : refus du mot de passe oublié dès l'acceptation du nouveau, même non enregistré (trousseau verrouillé :
    l'ancien aurait été renvoyé ; oublié désormais quand `secret-tool store` réussit) ; filtre `jq` complété (fichier qui
    n'est pas une liste, `user`, `group`, `formEntries`, nom en double) ; passerelles du profil vérifiées avant le mot de
    passe ; `kill` d'un tunnel tombé entre-temps toléré ; désinstallation poursuivie si la déconnexion échoue (ces deux
    derniers sans scénario de banc : une ligne chacun).
  - passe 5 : plus que des défauts négligeables, laissés en l'état (à corriger avec la prochaine retouche) : `kill -TERM`
    d'un tunnel fini juste après les 10 s d'attente non toléré (fausse erreur de déconnexion) ; `$` de `jq` qui accepte
    une fin de ligne finale dans un champ (profils écrits à la main seulement) ; chemin du serveur avec `( ) ! ; ' * #`
    accepté par le panneau, refusé par l'outil après la MFA ; `/usr/local/lib/qs-desktop` vide laissé par la
    désinstallation.
- À tester à la main : connexion après la liste des serveurs (certificat vérifié par le système, sans empreinte) ;
  rechargement du bureau tunnel ouvert (tunnel et profil conservés) ; sur terrier : onglets inchangés
  tant qu'`openconnect` n'y est pas installé (constaté, 2026-12-04).
- terrier équipé (2026-12-04, ton accord) : `openconnect` installé, profil copié du laptop, `openconnect-setup.sh install`.
  À tester à la main : profil KAUST dans l'onglet VPN, première connexion (mot de passe gardé dans le trousseau de
  terrier, Duo).

## Batterie : note sur la charge en cours (2026-12-03)

- Signalé : en passant de « Full charge » à « Preserve » à 69 %, la recharge continue. Pas de défaut : préréglage UPower et
  noyau en `Custom` 50–80 %, le firmware Dell poursuit une charge en cours jusqu'au seuil d'arrêt (hystérésis normale).
- Texte de la carte complété : « A charge in progress continues to 80 % ». Banc `test-charging.py --no-native-keyboard`
  (pywayland absent sur le laptop), échelles 1 et 1,5 : contrôles fonctionnels réussis, capture vérifiée ; seul
  avertissement du journal, celui de Quickshell compilé contre Qt 6.12.0 (déjà reporté). Bureau réel rechargé, vivant.
- `python-pywayland` (dépôt `extra`) ajouté à `deps/arch-pacman.txt`, donc installé par `install.sh`, et installé sur le laptop
  à ta demande. `test-charging.py` en mode natif (Sway 1 et 1,5, Hyprland) : focus réel, Tab / Entrée / Espace réussis ; même
  avertissement Qt seul en fin de test. `test-install.py` : 0 échec.
- À vérifier à la main : arrivée à 80 %, état « Connected · Not charging ».

## Journal de démarrage : portails sous Sway, entrées SteamVR (2026-11-28)

- Revue de `journalctl -b` et du journal Quickshell de terrier : aucune unité en échec.
- Portails : sous Sway, `GlobalShortcuts` et `InputCapture` absents de `sway-portals.conf` (paquet sway) faisaient choisir
  `hyprland.portal` (`UseIn=sway`) et lançaient `xdg-desktop-portal-hyprland`. Corrigé nativement par
  `dotfiles/xdg-desktop-portal/sway-portals.conf` (fichier système repris, ces deux interfaces à `none`), lié par `install.sh`
  (`test-install.py` : 0 échec). Portails `-wlr`, `-gtk`, `-hyprland` ajoutés à `deps/arch-pacman.txt`. Sur terrier : lien créé à la
  main (un `install.sh` complet remplacerait d'autres configs locales), service relancé ; sélecteur de fichiers, partage d'écran,
  capture et thème sombre servis, plus d'avertissement `UseIn`, xdph arrêté. Hyprland inchangé (`hyprland-portals.conf` système).
- Journal Quickshell : 60 avertissements `desktopentry` dus à une tabulation finale dans trois entrées SteamVR du compte
  (`~/.local/share/applications/valve-*`), hors dépôt ; octet retiré. Instance jetable : 226 entrées, aucun avertissement.
  SteamVR peut les réécrire.
- Reportés (ton choix) : Quickshell compilé contre Qt 6.12.0, Qt en 6.12.1 (attendre la recompilation d'Arch) ;
  `wireless-regdb` absent ; câble USB de l'onduleur débranché (`apcupsd` en `COMMLOST`, port `1-10` en `error -71`) ;
  mDNS en double (avahi et systemd-resolved).
- À tester à la main : un partage d'écran et une boîte « Ouvrir » (Chromium) sous Sway ; une session Hyprland, pour confirmer que
  rien n'a bougé.

## GRUB : noyau standard par défaut (2026-11-22)

- Choix explicite de l’utilisateur : démarrer par défaut sur le noyau standard. Surcharge native de GRUB
  avec l’identifiant stable `arch-linux.efi`, indépendante de l’ordre du menu et des fichiers gérés par Horizon.
- Quatre UKI vérifiées : standard 7.3.5 et LTS 6.18.64, avec leurs secours ; sections noyau comparées aux fichiers
  installés. Sauvegarde préalable, génération temporaire, syntaxe GRUB validée et remplacement atomique du menu.
  Aucun `next_entry` actif ; entrées LTS et secours conservées. Aucun paquet, initramfs ou firmware modifié.
- Aucun redémarrage lancé ; le noyau courant reste le LTS 6.18.63 jusqu’au prochain démarrage. Bureau réel vivant.
  L’effet du noyau standard sur les décrochages liés à la recharge reste à vérifier après ce démarrage.

## Recharge : diagnostic des décrochages audio (2026-11-22)

- Comparaison de quatre chemins, chacun répété : Chromium via PipeWire-Pulse et lecture native PipeWire,
  vers casque Bluetooth et haut-parleurs ALSA. Même fichier PCM à faible amplitude ; quantum réellement vérifié
  à 1024 échantillons / 48 kHz. Témoins de 20 s sans nouvelle erreur pour les huit essais.
- Décrochages aux bascules sur les quatre chemins, y compris sans navigateur et sans Bluetooth. Retards de déclenchement
  de graphe atteignant 241 ms ; traitement des pilotes au plus 3,14 ms. Défaut reproduit sans trace noyau active.
- Trace ftrace dédiée : huit bascules observées, une écriture de chaque attribut par bascule, sans répétition anormale.
  Seuil de départ : 8,68–13,05 ms ; seuil d’arrêt : 89,38–106,14 ms ; mode : 86,09–122,20 ms.
  Durées longues retrouvées dans dell_smbios_wmi_call, via UPower. Chemin noyau / firmware Dell localisé ;
  attente du pilote et blocage interne du firmware non encore départagés. Aucune interruption SMI globale démontrée.
- Diagnostics et rapport conservés dans `.shots/charging-audio/`. Première collecte JSON perdue puis reprise correctement ;
  ses essais ne figurent pas dans les huit mesures comparatives. Aucun correctif de production ni réglage de latence,
  codec ou priorité appliqué. Aucun paquet, firmware ou redémarrage. Sondes arrêtées, instance ftrace retirée,
  mode préservation, sortie et volumes initiaux rétablis ; bureau réel vivant.

## Batterie : relectures sans scintillement (2026-11-22)

- Relectures périodiques séparées du chargement initial et des écritures : les tuiles restent utilisables et ne pâlissent
  plus ; le texte explicatif, le focus et la hauteur restent stables. Choix pendant une lecture lente appliqué ensuite,
  commandes toujours sérialisées. Cadence et politique de recharge conservées.
- Régression reproduite sur le code initial : boutons estompés, focus perdu et hauteur variant de 20 px à chaque lecture.
  Nouveau test en échec sur cet état, puis réussi avec la correction, y compris sur un déclenchement du timer réel.
- Tests de la carte sur Sway et Hyprland, échelles 1 et 1,5 : PASS. Changements de mode, refus d’autorisation sans boucle,
  erreurs de lecture, transitions rapides secteur / batterie et persistance après relance : PASS sur contrôleur simulé.
  Captures vérifiées dans `.shots/battery-flicker/`. Aucune action sur la batterie réelle ni installation de paquet.
- Option de banc `--no-native-keyboard` : touches synthétiques et contrôles visuels sans pywayland ; mode natif par défaut
  conservé. Clavier / activation natifs non revérifiés ici, module absent. Aucun nouvel avertissement QML sur les bancs.
- Déployé : rechargement automatique confirmé, même instance réelle vivante et aucune nouvelle erreur QML.
  Mode préservation confirmé sans erreur ; bancs arrêtés.

## Angles droits pour les cadres Quickshell sous Sway (2026-11-21)

- Rayon extérieur nul sous Sway pour les groupes de la barre, les panneaux, le menu, le lanceur, les notifications,
  l’OSD et la barre d’outils de capture. Les fonds de survol de la barre suivent son cadre. Les cadres sous Hyprland et
  les éléments intérieurs des deux bureaux reprennent leurs rayons habituels.
- Comparaison avant/après sur Sway headless et Hyprland imbriqué, aux échelles 1 et 1,5. Contrôle des quatre coins
  sur les surfaces concernées, du survol de la barre et d’une liste intérieure. L’affichage de la barre d’outils
  de capture a été forcé sur le banc pour contrôler le cadre indépendamment du flux de capture.
- Démarrage complet et six rechargements réussis sur chaque banc. Carte batterie et ouverture/fermeture depuis la
  barre et les réglages validées aux deux échelles et sur les deux compositeurs. Captures dans `.shots/coins-quickshell/`.
- Rechargement du bureau Hyprland réel confirmé au même PID et sans nouvelle erreur QML observée. Une barre et un fond
  sont présents sur chacun des trois écrans. Bancs arrêtés.

## Batterie : carte entièrement validée sur banc (2026-11-21)

- Tests étendus avec les vrais BatteryModule, SettingsButton, Panels / LazyLoader, BatteryPanel et Charging : ouverture
  par clic depuis l’icône et le pourcentage des réglages, aperçu au survol / épinglage, clic extérieur et Échap.
- Clavier Wayland virtuel privé : fenêtre réellement active selon le compositeur, parcours Tab jusqu’aux deux tuiles,
  Entrée / Espace sans focus forcé par le test. Clics des deux modes et Retry ; boutons désactivés pendant une commande,
  configuration absente sans écriture, module masqué sans batterie et informations de santé absentes correctement omises.
- Matrice Sway headless / Hyprland imbriqué, échelles 1 et 1,5 ; captures vérifiées. Scénarios de recharge, erreurs,
  transitions rapides et persistance conservés. Aucun changement du code de production, nouvelle dépendance uniquement
  de banc documentée (python-pywayland / xkbcli / XML Wayland), protocole officiel wlroots embarqué avec sa licence.
- Diagnostic Qt textinput déjà connu (« Trying to disable … but … is focused ») distingué des erreurs de scène ;
  aucune nouvelle erreur QML. Les contrôles graphiques ne demandent plus de validation manuelle à l’utilisateur.
  Seules l’observation de la régulation réelle et la persistance au prochain démarrage normal restent hors du banc.

## Batterie : validation distante complémentaire sans redémarrage (2026-11-21)

- Laptop verrouillé : bascule réelle préservation → pleine charge standard confirmée, relance du seul Quickshell par le
  compositeur, pleine charge conservée après relance, puis préservation 50–80 % rétablie. Confirmation indépendante par
  le client UPower et les seuils / mode sysfs à chaque étape ; aucune erreur. Verrou conservé, session graphique locale.
- Préparation système en simulation : configuration existante reconnue, mode courant préservé. UPower actif et lancé
  à la demande par D-Bus (unité non activée explicitement : comportement attendu, pas un défaut de démarrage).
- Le verrou ne bloque pas SSH ni les contrôles matériels. Il interdit l’ouverture de la carte par-dessus la session verrouillée ;
  focus et interactions sont désormais validés sur banc avec les vrais composants et le focus natif du compositeur.
  La régulation à 80 % après une décharge naturelle reste une observation physique ; aucune décharge forcée.
- Validation distante finale après authentification sudo dans un terminal SSH avec TTY : **code 0**. UPower redémarré
  en préservation puis en pleine charge ; Quickshell brièvement figé pendant chaque relance afin de confirmer la reprise
  du démon avant toute correction possible par le bureau. Dans les deux modes, matériel et préréglage UPower 50–80 %
  conservés, reconnexion du bureau sans erreur. Réinstallation inchangée également testée dans les deux modes.
- Sauvegarde initiale relue avec privilèges : complète pour l’ancien format finalisé, appartenant à root et protégée ;
  état UPower persistant de préservation confirmé. Préréglage installé et propriété udev CHARGE_LIMIT contrôlés.
  Tests de sauvegarde / restauration en racine jetable aussi réussis directement sur le laptop.
- Préservation Custom 50–80 % rétablie et relue après fin du test ; bureau vivant, laptop toujours verrouillé, UPower actif.
  Ticket sudo invalidé par le script, scripts temporaires retirés, diagnostics privés exclus du dépôt.
  Toutes les vérifications distantes prévues sans redémarrage sont terminées. Restent les contrôles physiques décrits
  ci-dessus et la persistance au prochain démarrage normal ; aucun redémarrage du laptop ni décharge forcée.

## Batterie : corrections après revue (2026-11-21)

- Transitions d’alimentation suivies directement par UPower, même pendant une lecture ou écriture : un retour secteur
  rapproché revient à 80 %, sans qu’une réponse ancienne rétablisse le départ à 100 %. Écritures d’état rapprochées regroupées.
- Sauvegarde système complète publiée par renommage avant toute modification ; manifeste explicite des fichiers présents
  ou absents. Échec d’une copie : aucun état partiel publié. Restauration incomplète refusée avant toute modification ;
  installations anciennes finalisées compatibles, anciennes sauvegardes partielles refusées.
- Erreurs de lecture et d’action distinctes : rétablissement de lecture visible sans effacer un refus d’autorisation.
- Contre-épreuves de la revue reproduites avant correction. Tests étendus : transitions natives pendant lecture / écriture,
  réponse périmée, reprise après erreur, échecs des deux copies, sauvegarde manquante et compatibilité ancienne.
- Validation : recharge aux échelles 1 et 1,5 PASS, alertes batterie PASS, bureau complet et six rechargements isolés PASS
  (diagnostics des backends absents et avertissement Tailscale déjà connus du banc). Rendu inchangé vérifié sur capture.
  Dernière passe : aucun autre défaut significatif identifié dans le périmètre revu ; aucune dépendance ni permission ajoutée.
- Déployé sur desktop puis laptop. Desktop conservé vivant pendant le remplacement ; laptop relancé par son compositeur
  dans la session locale, verrouillage conservé. Mode préservation appliqué, seuils réels 50–80 %, aucune erreur de recharge.
  Avertissement Qt textinput déjà connu au retour du verrou ; aucun nouveau diagnostic QML de la carte ou du service.
  Aucun paquet, firmware ou redémarrage système. Bancs arrêtés, archive personnelle non suivie du laptop conservée.
  Interactions de la carte désormais validées sur banc ; persistance au prochain démarrage normal toujours à observer.

## Carte batterie : préservation et départ (2026-11-21)

- Carte dédiée partagée entre écrans, aperçu / clic sur la batterie et accès depuis les réglages : niveau, alimentation,
  limite confirmée, deux tuiles de recharge et détails disponibles (santé, température, cycles, capacité, autonomie).
  Style des panneaux existants, aucune valeur graphique ajoutée ; captures simulées à échelles 1 et 1,5 validées.
- Préservation 50–80 % par défaut ; départ temporaire à 100 % en mode standard. Départ armé hors secteur conservé au
  branchement de préparation ; retour à la préservation après débranchement puis rebranchement. Choix / dernière alimentation
  conservés après relance. Limite connue : des transitions entièrement effectuées bureau arrêté ne sont pas observables.
- API UPower native, client Gio ponctuel car Quickshell 0.3.2 n’expose pas les méthodes / propriétés nécessaires. Confirmation
  des seuils et du mode par sysfs avant succès ; erreurs visibles, aucune boucle de reprise automatique après un refus.
  Ni démon ajouté ni nouvelle règle de privilèges. Les actions natives nécessitent une session graphique locale active.
- `battery-setup.py`, intégré aux étapes système install / uninstall, prépare le préréglage UPower et les seuils du contrôleur
  compatible. Sauvegarde / restauration initiales, mode de départ préservé au second passage, simulation et racine isolée.
  Aucune décharge forcée, aucun firmware appliqué, aucun paquet ajouté. Documentation et dépendances mises à jour.
- Tests : carte réelle sur Sway isolé à 1 et 1,5, transitions / arming / relance complète / refus sans faux succès ni boucle,
  clavier / aperçu / Échap PASS. Client : écriture ignorée et refus détectés. Préparation : dry-run, installation, répétition,
  retrait et matériel absent PASS ; sélection réelle de l’étape par install.sh avec batterie simulée PASS.
- Régressions : alertes batterie PASS ; démarrage complet et six rechargements du bureau Sway PASS. Test général de barre :
  échec de largeur à 1280 px, reproduit exactement sur le code inchangé (mêmes dimensions). Installateur complet sur le
  laptop : **0 échec**. Sur l’hôte de développement, seul le dry-run Plymouth échoue faute du prérequis installé ;
  contre-vérification sur le laptop réussie, aucun paquet ajouté pour les tests.
- Carte déployée sur le laptop ; bureau relancé depuis le compositeur dans la session graphique locale active
  (une relance depuis SSH hérite sinon d’une session distante, incompatible avec les permissions UPower natives).
  Préparation système effectuée après authentification dans un terminal SSH avec TTY ; ticket sudo invalidé ensuite.
  Bascule réelle préservation → pleine charge standard → préservation vérifiée par UPower et sysfs, sans erreur après
  correction du retour D-Bus vide de l’action (test ajouté). Préservation laissée active, aucun redémarrage lancé.
  Laptop verrouillé / écran en veille à la fin : ouverture de carte volontairement refusée par le verrou ; rendu et interactions
  validés sur banc seulement. Persistance après redémarrage complet à contrôler au prochain démarrage normal.
  Mesures privées et captures réelles exclues du dépôt.

## Mise à jour du laptop depuis le dépôt (2026-11-21)

- Dépôt avancé de 39 commits, de `12cf999` à `c030c24`, par fast-forward. Aucun fichier suivi modifié localement ;
  archive ZIP non suivie conservée. Copie isolée préparée avant de toucher au bureau réel.
- Banc Sway : démarrage complet et six rechargements PASS. Banc Hyprland : scénarios Bluetooth / FileOps PASS,
  démarrage et six rechargements effectués sans erreur de chargement ni avertissement Bluez / FileOps ; le test strict
  échoue sur des avertissements de démontage Idle / Schedule. Contre-épreuve sur l'ancien code : avertissement Idle
  également présent, ainsi que les anciens avertissements Bluez / FileOps ; fichiers Idle / Schedule inchangés.
  Réserve de test conservée, pas de correction de ces services dans cette mise à jour.
- Déploiement avec arrêt bref de Quickshell pendant le remplacement des fichiers, puis relance ciblée et rechargement
  natif de la configuration Hyprland. Deux écrans et répartition des espaces conservés ; aucune erreur de configuration.
- Simulation complète de l'installateur réussie. Les 119 paquets requis étaient déjà présents. `install.sh --yes` exécuté
  dans un terminal utilisateur, configurations et étapes système appliquées, copie du greeter actualisée. Un réglage
  Chromium reporté car navigateur rouvert a été repris après fermeture par `--no-system --no-packages --yes` : code 0,
  aucune étape reportée. Exception de zoom Bitwarden relue à 0 (100 %). Le lanceur temporaire de suivi avait mal enregistré
  le premier code de sortie ; retiré, contrôle du dernier passage effectué directement par subprocess.
- Nouvelle règle audio WirePlumber liée et service relancé pour l'activer ; PipeWire / WirePlumber et services système
  contrôlés actifs. Bureau réel vivant, deux barres / fonds, aucune erreur QML ni erreur de configuration Hyprland après
  installation. Capture privée de la barre dans `.shots/laptop-update-20261121-bar.png` ; bancs et copie isolée retirés.
- Aucun firmware appliqué dans cette mise à jour. Politique de batterie inchangée ; questions sur sa gestion à traiter
  ensuite avec l'utilisateur. Réglages et données personnels conservés ; journaux bruts et captures non versionnés.

## Outils BIOS / firmwares et diagnostic SSD du laptop (2026-11-21)

**État actuel : reprise du dock terminée, paquet 01.01.17 activé, aucun composant du dock proposé à la mise à jour.
Hub RTS5 actif en 1.23 ; écrans / clavier / souris validés et réseau / charge contrôlés. Secure Boot / dbx inchangés.
Outils installés et installateur publié ; bilan SSD bon. Détail de la vérification finale ci-dessous.**

- Plan approuvé : `install.sh` ajoute `fwupd` et `smartmontools` avec les profils d'énergie quand une batterie est détectée,
  pour les profils travail et jeux. Dépendances et documentation mises à jour ; aucun modèle Dell codé en dur.
  L'installateur fournit les outils sans appliquer de firmware ni activer `smartd`. Restic / Samba reportés à la demande
  de l'utilisateur, partage du travail pas encore disponible.
- Test de sélection ajouté à `test-install.py` : batterie présente / absente, deux profils, paquets manquants / déjà
  installés, unicité et `--no-packages`, avec matériel et commandes de paquets simulés. Test complet en copie et HOME
  jetables : **0 échec** ; syntaxe Bash et `git diff --check` OK. Premier passage bloqué par les sockets D-Bus du bac à sable ;
  relance autorisée avec bus privé réussie. Aucun changement QML ni test de compositeur nécessaire.
- Laptop réel : Dell Pro 14 PC14250, BIOS 1.19.0 (2026-09-02). Après autorisation exceptionnelle explicite de sudo par
  l'utilisateur absent du laptop : demande polkit transitoire arrêtée, installation ciblée avec `sudo -n pacman` réussie.
  `fwupd 2.1.10-1`, `smartmontools 7.5-2` et cinq dépendances officielles installés (46,88 Mio). Aucun firmware appliqué
  pendant cette installation des outils.
- Inventaire fwupd effectué : BIOS, SSD KIOXIA EG6 (11600106), TPM et dock Dell SD25TB4 notamment. Secteur présent,
  batterie à 100 %. `smartd` inactif / désactivé ; bureau PID 201448 conservé, aucun service système en échec ; fwupd ne
  signale aucun redémarrage nécessaire. Pas de changement QML, de réglage BIOS ou de règle sudoers.
- Authentification finalement effectuée par l'utilisateur dans un terminal GNOME sur terrier, SSH avec TTY vers le laptop.
  Bilan `smartctl -x -j` et rafraîchissement LVFS réussis ; ticket sudo de ce terminal invalidé en fin d'intervention.
  L'exception sudo de cette intervention ne modifie pas les consignes permanentes du dépôt.
- SMART : état PASSED, avertissement critique 0, température 29 °C, usure estimée 0 %, réserve 100 %, aucune erreur média
  ni entrée au journal d'erreurs. Deux autotests courts anciens terminés sans erreur, un ancien interrompu ; aucun test
  nouveau lancé. 42 arrêts non propres cumulés, à surveiller ; ces mesures n'excluent pas un défaut de contrôleur / pilote.
- Catalogue LVFS actualisé : BIOS 1.19.0 et SSD 11600106 correspondent aux dernières versions publiées pour ces composants.
  Huit mises à jour proposées : dock MST 9.03.004 → 09.04.03, PD 1.24.0.0 → 01.37.00.00, paquet dock 1.0.1.0 → 01.01.17.01,
  hubs Gen2 1.13 → 01.17 et 1.20 → 01.23, gestion distante 1.9.0.0 → 02.03.07.00, EC SD25TB4 1.0.4.0 → 01.00.11.01 ;
  UEFI dbx 20260402 → 20260707. Secure Boot actuellement désactivé. Capot fermé, dock et Wi-Fi présents.
- Avant l'accord restreint au dock, l'approbation automatique a rejeté la commande globale `fwupdmgr update --assume-yes`,
  estimant l'autorisation générale insuffisamment précise pour les firmwares du dock et dbx, et le mode différé non confirmé.
  Aucun contournement ; accord explicite et vérification effective de `dell_kestrel.UpdateOnDisconnect` obtenus ensuite
  pour le dock seulement, voir ci-dessous. Le manuel installé 2.1.10 documente le défaut true.

### Dock seul : préparation partielle, erreur USB (2026-11-21)

- L'utilisateur a ensuite autorisé explicitement les mises à jour du **dock uniquement**, en excluant Secure Boot / dbx.
  Terminal SSH avec saisie privée du mot de passe sudo ; contrôle préalable de la configuration effective
  `dell_kestrel.UpdateOnDisconnect=true` et du paquet fwupd 2.1.10-1, sans changement de configuration. Aucun redémarrage
  automatique autorisé, aucun contournement des contrôles fwupd. L'approbation automatique a accepté ce périmètre restreint.
- Première commande ciblant MST 09.04.03 : paquet Dell 01.01.17 chargé, `Successfully installed firmware`, puis activation
  annoncée au débranchement USB-C. Seconde commande ciblant PD 01.37.00.00 : paquet Dell 01.01.15 chargé, échec
  `failed to erase spare bank: failed to SetReport: USB error: Pipe error [-9]`. Script arrêté immédiatement ; les cinq
  commandes suivantes n'ont pas été exécutées, ticket sudo invalidé. Script temporaire retiré pour éviter une relance.
- **Correction d'interprétation** : le message utilisateur initial attribuait l'échec au PD d'après l'étape du script.
  L'historique natif identifie en fait **RTS5 Gen 2 USB Hub (01.23)**. fwupd élargit les commandes ciblées aux composants
  du même paquet composite ; l'enchaînement de versions par composant a donc préparé deux ensembles successifs.
  La reprise doit traiter ces paquets composites, et non supposer une écriture strictement limitée à l'identifiant demandé.
- État après arrêt : paquet global lu 1.1.17.1 ; autres versions actives encore anciennes. Historique de préparation réussi
  pour hub RTS0 Gen2 01.17, PD 01.37.00.00, gestion distante 02.03.02.00, EC 01.00.10.01, MST 09.04.01 ; échec RTS5 01.23.
  Certaines versions préparées sont donc celles du second paquet et pas les versions cibles initiales du premier.
  **Mise à jour partielle, activation et bon fonctionnement après activation non validés.** Aucune nouvelle écriture,
  rétrogradation, activation, coupure de courant ou déconnexion commandée après l'erreur.
- Laptop encore accessible, Ethernet eth0 up / carrier 1, Quickshell PID 201448 conservé, secteur / batterie 100 %, aucun service système en échec,
  BIOS 1.19.0 et dbx 20260402 inchangés. L'absence de redémarrage requis pour le laptop ne valide pas l'état du dock.
- Cas analogue avec exactement cette erreur sur un WD25 (modèle différent) :
  https://github.com/fwupd/firmware-dell/issues/256 ; ce témoignage ne démontre pas la cause sur le SD25TB4 présent.
  **À reprendre auprès du dock** : examiner l'état préparé avant activation, vérifier ensuite USB / Ethernet / écrans et
  choisir une suite cohérente avec le paquet composite. Ne pas tenter une rétrogradation à distance sur la base de ce seul cas.

### Demande de retentative : inspection du paquet complet (2026-11-21)

- L'utilisateur demande de retenter les composants manqués, inquiet pour le dock. Audit uniquement, **aucune nouvelle
  écriture ni activation**. Il confirme que personne ne peut intervenir physiquement au bureau pour le moment.
  État relu identique : échec RTS5 Gen2, anciennes versions actives, paquet global 1.1.17.1. Ethernet eth0 up / carrier 1,
  secteur présent, batterie 100 %, Quickshell PID 201448 conservé, aucun service système en échec.
- Paquet officiel complet 01.01.17 téléchargé dans un répertoire temporaire privé et inspecté hors du laptop, sans exécuter
  de binaire fourni. SHA-256 conforme aux métadonnées LVFS :
  `26d8e1e9eb16ff5d1c9c6e57336ea5dce2d82c4438c819e7d553ecb2110fe20f`.
  Le CAB contient **déjà les sept versions cibles** : paquet 01.01.17.01, MST 09.04.03, PD 01.37.00.00, hubs 01.17 / 01.23,
  RMM 02.03.07.00 et EC 01.00.11.01. Son README préconise l'installation du CAB complet par fwupdmgr. La sélection
  de versions par composant dans le catalogue n'impliquait pas qu'il faille installer plusieurs CAB : erreur de méthode
  reconnue et expliquée à l'utilisateur. La seconde installation 01.01.15 était inutile pour disposer des images cibles.
- Réponse du mainteneur Dell/fwupd à une erreur similaire sur WD25 : déconnexion physique puis reconnexion avant de relire
  les versions, https://github.com/fwupd/fwupd/issues/9215. Autre modèle ; ce n'est pas une preuve de la cause présente.
  Le plugin installé utilise l'activation différée : une nouvelle écriture avant vérification après reconnexion ne permet
  pas de valider l'état préparé. Pas de relance aveugle, pas de forçage ni de rétrogradation à distance.
- Reprise **avec présence physique** : ouvrir le capot pour garder le laptop utilisable lors de la perte du dock ; confirmer
  qu'aucune écriture n'est en cours ; suivre l'activation au débranchement USB-C en maintenant l'alimentation du dock pendant
  cette activation, attendre sa fin puis reconnecter et relire toutes les versions. Vérifier USB / Ethernet / écrans.
  Décider seulement alors d'une réapplication cohérente du CAB complet 01.01.17 avec les contrôles natifs fwupd. Si une
  réinitialisation électrique est nécessaire ensuite, la distinguer de l'activation afin de ne pas couper une écriture en cours.

### Reprise du dock : paquet complet installé et activé (2026-11-21)

- Après activation de la préparation initiale, les versions actives confirmaient une installation encore partielle.
  Réapplication du **seul CAB complet 01.01.17**, dont le SHA-256 a été contrôlé avant écriture ; son contenu regroupe
  toutes les images nécessaires. Une seule commande native `fwupdmgr local-install <CAB complet> <identifiant du paquet dock>`,
  mode différé confirmé, contrôles de sécurité conservés, aucun `--force`, aucune autre archive ni sélection globale.
- Résultat : `Successfully installed firmware`, code retour 0. Historique natif en succès pour les sept composants,
  y compris RTS5 01.23 ; cible RMM 02.03.07.00 également en succès. L'ancienne erreur de préparation RTS5 est résolue.
- Activation physique après confirmation fwupd idle : USB-C retiré, alimentation du dock conservée ; message de fin
  d'activation réussi puis reconnexion. Fonctionnement écran / clavier / souris confirmé, Ethernet et charge contrôlés.
- Versions actives relues : paquet 1.1.17.1, MST 9.04.003, PD 1.37.0.0, RTS0 Gen2 1.17, RTS5 Gen2 1.23, EC 1.0.11.1.
  LAN 2.27, RTS0 Gen1 1.17 et Thunderbolt 44.83 conservés. RMM n'est plus énuméré séparément après reconnexion, même avec
  `--show-all` : succès d'installation confirmé dans l'historique, mais pas de seconde lecture indépendante de sa version.
- `get-updates` ne propose plus aucune mise à jour du dock ; seule dbx reste proposée et n'a pas été touchée.
  Aucun redémarrage système nécessaire, bureau actif et aucun service système en échec. Les scripts temporaires de flash
  ont été retirés après succès, tickets sudo invalidés ; journaux bruts privés exclus du dépôt.
- Leçon retenue : pour ce dock composite, utiliser un paquet complet cohérent, activer et contrôler les versions avant
  toute autre écriture. Ne pas enchaîner plusieurs CAB sur la base des versions présentées par composant.

## Notifications : revue en série (2026-11-20)

- Passe 1 : fichiers complets relus (cadre / panneau, liste / lignes, média, service Notifs, thème, tests et documentation).
  Aucun défaut important établi dans le dimensionnement ni la limite de 100 entrées. Le test clavier initial vérifiait
  seulement la présence d’un focus : ajouté parcours Tab jusqu’à la notification la plus ancienne, défilement pour la rendre
  accessible, commandes fixes et fermeture Échap. Ajout d’une rafale de 105 notifications D-Bus natives et vérification
  de l’éviction des cinq premières, des silencieuses suivies et de leur nettoyage.
- Incident pendant l’extension du test : les nouveaux clients gdbus ont hérité du bus réel, tandis que le serveur du banc
  était sur son bus privé. 105 messages « Review / Native N » ont rempli l’historique réel et évincé ses 20 anciennes entrées.
  Erreur annoncée à l’utilisateur ; messages de test seuls supprimés ensuite par une commande temporaire validée sur banc,
  retirée immédiatement après usage. Historique réel à 0 après nettoyage ; anciennes entrées non récupérables par le service
  (pas de sauvegarde de l’historique). Aucun historique personnel n’a été exporté ni versionné.
- Protection du test : adresse D-Bus réellement créée par dbus-run-session reprise par les clients ; refus du bus hérité,
  contrôle du PID propriétaire de org.freedesktop.Notifications avant la rafale, indépendamment des assertions Python.
  Contre-épreuve avec PID destinataire erroné injecté : arrêt avant tout envoi PASS. Disponibilité au démarrage et après
  rechargement attendue explicitement plutôt que supposée après un délai fixe (« Not ready » observé pendant le nettoyage).
- Passe 2 : test étendu PASS sous Sway isolé 720 px et Hyprland imbriqué à échelle 1,5 ; aucune erreur / alerte de scène.
  Relecture des chemins d’arrivée, expiration, éviction, nettoyage et restauration ; aucune autre anomalie significative.
- Passe 3 : relecture finale des fichiers et des nouvelles protections, aucune autre correction nécessaire. Arrêt de la boucle.
  Aucun changement du QML de production conservé ; le service temporaire de nettoyage a été retiré. Limites mineures :
  rendu du banc encore attendu brièvement entre les interactions, pavé tactile physique à confirmer à l’usage.
- Bureau réel PID 314028 conservé, trois barres / trois fonds, aucun banc restant. Aucun changement de compositeur, aucune
  action NordVPN. Captures de revue à données factices : `.shots/notifications-review-sway-1.png` et
  `.shots/notifications-review-hyprland-1.5.png`. Incidents Bluetooth / Qt textinput déjà connus inchangés.

## Notifications : hauteur adaptée et historique étendu (2026-11-20)

- Choix validés : hauteur selon le contenu, jusqu’à 10 px du bas de l’écran ; historique de 100 entrées au lieu de 20.
  Le plafond local de 400 px est remplacé par la place disponible sous le titre, la carte média et les commandes fixes.
  Compteur « Recent », retour en haut à l’ouverture et position bornée après suppression / changement de hauteur.
- Barre native Qt Quick Controls Basic, visible seulement en débordement, glissable ; valeurs de la charte du menu
  d’applications reprises dans Theme.notificationCentre, gouttière constante, sans animation. Aucun paquet ajouté.
  PanelFrame expose seulement la hauteur disponible ; le fonctionnement des autres panneaux est conservé.
- Test ciblé ajouté : vrais panneau / Notifs sur bus privé, média et session factices ; Sway 720 / 1200 px à échelle 1,
  1080 px à échelle 1,5 et Hyprland imbriqué 1200 px à échelle 1,5 PASS. Avec / sans média et DND, molette, glissement,
  dépliage, suppression en fin de liste, nettoyage, plafond de 100 / éviction de la 101e, persistance au rechargement,
  aperçu sans marquage vu puis ouverture épinglée et navigation clavier. Aucun avertissement de scène sur le banc ciblé.
  QtTest retiré de la fixture avant le rechargement : singleton non rechargeable par Quickshell.
- Bureau complet sur copie : test lifecycle, démarrage puis six rechargements sous Sway et Hyprland PASS. Diagnostics
  des services absents, entrées desktop et sockets du banc conservés ; aucune action NordVPN ni sur Bluetooth réel.
- Déploiement : PID 314028 conservé, trois barres et trois fonds ; rechargement sans nouvelle erreur QML. Ouverture réelle
  épinglée par pointeur virtuel, capture puis fermeture et position du pointeur rétablie. 20 entrées existantes conservées.
  Avertissements Bluetooth sans réponse et Qt textinput déjà présents avant le changement. Aucun banc restant.
  Captures : `.shots/notifications-real-after.png`, `.shots/notifications-{sway-1,hyprland-1.5}.png` (données factices sur banc).
  Pavé tactile physique à confirmer à l’usage ; molette et glissement vérifiés par événements Qt réels sur banc.

## Bluetooth : revue batterie et profils audio (2026-11-20)

- Passe 1 : trois défauts confirmés avant correction : libellés de codecs tronqués à 500 px, commandes de changement
  concurrentes (la première, lente, écrasait la seconde), échec silencieux de `wpctl`. Une seule commande par appareil,
  choix temporairement désactivés ; message d'erreur sur échec, relance possible. Échec de démarrage également libéré.
  Les noms complets de profils passent sur plusieurs lignes via une option de PanelRow ; lignes ordinaires conservées.
- Test ciblé `dbus-run-session -- python3 scripts/test-bluetooth-profiles.py` : vrai service, appareils factices et commandes
  enregistrées sur bus privé ; filtrage des profils, sélection, exclusion des commandes parallèles, échec/reprise, exécutable
  impossible à lancer, déconnexion et JSON invalide PASS. Mode `--expect-bugs` a reproduit les deux défauts de commande sur
  le code initial. Banc visuel : troncature reproduite avant, cinq libellés complets après à 500 px ; capture
  `.shots/bluetooth-profile-review.png`.
- Batterie : test existant PASS. Bureau complet Sway headless / Hyprland imbriqué : démarrage et six rechargements chacun
  PASS ; diagnostics connus du banc inchangés (services absents, Tailscale, entrées desktop, fermeture des sockets).
  Aucun changement du profil des écouteurs réels, aucune action NordVPN.
- Passe 2 : lecture retardée reproduite après déconnexion/reconnexion rapide (ancienne carte réaffichée). Le compteur
  de lectures est maintenant invalidé à la déconnexion ; l'erreur de la connexion précédente est également effacée.
  Scénario ajouté au test ciblé et PASS ; contre-épreuve `--expect-stale` sur la passe 1 positive. Démarrage complet et six
  rechargements sur chacun des deux compositeurs de nouveau PASS, zéro diagnostic Bluez/FileOps nouveau.
- Passe 3 : relecture des fichiers complets et des corrections, aucune autre anomalie significative trouvée. Batterie
  horizontale sur banc : niveaux / couleurs, rotation 90°, plusieurs appareils, noms longs, indisponibilité, déconnexion et
  retrait de l'objet appareil PASS. Pas de changement du composant laptop ; test batterie existant PASS en passe 1.
  Limites mineures : message de changement de profil volontairement générique ; test ciblé de commande avec appareils
  QML factices (cycle de vie natif couvert séparément). Arrêt de la boucle. L'échec de barre préexistant à 1280 px reste
  documenté dans la section précédente et n'a pas été modifié ici.
- Déploiement final : PID 314028 conservé, trois barres et trois fonds, rechargement sans nouvelle erreur QML. Anciennes
  tentatives BlueZ sans réponse / « In Progress » encore visibles, hors sélection de profil. Capture
  `.shots/bluetooth-review-after.png` ; bancs arrêtés, aucun profil audio réel changé pour les tests.

## Bluetooth : icône de batterie horizontale (2026-11-20)

- Ligne principale des appareils connectés avec batterie : libellé `battery` remplacé par le glyphe du laptop tourné à 90°,
  borne à droite, puis pourcentage ; détails dépliés conservés selon ton choix. Couleurs turquoise / rouge à 30 % ou moins,
  glyphes par niveau et valeurs de charte existants. Aucun changement des notifications ni des actions Bluetooth.
- `BatteryIcon` partagé avec le module laptop (orientation verticale et rendu conservés) ; emplacement secondaire facultatif
  dans `PanelRow`. Niveau réactif, masqué sans batterie disponible ou à la déconnexion ; ellipse des textes longs.
- Test batterie existant adapté et PASS. Banc visuel privé avec vrais composants et appareils QML factices : niveaux
  0 / 15 / 30 / 31 / 100 %, couleurs, présence du pourcentage, déconnexion et batterie indisponible PASS ; largeur réelle
  500 px, plusieurs lignes et noms/types longs vérifiés. Captures `.shots/qs-bt-battery{,-long}.png`.
- Test barre exécuté : échec préexistant à 1280 px (écart -2 px au lieu de 10), reproduit à l'identique sur le code initial ;
  dimensions du module batterie identiques (40 px). Hors périmètre, non corrigé ni masqué.
- Bureau complet sur copie : Sway headless et Hyprland imbriqué, démarrage et six rechargements chacun PASS. Diagnostics
  connus du banc conservés : services absents, entrées desktop invalides, Tailscale au démontage et fermeture des sockets.
- Déploiement : PID réel 314028 conservé, rechargement sans erreur QML nouvelle, trois barres et trois fonds présents.
  Délai de connexion BlueZ préexistant encore observé. Capture `.shots/bluetooth-battery-after.png`. Bancs arrêtés ; aucune
  action NordVPN ni sur les appareils Bluetooth réels pendant les essais. Rendu réel du panneau à confirmer à l'usage.

## Audio : notification de bascule et icônes des sorties (2026-11-20)

- Choix utilisateur : DAC représenté par des enceintes, casques/écouteurs par un casque ; notification standard enrichie,
  uniquement raccourci et clic milieu. Départ → destination en gras, icône de destination et volume/muet réellement conservés ;
  3 secondes et remplacement par étiquette `audio-output`. Les panneaux audio et réglages partagent `Audio.outputIcon` :
  métadonnées PipeWire, type Bluetooth natif associé par adresse, repli enceintes ; aucun appareil codé en dur.
- Départ figé pendant une rafale ; succès après confirmation du défaut effectif, aucun succès sans changement.
  Noms échappés pour le balisage ; volume omis tant que le nœud n’est pas prêt. Routage, micro, historique et DND inchangés.
- Test audio privé étendu : icônes DAC/casque filaire/casque et enceintes Bluetooth simulés, trajet, durée/étiquette,
  volume/muet, balisage échappé, panneaux silencieux, rafales sans changement et sortie unique ; PASS avec les contrôles
  de routage existants. Aucun helper ni paquet ajouté. BlueZ simulé sur bus système privé.
- Banc visuel Sway avec vrais services Audio/Notifs et deux sorties PipeWire privées : rendu des deux sens validé,
  remplacement sans doublon puis expiration, une seule ligne d’historique ; zéro diagnostic QML. Captures :
  `.shots/audio-ui-bench-to-{headphones,speakers}.png`.
- Bureau complet Sway : test lifecycle et six rechargements PASS. Hyprland : premier lifecycle arrêté au délai de la
  question FileOps (focus, hors audio) ; contrôle séparé du bureau complet et six rechargements PASS, contre-épreuve
  sur code initial également PASS. Un essai intermédiaire a réémis FileOps.qml:88 au démontage, déjà observé auparavant ;
  dernier essai : aucun avertissement de scène. Diagnostics des services absents du banc et course Tailscale conservés.
- Déploiement : PID réel 314028 conservé, rechargement réussi sans erreur QML nouvelle. Deux bascules réelles capturées,
  casque/enceintes correctement distingués ; volumes 65 %/60 % inchangés, sortie initiale rétablie. Captures recadrées :
  `.shots/audio-ui-{headphones,speakers}.png`. Aucune action NordVPN. Bancs arrêtés.

## Audio : politique native et revue (2026-11-20)

- Décision après audit : WirePlumber gère le routage global ; les exceptions explicites de pavucontrol restent prioritaires
  pendant la session. Les anciennes destinations par application ne sont plus restaurées à leur réouverture.
- Passe 1 : quatre défauts du déplacement forcé reproduits sur serveur privé : helper bloqué encore vivant après le délai,
  erreur d’une ancienne demande attribuée à la suivante, succès sans déplacement pour un flux non déplaçable, destruction
  d’un flux `node.dont-fallback`. La file et le helper ont été supprimés, remplacés par la règle native
  `55-playback-follow-default.conf` (`state.restore-target = false`, lecture seulement). Volume et coupure restent retenus.
  Quickshell choisit seulement le défaut, garde le dernier choix pour les rafales et confirme la sortie globale effective.
- Test audio : ancienne destination persistée reproduite puis ignorée par la règle ; deux / trois sorties, rafales paires /
  impaires, volumes par sortie / application, coupures, exceptions manuelles et réouverture, flux protégé, application
  suspendue / fermée, retrait et absence de sorties, micro inchangé. Faux helper : aucun appel. PASS.
  Attente du banc corrigée : une commande de sélection lancée pendant la restauration initiale de WirePlumber pouvait être
  écrasée ; attendre sa disponibilité puis la fin de restauration avant la sélection. Aucun réglage ajouté au bureau pour cela.
- Installation / idempotence / retrait et restauration d’une règle préexistante : `test-install.py`, 0 échec. Premier essai
  sur copie sans `.git` : échec de la sonde Plymouth qui utilise `git archive` ; contre-épreuve sur dépôt original puis copie
  avec historique Git : 0 échec. Aucune modification ni installation de Plymouth.
- Bureau complet Sway headless et Hyprland imbriqué, six rechargements chacun : PASS, diagnostics connus du banc inchangés
  (services absents et course Tailscale). Aucune action NordVPN ni Bluetooth réelle sur banc.
- Règle installée via `link` et le registre standard, un redémarrage utilisateur de WirePlumber pour l’activation ; préférences
  de lecture et micro conservées. Spotify en lecture suit les deux bascules natives, volumes et micro inchangés ; bureau
  PID 314028 vivant, trois barres et trois fonds. Capture `.shots/audio-native-after.png`. Avertissements hors audio
  observés : FileOps.qml:88 (booléen indéfini) et délai de connexion BlueZ ; non masqués ni corrigés ici.
  Pas de processus de test restant. Confirmation acoustique à faire à l’usage.

- Passe 2 : relecture du service complet, du test audio, de la règle, des appels des panneaux et des raccords de
  l’installateur ; aucune autre anomalie significative trouvée dans le changement audio. Arrêt de la boucle.
  Limites mineures : pause testée par suspension du client (pas par un lecteur authentifié mis en pause), fin de restauration
  du serveur privé attendue pendant 1,2 s dans le banc. Pas de délai de démarrage ajouté au bureau.
- Validation complète Sway / Hyprland : démarrage et six rechargements chacun, PASS. Déploiement de la règle via le registre
  standard d’installation, redémarrage unique de WirePlumber puis rechargement du service Audio validé ; PID 314028 conservé,
  trois barres et trois fonds. Spotify en lecture suit le défaut dans les deux sens, volumes et micro inchangés.
  Aucun banc restant, aucune action NordVPN. Capture : `.shots/audio-native-after.png`.
  Au rechargement réel, avertissements hors audio `FileOps.qml:88` et délai de connexion Bluez observés ; non modifiés ni masqués.

## Audio : bascule des applications vers la sortie choisie (2026-11-20, remplacée par la politique native ci-dessus)

- Défaut constaté en session : les écouteurs soundcore étaient le défaut, mais Spotify restait relié au DAC SMSL via
  `target.object`. Le raccourci changeait uniquement le défaut et imposait 60 % à chaque sélection.
- Décisions utilisateur : toutes les applications suivent le choix explicite ; chaque sortie conserve son volume.
  `Audio.setDefaultSink` centralise panneaux et raccourci : attend le défaut effectif, puis libère les destinations des
  flux de lecture avec `pw-metadata` (`target.object = -1`). Micro et loopbacks internes exclus ; aucun déplacement au
  démarrage ou à la connexion Bluetooth. Appuis rapprochés : dernière sélection ; file séquentielle, contrôle du serial,
  erreur si commande échoue ou délai de 3 s dépassé. Pas de processus permanent ni de nouvelle règle WirePlumber.
- Test `dbus-run-session -- python3 scripts/test-audio.py` sur PipeWire / WirePlumber privés : contre-exemple reproduit
  (défaut changé, application toujours sur DAC), deux applications dans les deux sens, vrai IPC, trois appels immédiats,
  volumes par sortie et par application, coupure conservée, application suspendue / fermée, sortie disparue, absence de flux
  et de sorties, commande en échec ; micro virtuel disponible inchangé. PASS, aucun diagnostic QML nouveau.
- Bureau complet sur copie isolée : `test-service-lifecycle.py` sous Sway headless et Hyprland imbriqué, six rechargements
  chacun, PASS ; avertissements connus des services absents du banc et de Tailscale conservés. Aucune action NordVPN.
- Déploiement rechargé par l’instance réelle, PID 314028 conservé ; trois barres et trois fonds présents. Spotify en lecture
  déplacé vers les écouteurs puis vers le DAC avec les vrais appels `audio cycleSink`, volumes et micro inchangés.
  Dernière vérification : écouteurs sélectionnés, Spotify lié aux écouteurs et en lecture, volume des écouteurs 50 % conservé.
  Capture privée : `.shots/audio-switch-after.png`. Bancs arrêtés. Confirmation acoustique à faire à l’usage ; les liens
  PipeWire sont vérifiés, aucune écoute physique ne peut être attestée ici. Dépendance `pw-metadata` documentée (PipeWire déjà installé).

## Maintenance GE-Proton et avertissements QML (2026-11-20)

- Plan approuvé exécuté : contrôle des chemins de `steam-maintenance/20261120-114427`, des descripteurs, exécutables,
  arguments et fichiers mappés des processus ; aucun usage des cinq dossiers archivés. Suppression limitée à GE-Proton9-22,
  10-32, 10-34, 11-7-x86_64 et au préfixe de test `0`. **6 137 675 776 octets (5,716 Gio) réellement libérés** ; environ
  240 Kio de configuration et diagnostics conservés, empreintes inchangées. Notice locale actualisée et mesure ajoutée dans
  `cleanup-verification.json`. Les sept Proton officiels de la bibliothèque Steam sont présents, scripts `proton` identiques ;
  Steam est resté ouvert. Aucune sauvegarde de jeu ni donnée privée de configuration touchée.
- Cause QML reproduite sur copie isolée : changements natifs continus de l’adaptateur et des titres pendant le démontage
  d’un rechargement. Quickshell 0.3.2 interrompt l’ancien moteur avant de détruire les singletons ; une liaison invalidée
  retourne alors `undefined` sans même exécuter son repli `?? ""`. Les valeurs statiques, l’absence d’adaptateur et les
  démarrages seuls ne reproduisaient pas le défaut. Aucun filtrage des diagnostics.
- `Bluez.busy` conserve une valeur booléenne, actualisée par les signaux de l’adaptateur, de tous les appareils (y compris
  non appairés) et des drapeaux de connexion. Même calcul, mêmes états, reconnexion silencieuse conservée.
  `FileOps` conserve le dernier titre, initialisé à la création du suivi et actualisé par `titleChanged` ; aucun résultat de
  liaison interrompue à convertir en chaîne. Interface, dépendances du bureau et politique Bluetooth inchangées.
- Nouveau test `scripts/test-service-lifecycle.py` : vrais services sur bus privés, BlueZ et fenêtres GTK simulés,
  notifications et commandes VPN/alimentation factices. Absence/apparition/retrait, allumage/extinction, connexion/déconnexion,
  tentative automatique puis demande visible, appairage non appairé, progression et changement de titre, question et retrait :
  **PASS**. Démarrage complet puis six rechargements sous Sway headless et Hyprland imbriqué : **0 avertissement Bluez/FileOps**.
  Contre-épreuve sur l’ancien code : 299/12 avertissements sous Sway, puis 378/12 sous Hyprland.
- Diagnostics inchangés du banc : services UPower/réseau/PipeWire absents du bus/runtime privé, anciennes entrées desktop
  invalides et déconnexion de l’ancien client IPC. La même course atteint aussi `Tailscale.qml:176` (liaison `Poller.busy`),
  reproduite sur l’ancien code et encore visible dans les tests ; **hors périmètre, non corrigée ni masquée**.
- Déploiement des deux services après validation. L’ancienne génération a émis une dernière fois ses deux avertissements
  pendant son remplacement ; rechargement suivant entre générations corrigées : aucun avertissement QML ni erreur nouvelle.
  PID réel 1782 vivant, trois barres et trois fonds présents. Captures : `.shots/service-lifecycle-after-DP-{1,2,3}.png`
  et `.shots/service-lifecycle-bars.png`. Bancs et processus de test arrêtés ; aucune action NordVPN ni sur les appareils
  Bluetooth réels pendant les tests. Aucun changement des compositeurs ni redémarrage de Steam.

## Steam : retrait des restes GE-Proton (2026-11-20)

- Audit : quatre installations manuelles GE-Proton (9-22, 10-32, 10-34, 11-7), environ 5,7 Gio, encore chargées par Steam.
  Préfixe de test `compatdata/0` défectueux (deux `kernel32.dll` vides), huit sondes graphiques en échec au démarrage.
- Selon ta décision : Steam fermé proprement, quatre installations et préfixe 0 déplacés dans une sauvegarde locale datée
  hors détection Steam ; configuration sauvegardée, seules les sélections GE-Proton9-11 absentes retirées pour Another World
  et l'ancien raccourci Path of Building (exécutable déjà absent). Préfixes de jeux conservés, 308 fichiers de référence
  identiques après nettoyage et avant relance. Sauvegarde alors conservée ; dossiers volumineux supprimés ensuite selon le
  plan approuvé (bilan ci-dessus).
- Redémarrage réel : connexion OK, rendu Nvidia actif ; aucune mention GE-Proton ni erreur kernel32/version de préfixe/sonde
  dans les nouvelles lignes. Préfixe 0 non recréé. Lanceur EVE ouvert avec Proton Experimental officiel, 1600×800 sur l'espace 9,
  puis fermé après contrôle ; aucun lancement de personnage. Bureau réel vivant, aucune modification QML ou des compositeurs.
- Restent les avertissements secondaires Steam/CEF et, dans les sondes officielles, « unable to use parent for game drive »
  avec chemin vide ; caches trouvés, aucune sonde en échec. Pas de modification des binaires ni de filtre des journaux.
  Déconnexions expliquées par tes changements VPN, hors problème Steam ; aucune action NordVPN.

## Bitwarden : revue en boucle (2026-11-20)

- Passe 1 : règles Sway / Hyprland, installateur, test et documentation relus dans leur contexte complet. Correction de
  l’isolement du test d’installation : `GIO_USE_VFS=local` et `GVFS_DISABLE_FUSE=1` définis par le test lui-même ; ses premiers
  essais sans ces variables avaient laissé `gvfsd-fuse` tenir les tubes ouverts après la fin de `dbus-run-session`.
  Le défaut dépend de l’activation de GVFS (pas systématique). Copie corrigée, sans variables fournies par l’appelant :
  test d’installation complet, **0 échec**, installation / idempotence / conservation des autres zooms / retrait exact.
- Contre-vérification fonctionnelle sur le code conservé, prototypes de hauteur exclus : 16 scénarios sur Sway headless et
  Hyprland imbriqué, deux écrans aux échelles 1 et 1,5, profils Default / Profile_2 : flottants, centrés, taille 480×630 demandée
  conservée ; Chromium et autre extension restent en mosaïque. Chromium derrière : géométrie inchangée.
- Profil Chromium jetable, extension factice avec l’identité de Bitwarden : trois ouvertures successives à 100 %, défaut du
  navigateur à 125 %, sans `setZoom` entre les ouvertures. Aucun coffre ni profil réel utilisés dans ces tests.
- Passe 2 : relecture après correction, aucun autre défaut significatif. Matrice Chromium élargie : défauts 100 / 125 / 150 %,
  deux démarrages par cas et deux ouvertures par démarrage ; Bitwarden à 100 %, pages ordinaires au zoom général inchangé.
  Contre-épreuve sans exception : Bitwarden suit bien le défaut à 125 %. Clé de partition `x` vérifiée dans le code Chromium :
  partition principale (chemin relatif vide), pas une valeur propre à cette machine.
- Fin de la boucle après cette passe : restent les limites déjà délimitées (défilement accepté, essai physique Sway sur le laptop,
  exception installée dans le profil principal Default). Aucun ajustement de hauteur ni script supplémentaire retenu.
  Bureau réel vivant ; bancs arrêtés. Les changements de revue ne touchent que l’isolement du test.

## Bitwarden : exception native de zoom à 100 % (2026-11-20)

- Décision finale : conserver la taille demandée par Bitwarden ; aucun réglage de hauteur dans Sway ou Hyprland.
  Les essais à 80 % de l’écran puis 900 px ont été retirés (trop haut / dimensions fixes, non souhaités).
- Une valeur à 100 % lue pendant le diagnostic venait de ton réglage manuel ; elle ne garantissait pas les ouvertures suivantes.
  Exception native Chromium enregistrée, navigateur fermé par tes soins :
  `partition.per_host_zoom_levels.x.nngceckbapebfimnlniiiahkandclblb.zoom_level = 0`.
  Zoom général 125 %, polices et autres sites conservés ; copie de sécurité locale de Preferences.
- Même réglage dans `install.sh`, navigateur principal / Default uniquement ; application différée si Chromium est ouvert,
  restauration de la clé au retrait via le mécanisme existant. Aucun script résident ni modification de Bitwarden.
- Profil Chromium jetable et extension factice avec la même identité : ouverture à 100 % malgré un défaut à 125 %,
  puis trois réouvertures. Test complet `scripts/test-install.py` : 0 échec (bus privé, GIO_USE_VFS=local,
  GVFS_DISABLE_FUSE=1), conservation des autres zooms et métadonnées, idempotence, retrait exact.
- Réouverture réelle après redémarrage de Chromium, sans réglage manuel : exception à 100 % conservée, fenêtre flottante
  et centrée, taille native 600×788. Capture `.shots/bitwarden-native-100.png` : défilement encore présent avec le contenu
  actuel ; taille laissée à Bitwarden, selon ta décision. Son code actuel demande 630 px, sans mesure dynamique du contenu.
- Bureau vivant, aucun banc restant. Laptop : fermer Chromium puis relancer `install.sh` pour appliquer l’exception.

## Bitwarden : fenêtres détachées flottantes (2026-11-20)

- Constat sur Hyprland, espace 3 : le déverrouillage de l’extension Chromium est une fenêtre Wayland séparée,
  `chrome-nngceckbapebfimnlniiiahkandclblb-Default`, placée en mosaïque (1703×1353) ; son contenu reste étroit.
- Règles natives communes Sway / Hyprland : cette identité d’extension, tous profils Chromium, flotte et se centre.
  Taille demandée par l’application conservée (aucune taille imposée) ; les fenêtres détachées volontaires sont aussi concernées.
- Bancs Sway headless et Hyprland imbriqué : 24 scénarios, un / deux écrans, échelles 1 et 1,5 ; clients GTK Wayland factices
  480×630, profils Default / Profile_2 : flottants, dimensions conservées, centrés ; Chromium et autre extension en mosaïque.
  Chromium maintenu derrière : géométrie inchangée à l’ouverture des fenêtres Bitwarden. Aucun autostart ni action NordVPN.
- Configuration Sway complète validée ; Lua et diff vérifiés. Hyprland réel rechargé sans erreur ; bureau PID 1782 vivant,
  bancs arrêtés. Une fenêtre déjà ouverte doit être fermée et rouverte pour recevoir la règle.
- Réouverture réelle par tes soins : flottante, 600×788 demandés par Chromium, centrée sur l’espace 3 ; champ PIN focalisé
  (capture `.shots/bitwarden-floating.png`). Pointeur et focus restaurés après capture.
- À vérifier à la main : déverrouillage et retour au formulaire ; Sway sur le laptop.

## Luminosité : revue en boucle (2026-11-20)

- Passe 1 : deux défauts reproduits sur le code d'origine avant correction : max=64, montée bloquée à 9 % (10 % demandé,
  arrondi à 6/64) ; max=16, 1 % arrondi à zéro, dalle noire. `step` garde le dernier cran si la valeur brute lue confirme
  son arrondi ; un changement externe reprend la valeur lue. Minimum matériel 1 avec l'option native `--min-value=1`.
- Test de régression `scripts/test-brightness.py` : vrai service et `VolumeSlider` hors écran, bus privé, faux sysfs et
  `brightnessctl` (arrondi matériel), max=10000/64/16 ; séquences complètes montée/descente, limites, valeurs intermédiaires,
  rafales, IPC, glissement, volume inchangé, changement externe et échec d'écriture : OK. Aucune action sur la vraie dalle.
- Démarrage complet et vrai `SettingsPanel` sur Sway isolé : OK, diagnostics identiques à la version d'origine ; aucune
  action NordVPN. Bancs arrêtés.
- Passe 2 : fichiers entiers relus (service, curseurs, molette, OSD et raccourcis des deux compositeurs) ; aucun autre défaut
  significatif. Test élargi : appuis espacés traversant le sondage sysfs d'une seconde et les fins de commandes, demandes
  absolues/crans mélangés, bornes hors plage, pas nul, matériel absent : OK sur les trois résolutions matérielles.
- Arrêt de la boucle après cette passe. Limites mineures : l'OSD affiche le pourcentage matériel arrondi (les dalles à peu de
  niveaux ne peuvent représenter tous les pourcentages), changement externe vu au prochain sondage (~1 s) ; touche de
  luminosité sans matériel : OSD à 0 %, aucune commande lancée. Pas d'abstraction ni de processus permanent ajoutés.
- Bureau réel rechargé et vivant, aucune luminosité réelle modifiée ; essai physique sur le laptop toujours à faire.

## Luminosité : crans alignés sur 5 % (2026-11-20)

- Suite retenue : 1 → 5 → 10… → 100 %, dans les deux sens ; depuis 7 %, montée à 10 %, descente à 5 %.
  `Brightness.step` vise le multiple suivant/précédent depuis la dernière valeur demandée (rafales conservées).
- Touches, molette sur l'icône et crans du curseur des réglages passent par le même service ; `VolumeSlider.stepHandler`
  optionnel transmis par `QuickSlider`. Clic/glissement toujours libres ; volume et veilleuse gardent leurs pas actuels.
- Banc Sway isolé, faux sysfs et faux `brightnessctl` : 24 cas de limites/valeurs intermédiaires, rafales lentes dans les deux
  sens (service et vrai curseur), IPC up/down, glissement à 7 %, pas du volume inchangé. Diagnostics de démarrage identiques
  à la version d'origine (portail, entrées desktop et PipeWire sans serveur) ; aucune action NordVPN ni sur la vraie dalle.
- Bureau réel : rechargé, PID 1782 vivant, trois sorties et barres présentes ; aucun banc restant. Capture privée :
  `.shots/brightness-steps-after.png`. Avertissement au rechargement dans `FileOps.qml` (appId indéfini au démontage), hors correction.
- À vérifier sur le laptop : touches, molette sur l'icône et molette/flèches sur le curseur, notamment 1 → 5 %.

## EVE : lanceur sur l'espace de Steam (2026-11-20)

- Cause : le placement « contenu ouvert depuis Steam » (`lua/openorigin.lua`, `open-origin.py`) remontait l'ascendance jusqu'à
  `steam` et ramenait le lanceur EVE et sa fenêtre de zone de notification sur l'écran principal, après la règle « espace 9 ».
  Les jeux passent tous par `reaper` : pour placer une nouvelle fenêtre, l'ascendance s'y arrête ; les liens ouverts depuis un
  jeu gardent l'origine Steam (écran principal) ; `test-open-origin.py` couvre les deux cas.
- Fenêtre de zone de notification de Wine (`explorer.exe /desktop`, 160x20) : plus créée, réglage natif de Wine dans le préfixe
  d'EVE (hors dépôt, EVE fermé) : `[Software\\Wine\\Explorer]` `"ShowSystray"=dword:00000000` dans
  `compatdata/8500/pfx/user.reg`. Autre machine : même ajout ; sinon les règles `eve-systray` l'envoient sur l'espace 9.
- Liens de Steam (et « Watch on YouTube ») sans effet, déjà avant : Steam lit `Exec=python3 "…/browser-link.py" %U` sans gérer
  les guillemets (journal : `can't open file '~/"/home/…"'`). `browser-links-setup.py` ne met plus de guillemets
  que si le chemin contient un caractère réservé ; surcharge réinstallée ici. Laptop : `git pull` puis `./install.sh`.
- À tester : lancer EVE depuis Steam ; lanceur flottant 1600x800, centré sur l'espace 9 ; jeu sur l'espace 3 ; plus de petite fenêtre ;
  un lien et « Watch on YouTube » dans Steam ouvrent Chromium sur l'écran principal.

## Web apps : catégories Notion et Discord (2026-11-20)

- Notion « absent du lanceur » sur le laptop : vérifié par SSH, lanceur généré par `install.sh` et lu par `DesktopEntries`
  (instance isolée hors écran), aucun filtre ne le masque ; probablement sous la partie visible d'une recherche « web ».
- Catégorie non standard `WebApps` remplacée (ta demande) : Notion `GTK;Office;`, Discord `GTK;Network;` ; menu d'applications :
  « Office » et « Internet » au lieu de « Other ». `desktop-file-validate` sans erreur, `test-install.py` 0 échec.
- À faire sur le laptop : `git pull` puis `./install.sh` (régénère les deux lanceurs) ; vérifier « notion » dans le lanceur et
  Notion dans « Office » du menu d'applications.

## Capture : zone sur plusieurs écrans, notification (2026-11-19)

- Zone : le tracé passe d'un écran à l'autre (borne : rectangle englobant les écrans ; avant : écran de départ seulement). Cadre
  autour de la zone entière, sans trait à la jonction. Chaque écran touché découpe sa part à sa résolution réelle, l'écran de départ
  les assemble en une image à l'échelle la plus haute (ton choix : comme grim, la partie ultrawide est agrandie ×1,5). Zone sur un
  seul écran : chemin inchangé, pixel pour pixel.
- Notification « Screenshot saved » (ton choix : aperçu de la capture ; icône Papirus `accessories-screenshot` en repli) ; clic :
  `org.freedesktop.FileManager1.ShowItems`, Nemo ouvre `Images/screenshot` avec le fichier sélectionné. Aucun nouveau paquet
  (`notify-send`, `gdbus`).
- Banc Hyprland imbriqué (3 écrans virtuels, disposition de terrier, rendu GPU : `ScreencopyView` y reçoit des images) : 400×300
  sur l'ultrawide → 400×300 ; 1200×600 à cheval 4K / ultrawide → 1800×900, jonction à 840 px ; les trois écrans → 12 840×2160 ;
  **vrai glisser au pointeur virtuel** de la 4K gauche à l'ultrawide → 1500×750, cadre continu (capture du banc) ; notification
  avec aperçu ; `ShowItems` → Nemo sur le dossier, fichier sélectionné. Captures de test effacées.
- « Ne pas déranger » : ton premier essai (22:37) n'a rien affiché, la notification était partie dans l'historique comme les
  autres. Ta décision : la confirmation d'une capture répond à ton geste, elle s'affiche quand même (`Notifs.silent`, nom
  d'application `Screenshot.appName`). Même règle pour la fin d'une copie de fichiers (`FileOps.appName`, ta demande) :
  `Notifs.feedbackApps`. Banc, ne pas déranger actif : une autre application reste silencieuse, capture et copie s'affichent.
- Revue en boucle (`/code-review high`, un commit par passe ; constats reproduits sur le banc Hyprland imbriqué avant correction) :
  - passe 1 : aimantation aux bords d'écran en mode zone (3 px de dépassement donnaient 4505×750 au lieu de 3000×500) ; outil
    fermé si son écran de départ disparaît (restait bloqué) ; aperçus des notifications chargés hors du fil de l'interface
    (0,5 s de décodage pour trois écrans) ; icône dans `Theme.qml` ;
  - découvert en route : l'encodage PNG de Qt figeait tout le shell 1,5 s (ultrawide entier), 2,3 s (4K), ~7 s (trois écrans),
    défaut antérieur. Ta décision : BMP brut écrit par Quickshell (~10 ms), PNG par `magick` hors de lui (compression 3) ;
    shell bloqué 61 ms sur le vrai bureau, notification 0,1–2,3 s après ; le trou entre écrans de tailles différentes devient noir ;
  - passe 2 : assemblage en pixels de la plus haute échelle (partie 4K copiée 1:1, écart max 45 → 0), parts à leur taille réelle ;
    recouvrement de moins de `Theme.screenshot.snap` ignoré dans tous les modes ; aimantation aux seuls bords à hauteur du point ;
    deux captures dans la même seconde : suffixe `-2` (retiré de `BACKLOG.md`) ;
  - passe 3 : origine de l'assemblage calée sans erreur de virgule flottante (colonne noire à gauche pour 1 départ sur 20,
    disposition 1080p + 4K en x=1920) ; `capture` par IPC outil fermé ne bloque plus les captures suivantes ; fenêtre presque
    hors du bureau : sa bande visible est capturée (rien avant) ; commentaires mis à jour ;
  - passe 4 : assemblage en pixels entiers (les deux bords de chaque part arrondis pareil, image recadrée à sa taille exacte par
    `magick`) : plus de colonne noire à la jonction ni au bord (reproduites : 5801→6201 à cheval ultrawide / 4K, deux 4K à 1.5
    côte à côte → 755 px dont un noir) ; balayage de 17 zones à travers les jonctions sans ligne noire, parts 4K toujours 1:1 ;
    assemblage annulé (Échap, verrouillage) : plus enregistré ;
  - passe 5 : il restait des lignes noires (rangée sous une part, colonne à la jonction pour un départ fractionnaire) : chaque
    écran arrondissait sa part de son côté. Refait à la racine : zone calée sur la grille de la plus haute échelle, part de
    chaque écran arrondie vers l'extérieur, posée dans le cadre exact de son écran (cadres jointifs), taille exacte par `magick`.
    Bancs neufs dans trois dispositions (terrier ; 1080p + 4K + ultrawide ; laptop 1.25 + 4K + ultrawide) : 26 zones sans ligne
    noire, parts 4K 1:1. Piège du banc noté (`docs/DEVELOPMENT.md`) : géométrie changée à chaud non vue ;
  - passe 6 : bord d'écran entre deux pixels de la grille (1366 + laptop à 1,25 : colonne noire, part à 1,25 rééchantillonnée,
    126 px au lieu de 125 ; pas sur terrier, bords entiers à 1,5) : grille calée sur l'origine de l'écran de plus haute échelle,
    chaque écran étiré sur son cadre arrondi ; corrigé et vérifié 1:1, plus les trois autres dispositions. « Copied to
    clipboard » seulement si `wl-copy` a réussi ;
  - passe 7 : plus que du négligeable (un commentaire corrigé ; liseré sombre supposé au bord d'un écran à 1,25 étiré : non
    reproduit, dernière rangée identique à un agrandissement bilinéaire de la capture native). Fin de la boucle.
  - écartés : écran sans image figée (non reproduit : un écran en DPMS fournit encore son image), verrouillage pendant une
    capture (la capture se termine), nom d'application usurpable pour « ne pas déranger », `notify-send` orphelin après un
    redémarrage de Quickshell, taille de texture maximale pour un assemblage géant.
- À tester à la main : tracer d'un écran à l'autre sous **Sway** (pas de banc Sway avec images) et sous Hyprland ; clic sur la
  notification → Nemo, fichier sélectionné.

## Sélecteur de fonds : molette, flèches, « Reset » (2026-11-18)

- Molette : une rangée de vignettes par cran, les crans rapides s'additionnent (avant : 72 px par cran, sans cumul). La vraie
  molette envoie `angleDelta` 120 **et** `pixelDelta` 15 px sans phase, depuis un périphérique que Qt nomme « touchpad »
  (mesuré sur le laptop, Razer Orochi V2, Hyprland) : seules les phases distinguent le pavé tactile, laissé au défilement natif.
  `MouseArea` (molette seulement) sur la grille. Les bancs (QtTest) n'envoient pas `pixelDelta` : vérifié à la main.
- Flèches : restent sur les vignettes. Depuis le fond actuel (pour un écran visé sans image propre : l'image de tous les écrans
  qu'il montre), la voisine est appliquée tout de suite et montrée ; sans fond actuel dans l'onglet, la première. Bloquées au
  bord : rien d'appliqué. Clic sur une vignette, ou Tab depuis les boutons : flèches rendues aux vignettes.
- Vignette du fond actuel centrée et choisie au clavier : ouverture (sur son onglet), « Reset », écran visé changé, dossier relu
  (onglets cachés compris), autre largeur ou hauteur d'écran.
- « Reset » (à la suite des onglets, grisé tant que rien n'a changé) : fonds d'avant l'ouverture (tous les écrans et par écran).
- Revue en boucle (`/code-review high`, 8 passes, un commit chacune ; la 8e ne trouve plus que du négligeable) : 12 défauts
  reproduits sur banc avec contre-épreuve et corrigés, chacun couvert par `test-wallpapers.py` (Sway et Hyprland). Écartés en connaissance de cause : une application par
  répétition de touche maintenue, flèches avec Ctrl / Maj, trackpoint (absent), « Reset » actif pour un état identique, ou
  annulant un changement externe fait panneau ouvert ; recentrage si le dossier relu à l'ouverture change pendant qu'on défile.
- Décidé : à chaque ouverture, la rangée revient sur « All screens » (avant : dernier écran choisi gardé ; les flèches
  appliquant tout de suite, la première après réouverture aurait agi sur cet écran seul).
- Piège vu en route : session verrouillée par l'inactivité → pas de rechargement à chaud (`docs/DEVELOPMENT.md`).
- Validé à la main le 2026-11-18 : molette (une rangée par cran). À tester à la main : flèches, clic puis flèches, Tab, « Reset »
  dans le vrai panneau ; pavé tactile (aucun geste enregistré pendant la mesure).

## Laptop : pas de veille capot fermé sur secteur / dock (2026-11-18)

- Constat : sur le dock USB-C (écran NEC en DP-9, charge par le dock), le laptop se mettait en veille capot fermé, sans nouvel
  événement de capot (journal : « Suspending… » de logind, plusieurs fois le 2026-11-18). Cause : logind met en veille capot
  fermé sur secteur comme sur batterie, et le verrou « External display active » d'`Idle.qml` se relâche quand l'écran
  endormi coupe sa connexion derrière le dock (limite acceptée le 2026-11-12) ; la revérification du capot suspend alors.
- Ta demande : sur le dock comme sur secteur, pas de veille. Réglage natif `HandleLidSwitchExternalPower=ignore`
  (`dotfiles/logind/60-qs-desktop-lid.conf`, installé par `system-setup.sh install`, étape système d'`install.sh`, relu par
  logind sur SIGHUP, retiré par `--uninstall`). Le dock est vu comme secteur (`AC online=1`). Effet aussi avec le simple
  chargeur : capot fermé, la dalle s'éteint, le laptop reste allumé. Sur batterie : veille, inchangé ; dock ou chargeur
  débranché capot fermé : veille (revérification du capot par logind).
- Vérifié : `--dry-run`, `test-install.py` (0 échec). Appliqué sur le laptop le 2026-11-18 (`pkexec` : fichier installé,
  inscrit au registre de `system-setup.sh`, logind relu par SIGHUP) : `HandleLidSwitchExternalPower` = `ignore`,
  `HandleLidSwitch` = `suspend` ; logind actif, verrous de Quickshell intacts, bureau vivant.
- Validé à la main le 2026-11-18 : dock débranché capot fermé → veille. Reste à voir : capot fermé sur le dock plusieurs
  heures (pas de veille).

## ZeroTier : jeton copié par install.sh (2026-11-18)

- Laptop : onglet ZeroTier en lecture seule (« copy the service token »), `install.sh` ne copiait pas le jeton malgré la
  doc. Copié à la main (`pkexec install … ~/.zeroTierOneAuthToken`) ; `zerotier-cli -j info` accepté, nœud en ligne.
- `system-setup.sh zerotier` (étape système d'`install.sh`) copie désormais le jeton du service dès que celui-ci répond,
  et le recopie s'il a changé (service réinstallé). Vérifié : `--dry-run`, `test-install.py` (0 échec) ; chemin réel (sudo)
  à voir au prochain `install.sh` sur une machine neuve.
- À tester à la main : onglet ZeroTier du panneau VPN sur le laptop (nœud, réseaux, rejoindre / quitter).

## Veilleuse : curseur de température (2026-11-18)

- Sous la ligne « Schedule » de la veilleuse (clic droit) : curseur de température, de gauche (4700 K, moins chaud) à droite
  (1700 K, plus chaud), plage de GNOME ; dégradé du niveau audio (ton choix), glyphe de la veilleuse. Appliqué au relâcher
  (molette, clavier : à chaque cran). Gardé dans `night-light.json` (ancien fichier repris) ; config machine = valeur de départ.
- **Deux moteurs** (ton choix, après l'essai du saut net, flash rejeté) : `services/Hyprsunset.qml` sous Hyprland,
  `services/Gammastep.qml` sous Sway ; `NightLight.qml` garde l'état, l'horaire et la température. Paquet `hyprsunset`
  (`extra`) installé le 2026-11-18.
  - Hyprland : hyprsunset tourne veilleuse allumée ; température changée à chaud (`hyprctl hyprsunset temperature`, une
    commande à la fois, la dernière gagne). Fondu de Hyprland (500 ms, linéaire, `render:ctm_animation` auto) à chaque
    changement, à l'allumage et à l'extinction (avant : 4 s pour ces deux-là). Arrêté net si un autre client tient la
    matrice : relancé 1 s plus tard (une fois par minute après 10 échecs).
  - Sway : saut net gardé (gammastep ne change pas de température en marche), un seul pour une rafale (molette : 400 ms
    après le dernier cran) ; fondu de 4 s à l'allumage et à l'extinction ; rallumée pendant ce fondu après un réglage : saut
    à la nouvelle température. Limite connue : le gammastep relancé par un saut s'éteint aussi net (fondu fixé au lancement),
    y compris à l'heure de fin ; l'allumage suivant refait le fondu.
    Attente de l'ancien gammastep retirée (piège propre à Hyprland).
  - Moteur lancé après lecture du fichier de température : pas de départ à la valeur par défaut au rechargement.
- Valeur en direct : la température s'affiche à droite du curseur (« 2690 K ») et suit le pointeur pendant le glissement ;
  chiffres tabulaires d'Inter (`tnum`, largeur fixe).
- Remplissage en dégradé mis en commun (`modules/bar/GradientFill.qml`) : niveau audio et curseur (`VolumeSlider.gradient`,
  `commitOnRelease`).
- Vérifié : banc Sway (rechargement à chaud depuis la version d'avant, relances et fondus avec un faux gammastep, veilleuse
  éteinte : rien de relancé, capture de la valeur) ; bureau réel sous Hyprland : hyprsunset lancé à 2690 K après
  rechargement, 4000 → 1800 → 2690 K sans relance, extinction puis rallumage, aucun nouvel avertissement.
- Validé à la main le 2026-11-18 : fondu sous Hyprland ; saut sous Sway (laptop) gardé, ton choix (pas d'outil des dépôts
  officiels qui change la température à chaud sous Sway ; `wl-gammarelay-rs`, AUR seulement, écarté).

## Veilleuse : horaire réglable comme « ne pas déranger » (2026-11-17)

- Clic droit sur Night Light : même ligne « Schedule » que « ne pas déranger » (heures modifiables, interrupteur), plus
  seulement l'interrupteur. Logique commune dans `services/Schedule.qml` (fichier d'état, heures, bascules à l'heure, au
  réglage et au début de session), utilisée par `Notifs` et `NightLight` ; ligne commune `modules/bar/ScheduleRow.qml`.
  Heures de la veilleuse dans `night-light-schedule.json` (ton fichier actuel, `{"enabled": true}`, repris : heures de la
  config machine tant que tu ne les changes pas) ; `nightLight.schedule` ajouté à la config machine, comme `doNotDisturb`.
  Heures identiques : plage vide (comme « ne pas déranger », plus d'avertissement ni de ligne masquée). IPC :
  `nightlight setSchedule <bool> <de> <à>` et `scheduleState` (remplacent `setScheduled` / `isScheduled`).
- Vérifié sur banc Sway : sortie et retour dans la plage par réglage, horaire coupé, bascule à la main gardée, heure mal
  formée refusée, passage réel d'une heure (les deux horaires), session neuve avec l'ancien format du fichier, rechargement ;
  capture du panneau déplié. Bureau réel : rechargé, états inchangés.
- Piège vu en route : un **rechargement** à chaud refuse un composant en ligne ajouté à un fichier (« ScheduleRow is not a
  type »), un démarrage à neuf l'accepte ; d'où le fichier séparé. Le bureau réel est resté sur l'ancienne génération le temps
  de corriger (noté dans `docs/DEVELOPMENT.md`).
- À tester à la main : clic droit sur Night Light, saisie des heures, interrupteur.

## Cartes réseau : revue en boucle (2026-11-17)

- Passe 1 (`/code-review high` sur `ea8a721..HEAD`, 9 constats) — corrigés :
  - `Vpn.panelOpen` dérivé de `Network.vpnPanelOpen` / `vpnTab` comme `Poller` (écrit par la vue, sa destruction différée
    pouvait le remettre à faux derrière la vue d'une autre barre) ;
  - connexion principale : première route par défaut (métrique) passant par le Wi-Fi ou un câble connectés
    (`Network.defaultRoutes`), au lieu de « filaire d'abord » sous un VPN (VPN porté par le Wi-Fi avec un câble de LAN sans
    passerelle : icône et graphe côté Ethernet à tort) ;
  - recherche NordVPN focalisée aussi en passant sur son onglet (reproduit sur banc : focus perdu) ;
  - aucune ligne de pays construite avant le choix Recent / All (~150 lignes à chaque ouverture) ;
  - icône VPN : NordVPN gris pendant une connexion ou une pause (retour visuel perdu) ;
  - câble branché mais pas connecté : icône réseau sur l'état du câble (sauf Wi-Fi en connexion), plus celui du Wi-Fi ;
  - `tabs` du panneau VPN sans l'état actif (relu à l'ouverture seulement).
  Écartés : relecture Tailscale / ZeroTier toutes les 60 s même câble branché (coût accepté, noté dans `PERFORMANCE.md`) ;
  recherche Wi-Fi à chaque ouverture du panneau réseau (sa liste en fait partie).
- Passe 2 (10 constats) — corrigés :
  - en quittant l'onglet NordVPN, focus rendu au cadre (reproduit : plus personne ne l'avait, Échap et flèches morts) ;
  - pont du câble lu aussi à sa connexion (avant : seulement panneau ouvert ; Wi-Fi pris pour principal jusque-là ;
    contre-épreuve faite) ;
  - accès limité attribué à la connexion principale (`wifiLimited` / `wiredLimited` / carte filaire), plus à la première
    route ; `wifiCarriesRoute` et `routeWiredDevice` retirés ;
  - choix de l'icône réseau dans `Network.iconWired` (plus dans `Tray.qml`) ; bouton masqué sans câble ni Wi-Fi gérés
    (`Network.shown`, il ouvrait un panneau vide) ;
  - `Vpn.refresh()` à l'affichage de l'onglet NordVPN par le service ; notification d'échec entreprise : « Open the Network
    panel… » ; commentaires périmés (Tailscale, ZeroTier, `PanelTabs`, `Network`).
  - Tests ajoutés : accès limité sous VPN, port de pont, détails lus à la connexion du câble.
- Passe 3 (8 constats) — corrigés : détails filaires relus à chaque changement de câble connecté, et relecture refaite si
  une lecture tournait (entrée lue câble débranché, avant le pont : Wi-Fi pris pour principal ; test et contre-épreuve) ;
  icône VPN NordVPN aussi pendant une connexion lancée hors du panneau (`Vpn.connecting`) ; préférences Tailscale lues
  seulement onglet Tailscale affiché ; `switchLocked` de `Panel` / `PanelFrame` retiré (plus d'usage) ; commentaires
  périmés ; ligne de test en double. Écarté : graphe de la carte principale = trafic de la première route (le tunnel sous
  un VPN, porté par cette connexion ; choix du plan, comme le module débit de la barre).
- Passe 4 (7 constats, un moyen) — corrigés : icône NordVPN bleue gardée démon figé (statut de la dernière lecture) →
  `Vpn.active` (disponible et connecté, en connexion, action ou pause), commun à l'icône et à l'onglet choisi à l'ouverture ;
  détails filaires relus seulement quand l'ensemble des câbles connectés change (pas à chaque interface nordlynx, veth…) ;
  test de l'entrée périmée rendu probant (contre-épreuve) ; `ZeroTier.polling` retiré ; commentaires. Écarté : Wi-Fi en
  IPv6 seul avec un câble sans passerelle (rare ; routes IPv4 seules, comme le module débit de la barre).
- Passe 5 (7 constats, aucun grave ni moyen) — corrigés : onglet VPN choisi à la main gardé pour toutes les barres
  (`Network.vpnPicked`) ; détails filaires lus aussi au démarrage (câble déjà connecté après un rechargement : pont inconnu
  jusqu'à l'ouverture du panneau) ; correspondance câble → interface IP en une fonction (`Network.ipIface`) ; commentaires et
  § 7.9. Écartés : relance « native » de `Process` (`running = true` pendant une lecture) à la place de `wiredAgain` — la doc
  de Quickshell 0.3 ne la décrit pas, relance explicite gardée ; état du panneau VPN rangé dans `Network` (mécanisme des
  panneaux ouverts déjà là, sans cycle entre singletons) ; contrôle de test qui pourrait passer sur un banc très chargé.
- Passe 6 (7 constats, aucun grave ni moyen) — corrigés : préférences Tailscale lues de nouveau au démarrage (depuis la
  passe 3, bandeau « Read only » et interrupteurs inactifs le temps de la première lecture) ; attentes du test réseau sur le
  résultat de chaque lecture au lieu de 0,3 s fixes ; `deps/README.md` (réseau et VPN) et commentaire de `wl-clipboard`.
  Écartés (négligeables) : saisie perdue en changeant d'onglet VPN (vues libérées, comme avant pour Tailscale / ZeroTier) ;
  prédicat « un VPN actif » en partie répété (icône, onglet d'ouverture) ; `Vpn.active` vrai pendant une simple action ;
  panneau réseau épinglé qui reste ouvert quand son bouton disparaît.
- Passe 7 (8 constats, aucun grave ni moyen) — corrigés : appareils Tailscale gardés par les lectures de fond
  (`--peers=false`) : plus de « 0 of 0 devices » en rouvrant l'onglet (vérifié sur banc après 65 s) ; plus de lecture
  Tailscale / ZeroTier à chaque ouverture du panneau VPN (60 s et onglet affiché suffisent) ; `deps/` ; ligne NordVPN sans
  virgule finale si la ville manque ; focus différé ignoré panneau fermé ; `wiredConnected` tiré de `connectedWired` ;
  commentaires trop longs. Écarté : sonde de connectivité à l'épinglage du panneau réseau sur une machine filaire.
- Passe 8 (rien au-dessus de « mineur ») — corrigés : lecture Tailscale avec ou sans appareils décidée à son lancement, plus
  à l'arrivée du résultat (onglet ouvert pendant une lecture de fond : « 0 of 0 devices » un instant ; vérifié sur banc par
  des réouvertures successives) ; commentaires rewrappés. Écartés : connexion principale de NetworkManager (Quickshell 0.3 ne
  l'expose pas, `Networking` sans `primaryConnection` ; un processus de plus, et sous un VPN elle désigne le VPN) ; liste des
  appareils Tailscale gardée en mémoire après une ouverture de l'onglet (quelques centaines de Ko avec Mullvad, contre un
  écran vide à chaque ouverture). **Fin de la revue en boucle** : il ne reste que des points négligeables ou acceptés.
- `test-network.py` : à lancer **dans le Sway du banc** (`WAYLAND_DISPLAY`, `XDG_RUNTIME_DIR`) ; sur la session réelle, son
  panneau de test se ferme au gré du pointeur et le test des formulaires échoue (aussi sur `ea8a721`, avant le refactor).
  Passe sur banc, avec deux cas de plus (VPN sur Wi-Fi, câble de LAN) ; banc Sway : démarrage complet sans avertissement.

## Cartes réseau, étape 2 : panneau Network = Ethernet + Wi-Fi (2026-11-17)

- `NetworkPanel.qml` (ancien `WifiPanel.qml`, supprimé) : cartes Ethernet en haut (dès qu'un port existe, « Cable unplugged »
  compris), puis la partie Wi-Fi (ligne « Wi-Fi » avec son interrupteur, carte du réseau courant, autres réseaux, formulaires),
  `Network settings…` en bas. Recherche Wi-Fi et sonde de connectivité à l'ouverture, comme l'ancien panneau Wi-Fi.
- **Connexion principale** (`Network.primary`) : celle qui porte la route par défaut ; route sur un VPN : la connexion physique
  dessous, filaire d'abord. Graphe du trafic seulement sur sa carte (Ethernet ou Wi-Fi).
- Tray : un seul bouton réseau ; icône câble si l'Ethernet est principal, glyphe Wi-Fi (niveau du signal) si c'est le Wi-Fi ;
  sans connexion, l'état du Wi-Fi.
- `WiredCard.device` en `var` (comme `WifiCard.network`) : le test réseau y passe une fausse carte Ethernet.
- Vérifié : `test-network.py` (formulaires, portail, plus la connexion principale : route filaire, VPN, Wi-Fi, aucune) ; banc Sway
  avec le vrai matériel (panneau fusionné, graphe sur Ethernet, icône du tray pour chaque connexion principale forcée) ;
  démarrage complet sans avertissement. Bureau réel (Hyprland) relancé, sans nouvel avertissement.
- À tester à la main sur le laptop : icône Wi-Fi et graphe sur la carte Wi-Fi quand le Wi-Fi porte Internet ; câble branché ↔
  débranché à chaud (icône et graphe qui changent de carte) ; avec NordVPN connecté, graphe sur la connexion physique.

## Cartes réseau, étape 1 : panneau VPN à onglets (2026-11-17)

- Ta demande : NordVPN, Tailscale et ZeroTier réunis dans un panneau **VPN** (onglets des services présents) ; Ethernet et Wi-Fi
  réunis ensuite dans le panneau **Network** (étape 2, à faire après validation).
- `VpnPanel.qml` : onglets ; à l'ouverture, l'onglet choisi à la main, sinon le premier VPN actif, sinon le premier ; vues
  construites seulement sur leur onglet. `NordVpnView.qml` : l'ancien panneau NordVPN, avec une carte comme Tailscale
  (icône, état, interrupteur, détails Server / Technology / Uptime / Transfer, pause) ; recherche focalisée à l'ouverture.
- Tray : un bouton VPN (icône NordVPN connecté, sinon `network-vpn`, atténuée sans VPN actif) ; bouton réseau = filaire seul.
  Tailscale et ZeroTier relus toutes les 60 s même câble branché (pour cette icône), 5 s sur leur onglet.
- Vérifié sur banc Sway (faux `nordvpn`, aucune action) : trois onglets, focus de la recherche, `Vpn.panelOpen` et relecture
  rapide seulement sur l'onglet affiché, onglet choisi gardé, panneau réseau filaire ; `test-network.py` passe ; démarrage
  complet sans avertissement QML. Bureau réel (Hyprland) : relancé par `scripts/dev.sh` (le rechargement à chaud ne voit pas un
  nouveau fichier QML), sans nouvel avertissement.
- Vu en passant : Tailscale signale lui-même « Tailscale failed to fetch the DNS configuration of your device: exit status 1 »
  (santé du démon, affichée en rouge dans l'onglet ; antérieur).
- À tester à la main : ouvrir le panneau VPN (clic, survol), passer d'un onglet à l'autre, Échap dans la recherche.

## Laptop : installation vérifiée, SSH du desktop vers le laptop (2026-11-17)

- `git pull` du laptop (1 commit local, 30 distants) : rebase, conflit de `PROGRESS.md` résolu en gardant les deux sections.
  Le rechargement à chaud pendant le rebase n'a pas vu le nouveau `services/FileOps.qml` (`FileOps is not defined` dans
  `shell.qml`) : bureau relancé (`scripts/dev.sh`), sans nouvel avertissement.
- `./install.sh` relancé sur le laptop, puis vérifié (`--dry-run` tout en `=`, et à la main chaque ligne `+` toujours affichée
  en simulation) : sudoers, `intel_gpu_top`, GRUB Horizon, greetd, ZeroTier, UFW (22 et 445 sur `zt+`), réseau des VM, règle
  udev des clés USB, `sshd`, journal et cache pacman, `ssh terrier-zt` sans mot de passe.
- **Journal effacé** au rechargement de journald par `client-retention` : `MaxRetentionSec=2day` supprime en entier un fichier
  qui contient une entrée de plus de 2 jours, et un seul fichier couvrait le 9 au 17 novembre. Historique perdu jusqu'à
  14:00:14, une seule fois (fichiers d'une heure ensuite). Documenté dans `README.md` ; script inchangé (rien de natif pour
  garder la veille d'un fichier plus ancien).
- `xdg-document-portal` (service du compte) en échec depuis la veille, cause perdue avec le journal : relancé, actif.
- SSH du desktop vers le laptop : clé `~/.ssh/id_ed25519` du desktop ajoutée à `~/.ssh/authorized_keys` du laptop (lue par
  SSH, sans `ssh-copy-id` ni mot de passe), clé d'hôte ed25519 du laptop écrite dans `known_hosts` du desktop depuis
  `/etc/ssh` (sauvegarde `known_hosts.bak-<date>`), alias `laptop-zt` déjà présent. Vérifié : `ssh laptop-zt` depuis le
  desktop, sans mot de passe.

## Veilleuse : même logique que « ne pas déranger » (2026-11-17)

- Ta demande : les boutons « Do Not Disturb » et « Night Light » du panneau de réglages réagissent pareil. Le bouton de la
  veilleuse restait allumé toute la journée (il voulait dire « horaire armé », gammastep passant seul du jour à la nuit).
  Désormais, comme « ne pas déranger » : allumée à l'heure de début (20:00), éteinte à l'heure de fin (06:00), libre à la main
  entre les deux jusqu'à la prochaine heure ; horaire appliqué au démarrage de la session, état gardé au rechargement. Le bouton
  dit donc si l'écran est chaud en ce moment.
- gammastep ne fait plus que chauffer l'écran avec son fondu (même température de jour comme de nuit) ; hors de la veilleuse, il
  ne tourne plus (avant : toute la journée, à 6500 K). Plage commune aux deux : `Settings.within`. Ancien fichier d'état
  `night-light.json` inutilisé (laissé tel quel).
- Vérifié sur banc Sway (horaire de test à 2 min) : hors plage → éteinte ; à la main dans les deux sens ; heure de début →
  allumée ; éteinte à la main puis rechargement → reste éteinte ; nouvelle session dans la plage → allumée ; heure de fin →
  éteinte. Bureau réel : allumée puis éteinte par IPC (gammastep lancé, arrêté après le fondu), aucun nouvel avertissement.
- Revue, passe 1 : plus moyen de se passer de la veilleuse le soir → **interrupteur « Schedule »** (clic droit sur Night Light,
  ton choix), comme « ne pas déranger » : coupé, veilleuse seulement à la main ; le couper dans la plage l'éteint si l'horaire
  l'avait allumée, le rétablir l'allume ; gardé dans `night-light-schedule.json` (activé par défaut), heures toujours dans la
  config machine ; sous-titre des heures masqué quand il est coupé. Horaire appliqué au début de session seulement une fois ce
  fichier lu (un `JsonAdapter` garde ses valeurs par défaut jusque-là, `blockLoading` ou non ; `text()` forcé essayé : il
  réécrivait le fichier de « ne pas déranger » avec ses valeurs par défaut, abandonné). Avertissement rétabli pour des heures mal
  formées (aussi quand la config machine est lue après le démarrage). Drapeaux renommés (`persist.loaded` / `ready` de gammastep).
  Écartés : mise en veille de plus d'un jour avec un choix manuel, heures modifiées dans `hosts/*.json` (appliquées comme une
  heure atteinte), deux `SystemClock`, ancien fichier d'état.
- Vérifié sur banc Sway : horaire coupé et rétabli dans la plage (par l'horaire, à la main), heures de début et de fin
  horaire coupé, 3 nouvelles sessions de suite horaire coupé, vrais rechargements (fichier modifié : `touch` ne recharge pas),
  heures mal formées ; « ne pas déranger » inchangé ; capture du panneau avec la ligne dépliée. Bureau réel : deux rechargements
  sans nouvel avertissement, veilleuse allumée puis éteinte.
- Revue, passe 2 : **« ne pas déranger » avait deux défauts** (antérieurs, vus en traçant le chargement sur banc) : horaire
  appliqué au début de session avec les valeurs par défaut, avant la lecture de `do-not-disturb.json` (horaire coupé ou heures à
  toi : allumé à tort en se connectant le soir) ; valeurs du fichier liées à la config machine dans l'adaptateur, qui les
  remplaçait (et réécrivait le fichier) quand elle était lue après lui (vu sur banc : horaire coupé perdu). Corrigé comme la
  veilleuse : horaire appliqué une fois le fichier lu, fichier sans liaison (valeur absente = config machine ; ton fichier actuel,
  complet, est repris tel quel).
  Écartés : état manuel non gardé d'une session à l'autre (comme « ne pas déranger »), rechargement à la seconde d'une heure,
  `setScheduled` par IPC dans les millisecondes du démarrage, sous-titre avec des heures identiques, avertissement répété à chaque
  modification d'une config mal formée, deux `SystemClock`, logique d'horaire en deux exemplaires (proches, un composant commun
  serait plus gros que l'écart).
- Vérifié sur banc (« ne pas déranger ») : sans fichier, fichier horaire coupé (3 sessions), fichier aux heures à toi contre la
  config, ton fichier actuel, réglage par IPC, 6 vrais rechargements sans avertissement ; bureau réel : état identique avant et
  après, aucun nouvel avertissement.
- Revue, passe 3 : « ne pas déranger » attend aussi l'état de la session (comme la veilleuse) ; heures de la veilleuse
  identiques ou mal formées : sous-titre masqué, un seul avertissement (`validSchedule`, rétabli) ; lecture du fichier d'état
  par une seule fonction (`readSchedule`). Écartés : ancien `night-light.json` non repris (il disait « éteinte », écrit ce
  matin ; le reprendre couperait l'horaire), état manuel d'une session à l'autre (déjà écarté), adaptateur rempli avant le
  signal `loaded` (vérifié), heures fixes sans effet dans la config de gammastep (documentées). Bancs refaits (« ne pas
  déranger » : a à g, 6 rechargements ; veilleuse : sessions, horaire coupé, rechargements, heures invalides), bureau réel :
  état identique, aucun nouvel avertissement.
- Revue, passe 4 : heure lue d'un bloc (`clock.date`) dans les deux horaires (heures et minutes changées l'une après l'autre :
  heure fausse un instant au changement d'heure, bascule de trop avec une limite à la demie ; antérieur pour « ne pas
  déranger ») ; heures de la veilleuse invalides : ligne « Schedule » masquée, avertissement seulement quand elles le deviennent
  (vérifié : aucun au démontage d'un rechargement). Écartés : « ne pas déranger » appliqué quelques millisecondes après
  `Notifs.loaded` au début de session (`Audio` suit le changement), points déjà écartés.
- Revue, passe 5 : clic droit sur Night Light sans effet avec des heures invalides (il repliait les autres lignes) ; en-tête de
  `NightLight.qml` raccourci. Avertissement « Unable to assign [undefined] to bool » des deux horaires : seulement quand un
  rechargement tombe à moins d'une seconde d'un changement de minute (l'horloge de l'instance démontée sonne) ; reproduit avec
  le code d'avant (`Notifs.qml[42]`, 2 fois sur 3), effet du moteur QML, sans conséquence : écarté (la qualification
  `root.minutes` de la passe 2 ne le corrigeait pas, retirée). Écartés aussi : `schedule` de la config machine changé à chaud
  sans effet avant la prochaine heure (comme avant), IPC de l'horaire avec des heures invalides, analyse des heures répétée,
  points déjà écartés.
- Revue, passe 6 : heures de la veilleuse devenues invalides à chaud : l'horaire ne l'éteint plus (seulement à la main, comme
  annoncé ; essai sur banc par écriture atomique, comme un éditeur : un fichier tronqué puis réécrit passe un instant par les
  valeurs par défaut). Le reste : négligeable ou déjà écarté.
- Revue, passe 7 : propriété `loaded` de `PersistentProperties` renommée `restored` (même nom que son signal `loaded()`). Le
  reste : déjà écarté (état manuel d'une session à l'autre, millisecondes du démarrage, heures modifiées dans `hosts/*.json`,
  logique en deux exemplaires) : **revue close**.
- **À tester** : ce soir à 20:00, le bouton s'allume avec l'écran ; l'éteindre à la main, il reste éteint jusqu'à 06:00 ; clic
  droit → « Schedule ». À 21:00, « ne pas déranger » comme avant.

## Copies Nemo : fin, questions, clé USB (2026-11-16)

- Ta demande (article Phoronix sur KDE Frameworks 6.32) : savoir quand une copie est finie ou bloquée sur une question. Nemo
  6.8 ne notifie la fin que si sa fenêtre de progression a été fermée, et n'expose aucune progression par D-Bus.
  Nouveau service `services/FileOps.qml` (`ToplevelManager`, `notify-send`, système de notifications existant) :
  - **fin** : « File Operations / All file operations are finished » quand la fenêtre de progression (titre `NN% …`) se ferme ;
    fermée à la main sous Sway, rien (Nemo notifie lui-même à la vraie fin) ; sous Hyprland, toute fermeture compte (le dernier
    titre y est perdu, ton choix ; `BACKLOG.md`, à signaler en amont) ;
  - **question** (conflit « File conflict », erreurs et confirmations au titre vide) encore ouverte après 3 s : « Waiting for
    your answer », **critique** (reste affichée, ton choix), clic → la fenêtre de la question ; retirée dès la réponse.
- `Compositor.focusWindow` sous Hyprland : `hl.dsp.focus` sur l'adresse ; `Toplevel.activate` y était ignoré (carte Steam du
  tray comprise).
- Clé USB : règle udev `dotfiles/udev/60-qs-desktop-removable-writeback.rules` (disques USB et cartes SD : cache d'écriture
  borné à 64 Mio, `strict_limit`) : la fin d'une copie suit l'écriture réelle, comme KDE 6.32. Étape `install` de
  `system-setup.sh`, ou seule : `removable-writeback`. Test : `scripts/test-removable-writeback.py`.
- Vérifié sur bancs Sway et Hyprland (Nemo réel, copies lancées par `org.Nemo.FileOperations`, Nemo bridé en CPU) : fin
  fenêtre ouverte, fermeture à la main, conflit, erreur, réponse en moins de 3 s (rien), clic (focus sur la question),
  question répondue (notification retirée) ; démarrage complet sans nouvel avertissement ; `test-install.py` 0 échec.
- Règle installée sur `terrier` (`system-setup.sh removable-writeback`, 2026-11-16) et sur le laptop (`install.sh`, 2026-11-17).
- Règle vérifiée sur `terrier` avec une clé USB virtuelle (`dummy_hcd` + `g_mass_storage`, FAT montée par le bureau) : appliquée à
  l'ajout et sur « change » (`strict_limit=1`, `max_bytes` ≈ 16 Mio) ; copie de 1,5 Gio : sans la règle, écritures finies
  (100 %) à 1,2 s puis 11 s bloquées à la fermeture (option `flush` d'udisks pour FAT ; en exFAT, fin annoncée avant
  l'écriture) ; avec, progression régulière, 100 % à 10,8 s, écrite à 11,0 s.
- Valeur portée à 64 Mio (ta remarque : clés rapides, SSD USB) : disque loop en mémoire (~3,5 Go/s), 16 Mio y perd 25 à 40 %
  du débit, 64 et 128 Mio aucun. **À refaire par toi** : `./system-setup.sh removable-writeback` (sans `sudo`).
- Revue, passe 1 : disques et SSD externes en boîtier SATA ratés par la règle (systemd y met `ID_BUS=ata`, vu dans le code
  d'`usb_id`) : USB reconnu par le parent ; conflit Nemo en français non reconnu (titre lu dans la traduction de Nemo,
  `gettext`) ; avertissement de `FileOps` à chaque rechargement. Écartés : rechargement et double question non reproduits
  (Nemo traite une opération à la fois), annulation et fermeture à la main sous Hyprland (ton choix), dossier « NN% … ».
- Revue, passe 2 : clé chiffrée (LUKS) non limitée, ses écritures passant par `dm-N` (clé virtuelle chiffrée : 0 → 64 Mio
  avec la nouvelle ligne) ; boîte d'erreur Nemo sans rapport avec une copie notifiée comme une question : notification
  seulement si la boîte n'a pas le focus, titre « Nemo » ; Hyprland : fenêtre tout juste ouverte jamais focalisée (carte
  Steam), liste relue jusqu'à 2 s. Documenté : limite convertie par le noyau en part de la mémoire, btrfs non couvert.
  **À refaire par toi** : `./system-setup.sh removable-writeback` (la règle a changé).
- Revue, passe 3 : notification de question fermée sans répondre renvoyée toutes les 3 s (elle ne revient plus qu'après
  être repassé par la question) ; relance du focus Hyprland arrêtée dès le focus donné et jamais sans cible (attente sur
  événement essayée : Hyprland lie la fenêtre sans nouvel événement de liste, relecture bornée gardée). Filtre des
  fenêtres Nemo par `ScriptModel` essayé puis retiré (avertissement au démarrage).
- Revue, passe 4 : règle udev annoncée dans les étapes système d'`install.sh` (liste, progression, retrait). Rechargement
  pendant une question non reproduit (une seule notification, retirée à la réponse) ; le reste est négligeable.
- Revue, passe 5 : rien que du négligeable (fenêtre Nemo sans titre pendant un chargement lent, jamais vue sur banc ;
  SSD USB de travail limité aussi, sans perte de débit mesurée) : **revue close**.
- **À tester** : vraie copie Nemo sur un autre espace → notification de fin ; copie vers un dossier où le fichier existe →
  « Waiting for your answer », clic ; quand l'occasion se présente, une vraie clé (exFAT surtout).

- Retour de ton test : notification de fin détaillée (« src → dst » : nom de la source et du dossier d'arrivée, sans
  chemin ; sinon le statut de Nemo, « Moving files to trash »…), icône de Nemo (`system-file-manager`), bouton « Open
  folder » qui ouvre le dossier d'arrivée (`Places.open`) ; son chemin vient des fichiers que Nemo écrit pendant la copie
  (`/proc/<pid>/fd`, ton choix), sans bouton s'il n'a pas été trouvé. Le titre sans pourcentage se perd aussi sous Sway
  (vu sur banc) : toute fermeture de la fenêtre de progression y compte désormais comme une fin, comme sous Hyprland.
  Vérifié sur bancs Sway et Hyprland (corps, bouton, dossier ouvert au premier plan ; question hors focus, clic, réponse,
  notification fermée sans relance ; extraction testée sur les statuts anglais et français, nom avec `&`). Rappel : le bouton ne sert que pendant l'affichage (4 s, suspendu au survol).
- Revue du bouton, passe 1 : source et arrivée dans des dossiers du même nom (`a/X/Music` → `b/X`, ou `Music` → `Music` d'une
  clé) : « Open folder » ouvrait la source (lue la première parmi les fichiers de Nemo) ; seuls les fichiers ouverts en
  écriture comptent désormais (vérifié sur banc Sway : `b/X`). Dossier cherché à nouveau quand une opération suivante
  reprend la même fenêtre, et plus du tout sans noms dans le titre (corbeille, suppression).
- Revue du bouton, passe 2 : copie vers gvfs (partage réseau, téléphone), écrite par gvfsd et non par Nemo : dossier jamais
  trouvé, recherche relancée à chaque titre pendant toute la copie ; 20 essais au plus par opération (trouvé au 5e sur banc).
- Revue du bouton, passe 3 : rien que du négligeable (rechargement du bureau pendant une copie : fin annoncée ; plusieurs
  éléments sélectionnés : un seul nom dans le titre, statut de Nemo et pas de bouton ; copie vers gvfs : pas de bouton) :
  **revue close**.

## Bulle de téléchargements des web apps (2026-11-16)

- Ton constat : dans la web app Outlook, après un téléchargement, un panneau s'ouvre à gauche de la fenêtre et sort de
  l'écran. C'est la bulle de téléchargements de Chromium (vue partielle, ouverte d'elle-même à la fin d'un téléchargement) ;
  toutes les web apps `chromium --app` sont concernées, pas le navigateur principal.
- Cause : bogue de Chromium. Sans barre d'outils, la bulle reste accrochée au bouton « Téléchargements » jamais dessiné, à
  l'origine de la fenêtre, flèche `TOP_RIGHT` : elle s'ouvre à gauche de la fenêtre, et Linux ne la recadre pas (X11 comme
  Wayland). Rien à corriger dans Hyprland, Sway ou Quickshell. Corrigé en amont le 2026-11-11 (commit `76b11cb59d`, « Anchor
  the download bubble inside windows without a toolbar », bulle au coin haut droit du contenu), après la branche de 159 :
  **Chromium 160**, stable prévue le 2027-01-05 (installé : 157.0.8103.38).
- Ton choix : attendre Chromium 160. Écarté : couper « Show downloads when they're done »
  (`download_bubble.partial_view_enabled`) dans les profils des web apps. Aucun code ni réglage modifié, `terrier` compris.
- **À tester** après la mise à jour vers Chromium 160 : télécharger une pièce jointe dans Outlook → bulle dans la fenêtre,
  coin haut droit.

## Aperçu Wi-Fi au survol (2026-11-16)

- Ton constat : au survol de l'icône Wi-Fi, « Networks · searching… » sans réseau ; au clic, la liste apparaît. Cause : l'aperçu
  « léger » (phase 8, archive) ne lançait la recherche Wi-Fi qu'une fois le panneau épinglé ; sans elle, Quickshell ne liste que
  les réseaux enregistrés à portée (aucun depuis que tu as oublié Uni-Fi Guest et Uni-Fi). Corrigé : recherche dès l'aperçu
  (liste remplie aussitôt depuis celle de NetworkManager, ~30 ms mesurés) ; la vérification de connectivité reste à
  l'épinglage, la recherche Bluetooth inchangée. Test : scanner actif en aperçu, coupé à la fermeture (contre-épreuve : échec
  sur l'ancien code).
- **À tester** : survol de l'icône Wi-Fi → liste des réseaux.

## Wi-Fi entreprise depuis le panneau (2026-11-16)

- Ta demande : Uni-Fi et eduroam (WPA2 802.1X) renvoyaient vers « Network settings… ». Tes choix : formulaire dans le panneau,
  PEAP ou TTLS (PEAP par défaut), domaine du serveur facultatif (certificat vérifié s'il est rempli, sinon aucune vérification).
- Clic sur un réseau entreprise inconnu : « Sign in to X », onglets PEAP / TTLS, Username, Password, « Server domain
  (optional) », bouton « Connect » (aussi sous le mot de passe WPA) actif une fois les champs requis remplis ; Entrée dans un
  champ fait de même, Tab d'un champ à l'autre (`PanelField`). WPA3 192 bits, LEAP et WEP : toujours l'éditeur.
- Mécanisme (`ARCHITECTURE.md` § 7.6) : `nmcli connection add` sans secret ni connexion automatique (sinon NetworkManager
  l'active aussitôt et l'échec ressemblerait à un refus), puis `NMSettings.write` du mot de passe, puis `connectWithSettings` ;
  connexion automatique écrite seulement après réussite. Le mot de passe ne passe jamais par une ligne de commande.
- Ton essai (2026-11-16) : première connexion à Uni-Fi réussie (PEAP, certificat du serveur signé par une autorité publique). Mauvais mot de passe :
  rien affiché, et le mot de passe restait enregistré. Cause (journal) : le serveur refuse aussitôt (erreur 691), mais
  NetworkManager n'abandonne qu'au bout de 25 s (`NoSecrets`) ; le panneau ne suivait la connexion que s'il restait ouvert.
  Corrigé : connexion suivie par le service, panneau maintenu ouvert pendant ce temps ; échec gardé et montré à l'ouverture
  suivante (« Wrong username or password for X » en rouge, saisie reprise, mot de passe vide) ; nouveau réseau : profil
  supprimé après un échec ou une annulation (règle des réseaux enregistrés : passe 3 ci-dessous).
- Mot de passe renouvelé périodiquement (ta remarque) : quand le mot de passe enregistré n'est plus bon, la connexion
  automatique échoue hors panneau (`NoSecrets`) ; notification « Uni-Fi refused the saved password — It may have expired »
  (panneau fermé) et formulaire rouge à l'ouverture du panneau, identifiant repris ; rien d'effacé. Autres causes hors panneau
  (signal, réseau perdu) : rien. Toute notification seulement panneau Wi-Fi fermé.
- Revue en boucle (ta demande), passe 1 (`/code-review high`, 10 constats, 9 retenus) : connexion qui pouvait rester bloquée
  avant « Connecting » (garde-fou par étape) ; autre connexion demandée pendant la tentative (abandon propre) ; échec consommé
  par un simple aperçu au survol puis perdu (montré une fois le panneau épinglé, notification sans panneau épinglé) ; UUID lu
  dans la sortie traduite de `nmcli` (UUID choisi par le service) ; TTLS + PAP sans domaine (mot de passe en clair vers un faux
  point d'accès : domaine exigé) ; échec de signal qui effaçait un bon mot de passe puis annonçait un mot de passe « expiré »
  (gardé ; effacé seulement sur refus ou annulation, et ces profils ne sont plus annoncés « expirés ») ; réseau disparu
  (référence d'objet détruit : ni `null` ni erreur, propriétés indéfinies) ; deux créations rapprochées (un processus par
  connexion, profil abandonné supprimé) ; liaison réelle de la surveillance hors panneau non testée (testée). Écarté : panneau
  gardé ouvert par l'identifiant prérempli (voulu : formulaire d'échec). En plus : `--` avant le texte de `notify-send` (un SSID
  commençant par `-` serait lu comme une option). Contre-épreuve : le nouveau test échoue sur l'ancien code (TTLS sans domaine
  accepté, premier contrôle). Pendant la mise au point, un plantage de Quickshell propre au banc (`createObject` d'un faux réseau
  avec un singleton pour parent, depuis un `IpcHandler`) : faux réseau créé sans parent.
- Passe 2 (10 constats, 8 retenus + 3 des écartés) : profil « mot de passe pour cet utilisateur » (nm-connection-editor) dont
  le mot de passe écrit était jeté faute d'agent, boucle de refus (reproduit sur NetworkManager ; `password-flags` 0 écrit avec
  lui, vérifié) ; suivi `pending` d'un réseau WPA mêlé à une connexion entreprise ; échec en attente derrière le formulaire d'un
  autre réseau jamais montré (montré à sa fermeture) ; échec dépassé gardé après une connexion réussie (oublié) ; abandon
  pendant l'écriture (effacement après son arrivée) ; profil oublié pendant la tentative (sans erreur) ; fin de `nmcli` après
  une connexion réussie qui aurait supprimé le profil (seul un abandon marqué supprime) ; même réseau déjà affiché (mot de passe
  tapé vidé). Aussi : alias `wifiScanning` retiré, commentaire de tête raccourci (renvoi ici), contrôle que le test raccourcit
  bien les délais. Gardés (tes choix) : 10 s (`auth-timeout` ; eduroam loin de chez soi peut dépasser) et domaine facultatif
  avec PEAP (MSCHAPv2 attaquable hors ligne sans vérification du certificat). Contre-épreuve : échec sur le code de la passe 1.
- Passe 3 (10 constats, 7 retenus) : **changement de règle** — l'effacement du mot de passe tapé sur un réseau déjà enregistré
  pouvait effacer le seul bon (l'ancien est déjà remplacé), demandait une mécanique fragile (effacer après l'écriture) et
  rendait muette la connexion automatique suivante. Désormais : profil d'un nouveau réseau supprimé après un échec ou un
  abandon (inchangé) ; profil existant gardé avec le dernier mot de passe tapé, son échec suivant est signalé. Aussi : garde-fou
  porté à 60 s avant la connexion (autorisation polkit) ; mot de passe enregistré refusé au clic annoncé « expiré », pas
  « Wrong username or password » (titre non rouge, message rouge) ; « Cancel » d'un autre réseau n'abandonne plus la connexion
  suivie ; le panneau prend l'échec par `takeSignInFailure()` (les widgets n'écrivent pas les services) ; un seul texte par
  échec (`failureText`). Négligeables : deux échecs simultanés sur deux réseaux (un seul montré), ancienne activation imputée
  à la nouvelle si l'on soumet pendant une reconnexion automatique, mot de passe tapé gardé après un échec de signal puis
  annoncé « expiré ». Contre-épreuve : échec sur le code de la passe 2 (texte de notification, premier contrôle modifié).
- Passe 4 (10 constats, 5 retenus) : panneau retenu pendant la connexion (jusqu'à 90 s, clavier pris : plus retenu, l'échec
  est notifié puis montré) ; nouveau clic sur le réseau suivi pendant sa création (ignoré) ; Wi-Fi coupé pendant la tentative
  (abandon sans message) ; liste surveillée reconstruite à chaque variation de signal (liste non triée). Écartés après
  vérification : écriture identique sans `settingsChanged` (NetworkManager le signale aussi, vérifié) ; formulaire d'un réseau
  disparu (Qt remet `passwordFor` à null, testé). Négligeables : profil « demander à chaque fois » annoncé « expiré » (le
  message mène à la bonne action, le mot de passe tapé est alors gardé par le système), `connectionFailed` plus d'1 s après la
  déconnexion. Idée notée dans `BACKLOG.md` : un seul suivi des connexions pour tous les réseaux. Contre-épreuve : échec sur le
  code de la passe 3 (panneau retenu).
- Passe 5 (10 constats, 8 retenus, tous mineurs) : mode avion, interrupteur ou `nmcli radio` pendant la tentative (abandon
  sans message, comme l'interrupteur du panneau) ; formulaire d'échec resté ouvert (et clavier pris) en recliquant son réseau ;
  réseau disparu entre l'écriture et la connexion (sans erreur) ; « Forget » du réseau suivi annoncé comme un échec ; formulaire
  d'échec resté affiché après une connexion réussie ; échec en attente derrière un autre formulaire jamais notifié si le panneau
  se refermait (notifié à la fermeture) ; `nmcli` en échec (profil éventuel supprimé, plus d'entrée laissée) ; garde-fou avant
  la connexion annoncé « weak signal or wrong password » (message générique). Déjà traités : mot de passe tapé qui remplace un
  bon (règle de la passe 3), suivi WPA séparé (`BACKLOG.md`). Contre-épreuve : échec sur le code de la passe 4.
- Passe 6 : **arrêt de la revue**, plus que du négligeable. Retouches faites : « Forget » retire aussi l'échec en attente de son
  réseau, la règle « réseau suivi » passe dans le service (`forgetNetwork`, `isSigningIn`), propriété `signingIn` (tests
  seulement) retirée, création abandonnée nettoyée même si `nmcli` échoue. Négligeables ou déjà décidés : mot de passe tapé qui
  remplace un bon (passe 3), PEAP sans domaine ni identité anonyme (ton choix), soumission pendant une reconnexion automatique
  du même réseau (message générique après 90 s), profil créé visible avant d'être lu (vérifié : il apparaît lu), saisie effacée
  par un nouvel échec du même réseau (rare ; la passe 2 demandait l'inverse), nettoyage des profils créés en trois chemins
  (forme ; testé).
- Délai avant le refus : 10 s au lieu de 25 (ta demande) : `802-1x.auth-timeout 10` dans les profils créés par le panneau
  (accepté par `nmcli`, vérifié hors ligne) ; un profil créé avant garde 25 s.
- Petit changement : Entrée sur un mot de passe WPA vide ne ferme plus le formulaire (il reste ouvert).
- Vérifications : comportement de Quickshell 0.3.2 sur un profil d'essai jamais activé (`autoconnect no`, supprimé ensuite) :
  profil apparu déjà lu dans `nmSettings`, `write` fusionne clé par clé (méthode, phase 2, identifiant gardés), `settingsChanged`
  ~40 ms après une écriture du seul secret, mot de passe enregistré (drapeaux 0), gardé par une écriture sans secret,
  effacé par `clearSecrets` (identifiant gardé). Chaîne complète sur le vrai NetworkManager
  non jouée (refusée par le contrôle de permissions : elle aurait laissé un profil Uni-Fi à connexion automatique) : couverte
  par `test-network.py` sur réseaux factices (nouveau test, ci-dessous). `test-network.py` complet OK sur Sway headless, sans
  avertissement ; deux défauts préexistants du test corrigés : filtre des avertissements trompé par les couleurs du journal,
  erreur Zink de Mesa sur banc sans GPU (`LIBGL_ALWAYS_SOFTWARE=1`). Démarrage complet de la copie sur banc : aucun nouvel
  avertissement. Bureau réel rechargé sans erreur.
- **À tester à la main** : Forget sur Uni-Fi (le profil de ton essai garde le mauvais mot de passe), puis un mauvais mot de
  passe : ~10 s de « Connecting… », puis formulaire rouge (aussi en fermant le panneau pendant l'attente puis en le rouvrant) et
  Uni-Fi non enregistré ; puis le bon, avec « Connect » ; plus tard, au renouvellement du mot de passe : notification et
  formulaire rouge ; domaine du serveur (nom du certificat, donné en session) ; eduroam
  (`identifiant@établissement`) ; Tab, Entrée.

## Word, Excel, PowerPoint dans « Ouvrir avec » (2026-11-16)

- Ton choix : **import guidé**. Les lanceurs Word / Excel / PowerPoint déclarent leurs formats (docx, docm, doc, odt ; xlsx,
  xlsm, xlsb, xls, ods, csv ; pptx, pptm, ppsx, ppt, odp ; noms MIME tels que GIO les rend, `macroEnabled` compris) et passent
  par `dotfiles/webapps/open-file %f -- chromium …` : chemin copié (`wl-copy`), rappel « Upload, then Ctrl+L, Ctrl+V, Enter »
  (`notify-send`), web app lancée **sans** le fichier (sinon GLib l'ajoute même sans `%f` et Chromium le télécharge, vérifié).
- LibreOffice reste par défaut, écrit pour ces types dans `dotfiles/mime/defaults.list` : sans cela, un lanceur de
  `~/.local/share/applications` passe avant `/usr/share` et devient le défaut (vérifié avec GIO).
- `fill_template` : guillemets sur tout argument de la ligne `Exec` qui contient un chemin (relais compris), ligne `Exec` seule :
  corrige le défaut du 2026-11-15 (expression qui traversait les sauts de ligne). Moniteur : relais sauté comme `env`, la web
  app garde son nom (test ajouté, contre-épreuve : l'ancien code voyait `open-file`).
- Écarté : envoi automatique dans OneDrive par rclone. Essai avec le binaire officiel (empreinte vérifiée, sans paquet) :
  l'organisation exige l'approbation d'un administrateur. Binaire, config et fichiers d'essai supprimés ; aucun jeton créé.
- Vérifications : suite de l'installateur 0 échec (2 contrôles ajoutés : relais du lanceur Word, docx par défaut à LibreOffice) ;
  `test-monitor.py` OK ; environnement XDG jetable avec dépôt sous un chemin à espace : `desktop-file-validate` OK, 15 types
  avec LibreOffice par défaut et la web app proposée, lancement par `gio launch` (outils remplacés par des enregistreurs) : chemin
  avec espaces et parenthèses copié intact, Chromium sans fichier, chemins entre guillemets d'un seul tenant, sans fichier
  la web app seule. Installation locale ciblée (3 lanceurs identiques à l'ancien modèle, Outlook non touché ; empreintes du
  registre mises à jour) : même résultat sur ta session. Bureau réel vivant, aucun QML modifié.
- Testé à la main par toi (2026-11-16) : OK (Ouvrir avec → web app, import guidé).
- `terrier` (ton choix : garder ses lanceurs, `install.sh` n'y a jamais tourné) : relais et formats ajoutés à la main par SSH à
  Word9053, Excel7169 et Powerpoint7635 (`text/html` remplacé), sauvegardes `.bak-2026-11-16` ; `%7B`, `%7D`, `%2C` des adresses
  SharePoint écrits `{`, `}`, `,` : GIO supprime les codes `%` inconnus même entre guillemets (adresse cassée, vérifié), pas
  Quickshell ; Chromium envoie l'adresse telle quelle (vérifié). Défauts : LibreOffice pour ces types (avant, ChatGPT pour docx,
  pptx, csv ; xlsx déjà à Calc), `mimeapps.list.bak-2026-11-16`. `gio launch` (outils remplacés par un enregistreur) : fichier
  à espace intact, adresse intacte. **À tester sur `terrier`** : Ouvrir avec Word / Excel / PowerPoint ; Word et Excel ouvrent
  ton document SharePoint et non l'accueil : voir où se trouve « Upload » (Fichier → Ouvrir, sans doute).
- À examiner : pendant l'essai, le lien de connexion de rclone, ouvert par Ctrl+clic dans GNOME Terminal, est parti dans une
  web app au lieu du Chromium principal.

## Webapp Outlook (2026-11-15)

- Lanceur **Outlook** sur le modèle des applications Office : Chromium, profil isolé `Outlook`, extension `open-links`,
  icône Papirus `ms-outlook`, catégorie Office. Pris en charge automatiquement par l'installateur ; aucune nouvelle dépendance.
- Installation locale ciblée avec les fonctions existantes : URL exacte fournie par l'utilisateur, manifeste natif, thème GTK,
  barre de titre système et refus des extensions externes ; changements enregistrés pour le retrait. Adresse personnelle
  conservée uniquement dans le lanceur local. Le modèle public ouvre la messagerie sans paramètres personnels ; une relance
  d'`install.sh` remet cette URL générique, mais conserve le profil et la connexion Microsoft.
- Vérifications dans un dossier personnel jetable : génération réelle par `step_webapps`, préférences via `chromium_profiles`,
  validation desktop Outlook, manifeste natif et second passage idempotent OK. Installation locale relue : URL exacte,
  préférences, manifeste et lecture par Gio OK. `git diff --check` conforme. Aucun changement QML ni action NordVPN.
- Essai supplémentaire avec espace dans HOME : défaut préexistant de `fill_template` (expression `[^ ]*` traversant les
  sauts de ligne et fermant un guillemet après la ligne Exec) ; corrigé le 2026-11-16 (ci-dessus).
- Aucun compositeur ni processus Quickshell visible dans l'environnement de travail ; aucun banc créé, aucune relance.
  À vérifier à la main : ouvrir Outlook depuis le lanceur, se connecter et vérifier la navigation authentifiée.
- `terrier` (2026-11-16, sans `install.sh`, comme ses autres lanceurs) : modèle développé à la main dans
  `~/.local/share/applications/WebApp-Outlook.desktop` (URL générique du dépôt), profil `ice/profiles/Outlook` créé avec le
  manifeste natif et les réglages de `chromium_profiles` (thème GTK, barre de titre système, extensions du navigateur refusées).
  `desktop-file-validate` OK, lu par Gio. **À tester sur `terrier`** : lancer Outlook, se connecter, lien externe → Chromium principal.

## Machines

- **`terrier`** (desktop, référence) : Arch, i9-9900K, RTX 2080 (pilote propriétaire) ; trois écrans : DP-1 (LG 27GN950, gauche,
  scale 1.5), DP-2 (Dell AW3418DW, centre, principal), DP-3 (LG 27GN950, droite, scale 1.5) ; espaces 1-3 / 4-6 / 7-9.
- **`corelabs-laptop`** : Arch installé avec `install.sh` ; développement repris sur le laptop, session Hyprland 0.57.1. Dalle
  interne 1920×1200 à 60 Hz (CSO 0x1471), échelle 1 explicite sous Sway et Hyprland.
- Versions (2026-11-09) : Quickshell 0.3.2, Sway 1.12, Hyprland 0.57 (**config Lua** : pas de `hyprctl keyword`, `dispatch` en
  syntaxe Lua).

## Phases

| Phase | Contenu | État |
|---|---|---|
| 0 – 9 | Audit → parité Hyprland | faites (2026-10-15 → 2026-11-03) |
| 10 | Bascule (configs dans `dotfiles/`, lancement par `scripts/desktop.sh` ; retour arrière : `docs/ROLLBACK.md`) | faite (2026-11-03) |
| 11 | Écran de connexion greetd + greeter Quickshell | faite : en service sur `terrier`, connexion avec trousseau déverrouillé (2026-11-08) |
| 12 | Portabilité | faite sauf les **tests sur le vrai laptop** (ci-dessous) |

Ensuite (pas de phase 13) : maintenance et idées de `BACKLOG.md`, une à la fois, avec ton accord.

## Phase 12 — ce qui existe

- `install.sh` (`README.md`) : paquets officiels d'abord (`[multilib]` activé, `paru-bin` seule construction AUR ; Claude Code
  par son script officiel ; NordVPN, Plex, RustDesk seulement documentés), paquets selon la carte (`deps/gpu.txt`), profil optionnel jeux, liens des configs,
  thème Catppuccin (archives officielles vérifiées, `deps/themes.txt`), réglages (dconf, applications par défaut, web apps, Chromium
  et web apps en thème GTK, Deluge sans icône de tray), fonds d'écran clonés, config machine, étape système (greeter, sonde
  réseau, `scripts/system-setup.sh` : Samba, services, groupes). `--dry-run`, `--uninstall`, idempotent.
- Choix retenus avec toi : GNOME Terminal + fastfetch (thème neofetch repris), dossiers Papirus lavande, pas de btop (moniteur
  Quickshell), `power-profiles-daemon` seulement sur laptop, fond par défaut `simple/wallhaven-j37lop.png`, Qt en Kvantum Catppuccin,
  toutes les applications sur le thème GTK. Pas d'autres distributions pour l'instant (`BACKLOG.md`).
- Tests : `python3 scripts/test-install.py` (dossier personnel jetable : simulation, installation, idempotence, retrait) : 0 échec.
  Trois VM Arch vierges (image officielle « basic » du 2026-11-01, disque overlay, `~/.cache/qs-desktop-vm`, gardé pour d'autres
  essais) : installation complète, second passage sans changement, greetd → Sway, thème, fonds, `--uninstall`. Détail : archive.
- Revue de code de la phase 12, passe 1 (2026-11-09, après ton essai réel : questions invisibles d'`install.sh`, corrigées) :
  10 constats corrigés — fichier machine non committé absent de la copie du greeter (session par défaut fausse sur NVIDIA),
  `--uninstall` qui supprimait `hosts/<machine>.json`, configs liées par stow (sauvegarde du lien au lieu du contenu), multilib
  sans confirmation et bloquant, thème Chromium jamais défait (seule la clé est maintenant restaurée), test bloqué sur un
  terminal, dépôt cloné à l'emplacement du lien, saut de ligne final perdu, `git pull` pouvant demander un mot de passe,
  `--help`. Tests ajoutés ; contre-épreuve : 4 échecs sur l'ancien code, 0 sur le nouveau.
- Passe 2 : 10 constats corrigés — fichier Sway machine non trouvé hors du dépôt (correctif de la passe 1), profil jeux sans
  multilib (désormais retiré avec message), retrait qui supprimait un vrai dossier ayant remplacé un lien, anciennes valeurs dconf
  notées avant toute écriture, fichier illisible / python-gobject absent / `.bashrc` disparu sans arrêt, curseur du greeter copié
  avec l'étape du greeter, **Samba sans accès invité** (laptop sur Wi-Fi public), multilib gardé au retrait, `deps/` ; en plus,
  `USER` absent (lancement hors session) géré. Essais jetables : Latin-1, lien remplacé, `.bashrc` supprimé, sans `USER` : OK.
- Passe 3 : `pciutils` installé en premier puis cartes lues par `lspci` (ton choix), NetworkManager seul gestionnaire de réseau
  (un autre actif est remplacé, remis au retrait), Geany ouvert respecté, `EDITOR="geany -i"` (attend la fermeture), retrait qui
  garde à côté (`<fichier>.uninstall-<date>`) tout réglage modifié par une application depuis l'installation, archives du thème
  ni téléchargées ni extraites si déjà en place, applications par défaut lues en une fois, pas d'attente libvirt aux relances ni
  d'appel libvirt en simulation, `deps/` complété. Contre-épreuve : l'ancien code perd le réglage modifié.
- Passe 4 : iwd aussi désactivé au profit de NetworkManager (services désactivés, paquets gardés), sortie de `virsh` lue en
  anglais (idempotence en français), copie gardée au retrait aussi à travers un lien stow, retrait sans session utilisateur,
  script système en échec signalé sans arrêter la suite, `pacman -Syu` avant `pciutils`, rien pour Chromium s'il est absent,
  `wallpapersDir` de la config machine respecté, code commun factorisé (profils des web apps, sauvegarde avant écriture),
  archive Geany seulement si besoin.
- Passe 5 : second `--uninstall` non bloqué, chemins non ASCII / `&` / `|` des web apps corrects, Samba limité à la machine
  et au réseau des VM (`hosts allow`), bascule vers NetworkManager seulement au redémarrage (connexion jamais coupée),
  `paru` non bloquant, dconf : clé modifiée depuis gardée au retrait, dossier Images comme `Places.qml`, simulation sans
  téléchargement. Suite : 0 échec.
- Passe 6 + tes retours de VM : NetworkManager réglé sur iwd (archinstall « iwd backend ») → iwd gardé, retrait système qui
  continue après un échec, dconf injoignable non bloquant, lien stow vers un fichier absent gardé au retrait, simulation qui annonce
  le bon dossier Images, un seul `pacman -Syu`. **Chromium** : thème GTK vérifié en VM ; seul le profil réellement ouvert (verrou
  `SingletonLock`) bloque, et tout réglage remis à plus tard est rappelé à la fin (« Pas encore fait »). **Gammastep Indicator**
  masqué du lanceur (inutile : la barre lance gammastep). **Écran de connexion** : fond de la config machine dès le premier
  démarrage (avant, uni jusqu'à la première session). Ghostty : absent de `deps/`. Kvantum gardé (ton choix).
- Passes 7 à 9 : liens Chromium, config machine illisible, dossier Papirus inattendu, `pciutils`… ne bloquent plus la suite ;
  `/etc/environment` sans saut de ligne final ; réseau libvirt relu une seule fois (idempotence) ; dossier Images désactivé ;
  **Deluge** : identifiant `deluge.desktop` (torrents et liens magnet ; sur `terrier`, `~/.config/mimeapps.list` pointe encore
  vers l'ancien nom absent) ; dossier de thème ou curseur remplacé par le tien mis de côté, jamais supprimé ; NetworkManager
  absent → aucun autre gestionnaire désactivé. VM vierge : installation, 2e passage **0 changement**, greeter avec fond dès le
  1er démarrage, Chromium « Thème : GTK ». Passe 9 : restes négligeables (laissés : triptyque de `terrier` retiré à ta demande,
  `.bashrc` vide laissé si absent avant, Python lancé plusieurs fois). **Série de revues close.** Reste : nouvel essai dans ta VM.
- Dépôts `qs-desktop` et `wallpapers` **publics** (audit de l'historique sans secret ; adresse e-mail des commits gardée).
- Tes retours de VM (2026-11-09, Chromium) :
  - **Boutons réduire / agrandir / fermer** : ils venaient du cadre dessiné par Chromium (`browser.custom_chrome_frame`, réglé
    sur `false` sur `terrier`). `install.sh` règle « barre de titre et bordures du système » dans le profil principal **et**
    les web apps (ton choix) ; vérifié sur banc et en VM, thème GTK conservé.
  - **Extensions** : les 9 de ton profil, DOTLAN ESI Radar exclue (`dotfiles/chromium/extensions.txt`). Étape système
    (question dédiée) : `/usr/share/chromium/extensions/<id>.json`, installation depuis le Chrome Web Store au démarrage,
    activées sans question, retirables. Ce dossier vaut pour tous les profils, donc les web apps les refusent par leur
    profil (`extensions.external_uninstalls`). VM : 9 extensions dans le navigateur, 0 dans les 6 web apps ; `--uninstall`
    → désinstallées au lancement suivant.
  - **nightTab** : réglages sauvegardés dans `dotfiles/chromium/nighttab.json` (favoris publics, recherche résiduelle
    vidée) ; import en un clic (ton choix), rappelé en fin d'`install.sh`. Import vérifié en VM : page identique.
  - **Thème GTK au 1er lancement** (« GTK coché, rendu standard ») : **non reproduit**. Banc Sway et environnement Hyprland,
    boîte « conditions d'utilisation » acceptée, puis VM vierge par ton parcours exact (greetd → Hyprland → Super+A → Accept) :
    Catppuccin dès la première fenêtre (barre `#313244` / `#181825`). Profil de ta VM lu sur disque : rien d'anormal (fichier
    final après ta correction). À revoir au prochain essai : capture + `chrome://settings/appearance` si ça se reproduit.
  - Tests : `test-install.py` 0 échec (nouveaux contrôles : barre de titre, refus des extensions dans les web apps, refus
    existant gardé et remis) ; VM : installation code 0, 2ᵉ passage sans changement Chromium, retrait.

## Reprise sur le laptop

1. Installer Arch (archinstall : nom de machine **fixe**, NetworkManager, pilote graphique), puis :
   `sudo pacman -S --needed git && git clone https://github.com/Crystal4276/qs-desktop.git ~/qs-desktop && cd ~/qs-desktop && ./install.sh`.
2. Committer le `hosts/<laptop>.json` créé par `install.sh` ; ajouter si besoin `dotfiles/sway/hosts/<laptop>.conf` et
   `dotfiles/hypr/hosts/<laptop>.lua` (échelle de l'écran interne, disposition du clavier).
3. Points propres au laptop, à régler à ce moment-là :
   - **barre principale sur un écran étroit** : en VM à 1280 px, la pilule volume + curseur chevauche la pilule CPU / mémoire ;
   - **GPU hybride Intel + NVIDIA** : `sway` exige `--unsupported-gpu` ; `sway-vulkan.desktop` n'est installé que si NVIDIA est la seule
     carte → choisir la session dans `greeter.defaultSession` de la config machine ;
   - **disposition du clavier** : aucune réglée dans le dépôt (`us`) ; si le laptop en règle une, la mettre aussi dans le Sway de
     l'écran de connexion (`dotfiles/greetd/sway.conf` ou fichier machine inclus par `scripts/greeter.sh`).
4. Le banc d'essai et les règles de `docs/DEVELOPMENT.md` s'appliquent aussi sur le laptop (le bureau tourne depuis le dépôt).

## Affinage laptop — échelle (2026-11-09)

- Diagnostic : Hyprland choisissait automatiquement une échelle de 1.5 sur la dalle 1920×1200, soit seulement 1280×800 logiques.
  Le centre de `terrier` était à 1 (les deux LG 4K à 1.5). Choix validé : échelle 1 pour le bureau et toutes les applications.
- Configurations machine Sway et Hyprland ajoutées : dalle identifiée par description, mode préféré conservé, écrans externes
  inchangés. Sway utilise le fabricant EDID avec virgule et `Unknown` pour la série absente ; Hyprland retire cette virgule.
  Le fichier Sway des sorties est aussi repris par `scripts/greeter.sh` à la prochaine mise à jour de sa copie système ; aucune
  modification système effectuée ici.
- Validations : syntaxe Lua, `Hyprland --verify-config` et `sway --validate` OK (inclusion machine Sway vérifiée dans le log).
  `test-outputs.sh sway` et `test-outputs.sh hyprland` sur copie isolée : **0 échec** chacun ; bancs arrêtés.
- Session réelle : rechargement Hyprland appliqué, 1920×1200 logiques à l’échelle 1, aucune erreur de configuration ; même
  instance Quickshell vivante. Capture avant/après (`.shots/laptop-scale-before.png`, `laptop-scale-after.png`) : barre sans
  chevauchement, volume et curseur de nouveau visibles. Contrôle visuel du panneau de réglages à l’échelle 1.
- Reste à vérifier à la main : rendu dans une vraie session Sway (description de sortie et échelle), persistance après reconnexion.

## Affinage laptop — rétroéclairage du clavier (2026-11-09)

- Choix corrigé et appliqué : **toujours allumé sur secteur, extinction après 30 secondes sans activité sur batterie**.
- Réglages natifs du BIOS, relus après écriture avec authentification administrateur ; détails et retour arrière dans
  `hosts/laptop-bios.md` (sans identifiant ni modèle matériel). Pas de changement QML ni de service ajouté.
- Le BIOS signale un redémarrage nécessaire. Reste : redémarrer, attendre plus de 30 s sans activité sur
  secteur, puis débrancher et vérifier l'extinction à 30 s sur batterie, le rallumage à la frappe et au rebranchement.
- **Exception (2026-11-12, ta demande)** : écrans en veille → clavier éteint aussi, même sur secteur ; niveau remis à la reprise.
  `services/Idle.qml` : `brightnessctl -s set 0` à la veille, `-r` à la reprise (et au rallumage après une relance de Quickshell
  écrans éteints), LED trouvée par le nom standard `*::kbd_backlight` (rien de propre à la machine), laptop seulement, une seule
  sauvegarde par veille (une seconde aurait gardé 0 : vu par le test). Écriture par logind sans droits root, vérifiée sur la vraie
  LED (`dell::kbd_backlight` : 2 → 0 → 2 en ~0,06 s). Le BIOS n'est pas touché ; il garde ses délais hors veille.
- Tests : `test-idle-lock.py` complété (faux `brightnessctl` : extinction dès la veille, avant verrou et DPMS, rallumage à la
  reprise, rien sans batterie) ; filtre du journal corrigé (codes couleur de Quickshell : le test échouait déjà avant).
  Passe ; contre-épreuve : échec avec l'ancien `Idle.qml`. `test-sleep.py` passe. Bureau réel rechargé sans erreur (PID 1903).
- **À tester à la main** : laisser la veille venir (5 min) sur secteur → clavier éteint avec les écrans ; reprise → rallumé au
  même niveau ; idem sur batterie : clavier déjà éteint par le BIOS au moment de la veille, il doit se rallumer à la frappe
  après la reprise (le noyau Dell lit le niveau réglé, pas l'extinction du BIOS ; non vérifiable sur secteur).

## Maintenance — Reflector (2026-11-09)

- `install.sh` propose Reflector avant les paquets du bureau (Arch Linux uniquement). S'il manque, amorçage par
  `pacman -S --needed reflector` avec les miroirs existants, puis installation habituelle avec mise à jour complète.
- Sélection mondiale : HTTPS, synchronisation < 12 h, vingt candidats au maximum classés par débit ; initialisation immédiate
  via le service du paquet, puis `reflector.timer` hebdomadaire. Aucun pays fixé, aucune mise à jour de paquets automatique.
- Configuration, liste initiale et changements d'activation/activité du timer sauvegardés pour le retrait système. Échec :
  dernière liste conservée, suite de l'installation et rappel final ; nouvelle tentative au passage suivant. Une initialisation
  réussie n'est pas rejouée si la configuration et la liste sont présentes. Options de simulation et d'exclusion respectées.
- Validations : `python3 scripts/test-reflector.py` OK (commandes factices, quatre états initiaux du timer, fichiers absents,
  échecs réseau/liste vide, reprise après une ancienne réussite, amorçage, options, idempotence et retrait) ;
  `python3 scripts/test-install.py` **0 échec** ; syntaxe Bash et `git diff --check` OK. Source officielle Reflector 2023 vérifiée :
  sélection vide rejetée avant toute écriture, timer hebdomadaire persistant. Test de sélection vide exécuté hors réseau sur
  ce code officiel : fichier d'origine conservé.
- Reste : validation réelle du service et du timer dans une VM Arch (image de test et accès KVM absents de cet environnement).
  Aucun paquet installé ni réglage système modifié sur la machine de travail.
- Activation ultérieure sur le laptop, à ta demande : `reflector` installé, configuration et liste initiales sauvegardées,
  premier passage réel réussi (`Result=success`, `ExecMainStatus=0`, environ 59 s). Liste mondiale HTTPS générée ; trois
  candidats ont dépassé le délai du test de débit, sans empêcher le résultat. `reflector.timer` activé et actif ; prochaine
  exécution le 2026-11-16 vers 02:01 +03. Service ponctuel arrêté normalement entre les passages, déclenché par le timer.

## Maintenance — pacman et paru sans mot de passe (2026-11-09)

- Choix validé : tous les membres de `wheel`. `install.sh` propose la règle avant Reflector et les paquets ; commande seule :
  `scripts/system-setup.sh pacman-sudo`. Paru reste lancé en utilisateur, ses appels sudo à pacman bénéficient de la règle.
- `/etc/sudoers.d/90-qs-desktop-pacman` : `%wheel ALL=(root) NOPASSWD: /usr/bin/pacman`, root:root, mode 0440.
  Inclusion du dossier et configuration existante vérifiées ; fichier préparé et validé avec `visudo`, remplacement atomique,
  restauration en cas d'échec dans la même transaction root. Registre système existant : sauvegarde et retrait.
- Options respectées : simulation sans sudo ni écriture ; `--no-system` exclut le réglage, `--no-packages` le permet,
  `--yes` accepte la question. Les autres commandes sudo gardent leur authentification.
- Tests : `python3 scripts/test-sudo-pacman.py` OK (état absent/existant, validation, retour arrière, inclusion absente ou erronée,
  lien refusé, permissions, idempotence, options, refus, ordre et retrait) ; `test-reflector.py` OK après isolation de la détection
  du paquet (le vrai Reflector installé ne doit pas contourner le faux amorçage). Syntaxe Bash et `git diff --check` OK.
- `test-install.py` : un échec préexistant, reproduit avec `install.sh` de HEAD avant cette modification : le nouveau
  `update-desktop-database` laisse `.local/share/applications/intent.cache` au retrait. Les autres contrôles passent.
- Activation réelle demandée et faite sur le laptop avec authentification initiale dans un terminal : `visudo -c` OK,
  propriétaire et mode relus (`root:root 440`). `sudo -k -n /usr/bin/pacman --version` réussit sans cache ;
  `sudo -k -n /usr/bin/true` exige toujours un mot de passe. Aucun paquet installé ou mis à jour. Bureau vivant (PID 4614).

## Affinage laptop — barre adaptative (2026-11-09)

- Musique : budget en pixels par écran, partagé entre artiste et titre, avec ellipses ; anciennes limites Waybar supprimées.
  Les marges et écarts de 10 px sont réservés avant le texte, y compris à l’apparition des mises à jour et d’icônes du tray.
- Petites largeurs : texte musical réduit, date masquée si nécessaire (heure gardée), puis statistiques GPU / CPU / mémoire.
  Le volume, son curseur et les commandes du lecteur restent visibles ; retour automatique au profil complet.
- Configuration par défaut : luminosité et batterie déplacées avant le tray dans la dernière pilule ; couleurs peach / teal.
  Batterie toujours rouge à ≤ 30 % hors charge. Alertes existantes conservées : normale à 30 %, critique à 15 % ;
  les urgences critiques passent le mode « Ne pas déranger » (`Notifs.silent`).
- Validations sur copie isolée : `test-bar.py` passe (70 scénarios à 1280, 1480, 1600, 1920 et 3440 px, lecture/pause,
  Unicode, champs absents, mises à jour 0/999, croissance du tray, matériel absent), sans avertissement QML.
  `test-battery.py` passe (couleurs, seuils, urgence, déduplication et réarmement) avec source et commande simulées.
- Captures du banc comparées à la charte ; fichiers appliqués ensemble. Session réelle Sway à 1920×1200 : rechargement réussi, puis démarrage
  propre pour reprendre la disposition complète (PID 49124 vivant, icônes luminosité / batterie visibles). Capture : `.shots/bar-responsive-after.png`. Bancs arrêtés.
- Reste : appréciation visuelle et vrais clics/molette sur la musique, le volume, le calendrier et le tray ; vrais seuils de
  batterie et nouvelle largeur sur écran externe. Aucune action réelle VPN ou batterie pendant les essais.

## À tester à la main

**Laptop** : laptop seul, + écrans externes, capot fermé, écran interne éteint, branchement à chaud avec fenêtres ouvertes ;
batterie (alertes 30 % et 15 %), rétroéclairage et OSD de luminosité, profils d'énergie, mode avion, Wi-Fi (mot de passe, portail
captif réel), modules masqués selon le matériel, GPU Intel / AMD réels, verrouillage avant la veille et réveil, menu et lanceur sur
un petit écran (`Brightness`, `BatteryModule`, `Backlight` jamais revus sur du vrai matériel).

**`terrier`, écran de connexion** : démarrage à froid du premier coup (pilote NVIDIA hors initramfs : `journalctl -b -u greetd`) ;
connexion Sway (Vulkan + NVIDIA) ; session « Windows 10 (X11) » ; mauvais mot de passe ; dernière session retenue ; éteindre /
redémarrer / veille depuis l'écran de connexion et le verrouillage ; retour arrière vers SDDM essayé une fois (`docs/ROLLBACK.md`).

**`terrier`, prochaine connexion Sway** : `desktop.sh` sans Waybar ni Dunst ; écrans sur 1 / 4 / 7 ; applications sur leurs espaces ;
raccourcis (`$mod+w`, `$mod+Escape`, `$mod+s`, `$mod+Ctrl+W`, volume, micro, média, `$mod+u` / `$mod+i`, `$mod+3` depuis la gauche,
`$mod+Ctrl+3`) ; `$mod+d` (HDR) ; `Print` net sur un LG ; montage privé ; veilleuse ; terminal avec fastfetch.

**`terrier`, Hyprland** : veilleuse après `$mod+Ctrl+W` ; curseur vert dès la première image ; espaces 1 / 4 / 7 ; web apps sur 5 ;
OpenRGB dès l'écran de connexion ; Spotify sur l'écran de gauche sans clic ; bordures au changement d'espace ; `Super+←/→`.

**Quand l'occasion se présente** : vrais clics de liens depuis Thunderbird / Deluge / Steam et les web apps (écran principal) ;
notification Discord → web app ; vidéo Chromium puis onglet fermé → retour sur Spotify ; vidéo > 5 min sans veille, pause > 5 min ;
appairage Bluetooth (code, PIN) ; clé USB LUKS ; mise à jour réelle depuis le module ; portail captif réel ; colonne VRAM d'un jeu,
« Force quit » ; bascule Applications / Processus du moniteur au clic physique ; VRR à l'œil (`BACKLOG.md`) ; calendrier : Échap,
marge au bord droit sur DP-1 / DP-3.

## Décisions en attente

- Signalement amont du bogue `I3.focusedMonitor` de Quickshell (`docs/DEVELOPMENT.md`, pièges) : seulement avec ton accord.
- Hors dépôt : jeton NordVPN en clair dans `~/.config/autostart/nordvpn.desktop` (GNOME seulement) ; anciens dépôts
  `Crystal4276/sway` et `Crystal4276/hyprland` à archiver si tu veux.

## Connu, non résolu

- Écran de connexion : « Received unexpected greetd response » dans le journal après un mauvais mot de passe : sans effet
  (`DEVELOPMENT.md`, pièges).
- Avertissement `services/Bluez.qml[31:5]` « Unable to assign [undefined] to bool » au démarrage : sans effet connu.
- Calendrier : après un clic dedans, Échap et ←/→ ne répondent plus (pas d'API pour rendre le clavier à la barre).
- Audio seul sous Hyprland : Chromium garde un inhibiteur de veille Wayland natif (pas contourné).
- Spotify annonce sa pause ~260 ms après la commande (fixe, fondu interne ; lecture et Chromium : ~10 ms) : la pastille attend
  l'état réel. Laissé tel quel (ton choix du 2026-11-10, pas d'affichage anticipé).
- NetworkManager prend le nom d'hôte du DHCP quand la machine n'a pas de nom fixe (`install.sh` le signale).

## Prochaine étape

Poursuivre les tests réels du laptop installé (« À tester à la main »), notamment le rendu Sway à l’échelle 1 et la persistance
après reconnexion, puis terminer le rapport de phase 12. Affinage de l’interface en cours depuis le laptop.

## Maintenance — métriques GPU Intel (2026-11-09)

- Diagnostic réel : Intel Arrow Lake-U / i915 détecté ; pas de hwmon GPU ni de `gpu_busy_percent`.
  Accès aux compteurs perf globaux refusé (`perf_event_paranoid=2`). Choix : aucune estimation ni modification des droits ;
  barre masquée lorsque la charge est indisponible, sans remplacement par une fréquence.
- `Gpu.cardPath` découple la carte de son capteur. Moniteur : fréquence réelle Intel (0 MHz valide au repos), mesures sysfs
  disponibles aussi pour AMD sans température, mémoire résidente DRM par processus et application. Identité PID + démarrage,
  filtre PCI, clients dédupliqués dans une application. Mémoire Intel partagée signalée ; aucun total physique déduit.
  NVIDIA garde `nvidia-smi`. Relevés uniquement panneau ouvert ; valeurs périmées effacées à la fermeture ou en cas d'échec.
- Validations : `test-gpu.py` (7 cas), `test-monitor.py` (9 réussis, intégration Chromium optionnelle non lancée),
  `test-gpu-qml.py` (Intel sans température, AMD sans température, NVIDIA simulés : détection, barre, moniteur, fermeture,
  déduplication), `test-bar.py` (70 scénarios) : OK. Bancs Sway isolés, aucun avertissement QML au démarrage ; message IPC
  de déconnexion à l'arrêt de Quickshell seulement. Captures comparées à la charte.
- Laptop : lecture réelle de 18 clients DRM, puis moniteur ouvert et capturé (`.shots/gpu-monitor-after.png`) : fréquence
  800 MHz et mémoire GPU des applications visibles ; fermeture et focus initial restaurés. Même bureau vivant (PID 49124),
  pas d'erreur QML ; avertissements Qt textinput déjà présents avant le changement. Aucun paquet installé, aucun droit modifié.
- Reste à vérifier à la main : tri par mémoire GPU et passage Applications / Processes selon ton usage ; AMD et NVIDIA réels
  à revalider sur les machines correspondantes. Bancs arrêtés.

## Maintenance — coût des relevés GPU (2026-11-09)

- À ta remarque sur les performances : mesures réelles sur trois passages, environ 140–163 ms CPU par collecte avant
  optimisation (~6 % d'un cœur à 2,6 s). Filtrage des descripteurs par nœud `/dev/dri` avant toute lecture fdinfo,
  parcours `os.scandir` : 84–100 ms CPU par passage, mêmes 18 clients retrouvés.
- Intel : relevés espacés à environ 10 s (premier relevé immédiat à l'ouverture, délai réinitialisé à la fermeture).
  Coût moyen du collecteur GPU ramené à environ 0,9 % d'un cœur lorsque le panneau reste ouvert ; aucun relevé périodique
  GPU panneau fermé sur ce laptop. Les autres relevés du moniteur et le rythme NVIDIA / AMD sont inchangés.
- Tests : `test-gpu.py` (8 cas, dont absence de lecture des fdinfo non GPU), `test-gpu-qml.py` (Intel / AMD / NVIDIA,
  espacement Intel et réarmement à la fermeture) : OK. Même rendu ; bancs arrêtés.

## Maintenance — fréquence réactive et charge Intel absente (2026-11-09)

- Clarification : la charge GPU Intel n'a pas été implémentée ; la masquer dans le moniteur rendait ce manque ambigu.
  La carte indique maintenant « Load unavailable » lorsqu'aucune charge n'est mesurée.
- Fréquence : lecture native `FileView` chaque seconde panneau ouvert, distincte de la collecte mémoire (~10 s).
  Aucun nouveau processus ni parcours `/proc` pour cette lecture ; 0 MHz reste valide lorsque le GT est au repos.
- Test QML modifié : le fichier de fréquence simulé passe de 0 à 1300 MHz entre deux relevés mémoire ; le moniteur
  doit suivre le changement avant 10 s. Intel / AMD / NVIDIA simulés : OK, sans avertissement QML de démarrage.
- Charge réelle : `intel-gpu-tools` 2.6-1 disponible dans Extra, absent du laptop ; `perf_event_paranoid=2`.
  Installation et autorisation ciblée du collecteur encore soumises à ton accord. Aucun changement système effectué.
- Session réelle : après rechargement, IPC Quickshell bloqué (« Not ready to accept queries yet ») malgré le processus vivant.
  Relance contrôlée par `desktop.sh restart` : IPC et ouverture du moniteur rétablis, nouveau PID 55946.
  Capture `.shots/gpu-monitor-clock-fix.png`, fermeture et focus restaurés ; aucun avertissement QML au démarrage,
  seulement les anciennes icônes NordVPN manquantes. Lecture directe sysfs au repos : 0 MHz réel, 1200 MHz demandé
  (fréquences distinctes, aucune substitution). Bancs arrêtés.

## Maintenance — vraie charge Intel et installation portable (2026-11-09)

- Autorisation donnée : installer l'outil Intel et lui donner le droit ciblé si le coût reste faible ; installer aussi ce paquet
  automatiquement sur les futures machines Intel. `intel-gpu-tools` 2.6-1 installé (dépendances libprocps, peg, xorg-xrandr).
  `CAP_PERFMON` accordé uniquement à `/usr/bin/intel_gpu_top` ; Quickshell reste utilisateur, `perf_event_paranoid=2` conservé.
- Un seul collecteur natif persistant à 5 s : barre = compteur matériel Render/3D ; moniteur = 3D, Copy, Video, Video+,
  Compute, fréquence réelle moyenne `avg`, consommation GPU et mémoire déclarée par processus/application. Le flux est
  partagé ; aucun parcours Python Intel supplémentaire avec les PMU valides. Première mesure d'initialisation ignorée ;
  reprise après échec, expiration des données figées, repli lecture sysfs sans inventer de charge. Pas de température GPU exposée.
- Coût réel : outil seul à 1 s 2,22 % d'un cœur, à 2,6 s 1,21 %, à 5 s 0,60 %. Intégré au bureau à 5 s : 0,40 % sur 20 s.
  Module QML isolé + collecteur sur 20 s : 0,15 + 0,40 = **0,55 % d'un cœur**. Collecteur actif même panneau fermé pour la barre.
- `deps/gpu.txt` : intel-gpu-tools + libcap sélectionnés pour Intel seulement. `install.sh` demande l'autorisation PMU à
  l'étape système (`system-setup.sh intel-gpu`). `intel-gpu-setup.sh` : transaction polkit, sauvegarde de l'ancien droit et du
  hook éventuel, idempotence, simulation, retour arrière sur échec et retrait. Hook pacman root:root 644 installé pour
  réappliquer le droit après les mises à jour du paquet ; état d'origine sans capacité enregistré dans `/var/lib/qs-desktop/intel-gpu`.
- Tests : `test-intel-gpu-setup.py` (sélection du paquet + étape système, droits précédents, échec, restauration, simulation,
  idempotence), `test-gpu-qml.py` (Intel refusé et PMU valide, flux JSON fragmenté/échappé, première mesure, vrais zéros,
  champs absents, partage barre/moniteur, AMD, NVIDIA), `test-gpu.py`, `test-monitor.py`, `test-sudo-pacman.py`,
  `test-reflector.py`, `test-bar.py` (70 scénarios) : OK. Syntaxe Bash et diff sans erreur. Intégration Chromium optionnelle non lancée.
- Session réelle : charge 3D variable (notamment 2,8 % puis 1,8 %), consommation 0,1 W, fréquence moyenne 29 puis 43 MHz,
  mémoire GPU des applications affichée. Captures `.shots/intel-gpu-monitor.png` et `.shots/intel-gpu-bar.png`, charte vérifiée.
  Démarrage propre, IPC et moniteur fonctionnels, panneau refermé et focus restauré ; bureau vivant PID 71676.
  Avertissements préexistants : icônes NordVPN et Qt textinput ; aucune action VPN. Bancs et sondes de mesure arrêtés.
- Reste : charge vidéo/jeu et autres machines Intel à vérifier à l'usage, mise à jour réelle du paquet (hook testé sur données
  simulées, pas de réinstallation imposée). NVIDIA et AMD validés ici par simulation.

## Revue du moniteur et de la collecte GPU — passe 1 (2026-11-09)

- Deux défauts reproduits avant correction sur copie isolée : cache mémoire Intel indexé seulement par PID, réattribué à
  un nouveau processus réutilisant le PID ; retrait des droits Intel qui écrasait un changement administrateur postérieur.
- Correction : une trame Intel fraîche associe les clients aux identités PID + démarrage connues du moniteur ; les relevés
  de processus suivants ne réattribuent plus cette mémoire à un PID recyclé. Réinitialisation à la fermeture et perte du flux.
  Le retrait conserve une capacité modifiée depuis l'installation et retire normalement notre hook inchangé.
- Contre-épreuves : nouveaux scénarios de `test-gpu-qml.py` et `test-intel-gpu-setup.py` échouent sur le code précédent,
  passent après correction. Intel avec/sans PMU, AMD, NVIDIA, `test-monitor.py` et `test-gpu.py` : OK.
  Aucun droit réel ni fichier système modifié par cette revue ; tests d'installation sur faux outils et fichiers jetables.

## Revue du moniteur — passe 2, clôture (2026-11-09)

- Nouvelle lecture du moniteur, UI, regroupement/arrêt des processus, collecte Intel/NVIDIA/AMD, décodeur et mise en place
  des droits : aucun autre défaut significatif trouvé. Pas de refonte ou de correction cosmétique ajoutée.
- Banc QML existant `scripts/tests/monitor/shell.qml` : vues Applications / Processes, sommes, tri, sélection figée,
  bascule, animation, réouverture et comptage des utilisateurs/relevés : OK. Test supplémentaire sur copie : collecteur Intel
  qui publie des valeurs puis échoue ; barre masquée, données PMU et cache invalidés, repli sysfs fonctionnel : OK.
- `test-gpu-qml.py` (Intel avec/sans PMU, PID réutilisé, AMD, NVIDIA), `test-monitor.py`, `test-gpu.py`,
  `test-intel-gpu-setup.py`, `test-sudo-pacman.py`, syntaxe Bash et `git diff --check` : OK ; intégration Chromium optionnelle non lancée.
- Série arrêtée à cette passe conformément à ta demande. Limite des validations : AMD/NVIDIA simulés, Intel réel ;
  pas de mise à jour réelle de paquet ni de changement des droits système pendant la revue.
- Contrôle final réel : moniteur ouvert 6 s, mémoire des applications et mesures GPU visibles, capture
  `.shots/monitor-review-after.png` comparée au rendu précédent ; panneau refermé et focus initial restauré.
  Bureau vivant PID 76660, un seul collecteur Intel, aucun banc restant ; droits GPU inchangés.

## Retours laptop — Nemo, Thunderbird, nightTab (2026-11-10)

- **Icônes de Nemo bleues** (Vidéos, et toutes au zoom) : deux défauts de la surcouche Papirus d'`install.sh`. Papirus sert
  `folder-videos` par une chaîne de liens (→ `folder-video` → `folder-blue-video`) que la surcouche ne suivait pas ; et les
  tailles 96 / 128 du zoom (liens `96x96/places → 48x48`) n'y étaient pas, donc GTK prenait les dossiers bleus du système.
  Corrigé : chaînes suivies, liens de tailles repris tels quels (Papirus et Papirus-Dark), noms explicitement bleus
  (`folder-blue-*`) laissés bleus. Révision dans la marque du thème : la surcouche est refaite sur les machines déjà installées.
  Comparaison réelle (recherche GTK simulée) avec le Papirus de `terrier` : **0 différence sur 1 186** couples icône × taille
  (419 avec l'ancien code).
- **Dossiers du Home** (ton choix : `Applications` au pluriel) : Modèles, Public et Projets désactivés dans
  `user-dirs.dirs` (« $HOME/ », plus recréés à la connexion), retirés s'ils sont vides, gardés avec un message sinon ;
  `~/Applications` créé. `--uninstall` remet `user-dirs.dirs` et recrée les dossiers vides retirés.
- **Thunderbird** (ton choix : politique système) : thème officiel `mocha-green.xpi` (commit figé, SHA-256 dans
  `deps/themes.txt` ; même thème que sur `terrier`, une couleur `lwt_frame` en plus) copié dans
  `/usr/local/share/catppuccin-thunderbird/`, installé par `ExtensionSettings` dans `/etc/thunderbird/policies/policies.json`
  (`normal_installed` : actif, désactivable). Une politique existante à toi n'est jamais écrasée. Thunderbird 159 range ses
  profils dans `~/.config/thunderbird` (`terrier` : encore `~/.thunderbird`).
- **nightTab** : `dotfiles/chromium/nighttab.json` était **identique** à ta page de `terrier` (11 favoris, thème, icônes ; seule
  la recherche en cours vidée) : rien d'oublié, l'import était manuel. Ton choix : import automatique,
  `scripts/nighttab-import.py` (Chromium sans fenêtre piloté par `--remote-debugging-pipe`, écriture de la clé `nightTab`,
  rechargement, relecture). Une fois par version du fichier ; Chromium ouvert ou extension absente : rappel en fin d'installation.
- Tests : `test-install.py` 0 échec (Papirus d'origine en miniature résolu comme GTK, mise à niveau d'une ancienne surcouche,
  Home déjà habité) ; contre-épreuve sur l'ancien `install.sh` : 4 échecs. `test-thunderbird-theme.py` OK (installation,
  idempotence, nouvelle version, politique existante, retrait). Import nightTab sur un profil jetable : page identique.
- **VM Arch vierge** : installation code 0 ; Home = Applications, Desktop, Documents, Downloads, Music, Pictures, Videos ;
  nightTab importé dans le profil **neuf** (extension installée depuis le Web Store pendant l'import), page vérifiée dans
  Chromium ; Thunderbird : thème Catppuccin actif dans un profil neuf (`extensions.json`, `activeThemeID`) ; Nemo : dossiers
  lavande au zoom normal et maximal, Vidéos compris. Second passage sans changement (hors `sudo pacman`, refusé à cause de
  `/etc/sudoers.d/arch` mal réglé dans l'image de test, sans rapport). `--uninstall` : politique, copie et `user-dirs.dirs` retirés.
- **Sur le laptop** : `git pull`, fermer Chromium, `./install.sh` (accepter l'étape « Thème Catppuccin de Thunderbird ») ;
  puis vérifier Nemo (zoom), Thunderbird au prochain lancement, nouvel onglet de Chromium.
- **Nemo, « Ouvrir dans un terminal » sans effet** (laptop et VM) : Nemo lance le terminal de la clé Cinnamon
  `org.cinnamon.desktop.default-applications.terminal exec`, dont le défaut (`cinnamon-desktop` 6.8) est `velocitty`, absent.
  Sur `terrier`, la clé valait `gnome-terminal` par un reste de l'ancienne session Cinnamon. Corrigé : `exec='gnome-terminal'`,
  `exec-arg='--'` dans `dotfiles/dconf/desktop.ini` (gardé au retrait comme les autres clés). `test-install.py` : 0 échec,
  contrôle ajouté ; dconf isolé : `velocitty` → `gnome-terminal`. **À tester** : `git pull`, `./install.sh`, puis Nemo →
  clic droit dans un dossier → « Ouvrir dans un terminal » (GNOME Terminal dans ce dossier).

## Pastille musique — régression de largeur (2026-11-10)

- Cause : `a7a55f2` (barre adaptative) donnait à la musique **toute** la place restante (aucun plafond : titre long étiré jusqu'aux
  mises à jour sur l'ultrawide), et `elideWidth: Math.floor(…)` abrégeait un artiste qui tenait (« R… - Hi Ren »).
- Corrigé (`Mpris.qml`, `Theme.bar`) — tes choix : texte plafonné à **600 px** (`mediaTextMaxWidth`) ; écart restant
  **< 50 px** (`mediaSnapGap`) → la pilule se cale sur l'écart normal de 10 px. Artiste / titre entiers quand ils tiennent ;
  artiste réduit à « … » retiré, le titre prend la place.
- Tests : `test-bar.py` complété (texte ≤ 600 px, « Ren - Hi Ren » entier dès 1920 px, écart = 10 px ou ≥ 50 px, pas de
  « … - ») ; passe sur copie de 1480 à 3440 px, sans avertissement QML. Captures du banc à 1480 / 1600 / 1920 / 3440 vérifiées ;
  bureau réel rechargé sans erreur (Hyprland, PID 498448), `.shots/media-pill-after.png`.
- **Connu** : sur `terrier`, `test-bar.py` échoue **déjà avant ce correctif** à 1280 px (modules fixes 1278 px pour 1260
  disponibles) et sur le niveau attendu à 1480 px : le tray réel de cette machine fait 155 px (plus d'icônes que sur le laptop
  où le test a été écrit). Le test dépend donc du tray de la machine ; à décider (tray figé dans le test, ou niveau de repli en plus).
- Ta demande : sans place pour le texte, la pastille ne montre que l'**icône du lecteur** (Spotify, Chromium…), le haut-parleur et
  le curseur ; l'icône de pause n'apparaît qu'avec le texte. Testé sur le banc (pause et lecture, 1480 → 3440 px) ; bureau réel
  rechargé sans erreur, `.shots/media-pill-iconsonly.png`.
- À tester à la main sur le laptop : titres longs, apparition des mises à jour, tray qui grandit (écart toujours 10 px ou ≥ 50 px).

## Installation — Claude Code, barres d'état, fonds d'écran (2026-11-10)

- **Claude Code** : `install.sh` (étape 1, après paru) propose le script officiel `https://claude.ai/install.sh`, téléchargé en
  entier puis lancé (binaire dans `~/.local/bin`) ; rien si `claude` existe déjà (paquet AUR sur `terrier`). `~/.local/bin`
  ajouté au PATH des terminaux (`dotfiles/bash/qs-desktop.bash`). Codex : déjà installé par `deps/apps.txt` (`openai-codex`).
- **Barres d'état** reprises de `terrier` (étape 4) : `dotfiles/claude/statusline-command.sh` (ton script, jq) lié dans
  `~/.claude/`, clé `statusLine` fusionnée dans `~/.claude/settings.json` (mise en forme et autres clés gardées) ; Codex :
  `[tui] status_line` de `~/.codex/config.toml` (7 éléments natifs). Seules ces clés sont remises au retrait. Fusion JSON
  commune à Chromium et Claude Code (`json_merge`, `json_write`). Sur `terrier` : réglages déjà identiques, seul le script
  devient un lien vers le dépôt (ancien fichier en `.bak-<date>`).
- **Fonds d'écran** : clonage avec la progression de git (objets, Mo, débit) et `--depth 1` depuis GitHub (dernière version :
  pas les images retirées de l'historique). Dépôt `wallpapers` : `simple/wallhaven-dpqjwj-3440.jpg` et `-3440.png` retirés
  (`31d9a7b`), gardé `wallhaven-dpqjwj.jpg` (3840×2160). Sur `terrier`, le choix « tous les écrans » pointait vers l'un d'eux :
  sans effet (chaque écran a son propre fond ; sinon repli sur le fond de la config machine).
- Tests : `test-install.py` complété (réglages existants gardés, script de barre d'état lancé sur un JSON d'exemple, Codex lu
  par `tomllib`, retrait à l'identique) : 0 échec ; simulation sur `terrier` sans changement inattendu ; clone réel vérifié.
- Vus au passage, **non retirés** (à ta décision) : `panorama/336375.jpg` = `52RY9Px.jpeg` (Voie lactée, 5760×1080, fichiers
  presque identiques), `simple/nathan-anderson-…-unsplash.jpg` (7010×2955) = `photo-1475738198235-….jpeg` (3476×1465, ciel
  étoilé), `panorama/andrii-ganzevych-…-unsplash.jpg` (10591×3555) ≈ `photo-1536919641626-….jpeg` (3456×1160, lac turquoise,
  autre étalonnage).
- **À tester sur le laptop** : `git pull`, `./install.sh` → question Claude Code (si absent), `claude` dans un nouveau terminal,
  barres d'état de `claude` et `codex` ; fonds : `rm -rf ~/Pictures/Wallpapers` n'est **pas** nécessaire (`git pull` retire les
  deux doublons).

## Profils jeux / travail et install.sh consolidé (2026-11-10)

- **Profil de la machine** : clé `profile` de `hosts/<machine>.json` (`jeux` | `travail` ; défaut `travail` dans
  `default.json`, `terrier` en `jeux`), lue par `scripts/profile.sh` pour Sway (`include profiles/<profil>.conf`), Hyprland
  (`lua/profile.lua` → `profiles/<profil>.lua`) et `install.sh` ; `Settings.profile` côté Quickshell.
- **jeux** : règles et démarrage de Steam, de ses jeux (EVE, gamescope, Megabonk) et de Deluge déplacés tels quels dans
  `dotfiles/{sway,hypr}/profiles/jeux.*` ; paquets `deps/games.txt` (Deluge y passe depuis `apps.txt`), `[multilib]`.
- **travail** : espace 5 libre, Discord-WhatsApp sur 6, Spotify sur 7, DigitalMicrograph sur 9, aucun démarrage automatique ;
  glyphes 5 `nf-md-circle_double` (U+F0E95) et 9 `nf-md-microscope` (U+F0654). Espaces de Discord-WhatsApp et de Spotify fournis
  par le profil (`$ws_chat` / `$ws_music` sous Sway, `workspaces` sous Hyprland), règles communes ; paquets `deps/work.txt`
  (winetricks, wine-mono, wine-gecko, cabextract, icoutils, potrace) ; `install.sh` clone `[depot prive configure localement]` dans
  `~/DigitalMicrograph` (gh ou SSH) et rappelle à la fin de lancer son `scripts/install-all.sh` avec le kit Gatan.
- **install.sh, deux questions au plus** : profil (seulement si la config machine n'en a pas ; `--profil jeux|travail` remplace
  `--with/--without jeux` ; écrit dans `hosts/<machine>.json`, mise en forme gardée) ; étapes système d'un bloc, liste affichée
  (« non » = `--no-system`). Claude Code et fonds d'écran sans question. Clonage commun (`sync_repo`, fonds + DM).
- Vérifié : `Hyprland --verify-config` et `sway -C` pour les deux profils (fichier de profil réellement chargé) ; banc Sway
  headless : barre jeux identique, barre travail (double cercle en 7, microscope en 9), aucun nouvel avertissement ; bureau réel
  (Hyprland) rechargé sans erreur, Deluge / Steam toujours sur 7 / 9 ; `test-install.py` : 0 échec (passage travail ajouté) ;
  simulations `--profil jeux` / `--profil travail` sur `terrier`.
- **Laptop** : `corelabs-laptop` n'a pas de `hosts/*.json` dans le dépôt : au `git pull`, il passe en **travail** (plus de Steam ni
  Deluge au démarrage, glyphes 7 / 9 changés). `./install.sh` y demandera le profil et créera le fichier (à committer).
- **DigitalMicrograph, vérifié sur la VM `qs-desktop-test`** (agent invité QEMU, Sway headless à part, greeter intact, VM
  rééteinte) : app_id `digitalmicrograph.exe` avec le pilote Wayland de Wine, classe X11 `digitalmicrograph.exe` (instance
  idem) avec `GMS_WAYLAND=0` ; dans les deux cas, fenêtre sur l'espace 9, focus resté sur 1. Règles réduites à ce nom exact.
- Vérifié pour les deux profils : numéros 5 / 6 (jeux) et 6 / 7 (travail) réellement appliqués sous Sway (`sway -C -d`) et
  Hyprland (sonde dans `--verify-config`) ; barre travail sur banc : double cercle, Discord, Spotify, enveloppe, microscope.
- **À tester à la main (laptop)** : Hyprland avec DM (même nom attendu) ; `./install.sh` → deux questions, clone de
  DigitalMicrograph, rappel d'installation ; Discord / WhatsApp sur 6 et Spotify sur 7 au démarrage.

## Maintenance — démarrage Spotify (2026-11-10)

- Cause : les deux autostarts appelaient `spotify`, alors que l'installation du laptop fournit `spotify-launcher`.
  Script commun `scripts/spotify-launch.sh` : client direct prioritaire, sinon lanceur officiel ; erreur explicite si aucun
  n'est présent. Arguments et code de sortie transmis ; temporisations et espaces des profils conservés.
- À ta demande : lancement standard pour ton abonnement, sans bibliothèque préchargée ; anciennes références retirées
  des deux configurations et de l'inventaire archivé. Aucun paquet ni bibliothèque supplémentaire à retirer sur le laptop.
- Vérifié sur copie isolée : quatre cas de disponibilité des commandes, arguments et codes de sortie ; syntaxes Bash/Lua ;
  `sway -C` headless et `Hyprland --verify-config` pour jeux et travail : OK, sans erreur de configuration.
- Configurations actives liées aux fichiers corrigés ; bureau réel Hyprland vivant (PID 1894).
- À tester à la main : nouvelle connexion Sway puis Hyprland, Spotify ouvert sur l'espace musique (6 en jeux, 7 en travail).

## Laptop — verrouillage à l’inactivité (2026-11-10)

- Choix validé : verrouiller après inactivité des écrans **et** avant suspension du système, sur secteur comme sur batterie.
  Délai conservé à 300 s. `idle.lockOnIdle` : null par défaut (machine avec batterie), true/false pour un choix explicite.
- `Idle` attend la confirmation du compositeur avant extinction ; activité pendant l’attente → extinction annulée, verrouillage
  conservé. Verrou refusé → écrans allumés. Inhibitions vidéo, Wayland/D-Bus et « Keep Screen On » respectées.
  `idle state` expose `lockOnIdle`. Mécanisme logind avant suspension conservé.
- Validations sur copie : `test-idle-lock.py` passe (IdleMonitor, WlSessionLock et DPMS réels sur Sway headless ; mouvement du
  pointeur pendant l’attente, confirmation tardive, refus, session déjà verrouillée, laptop/desktop, choix explicites, inhibitions
  et délai nul) ; `test-sleep.py` et `test-idle-inhibit.py` passent. Pas de nouvelle erreur QML au démarrage complet.
- `test-bar.py` échoue sur son assertion de largeur musicale à 3440 px (580,98 px mesurés, > 590 attendus) ;
  échec identique reproduit sur le code d’origine, sans rapport avec ce changement. Avertissements connus de portail Qt
  et icônes NordVPN au démarrage complet ; aucune action VPN effectuée.
- À vérifier à la main : attendre 5 minutes sans inhibition, réveiller et saisir le mot de passe ; capot → suspension → réveil,
  en vraie session Sway et Hyprland. Aucune suspension ni authentification réelle pendant les essais.
- Application groupée au dépôt : rechargement réussi sur la session Hyprland réelle ; IPC répond, `lockOnIdle=true`,
  `lockBeforeSleep=true`, délai 300 s et pont D-Bus prêt. Aucun nouvel avertissement QML au rechargement ; bancs arrêtés.


## Fonds Core Lab — profil travail (2026-11-10)

- Cause : le dépôt local des fonds était déjà à jour, mais le service ignorait le nouveau dossier `corelab/`.
- Onglet **Core Lab** réservé au profil travail : neuf designs regroupés (28 résolutions chacun dans le dépôt des images),
  bibliothèque Images / Panoramas / Triptychs conservée. Aucun fond imposé à l'activation.
- Choix mémorisé par design (`kind: corelab`, chemin `corelab/<design>`), global ou par écran. Chaque écran prend sa résolution
  physique, échelle comprise ; sinon rapport le plus proche, plus petite taille suffisante ou plus grande disponible.
  Résolution réévaluée à chaud ; caches sur le fichier résolu. Profil jeux : repli habituel, choix Core Lab conservé.
- `test-wallpapers.py` sur Sway isolé : neuf vignettes, sélection globale / par écran, 1920×1200, ultrawide, 4K à 1,5,
  arrondi fractionnaire, variante et dossier absents, caches des choix, persistance après relance et changement de profil : OK.
  Démarrages complets sans avertissement QML ; avertissements connus du portail, icônes et PipeWire sans serveur sur le banc.
- Contrôle visuel avec les vraies images : `.shots/corelab-picker-bench.png`. Application groupée, même bureau réel vivant
  (PID 1882), IPC : neuf designs, 40 images et 43 panoramas inchangés, fond actuel conservé. Sélecteur ouvert puis refermé,
  capture des neuf vignettes `.shots/corelab-picker-live.png` ; pas de nouvelle erreur QML au rechargement (avertissements textinput Qt déjà présents).
- Reste à vérifier à la main : clic dans Core Lab / Entrée sur le laptop, nouvel écran externe avec des dimensions différentes.
  Aucun paquet installé, aucune action VPN ; bancs arrêtés.

## DigitalMicrograph — halo Hyprland (2026-11-10)

- Règle commune aux profils jeux / travail pour la classe exacte `digitalmicrograph.exe` : `no_blur=true`,
  `no_shadow=true`. Classe documentée pour Wine Wayland natif et XWayland ; placement sur l’espace 9 conservé.
- Validé sur copie temporaire : syntaxe Lua et `Hyprland --verify-config` pour les deux profils (`config ok`).
  Le validateur émet aussi un diagnostic de socket IPC, sans erreur de parsing.
- Configuration réelle rechargée : aucune erreur Hyprland, même instance Quickshell vivante (PID 1882).
- Reste à vérifier à la main : absence du halo au changement de focus, au redimensionnement et à l’ouverture des dialogues
  GMS, en Wayland puis XWayland. Aucun changement de Wine, du lanceur ou des effets des autres applications.


## Barre — couleurs des espaces de travail (2026-11-10)

- Neuf couleurs Catppuccin Mocha, par position dans chaque barre : green, teal, sapphire, blue, lavender, mauve, pink, peach, red.
  Chaque écran reprend les N premières couleurs pour ses N espaces, sans interpolation ; les espaces vides restent en surface1.
  Couleur au survol et halo de l’espace affiché conservés ; indice borné pendant le retrait des boutons.
- Vérification ciblée du vrai composant sur copie isolée : 169 contrôles passent, deux profils, blocs de 0/1/2/3/4/5/9 espaces,
  réduction puis restauration, redémarrage de la palette sur le second écran, espaces visibles et vides. Captures du banc vérifiées.
- `test-outputs.sh sway` : 0 échec ; Hyprland : 0 échec au second passage. Premier passage Hyprland : une commande
  pendant l’extinction séquentielle des trois écrans, assertion « aucun écran actif » en échec ; comparaison au code
  d’origine : 0 échec. Écart intermittent à surveiller dans le banc, aucun changement des services de placement.
- Démarrages complets : aucun avertissement QML du composant ; avertissements habituels du portail et des icônes
  NordVPN, plus PipeWire absent sur Sway isolé. Aucune action VPN ni système effectuée.
- Application groupée : même instance réelle Hyprland vivante (PID 1882), IPC : espaces 1–9 sur la dalle interne,
  rechargement sans avertissement. Capture contrôlée : `.shots/workspace-colors-after.png` ; neuf couleurs du banc :
  `.shots/workspace-colors-nine-bench.png`. Tous les bancs arrêtés, aucun écran virtuel restant.
- À vérifier à la main : appréciation des couleurs, survol et halo, vrai branchement d’un écran externe.

- Ajustement demandé : rouge en dernière position, pêche en huitième pour conserver neuf teintes distinctes.
  169 contrôles ciblés sur copie isolée passent ; capture `.shots/workspace-colors-red-bench.png`. Même instance réelle
  vivante (PID 1882), IPC prêt après rechargement, capture `.shots/workspace-colors-red-after.png` contrôlée ; banc arrêté.
  Un avertissement `Notifs.qml:42` (`scheduled`, undefined → bool) au rechargement, hors du composant modifié.


## Sélecteur Core Lab — latence et caches (2026-11-10)

- Branche exceptionnelle `fix/wallpaper-corelab-latency`, worktree isolé depuis `a698fb3` : master et le bureau réel préservés.
- Cause reproduite sur Hyprland : recalcul des empreintes de toute la bibliothèque à chaque ouverture, malgré les PNG
  en cache ; le coût augmente après accumulation d'appels Qt.md5. Préchargement de 4 000 appels : clic retardé de 1 043 ms.
- Empreintes mémorisées par version de fichier ; modèle conservé si identique, écritures en cours préservées et écritures
  pendant un scan fusionnées. Noms de caches, choix enregistrés et sélection de résolution inchangés.
- Banc Hyprland corrigé : dix clics pris en compte en 1–2 ms, images prêtes en 31–52 ms ; pixels contrôlés par captures PPM.
  Mesures et limites dans docs/PERFORMANCE.md. Tests Sway et Hyprland : caches stables, modification / ajout / suppression,
  suppression du cache, écriture pendant un scan, changement de dossier, persistance, profils et résolutions.
  Contre-épreuve sur l’ancien service : le test détecte 65 empreintes recalculées au premier scan inchangé du jeu de données.
- Aucun paquet ni réglage système modifié, aucune action VPN. Validation réelle du correctif à faire après intégration
  par l'autre session : aucune copie dans master et aucun rechargement du bureau réel effectués ici.


## Onglets Images / Core Lab — réutilisation des grilles (2026-11-10)

- Suite sur `fix/wallpaper-corelab-latency`, worktree isolé : master et la session réelle conservés.
- SourceSize validée avant chargement ; une grille par onglet visité garde ses cellules, sa sélection clavier et son
  défilement. Pas de préchargement des variantes ; pas de cache Qt conditionnel ni de processus de maintenance.
- Vignettes isolées par dossier, captures à taille logique, jobs annulables par identité, récupération après cache
  absent/corrompu. Ancien cache plat régénéré une fois ; aucun choix enregistré ni cache écran migré.
- Mesure du code final sur Hyprland : cent bascules, zéro cellule recréée et zéro lecture supplémentaire après les deux
  premières visites ; huit vrais clics, pixels corrects vers 31–33 ms (capture incluse). Détails dans PERFORMANCE.md.
- Tests : Sway et Hyprland, profils/persistance/résolutions et invalidations ; callbacks obsolètes, fermeture pendant
  une capture, corruption du cache et dimensions physiques aux échelles 1 / 1,25 / 1,5 / 2.
- Aucun paquet ni réglage système modifié, aucune action VPN. À apprécier après intégration : navigation clavier,
  défilement par onglet et première régénération du cache sur la vraie session ; rien appliqué à master ici.


## Déploiement réel du sélecteur (2026-11-10)

- À ta demande : les deux correctifs de `fix/wallpaper-corelab-latency` intégrés à master par avance rapide
  jusqu’à `d43a53d`. Aucun changement suivi en attente ; fichier machine non suivi conservé.
- Rechargement groupé, même instance réelle PID 1882 : `Configuration Loaded`, IPC répond, aucune erreur QML
  ni boucle de liaison depuis le rechargement. Avertissements textinput Qt préexistants conservés.
- Sélecteur ouvert et contrôlé visuellement après la première régénération du cache : neuf designs Core Lab,
  fond `02b-degrade-vert-bleu` et choix enregistrés inchangés. Capture `.shots/corelab-tabs-deployed-ready.png`.
  Sélecteur refermé, aucun changement d’écran ni action VPN.

## Plymouth « Core Lab » — profil travail (en cours, 2026-11-10)

- Spécification et design validé versés : `docs/PLYMOUTH.md`, référence `assets/plymouth/reference/assemblage.html`, logos
  `assets/plymouth/source/`. Étapes 1 à 5 de la spec, arrêt pour validation après chacune.
- Décisions : tout le travail système en **VM** (Arch par archinstall, UEFI, **GRUB** comme le laptop, racine LUKS), jamais sur
  `terrier` (profil jeux) ; ISO officielle et paquets dans la VM acceptés. Laptop seulement à l'étape 5, avec ton accord.
- VM chiffrée prête (`docs/DEVELOPMENT.md`, « VM chiffrée ») : archinstall 4.5, GRUB, LUKS, `install.sh --profil travail` passé.
- **Étape 1, audit (VM, Plymouth 26.134.222)** — en attente de validation :
  - Démarrage : `HOOKS=(base udev autodetect microcode modconf kms keyboard keymap consolefont block encrypt filesystems fsck)`,
    GRUB `loglevel=3 quiet` + `cryptdevice=UUID=…:root`. Le hook `encrypt` passe par `plymouth ask-for-password
    --command="cryptsetup open …"` quand Plymouth tourne : Plymouth relance lui-même la demande après un refus. Invite :
    « A password is required to access the root volume » (pas celle de systemd-cryptsetup de la référence).
  - API `script` présente : rappels Refresh, BootProgress, RootMounted, KeyboardInput, UpdateStatus, DisplayNormal, DisplayPassword,
    DisplayQuestion, DisplayPrompt, DisplayHotplug, ValidateInput, DisplayMessage, HideMessage, Quit, SystemUpdate ; `SetRefreshRate`,
    `GetCapslockState`, `GetMode` ; `Image.Rotate/Scale/Crop/Tile/Text` ; `Sprite.SetX/Y/Z/Opacity` ; `Window.GetWidth/GetHeight/GetX/GetY`.
    **Ni rotation ni échelle de sprite** : rotation et échelle = nouvelles images (`Image.Rotate` / `Image.Scale`).
  - Polices : l'initramfs ne reçoit que la police `Font=` du thème (+ gras) ; `Font=Inter` → `/usr/share/fonts/inter/Inter.ttc`
    (paquet `inter-font`), rendue par `label-freetype` : le texte variable en Inter est possible.
  - HiDPI : `DeviceScale` (plymouthd.conf) et `PLYMOUTH_FORCE_SCALE` existent ; à mesurer en 4K (image agrandie ×2 sinon).
  - Signaux : déverrouillage → `RootMounted` (le hook tardif `update-root-fs` ne passe qu'après ouverture du volume) ; sortie →
    `Quit` arrive trop tard pour animer : il faut un signal avant (`plymouth update --status=…` depuis une unité à nous), puis
    `plymouth quit --retain-splash`. greetd est `After=plymouth-quit-wait.service` ; `plymouth-quit.service` (multi-user) quitte sans
    garder l'image : à ordonner après notre unité.
  - Risques : anneaux = 13 à 15 images (56 Mo en 1920×1200, 118 Mo en 3440×1440, 185 Mo en 4K en RGBA) et composition
    logicielle plein écran pendant leur apparition ; sortie ajoutée au démarrage : fin de cycle + 0,95 s (jusqu'à 3,35 s).
  - Hors Plymouth : `install.sh` muet (code 127) sans `python3` sur un Arch minimal.
- **Étape 2, images et coût (2026-11-10)** — en attente de validation. Décisions : sortie après la fin du cycle ; fichiers du
  zip gardés dans le dépôt ; animation au moindre coût, même en 4K.
  - Moteur : Plymouth n'a aucun rendu accéléré ; `two-step` ne joue que des suites d'images figées (pas d'intro, pas de
    calques) ; le plugin `script` ne redessine que les rectangles des sprites modifiés. D'où : **anneaux découpés en 16 arcs**
    (petites PNG, points entiers, échelle 0,94 → 1 par rapprochement des arcs), demi-anneaux tournés par `Image.Rotate`,
    bande et filet en sprites fixes.
  - `scripts/plymouth-assets.py build` : un jeu d'images par échelle (1,0 / 1,2 / 1,5 / 1,8), 240 arcs par jeu, textes et
    champ par Chromium (CSS et polices de la référence), courbes précalculées ; bloc de données dans
    `dotfiles/plymouth/qs-corelab/qs-corelab.script` (prototype : intro + rotation + modes de mesure). 1,6 Mo, reproductible
    (deux passages identiques). Un seul jeu 4K réduit à 1920×1200 doublerait l'écart (texte épaissi, points amincis).
  - `check` (planche de contrôle, `.shots/plymouth/`) : écart moyen 0,10 à 0,28 sur 255, 0,09 à 0,23 % de pixels > 32 aux trois
    tailles. Écarts acceptés : Chromium place les points un peu irrégulièrement (≤ 1 px selon le quadrant ; ici espacement
    exact), texte du nom au demi-pixel près. Le texte de la demande (variable) n'est pas dans les images.
  - VM, vrai rendu Plymouth en 4K : identique à l'émulation (écart nul), donc à la référence comme ci-dessus.
  - Coût mesuré (VM, i9-9900K, CPU de `plymouthd`) : intro au pire moment 8,7 ms par image en 4K ; rotation 6,6 ms (4K),
    4,8 ms (1920×1200) ; repos 1,2 ms ; mémoire 57 Mo (1920×1200) à 111 Mo (4K). Budget 20 ms par image (50/s) : le laptop
    peut être 2,3 fois plus lent sans ralentir l'animation. 8 arcs : plus de mémoire (192 Mo) ; 32 : pas de gain.
  - Pièges notés (`DEVELOPMENT.md`) : littéraux hexadécimaux = analyse bloquée, écran noir ; pas d'exposant ; `splash`
    nécessaire même hors démarrage (`--kernel-command-line`). Pas de HiDPI appliqué en VM ; à vérifier sur le laptop.
- **Validation de l'étape 2** (tes retours) : choix techniques acceptés ; ajout de 1920×1080 et 2560×1440.
  - Jeu s = 0,9 ajouté (1920×1080 sans réduction) ; 2560×1440 = jeu s = 1,2 comme 3440×1440. `check` sur cinq tailles :
    écart moyen 0,10 à 0,38 sur 255, 0,09 à 0,34 % de pixels > 32 (un seul jeu 4K réduit : 2 à 3 fois plus). Thème 1,8 Mo.
  - `install.sh` sur un Arch minimal sans `python3` : profil lu sans Python (sous `set -e`, l'échec dans `$(…)` arrêtait
    tout, code 127, sans message). Test ajouté (`PATH` sans python) : échoue sur l'ancien code, passe sur le nouveau.
    Au passage, échec déjà présent corrigé : `intent.cache` (desktop-file-utils 0.29) noté et retiré au retrait.
    `test-install.py` : 0 échec. Vérifié en vrai sur un Arch minimal chiffré neuf (sans python) : code 0, python installé
    à l'étape 1 ; second passage : seul le clonage de DigitalMicrograph (dépôt privé, injoignable depuis la VM) est retenté.
  - Second passage, sudoers : « + » affiché à tort avant « = … à jour » ; l'annonce est maintenant faite par l'étape root
    après la comparaison (vérifié en VM : à jour « = », absent « + », simulation « + »).
  - Suite : étape 3 (thème complet : phrase de passe, sortie, plusieurs écrans).
- **Étape 3, thème complet (2026-11-10)** — en attente de validation. `dotfiles/plymouth/qs-corelab/qs-corelab.script` : intro →
  phrase de passe (repos, saisie, Verr. Maj., « Unlocking… » pulsé, refus) → rotation → sortie à la fin du cycle → crust ;
  arrêt et redémarrage : crust seul ; écrans branchés à chaud : scène reconstruite.
  - VM, hors démarrage (`preview.sh`), comparé à la référence figée avec la même invite : 0,15 à 0,25 % de pixels > 32 sur l'écran
    entier, en 1920×1200, 3440×1440 et 4K ; après la sortie, 100 % crust. Captures : `.shots/plymouth/step3-*`.
  - VM, vrai démarrage chiffré (initramfs) : intro, champ après l'intro, mauvaise phrase (« Unlocking… » pendant tout le calcul
    d'argon2, 5 à 8 s en VM) puis « Wrong passphrase », bonne phrase → fondu et rotation (`RootMounted`).
  - Coût du thème complet (4K) : 37 % d'un cœur au pire moment de l'intro, 30 % en rotation (7,4 et 6 ms par image).
  - **Écart imposé par Plymouth** : tous les écrans voient la même scène (une toile commune) ; échelle retenue : celle du plus
    petit écran (`.shots/plymouth/step3-two-screens.png`, 1920×1200 + 1280×800). À confirmer.
  - **Passage au greeter** (pour l'étape 4) : `quit --retain-splash` seul → écran noir ~1,2 s ; `plymouth deactivate` garde le
    crust jusqu'au greeter (vérifié). Restent : l'ordre de greetd (`After=plymouth-quit-wait`) et ~0,75 s de noir du compositeur
    du greeter avant son premier dessin. L'unité de sortie attendra 3,4 s fixes après la demande (le script ne peut pas
    signaler la fin de son animation).
  - Pièges ajoutés (`DEVELOPMENT.md`) : sans sprite, pas d'affichage ; écrans centrés sur une toile ; `global.` dans les fonctions.
- **Validation de l'étape 3** (tes retours) : écran de référence 1440p (un écran : le sien ; plusieurs : le 1440p, sinon le
  plus proche de 1440) ; pas de `swaybg` : le noir du greeter (~1,1 s) est accepté.
- **Étape 4, installation (2026-11-10)** — en attente de validation. `scripts/plymouth-setup.sh install|uninstall|status` ;
  `install.sh` : profil travail → installé (paquet `plymouth` dans `deps/work.txt`), profil jeux → retiré s'il était là,
  `--uninstall` → retiré. Surcharges `plymouth-quit-wait` (sortie du thème, 3,4 s, `plymouth deactivate`) et `plymouth-quit`
  (après greetd, `quit --retain-splash`). Docs : `ROLLBACK.md` (section Plymouth, secours depuis GRUB), `ARCHITECTURE.md` § 9.1,
  `README.md`, `PLYMOUTH.md`.
  - VM (Arch archinstall, GRUB, LUKS, `install.sh` réel) : installation code 0 ; second passage sans changement côté Plymouth ;
    démarrage complet enregistré : thème à 7,2 s, phrase de passe, rotation, sortie à la fin du cycle, ~1,3 s de noir du Sway du
    greeter, greeter. Bascule en jeux et `--uninstall` : `mkinitcpio.conf`, `/etc/default/grub`, `plymouthd.conf` identiques aux
    originaux (sommes de contrôle), initramfs revenu à sa taille exacte ; redémarrage : demande texte habituelle.
  - Secours vérifié en VM : GRUB `e`, `splash` retiré → phrase de passe en mode texte, démarrage et greetd normaux
    (`plymouth.enable=0` est sans effet avec le hook de l'initramfs).
  - Initramfs : +4,4 Mo (Inter Regular seule ; `Inter.ttc` aurait ajouté 13 Mo). archinstall ne crée pas d'image `fallback`.
  - `test-install.py` : simulation système travail (étape Plymouth prévue) et jeux (rien) ; 0 échec. Sur `terrier` (jeux), rien
    de Plymouth n'est installé.
  - Ton essai dans Virtual Manager (VM `qs-plymouth-corelab`, disque de l'étape 4) : rendu jugé « pas mal » ; trop long après
    Entrée. Cause : dérivation de clé LUKS d'archinstall (~10 s par essai, bonne ou mauvaise phrase), pas Plymouth.
  - Tes choix : dérivation à **5 s** ; pendant la vérification, champ masqué et **rotation** ; refus → champ aussitôt de
    retour (« Wrong passphrase »), rotation arrêtée à la fin de son tour ; bonne phrase → rotation jusqu'à la fin du démarrage,
    puis fermeture. Fait (thème, « Unlocking… » retiré). VM : disque passé à 5 s (5,4 s mesurés, en-tête sauvegardé dans
    `/root/luks-header-before-5s.img` de la VM), démarrage enregistré : champ masqué et rotation à l'Entrée, refus 5,2 s
    plus tard, rotation jusqu'à la fermeture, greeter. La VM est rendue à Virtual Manager (éteinte).
  - Ton retour : deux tours au lieu de trois après une bonne phrase. Fait : dérivation de la VM à **2,5 s** (signal de sortie
    ~1,7 s après le déverrouillage) → deux tours puis la fermeture, vérifié. Trouvé au passage : l'affichage de la VM plafonne
    à ~41 images/s (le thème en supposait 50 : animation 20 % trop lente) ; temps désormais calé sur l'horloge de démarrage
    quand elle tourne (figée par plymouthd de la demande au déverrouillage), cadence demandée 60 images/s.
  - Étape 5 (laptop, avec ton accord) : mesurer les images/s réelles et le délai déverrouillage → signal de sortie, puis
    dérivation LUKS ≈ (4,8 − délai − 0,5) s (au lieu des 5 s prévues) (`luksHeaderBackup`, puis `luksConvertKey --pbkdf argon2id
    --iter-time 5000`) ; `./install.sh` (ou `scripts/plymouth-setup.sh install`), redémarrage ; à tester à la main :
    démarrage à froid, mauvaise phrase, Verr. Maj., écran externe branché au démarrage (dont le 1440p), arrêt et redémarrage
    (écran crust), échelle HiDPI éventuelle de Plymouth sur la dalle interne.
  - Revue de code (2026-11-10, trois passages jusqu'à ne plus trouver que du négligeable). Corrigé dans `plymouth-setup.sh` :
    - une reconstruction interrompue est reprise au passage suivant, grâce à une marque `rebuild` posée avant le premier
      changement (mkinitcpio, grub-mkconfig ou sudo en échec) ;
    - HOOKS sur plusieurs lignes refusé d'emblée, sauf si le hook a été ajouté à la main ;
    - GRUB exigé dans `/boot/grub`, vérifié par sudo quand l'ESP est illisible (dmask=0077 d'archinstall : sans cela,
      le laptop aurait été refusé à tort) ;
    - machine non prise en charge : code 3, signalé une fois par `install.sh`, sans « relancer » ;
    - retrait possible même sans `plymouth-set-default-theme`.

    Dans le thème : un statut systemd pendant la vérification (cas `sd-encrypt`) n'efface plus un refus.

    Côté test, `test-install` lance `plymouth-setup.sh --dry-run` depuis le dépôt.

    Tout est vérifié dans une couche jetable de la VM : échec de mkinitcpio puis reprise, `/etc/default/grub` non modifiable
    puis reprise, retrait sans l'outil, HOOKS sur plusieurs lignes, puis redémarrage avec refus, déverrouillage, greeter et
    départ de plymouthd. Laissé de côté, jugé négligeable :
    - les cinq jeux d'images dans l'initramfs ;
    - les couleurs recopiées de la spec ;
    - deux passages de Chromium dans `plymouth-assets.py` ;
    - quelques formes de HOOKS improbables.

- Synchronisation du déploiement : commits Plymouth / installation publiés par l’autre session conservés par fusion ;
  seul conflit dans le journal résolu en gardant les deux ajouts. Aucun installateur ni réglage système exécuté.

## Écran de connexion — fond de la session Hyprland (2026-11-10)

- Constat (laptop, profil travail) : fond changé, déconnexion, l'écran de connexion garde le fond par défaut.
- Cause : le bureau exporte le fond de chaque écran sous `md5(description).jpg` ; l'écran de connexion tourne sous Sway, la
  session du laptop sous Hyprland, et la description de la dalle diffère : Sway `China Star Optoelectronics Technology Co., Ltd
  0x1471 Unknown` (pas de numéro de série dans l'EDID), Hyprland sans « Unknown » (virgules retirées de ses propres descriptions).
  Fichier introuvable → `default.jpg`. `terrier` non touché (numéros de série, aucune virgule : même chaîne partout).
- Correctif : `Compositor.describe`, même description sous les deux compositeurs (sans « Unknown » ni virgules). Descriptions
  de `terrier` inchangées (vérifiées sous Hyprland, choix par écran retrouvés) ; `test-outputs.sh sway` : 0 échec ; bureau rechargé
  sans erreur. Doc : `ARCHITECTURE.md` § 3.1, § 7.11 (le greeter ne prend plus le fond d'un autre écran depuis la phase 12).
- **À tester sur le laptop** : `git pull`, `./install.sh` en acceptant l'étape système (met à jour la copie du dépôt lue par
  l'écran de connexion, `/usr/local/share/qs-desktop`) ; dans la session Hyprland, changer de fond, attendre 3 s, se déconnecter :
  l'écran de connexion doit l'afficher. Idem sous Sway. Un éventuel choix **par écran** fait sur le laptop sous l'ancienne
  description est à refaire une fois (choix global conservé).

## Stylus — styles de `terrier` installés par `install.sh` (2026-11-10)

- Constat (laptop) : Stylus installé par l'étape système, mais aucun style.
- Sauvegarde des styles de `terrier` (copie de ses données, Chromium sans fenêtre, même export que Gérer → Exporter) :
  `dotfiles/chromium/stylus.json` (3 Mo) : **139 styles**, 137 Catppuccin (mis à jour ensuite par Stylus, `updateUrl`), dont
  YouTube, Wikipedia, Shinigami Eyes en Mocha/vert, Claude et ChatGPT en vert, et tes deux styles Focalboard (`localhost:7000`,
  l'un désactivé). Réglages de Stylus : tous par défaut, non importés. Rien de personnel (adresses, jetons) dans le fichier.
- Import : `scripts/nighttab-import.py` devient `scripts/extension-import.py nighttab|stylus` (même Chromium sans fenêtre) ;
  Stylus par son propre import (celui du glisser-déposer d'une sauvegarde sur Gérer), puis relecture style par style (nom,
  actif, options). `install.sh` : étape « nightTab et Stylus », une fois par version de chaque fichier, rappel en fin
  d'installation si Chromium est ouvert ou l'extension pas encore là.
- Tests (profils jetables, Stylus 2.4.17 de `terrier`) : profil neuf → 139 styles relus, CSS compilé identique à `terrier`
  (seule différence : l'ancienne section d'en-tête, commentaire seul, de 3 styles) ; relance → 0 changement ; styles modifiés
  (couleur, désactivé) → remis comme le dépôt ; extension absente → code 3 ; nightTab refait par le nouveau script : 11 favoris.
  `test-install.py` : 0 échec.
- **À tester sur le laptop** : `git pull`, **fermer Chromium**, `./install.sh` → « = Stylus : 139 styles relus » ; puis un site
  (GitHub, YouTube) en Catppuccin.

## Stylus — import bloqué par Bitwarden (2026-11-11)

- Constat (laptop) : « ! Stylus : pas de rapport d'import après 120 s », puis une trace Python (Chromium sans fenêtre ne se
  fermait pas). Reproduit sur `terrier` avec une copie du profil réel.
- Cause : sans fenêtre, l'agent utilisateur de Chromium est `HeadlessChrome/…` ; Bitwarden se croit alors sous Safari et lève
  une exception en boucle (`browser.runtime.sendNativeMessage is not a function`, 1,2 million de lignes en 25 s). Le processus
  principal de Chromium sature (130 % de CPU, mémoire jusqu'à 3 Go) et ne répond plus au protocole de débogage. Bitwarden
  isolé par désactivation tour à tour des extensions (copie du profil).
- Correctif (`scripts/extension-import.py`) : Chromium sans fenêtre lancé avec l'agent utilisateur de Chromium avec fenêtre
  (version tirée de `chromium --version`) ; fermeture sûre : Browser.close, puis SIGTERM, puis SIGKILL sur tout le groupe de
  processus, sans plus jamais lever d'exception.
- Tests (copies jetables) : profil réel de `terrier` → Stylus 139 styles relus en 7 s, nightTab 11 favoris, relance 1 s ;
  profil neuf (extensions téléchargées au démarrage) → Stylus 10 s, nightTab 9 s ; processus qui ignore SIGTERM → tué en 55 s,
  rien ne traîne.
- `test-install.py` lançait le vrai Chromium dans le dossier jetable (extensions déclarées dans `/usr/share/chromium/extensions`
  sur `terrier`) : profil complet écrit, 2 à 3 échecs. Désormais un `chromium` factice (import raté exprès, retenté à chaque
  passage, hors du test « sans changement ») ; l'import réel se teste sur une copie de profil. `test-install.py` : 0 échec.
- Laptop (2026-11-11) : `./install.sh` → « = Stylus : 139 styles relus (139 dans le profil) ». **Reste à vérifier à l'œil** :
  un site (GitHub, YouTube) en Catppuccin dans Chromium.

## Plymouth — mises à jour du noyau et démarrage UKI du laptop (2026-11-11)

- Question : une mise à jour du noyau défait-elle l'écran de démarrage ? Enquête (lecture seule, laptop) :
  - **Non, rien à ajouter pour le noyau.** Le hook pacman de mkinitcpio (`90-mkinitcpio-install.hook`) refait les images à
    chaque mise à jour de `linux`/`linux-lts`, `plymouth`, systemd, cryptsetup, firmwares, avec nos réglages (fichiers gardés
    par pacman ou à aucun paquet). Preuve : `pacman.log` 2026-11-10 13:42, les deux images refaites avec `[plymouth]`.
  - **Mais le laptop démarre en GRUB + UKI** (archinstall : `15_uki`, `10_linux` en 644, presets `default_uki=`, pas
    d'image `fallback`), la VM de l'étape 4 en GRUB classique. Conséquences avec l'ancienne version du script : `splash` et
    `grub-mkconfig` sans effet (le `splash` venait déjà de `/etc/kernel/cmdline`) ; procédure de secours de `ROLLBACK.md`
    inapplicable (pas de ligne `linux`) ; aucun démarrage sans Plymouth possible hors clé USB.
  - **Piège trouvé** : le paquet `grub` livre `10_linux` exécutable ; sa prochaine mise à jour le réactive, et un
    `grub-mkconfig` mettrait en tête du menu « Arch Linux, with Linux linux-lts » avec le seul microcode pour initrd :
    entrée par défaut incapable d'ouvrir LUKS. Reproduit en VM.
  - Noyau `linux` 7.2.15 : il a démarré normalement le 2026-11-10 (15 h 01 → 19 h 50) ; aucun démarrage raté n'est
    journalisé (échec avant l'ouverture du disque). Ton constat : écran noir, sans demande de phrase de passe. Cause non
    déterminée (affichage de l'initramfs : KMS Intel ou Plymouth, alors avec `spinner`).
- Correctifs (tes choix : image de secours par noyau, hook de garde) :
  - `scripts/plymouth-setup.sh` : mode **UKI** détecté (preset `default_uki=`) : GRUB non touché ; `splash` garanti par
    `/etc/cmdline.d/qs-corelab.conf` s'il manque ; **image de secours sans Plymouth** par noyau (preset `rescue`,
    `-S plymouth`, `<image>~rescue.efi`, titre « Arch Linux (<noyau> rescue, no splash) ») ; reprise : le `splash` ajouté
    dans GRUB le 2026-11-11 est défait sans `grub-mkconfig`. Mode GRUB classique inchangé. `status` affiche le mode.
  - `dotfiles/pacman/hooks/90-qs-grub-uki.hook`, posé par `system-setup.sh install` sur une machine GRUB + UKI : remet
    `10_linux` en non exécutable après chaque mise à jour de `grub`. Retiré par `--uninstall`.
  - Docs : `ROLLBACK.md` (deux modes, entrée de secours, mises à jour), `PLYMOUTH.md`, `ARCHITECTURE.md` § 9.1, `README.md`,
    `DEVELOPMENT.md` (« VM UKI »).
- Vérifié dans une VM chiffrée construite au format du laptop (fichiers du laptop, `~/.cache/qs-desktop-vm/uki/`) :
  - état du laptop reproduit (ancienne version appliquée) ; démarrage : logo Arch de systemd-stub, puis thème Core Lab et champ ;
  - nouvelle version : reprise, images de secours construites (33 Mo chacune ; ESP 20 % sur 1 Go), second passage sans
    changement ; contenu vérifié (`objcopy` + `lsinitcpio`) : Plymouth dans l'image normale, absent du secours ;
  - menu GRUB : « Arch Linux » (linux-lts), « Arch Linux (linux-lts rescue, no splash) », « Arch Linux » (linux),
    « … (linux rescue, no splash) » ; première entrée = LTS normal, thème affiché ; secours : phrase de passe en texte,
    démarrage complet (`running`, aucune unité en échec) ;
  - mise à jour simulée du noyau (`pacman -S linux`) : image normale et de secours refaites ;
  - mise à jour simulée de `grub` : sans le hook, `10_linux` réactivé et entrées défectueuses générées ; avec, `10_linux`
    reste en 644 et `grub-mkconfig` n'en génère aucune ;
  - retrait : presets, `/etc/kernel/cmdline` et `/etc/default/grub` identiques aux originaux (sommes de contrôle), images de
    secours et hook retirés, menu d'origine, thème `spinner` ; cas sans `splash` : fichier `cmdline.d` ajouté puis retiré.
  - `test-install.py` : 0 échec.
- **Appliqué au laptop** (2026-11-11 20 h 10, ton accord ; mot de passe sudo saisi dans une fenêtre zenity, faute de
  terminal) : `plymouth-setup.sh install` → presets `linux` et `linux-lts` avec le preset `rescue`, quatre images (ESP à
  25 %), `splash` retiré de `/etc/default/grub`, état `previous-theme=spinner` + deux `rescue=` ; `system-setup.sh install` →
  `/etc/pacman.d/hooks/90-qs-grub-uki.hook`. Codes 0 ; nouveau passage `--dry-run` : aucun changement. Pas encore redémarré.
- **À tester à la main sur le laptop**, ensuite :
  1. menu GRUB : quatre entrées dans l'ordre ci-dessus ; démarrage normal → thème Core Lab, phrase de passe, greeter ;
  2. entrée « linux-lts rescue » → phrase de passe en texte, puis greeter ;
  3. diagnostic du noyau `linux` : entrée « linux rescue » ; la phrase en texte apparaît → c'était Plymouth avec ce noyau ;
     écran noir → affichage du noyau 7.2.15 (pilote Intel), indépendant de nos réglages ; dans ce cas, taper la phrase à
     l'aveugle puis Entrée ; selon le résultat : rester sur le LTS, ou correctif ciblé proposé avant d'agir ;
  4. à la prochaine vraie mise à jour du noyau : `pacman.log` montre les presets `default` et `rescue` refaits.
- Logo Arch avant Plymouth : il venait de systemd-stub (section `.splash` des UKI, `--splash` mis par archinstall dans
  `default_options`). Retiré (ton choix) par `plymouth-setup.sh` en mode UKI : option enlevée des presets, BMP noté
  (`stub-splash=`), remis par `uninstall`. VM : plus de section `.splash` ; démarrage filmé (0,3 s) : menu GRUB, noir bref,
  thème, aucune image du logo ; second passage sans changement ; retrait → presets identiques aux originaux.
  Appliqué au laptop (2026-11-11, code 0, quatre images refaites ; nouveau passage : aucun changement).

## Windows 11 — entrée native et console sur l’espace 5 (2026-11-11)

- Entrée « Windows 11 » commune au menu et au launcher, catégorie Administration ; logo bleu SVG de Wikimedia embarqué
  avec sa provenance. Configuration `windows11` (`uri`, `domain`) dans le fichier machine ; installateur sans appel libvirt,
  simulation, second passage sans changement, sauvegarde et retrait par le registre existant. Dépendances documentées.
- Clic : démarrage de la VM éteinte, sinon connexion à la VM active, puis Virt Viewer en fenêtre ; verrou anti-double clic,
  erreurs notifiées, fermeture de la console sans arrêt de Windows. Aucun paquet installé.
- Laptop : `win11` sur `qemu:///system`. Règles machine Sway / Hyprland : espace 5, mosaïque, espace courant conservé.
  Identité GTK dédiée `qs-windows11` (`--name`, `--class`) : placement dès l’ouverture, sans attendre le titre du domaine
  et sans déplacer les autres VM.
- Retour du premier essai réel : accès direct au socket SPICE refusé ; corrigé avec `virt-viewer --attach`, qui utilise
  libvirt pour ouvrir l’affichage. Permissions et définition de la VM inchangées.
- Validations : `test-windows11.py` OK (états, erreurs, double clic, jetons, installation conditionnelle, simulation,
  sauvegarde, espaces dans les chemins et idempotence) ; `test-install.py` 0 échec, retrait inclus ; tests des espaces
  Sway et Hyprland : 0 échec chacun. Banc GTK avec l’identité finale : espace 5, non flottant, focus courant conservé,
  autre VM inchangée sous les deux compositeurs. Sonde Quickshell isolée : entrée présente dans les listes du menu et
  de recherche du launcher, image SVG chargée. Syntaxe Bash et `git diff --check` OK.
- Déployé sur le laptop : entrée installée seule, règles Hyprland rechargées sans erreur. VM réellement démarrée,
  console `qs-windows11`, espace 5, `floating=false`, espace 1 conservé. Capture `.shots/windows11-workspace5.png`.
  Windows laissé actif sur 5 ; bureau réel PID 1910 vivant, bancs arrêtés.
- À vérifier à la main : confort d’utilisation de Windows et lancement dans une vraie session Sway (placement déjà validé
  sur banc, aucun changement de session imposé).

## Windows 11 — proportions de l’icône et espacement (2026-11-11)

- Tes captures : texte trop proche du logo dans le launcher et logo disproportionné dans le menu.
- Launcher : écart icône → texte porté de 4 à 10 px, repris du thème des panneaux et du menu ; appliqué à toutes les
  lignes. Seule `itemTextMargin` change ; espacement de l’en-tête conservé.
- SVG Windows : marge transparente intégrée au viewBox ; dessin centré sur les deux tiers du cadre (32 px dans un
  emplacement de 48 px, 16 px dans celui de 24 px), comparable aux marges des icônes Papirus. Provenance complétée.
- Copie du bureau, démarrage complet sur Sway isolé, contrôle visuel des deux composants :
  `.shots/launcher-icon-spacing.png`, `.shots/menu-windows11-padding.png`. Aucun avertissement QML ; restent les
  avertissements externes du banc (portails privés, rendu logiciel et icône de tray NordVPN absente). Aucune action VPN.
- Seuls le thème et le SVG validés appliqués au bureau réel ; textes de recherche et défilement forcés du banc non repris.

## Launcher — icônes plus grandes (2026-11-11)

- Ton retour : les icônes du launcher paraissent trop petites face au texte. Emplacements agrandis de 24 à 32 px
  (`Theme.launcher.itemIconSize`, taille déjà utilisée par la charte), écart horizontal de 10 px conservé. Menu inchangé.
- Démarrage complet sur copie et Sway isolé, liste de plusieurs applications contrôlée visuellement :
  `.shots/launcher-icon-spacing.png`. Aucun nouvel avertissement QML ; mêmes avertissements externes de banc.
- Thème appliqué seul au bureau réel ; banc arrêté.

## Pastille musique — texte qui débordait (2026-11-11)

- Ta capture : « Deftones - Around the Fur » en entier sous le haut-parleur, l'icône Spotify sur la pilule des espaces ;
  le repli « icônes seules » ne se déclenchait pas.
- Cause (reproduite sur banc) : `artistWidth` et `titleWidth` appelaient `metrics.advanceWidth()` dans une liaison. À la
  création, avant que la police de la barre soit appliquée au `FontMetrics`, elles mesuraient dans la police par défaut
  (« Deftones » 67 px au lieu de ~110). Un appel de fonction ne dépendant pas de la police, elles n'étaient plus réévaluées
  avant le morceau suivant. D'où un budget faux dès que le lecteur est présent au démarrage ou au rechargement. Le banc
  changeait toujours de morceau par IPC : il ne le voyait pas.
- Corrigé (`Mpris.qml`) : une seule mesure, `advance()`, qui lit `metrics.font` (réévaluée quand la police arrive).
  **Contrôle sur le rendu**, comme demandé : le libellé complet est rendu hors écran (`candidate`) ; s'il sortirait de la
  pilule, le texte est retiré (icônes seules). Ton choix : en icônes seules, l'**icône de pause** reste affichée en pause
  (largeur minimale = icône du lecteur + pause).
- Ton choix ensuite : **priorité à l'artiste**. Texte entier s'il tient ; sinon le titre est retiré et l'artiste reste seul
  (le titre seul s'il n'y a pas d'artiste), abrégé s'il le faut ; plus de partage artiste / titre ni de « … - … ». Remplace
  la règle du 2026-11-10 (« artiste réduit à « … » retiré, le titre prend la place »). Trois mesures en moins dans `Mpris.qml`.
  Banc : « Deftones » à 1920 et 1500 px, « D… » à 1280 px en lecture, icônes seules en pause ; `test-bar.py` vérifie la
  règle dans tous les cas (l'ancienne version échoue : « Ru… - oo… »). Bureau réel rechargé sans erreur, capture
  `.shots/media-pill-artist.png` (« Slipknot - Prosthetics » entier, il tenait).
- Mal compris, corrigé : retirer tout le titre décollait la pilule de sa voisine. Ta règle : **artiste entier, titre abrégé
  dans la place restante** (« Deftones - Arou… ») ; titre retiré seulement si même une lettre ne tient pas, puis artiste
  abrégé. La pilule remplit de nouveau la place et se cale à 10 px. Banc : 1920, 1500 et 1280 px (« D… » en lecture,
  icônes seules en pause) ; `test-bar.py` vérifie la règle (la version « artiste seul » échoue). Bureau réel rechargé sans
  erreur : « La Rumeur - Le coffre-fort… », calé à 10 px (`.shots/media-pill-title.png`).
- Ton choix : artiste seul abrégé à moins de **3 lettres** (`Theme.bar.mediaMinLetters`, « D… ») → icônes seules. Le titre
  abrégé après l'artiste entier garde sa règle (une lettre suffit : la pilule reste calée). Banc à 1280 px : icônes seules
  en lecture, pilule à ~70 px de sa voisine (au-delà de `mediaSnapGap`, pas de calage) ; `test-bar.py` vérifie le
  minimum (balayage serré de 1250 à 1350 px ; l'ancienne version échoue sur « D… »). Bureau réel : « Orbital - Dwr Budr »
  entier. **Au rechargement**, Quickshell a planté une fois (segfault Qt dans `QQuickImageBase::loadPixmap` sur une mise à
  jour D-Bus, 6 s après) et s'est relancé seul ; rapport `~/.cache/quickshell/crashes/2h1s0mcot/`. À surveiller.
- Tests : `test-bar.py` contrôle dans tous les cas que le libellé rendu tient dans le module. S'y ajoutent le cas
  « lecteur présent au démarrage, place changée sans changer de morceau », « Deftones - Around the Fur » et 2 segments
  sans texte en pause. Contre-épreuve : l'ancien `Mpris.qml` échoue dès le démarrage (libellé de 435 px dans 388).
  Seuil « texte proche du plafond » à 3440 px ramené de 590 à 550 px : il échouait déjà sur le laptop avant ce
  correctif (581 px, chaque moitié abrégée peut perdre un « W » d'environ 26 px). Passe sur copie, sans avertissement QML.
- Captures du banc (avant / après, 1920, 1500 et 1280 px, lecture et pause) vérifiées. Bureau réel rechargé sans erreur
  (PID 1910).
- Même schéma vu ailleurs, non corrigé (hors sujet) : `VolumeLine.qml:50` (largeur du bouton « Unmute », texte constant
  mesuré par `FontMetrics.advanceWidth()` dans une liaison) ; `InfoModule.qml:83` (`tightBoundingRect`, avec un repli sur
  `implicitWidth`, sans effet visible connu).
- À tester à la main : pastille au démarrage avec Spotify déjà lancé, en lecture et en pause, sur le laptop.

## Espace 5 — glyphe Windows 11 (2026-11-11)

- Profil travail : double cercle remplacé par le logo Windows 11 à quatre carrés (`nf-dev-windows11`, U+E8E5), présent
  dans la police embarquée Symbols Nerd Font Mono. Taille 34 px, couleurs, survol et halo conservés ; profil jeux inchangé.
- Copie isolée : démarrage complet, rendu contrôlé à vide et actif (captures `.shots/workspace5-windows11-empty.png`
  et `workspace5-windows11-active.png`). Aucun avertissement QML ; avertissements externes du banc (portails, rendu logiciel,
  PipeWire inaccessible sur le runtime isolé et icône NordVPN absente). Aucune action VPN.
- Tests des espaces Sway et Hyprland : **0 échec** chacun. Thème appliqué seul au bureau réel, rechargement sans erreur,
  même instance vivante (PID 1909), espace 1 conservé et bancs arrêtés. Capture `.shots/workspace5-windows11.png`.

## Profil travail — ordre des espaces (2026-11-11)

- Espaces 1–4 conservés ; nouvel ordre : **5 Microscopie (DigitalMicrograph), 6 Windows, 7 Thunderbird, 8 Discord-WhatsApp,
  9 Spotify**. Glyphes et règles Sway / Hyprland alignés. Thunderbird et Windows prennent désormais leur espace dans le
  profil, comme Discord et Spotify ; anciens placements du profil jeux conservés (mail 8, Windows 5).
- Copie isolée : barre contrôlée visuellement, démarrage complet sans avertissement QML (mêmes avertissements externes
  portails / rendu logiciel / PipeWire isolé / icône NordVPN). Capture `.shots/workspaces-work-order-bench.png`.
  Tests des espaces Sway et Hyprland : **0 échec** chacun. Aucun appel VPN ni lancement d’application réelle sur les bancs.
- Placement testé avec fenêtres GTK factices sur Sway pour les deux profils (Discord X11, webapps Discord/WhatsApp,
  Spotify X11, Thunderbird, Windows, DigitalMicrograph) ; focus conservé. Chargement profil + règles communes + règles machine
  Hyprland vérifié pour les deux profils, syntaxe Lua et `Hyprland --verify-config` OK.
- Bureau réel : Hyprland rechargé sans erreur ; fenêtres ouvertes de Thunderbird, Discord, WhatsApp et Spotify déplacées
  sur 7 / 8 / 8 / 9. Sondes GTK DigitalMicrograph et Windows sur 5 / 6, en mosaïque, puis fermées. Espace courant 1 conservé,
  Quickshell PID 1909 vivant, bancs arrêtés. Capture `.shots/workspaces-work-order.png`. Aucun changement de session imposé.

## Laptop — fermeture du capot (2026-11-11 → 2026-11-12)

- Cahier des charges (ton choix) : capot fermé sans écran externe → veille, sur secteur comme batterie ; avec un externe (USB-C,
  dock, HDMI) → dalle éteinte, session sur les externes ; retrait du dernier externe capot fermé → veille.
- **Version native** (ta décision, après une première version de Codex : pont Python UPower/logind, `Lid.qml`, lecture des
  sorties, règles de restauration, ~600 lignes avec tests, 32 Mo de Python en permanence, et 4 défauts réels trouvés en revue,
  dont des règles perdues à chaque rechargement à chaud) :
  - veille : logind par défaut (`/etc/systemd/logind.conf` inchangé) ; verrouillage avant veille : `Idle.qml`, inchangé ;
  - dalle : `bindswitch --reload` Sway et `hl.bind("switch:on|off:Lid Switch")` Hyprland dans les fichiers machine du laptop,
    comme prévu dès le départ par `ARCHITECTURE.md` § 3.1 ; Hyprland relit aussi l'état du capot au chargement (`/proc`, pour le
    `hyprctl reload` du réveil) ;
  - pas de quirk libinput : un capot est réputé fiable par défaut depuis libinput 1.21 (doc officielle : « Very few devices
    need this, if in doubt do not set ») ; l'état initial du capot arrive donc au compositeur. Un quirk ajouté le 2026-11-12 sur
    une hypothèse périmée (la mienne et celle d'une revue) a été retiré le même jour. Journal du 2026-11-09 (logind seul) :
    fermetures et ouvertures cohérentes, aucun événement fantôme ;
  - seul code : un `systemd-inhibit --what=handle-lid-switch` dans `Idle.qml` (8 lignes), laptop seulement, tant qu'un écran
    `DP`/`HDMI`/`DVI`/`VGA` est actif. Raison mesurée ici : écran en veille DPMS → connecteur `disabled` dans sysfs, donc
    logind ne verrait plus l'externe.
- Validé : `Hyprland --verify-config`, `sway --validate` (commandes liées avec la description entre guillemets), liaisons
  chargées par ta session Hyprland (`hyprctl binds`), vérification jetable de l'inhibiteur (externe, virtuels exclus, veille
  DPMS, dalle éteinte, retrait, reprise après arrêt, rien sans batterie), `test-sleep.py` OK, `test-outputs.sh sway` 0 échec,
  `test-install.py` 0 échec (contrôle du quirk ajouté), banc Sway sans avertissement. `test-idle-lock.py` échoue sur un
  avertissement de portail, **déjà avant** ce travail (environnement). `libinput-tools` installé le temps de cette vérification
  puis désinstallé avec ses dépendances (ton choix : aucun paquet inutile ; hors `deps/`).
- Revues de la version native (3 passes) : virtuels comptés comme externes, liste blanche des connecteurs, `Battery.available`,
  état initial du capot (quirk) : corrigés. Acceptés : écran qui coupe sa connexion en veille profonde ou KVM basculé =
  débranchement (comme la version Codex) ; relance de Quickshell écrans éteints capot fermé → veille ; dalle éteinte même sans
  externe (plan § 3.1, `Outputs.qml` gère « aucun écran ») ; rechargement Sway capot fermé branché : la dalle clignote.
- Vu dans le journal du 2026-11-09 : capot fermé 19 min, le laptop s'est **réveillé seul 6 fois** (s2idle), environ 27 s à
  chaque fois avant que logind ne le rendorme (sa revérification du capot fermé marche). Cause non cherchée : `BACKLOG.md`.
- Règles : `CLAUDE.md` règle 6 « Natif d'abord, code minimal » (proposer avant de s'écarter d'une solution documentée ou
  d'ajouter un processus, un script ou un protocole maison) ; la revue en boucle juge aussi l'altitude (`DEVELOPMENT.md`).
- Test du 2026-11-12, 07:40 (Hyprland, sans externe) : veille déclenchée par logind à la fermeture ; réveil spontané 11 s plus
  tard capot fermé, rendormi par logind ~27 s après (`BACKLOG.md`) ; réveil normal à l'ouverture. Liaisons de capot chargées,
  plus de pont. Avertissements Quickshell du passage à zéro écran (`FALLBACK`, layershell) sans effet visible.
- Test du 2026-11-12, 07:44 (Hyprland, Dell AW3418DW en HDMI) : capot fermé 54 s, **pas de veille**, verrou « External display
  active » tenu ; dalle rallumée à l'ouverture. Cas écrans éteints par la veille vérifié sur la session (extinction de 2 s) :
  connecteur HDMI `disabled` dans sysfs (logind seul croirait l'externe débranché), verrou toujours tenu.
- **Fait** sous Hyprland : fermer sans externe (veille, verrouillage confirmé en 1 s) ; fermer avec HDMI (pas de veille, verrou
  tenu même écrans éteints) ; rouvrir (dalle rallumée, échelle 1) ; débrancher le HDMI capot fermé (veille dans la seconde,
  07:50:59, tenue 78 s sans réveil spontané).
- **À faire** (à la main) :
  1. sous Hyprland, avec le HDMI : ouvrir la session capot fermé puis ouvrir le capot (dalle rallumée) ; réveil capot fermé
     avec l'écran branché (dalle reste éteinte) ; les essais sur batterie ;
  2. sous Sway : les mêmes cas ;
  3. USB-C et dock : pas de matériel pour l'instant (à refaire après achat) ;
  4. l'écran de connexion reprend les liaisons Sway à la prochaine mise à jour de sa copie système (`install.sh`, étape système).

## Windows 11 — timer CPU et partage Samba de Codex retirés (2026-11-12)

- Origine : projet séparé `~/Win11` (Codex, 10-11 novembre, non versionné), hors de ce dépôt. Ce dépôt ne fait pour les VM
  que `libvirtd` activé et le réseau `default` démarré au boot (`scripts/system-setup.sh`).
- **Timer `win11-cpu` retiré** (ton accord) : `win11-cpu.{service,timer}`, hook `/etc/libvirt/hooks/qemu.d/90-win11-cpu`,
  `/usr/local/libexec/win11-cpu`, `/run/win11-cpu`. Il servait au profil `target` (vCPU sur 0-7, hôte limité à 8-13), écarté
  par les mesures de Codex (plus lent) au profit de `comparison` sans restriction : il tournait toutes les 15 s pour rien
  (1828 passages le 12 avant 8 h 30). Aucune restriction CPU active au retrait ; VM `win11`, réseau `default` et libvirtd intacts.
  `~/Win11/scripts/win11ctl prepare` le réinstallerait.
- **Samba : un seul mécanisme, celui du dépôt** (ton choix) : partage `[Win11Exchange]` de Codex retiré
  (`/etc/samba/win11.conf`, comptes Samba et Linux `compte-test`, `/srv/samba/win11-exchange` qui ne contenait que ses
  scripts et un fichier de test). Il était déjà inactif : `install.sh` relancé le 11 à 18:35 avait remis `smb.conf` du dépôt,
  sans sa ligne `include`. Restent `[homes]` et les partages Nemo (clic droit → Partager) ; partage de test créé puis retiré
  sans root : OK. Règle `ufw` de Codex (TCP 445 depuis 192.0.2.14) et réservation DHCP `win11` → 192.0.2.14 gardées.
- Compte Samba `utilisateur` créé par toi. VM démarrée par `virsh`, commandes Windows par l'agent invité (SYSTEM) : ancien
  lecteur `L:` → `Win11Exchange` / `compte-test` retiré dans ta session (tâche planifiée unique, supprimée), aucun identifiant
  enregistré pour 192.168.122.1. Port 445 joignable dans les deux sens ; pare-feu Windows : SMB entrant depuis 192.0.2.13
  seulement. Partage Windows `Win11Exchange` (`C:\Win11Exchange`, `utilisateur` en modification) gardé pour Windows → laptop.
- Windows → laptop : **fait par toi** (`\\192.0.2.13\`, compte Samba `utilisateur`).
- Laptop → Windows : **abandonné, un seul sens suffit** (ton choix). Ton compte Windows est sans mot de passe ; Nemo ne peut
  pas s'y connecter même avec `LimitBlankPasswordUse=0` : gvfs force le cache d'identifiants de `libsmbclient`
  (`GENSEC_FEATURE_NTLM_CCACHE`), où un mot de passe vide veut dire « identifiants en cache » → « Invalid argument »
  (reproduit avec `smbclient --use-krb5-ccache`, qui passe sans cette option). `LimitBlankPasswordUse` remis à `1`, partage
  Windows `Win11Exchange` retiré, `C:\Win11Exchange` supprimé (seul le fichier de test de Codex). Échanges dans les deux
  sens par les partages du laptop. Règles du pare-feu Windows pour SMB entrant (Codex) laissées pour l'audit.
- Prochaine étape demandée : **audit de la configuration de la VM** faite par Codex (domaine, réseau, `ufw`, réglages Windows).

## Windows 11 — console de virt-manager au lieu de Virt Viewer (2026-11-12)

- Demande : la barre de Virt Viewer en plein écran gênait en haut de Windows ; la console de virt-manager suffit.
- `scripts/windows11-launch.sh` : VM démarrée si éteinte, puis `virt-manager --connect URI --show-domain-console DOMAINE`.
  Instance unique : un nouveau clic réaffiche la même console. Verrou rendu avant la console (sinon un virt-manager resté
  ouvert bloquerait les clics suivants) ; il évite toujours un double démarrage.
- Règles machine : virt-manager n'a pas d'identité par fenêtre (`app_id` / classe `virt-manager` pour toutes) → console
  reconnue par son titre `win11 on QEMU/KVM`, présent dès l'ouverture (`initialTitle`) ; le préfixe « Press … to release
  pointer. » d'une capture arrive après. Sous Sway, le `move position center` de la règle flottante commune ramenait la
  fenêtre sur l'espace visible : `for_window` la renvoie sur `$ws_windows` après coup.
- Bancs (fausse fenêtre GTK `virt-manager`) : Sway headless et Hyprland imbriqué → console sur l'espace Windows, en
  mosaïque, même après changement de titre ; gestionnaire et console d'une autre VM flottants sur l'espace courant ; focus
  conservé. `sway --validate`, `Hyprland --verify-config` (contre-épreuve : erreur volontaire détectée dans le fichier machine
  de la copie). `test-windows11.py` réécrit (contre-épreuve : échoue sur l'ancien lanceur), `test-install.py` 0 échec.
- Réel (Hyprland, profil travail) : config rechargée sans erreur ; lanceur → VM démarrée, console sur l'espace **6** (espace
  Windows du profil travail, confirmé par toi), `floating=false`, espace 2 conservé. VM ensuite éteinte (arrêt normal par
  l'agent invité, l'ACPI ignoré juste après le démarrage), comme avant l'essai.
- Incident de test : une première contre-épreuve sans faux `virt-viewer` a lancé le vrai pendant ~1 min (VM éteinte : il
  attendait), arrêté. Refaite avec un faux en tête du `PATH`.
- `virt-viewer` retiré de `deps/apps.txt` (plus utilisé) et désinstallé du laptop à ta demande (`pacman -Rns` : avec
  `libgovirt` et `librest`, ses seules dépendances propres ; virt-manager n'en dépend pas).
- À vérifier à la main : plein écran de virt-manager (barre du haut) ; même lancement sous Sway.

## Projet `~/Win11` (Codex) mis à jour (2026-11-12)

- Ton choix : doc et code tout de suite. Sauvegarde des sources d'avant dans le scratchpad de la session ; publié sur le
  dépôt privé `Crystal4276/win11-kvm-arch` par son `publish-github.sh` (`1e82a46`). Ce commit publie aussi le travail de
  Codex du 11 au soir jamais poussé (`compare-power.py`, `console-trial.py`, leurs tests et docs).
- Retiré : profil `target` et bail CPU (`cpu-lease.py`, hook, timer, `set-profile`, `restore-host`, banc `compare-cpu.py` /
  `summarize-cpu.py`, contrôle de topologie), partage `Win11Exchange` (hôte : `setup_samba`, `set-samba-password.py` ;
  Windows : partage, compte et règles SMB de `Setup-Win11.ps1`, `Connect-LinuxShare.ps1`), `Remove-RdpPreparation.ps1`
  (exécuté, aurait échoué sans le partage), sous-commande `viewer` de `console-trial.py` (virt-viewer). `prepare` n'exige
  plus `gvfs-smb`, `wimlib`, `smbclient`, `turbostat`, `virt-viewer` ; ses règles UFW (dont TCP 445 VM → partages de
  qs-desktop) gardées, sautées sans UFW actif.
- `rollback` ne restaure plus que `/etc/win11/config.json` : il aurait remis la `smb.conf` d'avant Codex par-dessus celle de
  qs-desktop (test ajouté, qui échoue sur l'ancien code). README, AGENTS.md (à ne pas réintroduire), docs mis à jour.
- Tests du projet : 29 OK ; XML de `render` valide (`virt-xml-validate`). Pas de PowerShell sur l'hôte : scripts Windows
  modifiés par retrait de blocs seulement, encodage d'origine gardé ; non exécutés.
- Incident de test : la contre-épreuve sur l'ancien code a lancé un vrai `systemctl disable --now win11-cpu.timer` (unité
  absente) → demande polkit sur ton écran vers 09:29, sans effet. Contre-épreuves de code système : commandes simulées.
- Pour l'audit : `Restore-Win11.ps1` à passer dans la VM (règles SMB Win11-* et config serveur SMB de l'ancien Setup) ;
  paquets installés pour Codex et plus utilisés (`gvfs-smb`, `wimlib`, `turbostat` ; `7zip`, `virt-firmware` seulement pour
  `prepare`) ; `swtpm` (TPM de Windows 11) absent de `deps/` ; état root `/var/lib/win11-setup` (sauvegardes, `files.json`).

## Audit de la VM Windows 11 (2026-11-12)

Lecture seule (hôte, root par pkexec, Windows par QGA ; VM démarrée puis éteinte). Rien n'est changé ; décisions en attente.

- **SSD du laptop (cause probable des plantages)** : 7 `nvme … timeout, completion polled` (E/S bloquée 30 s) du 9 au 11,
  dont 2 avant la création de la VM. KIOXIA EG6 derrière Intel VMD (`10000:e1:00.0`) : interruptions perdues, cas connu
  (bugzilla 217871, 219220 ; erratum MTL016). Les écrans bleus Windows du 11 (`0x1E`, E/S `0xc0000185`) collent avec ce
  défaut, sans preuve. Correctif usuel : BIOS, « SATA/NVMe Operation » RAID On → AHCI/NVMe. Vérifié : les 4 UKI contiennent
  `nvme`, fstab par UUID, pas de Windows natif sur le disque. Action à faire par toi dans le BIOS.
- **Sain** : `qemu-img check` sans erreur ; aucun hook libvirt, règle polkit ou sudoers de Codex ; `qemu.conf` d'origine ;
  UFW = les 4 règles `win11-managed`. Windows : activé, Secure Boot et TPM, Defender actif sans exclusion, Windows Update de
  nouveau fonctionnel, TRIM, heure juste, RDP fermé, profil réseau Public, aucun plantage depuis le 11 à 14 h 34. Split
  locks : 0 en 60 s au repos (sonde kprobe temporaire).
- **Reliquats Codex dans Windows** : règles `Win11-Host-SMB`, `Win11-SMB-BlockOthers`, `Win11-NetBIOS-BlockOthers` (445
  ouvert au laptop alors que Windows ne partage plus rien) ; tâche `Win11Setup-VioGpuResizeAtLogon` et service `VioGpuSrv`
  (carte virtio, inutiles avec QXL) ; `SoftwareDistribution.win11-backup-*` (1,9 Gio) ; `C:\ProgramData\Win11Setup` (6,5 Mo).
- **Chiffrement Windows** : BitLocker automatique « Protection Off », sans protecteur (clé en clair). À décider :
  déchiffrer et bloquer l'activation automatique (le laptop est déjà en LUKS ; une activation lierait la clé au TPM émulé).
- **QXL (ton choix du 11, réglages par défaut)** : 64 Mio ram/vram, `vgamem` 16 Mio (assez pour 1920 × 1200, pas pour
  un écran 4K). Pistes à essayer : compression d'images et flux vidéo SPICE désactivés (connexion locale), `vgamem` 64 Mio.
  Le projet Win11 génère encore `virtio` : `prepare` annulerait QXL.
- **Ménage hôte** : copie de disque du 11 avant maintenance (44 Gio, état de crash) ; ISO Windows en double (9 Gio dans
  `~/Win11` et `/var/lib/libvirt/boot`), encore branchée en CD ; sauvegardes obsolètes de `/var/lib/win11-setup` ;
  règle UFW 67/udp IPv6 sans objet ; paquets `gvfs-smb`, `wimlib`, `turbostat` ; `swtpm` à ajouter à `deps/apps.txt`.

## Windows 11 — suite de l'audit appliquée (2026-11-12)

- **Windows** (QGA, SYSTEM) : règles `Win11-*` retirées ; les 3 règles d'origine coupées par l'ancien Setup réactivées
  (découverte réseau NetBIOS en Privé, SMB-In restreint en Public : VM derrière le NAT, compte sans mot de passe refusé
  en réseau). `VioGpuSrv` désinstallé (MSI `REMOVE=FE_viogpudo_service`, code 0) et sa tâche retirée. Supprimés :
  `SoftwareDistribution.win11-backup-*` (1,9 Gio), `ProgramData\Win11Setup`, `LOCALAPPDATA\Win11Setup`. Chiffrement :
  `PreventDeviceEncryption=1`, disque déchiffré (`ConversionStatus` 0). Veille et extinction d'écran Windows : gardées off.
- **QXL** : `vgamem` 16 → 64 Mio (`ram` 128 Mio, QEMU exige le double), compression d'images SPICE off. Modes du pilote :
  2560 × 1600 au plus avant, jusqu'à 3840 × 2160 et 4096 × 2160 après ; adaptateur OK, aucun périphérique en erreur.
  À juger par toi : fluidité dans la console, écran 4K.
- **Projet Win11** (`c51572b`, dépôt privé) : `render` en QXL + compression off ; supprimés `console-trial.py` (et test,
  doc), `Enable-VioGpuResize.ps1`, `Repair-ResizeAtLogon.ps1`, `Restore-Win11.ps1` ; `Initialize-Win11.ps1` bloque et
  défait BitLocker (bloc exécuté dans la VM) ; `verify-host.py` contrôle QXL et tolère l'absence de `virt-fw-vars`.
  20 tests OK, XML valide, 3 scripts PowerShell analysés par Windows, `Verify-Win11.ps1` exécuté.
- **Paquets** désinstallés : `wimlib`, `turbostat`, `7zip`, `virt-firmware` (et `ntfsprogs`, `libntfs-3g`, dépendances
  Python). `file-roller` n'ouvre plus les `.7z`. `deps/apps.txt` : `gvfs-smb` (gardé, partages dans Nemo) et `swtpm`
  ajoutés ; `test-install.py` 0 échec.
- **Place récupérée** (ton accord explicite) : copie de disque du 11 (44 Gio, `virsh vol-delete`) et ISO de `~/Win11`
  (9 Gio ; la copie de `/var/lib/libvirt/boot` reste branchée en CD) : 631 → 683 Go libres. `/var/lib/win11-setup` :
  sauvegardes de Codex retirées (profils CPU, anciens helpers, `services.json`, `original/`, scripts RDP) ; restent
  `inventory.json`, `win11.xml`, `ufw.json` et `files.json` réduit à `/etc/win11/config.json` (seul restauré par `rollback`).
- **BIOS fait par toi** (démarrage de 10:17) : « SATA/NVMe Operation » en AHCI/NVMe. Le SSD est maintenant en
  `0000:01:00.0`, hors VMD, module `vmd` non chargé ; démarrage, bureau et libvirt normaux. Les blocages étant espacés
  (7 en 3 jours), le correctif se juge sur la durée : `journalctl -k -b 0 | grep 'completion polled'` doit rester vide.

## Laptop + un écran externe — espaces et barre de la dalle (2026-11-12)

- Ta demande : capot ouvert + un écran externe (quel qu'il soit) → externe principal avec 1-6 (dont microscope 5 et Windows 6),
  dalle 7-9 (mails, Discord, Spotify) ; au début de session, 1 sur l'externe (focalisé) et 7 sur la dalle. Barre de la dalle :
  espaces, volume, performances (GPU / CPU / mémoire), heure + date + calendrier, puis luminosité, batterie, tray et réglages
  (ajout demandé après essai, même pilule que la barre principale ; banc : six icônes, aucun avertissement).
- `workspaceLayouts` accepte une clé `"*"` (un seul autre écran, quel qu'il soit) ; l'écran de l'espace 1 d'une répartition
  imposée devient le principal (même si plus petit que la dalle : sinon une dalle 1920×1200 l'emportait sur un 1080p). Validation
  déplacée dans `Settings` (une fois par lecture de la config). Corrigé au passage : `Array.prototype.flat` n'existe pas dans ce
  moteur JS : toute répartition imposée faisait échouer le calcul (sans effet jusqu'ici : aucune machine n'en avait).
- `hosts/corelabs-laptop.json` : répartition `"*"` 1-6 / dalle 7-9 ; `bars` complet (principal et secondaire repris de
  `default.json`, plus l'entrée de la dalle). Capot fermé, laptop seul ou deux externes : inchangés (règle générale).
- Vérifié : test logique isolé (11 cas : externe sans description, externe plus petit, trois écrans, doublons, entrées
  invalides) ; banc Sway headless à deux écrans (fausses descriptions, copie du banc seulement) : début de session 1 / 7 focus
  externe, débranchement → 1-9 sur la dalle focus gardé, rebranchement et premier branchement d'un nouvel externe → 1 externe
  focalisé, 7 sur la dalle, aucune fenêtre perdue ; captures des deux barres conformes. `test-outputs.sh` Sway et Hyprland :
  0 échec ; `test-workspace-startup.py` (stub mis à jour) OK ; avertissements identiques à HEAD (même test sur copie
  intacte). Bureau réel rechargé (Hyprland, PID 1903), dalle seule inchangée (1-9, barre complète).
- **Validé par toi sous Hyprland** (2026-11-12) avec un vrai écran externe. **Reste à tester à la main** : la même chose sous
  Sway (1 / 7, barres, tray et calendrier ouverts depuis la dalle, nouvelle connexion avec l'écran branché) ; écran de
  connexion (champ sur l'externe, à la prochaine mise à jour de sa copie système).
- Git sur le laptop : identité absente (`~/.gitconfig` n'avait que l'aide `gh`), chaque commit échouait. Réglée à ta demande :
  `user.name` / `user.email` globaux, les mêmes que tes commits précédents. Pas dans le dépôt (public, adresse privée).
- `install.sh` (étape 2, sans question) : identité absente → prise du compte GitHub de `gh` : identifiant ; adresse publique
  du profil, sinon celle des commits de ce compte dans le dépôt (la tienne : adresse privée côté GitHub, jeton sans portée
  `user`), sinon `<id>+<identifiant>@users.noreply.github.com`. `gh` non connecté : rappel en fin d'installation.
  `~/.gitconfig` sauvegardé et remis par `--uninstall` (mécanisme `edit` existant). Vérifié : fonction seule dans un dossier
  jetable avec ton vrai `gh` (Crystal4276 + ton adresse, second passage sans rien, `gh` absent → rappel) ;
  `test-install.py` avec un `gh` factice (adresse noreply, idempotence, retrait à l'identique).

## Barre — molette de la luminosité (2026-11-12)

- Ta demande : la molette sur l'icône de luminosité avançait trop peu. Pas porté de 1 % à **5 % par cran** (comme les touches de
  luminosité et la molette du volume).
- Corrigé au passage dans `services/Brightness.qml` : un cran arrivé pendant la commande `brightnessctl` en cours était ignoré,
  et un cran arrivé juste après repartait de l'ancienne valeur (la relecture de `FileView.reload()` est asynchrone, doc vérifiée).
  Molette, touches et curseur passent maintenant par une seule valeur demandée, gardée jusqu'à la relecture du fichier :
  chaque cran compte. Les touches ne peuvent plus descendre à 0 % (écran noir) : minimum 1 %, comme le curseur.
- Vérifié : banc Sway headless (faux `/sys`, faux `brightnessctl` lent puis rapide, jamais la vraie dalle). Ancien code :
  4 crans rapides = +1 %, touches jusqu'à 0 %. Première version de la correction : 2 crans perdus sur 20. Version finale :
  0 sur 20, minimum 1 %, 100 % sans dépassement. Avertissements identiques à HEAD. Bureau réel (Hyprland, PID 1903) : 0 cran
  perdu sur 10 séries de deux appuis, luminosité remise à sa valeur de départ.
- **Validé par toi** (2026-11-12) : vraie molette, pas de 5 % retenu.


## Sélecteur de wallpapers — panneau latéral droit (2026-11-12)

- Choix validés : panneau à droite sous la barre, hauteur disponible moins les marges de 10 px ; style des panneaux conservé.
  Images / Core Lab : vignettes 240 × 135 px, une colonne (cadre 280 px), trois dès 2560 px logiques (780 px).
  Ajusté à ton retour après déploiement : deux colonnes prenaient trop de place sur le laptop.
  Panoramas / Triptychs : un aperçu pleine largeur par rangée, hauteur conservée.
- Commandes fixes en deux groupes (catégories puis écran visé), retour à la ligne si nécessaire ; seule la grille défile.
  Hauteur conservée à vide. Services, IPC et choix enregistrés inchangés ; grilles visitées et caches conservés.
- Préparé sur copie isolée. `test-wallpapers.py` étendu : vrais placements à 1920 / 3440, seuil 2559/2560, écrans étroits,
  commandes sans débordement à trois écrans, grille défilante, état vide, aperçu large, choix immédiat et ouverture sur un
  autre écran. Les assertions existantes de caches, profils, persistance et résolutions restent exécutées.
- Version à une colonne : Sway échelle 1 et Hyprland échelle 1,25 passent, aucun avertissement QML inattendu sur les bancs.
  Au seuil 2559 px, Hyprland exige un mode divisible par l'échelle : ce cas limite est testé à l'échelle 1.
- Captures isolées avec les vrais fonds : `.shots/wallpaper-sidebar-1920.png`, `.shots/wallpaper-sidebar-3440.png` ;
  option reproductible `--shots` documentée. Application groupée : bureau Hyprland réel vivant (même PID 1903), sélection
  conservée au déploiement ; version finale 280 px capturée (`.shots/wallpaper-sidebar-live.png`).
  Aucune erreur QML du sélecteur ; avertissements textinput Qt habituels à la fermeture. Une vérification des espaces a
  échoué dans Compositor pendant le rechargement (hors du sélecteur) ; session et écran réel vivants. Aucun paquet ajouté,
  aucune action VPN. Bancs arrêtés et aucun écran virtuel sur la vraie session.
- À vérifier à la main : appréciation du panneau et du wallpaper dégagé, clics, flèches / Entrée / Échap et molette sur la vraie
  session, puis utilisation avec les écrans externes sous Sway et Hyprland.
- Git : commits locaux ; push vers `Crystal4276/qs-desktop`, branche `master`, bloqué par le contrôle automatique
  (autorisation explicite de cette destination demandée), en attente de ton accord.

## Provisioning ZeroTier — validation VM (2026-11-12)

Ajouts communs aux profils jeux/travail, conformément au périmètre confirmé : zerotier-one,
smbclient, openssh, iperf3 ; GVfs et son backend SMB étaient déjà déclarés. Provisioning par
install.sh et system-setup.sh, Network ID dans hosts/zerotier-network.local ignoré par Git.
Comportements historiques Samba et paru conservés. Aucun secret du desktop transféré.

VM Arch officielle basic du 2026-11-01, empreinte officielle vérifiée, overlay jetable,
QEMU/KVM 4 vCPU / 8 Gio / 40 Gio, réseau utilisateur isolé, accès SSH localhost de bootstrap.
Quatre passages réels de install.sh --yes --profil travail : codes 0. Redémarrage réel,
greeter puis connexion Sway et bureau QS Desktop vérifiés. Adhésion et identité ZeroTier
conservées, service actif et activé. Réexécutions sans changement du provisioning ZeroTier.
Image de base : permissions sudoers corrigées et compte ajouté à wheel (prérequis du projet).
Le dépôt privé DigitalMicrograph reste inaccessible dans la VM ; rappel attendu, sans secret copié.

Coupure réelle du lien invité et démarrage à froid du service : REQUESTING_CONFIGURATION,
expiration bornée, code 3, configuration conservée ; reconnexion -> ONLINE et ACCESS_DENIED.
Autorisation manquante explicitement détectée. Choix utilisateur : continuer sans autorisation.
Donc aucune IP ZeroTier attribuée et connectivité de bout en bout NON validée.
Clients GVfs/SMB, SSH et iperf3 présents ; sshd de bootstrap désactivé au démarrage,
non réactivé par le quatrième passage ; Avahi et serveur iperf3 également désactivés.
Profil jeux et --no-system : simulations réelles réussies (pas d'installation complète du profil jeux).

Tests test-install.py : 0 échec ; test-zerotier.py, test-reflector.py et test-sudo-pacman.py : PASS.
Les deux derniers bancs ont été corrigés pour appeler la question système centralisée.
Syntaxe Bash et git diff --check OK. Rapport : docs/ZEROTIER-VALIDATION.md.
Preuves brutes non versionnées : .shots/zerotier-validation/. VM arrêtée ; autres VM intactes.
Desktop : instance QS Desktop inchangée, ZeroTier toujours ONLINE / OK, route Internet inchangée.
Le retrait du bureau conserve volontairement le service et les adhésions ZeroTier, documenté dans README.

## ZeroTier — réseau fourni dès le clone

À ta demande, le Network ID non secret est désormais versionné dans hosts/zerotier-network.
install.sh utilise automatiquement ce réseau ; hosts/zerotier-network.local reste une surcharge
optionnelle. Plus de préparation manuelle du fichier après clonage. L'autorisation Central de
chaque nouvelle identité reste nécessaire ; elle ne peut pas être fournie par le Network ID.

Validation de cette correction : test-zerotier.py (dont clone sans fichier local),
test-reflector.py, test-sudo-pacman.py, syntaxe Bash et git diff --check passent.
Pas de nouvelle exécution VM : seul le choix du fichier de provisioning change.

## Samba par ZeroTier — laptop et desktop (2026-11-12)

Choix utilisateur : dossiers personnels en lecture/écriture, comptes Samba propres à chaque machine,
SSH pour le desktop ; clé Ed25519 locale sans phrase secrète, autorisée par l'utilisateur.
Aucune clé ni adresse privée ajoutée au dépôt. Aucun réglage NordVPN ni paquet modifié.

`system-setup.sh samba` extrait le provisioning commun et accepte aussi une exécution ciblée par
pkexec (compte d'origine via PKEXEC_UID). `install.sh` le reprend dans son étape système pour les deux
profils. Configuration validée avant copie et sauvegardée ; écoute limitée à loopback, virbr* et zt*,
comptes obligatoires, homes limité au propriétaire. Règle UFW TCP 445 sur zt+ seulement si UFW actif ;
retrait des seuls ajouts suivis dans le registre. Service activé mais arrêté correctement démarré.
Relance sans changement : ni réécriture ni redémarrage, sauf écoute ZeroTier manquante.

Limite native découverte par le test réel isolé et confirmée dans le code officiel Samba : une nouvelle
interface créée après smbd n'est pas connue de son suivi dynamique. Coordination systemd approuvée
explicitement : After/PartOf zerotier-one, attente d'adresse au démarrage bornée à 30 s. Les arrêts et
redémarrages de ZeroTier sont propagés à Samba ; une autorisation tardive sans adresse en cache nécessite
une relance de la commande samba. Aucun processus permanent ajouté.

Validations : test-samba.py PASS (simulation, validation avant écriture, idempotence, états du service,
règle UFW préexistante, pare-feu inactif, retrait, délai borné). Vrai smbd 4.25.1 dans un namespace réseau
jetable : attente ZeroTier retardée, accès libvirt, retrait/retour d'adresse, refus d'une interface physique PASS.
L'essai initial en namespace utilisateur a échoué (setgroups non permis par Samba) ; essai root dans un
namespace réseau séparé réussi. Aucun test n'a modifié les interfaces réelles.
Test-install.py : 0 échec ; test-zerotier.py, test-reflector.py et test-sudo-pacman.py PASS.
Syntaxe Bash et git diff --check OK.

Application réelle : configuration Samba sur les deux machines ; comptes existants conservés, aucune
écoute SMB sur leur réseau physique, accès anonyme au home du desktop refusé.
Coordination systemd appliquée au laptop par pkexec et au desktop depuis son dépôt à jour par SSH,
avec sudo dans un terminal et saisie du mot de passe par l'utilisateur (desktop sans agent polkit).
Vérification réelle sur les deux machines : smb actif, PartOf=zerotier-one.service, ordre de démarrage
correct ; script installé sur le desktop identique au dépôt.
Transferts dans les deux sens avec Nemo validés par l'utilisateur. Aucun secret écrit dans le journal
du test. Ancien test interactif arrêté et dossier de déploiement temporaire du desktop retiré.
La session QS Desktop du laptop reste vivante. Changements publiés et dépôt du desktop mis à jour.
À vérifier lors d'un prochain redémarrage réel : reconnexion Samba par ZeroTier (coordination et retour
d'adresse déjà testés en réseau isolé). Pas de nouvelle installation complète en VM.

## Installateur — accès SSH au desktop (2026-11-12)

À ta demande et selon tes choix : question de destination utilisateur@hôte lors d'une première
installation interactive, puis mémorisation locale via l'alias terrier-zt. Cette question facultative
s'ajoute au profil et aux étapes système ; CLAUDE.md reflète cette exception approuvée.
Étape du compte pour les deux profils, après le provisioning système/ZeroTier ; --no-system la permet.

Paire Ed25519 sans phrase secrète si absente, clé et alias existants réutilisés. Paire incomplète,
chemins inhabituels ou autre identité sur l'alias : rappel sans remplacement. Permissions privées,
ajout de l'alias atomique avec sauvegarde de l'ancienne configuration et conservation des autres
réglages SSH. Autorisation avec ssh-copy-id dans le terminal, confirmation de l'identité du serveur,
vérification de l'accès ensuite. Aucun serveur, service, pare-feu ou réglage NordVPN ajouté ou modifié.
Aucune destination ni clé versionnée ; openssh était déjà dans les dépendances.

Simulation : aucun fichier créé ni contact distant. --yes ou sans terminal : destination existante
réutilisée ; sinon rappel, aucune question ni autorisation interactive. Erreur réseau/authentification :
configuration locale conservée et suite de l'installation. --uninstall garde clés, alias et accès distant.

Tests : test-ssh-desktop.py PASS (vraies clés jetables, pseudo-terminal pour première question,
SSH distant simulé, permissions, ancien fichier SSH conservé, relance sans réécriture, autorisation
initiale et déjà faite, absence de terminal, --yes, --dry-run, panne réseau, paire incomplète et retrait).
Test-install.py : 0 échec, dont contrôle de présence de l'étape avec --no-system. Test-zerotier.py,
test-samba.py, test-reflector.py et test-sudo-pacman.py PASS ; syntaxe Bash et git diff --check OK.
Vrai laptop : nouvelle étape exécutée seule avec --yes, accès SSH au desktop réussi ; empreintes de
la clé privée, de sa clé publique et de la configuration SSH identiques avant/après. Bureau réel vivant.
Pas d'installation complète en VM ni de nouvelle clé autorisée sur le vrai desktop : l'accès existait.

## Dépendances — comptes en ligne (2026-11-12)

- Ajout de `gnome-online-accounts-gtk` aux applications communes aux deux profils (`deps/apps.txt`) : interface autonome
  « Comptes en ligne », disponible dans le dépôt officiel Extra ; `gnome-online-accounts` installé comme dépendance.
  `install.sh` lit déjà cette liste : aucune nouvelle étape nécessaire. Documentation des dépendances et de l'ajout manuel
  des comptes mise à jour ; aucun compte ni jeton versionné.
- Vérifié : paquet et dépendance confirmés dans le catalogue officiel Arch, présence dans la sortie de `pkg_list`,
  `python3 scripts/test-install.py` : 0 échec ; syntaxe Bash et `git diff --check` OK.
  Aucun paquet installé, aucune modification QML ni action sur le bureau réel. Connexion à un compte à vérifier après installation.

## Webapp Copilot (2026-11-12)

- À ta demande : lanceur **Copilot** vers `https://copilot.cloud.microsoft/chat`, profil Chromium isolé `Copilot`,
  liens externes via l'extension existante. Ajout repris automatiquement par `install.sh` sur les prochaines machines.
- Icône officielle Microsoft embarquée dans `dotfiles/webapps/icons/copilot.png` (image PNG 48 × 48 extraite sans retouche
  du favicon du site officiel ; provenance documentée à côté). Aucune nouvelle dépendance.
- Installation ciblée sur le laptop avec les fonctions existantes de l'installateur : lanceur, manifeste de l'hôte natif,
  thème GTK, barre de titre système et refus des extensions externes du navigateur, changements suivis dans le registre de retrait.
- Vérifications : `test-install.py` sur copie isolée et dossier personnel jetable, **0 échec**, dont lanceur Copilot et icône ;
  `desktop-file-validate` sur le lanceur développé, lecture par Gio et préférences Chromium OK ; `git diff --check` OK.
  Bureau réel inchangé et vivant (PID 2001), aucun banc ni écran virtuel créé. Aucune modification QML ni action NordVPN.
- À faire à la main : ouvrir Copilot depuis le lanceur et se connecter au compte Microsoft. Navigation authentifiée non testée.
- Installation locale terminée ; publication vers `Crystal4276/qs-desktop`, branche `master`, explicitement autorisée
  par toi après le refus initial du contrôle automatique.

## GRUB Horizon — préparation et validation VM (2026-11-12)

- Thème du kit implémenté, 14 déclinaisons générées, Inter PF2 et identité DM Sans OFL embarquées. Module minimal GPL construit
  pour GRUB 2.16 : dimensions vidéo actives et titres/classes uniquement. `uki` natif, ordre et paramètres conservés.
- Choix utilisateur : profil travail seulement ; noyaux standard/LTS et variantes fallback explicites. Secours sans Plymouth
  distincts des fallback. Installation transactionnelle réversible, simulation, statut, hook neutralisant le module après
  mise à jour de GRUB. Aucun changement de chargeur, `/boot`, `/etc`, paquet ou redémarrage sur l'hôte.
- QEMU réel : sept résolutions correctes de 800×600 à 3840×2160. **1366×768 non validé** : GOP annonce 1366, mais framebuffer
  QEMU de 1360 pixels, rendu déformé. Auto choisit 800×600 sur ce firmware ; mode inconnu → repli 1024×768 testé.
- Navigation, 4/7/12 entrées, titre long, sous-menu, compte à rebours et interruption clavier, fond/module manquants testés.
  Overlay UKI : installation réelle, second passage sans changement, menu aux noms distincts, démarrages LTS puis standard,
  retrait réel et délai initial restauré. Images de fallback/rescue absentes de cette VM ; association des six noms testée hors VM.
- test-grub-horizon.py PASS, test-install.py 0 échec, syntaxe et grub-script-check OK. Captures : `.shots/grub-horizon/`.
  Documentation, limites et commandes : docs/GRUB-HORIZON.md ; preuves détaillées : docs/GRUB-HORIZON-VALIDATION.md.
- À faire après validation : audit privilégié du vrai `/boot`, accord explicite sur le déploiement et essai du firmware physique.

### Horizon — icônes des actions corrigées

- À ta demande après revue des captures : ajout des trois glyphes de la référence approuvée (Advanced options, UEFI Firmware
  Settings, Restart), SVG sources et PNG aux 14 tailles. Classes réellement associées aux entrées existantes ; aucune action
  ni entrée de menu ajoutée. Le module GRUB n'a pas changé.
- Aperçus GRUB réels renouvelés en 800×600, 1920×1200, 3440×1440 et 3840×2160 ; les trois icônes sont visibles. Vérification
  séparée de l'entrée UEFI native dans un nouvel overlay UKI : installation idempotente, redémarrage et capture réussis.
  Tests locaux de déploiement et syntaxe OK. Captures dans `.shots/grub-horizon/`, détail `action-icons-detail.png`.
- Aucun déploiement sur l'hôte. Le commit sur master reste en attente de l'autorisation demandée après le refus automatique
  du tour précédent ; pas de nouvelle tentative de commit ni de push pour cette correction.

### Horizon — centrage et regroupement des fallback

- Après revue utilisateur : liste centrée sur le symbole Core Lab (48 % de la hauteur), selon le nombre réel d'entrées,
  sept lignes visibles au maximum. Compte à rebours abaissé sous la zone de liste maximale. Génération de 98 déclinaisons
  techniques partageant les mêmes ressources ; module recompilé pour publier le nombre de lignes après découverte du menu.
- Choix utilisateur confirmé : les deux fallback vont dans Advanced options, retirés du premier niveau ; noyaux normaux
  et secours sans Plymouth restent distincts. Le module conserve les objets natifs puis copie intégralement leurs commandes,
  arguments, identifiants et contrôles d'accès dans le sous-menu natif ; la sélection par défaut est adaptée au nouveau chemin.
- Sans fallback réel : aucun sous-menu vide. Sans module/thème : fallback directement accessibles dans le menu texte,
  sélection mémorisée ramenée à leur identifiant. Menus Advanced options personnalisés et stratégie automatique fallback
  préexistante conservés sans réorganisation automatique.
- Rendu graphique revérifié en 800×600, 1920×1200, 3440×1440 et 3840×2160 ; sous-menu à deux entrées et retour clavier,
  défaut numérique/mémorisé, repli texte avec défaut préservé. Overlay UKI : banc temporaire sur les deux images normales
  (fallback réels absents), démarrage standard depuis le sous-menu puis LTS automatique, SHA-256 inchangés ; retrait réussi.
- Vérifications et captures récentes : docs/GRUB-HORIZON-VALIDATION.md. Aucun déploiement sur le chargeur de l'hôte ;
  autorisation de commit sur master toujours en attente, aucune nouvelle tentative.

### Horizon — déploiement demandé sur le laptop

- Demande utilisateur : déployer par `install.sh` et contrôler le résultat. Profil travail confirmé, bureau vivant (PID 2001).
- Simulation réelle `install.sh --dry-run --profil travail --no-packages` terminée sans échec ; journal local
  `.shots/grub-horizon/deploy-host-dry-run.log`. Plymouth et réglages système existants déjà à jour ; Horizon prévu.
- `test-grub-horizon.py` PASS, syntaxe Bash et contrôles de diff OK ; empreintes module/source conformes au manifeste.
- Audit privilégié demandé via polkit, en attente d'authentification. Pas de modification système effectuée à ce stade.
  Exécution complète à lancer par l'utilisateur dans un terminal, comme requis par CLAUDE.md pour les scripts appelant sudo.
- Contrôle ultérieur après demande « tout est bon ? » : Horizon effectivement installé. Vérification privilégiée des 513
  fichiers du thème et des réglages suivis : empreintes identiques au dépôt/registre ; grub-script-check PASS ; sélecteur
  présent dans grub.cfg, commandes de démarrage et paramètres noyau identiques aux sauvegardes. Délai 2 s, gfxterm, mode auto.
  Rapport local : `.shots/grub-horizon/deploy-verification.json`. Le journal d'exécution complète deploy-host.log est absent :
  installation constatée sur disque, déroulement complet d'install.sh non attesté. Bureau toujours vivant (PID 2001).
- Inventaire réel : standard, LTS et leurs secours sans Plymouth ; aucune image fallback. Donc pas de sous-menu Advanced
  options ajouté sur ce laptop actuellement. Ne pas confondre secours sans Plymouth et fallback ; comportement conforme.
  Reste à vérifier au prochain redémarrage manuel : rendu du thème avec le firmware physique et démarrage normal.

### Horizon — clarification utilisateur et secours regroupés

- L'utilisateur confirme que ses « deux fallback » désignent les deux UKI `~rescue.efi`. Correction de l'interprétation
  précédente : ces secours sans Plymouth vont bien sous Advanced options, avec les variantes fallback classiques si présentes.
  Titres explicites standard/LTS conservés, noyaux normaux au premier niveau ; module GRUB et images inchangés.
- Tests de déploiement PASS (mélange fallback/rescue, secours seuls, un seul secours, aucun, retrait et idempotence).
  GRUB réel en VM 800×600 et 1920×1200 : sous-menu, retour clavier, compte à rebours et captures vérifiés, sans erreur GRUB.
  Captures `.shots/grub-horizon/rescue/` ; ces entrées de banc sont synthétiques, pas un boot des secours du laptop.
- Correction déployée via polkit avec l'outil repris par install.sh. Syntaxe grub.cfg PASS, regroupement des deux identifiants
  vérifié ; empreintes des dix fichiers de démarrage et commandes identiques avant/après. Deuxième passage déjà à jour,
  grub.cfg identique. Journal `.shots/grub-horizon/deploy-rescue.log`. Pas de paquet ni de redémarrage de l'hôte.
- Reste : vérifier le rendu au prochain démarrage manuel et démarrer les secours sur matériel réel. Publication Git toujours
  en attente de l'autorisation demandée après le refus automatique initial ; aucune nouvelle tentative.

### Installateur — authentification Horizon cohérente avec sudo

- Après relance d'install.sh, l'utilisateur signale une fenêtre polkit malgré l'authentification sudo précédente.
  Cause : les trois chemins Horizon (installation travail, passage en jeux, retrait global) lançaient l'outil directement,
  qui s'élevait avec pkexec. Un petit point d'appel commun passe maintenant par sudo ; le cache du terminal est réutilisé.
  Le mode simulation appelle seulement l'outil avec --dry-run ; son lancement autonome garde polkit.
- Test-grub-horizon.py PASS : trois chemins d'appel, simulation sans sudo/polkit, refus sudo sans repli polkit, ainsi que
  les contrôles existants de regroupement et de déploiement. Toutes les commandes privilégiées de ce test sont factices.
  Contre-épreuve sur install.sh avant correction : échec attendu, appel pkexec reproduit.
- Test-install.py : 0 échec (HOME et D-Bus jetables), journal `.shots/grub-horizon/test-install-sudo.log`.
  Syntaxe Bash et git diff --check OK. Correction effective au prochain lancement du script depuis ce dépôt ; aucun
  réglage système ni paquet modifié pour ce correctif.
- L'utilisateur autorise ensuite explicitement le commit et le push de l'ensemble Horizon, corrections et validation incluses.
  Cette autorisation remplace l'attente de publication mentionnée dans les entrées précédentes.

## Samba — régression réseau local de terrier corrigée (2026-11-12)

Régression signalée : le casque VR (Skybox) n'accédait plus aux partages par 10.216.41.210. Cause : jusqu'à
l'étape `samba` du jour (14 h 55), `/etc/samba/smb.conf` était la config de 2022 (écoute partout, invités
autorisés) ; celle du dépôt n'écoute que sur lo, virbr* et zt*, donc plus sur `bridge0` (réseau local filaire).
Choix utilisateur : réseau local rétabli **avec mot de passe** (pas d'invité ; les usershares créés avec
`guest_ok=y` demandent désormais le compte Samba).

- `dotfiles/samba/smb.conf` inclut `/etc/samba/smb.host.conf` (absent = rien de plus) ; `dotfiles/samba/hosts/terrier.conf`
  ajoute `bridge0`. `system-setup.sh samba` installe le fichier de la machine, valide la config combinée avec `testparm`,
  redémarre smb s'il change ; le retrait le supprime.
- Validations : test-samba.py PASS (fichier machine présent/absent, invalide refusé, idempotence, retrait),
  test-install.py 0 échec. Appliqué par pkexec : 445 écoute sur 192.0.2.12, 192.0.2.10 (ZeroTier),
  192.0.2.13, 127.0.0.1 ; anonyme sur 192.0.2.12 : `NT_STATUS_ACCESS_DENIED`.
- **À tester à la main** : Skybox → 192.0.2.12, compte `utilisateur` + mot de passe Samba ; en cas d'échec,
  `/var/log/samba/log.<IP du casque>`.
- Constaté, non modifié : usershares `Epoxidation` et `Dl_2` pointent vers des dossiers absents.

### Horizon — ordre demandé et bouton Restart

- Retour utilisateur sur le menu réel : imposer standard, LTS, Advanced options, UEFI Firmware Settings, Restart.
  Le module trie les objets natifs après regroupement des secours et garde le défaut par identifiant ; les entrées
  supplémentaires restent accessibles à la suite. Action native reboot ajoutée si Restart manque, réutilisée si elle existe.
- Module recompilé (GRUB 2.16 et Gnulib épinglés, empreintes vérifiées), manifeste actualisé. Test-grub-horizon.py PASS ;
  syntaxe Python et git diff --check OK. VM réelle en 800×600 et 1920×1200 : entrées inversées, Restart absent/préexistant,
  cinq titres dans l'ordre exact, pas de doublon, défaut numérique/par ID/imbriqué conservé, sous-menu utilisable.
  Sélection de Restart : véritable RESET de la VM confirmé par QMP ; hôte non redémarré. Détails : rapport de validation.
- Déploiement tenté via polkit : fenêtre fermée (« Request dismissed »), pas de modification système. L'utilisateur est
  invité à choisir une nouvelle demande polkit ou une relance d'install.sh dans son terminal.
- L'utilisateur choisit explicitement une nouvelle demande polkit : déploiement réussi. Ordre des identifiants et module
  installé vérifiés, grub-script-check PASS, dix fichiers de démarrage et commandes identiques avant/après ; deuxième
  passage déjà à jour et grub.cfg inchangé. Journal `.shots/grub-horizon/deploy-order.log`. Bureau réel vivant.
  Reste : inspection visuelle du menu physique au prochain redémarrage manuel (aucun redémarrage de l'hôte déclenché).

## GRUB Horizon — saturation TPM (2026-11-12 → 2026-11-13)

- Diagnostic : disques disponibles ; journal TPM firmware rempli pendant Horizon.
  Travail sur copie isolée ; aucun changement du démarrage du laptop.
- Préparation native des ressources, cache privé au module, fontes chargées une fois
  après succès ; deux appels légers au sélecteur préservent le précontrôle et le centrage
  final. Les pilules utilisent trois tranches natives W/C/E au lieu de neuf, avec le
  même rendu (comparaison pixel identique en 1920×1200). Anciennes tranches retirées,
  inventaire exact contrôlé à la réinstallation ; contre-épreuve du résidu reproduite.
- Trois revues indépendantes terminées, corrections revérifiées : contrôles de présence
  natifs sans mesure inutile, rejet NUL, aperçu conforme au générateur, analyse TPM
  structurée, nettoyage borné des processus. Références et résultats détaillés dans
  docs/GRUB-HORIZON-VALIDATION.md.
- Tests Horizon, analyseur et installation (0 échec), matrice réelle 1920×1200,
  2560×1440, 3440×1440 et 3840×2160, pannes de ressources et repli : passent.
- VM UKI chiffrée + swtpm SHA-256, surcharge ~40 Kio avant Horizon ; vrais secours
  générés dans l'overlay, empreintes des UKI normales conservées. Témoin 65 372 octets ;
  première correction avant optimisation des pilules 52 424 octets avec mesures complètes.
- Validation finale : normal LTS **52 235 octets**, stress standard **60 676 octets**
  (3 allers-retours, 100 touches, 60 s). Mesures UKI/SMBIOS présentes, bootctl
  Measured UKI/OS=yes ; 2 lectures du sélecteur, fontes 1× chacune. Rollback réel
  après génération en échec (code 99), idempotence et double retrait : vérifiés.
  Vrai secours LTS démarré depuis une sélection mémorisée dans Advanced options :
  invite texte, déverrouillage et stub ~rescue confirmés ; UKI normales inchangées.
  Bancs arrêtés. Déploiement laptop séparé après validation ; essai physique à faire.

## Validation réelle TPM et erreurs de démarrage (2026-11-13)

- Après installation du correctif Horizon et redémarrage par l'utilisateur : journal
  TPM **51 951 octets**, soit **13 585 octets de marge** ; SMBIOS types 1/2/11,
  noyau et initramfs mesurés, quatre fontes lues une fois ; Measured UKI/OS=yes.
  Aucun service en échec et bureau vivant (PID 1937).
- Erreur libvirt : `dmidecode` 3.7-1 installé depuis extra après accord explicite.
  Ajout à deps/apps.txt pour les prochaines installations. Libvirtd redémarré après
  vérification d'absence de VM en cours ; requête sysinfo désormais réussie. Aucun
  identifiant matériel ni contenu DMI publié dans le dépôt.
- Erreurs logind : `~` n'appartient pas aux noms BLS autorisés. Nouveaux secours
  `.bak.efi`, même ordre filevercmp (normale puis secours). Migration des seuls
  presets marqués QS lors d'install.sh/Horizon : copie vérifiée par empreinte,
  presets et menu adaptés, retrait des anciens noms après validation. Destinations
  différentes refusées, rollback et reprise testés. Anciennes sélections traduites
  vers les nouveaux identifiants ; contenu UKI inchangé, aucun initramfs reconstruit.
- Tests : test-grub-rescue-names.py et test-grub-horizon.py PASS ; test-install.py
  0 échec ; syntaxe Python/Bash et git diff --check OK. VM UKI jetable : avertissement
  reproduit avant migration, disparu de bootctl après ; images comparées octet par
  octet ; démarrage par l'ancien choix mémorisé confirmé vers arch-linux-lts.bak.efi.
  Les images servant à simuler les secours dans ce test sont des copies d'UKI normales.
- Application réelle via polkit réussie. Bootctl et logind reconnaissent les quatre
  images (deux normales, deux .bak), anciens noms absents, GRUB valide, deuxième
  passage déjà à jour. VM arrêtée, bureau vivant et aucun service en échec. Les
  anciens messages restent dans le journal historique. Prochain boot réel : confirmer
  le menu et la marge TPM après cette migration ; aucun redémarrage de l'hôte lancé.

## Incident noyau, contrôle LTS et restauration clavier (2026-11-13)

- Photo utilisateur : fin d'une trace de plantage du noyau vers 32 s, avec gestion
  de faute de page ; premières lignes et version du noyau de l'échec absentes.
  Cause non établie, aucun lien démontré avec Horizon. Au démarrage suivant : rapport
  firmware BERT classé fatal, potentiellement lié aussi à l'arrêt forcé ; cela ne
  prouve pas une panne matérielle. Pstore EFI désactivé, aucun rapport pstore archivé.
  Photo et traces conservées localement sous `.shots/boot-incident-2026-11-13-7503f870/`,
  dossier privé ignoré par Git ; aucune donnée brute publiée.
- Après l'appui très long sur Power, perte de l'heure et de réglages signalée par
  l'utilisateur : réinitialisation RTC plausible. Réglages clavier finalement
  restaurés et relus conformément au choix confirmé : **Never sur secteur, 30s sur
  batterie**. Le délai batterie Never appliqué temporairement a été corrigé.
  `hosts/laptop-bios.md` précise les deux valeurs et le contrôle après redémarrage ;
  BIOS `pending_reboot=1`, validation physique restante. Veille Quickshell à 300 s
  et extinction du clavier avec les écrans conservées ; aucun QML modifié.
- Démarrage réel LTS **6.18.62-1-lts**, UKI normale LTS : bureau vivant (PID 1955),
  aucun service système en échec, aucune nouvelle panique/Oops ni erreur BERT dans
  ce boot. Journal TPM **52 351 octets**, **13 185 octets libres** sur 65 536 ;
  fontes chargées une fois, marqueurs noyau/initramfs et SMBIOS présents,
  Measured UKI/OS=yes. Erreurs dmidecode et noms d'entrées invalides absentes ;
  requête DMI libvirt réussie. Ce seul boot réussi ne résout pas le plantage antérieur.
- Erreurs restantes : i915/GSC (délai de liaison dépassé, proxy lié ensuite),
  télémétrie Intel PMC (endpoint DMU absent), Wi-Fi multicast RX non pris en charge,
  socket Samba et gkr-pam au greeter. Avertissements RTKit indisponible dans l'audio,
  regulatory.db manquant et autres avertissements firmware/D-Bus encore présents.
  Aucun de ces messages n'est attribué au plantage sur la seule photo ; audit en
  lecture seule, aucune correction de pilote/service ni installation de paquet.

### Contrôle après retour au noyau standard (2026-11-13)

- Démarrage réel **7.2.15-arch1-1**, UKI normale standard : aucune nouvelle
  panique/Oops, erreur BERT ou trace pstore ; bureau vivant (PID 1942), aucun service
  système ou utilisateur en échec. Erreurs GSC/i915 et PMC observées sous LTS absentes
  de ce boot ; proxy GSC lié et pilote PMC initialisé.
- TPM **52 335 octets**, **13 201 octets libres** ; mesures noyau/initramfs et SMBIOS
  présentes, fontes chargées une fois, Measured UKI/OS=yes. Les quatre entrées UKI
  sont reconnues, erreurs de noms d'entrées et dmidecode toujours absentes.
- Clavier : **Never sur secteur, 30s sur batterie** conservés après redémarrage,
  BIOS `pending_reboot=0`. Documentation machine actualisée ; comportement physique
  toujours à vérifier par l'utilisateur.
- Messages restants : TDX non pris en charge, multicast RX Wi-Fi non pris en charge,
  socket Samba (`Invalid argument`), gkr-pam au greeter ; avertissements RTKit,
  regulatory.db, firmware et D-Bus encore présents. Samba, NetworkManager, greetd
  et libvirtd actifs.
  Lecture seule du système : aucune correction supplémentaire. Le plantage initial
  n'est pas reproduit sur ce boot, sa cause reste indéterminée.

## Dépendances audio temps réel et base Wi-Fi (2026-11-13)

- Plan demandé puis mise en œuvre autorisée : ajout de `rtkit` et `wireless-regdb`
  aux dépendances communes des profils travail/jeux ; `iw` arrive comme dépendance
  de wireless-regdb. Documentation des modules et de l'activation D-Bus native mise
  à jour. Les mécanismes existants de PipeWire et du réseau sont utilisés.
- Trois passes de vérification : résolution des paquets et présence unique dans
  `pkg_list` pour les deux profils ; revue du diff et `test-install.py` sur copie,
  HOME et D-Bus jetables (**0 échec**) ; contrôle réel des paquets, des processus et
  des images après installation. `git diff --check` OK. Journal de test local :
  `.shots/boot-deps-2026-11-13/test-install.log`.
- Installation ciblée via polkit : **rtkit 0.14-2**, **wireless-regdb 2026.09.03-1**,
  **iw 6.17-1**, tous des dépôts officiels. Trois paquets ajoutés, intégrité vérifiée
  (`pacman -Qkk` : aucun fichier altéré). RTKit chargé mais inactif avant son prochain
  appel D-Bus ; base réglementaire et signature présentes sur le système principal.
- L'ajout du firmware déclenche le hook Arch `90-mkinitcpio-install` : quatre UKI
  reconstruites avec succès, standard/LTS et leurs secours `.bak.efi`. Contrôles PE,
  empreintes des sections noyau comparées aux vmlinuz, versions et paramètres
  conformes ; initramfs lisibles, Plymouth présent seulement dans les images normales,
  GRUB valide et quatre entrées reconnues. Les pilotes Wi-Fi sont chargés après
  l'initramfs, depuis le système principal. Avertissement `qat_6xxx` déjà présent
  dans les constructions du 11 novembre, encore affiché par ce hook.
- Choix utilisateur respecté : activation et validation complète au prochain
  redémarrage manuel. Même bureau vivant (PID 1942), processus audio et NetworkManager
  inchangés (PID, invocation et date d'activation), Wi-Fi connecté, aucun service
  système ou utilisateur en échec. Aucun redémarrage de session ou du réseau lancé.
- **À contrôler après redémarrage** : threads audio de traitement en temps réel,
  accès RTKit et disparition de ses erreurs ; chargement réussi de regulatory.db,
  lecture audio et Wi-Fi fonctionnels ; réglages clavier Never/30s conservés,
  absence de nouvelle panique/BERT et marge TPM. Le plantage initial reste inexpliqué ;
  trousseau, Samba, pilotes et paramètres BIOS gardent leur état actuel.

### Validation après redémarrage — audio et Wi-Fi (2026-11-13)

- Retour sur le noyau standard **7.2.15-arch1-1** et l'UKI normale reconstruite.
  RTKit activé automatiquement par D-Bus ; threads `data-loop.0` de PipeWire,
  PipeWire-Pulse et WirePlumber en **SCHED_RR, priorité 20**. Erreurs RTKit absentes,
  sortie audio par défaut disponible et non muette ; écoute à confirmer à l'usage.
- Base `regulatory.db` et signature présentes, `iw reg get` réussi, Wi-Fi connecté ;
  erreurs de chargement de la base absentes de ce nouveau boot.
- Aucun service système ou utilisateur en échec, bureau vivant (PID 1957), aucune
  nouvelle panique/Oops, erreur BERT ou trace pstore. TPM **52 335 octets**, marge
  **13 201 octets** ; fontes chargées une fois, mesures noyau/initramfs et SMBIOS
  présentes, Measured UKI/OS=yes.
- BIOS clavier : **Never sur secteur, 30s sur batterie**, `pending_reboot=0`.
  Délais physiques à confirmer à l'usage. Messages TDX, multicast Wi-Fi et Samba
  encore présents ; le message initial gkr-pam est suivi du déverrouillage réussi
  du trousseau. Le plantage initial reste inexpliqué. Contrôles en lecture seule.

### Complément de lecture des journaux (2026-11-13)

- Trois plantages applicatifs **Spotify / SIGSEGV** à 09:15:41, 09:15:46 et 09:19:05,
  avec dépôts mémoire ; début de trace dans `pthread_mutex_lock`,
  `wl_proxy_create_wrapper` et `libEGL_mesa`. Diagnostic applicatif prioritaire ;
  origine précise non établie, aucun lien démontré avec la panique noyau antérieure.
- Avertissement udev supplémentaire après installation de wireless-regdb :
  `set-wireless-regdom` termine avec le code 1 lorsque `WIRELESS_REGDOM` n'est pas
  défini dans sa configuration facultative (dernier test du script faux). Aucun
  pays forcé, base et signature présentes, Wi-Fi connecté ; cet avertissement
  subsiste malgré la disparition de l'erreur de chargement de regulatory.db.
- Samba continue de signaler un échec d'ouverture de socket, avec écoute active
  sur les interfaces prévues. Aucun service système/utilisateur en échec ni nouvelle
  panique/Oops, erreur BERT ou GPU hang dans ce boot au contrôle. Aucune correction
  de Spotify, du script fourni par le paquet ou de Samba effectuée à ce stade.

## Spotify — essai Wayland natif (2026-11-13)

- Diagnostic précisé : les trois SIGSEGV concernent le **sous-processus GPU** avec
  backend X11 ; l'application principale reste active. Trace Wayland/EGL/CEF,
  incompatibilité d'initialisation suspectée, cause exacte non prouvée. Usage
  utilisateur : pilotage via la pastille MPRIS, fenêtre sur l'espace 9.
- Choix utilisateur : essayer Wayland natif. Configuration de spotify-launcher
  versionnée (`dotfiles/spotify/spotify-launcher.conf`) : options Wayland et
  décorations, `DISPLAY` vidé pour le client seulement, accélération conservée.
  Étape ciblée intégrée aux configs du compte dans install.sh lorsque le lanceur
  existe ; lien, sauvegarde, registre et retrait standards. Client AUR hors de ce
  réglage ; retour à X11 décrit dans deps/README.md. Aucun paquet ajouté.
- Préparation sur copie isolée et revues de configuration, installation/retour
  arrière et déploiement. Test-install.py enrichi : **0 échec**, profils jeux/travail,
  simulation sans écriture, config préexistante sauvegardée puis restaurée, création
  puis retrait, idempotence et lanceur absent. Le vrai lanceur exécutant un faux
  client confirme les options, l'URI et la portée de DISPLAY. Syntaxe Bash/Python
  et contrôle du diff conformes.
- Banc réel : Sway headless et D-Bus privés, profils vierges, aucune connexion au
  compte ni lecture audio. Contrôle XWayland puis Wayland natif, **90 s chacun** :
  fenêtres visibles, clients actifs, aucun plantage GPU enregistré. En natif :
  `app_id=spotify`, protocole `xdg_shell`. Le témoin vierge ne reproduit pas le
  plantage initial : ces essais valident le lancement natif, pas sa résolution en
  lecture authentifiée. Rapports, journal de test et captures privés dans
  `.shots/spotify-wayland-2026-11-13/`, ignorés par Git ; bancs arrêtés.
- Déploiement ciblé du lien avec l'étape validée de l'installateur, second passage
  sans changement du registre. Spotify initial (PID 1943) toujours ouvert en
  XWayland sur l'espace 9, service MPRIS présent ; bureau vivant (PID 1957), aucun
  service système ou utilisateur en échec. L'instance en cours n'est pas relancée.
- **À vérifier au prochain lancement après fermeture complète de Spotify** :
  backend Wayland, espace 9 et pastille MPRIS, lecture/pause et plusieurs changements
  de piste pendant au moins cinq minutes sans nouveau dépôt mémoire. Restaurer la
  configuration précédente si ce mode échoue ou perturbe MPRIS. Ce changement
  ne constitue pas une résolution de la panique noyau initiale.

### Validation en session réelle — Spotify Wayland (2026-11-13)

- Après relancement manuel à 09:45:44, Spotify (PID 27807) utilise Wayland natif
  (`xwayland=false`) et reste sur l'espace 9. Lecture active via MPRIS ; l'utilisateur
  confirme que lecture/pause et plusieurs changements de piste depuis la pastille
  fonctionnent normalement.
- Contrôle jusqu'à **305 s après le lancement** : même processus vivant, fenêtre
  native et lecture active, aucun nouveau dépôt mémoire Spotify depuis le lancement.
  Bureau vivant (PID 1957), aucun service système ou utilisateur en échec.
  Relevés privés dans `.shots/spotify-wayland-2026-11-13/live-validation.json`.
- Pour interpréter le journal historique : deux SIGTRAP des clients de banc
  (PID 16385 à 09:39:06 et PID 17098 à 09:40:37) coïncident avec leur arrêt en fin
  d'essai. Cause de ces SIGTRAP non établie ; ils ne concernent pas la nouvelle
  session réelle ni les trois SIGSEGV GPU initiaux. Bancs et clients de test arrêtés.
- Essai réel validé sur cette période ; l'absence durable de récidive reste à
  observer à l'usage. La cause de la panique noyau initiale reste indéterminée.

## Moniteur CPU — compteurs VM et enquête sur les jauges (2026-11-13)

- Signalement : total et jauges individuelles jugés trop faibles pendant une charge VM prolongée, température à 105 °C.
  VM arrêtée au diagnostic, 8 vCPU configurés ; configuration et état de la VM conservés.
- Défaut reproduit puis corrigé dans SystemStats, Monitor et le collecteur de processus : guest/guest_nice comptés deux fois
  alors qu’ils sont déjà inclus dans user/nice. Ancien total VM **surestimé**, dénominateur des processus trop grand donc
  processus **sous-estimés**. Ce défaut n’explique pas à lui seul les jauges individuelles signalées trop basses.
- Calcul QML partagé dans `services/CpuUsage.js`, compteurs appariés par identifiant CPU ; premiers relevés, remises à zéro
  et deltas incohérents protégés. Interfaces et apparence conservées ; total pour tous les processeurs logiques,
  processus à 100 % pour un processeur logique. Barre à 5 s, panneau à 1 s : fenêtres de moyenne distinctes.
- Tests : `test-monitor.py` **11 tests, 1 optionnel ignoré**, dont compteur VM : ancien code 1420 ticks au lieu de 1260,
  corrigé 1260. `test-cpu.py` : fixture VM 50 % sur barre, total, chaque jauge et largeur rendue ; fermeture/réouverture,
  relevés invalides, remise à zéro et changement d’identifiant. Échec sur les anciens services, succès sur les nouveaux.
  `test-gpu-qml.py` : Intel avec/sans PMU, AMD et NVIDIA passent.
- Mesures sur fenêtre complète Sway isolée : **30 s sur CPU logique 4**, jauge à 100 % ; trois cœurs simultanés
  **4, 5, 6 pendant 30 s**, trois jauges à 100 %, total **23–25 %**, cohérent avec 3/14 + activité de fond.
  Chaque relevé/rendu comparé au delta des compteurs ; maximum 59 °C (un cœur), 75 °C (trois). Ancien code aussi
  validé sur un cœur hors VM (30 s, maximum 60 °C) : aucune sous-estimation individuelle reproduite dans ce scénario.
  Essai CPU avec SMT interrompu automatiquement à **80 °C**, travailleurs arrêtés ; pas de recherche des 105 °C.
  Tests matériels facultatifs avec surveillance à 100 ms, arrêt à 80 °C, documentés dans DEVELOPMENT.
- Démarrage complet du bureau modifié sur banc : aucun nouvel avertissement QML ; avertissements d’icône NordVPN et
  de portail reproduits sur le code d’origine dans le même environnement isolé. Aucune action NordVPN effectuée.
  Captures/relevés privés : `.shots/cpu-validation/`.
- **Reste à reproduire avec l’utilisateur** : même travail prolongé dans Windows, comparaison des jauges et du total aux
  compteurs hôte pendant l’épisode. Pas de nouvelle télémétrie permanente ni de réglage thermique ajouté. Le défaut de
  comptage VM est corrigé ; la cause du symptôme individuel initial n’est pas démontrée.
- Déploiement des fichiers validés, puis relance explicite par `scripts/dev.sh` (rechargement automatique non confirmé).
  Bureau vivant après relance ; aucun avertissement de calcul CPU. Avertissements d’icône NordVPN et de focus
  textinput déjà connus. Verrou rétabli par Quickshell ; écrans rallumés par sa reprise puis remis en veille
  pour retrouver l’état initial. Aucun banc Quickshell/Sway résiduel.

## Barre — espace entre calendrier et date (2026-11-13)

- Choix utilisateur : largeur de date ajustée au texte, même si la pilule change de largeur selon le jour.
  Réserve du jour le plus long retirée : elle alignait les dates à droite et ajoutait jusqu’à 30 px de blanc après le calendrier.
  Une seule espace Inter conservée après le glyphe ; heure toujours à largeur fixe. Liste `WidthTexts.dates` devenue inutile
  supprimée ; mesures naturelles et mode compact existants conservés, charte documentée.
- Copie isolée puis comparaison des sept jours sur Sway headless : largeur naturelle de chaque date, largeur horaire inchangée,
  mode compact et restauration validés. Pilules avant : 259 px ; après : 229–258 px, dont vendredi 229 px. Aucune erreur ni
  avertissement QML de la sonde ; avertissement de portail du banc déjà connu. Capture et mesures privées :
  `.shots/calendar-spacing/comparison.png`, `measurements.json` ; sonde temporaire conservée avec les captures.
- `test-bar.py` exécuté sur code corrigé et code d’origine : même échec préexistant à 1280 px, date déjà masquée (niveau 2),
  écart entre groupes −5 px au lieu des 10 px attendus. La suite générale s’arrête sur ce cas ; pas de correction hors périmètre.
  Démarrage complet de la barre sans erreur QML ; avertissements d’icône NordVPN et de portail identiques sur les deux versions.
  Aucune action NordVPN. `git diff --check` conforme.
- Déploiement validé : rechargement automatique confirmé par le journal, même instance réelle vivante (PID 33800), sans nouvel
  avertissement QML au rechargement. Captures réelles avant/après dans `.shots/calendar-spacing/`. Bancs arrêtés.

## Connexion et verrouillage — avatar nébuleuse (2026-11-13)

- Choix utilisateur : remplacer le disque avec l’initiale sur les deux écrans, en conservant le cercle de 72 px.
  Image fournie (453 × 454 px), recadrée au centre puis réduite à 216 × 216 px ; asset embarqué via `Theme.image.avatar`,
  commun aux comptes. Découpe native `ClippingRectangle` ; initiale conservée si l’image manque ou ne se charge pas.
- Préparation sur copie isolée puis banc Sway headless : captures du vrai greeter aux échelles 1 / 1,5 / 2 / 3,
  repli sur l’initiale avec fichier temporairement absent, démarrage complet du bureau et véritable verrou Wayland du banc.
  Contrôle visuel du greeter, du verrou et du repli conforme. Aucune authentification ni action NordVPN ; commandes système
  neutralisées sur le banc. Captures et journaux privés dans `.shots/avatar-nebula/` ; bancs arrêtés.
- Journaux de démarrage comparés au code d’origine sur le même banc : mêmes avertissements de portail et d’icône NordVPN,
  même absence de PipeWire sur le bus isolé ; aucun nouvel avertissement QML avec l’image présente.
  Avertissement d’image absente attendu uniquement dans l’essai de repli. `git diff --check` conforme.
- Fichiers validés déployés dans le dépôt ; rechargement réel confirmé, même bureau vivant (PID 33800),
  aucun nouvel avertissement au rechargement, seule l’instance réelle reste active.
- **Reste système** : actualiser la copie du greeter avec `scripts/greeter-setup.sh install`, à lancer dans un terminal
  par l’utilisateur conformément à CLAUDE.md (ce script appelle sudo). Aucun fichier système ni service greetd modifié ici.
  À vérifier ensuite à la main : avatar à la prochaine connexion et au prochain verrouillage réels.

### Choix final de l’avatar — montagne (2026-11-13)

- Après aperçus seuls du personnage puis de la montagne, choix utilisateur validé : montagne sous un ciel étoilé.
  PNG fourni de 825 × 588 px, carré centré de 588 × 588 px puis réduction à 216 × 216 px ; remplacement de `assets/avatar.png`
  par le fichier exact de l’aperçu accepté. Cercle de 72 px et repli sur l’initiale conservés pour connexion et verrouillage.
- Aperçu du vrai greeter sur Sway headless isolé, contrôlé visuellement : `.shots/avatar-mountain-preview/preview.png`
  (capture complète `login.png`, journaux à côté). Aucun nouvel avertissement QML ; portail du banc déjà connu.
  Banc arrêté, aucune action NordVPN ni authentification réelle. Pas de changement de logique QML.
- Asset déployé ; Quickshell relancé avec `scripts/dev.sh` pour renouveler son cache d’image. Bureau vivant (PID 50803),
  seule instance réelle active ; avertissements d’icône NordVPN préexistants, aucune erreur signalée au démarrage.
  `git diff --check` conforme. Documentation du thème actualisée.
- **Reste système** : lancer `scripts/greeter-setup.sh install` dans un terminal (script appelant sudo, consigne CLAUDE.md)
  pour actualiser la copie système du login manager. Aucun service ou fichier système modifié ici.
  Vérifier ensuite le rendu à la prochaine connexion et au prochain verrouillage réels.

## SSH entre machines — alias bash et sshd du laptop par ZeroTier (2026-11-16)

- Alias bash du dépôt (`dotfiles/bash/qs-desktop.bash`) : `desktop` → `ssh terrier-zt`, `laptop` → `ssh laptop-zt` ;
  adresses seulement dans `~/.ssh/config` (hors dépôt). Sur terrier : bloc qs-desktop ajouté au `~/.bashrc` (sauvegarde
  `~/.bashrc.bak-2026-11-16`, `EDITOR` devient `geany -i`) et `Host laptop-zt` créé dans `~/.ssh/config`
  (192.0.2.11, seul pair ZeroTier visible, **à confirmer**).
- Décision utilisateur : sshd activé sur les machines clientes (là où `terrier-zt` est configuré), mots de passe permis,
  port 22 par ZeroTier seulement ; le desktop garde son sshd réglé à la main. Remplace la décision du 2026-11-12
  (« aucun sshd »).
- Filtrage par UFW seulement (décision utilisateur ; une première version nftables, non poussée, a été abandonnée).
  `system-setup.sh ssh-server` : UFW inactif → sauvegarde de sa config, `default deny incoming`, 22 et 445 sur `zt+`,
  `virbr+` ouvert (VM libvirt : DHCP, DNS, partages), `ufw enable` + `ufw.service` ; UFW déjà actif → règle 22 sur `zt+`
  seulement. sshd activé ensuite, jamais sans UFW. Retrait complet par `uninstall`. Appelé par l'étape SSH
  d'`install.sh` (sauf `--no-system`). `ufw` passe de `deps/optional.txt` à `deps/apps.txt` (installé, activé sur client).
- Tests : `test-ssh-server.py` (provisioning isolé, UFW et services simulés), `test-ssh-desktop.py`, `test-samba.py`,
  `test-install.py` : 0 échec.
- **À faire sur le laptop** : `git pull`, puis `./install.sh` (étape système : installe et active UFW) ; vérifier que les VM
  libvirt gardent réseau et partages ; sur le desktop, `ssh-copy-id laptop-zt`, puis `laptop` ; vérifier que le port 22
  du laptop reste fermé sur le Wi-Fi (depuis une autre machine du réseau local).

## Journal des machines clientes : la veille, pas plus (2026-11-16)

- Demande utilisateur : sur une machine cliente (là où `terrier-zt` est configuré), le journal systemd garde la veille,
  rien de plus ancien. Natif : drop-in `dotfiles/journald/60-qs-desktop-client.conf` (`Storage=persistent`,
  `MaxRetentionSec=2day`, `MaxFileSec=1h` : la veille entière jusqu'à minuit, effacement à l'heure près), installé par
  `system-setup.sh client-journal` (devenu `client-retention`, ci-dessous ; registre, `systemctl reload systemd-journald` si le fichier change), appelé par
  l'étape SSH d'`install.sh` après `ssh-server` (sauf `--no-system`). Retrait : fichier supprimé, journald relu.
- Le desktop n'est pas concerné ; son `90-debug-retention.conf` (hors dépôt, 1 jour) reste tel quel.
- Tests : `test-ssh-server.py` (cas journal ajouté), `test-ssh-desktop.py`, `test-samba.py`, `test-install.py` : 0 échec.
- **À faire sur le laptop** : `git pull`, `./install.sh` ; vérifier `systemd-analyze cat-config systemd/journald.conf`
  et, le surlendemain, `journalctl --list-boots` / `journalctl | head -1` (rien d'antérieur à la veille).

## Cache pacman des machines clientes : une version précédente (2026-11-16)

- Demande utilisateur, machines clientes seulement : hook `dotfiles/pacman/hooks/90-qs-paccache.hook`
  (`paccache -rk2` après chaque transaction : version installée + une précédente, retour arrière sans téléchargement).
  `system-setup.sh client-journal` devient `client-retention` (journal + cache), même appel depuis l'étape SSH d'`install.sh`.
  Retrait : hook supprimé. `pacman-contrib` déjà dans `arch-pacman.txt` (commentaire mis à jour).
- Terrier non concerné : son hook fait main `/etc/pacman.d/hooks/clean_package_cache.hook` (`paccache -rk 1`) reste tel quel.
- Tests : `test-ssh-server.py` (hook ajouté au cas rétention), `test-ssh-desktop.py`, `test-install.py` : 0 échec.
- **À faire sur le laptop** : après `./install.sh`, une mise à jour (`paru`) doit afficher « Keeping the installed and one
  previous version… » ; `ls /var/cache/pacman/pkg/` : au plus deux versions par paquet.

## Samba — partage `/mnt` de terrier (2026-11-18)

À ta demande : `smb://<IP ZeroTier de terrier>/mnt` donne accès aux disques de données de `/mnt` depuis le laptop.
`/mnt` appartient à root, donc pas de partage Nemo possible : partage `[mnt]` dans `dotfiles/samba/hosts/terrier.conf`
(écriture, groupe `sambashare`, compte Samba obligatoire, mêmes interfaces que le reste). L'`include` du fichier machine
passe en fin de `[global]` de `smb.conf`, pour qu'un partage qu'il déclare n'avale pas les réglages globaux suivants.
Validé par `testparm` et `test-samba.py` (PASS). À appliquer sur terrier : `scripts/system-setup.sh samba` (sudo, terminal).

## Réglages : un seul clic dans l'aperçu (2026-11-18)

À ta demande : dans l'aperçu au survol de l'engrenage, le premier clic épinglait seulement la carte, et il fallait un second clic
pour le bouton. `pinClickPasses` est supprimé (`Panel.qml`, `SettingsPanel.qml`) : comme sur les cartes du tray, le clic épingle et
atteint le bouton visé. Remplace la décision du 2026-10-26 (protection des boutons d'alimentation sans confirmation contre un clic
destiné à une fenêtre sous l'aperçu) : un clic sur verrouiller, se déconnecter, redémarrer ou éteindre agit maintenant dès l'aperçu.
- Banc Sway headless : démarrage complet sans avertissement QML. Clic non simulé (pas de `pywayland`) ; bureau réel rechargé sans erreur.
- **À vérifier à la main** : survol de l'engrenage, puis un seul clic sur un bouton (capture, profil d'énergie, bascule) → action
  immédiate.

## Batterie : « Charging » seulement pendant une vraie charge (2026-12-03)

À ta demande : sur secteur, entre les seuils 50 % et 80 % du mode Préserver, le noyau ne charge pas (`Not charging`, UPower
`PendingCharge`), mais le panneau affichait « Connected · Charging » et l'éclair. `Battery.charging` ne retient plus que
`Charging` (états et alertes : entrée « revue en boucle » ci-dessous).
- `test-battery.py` : cas « charge retenue par le seuil » ajouté, PASS. Bureau réel rechargé sans erreur ; capture
  `.shots/battery-held.png` : « Connected · Not charging », icône de niveau dans la barre et le panneau.

## Batterie : prise en badge sur secteur sans charge (2026-12-03)

À ta demande : sur secteur sans charge (seuil de préservation atteint, ou batterie pleine), l'icône montre la prise. Après plusieurs
passes (prise à côté, pointée, découpée dans la batterie, badge), retenu : glyphe de niveau décalé de 2/20 et prise `power-plug`
de Material Design en badge (2/3, en bas à droite), entaillée de 1,5/20 comme `battery-lock` (THEME.md, ARCHITECTURE.md § 7.18).
`Battery.plugged` suit `UPower.onBattery` (secteur, y compris batterie pleine). Barre, carte et réglages passent tous par
`BatteryIcon`. Dessin dans un `Canvas` : un `MultiEffect` (masque) faisait disparaître la batterie en rendu logiciel (banc pixman).
- Tests : `test-battery.py` PASS ; `test-charging.py --no-native-keyboard` : tous les contrôles passent, seul l'arrêt final sur
  avertissements échoue, comme sur le dépôt non modifié (Quickshell construit pour Qt 6.12.0, système en 6.12.1 ; portail).
  Banc Sway headless : démarrage complet sans avertissement QML. Rendu GPU, logiciel et à l'échelle 2 vérifiés hors bureau.
  Bureau réel rechargé (même PID) ; captures `.shots/battery-plug*.png`.
- Validé à la main (2026-12-03) : débrancher → glyphe de niveau seul ; mode Full charge branché → éclair pendant la charge, prise
  une fois pleine.

## Batterie : revue en boucle (2026-12-03)

À ta demande, `/code-review high` en boucle sur les fichiers de la batterie ; chaque constat reproduit par `test-battery.py` sur
l'ancien code avant correction, un commit par passe. État final (`services/Battery.qml`) :
- `plugged` = batterie présente et `!UPower.onBattery` (prise en badge ; rien sur un desktop) ; `discharging` = état `Discharging`
  (UPower 1.91 : `OnBattery` = décharge sans secteur, lu dans `up-daemon.c`), donc aussi un chargeur trop faible.
- Rouge et alertes seulement en décharge ; alertes réarmées par une vraie charge ou un niveau remonté au-dessus de 40 % (marge des
  appareils Bluetooth : recharge non vue, en veille), pas par un état passager d'UPower ; évaluées une fois l'appareil prêt
  (`ready` : pas de fausse alerte à 0 % à l'ouverture de session).
- Carte : estimation d'autonomie et libellé selon `Battery.discharging`.
- Jugés négligeables : clignotement d'icône si UPower oscille ou au branchement (reflète UPower), tracé de la prise dans le
  composant (comme `WifiIcon.qml`), `Battery.plugged` et `Charging.onBattery` (même drapeau natif), `Canvas` inactif dans les
  lignes Bluetooth. Vérifiés sans défaut : `Canvas` net à l'échelle 1,5, et redessiné au passage d'un écran 1× à 2× (banc Sway
  à deux écrans). Gardé : alerte renvoyée au débranchement après un bref branchement (ta règle « réarmée en charge »).
  Passe 5 (arrêt : plus que du négligeable) : `Unknown` persistant sur batterie écarté (UPower 1.91 le convertit en `Discharging`
  dès 0,5 W de baisse, `up-device-battery.c`) ; alerte déjà vue renvoyée après un rechargement à chaud du bureau (défaut déjà présent,
  développement seulement) ; `horizontal` avec prise, combinaison inutilisée.
- Tests : `test-battery.py` PASS (décharge, charge, charge retenue, chargeur trop faible et oscillant, batterie déclarée tard,
  recharge non vue, desktop sans batterie, badge) ; `test-charging.py` : contrôles PASS, arrêt final sur les deux avertissements
  d'environnement déjà présents (Quickshell à reconstruire pour Qt 6.12.1 ; portail).

## Calendrier : trois prochains rendez-vous (2026-12-11)

À ta demande : sous le mois de la carte du calendrier, les trois prochains rendez-vous de Thunderbird (pastille à la couleur du
calendrier dans Thunderbird, jour et heure, titre). Tes choix : tous les calendriers activés ; calendrier montré par une pastille
de couleur (exception de charte, THEME.md § 3). Rien n'est réécrit : le lecteur du calendrier de `mcp-thunderbird` (copie privée
du cache, récurrences, fuseaux) sert aussi au bureau par `python3 -m mcp_thunderbird.agenda` (commit `ebfcaa3` de ce dépôt-là,
4 tests, 460 en tout). Ici : `services/Agenda.qml` (commande relancée à chaque ouverture de la carte), clé machine `agendaCommand`
(terrier, laptop), section dans `CalendarPanel.qml`, `Theme.calendar.eventDot` (= point du panneau réseau). Entrée retirée de `BACKLOG.md`.
- Banc Sway headless : démarrage sans avertissement QML ; carte ouverte par une sonde IPC de la copie : faux agenda (titre long coupé,
  journée entière, sans couleur, HTML affiché tel quel), vrai agenda (3 rendez-vous Exchange), commande en échec (section masquée).
  Captures `.shots/agenda/`. Bureau réel rechargé sans avertissement. Commande réelle : 0,14 s.
- Sur terrier, seuls les rendez-vous Exchange (Owl) sont en cache : pour Google (gmail, jours fériés), cocher « Support hors ligne »
  dans les propriétés de ces calendriers dans Thunderbird.
- Laptop : `git pull` dans `~/mcp-thunderbird` et ici.
- **À vérifier à la main** : survol de l'horloge → rendez-vous sous le mois ; lisibilité des titres coupés (largeur du mois).

## Calendrier : jours occupés marqués (2026-12-11)

À ta demande : chaque jour qui a un rendez-vous (sur les 30 jours que lit l'agenda) est marqué dans le mois. Premier essai, un carré
vert transparent : refusé (« très moche »). Retenu : sous le numéro, un point par calendrier à sa couleur dans Thunderbird
(`Theme.calendar.dayDot` = 5 px, espacés de 2,5, à 5 px sous la ligne de base ; **à valider**), gris hors du mois, sombre sur le
vert d'aujourd'hui. `mcp_thunderbird.agenda` rend désormais tous les rendez-vous par défaut (commit dans ce dépôt-là) ; la carte en
liste trois. Jours d'un rendez-vous : du jour de début à celui de fin, journée entière incluse, fin à minuit exclue.
- Banc Sway headless sans avertissement : faux agenda (deux calendriers le même jour → deux points, journée entière, trois jours,
  fin à minuit), vrai agenda. Captures `.shots/agenda/dots-fake.png`, `dots-real.png`. Bureau réel rechargé sans avertissement.
- **À vérifier à la main** : taille et lisibilité des points sur tes écrans.

## Calendrier : rendez-vous du jour cliqué (2026-12-11)

À ta demande : par défaut, les trois prochains rendez-vous ; un clic sur un jour montre les siens (heure seule, « All day »,
« Nothing planned » s'il n'y en a pas), contour vert sur le jour choisi (`Theme.calendar.selected`, 1 px). Nouveau clic, autre mois,
titre ou fermeture : retour aux prochains. Pour les jours passés, `mcp_thunderbird.agenda` lit maintenant 30 jours avant et après
(le tri « à venir » passe dans `Agenda.upcoming`) ; les points apparaissent donc aussi sur les jours passés.
- Banc Sway headless sans avertissement, vrai agenda, jour choisi par la sonde IPC de la copie : défaut, jour à venir, jour passé,
  jour vide. Capture `.shots/agenda/sel-all.png`. Bureau réel rechargé sans avertissement.
- **À vérifier à la main** : vrai clic sur un jour (aperçu au survol puis clic, et carte déjà épinglée).

## Calendrier : couleurs de la palette (2026-12-11)

À ta demande (points et pastilles trop peu contrastés) : les couleurs choisies dans Thunderbird ne sont plus reprises (le bleu
pâle d'Exchange se confondait avec le texte). `mcp_thunderbird.agenda` donne le rang de chaque calendrier (ids triés, stable tant
que les calendriers ne changent pas), et la carte prend `Theme.calendar.calendars` = `mauve`, `peach`, `sky`, `pink` (**à valider**).
Plus d'exception de charte. Banc Sway headless sans avertissement, faux et vrai agendas : `.shots/agenda/pal-both.png`.
- Mauve refusé : cinq combinaisons rendues sur `mantle` (`.shots/agenda/palettes.png`), ton choix **D** : `teal` (Exchange),
  `peach`, `maroon`. Banc sans avertissement (`.shots/agenda/teal-real.png`), bureau réel rechargé.

## Calendrier et agenda : revue en boucle (2026-12-11)

À ta demande, revues successives jusqu'à ne plus avoir que du négligeable (`/code-review high` sur le bureau, relecture du côté
mcp-thunderbird).
- Passe 1, mcp-thunderbird (tests d'abord en échec) : `list_events` s'arrêtait à 200 rendez-vous (des jours sans point) → lecture
  complète ; un rendez-vous refusé sous une autre identité du profil (calendrier Google) restait affiché → toutes les identités
  du profil sont à toi. 462 tests.
- Passe 1, bureau : rendez-vous déjà commencé affiché à son heure de début → « Today until 23:00 », « Until 18:00 », « All day » ;
  liste « prochains » relue chaque minute carte ouverte (plus de calcul figé à la lecture) ; JSON qui n'est pas une liste ignoré ;
  tri numérique des points ; lecture une fois par minute au plus (survols) ; aujourd'hui choisi : contour sombre en retrait dans le
  vert ; commentaire de `dayDot` corrigé ; `python-dateutil` dans `deps/optional.txt`. Banc : faux agendas (commencé hier, sur trois
  jours, fini ce matin, `null`), captures `.shots/agenda/r1-*.png`.
- Passe 2, mcp-thunderbird (sous-agent, tests d'abord en échec) : même invitation dans deux calendriers, invité sous deux
  identités, profil sans compte Owl, calendrier local et calendrier décoché, copie laissée sur SIGTERM (détail dans son
  `PROGRESS.md`) ; sortie `{from, to, events}`. 466 tests.
- Passe 2, bureau : un jour hors des jours lus (ou sans agenda) n'est plus cliquable (« Nothing planned » trompeur) ; horloge
  à la minute toujours active (liste juste dès la réouverture) ; lecture ratée : rendez-vous précédents gardés, nouvel essai au
  survol suivant ; points espacés d'un entier (`dayDotSpacing`, `selectedInset` dans `Theme.calendar`) ; commentaires.
  Laissé (négligeable) : événement sans `calendar` (seul un ancien mcp-thunderbird le ferait, et son format est désormais refusé).
  Banc : fenêtre lue (`covers`), échec simulé (carte identique), `.shots/agenda/r2-*.png`.
- Passe 3, bureau : plus que des détails, aucun bug à l'usage → **arrêt de la série côté bureau**. Corrigés quand même (une ou
  deux lignes) : échecs aussi limités à une lecture par minute ; lecture arrêtée au bout de 30 s (`timeout`) ; jours marqués
  bornés aux jours lus (rendez-vous de plusieurs années) ; `calendars` en `list<color>`. Laissés (négligeables) : liste recalculée
  chaque minute carte fermée (trois lignes au plus) ; rendez-vous gardés indéfiniment si Thunderbird disparaît ; libellés anglais
  (« Today »…) à côté des jours dans la langue du système (anglais ici) ; horloge système qui recule. Banc : `.shots/agenda/r3.png`.
- Passe 3, mcp-thunderbird : une régression de la passe 2 (réponse sous deux adresses) corrigée, détails. Passe 4 : plus rien
  d'important, **série arrêtée** (détail dans son `PROGRESS.md`). 470 tests.
