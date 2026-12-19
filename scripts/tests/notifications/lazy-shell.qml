//@ pragma IconTheme Papirus-Dark

import QtQuick
import QtTest
import Quickshell
import Quickshell.Io
import qs.config
import qs.modules.bar
import qs.modules.menus
import qs.modules.notifications
import qs.services

// Banc multi-écran des panneaux partagés et chargés à la demande (Phase 2) :
// Bar + Tray sur 2 écrans, Panels (LazyLoader partagés), DisksPanel auto-open, raccourci notificationCentre.
ShellRoot {
    id: root

    readonly property var background: [Disks, Reminders, Notifs]

    Bar {}
    NotificationPopups {}
    Panels {}

    TestCase {
        id: events
        parent: probe.eventParent
        when: false
    }

    QtObject {
        id: probe

        property Item eventParent: null

        function findAll(obj, pred, out): var {
            if (!obj)
                return out;
            if (pred(obj))
                out.push(obj);
            const kids = obj.children ?? [];
            for (let i = 0; i < kids.length; i++)
                findAll(kids[i], pred, out);
            return out;
        }

        function buttonsFor(kind: string): var {
            return (BarState.buttons[kind] ?? []).slice().sort((a, b) => {
                const sa = a.QsWindow.window?.screen?.name ?? "";
                const sb = b.QsWindow.window?.screen?.name ?? "";
                return sa.localeCompare(sb);
            });
        }

        function countMatches(panel, pred): int {
            if (!panel)
                return 0;
            return findAll(panel.frameItem, pred, []).length;
        }
    }

    IpcHandler {
        target: "lazy-test"

        function ready(): bool {
            return probe.buttonsFor("notifications").length >= 2
                && probe.buttonsFor("network").length >= 2
                && probe.buttonsFor("bluetooth").length >= 2
                && probe.buttonsFor("vpn").length >= 2
                && probe.buttonsFor("disks").length >= 2;
        }

        function resetCounters(): void {
            LazyCounters.reset();
        }

        function fillNotifs(n: int): void {
            Notifs.clearHistory();
            for (let i = 0; i < n; i++) {
                Notifs.archive({
                    summary: `Message ${i}`,
                    appName: "Test",
                    body: "Sample notification body text. ".repeat(3),
                    icon: "dialog-information",
                    timestamp: Date.now() - i * 1000
                }, false);
            }
        }

        function pushNotifs(n: int): void {
            for (let i = 0; i < n; i++) {
                Notifs.archive({
                    summary: `Pushed ${Date.now()}_${i}`,
                    appName: "Test",
                    body: "Arrived while panel closed. ".repeat(3),
                    icon: "dialog-information",
                    timestamp: Date.now()
                }, false);
            }
        }

        function clearNotifs(): void {
            Notifs.clearHistory();
        }

        function hoverButton(kind: string, screenIndex: int): void {
            const btn = probe.buttonsFor(kind)[screenIndex];
            probe.eventParent = btn.QsWindow.window.contentItem;
            const p = btn.mapToItem(probe.eventParent, btn.width / 2, btn.height / 2);
            events.mouseMove(probe.eventParent, p.x, p.y);
        }

        function unhoverBar(screenIndex: int): void {
            const btn = probe.buttonsFor("notifications")[screenIndex];
            probe.eventParent = btn.QsWindow.window.contentItem;
            events.mouseMove(probe.eventParent, 4, 4);
        }

        function clickButton(kind: string, screenIndex: int): void {
            const btn = probe.buttonsFor(kind)[screenIndex];
            probe.eventParent = btn.QsWindow.window.contentItem;
            const p = btn.mapToItem(probe.eventParent, btn.width / 2, btn.height / 2);
            events.mouseClick(probe.eventParent, p.x, p.y, Qt.LeftButton);
        }

        function previewPanel(kind: string, screenIndex: int): void {
            const btn = probe.buttonsFor(kind)[screenIndex];
            BarState.load(kind)?.preview(btn, btn.buttons);
        }

        function togglePanel(kind: string, screenIndex: int): void {
            const btn = probe.buttonsFor(kind)[screenIndex];
            btn?.toggle();
        }

        function closePanel(kind: string): void {
            const p = BarState.loaders[kind]?.item;
            if (p && p.visible)
                p.close();
        }

        function pressEscape(kind: string): void {
            const p = BarState.loaders[kind]?.item;
            if (!p)
                return;
            probe.eventParent = p.frameItem;
            p.frameItem.forceActiveFocus();
            events.keyClick(Qt.Key_Escape);
        }

        function tickTraffic(n: int): void {
            for (let i = 0; i < n; i++)
                Network.simulateTrafficTick();
        }

        function setWifiConnecting(connecting: bool): void {
            Network.wifi0.connected = !connecting;
            Network.wifi0.state = connecting ? 1 : 2;
        }

        function plugEncryptedDisk(plugged: bool): void {
            if (plugged) {
                const drv = { key: "usb1", device: "/dev/sdb", label: "USB Vault", isLoop: false, canPowerOff: true, ejectable: true };
                const vol = { path: "/dev/sdb1", driveKey: "usb1", uiLabel: "Encrypted Vol", size: 64000000000, fsType: "crypto_LUKS", isCrypto: true, cleartext: "/", backing: false, canUnlock: true, isFilesystem: false, mounted: false, mountPoint: "" };
                Disks.drives = [drv];
                Disks.volumes = [vol];
                Disks.pending = [vol];
            } else {
                Disks.pending = [];
                Disks.volumes = [];
                Disks.drives = [];
            }
        }

        function state(): string {
            const kinds = ["notifications", "network", "bluetooth", "vpn"];
            const loaders = {};
            for (const k of kinds) {
                const l = BarState.loaders[k];
                const p = l?.item ?? null;
                loaders[k] = {
                    active: l?.active ?? false,
                    visible: p?.visible ?? false,
                    previewing: p?.previewing ?? false,
                    pinned: p?.pinned ?? false,
                    screen: p?.screen?.name ?? "",
                    buttonScreen: p?.button?.QsWindow.window?.screen?.name ?? "",
                    buttonsCount: probe.buttonsFor(k).length
                };
            }
            const notifPanel = BarState.loaders.notifications?.item ?? null;
            const notifRows = notifPanel ? probe.findAll(notifPanel.frameItem, o => o.entry !== undefined && o.headerText !== undefined, []) : [];
            let seenRows = 0, unseenRows = 0;
            for (let i = 0; i < notifRows.length; i++) {
                const r = notifRows[i];
                const hdr = probe.findAll(r, o => o.text === r.headerText && o.color !== undefined, [])[0];
                if (r.entry.seen && hdr && hdr.color == Theme.panel.secondaryText)
                    seenRows++;
                else if (!r.entry.seen && hdr && hdr.color == Theme.panel.accent)
                    unseenRows++;
            }
            const netPanel = BarState.loaders.network?.item ?? null;
            const wifiCard = netPanel ? probe.findAll(netPanel.frameItem, o => o.portalRequested !== undefined && o.network !== undefined, [])[0] ?? null : null;
            const wifiCardIcon = wifiCard ? probe.findAll(wifiCard, o => o.sweepTop !== undefined && o.fillTop !== undefined, [])[0] ?? null : null;
            const bellIcons = probe.buttonsFor("notifications").map(b => b.icon);
            const openDisks = BarState.openList.find(p => p.title === "Removable devices") ?? null;
            return JSON.stringify({
                focusedOutput: Compositor.focusedOutput,
                historyLen: Notifs.history.length,
                unseen: Notifs.unseen,
                bellIcons: bellIcons,
                notifRows: notifRows.length,
                seenRows: seenRows,
                unseenRows: unseenRows,
                firstRowSeen: notifRows.length > 0 ? notifRows[0].entry.seen : null,
                wifiCardVisible: wifiCard ? wifiCard.visible : false,
                wifiIconWindowShown: wifiCardIcon ? wifiCardIcon.windowShown : false,
                wifiSweepTop: wifiCardIcon ? wifiCardIcon.sweepTop : -1,
                btScanning: Bluez.scanning,
                disksOpen: openDisks !== null && openDisks.visible,
                disksAutoOpened: openDisks?.autoOpened ?? false,
                disksPinned: openDisks?.pinned ?? false,
                disksScreen: openDisks?.screen?.name ?? "",
                counters: {
                    notifPanelsCreated: LazyCounters.notifPanelsCreated,
                    netPanelsCreated: LazyCounters.netPanelsCreated,
                    btPanelsCreated: LazyCounters.btPanelsCreated,
                    vpnPanelsCreated: LazyCounters.vpnPanelsCreated,
                    notifRowsCreated: LazyCounters.notifRowsCreated,
                    notifRowsDestroyed: LazyCounters.notifRowsDestroyed,
                    notifRowsLive: LazyCounters.notifRowsLive,
                    wiredCardsLive: LazyCounters.wiredCardsLive,
                    btDevicesLive: LazyCounters.btDevicesLive,
                    trafficLegendUpdates: LazyCounters.trafficLegendUpdates
                },
                loaders: loaders
            });
        }
    }
}
