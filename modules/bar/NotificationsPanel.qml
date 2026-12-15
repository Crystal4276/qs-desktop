import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Controls
import Quickshell
import qs.config
import qs.services

// Centre de notifications (ta demande du 2026-10-16) : cloche du tray. Historique (100 dernières, la plus récente en haut),
// effacement une par une ou tout ; interrupteur : notifications affichées, ou « ne pas déranger » (seules les critiques
// s'affichent, les autres arrivent ici). Lignes : NotificationRow.qml. Non vues (expirées sans toi, ou reçues pendant « ne pas
// déranger ») : en-tête en `green`, et point bleu sur la cloche jusqu'à la fermeture du centre. En tête : carte du média en
// cours (MediaCard.qml), puis limites des agents de code (AgentUsageCard.qml).
Panel {
    id: root

    readonly property bool remindersExpanded: remindersLoader.item?.expanded ?? false

    title: "Notifications"
    hasSwitch: true
    switchChecked: !Notifs.doNotDisturb
    holdOpen: remindersExpanded
    onSwitchToggled: checked => Notifs.setDoNotDisturb(!checked)

    // Focus perdu (sélecteur fermé/désactivé, ligne retirée ou liste déchargée) : reprend le clavier (Échap, flèches), comme AppMenuPanel.qml.
    function keepKeyboard(): void {
        if (!visible || previewing || !frameItem)
            return;
        for (let a = frameItem.focusedItem; a; a = a.parent) {
            if (a === frameItem)
                return;
        }
        ((remindersExpanded && remindersLoader.item) ? remindersLoader.item : frameItem).forceActiveFocus();
    }

    Connections {
        target: root.frameItem
        function onFocusedItemChanged(): void {
            if (root.visible && !root.previewing && root.keyboardActive)
                Qt.callLater(root.keepKeyboard);
        }
    }

    onRemindersExpandedChanged: {
        if (!remindersExpanded && visible && !previewing)
            Qt.callLater(root.keepKeyboard);
    }

    // Pas après un simple aperçu au survol de la cloche (Panel.qml, `wasPinned`).
    onVisibleChanged: {
        if (visible)
            historyList.contentY = historyList.originY;
        if (!visible) {
            remindersLoader.item?.closePicker();
            if (wasPinned)
                Notifs.markSeen();
        }
    }

    // Heure relative des lignes : rafraîchie toutes les 30 s, panneau ouvert.
    property real now: Date.now()

    Timer {
        running: root.visible
        interval: 30000
        repeat: true
        triggeredOnStart: true
        onTriggered: root.now = Date.now()
    }

    ColumnLayout {
        Layout.fillWidth: true
        spacing: Theme.panel.spacing

        ColumnLayout {
            id: controls
            Layout.fillWidth: true
            spacing: Theme.panel.spacing

            // Commandes fixes pendant le défilement de l'historique.
            PanelCard {
                visible: remindersLoader.active

                Loader {
                    id: remindersLoader
                    active: root.visible && Reminders.active.length > 0
                    visible: active
                    Layout.fillWidth: true
                    Layout.preferredHeight: active ? -1 : 0
                    source: "RemindersList.qml"
                    onActiveChanged: if (!active) Qt.callLater(root.keepKeyboard)
                    Keys.onEscapePressed: event => {
                        if (item?.expanded) {
                            item.closePicker();
                            event.accepted = true;
                        } else {
                            event.accepted = false;
                        }
                    }

                    Binding {
                        when: remindersLoader.item !== null
                        target: remindersLoader.item
                        property: "now"
                        value: root.now
                    }
                    Binding {
                        when: remindersLoader.item !== null
                        target: remindersLoader.item
                        property: "showClose"
                        value: false
                    }
                    Binding {
                        when: remindersLoader.item !== null
                        target: remindersLoader.item
                        property: "maxListHeight"
                        value: Math.min(Theme.panel.maxListHeight,
                            Math.max(Theme.notification.iconSize, Math.floor(root.availableContentHeight / 3)))
                    }
                    Binding {
                        when: remindersLoader.item !== null
                        target: remindersLoader.item
                        property: "items"
                        value: Reminders.active
                    }
                    Connections {
                        target: remindersLoader.item
                        function onOpened(): void {
                            root.close();
                        }
                    }
                }
            }

            MediaCard {}

            AgentUsageCard {
                now: root.now
            }

            PanelSection {
                visible: Notifs.doNotDisturb
                text: "Do not disturb · only critical notifications pop up"
                wrapMode: Text.WordWrap
            }

            RowLayout {
                Layout.fillWidth: true

                PanelSection {
                    text: Notifs.history.length === 0 ? "No notifications" : `Recent · ${Notifs.history.length}`
                }

                PanelButton {
                    visible: Notifs.history.length > 0
                    text: "Clear all"
                    onClicked: Notifs.clearHistory()
                }
            }
        }

        Flickable {
            id: historyList
            visible: Notifs.history.length > 0
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, Math.max(
                Reminders.active.length > 0 ? Math.floor(Theme.panel.maxListHeight / 2) : 0,
                root.availableContentHeight - controls.implicitHeight - Theme.panel.spacing))
            contentHeight: list.implicitHeight
            clip: true
            interactive: contentHeight > height
            boundsBehavior: Flickable.StopAtBounds

            // Suppression, repli ou écran plus grand : ne pas laisser une fin de liste vide.
            function clampPosition(): void {
                contentY = Math.max(originY, Math.min(contentY, originY + Math.max(0, contentHeight - height)));
            }
            onContentHeightChanged: Qt.callLater(clampPosition)
            onHeightChanged: Qt.callLater(clampPosition)

            Controls.ScrollBar.vertical: Controls.ScrollBar {
                id: scrollbar
                visible: historyList.contentHeight > historyList.height && historyList.height > 0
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
                id: list
                // Gouttière constante : pas de changement de largeur lors de l'apparition du curseur.
                width: historyList.width - Theme.notificationCentre.scrollbarWidth
                spacing: 0

                Repeater {
                    model: ScriptModel {
                        values: [...Notifs.history].reverse()
                        objectProp: "key"
                    }

                    NotificationRow {
                        required property var modelData
                        entry: modelData
                        now: root.now
                    }
                }
            }
        }
    }
}
