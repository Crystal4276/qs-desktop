pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.Mpris
import Quickshell.Services.Pipewire
import qs.config

// Coordination automatique AirPlay ↔ Multiroom ↔ sortie locale (+ transfert Spotify Connect via API Web PKCE).
// Inactif hors présence d'un sink Snapcast et isolé sous `QS_TEST=1` (sauf `QS_HANDOFF_TEST=1` pour le banc).
Singleton {
    id: root

    // Surcharges d'environnement réservées strictement au banc de test isolé (jamais lues en production).
    readonly property bool _testMode: Quickshell.env("QS_TEST") !== "" && Quickshell.env("QS_HANDOFF_TEST") === "1"
    readonly property bool enabled: !Quickshell.env("QS_TEST") || _testMode

    function _validEndpoint(u: string): string {
        const s = String(u ?? "").trim();
        if (/^https:\/\/[^/\s@?#]+(?:\/[^\s]*)?$/i.test(s))
            return s;
        if (_testMode && /^http:\/\/(?:127\.0\.0\.1|\[::1\]|localhost)(?::\d+)?(?:\/[^\s]*)?$/i.test(s))
            return s;
        return "";
    }

    readonly property string configPath: _testMode && Quickshell.env("QS_SPOTIFY_CONFIG") !== ""
        ? Quickshell.env("QS_SPOTIFY_CONFIG")
        : `${Quickshell.env("HOME")}/.config/qs-desktop.local/spotify.json`
    readonly property string tokenStatePath: _testMode && Quickshell.env("QS_SPOTIFY_STATE") !== ""
        ? Quickshell.env("QS_SPOTIFY_STATE")
        : `${Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")}/qs-desktop/spotify-token.json`
    readonly property string accountsUrl: _testMode && Quickshell.env("QS_SPOTIFY_ACCOUNTS_URL") !== ""
        ? _validEndpoint(Quickshell.env("QS_SPOTIFY_ACCOUNTS_URL"))
        : "https://accounts.spotify.com/api/token"
    readonly property string apiBaseUrl: _testMode && Quickshell.env("QS_SPOTIFY_API_URL") !== ""
        ? _validEndpoint(Quickshell.env("QS_SPOTIFY_API_URL"))
        : "https://api.spotify.com/v1"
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

    // Identifiants OAuth PKCE lus depuis `configPath` (lecture seule) et éventuel `refresh_token` rotatif en état privé.
    property var _cfgData: null
    property var _stateData: null
    property string _clientId: ""
    property string _sourceCreatedAt: ""
    property string _sourceHash: ""
    property string _refreshToken: ""
    property string _deviceNameOverride: ""
    property string _accessToken: ""
    property double _tokenExpiresAt: 0

    readonly property bool configured: _clientId !== "" && _refreshToken !== "" && accountsUrl !== "" && apiBaseUrl !== ""
    readonly property string deviceName: _deviceNameOverride || Settings.hostname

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
    property int _gen: 0
    property int _activeCheckGen: -1
    property int _resumeRetriesLeft: 0
    property var _xhr: null
    property var _xhrDone: null
    property var _afterConfigReload: null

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
                && (!activeCheckProc.running || _activeCheckGen !== _gen)) {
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

    function _parseJson(raw: string): var {
        if (!raw || !raw.trim())
            return null;
        try {
            const obj = JSON.parse(raw);
            return (obj && typeof obj === "object" && !Array.isArray(obj)) ? obj : null;
        } catch (e) {
            return null;
        }
    }

    function _syncCredentials(): void {
        const cfg = _cfgData;
        if (!cfg) {
            _clientId = "";
            _sourceCreatedAt = "";
            _sourceHash = "";
            _refreshToken = "";
            _deviceNameOverride = "";
            _accessToken = "";
            _tokenExpiresAt = 0;
            return;
        }
        const cid = String(cfg.client_id ?? "").trim();
        const created = String(cfg.created_at ?? "").trim();
        const baseRef = String(cfg.refresh_token ?? "").trim();
        const baseHash = baseRef !== "" ? Qt.md5(baseRef) : "";
        const dev = String(cfg.device_name ?? "").trim();
        let ref = baseRef;
        if (_stateData
                && String(_stateData.client_id ?? "").trim() === cid
                && String(_stateData.source_created_at ?? "").trim() === created
                && (String(_stateData.source_hash ?? "").trim() === "" || String(_stateData.source_hash ?? "").trim() === baseHash)
                && String(_stateData.refresh_token ?? "").trim() !== "") {
            ref = String(_stateData.refresh_token).trim();
        }
        const seedChanged = (cid !== _clientId || created !== _sourceCreatedAt || baseHash !== _sourceHash);
        const refChanged = (ref !== _refreshToken);
        _clientId = cid;
        _sourceCreatedAt = created;
        _sourceHash = baseHash;
        _refreshToken = ref;
        _deviceNameOverride = dev;
        if (seedChanged || refChanged) {
            _accessToken = "";
            _tokenExpiresAt = 0;
        }
    }

    function _finishConfigReload(): void {
        const cb = _afterConfigReload;
        _afterConfigReload = null;
        if (cb)
            cb();
    }

    FileView {
        id: configFile
        path: root.enabled ? root.configPath : ""
        blockLoading: true
        printErrors: false
        watchChanges: true
        onFileChanged: reload()
        onLoaded: {
            root._cfgData = root._parseJson(text());
            root._syncCredentials();
            root._finishConfigReload();
        }
        onLoadFailed: {
            root._cfgData = null;
            root._syncCredentials();
            root._finishConfigReload();
        }
    }

    FileView {
        id: stateFile
        path: root.enabled ? root.tokenStatePath : ""
        blockLoading: true
        printErrors: false
        onLoaded: {
            root._stateData = root._parseJson(text());
            root._syncCredentials();
        }
        onLoadFailed: {
            root._stateData = null;
            root._syncCredentials();
        }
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
                configFile.reload();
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

    Timer {
        id: httpTimeout
        interval: root.httpTimeoutMs
        repeat: false
        onTriggered: {
            const cb = root._xhrDone;
            root._clearXhr(true);
            if (cb)
                cb(0, null, "timeout");
        }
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
                root._activeCheckGen = root._gen;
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
            if (root._activeCheckGen !== root._gen) {
                root._ensureAirplayRelease();
                return;
            }
            if (!root.enabled || root.busy || dropProc.running || dropCooldown.running
                    || root._findMultiroomSink() === null) {
                root._resumeRetriesLeft = 0;
                root._ensureAirplayRelease();
                return;
            }
            if (exitCode !== 0 || activeOut.text.trim() !== "b true") {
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

    function _clearXhr(shouldAbort: bool): void {
        httpTimeout.stop();
        _xhrDone = null;
        if (!_xhr)
            return;
        const x = _xhr;
        _xhr = null;
        x.onreadystatechange = null;
        if (shouldAbort) {
            try {
                x.abort();
            } catch (e) {}
        }
    }

    function _finishBusy(): void {
        busy = false;
        _busyKind = "";
        _controlAction = "";
        _ensureAirplayRelease();
    }

    function _abortHandoff(): void {
        _gen++;
        _activeCheckGen = -1;
        _resumeRetriesLeft = 0;
        _controlQueue = [];
        airplayResumeTimer.stop();
        if (activeCheckProc.running)
            activeCheckProc.running = false;
        _afterConfigReload = null;
        _clearXhr(true);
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

    function _request(gen: int, method: string, url: string, headers: var, body: string, onDone: var): void {
        if (gen !== _gen)
            return;
        _clearXhr(true);
        if (!url) {
            Qt.callLater(() => {
                if (gen === _gen)
                    onDone(0, null, "invalid-url");
            });
            return;
        }
        try {
            const xhr = new XMLHttpRequest();
            _xhr = xhr;
            _xhrDone = (status, data, err) => {
                if (gen !== _gen)
                    return;
                onDone(status, data, err);
            };
            xhr.open(method, url);
            if (headers) {
                const keys = Object.keys(headers);
                for (let i = 0; i < keys.length; i++)
                    xhr.setRequestHeader(keys[i], headers[keys[i]]);
            }
            xhr.onreadystatechange = () => {
                if (xhr.readyState !== XMLHttpRequest.DONE || _xhr !== xhr)
                    return;
                const cb = _xhrDone;
                const status = xhr.status;
                const text = xhr.responseText || "";
                _clearXhr(false);
                let parsed = null;
                if (text !== "")
                    parsed = _parseJson(text);
                if (cb)
                    cb(status, parsed, status === 0 ? "network" : "");
            };
            httpTimeout.restart();
            if (body && body !== "")
                xhr.send(body);
            else if (method === "PUT" || method === "POST")
                xhr.send("");
            else
                xhr.send();
        } catch (e) {
            _clearXhr(false);
            Qt.callLater(() => {
                if (gen === _gen)
                    onDone(0, null, "xhr-error");
            });
        }
    }

    function _encodeForm(fields: var): string {
        return Object.keys(fields)
            .map(k => encodeURIComponent(k) + "=" + encodeURIComponent(String(fields[k])))
            .join("&");
    }

    // Persiste un éventuel `refresh_token` rotatif PKCE en mode 0700/0600 atomique via stdin (jamais dans argv).
    property string _pendingStatePayload: ""
    Process {
        id: stateWriter
        command: [
            "timeout", "5s", "python3", "-I", "-c",
            "import json, os, secrets, sys; from pathlib import Path\n"
            + "d = json.loads(sys.stdin.read())\n"
            + "p = Path(d['path'])\n"
            + "if p.is_symlink() or p.parent.is_symlink(): raise SystemExit(1)\n"
            + "p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)\n"
            + "rp = p.parent.resolve()\n"
            + "if rp not in (Path.home().resolve(), Path('/tmp').resolve()) and rp.stat().st_uid == os.getuid(): os.chmod(p.parent, 0o700)\n"
            + "raw = (json.dumps(d['data'], indent=2) + '\\n').encode('utf-8')\n"
            + "tmp = p.parent / f'.{p.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}'\n"
            + "fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)\n"
            + "try:\n"
            + "  with os.fdopen(fd, 'wb') as f:\n"
            + "    os.fchmod(f.fileno(), 0o600); f.write(raw); f.flush(); os.fsync(f.fileno())\n"
            + "  if p.is_symlink(): raise SystemExit(1)\n"
            + "  os.replace(tmp, p)\n"
            + "except BaseException:\n"
            + "  try: os.unlink(tmp)\n"
            + "  except OSError: pass\n"
            + "  raise\n"
        ]
        stdinEnabled: true
        onStarted: {
            const payload = root._pendingStatePayload;
            root._pendingStatePayload = "";
            if (payload !== "")
                write(payload);
            stdinEnabled = false;
        }
        onExited: exitCode => {
            if (exitCode !== 0)
                console.warn(`MultiroomHandoff: failed to persist rotated token state (exit ${exitCode})`);
            if (root._pendingStatePayload !== "") {
                stdinEnabled = true;
                running = true;
            }
        }
    }

    function _persistRotatedToken(newRefresh: string): void {
        const data = {
            client_id: _clientId,
            source_created_at: _sourceCreatedAt,
            source_hash: _sourceHash,
            refresh_token: newRefresh
        };
        _stateData = data;
        _pendingStatePayload = JSON.stringify({ path: tokenStatePath, data });
        if (!stateWriter.running) {
            stateWriter.stdinEnabled = true;
            stateWriter.running = true;
        }
    }

    function _ensureToken(gen: int, forceRefresh: bool, onDone: var): void {
        if (!forceRefresh && _accessToken !== "" && Date.now() < _tokenExpiresAt - 60000) {
            onDone(true, "");
            return;
        }
        const form = _encodeForm({
            grant_type: "refresh_token",
            client_id: _clientId,
            refresh_token: _refreshToken
        });
        _request(gen, "POST", accountsUrl, { "Content-Type": "application/x-www-form-urlencoded" }, form, (status, data, err) => {
            if (status === 200 && data && typeof data.access_token === "string" && data.access_token !== "") {
                _accessToken = data.access_token;
                const ttlSec = Math.max(60, Number(data.expires_in) || 3600);
                _tokenExpiresAt = Date.now() + ttlSec * 1000;
                if (typeof data.refresh_token === "string" && data.refresh_token.trim() !== "" && data.refresh_token.trim() !== _refreshToken) {
                    _refreshToken = data.refresh_token.trim();
                    _persistRotatedToken(_refreshToken);
                }
                onDone(true, "");
            } else {
                _accessToken = "";
                _tokenExpiresAt = 0;
                onDone(false, err || `token-http-${status}`);
            }
        });
    }

    function _switchToMultiroomIfNeeded(actionName: string): void {
        const targetSink = _findMultiroomSink();
        if (targetSink && Audio.sink !== targetSink) {
            Audio.setDefaultSink(targetSink);
            if (actionName !== "")
                lastAction = actionName;
        }
    }

    // Requête Spotify Web API authentifiée avec limitation centralisée à une seule nouvelle tentative d'authentification
    // (`authBudget.retried`). Préserve les annulations par `_gen`, les réponses HTTP 204, les erreurs réseau et la
    // vérification optionnelle de sortie audio locale (`requireLocalOutput`).
    function _spotifyRequest(gen: int, opts: var, onDone: var): void {
        const requireLocal = opts.requireLocalOutput === true;
        const authBudget = opts.authBudget ?? ({ retried: false });
        const attempt = forceRefresh => {
            _ensureToken(gen, forceRefresh, (tokOk, tokErr) => {
                if (gen !== _gen)
                    return;
                if (requireLocal && isMultiroomSink(Audio.sink)) {
                    _finishBusy();
                    return;
                }
                if (!tokOk) {
                    onDone({ tokenFailed: true, status: 0, data: null, err: tokErr, authBudget: authBudget });
                    return;
                }
                const headers = { "Authorization": `Bearer ${_accessToken}` };
                if (opts.contentType)
                    headers["Content-Type"] = opts.contentType;
                _request(gen, opts.method, `${apiBaseUrl}${opts.path}`, headers, opts.body ?? "", (status, data, err) => {
                    if (gen !== _gen)
                        return;
                    if (requireLocal && isMultiroomSink(Audio.sink)) {
                        _finishBusy();
                        return;
                    }
                    if (status === 401 && !authBudget.retried) {
                        authBudget.retried = true;
                        _accessToken = "";
                        _tokenExpiresAt = 0;
                        attempt(true);
                        return;
                    }
                    onDone({ tokenFailed: false, status: status, data: data, err: err, authBudget: authBudget });
                });
            });
        };
        attempt(false);
    }

    // Lecture authentifiée de l'état Spotify distant (`/me/player`), partagée entre reprise AirPlay, contrôle média et
    // transfert vers la sortie locale.
    function _fetchSpotifyPlayer(gen: int, opts: var, onDone: var): void {
        _spotifyRequest(gen, {
            method: "GET",
            path: "/me/player?additional_types=track,episode",
            requireLocalOutput: opts?.requireLocalOutput === true,
            authBudget: opts?.authBudget ?? ({ retried: false })
        }, onDone);
    }

    function _resumeAirplaySpotify(): void {
        const retriesLeft = _resumeRetriesLeft;
        _abortHandoff();
        _resumeRetriesLeft = retriesLeft;
        const gen = _gen;
        _busyKind = "airplay";
        busy = true;
        // Relit `spotify.json` (parité avec `_startLocalHandoff()` après ré-authentification `os.replace()`).
        _afterConfigReload = () => {
            if (gen !== _gen)
                return;
            if (!configured) {
                _resumeRetriesLeft = 0;
                _finishBusy();
                return;
            }
            _checkAndResumeAirplay(gen);
        };
        configFile.reload();
    }

    function _checkAndResumeAirplay(gen: int): void {
        _fetchSpotifyPlayer(gen, {}, res => {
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
            const playPath = activeId !== ""
                ? `/me/player/play?device_id=${encodeURIComponent(activeId)}`
                : "/me/player/play";
            _spotifyRequest(gen, {
                method: "PUT",
                path: playPath,
                contentType: "application/json",
                body: "{}",
                authBudget: res.authBudget
            }, playRes => {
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
        const gen = _gen;
        _busyKind = "control";
        _controlAction = action;
        busy = true;
        lastError = "";
        _afterConfigReload = () => {
            if (gen !== _gen)
                return;
            if (!configured) {
                _finishAirplayControlFallback(action, "");
                return;
            }
            _executeAirplayControl(gen, action);
        };
        configFile.reload();
        return true;
    }

    function _finishAirplayControl(): void {
        if (_controlQueue.length > 0 && enabled && _findMultiroomSink() !== null && !dropProc.running) {
            const nextAct = _controlQueue[0];
            _controlQueue = _controlQueue.slice(1);
            _gen++;
            const gen = _gen;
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
            _executeAirplayControl(gen, nextAct);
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

    function _executeAirplayControl(gen: int, action: string): void {
        _fetchSpotifyPlayer(gen, {}, res => {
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
            const method = isTrackChange ? "POST" : "PUT";
            const suffix = activeId !== "" ? `?device_id=${encodeURIComponent(activeId)}` : "";
            _spotifyRequest(gen, {
                method: method,
                path: `/me/player/${action}${suffix}`,
                contentType: action === "play" ? "application/json" : "",
                body: action === "play" ? "{}" : "",
                authBudget: res.authBudget
            }, actRes => {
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
        const gen = _gen;
        _busyKind = "local";
        busy = true;
        lastError = "";
        // Relit `spotify.json` (création après démarrage ou remplacement atomique `os.replace()`).
        _afterConfigReload = () => {
            if (gen !== _gen)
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
            _checkAndTransfer(gen);
        };
        configFile.reload();
    }

    function _checkAndTransfer(gen: int): void {
        _fetchSpotifyPlayer(gen, { requireLocalOutput: true }, res => {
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
                if (gen !== _gen)
                    return;
                if (isMultiroomSink(Audio.sink)) {
                    _finishBusy();
                    return;
                }
                _transferToLocalDevice(gen, targetLower, res.authBudget);
            });
        });
    }

    function _transferToLocalDevice(gen: int, targetLower: string, authBudget: var): void {
        _spotifyRequest(gen, {
            method: "GET",
            path: "/me/player/devices",
            requireLocalOutput: true,
            authBudget: authBudget
        }, res => {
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
            _spotifyRequest(gen, {
                method: "PUT",
                path: "/me/player",
                contentType: "application/json",
                body: JSON.stringify({ device_ids: [devId], play: true }),
                requireLocalOutput: true,
                authBudget: res.authBudget
            }, putRes => {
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
