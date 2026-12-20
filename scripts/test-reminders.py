#!/usr/bin/env python3
"""Service and UI tests for Thunderbird calendar reminders on isolated Sway benches."""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO / 'scripts') not in sys.path:
    sys.path.insert(0, str(REPO / 'scripts'))
from tests.wayland_input import attach_virtual_devices, compile_keymap, disconnect_display, stop_proc_group, unmount_portal_doc

SERVICE_SHELL_QML = """import QtQuick
import Quickshell
import Quickshell.Io
import qs.config
import qs.services

ShellRoot {
    id: root
    readonly property var background: [Settings, Reminders]
    property int activeChangedCount: 0
    property int popupsChangedCount: 0
    property int lastErrorChangedCount: 0
    property int busyAllChangedCount: 0
    property int maxPopupCount: Reminders.popups.length

    Connections {
        target: Reminders
        function onActiveChanged() { root.activeChangedCount++; }
        function onPopupsChanged() {
            root.popupsChangedCount++;
            if (Reminders.popups.length > root.maxPopupCount)
                root.maxPopupCount = Reminders.popups.length;
        }
        function onLastErrorChanged() { root.lastErrorChangedCount++; }
        function onBusyAllChanged() { root.busyAllChangedCount++; }
    }

    IpcHandler {
        target: "reminder-test"

        function settingsSocket(): string {
            return Settings.remindersSocket;
        }

        function serviceState(): string {
            return JSON.stringify({
                socketPath: Reminders.socketPath,
                connected: Reminders.connected,
                active: Reminders.active,
                popups: Reminders.popups,
                defaultSnoozeMinutes: Reminders.defaultSnoozeMinutes,
                maxSnoozeMonths: Reminders.maxSnoozeMonths,
                lastError: Reminders.lastError,
                busyAll: Reminders.busyAll,
                bulkQueueLength: Reminders._bulkQueue.length,
                inFlightCount: Reminders._inFlight.size,
                backoffIndex: Reminders._backoffIndex,
                reconnectInterval: Reminders.testReconnectInterval,
                reconnectRunning: Reminders.testReconnectRunning,
                actionTimeoutRunning: Reminders.testActionTimeoutRunning,
                activeChangedCount: root.activeChangedCount,
                popupsChangedCount: root.popupsChangedCount,
                lastErrorChangedCount: root.lastErrorChangedCount,
                busyAllChangedCount: root.busyAllChangedCount,
                maxPopupCount: root.maxPopupCount
            });
        }

        function resetCounters(): void {
            root.activeChangedCount = 0;
            root.popupsChangedCount = 0;
            root.lastErrorChangedCount = 0;
            root.busyAllChangedCount = 0;
            root.maxPopupCount = Reminders.popups.length;
        }

        function setActionTimeout(ms: int): void {
            Reminders.actionTimeoutMs = ms;
        }

        function setSocketOverride(path: string): void {
            Reminders.testSocketOverride = path;
        }

        function isPending(key: string): bool {
            return Reminders.isPending(key);
        }

        function dismiss(key: string): void {
            Reminders.dismiss(key);
        }

        function snooze(key: string, minutes: int): void {
            Reminders.snooze(key, minutes);
        }

        function dismissAllCsv(keysCsv: string): void {
            Reminders.dismissAll(keysCsv === "" ? [] : keysCsv.split(","));
        }

        function dismissAllOmitted(): void {
            Reminders.dismissAll(undefined);
        }

        function snoozeAllCsv(minutes: int, keysCsv: string): void {
            Reminders.snoozeAll(minutes, keysCsv === "" ? [] : keysCsv.split(","));
        }

        function snoozeAllOmitted(minutes: int): void {
            Reminders.snoozeAll(minutes, undefined);
        }

        function open(key: string): void {
            Reminders.open(key);
        }

        function openUrl(url: string): void {
            Reminders.openUrl(url);
        }

        function tuck(key: string): void {
            Reminders.tuck(key);
        }

        function tuckAll(): void {
            Reminders.tuckAll();
        }

        function clearError(): void {
            Reminders.clearError();
        }
    }
}
"""

UI_SHELL_QML = """import QtQuick
import QtTest
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.config
import qs.services
import qs.modules.bar
import qs.modules.controls
import qs.modules.notifications

ShellRoot {
    readonly property var background: [Settings, Reminders, Notifs]

    PanelWindow {
        id: bar
        anchors { top: true; left: true; right: true }
        implicitHeight: Theme.bar.exclusiveZone
        exclusiveZone: height

        TrayButton {
            id: bellButton
            x: 600
            y: 10
            icon: Notifs.doNotDisturb ? "notification-disabled"
                : (Notifs.unseen || Reminders.active.length > 0) ? "notification-active" : "notification-inactive"
            panel: panel
            panelButtons: Qt.LeftButton
            onOtherPressed: Notifs.setDoNotDisturb(!Notifs.doNotDisturb)
        }
    }

    NotificationPopups {
        id: popups
    }

    NotificationsPanel {
        id: panel
    }

    PanelWindow {
        id: hiddenWin
        visible: false
        implicitWidth: 200
        implicitHeight: 200
        RemindersList {
            id: hiddenList
            items: Reminders.active
        }
    }

    TestCase {
        id: events
        parent: popups.contentItem
        when: false
    }

    function isVisible(node: var, stopAt: var): bool {
        for (let cur = node; cur; cur = cur.parent) {
            if (cur.visible === false)
                return false;
            if (cur === stopAt)
                break;
        }
        return true;
    }

    function walk(node: var, stopAt: var, pred: var, out: var): void {
        if (!node)
            return;
        if (pred(node))
            out.push(node);
        const kids = node.children || [];
        for (let i = 0; i < kids.length; i++)
            walk(kids[i], stopAt, pred, out);
    }

    function findVisible(rootItem: var, pred: var): var {
        const out = [];
        walk(rootItem, rootItem, n => isVisible(n, rootItem) && pred(n), out);
        return out;
    }

    function typeName(n: var): string {
        return String(n);
    }

    function findRemindersList(rootItem: var): var {
        return findVisible(rootItem, n => typeName(n).startsWith("RemindersList"))[0] ?? null;
    }

    function findAnyRemindersList(rootItem: var): var {
        const out = [];
        walk(rootItem, rootItem, n => typeName(n).startsWith("RemindersList"), out);
        return out[0] ?? null;
    }

    function findReminderPopup(): var {
        return findVisible(popups.contentItem, n => n.border !== undefined && n.border.color == Theme.notification.frameCritical)[0] ?? null;
    }

    function findButtons(rootItem: var, label: string): var {
        return findVisible(rootItem, n => typeName(n).startsWith("PanelButton") && n.text === label);
    }

    function findTexts(rootItem: var): var {
        return findVisible(rootItem, n => (n instanceof Text) && !(n.parent instanceof PanelButton));
    }

    function findField(rootItem: var): var {
        return findVisible(rootItem, n => typeName(n).startsWith("PanelField"))[0] ?? null;
    }

    function findListFlick(rootItem: var): var {
        const rl = findRemindersList(rootItem);
        if (!rl)
            return null;
        return findVisible(rl, n => n.contentY !== undefined && n.boundsBehavior !== undefined)[0] ?? null;
    }

    function findNotifsFlick(): var {
        const rl = findRemindersList(popups.contentItem);
        return findVisible(popups.contentItem, n => n.contentY !== undefined && n.boundsBehavior !== undefined && (!rl || !isInside(n, rl)))[0] ?? null;
    }

    function findNotifCards(): var {
        return findVisible(popups.contentItem, n => typeName(n).startsWith("NotificationCard"));
    }

    function findCloseButton(rootItem: var): var {
        return findVisible(rootItem, n => typeName(n).startsWith("GlyphButton") && n.glyph === Theme.icon.close)[0] ?? null;
    }

    function countTree(node: var): var {
        const seen = new Set();
        let items = 0, objects = 0, snoozePickers = 0, remindersLists = 0, activeLoaders = 0;
        function visit(n) {
            if (!n || seen.has(n)) return;
            seen.add(n);
            objects++;
            const s = String(n);
            if (n instanceof Item) items++;
            if (s.startsWith("SnoozePicker")) snoozePickers++;
            if (s.startsWith("RemindersList")) remindersLists++;
            if (s.startsWith("QQuickLoader") && n.active) activeLoaders++;
            if (n.children) {
                for (let i = 0; i < n.children.length; i++) visit(n.children[i]);
            }
            if (n.data) {
                for (let i = 0; i < n.data.length; i++) visit(n.data[i]);
            }
            if (n.resources) {
                for (let i = 0; i < n.resources.length; i++) visit(n.resources[i]);
            }
        }
        visit(node);
        return { items, objects, snoozePickers, remindersLists, activeLoaders };
    }

    function findClockTimer(rl: var): var {
        if (!rl || !rl.resources)
            return null;
        for (let i = 0; i < rl.resources.length; i++) {
            const r = rl.resources[i];
            if (r && r.interval === 30000 && r.repeat === true && typeof r.running === "boolean")
                return r;
        }
        return null;
    }

    function isInside(child: var, ancestor: var): bool {
        for (let a = child; a; a = a.parent) {
            if (a === ancestor)
                return true;
        }
        return false;
    }

    function surfaceRoot(which: string): var {
        return which === "panel" ? panel.frameItem : popups.contentItem;
    }

    function kbMode(): string {
        const k = popups.WlrLayershell.keyboardFocus;
        if (k === WlrKeyboardFocus.OnDemand)
            return "OnDemand";
        if (k === WlrKeyboardFocus.Exclusive)
            return "Exclusive";
        return "None";
    }

    IpcHandler {
        target: "reminder-test"

        function setLocked(on: bool): void {
            Session.lockActive = on;
        }

        function setDnd(on: bool): void {
            Notifs.setDoNotDisturb(on);
        }

        function setMedia(on: bool): void {
            Media.player = on ? {
                trackTitle: "Example track",
                trackArtist: "Artist",
                trackAlbum: "Album",
                isPlaying: false,
                canGoPrevious: false,
                canTogglePlaying: false,
                canGoNext: false,
                canSeek: false,
                position: 0
            } : null;
        }

        function fillHistory(n: int): void {
            Notifs.clearHistory();
            for (let i = 0; i < n; i++) {
                Notifs.archive({
                    summary: "Message " + i,
                    appName: "Test",
                    body: "A notification body line to measure scroll height.",
                    icon: "dialog-information",
                    timestamp: Date.now()
                }, false);
            }
        }

        function clearHistory(): void {
            Notifs.clearHistory();
        }

        function openPanel(): void {
            if (!panel.visible)
                panel.toggle(bellButton, Qt.LeftButton);
        }

        function closePanel(): void {
            panel.close();
        }

        function tuck(key: string): void {
            Reminders.tuck(key);
        }

        function clickButton(which: string, label: string, idx: int): bool {
            const rootItem = surfaceRoot(which);
            const btns = findButtons(rootItem, label);
            if (idx < 0 || idx >= btns.length)
                return false;
            events.parent = rootItem;
            events.mouseClick(btns[idx]);
            return true;
        }

        function clickClosePopup(): bool {
            const btn = findCloseButton(popups.contentItem);
            if (!btn)
                return false;
            events.parent = popups.contentItem;
            events.mouseClick(btn);
            return true;
        }

        function clickLocation(which: string, substring: string): bool {
            const rootItem = surfaceRoot(which);
            const items = findTexts(rootItem).filter(t => t.text.indexOf(substring) !== -1);
            if (items.length === 0)
                return false;
            events.parent = rootItem;
            events.mouseClick(items[0]);
            return true;
        }

        function setCustomAmount(which: string, val: string): bool {
            const rootItem = surfaceRoot(which);
            const field = findField(rootItem);
            if (!field)
                return false;
            field.text = val;
            return true;
        }

        function pressEscapeInField(which: string): bool {
            const rootItem = surfaceRoot(which);
            const field = findField(rootItem);
            if (!field)
                return false;
            events.parent = rootItem;
            field.focusInput();
            events.keyClick(Qt.Key_Escape);
            return true;
        }

        function pressEscape(which: string): void {
            events.parent = surfaceRoot(which);
            events.keyClick(Qt.Key_Escape);
        }

        function focusButton(which: string, label: string, idx: int): bool {
            const btns = findButtons(surfaceRoot(which), label);
            if (idx < 0 || idx >= btns.length)
                return false;
            btns[idx].forceActiveFocus();
            return true;
        }

        function dropPanelFocus(): void {
            panel.contentItem.forceActiveFocus();
        }

        function pressReturnInField(which: string): bool {
            const rootItem = surfaceRoot(which);
            const field = findField(rootItem);
            if (!field)
                return false;
            events.parent = rootItem;
            field.focusInput();
            events.keyClick(Qt.Key_Return);
            return true;
        }

        function typeInField(which: string, text: string): bool {
            const rootItem = surfaceRoot(which);
            const field = findField(rootItem);
            if (!field)
                return false;
            events.parent = rootItem;
            field.focusInput();
            field.text = "";
            for (let i = 0; i < text.length; i++)
                events.keyClick(text[i]);
            return true;
        }

        function scrollRemindersList(which: string, y: real): bool {
            const flick = findListFlick(surfaceRoot(which));
            if (!flick)
                return false;
            flick.contentY = y;
            return true;
        }

        function scrollNotifs(y: real): bool {
            const flick = findNotifsFlick();
            if (!flick)
                return false;
            flick.contentY = y;
            return true;
        }

        function wheelNotifs(): bool {
            const flick = findNotifsFlick();
            if (!flick)
                return false;
            events.parent = popups.contentItem;
            const cx = flick.width / 2;
            const cy = flick.height / 2;
            events.mouseWheel(flick, cx, cy, 0, -120);
            return true;
        }

        function middleClickNotifCard(summary: string): bool {
            const flick = findNotifsFlick();
            const card = findNotifCards().find(c => c.entry && c.entry.summary === summary);
            if (!flick || !card)
                return false;
            const p = card.mapToItem(flick, card.width / 2, card.height / 2);
            if (p.y < 0 || p.y > flick.height)
                return false;
            const winP = card.mapToItem(popups.contentItem, card.width / 2, card.height / 2);
            events.parent = popups.contentItem;
            events.mouseClick(popups.contentItem, winP.x, winP.y, Qt.MiddleButton);
            return true;
        }

        function closeAllNotifs(): void {
            Notifs.closeAll();
        }

        function rightClickPopup(): bool {
            const rp = findReminderPopup();
            if (!rp)
                return false;
            events.parent = popups.contentItem;
            events.mouseClick(rp, 20, 20, Qt.RightButton);
            return true;
        }

        function middleClickPopup(): bool {
            const rp = findReminderPopup();
            if (!rp)
                return false;
            events.parent = popups.contentItem;
            events.mouseClick(rp, 20, 20, Qt.MiddleButton);
            return true;
        }

        function shot(which: string, path: string): bool {
            const target = which === "panel" ? panel.frameItem : findReminderPopup();
            if (!target)
                return false;
            target.grabToImage(r => r.saveToFile(path));
            return true;
        }

        function uiState(): string {
            const popupList = findRemindersList(popups.contentItem);
            const panelList = findRemindersList(panel.frameItem);
            const anyPanelList = findAnyRemindersList(panel.frameItem);
            const popupListFlick = findListFlick(popups.contentItem);
            const panelListFlick = findListFlick(panel.frameItem);
            const notifsFlick = findNotifsFlick();
            const notifsCards = notifsFlick ? findNotifCards().map(c => {
                const pos = c.mapToItem(notifsFlick, 0, 0);
                return {
                    summary: c.entry ? c.entry.summary : "",
                    yInFlick: pos.y,
                    height: c.height,
                    bottomInFlick: pos.y + c.height
                };
            }) : [];
            const notifsSb = notifsFlick ? findVisible(notifsFlick, n => typeName(n).indexOf("ScrollBar") !== -1)[0] ?? null : null;
            const rectInPopups = item => {
                if (!item)
                    return null;
                const pos = item.mapToItem(popups.contentItem, 0, 0);
                return { y: pos.y, bottom: pos.y + item.height, height: item.height };
            };
            const popupField = findField(popups.contentItem);
            const panelField = findField(panel.frameItem);
            const mapText = t => {
                const ma = t.children.length > 0 && t.children[0].cursorShape !== undefined ? t.children[0] : null;
                return {
                    text: t.text,
                    plain: t.textFormat === Text.PlainText,
                    color: String(t.color),
                    clickable: ma ? (ma.enabled && ma.cursorShape === Qt.PointingHandCursor) : false,
                    maxLines: t.maximumLineCount,
                    wrapMode: t.wrapMode
                };
            };
            const popupTexts = findTexts(popups.contentItem).map(mapText);
            const panelTexts = panel.visible ? findTexts(panel.frameItem).map(mapText) : [];
            const popupButtons = findVisible(popups.contentItem, n => typeName(n).startsWith("PanelButton")).map(b => ({
                text: b.text,
                enabled: b.enabled,
                checked: b.checked
            }));
            const panelButtons = panel.visible ? findVisible(panel.frameItem, n => typeName(n).startsWith("PanelButton")).map(b => ({
                text: b.text,
                enabled: b.enabled,
                checked: b.checked
            })) : [];
            const scroller = panel.frameItem ? panel.frameItem.children[0] : null;
            const historyFlick = panel.testList ?? null;
            const popupRect = findReminderPopup();
            const popupTimer = findClockTimer(popupList);
            const panelTimer = findClockTimer(panelList);
            const hiddenTimer = findClockTimer(hiddenList);
            const panelFocused = panel.frameItem ? panel.frameItem.focusedItem : null;
            return JSON.stringify({
                screenHeight: bar.screen ? bar.screen.height : 0,
                exclusiveZone: Theme.bar.exclusiveZone,
                wrapModeWrap: Text.Wrap,
                bellIcon: bellButton.icon,
                dnd: Notifs.doNotDisturb,
                notifsPopups: Notifs.popups.length,
                notifsHistory: Notifs.history.length,
                popupsVisible: popups.visible,
                popupsWindowWidth: popups.width,
                popupsImplicitWidth: popups.implicitWidth,
                popupsWindowHeight: popups.height,
                popupsImplicitHeight: popups.implicitHeight,
                cardWidth: Theme.notification.width + 3 * Theme.notification.border,
                scrollbarWidth: Theme.notificationCentre.scrollbarWidth,
                reminderPopupVisible: popupRect !== null,
                reminderPopupHeight: popupRect ? popupRect.height : 0,
                reminderPopupY: popupRect ? popupRect.y : 0,
                notifsFlick: notifsFlick ? {
                    y: notifsFlick.mapToItem(popups.contentItem, 0, 0).y,
                    width: notifsFlick.width,
                    height: notifsFlick.height,
                    contentY: notifsFlick.contentY,
                    contentHeight: notifsFlick.contentHeight,
                    originY: notifsFlick.originY,
                    interactive: notifsFlick.interactive,
                    scrollbarVisible: notifsSb !== null
                } : null,
                notifCards: notifsCards,
                priorityRects: {
                    closeBtn: rectInPopups(findCloseButton(popups.contentItem)),
                    snoozeAll: rectInPopups(findButtons(popups.contentItem, "Snooze all")[0] ?? null),
                    dismissAll: rectInPopups(findButtons(popups.contentItem, "Dismiss all")[0] ?? null),
                    preset15m: rectInPopups(findButtons(popups.contentItem, "15m")[0] ?? null),
                    okBtn: rectInPopups(findButtons(popups.contentItem, "OK")[0] ?? null),
                    field: rectInPopups(popupField),
                    firstSnooze: rectInPopups(findButtons(popups.contentItem, "Snooze")[0] ?? null),
                    firstDismiss: rectInPopups(findButtons(popups.contentItem, "Dismiss")[0] ?? null)
                },
                keyboardFocus: kbMode(),
                popupCounts: countTree(popups.contentItem),
                panelCounts: countTree(panel.frameItem),
                popupClockRunning: popupTimer ? popupTimer.running : null,
                panelClockRunning: panelTimer ? panelTimer.running : null,
                hiddenClockRunning: hiddenTimer ? hiddenTimer.running : null,
                popupOpenPicker: popupList ? popupList.openPicker : "",
                popupBulkPickerOpen: popupList ? popupList.bulkPickerOpen : false,
                popupExpanded: popupList ? popupList.expanded : false,
                popupItemCount: popupList ? popupList.items.length : 0,
                popupEditing: popupList ? popupList.editing : false,
                popupFieldError: popupField ? popupField.error : false,
                popupFieldText: popupField ? popupField.text : "",
                popupFieldFocus: popupField ? popupField.inputItem.focus : false,
                popupFieldActiveFocus: popupField ? popupField.inputItem.activeFocus : false,
                popupTexts: popupTexts,
                popupButtons: popupButtons,
                panelVisible: panel.visible,
                panelHoldOpen: panel.holdOpen,
                panelCardVisible: panelList !== null,
                panelOpenPicker: anyPanelList ? anyPanelList.openPicker : "",
                panelBulkPickerOpen: anyPanelList ? anyPanelList.bulkPickerOpen : false,
                panelExpanded: anyPanelList ? anyPanelList.expanded : false,
                panelFocusedInside: isInside(panelFocused, panel.frameItem),
                panelFocusedIsFrame: panelFocused === panel.frameItem,
                panelFocusedType: panelFocused ? String(panelFocused) : "",
                panelKeyboardActive: panel.keyboardActive,
                panelFieldFocus: panelField ? panelField.inputItem.focus : false,
                panelFieldActiveFocus: panelField ? panelField.inputItem.activeFocus : false,
                panelItemCount: panelList ? panelList.items.length : 0,
                panelListWidth: panelList ? panelList.width : 0,
                panelPickerWidth: (function() {
                    const p = findVisible(panel.frameItem, n => typeName(n).startsWith("SnoozePicker"))[0] ?? null;
                    return p ? p.width : 0;
                })(),
                panelFieldError: panelField ? panelField.error : false,
                panelTexts: panelTexts,
                panelButtons: panelButtons,
                panelListFlick: panelListFlick ? {
                    contentY: panelListFlick.contentY,
                    contentHeight: panelListFlick.contentHeight,
                    height: panelListFlick.height,
                    originY: panelListFlick.originY
                } : null,
                popupListFlick: popupListFlick ? {
                    contentY: popupListFlick.contentY,
                    contentHeight: popupListFlick.contentHeight,
                    height: popupListFlick.height,
                    originY: popupListFlick.originY
                } : null,
                accentColor: String(Theme.panel.accent),
                secondaryTextColor: String(Theme.panel.secondaryText),
                activeLocationUrls: Reminders.active.map(r => ({ key: r.key, locationUrl: r.locationUrl })),
                historyHeight: historyFlick ? historyFlick.height : 0,
                maxListHeight: Theme.panel.maxListHeight,
                outerContentHeight: scroller ? scroller.contentHeight : 0,
                outerHeight: scroller ? scroller.height : 0,
                remindersCount: Reminders.active.length,
                remindersPopupCount: Reminders.popups.length,
                lastError: Reminders.lastError
            });
        }
    }
}
"""


class FakeReminderServer:
    """Thread-safe fake mcp-thunderbird Unix socket server."""

    def __init__(self, sock_path: Path, mode: str = 'v012'):
        self.sock_path = sock_path
        self.mode = mode
        self._lock = threading.Lock()
        self._stop = False
        self._srv = None
        self._accept_thread = None
        self.connections = 0
        self.subscriptions = 0
        self.disconnects = 0
        self.frames = []
        self._current_conn = None
        self.auto_reply = False
        self.immediate_snapshot = None

    def start(self) -> None:
        if self.sock_path.exists():
            self.sock_path.unlink()
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(str(self.sock_path))
        os.chmod(self.sock_path, 0o600)
        self._srv.listen(8)
        self._srv.settimeout(0.2)
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def stop(self) -> None:
        self._stop = True
        self.close_client()
        if self._srv is not None:
            try:
                self._srv.close()
            except OSError:
                pass
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2)
        if self.sock_path.exists():
            try:
                self.sock_path.unlink()
            except OSError:
                pass

    def set_mode(self, mode: str) -> None:
        with self._lock:
            self.mode = mode

    def close_client(self) -> None:
        with self._lock:
            conn = self._current_conn
            self._current_conn = None
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass

    def push_raw(self, raw: bytes) -> None:
        with self._lock:
            conn = self._current_conn
        if conn is None:
            raise AssertionError('No active subscriber connection')
        conn.sendall(raw)

    def push_json(self, obj: dict) -> None:
        self.push_raw(json.dumps(obj).encode('utf-8') + b'\n')

    def _accept_loop(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self.connections += 1
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(0.2)
        buf = bytearray()
        subscribed = False
        try:
            while not self._stop:
                while b'\n' in buf:
                    nl = buf.index(b'\n')
                    line = bytes(buf[:nl])
                    del buf[:nl + 1]
                    if not line:
                        continue
                    msg = json.loads(line.decode('utf-8'))
                    with self._lock:
                        self.frames.append(msg)
                        mode = self.mode
                    if not subscribed and msg.get('op') == 'subscribeReminders':
                        if mode == 'legacy':
                            conn.sendall(
                                b'{"ok":false,"bridge":true,"error":"unexpected request (unknown or malformed)"}\n'
                            )
                            return
                        if mode == 'drop':
                            return
                        with self._lock:
                            imm = self.immediate_snapshot
                        if imm is not None:
                            conn.sendall(json.dumps(imm).encode('utf-8') + b'\n')
                        subscribed = True
                        with self._lock:
                            if self._current_conn is not None and self._current_conn is not conn:
                                try:
                                    self._current_conn.close()
                                except OSError:
                                    pass
                            self._current_conn = conn
                            self.subscriptions += 1
                    elif subscribed and self.auto_reply and 'id' in msg:
                        reply = {'kind': 'reply', 'id': msg['id'], 'ok': True}
                        conn.sendall(json.dumps(reply).encode('utf-8') + b'\n')
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
        finally:
            with self._lock:
                if self._current_conn is conn:
                    self._current_conn = None
                if subscribed:
                    self.disconnects += 1
            try:
                conn.close()
            except OSError:
                pass


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=10, **kwargs).strip()


def wait_for(predicate, description='condition', timeout=15):
    deadline = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except (subprocess.SubprocessError, ValueError, AssertionError) as exc:
            last_err = exc
        time.sleep(0.08)
    raise AssertionError(f'Timed out waiting for {description}' + (f': {last_err}' if last_err else ''))


def copy_repo(dest: Path) -> None:
    shutil.copytree(
        REPO,
        dest,
        ignore=shutil.ignore_patterns('.git', '.shots', '.agents', '.codex', '.aws', '.superpowers', '__pycache__', 'qs-grub-horizon-kit.zip'),
    )


def stub_services(root: Path) -> None:
    (root / 'services/Session.qml').write_text(
        'pragma Singleton\nimport QtQuick\n'
        'QtObject { property bool lockActive: false; property bool locked: false; signal lockRequested() }\n'
    )
    shutil.copy2(REPO / 'scripts/tests/services/Media.qml', root / 'services/Media.qml')


def start_bench(work: Path, width: int = 1280, height: int = 800):
    runtime = work / 'r'
    runtime.mkdir(mode=0o700, exist_ok=True)
    bindir = work / 'bin'
    bindir.mkdir(exist_ok=True)
    for name in ('nordvpn', 'systemctl', 'brightnessctl', 'notify-send', 'agy', 'codex', 'claude', 'grok'):
        p = bindir / name
        p.write_text('#!/bin/sh\nexit 1\n')
        p.chmod(0o755)
    xdg_log = work / 'xdg-open.jsonl'
    xdg_stub = bindir / 'xdg-open'
    xdg_stub.write_text(
        '#!/usr/bin/python3\n'
        'import json, os, sys\n'
        'with open(os.environ["QS_TEST_XDG_OPEN_LOG"], "a") as f:\n'
        '    f.write(json.dumps({"argv": sys.argv[1:]}) + "\\n")\n'
    )
    xdg_stub.chmod(0o755)

    env = dict(
        os.environ,
        XDG_RUNTIME_DIR=str(runtime),
        XDG_STATE_HOME=str(work / 'state'),
        XDG_CACHE_HOME=str(work / 'cache'),
        WLR_BACKENDS='headless',
        WLR_RENDERER='pixman',
        WLR_LIBINPUT_NO_DEVICES='1',
        QS_TEST='1',
        GIO_USE_VFS='local',
        GVFS_DISABLE_FUSE='1',
        QS_TEST_XDG_OPEN_LOG=str(xdg_log),
        PATH=str(bindir) + ':' + os.environ['PATH'],
        NO_COLOR='1',
        NO_AT_BRIDGE='1',
    )
    for key in (
        'SWAYSOCK',
        'I3SOCK',
        'HYPRLAND_INSTANCE_SIGNATURE',
        'WAYLAND_DISPLAY',
        'DISPLAY',
        'QS_IDLE_SOCKET',
        'QS_LOCK_STATE',
        'QS_REMINDERS_SOCKET',
    ):
        env.pop(key, None)

    config = work / 'sway.conf'
    config.write_text(f'xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode {width}x{height}\n')
    with (work / 'sway.log').open('w') as sway_log:
        sway = subprocess.Popen(
            ['sway', '-c', str(config)],
            env=env,
            stdout=sway_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        sock = runtime / f'sway-ipc.{os.getuid()}.{sway.pid}.sock'
        wait_for(sock.exists, 'isolated Sway socket')
        env.update(SWAYSOCK=str(sock), I3SOCK=str(sock))
        run('swaymsg', 'exec', f'echo $WAYLAND_DISPLAY > {work}/wayland', env=env)
        wait_for(lambda: (work / 'wayland').exists() and (work / 'wayland').read_text().strip(), 'Wayland display')
        env.update(WAYLAND_DISPLAY=(work / 'wayland').read_text().strip(), QT_QPA_PLATFORM='wayland')
    except BaseException:
        stop_proc_group(sway)
        raise
    return sway, env, runtime, xdg_log


def start_qs(root: Path, env: dict, log_path: Path, expected_target: str = 'reminder-test'):
    bus_file = log_path.parent / f'{log_path.stem}.bus'
    with log_path.open('w') as qs_log:
        bus_proc = subprocess.Popen(
            ['dbus-run-session', '--', 'sh', '-c', 'printf "%s" "$DBUS_SESSION_BUS_ADDRESS" > "$1"; exec qs -p "$2"', 'sh', str(bus_file), str(root)],
            env=env,
            stdout=qs_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        pid = wait_for(lambda: run('pgrep', '-P', str(bus_proc.pid), 'qs'), 'qs child pid')
        wait_for(lambda: f'target {expected_target}' in run('qs', 'ipc', '--pid', pid, 'show', env=env), f'{expected_target} IPC')
        wait_for(lambda: 'target reminders' in run('qs', 'ipc', '--pid', pid, 'show', env=env), 'reminders IPC')
        wait_for(lambda: bus_file.exists() and bus_file.read_text().strip(), 'private D-Bus address')
        env['DBUS_SESSION_BUS_ADDRESS'] = bus_file.read_text().strip()
        if env['DBUS_SESSION_BUS_ADDRESS'] == os.environ.get('DBUS_SESSION_BUS_ADDRESS'):
            raise RuntimeError('Refusing to use inherited session D-Bus')
    except BaseException:
        stop_proc_group(bus_proc)
        raise
    return bus_proc, pid


def attach_virtual_keyboard(work: Path, runtime: Path, env: dict, keymap: bytes | None = None):
    """Attach a virtual Wayland keyboard so headless Sway emits wl_keyboard.enter (Window.active)."""
    return attach_virtual_devices(work, runtime / env['WAYLAND_DISPLAY'], with_pointer=False, keymap=keymap)


def make_reminder(
    key,
    title='Point projet',
    can_snooze=True,
    location='Room 101',
    location_url='',
    calendar=0,
    start_offset_min=15,
    duration_min=30,
    all_day=False,
    is_todo=False,
):
    now_s = time.time()
    start_dt = time.gmtime(now_s + start_offset_min * 60)
    end_dt = time.gmtime(now_s + (start_offset_min + duration_min) * 60)
    if all_day:
        l_start = time.strftime('%Y-%m-%d', time.localtime(now_s + start_offset_min * 60))
        l_end = time.strftime('%Y-%m-%d', time.localtime(now_s + (start_offset_min + 1440) * 60))
    else:
        l_start = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', start_dt)
        l_end = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', end_dt)
    return {
        'key': key,
        'title': title,
        'start': l_start,
        'end': l_end,
        'alarmTime': time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(now_s)),
        'allDay': all_day,
        'isTodo': is_todo,
        'location': location,
        'locationUrl': location_url,
        'calendar': calendar,
        'calendarName': 'Work' if calendar == 0 else 'Personal',
        'canSnooze': can_snooze,
    }


def assert_clean_log(log_path: Path) -> None:
    log = re.sub(r'\x1b\[[0-9;]*m', '', log_path.read_text())
    bad = re.findall(r'^.*(?:WARN scene:|Unable to assign|ERROR|TypeError|ReferenceError|Failed to load|[Bb]inding loop).*$', log, re.M)
    assert not bad, f'Unexpected QML diagnostics in {log_path.name}:\n' + '\n'.join(bad)


def test_service_only(work: Path) -> None:
    sub = work / 'svc'
    sub.mkdir(exist_ok=True)
    root = sub / 'shell'
    copy_repo(root)
    (root / 'shell.qml').write_text(SERVICE_SHELL_QML)
    rem_qml = root / 'services/Reminders.qml'
    rem_text = rem_qml.read_text()
    rem_before = rem_text
    rem_text = rem_text.replace(
        '    property int actionTimeoutMs: 35000',
        '    property int actionTimeoutMs: 35000\n'
        '    property string testSocketOverride: ""\n'
        '    readonly property int testReconnectInterval: reconnect.interval\n'
        '    readonly property bool testReconnectRunning: reconnect.running\n'
        '    readonly property bool testActionTimeoutRunning: actionTimeoutTimer.running',
        1,
    )
    assert rem_text != rem_before, 'failed to inject Reminders.qml test properties'
    rem_before = rem_text
    rem_text = rem_text.replace(
        '        if (Quickshell.env("QS_TEST"))',
        '        if (testSocketOverride !== "")\n'
        '            return testSocketOverride === "__empty__" ? "" : testSocketOverride;\n'
        '        if (Quickshell.env("QS_TEST"))',
        1,
    )
    assert rem_text != rem_before, 'failed to inject Reminders.qml testSocketOverride hook'
    rem_qml.write_text(rem_text)
    hostname = Path('/proc/sys/kernel/hostname').read_text().strip()
    host_file = root / 'hosts' / f'{hostname}.json'
    host_cfg = json.loads(host_file.read_text()) if host_file.exists() else {}
    host_cfg['remindersSocket'] = 'mcp-thunderbird.sock'
    host_file.write_text(json.dumps(host_cfg, indent=2) + '\n')

    sway = None
    qs_proc = None
    decoy = None
    server = None
    server2 = None
    try:
        sway, base_env, runtime, xdg_log = start_bench(sub)

        # 1. QS_TEST=1 with QS_REMINDERS_SOCKET unset must NEVER touch $XDG_RUNTIME_DIR/mcp-thunderbird.sock.
        decoy = FakeReminderServer(runtime / 'mcp-thunderbird.sock', mode='v012')
        decoy.start()
        qs_proc, pid = start_qs(root, dict(base_env), sub / 'qs-decoy.log')
        got_sock = run('qs', 'ipc', '--pid', pid, 'call', 'reminder-test', 'settingsSocket', env=base_env)
        assert got_sock == 'mcp-thunderbird.sock', repr(got_sock)
        time.sleep(0.5)
        st = json.loads(run('qs', 'ipc', '--pid', pid, 'call', 'reminders', 'state', env=base_env))
        assert st == {'connected': False, 'count': 0, 'popupCount': 0, 'tuckedCount': 0, 'lastError': ''}, st
        assert decoy.connections == 0, f'Decoy socket received {decoy.connections} connections under QS_TEST=1'
        assert_clean_log(sub / 'qs-decoy.log')
        stop_proc_group(qs_proc)
        qs_proc = None
        decoy.stop()
        decoy = None

        # 2. Start BEFORE QS_REMINDERS_SOCKET exists, then bind socket -> auto-reconnect within 4s.
        sock_path = sub / 'reminders.sock'
        env = dict(base_env, QS_REMINDERS_SOCKET=str(sock_path))
        qs_proc, pid = start_qs(root, env, sub / 'qs.log')

        def ipc(method, *args):
            return run('qs', 'ipc', '--pid', pid, 'call', 'reminder-test', method, *map(str, args), env=env)

        def rem_ipc(method, *args):
            return run('qs', 'ipc', '--pid', pid, 'call', 'reminders', method, *map(str, args), env=env)

        def svc():
            return json.loads(ipc('serviceState'))

        def rstate():
            return json.loads(rem_ipc('state'))

        assert not svc()['connected']
        server = FakeReminderServer(sock_path, mode='v012')
        server.start()
        wait_for(lambda: server.subscriptions >= 1 and svc()['connected'], 'reconnect within 4s', timeout=4.5)
        assert server.frames[0] == {'op': 'subscribeReminders'}, server.frames

        # Snapshot -> count == 2, popupCount == 2.
        snap1 = {
            'kind': 'reminders',
            'defaultSnoozeMinutes': 10,
            'maxSnoozeMonths': 3,
            'reminders': [make_reminder('k1', 'First'), make_reminder('k2', 'Second', can_snooze=False)],
        }
        server.push_json(snap1)
        wait_for(lambda: rstate()['count'] == 2, 'initial snapshot')
        s = svc()
        assert s['defaultSnoozeMinutes'] == 10 and s['maxSnoozeMonths'] == 3, s
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 2, 'tuckedCount': 0, 'lastError': ''}

        # 3. Malformed JSON line & invalid snapshot shape -> ignored, count stays 2, no errors.
        server.push_raw(b'{not valid json\n')
        server.push_json({'kind': 'reminders', 'reminders': 'invalid'})
        time.sleep(0.2)
        assert rstate()['count'] == 2
        assert_clean_log(sub / 'qs.log')

        # 4. tuckAll() -> count 2, popupCount 0, tuckedCount 2, zero dismiss/snooze sent.
        frames_before = len(server.frames)
        rem_ipc('tuckAll')
        wait_for(lambda: rstate()['popupCount'] == 0, 'tuckAll')
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 0, 'tuckedCount': 2, 'lastError': ''}
        assert len(server.frames) == frames_before

        # Real hot-reload with IMMEDIATE snapshot on subscribeReminders (C-M4) -> old socket closes cleanly,
        # new generation waits for PersistentProperties.onLoaded before connecting, so popups NEVER flash.
        loaded_count = (sub / 'qs.log').read_text().count('Configuration Loaded')
        prev_subs = server.subscriptions
        prev_disc = server.disconnects
        with server._lock:
            server.immediate_snapshot = snap1
        qml = root / 'shell.qml'
        qml.write_text(qml.read_text() + '\n// reload\n')
        wait_for(lambda: (sub / 'qs.log').read_text().count('Configuration Loaded') > loaded_count, 'hot-reload')
        wait_for(lambda: 'target reminder-test' in run('qs', 'ipc', '--pid', pid, 'show', env=env), 'IPC after reload')
        wait_for(lambda: server.disconnects > prev_disc, 'old socket release on reload')
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect after reload', timeout=4.5)
        wait_for(lambda: rstate()['count'] == 2, 'immediate snapshot after reload')
        with server._lock:
            server.immediate_snapshot = None
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 0, 'tuckedCount': 2, 'lastError': ''}
        assert svc()['maxPopupCount'] == 0, f'tucked reminders flashed on hot-reload: {svc()}'

        # Hot-reload against immediate disconnect (mode=drop) -> tuckedKeys must NOT be wiped (C-M4).
        loaded_count = (sub / 'qs.log').read_text().count('Configuration Loaded')
        prev_conns = server.connections
        server.set_mode('drop')
        qml.write_text(qml.read_text() + '\n// reload-drop\n')
        wait_for(lambda: (sub / 'qs.log').read_text().count('Configuration Loaded') > loaded_count, 'hot-reload drop')
        wait_for(lambda: server.connections > prev_conns, 'drop connection attempt', timeout=4.5)
        wait_for(lambda: 'target reminder-test' in run('qs', 'ipc', '--pid', pid, 'show', env=env), 'IPC after reload drop')
        time.sleep(0.2)
        assert rstate()['tuckedCount'] == 2, f'tuckedCount wiped on early disconnect: {rstate()}'
        server.set_mode('v012')
        prev_subs = server.subscriptions
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect after drop', timeout=4.5)
        server.push_json(snap1)
        wait_for(lambda: rstate()['count'] == 2, 'snapshot after drop reconnect')
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 0, 'tuckedCount': 2, 'lastError': ''}

        # New key k3 -> popupCount == 1, tuckedCount == 2; dropping k1 -> single popupsChanged update & tuckedCount == 1 (C-M6).
        server.push_json({
            'kind': 'reminders',
            'defaultSnoozeMinutes': 10,
            'maxSnoozeMonths': 3,
            'reminders': [make_reminder('k1'), make_reminder('k2'), make_reminder('k3', 'Third')],
        })
        wait_for(lambda: rstate()['count'] == 3, 'k3 added')
        assert rstate() == {'connected': True, 'count': 3, 'popupCount': 1, 'tuckedCount': 2, 'lastError': ''}

        ipc('resetCounters')
        server.push_json({
            'kind': 'reminders',
            'defaultSnoozeMinutes': 10,
            'maxSnoozeMonths': 3,
            'reminders': [make_reminder('k2'), make_reminder('k3', 'Third')],
        })
        wait_for(lambda: rstate()['count'] == 2, 'k1 dropped')
        assert rstate() == {'connected': True, 'count': 2, 'popupCount': 1, 'tuckedCount': 1, 'lastError': ''}
        assert svc()['popupsChangedCount'] == 1, f'expected single popupsChanged when pruning tucked key: {svc()}'

        # 5. Action in flight when socket disconnects -> clears pending/active while preserving tuckedCount.
        frame_idx = len(server.frames)
        ipc('dismiss', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'dismiss sent')
        assert server.frames[frame_idx]['op'] == 'dismissReminder' and server.frames[frame_idx]['key'] == 'k2'
        assert ipc('isPending', 'k2') == 'true'
        assert ipc('isPending', 'k3') == 'false'
        assert not svc()['busyAll']

        # Also test legacy 0.11.0 bridge during disconnect -> reconnect -> no lastError and 0 warnings.
        server.set_mode('legacy')
        prev_conns = server.connections
        server.close_client()
        wait_for(lambda: not svc()['connected'] and rstate()['count'] == 0, 'state cleared on disconnect')
        assert ipc('isPending', 'k2') == 'false'
        assert rstate()['tuckedCount'] == 1, 'tuckedCount must survive disconnect'

        wait_for(lambda: server.connections > prev_conns, 'legacy 0.11.0 reconnect attempt', timeout=4.5)
        time.sleep(0.2)
        assert rstate()['lastError'] == ''
        assert not svc()['connected']
        assert_clean_log(sub / 'qs.log')

        # 5b. Backoff schedule [2000, 2000, 4000, ...] + reset only on valid kind === "reminders" frame + skip empty-state churn (C-H2).
        wait_for(lambda: svc()['reconnectRunning'] and svc()['backoffIndex'] == 2, '1st legacy disconnect scheduled 2nd 2000ms retry', timeout=3)
        assert svc()['reconnectInterval'] == 2000, svc()
        prev_conns = server.connections
        wait_for(lambda: server.connections > prev_conns, '2nd legacy reconnect attempt', timeout=4.5)
        wait_for(lambda: svc()['reconnectRunning'] and svc()['reconnectInterval'] == 4000, 'backoff escalated to 4000ms', timeout=3)
        assert svc()['backoffIndex'] == 3, svc()
        # Empty-state churn check: active/popups/lastError/busyAll stay empty on legacy disconnect.
        ipc('resetCounters')
        server.set_mode('v012')
        prev_subs = server.subscriptions
        # Switch path via override to reset backoff immediately (also tests C-M5 reset from backoff).
        server2_path = sub / 'reminders2.sock'
        server2 = FakeReminderServer(server2_path, mode='v012')
        server2.start()
        ipc('setSocketOverride', str(server2_path))
        wait_for(lambda: server2.subscriptions >= 1 and svc()['connected'], 'immediate switch to server2 from backoff', timeout=3)
        # Raw connected === true did not receive a snapshot yet; disconnect while empty should emit 0 active/popups/lastError/busyAll changes.
        assert svc()['backoffIndex'] == 0, svc()
        ipc('resetCounters')
        server2.close_client()
        wait_for(lambda: not svc()['connected'], 'server2 empty disconnect')
        churn = svc()
        assert churn['activeChangedCount'] == 0 and churn['popupsChangedCount'] == 0 and churn['lastErrorChangedCount'] == 0 and churn['busyAllChangedCount'] == 0, churn
        wait_for(lambda: server2.subscriptions >= 2 and svc()['connected'], 'server2 reconnected', timeout=4.5)
        assert svc()['backoffIndex'] == 1, 'raw connected without snapshot must not reset backoffIndex'
        server2.push_json({'kind': 'reminders', 'reminders': [make_reminder('k2'), make_reminder('s2', 'From server 2')]})
        wait_for(lambda: rstate()['count'] == 2, 'server2 snapshot')
        assert svc()['backoffIndex'] == 0, 'valid reminders snapshot must reset backoffIndex'

        # 5c. Switch between two active sockets (C-M5).
        prev_s2_disc = server2.disconnects
        prev_s1_subs = server.subscriptions
        ipc('setSocketOverride', '')
        wait_for(lambda: server2.disconnects > prev_s2_disc, 'server2 disconnected on path change', timeout=3)
        wait_for(lambda: server.subscriptions > prev_s1_subs and svc()['connected'], 'switched back to server1', timeout=3)
        server.push_json({'kind': 'reminders', 'reminders': [make_reminder('k2'), make_reminder('k3')]})
        wait_for(lambda: rstate()['count'] == 2, 'snapshot after switching back to server1')

        # 5d. Switch socketPath to "" while connected (__empty__) and back to a live path after onLoaded (R2-C-N6).
        prev_s1_disc = server.disconnects
        prev_s1_conns = server.connections
        ipc('setSocketOverride', '__empty__')
        wait_for(lambda: server.disconnects > prev_s1_disc and not svc()['connected'], 'disconnected on empty socketPath', timeout=3)
        st_empty = svc()
        assert st_empty['socketPath'] == '' and st_empty['reconnectRunning'] is False and len(st_empty['active']) == 0, st_empty
        time.sleep(0.2)
        assert server.connections == prev_s1_conns, 'empty socketPath must not reconnect'
        prev_s1_subs = server.subscriptions
        ipc('setSocketOverride', '')
        wait_for(lambda: server.subscriptions > prev_s1_subs and svc()['connected'], 'reconnected from empty socketPath', timeout=3)
        assert svc()['backoffIndex'] == 0, svc()
        server.push_json({'kind': 'reminders', 'reminders': [make_reminder('k2'), make_reminder('k3')]})
        wait_for(lambda: rstate()['count'] == 2, 'snapshot after reconnecting from empty socketPath')

        # 6. Error reply sets lastError; next snapshot clears lastError; snooze >= 1 passes through, < 1 blocked.
        frame_idx = len(server.frames)
        ipc('snooze', 'k2', '0')
        ipc('snooze', 'k2', '-5')
        time.sleep(0.15)
        assert len(server.frames) == frame_idx, 'snooze < 1 must not send'

        ipc('snooze', 'k2', '9999999')
        wait_for(lambda: len(server.frames) > frame_idx, 'snooze >= 1 sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeReminder' and req['key'] == 'k2' and req['minutes'] == 9999999
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': False, 'error': 'Too far'})
        wait_for(lambda: rstate()['lastError'] == 'Too far', 'lastError set from reply')
        assert ipc('isPending', 'k2') == 'false'

        server.push_json({'kind': 'reminders', 'reminders': [make_reminder('k2'), make_reminder('k3')]})
        wait_for(lambda: rstate()['lastError'] == '', 'next snapshot clears lastError')

        frame_idx = len(server.frames)
        ipc('dismiss', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'second dismiss sent')
        server.push_json({'kind': 'reply', 'id': server.frames[frame_idx]['id'], 'ok': False, 'error': 'Boom'})
        wait_for(lambda: rstate()['lastError'] == 'Boom', 'Boom error')
        ipc('clearError')
        assert rstate()['lastError'] == ''

        # 7. openUrl validation & snapshot locationUrl sanitization -> http/https opens xdg-open stub; javascript:/file: do NOT.
        ipc('openUrl', 'https://meet.example/abc')
        ipc('openUrl', 'javascript:alert(1)')
        ipc('openUrl', 'file:///etc/passwd')
        wait_for(lambda: xdg_log.exists() and len(xdg_log.read_text().splitlines()) >= 1, 'xdg-open invoked')
        time.sleep(0.2)
        opened_urls = [json.loads(line)['argv'] for line in xdg_log.read_text().splitlines()]
        assert opened_urls == [['https://meet.example/abc']], opened_urls

        server.push_json({
            'kind': 'reminders',
            'reminders': [
                make_reminder('k2', location='https://meet.example/ok', location_url='https://meet.example/ok'),
                make_reminder('k3', location='javascript:alert(1)', location_url='javascript:alert(1)'),
            ],
        })
        wait_for(lambda: any(r['key'] == 'k3' for r in svc()['active']), 'sanitization snapshot ingested')
        by_key = {r['key']: r for r in svc()['active']}
        assert by_key['k2']['locationUrl'] == 'https://meet.example/ok', by_key
        assert by_key['k3']['locationUrl'] == '', f'unsafe locationUrl not sanitized: {by_key["k3"]}'
        server.push_json({'kind': 'reminders', 'reminders': [make_reminder('k2'), make_reminder('k3')]})
        wait_for(lambda: all(r['locationUrl'] == '' for r in svc()['active']), 'restored clean snapshot')

        # 8. open(), tuck(key), dismissAll/snoozeAll with explicit vs empty vs omitted keys.
        frame_idx = len(server.frames)
        ipc('tuck', 'k3')
        wait_for(lambda: rstate()['popupCount'] == 0, 'tuck single key')
        assert rstate()['tuckedCount'] == 2
        assert len(server.frames) == frame_idx, 'tuck must not send socket frames'

        ipc('dismissAllCsv', '')
        ipc('snoozeAllCsv', '5', '')
        time.sleep(0.15)
        assert len(server.frames) == frame_idx, 'empty keys must send nothing'

        ipc('snoozeAllCsv', '15', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'snoozeAll sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeAllReminders' and req['minutes'] == 15 and req['keys'] == ['k2'], req
        assert svc()['busyAll'] and ipc('isPending', 'k2') == 'true'
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'snoozed': 1, 'minutes': 15})
        wait_for(lambda: not svc()['busyAll'], 'busyAll cleared')

        frame_idx = len(server.frames)
        ipc('dismissAllCsv', 'k2')
        wait_for(lambda: len(server.frames) > frame_idx, 'dismissAll explicit keys sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'dismissAllReminders' and req['keys'] == ['k2'], req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'dismissed': 1})
        wait_for(lambda: not svc()['busyAll'], 'dismissAll explicit reply cleared')

        frame_idx = len(server.frames)
        ipc('snoozeAllOmitted', '15')
        wait_for(lambda: len(server.frames) > frame_idx, 'snoozeAll omitted keys sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeAllReminders' and req['minutes'] == 15 and 'keys' not in req, req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'snoozed': 2, 'minutes': 15})
        wait_for(lambda: not svc()['busyAll'], 'snoozeAll omitted reply cleared')

        frame_idx = len(server.frames)
        ipc('dismissAllOmitted')
        wait_for(lambda: len(server.frames) > frame_idx, 'dismissAll omitted keys sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'dismissAllReminders' and 'keys' not in req, req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'dismissed': 2})
        wait_for(lambda: not svc()['busyAll'], 'dismissAll reply cleared')

        frame_idx = len(server.frames)
        ipc('open', 'k3')
        wait_for(lambda: len(server.frames) > frame_idx, 'openReminder sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'openReminder' and req['key'] == 'k3', req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'opened': True})
        wait_for(lambda: ipc('isPending', 'k3') == 'false', 'open reply cleared')

        # 8b. Snapshot dedupe (C-M6) & duplicate-key dedupe + prototype keys + "__all__" (C-M3).
        dedupe_snap = {'kind': 'reminders', 'reminders': [make_reminder('k2', 'Stable', start_offset_min=15), make_reminder('k3', 'Stable2', start_offset_min=20)]}
        server.push_json(dedupe_snap)
        wait_for(lambda: any(r['title'] == 'Stable' for r in svc()['active']), 'dedupe snap ingested')
        ipc('resetCounters')
        server.push_json(dedupe_snap)
        time.sleep(0.15)
        assert svc()['activeChangedCount'] == 0 and svc()['popupsChangedCount'] == 0, f'identical snapshot rebuilt state: {svc()}'

        # Prototype keys, "__all__", and duplicate key.
        proto_snap = {
            'kind': 'reminders',
            'reminders': [
                make_reminder('constructor', 'Ctor'),
                make_reminder('__proto__', 'Proto'),
                make_reminder('toString', 'ToStr'),
                make_reminder('__all__', 'LiteralAll'),
                make_reminder('constructor', 'CtorDuplicate'),
            ],
        }
        server.push_json(proto_snap)
        wait_for(lambda: rstate()['count'] == 4, '4 unique proto/all keys')
        assert [r['key'] for r in svc()['active']] == ['constructor', '__proto__', 'toString', '__all__'], svc()['active']
        assert all(ipc('isPending', k) == 'false' for k in ('constructor', '__proto__', 'toString', '__all__'))
        frame_idx = len(server.frames)
        ipc('dismiss', '__all__')
        wait_for(lambda: len(server.frames) > frame_idx, 'dismiss literal __all__')
        req_all = server.frames[frame_idx]
        assert ipc('isPending', '__all__') == 'true' and ipc('isPending', 'constructor') == 'false' and not svc()['busyAll'], svc()
        server.push_json({'kind': 'reply', 'id': req_all['id'], 'ok': True})
        wait_for(lambda: ipc('isPending', '__all__') == 'false', 'literal __all__ cleared')
        ipc('tuck', '__proto__')
        ipc('tuck', 'toString')
        ipc('tuck', 'constructor')
        wait_for(lambda: rstate()['tuckedCount'] == 3 and rstate()['popupCount'] == 1, 'proto keys tucked')

        # 8c. In-flight action timeout + unmatched/stale reply ignored (C-H3).
        ipc('setActionTimeout', '200')
        frame_idx = len(server.frames)
        ipc('dismiss', 'constructor')
        wait_for(lambda: len(server.frames) > frame_idx, 'timeout dismiss sent')
        stale_id = server.frames[frame_idx]['id']
        assert ipc('isPending', 'constructor') == 'true' and svc()['actionTimeoutRunning'] is True
        wait_for(lambda: ipc('isPending', 'constructor') == 'false', 'in-flight dismiss timed out', timeout=3)
        assert rstate()['lastError'] == 'Thunderbird did not answer in time', rstate()
        assert svc()['actionTimeoutRunning'] is False
        # Late/stale/non-integer/unknown replies must NOT overwrite lastError.
        server.push_json({'kind': 'reply', 'id': stale_id, 'ok': False, 'error': 'Stale error'})
        server.push_json({'kind': 'reply', 'id': '1', 'ok': False, 'error': 'String id'})
        server.push_json({'kind': 'reply', 'id': 999999, 'ok': False, 'error': 'Unknown id'})
        time.sleep(0.15)
        assert rstate()['lastError'] == 'Thunderbird did not answer in time', rstate()
        ipc('clearError')
        assert rstate()['lastError'] == ''
        server.push_json({'kind': 'reply', 'id': stale_id, 'ok': False, 'error': 'Stale after clear'})
        time.sleep(0.1)
        assert rstate()['lastError'] == ''
        # Bulk action timeout expires busyAll.
        frame_idx = len(server.frames)
        ipc('dismissAllCsv', 'constructor,__all__')
        wait_for(lambda: len(server.frames) > frame_idx and svc()['busyAll'], 'bulk dismiss sent')
        wait_for(lambda: not svc()['busyAll'], 'bulk dismiss timed out', timeout=3)
        assert rstate()['lastError'] == 'Thunderbird did not answer in time', rstate()
        ipc('setActionTimeout', '35000')
        ipc('clearError')

        # 8d. Sequential bulk chunking > 200 keys into [200, 5] for dismissAll and snoozeAll (C-M9, R2-C-M1).
        many_keys = ','.join(f'b{i}' for i in range(205))
        frame_idx = len(server.frames)
        ipc('resetCounters')
        ipc('dismissAllCsv', many_keys)
        wait_for(lambda: len(server.frames) >= frame_idx + 1, '1st chunked dismissAll frame')
        time.sleep(0.15)
        assert len(server.frames) == frame_idx + 1, '2nd bulk chunk must wait for 1st reply'
        f0 = server.frames[frame_idx]
        assert f0['op'] == 'dismissAllReminders' and len(f0['keys']) == 200, len(f0.get('keys', []))
        st_b0 = svc()
        assert st_b0['busyAll'] is True and st_b0['bulkQueueLength'] == 1, st_b0
        server.push_json({'kind': 'reply', 'id': f0['id'], 'ok': True})
        wait_for(lambda: len(server.frames) >= frame_idx + 2, '2nd chunked dismissAll frame after 1st reply')
        f1 = server.frames[frame_idx + 1]
        assert f1['op'] == 'dismissAllReminders' and len(f1['keys']) == 5, len(f1.get('keys', []))
        st_b1 = svc()
        assert st_b1['busyAll'] is True and st_b1['bulkQueueLength'] == 0 and st_b1['busyAllChangedCount'] == 1, st_b1
        server.push_json({'kind': 'reply', 'id': f1['id'], 'ok': True})
        wait_for(lambda: not svc()['busyAll'], 'busyAll cleared after second chunk reply')

        frame_idx = len(server.frames)
        ipc('snoozeAllCsv', '15', many_keys)
        wait_for(lambda: len(server.frames) >= frame_idx + 1, '1st chunked snoozeAll frame')
        time.sleep(0.15)
        assert len(server.frames) == frame_idx + 1, '2nd snoozeAll chunk must wait for 1st reply'
        s0 = server.frames[frame_idx]
        assert s0['op'] == 'snoozeAllReminders' and s0['minutes'] == 15 and len(s0['keys']) == 200
        server.push_json({'kind': 'reply', 'id': s0['id'], 'ok': True})
        wait_for(lambda: len(server.frames) >= frame_idx + 2, '2nd chunked snoozeAll frame after 1st reply')
        s1 = server.frames[frame_idx + 1]
        assert s1['op'] == 'snoozeAllReminders' and s1['minutes'] == 15 and len(s1['keys']) == 5
        server.push_json({'kind': 'reply', 'id': s1['id'], 'ok': True})
        wait_for(lambda: not svc()['busyAll'], 'snoozeAll chunk replies cleared')

        # 8d-ii. 1,805 keys (10 sequential batches) complete with max_concurrent_in_flight == 1.
        big_keys = ','.join(f'g{i}' for i in range(1805))
        base_idx = len(server.frames)
        ipc('resetCounters')
        ipc('dismissAllCsv', big_keys)
        max_concurrent = 0
        batch_sizes = []
        for batch in range(10):
            wait_for(lambda b=batch: len(server.frames) >= base_idx + b + 1, f'bulk batch {batch + 1}/10')
            in_flight = len(server.frames) - (base_idx + batch)
            if in_flight > max_concurrent:
                max_concurrent = in_flight
            req = server.frames[base_idx + batch]
            batch_sizes.append(len(req['keys']))
            assert svc()['busyAll'] is True, f'busyAll dropped during batch {batch + 1}'
            server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True})
        wait_for(lambda: not svc()['busyAll'], '1805-key sequential bulk completed')
        assert max_concurrent == 1, f'expected max_concurrent == 1, got {max_concurrent}'
        assert batch_sizes == [200] * 9 + [5], batch_sizes
        assert svc()['busyAllChangedCount'] == 2 and svc()['bulkQueueLength'] == 0, svc()
        assert len(server.frames) == base_idx + 10

        # 8d-iii. Partial failure & intermediate snapshot error retention across 3 batches (405 keys).
        three_keys = ','.join(f'p{i}' for i in range(405))
        frame_idx = len(server.frames)
        ipc('dismiss', 'solo')
        wait_for(lambda: len(server.frames) >= frame_idx + 1, 'solo action sent before bulk')
        solo_req = server.frames[frame_idx]
        ipc('snoozeAllCsv', '15', three_keys)
        wait_for(lambda: len(server.frames) >= frame_idx + 2, '1st of 3 bulk chunks sent')
        p0 = server.frames[frame_idx + 1]
        server.push_json({'kind': 'reply', 'id': solo_req['id'], 'ok': False, 'error': 'Solo failed'})
        wait_for(lambda: rstate()['lastError'] == 'Solo failed', 'solo error recorded while bulk active')
        server.push_json({'kind': 'reply', 'id': p0['id'], 'ok': True})
        wait_for(lambda: len(server.frames) >= frame_idx + 3, '2nd of 3 bulk chunks sent')
        p1 = server.frames[frame_idx + 2]
        assert rstate()['lastError'] == 'Solo failed', 'queued chunk dispatch must not clear lastError'
        mid_snap = {'kind': 'reminders', 'reminders': [make_reminder('after1', 'After batch 1')]}
        server.push_json(mid_snap)
        wait_for(lambda: any(r['key'] == 'after1' for r in svc()['active']), 'intermediate snapshot ingested')
        server.push_json(mid_snap)
        time.sleep(0.1)
        assert rstate()['lastError'] == 'Solo failed', 'intermediate snapshot while busyAll must not clear lastError'
        server.push_json({'kind': 'reply', 'id': p1['id'], 'ok': False, 'error': 'Cannot snooze longer than 1 month'})
        wait_for(lambda: not svc()['busyAll'], 'bulk stopped on chunk 2 error')
        time.sleep(0.15)
        assert len(server.frames) == frame_idx + 3, 'chunk 3 must be cancelled after chunk 2 error'
        assert svc()['bulkQueueLength'] == 0, svc()
        assert rstate()['lastError'] == 'Cannot snooze longer than 1 month', rstate()
        server.push_json({'kind': 'reminders', 'reminders': [make_reminder('after2', 'After bulk')]})
        wait_for(lambda: rstate()['lastError'] == '', 'snapshot when !busyAll still clears lastError')

        # 8d-iv. Bulk timeout cancels remaining queued chunks; disconnect clears queued chunks.
        ipc('setActionTimeout', '200')
        frame_idx = len(server.frames)
        ipc('dismissAllCsv', many_keys)
        wait_for(lambda: len(server.frames) >= frame_idx + 1 and svc()['bulkQueueLength'] == 1, 'bulk timeout batch 1 sent')
        wait_for(lambda: not svc()['busyAll'], 'bulk batch 1 timed out', timeout=3)
        time.sleep(0.15)
        assert len(server.frames) == frame_idx + 1 and svc()['bulkQueueLength'] == 0, svc()
        assert rstate()['lastError'] == 'Thunderbird did not answer in time', rstate()
        ipc('setActionTimeout', '35000')
        ipc('clearError')

        frame_idx = len(server.frames)
        prev_subs = server.subscriptions
        ipc('dismissAllCsv', many_keys)
        wait_for(lambda: len(server.frames) >= frame_idx + 1 and svc()['bulkQueueLength'] == 1, 'bulk disconnect batch 1 sent')
        server.close_client()
        wait_for(lambda: not svc()['connected'], 'disconnected during queued bulk')
        assert svc()['bulkQueueLength'] == 0 and not svc()['busyAll'], svc()
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnected after queued bulk disconnect', timeout=4.5)

        # 8e. Chunked ASCII-escaped UTF-8 JSON, 200-fragment assembly, + oversized lines (> 2 MiB) (C-M7, R2-C-M3).
        utf8_frame = json.dumps({'kind': 'reminders', 'reminders': [make_reminder('u1', title='Réunion — 日本語')]}, ensure_ascii=True).encode('ascii') + b'\n'
        esc_pos = utf8_frame.index(b'\\u00e9')
        server.push_raw(utf8_frame[:esc_pos + 2])
        time.sleep(0.05)
        server.push_raw(utf8_frame[esc_pos + 2:])
        wait_for(lambda: any(r['title'] == 'Réunion — 日本語' for r in svc()['active']), 'split ASCII-escaped UTF-8 decoded')

        frag_body = json.dumps(
            {'kind': 'reminders', 'reminders': [make_reminder('frag1', title='Fragmented ' + ('A' * 350))]},
            ensure_ascii=True,
        ).encode('ascii')
        assert len(frag_body) >= 400
        step = max(1, len(frag_body) // 200)
        parts = [frag_body[i:i + step] for i in range(0, len(frag_body), step)]
        assert len(parts) >= 200
        for part in parts:
            server.push_raw(part)
        server.push_raw(b'\n')
        wait_for(lambda: any(r['key'] == 'frag1' and r['title'] == 'Fragmented ' + ('A' * 350) for r in svc()['active']), '200-fragment line assembled')

        # Oversized line WITHOUT newline -> disconnects cleanly, then reconnects.
        def send_oversized(payload: bytes) -> None:
            for off in range(0, len(payload), 65536):
                try:
                    server.push_raw(payload[off:off + 65536])
                except (AssertionError, BrokenPipeError, ConnectionResetError):
                    break
                except OSError:
                    break

        prev_disc = server.disconnects
        prev_subs = server.subscriptions
        send_oversized(b'x' * (2 * 1024 * 1024 + 1))
        wait_for(lambda: server.disconnects > prev_disc and not svc()['connected'], 'disconnect on oversized unterminated line', timeout=5)
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect after oversized unterminated line', timeout=5)

        # Oversized line WITH newline -> disconnects cleanly, then reconnects.
        prev_disc = server.disconnects
        prev_subs = server.subscriptions
        send_oversized(b'y' * (2 * 1024 * 1024 + 1) + b'\n')
        wait_for(lambda: server.disconnects > prev_disc and not svc()['connected'], 'disconnect on oversized terminated line', timeout=5)
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect after oversized terminated line', timeout=5)

        # Oversized fragmented line: stay connected at 2 MiB - 16, drop cleanly on +17 bytes, plus start > 0 oversized tail.
        prev_disc = server.disconnects
        prev_subs = server.subscriptions
        send_oversized(b'q' * (2 * 1024 * 1024 - 16))
        time.sleep(0.15)
        assert svc()['connected'] is True, '2 MiB - 16 buffered fragments must remain connected'
        send_oversized(b'q' * 17)
        wait_for(lambda: server.disconnects > prev_disc and not svc()['connected'], 'disconnect on oversized fragmented line', timeout=5)
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect after oversized fragmented line', timeout=5)

        prev_disc = server.disconnects
        prev_subs = server.subscriptions
        send_oversized(b'{"kind":"reminders","reminders":[{"key":"pre","title":"Pre"}]}\n' + b'w' * (2 * 1024 * 1024 + 1))
        wait_for(lambda: server.disconnects > prev_disc and not svc()['connected'], 'disconnect on oversized tail after newline', timeout=5)
        wait_for(lambda: server.subscriptions > prev_subs and svc()['connected'], 'reconnect after oversized tail', timeout=5)
        server.push_json({'kind': 'reminders', 'reminders': []})
        wait_for(lambda: svc()['backoffIndex'] == 0, 'backoff reset after valid snapshot')

        # Extra isSafeUrl tightening check (C-N5): whitespace and C1 controls rejected.
        xdg_before = len(xdg_log.read_text().splitlines()) if xdg_log.exists() else 0
        ipc('openUrl', 'https://meet.example/a b')
        ipc('openUrl', 'https://')
        ipc('openUrl', 'https://meet.example/\u0085x')
        time.sleep(0.15)
        xdg_after = len(xdg_log.read_text().splitlines()) if xdg_log.exists() else 0
        assert xdg_after == xdg_before, 'unsafe URLs with spaces/empty/C1 must be rejected'

        assert_clean_log(sub / 'qs.log')
        stop_proc_group(qs_proc)
        qs_proc = None

        # 9. Full shell.qml cold startup + hot-reload verifies Reminders & UI load cleanly with 0 warnings.
        full_root = sub / 'shell-full'
        copy_repo(full_root)
        stub_services(full_root)
        prev_subs = server.subscriptions
        qs_proc, full_pid = start_qs(full_root, env, sub / 'qs-full.log', expected_target='reminders')
        wait_for(lambda: server.subscriptions > prev_subs, 'full shell connected to reminders socket', timeout=4.5)
        full_st = json.loads(run('qs', 'ipc', '--pid', full_pid, 'call', 'reminders', 'state', env=env))
        assert full_st['connected'] is True and full_st['lastError'] == '', full_st
        server.push_json(snap1)
        wait_for(lambda: json.loads(run('qs', 'ipc', '--pid', full_pid, 'call', 'reminders', 'state', env=env))['popupCount'] == 2, 'full shell displays 2 reminders')
        loaded_full = (sub / 'qs-full.log').read_text().count('Configuration Loaded')
        full_qml = full_root / 'shell.qml'
        full_qml.write_text(full_qml.read_text() + '\n// full reload\n')
        wait_for(lambda: (sub / 'qs-full.log').read_text().count('Configuration Loaded') > loaded_full, 'full shell hot-reload')
        wait_for(lambda: 'target reminders' in run('qs', 'ipc', '--pid', full_pid, 'show', env=env), 'full shell IPC after reload')
        server.push_json(snap1)
        wait_for(lambda: json.loads(run('qs', 'ipc', '--pid', full_pid, 'call', 'reminders', 'state', env=env))['popupCount'] == 2, 'full shell restores 2 reminders after reload')
        time.sleep(0.25)
        full_log = re.sub(r'\x1b\[[0-9;]*m', '', (sub / 'qs-full.log').read_text())
        full_bad = re.findall(
            r'^.*(?:Failed to load|TypeError|ReferenceError|Unable to assign|[Bb]inding loop|(?:WARN scene:|ERROR).*(?:Reminders|SnoozePicker|NotificationPopups|NotificationsPanel|MediaCard|Mpris|Tray|Settings|shell\.qml)).*$',
            full_log,
            re.M,
        )
        assert not full_bad, 'Unexpected diagnostics in qs-full.log:\n' + '\n'.join(full_bad)

        print('PASS service-only: decoy isolation, reconnect/backoff/no-churn, 0.11.0 compat, malformed & oversized lines, UTF-8 split, tuck/hot-reload immediate snapshot/drop, path switch, dedupe, proto/__all__ keys, disconnect-in-flight, timeout & stale reply, error reply, openUrl, chunked bulk actions, full shell startup/reload, 0 warnings')
    finally:
        if server2 is not None:
            server2.stop()
        if server is not None:
            server.stop()
        if decoy is not None:
            decoy.stop()
        stop_proc_group(qs_proc)
        stop_proc_group(sway)
        unmount_portal_doc(sub / 'r')


def test_ui_interactions(work: Path, shots: Path | None) -> None:
    sub = work / 'ui'
    sub.mkdir(exist_ok=True)
    root = sub / 'shell'
    copy_repo(root)
    stub_services(root)
    # Disable scheduled DND in the isolated test copy so assertions are deterministic during 21:00-07:00 quiet hours.
    hostname = Path('/proc/sys/kernel/hostname').read_text().strip()
    host_file = root / 'hosts' / f'{hostname}.json'
    host_cfg = json.loads(host_file.read_text()) if host_file.exists() else {}
    host_cfg['doNotDisturb'] = dict(host_cfg.get('doNotDisturb', {}), schedule=False)
    host_file.write_text(json.dumps(host_cfg, indent=2) + '\n')
    (root / 'shell.qml').write_text(UI_SHELL_QML)
    npanel = root / 'modules/bar/NotificationsPanel.qml'
    npanel.write_text(
        npanel.read_text().replace('    id: root', '    id: root\n    readonly property alias testList: historyList', 1)
    )

    sway = None
    qs_proc = None
    server = None
    kb_display = None
    _kb_handle = None
    try:
        keymap = compile_keymap()
        sway, base_env, runtime, xdg_log = start_bench(sub, width=1280, height=800)
        kb_display, _kb_handle = attach_virtual_keyboard(sub, runtime, base_env, keymap=keymap)
        sock_path = sub / 'reminders.sock'
        env = dict(base_env, QS_REMINDERS_SOCKET=str(sock_path))
        server = FakeReminderServer(sock_path, mode='v012')
        server.start()
        qs_proc, pid = start_qs(root, env, sub / 'qs-ui.log')
        wait_for(lambda: server.subscriptions >= 1, 'UI bench connected to reminder server', timeout=5)

        def ipc(method, *args):
            return run('qs', 'ipc', '--pid', pid, 'call', 'reminder-test', method, *map(str, args), env=env)

        def ui():
            return json.loads(ipc('uiState'))

        # Verify isolated session D-Bus ownership for native notification coexistence tests.
        owner = run(
            '/usr/bin/gdbus', 'call', '--session', '--dest', 'org.freedesktop.DBus',
            '--object-path', '/org/freedesktop/DBus', '--method', 'org.freedesktop.DBus.GetConnectionUnixProcessID',
            'org.freedesktop.Notifications', env=env,
        )
        if not re.search(rf'uint32 {pid}\b', owner):
            raise RuntimeError(f'Notification server is not isolated Quickshell ({pid}): {owner}')

        # 0. Loader inactivity when N = 0 (C-H1) and hidden window clock timer inactive (C-M1).
        st0 = ui()
        assert st0['popupCounts']['remindersLists'] == 0 and st0['popupCounts']['snoozePickers'] == 0 and st0['popupCounts']['activeLoaders'] == 0, st0['popupCounts']
        assert st0['panelCounts']['remindersLists'] == 0 and st0['panelCounts']['snoozePickers'] == 0 and st0['panelCounts']['activeLoaders'] == 0, st0['panelCounts']
        assert st0['hiddenClockRunning'] is False, st0

        # 1. Snapshot with k1 (writable + https link) and k2 (read-only + HTML/JS injection).
        r1 = make_reminder(
            'k1', title='Team sync', can_snooze=True,
            location='Join https://meet.example/abc.', location_url='https://meet.example/abc',
            calendar=0, start_offset_min=15, duration_min=30,
        )
        r2 = make_reminder(
            'k2', title='<b>Injected</b>', can_snooze=False,
            location='javascript:alert(1)', location_url='javascript:alert(1)',
            calendar=1, start_offset_min=45, duration_min=0, is_todo=True,
        )
        server.push_json({
            'kind': 'reminders',
            'defaultSnoozeMinutes': 10,
            'maxSnoozeMonths': 1,
            'reminders': [r1, r2],
        })
        wait_for(lambda: ui()['reminderPopupVisible'] and ui()['bellIcon'] == 'notification-active', 'popup & bell active')
        # Panel closed with N = 2 -> panel Loader remains inactive; popup has 1 RemindersList and 0 SnoozePickers (C-H1).
        st_closed = ui()
        assert st_closed['panelCounts']['remindersLists'] == 0 and st_closed['panelCounts']['snoozePickers'] == 0, st_closed['panelCounts']
        assert st_closed['popupCounts']['remindersLists'] == 1 and st_closed['popupCounts']['snoozePickers'] == 0, st_closed['popupCounts']
        # 30s clock timer: hidden window stays false, visible popup is true (C-M1).
        assert st_closed['hiddenClockRunning'] is False and st_closed['popupClockRunning'] is True, st_closed

        # Open NotificationsPanel and inspect both popup and panel card.
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelCardVisible'], 'panel reminders card visible')
        st = ui()
        assert st['panelCounts']['remindersLists'] == 1 and st['panelCounts']['snoozePickers'] == 0, st['panelCounts']
        assert st['panelClockRunning'] is False, 'panel forwards now > 0 so internal clock timer must stay stopped'
        assert st['keyboardFocus'] == 'None', st
        assert st['panelHoldOpen'] is False, st
        assert any(b['text'] == 'Snooze all' for b in st['popupButtons']), st['popupButtons']
        assert any(b['text'] == 'Dismiss all' for b in st['popupButtons']), st['popupButtons']
        assert any(b['text'] == 'Snooze all' for b in st['panelButtons']), st['panelButtons']
        assert any(b['text'] == 'Dismiss all' for b in st['panelButtons']), st['panelButtons']
        assert any('Read-only calendar' in t['text'] for t in st['popupTexts']), st['popupTexts']
        assert any('Read-only calendar' in t['text'] for t in st['panelTexts']), st['panelTexts']

        k2_texts = [t for t in st['popupTexts'] if t['text'] == '<b>Injected</b>']
        assert k2_texts and k2_texts[0]['plain'], st['popupTexts']
        snooze_btns = [b for b in st['popupButtons'] if b['text'] == 'Snooze']
        dismiss_btns = [b for b in st['popupButtons'] if b['text'] == 'Dismiss']
        assert len(snooze_btns) == 2 and snooze_btns[0]['enabled'] is True and snooze_btns[1]['enabled'] is False, snooze_btns
        assert len(dismiss_btns) == 2 and dismiss_btns[0]['enabled'] is True and dismiss_btns[1]['enabled'] is True, dismiss_btns

        # Location click safety & sanitization: https styled accent+clickable & opens xdg-open; javascript: sanitized to "" and NOT styled clickable.
        loc_urls = {r['key']: r['locationUrl'] for r in st['activeLocationUrls']}
        assert loc_urls == {'k1': 'https://meet.example/abc', 'k2': ''}, loc_urls
        https_loc = [t for t in st['popupTexts'] if t['text'] == 'Join https://meet.example/abc.']
        js_loc = [t for t in st['popupTexts'] if t['text'] == 'javascript:alert(1)']
        assert https_loc and https_loc[0]['color'] == st['accentColor'] and https_loc[0]['clickable'] is True, https_loc
        assert js_loc and js_loc[0]['color'] == st['secondaryTextColor'] and js_loc[0]['clickable'] is False, js_loc
        assert ipc('clickLocation', 'popup', 'https://meet.example/abc') == 'true'
        assert ipc('clickLocation', 'popup', 'javascript:alert(1)') == 'true'
        wait_for(lambda: xdg_log.exists() and len(xdg_log.read_text().splitlines()) >= 1, 'https xdg-open')
        time.sleep(0.15)
        urls = [json.loads(line)['argv'] for line in xdg_log.read_text().splitlines()]
        assert urls == [['https://meet.example/abc']], urls

        # Capture screenshots: reminders-panel.png (with MediaCard + history) and reminders-popup.png.
        if shots is not None:
            shots.mkdir(parents=True, exist_ok=True)
            ipc('setMedia', 'true')
            ipc('fillHistory', '3')
            time.sleep(0.2)
            panel_shot = shots / 'reminders-panel.png'
            if panel_shot.exists():
                panel_shot.unlink()
            assert ipc('shot', 'panel', str(panel_shot)) == 'true'
            wait_for(lambda: panel_shot.exists() and panel_shot.stat().st_size > 0, 'reminders-panel.png')
            ipc('setMedia', 'false')
            ipc('clearHistory')

        # C-M8: Clicking locationUrl inside NotificationsPanel emits opened(), closes panel, and launches xdg-open.
        xdg_before = len(xdg_log.read_text().splitlines())
        assert ipc('clickLocation', 'panel', 'https://meet.example/abc') == 'true'
        wait_for(lambda: not ui()['panelVisible'], 'panel closed on locationUrl click')
        wait_for(lambda: len(xdg_log.read_text().splitlines()) == xdg_before + 1, 'panel locationUrl xdg-open')
        assert json.loads(xdg_log.read_text().splitlines()[-1])['argv'] == ['https://meet.example/abc']
        assert ui()['panelCounts']['remindersLists'] == 0, 'panel Loader must unload on close'

        if shots is not None:
            popup_shot = shots / 'reminders-popup.png'
            if popup_shot.exists():
                popup_shot.unlink()
            assert ipc('shot', 'popup', str(popup_shot)) == 'true'
            wait_for(lambda: popup_shot.exists() and popup_shot.stat().st_size > 0, 'reminders-popup.png')

        # 2. DND: popup remains visible (breaks through DND), bell icon becomes notification-disabled.
        ipc('setDnd', 'true')
        wait_for(lambda: ui()['dnd'] and ui()['bellIcon'] == 'notification-disabled', 'DND enabled')
        st = ui()
        assert st['popupsVisible'] and st['reminderPopupVisible'], st
        ipc('setDnd', 'false')
        wait_for(lambda: not ui()['dnd'] and ui()['bellIcon'] == 'notification-active', 'DND disabled')

        # 3. keyboardFocus transitions + SnoozePicker open/Escape/reset + invalid & valid custom snooze + error + remote dismiss.
        assert ipc('clickButton', 'popup', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['popupOpenPicker'] == 'k1' and ui()['keyboardFocus'] == 'OnDemand', 'picker open -> OnDemand')
        st_open = ui()
        assert st_open['popupCounts']['snoozePickers'] == 1, st_open['popupCounts']
        assert st_open['popupFieldFocus'] is True, 'SnoozePicker must focus input on load'

        if shots is not None:
            snooze_shot = shots / 'reminders-popup-snooze.png'
            if snooze_shot.exists():
                snooze_shot.unlink()
            assert ipc('shot', 'popup', str(snooze_shot)) == 'true'
            wait_for(lambda: snooze_shot.exists() and snooze_shot.stat().st_size > 0, 'reminders-popup-snooze.png')

        ipc('setLocked', 'true')
        wait_for(lambda: ui()['keyboardFocus'] == 'None', 'lockActive -> keyboardFocus None')
        assert ui()['popupClockRunning'] is False, 'clock timer must stop while locked'
        ipc('setLocked', 'false')
        wait_for(lambda: ui()['keyboardFocus'] == 'OnDemand', 'unlock -> keyboardFocus OnDemand')
        assert ui()['popupClockRunning'] is True, 'clock timer must resume after unlock'

        # Invalid custom snooze ("0" and "") via Return/Enter and OK -> field.error === true and zero snoozeReminder sent; validator caps to 4 digits and rejects non-digits.
        frames_before = len(server.frames)
        assert ipc('setCustomAmount', 'popup', '0') == 'true'
        assert ipc('pressReturnInField', 'popup') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is True, 'Return on 0 -> field.error')
        assert ipc('setCustomAmount', 'popup', '1') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is False, 'text change clears error')
        assert ipc('setCustomAmount', 'popup', '') == 'true'
        assert ipc('pressReturnInField', 'popup') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is True, 'Return on empty -> field.error')
        assert ipc('setCustomAmount', 'popup', '0') == 'true'
        assert ipc('clickButton', 'popup', 'OK', '0') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is True, 'OK on 0 -> field.error')
        assert ipc('setCustomAmount', 'popup', '') == 'true'
        assert ipc('clickButton', 'popup', 'OK', '0') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is True, 'OK on empty -> field.error')
        assert ipc('typeInField', 'popup', '12345') == 'true'
        wait_for(lambda: ui()['popupFieldText'] == '1234', '12345 capped to 4 digits')
        assert ipc('typeInField', 'popup', 'abc') == 'true'
        time.sleep(0.1)
        assert ui()['popupFieldText'] == '', f'abc must be rejected by validator: {ui()["popupFieldText"]}'
        time.sleep(0.15)
        assert len(server.frames) == frames_before, 'Invalid snooze must send nothing'

        # C-M10: Reject > 5,256,000 min (9999 d, 3651 d) inline, clear error on unit switch.
        assert ipc('setCustomAmount', 'popup', '9999') == 'true'
        assert ipc('clickButton', 'popup', 'd', '0') == 'true'
        assert ipc('clickButton', 'popup', 'OK', '0') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is True, '9999 d rejected inline')
        assert ipc('clickButton', 'popup', 'h', '0') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is False, 'unit switch clears field.error')
        assert ipc('clickButton', 'popup', 'd', '0') == 'true'
        assert ipc('setCustomAmount', 'popup', '3651') == 'true'
        assert ipc('clickButton', 'popup', 'OK', '0') == 'true'
        wait_for(lambda: ui()['popupFieldError'] is True, '3651 d rejected inline')
        assert len(server.frames) == frames_before, 'Over-cap snooze must send nothing'

        # C-H4: Escape outside PanelField (on a PanelButton inside popup) closes picker.
        assert ipc('focusButton', 'popup', '5m', '0') == 'true'
        ipc('pressEscape', 'popup')
        wait_for(lambda: ui()['popupOpenPicker'] == '' and ui()['keyboardFocus'] == 'None', 'Escape outside field closes popup picker')
        assert ui()['popupCounts']['snoozePickers'] == 0, 'SnoozePicker Loader must unload when closed'

        # Escape inside PanelField closes picker; reopening resets text and clears error.
        assert ipc('clickButton', 'popup', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['popupOpenPicker'] == 'k1', 'reopen picker for Escape in field')
        assert ipc('pressEscapeInField', 'popup') == 'true'
        wait_for(lambda: ui()['popupOpenPicker'] == '' and ui()['keyboardFocus'] == 'None', 'Escape closes picker')
        assert ipc('clickButton', 'popup', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['popupOpenPicker'] == 'k1', 'reopen picker')
        st = ui()
        assert st['popupFieldError'] is False and st['popupFieldText'] == '10', st

        # Valid custom snooze: "2" + "h" + "OK" -> minutes: 120.
        frame_idx = len(server.frames)
        assert ipc('setCustomAmount', 'popup', '2') == 'true'
        assert ipc('clickButton', 'popup', 'h', '0') == 'true'
        assert ipc('clickButton', 'popup', 'OK', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'custom snooze sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeReminder' and req['key'] == 'k1' and req['minutes'] == 120, req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'snoozed': True, 'minutes': 120})
        wait_for(lambda: any(b['text'] == '15m' and b['enabled'] for b in ui()['popupButtons']), 'picker re-enabled after reply')

        # Preset snooze "15m" -> minutes: 15, then error reply -> inline PlainText error banner.
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'popup', '15m', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'preset 15m sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeReminder' and req['key'] == 'k1' and req['minutes'] == 15, req
        wait_for(lambda: any(b['text'] == '15m' and not b['enabled'] for b in ui()['popupButtons']) and ui()['popupFieldActiveFocus'] is False, 'popup picker disabled and field activeFocus dropped')
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': False, 'error': 'Exceeds 1 month'})
        wait_for(lambda: ui()['lastError'] == 'Exceeds 1 month', 'error reply stored')
        wait_for(lambda: ui()['popupFieldFocus'] is True, 'popup SnoozePicker input refocused after failed snooze')
        err_texts = [t for t in ui()['popupTexts'] if 'Exceeds 1 month' in t['text']]
        assert err_texts and err_texts[0]['plain'] and err_texts[0]['wrapMode'] == ui()['wrapModeWrap'] and err_texts[0]['maxLines'] == 4, ui()['popupTexts']

        # C-M9: Snooze all with mixed writable/read-only excludes read-only key (k2).
        assert ipc('clickButton', 'popup', 'Snooze all', '0') == 'true'
        wait_for(lambda: ui()['popupBulkPickerOpen'] is True and ui()['popupOpenPicker'] == '', 'popup Snooze all opened')
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'popup', '5m', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'mixed Snooze all sent')
        req_mix = server.frames[frame_idx]
        assert req_mix['op'] == 'snoozeAllReminders' and req_mix['keys'] == ['k1'], req_mix
        server.push_json({'kind': 'reply', 'id': req_mix['id'], 'ok': True})
        wait_for(lambda: any(b['text'] == 'Snooze all' and b['enabled'] for b in ui()['popupButtons']), 'mixed Snooze all cleared')
        assert ipc('clickButton', 'popup', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['popupOpenPicker'] == 'k1' and ui()['popupBulkPickerOpen'] is False, 'switched back to k1 picker')

        # Remote dismissal while SnoozePicker is open on k1 -> openPicker === "" and keyboardFocus === None.
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 10, 'maxSnoozeMonths': 1, 'reminders': [r2]})
        wait_for(lambda: ui()['popupOpenPicker'] == '' and ui()['keyboardFocus'] == 'None', 'remote dismissal clears openPicker')

        # 4. Tuck via close button (zero dismiss) + scoped Dismiss all / Snooze all + Details closes panel.
        frames_before = len(server.frames)
        assert ipc('clickClosePopup') == 'true'
        wait_for(lambda: ui()['remindersPopupCount'] == 0 and not ui()['reminderPopupVisible'], 'close button tucks popup')
        assert ui()['remindersCount'] == 1
        assert len(server.frames) == frames_before, 'close button must not send dismiss'

        r1b = make_reminder('k1', title='First', can_snooze=True)
        r2b = make_reminder('k2', title='Second', can_snooze=True)
        r3b = make_reminder('k3', title='Third', can_snooze=True, all_day=True, start_offset_min=1440)
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': []})
        wait_for(lambda: ui()['remindersCount'] == 0, 'cleared before bulk test')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r1b, r2b, r3b]})
        wait_for(lambda: ui()['remindersPopupCount'] == 3, '3 untucked reminders')
        assert any('All day' in t['text'] and 'Tomorrow' in t['text'] for t in ui()['popupTexts']), ui()['popupTexts']

        # Tuck k1 -> popup shows [k2, k3], bell card shows [k1, k2, k3].
        ipc('tuck', 'k1')
        wait_for(lambda: ui()['popupItemCount'] == 2, 'popup has 2 items after tucking k1')
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'popup', 'Dismiss all', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'scoped Dismiss all sent from popup')
        req = server.frames[frame_idx]
        assert req['op'] == 'dismissAllReminders' and req['keys'] == ['k2', 'k3'], req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'dismissed': 2})
        wait_for(lambda: any(b['text'] == 'Dismiss all' and b['enabled'] for b in ui()['popupButtons']), 'popup bulk reply cleared')

        # Bell card Snooze all (10m) -> sends snoozeAllReminders with keys [k1, k2, k3].
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelItemCount'] == 3, 'panel shows all 3 reminders')
        assert ipc('clickButton', 'panel', 'Snooze all', '0') == 'true'
        wait_for(lambda: ui()['panelBulkPickerOpen'] is True and ui()['panelOpenPicker'] == '' and ui()['panelHoldOpen'] is True, 'panel Snooze all picker open')
        st_picker = ui()
        assert st_picker['panelCounts']['snoozePickers'] == 1, st_picker['panelCounts']
        assert 0 < st_picker['panelPickerWidth'] <= st_picker['panelListWidth'], st_picker
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'panel', '10m', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'panel Snooze all 10m sent')
        req = server.frames[frame_idx]
        assert req['op'] == 'snoozeAllReminders' and req['minutes'] == 10 and req['keys'] == ['k1', 'k2', 'k3'], req
        server.push_json({'kind': 'reply', 'id': req['id'], 'ok': True, 'snoozed': 3, 'minutes': 10})
        wait_for(lambda: any(b['text'] == 'Snooze all' and b['enabled'] for b in ui()['panelButtons']), 'panel bulk reply cleared')

        # Details click in bell panel -> sends openReminder and closes NotificationsPanel.
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'panel', 'Details', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx and not ui()['panelVisible'], 'Details sent openReminder and closed panel')
        assert server.frames[frame_idx]['op'] == 'openReminder' and server.frames[frame_idx]['key'] == 'k1'
        assert ui()['panelOpenPicker'] == '' and ui()['panelBulkPickerOpen'] is False and ui()['panelCounts']['remindersLists'] == 0, 'closing panel must unload RemindersList'
        server.push_json({'kind': 'reply', 'id': server.frames[frame_idx]['id'], 'ok': True, 'opened': True})

        # C-H4: Escape outside PanelField in NotificationsPanel closes picker, keeps panel open, second Escape closes panel.
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelCardVisible'], 'panel reopened for Escape test')
        assert ipc('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['panelOpenPicker'] == 'k1', 'panel k1 picker open')
        assert ipc('focusButton', 'panel', '5m', '0') == 'true'
        ipc('pressEscape', 'panel')
        wait_for(lambda: ui()['panelOpenPicker'] == '' and ui()['panelExpanded'] is False, '1st Escape outside field closed picker')
        wait_for(lambda: ui()['panelFocusedInside'] is True, 'focus restored to NotificationsPanel frame')
        assert ui()['panelVisible'] is True, '1st Escape must not close NotificationsPanel'
        ipc('pressEscape', 'panel')
        wait_for(lambda: not ui()['panelVisible'], '2nd Escape closed NotificationsPanel')

        # R2-C-M2: Escape closes NotificationsPanel when SnoozePicker is closed.
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelCardVisible'] and ui()['panelKeyboardActive'], 'panel open with keyboard focus for closed-picker Escape')
        ipc('pressEscape', 'panel')
        wait_for(lambda: not ui()['panelVisible'], 'Escape closed panel when SnoozePicker is closed')

        # R2-C-M2: Escape during in-flight snooze (SnoozePicker disabled) and when focus escapes frameItem while expanded.
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelCardVisible'] and ui()['panelKeyboardActive'], 'panel open with keyboard focus for R2-C-M2')
        assert ipc('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['panelOpenPicker'] == 'k1' and ui()['panelFieldActiveFocus'] is True, 'panel k1 picker active-focused before in-flight')
        ipc('dropPanelFocus')
        wait_for(lambda: ui()['panelFocusedInside'] is True and 'RemindersList' in ui()['panelFocusedType'], 'keepKeyboard routes escaped focus to RemindersList while expanded')
        assert ipc('pressEscape', 'panel') is not None
        wait_for(lambda: ui()['panelOpenPicker'] == '' and ui()['panelVisible'] is True, 'Escape after escaped focus closes picker only')
        assert ipc('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['panelOpenPicker'] == 'k1' and ui()['panelFieldActiveFocus'] is True, 'panel k1 picker reopened before in-flight')
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'panel', '15m', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'panel in-flight 15m sent')
        inflight_req = server.frames[frame_idx]
        wait_for(lambda: any(b['text'] == '15m' and not b['enabled'] for b in ui()['panelButtons']) and ui()['panelFieldActiveFocus'] is False, 'panel picker disabled and field activeFocus dropped while in flight')
        wait_for(lambda: ui()['panelFocusedInside'] is True, 'focus recovered inside panel while picker disabled')
        ipc('pressEscape', 'panel')
        wait_for(lambda: ui()['panelOpenPicker'] == '' and ui()['panelExpanded'] is False, '1st Escape closed disabled picker during in-flight snooze')
        assert ui()['panelVisible'] is True, '1st Escape during in-flight snooze must not close panel'
        wait_for(lambda: ui()['panelFocusedInside'] is True, 'focus still inside panel after closing disabled picker')
        ipc('pressEscape', 'panel')
        wait_for(lambda: not ui()['panelVisible'], '2nd Escape closed panel after in-flight picker close')
        server.push_json({'kind': 'reply', 'id': inflight_req['id'], 'ok': True})
        time.sleep(0.1)

        # R2-C-M2: Escape after failed row snooze reply (input refocused on enabled false -> true).
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelCardVisible'] and ui()['panelKeyboardActive'], 'panel open for failed row snooze')
        assert ipc('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['panelOpenPicker'] == 'k1', 'panel k1 picker open for error test')
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'panel', '15m', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'panel failing 15m sent')
        wait_for(lambda: any(b['text'] == '15m' and not b['enabled'] for b in ui()['panelButtons']) and ui()['panelFieldActiveFocus'] is False, 'panel picker disabled before error reply')
        server.push_json({'kind': 'reply', 'id': server.frames[frame_idx]['id'], 'ok': False, 'error': 'Exceeds 1 month'})
        wait_for(lambda: ui()['lastError'] == 'Exceeds 1 month' and ui()['panelFieldActiveFocus'] is True, 'panel row picker input refocused after failed snooze')
        ipc('pressEscape', 'panel')
        wait_for(lambda: ui()['panelOpenPicker'] == '' and ui()['panelExpanded'] is False, '1st Escape closed picker after failed snooze')
        assert ui()['panelVisible'] is True
        wait_for(lambda: ui()['panelFocusedInside'] is True, 'focus restored after failed-snooze Escape')
        ipc('pressEscape', 'panel')
        wait_for(lambda: not ui()['panelVisible'], '2nd Escape closed panel after failed snooze')

        # R2-C-M2: Failed bulk snooze reply refocuses bulkPicker input.
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r1b, r2b, r3b]})
        wait_for(lambda: ui()['lastError'] == '', 'cleared lastError before bulk focus test')
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelItemCount'] == 3 and ui()['panelKeyboardActive'], 'panel open for bulk focus test')
        assert ipc('clickButton', 'panel', 'Snooze all', '0') == 'true'
        wait_for(lambda: ui()['panelBulkPickerOpen'] is True and ui()['panelFieldActiveFocus'] is True, 'panel bulk picker open for error test')
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'panel', '15m', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, 'panel failing bulk 15m sent')
        wait_for(lambda: any(b['text'] == '15m' and not b['enabled'] for b in ui()['panelButtons']) and ui()['panelFieldActiveFocus'] is False, 'panel bulk picker disabled before error reply')
        server.push_json({'kind': 'reply', 'id': server.frames[frame_idx]['id'], 'ok': False, 'error': 'Bulk exceeds limit'})
        wait_for(lambda: ui()['lastError'] == 'Bulk exceeds limit' and ui()['panelFieldActiveFocus'] is True, 'panel bulk picker input refocused after failed snooze')
        ipc('pressEscape', 'panel')
        wait_for(lambda: ui()['panelBulkPickerOpen'] is False and ui()['panelVisible'] is True, '1st Escape closed bulk picker after failed snooze')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r1b, r2b, r3b]})
        wait_for(lambda: ui()['lastError'] == '', 'cleared lastError after bulk focus test')

        # R3-C-M1: Disabling focused Dismiss all while picker is open -> Escape closes picker, not panel.
        assert ipc('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['panelOpenPicker'] == 'k1', 'k1 picker open for bulk-disable Escape test')
        assert ipc('focusButton', 'panel', 'Dismiss all', '0') == 'true'
        wait_for(lambda: ui()['panelFocusedInside'] is True and 'PanelButton' in ui()['panelFocusedType'], 'focused Dismiss all button')
        frame_idx = len(server.frames)
        assert ipc('clickButton', 'panel', 'Dismiss all', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx and any(b['text'] == 'Dismiss all' and not b['enabled'] for b in ui()['panelButtons']), 'Dismiss all in-flight and disabled')
        ipc('pressEscape', 'panel')
        wait_for(lambda: ui()['panelOpenPicker'] == '', '1st Escape closed picker while focused Dismiss all disabled')
        assert ui()['panelVisible'] is True, f'panel must stay open when closing picker (focusedType={ui()["panelFocusedType"]})'
        server.push_json({'kind': 'reply', 'id': server.frames[frame_idx]['id'], 'ok': True})
        wait_for(lambda: any(b['text'] == 'Dismiss all' and b['enabled'] for b in ui()['panelButtons']), 'Dismiss all re-enabled after ok reply')

        # R2-C-M2: Remote removal of a focused non-last row (picker closed) -> focus recovers, Escape closes panel.
        assert ipc('focusButton', 'panel', 'Dismiss', '0') == 'true'
        wait_for(lambda: ui()['panelFocusedInside'] is True and 'PanelButton' in ui()['panelFocusedType'], 'focused k1 Dismiss button')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r2b, r3b]})
        wait_for(lambda: ui()['panelItemCount'] == 2, 'k1 removed while non-last')
        wait_for(lambda: ui()['panelFocusedInside'] is True, 'focus recovered after removing focused non-last row')
        ipc('pressEscape', 'panel')
        wait_for(lambda: not ui()['panelVisible'], 'Escape closed panel after removing focused non-last row')

        # R2-C-M2: Remote removal of a non-last row while its SnoozePicker is open -> Escape closes panel.
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelItemCount'] == 2 and ui()['panelKeyboardActive'], 'panel reopened for non-last picker removal')
        assert ipc('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['panelOpenPicker'] == 'k2', 'k2 picker open before removal')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r3b]})
        wait_for(lambda: ui()['panelItemCount'] == 1 and ui()['panelOpenPicker'] == '', 'k2 removed while picker open')
        wait_for(lambda: ui()['panelFocusedInside'] is True, 'focus recovered after removing non-last row with open picker')
        ipc('pressEscape', 'panel')
        wait_for(lambda: not ui()['panelVisible'], 'Escape closed panel after removing non-last row with open picker')

        # R2-C-M2: Remote removal of the last row while SnoozePicker is open -> panel stays open, Escape closes panel.
        ipc('openPanel')
        wait_for(lambda: ui()['panelVisible'] and ui()['panelItemCount'] == 1 and ui()['panelKeyboardActive'], 'panel reopened for last row picker removal')
        assert ipc('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['panelOpenPicker'] == 'k3', 'k3 picker open before last-row removal')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': []})
        wait_for(lambda: ui()['remindersCount'] == 0 and ui()['panelCardVisible'] is False, 'last row removed while picker open')
        assert ui()['panelVisible'] is True, 'panel stays open when last reminder removed'
        wait_for(lambda: ui()['panelFocusedInside'] is True, 'focus recovered after removing last row with open picker')
        ipc('pressEscape', 'panel')
        wait_for(lambda: not ui()['panelVisible'], 'Escape closed panel after removing last row with open picker')

        # C-M3 & C-M12: Literal "__all__" and prototype keys in UI + multiline location collapsed & trimmed (R2-C-N6).
        special_snap = {
            'kind': 'reminders',
            'defaultSnoozeMinutes': 5,
            'maxSnoozeMonths': 1,
            'reminders': [
                make_reminder('__all__', title='All-hands', location='Building A\r\n  Room 42\nFloor 3'),
                make_reminder('constructor', title='Ctor', location=' \n '),
                make_reminder('__proto__', title='Proto', location='  Trimmed Room  \n'),
                make_reminder('toString', title='ToStr'),
            ],
        }
        server.push_json(special_snap)
        wait_for(lambda: ui()['remindersCount'] == 4 and ui()['popupItemCount'] == 4, 'special keys rendered')
        st_special = ui()
        loc_collapsed = [t for t in st_special['popupTexts'] if t['text'] == 'Building A Room 42 Floor 3']
        assert loc_collapsed and loc_collapsed[0]['maxLines'] == 1, st_special['popupTexts']
        assert not any(t['text'].strip() == '' for t in st_special['popupTexts']), f'whitespace-only location rendered blank text: {st_special["popupTexts"]}'
        assert any(t['text'] == 'Trimmed Room' for t in st_special['popupTexts']), st_special['popupTexts']
        assert ipc('clickButton', 'popup', 'Snooze', '0') == 'true'
        wait_for(lambda: ui()['popupOpenPicker'] == '__all__', 'literal __all__ row picker open')
        assert ui()['popupBulkPickerOpen'] is False, 'literal __all__ row must NOT open bulk picker'
        assert ipc('clickButton', 'popup', 'Snooze all', '0') == 'true'
        wait_for(lambda: ui()['popupBulkPickerOpen'] is True and ui()['popupOpenPicker'] == '', 'bulk picker separated from __all__')

        # Restore 3 items with k1 tucked for coexistence test.
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': []})
        wait_for(lambda: ui()['remindersCount'] == 0, 'cleared after special keys')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r1b, r2b, r3b]})
        wait_for(lambda: ui()['remindersPopupCount'] == 3, 'restored 3 reminders')
        ipc('tuck', 'k1')
        wait_for(lambda: ui()['remindersPopupCount'] == 2, 'k1 re-tucked')

        # 5. Right-click reminder popup while normal D-Bus notification is also shown -> closes normal popup & tucks reminders only.
        run(
            '/usr/bin/gdbus', 'call', '--session', '--dest', 'org.freedesktop.Notifications',
            '--object-path', '/org/freedesktop/Notifications', '--method', 'org.freedesktop.Notifications.Notify',
            'CalendarTest', '0', 'dialog-information', 'Normal popup', 'Body text', '[]', '{}', '10000',
            env=env,
        )
        wait_for(lambda: ui()['notifsPopups'] == 1 and ui()['remindersPopupCount'] == 2, 'both normal and reminder popups visible')
        frames_before = len(server.frames)
        assert ipc('rightClickPopup') == 'true'
        wait_for(lambda: ui()['notifsPopups'] == 0 and ui()['remindersPopupCount'] == 0, 'right-click closed normal popup & tucked reminders')
        assert ui()['remindersCount'] == 3
        assert len(server.frames) == frames_before, 'right-click must send zero dismiss'

        # 6. Hot-reload persistence on UI shell (strip QtTest singleton before reload).
        r4 = make_reminder('k4', title='Reloaded reminder', can_snooze=True)
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r4]})
        wait_for(lambda: ui()['remindersPopupCount'] == 1, 'r4 untucked')
        ipc('tuck', 'k4')
        wait_for(lambda: ui()['remindersPopupCount'] == 0 and ui()['remindersCount'] == 1, 'k4 tucked before reload')

        ui_qml = root / 'shell.qml'
        ui_text = ui_qml.read_text()
        ui_text = ui_text.replace('import QtTest\n', '')
        ui_text = re.sub(r'\n\s*TestCase\s*\{[^}]*\}', '', ui_text)
        ui_text = re.sub(r'events\.[A-Za-z0-9_]+\([^)]*\);', '', ui_text)
        loaded_ui = (sub / 'qs-ui.log').read_text().count('Configuration Loaded')
        prev_subs = server.subscriptions
        ui_qml.write_text(ui_text + '\n// ui reload\n')
        wait_for(lambda: (sub / 'qs-ui.log').read_text().count('Configuration Loaded') > loaded_ui, 'UI hot-reload')
        wait_for(lambda: 'target reminder-test' in run('qs', 'ipc', '--pid', pid, 'show', env=env), 'UI IPC after reload')
        wait_for(lambda: server.subscriptions > prev_subs, 'UI reconnect after reload', timeout=5)
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [r4]})
        wait_for(lambda: ui()['remindersCount'] == 1, 'r4 restored after UI reload')
        st = ui()
        assert st['remindersPopupCount'] == 0 and st['bellIcon'] == 'notification-active', st

        assert_clean_log(sub / 'qs-ui.log')
        stop_proc_group(qs_proc)
        qs_proc = None
        disconnect_display(kb_display)
        kb_display = None
        _kb_handle = None
        stop_proc_group(sway)
        sway = None

        # 7. Short screen (1280x720): 6 reminders + MediaCard + Snooze all picker open + 20 history items.
        (root / 'shell.qml').write_text(UI_SHELL_QML)
        sub720 = work / 'ui720'
        sub720.mkdir(exist_ok=True)
        sway, env720, _rt720, _xdg720 = start_bench(sub720, width=1280, height=720)
        env720 = dict(env720, QS_REMINDERS_SOCKET=str(sock_path))
        prev_subs = server.subscriptions
        qs_proc, pid = start_qs(root, env720, sub720 / 'qs-720-clean.log')
        wait_for(lambda: server.subscriptions > prev_subs, '720p clean shell connected', timeout=5)

        def ipc720(method, *args):
            return run('qs', 'ipc', '--pid', pid, 'call', 'reminder-test', method, *map(str, args), env=env720)

        def ui720():
            return json.loads(ipc720('uiState'))

        many = [make_reminder(f'm{i}', title=f'Meeting {i}', location=f'Room {i}', location_url=f'https://meet.example/{i}', calendar=i % 3, start_offset_min=10 * i) for i in range(6)]
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': many})
        wait_for(lambda: ui720()['remindersCount'] == 6, '6 reminders on 720p')

        # C-M11 + Phase 5c: 720p popup with bulk picker open stays on-screen below the bar (<= 720 - exclusiveZone),
        # both alone and with 4 overflowing D-Bus notifications; priority reminder actions stay visible & clickable and
        # excess notifications scroll cleanly inside a bounded Flickable.
        assert ipc720('clickButton', 'popup', 'Snooze all', '0') == 'true'
        wait_for(lambda: ui720()['popupBulkPickerOpen'] is True, '720p popup bulk picker open')
        time.sleep(0.15)
        st_pop720 = ui720()
        max_onscreen = 720 - st_pop720['exclusiveZone']
        assert 0 < st_pop720['reminderPopupHeight'] <= max_onscreen, st_pop720
        assert 0 < st_pop720['popupsImplicitHeight'] <= max_onscreen, st_pop720
        assert st_pop720['reminderPopupY'] >= 0, st_pop720
        assert st_pop720['popupsImplicitWidth'] == st_pop720['cardWidth'] and st_pop720['notifsFlick'] is None, st_pop720

        # Send 4 native D-Bus notifications alongside the 6 reminders + open Snooze all picker.
        for i in range(4):
            run(
                '/usr/bin/gdbus', 'call', '--session', '--dest', 'org.freedesktop.Notifications',
                '--object-path', '/org/freedesktop/Notifications', '--method', 'org.freedesktop.Notifications.Notify',
                'Overflow720', '0', 'dialog-information', f'Overflow Notif {i}', f'Body line for overflow notification {i}', '[]', '{}', '15000',
                env=env720,
            )
        wait_for(lambda: ui720()['notifsPopups'] == 4 and ui720()['notifsFlick'] is not None, '4 notifications on 720p')
        time.sleep(0.15)
        st_ov = ui720()
        assert 0 < st_ov['popupsImplicitHeight'] <= max_onscreen, st_ov
        assert 0 < st_ov['popupsWindowHeight'] <= max_onscreen, st_ov
        assert st_ov['reminderPopupY'] >= 0 and st_ov['reminderPopupY'] + st_ov['reminderPopupHeight'] <= st_ov['popupsWindowHeight'], st_ov
        # All priority reminder controls remain strictly within the visible popup window [0, popupsWindowHeight].
        for name in ('closeBtn', 'snoozeAll', 'dismissAll', 'preset15m', 'okBtn', 'field', 'firstSnooze', 'firstDismiss'):
            rect = st_ov['priorityRects'][name]
            assert rect is not None and rect['y'] >= 0 and rect['bottom'] <= st_ov['popupsWindowHeight'], (name, rect, st_ov['popupsWindowHeight'])
        # Priority reminder action (15m preset in Snooze all picker) stays clickable while notifications overflow.
        frame_idx = len(server.frames)
        assert ipc720('clickButton', 'popup', '15m', '0') == 'true'
        wait_for(lambda: len(server.frames) > frame_idx, '15m priority action clicked under 4 overflowing notifications')
        ov_req = server.frames[frame_idx]
        assert ov_req['op'] == 'snoozeAllReminders' and ov_req['minutes'] == 15, ov_req
        server.push_json({'kind': 'reply', 'id': ov_req['id'], 'ok': True, 'snoozed': 6, 'minutes': 15})
        wait_for(lambda: any(b['text'] == 'Snooze all' and b['enabled'] for b in ui720()['popupButtons']), 'bulk action re-enabled after reply')

        # Notifications container is bounded, scrollable with gutter, and excess notification #3 becomes reachable by scrolling.
        nf = st_ov['notifsFlick']
        assert nf['y'] + nf['height'] <= st_ov['popupsWindowHeight'] + 0.5, st_ov
        assert nf['contentHeight'] > nf['height'] and nf['interactive'] is True and nf['scrollbarVisible'] is True, nf
        assert nf['width'] == st_ov['cardWidth'] + st_ov['scrollbarWidth'], st_ov
        last_card_before = [c for c in st_ov['notifCards'] if c['summary'] == 'Overflow Notif 3'][0]
        assert last_card_before['bottomInFlick'] > nf['height'], (last_card_before, nf)
        assert ipc720('wheelNotifs') == 'true'
        wait_for(lambda: ui720()['notifsFlick']['contentY'] > 0, 'notifsFlick scrolled by mouse wheel')
        nf_end = ui720()['notifsFlick']
        assert ipc720('scrollNotifs', str(nf_end['contentHeight'] - nf_end['height'])) == 'true'
        wait_for(
            lambda: (lambda s: any(c['summary'] == 'Overflow Notif 3' and c['yInFlick'] >= 0 and c['bottomInFlick'] <= s['notifsFlick']['height'] + 0.5 for c in s['notifCards']))(ui720()),
            '4th overflowing notification scrolled into view',
        )
        # Middle-clicking the 4th scrolled notification closes only it without touching reminders.
        assert ipc720('middleClickNotifCard', 'Overflow Notif 3') == 'true'
        wait_for(lambda: ui720()['notifsPopups'] == 3, 'scrolled 4th notification dismissed by middle-click')
        assert ui720()['remindersPopupCount'] == 6 and ui720()['popupBulkPickerOpen'] is True, ui720()
        wait_for(
            lambda: (lambda f: f is not None and f['contentY'] <= max(0.0, f['contentHeight'] - f['height']) + 0.5)(ui720()['notifsFlick']),
            'notifsFlick contentY clamped after dismissal',
        )
        # Closing all notifications hides notifsFlick and restores window width to cardWidth (no empty gutter).
        ipc720('closeAllNotifs')
        wait_for(lambda: ui720()['notifsPopups'] == 0 and ui720()['notifsFlick'] is None, 'all overflowing notifications closed')
        wait_for(lambda: ui720()['popupsImplicitWidth'] == ui720()['cardWidth'], 'window width restored to cardWidth')
        ipc720('pressEscape', 'popup')
        wait_for(lambda: ui720()['popupBulkPickerOpen'] is False, '720p popup bulk picker closed')

        # Notifications-only overflow on 720p (0 reminders + 7 normal + 1 critical): capped <= 655px, scrollable, critical pinned at top.
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': []})
        wait_for(lambda: ui720()['remindersCount'] == 0, 'reminders cleared for notifications-only overflow')
        for i in range(7):
            run(
                '/usr/bin/gdbus', 'call', '--session', '--dest', 'org.freedesktop.Notifications',
                '--object-path', '/org/freedesktop/Notifications', '--method', 'org.freedesktop.Notifications.Notify',
                'Burst720', '0', 'dialog-information', f'Burst {i}', f'Body {i}', '[]', '{}', '15000',
                env=env720,
            )
        run(
            '/usr/bin/gdbus', 'call', '--session', '--dest', 'org.freedesktop.Notifications',
            '--object-path', '/org/freedesktop/Notifications', '--method', 'org.freedesktop.Notifications.Notify',
            'Burst720', '0', 'dialog-warning', 'Critical Top', 'Urgent body', '[]', '{"urgency": <byte 2>}', '0',
            env=env720,
        )
        wait_for(lambda: ui720()['notifsPopups'] == 8 and ui720()['notifsFlick'] is not None, '8 notifications on 720p')
        st_nonly = ui720()
        assert 0 < st_nonly['popupsImplicitHeight'] <= max_onscreen and st_nonly['popupsWindowHeight'] <= max_onscreen, st_nonly
        assert st_nonly['notifsFlick']['scrollbarVisible'] is True and st_nonly['notifsFlick']['contentHeight'] > st_nonly['notifsFlick']['height'], st_nonly
        crit_card = [c for c in st_nonly['notifCards'] if c['summary'] == 'Critical Top'][0]
        assert abs(crit_card['yInFlick']) < 1.0 and crit_card['bottomInFlick'] <= st_nonly['notifsFlick']['height'], crit_card
        ipc720('closeAllNotifs')
        wait_for(lambda: ui720()['notifsPopups'] == 0, 'cleared 8 notifications')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': many})
        wait_for(lambda: ui720()['remindersPopupCount'] == 6, 'restored 6 reminders on 720p')

        # C-M6 + ScriptModel in-place update probe: same key updates title/location/locationUrl/canSnooze while preserving typed text and scroll position.
        assert ipc720('clickButton', 'popup', 'Snooze', '0') == 'true'
        wait_for(lambda: ui720()['popupOpenPicker'] == 'm0', 'm0 picker open for in-place update')
        assert ipc720('setCustomAmount', 'popup', '42') == 'true'
        assert ipc720('scrollRemindersList', 'popup', '60') == 'true'
        wait_for(lambda: ui720()['popupListFlick']['contentY'] >= 59 and ui720()['popupFieldText'] == '42', 'typed 42 and scrolled to 60')
        # Identical snapshot keeps typed text & scroll position.
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': many})
        time.sleep(0.15)
        st_same = ui720()
        assert st_same['popupFieldText'] == '42' and st_same['popupListFlick']['contentY'] >= 59, st_same
        # Updated fields on m0 and m1 (same keys) update text/color/clickable/enabled in place while preserving typed text & scroll position.
        many_upd = list(many)
        many_upd[0] = make_reminder('m0', title='UPDATED Meeting 0', location='New Room 0', location_url='', calendar=0, start_offset_min=0)
        many_upd[1] = make_reminder('m1', title='UPDATED Meeting 1', location='Room 1', location_url='https://meet.example/1', can_snooze=False, calendar=1, start_offset_min=10)
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': many_upd})
        wait_for(lambda: any(t['text'] == 'UPDATED Meeting 0' for t in ui720()['popupTexts']), 'in-place title updated')
        st_upd = ui720()
        assert st_upd['popupFieldText'] == '42' and st_upd['popupListFlick']['contentY'] >= 59, st_upd
        new_loc = [t for t in st_upd['popupTexts'] if t['text'] == 'New Room 0']
        assert new_loc and new_loc[0]['clickable'] is False and new_loc[0]['color'] == st_upd['secondaryTextColor'], new_loc
        sbtns_upd = [b for b in st_upd['popupButtons'] if b['text'] == 'Snooze']
        assert sbtns_upd[0]['enabled'] is True and sbtns_upd[1]['enabled'] is False, sbtns_upd
        ipc720('pressEscape', 'popup')
        wait_for(lambda: ui720()['popupOpenPicker'] == '', 'm0 picker closed after in-place update')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': many})
        wait_for(lambda: any(t['text'] == 'Meeting 0' for t in ui720()['popupTexts']), 'restored many on 720p')

        ipc720('setMedia', 'true')
        ipc720('fillHistory', '20')
        ipc720('openPanel')
        wait_for(lambda: ui720()['panelVisible'] and ui720()['notifsHistory'] == 20, '720p panel open with 20 history items')
        assert ipc720('clickButton', 'panel', 'Snooze all', '0') == 'true'
        wait_for(lambda: ui720()['panelBulkPickerOpen'] is True and ui720()['panelOpenPicker'] == '', '720p Snooze all picker open')
        st720 = ui720()
        assert st720['screenHeight'] == 720, st720
        assert st720['historyHeight'] >= st720['maxListHeight'] / 2, st720
        assert st720['outerContentHeight'] > st720['outerHeight'], st720

        # 8. listFlick scroll clamping: scroll down in a long list, then shrink by closing per-item picker and dismissing items -> contentY clamps back to <= max(0, contentHeight - height) / 0.
        assert ipc720('clickButton', 'panel', 'Snooze', '0') == 'true'
        wait_for(lambda: ui720()['panelOpenPicker'] == 'm0', '720p per-item Snooze picker open on m0')
        flick_open = ui720()['panelListFlick']
        assert flick_open and flick_open['contentHeight'] > flick_open['height'], flick_open
        scroll_target = flick_open['contentHeight'] - flick_open['height']
        assert ipc720('scrollRemindersList', 'panel', str(scroll_target)) == 'true'
        wait_for(lambda: ui720()['panelListFlick']['contentY'] > 0, 'listFlick scrolled down')
        assert ipc720('pressEscapeInField', 'panel') == 'true'
        wait_for(lambda: ui720()['panelOpenPicker'] == '', '720p picker closed')
        wait_for(
            lambda: (lambda f: f is not None and f['contentY'] <= max(0.0, f['contentHeight'] - f['height']) + 0.5)(ui720()['panelListFlick']),
            'contentY clamped after closing picker',
        )

        # Scroll down again in the 6-item list, then shrink to 2 items (still scrollable) and to 1 item -> contentY clamps to <= max(0, contentHeight - height) and 0.
        flick_6 = ui720()['panelListFlick']
        assert flick_6['contentHeight'] > flick_6['height'], flick_6
        assert ipc720('scrollRemindersList', 'panel', str(flick_6['contentHeight'] - flick_6['height'])) == 'true'
        wait_for(lambda: ui720()['panelListFlick']['contentY'] > 0, 'listFlick scrolled down before dismiss')
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': many[:2]})
        wait_for(lambda: ui720()['panelItemCount'] == 2, 'list shrunk to 2 reminders')
        wait_for(
            lambda: (lambda f: f is not None and f['contentY'] <= max(0.0, f['contentHeight'] - f['height']) + 0.5)(ui720()['panelListFlick']),
            'contentY clamped after shrinking to 2 reminders',
        )
        server.push_json({'kind': 'reminders', 'defaultSnoozeMinutes': 5, 'maxSnoozeMonths': 1, 'reminders': [many[0]]})
        wait_for(lambda: ui720()['panelItemCount'] == 1, 'list shrunk to 1 reminder')
        wait_for(lambda: ui720()['panelListFlick']['contentY'] == 0, 'contentY clamped to 0 after dismissing items')

        assert_clean_log(sub720 / 'qs-720-clean.log')
        print('PASS UI suite: lazy Loaders, popup & bell card, PlainText & URL safety, DND breakthrough, clock timer gating, keyboardFocus, SnoozePicker validation/cap/reset/error, Escape & focus restore, remote dismiss, tuck/scoped/filtered bulk, proto/__all__ keys, multiline location, Details & locationUrl close, right-click coexistence, reload persistence, 720p popup cap & in-place update & scroll, 0 warnings')
    finally:
        if server is not None:
            try:
                server.stop()
            except Exception:
                pass
        disconnect_display(kb_display)
        kb_display = None
        _kb_handle = None
        stop_proc_group(qs_proc)
        stop_proc_group(sway)
        unmount_portal_doc(sub / 'r')
        unmount_portal_doc(work / 'ui720/r')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service-only', action='store_true', help='Run only service-level contract tests')
    parser.add_argument('--shots', type=Path, help='Save UI verification screenshots to directory')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='qsr-', dir='/tmp') as tmp:
        work = Path(tmp)
        try:
            test_service_only(work)
            if not args.service_only:
                test_ui_interactions(work, args.shots)
        except Exception:
            for log in sorted(work.rglob('*.log')):
                print(f'=== {log.relative_to(work)} ===')
                print(log.read_text()[-15000:])
            raise


if __name__ == '__main__':
    main()
