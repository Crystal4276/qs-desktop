//@ pragma IconTheme Papirus-Dark

import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Networking as NM
import qs.services
import qs.modules.bar
import qs.modules.monitor
import qs.config
ShellRoot {
    id: root
    property bool closedBeforeLaunch: false
    property QtObject firstPanel: QtObject { property bool pinned: false }
    property QtObject secondPanel: QtObject { property bool pinned: false }
    property NetworkPanel panel: null
    property MonitorPanel monitorPanel: null
    property VpnPanel vpnPanel: null
    Component { id: panelComponent; NetworkPanel {} }
    Component { id: monitorComponent; MonitorPanel {} }
    Component { id: vpnComponent; VpnPanel {} }
    Connections {
        target: Launch
        function onCommandsChanged() { root.closedBeforeLaunch = root.panel !== null && !root.panel.visible; }
    }
    function findAll(item, match, found) {
        if (match(item)) found.push(item);
        for (const child of item.children ?? []) root.findAll(child, match, found);
        return found;
    }
    // Champ par le début de son texte indicatif (« Server domain » : optionnel ou requis).
    function field(placeholder) {
        return root.findAll(root.panel.contentItem, item => item.placeholder?.startsWith(placeholder), [])[0];
    }
    // Le dernier : les cartes Ethernet, au-dessus du Wi-Fi, ont aussi « Connect » / « Disconnect ».
    function button(text) {
        return root.findAll(root.panel.contentItem, item => item.text === text && item.clicked !== undefined, []).pop();
    }
    function openPanelOnce() {
        if (root.panel) return;
        root.panel = panelComponent.createObject(root);
        root.panel.toggle(anchor, Qt.LeftButton);
    }
    function findPortal(item) {
        if (item.text === "Open Captive Portal") return item;
        for (const child of item.children ?? []) {
            const found = findPortal(child);
            if (found) return found;
        }
        return null;
    }
    FloatingWindow {
        id: window
        visible: true
        implicitWidth: Theme.panel.width
        implicitHeight: column.implicitHeight + 2 * Theme.panel.padding
        color: Theme.panel.background
        Item { id: anchor; property bool hovered: false }
        ColumnLayout {
            id: column
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.panel.padding }
            WifiCard {
                id: card
                network: Network.currentWifi
            }
        }
    }
    IpcHandler {
        target: "test"
        function configure(json: string): void {
            const values = JSON.parse(json);
            for (const key of Object.keys(values)) {
                // Route seule : elle est aussi la seule route par défaut ; `defaultRoutes` : liste complète, par métrique.
                if (key === "interfaceName") {
                    Network.interfaceName = values[key];
                    Network.defaultRoutes = values[key] ? [values[key]] : [];
                } else if (key === "wiredDetails") {
                    Network.wiredDetails = values[key];
                } else if (key === "defaultRoutes") {
                    Network.defaultRoutes = values[key];
                    Network.interfaceName = values[key][0] ?? "";
                }
                else Backend[key] = values[key];
            }
        }
        function panels(pinned: bool, count: int): void {
            root.firstPanel.pinned = root.secondPanel.pinned = pinned;
            Network.setPanelOpen("network", root.firstPanel, count > 0);
            Network.setPanelOpen("network", root.secondPanel, count > 1);
        }
        function setMonitorOpen(open: bool): void {
            if (open) {
                if (!root.monitorPanel)
                    root.monitorPanel = monitorComponent.createObject(root);
                if (!root.monitorPanel.visible)
                    root.monitorPanel.toggle(anchor);
            } else if (root.monitorPanel) {
                root.monitorPanel.close();
            }
        }
        function destroyMonitor(): void {
            if (root.monitorPanel) {
                root.monitorPanel.destroy();
                root.monitorPanel = null;
            }
        }
        function openVpnPanel(tab: string): void {
            if (!root.vpnPanel)
                root.vpnPanel = vpnComponent.createObject(root);
            if (!root.vpnPanel.visible)
                root.vpnPanel.toggle(anchor, Qt.LeftButton);
            if (tab !== "")
                root.vpnPanel.tab = tab;
        }
        function setVpnTab(tab: string): void {
            if (root.vpnPanel)
                root.vpnPanel.tab = tab;
        }
        function closeVpnPanel(): void {
            if (root.vpnPanel && root.vpnPanel.visible)
                root.vpnPanel.close();
        }
        function destroyVpnPanel(): void {
            if (root.vpnPanel) {
                root.vpnPanel.destroy();
                root.vpnPanel = null;
            }
        }
        function snapshot(): string {
            const button = root.findPortal(card);
            return JSON.stringify({portal: Network.wifiCaptivePortal, limited: Network.wifiLimited,
                connectivity: Network.connectivity, checks: Backend.checks, commands: Launch.commands,
                buttonVisible: button !== null && button.visible, closedBeforeLaunch: root.closedBeforeLaunch,
                scanner: Backend.wifi.scannerEnabled, primary: Network.primary, primaryWired: Network.primaryWired,
                wiredLimited: Network.wiredLimited, details: Object.keys(Network.wiredDetails),
                ipIface: Network.wiredDetails["test-ethernet"]?.ipIface ?? "",
                networkPanelOpen: Network.networkPanelOpen, networkPanelPinned: Network.networkPanelPinned,
                vpnPanelOpen: Network.vpnPanelOpen, vpnTab: Network.vpnTab,
                monitorPanelOpen: Network.monitorPanelOpen, trafficPanelOpen: Network.trafficPanelOpen,
                wifiDetailsPolling: Network.wifiDetailsPolling, wiredDetailsPolling: Network.wiredDetailsPolling,
                wifiBitrate: Network.wifiBitrate, wifiAddress: Network.wifiAddress,
                openPanelsCount: Network.openPanels.length});
        }
        function openPanel(): void {
            root.panel = panelComponent.createObject(root);
            root.panel.toggle(anchor, Qt.LeftButton);
        }
        function activate(): void {
            root.findPortal(root.panel.contentItem).clicked();
            root.panel.destroy();
            root.panel = null;
        }
        // Formulaires (NetworkPanel) : réseau `enterprise` ou `personal` du faux backend.
        function openForm(name: string): void {
            root.openPanelOnce();
            root.panel.activate(Backend[name]);
        }
        function form(): string {
            const content = root.panel.contentItem;
            const shown = item => item ? { visible: item.visible, text: item.text, error: item.error } : null;
            const titles = root.findAll(content, item => item.visible && /^(Sign in|Wrong|Password for)/.test(item.text ?? ""), []);
            const tabs = root.findAll(content, item => item.current !== undefined && item.picked !== undefined, [])[0];
            const connect = root.button("Connect");
            const domain = root.field("Server domain");
            return JSON.stringify({ title: titles.map(item => item.text), username: shown(root.field("Username")),
                password: shown(root.field("Password")), domain: Object.assign(shown(domain), { placeholder: domain.placeholder }),
                tabs: { visible: tabs.visible, current: tabs.current }, connect: { visible: connect.visible, enabled: connect.enabled },
                passwordFor: root.panel.passwordFor?.name ?? "", pending: root.panel.pending?.name ?? "",
                failText: root.panel.failText, displayedFailText: root.panel.displayedFailText,
                holdOpen: root.panel.holdOpen, signingIn: Network.signInRequest !== null,
                failurePending: Network.signInFailure !== null,
                wifiAttempt: Network.wifiAttempt ? { id: Network.wifiAttempt.id, name: Network.wifiAttempt.name, keys: Object.keys(Network.wifiAttempt) } : null,
                wifiFailurePending: Network.wifiFailure !== null,
                wifiFailureKeys: Network.wifiFailure ? Object.keys(Network.wifiFailure) : [],
                stateTextPersonal: root.panel.stateText(Backend.personal),
                stateTextOpen: root.panel.stateText(Backend.openNet) });
        }
        function fill(json: string): void {
            const values = JSON.parse(json);
            for (const key of Object.keys(values)) root.field(key).text = values[key];
        }
        function pick(key: string): void {
            root.findAll(root.panel.contentItem, item => item.current !== undefined && item.picked !== undefined, [])[0].picked(key);
        }
        function enter(placeholder: string): void {
            const item = root.field(placeholder);
            item.accepted(item.text);
        }
        function click(text: string): void { root.button(text).clicked(); }
        // Échec : signal puis retour à « Disconnected », ou l'inverse (`stateFirst`).
        function fail(name: string, reason: string, stateFirst: bool): void {
            const network = Backend[name];
            if (stateFirst) network.state = NM.ConnectionState.Disconnected;
            network.connectionFailed(NM.ConnectionFailReason[reason]);
            network.state = NM.ConnectionState.Disconnected;
        }
        // Échec hors connexion suivie (connexion automatique) : le faux réseau n'est pas dans la liste surveillée.
        function background(name: string, reason: string): void {
            Network.enterpriseFailed(Backend[name], NM.ConnectionFailReason[reason]);
        }
        function setState(name: string, state: string): void { Backend[name].state = NM.ConnectionState[state]; }
        function cancel(): void { Network.cancelWifi(); }
        function closePanel(): void { root.panel.close(); }
        // Ouvert (épinglé) : créé s'il n'existe plus ; sinon clic sur le bouton (ouvre, ou épingle un aperçu).
        function reopenPanel(): void {
            if (root.panel) root.panel.toggle(anchor, Qt.LeftButton);
            else root.openPanelOnce();
        }
        function previewPanel(): void { root.panel.preview(anchor, Qt.LeftButton); }
        function destroyPanel(): void { root.panel.destroy(); root.panel = null; }
        // Échec signalé par le réseau lui-même (connexion automatique) ; liste surveillée par le service.
        function emitFail(name: string, reason: string): void { Backend[name].connectionFailed(NM.ConnectionFailReason[reason]); }
        function list(names: string): void { Backend.listed = names === "" ? [] : names.split(",").map(n => Backend[n]); }
        // Profil oublié par un autre moyen (objet détruit).
        function destroyProfile(name: string): void {
            const p = Backend[name].nmSettings[0];
            Backend[name].nmSettings = [];
            p.destroy();
        }
        function forget(name: string): void { Network.forgetNetwork(Backend[name]); }
        function wifiOff(): void { Network.setWifiEnabled(false); }
        function failurePending(): bool { return Network.signInFailure !== null; }
        function wifiFailurePending(): bool { return Network.wifiFailure !== null; }
        function wifiFailureJson(): string {
            return JSON.stringify(Network.wifiFailure
                ? { id: Network.wifiFailure.id, name: Network.wifiFailure.name, kind: Network.wifiFailure.kind, keys: Object.keys(Network.wifiFailure) }
                : null);
        }
        function wifiAttemptJson(): string {
            return JSON.stringify(Network.wifiAttempt
                ? { id: Network.wifiAttempt.id, name: Network.wifiAttempt.name, keys: Object.keys(Network.wifiAttempt) }
                : null);
        }
        function silent(on: bool): void { Backend.silentWrites = on; }
        function makeTemp(name: string): void { Backend.temp = Backend.wifiComponent.createObject(null, { name: name }); }
        function makeTempWpa(name: string): void { Backend.temp = Backend.wifiComponent.createObject(null, { name: name, security: NM.WifiSecurityType.Wpa2Psk }); }
        function destroyTemp(): void { Backend.temp.destroy(); }
        function profile(name: string, uuid: string, json: string): void { Backend.addProfile(Backend[name], uuid, JSON.parse(json)); }
        function reset(name: string): void { Backend[name].nmSettings = []; }
        function calls(): string { return JSON.stringify(Backend.calls); }
        function capturePanel(path: string): void { root.panel.frameItem.grabToImage(result => result.saveToFile(path)); }
        function stale(): void { Network.openCaptivePortal(null); }
        function capture(path: string): void { column.grabToImage(result => result.saveToFile(path)); }
    }
}
