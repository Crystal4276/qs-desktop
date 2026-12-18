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

    function isMultiroomSink(node: PwNode): bool {
        return node?.properties?.["application.name"] === "Snapcast";
    }

    // Recherche à la demande pour ne jamais manquer un sink apparu avant son hydratation `ready`.
    function _findMultiroomSink(): PwNode {
        const sinks = Audio.sinks ?? [];
        return sinks.find(s => isMultiroomSink(s) && !s?.properties?.["snapcast.url"])
            ?? sinks.find(s => isMultiroomSink(s)) ?? null;
    }

    // État conservé et actualisé via `Connections` (jamais de liaison directe sur objets natifs PipeWire/MPRIS,
    // évite `Unable to assign [undefined]` au démontage d'un rechargement à chaud sous Quickshell 0.3.2).
    property bool multiroomActive: false
    property MprisPlayer _shairportPlayer: null
    property bool spotifyOpen: false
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
    property string lastAction: ""
    property string lastError: ""

    property bool _sinkInitialized: false
    property bool _prevSinkIsMultiroom: false
    property bool _prevAirplayPlaying: false
    property bool _settlingStartup: true
    property int _gen: 0
    property var _xhr: null
    property var _xhrDone: null
    property var _afterConfigReload: null

    // Ignore la découverte initiale asynchrone d'un `ShairportSync` déjà en lecture au démarrage / rechargement à chaud.
    Timer {
        id: startupSettle
        interval: root._testMode ? 150 : 1000
        repeat: false
        running: true
        onTriggered: root._settlingStartup = false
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
            if (busy || _dropPending) {
                _abortHandoff();
                lastAction = "cancelled";
            }
            return;
        }
        if (wasMulti && airplayActive) {
            dropCooldown.restart();
            _startLocalHandoff();
        }
    }

    function _refreshPlayers(): void {
        const list = Mpris.players?.values ?? [];
        const sps = list.find(p => p && p.dbusName === "org.mpris.MediaPlayer2.ShairportSync") ?? null;
        const spOpen = list.some(p => p && p.dbusName === "org.mpris.MediaPlayer2.spotify");
        if (spotifyOpen !== spOpen) {
            spotifyOpen = spOpen;
            if (spOpen && enabled && !configured)
                configFile.reload();
        }
        if (_shairportPlayer !== sps)
            _shairportPlayer = sps;
        const st = sps ? sps.playbackState : MprisPlaybackState.Stopped;
        const active = st !== MprisPlaybackState.Stopped;
        const playing = st === MprisPlaybackState.Playing;
        if (shairportState !== st)
            shairportState = st;
        if (airplayActive !== active)
            airplayActive = active;
        const wasPlaying = _prevAirplayPlaying;
        if (airplayPlaying !== playing)
            airplayPlaying = playing;
        _prevAirplayPlaying = playing;

        // Période de stabilisation au démarrage / rechargement à chaud : ne pas détourner la sortie sur hydratation asynchrone.
        if (_settlingStartup)
            return;
        if (!enabled || !_sinkInitialized || !playing || wasPlaying || busy || dropProc.running || dropCooldown.running)
            return;
        const targetSink = _findMultiroomSink();
        if (targetSink && Audio.sink !== targetSink) {
            _abortHandoff();
            Audio.setDefaultSink(targetSink);
            lastAction = "switch-to-multiroom";
            lastError = "";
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
    }

    // Fenêtre d'ignorance après `DropSession` : empêche un soubresaut `Playing` de ramener la sortie sur Multiroom.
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

    property var _dropCallbacks: []
    property bool _dropPending: false
    property var _dropPendingCallbacks: []
    Process {
        id: dropProc
        command: [
            "busctl", "--user", "--timeout=3s", "call",
            "org.gnome.ShairportSync", "/org/gnome/ShairportSync",
            "org.gnome.ShairportSync", "DropSession"
        ]
        onExited: exitCode => {
            dropCooldown.restart();
            const cbs = root._dropCallbacks.slice();
            root._dropCallbacks = [];
            if (exitCode !== 0 && root.lastError === "")
                root.lastError = `drop-exit-${exitCode}`;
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

    function _abortHandoff(): void {
        _gen++;
        _afterConfigReload = null;
        _clearXhr(true);
        _dropPending = false;
        _dropCallbacks = [];
        _dropPendingCallbacks = [];
        busy = false;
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
            "python3", "-I", "-c",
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

    function _startLocalHandoff(): void {
        _abortHandoff();
        if (!spotifyOpen) {
            _dropAirplay(null);
            lastAction = "drop-only";
            lastError = "";
            return;
        }
        const gen = _gen;
        busy = true;
        lastError = "";
        // Relit `spotify.json` (création après démarrage ou remplacement atomique `os.replace()`).
        _afterConfigReload = () => {
            if (gen !== _gen)
                return;
            if (isMultiroomSink(Audio.sink)) {
                busy = false;
                return;
            }
            if (!configured) {
                _dropAirplay(null);
                lastAction = "drop-only";
                busy = false;
                return;
            }
            _checkAndTransfer(gen, false);
        };
        configFile.reload();
    }

    function _checkAndTransfer(gen: int, retriedAuth: bool): void {
        _ensureToken(gen, retriedAuth, (tokOk, tokErr) => {
            if (gen !== _gen)
                return;
            if (isMultiroomSink(Audio.sink)) {
                busy = false;
                return;
            }
            if (!tokOk) {
                _dropAirplay(null);
                lastAction = "drop-after-error";
                lastError = tokErr;
                busy = false;
                return;
            }
            _request(gen, "GET", `${apiBaseUrl}/me/player`, { "Authorization": `Bearer ${_accessToken}` }, "", (status, data, err) => {
                if (gen !== _gen)
                    return;
                if (isMultiroomSink(Audio.sink)) {
                    busy = false;
                    return;
                }
                if (status === 401 && !retriedAuth) {
                    _accessToken = "";
                    _tokenExpiresAt = 0;
                    _checkAndTransfer(gen, true);
                    return;
                }
                if (status === 204) {
                    _dropAirplay(null);
                    lastAction = "drop-non-spotify";
                    busy = false;
                    return;
                }
                if (status !== 200 || !data) {
                    _dropAirplay(null);
                    lastAction = "drop-after-error";
                    lastError = err || `player-http-${status}`;
                    busy = false;
                    return;
                }
                const playing = data.is_playing === true;
                const activeName = String(data.device?.name ?? "").trim().toLowerCase();
                const targetLower = deviceName.trim().toLowerCase();
                if (!playing || (activeName !== "" && activeName === targetLower)) {
                    _dropAirplay(null);
                    lastAction = "drop-non-spotify";
                    busy = false;
                    return;
                }
                if (!spotifyOpen || targetLower === "") {
                    _dropAirplay(null);
                    lastAction = "drop-only";
                    busy = false;
                    return;
                }
                // Attendre la fin de `DropSession` avant de transférer la lecture Spotify en local.
                _dropAirplay(() => {
                    if (gen !== _gen)
                        return;
                    if (isMultiroomSink(Audio.sink)) {
                        busy = false;
                        return;
                    }
                    _transferToLocalDevice(gen, targetLower, false);
                });
            });
        });
    }

    function _transferToLocalDevice(gen: int, targetLower: string, retriedAuth: bool): void {
        _request(gen, "GET", `${apiBaseUrl}/me/player/devices`, { "Authorization": `Bearer ${_accessToken}` }, "", (status, data, err) => {
            if (gen !== _gen)
                return;
            if (isMultiroomSink(Audio.sink)) {
                busy = false;
                return;
            }
            if (status === 401 && !retriedAuth) {
                _accessToken = "";
                _tokenExpiresAt = 0;
                _ensureToken(gen, true, (ok, tokErr) => {
                    if (gen !== _gen)
                        return;
                    if (isMultiroomSink(Audio.sink)) {
                        busy = false;
                        return;
                    }
                    if (!ok) {
                        lastAction = "drop-transfer-failed";
                        lastError = tokErr;
                        busy = false;
                        return;
                    }
                    _transferToLocalDevice(gen, targetLower, true);
                });
                return;
            }
            if (status !== 200 || !data || !Array.isArray(data.devices)) {
                lastAction = "drop-transfer-failed";
                lastError = err || `devices-http-${status}`;
                busy = false;
                return;
            }
            const dev = data.devices.find(d => d && !d.is_restricted && String(d.name ?? "").trim().toLowerCase() === targetLower)
                ?? data.devices.find(d => d && String(d.name ?? "").trim().toLowerCase() === targetLower);
            const devId = String(dev?.id ?? "").trim();
            if (devId === "") {
                lastAction = "drop-device-missing";
                lastError = `Device not found: ${deviceName}`;
                busy = false;
                return;
            }
            const body = JSON.stringify({ device_ids: [devId], play: true });
            _request(
                gen, "PUT", `${apiBaseUrl}/me/player`,
                { "Authorization": `Bearer ${_accessToken}`, "Content-Type": "application/json" },
                body,
                (putStatus, _putData, putErr) => {
                    if (gen !== _gen)
                        return;
                    if (isMultiroomSink(Audio.sink)) {
                        busy = false;
                        return;
                    }
                    if (putStatus === 401 && !retriedAuth) {
                        _accessToken = "";
                        _tokenExpiresAt = 0;
                        _ensureToken(gen, true, (ok, tokErr) => {
                            if (gen !== _gen)
                                return;
                            if (isMultiroomSink(Audio.sink)) {
                                busy = false;
                                return;
                            }
                            if (!ok) {
                                lastAction = "drop-transfer-failed";
                                lastError = tokErr;
                                busy = false;
                                return;
                            }
                            _transferToLocalDevice(gen, targetLower, true);
                        });
                        return;
                    }
                    if (putStatus === 200 || putStatus === 204) {
                        lastAction = "transferred";
                        lastError = "";
                    } else {
                        lastAction = "drop-transfer-failed";
                        lastError = putErr || `transfer-http-${putStatus}`;
                    }
                    busy = false;
                }
            );
        });
    }

    Component.onDestruction: _abortHandoff()

    IpcHandler {
        target: "handoff"

        function status(): string {
            return JSON.stringify({
                enabled: root.enabled,
                configured: root.configured,
                deviceName: root.deviceName,
                airplayActive: root.airplayActive,
                airplayPlaying: root.airplayPlaying,
                multiroomActive: root.multiroomActive,
                spotifyOpen: root.spotifyOpen,
                busy: root.busy,
                lastAction: root.lastAction,
                lastError: root.lastError
            });
        }
    }
}
