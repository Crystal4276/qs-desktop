pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// OpenConnect (onglet VPN du panneau VPN, ARCHITECTURE § 7.9), indépendant de NetworkManager. Profils dans un fichier privé, hors
// du dépôt et relu à chaud : ~/.config/qs-desktop.local/openconnect.json. Connexion en deux temps :
// 1. authentification sans droits : `openconnect --authenticate --non-inter --passwd-on-stdin` ; mot de passe par l'entrée
//    standard, autres champs du formulaire par le profil (ex. Duo « push ») ; sa sortie (cookie de session, adresse) est lue
//    ligne à ligne et gardée en mémoire jusqu'à l'étape 2 seulement ;
// 2. tunnel : `pkexec openconnect-tunnel connect …` (outil root de scripts/openconnect-setup.sh ; polkit : session locale
//    active, sans mot de passe, ta demande du 2026-12-03 ; serveurs de la liste root, certificat vérifié par le système),
//    cookie par l'entrée standard ; OpenConnect passe en arrière-plan : le tunnel survit à un rechargement du bureau.
// Serveur absent de la liste root (profil ajouté depuis l'installation) : refusé avant le mot de passe.
// Mot de passe (ta demande du 2026-12-03) : demandé une fois, enregistré dans le trousseau (Secret Service, `secret-tool` ;
// gnome-keyring, déverrouillé à la connexion) quand le serveur l'accepte, relu aux connexions suivantes ; refusé (changé),
// redemandé avec la raison. Ni mot de passe ni cookie dans un fichier en clair ou en argument. État : présence de l'interface du tunnel (Network.interfaceNames, relue
// toutes les 2,5 s) ; serveur, adresse et début lus à son apparition et à l'ouverture de l'onglet. Un seul tunnel à la fois.
Singleton {
    id: root

    readonly property string iface: "openconnect0"
    readonly property string helper: "/usr/local/lib/qs-desktop/openconnect-tunnel"
    readonly property string profilesPath: `${Quickshell.env("HOME")}/.config/qs-desktop.local/openconnect.json`
    readonly property string allowedPath: "/etc/qs-desktop/openconnect-servers"   // scripts/openconnect-setup.sh
    readonly property var protocols: ["anyconnect", "nc", "gp", "pulse", "f5", "fortinet", "array"]

    property bool available: false   // commande `openconnect` présente
    property bool ready: false       // outil root installé (sinon lecture seule)
    property bool keyring: false     // `secret-tool` présent (sinon mot de passe demandé à chaque connexion)
    // Profils valides : { name, server, protocol, user, group, formEntries, gateways } (formEntries : « FORM:CHAMP=VALEUR » ;
    // gateways : hôtes des passerelles où le portail renvoie, autorisés avec le serveur par scripts/openconnect-setup.sh).
    property var profiles: []
    property var allowedHosts: []    // serveurs autorisés par l'outil root (liste écrite à l'installation)

    readonly property bool connected: available && new RegExp(`\\b${iface}\\b`).test(Network.interfaceNames)
    readonly property bool shown: Network.vpnPanelOpen && Network.vpnTab === "vpn"   // erreurs visibles dans la carte
    // Affiché dans l'onglet VPN (et bouton VPN) : un profil, un tunnel monté hors des profils, une connexion ou une erreur en
    // cours (profil retiré entre-temps) ; pas pour `openconnect` seul.
    readonly property bool present: available && (profiles.length > 0 || connected || phase !== "" || error !== "")
    property string server: ""       // adresse du tunnel en cours (ligne de commande d'OpenConnect)
    property string address: ""      // IPv4 du tunnel
    property var since: null         // début (Date)
    // Profil du tunnel : celui qui l'a lancé d'ici (deux profils sur un même hôte, passerelle qui redirige), sinon par l'hôte.
    readonly property var activeProfile: {
        if (!connected)
            return null;
        const launched = profiles.find(p => p.name === remembered.profile);
        if (launched && (server === "" || server === remembered.url))
            return launched;
        return profiles.find(p => hostOf(p.server) === hostOf(server)) ?? null;
    }

    // Étape en cours : "auth" (mot de passe, MFA), "tunnel" (polkit, mise en place), "stop" (déconnexion) ou "".
    property string phase: ""
    property string workingProfile: ""   // nom du profil de la connexion ou de la déconnexion en cours
    property bool cancelling: false      // annulation demandée : étape "auth" gardée jusqu'à la fin du processus (SIGTERM)
    property string error: ""
    // Mot de passe à demander dans la carte du profil : "" (premier), "changed" (celui du trousseau refusé), "wrong" (saisi refusé).
    property string askProfile: ""
    property string askReason: ""

    // Hôte d'une adresse (« https://vpn.example.org:443/groupe » → « vpn.example.org »).
    function hostOf(url: string): string {
        return url.replace(/^[a-z]+:\/\//i, "").split(/[\/:]/)[0].toLowerCase();
    }

    // Profils du fichier : liste JSON ; une entrée invalide est ignorée, avec un avertissement.
    function parseProfiles(text: string): var {
        let list;
        try {
            list = JSON.parse(text);
        } catch (e) {
            console.warn(`OpenConnect: ${profilesPath} invalide : ${e}`);
            return [];
        }
        if (!Array.isArray(list)) {
            console.warn(`OpenConnect: ${profilesPath} : liste de profils attendue`);
            return [];
        }
        const valid = [];
        for (const p of list) {
            const profile = {
                name: p?.name ?? "",
                server: p?.server ?? "",
                protocol: p?.protocol ?? "anyconnect",
                user: p?.user ?? "",
                group: p?.group ?? "",
                formEntries: p?.formEntries ?? [],
                gateways: p?.gateways ?? []
            };
            if (typeof profile.name !== "string" || profile.name === "" || typeof profile.server !== "string"
                    || !/^(https:\/\/)?[A-Za-z0-9.-]+(:[0-9]+)?(\/\S*)?$/.test(profile.server) || !protocols.includes(profile.protocol)
                    || typeof profile.user !== "string" || typeof profile.group !== "string" || !Array.isArray(profile.formEntries)
                    || !profile.formEntries.every(e => typeof e === "string" && /^[^:=\s]+:[^:=\s]+(=.*)?$/.test(e))
                    || !Array.isArray(profile.gateways) || !profile.gateways.every(g => typeof g === "string" && /^[A-Za-z0-9.-]+$/.test(g))
                    || valid.some(v => v.name === profile.name)) {
                console.warn(`OpenConnect: profil ignoré dans ${profilesPath} : ${JSON.stringify(p?.name ?? p)}`);
                continue;
            }
            valid.push(profile);
        }
        return valid;
    }

    // Serveur hors de la liste root : erreur, aucune connexion (ni mot de passe ni MFA pour rien).
    // Passerelles du profil comprises (sinon refusées seulement après la MFA).
    function allowed(profile: var): bool {
        const missing = [profile.server, ...profile.gateways].map(hostOf).find(h => !allowedHosts.includes(h));
        if (missing === undefined)
            return true;
        error = `${missing} is not allowed yet: run scripts/openconnect-setup.sh install once (admin password)`;
        return false;
    }

    // Interrupteur : mot de passe du trousseau, sinon demandé dans la carte (askProfile).
    function start(profile: var): void {
        if (!ready || phase !== "" || connected)
            return;
        error = "";
        if (!allowed(profile))
            return;
        const refused = remembered.refused.includes(secretKey(profile));
        if (!keyring || refused) {
            ask(profile.name, refused ? "changed" : "");
            return;
        }
        dismissAsk();   // formulaire d'un autre profil : sa saisie serait ignorée
        workingProfile = profile.name;
        phase = "auth";
        lookup.command = ["secret-tool", "lookup", ...secretAttributes(profile)];
        lookup.running = true;
    }

    // Entrée du trousseau : par serveur et utilisateur (un profil renommé garde son mot de passe).
    function secretAttributes(profile: var): var {
        return ["service", "qs-desktop-openconnect", "server", hostOf(profile.server), "user", profile.user];
    }

    // Même entrée du trousseau ; mot de passe enregistré refusé : plus relu (un ancien renvoyé à chaque essai peut verrouiller
    // le compte) avant qu'un nouveau soit accepté, aussi après un rechargement et pour un autre profil du même compte.
    function secretKey(profile: var): string {
        return `${hostOf(profile.server)} ${profile.user}`;
    }

    function setRefused(key: string, refused: bool): void {
        if (remembered.refused.includes(key) !== refused)
            remembered.refused = refused ? [...remembered.refused, key] : remembered.refused.filter(k => k !== key);
    }

    function ask(name: string, reason: string): void {
        askProfile = name;
        askReason = reason;
    }

    function dismissAsk(): void {
        ask("", "");
    }

    // Connexion avec un mot de passe saisi : enregistré dans le trousseau si le serveur l'accepte. Formulaire refermé
    // (champ vidé, modules/bar/OpenConnectView.qml) seulement si la connexion part.
    function connect(profile: var, password: string): void {
        if (!ready || phase !== "" || connected || password === "")
            return;
        error = "";
        if (!allowed(profile))
            return;
        dismissAsk();
        workingProfile = profile.name;
        phase = "auth";
        authenticate(profile, password, false);
    }

    // Mot de passe gardé par le processus jusqu'à son démarrage ; saisi, gardé aussi jusqu'à la réponse (trousseau).
    function authenticate(profile: var, password: string, saved: bool): void {
        session = ({});
        authErrors = [];
        auth.saved = saved;
        auth.toStore = saved || !keyring ? "" : password;
        auth.password = password;
        auth.command = ["timeout", "180", "openconnect", "--authenticate", "--non-inter", "--passwd-on-stdin",
            `--protocol=${profile.protocol}`, ...(profile.user ? [`--user=${profile.user}`] : []),
            ...(profile.group ? [`--authgroup=${profile.group}`] : []), ...profile.formEntries.map(e => `--form-entry=${e}`),
            "--", profile.server];
        auth.running = true;
    }

    // Abandon pendant l'authentification (trousseau verrouillé, attente d'une validation MFA) ; le tunnel, lui, se coupe par
    // disconnect(). Étape gardée jusqu'à la fin du processus (`running` reste vrai jusque-là) : aucune connexion ne part avant,
    // et sa réponse (mot de passe, cookie) n'est jamais reprise par un autre profil.
    function cancel(): void {
        if (phase !== "auth")
            return;
        cancelling = true;
        session = ({});
        lookup.running = false;
        auth.running = false;
    }

    // Commande qui ne démarre pas (programme retiré) : Quickshell n'émet pas `exited`, seulement `running` faux
    // (services/CliRunner.qml) ; sans ce rattrapage, l'étape resterait en cours jusqu'au rechargement.
    function startFailed(program: string): void {
        cancelling = false;
        if (phase === "stop") {   // déconnexion : pas d'échec de connexion annoncé
            error = `${program}: could not start`;
            phase = "";
            workingProfile = "";
        } else {
            fail(`${program}: could not start`);
        }
    }

    // Fin du processus d'une connexion annulée : vrai si c'était le cas.
    function cancelled(): bool {
        if (!cancelling)
            return false;
        cancelling = false;
        session = ({});
        phase = "";
        workingProfile = "";
        return true;
    }

    function disconnect(): void {
        if (!ready || phase !== "" || !connected)
            return;
        error = "";
        workingProfile = activeProfile?.name ?? "";
        phase = "stop";
        stopper.running = true;
    }

    function fail(message: string): void {
        error = message;
        session = ({});
        phase = "";
        // Onglet VPN pas affiché pendant l'attente (validation sur le téléphone) : l'échec ne doit pas passer inaperçu.
        if (!root.shown)
            Quickshell.execDetached(["notify-send", "--app-name=VPN", "--icon=network-vpn", `${workingProfile}: connection failed`, message]);
        workingProfile = "";
    }

    // Message d'une sortie d'OpenConnect : la ligne qui dit l'échec, sinon la dernière (bannière du serveur ignorée).
    function failureText(lines: var, fallback: string): string {
        const clean = lines.map(l => l.trim()).filter(l => l !== "");
        return clean.filter(l => /login failed|denied|reject|incorrect|invalid|expired|timed out|refused|unable|cannot|could not|not found|error/i.test(l)).pop()
            ?? clean.pop() ?? fallback;
    }

    // --- Présence de la commande et de l'outil root : au démarrage et à chaque ouverture du panneau (après une installation). ---
    function probe(): void {
        prober.running = true;
    }

    Process {
        id: prober
        running: true
        command: ["sh", "-c", 'command -v openconnect >/dev/null; a=$?; [ -x "$1" ]; r=$?; command -v secret-tool >/dev/null; echo "$a $r $?"', "sh", root.helper]
        stdout: StdioCollector {
            onStreamFinished: {
                const [a, r, k] = text.trim().split(" ");
                root.available = a === "0";
                root.ready = root.available && r === "0";
                root.keyring = k === "0";
            }
        }
    }

    Connections {
        target: Network
        function onVpnPanelOpenChanged() {
            if (Network.vpnPanelOpen) {
                root.probe();
                root.readStatus();
                allowedFile.reload();   // liste créée depuis le démarrage dans un dossier absent : non surveillée
            } else if (root.phase === "") {
                root.error = "";
            }
        }
    }

    // --- Profils ---
    FileView {
        path: root.profilesPath
        printErrors: false   // pas de fichier : aucun profil
        watchChanges: true
        onFileChanged: reload()
        onLoaded: root.profiles = root.parseProfiles(text())
        onLoadFailed: root.profiles = []
    }

    FileView {
        id: allowedFile
        path: root.allowedPath
        printErrors: false   // outil root pas installé : aucun serveur
        watchChanges: true
        onFileChanged: reload()
        onLoaded: root.allowedHosts = text().split("\n").filter(h => h !== "")
        onLoadFailed: root.allowedHosts = []
    }

    // --- Trousseau : lecture (sortie brute, sans fin de ligne : SplitParser sans séparateur, rien de retenu) et enregistrement ---
    Process {
        id: lookup
        property string found: ""
        property bool ended: false   // `exited` reçu (sinon : commande pas démarrée)
        function settle(): void {
            if (!ended)
                root.startFailed("secret-tool");
            ended = false;
        }
        onRunningChanged: if (!running) Qt.callLater(settle)
        stdout: SplitParser {
            splitMarker: ""
            onRead: data => lookup.found += data
        }
        onExited: code => {
            ended = true;
            const password = found;
            found = "";
            if (root.cancelled())
                return;
            const profile = root.profiles.find(p => p.name === root.workingProfile);
            if (profile && code === 0 && password !== "") {
                root.authenticate(profile, password, true);
                return;
            }
            root.phase = "";
            root.workingProfile = "";
            if (profile)
                root.ask(profile.name, "");
        }
    }

    Process {
        id: storer
        property string secret: ""
        property string key: ""   // entrée du trousseau (secretKey)
        stdinEnabled: true
        onStarted: {
            write(secret);   // sans fin de ligne : secret-tool la garderait
            secret = "";
            stdinEnabled = false;
        }
        onRunningChanged: {
            if (!running) {
                secret = "";
                stdinEnabled = true;
            }
        }
        // Enregistré : le refus de l'ancien est oublié ; sinon (trousseau verrouillé, fenêtre fermée) gardé, l'ancien restant
        // dans le trousseau.
        onExited: code => {
            if (code === 0)
                root.setRefused(key, false);
            else
                console.warn(`OpenConnect: mot de passe non enregistré dans le trousseau (secret-tool : code ${code})`);
        }
    }

    function store(profile: var, password: string): void {
        if (storer.running)
            return;
        storer.secret = password;
        storer.key = secretKey(profile);
        storer.command = ["secret-tool", "store", `--label=VPN ${profile.name} (QS Desktop)`, ...secretAttributes(profile)];
        storer.running = true;
    }

    // État local, gardé au rechargement : dernier tunnel lancé d'ici (profil, adresse de sa ligne de commande) ; entrées du
    // trousseau dont le mot de passe a été refusé (secretKey).
    FileView {
        path: Quickshell.statePath("openconnect.json")
        printErrors: false   // pas encore de tunnel lancé
        onAdapterUpdated: writeAdapter()

        JsonAdapter {
            id: remembered
            property string profile: ""
            property string url: ""
            property list<string> refused: []
        }
    }

    // --- Étape 1 : authentification ---
    property var session: ({})       // sortie de --authenticate : COOKIE, CONNECT_URL, RESOLVE…
    property var authErrors: []

    Process {
        id: auth
        property string password: ""
        property string toStore: ""   // mot de passe saisi, enregistré si le serveur l'accepte
        property bool saved: false    // mot de passe venu du trousseau
        property bool ended: false
        function settle(): void {
            if (!ended)
                root.startFailed("openconnect");
            ended = false;
        }
        stdinEnabled: true
        onStarted: {
            write(password + "\n");
            password = "";
            stdinEnabled = false;   // fin du mot de passe : stdin fermé
        }
        onRunningChanged: {
            if (!running) {
                password = "";
                stdinEnabled = true;
                Qt.callLater(settle);
            }
        }
        // VARIABLE='valeur' (guillemets du shell : ' écrit '\'').
        stdout: SplitParser {
            onRead: line => {
                const m = line.match(/^([A-Z_]+)='(.*)'$/);
                if (m)
                    root.session[m[1]] = m[2].replace(/'\\''/g, "'");
            }
        }
        stderr: SplitParser {
            onRead: line => root.authErrors = [...root.authErrors.slice(-30), line]
        }
        onExited: code => {
            ended = true;
            const typed = toStore;
            toStore = "";
            if (root.cancelled())
                return;
            const profile = root.profiles.find(p => p.name === root.workingProfile);
            if (code === 0 && root.session.COOKIE && root.session.CONNECT_URL) {
                if (typed !== "" && profile)
                    root.store(profile, typed);   // refus oublié une fois le nouveau enregistré (storer)
                root.startTunnel();
                return;
            }
            if (code === 124) {
                root.fail("No answer from the server: sign-in request not approved in time?");
                return;
            }
            const message = root.failureText(root.authErrors, `openconnect: exit code ${code}`);
            if (!profile || !/login failed|password|credential/i.test(message)) {
                root.fail(message);
                return;
            }
            // Mot de passe refusé : redemandé dans la carte, avec la raison ; le trousseau garde l'ancien jusqu'à ce qu'un
            // nouveau soit accepté (une validation MFA refusée ressemble à un mot de passe refusé chez certains serveurs).
            root.session = ({});
            root.phase = "";
            root.workingProfile = "";
            root.ask(profile.name, saved ? "changed" : "wrong");
            if (saved)
                root.setRefused(root.secretKey(profile), true);
            if (!root.shown)
                Quickshell.execDetached(["notify-send", "--app-name=VPN", "--icon=network-vpn", `${profile.name}: password refused`,
                    saved ? "It may have changed: enter the new one in the VPN panel." : "Enter it again in the VPN panel."]);
        }
    }

    // --- Étape 2 : tunnel (root) ---
    function startTunnel(): void {
        const profile = profiles.find(p => p.name === workingProfile);
        if (!profile) {
            fail("Profile removed during sign-in");
            return;
        }
        // Passerelle où le portail a renvoyé : refusée par l'outil root si absente de la liste ; dit ici, avant pkexec.
        const gateway = hostOf(session.CONNECT_URL);
        if (!allowedHosts.includes(gateway)) {
            fail(`Gateway ${gateway} is not allowed: add it to "gateways" in the profile, then run scripts/openconnect-setup.sh install once`);
            return;
        }
        phase = "tunnel";
        remembered.profile = profile.name;
        remembered.url = session.CONNECT_URL;
        tunnel.command = ["pkexec", helper, "connect", profile.protocol, session.CONNECT_URL,
            ...(session.RESOLVE ? [session.RESOLVE] : [])];
        tunnel.cookie = session.COOKIE;
        session = ({});
        tunnel.running = true;
    }

    Process {
        id: tunnel
        property string cookie: ""
        property bool ended: false
        function settle(): void {
            if (!ended)
                root.startFailed("pkexec");
            ended = false;
        }
        stdinEnabled: true
        onStarted: {
            write(cookie + "\n");
            cookie = "";
            stdinEnabled = false;
        }
        onRunningChanged: {
            if (!running) {
                cookie = "";
                stdinEnabled = true;
                Qt.callLater(settle);
            }
        }
        stdout: StdioCollector {
            id: tunnelOut
        }
        stderr: StdioCollector {
            id: tunnelErr
        }
        onExited: code => {
            ended = true;
            if (code === 0) {
                // Tunnel monté : l'interface apparaît à la relecture suivante de Network (2,5 s au plus), si elle n'est pas
                // déjà vue (connexion finie : rien à attendre, le délai ferait échouer une connexion suivante).
                if (root.phase === "tunnel")
                    tunnelWait.restart();
                root.readStatus();
            } else {
                root.fail(code === 126 ? "Authorization cancelled" : code === 127 ? "Not authorized to start the tunnel"
                    : root.failureText((tunnelOut.text + "\n" + tunnelErr.text).split("\n"), `openconnect: exit code ${code}`));
            }
        }
    }

    // Tunnel monté mais interface pas encore vue ; au-delà de 10 s, le tunnel est tombé aussitôt.
    Timer {
        id: tunnelWait
        interval: 10000
        onTriggered: if (root.phase === "tunnel") root.fail("The tunnel stopped right after starting (see journalctl -t openconnect)")
    }

    onConnectedChanged: {
        if (connected && phase === "tunnel" || !connected && phase === "stop") {
            tunnelWait.stop();
            phase = "";
            workingProfile = "";
        }
        if (connected)
            readStatus();
        else {
            server = "";
            address = "";
            since = null;
        }
    }

    // --- Déconnexion (sans mot de passe : action polkit de la session active) ---
    Process {
        id: stopper
        command: ["pkexec", root.helper, "disconnect"]
        property bool ended: false
        function settle(): void {
            if (!ended)
                root.startFailed("pkexec");
            ended = false;
        }
        onRunningChanged: if (!running) Qt.callLater(settle)
        stderr: StdioCollector {
            id: stopErr
        }
        onExited: code => {
            ended = true;
            if (code !== 0) {
                root.error = stopErr.text.trim().split("\n").pop() || `openconnect-tunnel: exit code ${code}`;
                root.phase = "";
                root.workingProfile = "";
            } else if (!root.connected) {
                root.phase = "";
                root.workingProfile = "";
            }
            // Sinon : l'interface disparaît à la relecture suivante (onConnectedChanged).
        }
    }

    // --- État du tunnel : adresse IPv4, début (fichier PID) et serveur (ligne de commande d'OpenConnect) ---
    function readStatus(): void {
        if (connected)
            statusQuery.running = true;
    }

    Process {
        id: statusQuery
        command: ["sh", "-c", 'ip -o -4 addr show dev "$1"; p=$(cat /run/qs-openconnect/pid) && stat -c "since %Y" /run/qs-openconnect/pid && tr "\\0" "\\n" < "/proc/$p/cmdline"', "sh", root.iface]
        stdout: StdioCollector {
            onStreamFinished: {
                const lines = text.split("\n");
                root.address = text.match(/inet ([0-9.]+)\//)?.[1] ?? "";
                const since = lines.find(l => l.startsWith("since "));
                root.since = since ? new Date(Number(since.slice(6)) * 1000) : null;
                root.server = lines.find(l => l.startsWith("https://")) ?? "";
            }
        }
    }
}
