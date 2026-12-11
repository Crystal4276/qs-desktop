import QtQuick
import qs.services

// Rendu du fond d'une sortie (`shown` : Wallpapers.forOutput) : fond d'écran (Background.qml) et fond de l'écran de verrouillage.
// Image d'un seul écran : couvre l'écran, décodée à sa taille. Panorama : l'image couvre le rectangle englobant tous les écrans
// (centrée), chaque écran n'en décode et n'en montre que sa part. Changement de fond : l'ancien reste affiché pendant le décodage
// du nouveau (`retainWhileLoading`), sauf en passant d'une image à un panorama ou l'inverse.
Item {
    id: root

    required property var output
    required property var shown
    property bool saveCopy: false   // copie BMP à la taille de l'écran : uniquement pour Background.qml (jamais les vues cachées)

    // Fond affiché (image prête, ou illisible : rien ne viendra) ; Background.qml le signale au service (barres au démarrage).
    signal displayed

    readonly property bool isImage: root.shown?.kind === "image"
    readonly property bool isPanorama: root.shown?.kind === "panorama"
    readonly property bool ready: (!isImage && !isPanorama)
        || (isImage && image.width > 0 && image.height > 0
            && (image.source.toString() === "" || image.status === Image.Ready || image.status === Image.Error))
        || (isPanorama && panoImage.width > 0 && panoImage.height > 0
            && (panoImage.source.toString() === "" || panoImage.status === Image.Ready || panoImage.status === Image.Error))

    function reportStatus(status: int): void {
        if (status === Image.Ready || status === Image.Error)
            displayed();
    }

    // Échelle réelle de la sortie (1,5), pas `Screen.devicePixelRatio`, entier arrondi au-dessus (2) sous Wayland : l'image serait
    // décodée en 5120×2880 pour un écran 3840×2160 (59 Mo au lieu de 33, mesuré avec heaptrack).
    readonly property real pixelRatio: output?.scale ?? 1

    Image {
        id: image

        readonly property string path: root.shown?.path ?? ""

        anchors.fill: parent
        visible: root.isImage
        // Copie à la taille de l'écran si elle existe (Wallpapers.hasCopy), sauf celle de l'image que cette vue a déjà chargée
        // depuis l'original (`keptName` : même image, pas relue quand la copie est écrite). Pas de source avant la taille finale :
        // sinon une première lecture à la taille du fichier (sourceSize nulle), puis une autre.
        property string keptName: ""
        property string loadedCopy: ""   // copie déjà chargée : une purge du cache ne recharge pas l'original 4K en arrière-plan
        onPathChanged: {
            keptName = "";
            loadedCopy = "";   // autre fond : sa copie, si elle existe, est lue
        }
        onSourceChanged: {
            if (source.toString() === "") {
                keptName = "";
                loadedCopy = "";   // rechargé plus tard (écran relu, retaille) : depuis la copie
            }
        }
        readonly property string copyName: path !== "" ? Wallpapers.screenName(path, sourceSize) : ""
        onCopyNameChanged: {
            if (copyName !== keptName)
                keptName = "";
            if (copyName !== loadedCopy)
                loadedCopy = "";
        }
        readonly property bool fromCopy: copyName !== "" && copyName !== keptName
            && (loadedCopy === copyName || Wallpapers.hasCopy(copyName))
        // `root.isImage`, pas `visible` : dans une fenêtre cachée (OverviewWindow), `visible` passe à faux et déchargerait le fond.
        source: root.isImage && width > 0 && height > 0 ? (fromCopy ? Wallpapers.copyUrl(copyName) : root.shown?.source ?? "") : ""
        fillMode: Image.PreserveAspectCrop
        sourceSize: Qt.size(Math.ceil(width * root.pixelRatio), Math.ceil(height * root.pixelRatio))
        asynchronous: true
        retainWhileLoading: true
        cache: false

        onStatusChanged: {
            saveDelay.stop();
            if (status === Image.Error && path !== "" && fromCopy) {
                loadedCopy = "";
                Wallpapers.screenFailed(copyName);
                return;
            }
            root.reportStatus(status);
            if (status === Image.Ready && path !== "") {
                if (fromCopy) {
                    loadedCopy = copyName;
                } else {
                    keptName = copyName;
                    if (root.saveCopy)
                        saveDelay.restart();
                }
            }
        }

        // Décodé depuis l'original et gardé 3 s (pas à chaque essai dans l'utilitaire : 25 Mo écrits par écran 4K) : copie
        // enregistrée telle qu'affichée (grabToImage prend une taille logique, multipliée par l'échelle de l'écran).
        Timer {
            id: saveDelay
            interval: 3000
            onTriggered: {
                const name = image.copyName;
                const file = Wallpapers.screenFile(name);
                const path = image.path;
                if (file !== "" && !image.grabToImage(result => Wallpapers.screenWritten(name, path, result.saveToFile(file)),
                        Qt.size(image.width, image.height)))
                    Wallpapers.screenWritten(name, path, false);
            }
        }
    }

    Item {
        id: panorama

        anchors.fill: parent
        visible: root.isPanorama
        clip: true

        readonly property var bounds: {
            const all = Compositor.outputs;
            const left = Math.min(...all.map(o => o.x)), top = Math.min(...all.map(o => o.y));
            return {
                x: left,
                y: top,
                width: Math.max(...all.map(o => o.x + o.width)) - left,
                height: Math.max(...all.map(o => o.y + o.height)) - top
            };
        }
        readonly property var b: bounds
        // Panorama mesuré par le service (le précédent tant que le nouveau n'est pas mesuré) et taille de son fichier.
        readonly property string source: root.isPanorama && b.height > 0 ? Wallpapers.panorama.source : ""
        readonly property size natural: Wallpapers.panorama.size
        readonly property real dpr: root.pixelRatio
        readonly property real ratio: natural.height > 0 ? natural.width / natural.height : 0
        readonly property bool wide: ratio > 0 && b.width / b.height > ratio
        // Image entière telle qu'affichée (logique) : elle couvre l'ensemble des écrans, centrée ; position relative à cet écran.
        readonly property real fullWidth: wide ? b.width : b.height * ratio
        readonly property real fullHeight: wide ? b.width / ratio : b.height
        readonly property real fx: (b.width - fullWidth) / 2 - ((root.output?.x ?? 0) - b.x)
        readonly property real fy: (b.height - fullHeight) / 2 - ((root.output?.y ?? 0) - b.y)
        // Part de l'image visible sur cet écran (logique, relative à l'image).
        readonly property real lx: Math.max(0, -fx)
        readonly property real ly: Math.max(0, -fy)
        readonly property real lw: Math.min(fullWidth, width - fx) - lx
        readonly property real lh: Math.min(fullHeight, height - fy) - ly
        // Hauteur décodée : celle de l'image affichée en pixels réels, sans dépasser le fichier (Qt réduit, n'agrandit pas) ;
        // `k` : pixels décodés par pixel logique.
        readonly property int decodedHeight: Math.min(natural.height, Math.round(fullHeight * dpr))
        readonly property real k: fullHeight > 0 ? decodedHeight / fullHeight : 0

        // Seule la part de cet écran est décodée (sourceClipRect, en pixels de l'image réduite à sourceSize).
        Image {
            id: panoImage
            readonly property real cx: Math.floor(panorama.lx * panorama.k)
            readonly property real cy: Math.floor(panorama.ly * panorama.k)

            source: panorama.ratio > 0 && panorama.lw > 0 && panorama.lh > 0 ? panorama.source : ""
            fillMode: Image.Stretch
            sourceSize: panorama.decodedHeight < panorama.natural.height ? Qt.size(0, panorama.decodedHeight) : Qt.size(0, 0)
            sourceClipRect: Qt.rect(cx, cy, Math.min(Math.ceil(panorama.lw * panorama.k), Math.floor(panorama.decodedHeight * panorama.ratio) - cx),
                Math.min(Math.ceil(panorama.lh * panorama.k), panorama.decodedHeight - cy))
            asynchronous: true
            retainWhileLoading: true
            cache: false
            onStatusChanged: root.reportStatus(status)
            x: panorama.fx + panorama.lx
            y: panorama.fy + panorama.ly
            width: panorama.lw
            height: panorama.lh
        }
    }
}
