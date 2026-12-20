.pragma library

// Helpers purs de services/Notifs.qml :
//  - transformation du texte (markup Dunst -> StyledText, texte brut, URLs, rendu) et lecture des indices ;
//  - résolution / décodage URI sûr des icônes, confinement des copies locales et plan de nettoyage ;
//  - préparation, sérialisation incrémentale et restauration des données persistées au rechargement.
// Aucune dépendance QML implicite ; compatible QV4 Qt 6 (pas de WeakMap, flat, flatMap, Object.fromEntries).

const STACK_TAG_HINTS = ["synchronous", "private-synchronous", "x-canonical-private-synchronous", "x-dunst-stack-tag"];
const MARKUP_TAGS = "b|i|u|a|img|br|span|s|tt|big|small|sub|sup";
const PLAIN_TAG_RE = new RegExp(`<\\/?(${MARKUP_TAGS})\\b[^>]*>`, "gi");
const BODY_UNSAFE_LT_RE = new RegExp(`<(?!\\/?(${MARKUP_TAGS})\\b)`, "gi");

// --- Indices de notification ---

// Indice « value » : progression 0–100, -1 sans barre.
function progressOf(hints) {
    const value = hints ? hints.value : undefined;
    return value === undefined || value === null || value < 0 ? -1 : Math.round(value);
}

function stackTagOf(hints, hintNames) {
    if (!hints)
        return "";
    const names = hintNames ?? STACK_TAG_HINTS;
    for (let i = 0; i < names.length; i++) {
        const value = hints[names[i]];
        if (typeof value === "string")
            return value;
    }
    return "";
}

// --- Texte, balisage et liens ---

// Caractère d'une entité numérique ; hors de l'Unicode, l'entité telle quelle.
function codePoint(code, entity) {
    return code >= 0 && code <= 0x10ffff ? String.fromCodePoint(code) : entity;
}

// Texte simple d'un corps (centre de notifications) : balises retirées, entités décodées, sauts de ligne gardés.
function plain(text) {
    return String(text ?? "")
        .replace(/<br\s*\/?>/gi, "\n")
        .replace(PLAIN_TAG_RE, "")
        .replace(/[ \t]+/g, " ")
        .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, "\"").replace(/&apos;/g, "'")
        .replace(/&#(\d+);|&#x([0-9a-f]+);/gi, (m, d, h) => codePoint(d ? Number(d) : parseInt(h, 16), m))
        .replace(/&amp;/g, "&")
        .trim();
}

// Liens (markup.c, menu.c) : href des <a>, src des <img>, puis adresses dans le texte.
function urlsOf(summary, body) {
    const text = `${summary ?? ""} ${body ?? ""}`;
    const urls = [];
    const collect = (re, source, group) => {
        let m;
        while ((m = re.exec(source)) !== null)
            urls.push(m[group]);
    };
    collect(/<a\s[^>]*href="([^"]*)"/gi, text, 1);
    collect(/<img\s[^>]*src="([^"]*)"/gi, text, 1);
    const stripped = text.replace(/<a\s[^>]*>|<\/a>|<img[^>]*>/gi, "");
    collect(/\b(https?:\/\/|ftps?:\/\/|news:\/\/|mailto:|file:\/\/|www\.)[-\w@;\/?:&=%$.+!*',~#]*(\([-\w@;\/?:&=%$.+!*',~#]*\)|[-\w@;\/?:&=%$+*~])+/gi, stripped, 0);
    return Array.from(new Set(urls));   // <a href="X">X</a> : une seule adresse
}

function escapeMarkup(text) {
    return String(text ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// Corps (markup = full) : & isolés échappés, <br> en saut de ligne, liens réduits à leur texte, images à leur texte alt.
// Balises du corps : celles de la spécification (b, i, u, a, img) et du markup Pango que Dunst acceptait (markup = full).
// Un « < » qui n'en ouvre pas une est du texte (« 3 < 5 ») : sinon StyledText l'avalait jusqu'au « > » suivant.
function bodyMarkup(body) {
    return String(body ?? "")
        .replace(/&(?!(amp|lt|gt|quot|apos|#\d+|#x[0-9a-f]+);)/gi, "&amp;")
        .replace(BODY_UNSAFE_LT_RE, "&lt;")
        .replace(/<br\s*\/?>/gi, "\n")
        .replace(/<a\s[^>]*>|<\/a>/gi, "")
        .replace(/<img[^>]*>/gi, tag => {
            const match = tag.match(/alt="([^"]*)"/i);
            return match ? match[1] : "[image]";
        });
}

function render(entry, now, ageThreshold) {
    const threshold = ageThreshold === undefined ? 60 : ageThreshold;
    let msg = `<b>${escapeMarkup(entry.summary)}</b>\n${bodyMarkup(entry.body)}`.replace(/\s+$/, "");
    const indicators = (entry.hasActions ? "A" : "") + (entry.urls && entry.urls.length > 0 ? "U" : "");
    if (entry.dupCount > 0 || indicators !== "")
        msg = `(${entry.dupCount > 0 ? entry.dupCount : ""}${indicators}) ${msg}`;
    const age = Math.floor(now / 1000) - Math.floor(entry.timestamp / 1000);
    if (age >= threshold) {
        const h = Math.floor(age / 3600);
        const m = Math.floor(age / 60) % 60;
        const s = age % 60;
        msg += h > 0 ? ` (${h}h ${m}m ${s}s old)` : m > 0 ? ` (${m}m ${s}s old)` : ` (${s}s old)`;
    }
    return msg.replace(/\n/g, "<br>");
}

// --- Icônes et URIs sûres ---

// Image en données, servie par Quickshell (image://icon/ reste lisible après rechargement, rien à retenir).
function isDataImage(image) {
    return typeof image === "string" && image.startsWith("image://") && !image.startsWith("image://icon/");
}

// Doublons : seules les icônes du thème se comparent.
function sameIcon(a, b) {
    const comparable = icon => typeof icon === "string" && icon !== "" && !icon.startsWith("file:") && !isDataImage(icon);
    return !comparable(a) || !comparable(b) || a === b;
}

// Décodage URI sûr : un pourcentage isolé ou une séquence UTF-8 invalide renvoie null sans lever d'exception.
function safeDecodeUri(value) {
    if (typeof value !== "string")
        return null;
    try {
        return decodeURIComponent(value);
    } catch (e) {
        return null;
    }
}

function safeFileUrl(uri, fileUrlFn) {
    if (typeof uri !== "string" || !uri.startsWith("file://"))
        return "";
    const decoded = safeDecodeUri(uri.slice(7));
    if (decoded === null || !decoded.startsWith("/"))
        return "";
    return fileUrlFn(decoded);
}

// Icône : image fournie (données, chemin ou nom d'icône), sinon icône de l'application ; rejette http(s)://.
function iconSource(image, appIcon, fileUrlFn, iconSourceFn) {
    const img = typeof image === "string" ? image : "";
    const app = typeof appIcon === "string" ? appIcon : "";
    let source = "";
    if (img.startsWith("image://icon//")) {
        const raw = img.slice(13).split("?")[0];
        const decoded = safeDecodeUri(raw);
        source = fileUrlFn(decoded !== null ? decoded : raw);
    } else if (img.startsWith("image://icon/")) {
        const decoded = safeDecodeUri(img.slice(13).split("?")[0]);
        source = decoded !== null ? iconSourceFn(decoded) : "";
    } else if (img.startsWith("image://")) {
        source = img;
    } else if (img.startsWith("file:")) {
        source = safeFileUrl(img, fileUrlFn);
    } else if (img !== "" && !img.includes("://")) {
        source = iconSourceFn(img);
    }
    if (source !== "")
        return source;
    if (app === "" || (app.includes("://") && !app.startsWith("file:")))
        return "";
    if (app.startsWith("file:"))
        return safeFileUrl(app, fileUrlFn);
    return iconSourceFn(app);
}

// Vérifie qu'un chemin décodé est strictement confiné sous rootDir (sans traversée « .. »).
function isConfinedPath(path, rootDir) {
    if (typeof path !== "string" || typeof rootDir !== "string" || rootDir === "")
        return false;
    const prefix = rootDir.endsWith("/") ? rootDir : `${rootDir}/`;
    if (!path.startsWith(prefix))
        return false;
    const parts = path.slice(prefix.length).split("/");
    for (let i = 0; i < parts.length; i++) {
        if (parts[i] === ".." || parts[i] === ".")
            return false;
    }
    return parts.length > 0 && parts[parts.length - 1] !== "";
}

// Chemin décodé d'une icône locale volatile à copier (null si hors dossiers volatils ou déjà dans iconRoot).
function volatileIconPath(source, iconRoot, volatileDirs) {
    const path = typeof source === "string" && source.startsWith("file://") ? safeDecodeUri(source.slice(7)) : null;
    const rootPrefix = iconRoot ? (iconRoot.endsWith("/") ? iconRoot : `${iconRoot}/`) : "";
    if (!path || (rootPrefix !== "" && path.startsWith(rootPrefix)))
        return null;
    const dirs = volatileDirs ?? [];
    for (let i = 0; i < dirs.length; i++) {
        if (path.startsWith(dirs[i]))
            return path;
    }
    return null;
}

// Extension du nom de fichier (pas d'un « .xxxxxx » de fichier caché ou temporaire).
function cachedIconExtension(path) {
    if (typeof path !== "string")
        return "";
    const base = path.split("/").pop();
    const match = base ? base.match(/^[^.].*(\.[A-Za-z0-9]+)$/) : null;
    return match ? match[1] : "";
}

// Planifie le nettoyage des copies d'icônes inutilisées (strictement confinées à iconRoot).
function planIconPrune(iconFiles, history, popups, quiet, iconRoot) {
    const used = new Set();
    const collect = list => {
        for (let i = 0; i < list.length; i++) {
            const item = list[i];
            if (!item)
                continue;
            if (item.icon)
                used.add(item.icon);
            if (item.fallbackIcon)
                used.add(item.fallbackIcon);
        }
    };
    collect(history ?? []);
    collect(popups ?? []);
    collect(quiet ?? []);
    const kept = {};
    const unused = [];
    const entries = Object.entries(iconFiles ?? {});
    for (let i = 0; i < entries.length; i++) {
        const key = entries[i][0];
        const url = entries[i][1];
        if (used.has(url))
            kept[key] = url;
        else
            unused.push(url);
    }
    if (unused.length === 0)
        return { changed: false, kept: iconFiles ?? {}, paths: [] };
    const seenPaths = new Set();
    const paths = [];
    for (let i = 0; i < unused.length; i++) {
        const url = unused[i];
        const decoded = typeof url === "string" && url.startsWith("file://") ? safeDecodeUri(url.slice(7)) : null;
        if (decoded && isConfinedPath(decoded, iconRoot) && !seenPaths.has(decoded)) {
            seenPaths.add(decoded);
            paths.push(decoded);
        }
    }
    return { changed: true, kept: kept, paths: paths };
}

// --- Préparation et sérialisation pour le rechargement ---

function parseJson(raw, fallback) {
    if (typeof raw !== "string" || raw === "")
        return fallback;
    try {
        const parsed = JSON.parse(raw);
        return parsed === null || parsed === undefined ? fallback : parsed;
    } catch (e) {
        return fallback;
    }
}

function stateProps(state) {
    return {
        order: state.order,
        dupCount: state.dupCount,
        timestamp: state.timestamp,
        redisplayed: state.redisplayed
    };
}

function stripDataImage(item) {
    if (!item)
        return item;
    const patch = isDataImage(item.icon) ? { icon: item.fallbackIcon ?? "", imageKey: 0 } : { imageKey: 0 };
    return Object.assign({}, item, patch);
}

function snapshotData(entry, imageKey) {
    return {
        appName: entry.appName,
        summary: entry.summary,
        body: entry.body,
        urgency: entry.urgency,
        icon: entry.icon,
        imageKey: imageKey,
        fallbackIcon: entry.fallbackIcon,
        progress: entry.progress,
        hasActions: entry.hasActions,
        dupCount: entry.dupCount,
        timestamp: entry.timestamp,
        stackTag: entry.stackTag
    };
}

function restoreHistory(rawJson, existingHistory, historyLength) {
    const parsed = parseJson(rawJson, []);
    const restored = Array.isArray(parsed)
        ? parsed.map(h => h && h.imageKey ? stripDataImage(h) : h).filter(h => h)
        : [];
    const merged = restored.concat(existingHistory ?? []);
    return historyLength > 0 ? merged.slice(-historyLength) : merged;
}

function partitionLiveStates(states) {
    const pending = {};
    const redisplayed = [];
    if (!Array.isArray(states))
        return { pending: pending, redisplayed: redisplayed };
    for (let i = 0; i < states.length; i++) {
        const state = states[i];
        if (!state)
            continue;
        if (state.id !== 0) {
            pending[state.id] = state;
        } else if (state.saved) {
            const saved = isDataImage(state.saved.icon) ? stripDataImage(state.saved) : state.saved;
            redisplayed.push(Object.assign(stateProps(state), { saved: saved }));
        }
    }
    return { pending: pending, redisplayed: redisplayed };
}

function restoreIconFiles(rawJson, existingIconFiles) {
    const parsed = parseJson(rawJson, {});
    const base = parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
    return Object.assign({}, base, existingIconFiles ?? {});
}

// Sérialise l'historique en réutilisant le JSON déjà calculé pour les entrées figées inchangées.
function serializeHistory(history, cache) {
    const list = history ?? [];
    const nextCache = new Map();
    const parts = new Array(list.length);
    let encoded = 0;
    for (let i = 0; i < list.length; i++) {
        const item = list[i];
        const prev = cache ? cache.get(item) : undefined;
        let json;
        if (prev !== undefined && prev.seen === item.seen) {
            json = prev.json;
        } else {
            json = JSON.stringify(item);
            encoded++;
        }
        nextCache.set(item, { seen: item.seen, json: json });
        parts[i] = json;
    }
    return { json: `[${parts.join(",")}]`, cache: nextCache, encoded: encoded };
}

function serializeLive(restored, popups, quiet) {
    const out = [];
    const pending = Object.values(restored ?? {});
    for (let i = 0; i < pending.length; i++) {
        if (pending[i])
            out.push(pending[i]);
    }
    const appendEntries = list => {
        for (let i = 0; i < list.length; i++) {
            const e = list[i];
            if (!e)
                continue;
            out.push({
                id: e.notification ? e.notification.id : 0,
                saved: e.notification ? null : e.saved,
                historyKey: e.historyKey,
                redisplayed: e.redisplayed,
                order: e.order,
                dupCount: e.dupCount,
                timestamp: e.timestamp
            });
        }
    };
    appendEntries(popups ?? []);
    appendEntries(quiet ?? []);
    return JSON.stringify(out);
}

function serializeIconFiles(iconFiles) {
    return JSON.stringify(iconFiles ?? {});
}
