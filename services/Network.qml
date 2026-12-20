pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Networking

// Réseau : coordination NetworkManager, connexions, visibilité des panneaux et façade de débit (ARCHITECTURE § 7.6).
// Lecture /proc/net, choix de la route par défaut et historique de débit : services/NetworkTraffic.qml.
Singleton {
    id: root

    // --- Débit, route par défaut et interfaces (/proc/net via NetworkTraffic) ---
    NetworkTraffic {
        id: traffic
    }

    readonly property int interval: traffic.interval
    // Détails nmcli des cartes Wi-Fi et filaire : toutes les 5 s.
    readonly property int detailsInterval: 5000
    property alias trafficSampling: traffic.active
    property alias interfaceName: traffic.interfaceName
    property alias defaultRoutes: traffic.defaultRoutes
    property alias interfaceNames: traffic.interfaceNames
    property alias downBytesPerSecond: traffic.downBytesPerSecond
    property alias upBytesPerSecond: traffic.upBytesPerSecond
    readonly property int historyLength: traffic.historyLength
    property alias history: traffic.history
    readonly property var widestRates: traffic.widestRates
    readonly property var widestLabels: traffic.widestLabels

    function format(bytesPerSecond: real): string {
        return traffic.format(bytesPerSecond);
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

    // Prépare le suivi d'une tentative Wi-Fi simple (ouverte, enregistrée ou WPA-PSK) sans jamais recevoir ni stocker de secret.
    function _beginWifiAttempt(network: var): bool {
        if (!network)
            return false;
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
        return true;
    }

    function connectWifi(network: var): void {
        if (_beginWifiAttempt(network))
            network.connect();
    }

    // Clé transmise directement à NetworkManager sans être enregistrée dans l'état du service.
    function connectWifiWithPsk(network: var, psk: string): void {
        if (_beginWifiAttempt(network))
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

    // --- Visibilité des panneaux ---
    // Les vues (`NetworkPanel`, `VpnPanel`, `MonitorPanel`) déclarent uniquement leur état via `setPanelState` sans piloter
    // directement les minuteries ni les sondes (`Network`, `Poller`, `Vpn`, `OpenConnect`). Liste par instance : plusieurs
    // barres ou une vue recréée ne s'écrasent pas, et aucune dépendance circulaire entre singletons.
    property var openPanels: []
    readonly property bool networkPanelOpen: openPanels.some(p => p.kind === "network")
    // Panneau réseau épinglé, pas un simple aperçu (Panel.qml, `pinned`) : vérification de connectivité et échecs montrés
    // sans notification. (Ouvert, aperçu au survol compris : recherche des réseaux Wi-Fi et détails nmcli.)
    readonly property bool networkPanelPinned: openPanels.some(p => p.kind === "network" && p.pinned)
    readonly property bool vpnPanelOpen: openPanels.some(p => p.kind === "vpn")
    readonly property bool monitorPanelOpen: openPanels.some(p => p.kind === "monitor")
    readonly property bool trafficPanelOpen: networkPanelOpen || monitorPanelOpen
    readonly property bool wifiDetailsPolling: networkPanelOpen && wifi !== null && wifiUsable
    readonly property bool wiredDetailsPolling: networkPanelOpen && wiredDevices.length > 0
    // Onglet affiché du panneau VPN ouvert (Poller, Vpn, OpenConnect) ; vide quand aucun panneau VPN n'est ouvert.
    readonly property string vpnTab: {
        for (let i = openPanels.length - 1; i >= 0; i--) {
            if (openPanels[i].kind === "vpn")
                return openPanels[i].tab;
        }
        return "";
    }
    property string vpnPicked: ""   // onglet choisi à la main, gardé d'une ouverture à l'autre, sur toutes les barres

    function setPanelState(kind: string, panel: QtObject, state: var): void {
        if (!panel)
            return;
        const others = openPanels.filter(p => p.panel !== panel);
        const open = Boolean(state?.open);
        if (!open) {
            if (others.length !== openPanels.length)
                openPanels = others;
            return;
        }
        const entry = {
            kind: kind,
            panel: panel,
            pinned: state?.pinned !== undefined ? Boolean(state.pinned) : panel.pinned === true,
            tab: typeof state?.tab === "string" ? state.tab : ""
        };
        const prev = openPanels.find(p => p.panel === panel);
        if (prev && prev.kind === entry.kind && prev.pinned === entry.pinned && prev.tab === entry.tab)
            return;
        openPanels = [...others, entry];
    }

    // Compatibilité avec l'ancien appel à 3 arguments.
    function setPanelOpen(kind: string, panel: QtObject, open: bool): void {
        setPanelState(kind, panel, { open: open, pinned: panel?.pinned === true });
    }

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

    property bool apAgain: false
    property bool linkAgain: false
    property string apIface: ""
    property string linkIface: ""

    function readAp(): void {
        const iface = wifi?.name ?? "";
        if (iface === "")
            return;
        if (apQuery.busy) {
            apAgain = true;
            return;
        }
        apIface = iface;
        apQuery.run(["-t", "-f", "IN-USE,FREQ,CHAN,BANDWIDTH,SIGNAL,SSID", "device", "wifi", "list", "ifname", iface, "--rescan", "no"]);
    }

    function readLink(): void {
        const iface = wifi?.name ?? "";
        if (iface === "")
            return;
        if (linkQuery.busy) {
            linkAgain = true;
            return;
        }
        linkIface = iface;
        linkQuery.run(["-t", "-g", "CAPABILITIES.SPEED,IP4.ADDRESS", "device", "show", iface]);
    }

    onWifiChanged: {
        apAgain = false;
        linkAgain = false;
        apQuery.cancel();
        linkQuery.cancel();
    }

    onWifiDetailsPollingChanged: {
        if (!wifiDetailsPolling) {
            apAgain = false;
            linkAgain = false;
            apQuery.cancel();
            linkQuery.cancel();
        }
    }

    Timer {
        id: wifiDetailsTimer
        running: root.wifiDetailsPolling
        triggeredOnStart: true
        interval: root.detailsInterval
        repeat: true
        onTriggered: {
            root.readAp();
            root.readLink();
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
            readAp();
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

    CliRunner {
        id: apQuery
        program: "nmcli"
        probe: false
        onFinished: {
            if (succeeded && root.wifi?.name === root.apIface) {
                const aps = {};
                for (const line of output.split("\n")) {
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
            if (root.apAgain) {
                root.apAgain = false;
                Qt.callLater(root.readAp);
            }
        }
    }

    CliRunner {
        id: linkQuery
        program: "nmcli"
        probe: false
        onFinished: {
            if (succeeded && root.wifi?.name === root.linkIface) {
                const lines = output.split("\n");
                const speed = lines[0] ?? "";
                root.wifiBitrate = /^\d/.test(speed) ? speed : "";
                root.wifiAddress = (lines[1] ?? "").split(" | ")[0].split("/")[0];
            }
            if (root.linkAgain) {
                root.linkAgain = false;
                Qt.callLater(root.readLink);
            }
        }
    }

    // --- Détails filaires (WiredCard.qml), lus avec `nmcli` toutes les 5 s panneau réseau ouvert, comme les détails de KDE et
    // de GNOME Settings, ainsi qu'au démarrage et à la connexion d'un câble (pont de la connexion principale). Un port de pont
    // (ton `eno2` dans `bridge0`) n'a pas d'adresse : elle est lue sur le pont (/sys/class/net/<port>/master). Par appareil : {
    // ipIface, bridge, product, ipv4, gateway, dns, domain, ipv6 }.
    property var wiredDetails: ({})

    Timer {
        id: wiredDetailsTimer
        running: root.wiredDetailsPolling
        triggeredOnStart: true
        interval: root.detailsInterval
        repeat: true
        onTriggered: root.readWired()
    }

    // Demandée pendant une lecture : refaite à sa fin (un câble qui vient de rejoindre son pont).
    property bool wiredAgain: false
    function readWired(): void {
        if (wiredQuery.busy) {
            wiredAgain = true;
            return;
        }
        if (wiredDevices.length === 0)
            return;
        wiredQuery.runCommand(["sh", "-c", wiredScript, "sh", ...wiredDevices.map(d => d.name)]);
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

    CliRunner {
        id: wiredQuery
        program: "sh"
        probe: false
        onFinished: {
            if (succeeded) {
                const details = {};
                for (const block of output.split("@@ ").slice(1)) {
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
            if (root.wiredAgain) {
                root.wiredAgain = false;
                Qt.callLater(root.readWired);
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
