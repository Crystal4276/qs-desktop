import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import Quickshell.Widgets
import qs.config
import qs.services

// Miniature d'un espace de la vue d'ensemble : fond d'écran de son écran, bord vert au survol / dépôt ; un clic sur le vide
// affiche l'espace. Sway : l'espace affiché sur son écran montre la capture de cet écran (en direct ; figée pour l'écran de la
// vue, dont la capture en direct montrerait la vue elle-même). Les fenêtres et les pastilles de numéro sont portées directement
// par OverviewWindow (les WindowThumb restent vivants lors d'un glisser-déposer entre espaces, sans recréer ScreencopyView).
Item {
    id: root

    required property var workspace       // { number, x, y, width, height, output } (OverviewWindow.layout)
    required property int visibleCount    // fenêtres visibles sur cet espace
    required property bool hasSelected    // la fenêtre sélectionnée est sur cet espace
    required property bool active         // vue ouverte (ou sur le point de l'être) : captures en cours
    required property bool frozen         // écran de la vue (capture d'une seule image, avant l'affichage)
    required property bool screenCapture  // Sway : capture d'écran affichée sur cet espace
    required property real viewScale      // échelle unique de la vue (panorama partagé dans QPixmapCache entre colonnes)
    required property real pixelRatio     // échelle de l'écran de la vue (images décodées à sa taille)
    required property bool dragging       // glisser-déposer en cours dans la vue
    required property bool dropTarget     // cet espace est la destination survolée pendant un glisser-déposer

    // Bord de sélection sur l'espace : pendant un glisser-déposer, seulement l'espace cible ; sinon vide survolé, ou fenêtre seule
    // visible (sélectionnée, ou vide autour d'elle survolé ; rendu plus net qu'un cadre sur une fenêtre qui le remplit ; onglets
    // cachés dessous comptés avec elle). Plusieurs fenêtres visibles : sélection sur les fenêtres seulement.
    readonly property bool highlighted: dragging ? dropTarget
        : visibleCount <= 1 && emptyArea.containsMouse || visibleCount === 1 && hasSelected
    // Figé vue fermée : parcourir le sélecteur de fonds ne décode pas les 9 miniatures cachées.
    readonly property var liveWallpaper: Wallpapers.forOutput(workspace.output, Compositor.outputs)
    property var wallpaper: null
    Component.onCompleted: if (active) wallpaper = liveWallpaper
    onActiveChanged: if (active) wallpaper = liveWallpaper
    onLiveWallpaperChanged: if (active) wallpaper = liveWallpaper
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

    signal emptyClicked

    // Écran de la vue (Sway) : image prise à l'ouverture, avant l'affichage (ScreencopyView en prend une en créant son contexte,
    // la source n'étant posée que vue ouverte : l'image est neuve).
    readonly property bool captureReady: !(screenCapture && frozen) || screenView.hasContent

    x: workspace.x
    y: workspace.y
    width: workspace.width
    height: workspace.height
    z: dropTarget || (!dragging && hasSelected) ? 1 : 0

    // Ombre analytique (sans FBO ni re-floutage des trames ScreencopyView en direct).
    RectangularShadow {
        anchors.fill: parent
        radius: Theme.overview.radius
        blur: Theme.overview.shadowBlur
        color: Theme.overview.shadow
    }

    ClippingRectangle {
        anchors.fill: parent
        radius: Theme.overview.radius
        color: Theme.overview.background

        // Fond de l'écran : image étalée sur `bounds`, dont la miniature montre la part de son écran.
        Image {
            readonly property real k: root.width / root.workspace.output.width
            x: (root.bounds.x - root.workspace.output.x) * k
            y: (root.bounds.y - root.workspace.output.y) * k
            width: root.bounds.width * k
            height: root.bounds.height * k
            source: root.wallpaper?.kind === "panorama" ? Wallpapers.panorama.source : root.wallpaper?.source ?? ""
            fillMode: Image.PreserveAspectCrop
            sourceSize: Qt.size(Math.ceil(root.bounds.width * root.viewScale * root.pixelRatio),
                Math.ceil(root.bounds.height * root.viewScale * root.pixelRatio))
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
        radius: Theme.squareSurfaceCorners ? 0 : Theme.overview.radius + Theme.overview.selectedBorder
        color: "transparent"
        border.width: Theme.overview.selectedBorder
        border.color: Theme.overview.current
    }
}
