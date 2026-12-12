pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Limites d'abonnement des agents de code (ta demande du 2026-12-12) : Claude Code, Codex, Antigravity, Grok, relevées par
// scripts/agent-usage.py (sources d'Omarchy), un processus par agent, en parallèle. Rien en arrière-plan : le centre de
// notifications demande une relève (`request`) à l'ouverture puis toutes les 2 min (AgentUsageCard.qml), au plus une par minute.
// Une relève ratée (réseau, 429, jeton en pause) garde les dernières limites, marquées `stale` ; jamais après un refus de
// connexion (`signin`). Affiché seulement avec un abonnement actif (`subscribed`, établi par le script ; inconnu, faute de
// réponse : celui déjà établi) : agent absent, sans abonnement ou jamais confirmé : masqué (ta demande, Grok).
Singleton {
    id: root

    readonly property list<string> ids: ["claude", "codex", "agy", "grok"]
    property var records: ({})   // id → enregistrement du script + `stale`, `fetchedAt` (ms)
    readonly property var agents: ids.map(id => records[id]).filter(r => r?.ready && r.subscribed)
    readonly property int reuse: 60000
    readonly property int refresh: 120000
    property real lastRequest: 0

    function request(): void {
        if (Date.now() - lastRequest < reuse)
            return;
        lastRequest = Date.now();
        for (const probe of probes.instances)
            probe.running = true;   // déjà en cours : sans effet
    }

    function store(id: string, text: string): void {
        let record = null;
        try {
            record = JSON.parse(text);
        } catch (e) {}
        const previous = records[id];
        if (record?.id !== id)
            record = { id, ready: previous?.ready ?? false, subscribed: null, plan: previous?.plan ?? "",
                status: "unavailable", help: "Usage check failed", limits: [] };
        record.subscribed = record.subscribed ?? previous?.subscribed ?? false;
        if (record.limits.length > 0)
            Object.assign(record, { stale: false, fetchedAt: Date.now() });
        else if (record.status !== "signin" && previous?.limits.length > 0)
            Object.assign(record, { limits: previous.limits, stale: true, fetchedAt: previous.fetchedAt });
        records = Object.assign({}, records, { [id]: record });
    }

    Variants {
        id: probes
        model: root.ids

        Process {
            required property string modelData
            command: ["python", Quickshell.shellPath("scripts/agent-usage.py"), modelData]
            stdout: StdioCollector {
                onStreamFinished: root.store(modelData, text)
            }
        }
    }
}
