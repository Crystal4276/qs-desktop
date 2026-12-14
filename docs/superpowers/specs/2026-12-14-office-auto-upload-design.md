# Web apps Office : import automatique depuis « Ouvrir avec »

## Intention

Remplacer la routine manuelle actuelle (`Upload`, `Ctrl+L`, `Ctrl+V`, `Entrée`) lors de l'ouverture d'un fichier local (`.pptx`, `.docx`, `.xlsx`, etc.) via **Ouvrir avec → Powerpoint / Word / Excel** par un import automatique dans Microsoft 365 Online, sans dialogue de fichiers GTK ni manipulation du presse-papiers sur le chemin nominal.

## Constat vérifié (test exploratoire)

Un test sans écriture dans OneDrive (profils copiés en temporaire, requêtes d'upload interceptées et bloquées) a vérifié un comportement **identique** sur les trois applications (`powerpoint.cloud.microsoft`, `word.cloud.microsoft`, `excel.cloud.microsoft`) :

1. La page d'accueil expose `<button data-testid="0301">Upload a file</button>`.
2. Un clic sur ce bouton ajoute un `<input type="file" accept="…">` directement dans `document.body` et appelle `input.dispatchEvent(new MouseEvent("click"))` (et non `input.click()` ni `showPicker()`).
3. L'assignation d'un `File` via `DataTransfer` puis l'envoi de `new Event("change", { bubbles: true })` déclenche aussitôt l'upload officiel de Microsoft 365 (`PUT https://graph.microsoft.com/v1.0/me/drive/root:/<nom>:/content`, ou session fragmentée pour les gros fichiers), puis l'ouverture du document dans l'éditeur.
4. Le glisser-déposer synthétique sur `#root` n'a rien déclenché : le passage par le bouton d'import et son `<input type="file">` est la bonne voie.

## Objectifs et hors-champ

- **Dans le périmètre** :
  - Import automatique **0 clic** pour PowerPoint, Word et Excel depuis « Ouvrir avec » (LibreOffice reste l'application par défaut).
  - Repli automatique **1 clic** + notification et copie du chemin si Microsoft modifie le bouton d'import ou si le fichier dépasse la limite.
  - Résilience aux redirections d'authentification (`login.microsoftonline.com`) et aux lancements simultanés / consécutifs.
  - Zéro nouveau paquet, zéro démon permanent, zéro port réseau ouvert, zéro modification des fichiers `.desktop` ni de `install.sh`.
  - Tests automatisés (`scripts/test-office-upload.py`) couvrant la file d'attente, le protocole natif, l'isolation de profil et l'injection Chromium réelle (page locale simulant Microsoft 365).
  - Mise à jour de `docs/ARCHITECTURE.md` § 7.10, `deps/README.md` et `PROGRESS.md`.
- **Hors-champ** :
  - Réécriture automatique des modifications vers le fichier local sur disque (Office Online travaille toujours sur la copie déposée dans OneDrive).
  - Synchronisation OneDrive complète (bloquée par l'approbation administrateur de l'organisation).
  - Modification de l'interface Quickshell (aucun fichier QML touché).

## Contraintes

- **Sécurité et isolation** :
  - L'hôte natif (`dotfiles/webapps/open-link`) **n'accepte jamais de chemin fourni par le navigateur**. Il ne sert que des fichiers préalablement déposés en file par `open-file` pour le `--user-data-dir` exact du processus Chromium appelant (lu dans `/proc`), non expirés (`<= 120 s`), réguliers (`S_ISREG`) et `<= 250 Mio`.
  - La file vit dans `$XDG_RUNTIME_DIR/qs-desktop/office-upload/<sha256(realpath(profil))>/` (`0700`, entrées `0600`), nettoyée automatiquement à l'expiration et à la déconnexion.
  - Les `host_permissions` et `content_scripts` de l'extension `open-links` sont strictement limités à `https://powerpoint.cloud.microsoft/*`, `https://word.cloud.microsoft/*` et `https://excel.cloud.microsoft/*` : WhatsApp, Discord, Notion, Outlook et Copilot restent totalement intouchés.
- **Zéro effet de bord hors « Ouvrir avec »** :
  - Un lancement normal de Word / Excel / PowerPoint sans fichier (`open-file -- chromium …`) ne dépose rien en file ; le script de page voit `pending: false` et sort aussitôt sans rien injecter dans `world: "MAIN"`.
  - Sur le chemin nominal, le presse-papiers utilisateur n'est pas écrasé.
- **Compatibilité dépôt** :
  - `open-file` conserve exactement sa signature (`open-file [%f] -- <commande>`), donc les modèles `.desktop`, `scripts/monitor-processes.py` et `scripts/test-install.py` restent inchangés.
  - Les profils déjà installés pointent déjà vers `dotfiles/webapps/open-link` et `dotfiles/webapps/open-links` : aucune relance d'`install.sh` n'est nécessaire.

## Approches envisagées

1. **Piloter l'import natif de la page depuis l'extension existante *(retenue)*** : réutilise `open-file`, `open-link` et `open-links` déjà en place ; laisse Microsoft 365 gérer l'authentification (pro ou perso), l'envoi (simple ou fragmenté), les conflits de noms et l'ouverture du document, avec repli 1 clic intégré si le bouton d'accueil évolue.
2. **Envoi direct vers l'API OneDrive / SharePoint depuis la session navigateur *(écartée)*** : indépendant du DOM d'accueil mais dépendant du format interne du cache MSAL, des règles Conditional Access pro et de la gestion manuelle des dossiers/conflits.
3. **Clients OneDrive natifs (`rclone`, `abraunegg/onedrive`) *(écartée)*** : bloqués par l'approbation admin Entra ID de l'organisation (`PROGRESS.md`).

## Décisions arrêtées

### 1. Relais de lancement (`dotfiles/webapps/open-file`, Python 3)
- Sans fichier (`argv[1] == "--"`), `execvp` direct de la commande Chromium.
- Avec fichier (gère chemin local ou URI `file://`, liens symboliques résolus pour les contrôles mais nom de base d'origine conservé) :
  - Extrait `--user-data-dir` de la commande après `--` ; normalise via `realpath`.
  - Purge les entrées expirées de la file du profil.
  - Vérifie que la cible est un fichier régulier lisible :
    - absent / illisible : notification d'erreur (`notify-send`) et lancement de la web app ;
    - `> 250 Mio` : repli immédiat (`wl-copy` + `notify-send` indiquant la limite) et lancement ;
    - valide : écriture atomique (`0600`) de `<timestamp_ns>-<hex>.json` (`{ id, path, name, mime, created }`) puis `execvp` de la commande Chromium (sans le fichier).

### 2. Hôte natif (`dotfiles/webapps/open-link`, Python 3)
- Conserve intégralement `{ "url": "https://…" }` → `{ "ok": bool }` (liens vers le Chromium principal).
- Identifie le profil appelant en remontant `PPid` dans `/proc/<pid>/status` et `/proc/<pid>/cmdline` jusqu'au processus Chromium portant `--user-data-dir=` (surchargeable par variable d'environnement uniquement pour les tests).
- Ajoute 4 actions strictement liées au profil appelant :
  - `peek_upload` (via `sendNativeMessage`) : retourne `{ pending: true, id, name }` pour la plus ancienne entrée valide (FIFO), ou `{ pending: false }`, **sans la consommer** (préserve le fichier en cas de redirection SSO vers `login.microsoftonline.com`).
  - `claim_upload` (`id`, via `connectNative`) : déplace atomiquement `<fichier>.json` → `<id>.claimed` (empêche tout double import entre fenêtres), revérifie `S_ISREG` et taille `<= 250 Mio`, diffuse `{ type: "meta", id, name, mime, size }`, puis des blocs `{ type: "chunk", data: "<base64>" }` de 512 Kio bruts (~683 Kio JSON, sous la limite 1 Mio de Chromium), puis `{ type: "done" }`.
  - `complete_upload` (`id`) : supprime `<id>.claimed`.
  - `fallback_upload` (`id`) : lit le chemin stocké dans `<id>.claimed`, exécute `wl-copy -- <path>` et `notify-send`, puis supprime `<id>.claimed`.

### 3. Extension Chromium (`dotfiles/webapps/open-links/`)
- `manifest.json` : ajout de `"scripting"` dans `permissions`, `host_permissions` et `content_scripts` (`upload.js`, `run_at: "document_idle"`) sur `https://{powerpoint,word,excel}.cloud.microsoft/*`.
- `background.js` : conserve le routage des liens externes ; relaie `peek_upload`, `complete_upload`, `fallback_upload`, le flux `claim_upload` par `Port` vers `upload.js`, et l'injection ponctuelle du garde `world: "MAIN"` via `chrome.scripting.executeScript`.
- `upload.js` (monde `ISOLATED`) :
  1. Appelle `peek_upload`. Si `pending: false`, s'arrête aussitôt.
  2. Attend l'apparition du bouton d'import (`MutationObserver`, délai max `15 s`) : `button[data-testid="0301"]`, sinon bouton visible dont le texte / `aria-label` correspond à `Upload a file` / `Upload` / `Charger` / `Importer` / `Téléverser`.
  3. **Chemin nominal (0 clic)** : récupère le fichier en mémoire via `claim_upload` (assemblé en `new File(chunks, name, { type: mime })`), arme le garde `world: "MAIN"` avec un jeton aléatoire `nonce`, clique le bouton. Le garde `MAIN` intercepte `EventTarget.prototype.dispatchEvent` (`click` sur `HTMLInputElement[type=file]`), `HTMLElement.prototype.click` et `HTMLInputElement.prototype.showPicker` (aucune fenêtre GTK ne s'ouvre), marque l'`<input>` avec `data-qs-upload="<nonce>"`, restaure immédiatement les prototypes d'origine et émet un événement vers `upload.js`. `upload.js` retire l'attribut, affecte `inp.files = dt.files`, envoie `new Event("change", { bubbles: true })` et appelle `complete_upload`.
  4. **Chemin de repli (bouton introuvable après 15 s)** : si le fichier est toujours en file, le charge en mémoire, arme le garde `world: "MAIN"` pour `120 s` (un simple clic manuel sur *Upload* injecte le fichier sans sélecteur GTK) et appelle `fallback_upload` (copie le chemin + notification explicite).

## Laissé à l'implémentation

- Détails de découpage interne dans `open-link` / `open-file` / `upload.js` (constantes de taille de bloc, détection MIME par `mimetypes` Python avec repli `application/octet-stream`, nettoyage des entrées expirées).
- Suite de tests `scripts/test-office-upload.py` (tests unitaires Python + test d'intégration dans un Chromium isolé avec `--load-extension` et une fausse page reproduisant le comportement exact de Microsoft 365 : `button[data-testid="0301"]` → `<input type="file">` → `dispatchEvent(click)` → `change`).
- Vérification de non-régression : `scripts/test-install.py`, `scripts/test-monitor.py`, puis essai réel sur PowerPoint (et Word / Excel).
