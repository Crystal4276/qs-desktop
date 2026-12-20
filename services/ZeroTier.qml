pragma Singleton

import QtQuick
import Quickshell

// ZeroTier (onglet du panneau VPN, ta demande du 2026-10-19) par `zerotier-cli -j`. Il exige le jeton du service :
// copie personnelle `~/.zeroTierOneAuthToken` (ton choix, install.sh la propose). Avec lui : nœud, réseaux (nom, état, adresses,
// options), rejoindre / quitter. Sans lui (`authorized` faux) : repli en lecture seule sur les interfaces `zt*` (`ip -j addr`).
// Relu toutes les 5 s onglet affiché ; sinon toutes les 60 s (l'icône VPN du tray en dépend) ; rien si `zerotier-cli` est
// absent (cherché une fois). Interfaces `zt*` lues seulement sans le jeton.
Singleton {
    id: root

    readonly property bool available: cli.available
    // Jeton accepté. Repasse à faux sur une erreur de jeton, ou après deux autres échecs de suite (service redémarré).
    property bool authorized: false
    property int failures: 0
    // { address, online } du nœud local.
    property var info: null
    // [{ id, name, status, type, addresses, allowDns }]
    property var networks: []
    // Repli sans jeton : [{ name, address }].
    property var interfaces: []

    // Onglet visible aussi sans jeton ni réseau (machine neuve) : il donne la commande qui installe le jeton.
    readonly property bool present: authorized || (tokenMissing && serviceReady) || interfaces.length > 0
    readonly property int connectedCount: authorized ? networks.filter(n => n.status === "OK").length : interfaces.length

    readonly property bool busy: cli.busy
    readonly property string error: cli.error

    CliRunner {
        id: cli
        program: "zerotier-cli"
        onFinished: root.refresh()
    }

    // États de `listnetworks` en mots.
    function statusText(status: string): string {
        return ({
            OK: "Connected",
            REQUESTING_CONFIGURATION: "Waiting for configuration…",
            ACCESS_DENIED: "Access denied — authorize this device in the network",
            NOT_FOUND: "Network not found",
            PORT_ERROR: "Port error",
            CLIENT_TOO_OLD: "Client too old"
        })[status] ?? status;
    }

    // Demande de lecture (regroupée, refaite après une lecture en cours : Poller) ; `info`, puis `listnetworks` s'il répond
    // (jeton présent), sinon les interfaces.
    function refresh(): void {
        if (available)
            poller.request();
    }
    function clearErrors(): void {
        cli.error = "";
    }

    function run(args: var): bool {
        return cli.run(args);
    }

    function join(id: string): bool {
        return run(["join", id]);
    }

    function leave(id: string): void {
        run(["leave", id]);
    }

    // `key` : allowDNS, allowDefault…
    function setOption(id: string, key: string, on: bool): void {
        run(["set", id, `${key}=${on ? 1 : 0}`]);
    }

    // Relecture : onglet affiché (5 s) ; sinon 60 s, pour l'icône VPN du tray et un service pas encore joint (démarrage avant le
    // démon, redémarrage).
    // Lecture en deux temps (`info`, puis `listnetworks` ou les interfaces) : `reading` la couvre entière, pour que Poller ne
    // relance rien entre les deux ; remis à faux quand plus rien ne tourne.
    property bool reading: false
    function endIfIdle(): void {
        if (!infoQuery.busy && !networksQuery.busy && !addressQuery.busy)
            reading = false;
    }
    // Pourquoi le mode lecture seule : jeton absent (sinon : service injoignable). Seulement si le service a créé son jeton
    // (`serviceReady`) : installé mais jamais démarré, zerotier-cli dit aussi « authtoken… », et il n'y a rien à copier.
    property bool tokenMissing: false
    property bool readOnce: false   // une lecture `info` terminée (avant : ni « jeton » ni « injoignable » à annoncer)
    property bool serviceReady: false

    // Vérifié au démarrage et à chaque jeton manquant (service démarré après Quickshell).
    function checkService(): void {
        // Dossier du service pas toujours lisible (0700 selon la distribution) : `systemctl` en second.
        serviceCheck.runCommand(["sh", "-c", "test -e /var/lib/zerotier-one/authtoken.secret || systemctl is-active --quiet zerotier-one"]);
    }
    CliRunner {
        id: serviceCheck
        program: "sh"
        probe: false
        onFinished: root.serviceReady = succeeded
    }
    onAvailableChanged: if (available) checkService()
    onTokenMissingChanged: if (tokenMissing) checkService()

    Poller {
        id: poller
        tab: "zerotier"
        active: root.available
        busy: root.reading
        onRead: {
            if (!root.available)
                return;
            root.reading = true;
            if (!infoQuery.runCommand(["timeout", "10", "zerotier-cli", "-j", "info"]))
                root.endIfIdle();
        }
        onPanelClosed: root.clearErrors()
    }

    // Plus de jeton (ou service injoignable) : réseaux oubliés, repli sur les interfaces `zt*`.
    function fallBack(): void {
        info = null;
        networks = [];
        authorized = false;
        if (!addressQuery.run(["-j", "addr"]))
            endIfIdle();
    }

    CliRunner {
        id: infoQuery
        program: "zerotier-cli"
        probe: false
        onFinished: {
            root.readOnce = true;
            let parsed = null;
            if (succeeded) {
                try {
                    const candidate = JSON.parse(output);
                    if (candidate && typeof candidate === "object" && !Array.isArray(candidate))
                        parsed = candidate;
                } catch (e) {}
            }
            if (parsed) {
                root.info = { address: parsed.address ?? "", online: parsed.online ?? false };
                root.authorized = true;
                root.tokenMissing = false;
                root.failures = 0;
                if (!networksQuery.runCommand(["timeout", "10", "zerotier-cli", "-j", "listnetworks"]))
                    root.endIfIdle();
                return;
            }
            root.failures++;
            // « authtoken.secret not found or readable » (code 2) : pas de jeton.
            // Jeton absent (« authtoken.secret not found », stderr) ou refusé (jeton périmé après réinstallation du service :
            // « 401 info {} » sur stdout).
            // Autre échec (délai, service figé) : rien n'est appris sur le jeton, la valeur précédente reste.
            if (stderrOutput.includes("authtoken") || output.trim().startsWith("401"))
                root.tokenMissing = true;
            if (root.tokenMissing || root.failures >= 2)
                root.fallBack();
            else
                root.endIfIdle();
        }
    }

    CliRunner {
        id: networksQuery
        program: "zerotier-cli"
        probe: false
        onFinished: {
            if (succeeded) {
                try {
                    const list = JSON.parse(output);
                    if (Array.isArray(list)) {
                        root.networks = list.map(n => ({
                            id: n.nwid ?? n.id ?? "",
                            name: n.name || n.nwid || "",
                            status: n.status ?? "",
                            type: n.type ?? "",
                            addresses: (n.assignedAddresses ?? []).map(a => a.split("/")[0]),
                            allowDns: n.allowDNS ?? false
                        }));
                    }
                } catch (e) {}
            }
            root.endIfIdle();
        }
    }

    CliRunner {
        id: addressQuery
        program: "ip"
        probe: false
        onFinished: {
            if (succeeded) {
                try {
                    const list = JSON.parse(output);
                    if (Array.isArray(list)) {
                        root.interfaces = list.filter(i => i.ifname.startsWith("zt")).map(i => ({
                            name: i.ifname,
                            address: (i.addr_info ?? []).find(a => a.family === "inet")?.local ?? ""
                        })).filter(i => i.address !== "");
                    }
                } catch (e) {}
            }
            root.endIfIdle();
        }
    }
}
