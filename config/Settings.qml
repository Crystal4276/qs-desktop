pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Options de la machine : hosts/default.json, puis hosts/<hostname>.json par-dessus
// (fusion au premier niveau : une clé présente dans le fichier machine remplace celle par défaut).
// Format : docs/ARCHITECTURE.md § 4.
Singleton {
    id: root

    readonly property string hostname: hostnameFile.text().trim()
    readonly property var config: Object.assign({}, parse(defaultFile), parse(hostFile))

    // Profil de la machine : « jeux » (Steam, Deluge) ou « travail » (DigitalMicrograph) ; glyphes des espaces (Theme.icon.workspaces).
    // Mêmes règles que scripts/profile.sh (Sway, Hyprland, install.sh) : valeur absente ou inconnue → travail.
    readonly property string profile: config.profile === "jeux" ? "jeux" : "travail"
    readonly property string primaryOutput: config.primaryOutput ?? ""
    // Répartitions imposées (layoutFor) : seules les entrées valides sont gardées, chaque numéro 1–9 sur un seul écran.
    readonly property var workspaceLayouts: (Array.isArray(config.workspaceLayouts) ? config.workspaceLayouts : []).filter(l => {
        const blocks = l !== null && typeof l === "object" && !Array.isArray(l) ? Object.values(l) : [];
        const numbers = blocks.every(Array.isArray) ? [].concat(...blocks) : [];
        const valid = numbers.length === 9 && numbers.every(n => Number.isInteger(n) && n >= 1 && n <= 9) && new Set(numbers).size === 9;
        if (!valid)
            console.warn("Settings: répartition imposée invalide (chaque numéro 1–9 une fois), ignorée :", JSON.stringify(l));
        return valid;
    })
    readonly property var bars: config.bars ?? ({})
    readonly property string notificationsOutput: config.notificationsOutput ?? "primary"
    // Préfixe qui lance une commande dans un terminal et attend sa fin, ex. ["gnome-terminal", "--wait", "--"].
    readonly property var terminal: config.terminal ?? []
    readonly property string updateCommand: config.updateCommand ?? ""
    // Prochains rendez-vous de la carte du calendrier (services/Agenda.qml) : commande shell qui imprime leur JSON ; vide : aucun.
    readonly property string agendaCommand: config.agendaCommand ?? ""
    // Socket Unix de Thunderbird pour les rappels calendrier (services/Reminders.qml) : chemin absolu ou relatif à $XDG_RUNTIME_DIR ; vide : désactivé.
    readonly property string remindersSocket: config.remindersSocket ?? ""
    // Lecteur suivi par le module `mpris` : nom D-Bus après `org.mpris.MediaPlayer2.` (option `player` de Waybar).
    readonly property string mediaPlayer: config.mediaPlayer ?? ""
    // Fonds d'écran (ARCHITECTURE § 7.11) : dossier (vide : « Wallpapers » dans le dossier Images XDG) et choix de départ, tant que
    // rien n'a été choisi dans l'utilitaire : { kind: "simple" | "panorama" | "triptych" | "corelab", path: chemin relatif au dossier }.
    readonly property string wallpapersDir: config.wallpapersDir ?? ""
    readonly property var wallpaper: config.wallpaper ?? null
    // Veille des écrans (services/Idle.qml) : `timeout` en secondes (0 : jamais) ; `lockOnIdle` : verrouiller avant extinction ;
    // `lockBeforeSleep` : avant suspension du système. null : seulement sur une machine avec batterie.
    readonly property var idle: Object.assign({ timeout: 300, lockOnIdle: null, lockBeforeSleep: null }, config.idle ?? {})
    // Veilleuse (services/NightLight.qml) et « ne pas déranger » (services/Notifs.qml) programmés : actifs de `from` à `to` (HH:MM)
    // si `schedule` (services/Schedule.qml). Valeurs de départ : ensuite réglées depuis le panneau de réglages et gardées dans un
    // fichier d'état. Veilleuse : `temperature` en kelvins (hosts/default.json : tes réglages GNOME), de départ aussi.
    readonly property var nightLight: Object.assign({ schedule: true, from: "20:00", to: "06:00", temperature: 3239 }, config.nightLight ?? {})
    // `muteApps` : applications coupées pendant « ne pas déranger » (services/Audio.qml), par `application.id` donné au lancement
    // ou par binaire ; à reprendre dans la règle dotfiles/wireplumber/.
    // Écran de connexion (services/Greeter.qml) : `defaultSession`, session proposée tant que l'utilisateur n'en a choisi aucune,
    // « wayland/<fichier .desktop sans extension> » ou « x11/… ».
    readonly property var greeter: Object.assign({ defaultSession: "wayland/sway" }, config.greeter ?? {})
    // Dossier système de l'écran de connexion (état du greeter, fonds exportés par le bureau ; scripts/greeter-setup.sh, même chemin
    // dans scripts/greeter.sh). QS_GREETER_DIR : banc.
    readonly property string greeterDir: Quickshell.env("QS_GREETER_DIR") || "/var/lib/qs-desktop"

    // Fond de l'écran `description` exporté par le bureau de `user` pour l'écran de connexion (Wallpapers.greeterFile, Greeter.wallpaper).
    function greeterWallpaper(user: string, description: string): string {
        return `${greeterDir}/${user}/${Qt.md5(description)}.jpg`;
    }
    readonly property var doNotDisturb: Object.assign({ schedule: true, from: "21:00", to: "07:00", muteApps: [] }, config.doNotDisturb ?? {})

    // Heure "HH:MM" ("9:5" accepté) → minutes depuis minuit ; -1 si elle est mal formée (veilleuse, « ne pas déranger »).
    function minutes(time: string): int {
        const match = /^([01]?\d|2[0-3]):([0-5]?\d)$/.exec(time ?? "");
        return match ? Number(match[1]) * 60 + Number(match[2]) : -1;
    }

    // `now` (minutes depuis minuit) dans la plage de `from` à `to` (HH:MM), qui peut passer minuit ; heures identiques : plage
    // vide ; heure mal formée : jamais (veilleuse, « ne pas déranger »).
    function within(now: int, from: string, to: string): bool {
        const f = minutes(from), t = minutes(to);
        if (f < 0 || t < 0)
            return false;
        return f <= t ? now >= f && now < t : now >= f || now < t;
    }

    // Minutes depuis minuit → "HH:MM" ("" si négatif).
    function timeText(minutes: int): string {
        const pad = n => String(n).padStart(2, "0");
        return minutes < 0 ? "" : `${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
    }

    // Pilules d'une barre : l'écran principal a la barre `primary` (tray, réglages, menu), même s'il a sa propre entrée : un
    // écran secondaire devenu seul ou principal les garde ; les autres, par description d'écran, sinon `secondary`.
    // Renvoie { left: [[module, …], …], right: […] }.
    function barFor(description: string, primary: bool): var {
        return (primary ? bars.primary : null) ?? bars[description] ?? bars.secondary ?? ({ left: [], right: [] });
    }

    // Répartition imposée pour exactement ces sorties actives (Compositor.outputs) : { "<nom de sortie>": [1, 2, 3], … }, sinon null.
    // Clés : descriptions d'écran, plus au plus une clé "*" pour un seul autre écran, quel qu'il soit (ex. laptop + un écran externe).
    function layoutFor(outs: var): var {
        const layout = workspaceLayouts.find(l => {
            const keys = Object.keys(l);
            const others = outs.filter(o => !keys.includes(o.description)).length;
            return keys.length === outs.length && others === (keys.includes("*") ? 1 : 0)
                && keys.every(k => k === "*" || outs.some(o => o.description === k));
        });
        if (!layout)
            return null;
        const result = {};
        for (const o of outs)
            result[o.name] = [...(layout[o.description] ?? layout["*"])].sort((a, b) => a - b);
        return result;
    }

    // Écran principal parmi les sorties actives (Compositor.outputs) : celui qui a l'espace 1 dans la répartition imposée, sinon
    // celui de la config machine s'il est actif, sinon le plus grand en surface logique (égalité : le plus à gauche).
    // Bureau : Outputs.primary ; écran de connexion : modules/greeter.
    function primaryOf(outs: var): var {
        const layout = layoutFor(outs);
        if (layout)
            return outs.find(o => layout[o.name].includes(1));
        // Pas de principal configuré ("" par défaut) : ne surtout pas élire un écran qui ne donne ni marque ni modèle.
        const configured = primaryOutput !== "" ? outs.find(o => o.description === primaryOutput) : null;
        if (configured)
            return configured;
        return outs.reduce((best, o) => {
            if (!best)
                return o;
            const area = o.width * o.height, bestArea = best.width * best.height;
            return area > bestArea || (area === bestArea && o.x < best.x) ? o : best;
        }, null);
    }

    function parse(file: FileView): var {
        const text = file.loaded ? file.text() : "";
        if (text === "")
            return {};
        try {
            return JSON.parse(text);
        } catch (e) {
            console.warn(`Settings: ${file.path} invalide : ${e}`);
            return {};
        }
    }

    FileView {
        id: hostnameFile
        path: "/proc/sys/kernel/hostname"
        blockLoading: true
    }

    FileView {
        id: defaultFile
        path: Quickshell.shellPath("hosts/default.json")
        blockLoading: true
        watchChanges: true
        onFileChanged: reload()
    }

    FileView {
        id: hostFile
        path: root.hostname === "" ? "" : Quickshell.shellPath(`hosts/${root.hostname}.json`)
        blockLoading: true
        printErrors: false   // pas de fichier pour cette machine : valeurs par défaut
        watchChanges: true
        onFileChanged: reload()
    }
}
