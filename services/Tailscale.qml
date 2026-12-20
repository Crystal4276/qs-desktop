pragma Singleton

import QtQuick
import Quickshell

// Tailscale (onglet du panneau VPN, ta demande du 2026-10-19) : état, appareils du tailnet, nœud de sortie et options, par
// la commande `tailscale` (pas de bibliothèque native). Lecture sans droits (`status --json`, `debug prefs`) ; les actions
// demandent que ton utilisateur soit « operator » du démon (`sudo tailscale set --operator=$USER`, une fois — install.sh) :
// sans cela, l'erreur de la commande est affichée.
// Relu toutes les 5 s onglet affiché ; sinon toutes les 60 s (l'icône VPN du tray en dépend) ; rien si la commande est
// absente. Préférences lues au démarrage, puis onglet affiché seulement.
Singleton {
    id: root

    readonly property bool polling: poller.fast
    // Commande présente (`command -v`, au démarrage).
    readonly property bool available: cli.available
    // Démon joignable (réponse JSON) ; ne repasse à faux qu'après deux échecs de suite (redémarrage du démon).
    property bool installed: false
    property int failures: 0
    property var status: null
    property var prefs: null

    readonly property string state: status?.BackendState ?? ""   // Running, Stopped, NeedsLogin, Starting, NoState
    readonly property bool running: state === "Running"
    readonly property bool canAct: (prefs?.OperatorUser ?? "") === (Quickshell.env("USER") || Quickshell.env("LOGNAME"))
    readonly property string tailnet: status?.CurrentTailnet?.Name ?? ""
    readonly property string authUrl: status?.AuthURL ?? ""
    readonly property var health: status?.Health ?? []
    readonly property var self: status?.Self ? peer(status.Self) : null
    // Appareils : en ligne d'abord, puis par nom.
    // Construites seulement onglet affiché (des centaines de nœuds Mullvad possibles ; panneau fermé, seul l'état sert).
    readonly property var peers: !polling ? [] : Object.values(status?.Peer ?? {}).map(p => peer(p))
        .sort((a, b) => (b.online - a.online) || a.name.localeCompare(b.name))
    // Tes appareils (sans les nœuds de sortie hébergés, qui peuvent être des centaines).
    readonly property var devices: peers.filter(p => !p.hosted)
    readonly property int onlineCount: devices.filter(p => p.online).length
    readonly property var exitNodes: peers.filter(p => p.exitNodeOption)
    readonly property var exitNode: peers.find(p => p.exitNode) ?? null

    // Options (prefs du démon) et drapeau `tailscale set` correspondant.
    readonly property bool acceptRoutes: prefs?.RouteAll ?? false
    readonly property bool acceptDns: prefs?.CorpDNS ?? false
    readonly property bool shieldsUp: prefs?.ShieldsUp ?? false
    readonly property bool allowLanAccess: prefs?.ExitNodeAllowLANAccess ?? false

    // Dernière commande : en cours, et son erreur ("" : aucune) ; connexion au compte à part (elle attend le navigateur).
    readonly property bool busy: cli.busy
    readonly property string error: cli.error || (state === "NeedsLogin" ? loginCli.error : "")
    readonly property bool loggingIn: loginCli.busy

    CliRunner {
        id: cli
        program: "tailscale"
        onFinished: {
            root.prefsStale = true;
            root.refresh();
        }
    }

    CliRunner {
        id: loginCli
        program: "tailscale"
        probe: false
        onFinished: {
            root.prefsStale = true;
            root.refresh();
        }
    }

    // Nom d'affichage : nom de la machine, sinon (iOS : « localhost ») le premier label du nom MagicDNS.
    function peer(p: var): var {
        const dns = (p.DNSName ?? "").replace(/\.$/, "");
        const ips = p.TailscaleIPs ?? [];
        return {
            id: p.ID ?? "",
            name: p.HostName && p.HostName !== "localhost" ? p.HostName : dns.split(".")[0],
            dns: dns,
            os: p.OS ?? "",
            ip: ips.find(a => !a.includes(":")) ?? "",
            online: p.Online ?? false,
            direct: (p.CurAddr ?? "") !== "",
            active: p.Active ?? false,   // session en cours ; sans elle, ni directe ni relayée
            relay: p.Relay ?? "",
            lastSeen: p.LastSeen && !p.LastSeen.startsWith("0001") ? new Date(p.LastSeen) : null,
            exitNode: p.ExitNode ?? false,
            exitNodeOption: p.ExitNodeOption ?? false,
            hosted: p.Location !== undefined   // nœud de sortie d'un service (Mullvad) : pas un de tes appareils
        };
    }

    function osName(os: string): string {
        return ({ linux: "Linux", windows: "Windows", macOS: "macOS", iOS: "iOS", android: "Android", freebsd: "FreeBSD" })[os] ?? os;
    }

    // Icône Papirus selon le système (téléphones / ordinateurs).
    function osIcon(os: string): string {
        return ["iOS", "android"].includes(os) ? "smartphone" : "computer";
    }

    // « 5 min ago », « 3 h ago », « 2 d ago ».
    function ago(date: var): string {
        if (!date)
            return "";
        const minutes = Math.max(1, Math.round((Date.now() - date.getTime()) / 60000));
        return minutes < 60 ? `${minutes} min ago` : minutes < 2880 ? `${Math.round(minutes / 60)} h ago` : `${Math.round(minutes / 1440)} d ago`;
    }

    // Demande de lecture (regroupée, refaite après une lecture en cours : Poller).
    function refresh(): void {
        if (available)
            poller.request();
    }

    // Préférences (onglet Tailscale) : elles ne changent que par `tailscale set` ; lues au démarrage (droits d'action connus
    // dès l'ouverture de l'onglet), puis onglet affiché à chaque ouverture du panneau et après une action (`prefsStale`), pas
    // toutes les 5 s.
    property bool prefsStale: true
    property bool fullStatus: false   // lecture en cours avec la liste des appareils
    property bool reading: false
    function endIfIdle(): void {
        if (!statusQuery.busy && !prefsQuery.busy)
            reading = false;
    }
    function read(): void {
        if (!available)
            return;
        if (!statusQuery.busy) {
            fullStatus = polling;   // liste complète ou non : décidée au lancement, pas à l'arrivée du résultat
            reading = true;
            statusQuery.runCommand(["timeout", "10", "tailscale", "status", "--json", ...(fullStatus ? [] : ["--peers=false"])]);
        }
        if ((prefs === null || polling && prefsStale) && !prefsQuery.busy) {
            prefsStale = false;
            reading = true;
            prefsQuery.runCommand(["timeout", "10", "tailscale", "debug", "prefs"]);
        }
        endIfIdle();
    }
    function clearErrors(): void {
        cli.error = "";
        loginCli.error = "";
    }

    function run(args: var): bool {
        return cli.run(args);
    }

    // `up` seul : avec une option (même `--timeout`), tailscale exige de répéter tous les réglages faits par `set` (vérifié).
    // Il attend une authentification si la clé du nœud a expiré : borné par `timeout` (coreutils), pour ne pas bloquer.
    function setRunning(on: bool): void {
        if (on)
            cli.runCommand(["timeout", "30", "tailscale", "up"]);
        else
            run(["down"]);
    }

    // `node` : IP ou nom MagicDNS de l'appareil de sortie (`tailscale set` accepte les deux), "" pour aucun.
    function setExitNode(node: string): void {
        run(["set", `--exit-node=${node}`]);
    }

    function setOption(flag: string, on: bool): void {
        run(["set", `--${flag}=${on}`]);
    }

    // `tailscale login` attend la fin de l'authentification : lanceur à part (les autres actions restent libres), une seule à
    // la fois ; son adresse revient par `status` (AuthURL) et s'ouvre au clic suivant. Sans option (même règle que `up`),
    // bornée à 10 min par `timeout`.
    function login(): void {
        if (authUrl !== "")
            Launch.exec(["xdg-open", authUrl]);
        else
            loginCli.runCommand(["timeout", "600", "tailscale", "login"]);
        refresh();
    }

    // Relecture : onglet affiché (5 s) ; sinon 60 s, pour l'icône VPN du tray (atténuée sans VPN actif) et un service pas encore
    // joint (démarrage avant le démon, redémarrage).
    Poller {
        id: poller
        tab: "tailscale"
        active: root.available
        busy: root.reading
        onRead: root.read()
        onPanelOpened: root.prefsStale = true   // réglage fait ailleurs (terminal) depuis la dernière ouverture
        onPanelClosed: root.clearErrors()
    }

    CliRunner {
        id: statusQuery
        program: "tailscale"
        probe: false
        onFinished: {
            // Code 1 quand Tailscale est arrêté (JSON quand même) comme quand le démon est injoignable (pas de JSON) : le
            // JSON fait foi, jamais sur délai dépassé (124), démarrage raté (-1) ou crash.
            let parsed = null;
            if (normalExit && (code === 0 || code === 1)) {
                try {
                    const candidate = JSON.parse(output);
                    if (candidate && typeof candidate === "object" && !Array.isArray(candidate) && typeof candidate.BackendState === "string")
                        parsed = candidate;
                } catch (e) {}
            }
            if (parsed) {
                // Lecture de fond (`--peers=false`) : appareils de la dernière lecture complète gardés, affichés à
                // l'ouverture de l'onglet le temps de la relire (pas « 0 of 0 devices »).
                if (!root.fullStatus && root.status?.Peer)
                    parsed.Peer = root.status.Peer;
                root.status = parsed;
                root.installed = true;
                root.failures = 0;
            } else {
                root.failures++;
                if (root.failures >= 2) {
                    root.status = null;
                    root.installed = false;
                }
            }
            root.endIfIdle();
        }
    }

    CliRunner {
        id: prefsQuery
        program: "tailscale"
        probe: false
        onFinished: {
            if (succeeded) {
                try {
                    const candidate = JSON.parse(output);
                    if (candidate && typeof candidate === "object" && !Array.isArray(candidate))
                        root.prefs = candidate;
                } catch (e) {
                    // Lecture ratée (délai) : dernières préférences connues gardées (pas de « Read only » passager).
                }
            }
            root.endIfIdle();
        }
    }
}
