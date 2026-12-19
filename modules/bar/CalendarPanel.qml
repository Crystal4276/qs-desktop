import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services
import qs.modules.controls

// Calendrier de l'horloge (ARCHITECTURE.md § 7.17, THEME.md § 3 « Calendrier ») : remplace le tooltip calendrier de Waybar. Une carte
// comme celles du tray (Panel.qml) : aperçu du mois en cours au survol, épinglée au clic, mêmes fermetures.
// Épinglée : flèches (clic ou clavier) et molette changent de mois, clic sur le titre : retour au mois en cours.
// Semaine selon la locale du système (dimanche en premier pour en_US, comme Waybar).
// Au-dessus du mois : rendez-vous en cours et à venir d'aujourd'hui (Thunderbird, services/Agenda.qml, relus à l'ouverture).
// Sous chaque jour occupé, un point par calendrier. Sous le mois : les trois prochains rendez-vous à partir de demain
// (jour abrégé « ddd d » et heure). Clic sur un jour lu par l'agenda : ses rendez-vous à la place de la liste du bas ;
// nouveau clic, changement de mois, clic sur le titre ou fermeture : retour aux prochains.
Panel {
    id: root

    // Mois affiché : décalage par rapport au mois en cours.
    property int monthOffset: 0
    // Jour choisi (null : trois prochains rendez-vous à partir de demain).
    property var selected: null

    frameWidth: Math.ceil(frameItem.bodyWidth) + 2 * Theme.panel.padding
    initialFocus: content

    onPinnedChanged: {
        monthOffset = 0;
        selected = null;
    }
    onMonthOffsetChanged: selected = null

    function calendarColor(calendar: int): color {
        return Theme.calendar.calendars[calendar % Theme.calendar.calendars.length];
    }
    onVisibleChanged: if (visible) Agenda.refresh()

    SystemClock {
        id: clock
        precision: SystemClock.Hours
    }

    // Fin des rendez-vous d'aujourd'hui (à part : le mois n'est pas reconstruit chaque minute).
    SystemClock {
        id: minutes
        precision: SystemClock.Minutes
    }

    readonly property date today: clock.date
    readonly property date todayStart: new Date(today.getFullYear(), today.getMonth(), today.getDate())
    readonly property date tomorrowStart: new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1)
    readonly property date month: new Date(today.getFullYear(), today.getMonth() + monthOffset, 1)

    readonly property bool todayCovered: Agenda.covers(todayStart)
    readonly property var todayEvents: (Agenda.days[today.toDateString()] ?? []).filter(e => Agenda.end(e) > minutes.date)
    readonly property var bottomEvents: selected ? (Agenda.days[selected.toDateString()] ?? [])
                                                 : Agenda.events.filter(e => Agenda.start(e) >= tomorrowStart).slice(0, 3)
    readonly property bool hasBottom: selected !== null || bottomEvents.length > 0

    // 6 semaines × 7 jours, à partir du premier jour de semaine de la locale avant le 1er du mois.
    readonly property var days: {
        const first = (Qt.locale().firstDayOfWeek % 7);   // Qt : 1 = lundi … 7 = dimanche ; JS : 0 = dimanche
        const start = new Date(month);
        start.setDate(1 - ((month.getDay() - first + 7) % 7));
        return Array.from({ length: 42 }, (_, i) => new Date(start.getFullYear(), start.getMonth(), start.getDate() + i));
    }

    ColumnLayout {
        id: content

        spacing: Theme.calendar.spacing
        Keys.onLeftPressed: root.monthOffset--
        Keys.onRightPressed: root.monthOffset++

        WheelSteps {
            parent: root.frameItem   // toute la carte, marges comprises
            enabled: root.pinned
            onStep: direction => root.monthOffset -= direction
        }

        // Rendez-vous en cours et à venir d'aujourd'hui (masqué tant qu'aucun agenda couvrant aujourd'hui n'est chargé).
        PanelSection {
            visible: root.todayCovered
            text: "Today"
        }

        Repeater {
            model: root.todayEvents
            CalendarEventRow {
                required property var modelData
                Layout.preferredWidth: grid.implicitWidth
                event: modelData
                dotColor: root.calendarColor(modelData.calendar)
                day: root.todayStart
            }
        }

        Text {
            visible: root.todayCovered && root.todayEvents.length === 0
            Layout.preferredWidth: grid.implicitWidth
            elide: Text.ElideRight
            text: "Nothing planned"
            font.family: Theme.font.text
            font.pixelSize: Theme.calendar.fontSize
            color: Theme.calendar.weekday
        }

        Rectangle {
            visible: root.todayCovered
            Layout.fillWidth: true
            implicitHeight: Theme.panel.border
            color: Theme.panel.borderColor
        }

        // Titre « 2026 October » (format du tooltip Waybar), flèches visibles quand le calendrier est épinglé.
        RowLayout {
            Layout.fillWidth: true

            Text {
                visible: root.pinned
                text: Theme.icon.previous
                font.family: Theme.font.icons
                font.pixelSize: Theme.calendar.fontSize
                color: previousHover.hovered ? Theme.calendar.title : Theme.calendar.text
                HoverHandler {
                    id: previousHover
                }
                TapHandler {
                    onTapped: root.monthOffset--
                }
            }

            Text {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                text: root.month.toLocaleDateString(Qt.locale(), "yyyy MMMM")
                font.family: Theme.font.text
                font.pixelSize: Theme.calendar.titleSize
                color: Theme.calendar.title
                TapHandler {
                    enabled: root.pinned
                    onTapped: {
                        root.monthOffset = 0;
                        root.selected = null;
                    }
                }
            }

            Text {
                visible: root.pinned
                text: Theme.icon.next
                font.family: Theme.font.icons
                font.pixelSize: Theme.calendar.fontSize
                color: nextHover.hovered ? Theme.calendar.title : Theme.calendar.text
                HoverHandler {
                    id: nextHover
                }
                TapHandler {
                    onTapped: root.monthOffset++
                }
            }
        }

        GridLayout {
            id: grid

            columns: 7
            rowSpacing: 0
            columnSpacing: 0

            // Jours de la semaine, abrégés à deux lettres comme le calendrier GTK de Waybar.
            Repeater {
                model: 7
                Text {
                    required property int index
                    Layout.preferredWidth: Theme.calendar.cell
                    horizontalAlignment: Text.AlignHCenter
                    text: Qt.locale().dayName((Qt.locale().firstDayOfWeek + index) % 7, Locale.ShortFormat).slice(0, 2)
                    font.family: Theme.font.text
                    font.pixelSize: Theme.calendar.fontSize
                    color: Theme.calendar.weekday
                }
            }

            Repeater {
                model: root.days
                Item {
                    id: day

                    required property date modelData
                    readonly property bool inMonth: modelData.getMonth() === root.month.getMonth()
                    readonly property bool isToday: modelData.toDateString() === root.today.toDateString()
                    readonly property bool isSelected: modelData.toDateString() === root.selected?.toDateString()
                    readonly property var calendars: (Agenda.days[modelData.toDateString()] ?? []).map(e => e.calendar).filter((c, i, all) => all.indexOf(c) === i).sort((a, b) => a - b)

                    Layout.preferredWidth: Theme.calendar.cell
                    Layout.preferredHeight: Theme.calendar.cell

                    Rectangle {
                        anchors.fill: parent
                        visible: day.isToday
                        radius: Theme.calendar.todayRadius
                        color: Theme.calendar.today

                        // Aujourd'hui choisi : contour sombre dans le vert, en retrait.
                        Rectangle {
                            anchors.fill: parent
                            anchors.margins: Theme.calendar.selectedInset
                            visible: day.isSelected
                            radius: Theme.calendar.todayRadius - anchors.margins
                            color: "transparent"
                            border.width: Theme.panel.border
                            border.color: Theme.calendar.todayText
                        }
                    }

                    Rectangle {
                        anchors.fill: parent
                        visible: day.isSelected && !day.isToday
                        radius: Theme.calendar.todayRadius
                        color: "transparent"
                        border.width: Theme.panel.border
                        border.color: Theme.calendar.selected
                    }

                    TapHandler {
                        enabled: Agenda.covers(day.modelData)
                        onTapped: root.selected = day.isSelected ? null : day.modelData
                    }

                    Text {
                        id: number

                        anchors.centerIn: parent
                        text: day.modelData.getDate()
                        font.family: Theme.font.text
                        font.pixelSize: Theme.calendar.fontSize
                        font.bold: day.isToday
                        color: day.isToday ? Theme.calendar.todayText : day.inMonth ? Theme.calendar.text : Theme.calendar.otherMonth
                    }

                    // Rendez-vous ce jour-là : un point par calendrier, à sa couleur (gris hors du mois, sombre sur aujourd'hui).
                    Row {
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.top: number.baseline
                        anchors.topMargin: Theme.calendar.dayDot
                        spacing: Theme.calendar.dayDotSpacing
                        Repeater {
                            model: day.calendars
                            Rectangle {
                                required property int modelData
                                width: Theme.calendar.dayDot
                                height: Theme.calendar.dayDot
                                radius: Theme.calendar.dayDot / 2
                                color: day.isToday ? Theme.calendar.todayText : !day.inMonth ? Theme.calendar.otherMonth : root.calendarColor(modelData)
                            }
                        }
                    }
                }
            }
        }

        // Prochains rendez-vous à partir de demain (3 max), ou rendez-vous complets du jour choisi.
        Rectangle {
            visible: root.hasBottom
            Layout.fillWidth: true
            implicitHeight: Theme.panel.border
            color: Theme.panel.borderColor
        }

        Repeater {
            model: root.bottomEvents
            CalendarEventRow {
                required property var modelData
                Layout.preferredWidth: grid.implicitWidth
                event: modelData
                dotColor: root.calendarColor(modelData.calendar)
                showDay: root.selected === null
                day: root.selected ?? root.todayStart
            }
        }

        Text {
            visible: root.selected !== null && root.bottomEvents.length === 0
            Layout.preferredWidth: grid.implicitWidth
            elide: Text.ElideRight
            text: "Nothing planned"
            font.family: Theme.font.text
            font.pixelSize: Theme.calendar.fontSize
            color: Theme.calendar.weekday
        }
    }
}
