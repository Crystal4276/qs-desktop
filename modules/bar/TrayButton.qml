import QtQuick
import qs.config

// Bouton d'un module natif du tray (VPN, réseau, disques, Bluetooth, notifications) : même taille que les icônes d'applications ;
// icône du thème (`icon`) ou glyphe dessiné en contenu (Wi-Fi). Survol : aperçu du panneau après un court arrêt sur l'icône ; un
// appui (gauche ou droit, sauf `panelButtons` réduit : l'autre émet `otherPressed`) l'épingle, l'ouvre ou le ferme
// (PreviewArea.qml, Panel.qml).
// Panneau partagé chargé à la première ouverture (`panelKind`, BarState / Panels.qml), ou panneau dédié (`panel`, disques / applications).
Item {
    id: root

    property string icon: ""
    property Panel panel: null
    property string panelKind: ""
    readonly property var resolvedPanel: panelKind !== "" ? (BarState.loaders[panelKind]?.item ?? null) : panel
    default property alias content: glyph.data
    readonly property alias hovered: area.hovered
    readonly property alias buttons: area.buttons
    property alias panelButtons: area.panelButtons
    signal otherPressed(int button)

    function loadPanel(): var {
        return panelKind !== "" ? BarState.load(panelKind) : panel;
    }

    // Ouvert sans clic (BarState.toggleFromShortcut) : comme un clic gauche.
    function toggle(): void {
        loadPanel()?.toggle(root, buttons);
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
        panel: root.resolvedPanel
        onPreviewRequested: root.loadPanel()?.preview(root, root.buttons)
        onToggleRequested: root.toggle()
        onOtherPressed: button => root.otherPressed(button)
    }

    Component.onCompleted: {
        if (panelKind !== "")
            BarState.register(panelKind, root);
    }
    Component.onDestruction: {
        if (panelKind !== "")
            BarState.unregister(panelKind, root);
    }
}
