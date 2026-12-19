import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services
import qs.modules.controls

Panel {
    id: root
    title: "Battery"
    onVisibleChanged: {
        Charging.panelOpen = visible;
        SleepMode.panelOpen = visible;
    }
    Component.onDestruction: {
        Charging.panelOpen = false;
        SleepMode.panelOpen = false;
    }

    readonly property var batteryDetails: Charging.details
    readonly property string panelError: [Charging.error, SleepMode.error].filter(e => e !== "").join("\n")
    readonly property string estimate: Battery.discharging
        ? Charging.duration(batteryDetails.TimeToEmpty ?? 0)
        : Battery.charging && Charging.mode === "full" ? Charging.duration(batteryDetails.TimeToFull ?? 0) : ""
    readonly property string chargeStatus: !Battery.available ? "No laptop battery"
        : Charging.onBattery ? "Running on battery"
        : Battery.charging ? "Connected · Charging"
        : "Connected · Not charging"

    PanelCard {
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.panel.padding

            BatteryIcon {
                pixelSize: Theme.panel.cardIconSize
                percent: Battery.percent
                charging: Battery.charging
                plugged: Battery.plugged
                warning: Battery.warning
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                Text {
                    text: `${Battery.percent} %`
                    font.family: Theme.font.text
                    font.pixelSize: Theme.panel.cardIconSize
                    font.weight: Font.DemiBold
                    color: Theme.panel.text
                }
                PanelSection { text: root.chargeStatus }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: Theme.panel.spacing
            radius: height / 2
            color: Theme.color.crust
            Rectangle {
                width: parent.width * Math.max(0, Math.min(100, Battery.percent)) / 100
                height: parent.height
                radius: parent.radius
                color: Battery.warning ? Theme.module.batteryWarning : Theme.module.battery
            }
            Rectangle {
                visible: Charging.limit > 0 && Charging.limit < 100
                x: parent.width * Charging.limit / 100 - width / 2
                width: Theme.panel.border
                height: parent.height
                color: Theme.panel.text
            }
        }
        RowLayout {
            Layout.fillWidth: true
            PanelSection {
                text: Charging.limit ? `Charge limit · ${Charging.limit} %` : "Reading charging policy…"
            }
            Text {
                visible: Charging.applied
                text: Charging.mode === "preserve" ? "Preserving battery" : "Full charge allowed"
                font.family: Theme.font.text
                font.pixelSize: Theme.panel.smallFontSize
                color: Theme.panel.accent
            }
        }
    }

    PanelSection { text: "Charging mode" }
    RowLayout {
        Layout.fillWidth: true
        spacing: Theme.panel.spacing
        QuickToggle {
            id: preserve
            objectName: "battery-preserve"
            vertical: true
            icon: Theme.icon.powerSaver
            title: "Preserve · 80 %"
            subtitle: "Daily use on AC"
            checked: !Charging.departure && Charging.applied
            enabled: Charging.configured && !Charging.changing
            opacity: enabled ? 1 : Theme.panel.disabledOpacity
            onClicked: Charging.select(false)
        }
        QuickToggle {
            objectName: "battery-full"
            vertical: true
            icon: Theme.icon.batteryCharging
            title: "Full charge · 100 %"
            subtitle: "Prepare a departure"
            checked: Charging.departure && Charging.applied
            enabled: Charging.configured && !Charging.changing
            opacity: enabled ? 1 : Theme.panel.disabledOpacity
            onClicked: Charging.select(true)
        }
    }

    Text {
        Layout.fillWidth: true
        text: Charging.loading || Charging.changing ? "Checking charging mode…"
            : !Charging.supported ? "Charging modes are not supported by this battery controller."
            : !Charging.configured ? "Charging modes have not been configured on this computer."
            : Charging.departure ? "A full charge is allowed for your next departure. Preservation returns automatically when you reconnect after leaving."
            : "Charging starts below 50 % and stops at 80 %. A charge in progress continues to 80 %; a charge above 80 % is not forcibly discharged."
        font.family: Theme.font.text
        font.pixelSize: Theme.panel.smallFontSize
        color: Theme.panel.secondaryText
        wrapMode: Text.Wrap
    }

    PanelSection { text: "Sleep & hibernation" }
    PanelCard {
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.panel.spacing

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                Text {
                    Layout.fillWidth: true
                    text: "Hibernate after sleep"
                    font.family: Theme.font.text
                    font.pixelSize: Theme.panel.fontSize
                    color: Theme.panel.text
                    elide: Text.ElideRight
                }
                Text {
                    Layout.fillWidth: true
                    text: SleepMode.loading || SleepMode.changing ? "Checking hibernation settings…"
                        : !SleepMode.loaded ? "Hibernation settings unavailable."
                        : SleepMode.restartRequired ? "Restart required to enable hibernation."
                        : !SleepMode.readyToToggle ? "Hibernation is not configured on this computer."
                        : SleepMode.enabled ? `Suspends to RAM, then hibernates after ${SleepMode.delayLabel}.`
                        : "Suspends to RAM only on battery."
                    font.family: Theme.font.text
                    font.pixelSize: Theme.panel.smallFontSize
                    color: Theme.panel.secondaryText
                    wrapMode: Text.Wrap
                }
            }

            PanelSwitch {
                objectName: "battery-hibernate-switch"
                checked: SleepMode.enabled
                locked: !SleepMode.readyToToggle || SleepMode.changing
                onToggled: checked => SleepMode.set(checked, SleepMode.delay)
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.panel.spacing
            Repeater {
                model: SleepMode.presets
                PanelButton {
                    required property var modelData
                    objectName: `battery-delay-${modelData.value}`
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    text: modelData.label
                    checked: SleepMode.enabled && SleepMode.delay === modelData.value
                    enabled: SleepMode.readyToToggle && SleepMode.enabled && !SleepMode.changing
                    onClicked: SleepMode.set(true, modelData.value)
                }
            }
        }
    }

    PanelCard {
        DetailsGrid {
            rows: [
                ["Power source", Charging.onBattery ? "Battery" : "AC power"],
                [Battery.discharging ? "Estimated runtime" : "Full charge in", root.estimate],
                ["Battery health", Number.isFinite(root.batteryDetails.Capacity) && root.batteryDetails.Capacity > 0 ? `${Math.round(root.batteryDetails.Capacity)} % of original capacity` : ""],
                ["Temperature", Number.isFinite(root.batteryDetails.Temperature) && root.batteryDetails.Temperature > 0 ? `${root.batteryDetails.Temperature.toFixed(1)} °C` : ""],
                ["Charge cycles", Number.isInteger(root.batteryDetails.ChargeCycles) && root.batteryDetails.ChargeCycles >= 0 ? String(root.batteryDetails.ChargeCycles) : ""],
                ["Capacity", root.batteryDetails.EnergyFull > 0 ? `${root.batteryDetails.EnergyFull.toFixed(1)} Wh` : ""]
            ]
        }
    }

    Text {
        Layout.fillWidth: true
        visible: root.panelError !== ""
        text: root.panelError
        font.family: Theme.font.text
        font.pixelSize: Theme.panel.smallFontSize
        color: Theme.panel.warning
        wrapMode: Text.Wrap
    }
    PanelButton {
        visible: root.panelError !== ""
        text: "Retry"
        enabled: !Charging.busy && !SleepMode.busy
        onClicked: {
            if (Charging.error !== "")
                Charging.retry();
            if (SleepMode.error !== "")
                SleepMode.retry();
        }
    }
}
