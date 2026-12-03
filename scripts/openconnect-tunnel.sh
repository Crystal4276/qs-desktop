#!/usr/bin/env bash
# Tunnel OpenConnect du panneau VPN (ARCHITECTURE § 7.9). Copié en root par scripts/openconnect-setup.sh dans
# /usr/local/lib/qs-desktop/openconnect-tunnel, lancé par pkexec (actions org.qs-desktop.openconnect.*) ; jamais depuis le dépôt.
#
#   connect PROTOCOLE URL EMPREINTE [HÔTE:IP]   cookie de session lu sur l'entrée standard (jamais en argument ni sur disque),
#                                               tunnel `openconnect0` en arrière-plan ; sortie : messages d'OpenConnect jusqu'au
#                                               tunnel monté (ensuite : journal système)
#   disconnect                                  fin de session propre (SIGINT : déconnexion, vpnc-script remet routes et DNS)
#
# L'authentification (mot de passe, MFA) se fait avant, sans droits : `openconnect --authenticate` dans Quickshell.
# Arguments vérifiés un par un : polkit autorise la session locale active sans mot de passe (pkexec ne vérifie rien).
set -euo pipefail
PATH=/usr/local/sbin:/usr/local/bin:/usr/bin
run=/run/qs-openconnect
iface=openconnect0

fail() { echo "$1" >&2; exit "${2:-1}"; }

# PID du tunnel lancé par cet outil, s'il tourne encore (fichier écrit par OpenConnect à sa mise en arrière-plan).
tunnel_pid() {
    local pid exe
    pid=$(cat "$run/pid" 2>/dev/null) || return 1
    [[ $pid =~ ^[0-9]+$ ]] || return 1
    exe=$(readlink "/proc/$pid/exe" 2>/dev/null) || return 1
    [[ ${exe% (deleted)} == "$(command -v openconnect)" ]] || return 1   # « (deleted) » : paquet mis à jour, tunnel en cours
    tr '\0' '\n' < "/proc/$pid/cmdline" | grep -qx -- "--pid-file=$run/pid" || return 1
    echo "$pid"
}

case "${1:-}" in
    connect)
        [[ $# -eq 4 || $# -eq 5 ]] || fail 'Usage: openconnect-tunnel connect PROTOCOL URL FINGERPRINT [HOST:IP]' 2
        protocol=$2 url=$3 cert=$4 resolve=${5:-}
        # Motifs en variables : non cités dans [[ =~ ]], ils restent des expressions rationnelles.
        re_protocol='^(anyconnect|nc|gp|pulse|f5|fortinet|array)$'
        re_url='^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~%/?=&+:@,-]*)?$'
        re_cert='^(pin-sha256:[A-Za-z0-9+/]{43}=|sha1:[0-9a-f]{40}|sha256:[0-9a-f]{64})$'
        re_resolve='^[A-Za-z0-9.-]+:[0-9A-Fa-f.:]+$'
        [[ $protocol =~ $re_protocol ]] || fail "Unsupported protocol: $protocol" 2
        [[ $url =~ $re_url ]] || fail 'Invalid server address' 2
        [[ $cert =~ $re_cert ]] || fail 'Invalid server certificate fingerprint' 2
        [[ -z $resolve || $resolve =~ $re_resolve ]] || fail 'Invalid host resolution' 2
        if tunnel_pid >/dev/null || [[ -e /sys/class/net/$iface ]]; then fail 'Already connected: disconnect first' 3; fi
        install -d -m 755 "$run"
        rm -f "$run/pid"
        # Sortie dans un fichier effacé aussitôt : le tunnel en arrière-plan garde son descripteur sans écrire dans le tube de
        # Quickshell (un tube fermé, au rechargement du bureau, le tuerait sans remettre routes et DNS).
        log=$(mktemp "$run/connect.XXXXXX")
        trap 'rm -f "$log"' EXIT   # aussi si `cat` meurt sur un tube fermé (set -e)
        rc=0
        timeout 120 openconnect --protocol="$protocol" --cookie-on-stdin --servercert="$cert" ${resolve:+--resolve="$resolve"} \
            --interface="$iface" --background --syslog --pid-file="$run/pid" --non-inter -- "$url" > "$log" 2>&1 || rc=$?
        cat "$log"
        exit "$rc"
        ;;
    disconnect)
        [[ $# -eq 1 ]] || fail 'Usage: openconnect-tunnel disconnect' 2
        if ! pid=$(tunnel_pid); then
            # Interface présente sans tunnel reconnu (lancé ailleurs) : échec visible, fichier PID gardé.
            [[ -e /sys/class/net/$iface ]] && fail 'Tunnel not started from the panel: stop it where it was started' 4
            rm -f "$run/pid"; echo 'Not connected'; exit 0
        fi
        kill -INT "$pid"
        # Fin de session et vpnc-script : quelques secondes au plus ; au-delà, SIGTERM (même nettoyage, sans attendre le serveur).
        for _ in $(seq 50); do kill -0 "$pid" 2>/dev/null || break; sleep 0.2; done
        if kill -0 "$pid" 2>/dev/null; then
            kill -TERM "$pid"
            for _ in $(seq 25); do kill -0 "$pid" 2>/dev/null || break; sleep 0.2; done
        fi
        kill -0 "$pid" 2>/dev/null && fail 'OpenConnect did not stop'
        rm -f "$run/pid"
        ;;
    *)
        fail 'Usage: openconnect-tunnel {connect PROTOCOL URL FINGERPRINT [HOST:IP] | disconnect}' 2
        ;;
esac
