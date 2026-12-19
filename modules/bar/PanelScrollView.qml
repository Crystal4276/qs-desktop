import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Controls
import qs.config

// Zone défilante partagée entre panneaux à liste verticale (NotificationsPanel, RemindersList) :
// maintient les bornes de défilement (clampPosition), réserve une gouttière constante pour la barre de défilement
// afin d'éviter tout changement de largeur à son apparition, et utilise exclusivement les jetons Theme.notificationCentre.
Flickable {
    id: root

    default property alias contentData: content.data
    property alias contentSpacing: content.spacing
    property real maxHeight: 0
    readonly property alias scrollBar: scrollbar

    Layout.fillWidth: true
    Layout.preferredHeight: Math.min(contentHeight, Math.max(0, maxHeight))
    contentHeight: content.implicitHeight
    clip: true
    interactive: contentHeight > height
    boundsBehavior: Flickable.StopAtBounds

    // Suppression, repli ou écran plus grand : ne pas laisser une fin de liste vide.
    function clampPosition(): void {
        contentY = Math.max(originY, Math.min(contentY, originY + Math.max(0, contentHeight - height)));
    }
    onContentHeightChanged: Qt.callLater(clampPosition)
    onHeightChanged: Qt.callLater(clampPosition)

    Controls.ScrollBar.vertical: Controls.ScrollBar {
        id: scrollbar
        visible: root.contentHeight > root.height && root.height > 0
        policy: Controls.ScrollBar.AlwaysOn
        implicitWidth: Theme.notificationCentre.scrollbarWidth
        padding: Theme.notificationCentre.scrollbarInset
        minimumSize: Math.min(1, Theme.notificationCentre.scrollbarMinLength / Math.max(1, availableHeight))
        hoverEnabled: true
        background: null
        contentItem: Rectangle {
            radius: width / 2
            color: scrollbar.hovered || scrollbar.pressed
                ? Theme.notificationCentre.scrollbarHover : Theme.notificationCentre.scrollbar
        }
    }

    ColumnLayout {
        id: content
        // Gouttière constante : pas de boucle ni de changement de largeur lors de l'apparition du curseur.
        width: Math.max(0, root.width - Theme.notificationCentre.scrollbarWidth)
        spacing: 0
    }
}
