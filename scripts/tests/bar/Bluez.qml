pragma Singleton

import QtQuick

// Configurable Bluez mock for bar tests: isolates host BlueZ D-Bus and PipeWire.
QtObject {
    property bool available: false
    property bool enabled: false
    property bool busy: false
    property bool gamepadConnected: false
    property var paired: []
    property var others: []
    property var pairingDevice: null
    property string pairingError: ""
    property string requestType: ""
    property string request: ""
    property bool scanning: false

    function trayIcon(blink: bool): string { return enabled ? "blueman-tray" : "blueman-tray-disabled"; }
    function setEnabled(value: bool): void { enabled = value; }
    function typeName(device: var): string { return ""; }
    function pair(device: var): void {}
    function answer(value: string): void {}
    function cancelPairing(): void {}
}
