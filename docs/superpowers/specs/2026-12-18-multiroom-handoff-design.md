# Bascule automatique AirPlay ↔ Multiroom ↔ local (Spotify Connect) — conception

Date : 2026-12-18.

## Intention et pourquoi

Aujourd'hui, AirPlay (`shairport-sync`) diffuse toujours vers `SnapcastMultiroom` (Bureau + Salon) quelle que soit la sortie active du poste : on peut donc entendre la musique dans le bureau et le salon alors que la barre affiche `SMSL` (ou le casque), et cliquer `SMSL` sur le poste ne coupe pas AirPlay ni ne reprend la lecture Spotify en local.

L'objectif est un comportement cohérent dans les deux sens entre le téléphone (iPhone AirPlay) et le poste (sortie locale ou Multiroom), sans démon externe ni règle spécifique à une machine.

## Objectifs, hors périmètre, anti-objectifs

- **Objectifs** :
  1. **AirPlay démarre depuis l'iPhone** (`ShairportSync` passe en lecture) → la sortie par défaut du poste bascule automatiquement sur **Multiroom** (`SnapcastMultiroom`), que le poste soit sur enceintes (`SMSL`) ou sur casque (`Razer`).
  2. **L'utilisateur bascule la sortie du poste de `Multiroom` vers une sortie locale (`SMSL`, casque, etc.)** alors qu'AirPlay est actif → la session AirPlay est coupée immédiatement (`timeout 5s systemctl --user restart shairport-sync`, donc le Salon s'arrête aussitôt sans déclencher le `SIGSEGV` amont de `DropSession` dans `shairport-sync 5.0.4`) ; **si** l'appli Spotify est ouverte sur le poste **et** que Spotify était la source en cours de lecture sur un autre appareil (iPhone), la lecture est transférée automatiquement vers le Spotify local via l'API Web Spotify (`PUT /v1/me/player`, `play: true`), qui joue alors sur la sortie locale choisie.
  3. **L'utilisateur bascule la sortie du poste d'une sortie locale vers `Multiroom`** → déjà natif via PipeWire/WirePlumber (le flux Spotify local passe sur `SnapcastMultiroom`, Bureau + Salon jouent en même temps).
  4. **L'utilisateur relance AirPlay depuis l'iPhone** → retour au cas 1, le poste rebascule sur `Multiroom` ; si iOS a mis Spotify en pause lors de la reprise depuis le Spotify local (`org.gnome.ShairportSync.Active == true`, `is_playing == false` sur un appareil distant), `MultiroomHandoff` relance automatiquement la lecture (`PUT /v1/me/player/play?device_id=…`) sans jamais relancer une pause manuelle.
- **Hors périmètre** : aucun nouvel élément d'interface ni nouveau jeton dans `config/Theme.qml` ; pas de transfert pour d'autres applis que Spotify ; pas de configuration serveur Snapcast/AirPlay dans Git (hors documentation).
- **Anti-objectifs** :
  - **Ne jamais ouvrir Spotify** s'il est fermé au moment où l'utilisateur choisit une sortie locale (il veut simplement couper le multiroom et ramener le son sur le poste).
  - **Ne jamais lancer Spotify** si AirPlay diffusait une autre source (YouTube, podcast, Apple Music…) même si Spotify est ouvert en pause sur le poste.
  - **Ne jamais reboucler** vers `Multiroom` pendant l'arrêt d'AirPlay qui suit un choix utilisateur.
  - **Aucune hypothèse machine en dur** (aucun nom d'hôte, de DAC ou d'identifiant Spotify dans le dépôt).

## Contraintes

- Natif Quickshell d'abord (`services/Audio.qml`, `Quickshell.Services.Mpris`, `XMLHttpRequest`, `busctl` uniquement pour `org.gnome.ShairportSync.DropSession` qui n'existe pas en MPRIS), zéro démon permanent, zéro paquet supplémentaire (`deps/` : Python stdlib uniquement pour le script d'autorisation ponctuel).
- Identifiants OAuth Spotify strictement hors Git dans `~/.config/qs-desktop.local/spotify.json` (`0700`/`0600`), jamais modifiés par les tests ; le jeton d'accès reste en mémoire et toute rotation de `refresh_token` PKCE est persistée dans un répertoire privé `0700` (jamais lisible par les autres utilisateurs, jamais journalisé).
- Totalement inactif sur une machine sans `Snapcast` / `ShairportSync` (ex. laptop hors réseau) et isolé sous `QS_TEST=1` (sauf variables de banc dédiées).
- Compte Spotify Premium + application développeur personnelle (mode Development, PKCE sans client secret, URI de redirection `http://127.0.0.1:8888/callback`).

## Approches envisagées

1. **Service natif dans Quickshell (`services/MultiroomHandoff.qml`) + script ponctuel PKCE (`scripts/spotify-auth.py`)** *(retenue)* : s'appuie directement sur les singletons `Audio` et `Mpris` déjà chargés par `shell.qml`, utilise `XMLHttpRequest` natif (comme `services/Snapcast.qml`) pour l'API Spotify et `busctl --user call` pour `DropSession`. Zéro démon supplémentaire, aucune course entre processus séparés, testable sur banc isolé (faux bus D-Bus + faux serveur HTTP Spotify).
2. **Hooks `shairport-sync` + démon externe surveillant PipeWire** *(écartée)* : ajoute un processus permanent, duplique l'état déjà suivi par Quickshell et complique la coordination avec les changements de sortie du panneau audio.

## Décisions actées

- **Approche 1** retenue.
- **Casque inclus** : comportement identique pour toute sortie locale (DAC SMSL, casque Razer…) — AirPlay bascule le poste en `Multiroom`, quitter `Multiroom` pour n'importe quelle sortie locale coupe AirPlay.
- **Spotify fermé** : ne pas lancer Spotify ; couper AirPlay uniquement.
- **Détection de la source Spotify avant transfert** : le transfert API Spotify n'est tenté que si (a) `org.mpris.MediaPlayer2.spotify` est présent, (b) des identifiants Spotify existent, et (c) `GET /v1/me/player` confirme qu'une lecture Spotify est active (`is_playing: true`) sur un autre appareil (ou, en repli cohérent avant la coupure, qu'elle correspond à la session AirPlay en cours). Sinon, seul `DropSession` est exécuté.
- **Nom de l'appareil cible Spotify** : `device_name` optionnel dans `~/.config/qs-desktop.local/spotify.json`, par défaut `Settings.hostname` (comparaison insensible à la casse sur `GET /v1/me/player/devices`).
- **Dégradation propre** : si l'API Spotify est indisponible, non configurée, ou si l'appareil local n'apparaît pas dans `devices`, `DropSession` coupe quand même AirPlay proprement sans erreur bloquante.

## Laissé à l'implémentation

- Détail des gardes anti-boucle (fenêtre d'ignorance après `DropSession` pour éviter qu'un soubresaut `Playing` de `ShairportSync` ne ramène sur `Multiroom`, gestion du rechargement à chaud de Quickshell, annulation/timeout des requêtes HTTP Spotify).
- Persistance sécurisée d'un éventuel `refresh_token` rotatif PKCE (`0700`/`0600`) sans modifier `~/.config/qs-desktop.local/spotify.json` (seeding si `client_id` ou `created_at` change).
- Enregistrement dans `shell.qml` (`background`), script d'authentification `scripts/spotify-auth.py`, banc isolé `scripts/test-multiroom-handoff.py`, et mise à jour de `docs/ARCHITECTURE.md` et `PROGRESS.md`.
