pragma Singleton

import QtQuick

// Configurable SystemStats mock for deterministic CPU and RAM bar widths.
QtObject {
    property int cpuUsage: 25
    property real memUsed: 16
    property real memTotal: 64
    property real swapUsed: 0
    property real swapTotal: 0
    readonly property var memoryTexts: Array.from({ length: Number(memTotal.toFixed(0)) + 1 }, (_, i) => ` ${i}G`)
}
