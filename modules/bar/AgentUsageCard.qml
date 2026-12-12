import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services

// Limites des agents de code dans le centre de notifications (sous la carte média).
PanelCard {
    id: root

    property real now: Date.now()
    readonly property string today: new Date(now).toDateString()
    readonly property bool shown: QsWindow.window?.visible ?? false

    visible: AgentUsage.agentIds.length > 0
    onShownChanged: if (shown) AgentUsage.request()

    Timer { running: root.shown; interval: 120000; repeat: true; onTriggered: AgentUsage.request() }

    // Aujourd'hui : « 14:30 » ; < 6 j : « sam. 03:00 » ; au-delà : « 2 janv. 03:00 ».
    function formatTime(value: var): string {
        if (!value) return "";
        const d = new Date(value);
        if (isNaN(d.getTime())) return "";
        const day = d.toDateString() === root.today ? ""
            : d.toLocaleDateString(Qt.locale(), Math.abs(d.getTime() - root.now) < 6 * 86400000 ? "ddd" : "d MMM");
        return (day ? day + " " : "") + Qt.formatTime(d, "HH:mm");
    }

    Repeater {
        model: ScriptModel { values: AgentUsage.agentIds }

        ColumnLayout {
            id: agent
            required property string modelData
            readonly property var rec: AgentUsage.records[modelData] ?? ({ limits: [] })
            Layout.fillWidth: true
            spacing: 0

            RowLayout {
                Layout.fillWidth: true
                spacing: Theme.panel.spacing
                Image {
                    source: Theme.image[agent.rec.id] ?? ""
                    sourceSize: Qt.size(Theme.agentUsage.logoSize, Theme.agentUsage.logoSize)
                    Layout.preferredWidth: Theme.agentUsage.logoSize
                    Layout.preferredHeight: Theme.agentUsage.logoSize
                    fillMode: Image.PreserveAspectFit
                }
                PanelSection { Layout.fillWidth: false; text: agent.rec.name ?? ""; font.bold: true; color: Theme.panel.text }
                PanelSection {
                    readonly property string checked: agent.rec.stale ? root.formatTime(agent.rec.fetchedAt) : ""
                    text: [agent.rec.plan, checked ? `checked ${checked}` : ""].filter(Boolean).join(" · ")
                }
            }

            PanelSection {
                visible: (agent.rec.status ?? "") !== ""
                text: agent.rec.help ?? ""
                color: agent.rec.stale ? Theme.panel.secondaryText : Theme.panel.warning
                wrapMode: Text.Wrap
            }

            RowLayout {
                id: gauges
                visible: agent.rec.limits.length > 0
                Layout.fillWidth: true
                spacing: Theme.panel.spacing
                opacity: agent.rec.stale ? Theme.panel.disabledOpacity : 1

                Repeater {
                    model: agent.rec.limits.length

                    ColumnLayout {
                        id: gauge
                        required property int index
                        readonly property var lim: agent.rec.limits[index] ?? ({ title: "", percent: 0, resetsAt: "" })
                        readonly property bool elapsed: lim.resetsAt !== "" && Date.parse(lim.resetsAt) <= root.now
                        readonly property real used: elapsed ? 0 : lim.percent
                        // Deux colonnes égales sur agent.width (évite la boucle de mise en page avec 1 seule jauge).
                        Layout.preferredWidth: Math.max(0, (agent.width - gauges.spacing) / 2)
                        Layout.fillWidth: false
                        spacing: 0

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: Theme.panel.spacing
                            PanelSection { Layout.fillWidth: false; text: gauge.lim.title }
                            PanelSection { Layout.fillWidth: false; text: `${gauge.used > 0 ? Math.max(1, Math.round(gauge.used * 100)) : 0}%`; font.features: { "tnum": 1 }; color: Theme.panel.text }
                            PanelSection { horizontalAlignment: Text.AlignRight; text: gauge.elapsed ? "" : root.formatTime(gauge.lim.resetsAt); font.features: { "tnum": 1 } }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: Theme.agentUsage.barHeight
                            radius: height / 2
                            color: Theme.agentUsage.trough
                            Rectangle {
                                width: gauge.used * parent.width
                                height: parent.height
                                radius: height / 2
                                color: gauge.used >= Theme.agentUsage.critical ? Theme.agentUsage.criticalFill
                                    : gauge.used >= Theme.agentUsage.high ? Theme.agentUsage.highFill : Theme.agentUsage.fill
                            }
                        }
                    }
                }
            }
        }
    }
}
