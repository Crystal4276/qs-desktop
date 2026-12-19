pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Networking

// Réseau : débit (module `network`) et connexions NetworkManager (module natif du tray, remplace nm-applet ; ARCHITECTURE § 7.6).
//
// Débit (module Waybar `network`), toutes les 2,5 s (5 s dans Waybar ; ta demande du 2026-10-20).
// Interface : celle de la route par défaut (/proc/net/route), au lieu du nom écrit en dur dans Waybar (`eno2`).
// Octets de /proc/net/dev, différence divisée par l'intervalle nominal (network.cpp de Waybar 0.15).
Singleton {
    id: root

    readonly property int interval: 2500
    // Détails nmcli des cartes Wi-Fi et filaire : toutes les 5 s.
    readonly property int detailsInterval: 5000
    property string interfaceName: ""
    property var defaultRoutes: []   // interfaces des routes par défaut, par métrique croissante (la première : interfaceName)
    property string interfaceNames: ""   // toutes les interfaces ; celle de NordVPN fait relire son statut (Vpn.qml)
    property real downBytesPerSecond: 0
    property real upBytesPerSecond: 0
    property var previous: null
    // Graphe de trafic des cartes (TrafficGraph.qml, comme l'onglet « Speed » de KDE) : débits des 2 dernières minutes
    // ({ down, up }, un relevé toutes les 2,5 s) sur l'interface de la route par défaut.
    readonly property int historyLength: 48
    property var history: []

    // Textes les plus larges que `format` peut produire, pour la largeur fixe du module : chaque chiffre répété (la largeur
    // d'un chiffre ne dépend pas de sa place), chaque forme (d.dd, dd.d, ddd), chaque préfixe jusqu'à G.
    readonly property var widestRates: [].concat(...Array.from({ length: 10 }, (_, d) => [].concat(...[`${d}.${d}${d}`, `${d}${d}.${d}`, `${d}${d}${d}`].map(n => ["", "k", "M", "G"].map(p => `${n}${p}B/s`.padStart(8))))))
    readonly property var widestLabels: widestRates.map(r => ` ${r}`)   // avec l'espace après l'icône du module

    // Préfixe k / M / G… en base 1000 comme Waybar (`{bandwidthDownBytes}`), mais 3 chiffres significatifs au lieu d'une
    // décimale, pour une pilule plus étroite (ta demande du 2026-10-20) : « 4.32MB/s », « 14.3MB/s », « 833kB/s » ; aligné
    // à droite sur 8 caractères.
    function format(bytesPerSecond: real): string {
        const prefixes = ["", "k", "M", "G", "T", "P"];
        let value = bytesPerSecond, pow = 0;
        // 999.5 et plus s'arrondit à « 1000 » : unité suivante, pour ne jamais dépasser 3 chiffres (largeur fixe du module).
        while (pow < prefixes.length - 1 && value >= 999.5) {
            value /= 1000;
            pow++;
        }
        // Décimales selon la valeur arrondie : 9.996 s'affiche « 10.0 », pas « 10.00 ».
        const decimals = value >= 99.95 ? 0 : value >= 9.995 ? 1 : 2;
        return `${value.toFixed(decimals)}${prefixes[pow]}B/s`.padStart(8);
    }

    // Appelé à la fin de chaque lecture de /proc/net/dev (reload() est asynchrone) ; la route a été relue juste avant.
    function update(): void {
        const names = dev.text().split("\n").slice(2).map(l => l.split(":")[0].trim()).filter(n => n).join(" ");
        if (names !== interfaceNames)
            interfaceNames = names;
        // Routes par défaut : destination et masque 00000000 (pas les 0.0.0.0/1 d'un VPN) ; la plus petite métrique l'emporte.
        const routes = route.text().split("\n").slice(1).map(line => line.trim().split(/\s+/))
            .filter(f => f.length > 7 && f[1] === "00000000" && f[7] === "00000000")
            .sort((a, b) => Number(a[6]) - Number(b[6])).map(f => f[0]);
        if (routes.join(" ") !== defaultRoutes.join(" "))
            defaultRoutes = routes;
        const name = routes[0] ?? "";
        if (name !== interfaceName) {
            interfaceName = name;
            previous = null;
            history = [];
        }
        const line = dev.text().split("\n").find(l => l.trim().startsWith(name + ":"));
        if (!name || !line) {
            downBytesPerSecond = upBytesPerSecond = 0;
            return;
        }
        const f = line.split(":")[1].trim().split(/\s+/).map(Number);
        const counters = { down: f[0], up: f[8] };
        if (previous) {
            downBytesPerSecond = Math.max(0, counters.down - previous.down) / (interval / 1000);
            upBytesPerSecond = Math.max(0, counters.up - previous.up) / (interval / 1000);
            history = [...history.slice(1 - historyLength), { down: downBytesPerSecond, up: upBytesPerSecond }];
        }
        previous = counters;
    }

    FileView {
        id: route
        path: "/proc/net/route"
        blockLoading: true   // lue dans update() : attend la fin de sa lecture si elle est en cours
    }

    FileView {
        id: dev
        path: "/proc/net/dev"
        onLoaded: root.update()
    }

    Timer {
        interval: root.interval
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            route.reload();
            dev.reload();
        }
    }

    // --- Connexions (Quickshell.Networking, NetworkManager) ---

    readonly property bool managed: Networking.backend === NetworkBackendType.NetworkManager
    readonly property var wiredDevices: Networking.devices.values.filter(d => d.type === DeviceType.Wired)
    readonly property var wifiDevices: Networking.devices.values.filter(d => d.type === DeviceType.Wifi)
    readonly property var wifi: wifiDevices[0] ?? null
    readonly property bool wifiEnabled: Networking.wifiEnabled
    // Réseaux Wi-Fi visibles : connecté d'abord, puis enregistrés, puis par force du signal.
    readonly property var wifiNetworks: wifi ? wifi.networks.values.slice().sort((a, b) =>
        (b.connected - a.connected) || (b.known - a.known) || (b.signalStrength - a.signalStrength)) : []
    readonly property var connectedWifi: wifiNetworks.find(n => n.connected) ?? null
    readonly property bool wiredConnected: connectedWired.length > 0

    // Connecté sans accès à Internet (vérification de connectivité de NetworkManager ; ajout du 2026-10-16, nm-applet ne le
    // signalait pas) : portail captif, accès limité ou aucun. « Unknown » (vérification désactivée) compte comme un accès complet.
    readonly property bool connectivityChecksEnabled: managed && Networking.canCheckConnectivity && Networking.connectivityCheckEnabled
    readonly property int connectivity: connectivityChecksEnabled ? Networking.connectivity : NetworkConnectivity.Unknown
    readonly property bool limited: (wiredConnected || connectedWifi !== null)
        && [NetworkConnectivity.None, NetworkConnectivity.Portal, NetworkConnectivity.Limited].includes(connectivity)

    // Bouton « réseau » du tray : présent avec un câble ou le Wi-Fi gérés par NetworkManager (sans eux, masqué) ; icône filaire
    // (noms de nm-applet, Papirus-Dark) si la connexion principale est filaire, ou sans connexion avec un câble branché (sauf
    // Wi-Fi en connexion) ou sans Wi-Fi ; sinon glyphe Wi-Fi (WifiIcon.qml).
    readonly property bool shown: managed && (wiredDevices.length > 0 || wifi !== null)
    readonly property bool wiredLinked: wiredDevices.some(d => d.hasLink)
    readonly property bool iconWired: primary === "wired"
        || primary === "" && (wifi === null || wiredLinked && connectingWifi === null)
    readonly property string icon: wiredConnected ? (wiredLimited ? "network-wired-no-route" : "nm-device-wired") : "nm-no-connection"

    // --- Wi-Fi (partie Wi-Fi de NetworkPanel.qml, WifiIcon.qml) ---

    readonly property bool wifiHardwareEnabled: Networking.wifiHardwareEnabled
    // Radio utilisable : interrupteur logiciel et matériel (rfkill, mode avion).
    readonly property bool wifiUsable: wifiEnabled && wifiHardwareEnabled
    readonly property var connectingWifi: wifiNetworks.find(n => n.state === ConnectionState.Connecting) ?? null
    // Réseau de la carte du panneau : connecté, sinon en cours de connexion.
    readonly property var currentWifi: connectedWifi ?? connectingWifi
    // Accès limité (vérification globale de NetworkManager) attribué à la connexion principale.
    readonly property bool wifiLimited: limited && primary === "wifi"
    readonly property bool wifiCaptivePortal: wifiUsable && wifiLimited && connectivity === NetworkConnectivity.Portal
    // Même entrée HTTP que la sonde NetworkManager (dotfiles/NetworkManager) : le navigateur suit la redirection du portail.
    readonly property string captivePortalUrl: "http://ping.omacom.io/nm-check.txt"

    function checkConnectivity(): void {
        if (connectivityChecksEnabled && (connectedWifi !== null || wiredConnected))
            Networking.checkConnectivity();
    }

    // Appelé seulement après un clic ; ne jamais lancer une URL fournie par le réseau ni modifier un VPN.
    function openCaptivePortal(network: var): void {
        if (wifiCaptivePortal && network === connectedWifi)
            Launch.exec(["xdg-open", captivePortalUrl]);
    }

    onConnectivityChecksEnabledChanged: Qt.callLater(checkConnectivity)
    onNetworkPanelPinnedChanged: {
        if (networkPanelPinned)
            Qt.callLater(checkConnectivity);
        else {
            if (signInFailure && !signInFailure.notified)
                notifySignInFailure(signInFailure);   // attendait derrière un autre formulaire, panneau refermé sans le montrer
            if (wifiFailure && !wifiFailure.notified)
                notifyWifiFailure(wifiFailure);
        }
    }

    // Unique pour toutes les barres ; continue pendant l'identification, panneau fermé. Au repos, NetworkManager s'en charge.
    Timer {
        interval: 10000
        repeat: true
        running: root.wifiUsable && root.wifiLimited
            && [NetworkConnectivity.Portal, NetworkConnectivity.Limited].includes(root.connectivity)
        onTriggered: root.checkConnectivity()
    }
    // Libellé des cartes (filaire, Wi-Fi) quand l'accès est limité.
    readonly property string limitedText: connectivity === NetworkConnectivity.Portal ? "Sign-in required: captive portal"
        : "Connected without Internet access"
    readonly property bool wiredLimited: limited && primary === "wired"
    // Connexion principale (icône réseau du tray, graphe du trafic, accès limité ; ta demande du 2026-11-17) : la première route
    // par défaut (métrique) qui passe par le Wi-Fi ou un câble connectés (son pont, s'il en est un port : wiredDetails, lus à la
    // connexion du câble) — sous un VPN (tun, wg…), la connexion physique qui le porte ; à défaut, filaire d'abord. "wired",
    // "wifi" ou "" (aucune). `primaryWired` : le câble concerné.
    readonly property var connectedWired: wiredDevices.filter(d => d.connected)
    function ipIface(device: var): string {
        return wiredDetails[device.name]?.ipIface ?? device.name;
    }
    readonly property string uplink: defaultRoutes.find(n => connectedWifi !== null && n === wifi.name
        || connectedWired.some(d => n === ipIface(d))) ?? ""
    readonly property string primary: uplink !== "" ? (uplink === wifi?.name ? "wifi" : "wired")
        : wiredConnected ? "wired" : connectedWifi !== null ? "wifi" : ""
    readonly property string primaryWired: primary !== "wired" ? ""
        : (connectedWired.find(d => uplink === ipIface(d)) ?? connectedWired[0])?.name ?? ""

    // Autre réseau connecté : débit et adresse du précédent effacés, relus aussitôt panneau ouvert. Comparé au précédent : la
    // liaison est réévaluée à chaque variation de signal.
    property var lastConnectedWifi: null
    onConnectedWifiChanged: {
        if (connectedWifi !== null && signInFailure?.network === connectedWifi)
            signInFailure = null;   // échec dépassé : le réseau s'est connecté depuis
        if (connectedWifi !== null && wifiFailure?.network === connectedWifi)
            wifiFailure = null;
        if (connectedWifi !== null && wifiAttempt?.network === connectedWifi)
            abandonWifiAttempt();
        if (connectedWifi === lastConnectedWifi)
            return;
        lastConnectedWifi = connectedWifi;
        Qt.callLater(checkConnectivity);
        wifiBitrate = "";
        wifiAddress = "";
        if (networkPanelOpen && connectedWifi)
            linkQuery.running = true;
    }

    // Niveau de signal 0 (aucun) … 4 (excellent) : seuils de GNOME Shell (signalToIcon, alignés sur GNOME Settings) — 20, 40,
    // 50, 80 %.
    function wifiLevel(strength: real): int {
        const p = strength * 100;
        return p < 20 ? 0 : p < 40 ? 1 : p < 50 ? 2 : p < 80 ? 3 : 4;
    }
    function qualityText(strength: real): string {
        return ["Very weak", "Weak", "Fair", "Good", "Excellent"][wifiLevel(strength)];
    }
    // Réseau qui se connecte avec une clé WPA (le panneau la demande s'il est inconnu : connectWithPsk fait un profil WPA) ;
    // entreprise WPA / WPA2 (802.1X) : identifiant et mot de passe demandés par le panneau (signIn) ; Open et OWE : sans mot de
    // passe ; WPA3 Enterprise 192 bits (certificats), LEAP et WEP : à régler dans l'éditeur de connexions.
    function needsPsk(security: int): bool {
        return [WifiSecurityType.WpaPsk, WifiSecurityType.Wpa2Psk, WifiSecurityType.Sae].includes(security);
    }
    function isEnterprise(security: int): bool {
        return security === WifiSecurityType.WpaEap || security === WifiSecurityType.Wpa2Eap;
    }
    function needsEditor(security: int): bool {
        return [WifiSecurityType.Wpa3SuiteB192, WifiSecurityType.Leap, WifiSecurityType.DynamicWep,
            WifiSecurityType.StaticWep].includes(security);
    }

    // --- Connexions Wi-Fi simples (ouverts, WPA-PSK, certificats) : suivies par le service ---
    // Survit à la fermeture et à la reconstruction du panneau. Aucun mot de passe n'est jamais conservé dans ces états.
    property int wifiAttemptId: 0
    // Tentative active : { id, network, name, secured, started } ou null.
    property var wifiAttempt: null
    // Échec en attente : { id, network, name, kind, promptPassword, passwordRefused, notified } ou null.
    // Consommé uniquement par un panneau épinglé (takeWifiFailure) ; en aperçu ou panneau fermé : conservé et notifié.
    property var wifiFailure: null
    readonly property string pendingFailureSummary: {
        const f = signInFailure ?? wifiFailure;
        return f ? failureText(f) : "";
    }

    function isPskPromptable(network: var): bool {
        return network !== null && network !== undefined
            && !isOpen(network.security) && !needsEditor(network.security) && !isEnterprise(network.security);
    }

    // Réseau dont la connexion (simple ou entreprise) est suivie par le service.
    function isConnectingWifi(network: var): bool {
        return (wifiAttempt !== null && wifiAttempt.network === network) || isSigningIn(network);
    }

    function connectWifi(network: var): void {
        if (!network)
            return;
        abandonSignIn();
        abandonWifiAttempt();
        wifiFailure = null;
        if (signInFailure?.network === network)
            signInFailure = null;
        wifiAttempt = {
            id: ++wifiAttemptId,
            network: network,
            name: network.name,
            secured: isPskPromptable(network),
            started: network.state === ConnectionState.Connecting
        };
        network.connect();
    }

    // Clé transmise directement à NetworkManager sans être enregistrée dans l'état du service.
    function connectWifiWithPsk(network: var, psk: string): void {
        if (!network)
            return;
        abandonSignIn();
        abandonWifiAttempt();
        wifiFailure = null;
        if (signInFailure?.network === network)
            signInFailure = null;
        wifiAttempt = {
            id: ++wifiAttemptId,
            network: network,
            name: network.name,
            secured: isPskPromptable(network),
            started: network.state === ConnectionState.Connecting
        };
        network.connectWithPsk(psk);
    }

    function abandonWifiAttempt(): void {
        wifiAttemptEnd.stop();
        wifiAttemptTimeout.stop();
        if (wifiAttempt !== null) {
            ++wifiAttemptId;
            wifiAttempt = null;
        }
    }

    function abandonWifiAttemptFor(network: var): void {
        if (network && wifiAttempt !== null && wifiAttempt.network === network)
            abandonWifiAttempt();
    }

    function takeWifiFailure(): var {
        const failure = wifiFailure;
        wifiFailure = null;
        return failure;
    }

    function reportWifiFailure(failure: var): void {
        wifiFailure = failure;
        if (!networkPanelPinned)
            notifyWifiFailure(failure);
    }

    function notifyWifiFailure(failure: var): void {
        failure.notified = true;
        Quickshell.execDetached(["notify-send", "--app-name=Wi-Fi", "--icon=network-wireless-offline", "--",
            failureText(failure), failure.promptPassword ? "Open the Network panel to enter the password."
            : "Open the Network panel to try again."]);
    }

    function finishWifiAttempt(expectedId: int, kind: string, promptPassword: bool, passwordRefused: bool): void {
        const attempt = wifiAttempt;
        if (!attempt || attempt.id !== expectedId)
            return;
        wifiAttemptEnd.stop();
        wifiAttemptTimeout.stop();
        ++wifiAttemptId;
        wifiAttempt = null;
        if (kind !== "")
            reportWifiFailure({
                id: attempt.id,
                network: attempt.network,
                name: attempt.name,
                kind: kind,
                promptPassword: promptPassword,
                passwordRefused: passwordRefused
            });
    }

    Connections {
        target: root.wifiAttempt ? root.wifiAttempt.network : null
        ignoreUnknownSignals: true
        function onConnectedChanged() {
            const attempt = root.wifiAttempt;
            if (!attempt || !attempt.network?.connected)
                return;
            const net = attempt.network;
            root.abandonWifiAttempt();
            if (root.wifiFailure?.network === net)
                root.wifiFailure = null;
        }
        function onStateChanged() {
            const attempt = root.wifiAttempt;
            if (!attempt)
                return;
            const state = attempt.network?.state;
            if (state === ConnectionState.Connecting) {
                if (!attempt.started)
                    root.wifiAttempt = Object.assign({}, attempt, { started: true });
                wifiAttemptEnd.stop();
            } else if (attempt.started && state === ConnectionState.Disconnected) {
                wifiAttemptEnd.attemptId = attempt.id;
                wifiAttemptEnd.restart();
            }
        }
        function onConnectionFailed(reason) {
            const attempt = root.wifiAttempt;
            if (!attempt)
                return;
            // Clé refusée : NoSecrets (« Wrong password ») ; déconnexion ou délai pendant l'authentification : message neutre
            // et mot de passe proposé ; autre cause ou réseau ouvert : message simple.
            if (attempt.secured && reason === ConnectionFailReason.NoSecrets)
                root.finishWifiAttempt(attempt.id, "psk-refused", true, true);
            else if (attempt.secured && [ConnectionFailReason.WifiClientDisconnected, ConnectionFailReason.WifiClientFailed,
                    ConnectionFailReason.WifiAuthTimeout].includes(reason))
                root.finishWifiAttempt(attempt.id, "psk-failed", true, false);
            else
                root.finishWifiAttempt(attempt.id, "wifi-failed", false, false);
        }
    }

    // Retour à « Disconnected » sans signal `connectionFailed` : laisse 1 s au signal puis conclut en échec.
    Timer {
        id: wifiAttemptEnd
        property int attemptId: 0
        interval: 1000
        onTriggered: {
            const attempt = root.wifiAttempt;
            if (attempt && attempt.id === attemptId)
                root.finishWifiAttempt(attempt.id, attempt.secured ? "psk-failed" : "wifi-failed", attempt.secured, false);
        }
    }

    // Garde-fou : une tentative simple bloquée ne reste jamais active indéfiniment.
    Timer {
        id: wifiAttemptTimeout
        property int attemptId: 0
        interval: 90000
        onTriggered: {
            const attempt = root.wifiAttempt;
            if (attempt && attempt.id === attemptId)
                root.finishWifiAttempt(attempt.id, attempt.secured ? "psk-failed" : "wifi-failed", attempt.secured, false);
        }
    }

    onWifiAttemptChanged: {
        if (!wifiAttempt) {
            wifiAttemptEnd.stop();
            wifiAttemptTimeout.stop();
            wifiAttemptTimeout.attemptId = 0;
        } else if (wifiAttempt.id !== wifiAttemptTimeout.attemptId) {
            wifiAttemptEnd.stop();
            wifiAttemptTimeout.attemptId = wifiAttempt.id;
            wifiAttemptTimeout.restart();
        }
    }

    // --- Réseaux entreprise : connexion par identifiant et mot de passe (PEAP + MSCHAPv2 ou TTLS + PAP) ---
    // Mécanisme et règles : ARCHITECTURE § 7.6. Quickshell ne crée que des profils WPA-PSK : profil créé par `nmcli` (UUID choisi
    // ici), sans secret ni connexion automatique ; mot de passe écrit par NMSettings.write, jamais sur une ligne de commande ;
    // connexion suivie jusqu'au bout, panneau ouvert ou non. Échecs hors panneau (mot de passe enregistré expiré) signalés aussi.
    // Requête : { network, name, form, created, typed } ; création : `uuid`, `password`, puis `added` (`nmcli` fini) ; profil
    // trouvé : `settings` (écriture) ; puis `connecting`. `form` : { identity, method, domain } saisis, repris après un échec.
    property var signInRequest: null
    property bool signInStarted: false   // « Connecting » vu : le retour à « Disconnected » met fin à la connexion
    // Échec à montrer : { network, name, kind, identity, method, domain } ; `kind` : "refused" (identifiant ou mot de passe
    // saisi refusé), "expired" (mot de passe enregistré refusé), "failed" (échec de la connexion), "profile" (création ou
    // préparation en échec, avant toute connexion). Pris par
    // le panneau épinglé (takeSignInFailure) ; aucun panneau réseau épinglé (fermé, ou simple aperçu) : notification en plus.
    property var signInFailure: null

    // Message d'un échec (panneau, notification).
    function failureText(failure: var): string {
        switch (failure.kind) {
        case "expired":
            return `${failure.name} refused the saved password: it may have expired`;
        case "refused":
            return `Wrong username or password for ${failure.name}`;
        case "failed":
            return `Could not connect to ${failure.name} — weak signal or wrong username or password`;
        case "psk-refused":
            return `Wrong password for ${failure.name}`;
        case "psk-failed":
            return `Could not connect to ${failure.name} — weak signal or wrong password`;
        default:
            return `Could not connect to ${failure.name}`;
        }
    }

    function reportSignInFailure(failure: var): void {
        signInFailure = failure;
        if (!networkPanelPinned)
            notifySignInFailure(failure);
    }

    function notifySignInFailure(failure: var): void {
        failure.notified = true;
        Quickshell.execDetached(["notify-send", "--app-name=Wi-Fi", "--icon=network-wireless-offline", "--",
            failureText(failure), failure.kind === "expired" ? "Open the Network panel to enter the new one."
            : "Open the Network panel to try again."]);
    }

    function takeSignInFailure(): var {
        const failure = signInFailure;
        signInFailure = null;
        return failure;
    }

    // Profil PEAP ou TTLS enregistré du réseau (identifiant et mot de passe), sinon null.
    function passwordProfile(network: var): var {
        const list = network?.nmSettings ?? [];
        for (let i = 0; i < list.length; i++) {
            const eap = list[i].read()?.["802-1x"]?.eap ?? [];
            if (eap.includes("peap") || eap.includes("ttls"))
                return list[i];
        }
        return null;
    }

    function savedIdentity(network: var): string {
        return passwordProfile(network)?.read()["802-1x"].identity ?? "";
    }

    function signInEnterprise(network: var, identity: string, password: string, method: string, domain: string): void {
        abandonWifiAttempt();
        abandonSignIn();
        signInFailure = null;
        if (wifiFailure?.network === network)
            wifiFailure = null;
        const saved = passwordProfile(network);
        const request = { network: network, name: network.name, form: { identity: identity, method: method, domain: domain },
            created: saved === null, typed: true };
        if (saved) {
            // Mot de passe gardé par le système (drapeaux 0) : un profil « pour cet utilisateur » (nm-connection-editor) le
            // confierait à un agent de secrets, absent, et NetworkManager le jetterait (vérifié).
            writeSignIn(Object.assign(request, { settings: saved }),
                { "802-1x": { identity: identity, password: password, "password-flags": 0 } });
            return;
        }
        const uuid = "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, c => {
            const r = Math.floor(Math.random() * 16);
            return (c === "x" ? r : (r & 3) | 8).toString(16);
        });
        signInRequest = Object.assign(request, { uuid: uuid, password: password });
        profileCreator.createObject(root, { uuid: uuid, command: ["nmcli", "connection", "add", "type", "wifi",
            "connection.uuid", uuid, "con-name", network.name, "ssid", network.name, "connection.autoconnect", "no",
            "wifi-sec.key-mgmt", "wpa-eap", "802-1x.eap", method, "802-1x.phase2-auth", method === "ttls" ? "pap" : "mschapv2",
            "802-1x.identity", identity, "802-1x.auth-timeout", "10"].concat(domain === "" ? []
            : ["802-1x.system-ca-certs", "yes", "802-1x.domain-suffix-match", domain]) }).running = true;
    }

    // Réseau entreprise enregistré (clic dans la liste) : connexion suivie ; son mot de passe (non saisi) est gardé.
    function connectEnterprise(network: var): void {
        abandonWifiAttempt();
        abandonSignIn();
        signInFailure = null;
        if (wifiFailure?.network === network)
            wifiFailure = null;
        startSignIn({ network: network, name: network.name, form: { identity: savedIdentity(network), method: "", domain: "" },
            settings: passwordProfile(network), created: false, typed: false });
    }

    // Autre connexion demandée, ou annulation : la connexion suivie s'arrête sans rien montrer.
    function abandonSignIn(): void {
        finishSignIn("");
    }

    // Réseau dont la connexion entreprise est suivie (le panneau ignore un clic dessus, qui l'abandonnerait).
    function isSigningIn(network: var): bool {
        return signInRequest !== null && signInRequest.network === network;
    }

    // Oubli voulu d'un réseau (bouton Forget) : sa connexion suivie et son échec en attente partent avec lui, sans annonce.
    function forgetNetwork(network: var): void {
        if (isSigningIn(network))
            abandonSignIn();
        if (wifiAttempt?.network === network)
            abandonWifiAttempt();
        if (signInFailure?.network === network)
            signInFailure = null;
        if (wifiFailure?.network === network)
            wifiFailure = null;
        network.forget();
    }

    function writeSignIn(request: var, values: var): void {
        signInRequest = request;
        request.settings.write(values);
    }

    function startSignIn(request: var): void {
        signInStarted = false;
        signInRequest = Object.assign({}, request, { connecting: true });
        request.network.connectWithSettings(request.settings);
    }

    // `kind` : "" (annulation, abandon : rien à montrer), "refused", "failed" ou "profile". Profil créé pour cette connexion :
    // supprimé (aucun mot de passe non vérifié gardé) ; profil existant : gardé avec le dernier mot de passe tapé (l'ancien est
    // déjà remplacé ; s'il est faux, l'échec de la connexion automatique le signalera). Mot de passe enregistré refusé (rien de
    // tapé) : "expired". Profil oublié entre-temps (bouton Forget) : objet détruit, propriétés indéfinies.
    function finishSignIn(kind: string): void {
        const request = signInRequest;
        if (!request)
            return;
        delete request.password;   // ne conserver aucun secret au-delà de son écriture
        signInRequest = null;
        if (request.created) {
            if (request.settings?.uuid)
                request.settings.forget();
            else if (request.added)
                deleteProfile(request.uuid);
            else if (!request.settings)
                abandonedProfiles[request.uuid] = true;   // supprimé à la fin de `nmcli` (profileCreator)
        }
        if (kind !== "")
            reportSignInFailure(Object.assign({ network: request.network, name: request.name,
                kind: kind === "refused" && !request.typed ? "expired" : kind }, request.form));
    }

    // Créations abandonnées avant la fin de `nmcli` (UUID).
    property var abandonedProfiles: ({})

    function deleteProfile(uuid: string): void {
        Quickshell.execDetached(["nmcli", "connection", "delete", "uuid", uuid]);
    }

    // Échec d'un réseau entreprise : celui de la connexion suivie y met fin ; hors suivi, seul le refus d'un profil à mot de
    // passe est signalé (mot de passe expiré) ; une autre cause (signal, réseau perdu) ne demande rien.
    function enterpriseFailed(network: var, reason: int): void {
        const refused = reason === ConnectionFailReason.NoSecrets;
        if (signInRequest?.connecting && signInRequest.network === network) {
            finishSignIn(refused ? "refused" : "failed");
        } else if (refused && signInRequest?.network !== network) {
            const saved = passwordProfile(network);
            if (saved)
                reportSignInFailure({ network: network, name: network.name, kind: "expired",
                    identity: saved.read()["802-1x"].identity ?? "", method: "", domain: "" });
        }
    }

    // Profil créé : il apparaît dans `nmSettings` déjà lu (vérifié le 2026-11-16).
    function findCreatedProfile(): void {
        const request = signInRequest;
        const list = request?.uuid && !request.settings ? request.network?.nmSettings ?? [] : [];
        for (let i = 0; i < list.length; i++) {
            if (list[i].uuid === request.uuid && list[i].read()?.["802-1x"]) {
                const password = request.password;
                delete request.password;
                writeSignIn(Object.assign({}, request, { settings: list[i] }),
                    { "802-1x": { password: password } });
                return;
            }
        }
    }

    // `nmcli connection add`, un processus par connexion : sa fin ne concerne que la sienne ; abandonnée entre-temps, son
    // profil créé est supprimé.
    Component {
        id: profileCreator

        Process {
            property string uuid

            // Profil déjà trouvé (apparu avant la fin de `nmcli`) : rien à faire ; connexion finie entre-temps (réussie
            // comprise) : seul un abandon marqué supprime le profil.
            onExited: code => {
                const request = root.signInRequest;
                if (root.abandonedProfiles[uuid]) {
                    delete root.abandonedProfiles[uuid];
                    root.deleteProfile(uuid);   // même en échec : un profil a pu être créé ; sinon sans effet
                } else if (request?.uuid === uuid && !request.settings) {
                    root.signInRequest = Object.assign({}, request, { added: true });
                    if (code !== 0) {
                        root.finishSignIn("profile");   // supprime aussi un profil créé malgré l'échec
                    } else {
                        root.findCreatedProfile();
                    }
                }
                destroy();
            }
        }
    }

    Connections {
        target: root.signInRequest?.uuid && !root.signInRequest.settings ? root.signInRequest.network : null
        function onNmSettingsChanged() {
            root.findCreatedProfile();
        }
    }

    Connections {
        target: root.signInRequest?.settings && !root.signInRequest.connecting ? root.signInRequest.settings : null
        // Réseau disparu entre-temps (objet détruit : propriétés indéfinies) : rien à connecter.
        function onSettingsChanged() {
            const request = root.signInRequest;
            if (request.network?.name === request.name)
                root.startSignIn(request);
            else
                root.finishSignIn("profile");
        }
    }

    // Les deux changements (connecté, état) arrivent ensemble : le premier traité peut avoir déjà conclu.
    Connections {
        target: root.signInRequest?.connecting ? root.signInRequest.network : null
        function onConnectedChanged() {
            const request = root.signInRequest;
            if (!request?.network?.connected)
                return;
            root.signInRequest = null;
            if (request.created && request.settings?.uuid)
                request.settings.write({ connection: { autoconnect: true } });
        }
        function onStateChanged() {
            const state = root.signInRequest?.network?.state;
            if (state === ConnectionState.Connecting) {
                root.signInStarted = true;
                signInEnd.stop();
            } else if (root.signInStarted && state === ConnectionState.Disconnected) {
                signInEnd.restart();
            }
        }
    }

    // Échecs des réseaux entreprise, suivis ou non : ceux de la liste, plus celui de la connexion suivie (il peut en sortir
    // pendant la tentative, signal faible). Liste non triée : `wifiNetworks` se retrie à chaque variation de signal.
    Variants {
        model: {
            const list = (root.wifi?.networks.values ?? []).filter(n => root.isEnterprise(n.security));
            const tracked = root.signInRequest?.network;
            return tracked && !list.includes(tracked) ? list.concat([tracked]) : list;
        }

        Connections {
            required property var modelData
            target: modelData
            function onConnectionFailed(reason) {
                root.enterpriseFailed(modelData, reason);
            }
        }
    }

    // Retour à « Disconnected » sans échec signalé (raison que Quickshell ne traduit pas) : échec sans détail, après un délai
    // qui laisse passer `connectionFailed` s'il arrive juste après.
    Timer {
        id: signInEnd
        interval: 1000
        onTriggered: root.finishSignIn("failed")
    }

    // Garde-fou : une étape qui ne conclut pas (profil jamais apparu, écriture sans réponse, connexion déjà en cours chez
    // NetworkManager, réseau sorti de la liste) termine la connexion comme un échec. Avant la connexion : 60 s, le temps d'une
    // éventuelle autorisation polkit ; pendant : délai d'authentification (10 s) et DHCP (45 s par défaut) compris.
    Timer {
        id: signInTimeout
        onTriggered: root.finishSignIn(root.signInRequest?.connecting ? "failed" : "profile")
    }
    // Chaque nouvelle valeur de la requête est une nouvelle étape.
    onSignInRequestChanged: {
        signInEnd.stop();
        if (!signInRequest) {
            signInTimeout.stop();
        } else {
            signInTimeout.interval = signInRequest.connecting ? 90000 : 60000;
            signInTimeout.restart();
        }
    }

    // Sans mot de passe : ouvert, ou OWE (chiffré, sans clé).
    function isOpen(security: int): bool {
        return security === WifiSecurityType.Open || security === WifiSecurityType.Owe;
    }

    function securityText(security: int): string {
        switch (security) {
        case WifiSecurityType.Open:
            return "None";
        case WifiSecurityType.Owe:
            return "Enhanced Open";
        case WifiSecurityType.WpaPsk:
            return "WPA";
        case WifiSecurityType.Wpa2Psk:
            return "WPA2";
        case WifiSecurityType.Sae:
            return "WPA3";
        case WifiSecurityType.WpaEap:
            return "WPA Enterprise";
        case WifiSecurityType.Wpa2Eap:
            return "WPA2 Enterprise";
        case WifiSecurityType.Wpa3SuiteB192:
            return "WPA3 Enterprise";
        case WifiSecurityType.StaticWep:
        case WifiSecurityType.DynamicWep:
            return "WEP";
        case WifiSecurityType.Leap:
            return "LEAP";
        default:
            return "";
        }
    }

    // Panneaux ouverts : le panneau réseau recherche les réseaux Wi-Fi et relit les détails filaires et Wi-Fi ; le
    // panneau VPN fait relire Tailscale / ZeroTier toutes les 5 s (Poller.qml : ces services lisent celui-ci, pas l'inverse —
    // pas de dépendance circulaire entre singletons, qui donnait des liaisons `undefined` au démarrage). Liste des panneaux
    // ouverts plutôt qu'un booléen : deux barres avec un tray, ou une barre recréée, ne s'écrasent pas.
    property var openPanels: []
    readonly property bool networkPanelOpen: openPanels.some(p => p.kind === "network")
    readonly property bool vpnPanelOpen: openPanels.some(p => p.kind === "vpn")
    // Onglet affiché du panneau VPN (VpnPanel) : Tailscale et ZeroTier ne sont relus toutes les 5 s que sur le leur.
    property string vpnTab: ""
    property string vpnPicked: ""   // onglet choisi à la main, gardé d'une ouverture à l'autre, sur toutes les barres
    // Panneau réseau épinglé, pas un simple aperçu (Panel.qml, `pinned`) : vérification de connectivité ; échec entreprise montré
    // sans notification. (Ouvert, aperçu au survol compris : recherche des réseaux Wi-Fi ; sans elle, Quickshell ne liste que
    // les réseaux enregistrés à portée : aperçu vide, « searching… » ; liste remplie aussitôt depuis celle que NetworkManager
    // garde.)
    readonly property bool networkPanelPinned: openPanels.some(p => p.kind === "network" && p.panel.pinned === true)

    function setPanelOpen(kind: string, panel: QtObject, open: bool): void {
        const others = openPanels.filter(p => p.panel !== panel);
        openPanels = open ? [...others, { kind: kind, panel: panel }] : others;
    }

    Binding {
        when: root.wifi !== null
        target: root.wifi
        property: "scannerEnabled"
        value: root.networkPanelOpen
    }

    // Wi-Fi coupé (interrupteur, mode avion, `nmcli radio`) : la connexion suivie s'arrête, ce n'est pas un échec à annoncer.
    onWifiUsableChanged: {
        if (!wifiUsable) {
            abandonSignIn();
            abandonWifiAttempt();
        }
    }

    function setWifiEnabled(enabled: bool): void {
        Networking.wifiEnabled = enabled;
    }

    // Détails que Quickshell.Networking n'expose pas (bande, canal, débit du lien, adresse), lus avec `nmcli` toutes les 5 s
    // pendant que le panneau réseau est ouvert, comme les détails du panneau réseau de KDE :
    // - par SSID, le point d'accès utilisé, sinon le plus fort : { band, channel, width, inUse, signal } ;
    // - interface Wi-Fi : débit du lien (CAPABILITIES.SPEED : débit actuel donné par le pilote) et adresse IPv4.
    property var wifiAccessPoints: ({})
    property string wifiBitrate: ""
    property string wifiAddress: ""

    // Champs de `nmcli -t` : séparés par « : », avec « \: » et « \\ » échappés.
    function splitTerse(line: string): var {
        const fields = [];
        let field = "";
        for (let i = 0; i < line.length; i++) {
            if (line[i] === "\\" && i + 1 < line.length)
                field += line[++i];
            else if (line[i] === ":") {
                fields.push(field);
                field = "";
            } else
                field += line[i];
        }
        fields.push(field);
        return fields;
    }

    function bandOf(mhz: int): string {
        return mhz < 3000 ? "2.4 GHz" : mhz < 5925 ? "5 GHz" : "6 GHz";
    }

    Timer {
        running: root.networkPanelOpen && root.wifi !== null && root.wifiUsable
        triggeredOnStart: true
        interval: root.detailsInterval
        repeat: true
        onTriggered: {
            apQuery.running = true;
            linkQuery.running = true;
        }
    }

    // Réseaux apparus (Wi-Fi rallumé, recherche) : leur bande sans attendre la relecture suivante. Seulement quand l'ensemble
    // des noms change : la liste est recalculée à chaque variation de signal.
    property string wifiNames: ""
    onWifiNetworksChanged: {
        const names = wifiNetworks.map(n => n.name).sort().join("\n");
        if (names === wifiNames)
            return;
        wifiNames = names;
        if (networkPanelOpen && wifiUsable && names !== "")
            apQuery.running = true;
    }

    // Annule une connexion Wi-Fi en cours : désactive la connexion qui s'active (`nmcli connection down`), sans
    // `Device.Disconnect` qui bloquerait ensuite la connexion automatique de l'appareil (documentation de NetworkManager),
    // ni `WifiNetwork.disconnect()` que Quickshell refuse avant la connexion.
    function cancelWifi(): void {
        if (signInRequest?.network?.state === ConnectionState.Connecting)   // annulation de la connexion suivie, pas d'une autre
            abandonSignIn();
        if (wifiAttempt?.network?.state === ConnectionState.Connecting)
            abandonWifiAttempt();
        if (wifi)
            Quickshell.execDetached(["sh", "-c", 'u=$(nmcli -t -g GENERAL.CON-UUID device show "$1") && [ -n "$u" ] && nmcli connection down uuid "$u"', "sh", wifi.name]);
    }

    // `running = true` pendant une lecture : Quickshell la relance à sa fin (Process.targetRunning), ce qu'il faut après un
    // changement (autre réseau, réseaux apparus) pour ne pas laisser la lecture faite avant.
    Process {
        id: apQuery
        command: ["nmcli", "-t", "-f", "IN-USE,FREQ,CHAN,BANDWIDTH,SIGNAL,SSID", "device", "wifi", "list", "ifname", root.wifi?.name ?? "", "--rescan", "no"]
        stdout: StdioCollector {
            onStreamFinished: {
                const aps = {};
                for (const line of text.split("\n")) {
                    const f = root.splitTerse(line);
                    if (f.length < 6 || f[5] === "")
                        continue;
                    const ap = {
                        inUse: f[0] === "*",
                        band: root.bandOf(parseInt(f[1])),
                        channel: f[2],
                        width: f[3],
                        signal: parseInt(f[4])
                    };
                    const known = aps[f[5]];
                    if (!known || (ap.inUse && !known.inUse) || (!known.inUse && ap.signal > known.signal))
                        aps[f[5]] = ap;
                }
                root.wifiAccessPoints = aps;
            }
        }
    }

    Process {
        id: linkQuery
        command: ["nmcli", "-t", "-g", "CAPABILITIES.SPEED,IP4.ADDRESS", "device", "show", root.wifi?.name ?? ""]
        stdout: StdioCollector {
            onStreamFinished: {
                const lines = text.split("\n");
                const speed = lines[0] ?? "";
                root.wifiBitrate = /^\d/.test(speed) ? speed : "";
                root.wifiAddress = (lines[1] ?? "").split(" | ")[0].split("/")[0];
            }
        }
    }

    // --- Détails filaires (WiredCard.qml), lus avec `nmcli` toutes les 5 s panneau réseau ouvert, comme les détails de KDE et
    // de GNOME Settings, ainsi qu'au démarrage et à la connexion d'un câble (pont de la connexion principale). Un port de pont
    // (ton `eno2` dans `bridge0`) n'a pas d'adresse : elle est lue sur le pont (/sys/class/net/<port>/master). Par appareil : {
    // ipIface, bridge, product, ipv4, gateway, dns, domain, ipv6 }.
    property var wiredDetails: ({})

    Timer {
        running: root.networkPanelOpen && root.wiredDevices.length > 0
        triggeredOnStart: true
        interval: root.detailsInterval
        repeat: true
        onTriggered: root.readWired()
    }

    // Demandée pendant une lecture : refaite à sa fin (un câble qui vient de rejoindre son pont).
    property bool wiredAgain: false
    function readWired(): void {
        if (wiredQuery.running) {
            wiredAgain = true;
            return;
        }
        if (wiredDevices.length === 0)
            return;
        wiredQuery.command = ["sh", "-c", wiredScript, "sh", ...wiredDevices.map(d => d.name)];
        wiredQuery.running = true;
    }

    // Câbles connectés : lus quand leur ensemble change (la liste est recalculée à chaque interface ajoutée : nordlynx, veth…).
    property string connectedWiredNames: ""
    Component.onCompleted: Qt.callLater(readWired)   // câble déjà connecté (rechargement) : son pont
    onConnectedWiredChanged: {
        const names = connectedWired.map(d => d.name).join(" ");
        if (names === connectedWiredNames)
            return;
        connectedWiredNames = names;
        Qt.callLater(readWired);
    }

    // Pour chaque appareil : `@@ <appareil> <interface IP>`, puis les champs (`nmcli -g` : une ligne par champ).
    readonly property string wiredScript: `for d; do
        i=$d
        [ -e /sys/class/net/$d/master ] && i=$(basename "$(readlink /sys/class/net/$d/master)")
        echo "@@ $d $i"
        nmcli -t -g GENERAL.PRODUCT device show "$d"
        nmcli -t -g IP4.ADDRESS,IP4.GATEWAY,IP4.DNS,IP4.DOMAIN,IP6.ADDRESS device show "$i"
    done`

    // Ligne de `nmcli -g` (un seul champ, « : » échappés) : même désescapage que splitTerse.
    function unescapeField(value: string): string {
        return splitTerse(value).join(":");
    }

    Process {
        id: wiredQuery
        onRunningChanged: {
            if (!running && root.wiredAgain) {
                root.wiredAgain = false;
                root.readWired();
            }
        }
        stdout: StdioCollector {
            onStreamFinished: {
                const details = {};
                for (const block of text.split("@@ ").slice(1)) {
                    const lines = block.split("\n");
                    const [device, ipIface] = lines[0].trim().split(" ");
                    const field = n => root.unescapeField(lines[n] ?? "").split(" | ").filter(v => v !== "");
                    details[device] = {
                        ipIface: ipIface,
                        bridge: ipIface !== device ? ipIface : "",
                        product: root.unescapeField(lines[1] ?? ""),
                        ipv4: (field(2)[0] ?? "").split("/")[0],
                        gateway: field(3)[0] ?? "",
                        dns: field(4).join(", "),
                        domain: field(5).join(", "),
                        ipv6: (field(6).find(a => !a.startsWith("fe80")) ?? "").split("/")[0]   // adresse globale ; lien local omis
                    };
                }
                root.wiredDetails = details;
            }
        }
    }

    // Copie (IP, nom MagicDNS, identifiant ZeroTier) : `wl-copy` ; `Quickshell.clipboardText` n'atteint pas le presse-papiers
    // Wayland sans appui récent sur une surface Quickshell (vérifié 2026-10-19 : `wl-paste` vide).
    function copy(text: string): void {
        if (text !== "")
            Quickshell.execDetached(["wl-copy", "--", text]);
    }

    // Édition des connexions : `nm-connection-editor` (repli, ARCHITECTURE § 7.6).
    function openEditor(): void {
        Launch.exec(["nm-connection-editor"]);
    }
}
