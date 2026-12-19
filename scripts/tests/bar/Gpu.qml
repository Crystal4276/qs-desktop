pragma Singleton

import QtQuick

// Configurable GPU mock for deterministic bar sizing tests.
QtObject {
    property bool available: true
    property int usage: 42
    property int temperature: 55
    property string vendor: ""
    property string cardPath: ""
    property var intelStats: null
    property bool useSmi: false
    property bool smiAnswers: true
}
