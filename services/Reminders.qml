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
    readonly property var popups: _active.filter(r => !_tuckedKeys.includes(r.key))
    readonly property bool connected: _connected
    readonly property int defaultSnoozeMinutes: _defaultSnoozeMinutes
    readonly property int maxSnoozeMonths: _maxSnoozeMonths
    readonly property string lastError: _lastError
    readonly property bool busyAll: Boolean(_pending.__all__)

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
    property var _tuckedKeys: []
    property bool _connected: false
    property int _defaultSnoozeMinutes: 5
    property int _maxSnoozeMonths: 1
    property string _lastError: ""
    property var _pending: ({})
    property var _inFlight: ({})
    property int _nextReqId: 0
    property bool _loaded: false
    property bool _hasSnapshot: false
    property bool _initialized: false
    property bool _destroying: false

    function isPending(key: string): bool {
        return Boolean(_pending.__all__ || (key && _pending[key]));
    }

    function dismiss(key: string): void {
        if (typeof key !== "string" || key === "")
            return;
        sendAction({ op: "dismissReminder", key: key }, key);
    }

    function snooze(key: string, minutes: int): void {
        if (typeof key !== "string" || key === "" || !Number.isInteger(minutes) || minutes < 1)
            return;
        sendAction({ op: "snoozeReminder", key: key, minutes: minutes }, key);
    }

    function normalizeKeys(keys: var): var {
        if (keys === undefined || keys === null)
            return null;
        if (typeof keys !== "object" || typeof keys.length !== "number")
            return [];
        const out = [];
        for (let i = 0; i < keys.length; i++) {
            const k = keys[i];
            if (typeof k === "string" && k !== "")
                out.push(k);
        }
        return out;
    }

    function dismissAll(keys: var): void {
        const list = normalizeKeys(keys);
        if (list !== null && list.length === 0)
            return;
        const payload = list === null ? { op: "dismissAllReminders" } : { op: "dismissAllReminders", keys: list };
        sendAction(payload, "__all__");
    }

    function snoozeAll(minutes: int, keys: var): void {
        if (!Number.isInteger(minutes) || minutes < 1)
            return;
        const list = normalizeKeys(keys);
        if (list !== null && list.length === 0)
            return;
        const payload = list === null
            ? { op: "snoozeAllReminders", minutes: minutes }
            : { op: "snoozeAllReminders", minutes: minutes, keys: list };
        sendAction(payload, "__all__");
    }

    function open(key: string): void {
        if (typeof key !== "string" || key === "" || !_connected || _pending[key] || _pending.__all__)
            return;
        Compositor.showAppWindow("org.mozilla.Thunderbird");
        sendAction({ op: "openReminder", key: key }, key);
    }

    function isSafeUrl(url: var): bool {
        return typeof url === "string" && /^https?:\/\//i.test(url) && !/[\x00-\x1f\x7f]/.test(url);
    }

    function openUrl(url: string): void {
        if (isSafeUrl(url)) {
            Compositor.focusNextActivation();
            Launch.exec(["xdg-open", url]);
        }
    }

    function tuck(key: string): void {
        if (typeof key !== "string" || key === "" || _tuckedKeys.includes(key))
            return;
        _tuckedKeys = [..._tuckedKeys, key];
        saveTucked();
    }

    function tuckAll(): void {
        const next = [..._tuckedKeys];
        let changed = false;
        for (const r of _active) {
            if (!next.includes(r.key)) {
                next.push(r.key);
                changed = true;
            }
        }
        if (changed) {
            _tuckedKeys = next;
            saveTucked();
        }
    }

    function clearError(): void {
        _lastError = "";
    }

    function saveTucked(): void {
        if (_loaded)
            persist.tucked = JSON.stringify(_tuckedKeys);
    }

    function mergeKeys(a: var, b: var): var {
        const seen = {};
        const out = [];
        for (const list of [a, b]) {
            if (!list || typeof list !== "object" || typeof list.length !== "number")
                continue;
            for (let i = 0; i < list.length; i++) {
                const k = list[i];
                if (typeof k === "string" && k !== "" && !seen[k]) {
                    seen[k] = true;
                    out.push(k);
                }
            }
        }
        return out;
    }

    function connectNow(): void {
        if (_destroying || !socketPath) {
            reconnect.stop();
            socket.connected = false;
            return;
        }
        reconnect.stop();
        socket.connected = false;
        socket.connected = true;
    }

    function sendAction(payload: var, scopeKey: string): void {
        if (!_connected || !scopeKey || _pending[scopeKey] || _pending.__all__)
            return;
        const id = ++_nextReqId;
        _inFlight = Object.assign({}, _inFlight, { [id]: scopeKey });
        _pending = Object.assign({}, _pending, { [scopeKey]: true });
        _lastError = "";
        socket.write(JSON.stringify(Object.assign({ id: id }, payload)) + "\n");
        socket.flush();
    }

    function handleLine(line: string): void {
        const trimmed = line.trim();
        if (!trimmed)
            return;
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
            const activeKeys = {};
            for (const r of msg.reminders) {
                if (!r || typeof r.key !== "string" || r.key === "")
                    continue;
                activeKeys[r.key] = true;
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
            _lastError = "";
            _hasSnapshot = true;
            _active = items;
            if (_loaded) {
                const kept = _tuckedKeys.filter(k => !!activeKeys[k]);
                if (kept.length !== _tuckedKeys.length) {
                    _tuckedKeys = kept;
                    saveTucked();
                }
            }
            return;
        }
        if (msg.kind === "reply") {
            if (msg.id !== undefined && msg.id !== null && Object.prototype.hasOwnProperty.call(_inFlight, msg.id)) {
                const scopeKey = _inFlight[msg.id];
                const nextFlight = Object.assign({}, _inFlight);
                delete nextFlight[msg.id];
                _inFlight = nextFlight;
                if (!Object.keys(nextFlight).some(k => nextFlight[k] === scopeKey)) {
                    const nextPending = Object.assign({}, _pending);
                    delete nextPending[scopeKey];
                    _pending = nextPending;
                }
            }
            if (!msg.ok)
                _lastError = typeof msg.error === "string" && msg.error ? msg.error : "Action failed";
        }
    }

    Socket {
        id: socket
        path: root.socketPath
        connected: false
        parser: SplitParser {
            onRead: line => root.handleLine(line)
        }
        onPathChanged: {
            if (root._initialized)
                root.connectNow();
        }
        onConnectedChanged: {
            root._connected = socket.connected === true;
            if (socket.connected) {
                reconnect.stop();
                socket.write(JSON.stringify({ op: "subscribeReminders" }) + "\n");
                socket.flush();
            } else {
                root._active = [];
                root._pending = ({});
                root._inFlight = ({});
                if (root.socketPath !== "" && !root._destroying)
                    reconnect.restart();
            }
        }
        onError: {
            if (!socket.connected && root.socketPath !== "" && !root._destroying)
                reconnect.restart();
        }
    }

    Timer {
        id: reconnect
        interval: 2000
        onTriggered: root.connectNow()
    }

    PersistentProperties {
        id: persist
        reloadableId: "reminders"
        property string tucked: "[]"
        property bool ready: false

        onLoaded: {
            let parsed = [];
            try {
                parsed = JSON.parse(tucked);
            } catch (e) {}
            let merged = root.mergeKeys(parsed, root._tuckedKeys);
            if (root._hasSnapshot) {
                const activeKeys = {};
                for (const r of root._active)
                    activeKeys[r.key] = true;
                merged = merged.filter(k => !!activeKeys[k]);
            }
            root._tuckedKeys = merged;
            root._loaded = true;
            ready = true;
            root.saveTucked();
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

    Component.onCompleted: {
        _initialized = true;
        connectNow();
    }

    Component.onDestruction: {
        _destroying = true;
        reconnect.stop();
        socket.connected = false;
    }
}
