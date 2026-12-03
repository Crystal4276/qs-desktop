import QtQuick
import qs.config

// Glyphe partagé : la rotation échange aussi les dimensions réservées dans la ligne.
// Sur secteur sans charge : batterie décalée et prise `power-plug` de Material Design en badge (2/3, en bas à droite), entaillée
// dans la batterie comme `battery-lock` (THEME.md § 3). Canvas : la découpe (`destination-out`) se passe de shaders.
Item {
    id: root

    property int percent: 0
    property bool charging: false
    property bool plugged: false
    property bool warning: false
    property bool horizontal: false
    property alias pixelSize: glyph.font.pixelSize
    property alias color: glyph.color

    readonly property bool badge: plugged && !charging && !horizontal
    readonly property string plug: "M16,7V3H14V7H10V3H8V7C7,7 6,8 6,9V14.5L9.5,18V21H14.5V18L18,14.5V9C18,8 17,7 16,7Z"

    implicitWidth: horizontal ? glyph.implicitHeight : glyph.implicitWidth
    implicitHeight: horizontal ? glyph.implicitWidth : glyph.implicitHeight

    Text {
        id: glyph
        anchors.centerIn: parent
        visible: !root.badge
        text: root.charging ? Theme.icon.batteryCharging : Theme.level(Theme.icon.battery, root.percent)
        font.family: Theme.font.icons
        font.pixelSize: Theme.font.defaultIcon
        color: root.warning && !root.charging ? Theme.module.batteryWarning : Theme.module.battery
        rotation: root.horizontal ? 90 : 0
        onTextChanged: art.requestPaint()
        onColorChanged: art.requestPaint()
    }

    Canvas {
        id: art
        anchors.fill: glyph
        visible: root.badge
        onVisibleChanged: requestPaint()
        onAvailableChanged: requestPaint()
        onWidthChanged: requestPaint()

        onPaint: {
            const ctx = getContext("2d");
            const unit = width / 20;   // carré de 20 du glyphe
            ctx.reset();
            ctx.font = `${glyph.font.pixelSize}px "${glyph.font.family}"`;
            ctx.fillStyle = glyph.color;
            ctx.strokeStyle = glyph.color;
            ctx.fillText(glyph.text, -2 * unit, glyph.baselineOffset);
            ctx.translate(8 * unit, 6 * unit);
            ctx.scale(unit * 2 / 3, unit * 2 / 3);
            ctx.path = root.plug;
            // Entaille : la prise élargie de 1,5 (trait de 2 × 1,5 ÷ 2/3), puis la prise.
            ctx.globalCompositeOperation = "destination-out";
            ctx.lineWidth = 4.5;
            ctx.lineJoin = "round";
            ctx.fill();
            ctx.stroke();
            ctx.globalCompositeOperation = "source-over";
            ctx.fill();
        }
    }
}
