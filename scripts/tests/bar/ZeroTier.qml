pragma Singleton

import QtQuick

// Inert ZeroTier mock for bar tests: isolates host ZeroTier state.
QtObject {
    property bool present: false
    property int connectedCount: 0
}
