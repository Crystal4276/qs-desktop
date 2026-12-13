import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import Quickshell.Widgets
import qs.config
import qs.services

// Une fenêtre dans la vue d'ensemble : aperçu en direct (Hyprland), rien (Sway, espace affiché : la capture de l'écran est
// dessous) ou tuile icône + titre (Sway, espace caché ou en cours de glisser-déposer) ; icône de l'application à cheval sur le
// bas ; sélection (cadre, grossissement). Portée par un Repeater unique d'OverviewWindow (clé : id de fenêtre) : changer d'espace
// par glisser-déposer déplace la même instance sans détruire ni recréer son ScreencopyView.
Item {
    id: root

    required property var entry          // { window, wx, wy, width, height, wsScale, ... } (OverviewWindow.entries)
    required property bool matched       // correspond à la recherche courante
    required property bool selected
    required property bool active        // vue ouverte : captures en cours
    required property bool underCapture  // Sway, espace affiché : capture de l'écran dessous
    required property bool framed        // plusieurs fenêtres dans l'espace (grossissement, rayon fenêtre) ; seule : sans grossissement, rayon d'espace
    required property bool dragging      // glisser-déposer en cours dans la vue
    required property bool dragged       // cette fenêtre est celle en cours de déplacement (soulevée au-dessus de tout)
    required property bool swapTarget    // fenêtre cible survolée pour un échange dans le même espace
    required property bool held          // tout juste déposée : maintenue en place jusqu'à confirmation du compositeur
    required property point dragPos      // position courante du pointeur dans la vue (si dragged ou held)
    required property point dragOffset   // décalage du point de saisie par rapport au coin haut-gauche

    readonly property bool lifted: dragged || held
    readonly property bool highlighted: lifted || swapTarget || (selected && !dragging)
    readonly property bool closeVisible: selected && !dragging && !held && !entry.window.hidden
    readonly property int cornerRadius: framed || entry.window.floating ? Theme.overview.windowRadius : Theme.overview.radius
    readonly property bool preview: entry.window.toplevel !== null && entry.window.toplevel !== undefined
    readonly property bool tile: !preview && (!underCapture || lifted)
    readonly property bool previewReady: !preview || previewView.hasContent
    readonly property real expectedScale: entry.wsScale ?? 1
    readonly property real expectedW: (entry.window.fullWidth ?? entry.window.width) * expectedScale
    readonly property real expectedH: (entry.window.fullHeight ?? entry.window.height) * expectedScale
    property real capturedW: 0
    property real capturedH: 0

    onExpectedWChanged: checkResize()
    onExpectedHChanged: checkResize()

    // Hyprland : quand la taille réelle d'une fenêtre change (ex. après un dépôt), le tampon screencopy précédent garde
    // l'ancienne taille pendant 1–2 trames (aperçu tassé dans un coin ou centré). Recréer aussitôt le contexte à la nouvelle taille.
    function checkResize(): void {
        if (!preview || !active || !previewView.hasContent || capturedW <= 0)
            return;
        if (Math.abs(expectedW - capturedW) <= 16 && Math.abs(expectedH - capturedH) <= 16)
            return;
        capturedW = expectedW;
        capturedH = expectedH;
        previewView.retries = 0;
        previewView.resetting = true;
        previewView.resetting = false;
    }

    signal clicked
    signal closeRequested(point at)
    signal hovered(point at)   // `at` : dans la vue
    signal dragStarted(point pressAt, point at)
    signal dragMoved(point at)
    signal dragEnded(point at)
    signal dragCanceled

    property point pressPos: Qt.point(0, 0)
    property bool pressActive: false
    property bool middlePressActive: false
    property bool wasDragged: false

    function closeBox(): var {
        const tl = closeBtn.mapToItem(null, 0, 0);
        const br = closeBtn.mapToItem(null, closeBtn.width, closeBtn.height);
        return {
            title: entry.window.title,
            x: tl.x,
            y: tl.y,
            width: br.x - tl.x,
            height: br.y - tl.y,
            hovered: closeArea.containsMouse
        };
    }

    function onAreaPressed(mouse: var, at: point): void {
        if (root.held || pressActive || middlePressActive)
            return;
        if (mouse.button === Qt.MiddleButton) {
            if (!root.dragging)
                middlePressActive = true;
            return;
        }
        if (mouse.button === Qt.LeftButton)
            onPointerPressed(at);
    }

    function onAreaMoved(mouse: var, at: point): void {
        if (mouse.buttons & Qt.LeftButton)
            onPointerMoved(true, at);
        else if (!middlePressActive && !pressActive)
            onPointerMoved(false, at);
    }

    function onAreaReleased(mouse: var, inside: bool, at: point): void {
        const mid = middlePressActive;
        middlePressActive = false;
        if (mid) {
            if (mouse.button === Qt.MiddleButton && mouse.buttons === Qt.NoButton && inside && !root.held && !root.dragging)
                root.closeRequested(at);
            return;
        }
        if (pressActive)
            onPointerReleased(inside && mouse.button === Qt.LeftButton && mouse.buttons === Qt.NoButton, at);
    }

    function onPointerPressed(at: point): void {
        if (root.held || middlePressActive)
            return;
        pressPos = at;
        pressActive = true;
        wasDragged = false;
    }

    function onPointerMoved(pressed: bool, at: point): void {
        if (root.held)
            return;
        if (!pressed) {
            if (!root.dragging)
                root.hovered(at);
            return;
        }
        if (!pressActive)
            return;
        if (!wasDragged && Math.hypot(at.x - pressPos.x, at.y - pressPos.y) >= Qt.styleHints.startDragDistance) {
            wasDragged = true;
            root.dragStarted(pressPos, at);
        } else if (wasDragged && root.dragged) {
            root.dragMoved(at);
        }
    }

    function onPointerReleased(inside: bool, at: point): void {
        const active = pressActive;
        pressActive = false;
        if (wasDragged) {
            if (root.dragged)
                root.dragEnded(at);
        } else if (active && inside && !root.held) {
            root.clicked();
        }
        wasDragged = false;
    }

    function onPointerCanceled(): void {
        pressActive = false;
        middlePressActive = false;
        if (root.dragged)
            root.dragCanceled();
        wasDragged = false;
    }

    Component.onDestruction: {
        if (root.dragged)
            root.dragCanceled();
    }

    x: lifted ? dragPos.x - dragOffset.x : entry.wx
    y: lifted ? dragPos.y - dragOffset.y : entry.wy
    width: entry.width
    height: entry.height
    // En cours de glisser : au-dessus de tout (pastilles et titres compris) ; au repos : sous les pastilles d'espaces (z 20),
    // flottantes devant les tuiles (14–15 vs 12–13, +1 si sélectionnée ou cible d'échange), onglet ou membre de groupe caché dessous (11).
    z: lifted ? 100 : entry.window.hidden ? 11 : (entry.window.floating ? 14 : 12) + (swapTarget || (selected && framed && !dragging) ? 1 : 0)
    scale: lifted || (selected && framed && !dragging) ? Theme.overview.selectedScale : 1
    opacity: lifted || matched ? 1 : Theme.overview.unmatchedOpacity

    // Ombre analytique : pas de FBO par fenêtre, pas de re-floutage à chaque trame du ScreencopyView en direct.
    RectangularShadow {
        anchors.fill: parent
        visible: root.lifted || !root.underCapture
        radius: root.cornerRadius
        blur: Theme.overview.shadowBlur
        color: Theme.overview.shadow
    }

    ClippingRectangle {
        anchors.fill: parent
        radius: root.cornerRadius
        color: root.tile || (root.preview && !previewView.hasContent) ? Theme.overview.tile : "transparent"

        // Fenêtre maximisée montrée à sa place de tuile : aperçu à l'échelle des autres, coupé (pas écrasé).
        // Hyprland : si screencopy échoue (redimensionnement animé hors glisser-déposer), Quickshell 0.3.2 arrête définitivement
        // la capture (`hasContent` à false) ; relance bornée tant que l'image manque.
        ScreencopyView {
            id: previewView
            property bool resetting: false
            property int retries: 0

            width: parent.width * (root.entry.window.fullWidth ?? root.entry.window.width) / root.entry.window.width
            height: parent.height * (root.entry.window.fullHeight ?? root.entry.window.height) / root.entry.window.height
            visible: root.preview
            captureSource: root.preview && root.active && !resetting ? root.entry.window.toplevel : null
            live: true
            onHasContentChanged: {
                if (hasContent) {
                    retries = 0;
                    if (root.capturedW > 0 && (Math.abs(root.expectedW - root.capturedW) > 16 || Math.abs(root.expectedH - root.capturedH) > 16)) {
                        root.checkResize();
                        return;
                    }
                    root.capturedW = root.expectedW;
                    root.capturedH = root.expectedH;
                }
            }
            onCaptureSourceChanged: {
                if (captureSource === null && !resetting) {
                    retries = 0;
                    root.capturedW = 0;
                    root.capturedH = 0;
                }
            }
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
        radius: root.cornerRadius
        color: "transparent"
        border.width: Theme.overview.tileBorderWidth
        border.color: Theme.overview.tileBorder
    }

    Rectangle {
        anchors.fill: parent
        anchors.margins: -Theme.overview.selectedBorder
        visible: root.highlighted
        radius: Theme.squareSurfaceCorners ? 0 : root.cornerRadius + Theme.overview.selectedBorder
        color: "transparent"
        border.width: Theme.overview.selectedBorder
        border.color: Theme.overview.current
    }

    // Absorbe les autres boutons (clic droit, second bouton enfoncé en même temps) pour ne pas les laisser traverser vers l'espace dessous.
    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
    }

    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton | Qt.MiddleButton
        cursorShape: root.dragged ? Qt.ClosedHandCursor : Qt.ArrowCursor
        onEntered: if (!pressed && !root.dragging && !root.held) root.hovered(mapToItem(null, mouseX, mouseY))
        onPressed: mouse => root.onAreaPressed(mouse, mapToItem(null, mouse.x, mouse.y))
        onPositionChanged: mouse => root.onAreaMoved(mouse, mapToItem(null, mouse.x, mouse.y))
        onReleased: mouse => root.onAreaReleased(mouse, containsMouse, mapToItem(null, mouse.x, mouse.y))
        onCanceled: root.onPointerCanceled()
    }

    // Bouton de fermeture (variante A : carré arrondi miroir de la pastille d'espace), visible uniquement sur la fenêtre
    // survolée ou sélectionnée au repos.
    Rectangle {
        id: closeBtn
        readonly property int margin: Math.min(root.framed ? Theme.overview.captionGap : Theme.overview.pillMargin,
            Math.max(0, Math.floor((Math.min(root.width, root.height) - width) / 2)))

        visible: root.closeVisible
        z: 2
        x: root.width - width - margin
        y: margin
        width: Theme.overview.closeSize
        height: width
        radius: Theme.overview.badgeRadius
        color: closeArea.containsMouse ? Theme.overview.closeHoverBackground : Theme.overview.badgeBackground
        border.width: Theme.overview.badgeBorderWidth
        border.color: closeArea.containsMouse ? Theme.overview.closeHoverBackground : Theme.overview.badgeBorder

        TextMetrics {
            id: closeMetrics
            font: closeGlyph.font
            text: closeGlyph.text
        }

        Text {
            id: closeGlyph
            readonly property rect ink: closeMetrics.tightBoundingRect
            anchors.centerIn: parent
            anchors.horizontalCenterOffset: ink.width > 0 ? Math.round(implicitWidth / 2 - (ink.x + ink.width / 2)) : 0
            anchors.verticalCenterOffset: ink.height > 0 ? Math.round(implicitHeight / 2 - (baselineOffset + ink.y + ink.height / 2)) : 0
            text: Theme.icon.close
            font.family: Theme.font.icons
            font.pixelSize: Theme.overview.closeGlyphPx
            color: closeArea.containsMouse ? Theme.overview.closeHoverText : Theme.overview.badgeText
        }

        MouseArea {
            id: closeArea
            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton | Qt.MiddleButton
            cursorShape: Qt.PointingHandCursor
            onEntered: if (!pressed && !root.dragging && !root.held) root.hovered(mapToItem(null, mouseX, mouseY))
            onPositionChanged: mouse => { if (!pressed && !root.dragging && !root.held) root.hovered(mapToItem(null, mouse.x, mouse.y)); }
            onClicked: mouse => { if (!root.held && !root.dragging) root.closeRequested(mapToItem(null, mouse.x, mouse.y)); }
        }
    }

    // Icône : à cheval sur le bas (sous la tuile, qui la montre déjà en grand : masquée ; gardée `visible` tant que sa
    // MouseArea tient un glisser sous Sway, sinon Qt libère la saisie et annule aussitôt le glisser-déposer).
    Rectangle {
        id: icon
        visible: !root.tile || iconArea.pressed
        opacity: root.tile ? 0 : 1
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
            id: iconArea
            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton | Qt.MiddleButton
            cursorShape: root.dragged ? Qt.ClosedHandCursor : Qt.ArrowCursor
            onEntered: if (!pressed && !root.dragging && !root.held) root.hovered(mapToItem(null, mouseX, mouseY))
            onPressed: mouse => root.onAreaPressed(mouse, mapToItem(null, mouse.x, mouse.y))
            onPositionChanged: mouse => root.onAreaMoved(mouse, mapToItem(null, mouse.x, mouse.y))
            onReleased: mouse => root.onAreaReleased(mouse, containsMouse, mapToItem(null, mouse.x, mouse.y))
            onCanceled: root.onPointerCanceled()
        }
    }
}
