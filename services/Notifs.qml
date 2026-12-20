pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.Notifications
import qs.config
import "NotifsCodec.js" as Codec

// Serveur de notifications (remplace Dunst, phase 6). Comportement repris de dunstrc et du code de Dunst 1.13 (queues.c,
// notification.c, markup.c) :
//  - délais : celui demandé par l'application, sinon 10 s (basse, normale) et jamais pour une critique ; suspendus tant que
//    le pointeur est sur les notifications (sauf notification « transient ») ;
//  - tri : urgence décroissante, puis ordre d'arrivée ;
//  - doublons empilés avec compteur « (N) » ; étiquette de pile (x-dunst-stack-tag…) : remplace la précédente de la même application ;
//  - historique : toute notification fermée y entre (100 au plus) ; rappelée, elle reste affichée jusqu'à sa fermeture ;
//  - texte : « <b>titre</b>\ncorps », indicateurs (A) actions, (U) liens, âge « (1m 4s old) » au-delà de 60 s.
// Ajouts (ta demande du 2026-10-16) : centre de notifications (cloche du tray, NotificationsPanel.qml) qui montre l'historique,
// et « ne pas déranger » : seules les critiques s'affichent, les autres vont directement dans l'historique.
Singleton {
    id: root

    // Notifications affichées (objets Entry), dans l'ordre d'affichage.
    property list<QtObject> popups: []
    // Reçues pendant « ne pas déranger », encore suivies (Entry.quiet).
    property list<QtObject> quiet: []
    // Historique : copies figées, de la plus ancienne à la plus récente ; `seen` faux si elle a expiré sans que tu la fermes
    // ou si elle est arrivée pendant « ne pas déranger » (point bleu sur la cloche jusqu'à l'ouverture du centre).
    property var history: []
    readonly property bool unseen: history.some(h => !h.seen)
    property alias doNotDisturb: persist.doNotDisturb
    property bool loaded: false   // état de la session repris (persist.onLoaded) : doNotDisturb exact

    // « Ne pas déranger » programmé (Schedule.qml), réglé depuis le panneau de réglages.
    readonly property Schedule schedule: Schedule {
        file: "do-not-disturb.json"
        defaults: Settings.doNotDisturb
        active: root.doNotDisturb
        bySchedule: persist.dndBySchedule
        ready: root.loaded
        onSwitched: value => {
            root.doNotDisturb = value;
            persist.dndBySchedule = value;
        }
    }

    // Bascule à la main (panneau de réglages, centre de notifications).
    function setDoNotDisturb(on: bool): void {
        doNotDisturb = on;
        persist.dndBySchedule = false;
    }

    // Historique et « ne pas déranger » gardés quand la config se recharge (les notifications affichées le sont par le serveur).
    // L'historique y est en texte JSON : un tableau JavaScript ne passe pas d'un moteur QML au suivant.
    PersistentProperties {
        id: persist
        reloadableId: "notifs"

        property string history: "[]"
        property bool doNotDisturb: false
        property bool dndBySchedule: false   // activé par l'horaire (pas à la main)
        property int nextKey: 0
        property bool ready: false
        property string iconFiles: "{}"   // copies d'icônes faites par cette instance (keepIcon)
        property int nextOrder: 0
        // Notifications suivies (affichées, rappelées, ou silencieuses) : état repris au rechargement (saveLive).
        property string live: "[]"

        // Images envoyées en données (avatars…) : perdues au rechargement (voir imageLocks), icône de l'application à la place.
        onLoaded: {
            // D'abord : une erreur plus bas ne doit pas bloquer services/Audio.qml (ses passes attendent la fin de ce bloc).
            root.loaded = true;
            if (!ready) {   // premier chargement de cette instance
                staleIconDirs.running = true;
                root.schedule.startSession();
            }
            const hadPreloadIcons = Object.keys(root.iconFiles).length > 0;
            const hadPreloadHistory = root.history.length > 0;
            root.iconFiles = Codec.restoreIconFiles(iconFiles, root.iconFiles);   // + copies faites avant ce point
            root.restoreLive(Codec.parseJson(live, []));
            // + lignes archivées avant ce point (rare : notification fermée au démarrage).
            root.history = Codec.restoreHistory(history, root.history, root.historyLength);
            root._historyJsonCache = new Map();
            ready = true;
            if (hadPreloadHistory || hadPreloadIcons || root.popups.length > 0 || root.quiet.length > 0)
                root.schedulePersist(hadPreloadHistory, root.popups.length > 0 || root.quiet.length > 0, hadPreloadIcons, false);
        }
    }

    // Sérialisation groupée par tour de boucle (Qt.callLater) + cache JSON par entrée figée :
    // évite de resérialiser tout l'historique ou l'état vivant sur chaque modification d'un même lot, tout en
    // mettant à jour PersistentProperties avant le retour au repos (restauration intégrale au rechargement).
    property var _historyJsonCache: new Map()
    property bool _historyDirty: false
    property bool _liveDirty: false
    property bool _iconsDirty: false
    property bool _imagesDirty: false
    property bool _persistScheduled: false

    function schedulePersist(historyDirty: bool, liveDirty: bool, iconsDirty: bool, imagesDirty: bool): void {
        if (historyDirty)
            _historyDirty = true;
        if (liveDirty)
            _liveDirty = true;
        if (iconsDirty)
            _iconsDirty = true;
        if (imagesDirty)
            _imagesDirty = true;
        if (_persistScheduled)
            return;
        _persistScheduled = true;
        Qt.callLater(flushPersist);
    }

    function flushPersist(): void {
        _persistScheduled = false;
        const needImages = _imagesDirty;
        _imagesDirty = false;
        if (needImages)
            pruneImages();
        if (!persist.ready) {
            _historyDirty = false;
            _liveDirty = false;
            _iconsDirty = false;
            return;
        }
        if (_historyDirty) {
            _historyDirty = false;
            const res = Codec.serializeHistory(history, _historyJsonCache);
            _historyJsonCache = res.cache;
            persist.history = res.json;
        }
        if (_liveDirty) {
            _liveDirty = false;
            persist.live = Codec.serializeLive(restored, popups, quiet);
        }
        if (_iconsDirty) {
            _iconsDirty = false;
            persist.iconFiles = Codec.serializeIconFiles(iconFiles);
        }
    }

    onHistoryChanged: {
        schedulePersist(persist.ready, false, false, true);
        pruneTimer.restart();
        // Ligne d'une silencieuse poussée hors de l'historique (100 au plus) : elle cesse d'être suivie.
        if (quiet.length > 0) {
            const keys = new Set(history.map(h => h.key));
            for (const entry of [...quiet]) {
                if (!keys.has(entry.historyKey))
                    entry.notification?.expire();
            }
        }
    }

    onPopupsChanged: {
        pruneTimer.restart();
        saveLive();
    }
    onQuietChanged: {
        pruneTimer.restart();
        saveLive();
    }

    // Nettoyage des copies d'icônes différé d'une seconde : une notification fermée quitte l'affichage avant d'entrer dans
    // l'historique (closed), et après un rechargement Quickshell réémet les notifications affichées après la restauration de
    // l'historique (vu dans le journal) ; elles reprennent leur copie entre-temps.
    Timer {
        id: pruneTimer
        interval: 1000
        onTriggered: root.pruneIcons()
    }

    // Image envoyée en données (indice image-data) : Quickshell la sert depuis l'objet Notification, détruit à la fermeture.
    // Comme Dunst, qui la garde dans son historique, l'objet est retenu (RetainableLock) tant qu'une entrée de l'historique
    // ou une notification rappelée l'affiche. { imageKey: verrou }, en mémoire seulement.
    property var imageLocks: ({})

    Component {
        id: imageLock

        RetainableLock {
            locked: true
        }
    }

    // Image en données, servie par Quickshell (une icône nommée ou un chemin arrive aussi en `image`, mais en image://icon/ :
    // l'icône du thème reste lisible après un rechargement, rien à retenir).
    function isDataImage(image: string): bool {
        return Codec.isDataImage(image);
    }

    function lockImage(n: Notification): int {
        const key = ++persist.nextKey;
        imageLocks = Object.assign({}, imageLocks, { [key]: imageLock.createObject(root, { object: n }) });
        return key;
    }

    function pruneImages(): void {
        // Lignes, copies des notifications rappelées, et images retenues par les notifications suivies (snapshot les réutilise).
        const live = [...popups, ...quiet];
        const used = new Set([...history.map(h => h.imageKey), ...live.map(e => e.saved?.imageKey), ...live.map(e => e.lockedKey)].filter(k => k));
        const kept = {};
        for (const [key, lock] of Object.entries(imageLocks)) {
            if (used.has(Number(key)))
                kept[key] = lock;
            else
                lock.destroy();
        }
        imageLocks = kept;
    }
    // Pointeur sur les notifications (NotificationPopups.qml) : délais suspendus.
    property bool hovered: false
    // Horloge à la seconde, pour l'âge affiché.
    property real clock: Date.now()

    readonly property int historyLength: 100              // centre de notifications
    readonly property int ageThreshold: 60                // dunstrc show_age_threshold, en secondes
    // Durée d'affichage maximale (ta demande du 2026-11-02), y compris pour une application qui demande plus ou « jamais ».
    // Seule exception : une notification critique sans délai reste jusqu'à sa fermeture (comme sous Dunst).
    readonly property int maxTimeout: 4000
    readonly property var defaultTimeouts: [maxTimeout, maxTimeout, 0] // basse, normale, critique
    readonly property var stackTagHints: Codec.STACK_TAG_HINTS
    // Actions sans bouton : « default » (clic milieu, dunstrc) ; « settings » de Chromium et de ses applications web (ouvre les
    // réglages de notification du site : pas une action sur la notification ; ta décision du 2026-10-20). Identifiants vérifiés
    // dans notification_platform_bridge_linux.cc (kDefaultButtonId, kSettingsButtonId).
    readonly property var hiddenActions: ["default", "settings"]

    NotificationServer {
        // Capacités annoncées par Dunst (markup = full) : actions, corps avec markup et liens, icônes, étiquettes de pile.
        actionsSupported: true
        bodyMarkupSupported: true
        bodyHyperlinksSupported: true
        imageSupported: true
        extraHints: root.stackTagHints
        keepOnReload: true

        onNotification: notification => root.add(notification)
    }

    // Composant interne : les id du fichier n'y sont pas visibles, d'où « Notifs. ».
    component Entry: QtObject {
        id: entry

        property Notification notification: null
        property var saved: ({})        // copie figée (notification rappelée de l'historique)
        property int order: 0
        property int dupCount: 0
        property real start: Date.now()        // début du délai
        property real timestamp: Date.now()    // arrivée (âge affiché)
        property bool redisplayed: false
        // Ne pas déranger : suivie sans être affichée jusqu'à son délai ; sa ligne de l'historique (clé) suit ses mises à jour.
        property int historyKey: 0
        readonly property bool quiet: historyKey !== 0
        property bool dirty: false   // changée, ligne et ordre à refaire (Notifs.applyChanges)
        // Image en données retenue pour sa ligne (snapshot) : réutilisée tant que l'image ne change pas.
        property string lockedImage: ""
        property int lockedKey: 0

        readonly property string appName: notification ? notification.appName : (saved.appName ?? "")
        readonly property string summary: notification ? notification.summary : (saved.summary ?? "")
        readonly property string body: notification ? notification.body : (saved.body ?? "")
        readonly property int urgency: notification ? notification.urgency : (saved.urgency ?? NotificationUrgency.Normal)
        // Icône et icône de l'application (repli dans l'historique) : copiées à l'arrivée et à chaque changement d'image
        // (Notifs.keepIcon), pas dans une liaison.
        property string icon: saved.icon ?? ""
        property string fallbackIcon: saved.fallbackIcon ?? ""
        function keepIcons(): void {
            const source = Notifs.iconSource(notification.image, notification.appIcon);
            const fallback = Notifs.iconSource("", notification.appIcon);
            icon = Notifs.keepIcon(source, notification.id);
            fallbackIcon = fallback === source ? icon : Notifs.keepIcon(fallback, notification.id);   // même fichier : une copie
        }
        // Émis aussi pour la valeur passée à createObject (vérifié).
        onNotificationChanged: {
            if (notification)
                keepIcons();
        }
        readonly property int progress: notification ? Notifs.progressOf(notification.hints) : (saved.progress ?? -1)
        readonly property string stackTag: notification ? Notifs.stackTagOf(notification.hints) : (saved.stackTag ?? "")
        readonly property bool isTransient: notification?.transient ?? false
        readonly property var actions: notification ? notification.actions : []
        // Rappelée de l'historique : plus d'action utilisable, donc pas d'indicateur « A ».
        readonly property bool hasActions: notification ? notification.actions.length > 0 : false
        readonly property var urls: Notifs.urlsOf(summary, body)
        // Délai en ms (0 : jamais). Rappelée de l'historique : jamais (sticky_history).
        readonly property real timeout: {
            if (redisplayed)
                return 0;
            const asked = notification && notification.expireTimeout >= 0 ? notification.expireTimeout : Notifs.defaultTimeouts[urgency] ?? Notifs.maxTimeout;
            if (asked === 0)
                return urgency === NotificationUrgency.Critical ? 0 : Notifs.maxTimeout;
            return Math.min(asked, Notifs.maxTimeout);
        }
        // Texte affiché (StyledText).
        // L'âge n'apparaît qu'après ageThreshold : avant, l'horloge ne refait pas le texte (ageClock reste à 0).
        readonly property real ageClock: Notifs.clock - timestamp >= Notifs.ageThreshold * 1000 ? Notifs.clock : 0
        readonly property string text: Notifs.render(entry, ageClock || timestamp)

        // Remplacement par identifiant (géré par Quickshell sur le même objet) : Notifs.changed.
        property Connections watcher: Connections {
            target: entry.notification
            function onSummaryChanged() { Notifs.changed(entry); }
            function onBodyChanged() { Notifs.changed(entry); }
            function onHintsChanged() { Notifs.changed(entry); }
            function onUrgencyChanged() { Notifs.changed(entry); }
            function onImageChanged() { entry.keepIcons(); Notifs.changed(entry); }
            function onAppIconChanged() { entry.keepIcons(); Notifs.changed(entry); }
            function onClosed(reason) { Notifs.closed(entry, reason); }
        }
    }

    Component {
        id: entryComponent
        Entry {}
    }

    // --- Arrivée ---

    function add(n: Notification): void {
        n.tracked = true;
        // Réémise après un rechargement de la config : reprend son état (affichée ou silencieuse, âge, délai, compteur), sans
        // repasser par « ne pas déranger » ni par les doublons.
        if (n.lastGeneration) {
            restore(n);
            return;
        }
        const icon = iconSource(n.image, n.appIcon);
        const tag = stackTagOf(n.hints);
        const live = [...popups, ...quiet];
        // Étiquette de pile : remplace la notification de même étiquette et de même application.
        let old = tag !== "" ? live.find(e => e.stackTag === tag && e.appName === n.appName) : undefined;
        let dupCount = old?.dupCount ?? 0;
        // Doublon (même application, titre, corps, urgence et icône) : remplacé, compteur augmenté si la progression est la même.
        if (!old) {
            old = live.find(e => e.appName === n.appName && e.summary === n.summary && e.body === n.body && e.urgency === n.urgency
                && sameIcon(e.notification ? iconSource(e.notification.image, e.notification.appIcon) : e.icon, icon));
            if (old)
                dupCount = old.progress === progressOf(n.hints) ? old.dupCount + 1 : old.dupCount;
        }
        if (old) {
            const previous = old.notification;
            old.notification = n;       // la surveillance passe à la nouvelle avant la fermeture de l'ancienne (pas d'historique)
            old.saved = {};             // rappelée de l'historique : le contenu vient maintenant de la nouvelle
            old.redisplayed = false;
            old.dupCount = dupCount;
            old.start = old.timestamp = Date.now();
            previous?.expire();
            // Silencieuse remplacée alors qu'elle doit s'afficher (« ne pas déranger » coupé, ou critique) : affichée. Une
            // notification déjà affichée le reste.
            if (old.quiet && !silent(n))
                promote(old);
            changed(old);
            return;
        }
        const entry = entryComponent.createObject(root, { notification: n, order: ++persist.nextOrder });
        // Ne pas déranger : directement dans l'historique, suivie sans affichage jusqu'à son délai (ses mises à jour, par
        // identifiant ou étiquette de pile, remplacent sa ligne au lieu d'en ajouter une). Les critiques s'affichent.
        if (silent(n)) {
            const item = snapshot(entry);
            archive(item, false);
            entry.historyKey = item.key;
            quiet = [...quiet, entry];
            return;
        }
        show(entry);
    }

    // Contenu ou image changés (remplacement par identifiant, géré par Quickshell sur le même objet, ou par étiquette de pile
    // et doublon) : le délai repart, comme Dunst ; l'ordre d'urgence est refait ; ligne de l'historique mise à jour si silencieuse.
    function changed(entry): void {
        // Remplacée : âge et délai repartent, et un délai normal reprend pour une notification rappelée (comme Dunst).
        entry.start = entry.timestamp = Date.now();
        entry.redisplayed = false;
        entry.dirty = true;
        Qt.callLater(applyChanges);   // après la mise à jour des liaisons de l'Entry (le signal arrive avant)
    }

    function applyChanges(): void {
        const dirty = [...popups, ...quiet].filter(e => e.dirty);
        if (dirty.length === 0)
            return;
        const rows = [];
        for (const entry of dirty) {
            entry.dirty = false;
            // Mise à jour par identifiant alors qu'elle doit s'afficher (critique, ou « ne pas déranger » coupé) : affichée,
            // comme un remplacement par étiquette (add).
            if (entry.quiet && !silent(entry.notification))
                promote(entry);
            else if (entry.quiet)
                rows.push(entry);
        }
        updateRows(rows);
        pruneImages();   // copie d'une rappelée remplacée, ou image changée : verrou libéré
        const sorted = [...popups].sort(byUrgency);
        if (sorted.some((e, i) => e !== popups[i]))
            popups = sorted;   // saveLive par onPopupsChanged
        else
            saveLive();
    }

    // Lignes des notifications silencieuses mises à jour : nouveau contenu, donc non vues, et en tête du centre. Nouvelle clé :
    // le ScriptModel du centre (objectProp: "key") garde l'ancien objet d'une ligne déplacée qui garde sa clé (vu sur banc).
    function updateRows(entries): void {
        const byKey = {};
        for (const entry of entries)
            byKey[entry.historyKey] = entry;
        const updated = [];
        for (const h of history) {
            const entry = byKey[h.key];
            if (entry) {
                entry.historyKey = ++persist.nextKey;
                updated.push(Object.freeze(Object.assign({}, snapshot(entry), { seen: false, key: entry.historyKey })));
            }
        }
        if (updated.length > 0)
            history = [...history.filter(h => !byKey[h.key]), ...updated];
    }

    // Réponses à ton geste, affichées même en « ne pas déranger » (ta demande du 2026-11-19) : capture enregistrée, copie de
    // fichiers terminée.
    readonly property var feedbackApps: [Screenshot.appName, FileOps.appName]

    function silent(n: Notification): bool {
        return doNotDisturb && n.urgency !== NotificationUrgency.Critical && !feedbackApps.includes(n.appName);
    }

    // Silencieuse qui doit s'afficher : sa ligne quitte l'historique (elle y reviendra à sa fermeture), elle s'affiche.
    function promote(entry): void {
        const key = entry.historyKey;
        entry.historyKey = 0;
        quiet = quiet.filter(e => e !== entry);
        show(entry);   // avant le retrait de la ligne : son image reste retenue (pruneImages compte les notifications affichées)
        history = history.filter(h => h.key !== key);
    }

    // Copie figée d'une notification suivie (historique). Image en données : retenue (lockImage).
    function snapshot(entry): var {
        let imageKey = entry.saved?.imageKey ?? 0;
        const image = entry.notification?.image ?? "";
        if (isDataImage(image)) {
            if (image !== entry.lockedImage || entry.lockedKey === 0) {
                entry.lockedKey = lockImage(entry.notification);
                entry.lockedImage = image;
            }
            imageKey = entry.lockedKey;
        }
        return Codec.snapshotData(entry, imageKey);
    }

    function byUrgency(a, b): int {
        return b.urgency - a.urgency || a.order - b.order;
    }

    function show(entry): void {
        popups = [...popups, entry].sort(byUrgency);
    }

    // --- Rechargement de la config ---

    // État des notifications suivies, gardé au rechargement : Quickshell réémet les notifications vivantes (keepOnReload),
    // mais pas leur âge, leur compteur, leur ordre ni leur rôle (affichée / silencieuse) ; une notification rappelée de
    // l'historique n'est plus connue de Quickshell : elle est recréée d'après sa copie.
    property var restored: ({})   // { id de la notification: état }, en attente de sa réémission

    function saveLive(): void {
        if (persist.ready)
            schedulePersist(false, true, false, false);
    }

    // Propriétés d'une Entry recréée d'après son état. Le délai repart de zéro : le survol, qui le suspend, n'est pas
    // enregistré, et un délai repris trop tôt ferait disparaître la notification dès le rechargement.
    function stateProps(state): var {
        return Codec.stateProps(state);
    }

    function restoreLive(states): void {
        const partitioned = Codec.partitionLiveStates(states);
        for (const item of partitioned.redisplayed)
            show(entryComponent.createObject(root, item));
        restored = partitioned.pending;
        restoredExpiry.restart();
    }

    // États dont la notification n'est pas revenue (fermée pendant le rechargement) : abandonnés.
    Timer {
        id: restoredExpiry
        interval: 2000
        onTriggered: {
            root.restored = {};
            root.saveLive();
        }
    }

    function restore(n: Notification): void {
        const state = restored[n.id];
        if (state)
            restored = Object.assign({}, restored, { [n.id]: undefined });
        const entry = entryComponent.createObject(root, Object.assign({ notification: n, order: ++persist.nextOrder },
            state ? stateProps(state) : {}));
        if (state?.historyKey) {
            entry.historyKey = state.historyKey;
            quiet = [...quiet, entry];
        } else {
            show(entry);
        }
    }

    // --- Fermeture ---

    // Toute fermeture (délai, clic, application, action) : retirée de l'affichage, copiée dans l'historique.
    function closed(entry, reason: int): void {
        if (quiet.includes(entry)) {
            // Silencieuse : déjà dans l'historique, elle cesse seulement d'être suivie (mise à jour en attente appliquée).
            if (entry.dirty)
                updateRows([entry]);
            quiet = quiet.filter(e => e !== entry);
        } else {
            if (!popups.includes(entry))
                return;
            popups = popups.filter(e => e !== entry);
            archive(snapshot(entry), reason !== NotificationCloseReason.Expired);
        }
        entry.notification = null;
        entry.destroy();
    }

    // `key` : identifiant de l'entrée (liste du centre de notifications).
    function archive(item, seen: bool): void {
        const key = ++persist.nextKey;
        if (item && typeof item === "object" && !Object.isFrozen(item))
            item.key = key;
        const record = Object.freeze(Object.assign({}, item, { seen, key }));
        history = [...history, record].slice(-historyLength);
    }

    function close(entry): void {
        if (entry.notification)
            entry.notification.dismiss();
        else
            closed(entry, NotificationCloseReason.Dismissed);   // rappelée de l'historique : plus connue de l'application
    }

    function closeAll(): void {
        for (const entry of [...popups])
            close(entry);
    }

    function expire(entry): void {
        if (entry.notification)
            entry.notification.expire();
        else
            closed(entry, NotificationCloseReason.Expired);
    }

    // Ouvrir (clic gauche ; ton choix du 2026-10-20, comme GNOME et KDE, au lieu du clic milieu de dunstrc) : action
    // « default », ou l'unique action, sinon le lien s'il n'y en a qu'un ; puis la fenêtre de l'application est affichée
    // quand elle demande l'activation (Compositor.focusNextActivation : bon espace de travail, et pour Chromium le bon onglet).
    // Plusieurs actions sans « default », ou plusieurs liens : Dunst ouvrait dmenu (absent) ; ici, les boutons d'action. Les
    // actions masquées (hiddenActions, « settings » de Chromium) ne comptent pas.
    // Rien à ouvrir : la notification est seulement fermée.
    // Bouton d'action : l'application peut aussi demander l'activation (« Ouvrir », « Voir ») ; sa fenêtre est alors affichée.
    function invoke(action): void {
        Compositor.focusNextActivation();
        action.invoke();   // ferme la notification, sauf si elle est « resident » (Quickshell)
    }

    function open(entry): void {
        const actions = entry.actions;
        const named = actions.filter(a => !hiddenActions.includes(a.identifier));
        const action = actions.find(a => a.identifier === "default") ?? (named.length === 1 ? named[0] : null);
        const link = !action && named.length === 0 && entry.urls.length === 1 ? entry.urls[0] : "";
        if (action || link !== "")
            Compositor.focusNextActivation();
        if (action) {
            action.invoke();   // Quickshell ferme la notification, sauf si elle est « resident » (elle reste alors affichée)
            return;
        }
        if (link !== "")
            Launch.exec(["xdg-open", link.replace(/^www\./i, "http://www.")]);   // « www. » seul : un fichier pour xdg-open
        if (popups.includes(entry))
            close(entry);
    }

    // --- Historique ---

    function historyPop(): void {
        if (history.length === 0)
            return;
        const saved = history[history.length - 1];
        // Ligne d'une notification silencieuse encore suivie : c'est elle qui s'affiche (actions utilisables, mises à jour).
        const live = quiet.find(e => e.historyKey === saved.key);
        if (live) {
            live.redisplayed = true;   // reste affichée, comme toute notification rappelée (sticky_history)
            promote(live);
            return;
        }
        const entry = entryComponent.createObject(root, Object.assign(stateProps(saved), {
            saved,
            redisplayed: true,
            order: ++persist.nextOrder
        }));
        show(entry);   // avant de la retirer de l'historique : son image reste retenue
        history = history.slice(0, -1);
    }

    // Centre de notifications ouvert : tout est vu.
    function markSeen(): void {
        if (unseen)
            history = history.map(h => h.seen ? h : Object.freeze(Object.assign({}, h, { seen: true })));
    }

    // Ligne d'une notification silencieuse encore suivie : elle est fermée (écartée par toi).
    function removeHistory(key: int): void {
        const entry = quiet.find(e => e.historyKey === key);
        if (entry) {
            entry.dirty = false;   // sinon closed() referait la ligne sous une nouvelle clé
            entry.notification?.dismiss();
        }
        history = history.filter(h => h.key !== key);
    }

    function clearHistory(): void {
        for (const entry of [...quiet]) {
            entry.dirty = false;
            entry.notification?.dismiss();
        }
        history = [];
    }

    // --- Délais ---

    Timer {
        running: root.popups.length > 0 || root.quiet.some(e => e.timeout > 0)   // silencieuse sans délai : rien à expirer
        interval: 100
        repeat: true
        onTriggered: {
            const now = Date.now();
            if (Math.floor(now / 1000) !== Math.floor(root.clock / 1000))
                root.clock = now;
            for (const entry of [...root.popups]) {
                if (root.hovered && !entry.isTransient)
                    entry.start = now;
                else if (entry.timeout > 0 && now - entry.start >= entry.timeout)
                    root.expire(entry);
            }
            for (const entry of [...root.quiet]) {
                if (entry.timeout > 0 && now - entry.start >= entry.timeout)
                    root.expire(entry);
            }
        }
    }

    // --- Lecture des notifications (déléguée à NotifsCodec.js) ---

    function sameIcon(a: string, b: string): bool {
        return Codec.sameIcon(a, b);
    }

    function safeDecodeUri(value: string): var {
        return Codec.safeDecodeUri(value);
    }

    function safeFileUrl(uri: string): string {
        return Codec.safeFileUrl(uri, Icons.fileUrl);
    }

    function iconSource(image: string, appIcon: string): string {
        return Codec.iconSource(image, appIcon, Icons.fileUrl, Icons.iconSource);
    }

    // Icône en fichier local : copiée dès la réception (Chromium efface son fichier temporaire à la fermeture).
    readonly property string iconRoot: `${Quickshell.env("XDG_RUNTIME_DIR") || Quickshell.cacheDir}/quickshell-notification-icons`
    readonly property string iconCache: `${iconRoot}/${Quickshell.instanceId}`
    readonly property list<string> volatileDirs: ["/tmp", Quickshell.env("TMPDIR"), Quickshell.env("XDG_RUNTIME_DIR"),
        Quickshell.env("XDG_CACHE_HOME") || `${Quickshell.env("HOME")}/.cache`]
        .filter(d => d && d.startsWith("/")).map(d => d.replace(/\/*$/, "/"))

    // Démarrage : dossiers des instances de Quickshell terminées (dev.sh, plantage). Rien n'est effacé si la liste des instances
    // vivantes ne contient pas celle-ci (commande en échec).
    Process {
        id: staleIconDirs
        command: ["sh", "-c", `live=" $(qs list --all 2>/dev/null | sed -n 's/^Instance \\(.*\\):$/\\1/p' | tr '\\n' ' ') "
            case "$live" in *" $2 "*) ;; *) exit 0 ;; esac
            for dir in "$1"/*/; do
                [ -d "$dir" ] || continue
                id=$(basename "$dir")
                case "$live" in *" $id "*) ;; *) rm -rf -- "$dir" ;; esac
            done`, "sh", root.iconRoot, Quickshell.instanceId]
    }
    // Copies faites par cette instance, { "<id de la notification>|<source>": URL de la copie }, gardées au rechargement de la
    // config (persist.iconFiles) : une notification réémise après un rechargement dont le fichier a disparu reprend sa copie.
    property var iconFiles: ({})
    onIconFilesChanged: {
        if (persist.ready)
            schedulePersist(false, false, true, false);
    }

    // Un FileView par fichier : un FileView dont on change `path` rend encore les données du précédent (vérifié, 0.3.2).
    // Écriture bloquante : `saveFailed` est émis avant le retour de setData.
    Component {
        id: iconFile

        FileView {
            property bool failed: false

            blockLoading: true
            blockWrites: true
            printErrors: false
            onSaveFailed: failed = true
        }
    }

    function keepIcon(source: string, id: int): string {
        const path = Codec.volatileIconPath(source, iconRoot, volatileDirs);
        if (!path)
            return source;
        const key = `${id}|${source}`;
        const reader = iconFile.createObject(root, { path });
        const data = reader.data();
        reader.destroy();
        // Illisible (effacé) : dernière copie pour cette notification, sinon la source telle quelle. Lisible : copié à nouveau
        // (même chemin réécrit avec une autre image).
        if (!data || data.byteLength === 0)
            return iconFiles[key] ?? source;
        const file = `${iconCache}/${++persist.nextKey}${Codec.cachedIconExtension(path)}`;
        const writer = iconFile.createObject(root, { path: file });
        writer.setData(data);
        const failed = writer.failed;
        writer.destroy();
        if (failed)
            return iconFiles[key] ?? source;
        const url = Icons.fileUrl(file);
        // Copie précédente pour la même clé : gardée sous une autre clé, effacée par pruneIcons quand plus rien ne l'affiche.
        const previous = iconFiles[key] !== undefined ? { [`${key}|${iconFiles[key]}`]: iconFiles[key] } : {};
        iconFiles = Object.assign({}, iconFiles, previous, { [key]: url });
        if (Object.keys(previous).length > 0)
            pruneTimer.restart();
        return url;
    }

    // Efface les copies qui ne servent plus : ni dans l'historique (icône ou icône de repli), ni sur une notification affichée.
    function pruneIcons(): void {
        const plan = Codec.planIconPrune(iconFiles, history, popups, quiet, iconRoot);
        if (!plan.changed)
            return;
        iconFiles = plan.kept;
        if (plan.paths.length > 0)
            Quickshell.execDetached(["rm", "-f", "--", ...plan.paths]);
    }

    function progressOf(hints): int {
        return Codec.progressOf(hints);
    }

    function stackTagOf(hints): string {
        return Codec.stackTagOf(hints, stackTagHints);
    }

    function plain(text: string): string {
        return Codec.plain(text);
    }

    function codePoint(code: real, entity: string): string {
        return Codec.codePoint(code, entity);
    }

    function urlsOf(summary: string, body: string): var {
        return Codec.urlsOf(summary, body);
    }

    function escapeMarkup(text: string): string {
        return Codec.escapeMarkup(text);
    }

    readonly property string markupTags: Codec.MARKUP_TAGS

    function bodyMarkup(body: string): string {
        return Codec.bodyMarkup(body);
    }

    function render(entry, now: real): string {
        return Codec.render(entry, now, ageThreshold);
    }

    // --- Raccourcis (équivalents de dunstctl) ---

    IpcHandler {
        target: "notifications"

        // dunstctl close : la première notification affichée.
        function close(): void {
            if (root.popups.length > 0)
                root.close(root.popups[0]);
        }

        // dunstctl close-all
        function closeAll(): void {
            root.closeAll();
        }

        // dunstctl history-pop
        function historyPop(): void {
            root.historyPop();
        }

        // dunstctl count
        function count(): string {
            return `displayed ${root.popups.length}, history ${root.history.length}`;
        }

        // Tests : « ne pas déranger » et son horaire, en JSON ; réglage de l'horaire comme depuis le panneau.
        function doNotDisturbState(): string {
            const s = root.schedule;
            return JSON.stringify({ doNotDisturb: root.doNotDisturb, scheduled: s.enabled, from: s.from, to: s.to, quietHours: s.inRange });
        }

        function setSchedule(enabled: bool, from: string, to: string): void {
            root.schedule.set(enabled, from, to);
        }

        // dunstctl set-paused true|false : comme la bascule à la main.
        function setDoNotDisturb(on: bool): void {
            root.setDoNotDisturb(on);
        }
    }
}
