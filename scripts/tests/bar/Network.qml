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
    property var signInFailure: null
    property real downBytesPerSecond: 0
    property real upBytesPerSecond: 0
    property var widestLabels: [" 0 B/s"]
    property var widestRates: ["0 B/s"]
    property var history: []
    readonly property int historyLength: 48
    property string limitedText: "Limited connectivity"

    function setPanelOpen(kind: string, panel: var, open: bool): void {
        if (kind === "vpn")
            vpnPanelOpen = open;
    }
    function wifiLevel(strength: real): int { return 0; }
    function format(bps: real): string { return "0 B/s"; }
    function isEnterprise(sec: int): bool { return false; }
    function isOpen(sec: int): bool { return true; }
    function isSigningIn(net: var): bool { return false; }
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
