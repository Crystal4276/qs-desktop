import QtQuick
import qs.config
import qs.services

// Batterie (Waybar `battery`, pour le laptop) : 12 paliers (seuils de getIcon de Waybar), icône de charge
// en charge, prise en badge sur secteur sans charge ; turquoise, rouge à 30 % ou moins en décharge. Masquée sans batterie de portable.
// Taille : celle du texte GTK par défaut (aucune taille dans style.css, THEME.md § 3).
Item {
    id: root

    // Premier / dernier module affiché de sa pilule (renseignés par Bar.qml).
    property bool leading: true
    property bool trailing: true

    readonly property alias hovered: area.hovered
    readonly property alias buttons: area.buttons
    function toggle(): void { BarState.load("battery")?.toggle(root, root.buttons); }

    readonly property bool shown: Battery.available
    readonly property int leftPadding: leading ? Theme.bar.modulePadding : Theme.bar.traySpacing
    readonly property int rightPadding: trailing ? Theme.bar.modulePadding : 0

    implicitWidth: leftPadding + label.implicitWidth + rightPadding
    implicitHeight: label.implicitHeight + 2 * Theme.bar.modulePadding

    BatteryIcon {
        id: label
        anchors.verticalCenter: parent.verticalCenter
        x: root.leftPadding
        percent: Battery.percent
        charging: Battery.charging
        plugged: Battery.plugged
        warning: Battery.warning
    }
    PreviewArea {
        id: area
        button: root
        panel: BarState.loaders.battery?.item ?? null
        onPreviewRequested: BarState.load("battery")?.preview(root, root.buttons)
        onToggleRequested: root.toggle()
    }
    Component.onCompleted: BarState.register("battery", root)
    Component.onDestruction: BarState.unregister("battery", root)
}
