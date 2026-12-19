pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config

// Rendez-vous de Thunderbird pour la carte du calendrier (ARCHITECTURE.md § 7.17) : `Settings.agendaCommand`
// (mcp-thunderbird : `python3 -m mcp_thunderbird.agenda`, 30 jours avant et après) relue à l'ouverture de la carte, une fois
// par minute au plus. Sans commande : aucun rendez-vous (section masquée) ; lecture ratée ou réponse invalide : les
// dernières données valides restent ; changement de commande : toute réponse en vol de l'ancienne commande est ignorée.
Singleton {
    id: root

    // [{ title, start, end, all_day, calendar }] : dates ISO, date seule YYYY-MM-DD pour un événement d'une journée entière ;
    // `calendar` : rang du calendrier (sa couleur : `Theme.calendar.calendars`).
    property var events: []
    // Jours lus (inclus), dates locales ; null : rien de lu. Hors de ces jours, la carte ne sait rien.
    property var first: null
    property var last: null
    property real readAt: 0

    // Suivi de la commande active : chaque exécution a son propre Process et son jeton immuable, pour que toute réponse
    // d'une ancienne commande soit ignorée même si une nouvelle commande est lancée aussitôt.
    readonly property string configuredCommand: Settings.agendaCommand
    property int requestToken: 0
    property var activeRead: null

    onConfiguredCommandChanged: {
        ++requestToken;
        readAt = 0;
        if (activeRead) {
            activeRead.running = false;
            activeRead = null;
        }
        if (!configuredCommand) {
            events = [];
            first = null;
            last = null;
        }
    }

    // Analyse stricte d'une date locale `YYYY-MM-DD` (refuse les débordements calendaires comme `2026-02-30`).
    function parseLocalDate(text: var): var {
        if (typeof text !== "string")
            return null;
        const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
        if (!m)
            return null;
        const y = Number(m[1]), mo = Number(m[2]) - 1, d = Number(m[3]);
        const dt = new Date(y, mo, d);
        if (isNaN(dt.getTime()) || dt.getFullYear() !== y || dt.getMonth() !== mo || dt.getDate() !== d)
            return null;
        return dt;
    }

    function parseTimedDate(text: var): var {
        if (typeof text !== "string")
            return null;
        const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:Z|[+-](\d{2}):(\d{2}))?$/.exec(text);
        if (!m || !parseLocalDate(m[1]))
            return null;
        const hh = Number(m[2]), mi = Number(m[3]), ss = m[4] !== undefined ? Number(m[4]) : 0;
        if (hh > 23 || mi > 59 || ss > 59)
            return null;
        if (m[5] !== undefined && (Number(m[5]) > 23 || Number(m[6]) > 59))
            return null;
        const dt = new Date(text.replace(" ", "T"));
        return isNaN(dt.getTime()) ? null : dt;
    }

    // Bornes validées d'un événement : `{ start, end }` ou `null` si mal formé ou inversé (`end < start`).
    // Journée entière : dates locales `YYYY-MM-DD`, dernier jour inclus → fin exclusive = lendemain à 00:00.
    // Événement horodaté : fin exclusive `[start, end)` ; durée nulle (`end === start`) autorisée (instant ponctuel).
    function eventRange(e: var): var {
        if (!e || typeof e !== "object" || Array.isArray(e))
            return null;
        if (e.all_day) {
            const s = parseLocalDate(e.start);
            const endDay = parseLocalDate(e.end);
            if (!s || !endDay || endDay < s)
                return null;
            return { start: s, end: new Date(endDay.getFullYear(), endDay.getMonth(), endDay.getDate() + 1) };
        }
        const s = parseTimedDate(e.start);
        const en = parseTimedDate(e.end);
        if (!s || !en || en < s)
            return null;
        return { start: s, end: en };
    }

    function normalizeEvent(e: var): var {
        if (!eventRange(e))
            return null;
        const cal = typeof e.calendar === "number" && isFinite(e.calendar) && e.calendar >= 0 ? Math.floor(e.calendar) : 0;
        return {
            title: typeof e.title === "string" ? e.title : "",
            start: e.start,
            end: e.end,
            all_day: Boolean(e.all_day),
            calendar: cal
        };
    }

    function intersectsWindow(range: var, winStart: var, winAfter: var): bool {
        const s = range.start, en = range.end;
        if (en.getTime() === s.getTime())
            return (!winStart || s >= winStart) && (!winAfter || s < winAfter);
        const effStart = winStart && s < winStart ? winStart : s;
        const effEnd = winAfter && en > winAfter ? winAfter : en;
        return effStart < effEnd;
    }

    // Rendez-vous de chaque jour, clés `Date.toDateString()` : intersection réelle avec les jours lus `[first, last + 1j)`.
    // Journée entière : dernier jour inclus (fin exclusive = lendemain 00:00).
    // Événement horodaté de durée positive : intervalle semi-ouvert `[start, end)` (fin à 00:00 n'ajoute pas le lendemain).
    // Événement horodaté de durée nulle (`end === start`) : traité comme un instant ponctuel sur son seul jour local,
    // inclus uniquement si `start` tombe dans `[first, last + 1j)`.
    readonly property var days: {
        const out = {};
        const winStart = first instanceof Date && !isNaN(first.getTime())
            ? new Date(first.getFullYear(), first.getMonth(), first.getDate()) : null;
        const winAfter = last instanceof Date && !isNaN(last.getTime())
            ? new Date(last.getFullYear(), last.getMonth(), last.getDate() + 1) : null;
        if (winStart && winAfter && winStart >= winAfter)
            return out;
        for (const e of Array.isArray(events) ? events : []) {
            const range = eventRange(e);
            if (!range || !intersectsWindow(range, winStart, winAfter))
                continue;
            const s = range.start, en = range.end;
            if (en.getTime() === s.getTime()) {
                const key = new Date(s.getFullYear(), s.getMonth(), s.getDate()).toDateString();
                (out[key] ?? (out[key] = [])).push(e);
                continue;
            }
            const effStart = winStart && s < winStart ? winStart : s;
            const effEnd = winAfter && en > winAfter ? winAfter : en;
            let d = new Date(effStart.getFullYear(), effStart.getMonth(), effStart.getDate());
            while (d < effEnd) {
                const key = d.toDateString();
                (out[key] ?? (out[key] = [])).push(e);
                d = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1);
            }
        }
        return out;
    }

    // Début et fin d'un rendez-vous ; journée entière : dates locales, dernier jour inclus (fin exclusive = lendemain 00:00).
    function start(e: var): date {
        const r = eventRange(e);
        return r ? r.start : new Date(NaN);
    }

    function end(e: var): date {
        const r = eventRange(e);
        return r ? r.end : new Date(NaN);
    }

    function covers(day: date): bool {
        if (!(first instanceof Date) || !(last instanceof Date) || !(day instanceof Date))
            return false;
        if (isNaN(first.getTime()) || isNaN(last.getTime()) || isNaN(day.getTime()))
            return false;
        const winStart = new Date(first.getFullYear(), first.getMonth(), first.getDate());
        const winAfter = new Date(last.getFullYear(), last.getMonth(), last.getDate() + 1);
        return winStart < winAfter && day >= winStart && day < winAfter;
    }

    // Applique une réponse JSON `{ from, to, events }` si elle est exploitable ; sinon conserve les dernières données valides.
    function applyPayload(text: string): bool {
        let payload = null;
        try {
            payload = JSON.parse(text);
        } catch (e) {
            return false;
        }
        if (!payload || typeof payload !== "object" || Array.isArray(payload))
            return false;
        const parsedFirst = parseLocalDate(payload.from);
        const parsedLast = parseLocalDate(payload.to);
        if (!parsedFirst || !parsedLast || parsedFirst > parsedLast || !Array.isArray(payload.events))
            return false;
        const winAfter = new Date(parsedLast.getFullYear(), parsedLast.getMonth(), parsedLast.getDate() + 1);
        let validSyntax = 0;
        const inWindow = [];
        for (const item of payload.events) {
            const norm = normalizeEvent(item);
            if (!norm)
                continue;
            ++validSyntax;
            const range = eventRange(norm);
            if (range && intersectsWindow(range, parsedFirst, winAfter))
                inWindow.push(norm);
        }
        // Un tableau non vide ne contenant aucun événement syntaxiquement valide signale une réponse corrompue : garder l'état précédent.
        if (payload.events.length > 0 && validSyntax === 0)
            return false;
        root.first = parsedFirst;   // avant `events` : `days` reste dans les jours lus
        root.last = parsedLast;
        root.events = inWindow;
        return true;
    }

    // Survols répétés de l'horloge : une lecture par minute au plus, réussie ou non.
    function refresh(): void {
        if (!configuredCommand) {
            ++requestToken;
            if (activeRead) {
                activeRead.running = false;
                activeRead = null;
            }
            events = [];
            first = null;
            last = null;
            return;
        }
        if (activeRead && activeRead.running)
            return;
        if (readAt === 0 || Date.now() - readAt > 60 * 1000) {
            readAt = Date.now();
            const token = ++requestToken;
            const cmd = configuredCommand;
            const proc = readComponent.createObject(root, {
                token: token,
                cmd: cmd,
                command: ["timeout", "30", "sh", "-c", cmd]
            });
            activeRead = proc;
            proc.running = true;
        }
    }

    Component {
        id: readComponent

        Process {
            id: proc

            required property int token
            required property string cmd
            property bool streamDone: false
            property bool exited: false

            function maybeDestroy(): void {
                if (streamDone && exited) {
                    if (root.activeRead === proc)
                        root.activeRead = null;
                    proc.destroy();
                }
            }

            onRunningChanged: {
                if (!running) {
                    if (root.activeRead === proc)
                        root.activeRead = null;
                    exited = true;
                    maybeDestroy();
                }
            }

            stdout: StdioCollector {
                onStreamFinished: {
                    if (proc.token === root.requestToken && proc.cmd === root.configuredCommand)
                        root.applyPayload(text);
                    proc.streamDone = true;
                    proc.maybeDestroy();
                }
            }
        }
    }
}
