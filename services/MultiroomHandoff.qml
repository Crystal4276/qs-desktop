pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.Mpris
import Quickshell.Services.Pipewire
import qs.config

// Coordination automatique AirPlay ↔ Multiroom ↔ sortie locale (+ transfert Spotify Connect via services/SpotifyClient.qml).
// Inactif hors présence d'un sink Snapcast et isolé sous `QS_TEST=1` (sauf `QS_HANDOFF_TEST=1` pour le banc).
Singleton {
    id: root

    // Surcharges d'environnement réservées strictement au banc de test isolé (jamais lues en production).
    readonly property bool _testMode: Quickshell.env("QS_TEST") !== "" && Quickshell.env("QS_HANDOFF_TEST") === "1"
    readonly property bool enabled: !Quickshell.env("QS_TEST") || _testMode

    readonly property string configPath: _testMode && Quickshell.env("QS_SPOTIFY_CONFIG") !== ""
        ? Quickshell.env("QS_SPOTIFY_CONFIG")
        : `${Quickshell.env("HOME")}/.config/qs-desktop.local/spotify.json`
    readonly property string tokenStatePath: _testMode && Quickshell.env("QS_SPOTIFY_STATE") !== ""
        ? Quickshell.env("QS_SPOTIFY_STATE")
        : `${Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")}/qs-desktop/spotify-token.json`
    readonly property string accountsUrl: spotify.effectiveAccountsUrl
    readonly property string apiBaseUrl: spotify.effectiveApiBaseUrl
    readonly property int dropCooldownMs: _testMode && Number(Quickshell.env("QS_HANDOFF_COOLDOWN_MS")) > 0
        ? Math.max(100, Number(Quickshell.env("QS_HANDOFF_COOLDOWN_MS"))) : 1500
    readonly property int httpTimeoutMs: _testMode && Number(Quickshell.env("QS_HANDOFF_TIMEOUT_MS")) > 0
        ? Math.max(500, Number(Quickshell.env("QS_HANDOFF_TIMEOUT_MS"))) : 5000
    readonly property int resumeDelayMs: _testMode && Number(Quickshell.env("QS_HANDOFF_RESUME_MS")) > 0
        ? Math.max(50, Number(Quickshell.env("QS_HANDOFF_RESUME_MS"))) : 800
    readonly property int fastResumeMs: Math.min(resumeDelayMs, _testMode ? 50 : 150)
    readonly property int localConfirmMs: _testMode && Number(Quickshell.env("QS_HANDOFF_CONFIRM_MS")) > 0
        ? Math.max(20, Number(Quickshell.env("QS_HANDOFF_CONFIRM_MS"))) : 1500
    readonly property int airplayReleaseMs: _testMode && Number(Quickshell.env("QS_HANDOFF_RELEASE_MS")) > 0
        ? Math.max(100, Number(Quickshell.env("QS_HANDOFF_RELEASE_MS"))) : 12000
    readonly property int skipGraceMs: _testMode && Number(Quickshell.env("QS_HANDOFF_GRACE_MS")) > 0
        ? Math.max(50, Number(Quickshell.env("QS_HANDOFF_GRACE_MS"))) : 5000

    SpotifyClient {
        id: spotify
        enabled: root.enabled
        allowLoopbackHttp: root._testMode
        configPath: root.configPath
        tokenStatePath: root.tokenStatePath
        accountsUrl: root._testMode && Quickshell.env("QS_SPOTIFY_ACCOUNTS_URL") !== ""
            ? Quickshell.env("QS_SPOTIFY_ACCOUNTS_URL")
            : defaultAccountsUrl
        apiBaseUrl: root._testMode && Quickshell.env("QS_SPOTIFY_API_URL") !== ""
            ? Quickshell.env("QS_SPOTIFY_API_URL")
            : defaultApiBaseUrl
        timeoutMs: root.httpTimeoutMs
    }

    function isMultiroomSink(node: PwNode): bool {
        return node?.properties?.["application.name"] === "Snapcast";
    }

    // Recherche à la demande du sink Snapcast local (exclut les tunnels distants `snapcast.url`).
    function _findMultiroomSink(): PwNode {
        const sinks = Audio.sinks ?? [];
        return sinks.find(s => isMultiroomSink(s) && !s?.properties?.["snapcast.url"]) ?? null;
    }

    // État conservé et actualisé via `Connections` (jamais de liaison directe sur objets natifs PipeWire/MPRIS,
    // évite `Unable to assign [undefined]` au démontage d'un rechargement à chaud sous Quickshell 0.3.2).
    property bool multiroomActive: false
    property bool _hasMultiroomSink: false
    readonly property bool canControlAirplay: enabled && _hasMultiroomSink
    property MprisPlayer _shairportPlayer: null
    property MprisPlayer _spotifyPlayer: null
    property bool spotifyOpen: false
    property bool spotifyPlaying: false
    property int shairportState: MprisPlaybackState.Stopped
    property bool airplayActive: false
    property bool airplayPlaying: false

    readonly property bool configured: spotify.configured
    readonly property string deviceName: spotify.deviceNameOverride || Settings.hostname

    property bool busy: false
    property string _busyKind: ""
    property string _controlAction: ""
    property var _controlQueue: []
    // Tolérance courte après changement de piste réussi (`next`/`previous`) : compense le retard (~2 s) des métadonnées
    // AirPlay 2 uniquement sur le même appareil distant et tant que le titre AirPlay reste un titre pré-saut connu.
    property string _skipGraceDeviceId: ""
    property var _skipGraceTitles: []
    property double _skipGraceMs: 0
    property string lastAction: ""
    property string lastError: ""

    property bool _sinkInitialized: false
    property bool _prevSinkIsMultiroom: false
    property bool _prevAirplayActive: false
    property bool _prevAirplayPlaying: false
    property bool _prevSpotifyPlaying: false
    // Propriété de la lecture : distingue Spotify réellement local de la recopie MPRIS d'une session AirPlay distante.
    property bool _airplayOwned: false
    property bool _localSpotifyActive: false
    property double _localSpotifyLastMs: 0
    property double _lastAirplayActiveMs: 0
    property string _lastAirplayTitle: ""
    property bool _settlingStartup: true
    property int _activeCheckOp: 0
    property int _resumeRetriesLeft: 0

    // Ignore la découverte initiale asynchrone d'un `ShairportSync` déjà en lecture au démarrage / rechargement à chaud.
    Timer {
        id: startupSettle
        interval: root._testMode ? 150 : 1000
        repeat: false
        running: true
        onTriggered: {
            root._settlingStartup = false;
            if (root.spotifyPlaying && !root.airplayActive && !root._airplayOwned && !root._localSpotifyActive)
                localSpotifyConfirmTimer.restart();
        }
    }

    // Confirme qu'une lecture Spotify sans AirPlay est bien locale (évite un faux positif si Spotify Connect
    // reflète `Playing` quelques millisecondes avant `ShairportSync` lors d'une reprise iPhone).
    Timer {
        id: localSpotifyConfirmTimer
        interval: root.localConfirmMs
        repeat: false
        onTriggered: {
            if (root.spotifyPlaying && !root.airplayActive && !root._airplayOwned) {
                root._localSpotifyActive = true;
                root._lastAirplayTitle = "";
            }
        }
    }

    // Libère la propriété AirPlay une fois `active_state_timeout` (10 s) écoulé après l'arrêt d'AirPlay.
    Timer {
        id: airplayReleaseTimer
        interval: root.airplayReleaseMs
        repeat: false
        onTriggered: {
            if (root.airplayActive)
                return;
            if (root._busyKind === "airplay" || root._busyKind === "control" || airplayResumeTimer.running || activeCheckProc.running) {
                restart();
                return;
            }
            root._airplayOwned = false;
            root._lastAirplayTitle = "";
            root._clearSkipGrace();
            if (root.spotifyPlaying && !root._localSpotifyActive)
                localSpotifyConfirmTimer.restart();
        }
    }

    function _scheduleAirplayResume(delayMs: int): void {
        airplayResumeTimer.interval = delayMs;
        airplayResumeTimer.restart();
    }

    function _ensureAirplayRelease(): void {
        if (_airplayOwned && !airplayActive && !airplayReleaseTimer.running
                && _busyKind !== "airplay" && _busyKind !== "control" && !airplayResumeTimer.running
                && (!activeCheckProc.running || !spotify.isCurrent(_activeCheckOp))) {
            airplayReleaseTimer.restart();
        }
    }

    function _clearSkipGrace(): void {
        _skipGraceDeviceId = "";
        _skipGraceTitles = [];
        _skipGraceMs = 0;
    }

    function _normalizeAirplayTitle(raw: string): string {
        const t = String(raw ?? "").split(" • ")[0].trim().toLowerCase();
        return t === "not available" ? "" : t;
    }

    function _currentAirplayTitle(): string {
        const live = _normalizeAirplayTitle(_shairportPlayer?.trackTitle ?? "");
        if (live !== "")
            return live;
        const apAge = _lastAirplayActiveMs > 0 ? Date.now() - _lastAirplayActiveMs : -1;
        const recentAp = airplayActive || (apAge >= 0 && apAge <= 15000);
        return recentAp ? _normalizeAirplayTitle(_lastAirplayTitle) : "";
    }

    function _titlesMatch(apTitle: string, spTitleRaw: string): bool {
        const spTitle = String(spTitleRaw ?? "").trim().toLowerCase();
        if (apTitle === "" || spTitle === "")
            return true;
        return apTitle === spTitle
            || (apTitle.length >= 4 && spTitle.length >= 4 && (apTitle.includes(spTitle) || spTitle.includes(apTitle)));
    }

    function _airplayTitleMismatch(spTitleRaw: string): bool {
        return !_titlesMatch(_currentAirplayTitle(), spTitleRaw);
    }

    function _observeAirplayTitle(raw: string): void {
        const t = String(raw ?? "").trim();
        if (t === "")
            return;
        _lastAirplayTitle = t;
        const norm = _normalizeAirplayTitle(t);
        if (_skipGraceMs > 0 && norm !== "" && !_skipGraceTitles.some(prev => _titlesMatch(norm, prev)))
            _clearSkipGrace();
    }

    // Ouvre ou prolonge la tolérance uniquement après un changement de piste (`next`/`previous`) réussi.
    // Associe l'appareil distant et les titres connus avant le saut (titre AirPlay courant et titre Spotify précédent pour
    // tolérer les doubles sauts rapides avec mise à jour intermédiaire retardée).
    function _recordSkipGrace(deviceId: string, preAirplayTitle: string, preSpotifyTitle: string): void {
        if (deviceId === "") {
            _clearSkipGrace();
            return;
        }
        const now = Date.now();
        const stillValid = _skipGraceDeviceId === deviceId && _skipGraceMs > 0 && (now - _skipGraceMs) <= skipGraceMs;
        const titles = stillValid ? _skipGraceTitles.slice() : [];
        for (const candidate of [preAirplayTitle, _normalizeAirplayTitle(preSpotifyTitle)]) {
            if (candidate !== "" && !titles.includes(candidate))
                titles.push(candidate);
        }
        _skipGraceDeviceId = deviceId;
        _skipGraceTitles = titles.slice(-4);
        _skipGraceMs = now;
    }

    // Vrai uniquement si une tolérance de changement de piste est encore active pour cet appareil ET si le titre AirPlay
    // courant reste compatible (vide ou encore égal à un titre pré-saut connu). Si le contenu AirPlay a basculé vers un
    // titre incompatible (ex. vidéo) ou que l'appareil diffère, la tolérance est annulée immédiatement.
    function _canUseSkipGrace(deviceId: string): bool {
        if (_skipGraceMs <= 0)
            return false;
        const age = Date.now() - _skipGraceMs;
        if (age < 0 || age > skipGraceMs || deviceId === "" || deviceId !== _skipGraceDeviceId) {
            _clearSkipGrace();
            return false;
        }
        const curAp = _currentAirplayTitle();
        if (curAp === "")
            return true;
        if (_skipGraceTitles.some(t => _titlesMatch(curAp, t)))
            return true;
        _clearSkipGrace();
        return false;
    }

    function _refreshSinks(): void {
        const hasMulti = Pipewire.ready && _findMultiroomSink() !== null;
        if (_hasMultiroomSink !== hasMulti)
            _hasMultiroomSink = hasMulti;
        const sink = Audio.sink;
        const sinkReady = Pipewire.ready && sink !== null && sink !== undefined && sink.ready === true;
        const nowMulti = sinkReady && isMultiroomSink(sink);
        if (multiroomActive !== nowMulti)
            multiroomActive = nowMulti;
        if (!_sinkInitialized) {
            if (!sinkReady)
                return;
            _prevSinkIsMultiroom = nowMulti;
            _sinkInitialized = true;
            return;
        }
        // Un même nœud peut finir son hydratation (`ready` faux → vrai) : mettre à jour l'état sans faux déclenchement.
        if (!sinkReady)
            return;
        const wasMulti = _prevSinkIsMultiroom;
        if (wasMulti === nowMulti)
            return;
        _prevSinkIsMultiroom = nowMulti;
        if (!enabled)
            return;
        if (nowMulti) {
            if (_busyKind === "local" || _dropPending) {
                _abortHandoff();
                lastAction = "cancelled";
            }
            if (airplayActive) {
                airplayReleaseTimer.stop();
                _airplayOwned = true;
            }
            return;
        }
        if (wasMulti) {
            _clearSkipGrace();
            if (_busyKind === "airplay" || _busyKind === "control" || airplayResumeTimer.running || activeCheckProc.running)
                _abortHandoff();
            if (airplayActive) {
                dropCooldown.restart();
                _startLocalHandoff();
            } else {
                const hadAirplay = _airplayOwned;
                airplayReleaseTimer.stop();
                _airplayOwned = false;
                _lastAirplayTitle = "";
                if (hadAirplay && _shairportPlayer !== null)
                    _dropAirplay(null);
            }
        }
    }

    function _refreshPlayers(): void {
        const list = Mpris.players?.values ?? [];
        const sps = list.find(p => p && p.dbusName === "org.mpris.MediaPlayer2.ShairportSync") ?? null;
        const sp = list.find(p => p && (p.dbusName === "org.mpris.MediaPlayer2.spotify"
            || p.dbusName.startsWith("org.mpris.MediaPlayer2.spotify."))) ?? null;
        const spOpen = sp !== null;
        const spPlaying = sp ? sp.playbackState === MprisPlaybackState.Playing : false;
        if (_spotifyPlayer !== sp)
            _spotifyPlayer = sp;
        if (spotifyOpen !== spOpen) {
            spotifyOpen = spOpen;
            if (spOpen && enabled && !configured)
                spotify.refreshConfig();
        }
        const wasSpPlaying = _prevSpotifyPlaying;
        if (spotifyPlaying !== spPlaying)
            spotifyPlaying = spPlaying;
        _prevSpotifyPlaying = spPlaying;
        if (!wasSpPlaying && spPlaying) {
            if (_busyKind !== "local" && (_busyKind === "airplay" || airplayResumeTimer.running || activeCheckProc.running))
                _abortHandoff();
        }

        if (_shairportPlayer !== sps) {
            _shairportPlayer = sps;
            _clearSkipGrace();
        }
        const st = sps ? sps.playbackState : MprisPlaybackState.Stopped;
        const active = st !== MprisPlaybackState.Stopped;
        const playing = st === MprisPlaybackState.Playing;
        if (shairportState !== st)
            shairportState = st;
        const wasActive = _prevAirplayActive;
        if (airplayActive !== active)
            airplayActive = active;
        _prevAirplayActive = active;
        const wasPlaying = _prevAirplayPlaying;
        if (airplayPlaying !== playing)
            airplayPlaying = playing;
        _prevAirplayPlaying = playing;

        if (active || wasActive)
            _lastAirplayActiveMs = Date.now();
        const curApTitle = String(sps?.trackTitle ?? "").trim();
        if (curApTitle !== "")
            _observeAirplayTitle(curApTitle);
        else if (!wasActive && active)
            _lastAirplayTitle = "";
        if ((!wasActive && active) || (wasActive && !active))
            _clearSkipGrace();

        const wasAirplayOwned = _airplayOwned;
        const wasLocalSpotify = _localSpotifyActive;
        if (active) {
            airplayReleaseTimer.stop();
            localSpotifyConfirmTimer.stop();
            _airplayOwned = true;
            _localSpotifyActive = false;
        } else if (wasActive && _airplayOwned) {
            airplayReleaseTimer.restart();
        }

        if (!spPlaying) {
            localSpotifyConfirmTimer.stop();
            if (wasLocalSpotify) {
                _localSpotifyActive = false;
                _localSpotifyLastMs = Date.now();
            }
        } else if (!active && !_airplayOwned && !_localSpotifyActive && !_settlingStartup) {
            if (!localSpotifyConfirmTimer.running)
                localSpotifyConfirmTimer.restart();
        }

        // Période de stabilisation au démarrage / rechargement à chaud : ne pas détourner la sortie sur hydratation asynchrone.
        if (_settlingStartup)
            return;

        // Reprise auto en coup unique si Spotify iOS s'est mis en pause lors du passage Spotify local → AirPlay Multiroom.
        // Spotify desktop reflète aussi la lecture distante (iPhone) sur MPRIS : on ne déclenche donc JAMAIS sur une
        // pause Spotify quand `_airplayOwned` est vrai (pause manuelle iPhone ou télécommande desktop), mais uniquement
        // quand une lecture réellement locale (`wasLocalSpotify` ou `_localSpotifyLastMs <= 6 s`) cède la place à
        // AirPlay — et le jeton local est immédiatement consommé pour empêcher toute boucle de reprise.
        if (enabled && _sinkInitialized && _findMultiroomSink() !== null && sps !== null
                && !wasAirplayOwned && _busyKind !== "local" && !dropProc.running && !dropCooldown.running) {
            const localAge = _localSpotifyLastMs > 0 ? Date.now() - _localSpotifyLastMs : -1;
            const hadLocalSpotify = wasLocalSpotify || (localAge >= 0 && localAge <= 6000);
            const airplayJustConnected = !wasActive && active && hadLocalSpotify;
            const localSpJustPaused = wasSpPlaying && !spPlaying && wasLocalSpotify && !active;
            if (airplayJustConnected || localSpJustPaused) {
                _localSpotifyActive = false;
                if (airplayJustConnected) {
                    _localSpotifyLastMs = 0;
                    _airplayOwned = true;
                }
                if (!busy) {
                    _resumeRetriesLeft = airplayJustConnected ? 3 : 2;
                    _scheduleAirplayResume(localSpJustPaused ? fastResumeMs : resumeDelayMs);
                }
            }
        }
        // Si la vérification en coup unique de l'étape 4 est déjà armée, accélère le délai dès que Spotify desktop passe en pause.
        if (wasSpPlaying && !spPlaying && airplayResumeTimer.running && airplayResumeTimer.interval > fastResumeMs)
            _scheduleAirplayResume(fastResumeMs);

        if (!enabled || !_sinkInitialized || !playing || wasPlaying || _busyKind === "local" || dropProc.running || dropCooldown.running)
            return;
        const targetSink = _findMultiroomSink();
        if (targetSink && Audio.sink !== targetSink) {
            Audio.setDefaultSink(targetSink);
            lastAction = "switch-to-multiroom";
            lastError = "";
            console.info("MultiroomHandoff: switch-to-multiroom");
        }
    }

    Component.onCompleted: {
        _refreshPlayers();
        _refreshSinks();
    }

    Connections {
        target: Pipewire
        function onReadyChanged(): void {
            root._refreshSinks();
        }
    }

    Connections {
        target: Audio
        function onSinkChanged(): void {
            root._refreshSinks();
        }
        function onSinksChanged(): void {
            root._refreshSinks();
        }
    }

    Connections {
        target: Audio.sink
        function onReadyChanged(): void {
            root._refreshSinks();
        }
    }

    // Suit aussi l'hydratation (`ready` faux → vrai) des sinks non sélectionnés (ex. `SnapcastMultiroom` créé
    // après démarrage pendant qu'une sortie locale est active) pour maintenir `canControlAirplay` à jour.
    Instantiator {
        model: ScriptModel {
            values: Audio.sinks
        }
        delegate: Scope {
            id: sinkWatch
            required property PwNode modelData

            Connections {
                target: sinkWatch.modelData
                function onReadyChanged(): void {
                    root._refreshSinks();
                }
            }
        }
    }

    Connections {
        target: Mpris.players
        function onValuesChanged(): void {
            root._refreshPlayers();
        }
    }

    Connections {
        target: root._shairportPlayer
        function onPlaybackStateChanged(): void {
            root._refreshPlayers();
        }
        function onTrackTitleChanged(): void {
            root._observeAirplayTitle(root._shairportPlayer?.trackTitle ?? "");
        }
    }

    Connections {
        target: root._spotifyPlayer
        function onPlaybackStateChanged(): void {
            root._refreshPlayers();
        }
    }

    // Fenêtre d'ignorance après arrêt AirPlay : empêche un soubresaut `Playing` de ramener la sortie sur Multiroom.
    Timer {
        id: dropCooldown
        interval: root.dropCooldownMs
        repeat: false
    }

    // Délai court avant de vérifier si une nouvelle session AirPlay est restée en pause après bascule depuis Spotify local.
    Timer {
        id: airplayResumeTimer
        interval: root.resumeDelayMs
        repeat: false
        onTriggered: {
            if (!root.enabled || root.busy || dropProc.running || dropCooldown.running
                    || root._findMultiroomSink() === null) {
                root._resumeRetriesLeft = 0;
                root._ensureAirplayRelease();
                return;
            }
            if (!activeCheckProc.running) {
                root._activeCheckOp = spotify.beginOperation();
                activeCheckProc.running = true;
            }
        }
    }

    Process {
        id: activeCheckProc
        command: [
            "busctl", "--user", "--timeout=2s", "get-property",
            "org.gnome.ShairportSync", "/org/gnome/ShairportSync",
            "org.gnome.ShairportSync", "Active"
        ]
        stdout: StdioCollector { id: activeOut }
        onExited: exitCode => {
            if (!spotify.isCurrent(root._activeCheckOp)) {
                root._ensureAirplayRelease();
                return;
            }
            root._activeCheckOp = 0;
            if (!root.enabled || root.busy || dropProc.running || dropCooldown.running
                    || root._findMultiroomSink() === null) {
                root._resumeRetriesLeft = 0;
                spotify.cancel();
                root._ensureAirplayRelease();
                return;
            }
            if (exitCode !== 0 || activeOut.text.trim() !== "b true") {
                spotify.cancel();
                if (exitCode === 0)
                    root._lastAirplayTitle = "";
                if (root._resumeRetriesLeft > 0) {
                    root._resumeRetriesLeft--;
                    root._scheduleAirplayResume(root.resumeDelayMs);
                } else {
                    root._ensureAirplayRelease();
                    console.info(`MultiroomHandoff: resume-skip (airplay-inactive exit=${exitCode})`);
                }
                return;
            }
            root._resumeAirplaySpotify();
        }
    }

    property var _dropCallbacks: []
    property bool _dropPending: false
    property var _dropPendingCallbacks: []
    // `systemctl --user restart shairport-sync` coupe proprement la session AirPlay (~0,2 s, sans le SIGSEGV de
    // `DropSession` dans shairport-sync 5.0.4). Borné à 5 s via `timeout`.
    Process {
        id: dropProc
        command: ["timeout", "5s", "systemctl", "--user", "restart", "shairport-sync"]
        onExited: exitCode => {
            dropCooldown.restart();
            airplayReleaseTimer.stop();
            root._airplayOwned = false;
            root._lastAirplayTitle = "";
            root._clearSkipGrace();
            const cbs = root._dropCallbacks.slice();
            root._dropCallbacks = [];
            if (exitCode !== 0 && root.lastAction !== "cancelled") {
                console.warn(`MultiroomHandoff: shairport-sync restart failed (exit ${exitCode})`);
                if (root.lastError === "")
                    root.lastError = `drop-exit-${exitCode}`;
            }
            for (let i = 0; i < cbs.length; i++)
                cbs[i](exitCode === 0);
            if (root._dropPending) {
                root._dropPending = false;
                root._dropCallbacks = root._dropPendingCallbacks.slice();
                root._dropPendingCallbacks = [];
                dropProc.running = true;
            }
        }
    }

    function _finishBusy(): void {
        busy = false;
        _busyKind = "";
        _controlAction = "";
        spotify.cancel();
        _ensureAirplayRelease();
    }

    function _abortHandoff(): void {
        _activeCheckOp = 0;
        _resumeRetriesLeft = 0;
        _controlQueue = [];
        airplayResumeTimer.stop();
        if (activeCheckProc.running)
            activeCheckProc.running = false;
        _dropPending = false;
        _dropCallbacks = [];
        _dropPendingCallbacks = [];
        _finishBusy();
    }

    function _dropAirplay(onDone: var): void {
        dropCooldown.restart();
        if (dropProc.running) {
            _dropPending = true;
            if (onDone)
                _dropPendingCallbacks.push(onDone);
            return;
        }
        _dropCallbacks = onDone ? [onDone] : [];
        dropProc.running = true;
    }

    function _switchToMultiroomIfNeeded(actionName: string): void {
        const targetSink = _findMultiroomSink();
        if (targetSink && Audio.sink !== targetSink) {
            Audio.setDefaultSink(targetSink);
            if (actionName !== "")
                lastAction = actionName;
        }
    }

    function _localGuard(): var {
        return { guard: () => !isMultiroomSink(Audio.sink) };
    }

    function _resumeAirplaySpotify(): void {
        const retriesLeft = _resumeRetriesLeft;
        _abortHandoff();
        _resumeRetriesLeft = retriesLeft;
        const op = spotify.beginOperation();
        _busyKind = "airplay";
        busy = true;
        // Relit `spotify.json` (parité avec `_startLocalHandoff()` après ré-authentification `os.replace()`).
        spotify.reloadConfig(op, () => {
            if (!spotify.isCurrent(op))
                return;
            if (!configured) {
                _resumeRetriesLeft = 0;
                _finishBusy();
                return;
            }
            _checkAndResumeAirplay(op);
        });
    }

    function _checkAndResumeAirplay(op: int): void {
        spotify.fetchPlayer(op, {}, res => {
            if (res.aborted) {
                _finishBusy();
                return;
            }
            if (res.tokenFailed) {
                _resumeRetriesLeft = 0;
                lastError = res.err;
                _finishBusy();
                return;
            }
            if (res.status !== 200 || !res.data) {
                _resumeRetriesLeft = 0;
                _finishBusy();
                console.info(`MultiroomHandoff: resume-skip (${res.err || ("player-http-" + res.status)})`);
                return;
            }
            const data = res.data;
            const activeName = String(data.device?.name ?? "").trim().toLowerCase();
            const activeId = String(data.device?.id ?? "").trim();
            const targetLower = deviceName.trim().toLowerCase();
            if (data.is_playing === true) {
                // Si Spotify joue déjà sur l'appareil distant ET qu'AirPlay/Spotify jouent, la reprise est confirmée :
                // couper les retries immédiatement pour ne jamais annuler une pause manuelle 1–3 s plus tard.
                const playingOnRemote = activeName !== "" && activeName !== targetLower;
                if (playingOnRemote && airplayPlaying && spotifyPlaying) {
                    _resumeRetriesLeft = 0;
                    _localSpotifyLastMs = 0;
                    _finishBusy();
                    console.info("MultiroomHandoff: resume-skip (already-playing-remote)");
                    return;
                }
                if (_resumeRetriesLeft > 0) {
                    _resumeRetriesLeft--;
                    _scheduleAirplayResume(resumeDelayMs);
                } else {
                    _localSpotifyLastMs = 0;
                    console.info("MultiroomHandoff: resume-skip (already-playing)");
                }
                _finishBusy();
                return;
            }
            if (activeName === "" || activeName === targetLower) {
                if (_resumeRetriesLeft > 0) {
                    _resumeRetriesLeft--;
                    _scheduleAirplayResume(resumeDelayMs);
                } else {
                    console.info("MultiroomHandoff: resume-skip (local-device)");
                }
                _finishBusy();
                return;
            }
            if (_airplayTitleMismatch(data.item?.name ?? "")) {
                _resumeRetriesLeft = 0;
                _localSpotifyLastMs = 0;
                _finishBusy();
                console.info("MultiroomHandoff: resume-skip (title-mismatch)");
                return;
            }
            spotify.playerAction(op, "play", activeId, {}, playRes => {
                if (playRes.aborted) {
                    _finishBusy();
                    return;
                }
                if (playRes.tokenFailed) {
                    _resumeRetriesLeft = 0;
                    lastError = playRes.err;
                    _finishBusy();
                    return;
                }
                if (playRes.status === 200 || playRes.status === 204) {
                    _resumeRetriesLeft = 0;
                    localSpotifyConfirmTimer.stop();
                    _localSpotifyActive = false;
                    _localSpotifyLastMs = 0;
                    _airplayOwned = true;
                    lastAction = "resumed-airplay";
                    lastError = "";
                    _finishBusy();
                    _switchToMultiroomIfNeeded("");
                    console.info("MultiroomHandoff: resumed-airplay");
                    return;
                }
                _resumeRetriesLeft = 0;
                lastError = playRes.err || `resume-http-${playRes.status}`;
                _finishBusy();
                console.info(`MultiroomHandoff: resume-error (${lastError})`);
            });
        });
    }

    // Contrôle média pour AirPlay 2 (`shairport-sync` annonce `CanPause=true` en MPRIS mais n'a pas de DACP sur iOS :
    // `RemoteControl.Available == false`). Pilote Spotify distant via l'API Web, et sur `pause` coupe AirPlay en repli
    // (source non-Spotify, API en erreur ou non configuré) afin que le bouton pause arrête toujours la musique.
    function controlAirplay(action: string): bool {
        if (!enabled || _findMultiroomSink() === null)
            return false;
        if (action !== "pause" && action !== "play" && action !== "next" && action !== "previous")
            return false;
        if (_busyKind === "local" || dropProc.running)
            return true;
        if (_busyKind === "control") {
            if (action === "pause") {
                if (_controlAction === "pause")
                    return true;
                _controlQueue = [];
            } else if (action === "play") {
                if (_controlAction === "play")
                    return true;
                if (_controlQueue.length < 3 && _controlQueue[_controlQueue.length - 1] !== "play")
                    _controlQueue = [..._controlQueue, "play"];
                return true;
            } else {
                if (_controlAction === "pause")
                    return true;
                if (_controlQueue.length < 3)
                    _controlQueue = [..._controlQueue, action];
                return true;
            }
        }
        _abortHandoff();
        if (action === "pause") {
            localSpotifyConfirmTimer.stop();
            _localSpotifyActive = false;
            _localSpotifyLastMs = 0;
        }
        const op = spotify.beginOperation();
        _busyKind = "control";
        _controlAction = action;
        busy = true;
        lastError = "";
        spotify.reloadConfig(op, () => {
            if (!spotify.isCurrent(op))
                return;
            if (!configured) {
                _finishAirplayControlFallback(action, "");
                return;
            }
            _executeAirplayControl(op, action);
        });
        return true;
    }

    function _finishAirplayControl(): void {
        if (_controlQueue.length > 0 && enabled && _findMultiroomSink() !== null && !dropProc.running) {
            const nextAct = _controlQueue[0];
            _controlQueue = _controlQueue.slice(1);
            const op = spotify.beginOperation();
            _controlAction = nextAct;
            if (nextAct === "pause") {
                localSpotifyConfirmTimer.stop();
                _localSpotifyActive = false;
                _localSpotifyLastMs = 0;
            }
            if (!configured) {
                _finishAirplayControlFallback(nextAct, "");
                return;
            }
            _executeAirplayControl(op, nextAct);
            return;
        }
        _controlQueue = [];
        _finishBusy();
    }

    function _finishAirplayControlFallback(action: string, errMsg: string): void {
        _controlQueue = [];
        _clearSkipGrace();
        if (action === "pause") {
            _dropAirplay(null);
            lastAction = "control-drop";
            lastError = errMsg;
            console.info("MultiroomHandoff: control-drop" + (errMsg !== "" ? ` (${errMsg})` : ""));
        } else {
            lastAction = "control-skip";
            lastError = errMsg;
            console.info(`MultiroomHandoff: control-skip (${action}${errMsg !== "" ? " " + errMsg : ""})`);
        }
        _finishBusy();
    }

    function _executeAirplayControl(op: int, action: string): void {
        spotify.fetchPlayer(op, {}, res => {
            if (res.aborted) {
                _finishBusy();
                return;
            }
            if (res.tokenFailed) {
                _finishAirplayControlFallback(action, res.err);
                return;
            }
            if (res.status === 204) {
                _finishAirplayControlFallback(action, "");
                return;
            }
            if (res.status !== 200 || !res.data) {
                _finishAirplayControlFallback(action, res.err || `player-http-${res.status}`);
                return;
            }
            const data = res.data;
            const activeName = String(data.device?.name ?? "").trim().toLowerCase();
            const activeId = String(data.device?.id ?? "").trim();
            const targetLower = deviceName.trim().toLowerCase();
            const isRemote = activeName !== "" && activeName !== targetLower;
            const spTitle = String(data.item?.name ?? "");
            const titleMismatch = _airplayTitleMismatch(spTitle);
            // Tolérance de 5 s ouverte uniquement après un changement de piste (`next`/`previous`) réussi, associée à
            // l'appareil distant et aux titres pré-saut connus (annulée si le contenu bascule vers un autre titre).
            const graceAllowed = titleMismatch && _canUseSkipGrace(activeId);
            if (!isRemote || (titleMismatch && !graceAllowed)) {
                _finishAirplayControlFallback(action, "");
                return;
            }
            if (action === "play" && data.is_playing === true) {
                _clearSkipGrace();
                lastAction = "airplay-play";
                lastError = "";
                _finishAirplayControl();
                return;
            }
            if (action !== "play" && data.is_playing !== true) {
                _finishAirplayControlFallback(action, "");
                return;
            }
            const isTrackChange = action === "next" || action === "previous";
            const preAirplayTitle = _currentAirplayTitle();
            spotify.playerAction(op, action, activeId, {}, actRes => {
                if (actRes.aborted) {
                    _finishBusy();
                    return;
                }
                if (actRes.tokenFailed) {
                    _finishAirplayControlFallback(action, actRes.err);
                    return;
                }
                if (actRes.status === 200 || actRes.status === 204) {
                    if (isTrackChange)
                        _recordSkipGrace(activeId, preAirplayTitle, spTitle);
                    else
                        _clearSkipGrace();
                    lastAction = `airplay-${action}`;
                    lastError = "";
                    console.info(`MultiroomHandoff: ${lastAction}`);
                    _finishAirplayControl();
                    return;
                }
                _finishAirplayControlFallback(action, actRes.err || `${action}-http-${actRes.status}`);
            });
        });
    }

    function _startLocalHandoff(): void {
        _abortHandoff();
        if (!spotifyOpen) {
            _dropAirplay(null);
            lastAction = "drop-only";
            lastError = "";
            return;
        }
        const op = spotify.beginOperation();
        _busyKind = "local";
        busy = true;
        lastError = "";
        // Relit `spotify.json` (création après démarrage ou remplacement atomique `os.replace()`).
        spotify.reloadConfig(op, () => {
            if (!spotify.isCurrent(op))
                return;
            if (isMultiroomSink(Audio.sink)) {
                _finishBusy();
                return;
            }
            if (!configured) {
                _dropAirplay(null);
                lastAction = "drop-only";
                _finishBusy();
                return;
            }
            _checkAndTransfer(op);
        });
    }

    function _checkAndTransfer(op: int): void {
        spotify.fetchPlayer(op, _localGuard(), res => {
            if (res.aborted) {
                _finishBusy();
                return;
            }
            if (res.tokenFailed) {
                _dropAirplay(null);
                lastAction = "drop-after-error";
                lastError = res.err;
                _finishBusy();
                return;
            }
            if (res.status === 204) {
                _dropAirplay(null);
                lastAction = "drop-non-spotify";
                _finishBusy();
                return;
            }
            if (res.status !== 200 || !res.data) {
                _dropAirplay(null);
                lastAction = "drop-after-error";
                lastError = res.err || `player-http-${res.status}`;
                _finishBusy();
                return;
            }
            const data = res.data;
            const playing = data.is_playing === true;
            const activeName = String(data.device?.name ?? "").trim().toLowerCase();
            const targetLower = deviceName.trim().toLowerCase();
            if (!playing || (activeName !== "" && activeName === targetLower) || _airplayTitleMismatch(data.item?.name ?? "")) {
                _dropAirplay(null);
                lastAction = "drop-non-spotify";
                _finishBusy();
                return;
            }
            if (!spotifyOpen || targetLower === "") {
                _dropAirplay(null);
                lastAction = "drop-only";
                _finishBusy();
                return;
            }
            // Attendre la fin de l'arrêt AirPlay avant de transférer la lecture Spotify en local.
            _dropAirplay(() => {
                if (!spotify.isCurrent(op))
                    return;
                if (isMultiroomSink(Audio.sink)) {
                    _finishBusy();
                    return;
                }
                _transferToLocalDevice(op, targetLower);
            });
        });
    }

    function _transferToLocalDevice(op: int, targetLower: string): void {
        spotify.fetchDevices(op, _localGuard(), res => {
            if (res.aborted) {
                _finishBusy();
                return;
            }
            if (res.tokenFailed) {
                lastAction = "drop-transfer-failed";
                lastError = res.err;
                _finishBusy();
                return;
            }
            if (res.status !== 200 || !res.data || !Array.isArray(res.data.devices)) {
                lastAction = "drop-transfer-failed";
                lastError = res.err || `devices-http-${res.status}`;
                _finishBusy();
                return;
            }
            const dev = res.data.devices.find(d => d && !d.is_restricted && String(d.name ?? "").trim().toLowerCase() === targetLower)
                ?? res.data.devices.find(d => d && String(d.name ?? "").trim().toLowerCase() === targetLower);
            const devId = String(dev?.id ?? "").trim();
            if (devId === "") {
                lastAction = "drop-device-missing";
                lastError = `Device not found: ${deviceName}`;
                _finishBusy();
                return;
            }
            spotify.transferPlayback(op, devId, true, _localGuard(), putRes => {
                if (putRes.aborted) {
                    _finishBusy();
                    return;
                }
                if (putRes.tokenFailed) {
                    lastAction = "drop-transfer-failed";
                    lastError = putRes.err;
                    _finishBusy();
                    return;
                }
                if (putRes.status === 200 || putRes.status === 204) {
                    localSpotifyConfirmTimer.stop();
                    airplayReleaseTimer.stop();
                    _airplayOwned = false;
                    _localSpotifyActive = true;
                    _localSpotifyLastMs = 0;
                    lastAction = "transferred";
                    lastError = "";
                } else {
                    lastAction = "drop-transfer-failed";
                    lastError = putRes.err || `transfer-http-${putRes.status}`;
                }
                _finishBusy();
            });
        });
    }

    Component.onDestruction: {
        _abortHandoff();
        startupSettle.stop();
        localSpotifyConfirmTimer.stop();
        airplayReleaseTimer.stop();
        dropCooldown.stop();
    }

    IpcHandler {
        target: "handoff"

        function status(): string {
            return JSON.stringify({
                enabled: root.enabled,
                configured: root.configured,
                deviceName: root.deviceName,
                airplayActive: root.airplayActive,
                airplayPlaying: root.airplayPlaying,
                airplayOwned: root._airplayOwned,
                localSpotifyActive: root._localSpotifyActive,
                multiroomActive: root.multiroomActive,
                canControlAirplay: root.canControlAirplay,
                spotifyOpen: root.spotifyOpen,
                busy: root.busy,
                lastAction: root.lastAction,
                lastError: root.lastError
            });
        }
    }
}
