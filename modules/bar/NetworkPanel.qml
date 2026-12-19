import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Networking as NM
import qs.config
import qs.services
import qs.modules.controls

// Panneau réseau (remplace le menu de nm-applet, ARCHITECTURE § 7.6 ; THEME.md § 3 « Panneau réseau » et « Module Wi-Fi ») :
// Ethernet puis Wi-Fi (ta demande du 2026-11-17 ; Tailscale et ZeroTier : panneau VPN). Une carte par câble (WiredCard.qml),
// dès qu'un port existe. Wi-Fi, si l'appareil a une carte Wi-Fi : interrupteur ; carte du réseau courant (WifiCard.qml :
// qualité du signal et détails, comme KDE) ; autres réseaux visibles avec force, bande et état (GNOME, Cinnamon) ; mot de passe
// demandé sous la liste pour un réseau protégé inconnu, redemandé en rouge s'il est refusé (réseau entreprise : identifiant
// aussi, méthode et domaine à la création) ; échec de connexion signalé ; édition des connexions. Graphe du trafic sur la carte
// de la connexion principale (Network.primary). Libellés en anglais, comme nm-applet et la locale du système.
// Quickshell.Networking importé sous `NM` : son type `Network` masquerait le service du même nom.
Panel {
    id: root

    title: "Network"

    // Réseau protégé inconnu en attente de mot de passe ; `passwordRefused` : le précédent a été refusé.
    property var passwordFor: null
    property bool passwordRefused: false
    // Réseau entreprise : identifiant demandé ; profil à créer (`newProfile`) : méthode (PEAP / TTLS) et domaine aussi.
    readonly property bool enterprise: passwordFor !== null && Network.isEnterprise(passwordFor.security)
    readonly property bool newProfile: enterprise && !passwordFor.known
    property string method: "peap"
    // TTLS (PAP) sans domaine vérifié livrerait le mot de passe en clair à un faux point d'accès : domaine exigé.
    readonly property bool domainRequired: newProfile && method === "ttls"
    // Champs requis remplis : bouton « Connect » actif, Entrée acceptée.
    readonly property bool formReady: password.text !== "" && (!enterprise || identity.text.trim() !== "")
        && (!domainRequired || domain.text.trim() !== "")
    // Texte tapé (ou identifiant repris : formulaire d'un échec, à laisser affiché), même si le focus a quitté le champ : pas de
    // fermeture automatique. (Pas pendant une connexion entreprise : le clavier resterait pris ; son échec est notifié, puis
    // montré à l'ouverture suivante.)
    holdOpen: [identity, password, domain].some(field => field.text !== "")
    // Tentative Wi-Fi simple en cours suivie par le service (survit à la fermeture/reconstruction du panneau).
    readonly property var pending: Network.wifiAttempt?.network ?? null
    property string failText: ""
    // En aperçu temporaire (non épinglé) : montre un résumé en lecture seule de l'échec en attente sans le consommer
    // ni ouvrir de champ de mot de passe (celui-ci attend l'épinglage).
    readonly property string displayedFailText: root.failText !== "" ? root.failText : (!root.pinned ? Network.pendingFailureSummary : "")

    readonly property var others: visible ? Network.wifiNetworks.filter(n => n !== Network.currentWifi) : []

    function syncPanelState(): void {
        Network.setPanelState("network", root, { open: visible, pinned: pinned });
    }

    // Fermé : le formulaire et le mot de passe en cours de saisie sont vidés ; les tentatives et échecs restent suivis
    // par le service et sont retrouvés à la réouverture (épinglée) du panneau.
    onVisibleChanged: {
        syncPanelState();
        if (!visible) {
            passwordFor = null;
            passwordRefused = false;
            password.text = "";
            failText = "";
        }
    }
    onPinnedChanged: {
        syncPanelState();
        showPendingFailure();
    }
    Component.onCompleted: {
        syncPanelState();
        if (pinned)
            showPendingFailure();
    }
    Component.onDestruction: {
        password.text = "";
        Network.setPanelState("network", root, { open: false, pinned: false });
    }

    function stateText(network): string {
        if (network.state === NM.ConnectionState.Connecting || Network.isConnectingWifi(network))
            return "Connecting…";
        if (network.state === NM.ConnectionState.Disconnecting)
            return "Disconnecting…";
        return "";
    }

    function rowSubtext(network): string {
        const ap = Network.wifiAccessPoints[network.name];
        return [
            root.stateText(network) || (network.known ? "Saved" : Network.isOpen(network.security) ? "Open" : ""),
            ap?.band ?? "",
            `${Math.round(network.signalStrength * 100)} %`
        ].filter(s => s).join(" · ");
    }

    function activate(network): void {
        // Réseau dont la connexion (simple ou entreprise) est déjà suivie par le service : un clic supplémentaire
        // l'abandonnerait ou rouvrirait son formulaire.
        if (network.connected || network.stateChanging || Network.isConnectingWifi(network))
            return;
        failText = "";
        if (passwordFor !== network) {   // demande de mot de passe d'un autre réseau : abandonnée
            passwordFor = null;
            passwordRefused = false;
        }
        if (!network.known && Network.needsEditor(network.security)) {
            failText = `${network.name} needs a certificate, LEAP or WEP setup: use Network settings…`;
            return;
        }
        if (!network.known && (Network.needsPsk(network.security) || Network.isEnterprise(network.security))) {
            passwordRefused = false;
            passwordFor = network;
            return;
        }
        if (Network.isEnterprise(network.security) && Network.passwordProfile(network) !== null) {
            passwordFor = null;   // formulaire d'un échec précédent de ce réseau : refermé
            Network.connectEnterprise(network);
            return;
        }
        passwordFor = null;   // formulaire d'un échec précédent de ce réseau enregistré : refermé
        passwordRefused = false;
        Network.connectWifi(network);
    }

    // « Connect » ou Entrée dans un champ du formulaire, une fois les champs requis remplis.
    function submit(): void {
        const network = passwordFor;
        if (!network || !formReady)
            return;
        const values = [identity.text.trim(), password.text, method, domain.text.trim()];
        const isEnterprise = enterprise;
        password.text = "";
        passwordFor = null;
        passwordRefused = false;
        failText = "";
        if (isEnterprise)
            Network.signInEnterprise(network, ...values);
        else
            Network.connectWifiWithPsk(network, values[1]);
    }

    // Échec suivi par le service (entreprise ou connexion Wi-Fi simple, même survenu panneau fermé ou reconstruit) :
    // consommé uniquement quand le panneau est épinglé ; un simple aperçu au survol ne consomme jamais l'échec.
    // Formulaire d'un autre réseau en cours : l'échec attend sa fermeture.
    function showPendingFailure(): void {
        if (!pinned)
            return;
        const signInWaiting = Network.signInFailure;
        if (signInWaiting && (passwordFor === null || passwordFor === signInWaiting.network)) {
            const failure = Network.takeSignInFailure();
            // Identifiant ou mot de passe tapé refusé : titre et champs en rouge ; autre échec (mot de passe enregistré refusé,
            // peut-être expiré, compris) : message.
            failText = failure.kind === "refused" ? "" : Network.failureText(failure);
            // Réseau disparu depuis (hors de portée) : message seul, plus de formulaire possible. Objet détruit : la référence
            // reste, mais ses propriétés sont indéfinies (vérifié sur banc).
            if (failure.network?.name !== failure.name) {
                failText = Network.failureText(failure);
                return;
            }
            passwordFor = failure.network;
            resetForm();   // même réseau déjà affiché : pas de passwordForChanged
            passwordRefused = failure.kind === "refused";
            identity.text = failure.identity;
            method = failure.method || "peap";
            domain.text = failure.domain;
            return;
        }
        const wifiWaiting = Network.wifiFailure;
        if (wifiWaiting && (passwordFor === null || passwordFor === wifiWaiting.network)) {
            const failure = Network.takeWifiFailure();
            if (failure.network?.name !== failure.name) {
                failText = Network.failureText(failure);
                return;
            }
            if (failure.promptPassword) {
                failText = failure.passwordRefused ? "" : Network.failureText(failure);
                passwordFor = failure.network;
                resetForm();
                passwordRefused = failure.passwordRefused;
            } else {
                failText = Network.failureText(failure);
            }
        }
    }

    // Réseau du formulaire connecté entre-temps (connexion automatique, autre outil) : formulaire et message dépassés.
    Connections {
        target: root.passwordFor
        ignoreUnknownSignals: true
        function onConnectedChanged() {
            if (root.passwordFor?.connected) {
                root.passwordFor = null;
                root.failText = "";
            }
        }
    }

    Connections {
        target: Network
        function onSignInFailureChanged() {
            root.showPendingFailure();
        }
        function onWifiFailureChanged() {
            root.showPendingFailure();
        }
    }

    // Autre réseau demandé : champs vidés (le texte tapé n'est pas pour lui), identifiant enregistré repris, focus au premier
    // champ à remplir une fois le formulaire affiché. Formulaire fermé : un échec qui attendait derrière lui s'affiche.
    onPasswordForChanged: {
        resetForm();
        if (passwordFor === null)
            Qt.callLater(showPendingFailure);
    }

    function resetForm(): void {
        identity.text = Network.savedIdentity(passwordFor);
        password.text = "";
        domain.text = "";
        method = "peap";
        if (passwordFor !== null)
            Qt.callLater(() => (identity.visible && identity.text === "" ? identity : password).focusInput());
    }

    // --- Ethernet : une carte par câble (construite seulement panneau affiché) ---
    Repeater {
        model: ScriptModel {
            values: root.visible ? Network.wiredDevices : []
        }

        WiredCard {
            required property var modelData
            device: modelData
        }
    }

    // --- Wi-Fi ---
    ColumnLayout {
        visible: Network.wifi !== null
        Layout.fillWidth: true
        spacing: Theme.panel.spacing

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.panel.spacing

            PanelSection {
                text: "Wi-Fi"
            }

            PanelSwitch {
                visible: Network.wifiHardwareEnabled
                checked: Network.wifiEnabled
                onToggled: checked => Network.setWifiEnabled(checked)
            }
        }

        // --- Avertissements (en `red`, comme les autres panneaux) ---
        PanelSection {
            visible: !Network.wifiHardwareEnabled
            text: "Wi-Fi is disabled by a hardware switch or airplane mode"
            color: Theme.panel.warning
            wrapMode: Text.Wrap
        }

        PanelSection {
            visible: root.displayedFailText !== ""
            text: root.displayedFailText
            color: Theme.panel.warning
            wrapMode: Text.Wrap
        }

        PanelSection {
            visible: Network.wifiHardwareEnabled && !Network.wifiEnabled
            text: "Wi-Fi is off"
        }

        // --- Réseau courant ---
        WifiCard {
            visible: root.visible && Network.wifiUsable && network !== null
            network: Network.currentWifi
            onPortalRequested: network => {
                root.close();   // libérer le clavier exclusif avant d'ouvrir le navigateur
                Network.openCaptivePortal(network);
            }
            onCancelled: {
                Network.abandonWifiAttemptFor(Network.currentWifi);   // annulation : pas un échec à signaler
                root.failText = "";
            }
        }

        // --- Autres réseaux ---
        PanelSection {
            visible: Network.wifiUsable
            text: Network.currentWifi ? (root.others.length === 0 ? "No other networks" : "Other networks")
                : root.others.length === 0 ? "Networks · searching…" : "Networks"
        }

        PanelList {
            visible: Network.wifiUsable && root.others.length > 0

            Repeater {
                model: ScriptModel {
                    values: root.others
                }

                PanelRow {
                    required property NM.WifiNetwork modelData

                    leading: WifiIcon {
                        size: Theme.panel.iconSize
                        color: Theme.panel.text
                        level: Network.wifiLevel(modelData.signalStrength)
                        secure: !Network.isOpen(modelData.security)
                        connecting: modelData.state === NM.ConnectionState.Connecting || Network.isConnectingWifi(modelData)
                    }
                    text: modelData.name
                    subtext: root.rowSubtext(modelData)
                    onClicked: root.activate(modelData)

                    PanelButton {
                        visible: modelData.known
                        text: "Forget"
                        onClicked: Network.forgetNetwork(modelData)
                    }
                }
            }
        }

        // Mot de passe d'un réseau protégé inconnu (ou refusé) ; réseau entreprise : identifiant, et à la création méthode et
        // domaine du serveur (facultatif : certificat vérifié s'il est rempli).
        PanelSection {
            readonly property string name: root.passwordFor?.name ?? ""

            visible: root.passwordFor !== null
            text: root.enterprise ? (root.passwordRefused ? `Wrong username or password for ${name}` : `Sign in to ${name}`)
                : root.passwordRefused ? `Wrong password for ${name}` : `Password for ${name}`
            color: root.passwordRefused ? Theme.panel.warning : Theme.panel.secondaryText
        }

        PanelTabs {
            visible: root.newProfile
            model: [{ key: "peap", text: "PEAP" }, { key: "ttls", text: "TTLS" }]
            current: root.method
            onPicked: key => root.method = key
        }

        PanelField {
            id: identity
            visible: root.enterprise
            error: root.passwordRefused
            placeholder: "Username"
            onAccepted: root.submit()
        }

        PanelField {
            id: password
            visible: root.passwordFor !== null
            password: true
            error: root.passwordRefused
            placeholder: "Password"
            onAccepted: root.submit()
        }

        PanelField {
            id: domain
            visible: root.newProfile
            placeholder: root.domainRequired ? "Server domain (required with TTLS)" : "Server domain (optional)"
            onAccepted: root.submit()
        }

        RowLayout {
            visible: root.passwordFor !== null
            Layout.fillWidth: true

            Item {
                Layout.fillWidth: true
            }

            PanelButton {
                text: "Connect"
                enabled: root.formReady
                onClicked: root.submit()
            }
        }
    }

    NetworkSettingsButton {
        panel: root
    }
}
