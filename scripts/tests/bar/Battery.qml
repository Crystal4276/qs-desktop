pragma Singleton

import QtQuick

// Configurable Battery service mock for bar geometry and UI tests.
QtObject {
    property bool available: true
    property var device: null
    property bool ready: available
    property int percent: 70
    property bool charging: false
    property bool plugged: false
    property bool discharging: ready && !charging && !plugged
    property int warningLevel: 30
    property int criticalLevel: 15
    property int rearmMargin: 10
    property bool warning: discharging && percent <= warningLevel
    property int alerted: 101

    function levelOf(percent: int): int {
        return percent <= criticalLevel ? criticalLevel : percent <= warningLevel ? warningLevel : 101;
    }

    function notifyLow(device: string, percent: int, level: int): void {}
}
