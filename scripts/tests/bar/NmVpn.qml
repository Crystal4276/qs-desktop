pragma Singleton

import QtQuick

// Inert NmVpn mock for bar tests: isolates host NetworkManager VPN profiles.
QtObject {
    property bool present: false
    property int activeCount: 0
    property bool busy: false
}
