pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// VPN gérés par NetworkManager (onglet Profiles du panneau VPN, sous OpenConnect ; ARCHITECTURE § 7.9) : profils de type `vpn` (extensions
// OpenVPN, OpenConnect, L2TP…) et `wireguard`. Quickshell.Networking 0.3.2 n'expose pas les VPN : `nmcli`. Lecture toutes les
// 5 s onglet affiché, 60 s sinon, et à chaque changement d'interfaces ; actions `nmcli connection up|down`. Quickshell n'a pas
// d'agent de secrets : un profil dont le secret n'est pas enregistré échoue, avec le message de nmcli.
// Indépendant d'OpenConnect (outil à part, sans NetworkManager).
Singleton {
    id: root

    // { name, uuid, type ("vpn" | "wireguard"), state ("activated", "activating", "deactivating" ou "") }, par nom.
    property var profiles: []
    readonly property bool present: cli.available && profiles.length > 0
    readonly property int activeCount: profiles.filter(p => p.state === "activated").length
    readonly property bool busy: cli.busy
    readonly property string error: cli.error

    function setActive(uuid: string, on: bool): void {
        cli.run(["--wait", "60", "connection", on ? "up" : "down", "uuid", uuid]);
    }

    CliRunner {
        id: cli
        program: "nmcli"
        onFinished: poller.request()
    }

    Poller {
        id: poller
        tab: "profiles"
        active: cli.available
        busy: list.running
        onRead: list.running = true
        onPanelClosed: cli.error = ""
    }

    // Un VPN qui monte ou tombe crée ou retire son interface.
    Connections {
        target: Network
        function onInterfaceNamesChanged() {
            if (cli.available)
                poller.request();
        }
    }

    Process {
        id: list
        command: ["nmcli", "-t", "-f", "NAME,UUID,TYPE,STATE", "connection", "show"]
        stdout: StdioCollector {
            onStreamFinished: {
                root.profiles = text.split("\n").filter(l => l !== "").map(l => Network.splitTerse(l))
                    .filter(f => f.length === 4 && (f[2] === "vpn" || f[2] === "wireguard"))
                    .map(f => ({ name: f[0], uuid: f[1], type: f[2], state: f[3] }))
                    .sort((a, b) => a.name.localeCompare(b.name));
            }
        }
    }
}
