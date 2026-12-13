# Vue d'ensemble : pastilles carrées arrondies et fermeture de fenêtres — Plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Passer les pastilles de glyphes d'espaces de la vue d'ensemble (`Super`) en carrés aux coins arrondis (`8 px`, `0 px` sous Sway) et ajouter la fermeture propre d'une fenêtre depuis la vue (bouton croix au coin haut-droit de la fenêtre survolée/sélectionnée + clic molette), sur Sway et Hyprland.

**Architecture:** Aucun nouveau fichier QML ni dépendance externe : `Theme.overview` expose les jetons dérivés strictement de valeurs existantes (`windowRadius`, `panel.smallFontSize`, `panel.warning`, `module.highlightText`), `Windows.closeWindow(w)` encapsule la fermeture native des deux compositeurs (`hl.dsp.window.close` avec `hyprlandNoAnim` sous Hyprland ; `[con_id=…] kill` sous Sway), `WindowThumb.qml` porte le bouton croix et le clic molette isolés du glisser-déposer, et `OverviewWindow.qml` applique le rayon carré arrondi aux pastilles et relie la fermeture. Tout le développement et les tests QML se font d'abord dans une copie de banc d'essai (`CLAUDE.md` règle 1), puis sont copiés d'un bloc dans le dépôt.

**Tech Stack:** Quickshell 0.3.2 (QML / Qt 6), Sway (`Quickshell.I3`), Hyprland Lua (`Quickshell.Hyprland`), Python (`scripts/test-overview.py`, `pywayland`).

**Spec:** [docs/superpowers/specs/2026-12-13-overview-badges-and-close-design.md](../specs/2026-12-13-overview-badges-and-close-design.md)

## Global Constraints

- **Règle 1 (`CLAUDE.md`)** : ne jamais modifier les fichiers QML du dépôt vivant avant validation complète sur copie de banc d'essai ; copier d'un bloc et vérifier `scripts/desktop.sh pid` et `qs log --pid`.
- **Règle 2 (`CLAUDE.md`)** : zéro couleur, police, taille, marge, arrondi ou icône inventé ; tout passe par `config/Theme.qml` en référençant des valeurs existantes ; `Theme.squareSurfaceCorners` impose `0 px` sous Sway.
- **Zéro régression screencopy** : sous Hyprland avec animations activées, fermer une fenêtre ne doit provoquer aucune ligne `Ending recording due to screencopy failure` sur les fenêtres voisines.
- **Zéro nouvel avertissement QML** : démarrage complet sur bancs Sway et Hyprland sans nouveau `WARN` / `ERROR`.

## Review Focus

1. **Clic sur la croix ne déclenche ni focus ni glisser-déposer** : appuyer/cliquer sur le bouton croix ne ferme pas la vue et ne lance pas `dragStarted` ; glisser hors de la croix avant relâchement annule le clic sans fermer la fenêtre.
2. **Clic molette isolé du clic gauche** : un clic molette sur la fenêtre ou son icône d'application ferme la fenêtre sans jamais initier un glisser-déposer ni focaliser la fenêtre ; un appui molette suivi d'un relâchement en dehors n'exécute pas la fermeture.
3. **Visibilité exclusive et non-chevauchement** : la croix n'est visible que sur la fenêtre sélectionnée (`selected && !dragging && !held`), disparaît dès le début d'un glisser-déposer, et sa marge se borne proprement sur une miniature très étroite.
4. **Sway `frozenNumber` invalidé** : fermer une fenêtre sur l'espace affiché de l'écran de la vue sous Sway invalide `frozenNumber` pour ne pas laisser une capture figée montrant encore la fenêtre disparue.
5. **Hyprland `no_anim` sur fenêtre fermée et voisines** : fermer une fenêtre dans un espace partagé (animations activées) garde les aperçus des voisines sans coupure screencopy, et si la fenêtre fermée était sélectionnée, `selectedId` est vidé proprement quand elle quitte `entries`.

---

### Task 1: Jetons de thème et `Windows.closeWindow(w)` (sur copie de banc)

**Files:**
- Modify (bench copy): `config/Theme.qml:531-557`
- Modify (bench copy): `services/Windows.qml:216-248`
- Modify (bench copy): `docs/THEME.md:140-150`

**Interfaces:**
- Produces in `Theme.overview`:
  - `badgeRadius: int` (`windowRadius` → `8` Hyprland, `0` Sway)
  - `closeGlyphPx: int` (`root.panel.smallFontSize` → `16`)
  - `closeSize: int` (`closeGlyphPx + 2 * (iconPadding + badgeBorderWidth)` → `30`)
  - `closeHoverBackground: color` (`root.panel.warning` → `red`)
  - `closeHoverText: color` (`root.module.highlightText` → `mantle`)
- Produces in `Windows`:
  - `function closeWindow(w: var): void`

- [ ] **Step 1: Créer une copie de banc dans le scratchpad**

Copier la racine du dépôt (sans `.git`, `.shots`, `__pycache__`) vers `<scratch>/bench-repo` pour y travailler sans recharger le bureau réel.

- [ ] **Step 2: Ajouter les jetons dérivés dans `config/Theme.qml` (`Theme.overview`) et mettre à jour `docs/THEME.md` § 5b**

Ajouter `badgeRadius`, `closeGlyphPx`, `closeSize`, `closeHoverBackground`, `closeHoverText` dans `Theme.overview` en ne référençant que des propriétés existantes. Mettre à jour `docs/THEME.md` § 5b (pastille carrée arrondie `8 px`, bouton de fermeture `30 px` au survol/sélection, clic molette).

- [ ] **Step 3: Implémenter `Windows.closeWindow(w)` dans `services/Windows.qml`**

- Garde `if (!w) return;`
- Sway : `I3.dispatch(\`[con_id=${w.id}] kill\`)`
- Hyprland : collecter `affected` = `address:0x${w.id}` + toutes les fenêtres de `windows` sur `w.workspace`, puis `hyprlandNoAnim(affected, [\`hl.dsp.window.close({ window = "address:0x${w.id}" })\`], "fenêtre fermée")`.

---

### Task 2: Pastilles carrées arrondies, bouton croix et clic molette dans l'UI (sur copie de banc)

**Files:**
- Modify (bench copy): `modules/overview/WindowThumb.qml`
- Modify (bench copy): `modules/overview/OverviewWindow.qml`
- Modify (bench copy): `modules/overview/Overview.qml`

**Interfaces:**
- Consumes: `Theme.overview.{badgeRadius, closeGlyphPx, closeSize, closeHoverBackground, closeHoverText, pillMargin, captionGap, badgeBackground, badgeBorder, badgeBorderWidth, badgeText}`, `Theme.icon.close`, `Windows.closeWindow(w)`.
- Produces in `WindowThumb.qml`:
  - `signal closeRequested`
  - `readonly property bool closeVisible: selected && !dragging && !held`
  - `readonly property rect closeRect` (coordonnées locales du bouton croix pour l'inspection `Overview.rects()`)
- Produces in `OverviewWindow.qml`:
  - `function closeWindow(entry: var): void`
  - `function closeButtons(): var` (pour `Overview.rects()`)
- Produces in `Overview.qml` (`rects()`):
  - ajoute `badgeRadius: Theme.overview.badgeRadius` et `closeButtons: view.closeButtons()`.

- [ ] **Step 1: Mettre à jour `modules/overview/WindowThumb.qml`**

- Ajouter `signal closeRequested`, `property bool middlePressActive: false`, et `readonly property bool closeVisible: selected && !dragging && !held`.
- Étendre les deux `MouseArea` (corps de la miniature + `iconArea`) avec `acceptedButtons: Qt.LeftButton | Qt.MiddleButton` :
  - `Qt.MiddleButton` : mémorise `middlePressActive` (si `!root.held && !root.dragging`), ne déclenche jamais `onPointerPressed` ni `onPointerMoved` ; sur `onReleased` avec `middlePressActive && containsMouse && !root.held && !root.dragging`, émet `root.closeRequested()`.
  - `Qt.LeftButton` : comportement existant inchangé (en ne passant `pressed && (mouse.buttons & Qt.LeftButton)` à `onPointerMoved`).
  - `onCanceled` : réinitialise `middlePressActive = false` puis `root.onPointerCanceled()`.
- Ajouter le bouton `closeBtn` (`Rectangle`, `z: 2` au-dessus de la `MouseArea` principale) :
  - `visible: root.closeVisible`
  - `width: Theme.overview.closeSize`, `height: width`, `radius: Theme.overview.badgeRadius`
  - marge clampée : `readonly property int margin: Math.min(root.framed ? Theme.overview.captionGap : Theme.overview.pillMargin, Math.max(0, Math.floor((Math.min(root.width, root.height) - width) / 2)))`
  - `x: root.width - width - margin`, `y: margin`
  - `color: closeArea.containsMouse ? Theme.overview.closeHoverBackground : Theme.overview.badgeBackground`
  - `border.width: Theme.overview.badgeBorderWidth`
  - `border.color: closeArea.containsMouse ? Theme.overview.closeHoverBackground : Theme.overview.badgeBorder`
  - `TextMetrics` + `Text` (`Theme.icon.close`, `Theme.font.icons`, `Theme.overview.closeGlyphPx`, centré sur `tightBoundingRect`, couleur `closeArea.containsMouse ? Theme.overview.closeHoverText : Theme.overview.badgeText`)
  - `MouseArea` (`id: closeArea`, `anchors.fill: parent`, `hoverEnabled: true`, `acceptedButtons: Qt.LeftButton | Qt.MiddleButton`, `cursorShape: Qt.PointingHandCursor`, `onClicked: if (!root.held && !root.dragging) root.closeRequested()`).

- [ ] **Step 2: Mettre à jour `modules/overview/OverviewWindow.qml` et `modules/overview/Overview.qml`**

- Pastilles d'espaces (`OverviewWindow.qml:913`) : remplacer `radius: Theme.squareSurfaceCorners ? 0 : height / 2` par `radius: Theme.overview.badgeRadius`.
- Ajouter `closeWindow(entry)` : garde `!entry || dragging || pendingDropId !== ""`, invalide `frozenNumber = -1` sous Sway si `entry.workspace === frozenNumber`, appelle `Windows.closeWindow(entry.window)`.
- Connecter `onCloseRequested: root.closeWindow(modelData)` sur `WindowThumb`.
- Dans `onEntriesChanged` : si `!selectFocused && selectedId !== "" && !entries.some(e => e.window.id === selectedId)`, remettre `selectedId = ""`.
- Ajouter `closeButtons()` dans `OverviewWindow.qml` et exposer `badgeRadius` + `closeButtons` dans `Overview.rects()`.

---

### Task 3: Tests automatisés Sway + Hyprland et vérification visuelle

**Files:**
- Modify (bench copy): `scripts/test-overview.py`

- [ ] **Step 1: Étendre `scripts/test-overview.py`**

Ajouter :
- Helper `middle_click(x, y)` (bouton Wayland `274`) et `hover_at(x, y)`.
- Vérification de `badgeRadius` (`0` sous Sway, `8` sous Hyprland).
- Vérification de la visibilité exclusive du bouton croix : exactement 1 bouton visible correspondant à la fenêtre sélectionnée, et 0 pendant un glisser-déposer.
- Test **annulation sur croix** : appui gauche sur la croix, glisser hors de la croix, relâcher → fenêtre toujours vivante, pas de drag, vue toujours ouverte.
- Test **clic gauche sur la croix** (fenêtre dédiée `Close target A` sur un espace partagé avec une autre fenêtre ; sous Hyprland avec animations activées) : fenêtre fermée, vue reste ouverte, `selectedId` nettoyé, 0 coupure screencopy sur la voisine, capture visuelle du bouton survolé avant clic.
- Test **clic molette** sur une fenêtre dédiée (`Close target B`, y compris sur l'espace affiché sous Sway pour vérifier l'invalidation de `frozenNumber`) : fenêtre fermée sans focus ni drag, vue reste ouverte.
- Test **clic molette sur l'icône d'application** (`Close target C`) : fenêtre fermée proprement.

- [ ] **Step 2: Exécuter les bancs Sway et Hyprland depuis la copie de banc**

Run:
- `python3 <bench>/scripts/test-overview.py sway <shots>`
- `python3 <bench>/scripts/test-overview.py hyprland <shots>`
Expected: 100 % PASS sur Sway et Hyprland, 0 `WARN`/`ERROR` QML nouveau, 0 coupure screencopy.

- [ ] **Step 3: Inspecter les captures visuelles**

Lire les captures PNG générées (`overview-hyprland-open.png`, `overview-hyprland-close-hover.png`, `overview-sway-open.png`, `overview-sway-close-hover.png`) avec `read_file` pour vérifier l'alignement optique des glyphes, les coins carrés arrondis `8 px` (`0 px` sous Sway) et le rendu rouge/contraste du bouton croix au survol.

---

### Task 4: Revue indépendante, déploiement atomique, `PROGRESS.md` et commit

- [ ] **Step 1: Revue de code indépendante (`code-reviewer`)**

Lancer un sous-agent `code-reviewer` (contexte frais) sur le diff du banc pour contrôler les cas limites, la charte (`Theme.qml`), la règle 6 (natif d'abord, code minimal) et les pièges Quickshell/Qt. Reproduire et corriger tout constat pertinent sur le banc.

- [ ] **Step 2: Copie atomique vers le dépôt et contrôle du bureau réel**

Copier en un seul coup les fichiers modifiés (`config/Theme.qml`, `services/Windows.qml`, `modules/overview/WindowThumb.qml`, `modules/overview/OverviewWindow.qml`, `modules/overview/Overview.qml`, `docs/THEME.md`, `scripts/test-overview.py`) dans la racine du dépôt.
Vérifier :
- `scripts/desktop.sh pid` vivant (même PID ou relance propre `scripts/dev.sh` si nécessaire),
- `qs log --pid <pid>` sans nouvel avertissement,
- IPC `scripts/ipc.sh overview open` + capture réelle + `scripts/ipc.sh overview close`.

- [ ] **Step 3: Mettre à jour `PROGRESS.md` et committer**

Consigner les changements, les tests passés et les points à tester à la main dans `PROGRESS.md`, puis committer avec Conventional Commits (`feat(overview): …`).
