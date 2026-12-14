pragma Singleton

import QtQuick
import Quickshell

// Clients multiroom Snapcast via JSON-RPC HTTP (local ou distant via `snapcast.url` du sink PipeWire) : aucun script externe.
// Interrogé seulement panneau Audio ouvert sur la sortie Multiroom ; absent → `available` reste faux.
Singleton {
    id: root

    readonly property string _envUrl: Quickshell.env("QS_SNAPCAST_URL")
    property string serverUrl: ""
    readonly property string url: (Quickshell.env("QS_TEST") && !_envUrl) ? ""
        : serverUrl !== "" ? (/^https?:\/\/[^/\s@?#]+(?:\/[^\s]*)?$/i.test(serverUrl) ? serverUrl : "")
        : (_envUrl || "http://127.0.0.1:1780/jsonrpc")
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
    property var _inFlight: Object.create(null)        // id → { xhr, ticks, aborted, callbacks }
    property var _queued: Object.create(null)          // id → { volume, callbacks }
    property var _groupInFlight: Object.create(null)   // groupId → { xhr, ticks, aborted, mute }
    property var _groupQueued: Object.create(null)     // groupId → bool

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
            xhr.onreadystatechange = null;
            entry.xhr = null;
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

    function _hasPendingMutations(): bool {
        return Object.keys(_inFlight).length > 0 || Object.keys(_groupInFlight).length > 0;
    }

    function _syncWatchdog(): void {
        watchdog.running = _statusXhr !== null || _hasPendingMutations();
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
            let retry = _refreshPending;
            _refreshPending = false;
            if (ok) {
                if (rev === _statusRev)
                    _applyStatus(data.result?.server);
                else
                    retry = true;
            } else if (!_hasPendingMutations()) {
                _clear();
            }
            if (retry)
                refresh();
        }, false);
    }

    function _sameClients(a: var, b: var, ids: var): bool {
        return Object.keys(a).length === ids.length && ids.every(id =>
            id in a && a[id].name === b[id].name && a[id].connected === b[id].connected
            && a[id].percent === b[id].percent && a[id].muted === b[id].muted
            && a[id].groupId === b[id].groupId && a[id].groupMuted === b[id].groupMuted);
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
            const groupId = g?.id !== undefined && g?.id !== null ? String(g.id) : "";
            const groupMutedSrv = Boolean(g?.muted);
            for (const c of g.clients) {
                const id = c?.id !== undefined && c?.id !== null ? String(c.id) : "";
                if (!id || id in map)
                    continue;
                const local = (id in _inFlight && id in byId) ? byId[id] : null;
                const pendingGroup = groupId !== "" && groupId in _groupInFlight;
                const name = String(c.config?.name ?? "").trim()
                    || String(c.host?.name ?? "").trim() || id;
                const rawPct = Number(c.config?.volume?.percent ?? 0);
                const entry = {
                    id,
                    name,
                    connected: Boolean(c.connected),
                    percent: local ? local.percent : Math.max(0, Math.min(100, Math.round(isNaN(rawPct) ? 0 : rawPct))),
                    muted: local ? local.muted : Boolean(c.config?.volume?.muted),
                    groupId,
                    groupMuted: pendingGroup
                        ? (groupId in _groupQueued ? _groupQueued[groupId] : _groupInFlight[groupId].mute)
                        : groupMutedSrv
                };
                if (_isLocalServer && entry.connected) {
                    const ip = String(c.host?.ip ?? "").trim().toLowerCase();
                    if (ip === "::1" || /^(::ffff:)?127(\.\d{1,3}){3}$/.test(ip))
                        loopback.add(id);
                }
                map[id] = entry;
                list.push(entry);
            }
        }
        list.sort((a, b) => Number(b.connected) - Number(a.connected)
            || a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
        const ids = list.map(c => c.id);
        available = true;
        playing = Array.isArray(server.streams) && server.streams.some(s => s?.status === "playing");
        localClientId = _isLocalServer ? (list.find(c => loopback.has(c.id))?.id ?? "") : "";
        if (!_sameClients(byId, map, ids))
            byId = map;
        if (ids.length !== clientIds.length || ids.some((id, i) => id !== clientIds[i]))
            clientIds = ids;
    }

    function _invokeCallbacks(list: var, ok: bool): void {
        if (!list || !list.length)
            return;
        for (const cb of list.slice())
            cb(ok);
    }

    function _mutate(id: string, percent: int, muted: bool, onDone: var, allowOffline: bool): void {
        if (!url || !(id in byId)) {
            if (onDone)
                onDone(false);
            return;
        }
        const cur = byId[id];
        if (!cur.connected && !allowOffline) {
            if (onDone)
                onDone(false);
            return;
        }
        const p = Math.max(0, Math.min(100, Math.round(percent)));
        const m = Boolean(muted);
        if (cur.percent === p && cur.muted === m) {
            if (onDone) {
                if (id in _queued)
                    _queued[id].callbacks.push(onDone);
                else if (id in _inFlight)
                    _inFlight[id].callbacks.push(onDone);
                else
                    onDone(true);
            }
            return;
        }
        _statusRev++;
        const next = Object.assign(Object.create(null), byId);
        next[id] = Object.assign({}, cur, { percent: p, muted: m });
        byId = next;
        _sendVolume(id, { percent: p, muted: m }, onDone ? [onDone] : []);
    }

    function _sendVolume(id: string, volume: var, callbacks: var): void {
        const cbs = callbacks ? callbacks.slice() : [];
        if (id in _inFlight) {
            const prev = _queued[id]?.callbacks ?? [];
            _queued[id] = { volume, callbacks: prev.concat(cbs) };
            return;
        }
        const entry = { xhr: null, ticks: 0, aborted: false, callbacks: cbs };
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
                if (ok) {
                    _sendVolume(id, next.volume, next.callbacks);
                    _invokeCallbacks(entry.callbacks, true);
                } else {
                    _sendVolume(id, next.volume, entry.callbacks.concat(next.callbacks));
                }
            } else {
                _syncWatchdog();
                _invokeCallbacks(entry.callbacks, ok);
                if (!ok)
                    refresh();
            }
        }, false);
    }

    function setVolume(id: string, percent: int): void {
        if (id in byId)
            _mutate(id, percent, byId[id].muted, null, false);
    }

    function setMuted(id: string, muted: bool): void {
        if (id in byId)
            _mutate(id, byId[id].percent, muted, null, false);
    }

    function setClientVolume(id: string, percent: int, muted: bool, onDone: var): void {
        _mutate(id, percent, muted, onDone ?? null, false);
    }

    // Démute le groupe de `clientId` en maintenant muettes les autres pièces (en ligne ou hors ligne) avant `Group.SetMute`.
    function unmuteGroupFor(clientId: string): void {
        if (!url || !(clientId in byId))
            return;
        const cur = byId[clientId];
        const gid = cur.groupId;
        if (!gid || !cur.groupMuted)
            return;
        const others = [];
        for (const cid of Object.keys(byId)) {
            const other = byId[cid];
            if (cid !== clientId && other.groupId === gid && (!other.muted || (cid in _inFlight)))
                others.push(other);
        }
        if (!others.length) {
            setGroupMuted(gid, false);
            return;
        }
        let remaining = others.length;
        let allOk = true;
        for (const other of others) {
            _mutate(other.id, other.percent, true, ok => {
                if (!ok)
                    allOk = false;
                if (--remaining === 0 && allOk && url && byId[clientId]?.groupId === gid && byId[clientId]?.groupMuted)
                    setGroupMuted(gid, false);
            }, true);
        }
    }

    function setGroupMuted(groupId: string, muted: bool): void {
        if (!url || !groupId)
            return;
        const m = Boolean(muted);
        let changed = false;
        const next = Object.assign(Object.create(null), byId);
        for (const id of Object.keys(byId)) {
            if (byId[id].groupId === groupId && byId[id].groupMuted !== m) {
                next[id] = Object.assign({}, byId[id], { groupMuted: m });
                changed = true;
            }
        }
        if (!changed)
            return;
        _statusRev++;
        byId = next;
        _sendGroupMute(groupId, m);
    }

    function _sendGroupMute(groupId: string, mute: bool): void {
        if (groupId in _groupInFlight) {
            _groupQueued[groupId] = mute;
            return;
        }
        const entry = { xhr: null, ticks: 0, aborted: false, mute };
        _groupInFlight[groupId] = entry;
        _syncWatchdog();
        _post(entry, "Group.SetMute", { id: groupId, mute }, ok => {
            if (_groupInFlight[groupId] !== entry)
                return;
            delete _groupInFlight[groupId];
            _statusRev++;
            if (groupId in _groupQueued) {
                const next = _groupQueued[groupId];
                delete _groupQueued[groupId];
                _sendGroupMute(groupId, next);
            } else {
                _syncWatchdog();
                if (!ok)
                    refresh();
            }
        }, false);
    }

    function _cancelAll(notify: bool): void {
        const pending = [];
        _abort(_statusXhr);
        _statusXhr = null;
        _refreshPending = false;
        for (const id of Object.keys(_inFlight)) {
            pending.push(..._inFlight[id].callbacks);
            _abort(_inFlight[id]);
        }
        for (const id of Object.keys(_queued))
            pending.push(..._queued[id].callbacks);
        _inFlight = Object.create(null);
        _queued = Object.create(null);
        for (const gid of Object.keys(_groupInFlight))
            _abort(_groupInFlight[gid]);
        _groupInFlight = Object.create(null);
        _groupQueued = Object.create(null);
        _syncWatchdog();
        if (notify)
            _invokeCallbacks(pending, false);
    }

    onServerUrlChanged: {
        _cancelAll(true);
        _clear();
    }

    Component.onDestruction: _cancelAll(false)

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
                if (!root._hasPendingMutations())
                    root._clear();
            }
            let expired = false;
            const expiredCallbacks = [];
            for (const id of Object.keys(root._inFlight)) {
                if (++root._inFlight[id].ticks >= 4) {
                    const entry = root._inFlight[id];
                    const queued = root._queued[id];
                    delete root._inFlight[id];
                    delete root._queued[id];
                    root._abort(entry);
                    expiredCallbacks.push(...entry.callbacks);
                    if (queued?.callbacks)
                        expiredCallbacks.push(...queued.callbacks);
                    expired = true;
                }
            }
            for (const gid of Object.keys(root._groupInFlight)) {
                if (++root._groupInFlight[gid].ticks >= 4) {
                    const entry = root._groupInFlight[gid];
                    delete root._groupInFlight[gid];
                    delete root._groupQueued[gid];
                    root._abort(entry);
                    expired = true;
                }
            }
            root._syncWatchdog();
            root._invokeCallbacks(expiredCallbacks, false);
            if (expired)
                root.refresh();
        }
    }
}
