# Vue d'ensemble des fenêtres (Super) — conception

Validée le 2026-12-11 (maquettes du compagnon visuel : tableau central, variante « icône sur chaque fenêtre »).
Remplace le mode fenêtres du lanceur (Alt+Tab) livré le même jour (`8d2dc6c`).

## But

Retrouver et rejoindre une fenêtre sur les trois écrans d'un coup d'œil : un tableau plein écran qui montre chaque espace de
travail en miniature avec le contenu de ses fenêtres, comme la vue « Activités » de GNOME.

## Comportement

- **Ouverture** : Super appuyé puis relâché seul. Plein écran sur l'écran focalisé ; les autres écrans ne changent pas.
  Super, Échap ou un clic hors des miniatures ferme. Super+touche (`$mod+w`…) ne l'ouvre pas. Rien pendant le verrouillage ;
  l'ouverture ferme les autres popups (`BarState.closePopups`).
- **Colonnes** : une par écran actif, dans l'ordre physique (x, puis y). En-tête de position calculé : 1 écran : aucun ;
  2 : `Left`, `Right` ; 3 : `Left`, `Center`, `Right` ; au-delà : `Left`, `Center 1`…`Center N`, `Right`. Aucun nom d'écran en dur.
- **Espaces** : dans chaque colonne, les espaces du bloc de cet écran (`Outputs.blocks`), vides compris, empilés par numéro.
  Miniature aux proportions de l'écran, fond d'écran de cet écran, pastille du numéro ; espace courant (focalisé) bordé de vert.
- **Fenêtres** : à leur vraie place et taille dans la miniature (flottantes comprises), icône de l'application à cheval sur le bas.
  Nom et icône : `DesktopEntries.heuristicLookup(app_id)`, sinon l'app_id.
- **Aperçus** : Hyprland : en direct pour toutes les fenêtres (`ScreencopyView` d'un `Toplevel`, espaces cachés compris, vérifié
  sur le vrai bureau). Sway (Quickshell 0.3.2 ne capture que des écrans) : espace affiché de chaque écran en direct par la capture
  de cet écran, les fenêtres posées dessus portant icône et clics ; fenêtre d'un espace caché : tuile (grande icône + titre).
  Captures actives seulement vue ouverte.
- **Souris** : survol d'une fenêtre : cadre vert, légère mise en avant, titre dessous ; clic : focus, espace affiché, pointeur au
  centre de la fenêtre (Sway : `mouse_warping container` le temps du focus ; Hyprland : `hl.dsp.cursor.move`) ; clic sur le vide
  d'une miniature : cet espace affiché sur son écran.
- **Clavier** : la frappe va à la recherche (titre, nom, app_id ; tous les mots ; « -mot » exclut) ; fenêtres non trouvées à 25 %
  d'opacité, sélection sur la première trouvée. Tab / Maj+Tab : suivante / précédente (colonne par colonne, espace par espace) ;
  flèches : fenêtre la plus proche dans la direction ; Entrée : y aller (sans sélection : rien).
- **Retirés** : mode fenêtres du lanceur et Alt+Tab (le lanceur revient à son état d'avant `8d2dc6c`).
- **Plus tard** (`BACKLOG.md`) : animations, glisser une fenêtre vers un autre espace.

## Aspect (`Theme.overview`, valeurs validées)

| Élément | Valeur |
|---|---|
| Fond | fond d'écran de l'écran focalisé, flouté (`MultiEffect`, rayon 64 px), voile `crust` à 55 % |
| Marges | 48 px au bord ; 40 px entre colonnes ; 24 px entre espaces |
| Recherche | 640 × 48 px, pilule, fond `base` 90 %, bord `surface1`, Inter 20 pt (`launcherPt`) ; « Search windows... » |
| En-têtes de colonnes | Inter 14 px gras, majuscules espacées, `overlay1` |
| Miniature d'espace | arrondi 16 px, bord 2 px `surface0`, courant : `green` (`panel.accent`) ; ombre noire 50 %, flou 24 px |
| Numéro | pastille Inter 16 px gras, fond `crust` 75 % ; courant : fond `green`, texte `crust` |
| Fenêtre | arrondi 8 px, ombre ; survol / sélection : cadre 3 px `green`, échelle 1,03 ; non trouvée : opacité 25 % |
| Icône | 40 px sur carré `surface0` arrondi 10 px |
| Titre | pilule fond `crust` 90 %, Inter 16 pt, `text` |
| Tuile Sway | fond `mantle`, bord 1 px `surface1`, icône 64 px, titre Inter 14 pt `subtext1` |
| Coins sous Sway | carrés (`squareSurfaceCorners`) |

Taille des miniatures : la plus grande qui fait tenir toutes les colonnes (proportions de chaque écran) et les espaces empilés dans
la zone sous la recherche, marges déduites.

## Architecture

- `services/Windows.qml` (existant, étendu) : par fenêtre `{ id, appId, title, name, icon, workspace, output, x, y, width, height,
  toplevel }` — géométrie relative à l'écran (Sway : `rect` de l'arbre moins celui de la sortie ; Hyprland : `at`/`size` moins la
  position du moniteur, relus par `refreshToplevels()` à l'ouverture) ; `toplevel` : `HyprlandToplevel.wayland` (Hyprland), null
  (Sway). `refresh()`, `matches(w, query)`, `show(w)` (focus + pointeur), `showWorkspace(n, output)`.
- `modules/overview/Overview.qml` : `LazyLoader` + `IpcHandler` `overview` (`toggle`, `open`, `close`).
- `modules/overview/OverviewWindow.qml` : `PanelWindow` couche Overlay, ancrée aux quatre bords, `exclusionMode: Ignore`, clavier
  exclusif ; fond, recherche, colonnes, sélection et navigation.
- `modules/overview/WorkspaceThumb.qml` : miniature d'un espace (fond, pastille, clic sur le vide, capture d'écran sous Sway si
  l'espace est affiché).
- `modules/overview/WindowThumb.qml` : une fenêtre (aperçu ou tuile, icône, cadre, titre, clic).
- Raccourcis : Sway `bindsym --release Super_L exec $ipc overview toggle` ; Hyprland : liaison au relâchement de `SUPER_L`.
  Alt+Tab retiré des deux.
- Aucune dépendance nouvelle attendue (`QtQuick.Effects` est dans `qt6-declarative`) ; sinon `deps/` dans le même commit.

## Tests

- `scripts/test-overview.py sway|hyprland` (remplace `test-windows.py`), banc isolé, fenêtres GTK factices, clavier et pointeur
  virtuels : ouverture par IPC ; recherche + Entrée → focus, espace, pointeur au centre (contre-épreuve sous Sway) ; clic sur une
  fenêtre (pointeur absolu) → focus ; clic sur le vide d'un espace → espace affiché ; Tab ; Échap ; Super seul ouvre, Super+W non
  (liaison réelle reprise des dotfiles) ; démarrage complet sans nouvel avertissement.
- Captures du banc comparées à la maquette et à `THEME.md` ; bureau réel : ouverture par IPC, capture.
- À la main : Super seul sur la vraie session, clics, trois écrans, Sway (tuiles des espaces cachés).
