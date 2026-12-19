pragma Singleton

import QtQuick

// Inert OpenConnect mock for bar tests: isolates host OpenConnect profiles/tunnels.
QtObject {
    property bool present: false
    property bool connected: false
    property string phase: ""
}
