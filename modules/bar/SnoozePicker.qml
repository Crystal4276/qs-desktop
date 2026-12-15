import QtQuick
import QtQuick.Layouts
import qs.config

// Sélecteur de report d'un rappel (options rapides Thunderbird + durée libre).
ColumnLayout {
    id: root

    property int defaultMinutes: 5
    readonly property bool editing: visible && enabled
    property int unit: 1
    readonly property var presets: [
        { label: "5m", minutes: 5 },
        { label: "10m", minutes: 10 },
        { label: "15m", minutes: 15 },
        { label: "30m", minutes: 30 },
        { label: "45m", minutes: 45 },
        { label: "1h", minutes: 60 },
        { label: "2h", minutes: 120 },
        { label: "1d", minutes: 1440 }
    ]

    signal picked(int minutes)
    signal cancelled()

    function reset(): void {
        const m = defaultMinutes > 0 ? defaultMinutes : 5;
        if (m % 1440 === 0) {
            unit = 1440;
            amount.text = String(m / 1440);
        } else if (m % 60 === 0) {
            unit = 60;
            amount.text = String(m / 60);
        } else {
            unit = 1;
            amount.text = String(m);
        }
        amount.error = false;
    }

    function submitCustom(): void {
        const n = parseInt(amount.text, 10);
        if (!(n >= 1)) {
            amount.error = true;
            return;
        }
        root.picked(n * root.unit);
    }

    spacing: Theme.panel.spacing
    onVisibleChanged: if (visible) reset()
    Component.onCompleted: reset()

    Flow {
        Layout.fillWidth: true
        spacing: Theme.panel.spacing

        Repeater {
            model: root.presets

            PanelButton {
                required property var modelData
                text: modelData.label
                onClicked: root.picked(modelData.minutes)
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: Theme.panel.spacing

        PanelField {
            id: amount
            Layout.fillWidth: false
            Layout.preferredWidth: Theme.panel.switchWidth * 2
            validator: RegularExpressionValidator { regularExpression: /\d{0,4}/ }
            onTextChanged: error = false
            onAccepted: root.submitCustom()
            Keys.onEscapePressed: event => {
                root.cancelled();
                event.accepted = true;
            }
        }

        Repeater {
            model: [
                { label: "min", mult: 1 },
                { label: "h", mult: 60 },
                { label: "d", mult: 1440 }
            ]

            PanelButton {
                required property var modelData
                text: modelData.label
                checked: root.unit === modelData.mult
                onClicked: root.unit = modelData.mult
            }
        }

        PanelButton {
            text: "OK"
            onClicked: root.submitCustom()
        }
    }
}
