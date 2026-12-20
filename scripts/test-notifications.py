#!/usr/bin/env python3
"""Notification panel geometry and interaction on isolated Wayland benches."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

from tests.bench import (
    assert_clean_log,
    cleanup_bench,
    copy_repo,
    install_stubs,
    isolated_env,
    qs_ipc,
    run_cmd,
    start_compositor,
    start_quickshell,
    wait_for,
)


def test(work: Path, compositor: str, scale: float, shots: Path | None, height: int) -> None:
    root = copy_repo(work / "shell", repo=REPO)
    shutil.copy2(REPO / "scripts/tests/notifications/shell.qml", root / "shell.qml")
    p = root / "modules/bar/NotificationsPanel.qml"
    p.write_text(
        p.read_text().replace(
            "    id: root",
            "    id: root\n    readonly property alias testList: historyList\n"
            "    readonly property alias testControls: controls\n"
            "    readonly property alias testScrollbar: historyList.scrollBar",
            1,
        )
    )
    (root / "services/Session.qml").write_text("pragma Singleton\nimport QtQuick\nQtObject { property bool lockActive: false }")
    shutil.copy2(REPO / "scripts/tests/services/Media.qml", root / "services/Media.qml")

    bindir = install_stubs(work / "bin")
    env, runtime = isolated_env(work, bindir=bindir)
    shell = None
    sway = None
    try:
        sway, _ = start_compositor(
            work,
            runtime,
            env,
            compositor=compositor,
            width=1920,
            height=height,
            scale=scale,
            workspace_tag="qs-notification-test",
        )
        qs_log = work / "qs.log"
        shell, pid = start_quickshell(
            root,
            env,
            qs_log,
            ipc_target="notification-test",
            bus_file=work / "bus-address",
        )

        def ipc(method: str, *args: object) -> str:
            return qs_ipc(pid, "notification-test", method, *args, env=env)

        def state() -> dict:
            time.sleep(0.12)
            return json.loads(ipc("state"))

        # Zero NotificationRow instantiated before first open, with 0 and 100 archived messages.
        s0 = state()
        assert s0["count"] == 0 and s0["rows"] == 0 and not s0["visible"], s0
        ipc("fill", 100)
        s_pre = state()
        assert s_pre["count"] == 100 and s_pre["rows"] == 0 and not s_pre["seen"] and not s_pre["visible"], s_pre

        ipc("open")
        s_open = state()
        assert s_open["count"] == 100 and s_open["rows"] == 100 and s_open["unseenRows"] == 100 and s_open["seenRows"] == 0, s_open

        # Close pinned -> markSeen updates history; pushing 5 new rows shifts all 95 older rows AND marks them seen.
        ipc("close")
        s_closed = state()
        assert not s_closed["visible"] and s_closed["seen"], s_closed
        ipc("push", 5)
        ipc("open")
        s_reopen = state()
        assert s_reopen["count"] == 100 and s_reopen["rows"] == 100, s_reopen
        assert s_reopen["unseenRows"] == 5 and s_reopen["seenRows"] == 95, s_reopen
        ipc("close")
        ipc("open")
        s_seen = state()
        assert s_seen["seen"] and s_seen["seenRows"] == 100 and s_seen["unseenRows"] == 0, s_seen

        # Clearing history while closed drops retained rows immediately.
        ipc("close")
        ipc("clear")
        s_cleared = state()
        assert s_cleared["count"] == 0 and s_cleared["rows"] == 0, s_cleared

        # Sub-cap pure prefix shift (no tail eviction): 20 seen rows shifted by 5 new unseen rows.
        ipc("fill", 20)
        ipc("open")
        s_sub0 = state()
        assert s_sub0["rows"] == 20 and s_sub0["unseenRows"] == 20 and s_sub0["seenRows"] == 0, s_sub0
        ipc("close")
        ipc("push", 5)
        ipc("open")
        s_sub1 = state()
        assert s_sub1["rows"] == 25 and s_sub1["unseenRows"] == 5 and s_sub1["seenRows"] == 20, s_sub1
        ipc("close")
        ipc("clear")

        ipc("open")
        ipc("fill", 1)
        short = state()
        assert short["height"] < short["max"] and not short["scrollbar"], short
        for media in ("true", "false"):
            ipc("media", media)
            for quiet in ("true", "false"):
                ipc("quiet", quiet)
                ipc("fill", 100)
                s = state()
                assert abs(s["height"] - s["max"]) < 1 and s["listHeight"] > 100 and s["scrollbar"], s
                assert s["outerY"] == 0, s
                ipc("wheel")
                t = state()
                assert t["y"] > 0 and t["controlsY"] == s["controlsY"], t
                ipc("end")
                ipc("remove")
                t = state()
                assert t["y"] <= t["content"] - t["listHeight"] + 1, t
        before = state()
        ipc("expand")
        expanded = state()
        assert expanded["content"] > before["content"], expanded
        ipc("close")
        ipc("open")
        assert state()["y"] == 0
        ipc("drag")
        assert state()["y"] > 0, state()
        ipc("fill", 101)
        s = state()
        assert s["count"] == 100 and s["first"] == "Message 1", s
        ipc("tab")
        assert state()["focus"]
        assert ipc("keyboardEnd") == "true", state()
        s = state()
        assert s["y"] > 0 and s["outerY"] == 0, s
        ipc("pressEscape")
        assert not state()["visible"], state()
        ipc("open")
        assert state()["y"] == 0, state()

        # Overflow also works with native D-Bus notifications, including live quiet entries.
        ipc("clear")
        ipc("quiet", "true")
        owner = run_cmd(
            "/usr/bin/gdbus",
            "call",
            "--session",
            "--dest",
            "org.freedesktop.DBus",
            "--object-path",
            "/org/freedesktop/DBus",
            "--method",
            "org.freedesktop.DBus.GetConnectionUnixProcessID",
            "org.freedesktop.Notifications",
            env=env,
        )
        if not re.search(rf"uint32 {pid}\b", owner):
            raise RuntimeError("Notification server is not the isolated Quickshell: " + owner)
        for i in range(105):
            run_cmd(
                "/usr/bin/gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.Notifications",
                "--object-path",
                "/org/freedesktop/Notifications",
                "--method",
                "org.freedesktop.Notifications.Notify",
                "Review",
                "0",
                "dialog-information",
                f"Native {i}",
                "Native body",
                "[]",
                "{}",
                "4000",
                env=env,
            )
        s = state()
        assert s["count"] == 100 and s["first"] == "Native 5" and s["popups"] == 0, s
        assert s["quiet"] <= 100, s
        ipc("clear")
        assert state()["quiet"] == 0, state()
        ipc("quiet", "false")
        ipc("fill", 100)
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            ipc("shot", str(shots / f"notifications-{compositor}-{scale}.png"))
            time.sleep(0.4)
        # Close pinned -> marks 100 seen, then batch-push 5 unseen (95 seen + 5 unseen) right before hot-reload.
        ipc("close")
        assert state()["seen"], state()
        ipc("push", 5)

        # PersistentProperties retain the coalesced history (order, content & seen flags) through a real reload.
        qml = root / "shell.qml"
        text = qml.read_text().replace("import QtTest", "").replace("TestCase { id: events; parent: panel.frameItem; when: false }", "")
        # QtTest cannot instantiate its singleton across a Quickshell reload.
        text = text[: text.index("        function wheel()")] + text[text.index("        function shot(") :]
        loaded = qs_log.read_text().count("Configuration Loaded")
        qml.write_text(text + "\n// reload\n")
        wait_for(lambda: qs_log.read_text().count("Configuration Loaded") > loaded, "reload complete", proc=shell)
        wait_for(lambda: "target notification-test" in run_cmd("qs", "ipc", "--pid", pid, "show", env=env), "IPC after reload", proc=shell)
        s_rel = state()
        assert s_rel["count"] == 100 and s_rel["first"] == "Message 5" and s_rel["last"] == "Extra 4" and not s_rel["seen"], s_rel
        ipc("preview")
        ipc("close")
        assert not state()["seen"], state()
        ipc("open")
        s_rel_open = state()
        assert s_rel_open["count"] == 100 and s_rel_open["seenRows"] == 95 and s_rel_open["unseenRows"] == 5, s_rel_open
        ipc("close")
        assert state()["seen"], state()
        ipc("open")
        ipc("end")
        ipc("clear")
        s = state()
        assert s["count"] == 0 and s["y"] == 0 and not s["scrollbar"] and s["height"] < s["max"], s

        assert_clean_log(qs_log)
        print(
            f"PASS {compositor} scale {scale}: 0 rows before 1st open (0/100 msgs), frozen/incremental sync & clear-while-closed, "
            "geometry, wheel/drag, expansion, keyboard to last row/Escape, "
            "105 native notifications on verified private bus, cap/eviction/clear, reload, preview/seen"
        )
    finally:
        cleanup_bench(runtime, shell, sway)


def _prepare_lazy_bench(work: Path) -> Path:
    root = copy_repo(work / "shell", repo=REPO)
    fixtures = REPO / "scripts/tests/bar"
    for source in fixtures.glob("*.qml"):
        shutil.copy2(source, root / "services" / source.name)

    # Rich isolated mocks for Network, Bluez, Vpn, Tailscale, ZeroTier, Disks (zero real hardware/VPN).
    (root / "services/Network.qml").write_text(
        """pragma Singleton
import QtQuick
import Quickshell

Singleton {
    id: root
    property bool managed: true
    property bool shown: true
    property string interfaceName: "eno1"
    property string interfaceNames: "eno1 wlan0"
    property bool iconWired: true
    property string icon: "network-wired"
    property bool wifiUsable: true
    property bool wifiHardwareEnabled: true
    property bool wifiEnabled: true
    property bool wifiLimited: false
    property bool wiredLimited: false
    property string primaryWired: "eno1"
    property string primary: "wired"
    property string wifiBitrate: "866 Mb/s"
    property string wifiAddress: "192.168.1.42"
    property bool wifiCaptivePortal: false
    property string vpnPicked: ""
    property string vpnTab: ""
    property bool vpnPanelOpen: false
    property bool networkPanelOpen: false
    property bool networkPanelPinned: false
    property bool monitorPanelOpen: false
    property bool trafficPanelOpen: false
    property var openPanels: []
    property var signInFailure: null
    property var wifiAttempt: null
    property var wifiFailure: null
    property string pendingFailureSummary: ""
    property real downBytesPerSecond: 120000
    property real upBytesPerSecond: 45000
    property var widestLabels: [" 0 B/s"]
    property var widestRates: ["0 B/s"]
    property var history: Array.from({length: 12}, (_, i) => ({ down: 100000 + i * 2000, up: 20000 + i * 500 }))
    readonly property int historyLength: 48
    property string limitedText: "Limited connectivity"
    property var wiredDetails: ({
        "eno1": { product: "Test NIC", ipv4: "192.168.1.10/24", gateway: "192.168.1.1", dns: "1.1.1.1", domain: "lan", ipv6: "", bridge: "" }
    })
    property var wifiAccessPoints: ({ "HomeWiFi": { band: "5 GHz", channel: "36", width: "80 MHz", inUse: true, signal: 90 } })
    property QtObject wifi: QtObject { property string name: "wlan0"; property bool scannerEnabled: false }
    property var wiredDevices: [wiredDev]
    property QtObject wiredDev: QtObject {
        property string name: "eno1"
        property bool connected: true
        property bool hasLink: true
        property int state: 2
        property int linkSpeed: 1000
        property string address: "AA:BB:CC:DD:EE:01"
        property var network: QtObject { function connect() {} }
        function disconnect() {}
    }
    property var wifiNetworks: [wifi0, wifi1, wifi2]
    property QtObject wifi0: QtObject { property string name: "HomeWiFi"; property real signalStrength: 0.9; property int security: 2; property bool connected: true; property bool known: true; property bool stateChanging: false; property int state: 2; function disconnect() {} }
    property QtObject wifi1: QtObject { property string name: "GuestWiFi"; property real signalStrength: 0.6; property int security: 2; property bool connected: false; property bool known: false; property bool stateChanging: false; property int state: 0; function disconnect() {} }
    property QtObject wifi2: QtObject { property string name: "OfficeWiFi"; property real signalStrength: 0.4; property int security: 2; property bool connected: false; property bool known: true; property bool stateChanging: false; property int state: 0; function disconnect() {} }
    property var currentWifi: wifi0
    property var connectedWifi: wifi0
    property var connectingWifi: null

    function simulateTrafficTick(): void {
        downBytesPerSecond += 2048;
        upBytesPerSecond += 1024;
        history = [...history.slice(1), { down: downBytesPerSecond, up: upBytesPerSecond }];
    }
    function setPanelState(kind: string, panel: var, state: var): void {
        if (!panel)
            return;
        const others = openPanels.filter(p => p.panel !== panel);
        const open = Boolean(state?.open);
        openPanels = open ? [...others, {
            kind: kind,
            panel: panel,
            pinned: state?.pinned !== undefined ? Boolean(state.pinned) : panel.pinned === true,
            tab: typeof state?.tab === "string" ? state.tab : ""
        }] : others;
        networkPanelOpen = openPanels.some(p => p.kind === "network");
        networkPanelPinned = openPanels.some(p => p.kind === "network" && p.pinned);
        vpnPanelOpen = openPanels.some(p => p.kind === "vpn");
        monitorPanelOpen = openPanels.some(p => p.kind === "monitor");
        trafficPanelOpen = networkPanelOpen || monitorPanelOpen;
        const vpn = openPanels.slice().reverse().find(p => p.kind === "vpn");
        vpnTab = vpn ? vpn.tab : "";
    }
    function setPanelOpen(kind: string, panel: var, open: bool): void {
        setPanelState(kind, panel, { open: open, pinned: panel?.pinned === true });
    }
    function wifiLevel(s: real): int { return s > 0.75 ? 4 : s > 0.5 ? 3 : s > 0.25 ? 2 : 1; }
    function format(bps: real): string { return `${Math.round(bps / 1000)}kB/s`; }
    function isEnterprise(sec: int): bool { return false; }
    function isOpen(sec: int): bool { return false; }
    function isSigningIn(net: var): bool { return false; }
    function isConnectingWifi(net: var): bool { return false; }
    function connectWifi(net: var): void {}
    function connectWifiWithPsk(net: var, psk: string): void {}
    function abandonWifiAttempt(): void {}
    function abandonWifiAttemptFor(net: var): void {}
    function takeWifiFailure(): var { return null; }
    function needsEditor(sec: int): bool { return false; }
    function needsPsk(sec: int): bool { return true; }
    function passwordProfile(net: var): var { return null; }
    function connectEnterprise(net: var): void {}
    function signInEnterprise(net: var): void {}
    function abandonSignIn(): void {}
    function takeSignInFailure(): var { return null; }
    function failureText(f: var): string { return ""; }
    function savedIdentity(net: var): string { return ""; }
    function setWifiEnabled(on: bool): void { wifiEnabled = on; }
    function openCaptivePortal(net: var): void {}
    function openEditor(): void {}
    function forgetNetwork(net: var): void {}
    function cancelWifi(): void {}
    function securityText(sec: int): string { return "WPA2"; }
    function qualityText(s: real): string { return "Good"; }
    function copy(text: string): void {}
}
"""
    )

    (root / "services/Bluez.qml").write_text(
        """pragma Singleton
import QtQuick
import Quickshell

Singleton {
    id: root
    property bool available: true
    property bool enabled: true
    property bool busy: false
    property bool gamepadConnected: false
    property bool scanning: false
    property var paired: [bt0, bt1]
    property var others: [btNear]
    property var audioCards: ({})
    property var failed: ({})
    property var profileChanges: ({})
    property var profileErrors: ({})
    property var pairingDevice: null
    property string pairingError: ""
    property string requestType: ""
    property string request: ""

    property QtObject bt0: QtObject { property string name: "Headset"; property string deviceName: "Headset"; property string address: "AA:BB:CC:DD:EE:01"; property string icon: "audio-headphones"; property bool paired: true; property bool trusted: true; property bool connected: true; property bool pairing: false; property bool batteryAvailable: true; property real battery: 0.8; property int state: 1; property var adapter: ({ name: "hci0", adapterId: "hci0" }) }
    property QtObject bt1: QtObject { property string name: "Mouse"; property string deviceName: "Mouse"; property string address: "AA:BB:CC:DD:EE:02"; property string icon: "input-mouse"; property bool paired: true; property bool trusted: true; property bool connected: false; property bool pairing: false; property bool batteryAvailable: false; property real battery: 0; property int state: 0; property var adapter: ({ name: "hci0", adapterId: "hci0" }) }
    property QtObject btNear: QtObject { property string name: "Speaker"; property string deviceName: "Speaker"; property string address: "AA:BB:CC:DD:FF:01"; property string icon: "audio-card"; property bool paired: false; property bool trusted: false; property bool connected: false; property bool pairing: false; property bool batteryAvailable: false; property real battery: 0; property int state: 0; property var adapter: ({ name: "hci0", adapterId: "hci0" }) }

    function trayIcon(blink: bool): string { return "blueman-tray-active"; }
    function setEnabled(v: bool): void { enabled = v; }
    function isBusy(d: var): bool { return false; }
    function isConnecting(d: var): bool { return false; }
    function typeName(d: var): string { return "Device"; }
    function batteryPercent(d: var): int { return Math.round((d?.battery ?? 0) * 100); }
    function audioNodes(d: var): string { return ""; }
    function readAudioCard(d: var): void {}
    function isAutoConnect(d: var): bool { return false; }
    function setAutoConnect(d: var, v: bool): void {}
    function setAudioProfile(d: var, idx: int): void {}
    function connectDevice(d: var): void {}
    function disconnectDevice(d: var): void {}
    function forget(d: var): void {}
    function pair(d: var): void {}
    function cancelPairing(): void {}
    function answer(t: string): void {}
    function rename(d: var, n: string): void {}
}
"""
    )

    (root / "services/Tailscale.qml").write_text(
        """pragma Singleton
import QtQuick
QtObject {
    property bool installed: true
    property bool running: true
    property bool busy: false
    property bool canAct: true
    property bool loggingIn: false
    property string authUrl: ""
    property string state: "Running"
    property var health: []
    property var self: ({ name: "host", ip: "100.64.0.1", dns: "host.ts.net" })
    property string tailnet: "example.ts.net"
    property var exitNode: null
    property string error: ""
    property int onlineCount: 1
    property bool acceptDns: true
    property bool acceptRoutes: false
    property bool shieldsUp: false
    property bool allowLanAccess: false
    property var exitNodes: []
    property var devices: [{ id: "p1", name: "peer-1", ip: "100.64.1.1", dns: "peer-1.ts.net", online: true, os: "linux", direct: true, relay: "", lastSeen: "" }]
    function osIcon(os: string): string { return "computer"; }
    function osName(os: string): string { return "Linux"; }
    function setRunning(v: bool): void {}
    function setExitNode(id: string): void {}
    function setOption(flag: string, on: bool): void {}
    function login(): void {}
    function refresh(): void {}
}
"""
    )

    (root / "services/Disks.qml").write_text(
        """pragma Singleton
import QtQuick
QtObject {
    property bool loaded: true
    property var drives: []
    property var volumes: []
    property var pending: []
    property var busy: []
    function driveBusy(d: var): bool { return false; }
    function dismissPrompts(): void { pending = []; }
    function dismissPrompt(v: var): void { pending = pending.filter(p => p !== v); }
    function choose(v: var): void { pending = [v]; }
    function mount(v: var): void {}
    function unmount(v: var): void {}
    function lock(v: var): void {}
    function unlock(v: var, pass: string, cb: var): void {}
    function eject(d: var): void {}
    function browse(v: var): void {}
}
"""
    )

    # Relax native C++ type hints only in the temp copy for mock devices/networks.
    for fname in ("modules/bar/BluetoothPanel.qml", "modules/bar/BluetoothDeviceItem.qml"):
        fp = root / fname
        fp.write_text(
            fp.read_text()
            .replace("required property BluetoothDevice modelData", "required property var modelData")
            .replace("required property BluetoothDevice device", "required property var device")
        )
    np = root / "modules/bar/NetworkPanel.qml"
    np.write_text(np.read_text().replace("required property NM.WifiNetwork modelData", "required property var modelData"))

    # Add lightweight counters singleton to verify zero creation/churn while closed.
    (root / "services/LazyCounters.qml").write_text(
        """pragma Singleton
import QtQuick
QtObject {
    property int notifPanelsCreated: 0
    property int netPanelsCreated: 0
    property int btPanelsCreated: 0
    property int vpnPanelsCreated: 0
    property int notifRowsCreated: 0
    property int notifRowsDestroyed: 0
    property int notifRowsLive: 0
    property int wiredCardsLive: 0
    property int btDevicesLive: 0
    property int trafficLegendUpdates: 0
    function reset(): void {
        notifRowsCreated = 0;
        notifRowsDestroyed = 0;
        trafficLegendUpdates = 0;
    }
}
"""
    )

    def hook(rel: str, created: str, destroyed: str = "") -> None:
        fp = root / rel
        txt = fp.read_text()
        if "import qs.services" not in txt:
            txt = txt.replace("import qs.config", "import qs.config\nimport qs.services", 1)
        snippet = f"\n    QtObject {{ Component.onCompleted: {{ {created} }}"
        if destroyed:
            snippet += f" Component.onDestruction: {{ {destroyed} }}"
        snippet += " }\n"
        fp.write_text(txt.replace("    id: root", "    id: root" + snippet, 1))

    hook("modules/bar/NotificationsPanel.qml", "LazyCounters.notifPanelsCreated++;")
    hook("modules/bar/NetworkPanel.qml", "LazyCounters.netPanelsCreated++;")
    hook("modules/bar/BluetoothPanel.qml", "LazyCounters.btPanelsCreated++;")
    hook("modules/bar/VpnPanel.qml", "LazyCounters.vpnPanelsCreated++;")
    hook(
        "modules/bar/NotificationRow.qml",
        "LazyCounters.notifRowsCreated++; LazyCounters.notifRowsLive++;",
        "LazyCounters.notifRowsDestroyed++; LazyCounters.notifRowsLive--;",
    )
    hook("modules/bar/WiredCard.qml", "LazyCounters.wiredCardsLive++;", "LazyCounters.wiredCardsLive--;")
    hook("modules/bar/BluetoothDeviceItem.qml", "LazyCounters.btDevicesLive++;", "LazyCounters.btDevicesLive--;")

    tg = root / "modules/bar/TrafficGraph.qml"
    tg.write_text(
        tg.read_text().replace(
            'text: `${glyph} ${Network.format(value).trim()}`',
            'text: `${glyph} ${Network.format(value).trim()}`\n            onTextChanged: LazyCounters.trafficLegendUpdates++',
            1,
        )
    )

    # Configure both primary and secondary bars with tray (like multi-screen laptop setups).
    host_file = root / "hosts" / f"{Path('/proc/sys/kernel/hostname').read_text().strip()}.json"
    host_file.write_text(
        json.dumps(
            {
                "wallpaper": None,
                "idle": {"timeout": 0, "lockOnIdle": False, "lockBeforeSleep": False},
                "nightLight": {"schedule": False},
                "doNotDisturb": {"schedule": False},
                "bars": {
                    "primary": {
                        "left": [["menu"], ["workspaces"]],
                        "right": [["clockDate"], ["tray", "settings"]],
                    },
                    "secondary": {
                        "left": [["workspaces"]],
                        "right": [["clockDate"], ["tray", "settings"]],
                    },
                },
            },
            indent=2,
        )
        + "\n"
    )
    shutil.copy2(REPO / "scripts/tests/notifications/lazy-shell.qml", root / "shell.qml")
    return root


def test_shared_lazy_panels(work: Path, compositor: str) -> None:
    root = _prepare_lazy_bench(work)
    bindir = install_stubs(
        work / "bin",
        names=("nordvpn", "tailscale", "zerotier-cli", "openconnect", "nmcli", "systemctl", "brightnessctl", "notify-send", "udisksctl"),
    )
    extra_env = {"WLR_HEADLESS_OUTPUTS": "2"} if compositor == "sway" else {}
    env, runtime = isolated_env(work, bindir=bindir, extra=extra_env)
    comp = None
    shell = None
    try:
        comp, _ = start_compositor(
            work,
            runtime,
            env,
            compositor=compositor,
            width=1920,
            height=1200,
            workspace_tag="qs-lazy-panels-test",
            extra_sway_conf="output HEADLESS-2 mode 1920x1080 pos 1920 0\n" if compositor == "sway" else "",
        )
        if compositor == "hyprland":
            run_cmd("hyprctl", "output", "create", "headless", env=env)
            wait_for(
                lambda: len([m for m in json.loads(run_cmd("hyprctl", "monitors", "-j", env=env)) if m["name"].startswith("HEADLESS")]) >= 2,
                "Hyprland second HEADLESS output",
                proc=comp,
            )
            run_cmd(
                "hyprctl",
                "eval",
                'hl.monitor({output="HEADLESS-2",mode="1920x1080@60",position="1920x0",scale=1})',
                env=env,
            )
            time.sleep(0.3)

        qs_log = work / "qs.log"
        shell, pid = start_quickshell(root, env, qs_log, ipc_target="lazy-test", bus_file=work / "bus-address")

        def ipc(method: str, *args: object) -> str:
            return qs_ipc(pid, "lazy-test", method, *args, env=env)

        def state() -> dict:
            return json.loads(ipc("state"))

        def focus_output(name: str) -> None:
            if compositor == "sway":
                run_cmd("swaymsg", "focus", "output", name, env=env)
            else:
                run_cmd("hyprctl", "dispatch", f'hl.dsp.focus({{ monitor = "{name}" }})', env=env)
            wait_for(lambda: state()["focusedOutput"] == name, f"focused output {name}", proc=shell)

        wait_for(lambda: ipc("ready") == "true", "2-screen tray buttons materialized", proc=shell)
        time.sleep(0.25)

        # 1. Before any open: 0 LazyLoaders active, 0 panel instances, 0 rows, 0 traffic updates.
        st0 = state()
        for kind in ("notifications", "network", "bluetooth", "vpn"):
            assert not st0["loaders"][kind]["active"] and st0["loaders"][kind]["buttonsCount"] == 2, (kind, st0)
        assert st0["counters"]["notifPanelsCreated"] == 0 and st0["counters"]["netPanelsCreated"] == 0, st0
        assert st0["counters"]["btPanelsCreated"] == 0 and st0["counters"]["vpnPanelsCreated"] == 0, st0
        assert st0["counters"]["notifRowsLive"] == 0 and st0["counters"]["wiredCardsLive"] == 0 and st0["counters"]["btDevicesLive"] == 0, st0

        # Background services work with all panels unloaded: 100 archived + native D-Bus notification + traffic ticks.
        ipc("resetCounters")
        ipc("fillNotifs", 100)
        ipc("tickTraffic", 5)
        time.sleep(0.15)
        st100 = state()
        assert st100["historyLen"] == 100 and st100["unseen"] is True, st100
        assert st100["bellIcons"] == ["notification-active", "notification-active"], st100["bellIcons"]
        assert not st100["loaders"]["notifications"]["active"], st100
        assert st100["counters"]["notifRowsLive"] == 0 and st100["counters"]["notifRowsCreated"] == 0, st100
        assert st100["counters"]["trafficLegendUpdates"] == 0, st100

        # Native D-Bus notification arrives cleanly on isolated bus while NotificationsPanel is still unloaded.
        run_cmd(
            "/usr/bin/gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
            "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
            "LazyBench", "0", "dialog-information", "Native while unloaded", "Still served by Notifs", "[]", "{}", "100",
            env=env,
        )
        wait_for(lambda: state()["counters"]["notifRowsLive"] == 0 and not state()["loaders"]["notifications"]["active"], "still unloaded", proc=shell)
        time.sleep(0.25)  # allow 100ms notification to expire into history
        assert state()["counters"]["notifRowsLive"] == 0 and state()["counters"]["notifRowsCreated"] == 0, state()

        # 2. Hover preview on screen 0 -> lazy-loads single shared NotificationsPanel as preview (does NOT mark seen).
        ipc("hoverButton", "notifications", 0)
        wait_for(lambda: state()["loaders"]["notifications"]["visible"], "hover preview opened on screen 0", timeout=5, proc=shell)
        st_prev0 = state()
        assert st_prev0["loaders"]["notifications"]["previewing"] is True, st_prev0
        assert st_prev0["loaders"]["notifications"]["screen"] == "HEADLESS-1", st_prev0
        assert st_prev0["counters"]["notifPanelsCreated"] == 1, st_prev0
        assert st_prev0["notifRows"] == 100 and st_prev0["firstRowSeen"] is False, st_prev0

        # Fast preview switch from screen 0 to screen 1 moves the single shared preview to HEADLESS-2.
        ipc("unhoverBar", 0)
        ipc("hoverButton", "notifications", 1)
        wait_for(lambda: state()["loaders"]["notifications"]["visible"] and state()["loaders"]["notifications"]["screen"] == "HEADLESS-2",
                 "preview switched to screen 1", timeout=5, proc=shell)
        st_prev1 = state()
        assert st_prev1["loaders"]["notifications"]["previewing"] is True, st_prev1
        assert st_prev1["counters"]["notifPanelsCreated"] == 1, st_prev1
        ipc("unhoverBar", 1)
        wait_for(lambda: not state()["loaders"]["notifications"]["visible"], "preview closed after unhover", timeout=5, proc=shell)
        assert state()["unseen"] is True, "hover preview must never mark notifications seen"

        # 3. Preview -> click pins on screen 1; closing pinned marks notifications seen.
        ipc("previewPanel", "notifications", 1)
        wait_for(lambda: state()["loaders"]["notifications"]["visible"] and state()["loaders"]["notifications"]["previewing"], "preview on screen 1", proc=shell)
        ipc("clickButton", "notifications", 1)
        wait_for(lambda: state()["loaders"]["notifications"]["pinned"], "click pinned preview", proc=shell)
        ipc("resetCounters")
        ipc("closePanel", "notifications")
        wait_for(lambda: not state()["loaders"]["notifications"]["visible"], "pinned panel closed", proc=shell)
        st_after_close = state()
        assert st_after_close["unseen"] is False, st_after_close
        assert st_after_close["counters"]["notifRowsCreated"] == 0 and st_after_close["counters"]["notifRowsDestroyed"] == 0, st_after_close

        # 4. Hidden work after close: pushing 10 notifications while closed creates/destroys 0 rows; reopen syncs incrementally (10 rows).
        ipc("resetCounters")
        ipc("pushNotifs", 10)
        time.sleep(0.15)
        st_pushed = state()
        assert st_pushed["unseen"] is True, st_pushed
        assert st_pushed["counters"]["notifRowsCreated"] == 0 and st_pushed["counters"]["notifRowsDestroyed"] == 0, st_pushed

        # 5. Shortcut IPC (`notificationCentre toggle`) follows focused output and closes with Escape.
        focus_output("HEADLESS-1")
        qs_ipc(pid, "notificationCentre", "toggle", env=env)
        wait_for(lambda: state()["loaders"]["notifications"]["pinned"] and state()["loaders"]["notifications"]["screen"] == "HEADLESS-1",
                 "shortcut opened on HEADLESS-1", proc=shell)
        st_sc1 = state()
        assert st_sc1["notifRows"] == 100 and st_sc1["counters"]["notifRowsCreated"] == 10, st_sc1
        assert st_sc1["unseenRows"] == 10 and st_sc1["seenRows"] == 90, st_sc1
        qs_ipc(pid, "notificationCentre", "toggle", env=env)
        wait_for(lambda: not state()["loaders"]["notifications"]["visible"], "shortcut closed from anywhere", proc=shell)

        focus_output("HEADLESS-2")
        qs_ipc(pid, "notificationCentre", "toggle", env=env)
        wait_for(lambda: state()["loaders"]["notifications"]["pinned"] and state()["loaders"]["notifications"]["screen"] == "HEADLESS-2",
                 "shortcut opened on HEADLESS-2", proc=shell)
        st_sc2 = state()
        assert st_sc2["seenRows"] == 100 and st_sc2["unseenRows"] == 0 and st_sc2["counters"]["notifPanelsCreated"] == 1, st_sc2
        ipc("pressEscape", "notifications")
        wait_for(lambda: not state()["loaders"]["notifications"]["visible"], "Escape closed notifications panel", proc=shell)

        # Clear while closed drops retained rows immediately.
        ipc("clearNotifs")
        wait_for(lambda: state()["counters"]["notifRowsLive"] == 0, "clear while closed freed rows", proc=shell)

        # 6. NetworkPanel: lazy load, shared across screens, releases WiredCard/others, stops WifiIcon sweep, & 0 TrafficGraph updates when closed.
        ipc("setWifiConnecting", "true")
        ipc("togglePanel", "network", 0)
        wait_for(lambda: state()["loaders"]["network"]["pinned"] and state()["loaders"]["network"]["screen"] == "HEADLESS-1", "network open s0", proc=shell)
        st_net_open = state()
        assert st_net_open["counters"]["netPanelsCreated"] == 1 and st_net_open["counters"]["wiredCardsLive"] == 1, st_net_open
        assert st_net_open["wifiCardVisible"] is True and st_net_open["wifiIconWindowShown"] is True, st_net_open
        sweep_open_0 = st_net_open["wifiSweepTop"]
        wait_for(lambda: state()["wifiSweepTop"] != sweep_open_0, "WifiIcon sweepTop animating while panel open", timeout=2, proc=shell)
        ipc("closePanel", "network")
        wait_for(lambda: not state()["loaders"]["network"]["visible"], "network closed", proc=shell)
        st_net_closed = state()
        assert st_net_closed["counters"]["wiredCardsLive"] == 0, st_net_closed
        assert st_net_closed["wifiCardVisible"] is False and st_net_closed["wifiIconWindowShown"] is False, st_net_closed
        sweep_closed_0 = st_net_closed["wifiSweepTop"]
        time.sleep(0.18)
        assert state()["wifiSweepTop"] == sweep_closed_0, "WifiIcon sweepTop must stop animating when panel is closed"
        ipc("setWifiConnecting", "false")
        ipc("resetCounters")
        ipc("tickTraffic", 5)
        time.sleep(0.12)
        assert state()["counters"]["trafficLegendUpdates"] == 0, state()
        ipc("togglePanel", "network", 1)
        wait_for(lambda: state()["loaders"]["network"]["pinned"] and state()["loaders"]["network"]["screen"] == "HEADLESS-2", "network open s1", proc=shell)
        assert state()["counters"]["netPanelsCreated"] == 1 and state()["counters"]["wiredCardsLive"] == 1, state()
        ipc("closePanel", "network")

        # 7. BluetoothPanel: lazy load, preview does not scan, pinned scans, close stops scan & releases devices.
        ipc("previewPanel", "bluetooth", 0)
        wait_for(lambda: state()["loaders"]["bluetooth"]["visible"], "bt preview open", proc=shell)
        st_btp = state()
        assert st_btp["btScanning"] is False and st_btp["counters"]["btDevicesLive"] == 2 and st_btp["counters"]["btPanelsCreated"] == 1, st_btp
        ipc("closePanel", "bluetooth")
        wait_for(lambda: not state()["loaders"]["bluetooth"]["visible"], "bt preview closed", proc=shell)
        assert state()["counters"]["btDevicesLive"] == 0, state()
        ipc("togglePanel", "bluetooth", 1)
        wait_for(lambda: state()["loaders"]["bluetooth"]["pinned"] and state()["loaders"]["bluetooth"]["screen"] == "HEADLESS-2", "bt pinned s1", proc=shell)
        assert state()["btScanning"] is True and state()["counters"]["btDevicesLive"] == 2 and state()["counters"]["btPanelsCreated"] == 1, state()
        ipc("closePanel", "bluetooth")
        wait_for(lambda: not state()["loaders"]["bluetooth"]["visible"], "bt pinned closed", proc=shell)
        assert state()["btScanning"] is False and state()["counters"]["btDevicesLive"] == 0, state()

        # 8. VpnPanel: lazy load and shared across screens.
        ipc("togglePanel", "vpn", 0)
        wait_for(lambda: state()["loaders"]["vpn"]["pinned"] and state()["loaders"]["vpn"]["screen"] == "HEADLESS-1", "vpn open s0", proc=shell)
        ipc("closePanel", "vpn")
        ipc("togglePanel", "vpn", 1)
        wait_for(lambda: state()["loaders"]["vpn"]["pinned"] and state()["loaders"]["vpn"]["screen"] == "HEADLESS-2", "vpn open s1", proc=shell)
        assert state()["counters"]["vpnPanelsCreated"] == 1, state()
        ipc("closePanel", "vpn")
        wait_for(lambda: not state()["loaders"]["vpn"]["visible"], "vpn closed", proc=shell)

        # 9. DisksPanel automatic open on encrypted disk insertion is preserved.
        focus_output("HEADLESS-1")
        ipc("plugEncryptedDisk", "true")
        wait_for(lambda: state()["disksOpen"], "DisksPanel auto-opened for encrypted disk", timeout=5, proc=shell)
        st_disk = state()
        assert st_disk["disksAutoOpened"] is True and st_disk["disksPinned"] is True and st_disk["disksScreen"] == "HEADLESS-1", st_disk
        ipc("plugEncryptedDisk", "false")
        wait_for(lambda: not state()["disksOpen"], "DisksPanel closed on unplug", timeout=5, proc=shell)

        assert_clean_log(qs_log)
        print(
            f"PASS {compositor} shared lazy panels (2 screens): 0 loaders/rows/traffic before 1st open, "
            "hover preview + multi-screen switch, pin/seen, incremental sync & clear-while-closed, "
            "notificationCentre IPC shortcut across screens + Escape, Network/BT/VPN lazy+release, Disks auto-open"
        )
    finally:
        cleanup_bench(runtime, shell, comp)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compositor", choices=["sway", "hyprland"], default="sway")
    p.add_argument("--scale", type=float, default=1)
    p.add_argument("--shots", type=Path)
    p.add_argument("--height", type=int, default=1200)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="qsn-", dir="/tmp") as tmp:
        root_tmp = Path(tmp)
        try:
            for sub in ("panel", "lazy"):
                (root_tmp / sub).mkdir()
            test(root_tmp / "panel", args.compositor, args.scale, args.shots, args.height)
            test_shared_lazy_panels(root_tmp / "lazy", args.compositor)
        except Exception:
            for sub in ("panel", "lazy"):
                for name in ("qs.log", "sway.log"):
                    log = root_tmp / sub / name
                    if log.exists():
                        print(f"=== {sub}/{name} ===")
                        print(log.read_text()[-15000:])
            raise
