import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.config
import qs.modules.bar
import qs.services

// Notifications affichées, empilées dans le coin bas-droit (dunstrc : origin bottom-right, offset 4x4, gap 20) de l'écran
// choisi par la config machine (`notificationsOutput` : "primary" ou description d'écran), l'écran principal à défaut.
PanelWindow {
    id: root

    readonly property string outputName: {
        const wanted = Settings.notificationsOutput;
        const described = wanted !== "primary" ? Compositor.outputs.find(o => o.description === wanted) : null;
        return (described ?? Outputs.primary)?.name ?? "";
    }

    readonly property ShellScreen target: Quickshell.screens.find(s => s.name === outputName) ?? null
    readonly property real availableHeight: Math.max(0,
        (target?.height ?? Theme.notification.maxHeight) - Theme.bar.exclusiveZone - 2 * Theme.notification.offset)
    readonly property real notifsHeight: Notifs.popups.length > 0 ? notifsColumn.implicitHeight + Theme.notification.gap : 0
    readonly property real reminderChrome: 2 * Theme.notification.paddingV + 2 * Theme.notification.border
        + (remindersLoader.item?.chromeHeight ?? 0)
    readonly property real maxReminderListHeight: Math.max(Theme.notification.iconSize, Math.min(
        Theme.notification.maxHeight,
        Math.min(Math.floor(availableHeight * 0.6), availableHeight - notifsHeight) - reminderChrome))

    screen: target
    visible: (Notifs.popups.length > 0 || Reminders.popups.length > 0) && target !== null
    onVisibleChanged: {
        Notifs.hovered = false;
        if (!visible)
            remindersLoader.item?.closePicker();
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
    implicitWidth: column.implicitWidth
    implicitHeight: column.implicitHeight

    Column {
        id: column
        spacing: Theme.notification.gap

        Rectangle {
            id: reminderPopup
            visible: remindersLoader.active
            onVisibleChanged: if (!visible) remindersLoader.item?.closePicker()
            implicitWidth: Theme.notification.width + 3 * Theme.notification.border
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

        Column {
            id: notifsColumn
            visible: Notifs.popups.length > 0
            spacing: Theme.notification.gap

            Repeater {
                model: ScriptModel {
                    values: [...Notifs.popups]
                }

                NotificationCard {}
            }
        }

        // Délais suspendus tant que le pointeur est sur les notifications (Dunst).
        HoverHandler {
            onHoveredChanged: Notifs.hovered = hovered
        }
    }
}
