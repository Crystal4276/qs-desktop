import QtQuick
import Quickshell
import Quickshell.Io

// Client HTTP et OAuth PKCE Spotify isolé, instancié par services/MultiroomHandoff.qml.
// Gère la lecture des identifiants (`spotify.json`), la rotation atomique du jeton (`spotify-token.json`),
// le renouvellement OAuth (au plus un réessai 401 par opération), les délais, l'annulation propre et le rejet
// strict des réponses périmées via un seul suivi d'opération active (`_activeOp`).
Scope {
    id: root

    property bool enabled: true
    property bool allowLoopbackHttp: false
    property string configPath: ""
    property string tokenStatePath: ""
    readonly property string defaultAccountsUrl: "https://accounts.spotify.com/api/token"
    readonly property string defaultApiBaseUrl: "https://api.spotify.com/v1"
    property string accountsUrl: defaultAccountsUrl
    property string apiBaseUrl: defaultApiBaseUrl
    property int timeoutMs: 5000

    function validEndpoint(u: string): string {
        const s = String(u ?? "").trim();
        if (/^https:\/\/[^/\s@?#]+(?:\/[^\s]*)?$/i.test(s))
            return s;
        if (allowLoopbackHttp && /^http:\/\/(?:127\.0\.0\.1|\[::1\]|localhost)(?::\d+)?(?:\/[^\s]*)?$/i.test(s))
            return s;
        return "";
    }

    readonly property string effectiveAccountsUrl: validEndpoint(accountsUrl)
    readonly property string effectiveApiBaseUrl: validEndpoint(apiBaseUrl)
    readonly property bool configured: _clientId !== "" && _refreshToken !== ""
        && effectiveAccountsUrl !== "" && effectiveApiBaseUrl !== ""
    readonly property string deviceNameOverride: _deviceNameOverride
    readonly property int activeOpId: _activeOp ? _activeOp.id : 0
    readonly property bool busy: _xhr !== null || _pendingReload !== null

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

    // Suivi unique de l'opération active : identifiant monotone + budget d'un seul réessai 401 partagé.
    property int _nextOpId: 0
    property var _activeOp: null   // { id, authRetried }
    property var _xhr: null
    property var _xhrDone: null
    property var _pendingReload: null   // { opId, cb }
    property string _pendingStatePayload: ""
    property bool _destroying: false

    onEnabledChanged: {
        if (!enabled)
            cancel();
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

    function _encodeForm(fields: var): string {
        return Object.keys(fields)
            .map(k => encodeURIComponent(k) + "=" + encodeURIComponent(String(fields[k])))
            .join("&");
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
        const pending = _pendingReload;
        _pendingReload = null;
        if (!_destroying && pending && isCurrent(pending.opId) && pending.cb)
            pending.cb();
    }

    FileView {
        id: configFile
        path: root.enabled ? root.configPath : ""
        blockLoading: true
        printErrors: false
        watchChanges: true
        onFileChanged: reload()
        onLoaded: {
            if (root._destroying)
                return;
            root._cfgData = root._parseJson(text());
            root._syncCredentials();
            root._finishConfigReload();
        }
        onLoadFailed: {
            if (root._destroying)
                return;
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
            if (root._destroying)
                return;
            root._stateData = root._parseJson(text());
            root._syncCredentials();
        }
        onLoadFailed: {
            if (root._destroying)
                return;
            root._stateData = null;
            root._syncCredentials();
        }
    }

    Timer {
        id: httpTimeout
        interval: Math.max(50, root.timeoutMs)
        repeat: false
        onTriggered: {
            const cb = root._xhrDone;
            root._clearXhr(true);
            if (!root._destroying && cb)
                cb(0, null, "timeout");
        }
    }

    // Persiste un éventuel `refresh_token` rotatif PKCE en mode 0700/0600 atomique via stdin (jamais dans argv).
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
            if (!root._destroying && payload !== "")
                write(payload);
            stdinEnabled = false;
        }
        onExited: exitCode => {
            if (root._destroying)
                return;
            if (exitCode !== 0)
                console.warn(`SpotifyClient: failed to persist rotated token state (exit ${exitCode})`);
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
        if (tokenStatePath === "" || _destroying)
            return;
        _pendingStatePayload = JSON.stringify({ path: tokenStatePath, data });
        if (!stateWriter.running) {
            stateWriter.stdinEnabled = true;
            stateWriter.running = true;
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

    function cancel(): void {
        _nextOpId++;
        _activeOp = null;
        _pendingReload = null;
        _clearXhr(true);
    }

    function beginOperation(): int {
        cancel();
        if (_destroying)
            return 0;
        const op = { id: _nextOpId, authRetried: false };
        _activeOp = op;
        return op.id;
    }

    function isCurrent(opId: int): bool {
        return !_destroying && _activeOp !== null && _activeOp.id === opId;
    }

    function refreshConfig(): void {
        if (!enabled || _destroying || configPath === "")
            return;
        configFile.reload();
    }

    function reloadConfig(opId: int, onDone: var): void {
        if (!isCurrent(opId))
            return;
        if (!enabled || configPath === "") {
            Qt.callLater(() => {
                if (isCurrent(opId) && onDone)
                    onDone();
            });
            return;
        }
        _pendingReload = { opId: opId, cb: onDone };
        configFile.reload();
    }

    function _sendHttp(opId: int, method: string, url: string, headers: var, body: string, onDone: var): void {
        if (!isCurrent(opId))
            return;
        _clearXhr(true);
        if (!url) {
            Qt.callLater(() => {
                if (isCurrent(opId))
                    onDone(0, null, "invalid-url");
            });
            return;
        }
        try {
            const xhr = new XMLHttpRequest();
            _xhr = xhr;
            _xhrDone = (status, data, err) => {
                if (!isCurrent(opId))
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
                if (!isCurrent(opId))
                    return;
                const parsed = text !== "" ? _parseJson(text) : null;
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
                if (isCurrent(opId))
                    onDone(0, null, "xhr-error");
            });
        }
    }

    function _ensureToken(opId: int, forceRefresh: bool, onDone: var): void {
        if (!isCurrent(opId))
            return;
        if (!enabled || !configured) {
            Qt.callLater(() => {
                if (isCurrent(opId))
                    onDone(false, !enabled ? "disabled" : "not-configured");
            });
            return;
        }
        if (!forceRefresh && _accessToken !== "" && Date.now() < _tokenExpiresAt - 60000) {
            onDone(true, "");
            return;
        }
        const form = _encodeForm({
            grant_type: "refresh_token",
            client_id: _clientId,
            refresh_token: _refreshToken
        });
        _sendHttp(opId, "POST", effectiveAccountsUrl, { "Content-Type": "application/x-www-form-urlencoded" }, form, (status, data, err) => {
            if (!isCurrent(opId))
                return;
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

    // Requête Spotify Web API authentifiée : partage le budget d'un seul réessai 401 sur toute l'opération active
    // (`_activeOp.authRetried`), rejette toute réponse périmée (`!isCurrent(opId)`), et vérifie optionnellement `opts.guard`.
    function request(opId: int, opts: var, onDone: var): void {
        if (!isCurrent(opId))
            return;
        const guard = opts?.guard ?? null;
        const guardFailed = () => {
            if (!guard || guard())
                return false;
            cancel();
            onDone({ aborted: true, tokenFailed: false, status: 0, data: null, err: "aborted" });
            return true;
        };
        const attempt = forceRefresh => {
            if (!isCurrent(opId) || guardFailed())
                return;
            _ensureToken(opId, forceRefresh, (tokOk, tokErr) => {
                if (!isCurrent(opId) || guardFailed())
                    return;
                if (!tokOk) {
                    onDone({ aborted: false, tokenFailed: true, status: 0, data: null, err: tokErr });
                    return;
                }
                const headers = { "Authorization": `Bearer ${_accessToken}` };
                if (opts.contentType)
                    headers["Content-Type"] = opts.contentType;
                const base = effectiveApiBaseUrl;
                const url = base !== "" ? `${base}${opts.path}` : "";
                _sendHttp(opId, opts.method, url, headers, opts.body ?? "", (status, data, err) => {
                    if (!isCurrent(opId) || guardFailed())
                        return;
                    if (status === 401 && _activeOp && !_activeOp.authRetried) {
                        _activeOp.authRetried = true;
                        _accessToken = "";
                        _tokenExpiresAt = 0;
                        attempt(true);
                        return;
                    }
                    onDone({ aborted: false, tokenFailed: false, status: status, data: data, err: err });
                });
            });
        };
        attempt(false);
    }

    function fetchPlayer(opId: int, opts: var, onDone: var): void {
        request(opId, {
            method: "GET",
            path: "/me/player?additional_types=track,episode",
            guard: opts?.guard ?? null
        }, onDone);
    }

    function fetchDevices(opId: int, opts: var, onDone: var): void {
        request(opId, {
            method: "GET",
            path: "/me/player/devices",
            guard: opts?.guard ?? null
        }, onDone);
    }

    function transferPlayback(opId: int, deviceId: string, play: bool, opts: var, onDone: var): void {
        request(opId, {
            method: "PUT",
            path: "/me/player",
            contentType: "application/json",
            body: JSON.stringify({ device_ids: [deviceId], play: play }),
            guard: opts?.guard ?? null
        }, onDone);
    }

    function playerAction(opId: int, action: string, deviceId: string, opts: var, onDone: var): void {
        if (!isCurrent(opId))
            return;
        if (action !== "play" && action !== "pause" && action !== "next" && action !== "previous") {
            Qt.callLater(() => {
                if (isCurrent(opId))
                    onDone({ aborted: false, tokenFailed: false, status: 0, data: null, err: "invalid-action" });
            });
            return;
        }
        const isTrackChange = action === "next" || action === "previous";
        const suffix = deviceId !== "" ? `?device_id=${encodeURIComponent(deviceId)}` : "";
        request(opId, {
            method: isTrackChange ? "POST" : "PUT",
            path: `/me/player/${action}${suffix}`,
            contentType: action === "play" ? "application/json" : "",
            body: action === "play" ? "{}" : "",
            guard: opts?.guard ?? null
        }, onDone);
    }

    Component.onDestruction: {
        _destroying = true;
        cancel();
        _pendingStatePayload = "";
        if (stateWriter.running)
            stateWriter.running = false;
    }
}
