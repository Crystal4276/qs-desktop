pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Prochains rendez-vous de Thunderbird, sous le mois de la carte du calendrier (ARCHITECTURE.md § 7.17) :
// `Settings.agendaCommand` (mcp-thunderbird : `python3 -m mcp_thunderbird.agenda`) relue à chaque ouverture de la carte.
// Sans commande, ou si elle échoue : aucun rendez-vous (section masquée).
// La commande donne tous les rendez-vous à venir : la carte en liste trois et marque les jours de tous (`days`).
Singleton {
    id: root

    // [{ title, start, end, all_day, color }] : dates ISO, `start` seule date pour un événement d'une journée entière.
    property var events: []

    // Jours occupés, clés `Date.toDateString()` → couleurs de leurs calendriers (une fois chacune) : du jour de début d'un
    // rendez-vous à celui de sa fin (fin exclue).
    readonly property var days: {
        const out = {};
        for (const e of events) {
            const end = start(e.end, e.all_day);
            if (e.all_day)
                end.setDate(end.getDate() + 1);   // journée entière : dernier jour inclus
            const d = start(e.start, e.all_day);
            d.setHours(0, 0, 0, 0);
            do {
                const key = d.toDateString();
                const colors = out[key] ?? (out[key] = []);
                if (!colors.includes(e.color))
                    colors.push(e.color);
                d.setDate(d.getDate() + 1);
            } while (d < end);
        }
        return out;
    }

    // Date ISO d'un rendez-vous ; journée entière : date seule, lue comme une date locale.
    function start(iso: string, allDay: bool): date {
        return new Date(allDay ? iso + "T00:00" : iso);
    }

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
