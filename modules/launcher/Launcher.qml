import QtQuick
import Quickshell
import Quickshell.Io

// Lanceur d'applications (remplace `rofi -show drun`, `$mod+w`) : `qs ipc call launcher toggle|open|close` ; liste des fenêtres
// (`rofi -show window`, Alt+Tab) : `qs ipc call launcher windows` (ouvre, puis fenêtre suivante).
// La fenêtre n'est chargée qu'à la première ouverture (LazyLoader, ARCHITECTURE § 10).
Scope {
    LazyLoader {
        id: loader

        LauncherWindow {}
    }

    IpcHandler {
        target: "launcher"

        function toggle(): void {
            loader.active = true;
            loader.item.toggle();
        }

        function open(): void {
            loader.active = true;
            loader.item.open(false);
        }

        function windows(): void {
            loader.active = true;
            loader.item.toggleWindows();
        }

        function close(): void {
            loader.item?.close();
        }
    }
}
