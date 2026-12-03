pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// OpenConnect (onglet Profiles du panneau VPN, ARCHITECTURE § 7.9), indépendant de NetworkManager. Profils dans un fichier privé, hors
// du dépôt et relu à chaud : ~/.config/qs-desktop.local/openconnect.json. Connexion en deux temps :
// 1. authentification sans droits : `openconnect --authenticate --non-inter --passwd-on-stdin` ; mot de passe par l'entrée
//    standard, autres champs du formulaire par le profil (ex. Duo « push ») ; sa sortie (cookie de session, adresse,
//    empreinte du certificat) est lue ligne à ligne et gardée en mémoire jusqu'à l'étape 2 seulement ;
// 2. tunnel : `pkexec openconnect-tunnel connect …` (outil root de scripts/openconnect-setup.sh, actions polkit à part pour
//    connexion et déconnexion), cookie par l'entrée standard ; OpenConnect passe en arrière-plan : le tunnel survit à un
//    rechargement du bureau.
// Ni mot de passe ni cookie sur disque ou en argument. État : présence de l'interface du tunnel (Network.interfaceNames, relue
// toutes les 2,5 s) ; serveur, adresse et début lus à son apparition et à l'ouverture de l'onglet. Un seul tunnel à la fois.
Singleton {
    id: root

    readonly property string iface: "openconnect0"
    readonly property string helper: "/usr/local/lib/qs-desktop/openconnect-tunnel"
    readonly property string profilesPath: `${Quickshell.env("HOME")}/.config/qs-desktop.local/openconnect.json`
    readonly property var protocols: ["anyconnect", "nc", "gp", "pulse", "f5", "fortinet", "array"]

    property bool available: false   // commande `openconnect` présente
    property bool ready: false       // outil root installé (sinon lecture seule)
    // Profils valides : { name, server, protocol, user, group, formEntries } (formEntries : « FORM:CHAMP=VALEUR »).
    property var profiles: []

    readonly property bool connected: available && new RegExp(`\\b${iface}\\b`).test(Network.interfaceNames)
    property string server: ""       // adresse du tunnel en cours (ligne de commande d'OpenConnect)
    property string address: ""      // IPv4 du tunnel
    property var since: null         // début (Date)
    readonly property var activeProfile: connected ? profiles.find(p => hostOf(p.server) === hostOf(server)) ?? null : null

    // Étape en cours : "auth" (mot de passe, MFA), "tunnel" (polkit, mise en place), "stop" (déconnexion) ou "".
    property string phase: ""
    property string workingProfile: ""   // nom du profil de la connexion ou de la déconnexion en cours
    property string error: ""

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
                formEntries: p?.formEntries ?? []
            };
            if (typeof profile.name !== "string" || profile.name === "" || typeof profile.server !== "string"
                    || !/^(https:\/\/)?[A-Za-z0-9.-]+(:[0-9]+)?(\/\S*)?$/.test(profile.server) || !protocols.includes(profile.protocol)
                    || typeof profile.user !== "string" || typeof profile.group !== "string" || !Array.isArray(profile.formEntries)
                    || !profile.formEntries.every(e => typeof e === "string" && /^[^:=\s]+:[^:=\s]+(=.*)?$/.test(e))
                    || valid.some(v => v.name === profile.name)) {
                console.warn(`OpenConnect: profil ignoré dans ${profilesPath} : ${JSON.stringify(p?.name ?? p)}`);
                continue;
            }
            valid.push(profile);
        }
        return valid;
    }

    // Connexion d'un profil avec ce mot de passe (gardé par le processus jusqu'à son démarrage, puis effacé).
    function connect(profile: var, password: string): void {
        if (!ready || phase !== "" || connected || password === "")
            return;
        error = "";
        workingProfile = profile.name;
        phase = "auth";
        session = ({});
        authErrors = [];
        auth.password = password;
        auth.command = ["timeout", "180", "openconnect", "--authenticate", "--non-inter", "--passwd-on-stdin",
            `--protocol=${profile.protocol}`, ...(profile.user ? [`--user=${profile.user}`] : []),
            ...(profile.group ? [`--authgroup=${profile.group}`] : []), ...profile.formEntries.map(e => `--form-entry=${e}`),
            "--", profile.server];
        auth.running = true;
    }

    // Abandon pendant l'authentification (attente d'une validation MFA) ; le tunnel, lui, se coupe par disconnect().
    function cancel(): void {
        if (phase !== "auth")
            return;
        phase = "";   // fin du processus ignorée (onExited)
        workingProfile = "";
        session = ({});
        auth.running = false;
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
        // Panneau fermé pendant l'attente (validation sur le téléphone) : l'échec ne doit pas passer inaperçu.
        if (!Network.vpnPanelOpen)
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
        command: ["sh", "-c", 'command -v openconnect >/dev/null; a=$?; [ -x "$1" ]; echo "$a $?"', "sh", root.helper]
        stdout: StdioCollector {
            onStreamFinished: {
                const [a, r] = text.trim().split(" ");
                root.available = a === "0";
                root.ready = root.available && r === "0";
            }
        }
    }

    Connections {
        target: Network
        function onVpnPanelOpenChanged() {
            if (Network.vpnPanelOpen) {
                root.probe();
                root.readStatus();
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

    // --- Étape 1 : authentification ---
    property var session: ({})       // sortie de --authenticate : COOKIE, CONNECT_URL, FINGERPRINT, RESOLVE…
    property var authErrors: []

    Process {
        id: auth
        property string password: ""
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
            if (root.phase !== "auth")
                return;
            if (code === 0 && root.session.COOKIE && root.session.CONNECT_URL && root.session.FINGERPRINT)
                root.startTunnel();
            else if (code === 124)
                root.fail("No answer from the server: sign-in request not approved in time?");
            else
                root.fail(root.failureText(root.authErrors, `openconnect: exit code ${code}`));
        }
    }

    // --- Étape 2 : tunnel (root) ---
    function startTunnel(): void {
        const profile = profiles.find(p => p.name === workingProfile);
        if (!profile) {
            fail("Profile removed during sign-in");
            return;
        }
        phase = "tunnel";
        tunnel.command = ["pkexec", helper, "connect", profile.protocol, session.CONNECT_URL, session.FINGERPRINT,
            ...(session.RESOLVE ? [session.RESOLVE] : [])];
        tunnel.cookie = session.COOKIE;
        session = ({});
        tunnel.running = true;
    }

    Process {
        id: tunnel
        property string cookie: ""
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
            }
        }
        stdout: StdioCollector {
            id: tunnelOut
        }
        stderr: StdioCollector {
            id: tunnelErr
        }
        onExited: code => {
            if (code === 0) {
                // Tunnel monté : l'interface apparaît à la relecture suivante de Network (2,5 s au plus).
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
        stderr: StdioCollector {
            id: stopErr
        }
        onExited: code => {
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
