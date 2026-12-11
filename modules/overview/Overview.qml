import QtQuick
import Quickshell
import Quickshell.Io

// Vue d'ensemble des fenêtres (Super) : `qs ipc call overview toggle|open|close|isOpen|rects`.
// La fenêtre n'est chargée qu'à la première ouverture (LazyLoader, ARCHITECTURE § 10).
Scope {
    LazyLoader {
        id: loader

        OverviewWindow {}
    }

    IpcHandler {
        target: "overview"

        function toggle(): void {
            loader.active = true;
            loader.item.toggle();
        }

        function open(): void {
            loader.active = true;
            loader.item.open();
        }

        function close(): void {
            loader.item?.dismiss();
        }

        function isOpen(): bool {
            return loader.item?.visible ?? false;
        }

        // Pour scripts/test-overview.py : écran de la vue, titre de la fenêtre sélectionnée et rectangles (px logiques de cet écran) des espaces et des fenêtres,
        // dans l'ordre de Tab.
        function rects(): string {
            const view = loader.item;
            if (!view)
                return "{}";
            return JSON.stringify({
                screen: view.screen?.name ?? "",
                selected: view.selectedEntry?.window.title ?? "",
                missingPreviews: view.missingPreviews(),
                workspaces: [].concat(...view.layout.columns.map(c => c.workspaces)).map(w => ({ number: w.number, x: w.x, y: w.y, width: w.width, height: w.height })),
                windows: view.entries.map(e => {
                    const ws = [].concat(...view.layout.columns.map(c => c.workspaces)).find(w => w.number === e.workspace);
                    return { title: e.window.title, workspace: e.workspace, x: ws.x + e.x, y: ws.y + e.y, width: e.width, height: e.height };
                })
            });
        }
    }
}
