import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Services.Pipewire
import qs.config
import qs.services
import qs.modules.controls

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
    readonly property bool multiroomActive: Audio.sink?.properties?.["application.name"] === "Snapcast"
    readonly property string multiroomUrl: multiroomActive ? String(Audio.sink?.properties?.["snapcast.url"] ?? "").trim() : ""
    readonly property bool multiroomVisible: multiroomActive && Snapcast.serverUrl === multiroomUrl && Snapcast.clientIds.length > 0
    readonly property string snapcastTarget: (visible && multiroomActive) ? ("u:" + multiroomUrl) : ""

    onSnapcastTargetChanged: {
        if (snapcastTarget !== "") {
            Snapcast.serverUrl = multiroomUrl;
            Snapcast.refresh();
        }
    }
    onMultiroomActiveChanged: if (!multiroomActive) Qt.callLater(root.restoreFocus)
    onAppStreamsChanged: Qt.callLater(root.restoreFocus)

    // Si une pièce ou un flux focalisé passe hors ligne ou disparaît, rend le focus au cadre (Échap, flèches).
    function restoreFocus(): void {
        if (!root.pinned)
            return;
        for (let a = root.frameItem.focusedItem; a && a.visible; a = a.parent)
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
        running: root.visible && root.multiroomActive && Snapcast.url !== ""
        interval: Snapcast.available ? 2000 : 5000
        repeat: true
        onTriggered: Snapcast.refresh()
    }

    function isSnapclientStream(node: PwNode): bool {
        const p = node?.properties;
        return p?.["application.id"] === "snapcast"
            || p?.["application.name"] === "Snapclient"
            || node?.name === "Snapcast";
    }

    function isTunnelStream(node: PwNode): bool {
        const p = node?.properties;
        return (p?.["application.id"] === "org.pipewire.PipeWire"
            || p?.["application.name"] === "PipeWire")
            && (p?.["pipewire.client.access"] === "restricted"
                || /^Tunnel\s/i.test(String(p?.["media.name"] ?? "")));
    }

    function isHiddenStream(node: PwNode): bool {
        if (isSnapclientStream(node))
            return true;
        if (isTunnelStream(node)) {
            const c = node?.properties?.["pulse.corked"];
            return c === true || c === "true";
        }
        return false;
    }

    // Flux applicatifs visibles dans « Applications » : exclut Snapclient (toujours géré via sa pièce locale ou le DAC)
    // et les tunnels PipeWire distants tant qu'ils sont au repos (`pulse.corked`).
    readonly property var appStreams: Audio.streams.filter(n => !isHiddenStream(n))

    // Sortie matérielle locale de Snapclient : la pièce locale suit directement son volume et son muet (aucune double atténuation).
    readonly property PwNode localSnapSink: {
        const stream = Audio.streams.find(n => isSnapclientStream(n));
        const target = stream?.properties?.["target.object"] || "";
        const legacy = stream?.properties?.["node.target"] || "";
        if (!target && !legacy)
            return null;
        return Audio.sinks.find(s => s?.properties?.["application.name"] !== "Snapcast"
            && (target ? (s.name === target || String(s?.properties?.["object.serial"] ?? "") === target)
                : (s.name === legacy || String(s.id) === legacy))) ?? null;
    }

    function appName(node: PwNode): string {
        return node?.properties?.["application.name"] || node?.description || node?.name || "";
    }

    // Icône de l'application (nom d'icône annoncé, sinon nom du programme), icône audio générique à défaut.
    function appIcon(node: PwNode): string {
        const p = node?.properties;
        const name = p?.["application.icon-name"] || p?.["application.process.binary"] || (p?.["application.name"] ?? "").toLowerCase();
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
        visible: root.multiroomVisible
        text: Snapcast.playing ? "Multiroom · Playing" : "Multiroom"
    }

    PanelCard {
        visible: root.multiroomVisible

        Repeater {
            model: ScriptModel {
                values: Snapcast.clientIds
            }

            ColumnLayout {
                id: room

                required property string modelData
                readonly property var client: Snapcast.byId[modelData] ?? null
                readonly property bool online: client?.connected ?? false
                readonly property bool local: modelData === Snapcast.localClientId && root.localSnapSink !== null
                readonly property int snapPercent: client?.percent ?? 100
                readonly property real volume: local
                    ? (root.localSnapSink?.audio?.volume ?? 0) * (snapPercent / 100)
                    : (client?.percent ?? 0) / 100
                readonly property bool muted: (client?.muted ?? false) || (client?.groupMuted ?? false)
                    || (local && (root.localSnapSink?.audio?.muted ?? false))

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
                        onToggled: checked => {
                            if (checked && room.client?.groupMuted)
                                Snapcast.unmuteGroupFor(room.modelData);
                            if (room.local && root.localSnapSink?.audio) {
                                const sink = root.localSnapSink;
                                const audio = sink.audio;
                                const prevVol = audio.volume;
                                const folded = prevVol * (room.snapPercent / 100);
                                const needsFold = checked && room.snapPercent < 100 && Math.abs(prevVol - folded) > 1e-4;
                                if (needsFold)
                                    audio.volume = folded;
                                if (audio.muted !== !checked)
                                    audio.muted = !checked;
                                if (checked && (room.snapPercent !== 100 || room.client?.muted)) {
                                    Snapcast.setClientVolume(room.modelData, 100, false, ok => {
                                        if (!ok && needsFold && sink?.audio && Math.abs(sink.audio.volume - folded) < 1e-3)
                                            sink.audio.volume = prevVol;
                                    });
                                }
                            } else {
                                Snapcast.setMuted(room.modelData, !checked);
                            }
                        }
                    }
                }

                RowLayout {
                    visible: room.online
                    Layout.fillWidth: true
                    spacing: Theme.panel.spacing

                    VolumeSlider {
                        Layout.fillWidth: true
                        inset: Theme.slider.knobSize / 2
                        value: room.volume
                        onMoved: v => {
                            if (room.local && root.localSnapSink?.audio) {
                                const audio = root.localSnapSink.audio;
                                if (Math.abs(audio.volume - v) > 1e-4)
                                    audio.volume = v;
                                if (room.snapPercent !== 100)
                                    Snapcast.setClientVolume(room.modelData, 100, room.client?.muted ?? false, null);
                            } else {
                                Snapcast.setVolume(room.modelData, Math.round(v * 100));
                            }
                        }
                    }

                    PercentLabel {
                        opacity: room.muted ? Theme.panel.disabledOpacity : 1
                        value: room.volume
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
        visible: root.appStreams.length > 0
        text: "Applications"
    }

    Repeater {
        model: ScriptModel {
            values: root.appStreams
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
                subtext: (stream.modelData?.properties?.["media.name"] ?? "") !== root.appName(stream.modelData)
                    ? (stream.modelData?.properties?.["media.name"] ?? "") : ""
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
