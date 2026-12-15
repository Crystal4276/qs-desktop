# Rappels calendrier Thunderbird dans les notifications Quickshell

## Intention

Remplacer la fenêtre de rappel Thunderbird (`calendar-alarm-dialog.xhtml`), qui s'ouvre en tuile plein cadre sur le bureau (Hyprland et Sway) faute de règle flottante, par les notifications natives de `qs-desktop` avec les mêmes actions que Thunderbird (*Dismiss*, *Snooze* préréglé et personnalisé, *Details*, lien cliquable, *Snooze all* / *Dismiss all*).

Le principe directeur est d'être **léger, minimal et natif** : aucune surcouche inutile, aucun nouveau démon ni processus permanent, aucune dépendance ajoutée, aucune modification de `Notifs.qml`, et aucune écriture permanente dans `prefs.js` de Thunderbird.

## Constats vérifiés

### Thunderbird 160 (`omni.ja` et profil local en lecture seule)

- `CalAlarmMonitor` (`@mozilla.org/calendar/alarm-monitor;1`, singleton, `.wrappedJSObject`) stocke les alarmes `DISPLAY` déclenchées dans `this.mAlarms` (paires `[item, alarm]`), joue le son via `NotificationSounds.playCustomSound` lorsque `calendar.alarms.playsound` est actif (plafonné par `calendar.alarms.maxsoundsperminute`, défaut `5`), puis lit `calendar.alarms.show` (défaut `true`, valeur active du profil) avant d'ouvrir `chrome://calendar/content/calendar-alarm-dialog.xhtml` (`windowtype="Calendar:AlarmWindow"`).
- `CalCachedCalendar.downstreamRefresh()` (`CalCachedCalendar.sys.mjs:730-738`) émet `onLoad` à chaque synchronisation (toutes les 2 min pour Owl via `REFRESH_MINUTES = 2`). `CalAlarmService.calendarObserver.onLoad()` répond par `initAlarms([calendar])` (`CalAlarmService.sys.mjs:1101-1120`), qui pose `mLoadedCalendars[calendar.id] = false`, appelle synchronement `onRemoveAlarmsByCalendar`, lance `findAlarms` en asynchrone (plusieurs ticks), réémet `onAlarm` pour les rappels non acquittés, puis appelle `onAlarmsLoaded(calendar)`. À l'inverse, `unobserveCalendar(calendar)` (`:643-647`) appelle `onRemoveAlarmsByCalendar` sans poser `mLoadedCalendars[calendar.id] = false`. De même, `updateAlarmsForModifiedItem` (`:660-678`, ex. RSVP d'un invité) appelle synchronement `removeAlarmsForOccurrences` puis `addAlarmsForOccurrences`.
- `calendar-alarm-dialog.js` passe par `Cc["@mozilla.org/calendar/alarm-service;1"].getService(Ci.calIAlarmService).wrappedJSObject` (`.wrappedJSObject` requis pour les méthodes `async` et `IgnoredAlarmsStore`) pour `dismissAlarm(item, alarm)` et `snoozeAlarm(item, alarm, duration)`, appelées **sans `await`** et **autorisées hors ligne**. Les deux retirent l'alarme et enregistrent `IgnoredAlarmsStore.add(aItem, now)` synchronement avant `await modifyItem(...)`, et avalent les erreurs `modifyItem` (journal d'avertissement uniquement ; un *Snooze* refusé côté serveur reste donc un ignore local).
- Fermer `calendar-alarm-dialog.xhtml` déclenche `finishWindow()`, qui **reporte automatiquement** toutes les alarmes restantes de `calendar.alarms.defaultsnoozelength` (défaut `5` min), sauf si `gShutdownDetected === true`.
- `calIDuration.minutes` étant un entier 16 bits signé (`short`), Thunderbird décompose toute durée en `weeks` + `minutes` puis appelle `.normalize()`, et rejette toute durée dépassant `Ci.calIAlarmService.MAX_SNOOZE_MONTHS`.
- `onDismissAllAlarms` déduplique par `item.parentItem.hashId`. `snoozeAllItems` ne garde que les éléments modifiables (`cal.acl.isCalendarWritable(item.calendar) && cal.acl.userCanModifyItem(item)`) et filtre via `alarmService.selectSnoozeAllEntries?.(entries)`.
- `onItemDetails` ouvre la fiche via `cal.window.getCalendarWindow().openEventDialogForViewing(item, true)` (ou `cal.window.goToCalendar(...)`).
- Les notifications OS intégrées (`calendar.notifications.times` / `onNotification`) n'exposent ni *Dismiss* ni *Snooze* et ignorent les `VALARM` par événement.

### `qs-desktop` (Quickshell 0.3.2)

- `Quickshell.Io.Socket` et `SplitParser` existent nativement (déjà utilisés par `services/Idle.qml`).
- `services/Notifs.qml` (864 lignes) gère `org.freedesktop.Notifications` avec `maxTimeout = 4000` ms hors urgence critique ; l'historique de `NotificationsPanel.qml` est figé sans boutons d'action.
- `modules/bar/NotificationsPanel.qml` affiche déjà des cartes actives fixes en haut (`MediaCard`, `AgentUsageCard`) au-dessus de l'historique. `Panel.qml` suspend `autoCloseDelay` lorsque `holdOpen` est vrai ou qu'un `PanelField` a le focus (`typing`).
- `Compositor.showAppWindow("org.mozilla.Thunderbird")` focalise la fenêtre Thunderbird existante puis toute nouvelle fenêtre qu'elle ouvre dans les 3 s, sans déplacer le pointeur, sur Sway comme sur Hyprland.
- `dotfiles/hypr/lua/windowrules.lua` et `dotfiles/sway/config` routent `org.mozilla.Thunderbird` sur `$ws_mail` sans règle `float` pour le dialogue de rappels.
- Contraintes `docs/DEVELOPMENT.md` : tout nouveau composant QML va dans son propre fichier (jamais `component X:` inline dans un fichier déjà chargé) ; `WeakMap`, `flat`, `flatMap` et `Object.fromEntries` sont absents du moteur JS Qt 6 ; toute valeur visuelle vient de `config/Theme.qml`.

### `mcp-thunderbird` (extension `0.11.0`)

- L'Experiment `mcpCalendar` (`extension/calendar/api.js`) est déjà déclaré avec `"events": ["startup"]` dans `extension/manifest.json`.
- `mcp_thunderbird/bridge.py` écoute sur `$XDG_RUNTIME_DIR/mcp-thunderbird.sock` (`0600`) et achemine déjà des trames non sollicitées (`kind == "assistant"`) via `_AssistantProxy`.
- `mcp_thunderbird/agenda.py` attribue à chaque calendrier son rang lexicographique parmi les identifiants non-`storage` (pour `Theme.calendar.calendars`).

## Objectifs, non-objectifs et anti-objectifs

### Objectifs

- **Double affichage (option A)** :
  1. Un **popup groupé** en bas à droite (`NotificationPopups.qml`, au-dessus des `NotificationCard` normales), reprenant l'esthétique des notifications critiques (`Theme.notification`, bordure `peach`, largeur 600 px), qui reste affiché jusqu'à action ou repli manuel, et **perce le mode « ne pas déranger »**.
  2. Une **carte active** en haut du panneau de la cloche (`NotificationsPanel.qml`, `PanelCard` au-dessus de `MediaCard` et `AgentUsageCard`, masquée quand aucun rappel n'est actif) listant tous les rappels en attente, y compris ceux repliés du popup.
- **Indicateur de cloche** : dans `Tray.qml`, la cloche passe à `notification-active` tant qu'au moins un rappel est actif (sauf en « ne pas déranger », où `notification-disabled` reste prioritaire, comme pour les notifications critiques).
- **Parité des options Thunderbird** :
  - Par rappel (événement ou tâche, tous calendriers où Thunderbird déclenche des alarmes `DISPLAY`) : pastille couleur du calendrier (alignée sur `Agenda.qml`), titre en texte brut, horaire + temps relatif, lieu (avec premier lien `http(s)://` cliquable si présent), **Details**, **Snooze** (8 préréglages `5m`, `10m`, `15m`, `30m`, `45m`, `1h`, `2h`, `1d` + saisie personnalisée nombre + `min`/`h`/`d` + `OK`, dépliés inline dans la carte ; désactivé si l'élément n'est pas modifiable), **Dismiss**.
  - Dès 2 rappels actifs : **Snooze all** (désactivé si aucun rappel n'est modifiable) et **Dismiss all**.
  - Si au moins un rappel est sur un calendrier en lecture seule, une mention discrète l'indique (comme Thunderbird).
- **Repli du popup sans acquittement** : le bouton `×`, le clic milieu ou le clic droit sur le popup **replient** seulement le popup (les rappels restent actifs dans la cloche, aucun `dismiss` ni `snooze` envoyé). Un clic droit ferme aussi les popups `Notifs` normaux.
- **Synchronisation et repli de secours** :
  - Tout rappel acquitté ou reporté ailleurs (Thunderbird, téléphone, autre machine) disparaît aussitôt du popup et de la cloche.
  - Si aucun client Quickshell n'est connecté (ou après une coupure de plus de 5 s), Thunderbird ouvre normalement sa fenêtre `calendar-alarm-dialog.xhtml`.
- **Zéro surcouche** : aucun nouveau processus permanent, aucun nouveau paquet, aucun nouvel outil MCP, aucune modification de `Notifs.qml`, aucun nouveau jeton dans `Theme.qml`, aucun nouvel Experiment dans `extension/`.

### Non-objectifs

- Modifier la politique sonore de Thunderbird (`calendar.alarms.playsound` reste tel quel ; l'utilisateur peut ajouter `"thunderbird"` à `doNotDisturb.muteApps` s'il le souhaite).
- Remplacer les notifications de nouveaux courriels ou modifier `calendar.notifications.times`.
- Exposer des outils MCP d'acquittement/snooze à Claude Code ou Codex (`server.py` inchangé).
- Ajouter une règle `float` pour `calendar-alarm-dialog.xhtml` (elle ne sert plus que de secours en cas d'absence de Quickshell).
- Créer ou modifier les rappels d'un événement.

### Anti-objectifs

- Perdre un rappel silencieusement (rechargement à chaud de Quickshell, plantage de `qs`, redémarrage de Thunderbird, désactivation de l'extension).
- Déclencher involontairement le snooze automatique de 5 min de `finishWindow()` lors de la prise de relais d'une fenêtre `Calendar:AlarmWindow` déjà ouverte.
- Interpréter le titre ou le lieu d'une invitation comme du markup Qt/HTML, ou ouvrir un schéma d'URL autre que `http://` / `https://`.
- Bloquer la boucle `stdin` de `bridge.py` ou les requêtes MCP à cause d'un abonné socket lent.
- Confondre repli du popup et `Dismiss`.
- Prendre le focus clavier dans `NotificationPopups` hors saisie explicite d'une durée personnalisée.
- Exposer l'acquittement/snooze à un agent IA (règle 3 de `mcp-thunderbird` : aucune action déclenchée par du contenu non fiable).

## Contraintes

- `mcp-thunderbird` : local uniquement (règle 1, socket `0600` dans `$XDG_RUNTIME_DIR`, aucun import de `mcp_thunderbird.assistant`), profil Thunderbird en lecture seule (règle 4, aucune écriture dans `prefs.js`), zéro donnée réelle dans le dépôt (règle 5), mise à jour de l'extension installée via `bin/restart-thunderbird --install-extension` après accord avant redémarrage.
- `qs-desktop` : bureau rechargé à chaud à chaque sauvegarde QML — préparation et tests sur copie isolée / banc Sway headless avant copie d'un seul coup ; `QS_TEST=1` ne doit jamais toucher au socket réel (uniquement `QS_REMINDERS_SOCKET`) ; zéro chemin absolu machine en dur dans `hosts/` ; charte `Theme.qml` stricte ; prise en charge Sway et Hyprland.

## Approches envisagées

1. **Socket Unix direct sur `mcp-thunderbird.sock` via `Quickshell.Io.Socket` *(retenue)***
   - `mcpCalendar` intercepte `CalAlarmMonitor` tant qu'un abonné est connecté (grâce de 5 s) ; `bridge.py` ajoute un mode d'abonnement JSON-lines et 5 ops d'action sur son socket privé existant ; `qs-desktop` ajoute `services/Reminders.qml` (`Quickshell.Io.Socket`, comme `Idle.qml`), activé uniquement via `Settings.remindersSocket` dans `hosts/<machine>.json`, et deux petits composants QML partagés (`SnoozePicker.qml`, `RemindersList.qml`).
   - *Compromis* : zéro nouveau processus, zéro dépendance, `Notifs.qml` intact, détection exacte de présence de Quickshell pour le secours Thunderbird. Contrat JSON-lines local propre au couple `mcp-thunderbird` ↔ `qs-desktop` (en dehors de `qs-desktop`, Thunderbird garde sa fenêtre).
2. **D-Bus `org.freedesktop.Notifications` + extension de `Notifs.qml`** *(écartée)*
   - `bridge.py` (via `python-gobject`/`Gio.DBus`, car `nsIAlertsService` ne permet ni urgence critique ni hints personnalisés) émettrait des notifications résidentes critiques avec actions plates et hints privés ; `Notifs.qml` regrouperait les rappels, transformerait les actions en menu/saisie et garderait les actions vivantes dans la cloche.
   - *Pourquoi écartée* : `org.freedesktop.Notifications` ne couvre ni sous-menus, ni durée libre, ni *Snooze/Dismiss all*, ni repli sans fermeture — il faudrait quand même inventer un protocole privé, alourdir `Notifs.qml`, ajouter une boucle GLib/D-Bus à `mcp-thunderbird` et surveiller `NameOwnerChanged` pour le secours.
3. **Sous-processus `python3 -m mcp_thunderbird.reminders` via `Process` + NDJSON** *(écartée)*
   - Même contrat que l'approche 1, mais relayé par un script Python permanent lancé par `qs-desktop` (`Settings.remindersCommand`, comme `Agenda.qml`).
   - *Pourquoi écartée* : processus permanent superflu alors que `Quickshell.Io.Socket` parle nativement aux sockets Unix.

L'approche 1 a été retenue parce qu'elle répond directement à l'exigence de légèreté et de solution la plus native sans surcouche.

## Conception détaillée

### 1. Protocole JSON-lines (`$XDG_RUNTIME_DIR/mcp-thunderbird.sock`)

#### Abonnement

Le client ouvre le socket et envoie :

```json
{"op":"subscribeReminders"}
```

La connexion reste ouverte en mode bidirectionnel (une trame JSON UTF-8 par ligne, `\n`).

- `bridge.py` libère `client_sem` dès l'entrée en mode abonné et applique un plafond distinct `MAX_REMINDER_SUBSCRIBERS = 8` (au-delà : `{"ok":false,"bridge":true,"error":"too many reminder subscribers"}\n` puis fermeture).
- À la connexion, `_ReminderHub` renvoie immédiatement le dernier instantané connu (s'il existe) et notifie Thunderbird `{"kind":"reminders","type":"subscribers","count":n}` lors des transitions `0 → 1` et `1 → 0` (ainsi qu'une demande d'instantané si aucun n'est encore en cache ou lors d'une reconnexion).
- Chaque instantané reçu de Thunderbird (`kind == "reminders"`) met à jour le cache du hub et est diffusé de façon **non bloquante** à tous les abonnés : un emplacement coalescent par abonné (remplace l'instantané précédent non encore envoyé) plus une file bornée de réponses d'action ; toute écriture qui échoue ou dépasse 2 s ferme l'abonné sans jamais bloquer la lecture `stdin` ni les requêtes MCP.
- À l'arrêt de `bridge.py` (EOF sur `stdin`), tous les abonnés sont fermés proprement.

Format d'instantané (liste `reminders` triée par date de début croissante, comme `widgetAlarmComptor`) :

```json
{
  "kind": "reminders",
  "defaultSnoozeMinutes": 5,
  "maxSnoozeMonths": 6,
  "reminders": [
    {
      "key": "uuid-par-declenchement",
      "title": "Point projet",
      "start": "2026-12-15T14:30:00.000Z",
      "end": "2026-12-15T15:00:00.000Z",
      "alarmTime": "2026-12-15T14:15:00.000Z",
      "allDay": false,
      "isTodo": false,
      "location": "https://meet.example/abc",
      "locationUrl": "https://meet.example/abc",
      "calendar": 0,
      "calendarName": "Work",
      "canSnooze": true
    }
  ]
}
```

- `key` : UUID généré par `cal.getUUID()` à la première apparition du `triggerKey` = `(calendar.id, item.hashId, alarm.icalString, effectiveFireIso)` — où `effectiveFireIso` est le maximum UTC de `cal.alarms.calculateAlarmDate(item, alarm)` (date journée entière ramenée à minuit dans `alarmService.timezone`, puis UTC) et de `X-MOZ-SNOOZE-TIME` (ou `X-MOZ-SNOOZE-TIME-${item.recurrenceId.nativeTime}` pour une occurrence), exactement comme `CalAlarmService.sys.mjs:405-429`. L'UUID est conservé tant que ce `triggerKey` reste actif (dans `monitor.mAlarms`, en attente de rechargement dans `stagedByCalendar`, ou avant la fin d'une diffusion coalescée), puis purgé dès qu'il est réellement retiré. Il reste donc stable pendant les rechargements Owl (2 min), les éditions sans changement d'alarme (ex. RSVP) et les rechargements à chaud `qs`, et est renouvelé dès qu'un *Snooze* expire, que l'heure de l'alarme/événement change, ou après un redémarrage de Thunderbird (aucune collision avec `tuckedKeys`).
- `start` / `end` : ISO 8601 UTC, ou `YYYY-MM-DD` si `allDay` (comme `Agenda.qml`), ou `""` si absent. Pour une tâche (`isTodo`), `start` est `entryDate || dueDate` (sinon `""`, repli sur `alarmTime`).
- `locationUrl` : première URL `https?://` extraite de `location` (même règle de ponctuation finale que `textToHtml` dans `background.js`), sinon `""`.
- `calendar` : rang lexicographique de `calendar.id` parmi les calendriers non-`storage` retournés par `cal.manager.getCalendars()`, `-1` pour un calendrier `storage`.
- `canSnooze` : `Boolean(cal.acl.isCalendarWritable(item.calendar) && cal.acl.userCanModifyItem(item))`.

#### Actions

Les 5 ops suivantes sont validées par `_fields()` dans `bridge.py` et acceptées **aussi bien** sur une connexion abonnée (avec `id` entier ou chaîne non vide `<= 64` car. ; réponse `{"kind":"reply","id":<id>,"ok":...}\n`) qu'en requête ponctuelle standard (pour les tests/CLI) :

| Op | Paramètres | Réponse nominale |
|---|---|---|
| `dismissReminder` | `key` (`^[A-Za-z0-9_{}-]{1,128}$`) | `{ok: true, dismissed: true}` ou `{ok: true, gone: true}` |
| `snoozeReminder` | `key`, `minutes` (`int` strict `1..5256000`) | `{ok: true, snoozed: true, minutes}` ou `{ok: true, gone: true}` |
| `dismissAllReminders` | `keys` optionnel (liste non vide de `1..200` `key` valides) | `{ok: true, dismissed: n}` |
| `snoozeAllReminders` | `minutes` (`int` strict `1..5256000`), `keys` optionnel (`1..200` `key`) | `{ok: true, snoozed: n, minutes}` |
| `openReminder` | `key` | `{ok: true, opened: true}` ou `{ok: true, gone: true}` |

Sur la connexion abonnée, une ligne invalide ou une op hors de cette liste renvoie `{"kind":"reply","id":<id si présent>,"ok":false,"error":"..."}\n` sans fermer l'abonnement (une ligne dépassant `MAX_SOCKET_LINE` ferme la connexion). Les actions de l'abonné sont exécutées hors du verrou du hub (dans un fil de travail par abonné ou le fil lecteur de l'abonné) afin qu'un `relay.ask` lent (jusqu'à `TIMEOUT`) ne retarde jamais la diffusion des instantanés.

### 2. Côté `mcp-thunderbird`

Fichiers modifiés : `extension/calendar/api.js`, `extension/calendar/schema.json`, `extension/background.js`, `extension/manifest.json` (version `0.11.0` → `0.12.0`), `mcp_thunderbird/bridge.py`.

#### Interception dans `extension/calendar/api.js`

- `ensureReminderBridge()` (appelé dans `onStartup()` et `getAPI()`, démonté dans `onShutdown(isAppShutdown)`) récupère `CalAlarmMonitor` (`Cc["@mozilla.org/calendar/alarm-monitor;1"].getService(Ci.calIAlarmServiceObserver).wrappedJSObject`) et enveloppe `onAlarm`, `onRemoveAlarmsByItem`, `onRemoveAlarmsByCalendar` et `onAlarmsLoaded` (4 descripteurs sauvegardés et restaurés par `restoreProperty`, comme `guardOwlCalendar`).
- Suppression active : `suppressed()` vaut `(subscriberCount > 0 || graceTimer !== null) && Services.prefs.getBoolPref("calendar.alarms.show", true)`.
  - Avant tout premier abonné, `suppressed()` est faux : Thunderbird garde son comportement d'origine.
  - Si l'utilisateur désactive `calendar.alarms.show`, l'instantané publié est vide (`reminders: []`) et aucune fenêtre n'est ouverte.
- `onAlarm(item, alarm)` :
  - Si `alarm.action === "DISPLAY"` et `suppressed()` est vrai : vérifie si son `triggerKey` était déjà présent (actif ou dans `stagedByCalendar`), pousse `[item, alarm]` dans `monitor.mAlarms`, retire l'éventuelle entrée correspondante de `stagedByCalendar`, joue le son configuré **uniquement si ce `triggerKey` n'était pas déjà actif** (évite de re-sonner à chaque synchro Owl de 2 min ou édition sans changement d'alarme ; sinon même logique que `CalAlarmMonitor.sys.mjs`, via `NotificationSounds.playCustomSound` importé paresseusement et mise à jour de `monitor.mLastAlarmSoundDate` / `monitor.mAlarmSoundCount`), n'ouvre pas de fenêtre, puis planifie une diffusion coalescée (`setTimeout(..., 0)`).
  - Sinon : appelle `origOnAlarm`, puis planifie une diffusion si `subscriberCount > 0`.
- `onRemoveAlarmsByItem` : appelle l'original puis planifie une diffusion coalescée (`setTimeout(..., 0)`). La purge des `triggerToKey` disparus n'a lieu qu'à l'exécution de cette diffusion : une paire synchrone `removeAlarmsForOccurrences` + `addAlarmsForOccurrences` (édition RSVP) conserve ainsi son UUID, `tuckedKeys` et tout `SnoozePicker` ouvert sans clignotement.
- `onRemoveAlarmsByCalendar(calendar)` : si `alarmService.mLoadedCalendars?.[calendar.id] === false` (rechargement `initAlarms` en cours), met de côté les entrées actives de ce calendrier dans `stagedByCalendar` avec un minuteur de secours de `1500` ms (comme `calendar-alarm-dialog.js:754-768`), appelle l'original, et ne diffuse pas de suppression transitoire ; les entrées en attente restent visibles dans l'instantané et résolubles par `key`. Si `mLoadedCalendars[calendar.id]` n'est pas `false` (`unobserveCalendar`), appelle l'original et planifie aussitôt la diffusion.
- `onAlarmsLoaded(calendar)` : appelle l'original ; si `calendar?.id` a une entrée dans `stagedByCalendar`, annule son minuteur de secours, supprime les entrées en attente qui n'ont pas été réémises pendant le rechargement, et planifie une diffusion. (Si `onAlarmsLoaded` arrive sans argument `calendar`, vide tout `stagedByCalendar`.)
- `setReminderSubscribers(count)` :
  - `count > 0` : annule `graceTimer` ; si `calendar.alarms.show` est vrai, ferme silencieusement toute fenêtre `Calendar:AlarmWindow` déjà ouverte (y compris `monitor.mWindowOpening` en attente de `load` : pose `win.gShutdownDetected = true` puis `win.close()`, uniquement si `subscriberCount > 0` au moment effectif de la fermeture) ; adopte `monitor.mAlarms` (plus `stagedByCalendar` si un rechargement est en cours) et diffuse immédiatement un instantané.
  - Transition `> 0 → 0` : démarre `graceTimer` (`5000` ms). À l'expiration, si `subscriberCount === 0`, `calendar.alarms.show` est vrai, `monitor.mAlarms.length > 0` et aucune `Calendar:AlarmWindow` n'est ouverte ni en cours d'ouverture, ouvre la fenêtre de secours exactement comme `CalAlarmMonitor.sys.mjs` (`Services.ww.openWindow(null, "chrome://calendar/content/calendar-alarm-dialog.xhtml", "_blank", "chrome,dialog=yes,all,resizable", monitor)`). (Si un rechargement était en cours à cet instant, `suppressed()` redevenu faux laissera `origOnAlarm` ouvrir la fenêtre à mesure que `findAlarms` réémet les alarmes.)
- `onShutdown(isAppShutdown)` : annule `graceTimer` et les minuteurs de `stagedByCalendar`, restaure les 4 méthodes de `monitor`. Si `!isAppShutdown` et que la suppression était active avec `monitor.mAlarms.length > 0` et `calendar.alarms.show`, ouvre aussitôt la fenêtre de secours.
- Actions (`dismissReminder`, `snoozeReminder`, `dismissAllReminders`, `snoozeAllReminders`, `openReminder`) — **parité stricte avec `calendar-alarm-dialog.js` (choix 2a)** :
  - Contrairement aux écritures MCP de `api.js` (`writable()`), `dismiss*` et `snooze*` sont **autorisées hors ligne** et appellent `alarmService.dismissAlarm` / `snoozeAlarm` **sans `await`** (*fire-and-forget*, `.catch(() => {})` en filet de sécurité) après validation synchrone : pas de blocage sur le timeout 30 s de `bridge.py` ; les échecs serveur `modifyItem` avalés par `CalAlarmService` ne remontent pas dans `lastError` (même comportement et même limite que la fenêtre Thunderbird).
  - La recherche par `key` couvre `activeEntries` (issu de `monitor.mAlarms`) **et** `stagedByCalendar` ; si une entrée visée était en cours de rechargement, elle est retirée immédiatement de `stagedByCalendar` avant l'appel (`IgnoredAlarmsStore.add` est synchrone dans `CalAlarmService`, empêchant `findAlarms` en vol de la réémettre).
  - Validation et sémantique : décomposition `weeks` + `minutes` + `.normalize()`, vérification `Ci.calIAlarmService.MAX_SNOOZE_MONTHS`, refus `ExtensionError` si `!canSnooze` sur `snoozeReminder`, filtrage optionnel par `keys` sur `dismissAllReminders` et `snoozeAllReminders` (choix 1a : lorsque `keys` est fourni, seules les entrées correspondantes sont traitées), déduplication `parentItem.hashId` sur `dismissAll`, `canSnooze` + `selectSnoozeAllEntries` sur `snoozeAll`, `openEventDialogForViewing(item, true)` / `goToCalendar` sur `openReminder`.

#### Relais dans `extension/background.js`

- Ajoute les 5 ops dans `OPS`.
- Écoute `messenger.mcpCalendar.onRemindersChanged` et publie `{kind: "reminders", ...payload}` sur `nativePort` s'il est connecté.
- Reçoit `{kind: "reminders", type: "subscribers", count}` depuis `nativePort` et appelle `messenger.mcpCalendar.setReminderSubscribers(count)`.
- Dans `port.onDisconnect`, appelle `messenger.mcpCalendar.setReminderSubscribers(0)` pour armer la grâce de 5 s et le secours.
- (À la reconnexion de `bridge.py`, le nouveau `bridge.py` commence avec 0 abonné ; dès que `qs-desktop` se reconnecte, il renvoie `count: 1`.)

### 3. Côté `qs-desktop`

#### Configuration et service

- `config/Settings.qml` : `readonly property string remindersSocket: config.remindersSocket ?? ""`.
- `hosts/terrier.json` et `hosts/corelabs-laptop.json` : `"remindersSocket": "mcp-thunderbird.sock"`. (`hosts/default.json` inchangé.)
- `shell.qml` : ajoute `Reminders` dans `background` (actif dès le démarrage, même avant l'ouverture de la cloche ou si aucun écran n'est encore prêt).
- `services/Reminders.qml` (`pragma Singleton`) :
  - Chemin : sous `QS_TEST`, `Quickshell.env("QS_REMINDERS_SOCKET") ?? ""` ; sinon `""` si `Settings.remindersSocket === ""` ; sinon le chemin tel quel s'il commence par `/`, ou `${XDG_RUNTIME_DIR}/${Settings.remindersSocket}` (vide si `XDG_RUNTIME_DIR` vide).
  - `Socket` + `SplitParser` (comme `Idle.qml`). À `connected === true`, envoie `{"op":"subscribeReminders"}\n` et `flush()`. À la déconnexion (et sur `error`), un `Timer` de `2000` ms retente tant que `socketPath !== ""` (sans répéter `console.warn` quand le socket est absent, ex. Thunderbird fermé).
  - `PersistentProperties` (`reloadableId: "reminders"`) : persiste `tuckedKeys` (tableau JSON de `key`) au rechargement à chaud.
  - À la réception d'un `kind === "reminders"` : met à jour `active`, `defaultSnoozeMinutes`, `maxSnoozeMonths`, efface `lastError`, et filtre `tuckedKeys` sur les clés encore présentes dans `active`. `popups` = `active.filter(r => !tuckedKeys.includes(r.key))`.
  - À la déconnexion : vide `active` et `pendingKeys` (aucun rappel fantôme si Thunderbird est fermé), tout en conservant `tuckedKeys` pour survivre au rechargement à chaud de Quickshell.
  - Actions : `dismiss(key)`, `snooze(key, minutes)`, `dismissAll(keys)`, `snoozeAll(minutes, keys)`, `open(key)` (appelle `Compositor.showAppWindow("org.mozilla.Thunderbird")` puis envoie `openReminder`), `openUrl(url)` (vérifie `/^https?:\/\//i`, appelle `Compositor.focusNextActivation()` puis `Launch.exec(["xdg-open", url])`), `tuck(key)`, `tuckAll()`. Garde `pending` (ensemble d'actions en vol) pour désactiver les boutons et éviter les doubles envois ; affiche `reply.error` dans `lastError` si `ok === false` (erreurs de validation synchrone comme `MAX_SNOOZE_MONTHS`, élément en lecture seule, ou erreur de pont/transport).
  - `IpcHandler { target: "reminders" }` : `state()` (JSON `{connected, count, popupCount, tuckedCount, lastError}`) et `tuckAll()`.

#### Interface (zéro nouveau jeton dans `Theme.qml`)

- `modules/bar/SnoozePicker.qml` :
  - `Flow` des 8 `PanelButton` (`5m`, `10m`, `15m`, `30m`, `45m`, `1h`, `2h`, `1d`).
  - Ligne personnalisée : `PanelField` (`IntValidator { bottom: 1; top: 9999 }`, prérempli depuis `defaultMinutes` en jours/heures/minutes comme `calendar-alarm-widget.js`, largeur `Theme.panel.switchWidth * 2`, `Échap` émet `cancelled()`), 3 `PanelButton` d'unité (`min`, `h`, `d`, `checked`), `PanelButton { text: "OK" }`.
  - Expose `editing` (vrai tant que le picker est affiché et actif pour permettre le clic et la saisie clavier dans le champ).
- `modules/bar/RemindersList.qml` :
  - En-tête : titre (`Reminders` ou `Reminders · N`, `Theme.panel.title`, gras) et `GlyphButton` `Theme.icon.close` lorsque `showClose` est vrai (popup uniquement).
  - Liste dans un `Flickable` (`clip: true`, hauteur `Math.min(contentHeight, maxListHeight)`), `Repeater` sur `ScriptModel { values: root.items; objectProp: "key" }`.
  - Par ligne : pastille `Theme.calendar.eventDot` (`Theme.calendar.calendars[Math.max(0, item.calendar) % Theme.calendar.calendars.length]`), titre en `Text.PlainText`, ligne horaire/relative en `Text.PlainText` (chiffres tabulaires `tnum`), lieu en `Text.PlainText` (cliquable vers `Reminders.openUrl(item.locationUrl)` si non vide), boutons `Snooze` (`enabled: item.canSnooze && !busy`, `checked: openPicker === item.key`), `Dismiss`, `Details` (émet `opened()` pour permettre à `NotificationsPanel` de se fermer), puis `SnoozePicker` inline quand `openPicker === item.key`.
  - Si au moins un rappel a `!canSnooze`, mention discrète en `PanelSection` (`Read-only calendar · snooze unavailable`).
  - Dès `items.length > 1` : filet `Theme.panel.border` en `Theme.panel.borderColor`, boutons `Snooze all` (`enabled: items.some(r => r.canSnooze) && !busy`, `checked: openPicker === "__all__"`) et `Dismiss all`, puis `SnoozePicker` inline quand `openPicker === "__all__"`. Les deux appellent `Reminders.snoozeAll(minutes, items.map(r => r.key))` / `Reminders.dismissAll(items.map(r => r.key))` afin de n'agir que sur les rappels affichés dans cette vue (dans le popup, un rappel replié dans la cloche n'est jamais touché).
  - Erreur inline `Reminders.lastError` en `Theme.panel.warning`, `Text.PlainText`.
  - `openPicker` se réinitialise si la clé ciblée disparaît de `items` (ou quand `items.length <= 1` pour `"__all__"`).
  - Horloge locale 30 s active uniquement lorsque `visible` et qu'aucun `now` externe n'est fourni, pour rafraîchir le temps relatif.
- `modules/notifications/NotificationPopups.qml` :
  - `visible: (Notifs.popups.length > 0 || Reminders.popups.length > 0) && target !== null`.
  - `WlrLayershell.keyboardFocus: !Session.lockActive && reminderPopup.editing ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None`.
  - En tête de `column` : `Rectangle` `id: reminderPopup` visible si `Reminders.popups.length > 0`, largeur `Theme.notification.width + 3 * Theme.notification.border`, fond `Theme.notification.background`, bordure `Theme.notification.border` en `Theme.notification.frameCritical`, rayon `Theme.notification.radius`, `MouseArea` fond (`Qt.MiddleButton | Qt.RightButton`) appelant `Reminders.tuckAll()` (et `Notifs.closeAll()` sur clic droit), contenant `RemindersList` (`items: Reminders.popups`, `showClose: true`, `maxListHeight: Math.min(Theme.notification.maxHeight, Math.max(Theme.notification.iconSize, Math.floor((target?.height ?? Theme.notification.maxHeight) * 0.6)))`, `onCloseRequested: Reminders.tuckAll()`).
- `modules/bar/NotificationsPanel.qml` :
  - `holdOpen: remindersList.expanded` (reste surchargeable par l'appelant, ex. `holdOpen: true` dans `scripts/tests/notifications/shell.qml`).
  - En tête de `controls` (avant `MediaCard`) : `PanelCard` visible si `Reminders.active.length > 0` contenant `RemindersList` (`items: Reminders.active`, `showClose: false`, `now: root.now`, `maxListHeight: Math.min(Theme.panel.maxListHeight, Math.max(Theme.notification.iconSize, Math.floor(root.availableContentHeight / 3)))`, `onOpened: root.close()`).
  - Pour éviter que `historyList` ne tombe à `0` px sur un écran court (ex. 720p ou 1080p avec plusieurs rappels, `MediaCard`, `AgentUsageCard` et `SnoozePicker` ouverts) : lorsque `Reminders.active.length === 0`, la formule existante de `historyList.Layout.preferredHeight` reste inchangée (`outerY === 0`) ; lorsque `Reminders.active.length > 0`, un plancher de `Math.floor(Theme.panel.maxListHeight / 2)` (200 px, borné par `contentHeight`, sans nouveau jeton `Theme.qml`) laisse le `Flickable` externe existant de `PanelFrame.qml` faire défiler l'ensemble du panneau si la hauteur manque.
  - À la fermeture du panneau, remet `remindersList.closePicker()`.
- `modules/bar/Tray.qml` :
  - `icon: Notifs.doNotDisturb ? "notification-disabled" : (Notifs.unseen || Reminders.active.length > 0) ? "notification-active" : "notification-inactive"`.

## Décisions prises et points laissés à l'implémentation

- **Décisions de l'utilisateur** : option A (popup + carte dans la cloche), parité des options Thunderbird (*Dismiss*, *Snooze*, *Details*, etc.), percée du mode « ne pas déranger » comme notification critique, choix de l'implémentation la plus légère/native (approche 1), groupe unique avec *Snooze all* / *Dismiss all* et repli du popup sans acquittement ni snooze auto, portée des actions groupées limitée aux rappels visibles (1a), et parité stricte avec `calendar-alarm-dialog.js` hors ligne / *fire-and-forget* (2a).
- **Mes choix (à vérifier à la lecture)** : délai de grâce de 5 s avant ouverture de la fenêtre de secours Thunderbird ; reconnexion du socket toutes les 2 s ; plafond de 8 abonnés simultanés sur `bridge.py` ; libellés de l'UI en anglais pour cohérence avec le reste de `NotificationsPanel.qml` / `CalendarEventRow.qml` ; pas de règle `float` ajoutée sur la fenêtre de secours Thunderbird ; `calendar.alarms.show === false` respecté (aucun rappel affiché) ; titre `Reminders` en `Theme.panel.title` gras et bouton `Snooze` sans chevron Unicode supplémentaire (état `checked`) ; ne pas rejouer le son d'alarme lorsqu'un même `triggerKey` est réémis par un rechargement Owl (2 min) ou une édition sans changement d'alarme (il re-sonne normalement sur un nouveau rappel, à la fin d'un *Snooze* ou si l'heure d'alarme change) ; tampon de rechargement de 1 500 ms (comme `calendar-alarm-dialog.js`) sur `onRemoveAlarmsByCalendar` → `onAlarmsLoaded` ; plafond dynamique de la liste dans la cloche (`availableContentHeight / 3`, min 100 px) avec plancher d'historique de `Theme.panel.maxListHeight / 2` (200 px) quand des rappels sont actifs afin que `PanelFrame` fasse défiler sans masquer l'historique sur écran court.
- **Laissé au builder** : formatage exact des dates relatives (en `Text.PlainText`), détail des marges internes à partir des jetons existants de `Theme.qml`, nommage des helpers internes dans `api.js` et `bridge.py`, découpage des commits atomiques.

## Vérification

- **`mcp-thunderbird`** :
  - `pytest` : nouveaux tests dans `tests/test_bridge.py` (`_ReminderHub`, transitions `0 ↔ 1`, plafond 8 abonnés, libération de `client_sem`, non-blocage d'un abonné lent + fusion d'instantanés, validation stricte `key`/`minutes`/`keys` dont rejet de `keys: []` et `> 200`, actions sur connexion abonnée et ponctuelle, non-exposition dans `server.py`).
  - Node (`tests/js/reminders.js`, sur le modèle de `tests/js/owl_sync_guard.js`) : interception `CalAlarmMonitor`, respect de `calendar.alarms.show`, son + plafond/min et absence de double son sur rechargement d'un même `triggerKey`, tampon `onRemoveAlarmsByCalendar` → `onAlarmsLoaded` (avec secours 1 500 ms) vs `unobserveCalendar` immédiat, action `dismiss`/`snooze` en plein rechargement sur une entrée en attente, édition synchrone `onRemoveAlarmsByItem` + `onAlarm` sans clignotement, adoption à la connexion, fermeture silencieuse de `Calendar:AlarmWindow` (`gShutdownDetected = true`, y compris `mWindowOpening`), grâce 5 s et secours, `onShutdown` non-app, stabilité et renouvellement des UUID (`triggerKey` avec `X-MOZ-SNOOZE-TIME`), `dismissAll` dédupliqué et filtré par `keys`, `snooze` (`weeks` + `minutes`, `MAX_SNOOZE_MONTHS`, *fire-and-forget* y compris hors ligne), lecture seule, `snoozeAll` (`selectSnoozeAllEntries`, filtré par `keys`), filtrage `locationUrl`.
- **`qs-desktop`** :
  - Nouveau banc Sway headless isolé `scripts/test-reminders.py` (bus D-Bus privé + faux socket Unix via `QS_REMINDERS_SOCKET`) : inactif sans socket, reconnexion automatique, popup + cloche + point bleu, percée DND, repli `×` sans `dismiss`, persistance de `tuckedKeys` au rechargement à chaud, réaffichage sur nouveau `key`, `Snooze` préréglé et personnalisé, erreur inline, lecture seule, `Dismiss`, `Details`, `Snooze all` / `Dismiss all` (vérifiant que seuls les `keys` visibles sont envoyés quand un rappel est replié), échappement `Text.PlainText` et filtrage d'URL `http(s)`, bascule `keyboardFocus` (`None` / `OnDemand` / verrouillé), accessibilité de l'historique sur écran court (`--height 720` avec plusieurs rappels + `MediaCard` + `SnoozePicker` ouvert), 0 avertissement QML au démarrage complet et après rechargement, captures `.shots/reminders-*.png`.
  - `python3 scripts/test-notifications.py` (non-régression).
- **Mise en place et essai réel** : copie d'un seul coup dans `qs-desktop`, vérification `scripts/desktop.sh pid` et `qs log --pid` ; construction `.xpi` et redémarrage Thunderbird via `bin/restart-thunderbird --install-extension` après accord explicite ; essai réel avec un événement test (son, popup, cloche, *Snooze*, *Details*, *Dismiss*, secours après arrêt > 5 s de `qs`).
