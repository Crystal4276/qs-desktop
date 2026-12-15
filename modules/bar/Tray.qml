import QtQuick
import Quickshell
import Quickshell.Services.SystemTray
import Quickshell.Widgets
import qs.config
import qs.services

// Zone de notification (Waybar `tray`) : icônes 32 px espacées de 5 px, padding horizontal 6 px ;
// éléments « passifs » masqués (défaut de Waybar). Ordre : celui d'enregistrement des applications.
// Applications : gauche ou droit → menu, présenté en carte (AppMenuPanel.qml), ou ContextMenu de l'application ; milieu →
// SecondaryActivate ; molette → Scroll(∓1), verticale ou horizontale (comme Waybar, sni/item.cpp).
Item {
    id: root

    // Applications remplacées par un module natif (identifiant StatusNotifier → module présent) : leur icône est masquée tant
    // que le module natif est là (ta demande du 2026-10-16 : pas de doublon ; ces applications tournent encore jusqu'à la phase 10).
    readonly property var replaced: ({
        "nm-applet": Network.managed,
        "blueman": Bluez.available,
        "udiskie": Disks.loaded,
        "NordVPN": Vpn.available
    })
    readonly property var items: SystemTray.items.values.filter(i => i.status !== Status.Passive && !replaced[i.id])
    readonly property bool shown: true   // la cloche des notifications est toujours là

    implicitWidth: row.implicitWidth + 2 * Theme.bar.trayPadding
    implicitHeight: Theme.bar.trayIconSize

    Row {
        id: row
        x: Theme.bar.trayPadding
        anchors.verticalCenter: parent.verticalCenter
        spacing: Theme.bar.traySpacing

        Repeater {
            model: ScriptModel {
                values: root.items
            }

            // Carte de l'application (AppMenuPanel.qml), comme les modules natifs : aperçu au survol, épinglée au clic gauche ou
            // droit (Steam, Spotify : leur menu est tout ce qu'elles offrent au clic).
            TrayButton {
                id: appButton

                required property SystemTrayItem modelData

                icon: modelData.icon
                panel: appPanel
                // Pas de menu D-Bus : menu de l'application elle-même (ContextMenu), comme Waybar.
                panelButtons: modelData.hasMenu ? Qt.LeftButton | Qt.RightButton : 0
                onOtherPressed: {
                    const p = appButton.mapToItem(null, appButton.width / 2, appButton.height);
                    modelData.display(appButton.QsWindow.window, p.x, p.y);
                }

                // Milieu (la zone d'aperçu ne prend que gauche et droit) : SecondaryActivate.
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.MiddleButton
                    onPressed: appButton.modelData.secondaryActivate()
                }

                WheelSteps {
                    onStep: direction => appButton.modelData.scroll(-direction, false)
                }

                WheelSteps {
                    orientation: Qt.Horizontal
                    onStep: direction => appButton.modelData.scroll(-direction, true)
                }

                AppMenuPanel {
                    id: appPanel
                    item: appButton.modelData
                }
            }
        }

        // Modules natifs, après les applications (remplacent l'icône NordVPN, nm-applet, udiskie, blueman ; phase 5).
        // VPN (NordVPN, Tailscale, ZeroTier ; ta demande du 2026-11-17 ; OpenConnect, NetworkManager : 2026-12-03) : icône
        // NordVPN (bleue connecté, grise en connexion ou en pause), sinon bouclier (ta demande du 2026-12-04) : vert de la charte
        // avec un tunnel OpenConnect ou NetworkManager, atténué sinon (Tailscale et ZeroTier, toujours allumés, n'y comptent
        // pas), alternant les deux pendant une connexion ou une déconnexion, au rythme du Bluetooth.
        TrayButton {
            id: vpnButton

            property bool blink: false
            // Action en cours d'ici (phase OpenConnect, `nmcli --wait`) : l'état NetworkManager lu toutes les 60 s serait périmé.
            readonly property bool busy: OpenConnect.phase !== "" || NmVpn.busy
            readonly property bool lit: busy ? blink : OpenConnect.connected || NmVpn.activeCount > 0

            visible: Vpn.available || Tailscale.installed || ZeroTier.present || OpenConnect.present || NmVpn.present
            icon: Vpn.active ? Vpn.icon : ""
            panel: vpnPanel

            Text {
                anchors.centerIn: parent
                visible: !Vpn.active
                text: Theme.icon.vpn
                font.family: Theme.font.icons
                font.pixelSize: Theme.bar.trayIconSize
                color: vpnButton.lit ? Theme.panel.accent : Theme.wifi.glyph
                opacity: vpnButton.lit ? 1 : Theme.panel.disabledOpacity
            }

            Timer {
                running: vpnButton.busy && !Vpn.active
                repeat: true
                interval: Theme.bluetooth.busyDuration / 2
                onTriggered: vpnButton.blink = !vpnButton.blink
                onRunningChanged: vpnButton.blink = false
            }
        }

        // Réseau (Ethernet et Wi-Fi, ta demande du 2026-11-17) : icône de la connexion principale (Network.primary) — filaire
        // (noms de nm-applet), ou glyphe Wi-Fi dessiné et animé (WifiIcon.qml, niveau du signal à la manière de GNOME). Sans
        // connexion : l'état du câble s'il est branché (sauf Wi-Fi en connexion) ou sans Wi-Fi, sinon celui du Wi-Fi
        // (Network.iconWired).
        TrayButton {
            visible: Network.shown
            icon: Network.iconWired ? Network.icon : ""
            panel: networkPanel

            WifiIcon {
                visible: !Network.iconWired
                anchors.fill: parent
                off: !Network.wifiUsable
                connecting: Network.connectedWifi === null && Network.connectingWifi !== null
                level: Network.connectedWifi ? Network.wifiLevel(Network.connectedWifi.signalStrength) : -1
                limited: Network.wifiLimited
            }
        }

        TrayButton {
            id: disksButton

            visible: Disks.drives.length > 0   // seulement avec un disque branché (ta demande du 2026-11-02)
            icon: "drive-removable-media-usb-panel"   // icône d'udiskie
            panel: disksPanel

            Component.onCompleted: BarState.register("disks", disksButton)
            Component.onDestruction: BarState.unregister("disks", disksButton)
        }

        // Action en cours (allumage, connexion…) : alterne entre allumé et connecté à chaque demi-cycle (GNOME, KDE).
        TrayButton {
            id: bluetoothButton

            property bool blink: false

            visible: Bluez.available
            icon: Bluez.trayIcon(blink)
            panel: bluetoothPanel

            Timer {
                running: Bluez.busy
                repeat: true
                interval: Theme.bluetooth.busyDuration / 2
                onTriggered: bluetoothButton.blink = !bluetoothButton.blink
                onRunningChanged: bluetoothButton.blink = false
            }
        }

        // Centre de notifications (Papirus : cloche, point bleu si non vues, barrée en « ne pas déranger »). Clic droit : bascule
        // « ne pas déranger » (ta demande du 2026-10-27).
        TrayButton {
            id: notificationsButton
            icon: Notifs.doNotDisturb ? "notification-disabled"
                : (Notifs.unseen || Reminders.active.length > 0) ? "notification-active" : "notification-inactive"
            panel: notificationsPanel
            panelButtons: Qt.LeftButton
            onOtherPressed: Notifs.setDoNotDisturb(!Notifs.doNotDisturb)

            Component.onCompleted: BarState.register("notifications", notificationsButton)
            Component.onDestruction: BarState.unregister("notifications", notificationsButton)
        }
    }

    VpnPanel {
        id: vpnPanel
    }

    NetworkPanel {
        id: networkPanel
    }

    DisksPanel {
        id: disksPanel
    }

    // Disque chiffré branché (Disks.pending) : le panneau des disques déjà ouvert l'affiche (épinglé s'il n'était qu'un aperçu) ;
    // sinon celui du tray de l'écran préféré (focalisé, sinon principal) s'ouvre. Jamais par-dessus un autre popup épinglé ni
    // l'outil de capture (saisie en cours qui serait perdue, clavier pris), ni pendant le verrouillage : ouvert à leur fin.
    // Décidé après coup (callLater) : pas pendant la diffusion qui ferme un popup, ni avant qu'un clic en ait ouvert un autre.
    readonly property var openDisksPanel: BarState.openList.find(p => p instanceof DisksPanel) ?? null
    readonly property bool promptHere: Disks.pending.length > 0 && !Screenshot.active && !Session.lockActive
        && (openDisksPanel ? openDisksPanel === disksPanel && disksPanel.previewing
            : !BarState.popupPinned && BarState.preferredButton("disks") === disksButton)
    onPromptHereChanged: if (promptHere) Qt.callLater(root.openPrompt)

    function openPrompt(): void {
        if (promptHere)
            disksPanel.openPrompt(disksButton);
    }

    BluetoothPanel {
        id: bluetoothPanel
    }

    NotificationsPanel {
        id: notificationsPanel
    }
}
