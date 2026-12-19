import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services
import qs.modules.controls

// VPN de NetworkManager dans l'onglet VPN du panneau VPN, sous OpenConnect (services/NmVpn.qml) : profils VPN et WireGuard de NetworkManager, un interrupteur
// chacun. Création et réglages : éditeur de connexions (panneau réseau).
ColumnLayout {
    id: root

    Layout.fillWidth: true
    spacing: Theme.panel.spacing

    function stateText(profile: var): string {
        return ({ activated: "Connected", activating: "Connecting…", deactivating: "Disconnecting…" })[profile.state] ?? "Disconnected";
    }

    PanelSection {
        text: `NetworkManager connections · ${NmVpn.activeCount} active`
    }

    PanelSection {
        visible: NmVpn.error !== ""
        text: NmVpn.error
        color: Theme.panel.warning
        wrapMode: Text.Wrap
    }

    Repeater {
        model: ScriptModel {
            values: NmVpn.profiles
            objectProp: "uuid"
        }

        PanelRow {
            id: row

            required property var modelData
            readonly property bool on: modelData.state === "activated" || modelData.state === "activating"

            icon: "network-vpn"
            text: modelData.name
            subtext: `${modelData.type === "wireguard" ? "WireGuard" : "VPN"} · ${root.stateText(modelData)}`
            active: modelData.state === "activated"
            enabled: !NmVpn.busy
            onClicked: NmVpn.setActive(modelData.uuid, !on)

            // Atténué avec sa ligne (PanelRow) : pas d'opacité propre.
            PanelSwitch {
                checked: row.on
                onToggled: checked => NmVpn.setActive(modelData.uuid, checked)
            }
        }
    }
}
