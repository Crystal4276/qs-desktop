import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services

// OpenConnect dans l'onglet Profiles du panneau VPN (services/OpenConnect.qml) : une carte par profil (interrupteur, état,
// détails du tunnel) ; à l'allumage, le mot de passe du trousseau, sinon demandé dans la carte (premier, ou refusé : raison
// affichée), puis l'éventuelle validation MFA (téléphone). Un seul tunnel : les autres profils sont inactifs pendant qu'un
// tunnel est monté.
ColumnLayout {
    id: root

    Layout.fillWidth: true
    spacing: Theme.panel.spacing

    function submit(profile: var, field: Item): void {
        if (field.text === "")
            return;
        OpenConnect.connect(profile, field.text);
        field.text = "";
    }

    PanelSection {
        text: "OpenConnect"
    }

    PanelSection {
        visible: OpenConnect.error !== ""
        text: OpenConnect.error
        color: Theme.panel.warning
        wrapMode: Text.Wrap
    }

    PanelSection {
        visible: !OpenConnect.ready
        text: "Read only: install the tunnel helper once to connect from here —\nscripts/openconnect-setup.sh install"
        wrapMode: Text.Wrap
    }

    PanelSection {
        visible: OpenConnect.profiles.length === 0
        text: `No profile: add yours to ${OpenConnect.profilesPath} (README.md)`
        wrapMode: Text.Wrap
    }

    // Tunnel monté hors des profils (profil retiré du fichier depuis).
    PanelCard {
        visible: OpenConnect.connected && OpenConnect.activeProfile === null

        CardHeader {
            icon: "network-vpn"
            title: OpenConnect.hostOf(OpenConnect.server) || "OpenConnect"
            active: true
            status: OpenConnect.phase === "stop" ? "Disconnecting…" : `Connected · ${OpenConnect.address}`

            PanelSwitch {
                enabled: OpenConnect.ready && OpenConnect.phase === ""
                opacity: enabled ? 1 : Theme.panel.disabledOpacity
                checked: true
                onToggled: OpenConnect.disconnect()
            }
        }
    }

    Repeater {
        model: ScriptModel {
            values: OpenConnect.profiles
            objectProp: "name"
        }

        PanelCard {
            id: card

            required property var modelData
            readonly property bool current: OpenConnect.activeProfile?.name === modelData.name
            readonly property bool working: OpenConnect.workingProfile === modelData.name
            readonly property bool asked: OpenConnect.askProfile === modelData.name

            CardHeader {
                icon: "network-vpn"
                iconOpacity: card.current ? 1 : Theme.panel.disabledOpacity
                title: card.modelData.name
                active: card.current
                status: card.working && OpenConnect.phase === "auth" ? "Signing in… approve on your phone if asked"
                    : card.working && OpenConnect.phase === "tunnel" ? "Starting the tunnel…"
                    : card.working && OpenConnect.phase === "stop" ? "Disconnecting…"
                    : card.current ? `Connected · ${OpenConnect.address}`
                    : `Disconnected · ${OpenConnect.hostOf(card.modelData.server)}`

                PanelButton {
                    visible: card.working && OpenConnect.phase === "auth"
                    text: "Cancel"
                    onClicked: OpenConnect.cancel()
                }

                PanelSwitch {
                    visible: !(card.working && OpenConnect.phase === "auth")
                    enabled: OpenConnect.ready && OpenConnect.phase === "" && (card.current || !OpenConnect.connected)
                    opacity: enabled ? 1 : Theme.panel.disabledOpacity
                    checked: card.current || card.asked || card.working
                    onToggled: checked => {
                        if (card.current)
                            OpenConnect.disconnect();
                        else if (checked)
                            OpenConnect.start(card.modelData);
                        else
                            OpenConnect.dismissAsk();
                    }
                }
            }

            DetailsGrid {
                shownWhen: card.current
                rows: [
                    ["Server", OpenConnect.hostOf(OpenConnect.server)],
                    ["Group", card.modelData.group],
                    ["User", card.modelData.user],
                    ["IPv4 address", OpenConnect.address],
                    ["Connected since", OpenConnect.since ? Qt.formatDateTime(OpenConnect.since, "HH:mm") : ""]
                ]
            }

            PanelSection {
                visible: card.asked && OpenConnect.askReason !== ""
                text: OpenConnect.askReason === "changed" ? "The saved password was refused: it may have changed. Enter the new one."
                    : "Wrong password"
                color: Theme.panel.warning
                wrapMode: Text.Wrap
            }

            PanelField {
                id: password
                visible: card.asked
                password: true
                error: OpenConnect.askReason !== ""
                onVisibleChanged: if (visible) Qt.callLater(focusInput)   // demandé par l'interrupteur ou après un refus
                placeholder: card.modelData.user ? `Password for ${card.modelData.user}` : "Password"
                onAccepted: root.submit(card.modelData, password)
            }

            RowLayout {
                visible: card.asked
                Layout.fillWidth: true

                Item {
                    Layout.fillWidth: true
                }

                PanelButton {
                    text: "Cancel"
                    onClicked: {
                        password.text = "";
                        OpenConnect.dismissAsk();
                    }
                }

                PanelButton {
                    text: "Connect"
                    enabled: password.text !== ""
                    onClicked: root.submit(card.modelData, password)
                }
            }
        }
    }
}
