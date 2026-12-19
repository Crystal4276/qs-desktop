import QtQuick
import qs.config
import qs.services
import qs.modules.controls

// Rétroéclairage (Waybar `backlight`, pour le laptop) : 9 paliers (getIcon de Waybar), pêche.
// Molette : ±5 % par cran (comme les touches et la molette du volume). Masqué sans rétroéclairage. Taille : celle du texte
// GTK par défaut (THEME.md § 3).
Item {
    id: root

    // Premier / dernier module affiché de sa pilule (renseignés par Bar.qml).
    property bool leading: true
    property bool trailing: true

    readonly property bool shown: Brightness.available
    readonly property int leftPadding: leading ? Theme.bar.modulePadding : Theme.bar.traySpacing
    readonly property int rightPadding: trailing ? Theme.bar.modulePadding : 0

    implicitWidth: leftPadding + label.implicitWidth + rightPadding
    implicitHeight: label.implicitHeight + 2 * Theme.bar.modulePadding

    Text {
        id: label
        anchors.verticalCenter: parent.verticalCenter
        x: root.leftPadding
        text: Theme.level(Theme.icon.backlight, Brightness.percent)
        font.family: Theme.font.icons
        font.pixelSize: Theme.font.defaultIcon
        color: Theme.module.backlight
    }

    WheelSteps {
        onStep: direction => Brightness.step(5 * direction)
    }
}
