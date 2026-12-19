import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services
import qs.modules.controls

// Centre de notifications (ta demande du 2026-10-16) : cloche du tray. Historique (100 dernières, la plus récente en haut),
// effacement une par une ou tout ; interrupteur : notifications affichées, ou « ne pas déranger » (seules les critiques
// s'affichent, les autres arrivent ici). Lignes : NotificationRow.qml. Non vues (expirées sans toi, ou reçues pendant « ne pas
// déranger ») : en-tête en `green`, et point bleu sur la cloche jusqu'à la fermeture du centre. En tête : carte du média en
// cours (MediaCard.qml), puis limites des agents de code (AgentUsageCard.qml).
Panel {
    id: root

    // Lignes créées au premier affichage seulement, figées panneau fermé (zéro travail caché à l'arrivée ou au marquage
    // des notifications) et synchronisées de façon incrémentale à la réouverture via ScriptModel (`objectProp: "key"`).
    property var displayedHistory: []
    property bool historyDirty: true

    readonly property bool remindersExpanded: remindersLoader.item?.expanded ?? false

    function syncHistory(): void {
        historyDirty = false;
        displayedHistory = [...Notifs.history].reverse();
    }

    Component.onCompleted: {
        if (visible)
            syncHistory();
    }

    Connections {
        target: Notifs
        function onHistoryChanged(): void {
            if (root.visible) {
                root.syncHistory();
            } else if (Notifs.history.length === 0) {
                root.historyDirty = false;
                root.displayedHistory = [];
            } else {
                root.historyDirty = true;
            }
        }
    }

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
        if (visible) {
            if (historyDirty)
                syncHistory();
            historyList.contentY = historyList.originY;
        }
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

        PanelScrollView {
            id: historyList
            visible: Notifs.history.length > 0
            maxHeight: Math.max(
                Reminders.active.length > 0 ? Math.floor(Theme.panel.maxListHeight / 2) : 0,
                root.availableContentHeight - controls.implicitHeight - Theme.panel.spacing)
            contentSpacing: 0

            Repeater {
                model: ScriptModel {
                    values: root.displayedHistory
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
