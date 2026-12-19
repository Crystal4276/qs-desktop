import QtQuick
import Quickshell
import Quickshell.Io
import qs.services

// Vue d'ensemble des fenêtres (Super) : `qs ipc call overview toggle|open|close|isOpen|rects`.
// La fenêtre n'est chargée qu'à la première ouverture (LazyLoader, ARCHITECTURE § 10).
Scope {
    id: root

    function toggleView(): void {
        loader.active = true;
        loader.item.toggle();
    }

    // Sway n'a ni minuteur ni script intégré : bindings `nop overview-super-down|up` reçus en FIFO sur le socket IPC déjà ouvert
    // (services/Compositor.qml) — zéro fork, zéro fichier d'état, horloge monotone Qt. Tout autre raccourci annule l'armement.
    Timer {
        id: swaySuperTap
        interval: 300
    }

    Connections {
        target: Compositor.isSway ? Compositor : null
        function onSwayBinding(command: string): void {
            if (command === "nop overview-super-down")
                swaySuperTap.restart();
            else if (command === "nop overview-super-up") {
                if (swaySuperTap.running) {
                    swaySuperTap.stop();
                    root.toggleView();
                }
            } else if (swaySuperTap.running) {
                swaySuperTap.stop();
            }
        }
    }

    LazyLoader {
        id: loader

        OverviewWindow {}
    }

    IpcHandler {
        target: "overview"

        function toggle(): void {
            root.toggleView();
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
                highlights: view.highlights(),
                badgeRadius: view.badgeRadius(),
                closeButtons: view.closeButtons(),
                missingPreviews: view.missingPreviews(),
                headerY: view.layout.top,
                columns: view.layout.columns.map(c => ({ label: c.label, x: c.x, width: c.width })),
                workspaces: view.flatWorkspaces.map(w => ({ number: w.number, x: w.x, y: w.y, width: w.width, height: w.height })),
                windows: view.entries.map(e => ({ title: e.window.title, workspace: e.workspace, x: e.wx, y: e.wy, width: e.width, height: e.height }))
            });
        }
    }
}
