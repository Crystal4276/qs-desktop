import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.config
import qs.services
import qs.modules.controls

// NordVPN dans l'onglet VPN du panneau VPN, sous les profils (ARCHITECTURE § 7.9 ; carte comme Tailscale, ta demande du
// 2026-11-17) : carte (interrupteur : dernière entrée des récents / déconnexion ; détails de la connexion), pause, choix d'un
// pays puis éventuellement d'une ville.
// Onglets Recent / All countries ; la recherche (focus à l'ouverture) affiche tous les pays filtrés, débuts de nom puis débuts
// de mot d'abord ; Entrée connecte au premier résultat, Échap efface la recherche puis ferme.
// Construite seulement onglet affiché et NordVPN présent (VpnPanel.qml).
ColumnLayout {
    id: root

    readonly property Item searchInput: search.inputItem

    property string tab: ""         // onglet choisi : "recent" ou "all"
    property string expanded: ""    // pays dont les villes sont affichées
    readonly property string query: Vpn.label(search.text.trim()).toLowerCase()
    // Liste affichée : une recherche montre tous les pays, quel que soit l'onglet (effacée, l'onglet revient).
    readonly property string shown: query !== "" ? "all" : tab
    // Entrées affichées : « Pays » ou « Pays/Ville » (récents) ; aucune avant le choix de l'onglet (pas ~150 lignes pour rien).
    readonly property var rows: shown === "" ? [] : shown === "recent" ? Vpn.recent : matches(Vpn.countries, query)
    // Détails, trafic, pause : connexion établie et aucune action en cours (pendant un changement, le statut est encore l'ancien).
    readonly property bool settled: Vpn.connected && !Vpn.busy

    Layout.fillWidth: true
    spacing: Theme.panel.spacing

    Component.onCompleted: {
        tab = Vpn.recent.length > 0 ? "recent" : "all";
        Vpn.loadCountries();
    }

    // Pays contenant la recherche : ceux qui commencent par elle, puis ceux dont un mot commence par elle, puis les autres ;
    // ordre alphabétique dans chaque groupe.
    function matches(countries: var, q: string): var {
        if (q === "")
            return countries;
        const found = [];
        countries.forEach((c, i) => {
            const name = Vpn.label(c).toLowerCase();
            if (name.includes(q))
                found.push({ c, i, rank: name.startsWith(q) ? 0 : name.includes(" " + q) ? 1 : 2 });
        });
        return found.sort((a, b) => a.rank - b.rank || a.i - b.i).map(f => f.c);
    }

    function isCurrent(country: string, city: string): bool {
        return root.settled && Vpn.sameName(Vpn.country, country) && (city === "" || Vpn.sameName(Vpn.city, city));
    }

    function statusText(): string {
        const target = Vpn.requested ? Vpn.requested.map((n, i) => Vpn.label(i === 0 ? Vpn.countryKey(n) : n)).join(", ") : "";
        switch (Vpn.doing) {
        case "connect":
            return target !== "" ? `Connecting to ${target}…` : "Connecting…";
        case "disconnect":
            return "Disconnecting…";
        case "pause":
            return "Pausing…";
        }
        return Vpn.state === "Connecting" ? "Connecting…"
            : Vpn.connected ? ["Connected", [Vpn.country, Vpn.city].filter(s => s).join(", ")].filter(s => s).join(" · ")
            : Vpn.paused ? "Paused" : "Disconnected";
    }

    // --- Carte ---
    PanelCard {
        CardHeader {
            icon: Vpn.icon
            title: "NordVPN"
            active: root.settled
            status: root.statusText()

            // Déconnexion ou pause en cours : déjà coupé ; connexion en cours (commande lancée) : la couper l'annule.
            PanelSwitch {
                checked: Vpn.doing === "disconnect" || Vpn.doing === "pause" ? false : Vpn.connected || Vpn.connecting
                locked: Vpn.busy && !Vpn.cancellable
                onToggled: checked => checked ? Vpn.connectLast() : Vpn.disconnect()
            }
        }

        DetailsGrid {
            shownWhen: root.settled
            rows: [
                ["Server", Vpn.status["Server"]],
                ["Technology", Vpn.status["Current technology"]],
                ["Uptime", Vpn.status["Uptime"]],
                ["Transfer", Vpn.status["Transfer"]]
            ]
        }

        RowLayout {
            visible: root.settled
            Layout.fillWidth: true
            spacing: Theme.panel.spacing

            PanelSection {
                Layout.fillWidth: false
                text: "Pause"
            }

            Repeater {
                model: ["5m", "15m", "30m", "1h", "24h"]

                PanelButton {
                    required property string modelData
                    text: modelData
                    onClicked: Vpn.pause(modelData)
                }
            }
        }
    }

    PanelField {
        id: search
        placeholder: "Search countries"
        search: true
        onAccepted: {
            if (root.query !== "" && root.rows.length > 0 && !Vpn.busy)   // verrouillée comme les lignes
                Vpn.connect(Vpn.entryTarget(root.rows[0]));
        }
    }

    // Onglets ; « Recent » efface la recherche.
    PanelTabs {
        model: [{ key: "recent", text: "Recent" }, { key: "all", text: "All countries" }]
        current: root.shown
        onPicked: key => {
            root.tab = key;
            if (key === "recent")
                search.text = "";
        }
    }

    PanelSection {
        visible: text !== ""
        text: root.rows.length > 0 ? ""
            : root.shown === "recent" ? "No recent countries · type to search"
            : Vpn.countries.length === 0 ? (Vpn.countriesLoading ? "Loading countries…" : "Countries unavailable · reopen to retry")
            : `No country matches “${search.text.trim()}”`
    }

    PanelList {
        Repeater {
            model: ScriptModel {
                values: root.rows
            }

            ColumnLayout {
                id: entry

                required property string modelData
                readonly property string country: Vpn.entryCountry(modelData)
                readonly property string city: Vpn.entryCity(modelData)

                Layout.fillWidth: true
                spacing: 0

                // Pendant une action (connexion, pause…), lignes inactives (souris et clavier) : rien ne serait lancé. (Pas `enabled` :
                // la ligne choisie au clavier perdrait le focus, et Échap et les flèches avec ; « Cities » reste utilisable.)
                PanelRow {
                    locked: Vpn.busy
                    text: entry.city !== "" ? `${Vpn.label(entry.country)}, ${Vpn.label(entry.city)}` : Vpn.label(entry.country)
                    active: root.isCurrent(entry.country, entry.city)
                    onClicked: Vpn.connect(Vpn.entryTarget(entry.modelData))

                    PanelButton {
                        text: root.expanded === entry.country ? "Hide cities" : "Cities"
                        onClicked: {
                            // Chargement lancé d'abord : « Loading cities… » dès l'ouverture, pas « unavailable ».
                            if (root.expanded !== entry.country)
                                Vpn.loadCities(entry.country);
                            root.expanded = root.expanded === entry.country ? "" : entry.country;
                        }
                    }
                }

                PanelSection {
                    readonly property bool open: root.expanded === entry.country
                    visible: open && Vpn.cities[entry.country] === undefined
                    Layout.leftMargin: Theme.panel.iconSize + Theme.panel.spacing + Theme.panel.rowPadding   // aligné sur le texte des villes
                    text: open ? (Vpn.citiesLoading === entry.country ? "Loading cities…" : "Cities unavailable") : ""
                }

                Repeater {
                    model: root.expanded === entry.country ? (Vpn.cities[entry.country] ?? []) : []

                    PanelRow {
                        required property string modelData

                        locked: Vpn.busy
                        Layout.leftMargin: Theme.panel.iconSize + Theme.panel.spacing
                        text: Vpn.label(modelData)
                        active: root.isCurrent(entry.country, modelData)
                        onClicked: Vpn.connect([entry.country, modelData])
                    }
                }
            }
        }
    }
}
