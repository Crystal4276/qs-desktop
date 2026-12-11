pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Prochains rendez-vous de Thunderbird, sous le mois de la carte du calendrier (ARCHITECTURE.md § 7.17) :
// `Settings.agendaCommand` (mcp-thunderbird : `python3 -m mcp_thunderbird.agenda`) relue à chaque ouverture de la carte.
// Sans commande, ou si elle échoue : aucun rendez-vous (section masquée).
Singleton {
    id: root

    // [{ title, start, end, all_day, color }] : dates ISO, `start` seule date pour un événement d'une journée entière.
    property var events: []

    function refresh(): void {
        if (Settings.agendaCommand)
            read.running = true;
        else
            events = [];
    }

    Process {
        id: read
        command: ["sh", "-c", Settings.agendaCommand]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    root.events = JSON.parse(text);
                } catch (e) {
                    root.events = [];   // échec : sortie vide
                }
            }
        }
    }
}
