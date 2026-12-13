# Vue d'ensemble (Super) : pastilles carrées arrondies et fermeture de fenêtres

## Intention

1. Harmoniser les pastilles de glyphes d'espaces de la vue d'ensemble (`Super`) en remplaçant les cercles par des carrés aux coins arrondis (`8 px`, `0 px` sous Sway).
2. Permettre de fermer des fenêtres directement depuis la vue d'ensemble, sans fermer la vue ni changer le focus, via un bouton croix discret sur la fenêtre survolée/sélectionnée et le clic molette.

## Objectifs et hors-champ

- **Dans le périmètre** :
  - Pastilles d'espaces carrées arrondies (`Theme.overview.windowRadius` = `8 px`, `0 px` sous Sway).
  - Bouton de fermeture (« Jumeau niché », variante A) visible uniquement sur la fenêtre survolée/sélectionnée, au coin haut-droit.
  - Clic molette (`Qt.MiddleButton`) sur une fenêtre (ou son icône d'application) pour la fermer.
  - Fermeture propre (comme `Super+Q`) sur Sway et Hyprland, en gardant la vue ouverte pour fermer plusieurs applications d'affilée.
  - Mise à jour de `docs/THEME.md` § 5b et extension de `scripts/test-overview.py` (Sway + Hyprland).
- **Hors-champ** : terminaison forcée (`SIGKILL`), confirmation modale, raccourci clavier supplémentaire, modification des barres ou de la mosaïque.

## Contraintes

- **Charte stricte** (`config/Theme.qml`, règle 2) : aucune couleur, police, taille ou marge inventée ; toutes les valeurs réutilisent des jetons existants de `Theme.qml`, et `Theme.squareSurfaceCorners` impose des coins carrés (`0 px`) sous Sway.
- **Zéro coupure d'aperçu** : sous Hyprland, couper `no_anim` (`hyprlandNoAnim`, 100 ms) sur la fenêtre fermée et les autres fenêtres du même espace afin que le redimensionnement des voisines ne coupe pas `ScreencopyView`. Sous Sway, invalider `frozenNumber` si la fenêtre fermée se trouvait sur l'espace figé.
- **Pas de régression sur le glisser-déposer** : un clic sur la croix ou un clic molette ne doit jamais démarrer un glisser-déposer ni focaliser la fenêtre ; pendant un glisser-déposer ou un dépôt en attente (`dragging || held`), la croix reste masquée.

## Approches envisagées

Trois styles de bouton de fermeture ont été comparés sur maquette interactive :
- **A — Jumeau niché (retenu)** : carré arrondi `crust` + bord `overlay1` dans le coin haut-droit, qui bascule en fond `red` / glyphe `mantle` au survol direct. Miroir exact de la pastille d'espace, contraste fiable sur fenêtres claires et sombres, aucun débordement sur les fenêtres adjacentes en mosaïque.
- **B — Macaron à cheval** : pastille ronde à cheval sur le coin haut-droit (écho à l'icône d'application en bas) ; écartée car elle déborde sur la fenêtre voisine dans un espace pavé.
- **C — Minimaliste (contour rouge)** : carré translucide sans aplat rouge au survol ; écartée au profit de la lisibilité et du contraste franc de A.

Pour le rayon des pastilles d'espaces, `Theme.overview.windowRadius` (`8 px`, déjà présent dans `Theme.overview` pour les fenêtres, contre `10 px` pour les icônes d'applications de `52 px`) a été retenu pour la cohérence visuelle entre la pastille d'espace (`38 px`), le bouton de fermeture (`30 px`) et les fenêtres.

## Décisions arrêtées

- **Pastilles d'espaces** (`modules/overview/OverviewWindow.qml`) : `radius: Theme.overview.windowRadius` (`8 px` sous Hyprland, `0 px` sous Sway) pour les pastilles avec glyphe (et le repli numérique hors 1–9). Dimensions (`38 × 38 px`), bord (`1 px` `overlay1`), fond (`crust`) et centrage sur boîte d'encre inchangés.
- **Bouton de fermeture** (`modules/overview/WindowThumb.qml`) :
  - Visible uniquement quand `selected && !dragging && !held` (donc sur la fenêtre survolée ou sélectionnée au clavier, jamais pendant un glisser-déposer).
  - Taille : `Theme.panel.smallFontSize + 2 * (Theme.overview.iconPadding + Theme.overview.badgeBorderWidth)` = `30 × 30 px` (même formule que la pastille d'espace).
  - Position : coin haut-droit intérieur de la miniature, à `framed ? Theme.overview.captionGap : Theme.overview.pillMargin` (`12 px` si fenêtre seule — symétrie exacte avec la pastille en haut-gauche ; `8 px` si plusieurs fenêtres).
  - Aspect : carré arrondi (`radius: Theme.overview.windowRadius`), fond `Theme.overview.badgeBackground` (`crust`), bord `Theme.overview.badgeBorderWidth` (`1 px`) `Theme.overview.badgeBorder` (`overlay1`), glyphe `Theme.icon.close` (`Theme.font.icons`, `Theme.panel.smallFontSize` = `16 px`, centré sur sa boîte d'encre via `TextMetrics`) en `Theme.overview.badgeText` (`text`).
  - Survol direct du bouton : fond et bord `Theme.panel.warning` (`red`), glyphe `Theme.module.highlightText` (`mantle`), curseur `Qt.PointingHandCursor`.
- **Clic molette** (`modules/overview/WindowThumb.qml`) : clic molette simple (`Qt.MiddleButton`) sur la miniature ou son icône d'application ferme la fenêtre (sans déclencher de focus ni de glisser-déposer).
- **Fermeture côté compositeur** (`services/Windows.qml`, `closeWindow(w)`) :
  - **Hyprland** : `hyprlandNoAnim` sur `w` et les autres fenêtres du même espace + `hl.dsp.window.close({ window = "address:0x${w.id}" })`.
  - **Sway** : `I3.dispatch("[con_id=${w.id}] kill")` ; côté `OverviewWindow`, si `w.workspace === frozenNumber`, `frozenNumber = -1`.
  - La vue d'ensemble reste ouverte ; si la fenêtre fermée était sélectionnée, `selectedId` est vidé quand elle disparaît d'`entries` (sans sauter automatiquement sur une autre fenêtre, évitant une fermeture accidentelle au clic suivant).

## Laissé à l'implémentation

- Regroupement éventuel de propriétés nommées dans `Theme.overview` (uniquement en référence aux jetons existants ci-dessus, sans valeur littérale ajoutée).
- Exposition des coordonnées du bouton de fermeture (ou de son état) dans `Overview.rects()` si utile pour la vérification automatisée dans `scripts/test-overview.py`.
- Tests sur banc isolé Sway + Hyprland (clic croix, clic molette, non-déclenchement du drag, zéro coupure screencopy sur les fenêtres voisines, capture visuelle des pastilles carrées arrondies et du bouton au repos/survol) puis déploiement atomique sur le bureau réel.
