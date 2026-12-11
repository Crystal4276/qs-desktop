import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services

// Calendrier de l'horloge (ARCHITECTURE.md § 8.3, THEME.md § 3 « Calendrier ») : remplace le tooltip calendrier de Waybar. Une carte
// comme celles du tray (Panel.qml) : aperçu du mois en cours au survol, épinglée au clic, mêmes fermetures.
// Épinglée : flèches (clic ou clavier) et molette changent de mois, clic sur le titre : retour au mois en cours.
// Semaine selon la locale du système (dimanche en premier pour en_US, comme Waybar).
// Sous le mois : les trois prochains rendez-vous de Thunderbird (services/Agenda.qml), relus à l'ouverture ; sous chaque
// jour occupé, un point par calendrier. Clic sur un jour lu par l'agenda : ses rendez-vous à la place ; nouveau clic, changement de mois ou
// fermeture : retour aux prochains.
Panel {
    id: root

    // Mois affiché : décalage par rapport au mois en cours.
    property int monthOffset: 0
    // Jour choisi (null : prochains rendez-vous) et rendez-vous listés.
    property var selected: null
    readonly property var shown: selected ? Agenda.days[selected.toDateString()] ?? []
                                          : Agenda.events.filter(e => Agenda.end(e) > minutes.date).slice(0, 3)   // pas encore finis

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

    // Fin des rendez-vous listés (à part : le mois n'est pas reconstruit chaque minute).
    SystemClock {
        id: minutes
        precision: SystemClock.Minutes
    }

    readonly property date today: clock.date
    readonly property date month: new Date(today.getFullYear(), today.getMonth() + monthOffset, 1)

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

        // Rendez-vous : pastille de la couleur du calendrier, jour et heure (heure seule pour le jour choisi),
        // titre coupé à la largeur du mois.
        Repeater {
            model: root.shown
            RowLayout {
                id: event

                required property var modelData
                readonly property date start: Agenda.start(modelData)
                readonly property int days: Math.round((new Date(start).setHours(0, 0, 0, 0) - new Date(root.today).setHours(0, 0, 0, 0)) / 86400000)
                // Jour de référence (choisi, sinon aujourd'hui) : commencé avant, le rendez-vous le couvre (`spans`) ou y finit (`ends`).
                readonly property date dayStart: new Date(new Date(root.selected ?? root.today).setHours(0, 0, 0, 0))
                readonly property bool begunBefore: start < dayStart
                readonly property bool spans: modelData.all_day || begunBefore && Agenda.end(modelData) >= new Date(dayStart).setDate(dayStart.getDate() + 1)
                readonly property bool ends: begunBefore && !spans
                readonly property string time: (ends ? Agenda.end(modelData) : start).toLocaleTimeString(Qt.locale(), "HH:mm")

                Layout.preferredWidth: grid.implicitWidth
                spacing: Theme.calendar.spacing

                Rectangle {
                    implicitWidth: Theme.calendar.eventDot
                    implicitHeight: Theme.calendar.eventDot
                    radius: Theme.calendar.eventDot / 2
                    color: root.calendarColor(event.modelData.calendar)
                }

                Text {
                    text: root.selected ? (event.spans ? "All day" : event.ends ? "Until " + event.time : event.time)
                                        : (event.days <= 0 ? "Today" : event.days === 1 ? "Tomorrow" : event.start.toLocaleDateString(Qt.locale(), "ddd d"))
                                          + (event.spans ? "" : event.ends ? " until " + event.time : " " + event.time)
                    font.family: Theme.font.text
                    font.pixelSize: Theme.calendar.fontSize
                    color: Theme.calendar.weekday
                }

                Text {
                    Layout.fillWidth: true
                    text: event.modelData.title
                    textFormat: Text.PlainText   // titre venu d'une invitation : jamais interprété
                    elide: Text.ElideRight
                    font.family: Theme.font.text
                    font.pixelSize: Theme.calendar.fontSize
                    color: Theme.calendar.text
                }
            }
        }

        Text {
            visible: root.selected !== null && root.shown.length === 0
            text: "Nothing planned"
            font.family: Theme.font.text
            font.pixelSize: Theme.calendar.fontSize
            color: Theme.calendar.weekday
        }
    }
}
