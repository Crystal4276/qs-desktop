import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.config
import qs.modules.controls

// Panneau d'un module natif du tray (THEME.md § 3 « Panneaux ») : cadre du calendrier, titre, interrupteur facultatif,
// contenu libre. `toggle(item, boutons)` l'ouvre sous l'icône ou le ferme.
// Surface Overlay à clavier exclusif, comme le panneau de réglages (OverlayPopup.qml) : sous Sway, un popup `grabFocus`
// ouvert depuis une barre ne reçoit jamais le clavier (ni saisie ni Échap ; vu le 2026-10-20, Sway 1.12). Fermé par un
// appui à côté du cadre, sur une barre ou sur un autre écran, ou par Échap.
// Aperçu (ta demande du 2026-10-21, comme l'horloge) : `preview(item, boutons)` l'ouvre au survol de l'icône, sans clavier (la
// fenêtre où l'on tape le garde) ni pointeur hors du cadre (clics et survols atteignent les fenêtres) ; fermé quand le pointeur
// quitte le cadre et les icônes des modules natifs du tray. Un clic sur l'icône ou dans le cadre l'épingle : il prend alors le clavier et se
// comporte comme ouvert au clic. Pas d'aperçu par-dessus un autre popup épinglé, ni après une fermeture (Échap, clic sur
// l'icône…) tant que le pointeur reste sur l'icône.
// Épinglé : fermé aussi quand le pointeur est resté `autoCloseDelay` hors du cadre et de l'icône (ta demande du 2026-10-21, comme
// le calendrier et le menu), une fois entré dans l'un d'eux ; jamais pendant une saisie (champ non vide qui a le focus) ni bouton
// appuyé dans le cadre.
OverlayPopup {
    id: root

    property string title: ""
    // Largeur du cadre (carte d'une application du tray : celle de son contenu, connue après l'ouverture : recentrée).
    property real frameWidth: Theme.panel.width
    readonly property alias availableContentHeight: frame.availableContentHeight
    // Interrupteur du titre (Bluetooth, audio…) : visible si `hasSwitch`.
    property bool hasSwitch: false
    property bool switchChecked: false
    signal switchToggled(bool checked)

    default property alias content: frame.content

    // `buttons` : boutons de souris avec lesquels l'élément ouvre et ferme ce panneau (un appui de ces boutons sur lui ne le
    // fait pas fermer par la barre : c'est l'élément qui le ferme).
    function toggle(item: Item, buttons: int): void {
        // Aperçu sous cet élément : épinglé. Sous un autre (raccourci des réglages, autre écran) : fermé, puis ouvert ici.
        if (visible && previewing) {
            if (item === button) {
                previewing = false;
                return;
            }
            close();
        }
        if (!beginOpen(item))
            return;
        ownerButtons = buttons;
        wasPinned = true;
        pointerEntered = item.hovered === true;
        openUnder(item);
    }

    property bool previewing: false
    // Ouvert et épinglé (pas un aperçu) : recherche Bluetooth seulement alors (radio, batterie du laptop) ; le Wi-Fi cherche dès
    // l'aperçu (Network.qml : sans recherche, liste vide).
    readonly property bool pinned: visible && !previewing
    // Fermé pointeur sur l'icône : pas d'aperçu avant que le pointeur l'ait quittée.
    property bool previewSuppressed: false
    // Épinglé pendant cette ouverture (centre de notifications : marquées vues seulement alors, pas après un simple aperçu, même
    // traversé par le pointeur).
    property bool wasPinned: false
    // Pointeur entré dans le cadre ou sur l'icône depuis l'ouverture : la fermeture automatique peut compter.
    property bool pointerEntered: false
    // Pas de fermeture automatique (phrase de passe demandée d'office au branchement d'un disque : attend sa réponse).
    property bool holdOpen: false
    // Champ focalisé en cours de saisie : `pending` de PanelField.qml (heure modifiée pour TimeField.qml), sinon texte non vide.
    readonly property bool typing: frame.focusedItem?.cursorPosition !== undefined
        && (frame.focusedItem.parent instanceof PanelField ? frame.focusedItem.parent.pending : (frame.focusedItem.text ?? "") !== "")

    // Survol de `item` (bouton à PreviewArea.qml, qui le déclare en `hovered`) ; `buttons` : comme pour toggle().
    // Panneau partagé déjà en aperçu sous un autre bouton (autre écran) : fermé puis rouvert sous `item`.
    function preview(item: Item, buttons: int): void {
        if (BarState.popupPinned)
            return;
        if (visible) {
            if (!previewing || button === item)
                return;
            close();
        }
        prepareOpen(item);
        ownerButtons = buttons;
        wasPinned = false;
        pointerEntered = true;
        previewing = true;
        openUnder(item);
    }

    onVisibleChanged: {
        if (visible)
            return;
        previewing = false;
        previewSuppressed = button?.hovered ?? false;
    }
    // Épinglé depuis l'aperçu : clavier exclusif, focus redemandé pour l'élément d'entrée.
    onPreviewingChanged: {
        if (previewing || !visible)
            return;
        wasPinned = true;
        initialFocus?.forceActiveFocus();
    }

    Connections {
        target: root.button
        function onHoveredChanged() {
            if (root.button.hovered)
                root.pointerEntered = true;
            else
                root.previewSuppressed = false;
        }
    }

    WlrLayershell.namespace: "quickshell-panel"
    WlrLayershell.keyboardFocus: previewing ? WlrKeyboardFocus.None : WlrKeyboardFocus.Exclusive
    mask: previewing ? previewInput : null
    catchOutside: !previewing
    frameItem: frame

    Region {
        id: previewInput
        item: frame
    }

    // Aperçu : fermé une fois le pointeur hors de l'icône et du cadre (délai bref : passage de l'une à l'autre).
    Timer {
        interval: Theme.panel.previewGrace
        running: root.visible && root.previewing && !frame.hovered && BarState.hoveredTrayButton === null
        onTriggered: root.close()
    }

    Timer {
        interval: Theme.panel.autoCloseDelay
        running: root.pinned && root.pointerEntered && !root.typing && !root.holdOpen && !framePress.active && !frame.hovered
            && !(root.button?.hovered ?? false)
        onTriggered: root.close()
    }

    PanelFrame {
        id: frame

        // 10 px sous la pilule ; hauteur : au plus jusqu'à 10 px du bas de l'écran.
        y: Theme.panel.gap
        width: root.frameWidth
        maxHeight: parent.height - Theme.panel.gap - Theme.bar.marginSide
        title: root.title
        hasSwitch: root.hasSwitch
        switchChecked: root.switchChecked
        onSwitchToggled: checked => root.switchToggled(checked)
        onCloseRequested: root.close()
    }

    Connections {
        target: frame
        function onHoveredChanged() {
            if (frame.hovered)
                root.pointerEntered = true;
        }
        function onWidthChanged() {
            if (root.visible && root.button)
                root.placeUnder(root.button);
        }
    }

    Item {
        x: frame.x
        y: frame.y
        width: frame.width
        height: frame.height

        // Bouton appuyé dans le cadre (curseur de volume tiré hors du cadre…) : pas de fermeture automatique avant le relâchement.
        PointHandler {
            id: framePress
            acceptedButtons: Qt.AllButtons
        }
    }

    // Aperçu : un appui dans le cadre l'épingle, puis atteint l'élément visé ; réglages compris (ta demande du 2026-11-18 : un
    // seul clic sur un bouton, plus de premier clic qui épingle seulement).
    MouseArea {
        x: frame.x
        y: frame.y
        width: frame.width
        height: frame.height
        enabled: root.previewing
        acceptedButtons: Qt.AllButtons
        onPressed: mouse => {
            root.previewing = false;
            mouse.accepted = false;
        }
    }
}
