import QtQuick
import QtQuick.Layouts
import qs.config
import qs.services

// Ligne de rendez-vous de la carte calendrier : pastille du calendrier, heure (précédée du jour abrégé pour les prochains),
// titre en texte brut coupé à la largeur imposée par le parent.
RowLayout {
    id: root

    required property var event
    required property color dotColor
    property bool showDay: false
    // Jour de référence quand `showDay` est faux (aujourd'hui ou jour choisi).
    property date day: new Date(0)

    readonly property date start: Agenda.start(event)
    readonly property date end: Agenda.end(event)
    readonly property date dayStart: new Date(day.getFullYear(), day.getMonth(), day.getDate())
    readonly property date nextDay: new Date(day.getFullYear(), day.getMonth(), day.getDate() + 1)
    readonly property bool begunBefore: !showDay && start < dayStart
    readonly property bool spans: event.all_day || (begunBefore && end >= nextDay)
    readonly property bool ends: begunBefore && !spans
    readonly property string time: (ends ? end : start).toLocaleTimeString(Qt.locale(), "HH:mm")

    spacing: Theme.calendar.spacing

    Rectangle {
        implicitWidth: Theme.calendar.eventDot
        implicitHeight: Theme.calendar.eventDot
        radius: Theme.calendar.eventDot / 2
        color: root.dotColor
    }

    Text {
        text: root.showDay
            ? root.start.toLocaleDateString(Qt.locale(), "ddd d") + (root.event.all_day ? "" : " " + root.time)
            : (root.spans ? "All day" : root.ends ? "Until " + root.time : root.time)
        font.family: Theme.font.text
        font.pixelSize: Theme.calendar.fontSize
        color: Theme.calendar.weekday
    }

    Text {
        Layout.fillWidth: true
        text: root.event.title
        textFormat: Text.PlainText   // titre venu d'une invitation : jamais interprété
        elide: Text.ElideRight
        font.family: Theme.font.text
        font.pixelSize: Theme.calendar.fontSize
        color: Theme.calendar.text
    }
}
