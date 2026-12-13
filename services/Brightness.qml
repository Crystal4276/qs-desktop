pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Rétroéclairage de l'écran interne (module Waybar `backlight`, défini dans Waybar mais placé dans aucune barre).
// Premier périphérique de /sys/class/backlight (Waybar : `intel_backlight` écrit en dur). Absent → `available` faux.
// Connecteur DRM du périphérique (ex. `card1-eDP-1` → `eDP-1`) : si connu, `available` suit la présence de cet écran dans
// `Quickshell.screens` (capot fermé / dalle désactivée → masqué dans la barre et les réglages, sans OSD ni relecture).
// Lecture : sysfs, relu chaque seconde tant que la dalle est active ; écriture : `brightnessctl` (sysfs n'est pas inscriptible sans droits).
// QS_SYSFS_ROOT (tests seulement) : racine remplaçant /sys.
Singleton {
    id: root

    readonly property string sysfs: Quickshell.env("QS_SYSFS_ROOT") || "/sys"
    property string device: ""
    property string connector: ""
    readonly property bool panelActive: connector === "" || Quickshell.screens.some(s => s.name === connector)
    readonly property bool available: device !== "" && max > 0 && panelActive
    property int max: 0
    property int current: 0
    readonly property int percent: max > 0 ? Math.round(100 * current / max) : 0

    // Changement fait au clavier (IPC ci-dessous) : affiché par l'OSD (modules/osd).
    signal changedByKey

    // Dernière valeur demandée en % (-1 : aucune en cours) et dernière envoyée. Pendant une commande, seule la dernière demandée
    // est appliquée ensuite ; elle sert de base aux pas jusqu'à la relecture du fichier (asynchrone), faite dès la fin (OSD à jour).
    property int target: -1
    property int applied: -1

    onPanelActiveChanged: {
        if (panelActive) {
            if (device !== "")
                currentFile.reload();
        } else {
            applied = -1;
            if (!setter.running)
                target = -1;
        }
    }

    // Molette et touches : prochain multiple du pas dans le sens demandé, depuis la dernière valeur demandée.
    function step(points: int): void {
        if (points === 0)
            return;
        // Garder le cran demandé si le matériel confirme son arrondi ; un changement externe reprend la valeur lue.
        const confirmed = applied >= 0 && current === Math.max(1, Math.round(max * applied / 100));
        const value = target >= 0 ? target : confirmed ? applied : percent;
        const size = Math.abs(points);
        setPercent((points > 0 ? Math.floor(value / size) + 1 : Math.ceil(value / size) - 1) * size);
    }

    // Curseur du panneau de réglages : valeur absolue en %.
    function setPercent(p: int): void {
        if (!available)
            return;
        target = Math.max(1, Math.min(100, p));   // jamais 0 : écran noir
        if (!setter.running)
            apply();
    }

    function apply(): void {
        applied = target;
        setter.command = ["brightnessctl", "--device", device, "--min-value=1", "set", `${target}%`];
        setter.running = true;
    }

    Process {
        id: setter
        onExited: {
            if (!root.available)
                root.target = -1;
            else if (root.target !== root.applied)
                root.apply();
            else
                currentFile.reload();
        }
    }

    // Touches de luminosité (raccourcis, phase 10 ; Sway : brightnessctl ±5 %) : `qs ipc call brightness up|down`.
    IpcHandler {
        target: "brightness"

        function up(): void {
            if (!root.available)
                return;
            root.step(5);
            root.changedByKey();
        }

        function down(): void {
            if (!root.available)
                return;
            root.step(-5);
            root.changedByKey();
        }
    }

    Process {
        running: true
        command: ["sh", "-c", 'for d in "$1"/class/backlight/*; do [ -r "$d/max_brightness" ] || continue; c=""; if [ -L "$d/device" ]; then t=$(readlink "$d/device"); t=${t%/}; b=${t##*/}; case "$b" in card[0-9]*-?*) c=${b#card*-} ;; esac; fi; printf "%s\n%s\n" "${d##*/}" "$c"; exit; done', "sh", root.sysfs]
        stdout: StdioCollector {
            onStreamFinished: {
                const lines = text.trim().split("\n");
                root.connector = lines[1] ?? "";
                root.device = lines[0] ?? "";
                if (root.device !== "")
                    console.info(`Brightness: ${root.device}${root.connector ? ` (${root.connector})` : ""}`);
            }
        }
    }

    FileView {
        id: maxFile
        path: root.device ? `${root.sysfs}/class/backlight/${root.device}/max_brightness` : ""
        blockLoading: true
        onLoaded: root.max = parseInt(text()) || 0
    }

    FileView {
        id: currentFile
        path: root.device ? `${root.sysfs}/class/backlight/${root.device}/brightness` : ""
        blockLoading: true
        onLoaded: {
            root.current = parseInt(text()) || 0;
            if (!setter.running)
                root.target = -1;
        }
    }

    Timer {
        interval: 1000
        running: root.available
        repeat: true
        onTriggered: currentFile.reload()
    }
}
