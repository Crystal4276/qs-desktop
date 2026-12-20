import QtQuick
import QtQuick.Controls.Basic as Controls
import Quickshell
import Quickshell.Wayland
import qs.config
import qs.services

// Notifications affichées, empilées dans le coin bas-droit (dunstrc : origin bottom-right, offset 4x4, gap 20) de l'écran
// choisi par la config machine (`notificationsOutput` : "primary" ou description d'écran), l'écran principal à défaut.
// Hauteur bornée à l'espace disponible sous la barre : les rappels (actions prioritaires) restent accessibles en tête et
// les notifications ordinaires en excédent défilent dans une zone bornée.
PanelWindow {
    id: root

    readonly property string outputName: {
        const wanted = Settings.notificationsOutput;
        const described = wanted !== "primary" ? Compositor.outputs.find(o => o.description === wanted) : null;
        return (described ?? Outputs.primary)?.name ?? "";
    }

    readonly property ShellScreen target: Quickshell.screens.find(s => s.name === outputName) ?? null
    readonly property int cardWidth: Theme.notification.width + 3 * Theme.notification.border
    readonly property real availableHeight: Math.max(0,
        (target?.height ?? Theme.notification.maxHeight) - Theme.bar.exclusiveZone - 2 * Theme.notification.offset)
    readonly property bool hasReminders: remindersLoader.active
    readonly property bool hasNotifs: Notifs.popups.length > 0
    readonly property real reminderChrome: 2 * Theme.notification.paddingV + 2 * Theme.notification.border
        + (remindersLoader.item?.chromeHeight ?? 0)
    // Rappels prioritaires : bornés indépendamment des notifications (acyclique), puis l'espace restant revient aux
    // notifications ordinaires (défilantes si elles dépassent).
    readonly property real maxReminderHeight: Math.min(
        availableHeight,
        Math.max(reminderChrome + Theme.notification.iconSize, Math.floor(availableHeight * 0.6)))
    readonly property real maxReminderListHeight: Math.min(
        Theme.notification.maxHeight,
        Math.max(0, maxReminderHeight - reminderChrome))
    readonly property real maxNotifsHeight: Math.floor(Math.max(0,
        availableHeight - (hasReminders ? reminderPopup.implicitHeight + Theme.notification.gap : 0)))
    readonly property bool notifsVisible: hasNotifs && maxNotifsHeight > 0
    readonly property bool notifsScrollable: notifsVisible && Math.ceil(notifsColumn.implicitHeight) > maxNotifsHeight

    function updateHovered(): void {
        Notifs.hovered = visible && (columnHover.hovered || notifsScrollbar.pressed);
    }

    screen: target
    visible: (Notifs.popups.length > 0 || Reminders.popups.length > 0) && target !== null
    onVisibleChanged: {
        updateHovered();
        if (!visible) {
            remindersLoader.item?.closePicker();
            notifsFlick.contentY = notifsFlick.originY;
        }
    }

    WlrLayershell.namespace: "quickshell-notifications"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: (remindersLoader.item?.editing ?? false) && !Session.lockActive
        ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
    anchors {
        bottom: true
        right: true
    }
    margins {
        bottom: Theme.notification.offset
        right: Theme.notification.offset
    }
    exclusiveZone: 0
    color: "transparent"
    // Masque limité aux surfaces visibles : les zones vides (écart vertical, gouttière libre à droite des rappels)
    // laissent passer les clics vers le bureau.
    mask: Region {
        Region { item: reminderPopup.visible ? reminderPopup : null }
        Region { item: notifsFlick.visible ? notifsFlick : null }
    }
    implicitWidth: column.implicitWidth
    implicitHeight: Math.min(availableHeight, column.implicitHeight)

    Column {
        id: column
        spacing: Theme.notification.gap

        Rectangle {
            id: reminderPopup
            visible: remindersLoader.active
            onVisibleChanged: if (!visible) remindersLoader.item?.closePicker()
            implicitWidth: root.cardWidth
            implicitHeight: (remindersLoader.item?.implicitHeight ?? 0)
                + 2 * Theme.notification.paddingV + 2 * Theme.notification.border
            color: Theme.notification.background
            border.width: Theme.notification.border
            border.color: Theme.notification.frameCritical
            radius: Theme.notification.radius

            Keys.onEscapePressed: event => {
                if (remindersLoader.item?.expanded) {
                    remindersLoader.item.closePicker();
                    event.accepted = true;
                } else {
                    event.accepted = false;
                }
            }

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.MiddleButton | Qt.RightButton
                onClicked: mouse => {
                    if (mouse.button === Qt.RightButton)
                        Notifs.closeAll();
                    Reminders.tuckAll();
                }
            }

            Loader {
                id: remindersLoader
                anchors {
                    left: parent.left
                    right: parent.right
                    top: parent.top
                    topMargin: Theme.notification.paddingV + Theme.notification.border
                    leftMargin: Theme.panel.padding + Theme.notification.border
                    rightMargin: Theme.panel.padding + Theme.notification.border
                }
                active: root.visible && Reminders.popups.length > 0
                visible: active
                source: "../bar/RemindersList.qml"

                Binding {
                    when: remindersLoader.item !== null
                    target: remindersLoader.item
                    property: "showClose"
                    value: true
                }
                Binding {
                    when: remindersLoader.item !== null
                    target: remindersLoader.item
                    property: "maxListHeight"
                    value: root.maxReminderListHeight
                }
                Binding {
                    when: remindersLoader.item !== null
                    target: remindersLoader.item
                    property: "items"
                    value: Reminders.popups
                }
                Connections {
                    target: remindersLoader.item
                    function onCloseRequested(): void {
                        Reminders.tuckAll();
                    }
                }
            }
        }

        Flickable {
            id: notifsFlick
            visible: root.notifsVisible
            implicitWidth: root.cardWidth + (root.notifsScrollable ? Theme.notificationCentre.scrollbarWidth : 0)
            implicitHeight: Math.min(Math.ceil(notifsColumn.implicitHeight), Math.floor(root.maxNotifsHeight))
            contentWidth: root.cardWidth
            contentHeight: Math.ceil(notifsColumn.implicitHeight)
            clip: true
            interactive: root.notifsScrollable
            flickableDirection: Flickable.VerticalFlick
            boundsBehavior: Flickable.StopAtBounds

            function clampPosition(): void {
                contentY = Math.max(originY, Math.min(contentY, originY + Math.max(0, contentHeight - height)));
            }
            onContentHeightChanged: Qt.callLater(clampPosition)
            onHeightChanged: Qt.callLater(clampPosition)
            onVisibleChanged: {
                if (!visible)
                    contentY = originY;
            }

            Controls.ScrollBar.vertical: Controls.ScrollBar {
                id: notifsScrollbar
                visible: root.notifsScrollable
                policy: Controls.ScrollBar.AlwaysOn
                implicitWidth: Theme.notificationCentre.scrollbarWidth
                padding: Theme.notificationCentre.scrollbarInset
                minimumSize: Math.min(1, Theme.notificationCentre.scrollbarMinLength / Math.max(1, availableHeight))
                hoverEnabled: true
                onPressedChanged: root.updateHovered()
                background: null
                contentItem: Rectangle {
                    radius: width / 2
                    color: notifsScrollbar.hovered || notifsScrollbar.pressed
                        ? Theme.notificationCentre.scrollbarHover : Theme.notificationCentre.scrollbar
                }
            }

            Column {
                id: notifsColumn
                width: root.cardWidth
                spacing: Theme.notification.gap

                Repeater {
                    model: ScriptModel {
                        values: [...Notifs.popups]
                    }

                    NotificationCard {}
                }
            }
        }

        // Délais suspendus tant que le pointeur est sur les notifications (Dunst).
        HoverHandler {
            id: columnHover
            onHoveredChanged: root.updateHovered()
        }
    }
}
