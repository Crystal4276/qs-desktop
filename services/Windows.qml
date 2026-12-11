pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.I3
import Quickshell.Io

// Fenêtres ouvertes, pour la vue d'ensemble (modules/overview, Super) :
// { id, appId, title, name, icon, workspace, output, x, y, width, height, focused, toplevel }. Géométrie en px logiques, relative
// à l'écran de la fenêtre ; `toplevel` : source de l'aperçu en direct (Hyprland ; null sous Sway, dont Quickshell 0.3.2 ne capture
// pas les fenêtres). Sway : arbre relu à chaque ouverture (Quickshell.I3 ne suit pas les fenêtres). Hyprland : Quickshell.Hyprland,
// géométrie relue par refreshToplevels(). Espaces numérotés seulement (ni scratchpad de Sway, ni espaces spéciaux d'Hyprland).
Singleton {
    id: root

    property var swayWindows: []
    property bool active: false   // vue ouverte : liste tenue à jour (événements de fenêtres) ; sinon vide, aucun calcul

    readonly property var windows: {
        const list = !active ? [] : Compositor.isSway ? swayWindows : Compositor.isHyprland ? Hyprland.toplevels.values
            .filter(t => (t.workspace?.id ?? 0) > 0 && t.lastIpcObject.at)
            .map(t => {
                const ipc = t.lastIpcObject;
                const monitor = t.workspace.monitor;
                return {
                    id: t.address,
                    appId: t.wayland?.appId || ipc.class || "",
                    title: t.title,
                    workspace: t.workspace.id,
                    output: monitor?.name ?? "",
                    x: ipc.at[0] - (monitor?.x ?? 0),
                    y: ipc.at[1] - (monitor?.y ?? 0),
                    width: ipc.size[0],
                    height: ipc.size[1],
                    focused: t.activated,
                    toplevel: t.wayland
                };
            }) : [];
        // Nom et icône de l'application d'après son entrée de bureau (idée reprise du dock d'Omarchy).
        return list.map(w => {
            const entry = w.appId !== "" ? DesktopEntries.heuristicLookup(w.appId) : null;   // vide : l'heuristique devinerait
            return Object.assign({}, w, { name: entry?.name ?? w.appId, icon: entry?.icon || w.appId });
        });
    }

    // Sway : liste vidée jusqu'à la relecture (aucune sélection sur une liste périmée).
    function refresh(): void {
        if (Compositor.isSway) {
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
        const fields = [w.title, w.name, w.appId].map(f => f.toLowerCase());
        return query.toLowerCase().split(" ").filter(t => t !== "" && t !== "-").every(t => {
            const exclude = t.startsWith("-");
            return fields.some(f => f.includes(exclude ? t.slice(1) : t)) !== exclude;
        });
    }

    // Focus sur la fenêtre (son espace de travail est affiché) et pointeur au centre de la fenêtre. Sway : `mouse_warping`
    // remis à `output`, sa valeur par défaut, que dotfiles/sway ne change pas (à suivre si elle change un jour).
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

    // Vue ouverte : fenêtres ouvertes, fermées, déplacées relues (Sway : arbre ; Hyprland : géométrie, lastIpcObject).
    Connections {
        target: root.active && Compositor.isSway ? Compositor : null
        function onWindowEvent() {
            root.readSwayTree();
        }
    }
    Connections {
        target: root.active && Compositor.isHyprland ? Hyprland : null
        function onRawEvent(event) {
            if (["openwindow", "closewindow", "movewindowv2", "changefloatingmode", "fullscreen", "moveworkspacev2", "monitoradded",
                 "monitorremoved"].includes(event.name))
                Qt.callLater(Hyprland.refreshToplevels);
        }
    }

    // Lecture de l'arbre ; demandée pendant une lecture : refaite après (sinon l'événement serait perdu).
    property bool treeAgain: false
    function readSwayTree(): void {
        if (swayTree.running)
            treeAgain = true;
        else
            swayTree.running = true;
    }

    Process {
        id: swayTree
        command: ["swaymsg", "-r", "-t", "get_tree"]
        onExited: {
            if (root.treeAgain) {
                root.treeAgain = false;
                Qt.callLater(() => swayTree.running = true);
            }
        }
        stdout: StdioCollector {
            onStreamFinished: {
                const list = [];
                const collect = (node, output, workspace) => {
                    if (node.type === "output")
                        output = node;
                    else if (node.type === "workspace")
                        workspace = node.num;
                    else if (node.shell !== undefined && workspace > 0)   // fenêtre (xdg_shell ou xwayland)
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
                            focused: node.focused === true,
                            toplevel: null
                        });
                    for (const child of [...(node.nodes ?? []), ...(node.floating_nodes ?? [])])
                        collect(child, output, workspace);
                };
                try {
                    collect(JSON.parse(text), null, 0);
                } catch (e) {
                    console.warn("Windows: arbre de Sway illisible");
                }
                root.swayWindows = list;
            }
        }
    }
}
