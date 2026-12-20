import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland
import qs.config
import qs.services
import qs.modules.controls

// Outil de capture (modèle de l'outil de GNOME, service : Screenshot.qml) : à l'ouverture, une image figée de chaque écran ; voile et
// cadre de ta sélection actuelle (slurp). Capture dès que le choix est fait (demande du 2026-10-19) : zone (tracer, capture au
// relâchement ; elle peut passer d'un écran à l'autre), écran (clic sur un écran), fenêtre (clic sur une fenêtre). Barre d'outils
// en bas de l'écran de départ : modes, fermer. Entrée ou Espace capturent l'écran présélectionné (mode écran), Échap ferme. La
// capture vient de l'image figée, à la résolution réelle de chaque écran.
LazyLoader {
    active: Screenshot.active

    Variants {
        model: Quickshell.screens

        PanelWindow {
            id: win

            required property ShellScreen modelData
            property int sessionId: 0
            readonly property var output: Compositor.output(modelData?.name ?? "")
            readonly property bool home: (modelData?.name ?? "") === Screenshot.startScreen
            readonly property real ox: output?.x ?? 0
            readonly property real oy: output?.y ?? 0
            // Sélection dans les coordonnées de cet écran (null : aucune, ou sur un autre écran).
            readonly property var local: {
                const s = Screenshot.selection;
                if (!s || !output)
                    return null;
                const x1 = Math.max(s.x, ox), y1 = Math.max(s.y, oy);
                const x2 = Math.min(s.x + s.width, ox + output.width), y2 = Math.min(s.y + s.height, oy + output.height);
                return x2 > x1 && y2 > y1 ? { x: x1 - ox, y: y1 - oy, width: x2 - x1, height: y2 - y1 } : null;
            }
            // Sélection entière dans les coordonnées de cet écran (cadre : pas de trait à la jonction de deux écrans).
            readonly property var whole: Screenshot.selection && local
                ? { x: Screenshot.selection.x - ox, y: Screenshot.selection.y - oy, width: Screenshot.selection.width, height: Screenshot.selection.height }
                : null
            property var hovered: null      // écran ou fenêtre sous le pointeur (coordonnées de cet écran)
            readonly property bool windowActive: windowProbe.qwin?.active ?? false
            property bool presented: false  // écran de départ réellement mappé et activé par le compositeur (wl_keyboard.enter)
            property bool renderFailed: false
            property bool stalled: false    // pas d'image figée ou échec de rendu : surface laissée transparente au pointeur
            readonly property bool ready: view.hasContent && !renderFailed && (!home || presented)

            Component.onCompleted: sessionId = Screenshot.activeSessionId
            onWindowActiveChanged: checkPresented()

            function checkPresented(): void {
                if (!home || renderFailed || presented || !view.hasContent || !windowActive)
                    return;
                presented = true;
                Screenshot.markReady(sessionId);
            }

            function handleRenderFailure(reason: string): void {
                if (renderFailed)
                    return;
                renderFailed = true;
                if (home)
                    Screenshot.failOpen(sessionId, reason);
                else
                    stalled = true;
            }

            function releaseCrop(): void {
                crop.sourceItem = null;
                crop.width = 0;
                crop.height = 0;
                crop.textureSize = Qt.size(0, 0);
            }

            screen: modelData
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.namespace: "quickshell-screenshot"
            // Clavier exclusif demandé dès l'image figée reçue sur l'écran de départ : Wayland n'envoie wl_keyboard.enter
            // (Window.active) qu'une fois un buffer valide réellement mappé par le compositeur.
            WlrLayershell.keyboardFocus: home && view.hasContent && !win.renderFailed ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
            mask: win.ready || (Screenshot.hidesCursor && !win.stalled && !win.renderFailed) ? null : noInput
            exclusionMode: ExclusionMode.Ignore
            anchors {
                top: true
                bottom: true
                left: true
                right: true
            }
            color: "transparent"

            // Image figée, sans curseur : la vue capture en continu jusqu'à sa première image, puis s'arrête (une capture demandée
            // à la création échoue : le contexte d'enregistrement n'est pas encore prêt). L'outil reste invisible jusque-là, il
            // n'apparaît donc pas sur l'image.
            // Capture commencée une fois le curseur masqué (Screenshot.pointerEntered).
            MouseArea {
                id: cursorHider
                anchors.fill: parent
                visible: Screenshot.hidesCursor && !view.hasContent && !win.stalled && !win.renderFailed
                hoverEnabled: true
                cursorShape: Qt.BlankCursor
                onContainsMouseChanged: if (containsMouse) Screenshot.pointerEntered()
                Component.onCompleted: Screenshot.surfaceCreated()
            }

            Region {
                id: noInput
            }

            // Surveille la QQuickWindow réelle : sous pression VRAM (EGL_BAD_ALLOC), Qt peut encore émettre frameSwapped()
            // après un eglSwapBuffers échoué (surface: 0x0) sans jamais mapper la couche. On écoute sceneGraphError pour
            // échouer immédiatement, et Window.active (wl_keyboard.enter) prouve le mappage réel côté compositeur.
            Item {
                id: windowProbe

                property var qwin: Window.window

                Connections {
                    target: windowProbe.qwin
                    function onSceneGraphError(error, message) {
                        win.handleRenderFailure(message || "Failed to initialize graphics backend.");
                    }
                }
            }

            // Pas d'image figée ou pas d'activation 3 s après le début de la capture (capture refusée, écran éteint, EGL) :
            // outil fermé et notifié si c'est l'écran de départ, sinon cet écran ne bloque plus le pointeur.
            Timer {
                interval: Screenshot.openTimeoutMs
                running: Screenshot.cursorHidden && !win.ready && !win.stalled && !win.renderFailed
                onTriggered: win.handleRenderFailure(
                    !view.hasContent
                        ? "Timed out waiting for screen capture."
                        : "Could not display screenshot overlay (insufficient GPU memory)."
                )
            }

            // Image Wayland déjà reçue mais couche jamais mappée/activée (surface EGL refusée) : sortie rapide sans attendre 3 s.
            Timer {
                interval: Screenshot.renderTimeoutMs
                running: win.home && view.hasContent && !win.presented && !win.stalled && !win.renderFailed
                onTriggered: win.handleRenderFailure("Could not display screenshot overlay (insufficient GPU memory).")
            }

            ScreencopyView {
                id: view
                anchors.fill: parent
                captureSource: Screenshot.cursorHidden && !win.renderFailed ? win.modelData : null
                live: !hasContent
                paintCursor: false
                onHasContentChanged: win.checkPresented()
            }

            // Capture de la sélection si elle touche cet écran (Screenshot.capture) : attaché uniquement le temps du découpage
            // (sourceItem libéré dès la fin) pour éviter un FBO inutile pendant la sélection.
            ShaderEffectSource {
                id: crop
                z: -1
                sourceItem: null
                hideSource: false
            }

            Connections {
                target: Screenshot
                function onCapturingChanged() {
                    if (!Screenshot.capturing) {
                        stitch.places = [];
                        win.releaseCrop();
                    }
                }

                function onCaptureRequested(captureId, rect, screens) {
                    const screenName = win.modelData?.name ?? "";
                    if (screenName === "" || !screens.includes(screenName))
                        return;
                    if (!Screenshot.isCurrentCapture(captureId, "grab"))
                        return;
                    // Part de cet écran en pixels de son image figée, arrondie vers l'extérieur (copie 1:1, sans
                    // rééchantillonnage ; l'assemblage la recoupe au cadre de l'écran).
                    const scale = view.width > 0 ? view.sourceSize.width / view.width : 0;
                    if (!win.output || !view.hasContent || win.renderFailed || view.width <= 0 || scale <= 0) {
                        Screenshot.abortCapture(captureId);
                        return;
                    }
                    const px = Math.max(0, Math.floor((rect.x - win.ox) * scale + 1e-6));
                    const py = Math.max(0, Math.floor((rect.y - win.oy) * scale + 1e-6));
                    const pw = Math.min(view.sourceSize.width, Math.ceil((rect.x + rect.width - win.ox) * scale - 1e-6)) - px;
                    const ph = Math.min(view.sourceSize.height, Math.ceil((rect.y + rect.height - win.oy) * scale - 1e-6)) - py;
                    if (pw <= 0 || ph <= 0) {
                        Screenshot.abortCapture(captureId);
                        return;
                    }
                    // grabToImage rend une taille logique entière × l'échelle : la plus petite qui contient la part, le surplus
                    // (hors de l'image : transparent) recadré à l'encodage.
                    const target = Qt.size(Math.ceil(pw / scale - 1e-9), Math.ceil(ph / scale - 1e-9));
                    const tw = Math.round(target.width * scale), th = Math.round(target.height * scale);
                    crop.sourceItem = view;
                    crop.sourceRect = Qt.rect(px / scale, py / scale, tw / scale, th / scale);
                    crop.width = tw / scale;
                    crop.height = th / scale;
                    crop.textureSize = Qt.size(tw, th);
                    const id = captureId;
                    const pieceCrop = `${pw}x${ph}`;
                    const pieceX = win.ox + px / scale, pieceY = win.oy + py / scale;
                    const pieceW = tw / scale, pieceH = th / scale;
                    const started = crop.grabToImage(result => {
                        if (!Screenshot.isCurrentCapture(id, "grab"))
                            return;
                        win.releaseCrop();
                        Screenshot.addPiece(id, {
                            grab: result, screen: screenName, scale, crop: pieceCrop,
                            x: pieceX, y: pieceY, width: pieceW, height: pieceH
                        });
                    }, target);
                    if (!started) {
                        win.releaseCrop();
                        Screenshot.abortCapture(id);
                    }
                }

                // Parts de plusieurs écrans : assemblées à l'échelle la plus haute S, par la fenêtre d'un écran de cette
                // échelle, en pixels de S depuis l'origine de la grille (Screenshot.captureOrigin) : chaque écran étiré sur son
                // cadre arrondi (cadres jointifs), découpé à la zone ; les écrans d'échelle S copiés 1:1 (décalés sur leur
                // cadre), les autres agrandis.
                // Taille rendue par grabToImage : comme une part.
                function onStitchRequested(captureId, pieces, stitchScreen) {
                    const screenName = win.modelData?.name ?? "";
                    if (screenName === "" || stitchScreen !== screenName)
                        return;
                    if (!Screenshot.isCurrentCapture(captureId, "stitch"))
                        return;
                    const s = Math.max(...pieces.map(p => p.scale));
                    if (pieces.some(p => !Compositor.output(p.screen))) {
                        Screenshot.abortCapture(captureId);
                        return;
                    }
                    const z = Screenshot.captureRect, g = Screenshot.captureOrigin;
                    const X = v => Math.round((v - g.x) * s), Y = v => Math.round((v - g.y) * s);
                    const zl = X(z.x), zt = Y(z.y), zr = X(z.x + z.width), zb = Y(z.y + z.height);
                    stitch.places = pieces.map(p => {
                        const o = Compositor.output(p.screen);
                        const fl = X(o.x), ft = Y(o.y), fx = (X(o.x + o.width) - fl) / o.width, fy = (Y(o.y + o.height) - ft) / o.height;
                        const l = Math.max(zl, fl), t = Math.max(zt, ft);
                        const r = Math.min(zr, X(o.x + o.width)), b = Math.min(zb, Y(o.y + o.height));
                        return {
                            url: p.grab.url, x: (l - zl) / s, y: (t - zt) / s, width: (r - l) / s, height: (b - t) / s,
                            imageX: (fl + (p.x - o.x) * fx - l) / s, imageY: (ft + (p.y - o.y) * fy - t) / s,
                            imageWidth: p.width * fx / s, imageHeight: p.height * fy / s
                        };
                    });
                    const target = Qt.size(Math.ceil((zr - zl) / s - 1e-9), Math.ceil((zb - zt) / s - 1e-9));
                    stitch.width = Math.round(target.width * s) / s;
                    stitch.height = Math.round(target.height * s) / s;
                    const id = captureId;
                    const raw = Screenshot.rawPath;
                    const finalCrop = `${zr - zl}x${zb - zt}`;
                    const started = stitch.grabToImage(result => {
                        if (!Screenshot.isCurrentCapture(id, "stitch"))
                            return;
                        stitch.places = [];
                        Screenshot.finish(id, result.saveToFile(raw), finalCrop, raw);
                    }, target);
                    if (!started) {
                        stitch.places = [];
                        Screenshot.abortCapture(id);
                    }
                }
            }

            // Assemblage des parts (sous l'image figée, comme crop) ; vide hors d'une capture sur plusieurs écrans.
            Item {
                id: stitch

                // { url, x, y, width, height (cadre de l'écran dans l'image assemblée), imageX… (part dans ce cadre) }
                property var places: []

                z: -1

                Repeater {
                    model: stitch.places

                    Item {
                        required property var modelData
                        x: modelData.x
                        y: modelData.y
                        width: modelData.width
                        height: modelData.height
                        clip: true

                        Image {
                            x: parent.modelData.imageX
                            y: parent.modelData.imageY
                            width: parent.modelData.imageWidth
                            height: parent.modelData.imageHeight
                            source: parent.modelData.url
                            smooth: true
                        }
                    }
                }
            }

            Item {
                id: ui

                anchors.fill: parent
                visible: view.hasContent && !win.renderFailed
                focus: win.home

                Keys.onEscapePressed: Screenshot.close()
                Keys.onReturnPressed: Screenshot.capture()
                Keys.onEnterPressed: Screenshot.capture()
                Keys.onSpacePressed: Screenshot.capture()

                // Voile hors de la sélection (tout l'écran sans sélection ici).
                Rectangle {
                    x: 0
                    y: 0
                    width: parent.width
                    height: win.local ? win.local.y : parent.height
                    color: Theme.screenshot.veil
                }
                Rectangle {
                    visible: win.local !== null
                    x: 0
                    y: win.local?.y ?? 0
                    width: win.local?.x ?? 0
                    height: win.local?.height ?? 0
                    color: Theme.screenshot.veil
                }
                Rectangle {
                    visible: win.local !== null
                    x: (win.local?.x ?? 0) + (win.local?.width ?? 0)
                    y: win.local?.y ?? 0
                    width: parent.width - x
                    height: win.local?.height ?? 0
                    color: Theme.screenshot.veil
                }
                Rectangle {
                    visible: win.local !== null
                    x: 0
                    y: (win.local?.y ?? 0) + (win.local?.height ?? 0)
                    width: parent.width
                    height: parent.height - y
                    color: Theme.screenshot.veil
                }

                // Écran ou fenêtre sous le pointeur (modes écran et fenêtre).
                Rectangle {
                    visible: win.hovered !== null && Screenshot.mode !== "area"
                    x: win.hovered?.x ?? 0
                    y: win.hovered?.y ?? 0
                    width: win.hovered?.width ?? 0
                    height: win.hovered?.height ?? 0
                    color: Theme.screenshot.hover
                }

                // Cadre de la sélection, à l'extérieur de la zone (comme slurp).
                Rectangle {
                    visible: win.whole !== null
                    x: (win.whole?.x ?? 0) - Theme.screenshot.border
                    y: (win.whole?.y ?? 0) - Theme.screenshot.border
                    width: (win.whole?.width ?? 0) + 2 * Theme.screenshot.border
                    height: (win.whole?.height ?? 0) + 2 * Theme.screenshot.border
                    color: "transparent"
                    border.width: Theme.screenshot.border
                    border.color: Theme.screenshot.selection
                }

                // Capture dès que le choix est fait : zone tracée (au relâchement), écran ou fenêtre cliqués.
                MouseArea {
                    id: mouse

                    property point start          // global

                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Screenshot.mode === "area" ? Qt.CrossCursor : Qt.PointingHandCursor

                    function globalPoint(m): point {
                        return Qt.point(m.x + win.ox, m.y + win.oy);
                    }

                    // Point gardé dans le rectangle qui englobe les écrans : le bouton tenu, le pointeur reste à cet écran
                    // (prise implicite de Wayland) même au-dessus d'un autre, une zone peut donc passer de l'un à l'autre.
                    function clampToDesktop(p: point): point {
                        const names = Quickshell.screens.map(q => q.name);
                        const bounds = Compositor.boundsFor(Compositor.outputs.filter(o => names.includes(o.name)));
                        if (bounds.width <= 0 || bounds.height <= 0)
                            return p;
                        return Qt.point(Math.max(bounds.x, Math.min(p.x, bounds.x + bounds.width)),
                            Math.max(bounds.y, Math.min(p.y, bounds.y + bounds.height)));
                    }

                    // Mode zone : près d'un bord d'écran (Theme.screenshot.snap), le point s'y colle. Le pointeur n'est plus
                    // arrêté au bord (il passe sur l'écran voisin) : viser ce bord resterait sinon au pixel près, et le moindre
                    // dépassement ajouterait une bande du voisin, toute l'image à son échelle. Bords des écrans à hauteur
                    // (largeur) du point seulement.
                    function snapToEdges(p: point): point {
                        const names = Quickshell.screens.map(q => q.name);
                        const outs = Compositor.outputs.filter(o => names.includes(o.name));
                        const near = (v, edges) => edges.find(e => Math.abs(v - e) <= Theme.screenshot.snap) ?? v;
                        const xs = outs.filter(o => p.y >= o.y && p.y <= o.y + o.height).map(o => [o.x, o.x + o.width]);
                        const ys = outs.filter(o => p.x >= o.x && p.x <= o.x + o.width).map(o => [o.y, o.y + o.height]);
                        return Qt.point(near(p.x, [].concat(...xs)), near(p.y, [].concat(...ys)));
                    }

                    function windowAt(p: point): var {
                        const list = Screenshot.windows.filter(w => p.x >= w.x && p.x < w.x + w.width && p.y >= w.y && p.y < w.y + w.height);
                        return list.length > 0 ? list[list.length - 1] : null;   // la dernière : flottante, au-dessus
                    }

                    onPositionChanged: m => {
                        let p = clampToDesktop(globalPoint(m));
                        if (Screenshot.mode === "screen") {
                            win.hovered = { x: 0, y: 0, width: win.width, height: win.height };
                        } else if (Screenshot.mode === "window") {
                            const w = windowAt(p);
                            win.hovered = w ? { x: w.x - win.ox, y: w.y - win.oy, width: w.width, height: w.height } : null;
                        } else if (pressed) {
                            p = snapToEdges(p);
                            Screenshot.selection = {
                                x: Math.min(start.x, p.x), y: Math.min(start.y, p.y),
                                width: Math.abs(p.x - start.x), height: Math.abs(p.y - start.y)
                            };
                        }
                    }

                    onExited: win.hovered = null

                    onPressed: m => {
                        let p = clampToDesktop(globalPoint(m));
                        if (Screenshot.mode === "screen") {
                            Screenshot.selection = { x: win.ox, y: win.oy, width: win.width, height: win.height };
                        } else if (Screenshot.mode === "window") {
                            const w = windowAt(p);
                            Screenshot.selection = w ? { x: w.x, y: w.y, width: w.width, height: w.height } : null;
                        } else {
                            p = snapToEdges(p);
                            start = p;
                            Screenshot.selection = { x: p.x, y: p.y, width: 0, height: 0 };
                        }
                    }

                    // Un simple clic en mode zone (aucune surface) ne capture rien : Screenshot.capture() l'ignore.
                    onReleased: Screenshot.capture()
                }

                // Barre d'outils (écran de départ) : ce qu'il faut faire dans le mode choisi, puis les modes (glyphe et nom, le choisi
                // en contrastes inversés) et fermer.
                Rectangle {
                    visible: win.home
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: Theme.screenshot.gap
                    width: tools.implicitWidth + 2 * Theme.panel.padding
                    height: tools.implicitHeight + 2 * Theme.panel.padding
                    radius: Theme.panel.frameRadius
                    color: Theme.panel.background
                    border.width: Theme.panel.border
                    border.color: Theme.panel.borderColor

                    // Les clics sur la barre ne touchent pas la sélection.
                    MouseArea {
                        anchors.fill: parent
                        acceptedButtons: Qt.AllButtons
                    }

                    ColumnLayout {
                        id: tools
                        anchors.centerIn: parent
                        spacing: Theme.panel.spacing

                        Text {
                            Layout.alignment: Qt.AlignHCenter
                            text: ({
                                area: "Drag to capture an area",
                                screen: "Click a screen to capture it",
                                window: "Click a window to capture it"
                            })[Screenshot.mode] + "  ·  Esc to cancel"
                            font.family: Theme.font.text
                            font.pixelSize: Theme.panel.smallFontSize
                            color: Theme.panel.secondaryText
                        }

                        RowLayout {
                            Layout.alignment: Qt.AlignHCenter
                            spacing: Theme.panel.spacing

                            Repeater {
                                model: [
                                    { mode: "area", glyph: Theme.icon.captureArea, name: "Area" },
                                    { mode: "screen", glyph: Theme.icon.captureScreen, name: "Screen" },
                                    { mode: "window", glyph: Theme.icon.captureWindow, name: "Window" }
                                ]

                                Rectangle {
                                    id: modeButton

                                    required property var modelData
                                    readonly property bool chosen: Screenshot.mode === modelData.mode
                                    readonly property color ink: chosen ? Theme.quickSettings.checkedText : Theme.panel.text

                                    implicitWidth: Math.max(modeGlyph.implicitWidth, modeName.implicitWidth, Theme.quickSettings.imageSize)
                                        + 2 * Theme.panel.buttonPaddingH
                                    implicitHeight: modeColumn.implicitHeight + 2 * Theme.quickSettings.buttonPadding
                                    radius: Theme.panel.rowRadius
                                    color: chosen ? Theme.quickSettings.checked : modeHover.hovered ? Theme.panel.buttonHover : Theme.panel.button

                                    Column {
                                        id: modeColumn
                                        anchors.centerIn: parent

                                        Text {
                                            id: modeGlyph
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            text: modeButton.modelData.glyph
                                            font.family: Theme.font.icons
                                            font.pixelSize: Theme.quickSettings.glyphSize
                                            color: modeButton.ink
                                        }

                                        Text {
                                            id: modeName
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            text: modeButton.modelData.name
                                            font.family: Theme.font.text
                                            font.pixelSize: Theme.panel.smallFontSize
                                            color: modeButton.ink
                                        }
                                    }

                                    HoverHandler {
                                        id: modeHover
                                    }

                                    MouseArea {
                                        anchors.fill: parent
                                        onClicked: {
                                            Screenshot.mode = modeButton.modelData.mode;
                                            Screenshot.selection = modeButton.modelData.mode === "screen"
                                                ? { x: win.ox, y: win.oy, width: win.width, height: win.height } : null;
                                        }
                                    }
                                }
                            }

                            QuickButton {
                                Layout.alignment: Qt.AlignVCenter
                                glyph: Theme.icon.close
                                activeFocusOnTab: false
                                onClicked: Screenshot.close()
                            }
                        }
                    }
                }
            }
        }
    }
}
