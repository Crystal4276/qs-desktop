pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.I3

// Fenêtres ouvertes, pour la vue d'ensemble (modules/overview, Super) :
// { id, appId, title, name, icon, workspace, output, x, y, width, height, focused, hidden, toplevel }. Géométrie en px logiques,
// relative à l'écran de la fenêtre (place de tuile pour une fenêtre maximisée, voir tilePlace, et taille réelle dans
// fullWidth, fullHeight) ; `hidden` : onglet ou membre de
// groupe non affiché ; `toplevel` : source de l'aperçu en direct (Hyprland ; null sous Sway, dont Quickshell 0.3.2 ne capture
// pas les fenêtres). Sway : arbre relu à l'ouverture et sur les événements de fenêtres (Quickshell.I3 ne suit pas les fenêtres).
// Hyprland : Quickshell.Hyprland, géométrie relue par refreshToplevels(). Espaces numérotés seulement (ni scratchpad de Sway,
// ni espaces spéciaux d'Hyprland).
Singleton {
    id: root

    property var swayWindows: []
    property bool active: false   // vue ouverte : liste tenue à jour ; sinon vide, aucun calcul
    property bool refreshing: false   // Sway : lecture initiale de refresh() seulement (les relectures vue ouverte ne masquent rien)
    readonly property bool loading: Compositor.isSway && refreshing
    onActiveChanged: if (!active) {
        treeAgain = false;
        swayTree.cancel();
        refreshing = false;
    }

    readonly property var windows: {
        const list = !active ? [] : Compositor.isSway ? swayWindows : Compositor.isHyprland ? Hyprland.toplevels.values
            .filter(t => (t.lastIpcObject.workspace?.id ?? 0) > 0 && t.lastIpcObject.at)
            .map(t => {
                const ipc = t.lastIpcObject;
                // Espace, écran et géométrie lus dans le même instantané `lastIpcObject` (jamais mêlés à `t.workspace`,
                // qui bascule avant `refreshToplevels()` : sinon une fenêtre déplacée d'un grand écran vers un plus étroit
                // sortirait de la miniature un instant et recréerait son ScreencopyView).
                const monitor = Hyprland.monitors.values.find(m => m.id === ipc.monitor) ?? t.workspace?.monitor;
                const out = Compositor.outputs.find(o => o.name === monitor?.name);
                const reserved = monitor?.lastIpcObject.reserved ?? [0, 0, 0, 0];   // barres : [gauche, haut, droite, bas]
                return {
                    id: t.address,
                    appId: t.wayland?.appId || ipc.class || "",
                    title: t.title,
                    workspace: ipc.workspace.id,
                    output: monitor?.name ?? "",
                    x: ipc.at[0] - (monitor?.x ?? 0),
                    y: ipc.at[1] - (monitor?.y ?? 0),
                    width: ipc.size[0],
                    height: ipc.size[1],
                    area: out ? { x: reserved[0], y: reserved[1], width: out.width - reserved[0] - reserved[2], height: out.height - reserved[1] - reserved[3] } : null,
                    fullscreen: (ipc.fullscreen ?? 0) > 0,
                    floating: ipc.floating === true,
                    hidden: ipc.hidden === true,
                    focused: t.activated,
                    toplevel: t.wayland
                };
            }) : [];
        return list.map(w => {
            // Nom et icône de l'application d'après son entrée de bureau (idée reprise du dock d'Omarchy).
            const entry = w.appId !== "" ? DesktopEntries.heuristicLookup(w.appId) : null;   // vide : l'heuristique devinerait
            // Sway, espace affiché (vue : capture de l'écran) sous une fenêtre ou un conteneur plein écran : gardé à sa taille
            // réelle ; les autres fenêtres à sa place, cachées dessous, comme des onglets (trouvables, pas montrées sur l'image).
            if (w.cover && Compositor.workspaces.some(s => s.number === w.workspace && s.visible))
                return Object.assign({}, w, w.covered ? Object.assign({ hidden: true }, w.cover) : {}, { name: entry?.name ?? w.appId, icon: entry?.icon || w.appId });
            const place = w.fullscreen ? tilePlace(w, list) : null;
            if (place)
                Object.assign(place, { fullWidth: w.width, fullHeight: w.height });   // aperçu : taille réelle, coupé à la place
            return Object.assign({}, w, place ?? {}, { name: entry?.name ?? w.appId, icon: entry?.icon || w.appId });
        });
    }

    // Fenêtre maximisée ou plein écran parmi d'autres tuilées : montrée à sa place de tuile (au survol, grossie comme les autres,
    // sans couvrir l'espace). Ni Sway ni Hyprland ne la donnent ; les tuiles se partageant la zone utile de l'espace, c'est ce
    // que les autres n'y couvrent pas. Écarts entre tuiles ignorés ; place introuvable ou non rectangulaire : taille réelle.
    function tilePlace(w: var, list: var): var {
        const a = w.area;
        if (!a)
            return null;
        const r = { x0: Math.max(w.x, a.x), y0: Math.max(w.y, a.y), x1: Math.min(w.x + w.width, a.x + a.width), y1: Math.min(w.y + w.height, a.y + a.height) };
        const others = list.filter(o => o !== w && o.workspace === w.workspace && !o.fullscreen && !o.floating && !o.hidden)
            .map(o => ({ x0: Math.max(o.x, r.x0), y0: Math.max(o.y, r.y0), x1: Math.min(o.x + o.width, r.x1), y1: Math.min(o.y + o.height, r.y1) }))
            .filter(o => o.x1 > o.x0 && o.y1 > o.y0);
        if (others.length === 0)
            return null;
        const edges = (from, to, k0, k1) => [...new Set([from, to].concat(...others.map(o => [o[k0], o[k1]])))].sort((p, q) => p - q);
        const xs = edges(r.x0, r.x1, "x0", "x1"), ys = edges(r.y0, r.y1, "y0", "y1");
        const gap = 32;   // plus étroit : écart entre tuiles ou marge, pas une place de fenêtre
        let box = null, area = 0;
        for (let i = 0; i + 1 < xs.length; i++)
            for (let j = 0; j + 1 < ys.length; j++) {
                const c = { x0: xs[i], x1: xs[i + 1], y0: ys[j], y1: ys[j + 1] };
                if (c.x1 - c.x0 < gap || c.y1 - c.y0 < gap || others.some(o => o.x0 <= c.x0 && o.x1 >= c.x1 && o.y0 <= c.y0 && o.y1 >= c.y1))
                    continue;
                area += (c.x1 - c.x0) * (c.y1 - c.y0);
                box = box ? { x0: Math.min(box.x0, c.x0), y0: Math.min(box.y0, c.y0), x1: Math.max(box.x1, c.x1), y1: Math.max(box.y1, c.y1) } : c;
            }
        if (!box || area < 0.95 * (box.x1 - box.x0) * (box.y1 - box.y0))
            return null;
        return { x: box.x0, y: box.y0, width: box.x1 - box.x0, height: box.y1 - box.y0 };
    }

    // Sway : liste vidée jusqu'à la relecture (aucune sélection sur une liste périmée).
    function refresh(): void {
        if (Compositor.isSway) {
            refreshing = true;
            swayWindows = [];
            readSwayTree();
        } else if (Compositor.isHyprland)
            Hyprland.refreshToplevels();
    }

    // Fenêtre active (Hyprland, lue à l'ouverture de la vue, avant qu'elle prenne le clavier) ; "" sous Sway (arbre : `focused`).
    function focusedId(): string {
        return Compositor.isHyprland ? Hyprland.activeToplevel?.address ?? "" : "";
    }

    // Recherche : tous les mots, sans casse, dans titre, nom et app_id ; « -mot » exclut.
    function matches(w: var, query: string): bool {
        if (query === "")
            return true;
        const terms = query.toLowerCase().split(" ").filter(t => t !== "" && t !== "-");
        if (terms.length === 0)
            return true;
        const fields = [w.title, w.name, w.appId].map(f => f.toLowerCase());
        return terms.every(t => {
            const exclude = t.startsWith("-");
            return fields.some(f => f.includes(exclude ? t.slice(1) : t)) !== exclude;
        });
    }

    // Focus sur la fenêtre (son espace de travail est affiché) et pointeur au centre de sa place réelle (sans toucher au réglage
    // de déplacement du pointeur du compositeur). Hyprland : si une autre fenêtre est maximisée (fullscreen == 1) sur le même
    // espace et que la fenêtre choisie est pavée, l'agrandissement lui est transmis (comme Alt+Tab dans binds.lua).
    function show(w: var): void {
        if (Compositor.isSway) {
            I3.dispatch(`[con_id=${w.id}] focus; seat - cursor set ${w.centerX} ${w.centerY}`);   // depuis l'origine de la disposition
            return;
        }
        const toplevels = Hyprland.toplevels.values;
        const target = toplevels.find(t => t.address === w.id);
        if (!target)
            return;
        const ipc = target.lastIpcObject ?? {};
        const floating = ipc.floating === true;
        const maxWin = !floating ? toplevels.find(t => t.address !== w.id
            && t.lastIpcObject.workspace?.id === w.workspace && t.lastIpcObject.fullscreen === 1) : null;
        const calls = [];
        if (maxWin) {
            calls.push(
                `hl.dsp.focus({ window = "address:0x${maxWin.address}" })`,
                `hl.dsp.window.fullscreen({ mode = "maximized" })`,
                `hl.dsp.focus({ window = "address:0x${w.id}" })`,
                `hl.dsp.window.fullscreen({ mode = "maximized" })`
            );
        } else {
            calls.push(`hl.dsp.focus({ window = "address:0x${w.id}" })`);
        }
        const rect = maxWin ? maxWin.lastIpcObject : ipc;
        if (rect.at && rect.size)
            calls.push(`hl.dsp.cursor.move({ x = ${Math.round(rect.at[0] + rect.size[0] / 2)}, y = ${Math.round(rect.at[1] + rect.size[1] / 2)} })`);
        Compositor.hyprlandBatch(calls, "fenêtre choisie");
    }

    // Hyprland : coupe temporairement les animations sur `affected` (100 ms, comme openorigin.lua) le temps d'un déplacement ou
    // d'un échange, pour éviter les coupures screencopy de Quickshell 0.3.2 pendant l'animation de redimensionnement (479 ms).
    function hyprlandNoAnim(affected: var, actions: var, label: string): void {
        if (!Hyprland.usingLua) {
            console.warn("Windows: actions écrites pour une config Hyprland en Lua seulement");
            return;
        }
        const calls = affected.map(a => `hl.dsp.window.set_prop({ window = "${a}", prop = "no_anim", value = "true" })`).concat(actions);
        const list = affected.map(a => `"${a}"`).join(", ");
        const restore = `_G._qsNoAnim = _G._qsNoAnim or {} for _, a in ipairs({${list}}) do `
            + `if _G._qsNoAnim[a] then _G._qsNoAnim[a]:set_enabled(false) end `
            + `_G._qsNoAnim[a] = hl.timer(function() if hl.get_window(a) then hl.dispatch(hl.dsp.window.set_prop({ window = a, prop = "no_anim", value = "unset" })) end _G._qsNoAnim[a] = nil end, `
            + `{ timeout = 100, type = "oneshot" }) end`;
        console.info(`Windows: ${label} :`, calls.join("; "));
        Hyprland.dispatch(`function() ${calls.map(c => `hl.dispatch(${c})`).join(" ")} ${restore} end`);
    }

    // Déplace la fenêtre vers l'espace `workspace` sans changer d'espace affiché ni de focus (glisser-déposer de la vue).
    // Espace inexistant sur un autre écran (`output`) : cet écran est focalisé le temps du déplacement pour que l'espace y naisse
    // directement (avec la bonne géométrie de ses fenêtres sous Hyprland, et sans basculer l'espace affiché sous Sway).
    function moveToWorkspace(w: var, workspace: int, output: string): void {
        if (!w || w.workspace === workspace)
            return;
        const from = Compositor.focusedOutput;
        const exists = Compositor.workspaces.some(s => s.number === workspace);
        const switchOutput = !exists && output !== "" && output !== from;
        if (Compositor.isSway) {
            const move = `[con_id=${w.id}] move container to workspace number ${workspace}`;
            if (!switchOutput) {
                I3.dispatch(move);
                return;
            }
            const shown = Compositor.workspaces.find(s => s.visible && s.output === output)?.number;
            const commands = ["mouse_warping none", `focus output ${Compositor.luaString(output)}`, move];
            if (shown !== undefined && shown !== workspace)
                commands.push(`workspace number ${shown}`);
            if (from !== "")
                commands.push(`focus output ${Compositor.luaString(from)}`);
            commands.push("mouse_warping output");
            I3.dispatch(commands.join("; "));
            return;
        }
        if (Compositor.isHyprland) {
            const affected = [...new Set([`address:0x${w.id}`,
                ...windows.filter(o => o.workspace === w.workspace || o.workspace === workspace).map(o => `address:0x${o.id}`)])];
            const actions = [];
            if (switchOutput)
                actions.push(`hl.dsp.focus({ monitor = ${Compositor.luaString(output)} })`);
            actions.push(`hl.dsp.window.move({ window = "address:0x${w.id}", workspace = ${workspace}, follow = false })`);
            if (switchOutput && from !== "")
                actions.push(`hl.dsp.focus({ monitor = ${Compositor.luaString(from)} })`);
            hyprlandNoAnim(affected, actions, "fenêtre déplacée");
        }
    }

    // Échange deux fenêtres pavées dans un même espace sans changer l'espace affiché ni le focus (réorganisation dans la vue).
    function swapWindows(a: var, b: var): void {
        if (!a || !b || a.id === b.id || a.workspace !== b.workspace || a.floating || b.floating || a.fullscreen || b.fullscreen)
            return;
        if (Compositor.isSway) {
            I3.dispatch(`[con_id=${a.id}] swap container with con_id ${b.id}`);
            swapRefreshTimer.restart();   // Sway n'émet pas d'événement `window/move` sur un swap
            return;
        }
        if (Compositor.isHyprland) {
            hyprlandNoAnim([`address:0x${a.id}`, `address:0x${b.id}`],
                [`hl.dsp.window.swap({ window = "address:0x${a.id}", target = "address:0x${b.id}" })`],
                "fenêtres échangées");
            swapRefreshTimer.restart();   // Hyprland n'émet aucun événement socket2 sur `window.swap`
        }
    }

    // Ferme proprement la fenêtre sans changer d'espace affiché ni de focus (bouton croix ou clic molette dans la vue).
    function closeWindow(w: var): void {
        if (!w)
            return;
        if (Compositor.isSway) {
            I3.dispatch(`[con_id=${w.id}] kill`);
            return;
        }
        if (Compositor.isHyprland) {
            const affected = [...new Set([`address:0x${w.id}`,
                ...windows.filter(o => o.workspace === w.workspace).map(o => `address:0x${o.id}`)])];
            hyprlandNoAnim(affected, [`hl.dsp.window.close({ window = "address:0x${w.id}" })`], "fenêtre fermée");
        }
    }

    // Relecture sans vider `swayWindows` (utilisée après un swap ou en filet de sécurité si le compositeur tarde).
    function sync(): void {
        if (!active)
            return;
        if (Compositor.isSway)
            readSwayTree();
        else if (Compositor.isHyprland)
            Hyprland.refreshToplevels();
    }

    Timer {
        id: swapRefreshTimer
        interval: 30
        onTriggered: root.sync()
    }

    // Fenêtres ouvertes, fermées, déplacées relues : Sway, vue ouverte (arbre, titres compris : Compositor.watchTitles) ;
    // Hyprland, toujours (lastIpcObject à jour dès l'ouverture ; un événement par fenêtre, pas par titre). Sans événement
    // d'Hyprland (redimensionnement, membre actif d'un groupe) : relu à l'ouverture, juste après l'affichage.
    Binding {
        target: Compositor
        property: "watchTitles"
        value: root.active
    }
    Connections {
        target: root.active && Compositor.isSway ? Compositor : null
        function onWindowEvent() {
            root.readSwayTree();
        }
    }
    Connections {
        target: Compositor.isHyprland ? Hyprland : null
        function onRawEvent(event) {
            if (["openwindow", "closewindow", "movewindowv2", "changefloatingmode", "fullscreen", "moveworkspacev2", "monitoradded",
                 "monitorremoved", "togglegroup", "moveintogroup", "moveoutofgroup"].includes(event.name))
                Qt.callLater(Hyprland.refreshToplevels);
        }
    }

    // Lecture de l'arbre ; demandée pendant une lecture : refaite après (sinon l'événement serait perdu).
    property bool treeAgain: false
    function readSwayTree(): void {
        if (swayTree.busy)
            treeAgain = true;
        else
            swayTree.run(["-r", "-t", "get_tree"]);
    }

    CliRunner {
        id: swayTree
        program: "swaymsg"
        probe: false
        onFinished: {
            if (succeeded && (root.active || root.refreshing)) {
                const list = [];
                // `hidden` : sous un conteneur à onglets ou empilé, tout sauf l'enfant affiché (premier de `focus` parmi les tuiles :
                // un espace liste aussi ses fenêtres flottantes). `cursor set` compte depuis l'origine de la disposition (racine).
                // Plein écran (fenêtre ou conteneur) : `cover` (sa géométrie) sur toutes les fenêtres de l'espace, `covered` hors de lui.
                let origin = { x: 0, y: 0 };
                const covers = {};
                const collect = (node, output, workspace, area, floating, hidden, under) => {
                    if (workspace > 0 && (node.fullscreen_mode ?? 0) > 0) {   // espace ou global
                        covers[workspace] = { x: node.rect.x - output.rect.x, y: node.rect.y - output.rect.y, width: node.rect.width, height: node.rect.height };
                        under = true;
                    }
                    if (node.type === "root")
                        origin = node.rect;
                    else if (node.type === "output")
                        output = node;
                    else if (node.type === "workspace") {
                        workspace = node.num;
                        area = { x: node.rect.x - output.rect.x, y: node.rect.y - output.rect.y, width: node.rect.width, height: node.rect.height };
                    } else if (node.shell !== undefined && workspace > 0)   // fenêtre (xdg_shell ou xwayland)
                        list.push({
                            id: String(node.id),
                            appId: node.app_id ?? node.window_properties?.class ?? "",
                            title: node.name ?? "",
                            workspace: workspace,
                            output: output.name,
                            x: node.rect.x - output.rect.x,
                            y: node.rect.y - output.rect.y,
                            width: node.rect.width,
                            height: node.rect.height,
                            centerX: Math.round(node.rect.x - origin.x + node.rect.width / 2),
                            centerY: Math.round(node.rect.y - origin.y + node.rect.height / 2),
                            area: area,
                            fullscreen: (node.fullscreen_mode ?? 0) > 0,
                            floating: floating,
                            hidden: hidden,
                            under: under,
                            focused: node.focused === true,
                            toplevel: null
                        });
                    const tiles = node.nodes ?? [];
                    const shown = ["tabbed", "stacked"].includes(node.layout) ? (node.focus ?? []).find(id => tiles.some(t => t.id === id)) : undefined;
                    for (const child of tiles)
                        collect(child, output, workspace, area, floating, hidden || shown !== undefined && child.id !== shown, under);
                    for (const child of node.floating_nodes ?? [])
                        collect(child, output, workspace, area, true, hidden, under);
                };
                try {
                    collect(JSON.parse(output), null, 0, null, false, false, false);
                    root.swayWindows = list.map(w => covers[w.workspace] ? Object.assign(w, { cover: covers[w.workspace], covered: !w.under }) : w);
                } catch (e) {
                    console.warn("Windows: arbre de Sway illisible");
                }
            } else if (!succeeded && (root.active || root.refreshing)) {
                console.warn("Windows: arbre de Sway illisible");
            }
            const again = root.treeAgain;
            root.treeAgain = false;
            if (again && root.active)
                Qt.callLater(root.readSwayTree);
            else
                root.refreshing = false;
        }
    }
}
