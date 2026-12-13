import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import Quickshell.Widgets
import qs.config
import qs.services
import qs.modules.bar
import qs.modules.wallpaper

// Vue d'ensemble (Super ; docs/superpowers/specs/2026-12-11-overview-design.md, 2026-12-13-overview-mosaic-design.md) : plein écran
// sur l'écran focalisé, par-dessus les barres ; un groupe par écran dans l'ordre physique (1 colonne jusqu'à 3 espaces, sinon grille
// adaptative remplie par colonnes), espaces (WorkspaceThumb) et fenêtres à leur place (WindowThumb).
// Frappe : recherche (fenêtres non trouvées atténuées, sélection sur la première trouvée) ; Tab / Maj+Tab : suivante / précédente ;
// flèches : la plus proche dans la direction ; Entrée ou clic : y aller ; glisser-déposer une fenêtre sur un autre espace : la déplacer
// sans fermer la vue ; clic sur le vide d'un espace : l'afficher ; Échap, Super ou clic à côté : fermer. OverlayPopup : un seul popup,
// rien pendant le verrouillage, clic sur un autre écran.
OverlayPopup {
    id: root

    property string query: ""
    property string selectedId: ""
    property int hoveredWorkspace: -1    // espace vide survolé à la souris (-1 sinon) ; mutuellement exclusif avec selectedId
    property var hoverFrom: null         // référence du survol : premier depuis l'ouverture, puis dernière sélection par la souris
    property bool selectFocused: false   // à l'ouverture : la fenêtre focalisée, dès qu'elle est dans la liste (relue après l'ouverture)
    property string focusedId: ""        // Hyprland : fenêtre active à l'ouverture (Sway : lue dans l'arbre)
    property int frozenNumber: -1        // Sway : espace affiché sur l'écran de la vue à l'ouverture (seul capturé sur cet écran)
    property string dragId: ""           // fenêtre en cours de glisser-déposer ("" au repos)
    readonly property var dragEntry: dragId !== "" ? entries.find(e => e.window.id === dragId) ?? null : null
    property point dragOffset: Qt.point(0, 0)
    property point dragPos: Qt.point(0, 0)
    property string pendingDropId: ""    // fenêtre tout juste déposée, maintenue sur place jusqu'à ce que le compositeur confirme
    property int pendingDropWorkspace: -1
    property point pendingSwapOrigin: Qt.point(-1, -1)
    readonly property bool dragging: dragEntry !== null
    readonly property string swapTargetId: swapTargetAt(dragPos)?.window.id ?? ""
    readonly property int dropWorkspace: {
        if (!dragging || swapTargetId !== "")
            return -1;
        const ws = workspaceAt(dragPos);
        return ws && ws.number !== dragEntry.workspace ? ws.number : -1;
    }

    // Écrans dans l'ordre physique et en-têtes de position (aucun nom d'écran en dur).
    readonly property var outputs: Compositor.outputs.slice().sort((a, b) => a.x - b.x || a.y - b.y)
    readonly property var labels: {
        const n = outputs.length;
        const T = Theme.overview;
        // Écrans en rangée seulement (l'un à droite du suivant) ; empilés ou en L : pas d'en-têtes plutôt que des faux.
        const row = outputs.every((o, i) => i === 0 || o.x >= outputs[i - 1].x + outputs[i - 1].width - 1);
        return outputs.map((o, i) => n < 2 || !row ? "" : i === 0 ? T.left : i === n - 1 ? T.right : n === 3 ? T.center : `${T.center} ${i}`);
    }

    // Une seule échelle pour toutes les miniatures : la plus grande qui fait tenir les groupes d'écrans côte à côte (1 colonne
    // pour ≤ 3 espaces, sinon sous-colonnes optimisant l'échelle globale, remplies par colonnes) sous la recherche.
    // { scale, top, columns: [{ label, x, width, workspaces: [{ number, x, y, width, height, output }] }] }, en px logiques.
    // Espaces de chaque écran : là où ils sont (un espace déplacé à la main suit son écran), sinon leur bloc (Outputs.blocks).
    // Clé texte intermédiaire (comme Outputs.blocksKey) : un changement d'espace courant ou de fenêtre sans déplacement d'espace
    // entre écrans ne recalcule ni `placed`, ni `layout`, ni les 18 délégués (même vue fermée).
    readonly property string placementKey: {
        const parts = [];
        for (const name in Outputs.blocks)
            for (const n of Outputs.blocks[name]) {
                const on = Compositor.workspaces.find(w => w.number === n)?.output;
                parts.push(`${n}:${outputs.some(o => o.name === on) ? on : name}`);
            }
        return parts.join(",");
    }
    readonly property var placed: {
        const result = {};
        for (const pair of placementKey.split(",")) {
            if (pair === "")
                continue;
            const i = pair.indexOf(":");
            const name = pair.slice(i + 1);
            (result[name] = result[name] ?? []).push(Number(pair.slice(0, i)));
        }
        return result;
    }

    // Taille et sortie de l'écran de la vue (celle de la fenêtre plein écran), connues dès l'ouverture, avant l'affichage.
    readonly property var viewOutput: Compositor.outputs.find(o => o.name === root.screen?.name) ?? null
    readonly property real viewWidth: screen?.width ?? 0
    readonly property real viewHeight: screen?.height ?? 0
    readonly property var liveBgShown: Wallpapers.forOutput(viewOutput, Compositor.outputs)
    // Fond figé vue fermée : parcourir le sélecteur de fonds ne déclenche aucun décodage 4K ni flou dans cette fenêtre cachée.
    property var bgOutput: null
    property var bgShown: null
    function syncBackground(): void {
        bgOutput = viewOutput;
        bgShown = liveBgShown;
    }
    onViewOutputChanged: if (opening || visible || showDelay.running) syncBackground()
    onLiveBgShownChanged: if (opening || visible || showDelay.running) syncBackground()

    // Grilles canoniques (sans colonne vide) pour un écran de k espaces : ≤ 3 reste en 1 colonne (préserve 3/3/3),
    // ≥ 4 énumère chaque nombre de sous-colonnes c = ceil(k / r) en gardant le plus petit r pour chaque c.
    function canonicalGrids(k: int): var {
        if (k <= 0)
            return [];
        if (k <= 3)
            return [{ cols: 1, rows: k }];
        const byCols = {};
        for (let r = 1; r <= k; r++) {
            const c = Math.ceil(k / r);
            if (byCols[c] === undefined || r < byCols[c])
                byCols[c] = r;
        }
        return Object.keys(byCols).map(Number).sort((a, b) => a - b).map(c => ({ cols: c, rows: byCols[c] }));
    }

    readonly property var layout: {
        const T = Theme.overview;
        const width = viewWidth, height = viewHeight;
        if (outputs.length === 0 || width <= 0 || height <= 0)
            return { scale: 0, top: 0, columns: [] };
        const items = outputs.map((o, i) => ({
            output: o,
            label: labels[i],
            nums: (placed[o.name] ?? []).slice().sort((a, b) => a - b)
        })).filter(item => item.nums.length > 0);
        if (items.length === 0)
            return { scale: 0, top: 0, columns: [] };
        const top = T.margin + T.searchHeight + T.workspaceGap;
        const headH = items.some(item => item.label !== "") ? header.implicitHeight + T.workspaceGap : 0;
        // Sous le dernier espace : la marge, ou la place de l'icône et du titre d'une fenêtre qui touche son bas.
        const bottom = Math.max(T.margin, T.iconSize / 2 + T.iconPadding + T.captionGap + caption.implicitHeight + 2 * T.pillPaddingV);
        const availW = width - 2 * T.margin;
        const availH = height - top - bottom - headH;
        if (availW <= 0 || availH <= 0)
            return { scale: 0, top: 0, columns: [] };
        const workH = o => o.height > Theme.bar.exclusiveZone ? o.height - Theme.bar.exclusiveZone : o.height;
        let multiCount = 0;
        const options = items.map(item => {
            if (item.nums.length >= 4 && ++multiCount > 3) {
                const c = Math.ceil(item.nums.length / 3);
                return [{ cols: c, rows: Math.ceil(item.nums.length / c) }];
            }
            return canonicalGrids(item.nums.length);
        });
        let bestS = 0, bestCols = Infinity, bestChoice = null;
        const current = new Array(items.length);
        function search(idx, rawW, gapW, maxHScale, totalCols) {
            if (idx === items.length) {
                if (rawW <= 0)
                    return;
                const s = Math.min((availW - gapW) / rawW, maxHScale);
                if (s > 0 && (s > bestS + 1e-6 || (Math.abs(s - bestS) <= 1e-6 && totalCols < bestCols))) {
                    bestS = s;
                    bestCols = totalCols;
                    bestChoice = current.slice();
                }
                return;
            }
            const o = items[idx].output;
            const wh = workH(o);
            for (const g of options[idx]) {
                const hScale = (availH - T.workspaceGap * (g.rows - 1)) / (g.rows * wh);
                const nextH = Math.min(maxHScale, hScale);
                if (nextH <= 0)
                    continue;
                current[idx] = g;
                search(idx + 1, rawW + g.cols * o.width, gapW + T.workspaceGap * (g.cols - 1), nextH, totalCols + g.cols);
            }
        }
        search(0, 0, T.columnGap * (items.length - 1), Infinity, 0);
        if (!bestChoice || bestS <= 0)
            return { scale: 0, top: 0, columns: [] };
        const groups = items.map((item, i) => {
            const o = item.output;
            const g = bestChoice[i];
            const w = Math.floor(o.width * bestS), h = Math.floor(workH(o) * bestS);
            return {
                output: o, label: item.label, nums: item.nums, cols: g.cols, rows: g.rows, w: w, h: h,
                width: g.cols * w + (g.cols - 1) * T.workspaceGap,
                height: g.rows * h + (g.rows - 1) * T.workspaceGap
            };
        });
        const totalW = groups.reduce((sum, g) => sum + g.width, 0) + T.columnGap * (groups.length - 1);
        const maxH = groups.reduce((m, g) => Math.max(m, g.height), 0);
        const gridTop = top + headH + Math.max(0, Math.floor((availH - maxH) / 2));
        const headerY = headH > 0 ? gridTop - headH : top;
        let x = (width - totalW) / 2;
        const columns = groups.map(g => {
            const gx = Math.round(x);
            const column = {
                label: g.label,
                x: gx,
                width: g.width,
                workspaces: g.nums.map((n, j) => {
                    const col = Math.floor(j / g.rows);
                    const row = j % g.rows;
                    return {
                        number: n,
                        x: gx + col * (g.w + T.workspaceGap),
                        y: gridTop + row * (g.h + T.workspaceGap),
                        width: g.w,
                        height: g.h,
                        output: g.output
                    };
                })
            };
            x += g.width + T.columnGap;
            return column;
        });
        return { scale: bestS, top: headerY, columns: columns };
    }

    // Fenêtres placées, dans l'ordre de Tab (colonne, espace, haut puis gauche), mappées depuis l'emprise utile de l'espace
    // (englobant des tuiles visibles, sinon zone utile sous la barre) vers la miniature : aucune bande vide au-dessus.
    // { key (id de la fenêtre), window, workspace, wsX, wsY, wsWidth, wsOutput, wsScale, x, y (dans la miniature), wx, wy
    // (dans la vue), width, height, cx, cy (centre, dans la vue) }. Indépendant de `query` : frapper ne recrée ni ne retrie rien.
    readonly property var scene: {
        const boxes = {};
        const list = [];
        for (const column of layout.columns)
            for (const ws of column.workspaces) {
                const wsWins = Windows.windows.filter(w => w.workspace === ws.number).sort((a, b) => a.y - b.y || a.x - b.x);
                const tiled = wsWins.filter(w => !w.floating && !w.hidden);
                const workArea = wsWins.find(w => w.area)?.area ?? null;
                const fullArea = { x: 0, y: 0, width: ws.output.width, height: ws.output.height };
                const validArea = workArea && workArea.width > 0 && workArea.height > 0 ? workArea : fullArea;
                let box = wsWins.some(w => w.fullscreen) ? fullArea : validArea;
                if (tiled.length > 0) {
                    let bx0 = Infinity, by0 = Infinity, bx1 = -Infinity, by1 = -Infinity;
                    for (const w of tiled) {
                        bx0 = Math.min(bx0, Math.max(0, w.x));
                        by0 = Math.min(by0, Math.max(0, w.y));
                        bx1 = Math.max(bx1, Math.min(ws.output.width, w.x + w.width));
                        by1 = Math.max(by1, Math.min(ws.output.height, w.y + w.height));
                    }
                    // N'ajuster au rectangle des tuiles que s'il couvre l'espace utile (sinon une fenêtre pseudo-tuilée Super+P serait étirée).
                    if (bx1 - bx0 >= validArea.width * 0.85 && by1 - by0 >= validArea.height * 0.85)
                        box = { x: bx0, y: by0, width: bx1 - bx0, height: by1 - by0 };
                }
                boxes[ws.number] = box;
                const sx = ws.width / box.width, sy = ws.height / box.height;
                for (const w of wsWins) {
                    const x0 = Math.max(box.x, w.x), y0 = Math.max(box.y, w.y);
                    const x1 = Math.min(box.x + box.width, w.x + w.width), y1 = Math.min(box.y + box.height, w.y + w.height);
                    if (x1 <= x0 || y1 <= y0)
                        continue;
                    const lx = (x0 - box.x) * sx, ly = (y0 - box.y) * sy;
                    const lw = (x1 - x0) * sx, lh = (y1 - y0) * sy;
                    list.push({
                        key: w.id, window: w, workspace: ws.number,
                        wsX: ws.x, wsY: ws.y, wsWidth: ws.width, wsOutput: ws.output.name, wsScale: ws.output.scale ?? 1,
                        x: lx, y: ly, wx: ws.x + lx, wy: ws.y + ly,
                        width: lw, height: lh,
                        cx: ws.x + lx + lw / 2, cy: ws.y + ly + lh / 2
                    });
                }
            }
        return { boxes: boxes, entries: list };
    }
    readonly property var entries: scene.entries
    readonly property var workspaceBoxes: scene.boxes
    readonly property var selectedEntry: entries.find(e => e.window.id === selectedId) ?? null   // null : fenêtre fermée entre-temps
    readonly property var flatWorkspaces: [].concat(...layout.columns.map(c => c.workspaces))
    readonly property var visibleCounts: {
        const counts = {};
        for (const e of entries)
            if (!e.window.hidden)
                counts[e.workspace] = (counts[e.workspace] ?? 0) + 1;
        return counts;
    }

    // Sway : espace non vide affiché sur son écran (un espace vide montre directement son fond d'écran, sans barre) ;
    // sur l'écran de la vue, celui de l'ouverture seulement (affiché ensuite : la capture montrerait la vue elle-même, tuiles à la place).
    function isScreenCaptured(number: int, outputName: string): bool {
        if (!Compositor.isSway)
            return false;
        const info = Compositor.workspaces.find(w => w.number === number);
        return (info?.visible ?? false) && !(info?.empty ?? true) && (outputName !== screen?.name || number === frozenNumber);
    }

    function clearPendingDrop(): void {
        pendingDropId = "";
        pendingDropWorkspace = -1;
        pendingSwapOrigin = Qt.point(-1, -1);
        dropHoldTimer.stop();
    }

    onEntriesChanged: {
        if (hoveredWorkspace !== -1 && (visibleCounts[hoveredWorkspace] ?? 0) > 0)
            hoveredWorkspace = -1;
        if (dragId !== "" && dragEntry === null)
            cancelDrag();
        if (!selectFocused && selectedId !== "" && selectedEntry === null)
            selectedId = "";
        if (pendingDropId !== "") {
            const e = entries.find(e => e.window.id === pendingDropId);
            const done = !e
                || (pendingDropWorkspace !== -1 && e.workspace === pendingDropWorkspace)
                || (pendingSwapOrigin.x >= 0 && Math.hypot(e.wx - pendingSwapOrigin.x, e.wy - pendingSwapOrigin.y) > 4);
            if (done)
                clearPendingDrop();
        }
        if (!selectFocused || entries.length === 0)
            return;
        const id = focusedEntryId();
        if (id !== "" || focusedId === "") {   // Hyprland : attendue jusqu'à ce que la relecture l'ajoute
            selectFocused = false;
            hoveredWorkspace = -1;
            selectedId = id;
        }
    }

    function focusedEntryId(): string {
        return entries.find(e => focusedId !== "" ? e.window.id === focusedId : e.window.focused)?.window.id ?? "";
    }
    onQueryChanged: {
        selectFocused = false;
        if (query !== "")
            hoveredWorkspace = -1;
        selectedId = query === "" ? selectedId : entries.find(e => Windows.matches(e.window, query))?.window.id ?? "";
    }

    function open(): void {
        if (visible || showDelay.running || Session.lockActive)
            return;
        screen = Outputs.focusedScreen();
        prepareOpen(null);   // les autres popups se ferment (OverlayPopup)
        input.text = "";
        dragId = "";
        hoveredWorkspace = -1;
        clearPendingShow();
        clearPendingDrop();
        hoverFrom = null;
        frozenNumber = Compositor.workspaces.find(w => w.visible && !w.empty && w.output === screen?.name)?.number ?? -1;
        // Fenêtre focalisée lue avant l'affichage : la vue prend ensuite le clavier (Hyprland : plus de fenêtre active).
        opening = true;
        syncBackground();
        loaded = true;
        Windows.refresh();
        focusedId = Windows.focusedId();
        selectedId = focusedEntryId();
        selectFocused = selectedId === "";
        // Fond d'écran (1re ouverture ou changement d'écran) et captures Sway : attendre qu'ils soient prêts (300 ms au plus)
        // pour éviter tout flash de fond uni `crust` à l'affichage.
        if (Compositor.isSway || !bgReady) {
            showWaits = 0;
            showDelay.restart();
        } else {
            show();
        }
        opening = false;
    }
    property bool opening: false
    property bool loaded: false   // vue déjà ouverte une fois : fond flouté gardé
    readonly property bool bgReady: !loaded || (bgLoader.item?.ready ?? false)

    function capturesReady(): bool {
        if (!Compositor.isSway)
            return true;
        for (let i = 0; i < thumbs.count; i++)
            if (!(thumbs.itemAt(i)?.captureReady ?? true))
                return false;
        return true;
    }

    function tryShow(): void {
        if (showDelay.running && bgReady && !Windows.loading && capturesReady()) {
            showDelay.stop();
            show();
        }
    }

    Connections {
        target: Windows
        function onLoadingChanged() {
            if (!Windows.loading)
                root.tryShow();
        }
    }

    // Liste des fenêtres tenue à jour vue ouverte (ou sur le point de l'être) seulement.
    Binding {
        target: Windows
        property: "active"
        value: root.opening || root.visible || showDelay.running
    }

    // Survol d'une fenêtre (`at` : dans la vue). Sélection seulement si le pointeur s'est éloigné de la référence : ni la
    // fenêtre apparue sous le pointeur immobile (la fenêtre focalisée garde la sélection), ni les survols synthétiques de Qt
    // quand la scène change (Tab, aperçus) ; pas non plus une fenêtre écartée par la recherche.
    function hover(entry: var, at: point): void {
        if (dragging || pendingDropId !== "")
            return;
        if (hoverFrom === null) {
            hoverFrom = at;
            return;
        }
        if (Math.abs(at.x - hoverFrom.x) + Math.abs(at.y - hoverFrom.y) < 2 || !Windows.matches(entry.window, query))
            return;
        hoverFrom = at;
        selectFocused = false;
        hoveredWorkspace = -1;
        selectedId = entry.window.id;
    }

    // Survol d'un espace vide : même règle de mouvement que `hover`, et désélectionne toute fenêtre (un seul highlight à la fois).
    // Ignoré pendant une recherche active : frôler un espace vide ne doit pas effacer le résultat ni détourner Entrée.
    function hoverEmpty(number: int, at: point): void {
        if (dragging || pendingDropId !== "" || query !== "")
            return;
        if (hoverFrom === null) {
            hoverFrom = at;
            return;
        }
        if (Math.abs(at.x - hoverFrom.x) + Math.abs(at.y - hoverFrom.y) < 2)
            return;
        hoverFrom = at;
        selectFocused = false;
        selectedId = "";
        hoveredWorkspace = number;
    }

    function leaveEmpty(number: int): void {
        if (hoveredWorkspace === number)
            hoveredWorkspace = -1;
    }

    function workspaceAt(at: point): var {
        for (const column of layout.columns)
            for (const ws of column.workspaces)
                if (at.x >= ws.x && at.x <= ws.x + ws.width && at.y >= ws.y && at.y <= ws.y + ws.height)
                    return ws;
        return null;
    }

    // Fenêtre pavée cible dans le même espace pour un échange par glisser-déposer (ni flottante, ni plein écran, ni cachée).
    function swapTargetAt(at: point): var {
        if (!dragging || dragEntry.window.floating || dragEntry.window.fullscreen)
            return null;
        for (const e of entries) {
            if (e.window.id === dragId || e.workspace !== dragEntry.workspace
                    || e.window.floating || e.window.fullscreen || e.window.hidden)
                continue;
            if (at.x >= e.wx && at.x <= e.wx + e.width && at.y >= e.wy && at.y <= e.wy + e.height)
                return e;
        }
        return null;
    }

    function beginDrag(entry: var, pressAt: point, at: point): void {
        clearPendingDrop();
        hoveredWorkspace = -1;
        dragOffset = Qt.point(pressAt.x - entry.wx, pressAt.y - entry.wy);
        dragPos = at;
        dragId = entry.window.id;
        selectFocused = false;
        selectedId = entry.window.id;
    }

    function updateDrag(at: point): void {
        if (dragging)
            dragPos = at;
    }

    function cancelDrag(): void {
        if (dragging)
            hoverFrom = dragPos;
        dragId = "";
    }

    function finishDrag(at: point): void {
        if (!dragging)
            return;
        const entry = dragEntry;
        const swapTarget = swapTargetAt(at);
        const target = swapTarget ? null : workspaceAt(at);
        dragId = "";
        hoverFrom = at;
        if (swapTarget) {
            // Maintenir la miniature sur place jusqu'à la relecture des nouvelles coordonnées (évite un retour éclair).
            dragPos = at;
            pendingDropId = entry.window.id;
            pendingDropWorkspace = -1;
            pendingSwapOrigin = Qt.point(entry.wx, entry.wy);
            dropHoldTimer.restart();
            if (Compositor.isSway && entry.workspace === frozenNumber)
                frozenNumber = -1;
            Windows.swapWindows(entry.window, swapTarget.window);
            return;
        }
        if (!target || target.number === entry.workspace)
            return;
        // Maintenir la miniature à l'endroit du dépôt jusqu'à l'événement du compositeur (évite un retour éclair à l'ancien espace).
        dragPos = at;
        pendingDropId = entry.window.id;
        pendingDropWorkspace = target.number;
        pendingSwapOrigin = Qt.point(-1, -1);
        dropHoldTimer.restart();
        // Sway : l'espace affiché sur l'écran de la vue a une capture figée ; s'il change, passer en tuiles plutôt que garder une image périmée.
        if (Compositor.isSway && (entry.workspace === frozenNumber || target.number === frozenNumber))
            frozenNumber = -1;
        Windows.moveToWorkspace(entry.window, target.number, target.output.name);
    }

    Timer {
        id: dropHoldTimer
        interval: 250
        onTriggered: {
            const retrySwap = root.pendingSwapOrigin.x >= 0;
            root.clearPendingDrop();
            if (retrySwap)
                Windows.sync();
        }
    }

    function show(): void {
        if (Session.lockActive || !screen || !Quickshell.screens.includes(screen)) {
            showDelay.stop();
            return;
        }
        visible = true;
        input.forceActiveFocus();
    }

    function toggle(): void {
        visible || showDelay.running ? dismiss() : open();
    }

    // Fermeture, ouverture ou focus en attente compris.
    function dismiss(): void {
        showDelay.stop();
        clearPendingShow();
        close();
    }

    function missingPreviews(): var {
        const missing = [];
        for (let i = 0; i < windowThumbs.count; i++) {
            const item = windowThumbs.itemAt(i);
            if (item && !item.previewReady)
                missing.push(item.entry.window.title);
        }
        return missing;
    }

    function highlights(): var {
        const list = [];
        for (let i = 0; i < thumbs.count; i++) {
            const item = thumbs.itemAt(i);
            if (item?.highlighted)
                list.push(`ws:${item.workspace.number}`);
        }
        for (let i = 0; i < windowThumbs.count; i++) {
            const item = windowThumbs.itemAt(i);
            if (item?.highlighted)
                list.push(`win:${item.entry.window.title}`);
        }
        return list;
    }

    function badgeRadius(): real {
        return workspaceBadges.itemAt(0)?.radius ?? -1;
    }

    function closeButtons(): var {
        const list = [];
        for (let i = 0; i < windowThumbs.count; i++) {
            const item = windowThumbs.itemAt(i);
            if (item?.closeVisible)
                list.push(item.closeBox());
        }
        return list;
    }

    // Ferme proprement une fenêtre depuis la vue (croix ou clic molette) sans fermer la vue.
    function closeWindow(entry: var, at: point): void {
        if (!entry || dragging || pendingDropId !== "")
            return;
        hoverFrom = at;
        if (Compositor.isSway && entry.workspace === frozenNumber)
            frozenNumber = -1;
        Windows.closeWindow(entry.window);
    }

    property var pendingShow: null

    function clearPendingShow(): void {
        pendingShow = null;
        pendingShowTimer.stop();
    }

    function flushPendingShow(): void {
        const w = pendingShow;
        if (!w)
            return;
        clearPendingShow();
        if (!Session.lockActive)
            Windows.show(w);
    }

    Timer {
        id: pendingShowTimer
        interval: 80
        onTriggered: root.flushPendingShow()
    }

    // Hyprland : attendre le retrait effectif de la surface Overlay (clavier exclusif) avant `Windows.show`, sinon sur le même
    // écran `hl.dsp.window.fullscreen` n'a aucune fenêtre active et ne transfère pas l'agrandissement.
    onKeyboardActiveChanged: if (!keyboardActive && pendingShow) Qt.callLater(flushPendingShow)

    function accept(entry: var): void {
        if (Compositor.isHyprland && keyboardActive) {
            pendingShow = entry.window;
            pendingShowTimer.restart();
            close();
            return;
        }
        close();
        Windows.show(entry.window);
    }

    // Suivante / précédente parmi les fenêtres trouvées, en boucle.
    function step(direction: int): void {
        const found = entries.filter(e => Windows.matches(e.window, query));
        if (found.length === 0)
            return;
        const i = found.findIndex(e => e.window.id === selectedId);
        selectFocused = false;
        hoveredWorkspace = -1;
        selectedId = found[i >= 0 ? (i + direction + found.length) % found.length : direction > 0 ? 0 : found.length - 1].window.id;
    }

    // Fenêtre trouvée la plus proche dans la direction (dx, dy) : distance dans l'axe, plus le double de l'écart sur l'autre axe.
    function move(dx: int, dy: int): void {
        const from = selectedEntry;
        if (!from) {
            step(1);
            return;
        }
        let best = null, bestScore = Infinity;
        for (const e of entries) {
            if (!Windows.matches(e.window, query) || e === from)
                continue;
            const along = (e.cx - from.cx) * dx + (e.cy - from.cy) * dy;
            if (along <= 0)
                continue;
            const score = along + 2 * Math.abs((e.cx - from.cx) * dy + (e.cy - from.cy) * dx);
            if (score < bestScore) {
                best = e;
                bestScore = score;
            }
        }
        if (best) {
            selectFocused = false;
            hoveredWorkspace = -1;
            selectedId = best.window.id;
        }
    }

    function handleKey(event: var): bool {
        if (dragging) {
            if (event.key === Qt.Key_Escape)
                cancelDrag();
            return true;
        }
        switch (event.key) {
        case Qt.Key_Escape:
            close();
            break;
        case Qt.Key_Return:
        case Qt.Key_Enter:
            if (selectedEntry)
                accept(selectedEntry);
            else if (hoveredWorkspace > 0) {
                const ws = hoveredWorkspace;
                close();
                Outputs.focus(ws);
            }
            break;
        case Qt.Key_Tab:
            step(1);
            break;
        case Qt.Key_Backtab:
            step(-1);
            break;
        case Qt.Key_Left:
            move(-1, 0);
            break;
        case Qt.Key_Right:
            move(1, 0);
            break;
        case Qt.Key_Up:
            move(0, -1);
            break;
        case Qt.Key_Down:
            move(0, 1);
            break;
        default:
            return false;
        }
        return true;
    }

    // Plein écran, barres comprises ; clic à côté de la recherche et des miniatures : fermeture (OverlayPopup).
    WlrLayershell.namespace: "quickshell-overview"
    exclusionMode: ExclusionMode.Ignore
    frameItem: search
    onClosing: {
        cancelDrag();
        hoveredWorkspace = -1;
        clearPendingDrop();
        showDelay.stop();
        input.text = "";
    }

    // Autre popup ouvert pendant l'attente : ouverture ou focus différé abandonnés.
    Connections {
        target: BarState
        function onClosePopups(keep) {
            if (!keep.includes(root)) {
                showDelay.stop();
                root.clearPendingShow();
            }
        }
    }

    property int showWaits: 0
    Timer {
        id: showDelay
        interval: 50
        onTriggered: {
            if ((!root.bgReady || Windows.loading || !root.capturesReady()) && ++root.showWaits < 6) {
                restart();
                return;
            }
            root.show();
        }
    }

    // Fond : fond d'écran de cet écran, flouté, sous un voile (comme l'écran de verrouillage).
    Rectangle {
        anchors.fill: parent
        color: Theme.color.crust
    }

    // Gardé chargé après la première ouverture et dimensionné d'après `bgOutput` (pas `anchors.fill`, qui passe par 0×0 à la
    // réouverture de la surface PanelWindow, ni `screen` séparément de `bgOutput.scale` qui déclencherait un décodage transitoire
    // à la mauvaise échelle lors d'une bascule d'écran) : fond prêt dès l'affichage, sans flash uni.
    Loader {
        id: bgLoader
        width: root.bgOutput?.width ?? root.viewWidth
        height: root.bgOutput?.height ?? root.viewHeight
        active: root.loaded
        sourceComponent: WallpaperView {
            output: root.bgOutput
            shown: root.bgShown
            onDisplayed: root.tryShow()
        }
        layer.enabled: active
        layer.effect: MultiEffect {
            blurEnabled: true
            blur: 1
            blurMax: Theme.overview.blur
        }
    }

    Rectangle {
        anchors.fill: parent
        color: Theme.overview.veil

        HoverHandler {
            onPointChanged: if (hovered && root.visible && root.hoverFrom === null) root.hoverFrom = point.position
        }
    }

    // Recherche : pilule en haut, centrée.
    Rectangle {
        id: search
        x: Math.round((parent.width - width) / 2)
        y: Theme.overview.margin
        width: Theme.overview.searchWidth
        height: Theme.overview.searchHeight
        radius: Theme.squareSurfaceCorners ? 0 : height / 2
        color: Theme.overview.searchBackground
        border.width: Theme.overview.searchBorderWidth
        border.color: Theme.overview.searchBorder

        Text {
            id: glyph
            anchors.left: parent.left
            anchors.leftMargin: Theme.overview.pillPaddingH
            anchors.verticalCenter: parent.verticalCenter
            text: Theme.icon.search
            font.family: Theme.font.icons
            font.pointSize: Theme.font.launcherSearchIconPt
            color: Theme.overview.searchText
        }

        TextInput {
            id: input
            anchors.left: glyph.right
            anchors.right: parent.right
            anchors.leftMargin: Theme.overview.pillPaddingH
            anchors.rightMargin: Theme.overview.pillPaddingH
            anchors.verticalCenter: parent.verticalCenter
            clip: true
            font.family: Theme.font.text
            font.pointSize: Theme.font.launcherPt
            color: Theme.overview.searchText
            onTextChanged: root.query = text
            Keys.onPressed: event => event.accepted = root.handleKey(event)

            Text {
                visible: input.text === ""
                text: Theme.overview.placeholder
                font: input.font
                color: Theme.overview.placeholderColor
            }
        }
    }

    Text {
        id: header
        visible: false
        text: "Ag"
        font.family: Theme.font.text
        font.pixelSize: Theme.overview.headerPx
        font.bold: true
    }

    Text {
        id: caption
        visible: false
        text: "Ag"
        font.family: Theme.font.text
        font.pointSize: Theme.overview.captionPt
    }

    Repeater {
        model: root.layout.columns

        Text {
            required property var modelData
            visible: modelData.label !== ""
            x: modelData.x
            y: root.layout.top
            width: modelData.width
            horizontalAlignment: Text.AlignHCenter
            text: modelData.label
            font.family: Theme.font.text
            font.pixelSize: Theme.overview.headerPx
            font.bold: true
            font.capitalization: Font.AllUppercase
            font.letterSpacing: Theme.overview.headerLetterSpacing
            color: Theme.overview.header
        }
    }

    // ScriptModel : miniatures gardées (et leurs images, leurs captures) quand la disposition est recalculée, modelData mis à jour.
    Repeater {
        id: thumbs
        model: ScriptModel {
            values: root.flatWorkspaces
            objectProp: "number"
        }

        WorkspaceThumb {
            required property var modelData
            workspace: modelData
            visibleCount: root.visibleCounts[modelData.number] ?? 0
            hovered: root.hoveredWorkspace === modelData.number
            contentBox: root.workspaceBoxes[modelData.number] ?? null
            active: root.opening || root.visible || showDelay.running
            loading: Windows.loading
            frozen: modelData.output.name === root.screen?.name
            screenCapture: root.isScreenCaptured(modelData.number, modelData.output.name)
            viewScale: root.layout.scale
            pixelRatio: root.viewOutput?.scale ?? 1
            dragging: root.dragging || root.pendingDropId !== ""
            dropTarget: (root.dragging ? root.dropWorkspace : root.pendingDropWorkspace) === modelData.number
            onCaptureReadyChanged: if (captureReady) root.tryShow()
            onEmptyHovered: at => root.hoverEmpty(modelData.number, at)
            onEmptyExited: root.leaveEmpty(modelData.number)
            onEmptyClicked: {
                root.close();
                Outputs.focus(modelData.number);
            }
        }
    }

    // Repeater unique pour toutes les fenêtres, trié par id (ordre stable) : déplacer une fenêtre entre deux espaces ne décale
    // aucun délégué et garde chaque ScreencopyView vivant sur son Toplevel (0 ms de coupure, même d'un écran à l'autre).
    Repeater {
        id: windowThumbs
        model: ScriptModel {
            values: root.entries.slice().sort((a, b) => a.key < b.key ? -1 : a.key > b.key ? 1 : 0)
            objectProp: "key"
        }

        WindowThumb {
            required property var modelData
            entry: modelData
            matched: Windows.matches(modelData.window, root.query)
            selected: modelData.window.id === root.selectedId
            active: root.opening || root.visible || showDelay.running
            underCapture: root.isScreenCaptured(modelData.workspace, modelData.wsOutput)
            framed: (root.visibleCounts[modelData.workspace] ?? 0) > 1
            dragging: root.dragging
            dragged: modelData.window.id === root.dragId
            swapTarget: modelData.window.id === root.swapTargetId
            held: modelData.window.id === root.pendingDropId
            dragPos: dragged || held ? root.dragPos : Qt.point(0, 0)
            dragOffset: dragged || held ? root.dragOffset : Qt.point(0, 0)
            onClicked: root.accept(modelData)
            onCloseRequested: at => root.closeWindow(modelData, at)
            onHovered: at => root.hover(modelData, at)
            onDragStarted: (pressAt, at) => root.beginDrag(modelData, pressAt, at)
            onDragMoved: at => root.updateDrag(at)
            onDragEnded: at => root.finishDrag(at)
            onDragCanceled: root.cancelDrag()
        }
    }

    readonly property var workspaceGlyphs: Theme.icon.workspaces[Settings.profile] ?? []

    // Pastilles des glyphes d'espaces : au-dessus des fenêtres au repos (z 11–15), sous le titre sélectionné (z 30) et la fenêtre
    // en cours de glisser-déposer (z 100).
    Repeater {
        id: workspaceBadges
        model: ScriptModel {
            values: root.flatWorkspaces
            objectProp: "number"
        }

        Rectangle {
            required property var modelData
            readonly property bool shown: Compositor.workspaces.find(w => w.number === modelData.number)?.visible ?? false
            readonly property bool hasGlyph: modelData.number >= 1 && modelData.number <= root.workspaceGlyphs.length

            x: modelData.x + Theme.overview.pillMargin
            y: modelData.y + Theme.overview.pillMargin
            height: hasGlyph ? Theme.overview.glyphPx + 2 * (Theme.overview.iconPadding + Theme.overview.badgeBorderWidth)
                : badge.implicitHeight + 2 * (Theme.overview.pillPaddingV + Theme.overview.badgeBorderWidth)
            width: hasGlyph ? height : Math.max(height, badge.implicitWidth + 2 * (Theme.overview.pillPaddingH + Theme.overview.badgeBorderWidth))
            radius: Theme.overview.badgeRadius
            color: Theme.overview.badgeBackground
            border.width: Theme.overview.badgeBorderWidth
            border.color: Theme.overview.badgeBorder
            z: 20

            TextMetrics {
                id: badgeMetrics
                font: badge.font
                text: badge.text
            }

            Text {
                id: badge
                readonly property rect ink: badgeMetrics.tightBoundingRect
                anchors.centerIn: parent
                anchors.horizontalCenterOffset: parent.hasGlyph && ink.width > 0 ? Math.round(implicitWidth / 2 - (ink.x + ink.width / 2)) : 0
                anchors.verticalCenterOffset: parent.hasGlyph && ink.height > 0 ? Math.round(implicitHeight / 2 - (baselineOffset + ink.y + ink.height / 2)) : 0
                text: parent.hasGlyph ? root.workspaceGlyphs[modelData.number - 1] : String(modelData.number)
                font.family: parent.hasGlyph ? Theme.font.icons : Theme.font.text
                font.pixelSize: Theme.overview.glyphPx
                font.bold: !parent.hasGlyph
                color: parent.shown ? Theme.overview.current : Theme.overview.badgeText
            }
        }
    }

    // Titre de la fenêtre sélectionnée, centré dessous et gardé dans la largeur de son espace (au-dessus des pastilles d'espaces).
    Rectangle {
        readonly property var entry: root.selectedEntry
        readonly property bool isTile: entry !== null && entry.window.toplevel == null
            && !root.isScreenCaptured(entry.workspace, entry.wsOutput)
        readonly property real iconFoot: Theme.overview.iconSize + 2 * Theme.overview.iconPadding

        visible: entry !== null && !root.dragging && root.pendingDropId === ""
        z: 30
        x: entry ? Math.max(entry.wsX, Math.min(entry.wx + (entry.width - width) / 2, entry.wsX + entry.wsWidth - width)) : 0
        y: entry ? entry.wy + (isTile ? entry.height : entry.height + iconFoot / 2) + Theme.overview.captionGap : 0
        width: captionText.width + 2 * Theme.overview.pillPaddingH
        height: captionText.implicitHeight + 2 * Theme.overview.pillPaddingV
        radius: Theme.squareSurfaceCorners ? 0 : height / 2
        color: Theme.overview.captionBackground

        Text {
            id: captionText
            anchors.centerIn: parent
            width: parent.entry ? Math.min(implicitWidth, parent.entry.wsWidth - 2 * Theme.overview.pillPaddingH) : 0
            text: parent.entry ? (parent.entry.window.title || parent.entry.window.name) : ""
            font.family: Theme.font.text
            font.pointSize: Theme.overview.captionPt
            color: Theme.overview.captionText
            elide: Text.ElideRight
        }

        MouseArea {
            anchors.fill: parent
            onClicked: if (root.selectedEntry && !root.dragging) root.accept(root.selectedEntry)
        }
    }
}
