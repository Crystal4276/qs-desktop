pragma Singleton

import QtQuick

// Inert Charging mock for bar tests: avoids live UPower D-Bus and batteryctl.py spawns.
QtObject {
    property bool panelOpen: false
    property var details: ({})
    property bool onBattery: false
    property string mode: "preserve"
    property bool departure: false
    property bool applied: true
    property bool configured: false
    property bool supported: false
    property bool loading: false
    property bool changing: false
    property bool busy: false
    property int limit: 80
    property string error: ""

    function select(full: bool): void {}
    function retry(): void {}
    function duration(seconds: real): string { return ""; }
}
