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

    screen: target
    visible: (Notifs.popups.length > 0 || Reminders.popups.length > 0) && target !== null
    onVisibleChanged: {
        Notifs.hovered = false;
        if (!visible)
            popupReminders.closePicker();
    }

    WlrLayershell.namespace: "quickshell-notifications"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: !Session.lockActive && popupReminders.editing ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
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
            visible: Reminders.popups.length > 0
            onVisibleChanged: if (!visible) popupReminders.closePicker()
            implicitWidth: Theme.notification.width + 3 * Theme.notification.border
            implicitHeight: popupReminders.implicitHeight + 2 * Theme.notification.paddingV + 2 * Theme.notification.border
            color: Theme.notification.background
            border.width: Theme.notification.border
            border.color: Theme.notification.frameCritical
            radius: Theme.notification.radius

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.MiddleButton | Qt.RightButton
                onClicked: mouse => {
                    if (mouse.button === Qt.RightButton)
                        Notifs.closeAll();
                    Reminders.tuckAll();
                }
            }

            RemindersList {
                id: popupReminders
                anchors {
                    left: parent.left
                    right: parent.right
                    top: parent.top
                    topMargin: Theme.notification.paddingV + Theme.notification.border
                    leftMargin: Theme.panel.padding + Theme.notification.border
                    rightMargin: Theme.panel.padding + Theme.notification.border
                }
                items: Reminders.popups
                showClose: true
                maxListHeight: Math.min(Theme.notification.maxHeight,
                    Math.max(Theme.notification.iconSize, Math.floor((root.target?.height ?? Theme.notification.maxHeight) * 0.6)))
                onCloseRequested: Reminders.tuckAll()
            }
        }

        Repeater {
            model: ScriptModel {
                values: [...Notifs.popups]
            }

            NotificationCard {}
        }

        // Délais suspendus tant que le pointeur est sur les notifications (Dunst).
        HoverHandler {
            onHoveredChanged: Notifs.hovered = hovered
        }
    }
}
