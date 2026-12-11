import QtQuick
import qs.config

// Glyphe de la barre (Symbols Nerd Font Mono, taille des espaces), avec au besoin le halo de l'espace affiché (THEME.md § 3) :
// `text-shadow 0 0 6px currentColor` de Waybar, reproduit par l'ombre floue (shadowBlur) du glyphe dessiné dans un Canvas (le
// flou de MultiEffect, approché par paliers, faisait un carré visible autour). Le module parent coupe le halo à ses limites
// (clip), pour ne pas déborder de la pilule sur le fond d'écran.
Text {
    id: root

    property bool glow: false

    font.family: Theme.font.icons
    font.pixelSize: Theme.font.workspaceGlyph

    Canvas {
        id: halo

        readonly property int margin: Theme.bar.workspaceGlowMargin

        visible: root.glow
        z: -1   // sous le glyphe
        x: -margin
        y: -margin
        width: root.width + 2 * margin
        height: root.height + 2 * margin

        onVisibleChanged: requestPaint()
        onAvailableChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()

        Connections {
            target: root
            function onColorChanged() {
                halo.requestPaint();
            }
            function onTextChanged() {
                halo.requestPaint();
            }
        }

        onPaint: {
            const ctx = getContext("2d");
            ctx.reset();
            ctx.font = `${root.font.pixelSize}px "${root.font.family}"`;
            ctx.fillStyle = root.color;
            ctx.shadowColor = root.color;
            ctx.shadowBlur = Theme.bar.workspaceGlowBlur;
            ctx.fillText(root.text, margin, margin + root.baselineOffset);
        }
    }
}
