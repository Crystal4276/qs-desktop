import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Services.Pipewire
import qs.config
import qs.services

// Panneau audio (ton choix du 2026-10-16 : remplace pavucontrol au clic droit sur le volume) : interrupteur du son (muet),
// sortie et entrée par défaut en carte avec leur volume, clients multiroom Snapcast si actifs, niveau capté par chaque entrée
// (2026-10-26), volume par application ; réglages avancés dans pavucontrol.
Panel {
    id: root

    title: "Audio"
    hasSwitch: true
    switchChecked: !Audio.muted
    onSwitchToggled: checked => {
        if (Audio.muted === checked)
            Audio.toggleMute();
    }
    onVisibleChanged: if (visible) Snapcast.refresh()

    // Si une pièce focalisée passe hors ligne ou disparaît, rend le focus au cadre (Échap, flèches).
    function restoreFocus(): void {
        if (!root.pinned)
            return;
        for (let a = root.frameItem.focusedItem; a; a = a.parent)
            if (a === root.frameItem)
                return;
        root.frameItem.forceActiveFocus();
    }

    Connections {
        target: Snapcast
        function onClientIdsChanged() {
            Qt.callLater(root.restoreFocus);
        }
    }

    Timer {
        running: root.visible && Snapcast.available
        interval: 2000
        repeat: true
        onTriggered: Snapcast.refresh()
    }

    function appName(node: PwNode): string {
        return node.properties["application.name"] || node.description || node.name;
    }

    // Icône de l'application (nom d'icône annoncé, sinon nom du programme), icône audio générique à défaut.
    function appIcon(node: PwNode): string {
        const p = node.properties;
        const name = p["application.icon-name"] || p["application.process.binary"] || (p["application.name"] ?? "").toLowerCase();
        return Quickshell.iconPath(name, "audio-x-generic");
    }

    // --- Sortie ---
    PanelSection {
        text: "Output"
    }

    AudioDevices {
        withVolume: true
    }

    // --- Multiroom (Snapcast) ---
    PanelSection {
        visible: Snapcast.clientIds.length > 0
        text: Snapcast.playing ? "Multiroom · Playing" : "Multiroom"
    }

    PanelCard {
        visible: Snapcast.clientIds.length > 0

        Repeater {
            model: ScriptModel {
                values: Snapcast.clientIds
            }

            ColumnLayout {
                id: room

                required property string modelData
                readonly property var client: Snapcast.byId[modelData] ?? null
                readonly property bool online: client?.connected ?? false
                readonly property bool muted: client?.muted ?? false

                onOnlineChanged: if (!online) Qt.callLater(root.restoreFocus)
                visible: client !== null
                Layout.fillWidth: true
                spacing: Theme.levelMeter.gap

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.panel.spacing

                    StatusIcon {
                        icon: Theme.audio.speakersIcon
                        online: room.online
                        borderColor: Theme.panel.card
                    }

                    Text {
                        Layout.fillWidth: true
                        text: room.client?.name ?? ""
                        textFormat: Text.PlainText
                        font.family: Theme.font.text
                        font.pixelSize: Theme.panel.fontSize
                        color: room.online && !room.muted ? Theme.panel.accent : Theme.panel.text
                        elide: Text.ElideRight
                    }

                    PanelSection {
                        visible: !room.online
                        Layout.fillWidth: false
                        text: "Offline"
                    }

                    PanelSwitch {
                        visible: room.online
                        checked: !room.muted
                        onToggled: checked => Snapcast.setMuted(room.modelData, !checked)
                    }
                }

                RowLayout {
                    visible: room.online
                    Layout.fillWidth: true
                    spacing: Theme.panel.spacing

                    VolumeSlider {
                        Layout.fillWidth: true
                        inset: Theme.slider.knobSize / 2
                        value: (room.client?.percent ?? 0) / 100
                        onMoved: v => Snapcast.setVolume(room.modelData, Math.round(v * 100))
                    }

                    PercentLabel {
                        opacity: room.muted ? Theme.panel.disabledOpacity : 1
                        value: (room.client?.percent ?? 0) / 100
                    }
                }
            }
        }
    }

    // --- Entrée ---
    PanelSection {
        visible: Audio.sources.length > 0
        text: "Input"
    }

    AudioDevices {
        input: true
        withVolume: true
        monitoring: root.pinned   // pas en aperçu : survoler l'icône ne doit pas ouvrir les micros
    }

    // --- Applications ---
    PanelSection {
        visible: Audio.streams.length > 0
        text: "Applications"
    }

    Repeater {
        model: ScriptModel {
            values: Audio.streams
        }

        ColumnLayout {
            id: stream

            required property PwNode modelData

            Layout.fillWidth: true
            spacing: 0

            PanelRow {
                clickable: false
                icon: root.appIcon(stream.modelData)
                text: root.appName(stream.modelData)
                subtext: stream.modelData.properties["media.name"] !== root.appName(stream.modelData)
                    ? (stream.modelData.properties["media.name"] ?? "") : ""
            }

            VolumeLine {
                Layout.leftMargin: Theme.panel.rowPadding
                Layout.rightMargin: Theme.panel.rowPadding
                node: stream.modelData
            }
        }
    }

    MixerButton {
        onOpened: root.close()
    }
}
