pragma Singleton

import QtQuick

// Inert Tailscale mock for bar tests: isolates host tailscale installation.
QtObject {
    property bool installed: false
    property bool running: false
}
