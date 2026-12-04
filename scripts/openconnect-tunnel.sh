#!/usr/bin/env bash
# Tunnel OpenConnect du panneau VPN (ARCHITECTURE § 7.9). Copié en root par scripts/openconnect-setup.sh dans
# /usr/local/lib/qs-desktop/openconnect-tunnel, lancé par pkexec (actions org.qs-desktop.openconnect.*) ; jamais depuis le dépôt.
#
#   connect PROTOCOLE URL [HÔTE:IP]   cookie de session lu sur l'entrée standard (jamais en argument ni sur disque), tunnel
#                                     `openconnect0` en arrière-plan ; sortie : messages d'OpenConnect jusqu'au tunnel monté
#                                     (ensuite : journal système) ; tunnel monté : ZeroTier relancé s'il tourne
#   disconnect                        fin de session propre (SIGINT : déconnexion, vpnc-script remet routes et DNS)
#
# L'authentification (mot de passe, MFA) se fait avant, sans droits : `openconnect --authenticate` dans Quickshell.
# Polkit autorise la session locale active sans mot de passe, donc tout programme de la session : arguments vérifiés un par
# un, serveur limité à la liste root de scripts/openconnect-setup.sh (serveurs des profils), certificat vérifié par les
# autorités du système (pas d'empreinte venue de l'appelant : un faux serveur derrière HÔTE:IP serait accepté).
set -euo pipefail
PATH=/usr/local/sbin:/usr/local/bin:/usr/bin
run=/run/qs-openconnect
iface=openconnect0
allowed=/etc/qs-desktop/openconnect-servers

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
        [[ $# -eq 3 || $# -eq 4 ]] || fail 'Usage: openconnect-tunnel connect PROTOCOL URL [HOST:IP]' 2
        protocol=$2 url=$3 resolve=${4:-}
        # Motifs en variables : non cités dans [[ =~ ]], ils restent des expressions rationnelles.
        re_protocol='^(anyconnect|nc|gp|pulse|f5|fortinet|array)$'
        re_url='^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~%/?=&+:@,-]*)?$'
        re_resolve='^[A-Za-z0-9.-]+:[0-9A-Fa-f.:]+$'
        [[ $protocol =~ $re_protocol ]] || fail "Unsupported protocol: $protocol" 2
        [[ $url =~ $re_url ]] || fail 'Invalid server address' 2
        [[ -z $resolve || $resolve =~ $re_resolve ]] || fail 'Invalid host resolution' 2
        host=${url#https://}; host=${host%%[:/]*}; host=${host,,}
        name=${resolve%%:*}
        [[ -z $resolve || ${name,,} == "$host" ]] || fail 'Host resolution for another server' 2
        grep -qxF -- "$host" "$allowed" 2>/dev/null \
            || fail "Server not allowed: $host (add its profile, then run scripts/openconnect-setup.sh install once)" 5
        if tunnel_pid >/dev/null || [[ -e /sys/class/net/$iface ]]; then fail 'Already connected: disconnect first' 3; fi
        install -d -m 755 "$run"
        rm -f "$run/pid"
        # Sortie dans un fichier effacé aussitôt : le tunnel en arrière-plan garde son descripteur sans écrire dans le tube de
        # Quickshell (un tube fermé, au rechargement du bureau, le tuerait sans remettre routes et DNS).
        log=$(mktemp "$run/connect.XXXXXX")
        trap 'rm -f "$log"' EXIT   # aussi si `cat` meurt sur un tube fermé (set -e)
        rc=0
        timeout 120 openconnect --protocol="$protocol" --cookie-on-stdin ${resolve:+--resolve="$resolve"} \
            --interface="$iface" --background --syslog --pid-file="$run/pid" --non-inter -- "$url" > "$log" 2>&1 || rc=$?
        (( rc != 126 && rc != 127 )) || rc=1   # openconnect introuvable (timeout) : pas les codes d'un refus de pkexec
        cat "$log"
        # Tunnel monté : ZeroTier, s'il tourne, relancé pour retenter une liaison directe par le VPN ; seul, il reste sur son
        # relais (177 ms au lieu de 2 ms, 2026-12-04). Sans attendre ; ZeroTier coupé environ deux secondes.
        (( rc != 0 )) || systemctl --no-block try-restart zerotier-one.service || true
        exit "$rc"
        ;;
    disconnect)
        [[ $# -eq 1 ]] || fail 'Usage: openconnect-tunnel disconnect' 2
        if ! pid=$(tunnel_pid); then
            # Interface présente sans tunnel reconnu (lancé ailleurs) : échec visible, fichier PID gardé.
            [[ -e /sys/class/net/$iface ]] && fail 'Tunnel not started from the panel: stop it where it was started' 4
            rm -f "$run/pid"; echo 'Not connected'; exit 0
        fi
        kill -INT "$pid" 2>/dev/null || true   # tombé entre-temps : la boucle suivante le constate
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
        fail 'Usage: openconnect-tunnel {connect PROTOCOL URL [HOST:IP] | disconnect}' 2
        ;;
esac
