import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Controls
import Quickshell
import qs.config
import qs.services

// Liste groupée des rappels calendrier Thunderbird (partagée entre popup et panneau de la cloche).
ColumnLayout {
    id: root

    property var items: []
    property bool showClose: false
    property real maxListHeight: Theme.panel.maxListHeight
    property real now: 0
    property string openPicker: ""
    property bool bulkPickerOpen: false
    readonly property bool expanded: openPicker !== "" || bulkPickerOpen
    readonly property bool editing: expanded
    readonly property bool hasReadOnly: items.some(r => !r.canSnooze)
    readonly property bool hasSnoozeable: items.some(r => r.canSnooze)
    // Fenêtre affichée (propriété attachée lue sur l'Item lui-même, comme MediaCard.qml).
    readonly property bool windowShown: QsWindow.window?.visible ?? false
    // Hauteur hors liste défilante (acyclique : ne dépend pas de maxListHeight).
    readonly property real chromeHeight: headerRow.implicitHeight
        + Theme.panel.spacing
        + (readOnlyLabel.visible ? readOnlyLabel.implicitHeight + Theme.panel.spacing : 0)
        + (bulkDivider.visible ? bulkDivider.implicitHeight + Theme.panel.spacing : 0)
        + (bulkRow.visible ? bulkRow.implicitHeight + Theme.panel.spacing : 0)
        + (bulkPicker.visible ? bulkPicker.implicitHeight + Theme.panel.spacing : 0)
        + (errorText.visible ? errorText.implicitHeight + Theme.panel.spacing : 0)

    property real localNow: Date.now()
    readonly property real clock: now > 0 ? now : localNow

    signal closeRequested()
    signal opened()

    function closePicker(): void {
        openPicker = "";
        bulkPickerOpen = false;
    }

    function handlePickerEnabled(loader: var): void {
        const nowEnabled = loader.item !== null && loader.item.enabled;
        const restored = !loader.wasEnabled && nowEnabled;
        loader.wasEnabled = nowEnabled;
        if (restored && loader.active && Reminders.lastError !== "" && !Session.lockActive) {
            Qt.callLater(() => {
                if (loader && loader.active && loader.item && loader.item.enabled && Reminders.lastError !== "" && !Session.lockActive)
                    loader.item.focusInput();
            });
        }
    }

    function parseDate(s: string, allDay: bool): var {
        if (!s)
            return null;
        const d = new Date(allDay && /^\d{4}-\d{2}-\d{2}$/.test(s) ? s + "T00:00" : s);
        return isNaN(d.getTime()) ? null : d;
    }

    function dayDiff(d: date, nowMs: real): int {
        const nowDate = new Date(nowMs);
        const todayMs = new Date(nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate()).getTime();
        const targetMs = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
        return Math.round((targetMs - todayMs) / 86400000);
    }

    function dayLabel(d: date, nowMs: real): string {
        const diff = dayDiff(d, nowMs);
        if (diff === 0)
            return "Today";
        if (diff === 1)
            return "Tomorrow";
        if (diff === -1)
            return "Yesterday";
        return Qt.formatDate(d, "d MMM");
    }

    function relativeLabel(d: date, nowMs: real): string {
        const diffMin = Math.round((d.getTime() - nowMs) / 60000);
        if (diffMin === 0)
            return "now";
        if (diffMin > 0 && diffMin < 60)
            return `in ${diffMin} min`;
        if (diffMin >= 60 && (dayDiff(d, nowMs) === 0 || diffMin < 12 * 60)) {
            const h = Math.floor(diffMin / 60);
            const m = diffMin % 60;
            return m > 0 ? `in ${h}h ${m}m` : `in ${h}h`;
        }
        if (diffMin < 0 && diffMin > -60)
            return `${-diffMin} min ago`;
        return dayLabel(d, nowMs);
    }

    function formatSchedule(item: var, nowMs: real): string {
        if (!item)
            return "";
        if (item.allDay) {
            const s = parseDate(item.start || item.alarmTime, true);
            if (!s)
                return "";
            const day = dayLabel(s, nowMs);
            return item.isTodo ? `Due ${day} · All day` : `All day · ${day}`;
        }
        const start = parseDate(item.start, false);
        const end = parseDate(item.end, false);
        const alarm = parseDate(item.alarmTime, false);
        const ref = start || end || alarm;
        if (!ref)
            return "";
        const hasRange = Boolean(start && end && end.getTime() > start.getTime());
        const timeStr = hasRange ? `${Qt.formatTime(start, "HH:mm")}–${Qt.formatTime(end, "HH:mm")}` : Qt.formatTime(ref, "HH:mm");
        const rel = relativeLabel(ref, nowMs);
        return `${item.isTodo && !hasRange ? "Due " : ""}${timeStr} · ${rel}`;
    }

    focus: true
    spacing: Theme.panel.spacing

    Keys.onEscapePressed: event => {
        if (root.expanded) {
            root.closePicker();
            event.accepted = true;
        } else {
            event.accepted = false;
        }
    }

    onItemsChanged: {
        if (bulkPickerOpen && (items.length <= 1 || !items.some(r => r.canSnooze)))
            bulkPickerOpen = false;
        if (openPicker !== "" && !items.some(r => r.key === openPicker && r.canSnooze))
            openPicker = "";
    }

    Timer {
        id: clockTimer
        running: root.visible && root.windowShown && root.items.length > 0 && root.now <= 0 && !Session.lockActive
        interval: 30000
        repeat: true
        triggeredOnStart: true
        onTriggered: root.localNow = Date.now()
    }

    TextMetrics {
        id: titleMetrics
        text: "Ay"
        font.family: Theme.font.text
        font.pixelSize: Theme.panel.smallFontSize
        font.bold: true
    }

    RowLayout {
        id: headerRow
        Layout.fillWidth: true
        spacing: Theme.panel.spacing

        PanelSection {
            text: root.items.length > 1 ? `Reminders · ${root.items.length}` : "Reminders"
            color: Theme.panel.title
            font.bold: true
        }

        GlyphButton {
            visible: root.showClose
            size: Theme.panel.iconSize
            glyphSize: Theme.panel.smallFontSize
            glyph: Theme.icon.close
            glyphColor: Theme.panel.secondaryText
            glyphHoverColor: Theme.panel.text
            hoverColor: Theme.panel.buttonHover
            onClicked: root.closeRequested()
        }
    }

    Flickable {
        id: listFlick
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(rows.implicitHeight, root.maxListHeight)
        contentHeight: rows.implicitHeight
        clip: true
        interactive: contentHeight > height
        boundsBehavior: Flickable.StopAtBounds

        function clampPosition(): void {
            contentY = Math.max(originY, Math.min(contentY, originY + Math.max(0, contentHeight - height)));
        }
        onContentHeightChanged: Qt.callLater(clampPosition)
        onHeightChanged: Qt.callLater(clampPosition)

        Controls.ScrollBar.vertical: Controls.ScrollBar {
            id: scrollbar
            visible: listFlick.contentHeight > listFlick.height && listFlick.height > 0
            policy: Controls.ScrollBar.AlwaysOn
            implicitWidth: Theme.notificationCentre.scrollbarWidth
            padding: Theme.notificationCentre.scrollbarInset
            minimumSize: Math.min(1, Theme.notificationCentre.scrollbarMinLength / Math.max(1, availableHeight))
            hoverEnabled: true
            background: null
            contentItem: Rectangle {
                radius: width / 2
                color: scrollbar.hovered || scrollbar.pressed
                    ? Theme.notificationCentre.scrollbarHover : Theme.notificationCentre.scrollbar
            }
        }

        ColumnLayout {
            id: rows
            // Gouttière constante : pas de boucle ni de changement de largeur lors de l'apparition du curseur.
            width: Math.max(0, listFlick.width - Theme.notificationCentre.scrollbarWidth)
            spacing: Theme.panel.spacing

            Repeater {
                model: ScriptModel {
                    values: root.items
                    objectProp: "key"
                }

                RowLayout {
                    id: row

                    required property var modelData
                    readonly property var r: modelData ?? ({
                        key: "",
                        title: "",
                        start: "",
                        end: "",
                        alarmTime: "",
                        allDay: false,
                        isTodo: false,
                        location: "",
                        locationUrl: "",
                        calendar: 0,
                        canSnooze: false
                    })
                    readonly property bool rowBusy: Reminders.isPending(r.key)

                    Layout.fillWidth: true
                    spacing: Theme.calendar.spacing

                    Rectangle {
                        Layout.alignment: Qt.AlignTop
                        Layout.topMargin: Math.max(0, Math.floor((titleMetrics.height - Theme.calendar.eventDot) / 2))
                        implicitWidth: Theme.calendar.eventDot
                        implicitHeight: Theme.calendar.eventDot
                        radius: Theme.calendar.eventDot / 2
                        color: Theme.calendar.calendars[Math.max(0, row.r.calendar) % Theme.calendar.calendars.length]
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: Math.floor(Theme.panel.spacing / 2)

                        Text {
                            Layout.fillWidth: true
                            text: row.r.title
                            textFormat: Text.PlainText
                            font.family: Theme.font.text
                            font.pixelSize: Theme.panel.smallFontSize
                            font.bold: true
                            color: Theme.panel.text
                            wrapMode: Text.Wrap
                            maximumLineCount: 2
                            elide: Text.ElideRight
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.formatSchedule(row.r, root.clock)
                            textFormat: Text.PlainText
                            font.family: Theme.font.text
                            font.pixelSize: Theme.panel.smallFontSize
                            font.features: { "tnum": 1 }
                            color: Theme.panel.secondaryText
                            elide: Text.ElideRight
                        }

                        Text {
                            visible: text !== ""
                            Layout.fillWidth: true
                            text: row.r.location.replace(/\s*\r?\n\s*/g, " ").trim()
                            textFormat: Text.PlainText
                            font.family: Theme.font.text
                            font.pixelSize: Theme.panel.smallFontSize
                            color: row.r.locationUrl !== "" ? Theme.panel.accent : Theme.panel.secondaryText
                            maximumLineCount: 1
                            elide: Text.ElideRight

                            MouseArea {
                                anchors.fill: parent
                                enabled: row.r.locationUrl !== ""
                                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: {
                                    const url = row.r.locationUrl;
                                    if (url === "")
                                        return;
                                    root.opened();
                                    Reminders.openUrl(url);
                                }
                            }
                        }

                        Flow {
                            Layout.fillWidth: true
                            Layout.topMargin: Math.floor(Theme.panel.spacing / 2)
                            spacing: Theme.panel.spacing

                            PanelButton {
                                text: "Snooze"
                                enabled: row.r.canSnooze && !row.rowBusy
                                checked: row.r.key !== "" && root.openPicker === row.r.key
                                onClicked: {
                                    if (row.r.key === "")
                                        return;
                                    const opening = root.openPicker !== row.r.key;
                                    root.openPicker = opening ? row.r.key : "";
                                    if (opening)
                                        root.bulkPickerOpen = false;
                                }
                            }

                            PanelButton {
                                text: "Dismiss"
                                enabled: !row.rowBusy
                                onClicked: Reminders.dismiss(row.r.key)
                            }

                            PanelButton {
                                text: "Details"
                                enabled: !row.rowBusy
                                onClicked: {
                                    const key = row.r.key;
                                    if (key === "")
                                        return;
                                    root.opened();
                                    Reminders.open(key);
                                }
                            }
                        }

                        Loader {
                            id: rowPicker
                            property bool wasEnabled: true
                            active: row.r.key !== "" && root.openPicker === row.r.key
                            visible: active
                            Layout.fillWidth: true
                            Layout.topMargin: active ? Math.floor(Theme.panel.spacing / 2) : 0
                            Layout.preferredHeight: active ? -1 : 0
                            source: "SnoozePicker.qml"
                            onLoaded: {
                                wasEnabled = item.enabled;
                                item.reset(Reminders.defaultSnoozeMinutes);
                                item.focusInput();
                            }

                            Binding {
                                when: rowPicker.item !== null
                                target: rowPicker.item
                                property: "enabled"
                                value: row.r.canSnooze && !row.rowBusy
                            }
                            Binding {
                                when: rowPicker.item !== null
                                target: rowPicker.item
                                property: "defaultMinutes"
                                value: Reminders.defaultSnoozeMinutes
                            }
                            Connections {
                                target: rowPicker.item
                                function onEnabledChanged(): void {
                                    root.handlePickerEnabled(rowPicker);
                                }
                                function onPicked(minutes: int): void {
                                    const key = row.r.key;
                                    if (key !== "")
                                        Reminders.snooze(key, minutes);
                                }
                                function onCancelled(): void {
                                    root.closePicker();
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    PanelSection {
        id: readOnlyLabel
        visible: root.hasReadOnly
        text: "Read-only calendar · snooze unavailable"
        wrapMode: Text.WordWrap
    }

    Rectangle {
        id: bulkDivider
        visible: root.items.length > 1
        Layout.fillWidth: true
        implicitHeight: Theme.panel.border
        color: Theme.panel.borderColor
    }

    RowLayout {
        id: bulkRow
        visible: root.items.length > 1
        Layout.fillWidth: true
        spacing: Theme.panel.spacing

        PanelButton {
            text: "Snooze all"
            enabled: root.hasSnoozeable && !Reminders.busyAll
            checked: root.bulkPickerOpen
            onClicked: {
                const opening = !root.bulkPickerOpen;
                root.bulkPickerOpen = opening;
                if (opening)
                    root.openPicker = "";
            }
        }

        PanelButton {
            text: "Dismiss all"
            enabled: !Reminders.busyAll
            onClicked: Reminders.dismissAll(root.items.map(r => r.key))
        }
    }

    Loader {
        id: bulkPicker
        property bool wasEnabled: true
        active: root.items.length > 1 && root.bulkPickerOpen
        visible: active
        Layout.fillWidth: true
        Layout.preferredHeight: active ? -1 : 0
        source: "SnoozePicker.qml"
        onLoaded: {
            wasEnabled = item.enabled;
            item.reset(Reminders.defaultSnoozeMinutes);
            item.focusInput();
        }

        Binding {
            when: bulkPicker.item !== null
            target: bulkPicker.item
            property: "enabled"
            value: root.hasSnoozeable && !Reminders.busyAll
        }
        Binding {
            when: bulkPicker.item !== null
            target: bulkPicker.item
            property: "defaultMinutes"
            value: Reminders.defaultSnoozeMinutes
        }
        Connections {
            target: bulkPicker.item
            function onEnabledChanged(): void {
                root.handlePickerEnabled(bulkPicker);
            }
            function onPicked(minutes: int): void {
                Reminders.snoozeAll(minutes, root.items.filter(r => r.canSnooze).map(r => r.key));
            }
            function onCancelled(): void {
                root.closePicker();
            }
        }
    }

    Text {
        id: errorText
        visible: Reminders.lastError !== ""
        Layout.fillWidth: true
        text: Reminders.lastError
        textFormat: Text.PlainText
        color: Theme.panel.warning
        font.family: Theme.font.text
        font.pixelSize: Theme.panel.smallFontSize
        wrapMode: Text.Wrap
        maximumLineCount: 4
        elide: Text.ElideRight
    }
}
