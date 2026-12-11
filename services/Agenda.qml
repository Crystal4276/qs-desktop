pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Rendez-vous de Thunderbird pour la carte du calendrier (ARCHITECTURE.md § 7.17) : `Settings.agendaCommand`
// (mcp-thunderbird : `python3 -m mcp_thunderbird.agenda`, 30 jours avant et après) relue à chaque ouverture de la carte.
// Sans commande, ou si elle échoue : aucun rendez-vous (section masquée).
Singleton {
    id: root

    // [{ title, start, end, all_day, calendar }] : dates ISO, date seule pour un événement d'une journée entière ; `calendar` :
    // rang du calendrier (sa couleur : `Theme.calendar.calendars`).
    property var events: []
    property real readAt: 0

    // Rendez-vous de chaque jour, clés `Date.toDateString()` : du jour de début à celui de fin (fin exclue).
    readonly property var days: {
        const out = {};
        for (const e of events) {
            const last = end(e);
            const d = start(e);
            d.setHours(0, 0, 0, 0);
            do {
                const key = d.toDateString();
                (out[key] ?? (out[key] = [])).push(e);
                d.setDate(d.getDate() + 1);
            } while (d < last);
        }
        return out;
    }

    // Début et fin d'un rendez-vous ; journée entière : dates locales, dernier jour inclus.
    function start(e: var): date {
        return new Date(e.all_day ? e.start + "T00:00" : e.start);
    }

    function end(e: var): date {
        const d = new Date(e.all_day ? e.end + "T00:00" : e.end);
        if (e.all_day)
            d.setDate(d.getDate() + 1);
        return d;
    }

    // Survols répétés de l'horloge : une lecture par minute au plus.
    function refresh(): void {
        if (!Settings.agendaCommand)
            events = [];
        else if (Date.now() - readAt > 60 * 1000)
            read.running = true;
    }

    Process {
        id: read
        command: ["sh", "-c", Settings.agendaCommand]
        stdout: StdioCollector {
            onStreamFinished: {
                let parsed = [];
                try {
                    parsed = JSON.parse(text);
                } catch (e) {}   // échec : sortie vide
                root.events = Array.isArray(parsed) ? parsed : [];
                root.readAt = Date.now();
            }
        }
    }
}
