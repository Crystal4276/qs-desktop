import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import Quickshell.Widgets
import qs.config
import qs.services

// Miniature d'un espace de la vue d'ensemble : fond d'écran de son écran, fenêtres (WindowThumb), pastille du numéro, bord vert
// pour l'espace focalisé ; un clic sur le vide affiche l'espace. Sway : l'espace affiché sur son écran montre la capture de cet
// écran (en direct ; figée pour l'écran de la vue, dont la capture en direct montrerait la vue elle-même).
Item {
    id: root

    required property var workspace       // { number, x, y, width, height, output } (OverviewWindow.layout)
    required property var entries         // fenêtres de cet espace (OverviewWindow.entries)
    required property string selectedId
    required property bool active         // vue ouverte (ou sur le point de l'être) : captures en cours
    required property bool frozen         // écran de la vue (capture d'une seule image, avant l'affichage)
    required property int frozenNumber    // espace affiché sur cet écran à l'ouverture
    required property real pixelRatio     // échelle de l'écran de la vue (images décodées à sa taille)
    required property bool dragging       // glisser-déposer en cours dans la vue
    required property string draggedId    // fenêtre en cours de déplacement ("" si aucun)
    required property bool dropTarget     // cet espace est la destination survolée pendant un glisser-déposer

    readonly property var info: Compositor.workspaces.find(w => w.number === workspace.number) ?? null
    readonly property bool shown: info?.visible ?? false   // affiché sur son écran (un par écran) : pastille verte
    // Bord de sélection sur l'espace : pendant un glisser-déposer, seulement l'espace cible ; sinon vide survolé, ou fenêtre seule
    // visible (sélectionnée, ou vide autour d'elle survolé ; rendu plus net qu'un cadre sur une fenêtre qui le remplit ; onglets
    // cachés dessous comptés avec elle). Plusieurs fenêtres visibles : sélection sur les fenêtres seulement.
    readonly property int visibleCount: entries.filter(e => !e.window.hidden).length
    readonly property bool highlighted: dragging ? dropTarget
        : visibleCount <= 1 && emptyArea.containsMouse
            || visibleCount === 1 && entries.some(e => e.window.id === selectedId)
    // Sway : espace affiché sur son écran ; sur l'écran de la vue, celui de l'ouverture seulement (affiché ensuite : la capture
    // montrerait la vue elle-même, tuiles à la place).
    readonly property bool screenCapture: Compositor.isSway && (info?.visible ?? false) && (!frozen || workspace.number === frozenNumber)
    readonly property var wallpaper: Wallpapers.forOutput(workspace.output, Compositor.outputs)
    // Surface couverte par l'image : l'écran, ou tous les écrans (panorama, recadré comme WallpaperView), en px logiques.
    readonly property var bounds: {
        const all = wallpaper?.kind === "panorama" ? Compositor.outputs : [workspace.output];
        const left = Math.min(...all.map(o => o.x)), top = Math.min(...all.map(o => o.y));
        return {
            x: left,
            y: top,
            width: Math.max(...all.map(o => o.x + o.width)) - left,
            height: Math.max(...all.map(o => o.y + o.height)) - top
        };
    }

    signal windowClicked(var entry)
    signal windowHovered(var entry, point at)
    signal windowDragStarted(var entry, point pressAt, point at)
    signal windowDragMoved(point at)
    signal windowDragEnded(point at)
    signal windowDragCanceled
    signal emptyClicked

    // Écran de la vue (Sway) : image prise à l'ouverture, avant l'affichage (ScreencopyView en prend une en créant son contexte,
    // la source n'étant posée que vue ouverte : l'image est neuve).
    readonly property bool captureReady: !(screenCapture && frozen) || screenView.hasContent

    // Pour scripts/test-overview.py : titres des fenêtres dont l'aperçu Hyprland n'a pas de contenu.
    function missingPreviews(): var {
        const missing = [];
        for (let i = 0; i < windowThumbs.count; i++) {
            const item = windowThumbs.itemAt(i);
            if (item && !item.previewReady)
                missing.push(item.entry.window.title);
        }
        return missing;
    }

    x: workspace.x
    y: workspace.y
    width: workspace.width
    height: workspace.height
    z: dropTarget || (!dragging && entries.some(e => e.window.id === selectedId)) ? 1 : 0

    ClippingRectangle {
        anchors.fill: parent
        radius: Theme.overview.radius
        color: Theme.overview.background
        layer.enabled: true
        layer.effect: MultiEffect {
            shadowEnabled: true
            shadowColor: Theme.overview.shadow
            blurMax: Theme.overview.shadowBlur
        }

        // Fond de l'écran : image étalée sur `bounds`, dont la miniature montre la part de son écran.
        Image {
            readonly property real k: root.width / root.workspace.output.width
            x: (root.bounds.x - root.workspace.output.x) * k
            y: (root.bounds.y - root.workspace.output.y) * k
            width: root.bounds.width * k
            height: root.bounds.height * k
            source: root.wallpaper?.kind === "panorama" ? Wallpapers.panorama.source : root.wallpaper?.source ?? ""
            fillMode: Image.PreserveAspectCrop
            sourceSize: Qt.size(Math.ceil(width * root.pixelRatio), Math.ceil(height * root.pixelRatio))
            asynchronous: true
            retainWhileLoading: true
        }

        ScreencopyView {
            id: screenView
            anchors.fill: parent
            visible: root.screenCapture
            captureSource: root.screenCapture && root.active ? Quickshell.screens.find(s => s.name === root.workspace.output.name) ?? null : null
            live: root.active && !root.frozen
        }

        MouseArea {
            id: emptyArea
            anchors.fill: parent
            hoverEnabled: true
            onClicked: if (!root.dragging) root.emptyClicked()
        }
    }

    Rectangle {
        anchors.fill: parent
        radius: Theme.overview.radius
        color: "transparent"
        border.width: Theme.overview.border
        border.color: Theme.overview.borderColor
    }

    // Bord de sélection autour de l'espace (comme le cadre d'une fenêtre) : aucune fenêtre ne le cache, les icônes à cheval sur
    // le bas passent devant.
    Rectangle {
        anchors.fill: parent
        anchors.margins: -Theme.overview.selectedBorder
        visible: root.highlighted
        radius: Theme.overview.radius + Theme.overview.selectedBorder
        color: "transparent"
        border.width: Theme.overview.selectedBorder
        border.color: Theme.overview.current
    }

    Repeater {
        id: windowThumbs
        model: ScriptModel {
            values: root.entries
            objectProp: "key"
        }

        WindowThumb {
            required property var modelData
            entry: modelData
            selected: modelData.window.id === root.selectedId
            active: root.active
            underCapture: root.screenCapture
            captionWidth: root.width
            framed: root.visibleCount > 1
            dragging: root.dragging
            dragged: modelData.window.id === root.draggedId
            onClicked: root.windowClicked(modelData)
            onHovered: at => root.windowHovered(modelData, at)
            onDragStarted: (pressAt, at) => root.windowDragStarted(modelData, pressAt, at)
            onDragMoved: at => root.windowDragMoved(at)
            onDragEnded: at => root.windowDragEnded(at)
            onDragCanceled: root.windowDragCanceled()
        }
    }

    Rectangle {
        x: Theme.overview.pillMargin
        y: Theme.overview.pillMargin
        width: number.implicitWidth + 2 * Theme.overview.pillPaddingH
        height: number.implicitHeight + 2 * Theme.overview.pillPaddingV
        radius: Theme.squareSurfaceCorners ? 0 : height / 2
        color: root.shown ? Theme.overview.current : Theme.overview.numberBackground
        z: 5

        Text {
            id: number
            anchors.centerIn: parent
            text: root.workspace.number
            font.family: Theme.font.text
            font.pixelSize: Theme.overview.numberPx
            font.bold: true
            color: root.shown ? Theme.overview.currentNumberText : Theme.overview.numberText
        }
    }
}
