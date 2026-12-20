import QtQuick
import Quickshell
import Quickshell.Io

// Lecture des compteurs (/proc/net/dev), choix de la route par défaut (/proc/net/route) et historique de débit.
// Instancié par services/Network.qml : un FileView par fichier, aucun processus supplémentaire.
// Le débit est calculé à partir du temps réellement écoulé entre deux relevés et repart d'un premier échantillon
// (sans pic artificiel) après une interruption, une erreur de lecture, un changement d'interface ou un rebouclage.
Scope {
    id: root

    property string routePath: "/proc/net/route"
    property string devPath: "/proc/net/dev"
    property int interval: 2500
    // Au-delà de 4 intervalles nominaux (veille, pause, blocage), la mesure est considérée interrompue.
    property int maxElapsed: interval * 4
    property bool active: true

    property string interfaceName: ""
    property var defaultRoutes: []   // interfaces des routes par défaut, par métrique croissante (la première : interfaceName)
    property string interfaceNames: ""   // toutes les interfaces ; celle d'un tunnel VPN fait relire son statut (Vpn, OpenConnect, NmVpn)
    property real downBytesPerSecond: 0
    property real upBytesPerSecond: 0
    // Graphe de trafic des cartes (TrafficGraph.qml, comme l'onglet « Speed » de KDE) : débits des 2 dernières minutes
    // ({ down, up }, un relevé toutes les 2,5 s) sur l'interface de la route par défaut.
    readonly property int historyLength: 48
    property var history: []

    property var _previous: null   // { iface, down, up, timestamp }
    property bool _routeFailed: false

    // Textes les plus larges que `format` peut produire, pour la largeur fixe du module : chaque chiffre répété (la largeur
    // d'un chiffre ne dépend pas de sa place), chaque forme (d.dd, dd.d, ddd), chaque préfixe jusqu'à G.
    readonly property var widestRates: [].concat(...Array.from({ length: 10 }, (_, d) => [].concat(...[`${d}.${d}${d}`, `${d}${d}.${d}`, `${d}${d}${d}`].map(n => ["", "k", "M", "G"].map(p => `${n}${p}B/s`.padStart(8))))))
    readonly property var widestLabels: widestRates.map(r => ` ${r}`)   // avec l'espace après l'icône du module

    // Préfixe k / M / G… en base 1000 comme Waybar (`{bandwidthDownBytes}`), mais 3 chiffres significatifs au lieu d'une
    // décimale, pour une pilule plus étroite (ta demande du 2026-10-20) : « 4.32MB/s », « 14.3MB/s », « 833kB/s » ; aligné
    // à droite sur 8 caractères.
    function format(bytesPerSecond: real): string {
        const prefixes = ["", "k", "M", "G", "T", "P"];
        let value = Number.isFinite(bytesPerSecond) && bytesPerSecond > 0 ? bytesPerSecond : 0;
        let pow = 0;
        // 999.5 et plus s'arrondit à « 1000 » : unité suivante, pour ne jamais dépasser 3 chiffres (largeur fixe du module).
        while (pow < prefixes.length - 1 && value >= 999.5) {
            value /= 1000;
            pow++;
        }
        // Décimales selon la valeur arrondie : 9.996 s'affiche « 10.0 », pas « 10.00 ».
        const decimals = value >= 99.95 ? 0 : value >= 9.995 ? 1 : 2;
        return `${value.toFixed(decimals)}${prefixes[pow]}B/s`.padStart(8);
    }

    function parseInterfaces(devText: string): string {
        return devText.split("\n").slice(2).map(l => {
            const colon = l.indexOf(":");
            return colon > 0 ? l.slice(0, colon).trim() : "";
        }).filter(n => n !== "").join(" ");
    }

    // Routes par défaut : destination et masque 00000000 (pas les 0.0.0.0/1 d'un VPN) ; la plus petite métrique l'emporte.
    function parseDefaultRoutes(routeText: string): var {
        return routeText.split("\n").slice(1)
            .map(line => line.trim().split(/\s+/))
            .filter(f => f.length > 7 && f[1] === "00000000" && f[7] === "00000000")
            .sort((a, b) => (Number(a[6]) || 0) - (Number(b[6]) || 0))
            .map(f => f[0]);
    }

    function parseCounters(devText: string, name: string): var {
        if (!name)
            return null;
        const lines = devText.split("\n").slice(2);
        for (let i = 0; i < lines.length; i++) {
            const colon = lines[i].indexOf(":");
            if (colon <= 0 || lines[i].slice(0, colon).trim() !== name)
                continue;
            const fields = lines[i].slice(colon + 1).trim().split(/\s+/).map(Number);
            if (fields.length > 8 && Number.isFinite(fields[0]) && Number.isFinite(fields[8])
                    && fields[0] >= 0 && fields[8] >= 0)
                return { down: fields[0], up: fields[8] };
            return null;
        }
        return null;
    }

    function rebase(): void {
        _previous = null;
        downBytesPerSecond = 0;
        upBytesPerSecond = 0;
    }

    function reset(): void {
        rebase();
        history = [];
    }

    function applySample(routeText: string, devText: string, nowMs: real): void {
        const names = parseInterfaces(devText);
        if (names !== interfaceNames)
            interfaceNames = names;

        const routes = parseDefaultRoutes(routeText);
        if (routes.join(" ") !== defaultRoutes.join(" "))
            defaultRoutes = routes;

        const name = routes[0] ?? "";
        if (name !== interfaceName) {
            interfaceName = name;
            reset();
        }

        const counters = parseCounters(devText, name);
        if (!name || !counters) {
            rebase();
            return;
        }

        const stamp = Number.isFinite(nowMs) ? nowMs : Date.now();
        const prev = _previous;
        if (!prev || prev.iface !== name) {
            downBytesPerSecond = 0;
            upBytesPerSecond = 0;
            if (prev && prev.iface !== name)
                history = [];
            _previous = { iface: name, down: counters.down, up: counters.up, timestamp: stamp };
            return;
        }

        const elapsedMs = stamp - prev.timestamp;
        // Reprise propre sur premier échantillon : horloge non croissante, interruption prolongée ou rebouclage de compteurs.
        if (!Number.isFinite(elapsedMs) || elapsedMs <= 0 || elapsedMs > maxElapsed
                || counters.down < prev.down || counters.up < prev.up) {
            downBytesPerSecond = 0;
            upBytesPerSecond = 0;
            if (elapsedMs > historyLength * interval)
                history = [];
            _previous = { iface: name, down: counters.down, up: counters.up, timestamp: stamp };
            return;
        }

        const elapsedSeconds = elapsedMs / 1000;
        downBytesPerSecond = (counters.down - prev.down) / elapsedSeconds;
        upBytesPerSecond = (counters.up - prev.up) / elapsedSeconds;
        const point = { down: downBytesPerSecond, up: upBytesPerSecond };
        history = historyLength > 1 ? [...history.slice(1 - historyLength), point] : [point];
        _previous = { iface: name, down: counters.down, up: counters.up, timestamp: stamp };
    }

    function poll(): void {
        if (!active)
            return;
        _routeFailed = false;
        route.reload();
        dev.reload();
    }

    // Appelé à la fin de chaque lecture de /proc/net/dev (reload() est asynchrone) ; la route a été relue juste avant.
    function update(): void {
        const routeText = route.text();
        if (_routeFailed) {
            rebase();
            return;
        }
        applySample(routeText, dev.text(), Date.now());
    }

    onActiveChanged: {
        if (active)
            poll();
        else
            rebase();
    }

    FileView {
        id: route
        path: root.routePath
        blockLoading: true   // lue dans update() : attend la fin de sa lecture si elle est en cours
        printErrors: false
        onLoaded: if (root.active) root._routeFailed = false
        onLoadFailed: {
            if (!root.active)
                return;
            root._routeFailed = true;
            root.rebase();
        }
    }

    FileView {
        id: dev
        path: root.devPath
        printErrors: false
        onLoaded: if (root.active) root.update()
        onLoadFailed: if (root.active) root.rebase()
    }

    // Pas de `triggeredOnStart` : FileView charge déjà le premier échantillon à la création (évite un double relevé
    // à quelques millisecondes d'écart au démarrage) ; une reprise (`active` faux -> vrai) appelle `poll()`.
    Timer {
        id: pollTimer
        interval: root.interval
        running: root.active
        repeat: true
        onTriggered: root.poll()
    }
}
