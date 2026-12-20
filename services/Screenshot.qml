pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Outil de capture natif (ARCHITECTURE § 7.15, modèle de l'outil de GNOME ; fenêtres : modules/screenshot/) : image figée de chaque
// écran (ScreencopyView), puis zone (sur un ou plusieurs écrans), écran ou fenêtre ; enregistrée comme ta touche Impr.
// (`Images/screenshot/AAAA-MM-JJ-HHMMSS.png`, `-2`… pour une autre dans la même seconde), copiée dans le presse-papiers et annoncée par une notification (clic : le fichier
// montré dans le gestionnaire de fichiers). Fenêtres : rectangles donnés par le compositeur (Toplevel ne fournit pas leur position).
Singleton {
    id: root

    property bool active: false
    property bool ready: false          // vrai dès que l'écran de départ a reçu son image figée et l'activation compositeur (Window.active)
    property int nextSessionId: 0
    property int activeSessionId: 0
    property int openTimeoutMs: 3000    // délai maximal d'ouverture de l'overlay (capture + rendu)
    property int renderTimeoutMs: 800   // délai maximal de rendu une fois l'image Wayland reçue (détection échec EGL/VRAM)
    property string mode: "area"        // "area" | "screen" | "window"
    // Rectangle choisi, en coordonnées logiques globales : { x, y, width, height } ou null.
    property var selection: null
    property string startScreen: ""     // écran focalisé à l'ouverture : barre d'outils
    // Fenêtres visibles : [{ x, y, width, height, title }], coordonnées logiques globales.
    property var windows: []
    // Curseur masqué : les images figées peuvent être prises (voir pointerEntered).
    property bool cursorHidden: false
    // Curseur à masquer par l'outil (curseur logiciel possible) : Sway. Hyprland : curseur matériel, exclu par `paintCursor: false` (logiciel : BACKLOG).
    readonly property bool hidesCursor: !Compositor.isHyprland
    readonly property string appName: "Screenshot"   // notification de capture : affichée même en « ne pas déranger » (Notifs)
    readonly property string pictures: Places.pictures !== "" ? Places.pictures : `${Quickshell.env("HOME")}/Pictures`

    // Pas pendant le verrouillage : l'outil prendrait le clavier de l'écran de verrouillage. Le verrouillage ou la fermeture
    // invalide immédiatement toute capture en cours et nettoie les images temporaires.
    property bool capturing: false
    property int nextCaptureId: 0
    property int activeCaptureId: 0
    property string capturePhase: ""       // "" | "grab" | "stitch"
    property var captureScreens: []        // noms figés des écrans participants pour `activeCaptureId`
    property int captureTimeoutMs: 3000    // délai maximal par étape (récupération ou assemblage)

    Connections {
        target: Session
        function onLockActiveChanged() {
            if (Session.lockActive && (root.active || root.capturing))
                root.close();
        }
    }
    // Écran de départ ou écran participant retiré (câble, capot) : capture en cours annulée, outil fermé.
    Connections {
        target: Quickshell
        function onScreensChanged() {
            const names = Quickshell.screens.map(s => s.name);
            if (root.capturing && root.captureScreens.some(name => !names.includes(name))) {
                root.abortCapture(root.activeCaptureId);
                return;
            }
            if (root.active && !names.includes(root.startScreen))
                root.close();
        }
    }
    Timer {
        id: openTimeout
        // Marge au-dessus du minuteur de ScreenshotTool (+ 1,2 s sous Sway pour nudge/settle du curseur) :
        // ScreenshotTool fournit d'abord son diagnostic précis, ce garde-fou couvre l'absence de fenêtre home.
        interval: root.openTimeoutMs + (root.hidesCursor ? 1200 : 500)
        running: root.active && !root.ready && !root.capturing
        onTriggered: root.failOpen(root.activeSessionId, "Could not display screenshot overlay (GPU memory or compositor unavailable).")
    }

    Timer {
        id: captureTimeout
        interval: root.captureTimeoutMs
        onTriggered: {
            if (root.capturing)
                root.abortCapture(root.activeCaptureId);
        }
    }

    function notifyError(body: string): void {
        Quickshell.execDetached([
            "notify-send",
            `--app-name=${root.appName}`,
            `--icon=${Theme.screenshot.notificationIcon}`,
            "--",
            "Screenshot unavailable",
            body
        ]);
    }

    function markReady(sessionId: int): void {
        if (!active || activeSessionId === 0 || sessionId !== activeSessionId || ready)
            return;
        ready = true;
    }

    function failOpen(sessionId: int, message: string): void {
        if (!active || activeSessionId === 0 || sessionId !== activeSessionId)
            return;
        const detail = message && message !== ""
            ? message
            : "Could not display screenshot overlay (GPU memory or compositor unavailable).";
        console.warn("Screenshot: ouverture impossible :", detail);
        close();
        notifyError(detail);
    }

    function open(startMode: string): void {
        if (active || capturing || Session.lockActive)
            return;
        // Écran focalisé, sinon le premier : barre d'outils et clavier (Échap) ont toujours un écran.
        const names = Quickshell.screens.map(s => s.name);
        if (names.length === 0) {
            notifyError("No active screen available.");
            return;
        }
        mode = startMode;
        activeSessionId = ++nextSessionId;
        ready = false;
        startScreen = names.includes(Compositor.focusedOutput) ? Compositor.focusedOutput : names[0];
        const o = Compositor.output(startScreen);
        selection = mode === "screen" && o ? { x: o.x, y: o.y, width: o.width, height: o.height } : null;
        windows = [];
        ensureDirectory();   // le temps de choisir la zone suffit à le créer
        // Hyprland : fenêtres, puis moniteurs (espace affiché, espace spécial ouvert), coup sur coup.
        windowList.command = Compositor.isHyprland
            ? ["sh", "-c", `printf '{"clients":'; hyprctl clients -j; printf ',"monitors":'; hyprctl monitors -j; printf '}'`]
            : ["swaymsg", "-t", "get_tree"];
        windowList.running = true;
        cursorHidden = !hidesCursor;
        active = true;
    }

    function cleanupTempFile(path: string): void {
        if (path !== "")
            Quickshell.execDetached(["rm", "-f", "--", path]);
    }

    function isCurrentCapture(captureId: int, phase: string): bool {
        return capturing && activeCaptureId !== 0 && captureId === activeCaptureId && (phase === "" || capturePhase === phase);
    }

    function abortCapture(captureId: int): void {
        if (captureId !== 0 && captureId !== activeCaptureId)
            return;
        close();
    }

    function close(): void {
        const pendingRaw = rawPath;
        rawPath = "";
        openTimeout.stop();
        captureTimeout.stop();
        active = false;
        ready = false;
        activeSessionId = 0;
        capturing = false;
        activeCaptureId = 0;
        capturePhase = "";
        captureScreens = [];
        expected = 0;
        selection = null;
        pieces = [];
        nudge.stop();
        settle.stop();
        if (windowList.running)
            windowList.running = false;
        cleanupTempFile(pendingRaw);
    }

    // Curseur logiciel (Sway sur Nvidia) hors des images figées : les surfaces de l'outil demandent un curseur vide, la capture
    // commence peu après l'entrée du pointeur ; un déplacement nul la provoque sous un pointeur immobile (constaté le 2026-10-26).
    property int nudges: 0

    function surfaceCreated(): void {
        if (cursorHidden || nudge.running || settle.running)
            return;
        nudges = 0;
        nudge.start();
    }

    function pointerEntered(): void {
        nudge.stop();
        if (active && !cursorHidden && !settle.running)
            settle.start();
    }

    Timer {
        id: nudge
        interval: 50
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            // Pointeur sur aucune surface de l'outil au bout d'1 s (surfaces très lentes à s'afficher, trou entre les écrans) :
            // capture quand même, plutôt que pas de capture.
            if (++root.nudges > 20) {
                stop();
                root.cursorHidden = true;
            } else {
                Compositor.nudgeCursor();
            }
        }
    }

    // Écran redessiné sans curseur : quelques images à 60 Hz.
    Timer {
        id: settle
        interval: 50
        onTriggered: root.cursorHidden = true
    }

    // Capture de la sélection : chaque écran qu'elle touche découpe sa part de son image figée, à sa résolution réelle
    // (modules/screenshot/ScreenshotTool.qml), puis addPiece ; une seule part est enregistrée telle quelle, plusieurs sont
    // assemblées en une image par un écran de la plus haute échelle (stitchRequested), à cette échelle (comme grim : la partie d'un
    // écran moins dense est agrandie). Sur aucun écran : outil fermé.
    signal captureRequested(int captureId, var rect, var screens)
    signal stitchRequested(int captureId, var pieces, string stitchScreen)

    property string capturePath: ""
    // Image brute (BMP, ~10 ms) écrite par Quickshell, encodée en PNG hors de lui (encode) : l'encodeur PNG de Qt bloquait tout
    // le shell 1,5 s pour un écran entier, ~7 s pour trois (mesuré le 2026-11-19).
    property string rawPath: ""
    property int expected: 0
    property var captureRect: null   // zone capturée, calée (capture)
    property point captureOrigin      // origine de sa grille de pixels
    // Parts reçues : { grab (ItemGrabResult), screen, scale, x, y, width, height (logiques globales), crop (« LxH » utiles) }.
    property var pieces: []

    function capture(): void {
        const s = selection;
        if (!active || !s || s.width <= 0 || s.height <= 0 || capturing || Session.lockActive)
            return;
        const names = Quickshell.screens.map(q => q.name);
        // Moins de Theme.screenshot.snap px sur un écran (fenêtre flottante qui dépasse un peu, arrondi d'une largeur
        // fractionnaire) : écran ignoré, sinon une bande de lui et toute l'image à son échelle ; sauf s'il n'y a pas mieux
        // (fenêtre presque hors du bureau : sa bande visible).
        const overlap = o => Math.min(Math.min(s.x + s.width, o.x + o.width) - Math.max(s.x, o.x),
            Math.min(s.y + s.height, o.y + o.height) - Math.max(s.y, o.y));
        const outs = Compositor.outputs.filter(o => names.includes(o.name));
        if (outs.length === 0) {
            close();
            return;
        }
        const limit = Math.min(Theme.screenshot.snap, Math.max(...outs.map(overlap)));
        const used = outs.filter(o => overlap(o) > 0 && overlap(o) >= limit);
        if (used.length === 0) {
            close();
            return;
        }
        // Zone ramenée aux écrans pris et calée sur la grille de pixels d'un écran de leur plus haute échelle (depuis son
        // origine : un bord d'écran peut tomber entre deux pixels de la grille absolue, 1366 × 1,25) : chaque écran en découpe
        // sa part, l'assemblage la remet dans le cadre exact de son écran (pas de pixel manquant aux jonctions).
        const k = Math.max(...used.map(o => o.scale));
        const ref = used.find(o => o.scale === k);
        const gx = v => ref.x + Math.round((v - ref.x) * k) / k, gy = v => ref.y + Math.round((v - ref.y) * k) / k;
        const x1 = gx(Math.max(s.x, Math.min(...used.map(o => o.x)))), y1 = gy(Math.max(s.y, Math.min(...used.map(o => o.y))));
        const x2 = gx(Math.min(s.x + s.width, Math.max(...used.map(o => o.x + o.width))));
        const y2 = gy(Math.min(s.y + s.height, Math.max(...used.map(o => o.y + o.height))));
        if (x2 <= x1 || y2 <= y1) {
            close();
            return;
        }
        const screens = [...new Set(used.map(o => o.name))];
        const id = ++nextCaptureId;
        captureRect = { x: x1, y: y1, width: x2 - x1, height: y2 - y1 };
        captureOrigin = Qt.point(ref.x, ref.y);
        activeCaptureId = id;
        capturePhase = "grab";
        captureScreens = screens;
        capturePath = nextPath();
        rawPath = `${Quickshell.env("XDG_RUNTIME_DIR") || "/tmp"}/qs-screenshot-${Quickshell.instanceId}-${id}-${capturePath.split("/").pop()}.bmp`;
        expected = screens.length;
        pieces = [];
        capturing = true;
        captureTimeout.restart();
        captureRequested(id, captureRect, screens);
    }

    function addPiece(captureId: int, piece: var): void {
        if (!isCurrentCapture(captureId, "grab"))
            return;
        if (!piece || !piece.grab || typeof piece.screen !== "string" || !captureScreens.includes(piece.screen))
            return;
        if (pieces.some(p => p.screen === piece.screen))
            return;
        pieces = [...pieces, piece];
        if (pieces.length < expected)
            return;
        const liveNames = Quickshell.screens.map(s => s.name);
        if (captureScreens.some(name => !liveNames.includes(name))) {
            abortCapture(captureId);
            return;
        }
        if (expected === 1) {
            const raw = rawPath;
            finish(captureId, piece.grab.saveToFile(raw), piece.crop, raw);
            return;
        }
        const maxScale = Math.max(...pieces.map(p => p.scale));
        const target = pieces.find(p => p.scale === maxScale);
        if (!target || !Compositor.output(target.screen)) {
            abortCapture(captureId);
            return;
        }
        capturePhase = "stitch";
        captureTimeout.restart();
        stitchRequested(captureId, pieces, target.screen);
    }

    // Image brute écrite (ok) : encodée en PNG, recadrée à `crop` (« LxH » en pixels : grabToImage ne rend que des tailles
    // logiques entières) ; dans tous les cas, outil fermé et fichier temporaire nettoyé.
    function finish(captureId: int, ok: bool, crop: string, rawFile: string): void {
        const file = rawFile ?? "";
        if (!capturing || captureId !== activeCaptureId) {
            if (file !== "" && file !== rawPath)
                cleanupTempFile(file);
            return;
        }
        const raw = file !== "" ? file : rawPath;
        const dest = capturePath;
        rawPath = "";
        captureTimeout.stop();
        if (ok && raw !== "")
            encode(raw, dest, crop);
        else
            cleanupTempFile(raw);
        close();
    }

    // Fichier de la capture : dossier Images XDG (comme le script de la touche Impr.) ; une autre capture dans la même seconde
    // prend un suffixe (-2, -3…) au lieu d'écraser la première.
    property string lastStamp: ""
    property int sameStamp: 0

    function nextPath(): string {
        const now = new Date();
        const pad = n => String(n).padStart(2, "0");
        const stamp = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
        sameStamp = stamp === lastStamp ? sameStamp + 1 : 1;
        lastStamp = stamp;
        return `${pictures}/screenshot/${stamp}${sameStamp > 1 ? `-${sameStamp}` : ""}.png`;
    }

    // Hors de Quickshell, à la suite : PNG (`magick`, compression 3 : un écran 4K en 0,6 s au lieu de 1,9 s, fichier 19 % plus
    // gros ; image brute effacée), presse-papiers, notification avec l'aperçu (indice
    // image-path ; icône du thème en repli) ; un clic (action « default ») montre le fichier dans le gestionnaire de fichiers
    // (org.freedesktop.FileManager1, Nemo ici). `notify-send --wait` vit jusqu'à la fermeture de la notification.
    function encode(raw: string, path: string, crop: string): void {
        const safeCrop = /^\d+x\d+$/.test(crop) ? crop : "";
        const uri = "file://" + path.split("/").map(encodeURIComponent).join("/");
        Quickshell.execDetached(["sh", "-c", `magick "$0" ${safeCrop !== "" ? `-crop ${safeCrop}+0+0 +repage` : ""} -define png:compression-level=3 "$1"; s=$?; rm -f -- "$0"; [ $s = 0 ] || exit 1
            c=; wl-copy --type image/png < "$1" && c=" · copied to clipboard"
            a=$(notify-send --app-name=${root.appName} --icon=${Theme.screenshot.notificationIcon} --hint="string:image-path:$1" \
                --action=default=Open --wait "Screenshot saved" "$2$c") && [ "$a" = default ] && gdbus call --session \
                --dest org.freedesktop.FileManager1 --object-path /org/freedesktop/FileManager1 \
                --method org.freedesktop.FileManager1.ShowItems "$3" "" >/dev/null`,
            raw, path, path.split("/").pop(), `[${JSON.stringify(uri)}]`]);
    }

    function ensureDirectory(): void {
        Quickshell.execDetached(["mkdir", "-p", `${pictures}/screenshot`]);
    }

    // `qs ipc call screenshot area|screen|window` (touche Impr., phase 10).
    IpcHandler {
        target: "screenshot"

        function area(): void {
            root.open("area");
        }

        function screen(): void {
            root.open("screen");
        }

        function window(): void {
            root.open("window");
        }

        function close(): void {
            root.close();
        }

        // Tests et raccourcis : zone choisie (coordonnées logiques globales), puis capture.
        function select(x: real, y: real, width: real, height: real): void {
            root.selection = { x: x, y: y, width: width, height: height };
        }

        function capture(): void {
            root.capture();
        }

        function isActive(): bool {
            return root.active;
        }
    }


    // Fenêtres des espaces affichés, de la plus basse à la plus haute (windowAt prend la dernière) : Sway, feuilles visibles
    // (`visible` : une fenêtre cachée par un plein écran ou un onglet garde son rectangle), flottantes après ; Hyprland, clients des
    // espaces affichés (l'ordre de `hyprctl clients` n'est pas l'empilement) : en mosaïque et agrandies (`$mod+TAB`) en dessous ;
    // au-dessus, flottantes et plein écran (`$mod+F`), par focus le plus récent (une flottante focalisée après le plein écran est
    // dessinée sur lui, sinon cachée : vu sur Hyprland 0.57) ; par-dessus tout, l'espace spécial ouvert sur un écran (`$mod+H`).
    Process {
        id: windowList
        stdout: StdioCollector {
            onStreamFinished: {
                if (!root.active)
                    return;
                let data;
                try {
                    data = JSON.parse(text);
                } catch (e) {
                    console.warn("Screenshot: liste des fenêtres illisible, mode fenêtre sans fenêtres :", e);
                    return;
                }
                const list = [];
                if (Compositor.isHyprland) {
                    const shown = (data.monitors ?? []).map(m => m.activeWorkspace?.id);
                    const special = (data.monitors ?? []).map(m => m.specialWorkspace?.name).filter(n => n);
                    // `fullscreen` : 1 agrandie, 2 plein écran.
                    const layer = c => (special.includes(c.workspace?.name) ? 2 : 0) + (c.floating || (c.fullscreen & 2) ? 1 : 0);
                    const age = c => c.focusHistoryID >= 0 ? c.focusHistoryID : Infinity;   // -1 : jamais focalisée
                    for (const c of (data.clients ?? []).filter(c => (shown.includes(c.workspace?.id) || special.includes(c.workspace?.name))
                            && !c.hidden && c.mapped !== false)
                            .sort((a, b) => layer(a) - layer(b) || (age(b) - age(a) || 0)))
                        list.push({ x: c.at[0], y: c.at[1], width: c.size[0], height: c.size[1], title: c.title });
                } else {
                    const visit = (node, visible) => {
                        if (node.type === "workspace")
                            visible = Compositor.workspaces.some(w => w.name === node.name && w.visible);
                        const children = [...(node.nodes ?? []), ...(node.floating_nodes ?? [])];
                        if (visible && children.length === 0 && (node.type === "con" || node.type === "floating_con") && node.pid
                                && node.visible)
                            list.push({ x: node.rect.x, y: node.rect.y, width: node.rect.width, height: node.rect.height, title: node.name });
                        for (const child of children)
                            visit(child, visible);
                    };
                    visit(data, false);
                }
                root.windows = list;
            }
        }
    }
}
