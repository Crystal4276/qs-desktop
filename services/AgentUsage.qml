pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Limites des agents (Claude, Codex, Antigravity, Grok) relevées en un processus Python (threads parallèles, NDJSON) :
// 10 s après démarrage, puis centre ouvert toutes les 2 min (au plus 1/min), et au renouvellement d'un jeton expiré.
// État gardé au rechargement.
Singleton {
    id: root

    readonly property list<string> ids: ["claude", "codex", "agy", "grok"]
    property var records: ({})
    // Clés texte : ScriptModel garde délégués et logos SVG en vie d'une relève à l'autre.
    readonly property var agentIds: ids.filter(id => records[id]?.ready && records[id]?.subscribed)
    property alias lastRequest: persist.lastRequest
    property bool retried: false
    property var seen: ({})
    readonly property string script: Quickshell.env("QS_TEST") ? (Quickshell.env("QS_AGENT_USAGE_SCRIPT") ?? "")
        : Quickshell.shellPath("scripts/agent-usage.py")

    function request(): void {
        const since = Date.now() - lastRequest;   // négatif : horloge reculée, la relève passe
        if (!script || probe.running || (since >= 0 && since < 60000)) return;
        seen = ({});
        lastRequest = Date.now();
        probe.running = true;
    }

    function store(text: string): void {
        let rec = null;
        try { rec = JSON.parse(text); } catch (e) {}
        const id = rec?.id;
        if (!ids.includes(id)) return;
        seen[id] = true;
        const prev = records[id];
        if (!Array.isArray(rec.limits))
            rec = { id, name: prev?.name ?? id, ready: prev?.ready ?? false, subscribed: null, plan: prev?.plan ?? "",
                status: "unavailable", help: "Usage check failed", limits: [] };
        rec.plan = rec.plan || prev?.plan || "";
        rec.subscribed = rec.subscribed ?? prev?.subscribed ?? false;
        if (rec.limits.length > 0) Object.assign(rec, { stale: false, fetchedAt: Date.now() });
        else if (rec.status !== "signin" && prev?.limits.length > 0)
            Object.assign(rec, { limits: prev.limits, stale: true, fetchedAt: prev.fetchedAt });
        if (rec.status === "offline" && !retried) {   // rattrapage démarrage hors ligne, une seule fois
            retried = true;
            lastRequest = 0;
        }
        records = Object.assign({}, records, { [id]: rec });
        persist.records = JSON.stringify(records);
    }

    PersistentProperties {
        id: persist
        reloadableId: "agentUsage"
        property string records: "{}"
        property real lastRequest: 0
        property bool ready: false
        onLoaded: {
            let restored = {};
            if (ready) try { restored = JSON.parse(records) || {}; } catch (e) {}
            root.records = Object.assign(restored, root.records);
            if (!root.ids.every(id => id in restored)) {
                lastRequest = 0;
                if (root.script) startup.start();
            }
            ready = true;
        }
    }

    Timer { id: startup; interval: 10000; onTriggered: root.request() }

    // Jeton expiré que l'agent renouvelle à son prochain usage : relève dès que son fichier change.
    Variants {
        model: root.ids.filter(id => root.records[id]?.status === "paused" && root.records[id]?.watch).map(id => root.records[id].watch)
        FileView {
            required property string modelData
            path: modelData
            watchChanges: true
            printErrors: false
            onFileChanged: { root.lastRequest = 0; root.request(); }
        }
    }

    Process {
        id: probe
        command: ["python3", "-I", root.script]
        stdout: SplitParser { onRead: line => root.store(line) }
        onExited: code => {
            if (code !== 0)
                for (const id of root.ids)
                    if (!root.seen[id]) root.store(JSON.stringify({ id }));
        }
    }
}
