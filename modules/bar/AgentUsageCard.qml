import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services

// Limites des agents de code dans le centre de notifications (ta demande du 2026-12-12), entre la carte média et l'historique :
// par agent, logo, nom et offre, puis ses fenêtres (5 h et semaine ; Grok : semaine ou mois) en jauges au trait de la carte
// média, pourcentage et heure de remise à zéro. Problème sans limites gardées (jeton en pause, connexion refusée) : la phrase
// d'aide en `warning` ; limites gardées après une relève ratée : estompées, avec l'heure de leur relève et l'aide. Agents
// affichés (abonnement actif) : AgentUsage.qml.
PanelCard {
    id: root

    property real now: Date.now()   // heure du panneau (rafraîchie toutes les 30 s)
    readonly property bool shown: QsWindow.window?.visible ?? false

    visible: AgentUsage.agents.length > 0

    // Aperçu au survol compris : il montre la carte (au plus une relève par minute, AgentUsage.reuse).
    onShownChanged: if (shown) AgentUsage.request()

    Timer {
        running: root.shown
        interval: AgentUsage.refresh
        repeat: true
        onTriggered: AgentUsage.request()
    }

    // Aujourd'hui : « 14:30 » ; à moins de 6 jours, avant ou après : « sam. 03:00 » (jour court de la locale, comme le
    // calendrier) ; au-delà (mois de Grok, relève ancienne) : « 2 janv. 03:00 », un jour seul se lirait comme celui de la semaine.
    function resetText(iso: string): string {
        if (!iso)
            return "";
        const d = new Date(iso);
        const day = new Date(root.now).toDateString() === d.toDateString() ? ""
            : d.toLocaleDateString(Qt.locale(), Math.abs(d - root.now) < 6 * 86400000 ? "ddd" : "d MMM");
        return [day, Qt.formatTime(d, "HH:mm")].filter(s => s).join(" ");
    }

    Repeater {
        // Sans `objectProp` : seule la ligne de l'agent relevé est recréée (un enregistrement neuf par relève), les autres restent.
        model: ScriptModel {
            values: AgentUsage.agents
        }

        ColumnLayout {
            id: agent

            required property var modelData
            readonly property bool problem: modelData.status !== "" && !modelData.stale

            Layout.fillWidth: true
            spacing: 0

            RowLayout {
                Layout.fillWidth: true
                spacing: Theme.panel.spacing

                Image {
                    source: Theme.image[agent.modelData.id] ?? ""
                    sourceSize: Qt.size(Theme.agentUsage.logoSize, Theme.agentUsage.logoSize)
                    Layout.preferredWidth: Theme.agentUsage.logoSize
                    Layout.preferredHeight: Theme.agentUsage.logoSize
                    fillMode: Image.PreserveAspectFit
                }

                Text {
                    text: agent.modelData.name
                    font.family: Theme.font.text
                    font.pixelSize: Theme.panel.smallFontSize
                    font.bold: true
                    color: Theme.panel.text
                }

                PanelSection {
                    text: [agent.modelData.plan,
                        agent.modelData.stale ? `checked ${root.resetText(new Date(agent.modelData.fetchedAt).toISOString())}` : ""]
                        .filter(s => s).join(" · ")
                }
            }

            PanelSection {
                visible: agent.modelData.status !== ""
                text: agent.modelData.help
                color: agent.problem ? Theme.panel.warning : Theme.panel.secondaryText
                wrapMode: Text.Wrap
            }

            RowLayout {
                id: gauges
                visible: agent.modelData.limits.length > 0
                Layout.fillWidth: true
                spacing: Theme.panel.spacing
                opacity: agent.modelData.stale ? Theme.panel.disabledOpacity : 1

                Repeater {
                    model: agent.modelData.limits

                    ColumnLayout {
                        id: gauge

                        required property var modelData
                        // Fenêtre gardée dont la remise à zéro est passée : repartie de zéro.
                        readonly property bool elapsed: modelData.resetsAt !== "" && Date.parse(modelData.resetsAt) <= root.now
                        readonly property real used: elapsed ? 0 : modelData.percent

                        // Deux colonnes de même largeur, prises sur la ligne de l'agent (la rangée dépend de ses jauges : boucle de
                        // mise en page avec une seule jauge) : les jauges s'alignent d'un agent à l'autre.
                        Layout.preferredWidth: (agent.width - gauges.spacing) / 2
                        Layout.fillWidth: false   // vrai par défaut pour une Layout : une jauge seule prendrait toute la ligne
                        spacing: 0

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: Theme.panel.spacing

                            PanelSection {
                                Layout.fillWidth: false
                                text: gauge.modelData.title
                            }

                            Text {
                                text: `${Math.floor(gauge.used * 100 + 1e-6)}%`   // 0.29 * 100 = 28.999… : sans la marge, « 28% »
                                font.family: Theme.font.text
                                font.pixelSize: Theme.panel.smallFontSize
                                font.features: { "tnum": 1 }
                                color: Theme.panel.text
                            }

                            PanelSection {
                                horizontalAlignment: Text.AlignRight
                                text: gauge.elapsed ? "" : root.resetText(gauge.modelData.resetsAt)
                                font.features: { "tnum": 1 }
                            }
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
