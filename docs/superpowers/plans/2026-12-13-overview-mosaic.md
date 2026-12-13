# Mosaïque adaptative de la vue d'ensemble — Plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remplacer l'empilement strict d'une colonne par écran dans `modules/overview/OverviewWindow.qml` par une mosaïque adaptative par écran (remplissage par colonnes) optimisant l'échelle globale sur 1, 2, 3+ écrans.

**Architecture:** `OverviewWindow.qml` calcule pour chaque écran actif ses grilles canoniques `(cols, rows)` sans colonne vide (plancher `cols = 1` pour `k ≤ 3` espaces ; recherche exacte maximisant l'échelle globale `s` pour `k ≥ 4`, départage sur le plus petit nombre total de sous-colonnes), puis positionne les miniatures par colonnes (`workspaceGap` intra-écran, `columnGap` inter-écrans, centrage horizontal et vertical, en-têtes centrés sur toute la largeur de leur groupe). `Overview.qml` expose `columns` et `headerY` dans `rects()` pour la vérification automatisée dans `scripts/test-overview.py`.

**Tech Stack:** Quickshell 0.3.2 (Qt 6 / QML), Python 3 (`scripts/test-overview.py` sur Sway headless et Hyprland imbriqué).

**Spec:** `docs/superpowers/specs/2026-12-13-overview-mosaic-design.md`

## Global Constraints

- Aucune couleur, taille, marge, police ou icône inventée hors `config/Theme.qml` : `Theme.overview.workspaceGap` (24 px) intra-écran H et V, `Theme.overview.columnGap` (40 px) entre écrans distincts, marges et en-têtes existants.
- Tous les 9 espaces restent affichés (vides compris), remplis **par colonnes** (haut → bas, puis gauche → droite).
- Tout écran avec `k ≤ 3` espaces conserve strictement `cols = 1` (`terrier` 3/3/3 inchangé).
- Une seule échelle globale `s` pour toute la vue ; compatibilité Sway et Hyprland ; aucune hypothèse de machine en dur hors `hosts/`.
- Bureau réel vivant en permanence (`CLAUDE.md` règle 1) : développement et tests sur une copie isolée (scratchpad) avant copie atomique dans le dépôt ; ciblage par `--pid` uniquement, jamais `-c desktop`.
- Moteur JS Qt 6 : pas de `WeakMap`, `flat`, `flatMap` ni `Object.fromEntries`.

## Review Focus

1. **Écran actif avec 0 espace placé (`k = 0`)** : ne doit produire ni `NaN` ni division par zéro ; le groupe reste valide (`cols = 1`, `rows = 0`, `workspaces = []`) sans fausser l'échelle des autres écrans.
2. **Grilles canoniques sans colonne vide pour `k ≥ 4`** : une valeur naïve comme `(c = 3, r = 2)` pour `k = 4` laisserait une colonne vide ; l'énumération déduplique par `cols = Math.ceil(k / rows)` en gardant le plus petit `rows`.
3. **Égalité d'échelle globale `s` entre plusieurs combinaisons** (ex. Hyprland 2 écrans `3440×1440@1 + 2560×1440@1.5` en `5/4`, où `(2×3)+(1×4)` et `(2×3)+(2×2)` atteignent la même échelle `s`) : départage à `1e-6` près en faveur du plus petit `totalCols` (évite un découpage inutile).
4. **Centrage vertical et en-têtes `LEFT` / `RIGHT`** : quand la largeur limite l'échelle, `layout.top` suit la mosaïque centrée (`gridTop - headH`, restant à `workspaceGap` au-dessus de la 1re rangée) et chaque en-tête couvre exactement `groupW = cols * w + (cols - 1) * workspaceGap`.
5. **Transition `k = 3 → 4` lors d'un déplacement manuel d'espace** (test Sway `move workspace to output`) : l'écran central passe proprement en `2×2` sans casser le placement, les pastilles ni le test de non-régression.

---

### Task 1: Mosaïque adaptative dans `OverviewWindow.qml`, IPC `rects()` et tests bancs Sway / Hyprland

**Files:**
- Modify (d'abord sur copie scratchpad, puis copié dans Task 2): `modules/overview/OverviewWindow.qml:95-130`
- Modify: `modules/overview/Overview.qml:37-49`
- Modify: `scripts/test-overview.py:245-255,725-740`

**Interfaces:**
- Consumes: `OverviewWindow.outputs`, `OverviewWindow.placed`, `OverviewWindow.labels`, `OverviewWindow.viewWidth`, `OverviewWindow.viewHeight`, `Theme.overview` (`margin`, `columnGap`, `workspaceGap`, `searchHeight`, `iconSize`, `iconPadding`, `captionGap`, `pillPaddingV`), `Theme.bar.exclusiveZone`.
- Produces:
  - `OverviewWindow.layout` : `{ scale: real, top: int, columns: [{ label: string, x: int, width: int, workspaces: [{ number: int, x: int, y: int, width: int, height: int, output: var }] }] }`
  - `Overview.rects()` JSON : ajoute `headerY` (`int`, égal à `view.layout.top`) et `columns` (`[{ label, x, width }]`) aux champs existants (`screen`, `selected`, `highlights`, `missingPreviews`, `workspaces`, `windows`).

- [ ] **Step 1: Créer une copie de travail isolée dans le scratchpad**

Copier le dépôt (sans `.git`, `.shots`, `__pycache__`) dans `<scratch>/qs-desktop-mosaic` afin de préparer et tester sans déclencher de rechargement du vrai bureau.

- [ ] **Step 2: Ajouter les champs `headerY` et `columns` à `Overview.rects()` et les tests de mosaïque dans `scripts/test-overview.py` (copie scratchpad)**

Dans `modules/overview/Overview.qml` (`rects()`), ajouter `headerY: view.layout.top` et `columns: view.layout.columns.map(c => ({ label: c.label, x: c.x, width: c.width }))`.

Dans `scripts/test-overview.py` :
1. Sur la disposition de départ :
   - **Sway 3 écrans (`3/3/3`)** : vérifier 3 colonnes distinctes de 3 espaces chacune (`cols == 1` par écran, écart `columnGap == 40` entre groupes, écart vertical `workspaceGap == 24`, en-têtes `Left` / `Center` / `Right` alignés sur chaque colonne).
   - **Hyprland 2 écrans (`3440×1440@1 + 2560×1440@1.5`, `5/4`)** : vérifier que l'écran 1 (`5` espaces) est en **`2×3` par colonnes** (`[1,2,3]` en sous-colonne 0, `[4,5]` en sous-colonne 1, écart horizontal `24 px`, pas de colonne vide) et que l'écran 2 (`4` espaces, hauteur `912` non limitante) reste en **`1×4`** par départage `totalCols` minimal (Review Focus #2 et #3) ; vérifier que `LEFT` couvre exactement les 2 sous-colonnes de l'écran 1 (`abs(col0.width - (2 * w0 + 24)) <= 1`), `columnGap == 40` entre écrans, et `headerY` est à `headerH + 24` au-dessus de la 1re rangée centrée verticalement (Review Focus #4).
2. Mettre à jour le test Sway du déplacement manuel (`second` vers `outs[1]`, lignes 725-734) : vérifier que `outs[1]` (`[1,2,3,4]`) passe en **`2×2` par colonnes** (`1,2` à gauche, `3,4` à droite, écart `24 px`, encadré entre `outs[0]` et `outs[2]`) et que la fenêtre déplacée reste présente (Review Focus #5).
3. Ajouter à la fin du banc Sway (après le test de déplacement manuel) un bloc dédié **mosaïque multi-configurations** :
   - **2 écrans `6 / 3`** (`2560×1440` + `1920×1200`, en désactivant `outs[2]` et en plaçant `6` sur `outs[0]` via `move workspace to output`) : vérifier `outs[0]` en **`2×3` par colonnes** (`[1,2,3]` | `[4,5,6]`), `outs[1]` en **`1×3`** (`[7,8,9]`), `LEFT` couvrant les 2 sous-colonnes, `columnGap == 40`, `workspaceGap == 24`, centrage vertical ; capture `overview-sway-two-6-3.png`.
   - **2 écrans avec un écran à 0 espace** (déplacer les fenêtres/espaces restants ou utiliser 2 écrans où un n'a aucun espace placé via `move workspace`) : vérifier absence de `NaN` / largeur > 0 pour tous les espaces et aucun avertissement QML (Review Focus #1).
   - **1 écran `1920×1200` (9 espaces)** (désactiver `outs[0]` pour ne garder qu'un écran `1920×1200`) : vérifier grille **`3×3` par colonnes** (`[1,2,3]` col 0, `[4,5,6]` col 1, `[7,8,9]` col 2), `workspaceGap == 24` en X et en Y, `height > 250` (vs ~90 px avant), aucun en-tête (`columns[0].label == ""`), centrage horizontal et vertical dans la zone utile, `Tab` qui parcourt dans l'ordre colonne par colonne, et glisser-déposer fonctionnel entre deux cases de la grille ; capture `overview-sway-single.png`.

- [ ] **Step 3: Lancer `test-overview.py sway` sur la copie scratchpad pour confirmer l'échec TDD**

Run: `python3 <scratch>/qs-desktop-mosaic/scripts/test-overview.py sway`
Expected: FAIL sur les nouvelles assertions de mosaïque (`1 écran 3×3`, `2 écrans 6/3`, `2/4/3` en `2×2`).

- [ ] **Step 4: Implémenter la mosaïque adaptative dans `modules/overview/OverviewWindow.qml` (copie scratchpad)**

Dans `OverviewWindow.qml` :
- Ajouter une fonction pure `canonicalGrids(k: int): var` :
  - `k <= 0` → `[{ cols: 1, rows: 0 }]`
  - `k <= 3` → `[{ cols: 1, rows: k }]`
  - `k >= 4` → parcourt `r` de `1` à `k`, `c = Math.ceil(k / r)` ; ne conserve qu'une entrée par valeur de `c` (celle avec le plus petit `r`), triée par `c` croissant (garantit zéro colonne vide).
- Mettre à jour `readonly property var layout` :
  - Récupérer `nums` (triés croissants) et `workH(o)` pour chaque sortie de `outs`.
  - Calculer `availW = width - 2 * T.margin`, `top = T.margin + T.searchHeight + T.workspaceGap`, `headH = root.labels.some(l => l !== "") ? header.implicitHeight + T.workspaceGap : 0`, `bottom = ...`, `availH = height - top - bottom - headH`. Si `availW <= 0 || availH <= 0`, renvoyer `{ scale: 0, top: 0, columns: [] }`.
  - Évaluer les combinaisons de `canonicalGrids(k_i)` sur les sorties (parcours récursif borné : au plus 2 écrans ont `k >= 4` sur 9 espaces ; pour un cas exotique à > 3 écrans avec `k >= 4`, repli sur `Math.ceil(k / 3)` au-delà des 3 premiers pour rester O(1)).
  - Pour chaque combinaison `(c_i, r_i)` :
    - `gapW = T.columnGap * (outs.length - 1) + sum_i (T.workspaceGap * Math.max(0, c_i - 1))`
    - `rawW = sum_i (c_i * outs[i].width)` (si `rawW <= 0`, ignorer)
    - `s = (availW - gapW) / rawW`
    - Pour chaque `i` avec `r_i > 0` : `s = Math.min(s, (availH - T.workspaceGap * (r_i - 1)) / (r_i * workH(outs[i])))`
    - Retenir le meilleur `s > 0` ; à égalité (`Math.abs(s - bestS) <= 1e-6`), préférer le plus petit `totalCols = sum_i c_i`.
  - Calculer les dimensions entières `w = Math.floor(o.width * s)`, `h = Math.floor(workH(o) * s)`, `groupW = c * w + Math.max(0, c - 1) * T.workspaceGap`, `groupH = r > 0 ? r * h + (r - 1) * T.workspaceGap : 0`.
  - Centrer horizontalement `x = (width - totalGroupW) / 2` et verticalement `gridTop = top + headH + Math.max(0, Math.floor((availH - maxGroupH) / 2))`, avec `headerY = headH > 0 ? gridTop - headH : top`.
  - Placer chaque espace `nums[j]` en **remplissage par colonnes** : `col = Math.floor(j / r)`, `row = j % r`, `ws.x = Math.round(x) + col * (w + T.workspaceGap)`, `ws.y = gridTop + row * (h + T.workspaceGap)`.
  - Retourner `{ scale: s, top: headerY, columns }`.

- [ ] **Step 5: Vérifier PASS sur les bancs Sway et Hyprland + inspecter les captures**

Run:
- `python3 <scratch>/qs-desktop-mosaic/scripts/test-overview.py sway <scratch>/shots`
- `python3 <scratch>/qs-desktop-mosaic/scripts/test-overview.py hyprland <scratch>/shots`

Expected:
- 100 % PASS sur Sway et Hyprland.
- Section `--- WARN / ERROR de Quickshell ---` sans aucun nouvel avertissement.
- Ouvrir `overview-sway-single.png`, `overview-sway-two-6-3.png`, `overview-sway-open.png`, `overview-hyprland-open.png` via `read_file` pour contrôle visuel (proportions, marges, en-têtes `LEFT`/`RIGHT`, pastilles sans chevauchement, centrage vertical).

---

### Task 2: Déploiement atomique, documentation, vérification bureau réel et commit

**Files:**
- Modify: `modules/overview/OverviewWindow.qml`
- Modify: `modules/overview/Overview.qml`
- Modify: `scripts/test-overview.py`
- Modify: `docs/THEME.md:140-150`
- Modify: `PROGRESS.md:1-30`

**Interfaces:**
- Consumes: fichiers validés de la copie scratchpad (`Task 1`).
- Produces: bureau réel rechargé et vérifié, documentation et journal à jour, commits propres sur `master`.

- [ ] **Step 1: Copier atomiquement les fichiers validés dans le dépôt**

Copier `modules/overview/OverviewWindow.qml`, `modules/overview/Overview.qml` et `scripts/test-overview.py` d'un seul coup depuis la copie scratchpad vers la racine du dépôt.

- [ ] **Step 2: Mettre à jour `docs/THEME.md` § 5b et `PROGRESS.md`**

- `docs/THEME.md` § 5b : documenter la mosaïque adaptative par écran (1 colonne pour ≤ 3 espaces, découpage en sous-colonnes maximisant l'échelle dès 4 espaces, remplissage par colonnes, `workspaceGap` 24 px intra-écran, `columnGap` 40 px entre écrans, en-tête centré sur le groupe, centrage vertical).
- `PROGRESS.md` : ajouter en tête une entrée datée du 2026-12-13 résumant la demande, le fonctionnement, les résultats des bancs Sway/Hyprland, la vérification sur le bureau réel et ce qui reste à tester à la main.

- [ ] **Step 3: Vérifier le bureau réel et capturer la vue d'ensemble**

1. Vérifier que le bureau réel est vivant : `scripts/desktop.sh pid` et `qs log --pid <pid>` (aucun nouvel avertissement après rechargement à chaud ; en cas d'erreur de rechargement partiel, relancer avec `scripts/dev.sh`).
2. Vérifier la vue réelle (sur le laptop actuel en 1 écran) :
   - `scripts/ipc.sh overview open`, attendre 0,8 s, capturer via `scripts/shot.sh overview-mosaic-real`, puis `scripts/ipc.sh overview close`.
   - Vérifier la capture avec `read_file` (grille 3×3 propre, pastilles et icônes lisibles, aucun chevauchement).
3. Vérifier qu'aucun banc, processus de test ni écran virtuel `HEADLESS-*` ne traîne et nettoyer `<scratch>/qs-desktop-mosaic`.

- [ ] **Step 4: Rejouer `scripts/test-overview.py sway` et `hyprland` depuis le dépôt final puis committer**

Run:
- `python3 scripts/test-overview.py sway`
- `python3 scripts/test-overview.py hyprland`
Expected: 100 % PASS, 0 nouvel avertissement.

Commit:
```bash
git add docs/superpowers/specs/2026-12-13-overview-mosaic-design.md \
        docs/superpowers/plans/2026-12-13-overview-mosaic.md \
        modules/overview/OverviewWindow.qml modules/overview/Overview.qml \
        scripts/test-overview.py docs/THEME.md PROGRESS.md
git commit -m "feat(overview): mosaïque adaptative par écran en colonnes"
```
