// Lien ouvert par la web app dans un nouvel onglet ou une nouvelle fenêtre ordinaire : envoyé au profil Chromium principal
// (hôte natif qs_desktop.open_link, dotfiles/webapps/open-link), puis l'onglet est fermé. Restent dans la web app : les
// fenêtres popup (connexion OAuth, window.open avec dimensions) et les liens qui ne quittent pas les domaines de l'app
// (document Word ouvert depuis Word, page Notion en nouvel onglet).
// Pour Word / Excel / PowerPoint Online, relaie aussi l'import automatique des fichiers mis en file par open-file.
// Limite : l'onglet a déjà demandé la page quand il est fermé (un lien à usage unique est consommé par la web app).

const HOST = "qs_desktop.open_link";

// Domaines d'une même application : un lien de l'un vers l'autre reste dans la web app.
const SITES = [
    ["cloud.microsoft", "office.com", "office365.com", "microsoft365.com", "sharepoint.com", "onedrive.com", "1drv.ms",
     "live.com", "office.net", "microsoftonline.com"],
    ["notion.so", "notion.com", "notion.site"],
];

// Onglet ouvert vide (window.open puis location) : suivi le temps de recevoir son adresse, pas au-delà (sinon un lien cliqué
// plus tard dans une page écrite par l'app partirait au navigateur, onglet fermé).
const PENDING_MS = 10000;
const NONCE_RE = /^[0-9a-f]{32}$/;
const MAX_ARM_MS = 300000;

const targets = new Map();   // nouvel onglet → promesse de son origine

// Origines autorisées pour l'import Office, dérivées uniquement du manifeste.
const ALLOWED_UPLOAD_ORIGINS = new Set(
    (chrome.runtime.getManifest().content_scripts?.[0]?.matches ?? []).flatMap(pattern => {
        try {
            const u = new URL(pattern.replace(/\/\*$/, "/"));
            return [`${u.protocol}//${u.hostname}`];
        } catch {
            return [];
        }
    })
);

function web(url) {
    return /^https?:\/\//.test(url);
}

// Groupe de domaines d'une adresse, ou null.
function sites(url) {
    let host;
    try {
        host = new URL(url).hostname;
    } catch {
        return null;
    }
    return SITES.find(group => group.some(d => host === d || host.endsWith("." + d))) ?? null;
}

function isAllowedUploadSender(sender) {
    if (!sender?.tab?.id || sender.frameId !== 0 || !sender.url)
        return false;
    try {
        const u = new URL(sender.url);
        return ALLOWED_UPLOAD_ORIGINS.has(`${u.protocol}//${u.hostname}`);
    } catch {
        return false;
    }
}

// Fenêtre de l'onglet ordinaire (pas une popup), et groupe de domaines de la page qui a ouvert le lien (lue aussitôt : elle
// peut changer d'adresse ou se fermer, ex. popup de connexion).
async function origin(tabId, sourceTabId) {
    const [win, source] = await Promise.all([
        chrome.tabs.get(tabId).then(tab => chrome.windows.get(tab.windowId)).catch(() => null),
        chrome.webNavigation.getFrame({ tabId: sourceTabId, frameId: 0 }).catch(() => null),
    ]);
    return { normal: win?.type === "normal", sites: source ? sites(source.url) : null };
}

async function send(tabId, url) {
    const from = targets.get(tabId);
    targets.delete(tabId);   // avant toute attente : un seul envoi par onglet
    const { normal, sites: group } = await from;
    if (!normal || (group && group === sites(url)))
        return;
    let reply;
    try {
        reply = await chrome.runtime.sendNativeMessage(HOST, { url });
    } catch (e) {
        console.error("open-link :", e);
    }
    if (reply?.ok)   // hôte absent ou adresse refusée : le lien reste dans la web app
        chrome.tabs.remove(tabId).catch(() => {});
}

// Inscrit avant toute attente : la navigation de l'onglet peut suivre aussitôt.
chrome.webNavigation.onCreatedNavigationTarget.addListener(({ tabId, sourceTabId, url }) => {
    const from = origin(tabId, sourceTabId);
    targets.set(tabId, from);
    if (web(url))
        send(tabId, url);
    else
        setTimeout(() => targets.get(tabId) === from && targets.delete(tabId), PENDING_MS);
});

chrome.webNavigation.onBeforeNavigate.addListener(({ tabId, frameId, url }) => {
    if (frameId === 0 && targets.has(tabId) && web(url))
        send(tabId, url);
});

chrome.tabs.onRemoved.addListener(tabId => targets.delete(tabId));

// Fonctions injectées ponctuellement dans world: "MAIN" uniquement lorsqu'un fichier Office est en attente d'import.
function armMainHook(nonce, timeoutMs) {
    const sym = Symbol.for("qs_office_upload_hook");
    if (window[sym]?.disarm)
        window[sym].disarm();

    const origDispatch = EventTarget.prototype.dispatchEvent;
    const origClick = HTMLElement.prototype.click;
    const origShow = HTMLInputElement.prototype.showPicker;
    let active = true;

    const handle = {
        disarm(token) {
            if (!token || token === nonce)
                restore();
        },
    };

    const restore = () => {
        if (!active)
            return;
        active = false;
        clearTimeout(timer);
        window.removeEventListener("pagehide", restore);
        if (EventTarget.prototype.dispatchEvent === wrappedDispatch)
            EventTarget.prototype.dispatchEvent = origDispatch;
        if (HTMLElement.prototype.click === wrappedClick)
            HTMLElement.prototype.click = origClick;
        if (origShow && HTMLInputElement.prototype.showPicker === wrappedShow)
            HTMLInputElement.prototype.showPicker = origShow;
        if (window[sym] === handle)
            delete window[sym];
    };

    const intercept = input => {
        restore();
        const detached = !input.isConnected;
        const prevParent = detached ? input.parentNode : null;
        const prevNext = detached ? input.nextSibling : null;
        if (detached && document.documentElement)
            document.documentElement.appendChild(input);
        try {
            origDispatch.call(input, new CustomEvent("qs-upload-ready-" + nonce, { bubbles: true, composed: true }));
        } finally {
            if (detached) {
                input.remove();
                if (prevParent)
                    prevParent.insertBefore(input, prevNext);
            }
        }
    };

    function wrappedDispatch(ev) {
        if (active && this instanceof HTMLInputElement && this.type === "file" && ev && ev.type === "click") {
            intercept(this);
            return true;
        }
        return origDispatch.apply(this, arguments);
    }

    function wrappedClick() {
        if (active && this instanceof HTMLInputElement && this.type === "file") {
            intercept(this);
            return;
        }
        return origClick.apply(this, arguments);
    }

    function wrappedShow() {
        if (active && this instanceof HTMLInputElement && this.type === "file") {
            intercept(this);
            return;
        }
        return origShow.apply(this, arguments);
    }

    const timer = setTimeout(restore, timeoutMs);
    window.addEventListener("pagehide", restore, { once: true });
    EventTarget.prototype.dispatchEvent = wrappedDispatch;
    HTMLElement.prototype.click = wrappedClick;
    if (origShow)
        HTMLInputElement.prototype.showPicker = wrappedShow;
    window[sym] = handle;
}

function disarmMainHook(nonce) {
    const sym = Symbol.for("qs_office_upload_hook");
    if (window[sym]?.disarm)
        window[sym].disarm(nonce);
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (!msg || typeof msg.type !== "string" || !msg.type.startsWith("qs:"))
        return;
    if (!isAllowedUploadSender(sender)) {
        sendResponse({ ok: false });
        return;
    }

    (async () => {
        if (msg.type === "qs:peek") {
            return await chrome.runtime.sendNativeMessage(HOST, { action: "peek_upload" });
        }
        if (msg.type === "qs:complete") {
            return await chrome.runtime.sendNativeMessage(HOST, { action: "complete_upload", id: msg.id });
        }
        if (msg.type === "qs:fallback") {
            return await chrome.runtime.sendNativeMessage(HOST, { action: "fallback_upload", id: msg.id });
        }
        if (msg.type === "qs:arm") {
            if (typeof msg.nonce !== "string" || !NONCE_RE.test(msg.nonce)
                || typeof msg.timeoutMs !== "number" || !Number.isFinite(msg.timeoutMs)
                || msg.timeoutMs <= 0 || msg.timeoutMs > MAX_ARM_MS)
                return { ok: false };
            await chrome.scripting.executeScript({
                target: { tabId: sender.tab.id },
                world: "MAIN",
                func: armMainHook,
                args: [msg.nonce, msg.timeoutMs],
            });
            return { ok: true };
        }
        if (msg.type === "qs:disarm") {
            const nonce = typeof msg.nonce === "string" && NONCE_RE.test(msg.nonce) ? msg.nonce : "";
            await chrome.scripting.executeScript({
                target: { tabId: sender.tab.id },
                world: "MAIN",
                func: disarmMainHook,
                args: [nonce],
            });
            return { ok: true };
        }
        return { ok: false };
    })()
        .then(sendResponse)
        .catch(() => sendResponse({ ok: false }));

    return true;
});

chrome.runtime.onConnect.addListener(port => {
    if (port.name !== "qs-upload" || !isAllowedUploadSender(port.sender)) {
        port.disconnect();
        return;
    }

    let nativePort = null;
    let closed = false;

    const cleanup = () => {
        if (closed)
            return;
        closed = true;
        if (nativePort) {
            try { nativePort.disconnect(); } catch {}
            nativePort = null;
        }
        try { port.disconnect(); } catch {}
    };

    port.onDisconnect.addListener(cleanup);
    port.onMessage.addListener(msg => {
        if (closed || msg?.action !== "claim_upload" || nativePort)
            return;
        try {
            nativePort = chrome.runtime.connectNative(HOST);
        } catch {
            try { port.postMessage({ type: "error", reason: "native_unavailable" }); } catch {}
            cleanup();
            return;
        }
        nativePort.onMessage.addListener(nmsg => {
            if (closed)
                return;
            try { port.postMessage(nmsg); } catch { cleanup(); return; }
            if (nmsg?.type === "done" || nmsg?.type === "none" || nmsg?.type === "error")
                cleanup();
        });
        nativePort.onDisconnect.addListener(() => {
            if (!closed) {
                try { port.postMessage({ type: "error", reason: "native_disconnected" }); } catch {}
                cleanup();
            }
        });
        nativePort.postMessage({ action: "claim_upload", id: msg.id });
    });
});
