import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import Quickshell.Widgets
import qs.config
import qs.services

// Miniature d'un espace de la vue d'ensemble : si l'espace est vide, fond d'écran de son écran + bord vert au survol ; s'il
// contient des fenêtres, seules les fenêtres (ou la capture de l'écran sur les espaces affichés sous Sway, recadrée sans la
// barre) sont dessinées ; pendant un glisser-déposer, cadre vert sur l'espace cible. Un clic sur le vide affiche l'espace.
// Les fenêtres et les pastilles de numéro sont portées directement par OverviewWindow (les WindowThumb restent vivants lors
// d'un glisser-déposer entre espaces, sans recréer ScreencopyView).
Item {
    id: root

    required property var workspace       // { number, x, y, width, height, output } (OverviewWindow.layout)
    required property int visibleCount    // fenêtres visibles sur cet espace
    required property bool hovered        // cet espace vide est survolé à la souris
    required property var contentBox      // zone utile (px logiques sur l'écran) mappée dans la miniature (Sway screenCapture)
    required property bool active         // vue ouverte (ou sur le point de l'être) : captures en cours
    required property bool loading        // Sway : arbre en cours de lecture à l'ouverture (évite un flash de fond sur espaces occupés)
    required property bool frozen         // écran de la vue (capture d'une seule image, avant l'affichage)
    required property bool screenCapture  // Sway : capture d'écran affichée sur cet espace
    required property real viewScale      // échelle unique de la vue (panorama partagé dans QPixmapCache entre colonnes)
    required property real pixelRatio     // échelle de l'écran de la vue (images décodées à sa taille)
    required property bool dragging       // glisser-déposer en cours dans la vue
    required property bool dropTarget     // cet espace est la destination survolée pendant un glisser-déposer

    // Surface visible seulement vue ouverte pour un espace vide (fond d'écran) ou une capture d'écran Sway ; sinon, les fenêtres seules.
    readonly property bool showWallpaper: active && !loading && visibleCount === 0 && !screenCapture
    readonly property bool showSurface: showWallpaper || screenCapture
    // Bord de sélection sur l'espace : pendant un glisser-déposer, seulement l'espace cible ; sinon espace vide survolé.
    readonly property bool highlighted: dragging ? dropTarget : visibleCount === 0 && hovered
    // Figé vue fermée : parcourir le sélecteur de fonds ne décode pas les miniatures cachées.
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
    signal emptyHovered(point at)
    signal emptyExited

    // Écran de la vue (Sway) : image prise à l'ouverture, avant l'affichage (ScreencopyView en prend une en créant son contexte,
    // la source n'étant posée que vue ouverte : l'image est neuve).
    readonly property bool captureReady: !(screenCapture && frozen) || screenView.hasContent

    x: workspace.x
    y: workspace.y
    width: workspace.width
    height: workspace.height
    z: highlighted ? 1 : 0

    // Ombre analytique (sans FBO ni re-floutage des trames ScreencopyView en direct).
    RectangularShadow {
        anchors.fill: parent
        visible: root.showSurface
        radius: Theme.overview.radius
        blur: Theme.overview.shadowBlur
        color: Theme.overview.shadow
    }

    ClippingRectangle {
        anchors.fill: parent
        visible: root.showSurface
        radius: Theme.overview.radius
        color: Theme.overview.background

        // Fond de l'écran (espace vide seulement) : zone sous la barre, recadrée comme WallpaperView.
        Image {
            readonly property real k: root.width / root.workspace.output.width
            readonly property real barOffset: root.workspace.output.height > Theme.bar.exclusiveZone ? Theme.bar.exclusiveZone : 0
            visible: root.showWallpaper
            x: (root.bounds.x - root.workspace.output.x) * k
            y: (root.bounds.y - root.workspace.output.y - barOffset) * k
            width: root.bounds.width * k
            height: root.bounds.height * k
            source: root.showWallpaper ? (root.wallpaper?.kind === "panorama" ? Wallpapers.panorama.source : root.wallpaper?.source ?? "") : ""
            fillMode: Image.PreserveAspectCrop
            sourceSize: Qt.size(Math.ceil(root.bounds.width * root.viewScale * root.pixelRatio),
                Math.ceil(root.bounds.height * root.viewScale * root.pixelRatio))
            asynchronous: true
            retainWhileLoading: true
        }

        // Sway : capture de l'écran alignée sur `contentBox` (la barre du haut et les marges externes sont rognées).
        ScreencopyView {
            id: screenView
            readonly property var box: root.contentBox ?? { x: 0, y: 0, width: root.workspace.output.width, height: root.workspace.output.height }
            readonly property real sx: box.width > 0 ? root.width / box.width : 1
            readonly property real sy: box.height > 0 ? root.height / box.height : 1
            x: -box.x * sx
            y: -box.y * sy
            width: root.workspace.output.width * sx
            height: root.workspace.output.height * sy
            visible: root.screenCapture
            captureSource: root.screenCapture && root.active ? Quickshell.screens.find(s => s.name === root.workspace.output.name) ?? null : null
            live: root.active && !root.frozen
        }
    }

    // Zone souris toujours active sous les fenêtres (z 0..1 vs 11..15) : clic sur un espace vide ou l'écart entre fenêtres.
    MouseArea {
        id: emptyArea
        anchors.fill: parent
        hoverEnabled: true
        onEntered: if (root.visibleCount === 0 && !root.dragging) root.emptyHovered(mapToItem(null, mouseX, mouseY))
        onPositionChanged: mouse => {
            if (root.visibleCount === 0 && !root.dragging)
                root.emptyHovered(mapToItem(null, mouse.x, mouse.y));
        }
        onExited: root.emptyExited()
        onClicked: if (!root.dragging) root.emptyClicked()
    }

    Rectangle {
        anchors.fill: parent
        visible: root.showSurface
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
