#!/usr/bin/env bash
# Tunnel OpenConnect du panneau VPN (ARCHITECTURE § 7.9) : outil root et actions polkit, copiés hors du dépôt (un fichier que
# ton compte peut modifier ne doit jamais être lancé en root), et liste root des serveurs autorisés sans mot de passe : hôtes
# des profils (~/.config/qs-desktop.local/openconnect.json du compte qui lance l'installation par sudo ou pkexec, ou
# --profiles FICHIER), à relancer après l'ajout d'un profil. Ni connexion, ni NetworkManager.
# Idempotent. --root DIR installe dans une arborescence de préparation, sans sudo.
set -euo pipefail
repo="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
dry=false
root=""
profiles=""
usage() { echo 'Usage : openconnect-setup.sh [--dry-run] [--root DIR] [--profiles FICHIER] {install|uninstall}' >&2; exit 2; }
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) dry=true; shift ;;
        --root) [[ $# -ge 2 && -n $2 && $2 != / ]] || usage; root=$(realpath -m "$2"); [[ $root != / ]] || usage; shift 2 ;;
        --profiles) [[ $# -ge 2 && -n $2 ]] || usage; profiles=$2; shift 2 ;;
        *) break ;;
    esac
done
[[ $# -eq 1 && ( $1 == install || $1 == uninstall ) ]] || usage
helper="$root/usr/local/lib/qs-desktop/openconnect-tunnel"
policy="$root/usr/share/polkit-1/actions/org.qs-desktop.openconnect.policy"
servers="$root/etc/qs-desktop/openconnect-servers"
run() {
    printf '+'; printf ' %q' "$@"; printf '\n'
    if ! "$dry"; then
        if [[ -n $root || $EUID -eq 0 ]]; then "$@"; else sudo -- "$@"; fi
    fi
}
# Copie seulement si différente (relancé, rien à refaire).
place() {    # source cible mode
    if [[ -f $2 && ! -L $2 ]] && cmp -s "$1" "$2"; then echo "= ${2#"$root"} à jour"; return; fi
    [[ ! -L $2 ]] || { echo "Lien symbolique sur ${2#"$root"} : vérifier avant installation." >&2; exit 1; }
    # root:root, sauf en arborescence de préparation (test sans droits).
    if [[ -n $root ]]; then run install -D -m "$3" "$1" "$2"; else run install -D -o root -g root -m "$3" "$1" "$2"; fi
}
case "$1" in
    install)
        [[ -n $root ]] || command -v openconnect >/dev/null || { echo 'openconnect est requis (deps/optional.txt).' >&2; exit 1; }
        place "$repo/scripts/openconnect-tunnel.sh" "$helper" 755
        place "$repo/dotfiles/polkit/org.qs-desktop.openconnect.policy" "$policy" 644
        command -v jq >/dev/null || { echo 'jq est requis (deps/arch-pacman.txt).' >&2; exit 1; }
        if [[ -z $profiles ]]; then
            home=$(getent passwd "${PKEXEC_UID:-${SUDO_UID:-$(id -u)}}" | cut -d: -f6)
            profiles="$home/.config/qs-desktop.local/openconnect.json"
        fi
        # Hôtes comme OpenConnect.hostOf (services/OpenConnect.qml) ; nom invalide ignoré.
        list=$(mktemp)
        trap 'rm -f "$list"' EXIT
        { [[ ! -f $profiles ]] || jq -r '.[]? | .server? | strings' "$profiles" 2>/dev/null \
              || echo "Profils illisibles ($profiles) : aucun serveur autorisé." >&2; } \
            | sed -E 's#^[A-Za-z]+://##; s#[/:].*##' | tr 'A-Z' 'a-z' | { grep -xE '[a-z0-9.-]+' || true; } | sort -u >"$list"
        echo "Serveurs autorisés sans mot de passe : $(paste -sd' ' "$list" | sed 's/^$/aucun/')"
        place "$list" "$servers" 644
        ;;
    uninstall)
        # Tunnel encore ouvert : fermé proprement (routes et DNS remis) avant le retrait de l'outil.
        if [[ -z $root && -x $helper && -e /run/qs-openconnect/pid ]]; then run "$helper" disconnect; fi
        if [[ -e $helper || -e $policy || -e $servers ]]; then
            run rm -f "$helper" "$policy" "$servers"
            [[ ! -d ${servers%/*} ]] || run rmdir --ignore-fail-on-non-empty "${servers%/*}"
        else
            echo '= rien à retirer'
        fi
        ;;
esac
