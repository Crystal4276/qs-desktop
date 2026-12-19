pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.config

// Veille des écrans (remplace swayidle et hypridle, ARCHITECTURE § 7.13) : après `Settings.idle.timeout` secondes sans activité,
// verrouillage sur laptop puis écrans éteints par le compositeur ; à la reprise, tous rallumés ensemble.
// Inhibitions respectées : règles `inhibit_idle` du compositeur, « Keep Screen On »
// (IdleInhibitor des barres), manette Bluetooth connectée (même inhibiteur), vidéos des applications Wayland.
// Verrouillage avant la mise en veille du système (laptop par défaut) : verrou « delay » de logind, relâché une fois l'écran verrouillé.
// Au réveil sous Hyprland : `hyprctl reload` (after_sleep_cmd de ton hypridle : la disposition des écrans ne survit pas à la veille).
// Capot : veille par logind, sauf écran externe actif (verrou ci-dessous) ; dalle éteinte par le compositeur (dotfiles/*/hosts/).
// Inhibitions D-Bus : scripts/idle-inhibit.py, conservées hors du moteur QML par desktop.sh.
Singleton {
    id: root

    readonly property var settings: Settings.idle
    readonly property bool lockOnIdle: settings.lockOnIdle ?? Battery.available
    readonly property bool lockBeforeSleep: settings.lockBeforeSleep ?? Battery.available

    // Tests : `qs ipc call idle state` (JSON).
    IpcHandler {
        target: "idle"

        function state(): string {
            return JSON.stringify({ enabled: monitor.enabled, timeout: monitor.timeout, idle: monitor.isIdle,
                lockOnIdle: root.lockOnIdle, lockBeforeSleep: root.lockBeforeSleep, dbusReady: root.dbusReady, dbusInhibitors: root.dbusInhibitors });
        }
    }

    property bool dbusReady: false
    property int dbusInhibitors: 0
    readonly property string bridgePath: Quickshell.env("QS_IDLE_SOCKET") || ""

    Socket {
        id: bridge
        path: root.bridgePath
        connected: root.bridgePath !== ""
        parser: SplitParser {
            onRead: line => {
                try {
                    const state = JSON.parse(line);
                    if (state.ready === true && Number.isInteger(state.count) && state.count >= 0) {
                        root.dbusReady = true;
                        root.dbusInhibitors = state.count;
                    }
                } catch (error) { console.warn("Idle bridge: invalid state", error); }
            }
        }
        onConnectedChanged: {
            if (!connected) {
                root.dbusReady = false;
                root.dbusInhibitors = 0;
            }
        }
        onError: error => console.warn("Idle bridge unavailable:", error)
    }

    Timer {
        interval: 1000
        repeat: true
        running: root.bridgePath !== "" && !bridge.connected
        onTriggered: bridge.connected = true
    }

    // Délai lu dans la config machine après la création : le suivi est relancé pour qu'il en tienne compte.
    property bool restarting: false

    IdleMonitor {
        id: monitor
        enabled: root.settings.timeout > 0 && !root.restarting && root.dbusInhibitors === 0
        timeout: root.settings.timeout
        respectInhibitors: true
        onIsIdleChanged: isIdle ? root.screensOff() : root.screensOn()
        onTimeoutChanged: {
            root.restarting = true;
            Qt.callLater(() => root.restarting = false);
        }
    }

    property bool waitingIdleLock: false

    function screensOff(): void {
        root.keyboardLight(false);
        if (root.lockOnIdle && !Session.locked) {
            root.waitingIdleLock = true;
            if (!Session.lockActive)
                Session.lock();
            return;
        }
        root.waitingIdleLock = false;
        Compositor.setPower([], false);
    }

    // Tous rallumés d'un coup, Sway et Hyprland (pas de rallumage en deux temps). Sous Sway, chaque commande `output` réapplique la
    // configuration de tous les écrans en un seul commit : rallumer un écran à part refaisait un modeset qui éteignait de nouveau
    // les autres. `output * power on` efface aussi le `power off` de la config `*` (sinon, un écran branché ensuite resterait éteint).
    function screensOn(): void {
        root.waitingIdleLock = false;
        Compositor.setPower([], true);
        root.keyboardLight(true);
    }

    // Rétroéclairage du clavier (laptop) éteint avec la veille, même sur secteur, et remis à son niveau à la reprise : brightnessctl
    // (écriture par logind, comme Brightness.qml) garde le niveau dans $XDG_RUNTIME_DIR. LED au nom standard du noyau ; absente : sans effet.
    // Une seule sauvegarde par veille : une seconde, faite clavier éteint, garderait 0 et il ne se rallumerait plus.
    property bool keyboardDark: false

    function keyboardLight(on: bool): void {
        if (!Battery.available || root.keyboardDark !== on)
            return;
        root.keyboardDark = !on;
        Quickshell.execDetached(["brightnessctl", "-q", "-d", "*::kbd_backlight"].concat(on ? ["-r"] : ["-s", "set", "0"]));
    }

    // Quickshell relancé écrans éteints (rechargement, plantage) : le nouveau suivi n'est pas en veille, rien ne les rallumerait
    // avant une veille complète (`timeout` s sans activité). Vérifié 2 s après le démarrage : écrans connus, et au rechargement
    // à chaud ancienne génération détruite (rallumer pendant sa destruction faisait planter Quickshell 0.3.2, vu). Le clavier,
    // éteint par l'ancienne génération, est rallumé avec eux.
    Timer {
        running: true
        interval: 2000
        onTriggered: {
            if (!monitor.isIdle && Compositor.outputs.some(o => !o.powered)) {
                root.keyboardDark = true;
                root.screensOn();
            }
        }
    }

    // --- Verrouillage avant la mise en veille du système ---

    // Verrou « delay » : logind attend sa libération (quelques secondes au plus) avant de mettre en veille. Relâché le temps d'une
    // veille (`holding` faux), repris au réveil.
    property bool holding: true
    property bool preparingSleep: false
    readonly property bool inhibitorWanted: lockBeforeSleep && holding
    readonly property bool sleepEventsWanted: lockBeforeSleep || Compositor.isHyprland
    property int inhibitorFailures: 0
    property int sleepEventsFailures: 0
    property bool stopping: false

    onInhibitorWantedChanged: {
        if (!inhibitorWanted) {
            inhibitorRetry.stop();
            inhibitorStable.stop();
            inhibitorFailures = 0;
        } else if (!stopping && !inhibitor.running) {
            inhibitorRetry.stop();
            inhibitor.running = Qt.binding(() => root.inhibitorWanted);
        }
    }

    onSleepEventsWantedChanged: {
        if (!sleepEventsWanted) {
            sleepEventsRetry.stop();
            sleepEventsStable.stop();
            sleepEventsFailures = 0;
        } else if (!stopping && !sleepEvents.running) {
            sleepEventsRetry.stop();
            sleepEvents.running = Qt.binding(() => root.sleepEventsWanted);
        }
    }

    Process {
        id: inhibitor
        running: root.inhibitorWanted
        command: ["setpriv", "--pdeathsig", "TERM", "systemd-inhibit", "--what=sleep", "--mode=delay", "--who=Quickshell",
            "--why=Lock the screen before sleep", "sleep", "infinity"]   // pdeathsig : verrou relâché si Quickshell plante
        onStarted: {
            inhibitorRetry.stop();
            inhibitorStable.restart();
        }
        onRunningChanged: {
            if (!running) {
                inhibitorStable.stop();
                if (!root.stopping && root.inhibitorWanted) {
                    root.inhibitorFailures++;
                    inhibitorRetry.interval = Math.min(5000 * Math.pow(2, Math.min(root.inhibitorFailures - 1, 10)), 60000);
                    inhibitorRetry.restart();
                }
            }
        }
    }

    Timer {
        id: inhibitorStable
        interval: 30000
        onTriggered: root.inhibitorFailures = 0
    }

    // Réessai espacé jusqu'à 60 s si le processus meurt, jamais après une libération volontaire.
    // Qt.binding conserve le lien avec holding après la relance.
    Timer {
        id: inhibitorRetry
        interval: 5000
        onTriggered: if (!root.stopping && root.inhibitorWanted) inhibitor.running = Qt.binding(() => root.inhibitorWanted)
    }

    // Annonces de logind : PrepareForSleep(true) avant la veille, (false) au réveil.
    Process {
        id: sleepEvents
        running: root.sleepEventsWanted
        command: ["setpriv", "--pdeathsig", "TERM", "gdbus", "monitor", "--system", "--dest", "org.freedesktop.login1", "--object-path", "/org/freedesktop/login1"]
        onStarted: {
            sleepEventsRetry.stop();
            sleepEventsStable.restart();
        }
        onRunningChanged: {
            if (!running) {
                sleepEventsStable.stop();
                if (!root.stopping && root.sleepEventsWanted) {
                    root.sleepEventsFailures++;
                    sleepEventsRetry.interval = Math.min(5000 * Math.pow(2, Math.min(root.sleepEventsFailures - 1, 10)), 60000);
                    sleepEventsRetry.restart();
                }
            }
        }
        stdout: SplitParser {
            onRead: line => {
                if (!line.includes("PrepareForSleep"))
                    return;
                if (line.includes("(true,)")) {
                    if (!root.lockBeforeSleep)
                        return;
                    root.preparingSleep = true;
                    if (Session.locked) {
                        root.holding = false;   // déjà verrouillé : rien à attendre
                    } else {
                        Session.lock();
                    }
                } else {
                    root.preparingSleep = false;
                    root.holding = true;   // réveil : nouveau verrou pour la prochaine veille
                    if (Compositor.isHyprland)
                        Quickshell.execDetached(["hyprctl", "reload"]);
                }
            }
        }
    }

    Timer {
        id: sleepEventsStable
        interval: 30000
        onTriggered: root.sleepEventsFailures = 0
    }

    Timer {
        id: sleepEventsRetry
        interval: 5000
        onTriggered: if (!root.stopping && root.sleepEventsWanted) sleepEvents.running = Qt.binding(() => root.sleepEventsWanted)
    }

    // Attendre la confirmation : logind borne déjà le délai (InhibitDelayMaxSec).
    // Un échec de verrouillage ne doit pas raccourcir cette attente à deux secondes.

    Connections {
        target: Session
        function onLockedChanged() {
            // Une reprise d'activité annule l'extinction différée, sans annuler le verrouillage.
            if (Session.locked && root.waitingIdleLock) {
                root.waitingIdleLock = false;
                if (monitor.isIdle)
                    Compositor.setPower([], false);
            }
            if (Session.locked && root.preparingSleep)
                root.holding = false;
        }
    }

    // --- Capot (laptop) ---

    // logind ignore le capot avec un écran externe (HandleLidSwitchDocked), mais un écran éteint par la veille a son connecteur
    // détaché (sysfs `enabled`, vérifié sous Hyprland) : capot fermé, il mettrait le laptop en veille. Bloqué tant qu'un externe
    // est actif (connecteurs externes comptés par logind ; l'USB-C est un DP).
    Process {
        id: lidInhibitor
        running: Battery.available && Compositor.outputs.some(o => /^(DP|HDMI|DVI|VGA)-/.test(o.name)) && !Quickshell.env("QS_TEST")
        command: ["setpriv", "--pdeathsig", "TERM", "systemd-inhibit", "--what=handle-lid-switch", "--mode=block", "--who=Quickshell",
            "--why=External display active", "sleep", "infinity"]
    }

    Component.onDestruction: {
        stopping = true;
        inhibitorStable.stop();
        inhibitorRetry.stop();
        sleepEventsStable.stop();
        sleepEventsRetry.stop();
        if (inhibitor.running)
            inhibitor.running = false;
        if (sleepEvents.running)
            sleepEvents.running = false;
        if (lidInhibitor.running)
            lidInhibitor.running = false;
    }
}
