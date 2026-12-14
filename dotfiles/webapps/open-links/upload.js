// Import automatique d'un fichier local mis en file par dotfiles/webapps/open-file
// sur powerpoint.cloud.microsoft, word.cloud.microsoft et excel.cloud.microsoft.
(() => {
    if (window !== window.top)
        return;

    const FIND_BUTTON_TIMEOUT_MS = 15000;
    const INTERCEPT_TIMEOUT_MS = 5000;
    const FALLBACK_ARM_MS = 120000;
    const MAX_CLAIM_RETRIES = 16;
    const UPLOAD_LABEL_RE = /^(upload( a file)?|charger( un fichier)?|importer( un fichier)?|téléverser( un fichier)?)$/i;

    function isVisibleEnabled(el) {
        if (!el || el.disabled || el.getAttribute("aria-disabled") === "true")
            return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
    }

    function findUploadButton() {
        const primary = document.querySelector('button[data-testid="0301"]');
        if (isVisibleEnabled(primary))
            return primary;
        for (const el of document.querySelectorAll('button, [role="button"]')) {
            if (!isVisibleEnabled(el))
                continue;
            const text = (el.innerText || "").trim().replace(/\s+/g, " ");
            const aria = (el.getAttribute("aria-label") || "").trim().replace(/\s+/g, " ");
            if ((text && UPLOAD_LABEL_RE.test(text)) || (aria && UPLOAD_LABEL_RE.test(aria)))
                return el;
        }
        return null;
    }

    function waitForUploadButton(timeoutMs) {
        const immediate = findUploadButton();
        if (immediate)
            return Promise.resolve(immediate);

        return new Promise(resolve => {
            let done = false;
            const finish = btn => {
                if (done)
                    return;
                done = true;
                clearTimeout(timer);
                observer.disconnect();
                resolve(btn);
            };
            const observer = new MutationObserver(() => {
                const btn = findUploadButton();
                if (btn)
                    finish(btn);
            });
            observer.observe(document.documentElement, {
                childList: true,
                subtree: true,
                attributes: true,
                attributeFilter: ["disabled", "aria-disabled", "aria-label", "role", "hidden", "style", "class", "data-testid"],
            });
            const timer = setTimeout(() => finish(findUploadButton()), timeoutMs);
        });
    }

    function decodeBase64(b64) {
        const bin = atob(b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++)
            bytes[i] = bin.charCodeAt(i);
        return bytes;
    }

    function claimFile(id) {
        return new Promise(resolve => {
            const port = chrome.runtime.connect({ name: "qs-upload" });
            let meta = null;
            const chunks = [];
            let settled = false;

            const finish = result => {
                if (settled)
                    return;
                settled = true;
                try { port.disconnect(); } catch {}
                resolve(result);
            };

            port.onMessage.addListener(msg => {
                if (!msg)
                    return;
                if (msg.type === "meta") {
                    meta = msg;
                } else if (msg.type === "chunk" && typeof msg.data === "string") {
                    try {
                        chunks.push(decodeBase64(msg.data));
                    } catch {
                        finish({ status: "error", reason: "decode_failed" });
                    }
                } else if (msg.type === "done" && meta) {
                    const file = new File(chunks, meta.name, { type: meta.mime || "application/octet-stream" });
                    finish({ status: "ok", id: meta.id, file });
                } else if (msg.type === "none") {
                    finish({ status: "none" });
                } else if (msg.type === "error") {
                    finish({ status: "error", reason: msg.reason || "unknown" });
                }
            });
            port.onDisconnect.addListener(() => finish({ status: "error", reason: "disconnected" }));
            port.postMessage({ action: "claim_upload", id });
        });
    }

    function makeNonce() {
        const bytes = new Uint8Array(16);
        crypto.getRandomValues(bytes);
        return Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
    }

    function armAndListen(file, id, timeoutMs) {
        const nonce = makeNonce();
        const eventName = "qs-upload-ready-" + nonce;
        let active = true;
        let resolveWait;
        const donePromise = new Promise(r => { resolveWait = r; });

        const cleanup = (disarmRemote) => {
            if (!active)
                return;
            active = false;
            clearTimeout(timer);
            document.removeEventListener(eventName, onReady);
            window.removeEventListener("pagehide", onHide);
            if (disarmRemote)
                chrome.runtime.sendMessage({ type: "qs:disarm", nonce }).catch(() => {});
        };

        const onReady = ev => {
            if (!active)
                return;
            const path = typeof ev.composedPath === "function" ? ev.composedPath() : [];
            const inp = path[0] instanceof HTMLInputElement
                ? path[0]
                : (ev.target instanceof HTMLInputElement ? ev.target : null);
            cleanup(false);
            if (!inp || inp.type !== "file") {
                resolveWait(false);
                return;
            }
            // Attendre la fin du gestionnaire clic de la page (s'il attache change après dispatchEvent).
            queueMicrotask(() => {
                try {
                    const dt = new DataTransfer();
                    dt.items.add(file);
                    inp.files = dt.files;
                    inp.dispatchEvent(new Event("change", { bubbles: true }));
                    chrome.runtime.sendMessage({ type: "qs:complete", id }).catch(() => {});
                    resolveWait(true);
                } catch {
                    resolveWait(false);
                }
            });
        };

        const onHide = () => {
            cleanup(true);
            resolveWait(false);
        };

        const timer = setTimeout(() => {
            cleanup(true);
            resolveWait(false);
        }, timeoutMs);

        document.addEventListener(eventName, onReady);
        window.addEventListener("pagehide", onHide, { once: true });

        const armed = chrome.runtime.sendMessage({ type: "qs:arm", nonce, timeoutMs })
            .then(r => Boolean(r?.ok))
            .catch(() => false);

        return {
            armed,
            donePromise,
            cancel: () => {
                cleanup(true);
                resolveWait(false);
            },
        };
    }

    async function run() {
        let peek = await chrome.runtime.sendMessage({ type: "qs:peek" }).catch(() => null);
        if (!peek?.pending || !peek.id)
            return;

        const btn = await waitForUploadButton(FIND_BUTTON_TIMEOUT_MS);
        let claimed = null;
        for (let i = 0; i < MAX_CLAIM_RETRIES; i++) {
            claimed = await claimFile(peek.id);
            if (claimed.status === "ok")
                break;
            if (claimed.status !== "none")
                return;
            // Un autre onglet a pris cette entrée : vérifier la suivante en file FIFO.
            peek = await chrome.runtime.sendMessage({ type: "qs:peek" }).catch(() => null);
            if (!peek?.pending || !peek.id)
                return;
        }
        if (!claimed || claimed.status !== "ok")
            return;

        // Re-vérifier que le bouton est toujours monté et actif après le transfert des blocs.
        const targetBtn = btn && btn.isConnected && isVisibleEnabled(btn) ? btn : findUploadButton();
        if (targetBtn) {
            const attempt = armAndListen(claimed.file, claimed.id, INTERCEPT_TIMEOUT_MS);
            if (await attempt.armed) {
                targetBtn.click();
                if (await attempt.donePromise)
                    return;
            } else {
                attempt.cancel();
            }
        }

        // Repli : garde l'interception 1 clic armée 2 min + copie le chemin et notifie.
        const fallback = armAndListen(claimed.file, claimed.id, FALLBACK_ARM_MS);
        if (!(await fallback.armed))
            fallback.cancel();
        await chrome.runtime.sendMessage({ type: "qs:fallback", id: claimed.id }).catch(() => {});
    }

    run();
})();
