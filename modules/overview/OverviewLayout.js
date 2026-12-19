.pragma library

// Calculs purs de la vue d'ensemble (grille, placement, projection des fenêtres).
// Aucune dépendance QML implicite : sorties, répartition, dimensions et mesures du thème sont fournies explicitement.

// Écrans dans l'ordre physique (gauche → droite, puis haut → bas).
function sortOutputs(outputs) {
    return (outputs ?? []).slice().sort((a, b) => a.x - b.x || a.y - b.y);
}

// En-têtes de position pour une rangée d'écrans déjà triés (aucun nom d'écran en dur).
// Écrans empilés ou en L : pas d'en-têtes plutôt que des faux.
function outputLabels(outputs, labels) {
    const list = outputs ?? [];
    const n = list.length;
    const row = list.every((o, i) => i === 0 || o.x >= list[i - 1].x + list[i - 1].width - 1);
    const left = labels?.left ?? "";
    const center = labels?.center ?? "";
    const right = labels?.right ?? "";
    return list.map((o, i) => n < 2 || !row ? "" : i === 0 ? left : i === n - 1 ? right : n === 3 ? center : `${center} ${i}`);
}

// Clé texte de répartition effective des espaces par écran (espace déplacé à la main suit son écran, sinon bloc).
// Stable tant qu'aucun espace ne change d'écran : évite de recalculer `placed`, `layout` et les délégués.
function placementKey(blocks, workspaces, outputs) {
    if (!blocks)
        return "";
    const validOutputs = new Set();
    for (const o of outputs ?? [])
        if (o && o.name !== undefined)
            validOutputs.add(o.name);
    const workspaceOutput = new Map();
    for (const w of workspaces ?? [])
        if (w && !workspaceOutput.has(w.number))
            workspaceOutput.set(w.number, w.output);
    const parts = [];
    for (const name of Object.keys(blocks))
        for (const n of blocks[name] ?? []) {
            const on = workspaceOutput.get(n);
            parts.push(`${n}:${validOutputs.has(on) ? on : name}`);
        }
    return parts.join(",");
}

function parsePlacement(key) {
    const result = {};
    if (!key)
        return result;
    for (const pair of key.split(",")) {
        if (pair === "")
            continue;
        const i = pair.indexOf(":");
        if (i <= 0)
            continue;
        const name = pair.slice(i + 1);
        if (!Object.prototype.hasOwnProperty.call(result, name))
            result[name] = [];
        result[name].push(Number(pair.slice(0, i)));
    }
    return result;
}

// Grilles canoniques (sans colonne vide) pour un écran de k espaces : ≤ 3 reste en 1 colonne (préserve 3/3/3),
// ≥ 4 énumère chaque nombre de sous-colonnes c = ceil(k / r) en gardant le plus petit r pour chaque c.
function canonicalGrids(k) {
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

// Une seule échelle pour toutes les miniatures : la plus grande qui fait tenir les groupes d'écrans côte à côte (1 colonne
// pour ≤ 3 espaces, sinon sous-colonnes optimisant l'échelle globale, remplies par colonnes) sous la recherche.
// { scale, top, columns: [{ label, x, width, workspaces: [{ number, x, y, width, height, output }] }] }, en px logiques.
function computeLayout(outputs, placed, size, metrics) {
    const empty = { scale: 0, top: 0, columns: [] };
    const sorted = sortOutputs(outputs);
    const width = size?.width ?? 0;
    const height = size?.height ?? 0;
    if (sorted.length === 0 || width <= 0 || height <= 0 || !metrics)
        return empty;
    const labels = outputLabels(sorted, metrics);
    const map = placed ?? {};
    const items = sorted.map((o, i) => ({
        output: o,
        label: labels[i],
        nums: (Object.prototype.hasOwnProperty.call(map, o.name) ? map[o.name] : []).slice().sort((a, b) => a - b)
    })).filter(item => item.nums.length > 0);
    if (items.length === 0)
        return empty;
    const top = metrics.margin + metrics.searchHeight + metrics.workspaceGap;
    const headH = items.some(item => item.label !== "") ? metrics.headerHeight + metrics.workspaceGap : 0;
    // Sous le dernier espace : la marge, ou la place de l'icône et du titre d'une fenêtre qui touche son bas.
    const bottom = Math.max(metrics.margin,
        metrics.iconSize / 2 + metrics.iconPadding + metrics.captionGap + metrics.captionHeight + 2 * metrics.pillPaddingV);
    const availW = width - 2 * metrics.margin;
    const availH = height - top - bottom - headH;
    if (availW <= 0 || availH <= 0)
        return empty;
    const workH = o => o.height > metrics.barExclusiveZone ? o.height - metrics.barExclusiveZone : o.height;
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
        if (o.width <= 0 || wh <= 0)
            return;
        for (const g of options[idx]) {
            const hScale = (availH - metrics.workspaceGap * (g.rows - 1)) / (g.rows * wh);
            const nextH = Math.min(maxHScale, hScale);
            if (nextH <= 0)
                continue;
            current[idx] = g;
            search(idx + 1, rawW + g.cols * o.width, gapW + metrics.workspaceGap * (g.cols - 1), nextH, totalCols + g.cols);
        }
    }
    search(0, 0, metrics.columnGap * (items.length - 1), Infinity, 0);
    if (!bestChoice || bestS <= 0)
        return empty;
    const groups = items.map((item, i) => {
        const o = item.output;
        const g = bestChoice[i];
        const w = Math.floor(o.width * bestS), h = Math.floor(workH(o) * bestS);
        return {
            output: o, label: item.label, nums: item.nums, cols: g.cols, rows: g.rows, w: w, h: h,
            width: g.cols * w + (g.cols - 1) * metrics.workspaceGap,
            height: g.rows * h + (g.rows - 1) * metrics.workspaceGap
        };
    });
    const totalW = groups.reduce((sum, g) => sum + g.width, 0) + metrics.columnGap * (groups.length - 1);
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
                    x: gx + col * (g.w + metrics.workspaceGap),
                    y: gridTop + row * (g.h + metrics.workspaceGap),
                    width: g.w,
                    height: g.h,
                    output: g.output
                };
            })
        };
        x += g.width + metrics.columnGap;
        return column;
    });
    return { scale: bestS, top: headerY, columns: columns };
}

// Fenêtres placées, dans l'ordre de Tab (colonne, espace, haut puis gauche), mappées depuis l'emprise utile de l'espace
// (englobant des tuiles visibles, sinon zone utile sous la barre) vers la miniature : aucune bande vide au-dessus.
// Groupement par espace en un passage avant le tri ; indépendant du texte recherché.
// { boxes, entries: [{ key, window, workspace, wsX, wsY, wsWidth, wsOutput, wsScale, x, y, wx, wy, width, height, cx, cy }] }.
function computeScene(layout, windows) {
    const byWorkspace = new Map();
    for (const w of windows ?? []) {
        const ws = w.workspace;
        let group = byWorkspace.get(ws);
        if (!group) {
            group = [];
            byWorkspace.set(ws, group);
        }
        group.push(w);
    }
    const boxes = {};
    const entries = [];
    for (const column of layout?.columns ?? []) {
        for (const ws of column.workspaces) {
            const wsWins = byWorkspace.get(ws.number) ?? [];
            if (wsWins.length > 1)
                wsWins.sort((a, b) => a.y - b.y || a.x - b.x);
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
            if (box.width <= 0 || box.height <= 0)
                continue;
            const sx = ws.width / box.width, sy = ws.height / box.height;
            for (const w of wsWins) {
                const x0 = Math.max(box.x, w.x), y0 = Math.max(box.y, w.y);
                const x1 = Math.min(box.x + box.width, w.x + w.width), y1 = Math.min(box.y + box.height, w.y + w.height);
                if (x1 <= x0 || y1 <= y0)
                    continue;
                const lx = (x0 - box.x) * sx, ly = (y0 - box.y) * sy;
                const lw = (x1 - x0) * sx, lh = (y1 - y0) * sy;
                entries.push({
                    key: w.id, window: w, workspace: ws.number,
                    wsX: ws.x, wsY: ws.y, wsWidth: ws.width, wsOutput: ws.output.name, wsScale: ws.output.scale ?? 1,
                    x: lx, y: ly, wx: ws.x + lx, wy: ws.y + ly,
                    width: lw, height: lh,
                    cx: ws.x + lx + lw / 2, cy: ws.y + ly + lh / 2
                });
            }
        }
    }
    return { boxes: boxes, entries: entries };
}
