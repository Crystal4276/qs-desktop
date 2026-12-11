import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import Quickshell.Widgets
import qs.config
import qs.services

// Une fenêtre dans la miniature de son espace : aperçu en direct (Hyprland), rien (Sway, espace affiché : la capture de l'écran
// est dessous) ou tuile icône + titre (Sway, espace caché) ; icône de l'application à cheval sur le bas ; sélection (cadre,
// grossissement, titre dessous). Survol = sélection.
Item {
    id: root

    required property var entry          // { window, x, y, width, height, matches } (OverviewWindow.entries)
    required property bool selected
    required property bool active        // vue ouverte : captures en cours
    required property bool underCapture  // Sway, espace affiché : capture de l'écran dessous
    required property real captionWidth  // largeur maximale du titre
    required property bool framed        // sélection montrée sur la fenêtre (cadre, grossissement) ; seule dans son espace : sur l'espace
    required property bool dragging      // glisser-déposer en cours dans la vue
    required property bool dragged       // cette fenêtre est celle en cours de déplacement

    readonly property bool preview: entry.window.toplevel !== null && entry.window.toplevel !== undefined
    readonly property bool tile: !preview && !underCapture
    readonly property bool previewReady: !preview || previewView.hasContent

    signal clicked
    signal hovered(point at)   // `at` : dans la vue
    signal dragStarted(point pressAt, point at)
    signal dragMoved(point at)
    signal dragEnded(point at)
    signal dragCanceled

    property point pressPos: Qt.point(0, 0)
    property bool wasDragged: false

    function onPointerPressed(at: point): void {
        pressPos = at;
        wasDragged = false;
    }

    function onPointerMoved(pressed: bool, at: point): void {
        if (!pressed) {
            if (!root.dragging)
                root.hovered(at);
            return;
        }
        if (!wasDragged && Math.hypot(at.x - pressPos.x, at.y - pressPos.y) >= Qt.styleHints.startDragDistance) {
            wasDragged = true;
            root.dragStarted(pressPos, at);
        } else if (wasDragged && root.dragged) {
            root.dragMoved(at);
        }
    }

    function onPointerReleased(inside: bool, at: point): void {
        if (wasDragged) {
            if (root.dragged)
                root.dragEnded(at);
        } else if (inside) {
            root.clicked();
        }
        wasDragged = false;
    }

    function onPointerCanceled(): void {
        if (root.dragged)
            root.dragCanceled();
        wasDragged = false;
    }

    Component.onDestruction: {
        if (root.dragged)
            root.dragCanceled();
    }

    x: entry.x
    y: entry.y
    width: entry.width
    height: entry.height
    // Sélectionnée (cadre) : au-dessus des autres ; onglet ou membre de groupe caché : sous la fenêtre affichée à la même place
    // (qui prend le clic).
    z: selected && framed && !dragging ? 3 : entry.window.hidden ? 1 : 2
    scale: selected && framed && !dragging ? Theme.overview.selectedScale : 1
    opacity: dragged ? Theme.overview.unmatchedOpacity : entry.matches ? 1 : Theme.overview.unmatchedOpacity

    ClippingRectangle {
        anchors.fill: parent
        radius: Theme.overview.windowRadius
        color: root.tile ? Theme.overview.tile : "transparent"
        layer.enabled: !root.underCapture
        layer.effect: MultiEffect {
            shadowEnabled: true
            shadowColor: Theme.overview.shadow
            blurMax: Theme.overview.shadowBlur
        }

        // Fenêtre maximisée montrée à sa place de tuile : aperçu à l'échelle des autres, coupé (pas écrasé).
        // Hyprland : pendant une animation de redimensionnement (déplacement, ouverture, voisin fermé), screencopy peut échouer
        // et Quickshell 0.3.2 arrête définitivement la capture (`hasContent` à false) ; relance bornée tant que l'image manque.
        ScreencopyView {
            id: previewView
            property bool resetting: false
            property int retries: 0

            width: parent.width * (root.entry.window.fullWidth ?? root.entry.window.width) / root.entry.window.width
            height: parent.height * (root.entry.window.fullHeight ?? root.entry.window.height) / root.entry.window.height
            visible: root.preview
            captureSource: root.preview && root.active && !resetting ? root.entry.window.toplevel : null
            live: true
            onHasContentChanged: if (hasContent) retries = 0
            onCaptureSourceChanged: if (captureSource === null && !resetting) retries = 0
        }

        Timer {
            interval: 250
            repeat: true
            running: root.preview && root.active && !previewView.hasContent && previewView.retries < 12
            onTriggered: {
                previewView.retries++;
                previewView.resetting = true;
                previewView.resetting = false;
            }
        }

        Column {
            visible: root.tile
            anchors.centerIn: parent
            width: parent.width
            spacing: Theme.overview.captionGap

            IconImage {
                anchors.horizontalCenter: parent.horizontalCenter
                implicitSize: Math.min(Theme.overview.tileIconSize, root.height / 2)
                source: Icons.iconSource(root.entry.window.icon)
            }

            Text {
                width: parent.width - 2 * Theme.overview.pillPaddingH
                anchors.horizontalCenter: parent.horizontalCenter
                horizontalAlignment: Text.AlignHCenter
                text: root.entry.window.title || root.entry.window.name
                font.family: Theme.font.text
                font.pointSize: Theme.overview.tilePt
                color: Theme.overview.tileText
                elide: Text.ElideRight
            }
        }
    }

    Rectangle {
        anchors.fill: parent
        visible: root.tile
        radius: Theme.overview.windowRadius
        color: "transparent"
        border.width: Theme.overview.tileBorderWidth
        border.color: Theme.overview.tileBorder
    }

    Rectangle {
        anchors.fill: parent
        anchors.margins: -Theme.overview.selectedBorder
        visible: root.selected && root.framed && !root.dragging
        radius: Theme.overview.windowRadius + Theme.overview.selectedBorder
        color: "transparent"
        border.width: Theme.overview.selectedBorder
        border.color: Theme.overview.current
    }

    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        onPressed: mouse => root.onPointerPressed(mapToItem(null, mouse.x, mouse.y))
        onPositionChanged: mouse => root.onPointerMoved(pressed, mapToItem(null, mouse.x, mouse.y))
        onReleased: mouse => root.onPointerReleased(containsMouse, mapToItem(null, mouse.x, mouse.y))
        onCanceled: root.onPointerCanceled()
    }

    // Icône : à cheval sur le bas (sous la tuile, qui la montre déjà en grand : absente).
    Rectangle {
        id: icon
        visible: !root.tile
        anchors.horizontalCenter: parent.horizontalCenter
        y: parent.height - height / 2
        width: Theme.overview.iconSize + 2 * Theme.overview.iconPadding
        height: width
        radius: Theme.overview.iconRadius
        color: Theme.overview.iconBackground

        IconImage {
            anchors.centerIn: parent
            implicitSize: Theme.overview.iconSize
            source: Icons.iconSource(root.entry.window.icon)
        }

        MouseArea {
            anchors.fill: parent
            hoverEnabled: true
            onPressed: mouse => root.onPointerPressed(mapToItem(null, mouse.x, mouse.y))
            onPositionChanged: mouse => root.onPointerMoved(pressed, mapToItem(null, mouse.x, mouse.y))
            onReleased: mouse => root.onPointerReleased(containsMouse, mapToItem(null, mouse.x, mouse.y))
            onCanceled: root.onPointerCanceled()
        }
    }

    // Titre centré sous la fenêtre, gardé dans la largeur de l'espace (fenêtre au bord d'un écran).
    Rectangle {
        visible: root.selected && !root.dragging
        x: Math.max(-root.x, Math.min((root.width - width) / 2, root.captionWidth - root.x - width))
        y: (root.tile ? parent.height : icon.y + icon.height) + Theme.overview.captionGap
        width: caption.width + 2 * Theme.overview.pillPaddingH
        height: caption.implicitHeight + 2 * Theme.overview.pillPaddingV
        radius: Theme.squareSurfaceCorners ? 0 : height / 2
        color: Theme.overview.captionBackground

        Text {
            id: caption
            anchors.centerIn: parent
            width: Math.min(implicitWidth, root.captionWidth - 2 * Theme.overview.pillPaddingH)
            text: root.entry.window.title || root.entry.window.name
            font.family: Theme.font.text
            font.pointSize: Theme.overview.captionPt
            color: Theme.overview.captionText
            elide: Text.ElideRight
        }

        MouseArea {
            anchors.fill: parent
            onClicked: if (!root.dragging) root.clicked()
        }
    }
}
