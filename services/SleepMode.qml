pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Veille puis hibernation (suspend-then-hibernate) pilotée depuis BatteryPanel.qml :
// lit les drop-ins natifs systemd et logind.CanSuspendThenHibernate(), sans démon permanent ;
// les changements passent par le helper root /usr/local/lib/qs-desktop/sleep-mode autorisé par polkit.
Singleton {
    id: root

    readonly property var presets: [
        { value: "30min", label: "30 min" },
        { value: "1h", label: "1 h" },
        { value: "2h", label: "2 h" },
        { value: "4h", label: "4 h" },
        { value: "8h", label: "8 h" }
    ]
    readonly property string helperPath: "/usr/local/lib/qs-desktop/sleep-mode"
    readonly property string testRoot: Quickshell.env("QS_TEST") === "1" ? (Quickshell.env("QS_SLEEP_ROOT") || "") : ""

    property bool loaded: false
    property bool supported: false
    property bool helperInstalled: false
    property bool resumeConfigured: false
    property bool enabled: false
    property string delay: "2h"
    property bool panelOpen: false
    property bool again: false
    property var pending: null   // { enabled: bool, delay: string } en attente si set() arrive pendant une lecture
    property string readError: ""
    property string actionError: ""
    readonly property string error: actionError || readError

    readonly property bool restartRequired: helperInstalled && resumeConfigured && !supported
    readonly property bool readyToToggle: helperInstalled && supported
    readonly property bool active: readyToToggle && enabled
    readonly property bool busy: reader.busy || setter.busy
    readonly property bool loading: reader.busy && !loaded
    readonly property bool changing: setter.busy
    readonly property string delayLabel: presets.find(p => p.value === delay)?.label ?? delay

    function validDelay(value: string): string {
        return presets.some(p => p.value === value) ? value : "2h";
    }

    function refresh(): void {
        if (Quickshell.env("QS_TEST") === "1" && !root.testRoot) {
            loaded = true;
            return;
        }
        if (busy) {
            again = true;
            return;
        }
        const prefix = root.testRoot;
        const script = [
            'r=$1',
            'cap=$(gdbus call --system --dest org.freedesktop.login1 --object-path /org/freedesktop/login1 --method org.freedesktop.login1.Manager.CanSuspendThenHibernate) || exit $?',
            'case "$cap" in *yes*) sup=1 ;; *) sup=0 ;; esac',
            'helper=0; [ -x "$r/usr/local/lib/qs-desktop/sleep-mode" ] && helper=1',
            'resume=0; [ -f "$r/etc/cmdline.d/60-qs-desktop-resume.conf" ] && resume=1',
            'mode=""; [ -f "$r/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf" ] && mode=$(sed -n "s/^HandleLidSwitch=//p" "$r/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf" | tail -n1)',
            'delay=""; [ -f "$r/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf" ] && delay=$(sed -n "s/^HibernateDelaySec=//p" "$r/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf" | tail -n1)',
            'printf "supported=%s\\nhelper=%s\\nresume=%s\\nmode=%s\\ndelay=%s\\n" "$sup" "$helper" "$resume" "$mode" "$delay"'
        ].join('; ');
        reader.runCommand(["sh", "-c", script, "sh", prefix]);
    }

    // Un choix pendant une lecture est appliqué dès reader.onFinished ; le dernier choix gagne.
    function set(wantEnabled: bool, wantDelay: string): void {
        if (!readyToToggle || changing)
            return;
        const targetDelay = validDelay(wantDelay || delay);
        if (reader.busy) {
            pending = { enabled: wantEnabled, delay: targetDelay };
            return;
        }
        if (wantEnabled === enabled && targetDelay === delay)
            return;
        actionError = "";
        setter.runCommand(["pkexec", helperPath, "set", wantEnabled ? "suspend-then-hibernate" : "suspend", targetDelay]);
    }

    function retry(): void {
        readError = "";
        actionError = "";
        refresh();
    }

    function applyRead(output: string): void {
        const kv = {};
        for (const line of output.split(/\r?\n/)) {
            const idx = line.indexOf("=");
            if (idx > 0)
                kv[line.slice(0, idx)] = line.slice(idx + 1).trim();
        }
        supported = kv.supported === "1";
        helperInstalled = kv.helper === "1";
        resumeConfigured = kv.resume === "1";
        enabled = kv.mode === "suspend-then-hibernate";
        delay = validDelay(kv.delay ?? "");
        loaded = true;
    }

    CliRunner {
        id: reader
        program: "sh"
        probe: false
        onFinished: {
            if (code === 0) {
                root.applyRead(output);
                root.readError = "";
            } else {
                root.readError = error || "Sleep settings unavailable";
            }
            if (root.pending) {
                const next = root.pending;
                root.pending = null;
                root.again = false;
                root.set(next.enabled, next.delay);
                return;
            }
            if (root.again) {
                root.again = false;
                Qt.callLater(root.refresh);
            }
        }
    }

    CliRunner {
        id: setter
        program: "pkexec"
        probe: false
        onFinished: {
            if (code !== 0)
                root.actionError = error || "Sleep settings could not be updated";
            else
                root.actionError = "";
            root.again = false;
            Qt.callLater(root.refresh);
        }
    }

    Component.onCompleted: refresh()
    onPanelOpenChanged: if (panelOpen) refresh()

    IpcHandler {
        target: "sleepMode"
        function state(): string {
            return JSON.stringify({
                loaded: root.loaded,
                supported: root.supported,
                helperInstalled: root.helperInstalled,
                resumeConfigured: root.resumeConfigured,
                restartRequired: root.restartRequired,
                readyToToggle: root.readyToToggle,
                enabled: root.enabled,
                active: root.active,
                delay: root.delay,
                busy: root.busy,
                changing: root.changing,
                error: root.error
            });
        }
        function set(wantEnabled: bool, wantDelay: string): void {
            root.set(wantEnabled, wantDelay);
        }
        function refresh(): void {
            root.refresh();
        }
    }
}
