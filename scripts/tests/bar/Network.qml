pragma Singleton

import QtQuick

// Configurable Network mock for bar tests: isolates host NetworkManager D-Bus.
QtObject {
    property bool managed: false
    property bool shown: false
    property string interfaceName: ""
    property string interfaceNames: ""
    property bool iconWired: true
    property string icon: "network-wired"
    property bool wifiUsable: false
    property var connectedWifi: null
    property var connectingWifi: null
    property bool wifiLimited: false
    property var wiredDevices: []
    property var wiredDetails: ({})
    property bool wiredLimited: false
    property var primaryWired: ""
    property string primary: ""
    property var wifi: null
    property var wifiNetworks: []
    property var currentWifi: null
    property var wifiAccessPoints: ({})
    property bool wifiHardwareEnabled: false
    property bool wifiEnabled: false
    property string wifiBitrate: ""
    property string wifiAddress: ""
    property bool wifiCaptivePortal: false
    property string vpnPicked: ""
    property string vpnTab: ""
    property bool vpnPanelOpen: false
    property bool networkPanelOpen: false
    property bool networkPanelPinned: false
    property bool monitorPanelOpen: false
    property bool trafficPanelOpen: false
    property bool trafficSampling: false
    property bool wifiDetailsPolling: false
    property bool wiredDetailsPolling: false
    property var openPanels: []
    property var signInFailure: null
    property var wifiAttempt: null
    property var wifiFailure: null
    property string pendingFailureSummary: ""
    property real downBytesPerSecond: 0
    property real upBytesPerSecond: 0
    property var widestLabels: [" 0 B/s"]
    property var widestRates: ["0 B/s"]
    property var history: []
    readonly property int historyLength: 48
    property string limitedText: "Limited connectivity"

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
    function wifiLevel(strength: real): int { return 0; }
    function format(bps: real): string { return "0 B/s"; }
    function isEnterprise(sec: int): bool { return false; }
    function isOpen(sec: int): bool { return true; }
    function isSigningIn(net: var): bool { return false; }
    function isConnectingWifi(net: var): bool { return false; }
    function connectWifi(net: var): void {}
    function connectWifiWithPsk(net: var, psk: string): void {}
    function abandonWifiAttempt(): void {}
    function abandonWifiAttemptFor(net: var): void {}
    function takeWifiFailure(): var { return null; }
    function needsEditor(sec: int): bool { return false; }
    function needsPsk(sec: int): bool { return false; }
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
    function securityText(sec: int): string { return ""; }
    function qualityText(s: real): string { return ""; }
    function copy(text: string): void {}
}
