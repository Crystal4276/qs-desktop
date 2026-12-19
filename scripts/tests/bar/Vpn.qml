pragma Singleton

import QtQuick

// Inert NordVPN mock for bar tests: never invokes nordvpn.
QtObject {
    property bool available: false
    property bool active: false
    property string icon: "network-vpn"
}
