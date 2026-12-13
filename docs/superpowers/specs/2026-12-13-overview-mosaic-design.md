# Vue d'ensemble (Super) : mosaïque adaptative par écran — conception

Date : 2026-12-13 (suite de `docs/superpowers/specs/2026-12-11-overview-design.md`).

## Intention et pourquoi

Aujourd'hui, `OverviewWindow.qml` place strictement une seule colonne verticale par écran actif. Sur 3 écrans (`terrier`, 3/3/3), cela donne une grille 3×3 équilibrée, mais sur 1 écran (9 espaces) ou 2 écrans asymétriques (`corelabs-laptop`, 6/3), empiler 6 à 9 miniatures en une colonne les réduit à ~90 px de haut : les pastilles/icônes se chevauchent et ~85 % de la largeur reste inutilisée.

## Objectifs, hors périmètre, anti-objectifs

- **Objectifs** :
  - Toujours afficher les 9 espaces (vides compris) pour conserver les repères spatiaux et les cibles de glisser-déposer.
  - Découper automatiquement en sous-colonnes tout écran portant ≥ 4 espaces pour maximiser la taille des miniatures (ex. 1 écran → 3×3, laptop 2 écrans 6/3 → 2×3 + 1×3).
  - Remplir les sous-colonnes **par colonne** (haut → bas, puis gauche → droite) afin de garder les triplets `1-3`, `4-6`, `7-9` cohérents entre 1, 2 et 3 écrans.
- **Hors périmètre** : masquer les espaces vides, animations de réorganisation, modification des vignettes (`WorkspaceThumb`, `WindowThumb`) ou de la charte (`Theme.qml`).
- **Anti-objectifs** :
  - Ne pas altérer la disposition 3 écrans (`terrier` 3/3/3 : 1 colonne par écran, inchangée).
  - Ne jamais créer de colonne vide ni d'échelle différente d'un écran à l'autre.

## Contraintes

- Aucune valeur inventée hors de `config/Theme.qml` : `workspaceGap` (24 px) entre miniatures d'un même écran (horizontal et vertical), `columnGap` (40 px) entre écrans distincts, marges et en-têtes existants.
- Compatibilité Sway et Hyprland, zéro hypothèse de machine en dur (`hosts/` seul fixe les blocs).
- Reprise sans rupture de `flatWorkspaces`, `entries` (`Tab`), flèches directionnelles (`move`), survol, recherche et glisser-déposer.

## Approches envisagées

1. **Optimisation de l'échelle par écran avec plancher `k ≤ 3`** *(retenue)* : tout écran à 1–3 espaces reste sur 1 colonne ; tout écran à ≥ 4 espaces évalue ses grilles canoniques `(cols, rows)` sans colonne vide (`cols = ceil(k / rows)`) et retient la combinaison qui maximise l'échelle globale `s` (à égalité : moins de sous-colonnes). Produit `3×3` sur 1 écran, `2×3 + 1×3` sur le laptop 2 écrans `6/3`, `1×3 + 1×3 + 1×3` sur `terrier`, tout en s'adaptant aux écrans mixtes (`5/4` avec ultrawide).
2. **Règle fixe `rows ≤ 3`** : `cols = ceil(k / 3)`. Plus court (3 lignes), mais ignore les proportions réelles et rétrécit l'ensemble sur un duo ultrawide + écran standard en `5/4`.
3. **Optimisation globale libre (sans plancher `k ≤ 3`)** *(écartée)* : sur `terrier`, couperait les 3 espaces de l'ultrawide central en `2+1` avec un trou vide pour +14 % d'échelle, cassant la symétrie 3×3.

## Décisions actées

- **Tous les 9 espaces restent visibles** (vides inclus).
- **Remplissage par colonnes** : dans un écran à `r` rangées et `c` sous-colonnes, l'espace d'indice `j` (tri croissant des numéros) va en `col = floor(j / r)`, `row = j % r` (`1 4 7 / 2 5 8 / 3 6 9` en 1 écran ; `1 4 | 7`, `2 5 | 8`, `3 6 | 9` en `6/3`).
- **Espacements et en-têtes** : `workspaceGap` à l'intérieur d'un groupe d'écran, `columnGap` entre groupes d'écrans ; en-tête `LEFT` / `RIGHT` centré sur toute la largeur du groupe (`groupW = c * w + (c - 1) * workspaceGap`).
- **Centrage** : la mosaïque est centrée horizontalement et verticalement dans l'espace utile entre la recherche et la marge basse, les en-têtes restant collés à `workspaceGap` au-dessus de la première rangée.

## Laissé à l'implémentation

- Détail du parcours combinatoire des grilles canoniques dans `OverviewWindow.layout` (et garde éventuelle si plus de 2 écrans dépassent 3 espaces).
- Cas de tests à ajouter dans `scripts/test-overview.py` (1 écran 9 espaces en 3×3, 2 écrans `6/3` en `2×3 + 1×3`, non-régression 3 écrans `3/3/3` + captures) et mise à jour de `docs/THEME.md` § 5b / `PROGRESS.md`.
