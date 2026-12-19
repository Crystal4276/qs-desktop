pragma Singleton

import QtQuick
import Quickshell

// Network factice du test OpenConnect : seuls les membres lus par OpenConnect, NmVpn, Poller et VpnPanel.
Singleton {
    property string interfaceNames: "lo eth0"
    property bool vpnPanelOpen: false
    property string vpnTab: ""
    property string vpnPicked: ""

    function setPanelState(kind: string, panel: var, state: var): void {
        if (kind === "vpn") {
            vpnPanelOpen = Boolean(state?.open);
            vpnTab = vpnPanelOpen && typeof state?.tab === "string" ? state.tab : "";
        }
    }

    function setPanelOpen(kind: string, panel: var, open: bool): void {
        setPanelState(kind, panel, { open: open, tab: vpnTab });
    }

    function splitTerse(line: string): var {
        const fields = [];
        let field = "";
        for (let i = 0; i < line.length; i++) {
            if (line[i] === "\\" && i + 1 < line.length)
                field += line[++i];
            else if (line[i] === ":") {
                fields.push(field);
                field = "";
            } else
                field += line[i];
        }
        fields.push(field);
        return fields;
    }
}
