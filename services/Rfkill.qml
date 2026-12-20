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

    property bool listAgain: false

    function readList(): void {
        if (list.busy) {
            listAgain = true;
            return;
        }
        list.run(["--json"]);
    }

    Component.onCompleted: readList()

    CliRunner {
        id: list
        program: "rfkill"
        probe: false
        onFinished: {
            if (succeeded) {
                const trimmed = output.trim();
                if (trimmed === "") {
                    root.devices = [];
                } else {
                    try {
                        // { "rfkilldevices": [...] } (util-linux 2.40 ; "" ou {} quand aucune radio n'est présente)
                        const parsed = JSON.parse(trimmed);
                        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                            const values = Object.values(parsed);
                            if (values.length === 0)
                                root.devices = [];
                            else if (Array.isArray(values[0]))
                                root.devices = values[0];
                        }
                    } catch (e) {}
                }
            }
            if (root.listAgain) {
                root.listAgain = false;
                Qt.callLater(root.readList);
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
            onRead: root.readList()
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
