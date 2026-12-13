pragma Singleton

import QtQuick
import Quickshell

// Toutes les valeurs de la charte, et seulement ici ; règles et usages : docs/THEME.md (sections « § N » ci-dessous).
// Aucune valeur inventée : partir d'une valeur existante, sinon demander.
// Unités : px logiques. 1rem de l'ancienne CSS Waybar = 20 px (THEME.md, règles).
Singleton {
    id: root

    // SWAYSOCK est aussi le signal utilisé par Compositor.
    readonly property bool squareSurfaceCorners: !!Quickshell.env("SWAYSOCK")

    // § 1 — Toutes les couleurs, ici seulement : les autres groupes y font référence (avec une opacité au besoin).
    readonly property QtObject color: QtObject {
        // Palette Catppuccin Mocha (statique, aucun générateur)
        readonly property color base: "#1e1e2e"
        readonly property color mantle: "#181825"
        readonly property color crust: "#11111b"
        readonly property color text: "#cdd6f4"
        readonly property color subtext0: "#a6adc8"
        readonly property color subtext1: "#bac2de"
        readonly property color surface0: "#313244"
        readonly property color surface1: "#45475a"
        readonly property color surface2: "#585b70"
        readonly property color overlay0: "#6c7086"
        readonly property color overlay1: "#7f849c"
        readonly property color overlay2: "#9399b2"
        readonly property color blue: "#89b4fa"
        readonly property color lavender: "#b4befe"
        readonly property color sapphire: "#74c7ec"
        readonly property color sky: "#89dceb"
        readonly property color teal: "#94e2d5"
        readonly property color green: "#a6e3a1"
        readonly property color yellow: "#f9e2af"
        readonly property color peach: "#fab387"
        readonly property color maroon: "#eba0ac"
        readonly property color red: "#f38ba8"
        readonly property color mauve: "#cba6f7"
        readonly property color pink: "#f5c2e7"
        readonly property color flamingo: "#f2cdcd"
        readonly property color rosewater: "#f5e0dc"

        // Rofi (anciennes valeurs Catppuccin, noms Rofi BG / FG / SEL / IMG) : lanceur
        readonly property color rofiBg: "#1E1D2F"
        readonly property color rofiFg: "#D9E0EE"
        readonly property color rofiSel: "#1E1E2E"
        readonly property color rofiImg: "#FAE3B0"

        // Thème GTK catppuccin-mocha-green (gtk-3.0/gtk-dark.css) : texte des menus du tray
        readonly property color gtkText: "#eff1f5"

        // Icônes Papirus (classes ColorScheme-Text / NeutralText) : glyphe Wi-Fi du tray
        readonly property color papirusText: "#dfdfdf"
        readonly property color papirusWarning: "#ff9800"

        // Blancs translucides
        readonly property color hoverWhite: Qt.rgba(1, 1, 1, 0.1)       // survol du power menu Rofi et de nwg-menu (gardée, inutilisée)
        readonly property color slurpVeil: Qt.rgba(1, 1, 1, 0x20 / 255)  // `slurp -b ffffff20` (slurp lit #RRGGBBAA, QML #AARRGGBB)
    }

    // § 2 — Polices : chaque texte nomme la sienne, aucun repli implicite
    readonly property QtObject font: QtObject {
        // Icônes : la police est celle que Waybar utilisait réellement (THEME.md § 2, « Police de chaque glyphe »)
        readonly property string icons: "Symbols Nerd Font Mono"      // modules dont le texte est l'icône
        readonly property string inlineIcons: "Hack Nerd Font"        // icônes collées à du texte Inter
        readonly property string awesome: "Font Awesome 7 Free"        // Regular (400)
        readonly property string awesomeBrands: "Font Awesome 7 Brands"
        readonly property string awesome4: "FontAwesome"               // Font Awesome 4.7
        readonly property string text: "Inter"
        readonly property string notification: "Inter"   // Dunst : Noto Sans Mono ; Inter à ta demande (police homogène)

        readonly property int barText: 26          // texte des modules
        readonly property int workspaceGlyph: 34
        readonly property int volumeIcon: 26
        readonly property int powerIcon: 28
        readonly property int defaultIcon: 20     // modules sans taille dans style.css (batterie, rétroéclairage) : texte GTK, 12 pt × 1,25
        readonly property int notificationPt: 16   // points (Pango), titre en gras
        readonly property int launcherPt: 20             // points (Pango) = 26,67 px : pas de ligne de 53 px, majuscules de 20 px (mesuré)
        readonly property int launcherSearchIconPt: 20   // points
        readonly property int appMenu: 20
        readonly property int appMenuSearch: 24
    }

    // § 3 — Barre
    readonly property QtObject bar: QtObject {
        readonly property color background: "transparent"
        readonly property int exclusiveZone: 65
        readonly property int pillHeight: 55           // bordure comprise
        readonly property int pillBorder: 1
        readonly property color pillBorderColor: root.color.overlay0
        readonly property color pillColor: root.color.mantle
        readonly property int pillRadius: root.squareSurfaceCorners ? 0 : 20
        readonly property int pillInnerRadius: Math.max(0, pillRadius - pillBorder)
        readonly property int marginTop: 10
        readonly property int spacing: 10              // entre pilules
        readonly property int marginSide: 10
        readonly property int modulePadding: 10        // haut/bas et gauche/droite
        readonly property int mediaTextMaxWidth: 600   // texte de la musique (artiste - titre) : ~ l'ancienne limite de 40 caractères (ton choix du 2026-11-10)
        readonly property int mediaSnapGap: 50         // en dessous, la pilule musique se cale sur `spacing` (ton choix du 2026-11-10)
        readonly property int mediaMinLetters: 3       // artiste seul abrégé à moins de lettres (« D… ») : icônes seules (ton choix du 2026-11-11)
        readonly property int workspacePadding: 8      // horizontal
        readonly property int menuButtonMin: 40
        readonly property int menuButtonPadding: 10
        readonly property int menuIconSize: 38
        readonly property int trayIconSize: 32
        readonly property int traySpacing: 5
        readonly property int trayPadding: 6
        readonly property int networkPadding: 10
        readonly property int networkMinWidth: 80
        readonly property int volumeIconMinWidth: 35
        readonly property int workspaceHoverRadius: 20
        readonly property real workspaceHoverAlpha: 0.1
        // halo de l'espace affiché, `text-shadow 0 0 6px currentColor` : ombre floue d'un Canvas (GlowGlyph.qml), shadowBlur mesuré
        // contre la référence (écart moyen 1,3/255) ; marge du Canvas autour du glyphe, assez large pour toute l'ombre
        readonly property real workspaceGlowBlur: 10
        readonly property int workspaceGlowMargin: 17
    }

    // § 3 — Calendrier de l'horloge (nouveau composant, ARCHITECTURE § 7.17) : valeurs reprises de la barre et du lanceur
    readonly property QtObject calendar: QtObject {
        readonly property int spacing: 10
        readonly property int titleSize: 26
        readonly property int fontSize: 20
        readonly property int cell: 40
        readonly property int todayRadius: 10
        readonly property color title: root.color.yellow   // couleur de l'horloge
        readonly property color text: root.color.text
        readonly property color weekday: root.color.subtext0
        readonly property color otherMonth: root.color.surface2
        readonly property color today: root.color.green
        readonly property color todayText: root.color.mantle
        readonly property color selected: root.color.green   // contour du jour choisi (vert de la sélection)
        readonly property int dayDot: 5         // point sous un jour avec rendez-vous, un par calendrier, à sa taille sous la ligne de base
        readonly property int dayDotSpacing: 2  // entre deux points (pixel entier : nets à l'échelle 1)
        readonly property int selectedInset: 2  // aujourd'hui choisi : retrait du contour sombre dans le vert
        readonly property int eventDot: root.network.dotSize   // pastille du calendrier Thunderbird d'un rendez-vous, comme les appareils du panneau réseau
        // Couleur de chaque calendrier Thunderbird, dans l'ordre de l'agenda (puis on recommence) : teintes vives, ni le vert
        // d'aujourd'hui ni le jaune du titre (ton choix du 2026-12-11).
        readonly property list<color> calendars: [root.color.teal, root.color.peach, root.color.maroon]
    }

    // § 3 — Panneaux des modules natifs (réseau, Bluetooth, disques, NordVPN) : nouveau composant, style du calendrier,
    // valeurs reprises de la barre, du calendrier et du lanceur (THEME.md § 3 « Panneaux »).
    readonly property QtObject panel: QtObject {
        readonly property int gap: 10                       // sous la pilule, comme le calendrier
        readonly property int previewDelay: 150             // ms : arrêt sur une icône du tray avant l'aperçu de sa carte (pas en passant ; ton choix du 2026-10-21)
        readonly property int autoCloseDelay: 2000       // ms : épinglé, pointeur hors de la carte et de l'icône → fermeture (ta demande du 2026-10-21)
        readonly property int previewGrace: 300             // ms : aperçu au survol (tray), pointeur hors de l'icône et de la carte → fermeture (passage de l'une à l'autre)
        readonly property int width: 500                    // largeur du lanceur
        readonly property color background: root.color.mantle
        readonly property int border: 1
        readonly property color borderColor: root.color.overlay0
        readonly property int radius: 20
        readonly property int frameRadius: root.squareSurfaceCorners ? 0 : radius
        readonly property int padding: 15
        readonly property int spacing: 10
        readonly property int fontSize: 20                  // texte principal (lanceur)
        readonly property int smallFontSize: 16             // texte secondaire, titres de section
        readonly property int iconSize: 24                  // icônes des lignes (lanceur)
        readonly property color text: root.color.text
        readonly property color secondaryText: root.color.subtext0
        readonly property color title: root.color.yellow   // comme le titre du calendrier
        readonly property color accent: root.color.green   // connecté, actif
        readonly property color warning: root.color.red
        readonly property int rowPadding: 8
        readonly property int rowRadius: 10                 // sélection du lanceur
        readonly property color rowHover: root.color.surface0
        readonly property color button: root.color.surface0
        readonly property color buttonHover: root.color.surface1
        readonly property int buttonPaddingV: 6
        readonly property int buttonPaddingH: 12
        readonly property int switchWidth: 44
        readonly property int switchHeight: 24
        readonly property color switchOn: root.color.green
        readonly property color switchOff: root.color.surface1
        readonly property color switchKnobOn: root.color.mantle
        readonly property color switchKnobOff: root.color.overlay2
        readonly property color fieldBackground: root.color.base
        readonly property color fieldBorder: root.color.overlay0
        readonly property color fieldFocus: root.color.green
        readonly property color fieldError: root.color.red   // mot de passe refusé, comme l'écran de verrouillage
        // Élément choisi au clavier (Tab, flèches) : liseré de la largeur de la bordure des panneaux, en `text` pour rester
        // visible sur une bascule activée (fond `green`). Nouveau, à valider.
        readonly property color focusRing: root.color.text
        readonly property real disabledOpacity: 0.5   // bouton indisponible, niveau coupé (THEME.md § 3 et § 4)
        readonly property int maxListHeight: 400            // au-delà, la liste défile
        // Cartes (Wi-Fi, filaire, Tailscale, ZeroTier ; PanelCard.qml) : fond comme le champ de saisie, icône 48 px.
        readonly property color card: root.color.base
        readonly property int cardIconSize: 48              // nouveau, à valider
    }

    // § 3 — Module Wi-Fi (nouveau composant, ta demande du 2026-10-19 ; THEME.md § 3 « Module Wi-Fi »)
    readonly property QtObject wifi: QtObject {
        // Glyphe du tray : couleurs des icônes Papirus voisines, opacité du fond.
        readonly property color glyph: root.color.papirusText
        readonly property real glyphDim: 0.35
        readonly property color glyphWarning: root.color.papirusWarning   // accès limité, comme `network-wireless-*-limited`
        readonly property int connectingDuration: 1200    // balayage du glyphe pendant la connexion (nouveau, à valider)
        readonly property int levelDuration: 250          // passage d'un niveau de signal à l'autre (nouveau, à valider)
        // Qualité du signal, de « aucun » à « excellent » (seuils de GNOME, Network.qml).
        readonly property list<color> quality: [root.color.red, root.color.peach, root.color.yellow, root.color.green, root.color.green]
    }

    // § 3 — Panneau Bluetooth (ta demande du 2026-10-26 ; THEME.md § 3 « Panneau Bluetooth »)
    readonly property QtObject bluetooth: QtObject {
        // Connexion, déconnexion, appairage, allumage : icône de la ligne qui pulse (opacité 1 → disabledOpacity → 1), icône du
        // tray qui alterne allumé / connecté à chaque demi-cycle. Même rythme que le balayage du glyphe Wi-Fi.
        readonly property int busyDuration: root.wifi.connectingDuration
    }

    // § 3 — Panneau réseau (refonte du 2026-10-19 ; THEME.md § 3 « Panneau réseau »)
    readonly property QtObject network: QtObject {
        readonly property int graphHeight: 64                 // nouveau, à valider
        readonly property int graphLine: 2                    // nouveau, à valider
        readonly property real graphFill: 0.25                // aire sous la courbe descendante (nouveau, à valider)
        readonly property color down: root.color.sky          // couleur du module réseau de la barre
        readonly property color up: root.color.peach          // nouveau, à valider
        readonly property color online: root.color.green      // appareil en ligne (point), comme l'état connecté
        readonly property color offline: root.color.surface2  // comme les jours hors du mois du calendrier
        readonly property int dotSize: 10                     // nouveau, à valider
    }

    // § 3 — Curseur de volume
    readonly property QtObject slider: QtObject {
        readonly property int minWidth: 50
        readonly property int padding: 20
        readonly property int troughHeight: 15
        readonly property int troughRadius: 15
        readonly property color trough: root.color.crust
        readonly property color fill: root.color.text
        readonly property int knobSize: 20
        readonly property color knob: root.color.surface2
    }

    // § 3 — Niveau capté par une entrée audio (panneau audio ; ta demande du 2026-10-26) : trait de la position de la carte
    // média, creux du curseur, remplissage en dégradé (ta demande) ; échelle validée par toi le 2026-10-26 ; écart et descente
    // lissée nouveaux, à valider.
    readonly property QtObject levelMeter: QtObject {
        readonly property int height: root.mediaCard.progressHeight     // 4 px
        readonly property int gap: 6                                    // sous le rail ou le nom
        readonly property color trough: root.slider.trough
        // Dégradé du vide au plein (ta demande du 2026-10-26) : bleu, vert, jaune, pêche, rouge.
        readonly property list<color> gradient: [root.color.blue, root.color.green, root.color.yellow, root.color.peach, root.color.red]
        readonly property real range: 40                                // dB : -40 dBFS → vide (bruit de la pièce relevé : -37 à -40), 0 dBFS → plein
        readonly property int smoothing: 100                            // ms : constante de temps de la descente (montée immédiate)
    }

    // § 3 — Couleurs des modules
    readonly property QtObject module: QtObject {
        // Premières couleurs par position dans chaque barre, jusqu'à neuf espaces (THEME.md § 3).
        readonly property list<color> workspaces: [root.color.green, root.color.teal, root.color.sapphire, root.color.blue,
            root.color.lavender, root.color.mauve, root.color.pink, root.color.peach, root.color.red]
        readonly property color workspaceEmpty: root.color.surface1
        readonly property color layoutIndicator: root.color.text   // indicateur d'agrandissement (Hyprland), deux états (ton choix du 2026-12-11)
        readonly property color updates: root.color.sapphire
        readonly property color gpu: root.color.sky
        readonly property color cpu: root.color.teal
        readonly property color memory: root.color.green
        readonly property color clock: root.color.yellow
        readonly property color network: root.color.sky
        readonly property color volume: root.color.text
        readonly property color media: root.color.text
        readonly property color settings: root.color.text    // engrenage (ton choix du 2026-10-16 ; power : `red`)
        readonly property color battery: root.color.teal
        readonly property color batteryWarning: root.color.red
        readonly property color backlight: root.color.peach
        readonly property color menuActiveBackground: root.color.green
        readonly property color highlightText: root.color.mantle   // survol en contrastes inversés (bouton Arch, mises à jour, horloge)
        readonly property color statsHighlight: root.module.memory // survol de la pilule GPU / CPU / mémoire, en bloc (ta demande du 2026-10-21)
    }

    // Glyphes (planche docs/reference/glyphs.png), avec leur police
    readonly property QtObject icon: QtObject {
        // font.icons (Symbols Nerd Font Mono)
        // par numéro, 1 à 9, selon le profil de la machine (Settings.profile) ; jeux : 7 Deluge (goutte), 9 Steam ;
        // travail : 5 DigitalMicrograph (nf-md-microscope), 6 Windows 11 (nf-dev-windows11), 7 Thunderbird, 8 Discord-WhatsApp, 9 Spotify
        readonly property var workspaces: ({
            jeux: ["\ue79a", "\ue78c", "\uf32e", "\u{f043e}", "\uf1ff", "\uf1bc", "\uf043", "\uf0e0", "\uf1b6"],
            travail: ["\ue79a", "\ue78c", "\uf32e", "\u{f043e}", "\u{f0654}", "\ue8e5", "\uf0e0", "\uf1ff", "\uf1bc"]
        })
        readonly property list<string> volume: ["\uf026", "\uf027", "\uf028"]  // 0–33, 34–66, 67–100 %
        readonly property string muted: "\uf466"
        readonly property string microphone: "\uf130"        // OSD (nouveau, 2026-10-16) : nf-fa-microphone
        readonly property string microphoneMuted: "\uf131"   // nf-fa-microphone_slash
        readonly property string search: "\uf002"
        readonly property string vpn: "\u{f099d}"            // bouton VPN du tray sans NordVPN actif (2026-12-04) : nf-md-shield_lock
        readonly property list<string> backlight: ["\ue38d", "\ue3d3", "\ue3d1", "\ue3cf", "\ue3ce", "\ue3cd", "\ue3ca", "\ue3c8", "\ue39b"]
        // batterie : codes v2 de la config Waybar (U+F578…U+F583) transposés en Nerd Fonts v3 (+0xEFA89), même dessin
        readonly property list<string> battery: ["\u{f0083}", "\u{f007a}", "\u{f007b}", "\u{f007c}", "\u{f007d}", "\u{f007e}", "\u{f007e}", "\u{f007f}", "\u{f0080}", "\u{f0081}", "\u{f0082}", "\u{f0079}"]
        readonly property string batteryCharging: "\u{f0084}"
        readonly property string previous: "\uf053"   // calendrier épinglé : mois précédent
        readonly property string next: "\uf054"       // mois suivant ; panneau de réglages : liste repliée
        // Panneau de réglages façon GNOME (nouveau, 2026-10-16)
        readonly property string settings: "\uf013"            // nf-fa-gear : bouton de la barre (remplace power)
        readonly property string expanded: "\uf078"            // nf-fa-chevron_down : liste dépliée
        readonly property string screenshot: "\u{f0100}"       // nf-md-camera
        readonly property string wallpaper: "\u{f0e09}"        // nf-md-wallpaper : utilitaire de changement de fond (2026-10-17)
        // Outil de capture (nouveau, 2026-10-17) : modes zone / écran / fenêtre, fermer
        readonly property string captureArea: "\u{f0a6d}"      // nf-md-selection_drag
        readonly property string captureScreen: "\u{f0379}"    // nf-md-monitor
        readonly property string captureWindow: "\u{f0614}"    // nf-md-application_outline
        readonly property string close: "\u{f0156}"            // nf-md-close
        readonly property string sortDown: "\u{f035d}"         // nf-md-menu_down (tri décroissant, panneau de statistiques)
        readonly property string sortUp: "\u{f0360}"           // nf-md-menu_up
        readonly property string powerSaver: "\u{f032a}"       // nf-md-leaf
        readonly property string balanced: "\u{f05d1}"         // nf-md-scale_balance
        readonly property string performance: "\u{f04c5}"     // nf-md-speedometer
        readonly property string doNotDisturb: "\u{f009b}"     // nf-md-bell_off
        readonly property string keepAwake: "\u{f0176}"        // nf-md-coffee
        readonly property string nightLight: "\u{f0594}"       // nf-md-weather_night
        readonly property string hdr: "\u{f0d7d}"              // nf-md-hdr
        readonly property string vrr: "\u{f1104}"              // nf-md-monitor_shimmer
        readonly property string airplane: "\u{f001d}"         // nf-md-airplane
        readonly property string history: "\u{f02da}"          // nf-md-history : menu, aucun fichier récent (2026-10-21)
        // Indicateur d'agrandissement, à gauche des espaces (Hyprland ; maquette B choisie le 2026-12-11)
        readonly property string tiled: "\u{f0a1d}"            // nf-md-view_dashboard_outline : fenêtres en mosaïque
        readonly property string maximized: "\ueb7f"           // nf-cod-window : fenêtre agrandie

        // font.inlineIcons (Hack Nerd Font)
        readonly property string updates: "\u{f01a7}"
        readonly property string gpu: "\u{f0379}"
        readonly property string cpu: "\uec19"
        readonly property string memory: "\uefc5"        // nf-fa-memory
        readonly property string clock: "\ue385"
        readonly property string download: "\u{f1625}"
        readonly property string upload: "\u{f1628}"
        readonly property string launcherPrompt: "\uf444"   // prompt du lanceur (`display-drun`), Inter → Hack Nerd Font par repli

        // font.awesome / awesomeBrands / awesome4
        readonly property string calendar: "\uf274"   // font.awesome
        readonly property string spotify: "\uf1bc"    // font.awesomeBrands
        // Icône par lecteur (`player-icons` de Waybar), avec la police où Pango la trouvait (pango-view, 2026-10-16) ;
        // clé : nom MPRIS du lecteur (sans instance), `default` sinon.
        readonly property var players: ({
            default: { font: root.font.awesome4, glyph: "\uf04b" },
            spotify: { font: root.font.awesomeBrands, glyph: spotify },
            discord: { font: root.font.inlineIcons, glyph: "\uf1ff" },
            firefox: { font: root.font.awesomeBrands, glyph: "\uf269" },
            chromium: { font: root.font.awesomeBrands, glyph: "\uf268" },
            io: { font: root.font.awesome4, glyph: "\uf03d" }
        })
        readonly property string paused: "\uf04c"     // font.awesome4
        // Carte média du centre de notifications (nouveau, 2026-10-16), font.icons
        readonly property string mediaPrevious: "\uf048"
        readonly property string mediaPlay: "\uf04b"
        readonly property string mediaPause: "\uf04c"
        readonly property string mediaNext: "\uf051"
    }

    // § 12 — Images embarquées
    readonly property QtObject image: QtObject {
        readonly property url avatar: Quickshell.shellPath("assets/avatar.png")
        readonly property url archGreen: Quickshell.shellPath("assets/arch_linux_icon_green.svg")
        readonly property url archMantle: Quickshell.shellPath("assets/arch_linux_icon_mantle.svg")
        readonly property url lock: Quickshell.shellPath("assets/lock.svg")
        readonly property url logout: Quickshell.shellPath("assets/logout.svg")
        readonly property url restart: Quickshell.shellPath("assets/restart.svg")
        readonly property url shutdown: Quickshell.shellPath("assets/shutdown.svg")
        // Veille (phase 11) : croissant au trait, dégradé teal → sapphire, à la suite des quatre autres.
        readonly property url suspend: Quickshell.shellPath("assets/suspend.svg")
        // Logo officiel (dépôt tailscale/tailscale, client/systray/tailscale.svg) : carte de l'onglet Tailscale.
        readonly property url tailscale: Quickshell.shellPath("assets/tailscale.svg")
        // Logos des agents de code, dans leurs couleurs d'origine (LobeHub Icons, MIT ; assets/agents/SOURCE.md ; ta demande du
        // 2026-12-12). Pas d'icône Papirus pour Claude, Codex ni Grok.
        readonly property url claude: Quickshell.shellPath("assets/agents/claude.svg")
        readonly property url codex: Quickshell.shellPath("assets/agents/codex.svg")
        readonly property url agy: Quickshell.shellPath("assets/agents/agy.svg")
        readonly property url grok: Quickshell.shellPath("assets/agents/grok.svg")
    }

    // § 3 — Panneau de réglages façon GNOME (style des panneaux)
    readonly property QtObject quickSettings: QtObject {
        readonly property int imageSize: root.bar.trayIconSize        // icônes SVG du power menu : 32 px (48 dans Rofi)
        readonly property int glyphSize: root.panel.iconSize          // glyphes des boutons et des bascules : 24 px
        readonly property int buttonPadding: root.panel.buttonPaddingV
        readonly property int columns: 2                              // bascules en 2 colonnes, comme GNOME
        readonly property color checked: root.panel.accent            // bascule activée : fond `green`…
        readonly property color checkedText: root.module.highlightText   // …texte `mantle` (contraste inversé, comme le lanceur)
        // Curseur de température de la veilleuse (clic droit sur sa bascule) : dégradé du niveau d'entrée audio (ton choix du
        // 2026-11-18), glyphe comme les bascules.
        readonly property list<color> warmthGradient: root.levelMeter.gradient
        readonly property color warmthIcon: root.panel.text
    }

    // Sorties audio : DAC/enceintes et casques, retour de bascule bref (choix du 2026-11-20).
    readonly property QtObject audio: QtObject {
        readonly property string speakersIcon: "audio-speakers"
        readonly property string headphonesIcon: "audio-headphones"
        readonly property int switchTimeout: 3000
    }

    // § 4 — Notifications
    readonly property QtObject notification: QtObject {
        readonly property int offset: 4               // coin bas-droit, x et y
        readonly property int width: 600
        readonly property int maxHeight: 600
        readonly property int gap: 20
        readonly property color background: root.color.base
        readonly property color foreground: root.color.text
        readonly property int border: 1
        readonly property color frame: root.color.overlay2
        readonly property color frameCritical: root.color.peach
        readonly property int radius: root.squareSurfaceCorners ? 0 : 15
        readonly property int paddingV: 16
        readonly property int paddingH: 8
        readonly property int textPadding: 32         // icône → texte
        readonly property int iconSize: 100
        readonly property int progressHeight: 20
        readonly property int progressFrame: 4
        readonly property int progressMaxWidth: 300
        readonly property color progressFill: root.color.blue   // non fixé dans dunstrc (défauts Dunst hors palette) : `blue`, ton choix du 2026-10-16
    }

    // § 4 — Carte média du centre de notifications (refaite le 2026-10-20, ta demande : compacte, une bande de trois lignes) :
    // tailles et couleurs de la charte, combinaison nouvelle, à valider.
    readonly property QtObject mediaCard: QtObject {
        readonly property int padding: root.panel.spacing                // 10 px
        readonly property int artSize: 76                                // ta demande : 3 lignes de texte (61 px) + 25 %
        readonly property int artRadius: root.panel.rowRadius / 2        // 5 px : dans une carte à coins 10 px, padding 10 px
        readonly property int buttonSize: root.bar.trayIconSize          // boutons ronds 32 px (taille du tray)
        readonly property int glyphSize: root.panel.smallFontSize        // 16 px
        // Lecture : fond `text` (remplissage des curseurs), glyphe `mantle` ; `green` jugé trop fort (ta remarque du 2026-10-20).
        readonly property color play: root.slider.fill
        readonly property color playGlyph: root.color.mantle
        readonly property color buttonHover: root.panel.rowHover         // précédent / suivant : sans fond, `surface0` au survol
        // Position : trait fin (épaisseur du cadre de la barre de progression des notifications), bouton au survol seulement.
        readonly property int progressHeight: root.notification.progressFrame   // 4 px
        readonly property int knobSize: 3 * progressHeight                       // 12 px
        readonly property color trough: root.slider.trough
        readonly property color fill: root.slider.fill
    }

    // § 4 — Centre de notifications : limites des agents de code (AgentUsageCard.qml, ta demande du 2026-12-12). Tailles et
    // jauge de la carte média ; seuils et couleurs d'alerte proposés, à valider.
    readonly property QtObject agentUsage: QtObject {
        readonly property int logoSize: root.mediaCard.glyphSize          // 16 px, comme les glyphes de la carte média
        readonly property int barHeight: root.mediaCard.progressHeight    // 4 px, trait de la position du média
        readonly property color trough: root.mediaCard.trough
        readonly property color fill: root.mediaCard.fill
        readonly property real high: 0.8                                  // à partir de 80 % : `peach`
        readonly property color highFill: root.color.peach
        readonly property real critical: 0.95                             // à partir de 95 % : `red`
        readonly property color criticalFill: root.color.red
    }

    // § 4 — Centre de notifications : lignes de l'historique (refaites le 2026-10-20, ta demande ; disposition de KDE / GNOME)
    readonly property QtObject notificationCentre: QtObject {
        // Défilement : charte du menu d’applications, sans nouvelles dimensions.
        readonly property int scrollbarWidth: root.appMenu.scrollbarWidth
        readonly property int scrollbarInset: root.appMenu.scrollbarInset
        readonly property int scrollbarMinLength: root.appMenu.scrollbarMinLength
        readonly property color scrollbar: root.appMenu.scrollbar
        readonly property color scrollbarHover: root.appMenu.scrollbarHover
        readonly property int iconSize: root.bar.trayIconSize   // icône ou image : 32 px (taille du tray)
        readonly property string genericIcon: "preferences-desktop-notification"   // sans icône, ou icône illisible
        readonly property int bodyLines: 2                      // corps replié ; déplié : 6 lignes (DEFAULT_EXPAND_LINES de GNOME)
        readonly property int expandedLines: 6
    }

    // § 4 — OSD (nouveau composant, 2026-10-16 ; cadre des panneaux) — position et durée proposées, à valider
    readonly property QtObject osd: QtObject {
        readonly property int marginBottom: root.bar.exclusiveZone             // au bas de l'écran, même écart que la zone de la barre en haut
        readonly property int levelWidth: root.notification.progressMaxWidth   // comme la barre de progression des notifications
        readonly property int duration: 1500                                   // ms, comme l'OSD de GNOME (osdWindow.js)
    }

    // § 5 — Lanceur
    readonly property QtObject launcher: QtObject {
        readonly property int width: 500
        readonly property int height: 1000
        readonly property color background: root.color.rofiBg
        readonly property int border: 1
        readonly property color borderColor: root.color.overlay0
        readonly property int radius: root.squareSurfaceCorners ? 0 : 20
        readonly property int padding: 15
        readonly property int spacing: 15
        readonly property color searchButton: root.color.rofiSel
        readonly property int searchButtonPaddingV: 8
        readonly property int searchButtonPaddingH: 12
        readonly property color prompt: root.color.rofiImg
        readonly property int promptPadding: 8
        readonly property string placeholder: "Search..."
        readonly property color placeholderColor: root.color.rofiFg
        readonly property int entryUnderline: 2
        readonly property color entryUnderlineColor: root.color.overlay0
        readonly property int entryRadius: 10
        readonly property int entryPadding: 8
        readonly property int listSpacing: 4
        readonly property int itemPadding: 6
        readonly property int itemRadius: 4
        readonly property int itemIconSize: root.bar.trayIconSize // 32 px : lisibles face au texte du launcher
        readonly property int itemTextMargin: root.panel.spacing - itemSpacing // icône → texte : 10 px au total, comme le menu
        readonly property int itemSpacing: 2      // icône → texte, et entre bouton loupe, prompt et champ : espacement par défaut des boîtes Rofi
        readonly property color text: root.color.rofiFg
        // Sélection : survol des cartes des panneaux (`surface0`), texte inchangé (ton choix du 2026-10-21 ; Rofi : fond `green`, texte `SEL`).
        readonly property color selected: root.panel.rowHover
        readonly property int selectedRadius: 10
    }

    // § 5b — Vue d'ensemble (modules/overview, Super) : valeurs choisies ensemble le 2026-12-11 (maquette au tiers de l'échelle,
    // docs/superpowers/specs/2026-12-11-overview-design.md). Pastilles et titre : marges tirées de la maquette.
    readonly property QtObject overview: QtObject {
        readonly property int blur: 64                                   // rayon max du flou du fond (MultiEffect)
        readonly property color veil: Qt.alpha(root.color.crust, 0.55)
        readonly property int margin: 48                                 // bord de l'écran
        readonly property int columnGap: 40
        readonly property int workspaceGap: 24                           // entre espaces, et sous les en-têtes et la recherche
        readonly property int searchWidth: 640
        readonly property int searchHeight: 48
        readonly property color searchBackground: Qt.alpha(root.color.base, 0.9)
        readonly property color searchBorder: root.color.surface1
        readonly property int searchBorderWidth: 1
        readonly property color searchText: root.launcher.text
        readonly property color placeholderColor: root.color.subtext0
        readonly property string placeholder: "Search windows..."
        readonly property int headerPx: 14                               // en-têtes de colonnes, gras, majuscules espacées
        readonly property real headerLetterSpacing: 2
        readonly property color header: root.color.overlay1
        readonly property string left: "Left"
        readonly property string center: "Center"
        readonly property string right: "Right"
        readonly property int radius: root.squareSurfaceCorners ? 0 : 16  // miniature d'espace
        readonly property int border: 2
        readonly property color borderColor: root.color.surface0
        readonly property color current: root.panel.accent               // pastille de l'espace affiché, sélection
        readonly property color background: root.color.mantle           // miniature sans fond d'écran
        readonly property color shadow: Qt.rgba(0, 0, 0, 0.5)
        readonly property int shadowBlur: 24
        readonly property int glyphPx: 24                                // pastille du glyphe d'espace (Symbols Nerd Font Mono)
        readonly property int pillMargin: 12                             // pastille : écart au coin de la miniature
        readonly property int pillPaddingH: 12
        readonly property int pillPaddingV: 4
        readonly property color badgeBackground: root.color.crust        // opaque, lisible sur toute fenêtre
        readonly property color badgeBorder: root.color.overlay1         // bordure de fenêtre active du compositeur, toujours identique
        readonly property int badgeBorderWidth: 1                        // comme la bordure de fenêtre du compositeur (1 px)
        readonly property color badgeText: root.color.text
        readonly property int windowRadius: root.squareSurfaceCorners ? 0 : 8
        readonly property int badgeRadius: windowRadius                  // pastille d'espace et bouton de fermeture (8 px, 0 sous Sway)
        readonly property int closeGlyphPx: root.panel.smallFontSize     // 16 px, comme la croix des notifications
        readonly property int closeSize: closeGlyphPx + 2 * (iconPadding + badgeBorderWidth)   // 30 px, même formule que la pastille
        readonly property color closeHoverBackground: root.panel.warning // red
        readonly property color closeHoverText: root.module.highlightText // mantle (contraste inversé)
        readonly property int selectedBorder: 2                           // cadre de sélection (fenêtre, espace survolé)
        readonly property real selectedScale: 1.03
        readonly property real unmatchedOpacity: 0.25
        readonly property int iconSize: 40                               // icône d'application, à cheval sur le bas de la fenêtre
        readonly property int iconPadding: 6
        readonly property int iconRadius: root.squareSurfaceCorners ? 0 : 10
        readonly property color iconBackground: root.color.surface0
        readonly property int captionGap: 8                              // sous l'icône
        readonly property int captionPt: 16
        readonly property color captionBackground: Qt.alpha(root.color.crust, 0.9)
        readonly property color captionText: root.color.text
        readonly property color tile: root.color.mantle                  // fenêtre sans aperçu (Sway, espace caché)
        readonly property color tileBorder: root.color.surface1
        readonly property int tileBorderWidth: 1
        readonly property int tileIconSize: 64
        readonly property int tilePt: 14
        readonly property color tileText: root.color.subtext1
    }

    // § 7 — Menu d'applications (style actuel de nwg-menu)
    readonly property QtObject appMenu: QtObject {
        readonly property color background: root.color.mantle
        readonly property color listBackground: root.color.base
        readonly property int border: 1
        readonly property color borderColor: root.color.overlay0
        readonly property int radius: 20
        readonly property int frameRadius: root.squareSurfaceCorners ? 0 : radius
        readonly property int itemPadding: 5
        readonly property int itemMargin: 2
        readonly property int itemRadius: 20
        readonly property color text: root.color.text
        // Survol / sélection : survol des cartes des panneaux (`surface0`), texte inchangé (ton choix du 2026-10-21 ; nwg-menu : `green`).
        readonly property color selected: root.panel.rowHover
        readonly property int searchUnderline: 1
        readonly property color searchUnderlineColor: root.color.overlay2
        readonly property color searchNoResults: root.color.red   // recherche sans résultat (ton choix du 2026-10-21)
        readonly property int searchRadius: 10
        readonly property int scrollbarWidth: 25
        readonly property color scrollbar: root.color.overlay0
        readonly property color scrollbarHover: root.color.overlay1
        // Tailles d'icônes de nwg-menu (-isl 48, -iss 24), réparties sur la disposition de Cinnamon (ton choix du 2026-10-17) :
        // 48 px pour les applications (nom + description sur deux lignes), 24 px pour les catégories, dossiers et favoris.
        readonly property int largeIconSize: 48
        readonly property int smallIconSize: 24
        readonly property int descriptionFontSize: root.panel.smallFontSize
        readonly property color description: root.panel.secondaryText
        readonly property int padding: root.panel.padding
        readonly property int spacing: root.panel.spacing
        readonly property int appsWidth: root.launcher.width                  // colonne des applications : largeur du lanceur
        // Colonne de gauche au plus : 180 px de Cinnamon pour un texte de 10 pt (13,3 px), ramenés au texte de 20 px (ton choix
        // du 2026-10-17) ; au-delà, les noms de favoris sont abrégés.
        readonly property int sidebarMaxWidth: 270
        // Pointeur hors du menu → fermeture (ta demande du 2026-10-21 : 2 s), comme le calendrier épinglé.
        readonly property int autoCloseDelay: root.panel.autoCloseDelay
        // Curseur de défilement du thème GTK (catppuccin) : bordure transparente de 4 px, au moins 24 px de haut, arrondi complet.
        readonly property int scrollbarInset: 4
        readonly property int scrollbarMinLength: 24
        // Icônes du thème (Papirus-Dark) : catégories (clés de Apps.categoryList), dossiers (clés de Places.folders), fichiers.
        readonly property string allIcon: "applications-all"
        readonly property string recentIcon: "document-open-recent"
        readonly property var categoryIcons: ({
            System: "applications-system",
            Settings: "preferences-desktop",
            Development: "applications-development",
            Game: "applications-games",
            Graphics: "applications-graphics",
            AudioVideo: "applications-multimedia",
            Network: "applications-internet",
            Office: "applications-office",
            Education: "applications-education",
            Science: "applications-science",
            Utility: "applications-accessories",
            Other: "applications-other"
        })
        readonly property var placeIcons: ({
            HOME: "user-home",
            DOCUMENTS: "folder-documents",
            DOWNLOAD: "folder-download",
            MUSIC: "folder-music",
            PICTURES: "folder-pictures",
            VIDEOS: "folder-videos"
        })
        readonly property string fileIcon: "text-x-generic"
    }

    // Utilitaire de changement de fond (nouveau composant) : style des panneaux ; fond actuel entouré de `green` (comme une bascule
    // activée). Taille des vignettes : ton choix du 2026-10-17.
    readonly property QtObject wallpaperPicker: QtObject {
        readonly property int thumbWidth: 240
        readonly property int thumbHeight: 135      // 16:9
        readonly property int columns: 1
        readonly property int wideColumns: 3
        readonly property int wideScreenWidth: 2560 // largeur logique ; la hauteur disponible détermine les rangées
        readonly property int selectionPadding: root.appMenu.itemPadding
        readonly property color selection: root.color.green      // fond actuel : un état, comme une bascule activée
        readonly property color hover: root.panel.rowHover
        readonly property int radius: root.panel.rowRadius
    }

    // Outil de capture (nouveau, phase 8b) : voile et cadre de ta sélection actuelle (slurp), barre d'outils au style des panneaux.
    readonly property QtObject screenshot: QtObject {
        readonly property color veil: root.color.slurpVeil          // hors de la sélection (`slurp -b ffffff20 -c f5c2e7 -w 4`)
        readonly property color selection: root.color.pink
        readonly property int border: 4
        readonly property color hover: Qt.alpha(root.color.pink, 0.25)   // écran ou fenêtre sous le pointeur
        readonly property int gap: root.panel.gap                   // barre d'outils : distance au bas de l'écran
        readonly property string notificationIcon: "accessories-screenshot"   // capture enregistrée (Papirus), si l'aperçu manque
        // Zone : un point à moins de `snap` px logiques d'un bord d'écran s'y colle ; une zone qui déborde de moins sur un
        // écran ne le prend pas (sinon une bande de lui, toute l'image à son échelle).
        readonly property int snap: 8
    }

    // Panneau de statistiques système (nouveau, phase 8b ; remplace btop et nvtop) : style des panneaux ; jauges aux couleurs des modules
    // du thème (processeur `teal`, mémoire `green`, GPU `sky`, disques `blue`), piste `surface0`. Largeur, hauteur des jauges et nombre
    // de lignes de processus : validés pour une première version (2026-10-19).
    readonly property QtObject monitor: QtObject {
        readonly property int width: 1100
        readonly property int barHeight: 8
        readonly property color track: root.panel.button
        readonly property color cpu: root.module.cpu
        readonly property color memory: root.module.memory
        readonly property color gpu: root.color.sky
        readonly property color disk: root.color.blue
        readonly property int coreColumns: 4
        readonly property int toggleDuration: root.wifi.levelDuration  // same short transition as signal gauges
        readonly property int processRows: 14
        readonly property color selected: root.panel.rowHover
    }

    // Agent polkit (modules/polkit/PolkitDialog.qml) : cadre des panneaux ; icône de l'application à la moitié de celle des
    // notifications (50 px, validé avec la phase 8b).
    readonly property QtObject polkit: QtObject {
        readonly property int iconSize: root.notification.iconSize / 2
    }

    // Écran de verrouillage (nouveau design, ARCHITECTURE § 7.12) : fond d'écran de chaque écran flouté et assombri, horloge, date ;
    // sur l'écran principal, avatar et nom de l'utilisateur, champ du mot de passe. Maquette validée le 2026-10-17.
    readonly property QtObject lock: QtObject {
        readonly property int blur: 64                            // rayon max du flou (MultiEffect)
        readonly property color dim: Qt.alpha(root.color.crust, 0.45)
        readonly property int clockSize: 120
        readonly property int clockWeight: Font.Light
        readonly property color clock: root.color.text
        readonly property int dateSize: 26
        readonly property color date: root.color.subtext1
        readonly property int avatarSize: 72
        readonly property color avatar: root.color.green
        readonly property color avatarText: root.color.mantle
        readonly property int avatarTextSize: avatarSize / 2
        readonly property int avatarWeight: Font.DemiBold
        readonly property int userSize: 20
        readonly property color user: root.color.text
        readonly property int fieldWidth: 360
        readonly property int fieldHeight: 56
        readonly property color field: Qt.alpha(root.color.mantle, 0.85)
        readonly property color fieldBorder: root.color.overlay0
        readonly property color fieldFocus: root.color.green
        readonly property color fieldError: root.color.red
        readonly property int fieldPulseDuration: root.wifi.connectingDuration
        readonly property int fieldFontSize: 20
        readonly property color dot: root.color.text
        readonly property int dotSize: 10
        readonly property int messageSize: 16
        readonly property int messageHeight: messageSize * 1.5   // ligne réservée : le champ ne bouge pas avec le message
        readonly property color message: root.color.subtext0
        readonly property color error: root.color.red
        readonly property color warning: root.color.yellow   // verrouillage majuscules
        readonly property int spacing: 24
        readonly property int gap: 64                          // entre la date et l'utilisateur
        // Éteindre, redémarrer, veille (PowerRow, verrouillage et écran de connexion) : boutons ronds de la hauteur du champ,
        // images de la charte à la taille du panneau de réglages.
        readonly property int powerSize: fieldHeight
        readonly property int powerImageSize: root.quickSettings.imageSize
        // Pastille de la session (écran de connexion) : largeur du champ, moins haute (marges des lignes de panneau) ; sa liste
        // reprend le style des panneaux de la barre (Theme.panel).
        readonly property int sessionHeight: fieldHeight - 2 * root.panel.rowPadding
    }

    // Polices embarquées (assets/fonts, ARCHITECTURE § 8.3) chargées depuis le dépôt : prioritaires sur une copie système
    // du même nom, qui peut différer (ex. `fa-brands-400.woff2` du paquet woff2-font-awesome).
    readonly property list<FontLoader> embeddedFonts: [
        FontLoader { source: Quickshell.shellPath("assets/fonts/SymbolsNerdFontMono-Regular.ttf") },
        FontLoader { source: Quickshell.shellPath("assets/fonts/HackNerdFont-Regular.ttf") },
        FontLoader { source: Quickshell.shellPath("assets/fonts/FontAwesome7Free-Regular-400.otf") },
        FontLoader { source: Quickshell.shellPath("assets/fonts/FontAwesome7Brands-Regular-400.otf") },
        FontLoader { source: Quickshell.shellPath("assets/fonts/FontAwesome4-Regular.ttf") }
    ]

    // Glyphe d'un niveau (0–100 %) dans une liste de paliers, comme `getIcon` de Waybar : palier = floor(p / floor(100 / n)).
    function level(icons: var, percent: int): string {
        return icons[Math.min(Math.floor(percent / Math.floor(100 / icons.length)), icons.length - 1)];
    }

    // § 9 — Thèmes système
    readonly property string iconTheme: "Papirus-Dark"   // imposé par `//@ pragma IconTheme` dans shell.qml

}
