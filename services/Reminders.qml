pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Abonnement aux rappels calendrier de Thunderbird (mcp-thunderbird, socket Unix local) :
// reçoit les instantanés en direct, conserve les rappels repliés au rechargement à chaud, et relaie les actions utilisateur.
Singleton {
    id: root

    readonly property var active: _active
    readonly property var popups: _popups
    readonly property bool connected: _connected
    readonly property int defaultSnoozeMinutes: _defaultSnoozeMinutes
    readonly property int maxSnoozeMonths: _maxSnoozeMonths
    readonly property string lastError: _lastError
    readonly property bool busyAll: _busyAll
    property int actionTimeoutMs: 35000

    readonly property int _maxLineBytes: 2 * 1024 * 1024
    readonly property var _backoffMs: [2000, 2000, 4000, 8000, 15000, 30000]

    readonly property string socketPath: {
        if (Quickshell.env("QS_TEST"))
            return Quickshell.env("QS_REMINDERS_SOCKET") ?? "";
        const configured = Settings.remindersSocket || "";
        if (!configured)
            return "";
        if (configured.startsWith("/"))
            return configured;
        const runtimeDir = Quickshell.env("XDG_RUNTIME_DIR") || "";
        return runtimeDir ? `${runtimeDir}/${configured}` : "";
    }

    property var _active: []
    property var _popups: []
    property var _tuckedKeys: []
    property var _tuckedSet: new Set()
    property bool _connected: false
    property int _defaultSnoozeMinutes: 5
    property int _maxSnoozeMonths: 1
    property string _lastError: ""
    property var _pendingSet: new Set()
    property bool _busyAll: false
    property var _inFlight: new Map()
    property var _bulkQueue: []
    property int _nextReqId: 0
    property int _backoffIndex: 0
    property bool _loaded: false
    property bool _hasSnapshot: false
    property string _lastSnapshot: ""
    property var _rxParts: []
    property int _rxLen: 0
    property bool _rxDropping: false
    property bool _reconnectImmediately: false
    property bool _destroying: false

    onSocketPathChanged: {
        if (_loaded && !_destroying) {
            _backoffIndex = 0;
            connectNow();
        }
    }

    function isPending(key: string): bool {
        return _busyAll || (typeof key === "string" && key !== "" && _pendingSet.has(key));
    }

    function dismiss(key: string): void {
        if (typeof key !== "string" || key === "")
            return;
        sendAction({ op: "dismissReminder", key: key }, key, false);
    }

    function snooze(key: string, minutes: int): void {
        if (typeof key !== "string" || key === "" || !Number.isInteger(minutes) || minutes < 1)
            return;
        sendAction({ op: "snoozeReminder", key: key, minutes: minutes }, key, false);
    }

    function normalizeKeys(keys: var): var {
        if (keys === undefined || keys === null)
            return null;
        if (!Array.isArray(keys))
            return [];
        const out = [];
        for (let i = 0; i < keys.length; i++) {
            const k = keys[i];
            if (typeof k === "string" && k !== "")
                out.push(k);
        }
        return out;
    }

    function sendBulk(basePayload: var, keys: var): void {
        if (_destroying || !_connected || socket.connected !== true || _busyAll || _bulkQueue.length > 0)
            return;
        const list = normalizeKeys(keys);
        if (list !== null && list.length === 0)
            return;
        if (list === null) {
            enqueueAction(basePayload, "", true, true);
            return;
        }
        const first = Object.assign({}, basePayload, { keys: list.slice(0, 200) });
        for (let i = 200; i < list.length; i += 200)
            _bulkQueue.push(Object.assign({}, basePayload, { keys: list.slice(i, i + 200) }));
        enqueueAction(first, "", true, true);
    }

    function dismissAll(keys: var): void {
        sendBulk({ op: "dismissAllReminders" }, keys);
    }

    function snoozeAll(minutes: int, keys: var): void {
        if (!Number.isInteger(minutes) || minutes < 1)
            return;
        sendBulk({ op: "snoozeAllReminders", minutes: minutes }, keys);
    }

    function open(key: string): void {
        if (_destroying || typeof key !== "string" || key === "" || !_connected || socket.connected !== true || _busyAll || _pendingSet.has(key))
            return;
        Compositor.showAppWindow("org.mozilla.Thunderbird");
        sendAction({ op: "openReminder", key: key }, key, false);
    }

    function isSafeUrl(url: var): bool {
        return typeof url === "string" && /^https?:\/\/[^\s\x00-\x1f\x7f-\x9f]+$/i.test(url);
    }

    function openUrl(url: string): void {
        if (isSafeUrl(url)) {
            Compositor.focusNextActivation();
            Launch.exec(["xdg-open", url]);
        }
    }

    function setTucked(keys: var, save: bool): void {
        _tuckedKeys = keys;
        const next = new Set();
        for (let i = 0; i < keys.length; i++)
            next.add(keys[i]);
        _tuckedSet = next;
        if (save && _loaded)
            persist.tucked = JSON.stringify(_tuckedKeys);
    }

    function rebuildPopups(): void {
        const next = [];
        for (let i = 0; i < _active.length; i++) {
            const r = _active[i];
            if (!_tuckedSet.has(r.key))
                next.push(r);
        }
        if (next.length === _popups.length) {
            let same = true;
            for (let i = 0; i < next.length; i++) {
                if (next[i] !== _popups[i]) {
                    same = false;
                    break;
                }
            }
            if (same)
                return;
        }
        _popups = next;
    }

    function tuck(key: string): void {
        if (typeof key !== "string" || key === "" || _tuckedSet.has(key))
            return;
        setTucked([..._tuckedKeys, key], true);
        rebuildPopups();
    }

    function tuckAll(): void {
        const next = [..._tuckedKeys];
        let changed = false;
        for (let i = 0; i < _active.length; i++) {
            const k = _active[i].key;
            if (!_tuckedSet.has(k)) {
                next.push(k);
                changed = true;
            }
        }
        if (changed) {
            setTucked(next, true);
            rebuildPopups();
        }
    }

    function clearError(): void {
        if (_lastError !== "")
            _lastError = "";
    }

    function mergeKeys(a: var, b: var): var {
        const seen = new Set();
        const out = [];
        for (const list of [a, b]) {
            if (!Array.isArray(list))
                continue;
            for (let i = 0; i < list.length; i++) {
                const k = list[i];
                if (typeof k === "string" && k !== "" && !seen.has(k)) {
                    seen.add(k);
                    out.push(k);
                }
            }
        }
        return out;
    }

    function recomputePending(): void {
        const next = new Set();
        let bulk = _bulkQueue.length > 0;
        _inFlight.forEach(entry => {
            if (entry.isBulk)
                bulk = true;
            else if (entry.key !== "")
                next.add(entry.key);
        });
        if (_busyAll !== bulk)
            _busyAll = bulk;
        let same = next.size === _pendingSet.size;
        if (same) {
            next.forEach(k => {
                if (!_pendingSet.has(k))
                    same = false;
            });
        }
        if (!same)
            _pendingSet = next;
    }

    function syncActionTimeout(): void {
        if (_destroying || _inFlight.size === 0) {
            if (actionTimeoutTimer.running)
                actionTimeoutTimer.stop();
            return;
        }
        let earliest = Infinity;
        _inFlight.forEach(entry => {
            if (entry.deadline < earliest)
                earliest = entry.deadline;
        });
        actionTimeoutTimer.interval = Math.max(10, Math.min(root.actionTimeoutMs, earliest - Date.now()));
        actionTimeoutTimer.restart();
    }

    function expireInFlight(): void {
        if (_destroying || _inFlight.size === 0)
            return;
        const now = Date.now();
        const expired = [];
        let bulkExpired = false;
        _inFlight.forEach((entry, id) => {
            if (entry.deadline <= now) {
                expired.push(id);
                if (entry.isBulk)
                    bulkExpired = true;
            }
        });
        if (expired.length > 0) {
            for (let i = 0; i < expired.length; i++)
                _inFlight.delete(expired[i]);
            if (bulkExpired && _bulkQueue.length > 0)
                _bulkQueue.length = 0;
            _lastError = "Thunderbird did not answer in time";
            recomputePending();
        }
        syncActionTimeout();
    }

    function scheduleReconnect(): void {
        if (_destroying || !socketPath || _reconnectImmediately || reconnect.running)
            return;
        const idx = Math.min(_backoffIndex, _backoffMs.length - 1);
        reconnect.interval = _backoffMs[idx];
        if (_backoffIndex < _backoffMs.length - 1)
            _backoffIndex++;
        reconnect.start();
    }

    function connectNow(): void {
        if (reconnect.running)
            reconnect.stop();
        if (_destroying || !socketPath) {
            _reconnectImmediately = false;
            if (socket.connected)
                socket.connected = false;
            return;
        }
        if (socket.connected) {
            _reconnectImmediately = true;
            socket.connected = false;
            return;
        }
        _reconnectImmediately = false;
        socket.path = socketPath;
        socket.connected = true;
    }

    function enqueueAction(payload: var, key: string, isBulk: bool, clearErr: bool): void {
        const id = ++_nextReqId;
        _inFlight.set(id, { key: isBulk ? "" : key, isBulk: isBulk, deadline: Date.now() + actionTimeoutMs });
        recomputePending();
        if (clearErr && _lastError !== "")
            _lastError = "";
        socket.write(JSON.stringify(Object.assign({ id: id }, payload)) + "\n");
        socket.flush();
        syncActionTimeout();
    }

    function sendAction(payload: var, key: string, isBulk: bool): void {
        if (_destroying || !_connected || socket.connected !== true)
            return;
        if (isBulk ? _busyAll : (!key || _busyAll || _pendingSet.has(key)))
            return;
        enqueueAction(payload, key, isBulk, true);
    }

    function resetRx(): void {
        if (_rxParts.length > 0)
            _rxParts.length = 0;
        if (_rxLen !== 0)
            _rxLen = 0;
    }

    function handleChunk(data: string): void {
        if (_destroying || _rxDropping || !socket.connected || !data)
            return;
        let start = 0;
        while (start < data.length) {
            const nl = data.indexOf("\n", start);
            if (nl === -1) {
                const segLen = data.length - start;
                if (_rxLen + segLen > _maxLineBytes) {
                    resetRx();
                    _rxDropping = true;
                    socket.connected = false;
                    return;
                }
                _rxParts.push(start === 0 ? data : data.slice(start));
                _rxLen += segLen;
                return;
            }
            const segLen = nl - start;
            if (_rxLen + segLen > _maxLineBytes) {
                resetRx();
                _rxDropping = true;
                socket.connected = false;
                return;
            }
            const segment = (start === 0 && nl === data.length) ? data : data.slice(start, nl);
            let line = segment;
            if (_rxParts.length > 0) {
                _rxParts.push(segment);
                line = _rxParts.join("");
                resetRx();
            }
            start = nl + 1;
            handleLine(line);
            if (_destroying || _rxDropping || !socket.connected)
                return;
        }
    }

    function handleLine(line: string): void {
        const trimmed = line.trim();
        if (!trimmed)
            return;
        if (_hasSnapshot && trimmed === _lastSnapshot) {
            _backoffIndex = 0;
            if (_lastError !== "" && !_busyAll)
                _lastError = "";
            return;
        }
        let msg = null;
        try {
            msg = JSON.parse(trimmed);
        } catch (e) {
            return;
        }
        if (!msg || typeof msg !== "object" || Array.isArray(msg))
            return;
        if (msg.kind === "reminders") {
            if (!Array.isArray(msg.reminders))
                return;
            const items = [];
            const activeKeys = new Set();
            for (const r of msg.reminders) {
                if (!r || typeof r.key !== "string" || r.key === "" || activeKeys.has(r.key))
                    continue;
                activeKeys.add(r.key);
                items.push({
                    key: r.key,
                    title: typeof r.title === "string" ? r.title : "",
                    start: typeof r.start === "string" ? r.start : "",
                    end: typeof r.end === "string" ? r.end : "",
                    alarmTime: typeof r.alarmTime === "string" ? r.alarmTime : "",
                    allDay: Boolean(r.allDay),
                    isTodo: Boolean(r.isTodo),
                    location: typeof r.location === "string" ? r.location : "",
                    locationUrl: isSafeUrl(r.locationUrl) ? r.locationUrl : "",
                    calendar: Number.isInteger(r.calendar) ? r.calendar : -1,
                    calendarName: typeof r.calendarName === "string" ? r.calendarName : "",
                    canSnooze: r.canSnooze === undefined ? true : Boolean(r.canSnooze)
                });
            }
            if (Number.isInteger(msg.defaultSnoozeMinutes) && msg.defaultSnoozeMinutes >= 1)
                _defaultSnoozeMinutes = msg.defaultSnoozeMinutes;
            if (Number.isInteger(msg.maxSnoozeMonths) && msg.maxSnoozeMonths >= 1)
                _maxSnoozeMonths = msg.maxSnoozeMonths;
            _backoffIndex = 0;
            _lastSnapshot = trimmed;
            if (_lastError !== "" && !_busyAll)
                _lastError = "";
            _hasSnapshot = true;
            _active = items;
            if (_loaded) {
                const kept = _tuckedKeys.filter(k => activeKeys.has(k));
                if (kept.length !== _tuckedKeys.length)
                    setTucked(kept, true);
            }
            rebuildPopups();
            return;
        }
        if (msg.kind === "reply") {
            if (!Number.isInteger(msg.id) || !_inFlight.has(msg.id))
                return;
            const entry = _inFlight.get(msg.id);
            _inFlight.delete(msg.id);
            if (!msg.ok) {
                if (entry.isBulk && _bulkQueue.length > 0)
                    _bulkQueue.length = 0;
                _lastError = typeof msg.error === "string" && msg.error ? msg.error : "Action failed";
                syncActionTimeout();
                recomputePending();
            } else if (entry.isBulk && _bulkQueue.length > 0) {
                if (!_destroying && root._connected && socket.connected === true) {
                    enqueueAction(_bulkQueue.shift(), "", true, false);
                } else {
                    _bulkQueue.length = 0;
                    syncActionTimeout();
                    recomputePending();
                }
            } else {
                syncActionTimeout();
                recomputePending();
            }
        }
    }

    Socket {
        id: socket
        connected: false
        parser: SplitParser {
            // Délimiteur vide sous Quickshell 0.3.2 pour borner une ligne sans '\n' ;
            // repose sur le JSON ASCII de bridge.py (`ensure_ascii=True`), chaque bloc étant décodé UTF-8 séparément.
            splitMarker: ""
            onRead: data => root.handleChunk(data)
        }
        onConnectedChanged: {
            if (root._destroying)
                return;
            const nowConnected = socket.connected === true;
            root.resetRx();
            root._rxDropping = false;
            if (nowConnected) {
                if (socket.path !== root.socketPath) {
                    root._reconnectImmediately = root.socketPath !== "";
                    socket.connected = false;
                    return;
                }
                if (!root._connected)
                    root._connected = true;
                if (reconnect.running)
                    reconnect.stop();
                socket.write(JSON.stringify({ op: "subscribeReminders" }) + "\n");
                socket.flush();
                return;
            }
            if (root._connected)
                root._connected = false;
            root._hasSnapshot = false;
            root._lastSnapshot = "";
            if (root._lastError !== "")
                root._lastError = "";
            if (root._active.length > 0) {
                root._active = [];
                root.rebuildPopups();
            }
            if (root._inFlight.size > 0)
                root._inFlight.clear();
            if (root._bulkQueue.length > 0)
                root._bulkQueue.length = 0;
            if (actionTimeoutTimer.running)
                actionTimeoutTimer.stop();
            if (root._pendingSet.size > 0)
                root._pendingSet = new Set();
            if (root._busyAll)
                root._busyAll = false;
            const immediate = root._reconnectImmediately;
            root._reconnectImmediately = false;
            if (immediate && root.socketPath !== "")
                Qt.callLater(root.connectNow);
            else if (root.socketPath !== "")
                root.scheduleReconnect();
        }
        onError: {
            if (root._destroying || socket.connected === true || root.socketPath === "")
                return;
            root.resetRx();
            root._rxDropping = false;
            if (!root._reconnectImmediately)
                root.scheduleReconnect();
        }
    }

    Timer {
        id: reconnect
        interval: 2000
        onTriggered: root.connectNow()
    }

    Timer {
        id: actionTimeoutTimer
        onTriggered: root.expireInFlight()
    }

    PersistentProperties {
        id: persist
        reloadableId: "reminders"
        property string tucked: "[]"

        onLoaded: {
            let parsed = [];
            try {
                parsed = JSON.parse(tucked);
            } catch (e) {}
            const merged = root.mergeKeys(parsed, root._tuckedKeys);
            root._loaded = true;
            root.setTucked(merged, true);
            root.rebuildPopups();
            root._backoffIndex = 0;
            root.connectNow();
        }
    }

    IpcHandler {
        target: "reminders"

        function state(): string {
            return JSON.stringify({
                connected: root.connected,
                count: root.active.length,
                popupCount: root.popups.length,
                tuckedCount: root._tuckedKeys.length,
                lastError: root.lastError
            });
        }

        function tuckAll(): void {
            root.tuckAll();
        }
    }

    Component.onDestruction: {
        _destroying = true;
        resetRx();
        if (_bulkQueue.length > 0)
            _bulkQueue.length = 0;
        reconnect.stop();
        actionTimeoutTimer.stop();
        socket.connected = false;
    }
}
