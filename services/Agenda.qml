pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Rendez-vous de Thunderbird pour la carte du calendrier (ARCHITECTURE.md § 7.17) : `Settings.agendaCommand`
// (mcp-thunderbird : `python3 -m mcp_thunderbird.agenda`, 30 jours avant et après) relue à l'ouverture de la carte, une fois
// par minute au plus. Sans commande : aucun rendez-vous (section masquée) ; lecture ratée : les précédents restent.
Singleton {
    id: root

    // [{ title, start, end, all_day, calendar }] : dates ISO, date seule pour un événement d'une journée entière ; `calendar` :
    // rang du calendrier (sa couleur : `Theme.calendar.calendars`).
    property var events: []
    // Jours lus (inclus), dates locales ; null : rien de lu. Hors de ces jours, la carte ne sait rien.
    property var first: null
    property var last: null
    property real readAt: 0

    // Rendez-vous de chaque jour, clés `Date.toDateString()` : du jour de début à celui de fin (fin exclue), dans les jours lus.
    readonly property var days: {
        const out = {};
        const after = last && new Date(last.getFullYear(), last.getMonth(), last.getDate() + 1);
        for (const e of events) {
            const stop = after && after < end(e) ? after : end(e);
            const d = start(e);
            d.setHours(0, 0, 0, 0);
            if (first && d < first)
                d.setTime(first.getTime());
            do {
                const key = d.toDateString();
                (out[key] ?? (out[key] = [])).push(e);
                d.setDate(d.getDate() + 1);
            } while (d < stop);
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

    function covers(day: date): bool {
        return first !== null && first <= day && day <= last;
    }

    // Survols répétés de l'horloge : une lecture par minute au plus, réussie ou non.
    function refresh(): void {
        if (!Settings.agendaCommand) {
            events = [];
            first = last = null;
        } else if (!read.running && Date.now() - readAt > 60 * 1000) {
            readAt = Date.now();
            read.running = true;
        }
    }

    Process {
        id: read
        command: ["timeout", "30", "sh", "-c", Settings.agendaCommand]   // jamais bloquée pour de bon
        stdout: StdioCollector {
            onStreamFinished: {
                let read = null;
                try {
                    read = JSON.parse(text);   // { from, to, events }
                } catch (e) {}   // échec : sortie vide ou message d'erreur
                if (!Array.isArray(read?.events))
                    return;
                root.first = new Date(read.from + "T00:00");   // avant `events` : `days` reste dans les jours lus
                root.last = new Date(read.to + "T00:00");
                root.events = read.events;
            }
        }
    }
}
