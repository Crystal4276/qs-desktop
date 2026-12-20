pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Mises à jour en attente (module Waybar `custom/updates`) : `checkupdates | wc -l` toutes les 8600 s,
// comme Waybar. `checkupdates` absent (autre distribution) ou 0 mise à jour → module masqué.
// Clic : `Settings.updateCommand` dans un terminal, qui attend Entrée, puis nouveau comptage (update-wrapper.sh).
Singleton {
    id: root

    property int count: 0

    function refresh(): void {
        check.run([]);
    }

    // Sans commande dans la config machine : paru, sinon yay, sinon pacman (comme l'ancien update-wrapper.sh).
    readonly property string fallbackCommand: "if command -v paru >/dev/null; then paru -Syu; elif command -v yay >/dev/null; then yay -Syu; else sudo pacman -Syu; fi"

    function update(): void {
        if (upgrade.running)
            return;
        const command = Settings.updateCommand || fallbackCommand;
        upgrade.command = [...Settings.terminal, "bash", "-c", `${command}; echo -e "\\nPress Enter to close..."; read`];
        upgrade.running = true;
    }

    // Code 0 : liste de paquets ; code 2 : aucune mise à jour ; autre erreur (réseau…) : dernier compte gardé, nouvel essai bientôt ;
    // code -1 : checkupdates absent (autre distribution), ne réessaie pas.
    CliRunner {
        id: check
        program: "checkupdates"
        probe: false
        onFinished: {
            if (succeeded) {
                root.count = output.split("\n").filter(l => l.trim() !== "").length;
                if (root.count > 0)
                    console.info(`Updates: ${root.count} mise(s) à jour en attente`);
            } else if (normalExit && code === 2) {
                root.count = 0;
            } else if (code !== -1) {
                retry.start();
            }
        }
    }

    Timer {
        id: retry
        interval: 300 * 1000
        onTriggered: root.refresh()
    }

    // Le terminal est lancé avec attente (`--wait` de gnome-terminal) : sa fin déclenche le nouveau comptage.
    Process {
        id: upgrade
        environment: Launch.environment
        onExited: {
            console.info("Updates: terminal de mise à jour fermé, nouveau comptage");
            root.refresh();
        }
    }

    Timer {
        interval: 8600 * 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: root.refresh()
    }
}
