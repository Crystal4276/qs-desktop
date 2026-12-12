pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Limites d'abonnement des agents de code (ta demande du 2026-12-12) : Claude Code, Codex, Antigravity, Grok, relevées par
// scripts/agent-usage.py (sources d'Omarchy), un processus par agent, en parallèle (0,4 à 3 s chacun, mesuré le 2026-12-12). Une
// relève au démarrage du bureau, pour que la première ouverture du centre affiche aussitôt les dernières limites ; ensuite le
// centre en demande une (`request`) à l'ouverture puis toutes les 2 min (AgentUsageCard.qml), au plus une par minute, et
// rien centre fermé. Les limites et l'heure de la dernière relève passent les rechargements de la config (PersistentProperties).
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
    property bool retried: false   // relève hors ligne déjà relancée une fois (store)
    // Instance de test (QS_TEST : bancs, scripts/test-*.py) : jamais les vrais agents ni tes connexions ; un banc donne un faux
    // script par QS_AGENT_USAGE_SCRIPT, sinon rien n'est relevé.
    readonly property string script: Quickshell.env("QS_TEST") ? Quickshell.env("QS_AGENT_USAGE_SCRIPT") ?? ""
        : Quickshell.shellPath("scripts/agent-usage.py")

    function request(): void {
        const since = Date.now() - lastRequest;   // négatif : l'horloge a reculé, la relève passe
        if (!script || since >= 0 && since < reuse)
            return;
        lastRequest = Date.now();
        persist.lastRequest = lastRequest;
        for (const probe of probes.instances)
            probe.running = true;   // déjà en cours : sans effet
    }

    function store(id: string, text: string): void {
        let record = null;
        try {
            record = JSON.parse(text);
        } catch (e) {}
        const previous = records[id];
        if (record?.id !== id || !Array.isArray(record.limits))
            record = { id, name: previous?.name ?? id, ready: previous?.ready ?? false, subscribed: null, plan: previous?.plan ?? "",
                status: "unavailable", help: "Usage check failed", limits: [] };
        record.subscribed = record.subscribed ?? previous?.subscribed ?? false;
        if (record.limits.length > 0)
            Object.assign(record, { stale: false, fetchedAt: Date.now() });
        else if (record.status !== "signin" && previous?.limits.length > 0)
            Object.assign(record, { limits: previous.limits, stale: true, fetchedAt: previous.fetchedAt });
        // Réseau pas encore là (démarrage) : la prochaine ouverture relève sans attendre ; une seule fois (hors ligne durable,
        // trousseau absent : une relève par minute au plus).
        if (record.status === "offline" && !retried) {
            retried = true;
            lastRequest = persist.lastRequest = 0;
        }
        records = Object.assign({}, records, { [id]: record });
        persist.records = JSON.stringify(records);
    }

    // En texte JSON : un objet JavaScript ne passe pas d'un moteur QML au suivant (comme Notifs.qml).
    PersistentProperties {
        id: persist
        reloadableId: "agentUsage"

        property string records: "{}"
        property real lastRequest: 0
        property bool ready: false

        onLoaded: {
            const restored = ready ? JSON.parse(records) : {};
            root.records = Object.assign(restored, root.records);
            if (root.ids.every(id => id in restored))   // rechargement de la config : rien à relever
                root.lastRequest = lastRequest;
            else   // démarrage, ou rechargement avant toutes les réponses (relève en attente ou interrompue)
                startup.start();
            ready = true;
        }
    }

    // Démarrage du bureau : relève différée de quelques secondes, après le démarrage des barres et des services.
    Timer {
        id: startup
        interval: 10000
        onTriggered: root.request()
    }

    Variants {
        id: probes
        model: root.ids

        Process {
            required property string modelData
            command: ["python3", "-I", root.script, modelData]
            stdout: StdioCollector {
                onStreamFinished: root.store(modelData, text)
            }
        }
    }
}
