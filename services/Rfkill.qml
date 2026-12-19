pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Mode avion (bascule du panneau de réglages, dès qu'il y a une radio) : coupe Wi-Fi et Bluetooth, `rfkill block all` /
// `unblock all` (droits donnés par logind à la session active). Activé quand toutes les radios sont bloquées. État relu à chaque
// événement de `rfkill event`.
Singleton {
    id: root

    property var devices: []   // [{ type, soft, hard }]
    readonly property bool available: devices.length > 0
    readonly property bool airplane: available && devices.every(d => d.soft === "blocked" || d.hard === "blocked")

    function toggle(): void {
        Quickshell.execDetached(["rfkill", airplane ? "unblock" : "block", "all"]);
    }

    Process {
        id: list
        running: true
        command: ["rfkill", "--json"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    // { "rfkilldevices": [...] } (util-linux 2.40 ; "" dans les versions plus anciennes)
                    root.devices = Object.values(JSON.parse(text))[0] ?? [];
                } catch (e) {
                    root.devices = [];
                }
            }
        }
    }

    property int watcherFailures: 0
    property bool stopping: false

    Process {
        id: watcher
        running: true
        // Arrêté avec Quickshell (`pdeathsig TERM`) ; reprise avec espacement jusqu'à 60 s si `rfkill event` échoue.
        command: ["setpriv", "--pdeathsig", "TERM", "rfkill", "event"]
        stdout: SplitParser {
            onRead: list.running = true
        }
        onStarted: {
            watcherRetry.stop();
            watcherStable.restart();
        }
        onRunningChanged: {
            if (!running) {
                watcherStable.stop();
                if (!root.stopping) {
                    root.watcherFailures++;
                    watcherRetry.interval = Math.min(5000 * Math.pow(2, Math.min(root.watcherFailures - 1, 10)), 60000);
                    watcherRetry.restart();
                }
            }
        }
    }

    Timer {
        id: watcherStable
        interval: 30000
        onTriggered: root.watcherFailures = 0
    }

    Timer {
        id: watcherRetry
        interval: 5000
        onTriggered: if (!root.stopping) watcher.running = true
    }

    Component.onDestruction: {
        stopping = true;
        watcherRetry.stop();
        watcherStable.stop();
        if (watcher.running)
            watcher.running = false;
    }
}
