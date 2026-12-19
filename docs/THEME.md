# Charte graphique

**`config/Theme.qml` porte toutes les valeurs** (couleurs, polices, tailles, marges, arrondis, délais, glyphes) et c'est le seul
endroit où elles existent. Ce document en donne les règles et les usages ; les numéros de section correspondent aux commentaires
`// § N` de `Theme.qml`. Origine de chaque valeur (Waybar, Dunst, Rofi, nwg-menu, mesures sur captures) : `docs/archive/THEME.md`.

Règles :
- aucune couleur, police, taille, marge, arrondi ou icône inventé : partir d'une valeur existante de `Theme.qml` ; si rien ne
  convient, **demander** ;
- un nouveau composant reprend le style des panneaux (§ 3) et ses valeurs viennent de groupes existants (barre, panneaux, lanceur) ;
- unités : **px logiques** (×1,5 en pixels physiques sur les écrans en scale 1.5). `1rem` de l'ancienne CSS Waybar = 20 px
  (Inter Light 12 × `text-scaling-factor` 1,25) ; Quickshell ne lit pas ce facteur, `Theme.qml` porte les px directement.

## 1. Palette

**Catppuccin Mocha**, statique (aucun générateur : pas de pywal, wallust, matugen), réunie dans `Theme.color` ; les autres groupes
n'y font que référence, avec une opacité au besoin.

| Nom | Usage principal |
|---|---|
| `mantle` | fond des pilules de la barre, des panneaux, du menu ; logo Arch « inversé » |
| `base` | fond des notifications, des listes du menu |
| `crust` | rail des curseurs |
| `text` | texte par défaut, icône du volume, remplissage des curseurs, engrenage |
| `subtext0` | texte secondaire (jours de la semaine…) |
| `surface1` | espace de travail vide ; bordure de fenêtre inactive |
| `surface2` | bouton des curseurs, jours hors du mois |
| `overlay0` | **bordure de toutes les pilules et de tous les panneaux** ; bordure de fenêtre active (Sway) |
| `overlay1` | bordure de fenêtre active (Hyprland) |
| `overlay2` | cadre des notifications |
| `teal` / `sapphire` / `blue` | espaces de travail ; `teal` : CPU ; `sapphire` : mises à jour |
| `sky` | GPU, réseau |
| `green` | mémoire, logo Arch, bouton actif ou survolé, sélection, aujourd'hui (calendrier), fond actuel (sélecteur), bordure urgente (Sway) |
| `yellow` | horloge, titres des cartes |
| `peach` | cadre des notifications critiques |
| `red` | erreurs |
| `pink` | cadre de sélection de l'outil de capture (couleur de l'ancien `slurp`) |
| `lavender`, `mauve` | espaces de travail |
| `maroon`, `flamingo`, `rosewater`, `subtext1`, `surface0` | disponibles, peu ou pas utilisés |

Hors Mocha : `rofiBg` / `rofiFg` / `rofiSel` / `rofiImg` (lanceur, anciennes valeurs Catppuccin de Rofi), `gtkText` (texte des
menus du tray, thème GTK), `papirusText` / `papirusWarning` (glyphe Wi-Fi), `slurpVeil` (voile de la capture). Fond de la barre :
transparent, seules les pilules sont opaques.

## 2. Polices

| Rôle | Police | Source |
|---|---|---|
| Texte (barre, panneaux, notifications, lanceur, menu) | `Inter` | paquet `inter-font` |
| Icônes seules (espaces, volume, engrenage, rétroéclairage, boutons) | `Symbols Nerd Font Mono` | `assets/fonts/` |
| Icônes collées à du texte Inter (horloge, CPU, mémoire, GPU, mises à jour, réseau) | `Hack Nerd Font` | `assets/fonts/` |
| Calendrier `U+F274` | `Font Awesome 7 Free` (Regular 400) | `assets/fonts/` |
| Spotify `U+F1BC` | `Font Awesome 7 Brands` | `assets/fonts/` |
| Pause `U+F04C` (module média) | `FontAwesome` (4.7) | `assets/fonts/` |
| Monospace (repli, terminaux) | `Noto Sans Mono` | `noto-fonts` |
| Repli CJK / emojis | `noto-fonts-cjk`, `noto-fonts-emoji` | paquets |

Pourquoi ces polices d'icônes exactes : ce sont celles que Waybar utilisait réellement par repli fontconfig (Inter n'a pas les
icônes). Symbols Nerd Font Mono dessine les icônes de Hack ~25 % plus grandes, et l'avance plus étroite de Hack (15,65 px à 26 px)
fixe la position du texte qui suit. Icônes batterie : codes Material Design v2 transposés dans la plage v3 de Nerd Fonts.

Règles pour Qt :
- chaque texte nomme sa police **et** sa taille (`Theme.font.*`), aucun repli implicite (qt6ct impose sinon sa police : `ARCHITECTURE.md` § 8.1) ;
- une icône collée à du texte est mise en page **dans la même ligne de texte** (texte riche, une police par segment) : un `Text` séparé
  compterait le débordement du glyphe dans sa largeur ;
- une espace située entre deux icônes est dessinée dans la police de la première icône (comme Pango) ; suivie de texte, en Inter ;
- rendu FreeType (`//@ pragma NativeTextRendering`) ;
- les polices de `assets/fonts/` sont chargées depuis le dépôt (`FontLoader` dans `Theme.qml`) : une copie système du même nom peut
  différer.

## 3. Barre et panneaux

Sous Sway, les groupes de la barre et les cadres extérieurs des panneaux, menus, lanceur, notifications, OSD et outil de capture
ont un rayon de 0 px. Sous Hyprland, ils utilisent les rayons de la charte ci-dessous. Les cartes et les contrôles intérieurs
utilisent leurs rayons habituels sur les deux compositeurs.

**Barre** (`Theme.bar`) : zone exclusive 65 px (10 de marge haute + pilule de 55 bordure comprise) ; pilules fond `mantle`, bordure
1 px `overlay0`, rayon 20 ; 10 px entre pilules et sur les côtés ; padding des modules 10 ; une seule bordure autour de chaque
groupe de modules (pilule de la config machine). Horloge : heure à largeur fixe en chiffres tabulaires (`tnum`) et date ajustée
à son texte, chacune précédée d’une seule espace Inter après son glyphe. Espaces de travail : glyphes 34 px, neuf couleurs Catppuccin par position :
`green`, `teal`, `sapphire`, `blue`, `lavender`, `mauve`, `pink`, `peach`, `red`. Chaque barre recommence au début et utilise les
N premières couleurs pour ses N espaces, sans interpolation ni espacement dans la palette. Espace affiché avec un halo
(ombre floue d'un `Canvas`), vide en `surface1` ; un glyphe par numéro selon le
profil de la machine (`Theme.icon.workspaces.jeux` : 5 Discord, 6 Spotify, 7 goutte de Deluge, 9 Steam ; `.travail` :
5 DigitalMicrograph (`nf-md-microscope`), 6 Windows 11 (`nf-dev-windows11`, U+E8E5), 7 Thunderbird, 8 Discord, 9 Spotify). Sous Hyprland,
les espaces sont précédés, dans la même pilule, de l'indicateur d'agrandissement (maquette B, ton choix du 2026-12-11) : glyphe de
34 px en `text`, `nf-md-view_dashboard_outline` en mosaïque, `nf-cod-window` avec le halo quand l'espace affiché sur l'écran a
une fenêtre agrandie (`Theme.icon.tiled` / `.maximized`, `Theme.module.layoutIndicator`) ; ni survol ni clic. Couleurs des modules : `Theme.module` ; luminosité `peach`, batterie `teal` (rouge à 30 % ou moins en décharge, même sur un chargeur trop faible).
Batterie : éclair seulement pendant une vraie charge ; sur secteur sans charge (seuil de préservation, pleine), glyphe de niveau décalé
de 2/20 et prise `power-plug` de Material Design en badge (2/3, en bas à droite), entaillée de 1,5/20 comme `battery-lock`
(`BatteryIcon.qml`, barre, carte et réglages).

La musique se dimensionne sur la place restante par écran, texte « artiste - titre » plafonné à 600 px
(`mediaTextMaxWidth`, ~ l'ancienne limite Waybar de 40 caractères) : s'il ne tient pas, artiste entier et titre abrégé
dans la place restante ; sans place pour le titre, l'artiste seul (le titre seul s'il n'y a pas d'artiste), abrégé s'il le
faut, avec au moins 3 lettres (`mediaMinLetters`) ; sinon texte retiré, comme si
le libellé rendu sortirait de la pilule : il ne reste alors que l'icône du lecteur (et l'icône de pause en pause), le haut-parleur et le
curseur. Si la pilule laisserait moins de 50 px (`mediaSnapGap`) avant sa voisine, elle se cale sur l'écart normal de 10 px. Si les modules fixes manquent encore de place, la date disparaît (heure conservée),
puis les statistiques GPU / CPU / mémoire ; restauration automatique quand la largeur revient. Le volume et son curseur restent
affichés. Luminosité et batterie partagent la dernière pilule avec le tray et les réglages dans la configuration par défaut :
padding `modulePadding` (10 px) uniquement en bord de pilule (`leading` / `trailing`), `traySpacing` (5 px) entre deux modules
d'icônes, `0 px` avant le tray (qui porte ses `trayPadding` = 6 px des deux côtés, en miroir du bouton réglages).

**Panneaux** (`Theme.panel`, cartes du tray, calendrier, réglages, audio, polkit) : style commun — fond `mantle`, bordure 1 px
`overlay0`, rayon 20, largeur 500 (celle du lanceur), 10 px sous la pilule ; titre jaune ; sections, lignes, boutons, interrupteurs
et onglets par les composants partagés de `modules/controls/` (`PanelFrame`, `PanelButton`, `PanelField`, `PanelSwitch`,
`QuickButton`, `ClearButton`, `WheelSteps`) et `modules/bar/` (`PanelRow`, `PanelSection`, `PanelCard`, `CardHeader`,
`QuickToggle`…). Délais : aperçu 150 ms, passage
icône ↔ carte 300 ms, fermeture automatique 2 s.

Composants propres : calendrier (`Theme.calendar` ; au-dessus du mois, section `Today` en `PanelSection` listant les rendez-vous en cours et à venir d'aujourd'hui — heure seule, `All day` ou `Until HH:mm`, `Nothing planned` si vide — masquée sans agenda couvrant aujourd'hui ; sous le mois, les trois prochains rendez-vous à partir de demain — jour abrégé `ddd d` sans `Tomorrow`, plus heure — ou les rendez-vous du jour choisi ; chaque section présente est séparée du mois par un filet `Theme.panel.border` en `Theme.panel.borderColor`, comme `AppMenuPanel.qml` ; lignes `CalendarEventRow.qml` : pastille `eventDot`, jour/heure en `weekday`, titre en `text` coupé à la largeur du mois ; sous chaque jour occupé, un point `dayDot` par calendrier, espacés de `dayDotSpacing` —
`otherMonth` hors du mois, `todayText` sur aujourd'hui ; jour choisi : contour `selected` (vert de la sélection, 1 px comme les
panneaux) ; aujourd'hui choisi : contour `todayText` en retrait `selectedInset`. Couleur de chaque calendrier Thunderbird, par rang : `calendars` = `teal`, `peach`, `maroon` (ni le vert
d'aujourd'hui ni le jaune du titre ; ton choix du 2026-12-11, le mauve refusé). Les couleurs choisies dans Thunderbird ne sont pas reprises : trop pâles sur `mantle`), Wi-Fi (`Theme.wifi`, glyphe dessiné sur la géométrie Papirus), batterie sur secteur
(prise en badge, voir plus haut), Bluetooth
(`Theme.bluetooth`), panneau réseau (`Theme.network`, graphe du trafic), curseurs (`Theme.slider`), niveau des entrées audio
(`Theme.levelMeter`), panneau de réglages (`Theme.quickSettings`), croix d'effacement des champs de recherche.
Bouton VPN du tray sans NordVPN actif (`Theme.icon.vpn`, bouclier `nf-md-shield_lock`, 32 px) : couleur du glyphe Wi-Fi
atténuée (`disabledOpacity`) sans tunnel, `Theme.panel.accent` avec un tunnel, les deux en alternance pendant une connexion
(rythme du Bluetooth).

`Theme.audio` : icônes Papirus des sorties (`audio-speakers` pour les DAC/enceintes, `audio-headphones` pour les casques),
partagées par les panneaux et le retour de bascule ; durée de ce retour : 3 secondes.

## 4. Notifications

`Theme.notification` : reprend la config Dunst (fond `base`, cadre `overlay2`, critique `peach`, police Inter 16 pt, titre en gras),
carte média et lignes du centre de notifications (`Theme.mediaCard`, `Theme.notificationCentre`). Le centre adapte sa hauteur
au contenu jusqu’à 10 px du bas ; le curseur et sa gouttière reprennent les valeurs de `Theme.appMenu`, sans animation. OSD (`Theme.osd`, cadre des panneaux).

Limites des agents de code (`Theme.agentUsage`, sous la carte média, 2026-12-12) : une `PanelCard` ; par agent, logo d'origine 16 px, nom en
gras et offre en `subtext0`, puis deux jauges de même largeur (fenêtre en `subtext0`, pourcentage en `text`, remise à zéro à droite :
« HH:mm » aujourd'hui, jour court de la locale à moins de 6 jours, sinon « d MMM ») au trait de la position du média (4 px, creux et remplissage du curseur). Jauge
`peach` dès 80 %, `red` dès 95 % (proposés, à valider). Problème : phrase d'aide en `Theme.panel.warning` ; limites gardées après
une relève ratée : opacité `disabledOpacity`, « checked » et l'heure de la dernière relève réussie (même format) à côté de l'offre.

Rappels calendrier Thunderbird (`NotificationPopups.qml`, `RemindersList.qml`, `SnoozePicker.qml`, 2026-12-15) : **aucun nouveau jeton dans `Theme.qml`**. Le popup groupé réutilise `Theme.notification` (fond `background`, cadre critique `frameCritical` en `peach`, largeur `width + 3 * border`, marges `paddingV` et `Theme.panel.padding`, rayon `radius`), la carte du centre de notifications une `PanelCard` et les contrôles partagés (`PanelSection`, `PanelButton`, `PanelField`, `GlyphButton`), les pastilles de calendrier `Theme.calendar.eventDot` / `.calendars`, et l'ascenseur `Theme.notificationCentre`.

## 5. Lanceur

`Theme.launcher` : couleurs Rofi (`rofiBg`, `rofiFg`, `rofiSel`, prompt `rofiImg`), Inter 20 pt, sélection `green`, cadre de rayon 20 px sous
Hyprland. Icônes d’applications de 32 px. Les lignes gardent 10 px entre le cadre d’icône et le texte (`itemSpacing` +
`itemTextMargin`, comme l’espacement du menu) ; l’en-tête conserve son espacement Rofi.

## 5b. Vue d'ensemble des fenêtres

`Theme.overview` (valeurs choisies ensemble le 2026-12-11 sur maquette) : fond d'écran flouté (`MultiEffect`, rayon 64) sous un voile
`crust` à 55 % ; marges 48 px (bord), 40 px (entre écrans), 24 px (entre espaces d'un même écran, en X et en Y). Disposition adaptative par écran (2026-12-13) : 1 colonne jusqu'à 3 espaces (`terrier` 3/3/3 inchangé), découpage en sous-colonnes maximisant l'échelle globale dès 4 espaces (1 écran → 3×3, 2 écrans 6/3 → 2×3 + 1×3), remplissage par colonnes (haut → bas, puis gauche → droite), mosaïque centrée horizontalement et verticalement dans l'espace utile. Recherche : pilule 640 × 48, `base` à 90 %, bord `surface1`,
Inter `launcherPt`. En-têtes de groupes d'écrans (centrés sur toute la largeur du groupe, à `workspaceGap` au-dessus de la 1re rangée) : Inter 14 px gras, majuscules espacées, `overlay1`. Miniature d'espace : rayon 16, bord
2 px `surface0`, ombre noire 50 % flou 24 ; pastille du glyphe d'espace (`Theme.icon.workspaces[Settings.profile]`, Symbols Nerd Font Mono 24 px centré sur sa boîte d'encre, marge interne `iconPadding`, bordure 1 px `overlay1`, carré arrondi de 38 × 38 px au rayon `badgeRadius` = 8 px) sur fond `crust`
opaque : glyphe `green` (`panel.accent`) pour l'espace affiché sur chaque écran, `text` pour les autres. Fenêtre : rayon 8 (rayon 16 si pavée seule), ombre ; survol ou sélection : cadre vert 2 px, échelle 1,03 (1 si seule) et bouton de fermeture en haut à droite (carré arrondi 30 × 30 px au rayon `badgeRadius` = 8 px, marge `pillMargin` 12 px si seule / `captionGap` 8 px si plusieurs, fond `crust`, bord 1 px `overlay1`, glyphe `Theme.icon.close` 16 px en `text`, passant en fond/bord `red` et glyphe `mantle` au survol direct ; clic molette ferme aussi la fenêtre) ; espace vide : fond d'écran seul, bord vert 2 px au survol ; espace occupé : fenêtres seules sans fond d'écran ni bande de barre ; non
trouvée : opacité 0,25. Icône 40 px sur carré `surface0` de rayon 10 ; titre Inter 16 pt sur `crust` à 90 %. Tuile (Sway, espace
caché) : `mantle`, bord 1 px `surface1`, icône 64 px, titre Inter 14 pt `subtext1`. Coins carrés sous Sway.

## 6. Panneau de réglages

Remplace le power menu Rofi ; style des panneaux (§ 3), icônes de session de `assets/` (§ 12), engrenage `U+F013` en `text`.

## 7. Menu d'applications et autres composants

- Menu d'applications (`Theme.appMenu`) : style de nwg-menu (fond `mantle` / `base`, Symbols Nerd Font Mono 20, recherche 24, survol
  translucide), disposition du menu Cinnamon.
- Sélecteur de fond (`Theme.wallpaperPicker`) : panneau à droite, marges de 10 px, hauteur disponible sous la barre ;
  vignettes 240 × 135 px, une colonne (cadre 280 px), puis trois dès 2560 px logiques (780 px).
  Panoramas et triptyques : largeur de grille, hauteur de vignette conservée.
- Outil de capture (`Theme.screenshot` : voile `slurpVeil`, cadre `pink` 4 px),
  statistiques (`Theme.monitor`), agent polkit (`Theme.polkit`) : style des panneaux.

## 8. Fenêtres (configs compositeur, `dotfiles/`)

| | Sway | Hyprland |
|---|---|---|
| Bordure | 1 px | 1 px |
| Active / inactive | `overlay0` / `surface1` | `overlay1` / `surface1` |
| Urgente | `green` | — |
| Gaps | inner 10, outer 0 | in 5, out 10 |
| Arrondi | — | 17 |
| Ombre, flou | — | ombre 4 px `rgba(1a1a1aee)` ; flou 3 px, 1 passe |

Palette côté Hyprland : `dotfiles/hypr/lua/palette.lua`.

## 9. Thèmes système

| Élément | Valeur | Paquet |
|---|---|---|
| GTK | `catppuccin-mocha-green-standard+default`, préférence sombre | `catppuccin-gtk-theme-mocha` (AUR) |
| Icônes | `Papirus-Dark` (+ repli `hicolor`) ; imposé à Quickshell par `//@ pragma IconTheme` | `papirus-icon-theme` |
| Curseur | `catppuccin-mocha-green-cursors`, taille 48 | `catppuccin-cursors-mocha` (AUR) |
| Qt (`qt6ct`) | `breeze`, style `kvantum` — sans effet sur le bureau (`ARCHITECTURE.md` § 8.1) | — |

## 10. Animations

Aucune animation propre à la barre, aux notifications ou aux menus. Le champ password du greeter et du verrouillage pulse
au survol (bordure normale ↔ verte, cycle `Theme.lock.fieldPulseDuration`, repris du Wi-Fi : 1,2 s), puis reste vert après clic
ou saisie ; clic ailleurs ou nouvel affichage : retour au repos. Les erreurs restent rouges. Sous Hyprland, les couches héritent des animations `layers*`
de la config (fondu des panneaux gardé) ; changement d'espace sans fondu ; `fadeDpms` coupé. Idées : `BACKLOG.md`.

## 11. Écran de verrouillage

Design propre (pas celui de swaylock) : `Theme.lock` — fond de l'écran flouté et assombri, horloge et date, avatar rond de 72 px, nom et champ
sur l'écran principal, palette et polices de la charte. Sous le champ, boutons ronds éteindre / redémarrer / veille (style du champ,
bordure `green` au survol ; validés le 2026-11-04). Le même design sert d'écran de connexion (§ 9 d'`ARCHITECTURE.md`).
L’avatar utilise l’image fournie de la montagne sous un ciel étoilé (`Theme.image.avatar`, PNG 216 × 216 px, cadrage centré) ;
l’initiale reste affichée si l’image ne peut pas être chargée. Cette image est commune aux comptes.

## 12. Images et icônes

- Fichiers (`assets/`, `Theme.image`) : avatar montagne fourni par l’utilisateur (`avatar.png`), logo Arch vert et `mantle` (bouton du menu), 5 icônes de session (verrouiller, se
  déconnecter, redémarrer, éteindre ; SVG avec dégradés et flou ; veille : croissant au trait `teal` → `sapphire`, dessiné le
  2026-11-04 à la suite des quatre), `tailscale.svg` (BSD-3), logos des agents de code `agents/*.svg` dans leurs couleurs d'origine (LobeHub Icons, MIT ; pas d'icône Papirus pour Claude, Codex ni Grok).
- Glyphes : `Theme.icon` (code et police de chaque glyphe ; planche : `docs/reference/glyphs.png`).
- Icônes de thème : noms **Papirus-Dark** (ceux de nm-applet, blueman, udiskie pour les modules qui les remplacent ; variante
  `16x16@2x/panel` pour le tray, choisie comme GTK : `services/Icons.qml`), icônes `hicolor` des applications (NordVPN, Steam, web apps).
- **Nouveau composant** : glyphe de `Symbols Nerd Font Mono` (ajouté à `Theme.icon`) ou icône `Papirus-Dark` ; un fichier va dans
  `assets/`, dans le même commit, avec sa licence si elle n'est pas celle du dépôt.
