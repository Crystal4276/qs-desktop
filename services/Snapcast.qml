pragma Singleton

import QtQuick
import Quickshell

// Clients multiroom Snapcast via JSON-RPC HTTP (local ou distant via `snapcast.url` du sink PipeWire) : aucun script externe.
// Interrogé seulement panneau Audio ouvert sur la sortie Multiroom ; absent → `available` reste faux.
Singleton {
    id: root

    readonly property string _envUrl: Quickshell.env("QS_SNAPCAST_URL")
    property string serverUrl: ""
    readonly property string url: (Quickshell.env("QS_TEST") && !_envUrl)
        ? ""
        : (serverUrl !== "" ? (_validUrl(serverUrl) ? serverUrl : "")
           : (_envUrl || "http://127.0.0.1:1780/jsonrpc"))
    readonly property bool _isLocalServer: serverUrl === ""
        && /^https?:\/\/(?:localhost|\[::1\]|127(?:\.\d{1,3}){3})(?::\d+)?(?:\/|$)/i.test(url)
    property bool available: false
    property bool playing: false
    property string localClientId: ""
    property var byId: Object.create(null)
    // Clés texte : ScriptModel garde les délégués (focus clavier, glissement du curseur) d'une relecture à l'autre.
    property list<string> clientIds: []

    property int _reqId: 0
    property int _statusRev: 0
    property bool _refreshPending: false
    property var _statusXhr: null
    property var _inFlight: Object.create(null)   // id → { xhr, ticks, aborted }
    property var _queued: Object.create(null)     // id → { percent, muted }

    function _validUrl(u: string): bool {
        return /^https?:\/\/[^/\s@?#]+(?:\/[^\s]*)?$/i.test(u);
    }

    function _abort(entry: var): void {
        if (!entry)
            return;
        entry.aborted = true;
        if (!entry.xhr)
            return;
        entry.xhr.onreadystatechange = null;
        entry.xhr.abort();
        entry.xhr = null;
    }

    // Snapserver 0.35 renvoie parfois un HTTP 200 vide sur une connexion keep-alive réutilisée par Qt : un seul nouvel essai.
    function _post(entry: var, method: string, params: var, onDone: var, retried: bool): void {
        const xhr = new XMLHttpRequest();
        entry.xhr = xhr;
        xhr.open("POST", url);
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.onreadystatechange = () => {
            if (xhr.readyState !== XMLHttpRequest.DONE || entry.aborted || entry.xhr !== xhr)
                return;
            if (xhr.status === 200 && xhr.responseText === "" && !retried) {
                xhr.onreadystatechange = null;
                entry.ticks = 0;
                _post(entry, method, params, onDone, true);
                return;
            }
            let data = null;
            if (xhr.status === 200) {
                try {
                    data = JSON.parse(xhr.responseText);
                } catch (e) {}
            }
            const ok = xhr.status === 200 && data !== null && typeof data === "object"
                && !Array.isArray(data) && !data.error && Object.prototype.hasOwnProperty.call(data, "result");
            onDone(ok, data);
        };
        xhr.send(JSON.stringify({ jsonrpc: "2.0", id: ++_reqId, method, params }));
    }

    function _clear(): void {
        available = false;
        playing = false;
        localClientId = "";
        if (clientIds.length > 0)
            clientIds = [];
        if (Object.keys(byId).length > 0)
            byId = Object.create(null);
    }

    function _syncWatchdog(): void {
        const active = _statusXhr !== null || Object.keys(_inFlight).length > 0;
        if (active && !watchdog.running)
            watchdog.start();
        else if (!active && watchdog.running)
            watchdog.stop();
    }

    function refresh(): void {
        if (!url)
            return;
        if (_statusXhr) {
            _refreshPending = true;
            return;
        }
        _refreshPending = false;
        const rev = _statusRev;
        const entry = { xhr: null, ticks: 0, aborted: false };
        _statusXhr = entry;
        _syncWatchdog();
        _post(entry, "Server.GetStatus", undefined, (ok, data) => {
            if (_statusXhr !== entry)
                return;
            _statusXhr = null;
            _syncWatchdog();
            const retry = _refreshPending;
            _refreshPending = false;
            if (!ok) {
                if (!Object.keys(_inFlight).length)
                    _clear();
                if (retry)
                    refresh();
                return;
            }
            if (rev === _statusRev)
                _applyStatus(data.result?.server);
            if (retry)
                refresh();
        }, false);
    }

    function _sameClients(a: var, b: var, ids: var): bool {
        if (Object.keys(a).length !== ids.length)
            return false;
        for (const id of ids) {
            if (!(id in a))
                return false;
            const x = a[id], y = b[id];
            if (x.name !== y.name || x.connected !== y.connected || x.percent !== y.percent || x.muted !== y.muted)
                return false;
        }
        return true;
    }

    function _applyStatus(server: var): void {
        if (!server || !Array.isArray(server.groups)) {
            _clear();
            return;
        }
        const map = Object.create(null);
        const list = [];
        const loopback = new Set();
        for (const g of server.groups) {
            if (!Array.isArray(g?.clients))
                continue;
            for (const c of g.clients) {
                const id = c?.id !== undefined && c?.id !== null ? String(c.id) : "";
                if (!id || id in map)
                    continue;
                const local = (id in _inFlight && id in byId) ? byId[id] : null;
                const name = String(c.config?.name ?? "").trim()
                    || String(c.host?.name ?? "").trim() || id;
                const rawPct = Number(c.config?.volume?.percent ?? 0);
                const entry = {
                    id,
                    name,
                    connected: Boolean(c.connected),
                    percent: local ? local.percent : Math.max(0, Math.min(100, Math.round(isNaN(rawPct) ? 0 : rawPct))),
                    muted: local ? local.muted : Boolean(c.config?.volume?.muted)
                };
                const ip = String(c.host?.ip ?? "").trim().toLowerCase();
                if (ip === "::1" || /^(::ffff:)?127(\.\d{1,3}){3}$/.test(ip))
                    loopback.add(id);
                map[id] = entry;
                list.push(entry);
            }
        }
        list.sort((a, b) => Number(b.connected) - Number(a.connected)
            || a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
        const ids = list.map(c => c.id);
        available = true;
        playing = Array.isArray(server.streams) && server.streams.some(s => s?.status === "playing");
        localClientId = _isLocalServer ? (list.find(c => c.connected && loopback.has(c.id))?.id ?? "") : "";
        if (!_sameClients(byId, map, ids))
            byId = map;
        if (ids.length !== clientIds.length || ids.some((id, i) => id !== clientIds[i]))
            clientIds = ids;
    }

    function _mutate(id: string, percent: int, muted: bool): void {
        if (!url || !(id in byId))
            return;
        const cur = byId[id];
        if (!cur.connected)
            return;
        const p = Math.max(0, Math.min(100, Math.round(percent)));
        const m = Boolean(muted);
        if (cur.percent === p && cur.muted === m)
            return;
        _statusRev++;
        const next = Object.assign(Object.create(null), byId);
        next[id] = { id: cur.id, name: cur.name, connected: cur.connected, percent: p, muted: m };
        byId = next;
        _sendVolume(id, { percent: p, muted: m });
    }

    function _sendVolume(id: string, volume: var): void {
        if (id in _inFlight) {
            _queued[id] = volume;
            return;
        }
        const entry = { xhr: null, ticks: 0, aborted: false };
        _inFlight[id] = entry;
        _syncWatchdog();
        _post(entry, "Client.SetVolume", { id, volume }, ok => {
            if (_inFlight[id] !== entry)
                return;
            delete _inFlight[id];
            _statusRev++;
            if (id in _queued) {
                const next = _queued[id];
                delete _queued[id];
                _sendVolume(id, next);
            } else {
                _syncWatchdog();
                if (!ok)
                    refresh();
            }
        }, false);
    }

    function setVolume(id: string, percent: int): void {
        if (id in byId)
            _mutate(id, percent, byId[id].muted);
    }

    function setMuted(id: string, muted: bool): void {
        if (id in byId)
            _mutate(id, byId[id].percent, muted);
    }

    function _cancelAll(): void {
        _abort(_statusXhr);
        _statusXhr = null;
        _refreshPending = false;
        for (const id of Object.keys(_inFlight))
            _abort(_inFlight[id]);
        _inFlight = Object.create(null);
        _queued = Object.create(null);
        _syncWatchdog();
    }

    onServerUrlChanged: {
        _cancelAll();
        _clear();
    }

    Component.onDestruction: _cancelAll()

    // Coupe toute requête HTTP bloquée (> 3 s, compteur monotone insensible aux sauts d'horloge).
    Timer {
        id: watchdog
        interval: 1000
        repeat: true
        onTriggered: {
            if (root._statusXhr && ++root._statusXhr.ticks >= 4) {
                const entry = root._statusXhr;
                root._statusXhr = null;
                root._refreshPending = false;
                root._abort(entry);
                if (!Object.keys(root._inFlight).length)
                    root._clear();
            }
            let expired = false;
            for (const id of Object.keys(root._inFlight)) {
                if (++root._inFlight[id].ticks >= 4) {
                    const entry = root._inFlight[id];
                    delete root._inFlight[id];
                    delete root._queued[id];
                    root._abort(entry);
                    expired = true;
                }
            }
            root._syncWatchdog();
            if (expired)
                root.refresh();
        }
    }
}
