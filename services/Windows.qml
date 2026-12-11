pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.I3
import Quickshell.Io

// Fenêtres ouvertes, pour le mode fenêtres du lanceur (Alt+Tab, comme `rofi -show window`) :
// { id, appId, title, name, icon, workspace, output }, par écran (Outputs.ordered) puis par espace de travail.
// Sway : arbre relu à chaque ouverture (Quickshell.I3 ne suit pas les fenêtres). Hyprland : Quickshell.Hyprland.
// Espaces numérotés seulement (ni scratchpad de Sway, ni espaces spéciaux d'Hyprland).
Singleton {
    id: root

    property var swayWindows: []

    readonly property var windows: {
        const list = Compositor.isSway ? swayWindows : Compositor.isHyprland ? Hyprland.toplevels.values
            .filter(t => (t.workspace?.id ?? 0) > 0)
            .map(t => ({
                id: t.address,
                appId: t.wayland?.appId || t.lastIpcObject.class || "",
                title: t.title,
                workspace: t.workspace.id,
                output: t.workspace.monitor?.name ?? ""
            })) : [];
        const order = Outputs.ordered.map(o => o.name);
        const rank = w => (order.indexOf(w.output) + order.length + 1) % (order.length + 1);   // écran inconnu : à la fin
        return list.map((w, i) => {
            // Nom et icône de l'application d'après son entrée de bureau (idée reprise du dock d'Omarchy).
            const entry = DesktopEntries.heuristicLookup(w.appId);
            return Object.assign({}, w, { name: entry?.name ?? w.appId, icon: entry?.icon || w.appId, index: i });
        }).sort((a, b) => rank(a) - rank(b) || a.workspace - b.workspace || a.index - b.index);
    }

    function refresh(): void {
        if (Compositor.isSway)
            swayTree.running = true;
        else if (Compositor.isHyprland)
            Hyprland.refreshToplevels();   // classe XWayland et géométrie (pointeur amené au centre)
    }

    // Comme la recherche du lanceur : tous les mots, sans casse, dans titre, nom et app_id ; « -mot » exclut.
    // Lignes d'en-tête { id, header, workspace } avant chaque espace de travail.
    function rows(query: string): var {
        const tokens = query.toLowerCase().split(" ").filter(t => t !== "");
        const rows = [];
        for (const w of windows) {
            const fields = [w.title, w.name, w.appId].map(f => f.toLowerCase());
            if (!tokens.every(t => fields.some(f => f.includes(t.startsWith("-") ? t.slice(1) : t)) !== t.startsWith("-")))
                continue;
            if (rows.length === 0 || rows[rows.length - 1].workspace !== w.workspace)
                rows.push({ id: `workspace-${w.workspace}`, header: true, workspace: w.workspace });
            rows.push(w);
        }
        return rows;
    }

    // Focus sur la fenêtre (son espace de travail est affiché) et pointeur au centre de la fenêtre.
    function show(w: var): void {
        if (Compositor.isSway) {
            I3.dispatch(`mouse_warping container; [con_id=${w.id}] focus; mouse_warping output`);
            return;
        }
        const ipc = Hyprland.toplevels.values.find(t => t.address === w.id)?.lastIpcObject ?? {};
        const calls = [`hl.dsp.focus({ window = "address:0x${w.id}" })`];
        if (ipc.at && ipc.size)
            calls.push(`hl.dsp.cursor.move({ x = ${Math.round(ipc.at[0] + ipc.size[0] / 2)}, y = ${Math.round(ipc.at[1] + ipc.size[1] / 2)} })`);
        Compositor.hyprlandBatch(calls, "fenêtre choisie");
    }

    Process {
        id: swayTree
        command: ["swaymsg", "-r", "-t", "get_tree"]
        stdout: StdioCollector {
            onStreamFinished: {
                const list = [];
                const collect = (node, output, workspace) => {
                    if (node.type === "output")
                        output = node.name;
                    else if (node.type === "workspace")
                        workspace = node.num;
                    else if (node.shell !== undefined && workspace > 0)   // fenêtre (xdg_shell ou xwayland)
                        list.push({
                            id: String(node.id),
                            appId: node.app_id ?? node.window_properties?.class ?? "",
                            title: node.name ?? "",
                            workspace: workspace,
                            output: output
                        });
                    for (const child of [...(node.nodes ?? []), ...(node.floating_nodes ?? [])])
                        collect(child, output, workspace);
                };
                try {
                    collect(JSON.parse(text), "", 0);
                } catch (e) {
                    console.warn("Windows: arbre de Sway illisible");
                }
                root.swayWindows = list;
            }
        }
    }
}
