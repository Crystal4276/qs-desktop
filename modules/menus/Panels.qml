import QtQuick
import Quickshell
import qs.modules.bar

// Panneaux ouverts par un bouton de barre : un seul exemplaire de chacun pour toutes les barres, chargé à la première ouverture,
// inscrit dans BarState qui le pilote (boutons de barre/tray, raccourcis `qs ipc call menu|settings|battery|notificationCentre toggle`).
// Créés ici, depuis shell.qml, pour que le module de la barre n'importe pas celui des menus, qui dépend de lui.
Scope {
    LazyLoader {
        id: menu

        AppMenu {}
    }

    LazyLoader {
        id: settings

        SettingsPanel {}
    }

    LazyLoader {
        id: battery

        BatteryPanel {}
    }

    LazyLoader {
        id: notifications

        NotificationsPanel {}
    }

    LazyLoader {
        id: network

        NetworkPanel {}
    }

    LazyLoader {
        id: bluetooth

        BluetoothPanel {}
    }

    LazyLoader {
        id: vpn

        VpnPanel {}
    }

    Component.onCompleted: {
        BarState.registerLoader("menu", menu);
        BarState.registerLoader("settings", settings);
        BarState.registerLoader("battery", battery);
        BarState.registerLoader("notifications", notifications);
        BarState.registerLoader("network", network);
        BarState.registerLoader("bluetooth", bluetooth);
        BarState.registerLoader("vpn", vpn);
    }
}
