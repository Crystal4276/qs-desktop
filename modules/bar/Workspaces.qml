import QtQuick
import Quickshell
import qs.config
import qs.services
import qs.modules.controls

// Espaces de travail de l'écran de la barre (THEME.md § 3), précédés sous Hyprland de l'indicateur d'agrandissement.
// Boutons : exactement les numéros du bloc de cet écran (services/Outputs.qml), qu'ils existent ou non, pas la position
// instantanée des espaces (un espace créé ailleurs puis déplacé faisait sauter les pilules). Écart à Waybar : BACKLOG.md.
Item {
    id: root

    required property string output
    // Glyphes des espaces 1 à 9 du profil de la machine.
    readonly property var glyphs: Theme.icon.workspaces[Settings.profile]

    readonly property var shown: {
        const workspaces = Compositor.workspaces;
        return Outputs.blockFor(output).map(n => {
            const w = workspaces.find(w => w.number === n);
            if (!w)
                return {
                    number: n,
                    name: `${n}`,
                    output: output,
                    focused: false,
                    visible: false,
                    urgent: false,
                    empty: true,
                    persistent: true
                };
            // Affiché ou focalisé ailleurs, le temps qu'Outputs le ramène : pas de lueur ici. Écran pas encore connu (Hyprland :
            // créé à l'instant, `$mod+N`) : son état est montré tout de suite.
            const here = w.output === output || w.output === "";
            return Object.assign({}, w, {
                output: output,
                focused: w.focused && here,
                visible: w.visible && here,
                persistent: false
            });
        });
    }

    implicitWidth: row.implicitWidth
    implicitHeight: row.implicitHeight
    clip: true   // halos (espace affiché, indicateur) coupés aux limites du module

    Row {
        id: row
        height: parent.height

        // Indicateur d'agrandissement (Hyprland) : l'espace affiché sur cet écran contient-il une fenêtre agrandie (`Super+Tab`) ?
        // Le plein écran recouvre la barre : seul l'agrandissement se voit ici. Sous Sway, les onglets du mode `tabbed` le montrent.
        Item {
            id: indicator

            readonly property bool maximized: root.shown.some(w => w.visible && w.maximized)

            visible: Compositor.isHyprland
            width: indicatorGlyph.implicitWidth + 2 * Theme.bar.workspacePadding
            height: row.height

            GlowGlyph {
                id: indicatorGlyph
                anchors.centerIn: parent
                text: indicator.maximized ? Theme.icon.maximized : Theme.icon.tiled
                color: Theme.module.layoutIndicator
                glow: indicator.maximized
            }
        }

        Repeater {
            // ScriptModel : boutons conservés d'un changement à l'autre (survol gardé), données mises à jour sur place.
            model: ScriptModel {
                values: root.shown
                objectProp: "number"
            }

            Item {
                id: button

                required property var modelData
                required property int index

                // Chaque barre reprend les premières couleurs du thème ; index -1 pendant le retrait d'un bouton.
                readonly property color positionColor: Theme.module.workspaces[Math.max(0, Math.min(index, Theme.module.workspaces.length - 1))]
                readonly property color glyphColor: modelData.visible || hover.hovered || !modelData.empty ? positionColor : Theme.module.workspaceEmpty

                width: glyph.implicitWidth + 2 * Theme.bar.workspacePadding
                height: row.height

                Rectangle {
                    anchors.fill: parent
                    visible: hover.hovered
                    radius: Theme.bar.workspaceHoverRadius
                    color: Qt.alpha(button.positionColor, Theme.bar.workspaceHoverAlpha)
                }

                // Espace affiché sur cet écran (Waybar : seulement le focalisé ; ton choix du 2026-10-16 : un par écran) : halo.
                GlowGlyph {
                    id: glyph
                    anchors.centerIn: parent
                    text: button.modelData.number >= 1 && button.modelData.number <= root.glyphs.length
                        ? root.glyphs[button.modelData.number - 1] : button.modelData.name
                    color: button.glyphColor
                    glow: button.modelData.visible
                }

                HoverHandler {
                    id: hover
                }

                // Espace persistant (n'existe nulle part) : créé directement sur l'écran de cette barre, pas sur l'écran focalisé
                // d'où il faudrait ensuite le déplacer.
                TapHandler {
                    onTapped: Compositor.focusWorkspace(button.modelData.number, button.modelData.persistent ? root.output : "")
                }
            }
        }
    }

    // Molette : espace précédent (haut) / suivant (bas) parmi ceux de cette barre, avec bouclage ;
    // sans effet si l'espace focalisé n'est pas sur cet écran (comportement de Waybar).
    WheelSteps {
        onStep: direction => {
            const list = root.shown;
            const i = list.findIndex(w => w.focused);
            if (i >= 0)
                Compositor.focusWorkspace(list[(i - direction + list.length) % list.length].number, "");
        }
    }
}
