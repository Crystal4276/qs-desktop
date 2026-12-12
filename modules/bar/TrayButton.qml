import QtQuick
import qs.config

// Bouton d'un module natif du tray (VPN, réseau, disques, Bluetooth, notifications) : même taille que les icônes d'applications ;
// icône du thème (`icon`) ou glyphe dessiné en contenu (Wi-Fi). Survol : aperçu du panneau après un court arrêt sur l'icône ; un
// appui (gauche ou droit, sauf `panelButtons` réduit : l'autre émet `otherPressed`) l'épingle, l'ouvre ou le ferme
// (PreviewArea.qml, Panel.qml).
Item {
    id: root

    property string icon: ""
    property Panel panel
    default property alias content: glyph.data
    readonly property alias hovered: area.hovered
    readonly property alias buttons: area.buttons
    property alias panelButtons: area.panelButtons
    signal otherPressed(int button)

    // Ouvert sans clic (BarState.toggleFromShortcut) : comme un clic gauche.
    function toggle(): void {
        panel.toggle(root, buttons);
    }

    implicitWidth: Theme.bar.trayIconSize
    implicitHeight: Theme.bar.trayIconSize

    TrayIcon {
        anchors.fill: parent
        visible: root.icon !== ""
        source: root.icon
    }

    Item {
        id: glyph
        anchors.fill: parent
    }

    PreviewArea {
        id: area
        button: root
        panel: root.panel
        onPreviewRequested: root.panel.preview(root, root.buttons)
        onToggleRequested: root.panel.toggle(root, root.buttons)
        onOtherPressed: button => root.otherPressed(button)
    }
}
