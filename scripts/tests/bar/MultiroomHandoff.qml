pragma Singleton

import QtQuick

// Minimal MultiroomHandoff mock for bar tests: isolates Quickshell.Services.Pipewire.
QtObject {
    readonly property bool canControlAirplay: false
    function controlAirplay(action: string): bool { return false; }
}
