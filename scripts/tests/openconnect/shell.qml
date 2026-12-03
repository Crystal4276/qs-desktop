//@ pragma IconTheme Papirus-Dark
//@ pragma NativeTextRendering

import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.services
import qs.modules.bar
import qs.config

// Banc du test OpenConnect (scripts/test-openconnect.py) : services réels, Network factice, onglet Profiles affiché comme dans
// le panneau VPN (VpnPanel.qml), pour les vérifications de texte et les captures.
ShellRoot {
    id: root

    function findAll(item, match, found) {
        if (match(item))
            found.push(item);
        for (const child of item.children ?? [])
            root.findAll(child, match, found);
        return found;
    }

    IpcHandler {
        target: "test"

        function snapshot(): string {
            return JSON.stringify({
                available: OpenConnect.available, ready: OpenConnect.ready, keyring: OpenConnect.keyring, profiles: OpenConnect.profiles,
                allowed: OpenConnect.allowedHosts,
                askProfile: OpenConnect.askProfile, askReason: OpenConnect.askReason,
                connected: OpenConnect.connected, phase: OpenConnect.phase, working: OpenConnect.workingProfile,
                error: OpenConnect.error, server: OpenConnect.server, address: OpenConnect.address,
                since: OpenConnect.since ? OpenConnect.since.getTime() : 0, active: OpenConnect.activeProfile?.name ?? "",
                nm: NmVpn.profiles, nmPresent: NmVpn.present, nmActive: NmVpn.activeCount, nmError: NmVpn.error, nmBusy: NmVpn.busy
            });
        }
        function connect(name: string, password: string): void {
            OpenConnect.connect(OpenConnect.profiles.find(p => p.name === name), password);
        }
        function start(name: string): void {
            OpenConnect.start(OpenConnect.profiles.find(p => p.name === name));
        }
        function cancel(): void { OpenConnect.cancel(); }
        function dismissAsk(): void { OpenConnect.dismissAsk(); }
        // Champ de mot de passe visible (carte qui le demande).
        function setField(text: string): void {
            root.findAll(column, i => i.password === true && i.visible, [])[0].text = text;
        }
        function fieldText(): string {
            return root.findAll(column, i => i.password === true && i.visible, [])[0]?.text ?? "<none>";
        }
        function disconnect(): void { OpenConnect.disconnect(); }
        function setInterfaces(names: string): void { Network.interfaceNames = names; }
        function setPanel(open: bool, tab: string): void { Network.vpnTab = tab; Network.vpnPanelOpen = open; }
        function nmSet(uuid: string, on: bool): void { NmVpn.setActive(uuid, on); }
        // Texte affiché par la vue (états, erreurs, détails), pour vérifier le rendu sans capture.
        // Vrai panneau VPN (onglets compris), ouvert sous la fenêtre du banc ; capture seulement.
        function openPanel(): void {
            if (!root.panel)
                root.panel = panelComponent.createObject(root);
            if (!root.panel.visible)
                root.panel.toggle(anchor, Qt.LeftButton);
        }
        function texts(): string {
            return JSON.stringify(root.findAll(column, i => typeof i.text === "string" && i.visible && i.text !== "", []).map(i => i.text));
        }
        // Clic sur l'interrupteur de la carte n (ouvre le champ de mot de passe).
        function toggle(n: int): void {
            const switches = root.findAll(column, i => i.toggled !== undefined && i.checked !== undefined && i.visible, []);
            const s = switches[n];
            s.toggled(!s.checked);
        }
    }

    property VpnPanel panel: null
    Component { id: panelComponent; VpnPanel {} }

    FloatingWindow {
        visible: true
        implicitWidth: Theme.panel.width
        implicitHeight: 720   // fixe : une fenêtre flottante de Sway garde sa taille initiale (captures)
        color: Theme.panel.background

        Item { id: anchor; property bool hovered: false }

        ColumnLayout {
            id: column
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.panel.padding }

            // Onglets du panneau VPN avec les quatre onglets possibles (largeur du panneau ; cinq déborderaient).
            PanelTabs {
                model: ["NordVPN", "Tailscale", "ZeroTier", "Profiles"].map(t => ({ key: t, text: t }))
                current: "Profiles"
            }

            OpenConnectView {
                visible: OpenConnect.available
            }

            NmVpnView {
                visible: NmVpn.present
            }
        }
    }
}
