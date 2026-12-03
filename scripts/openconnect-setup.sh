#!/usr/bin/env bash
# Tunnel OpenConnect du panneau VPN (ARCHITECTURE § 7.9) : outil root et actions polkit, copiés hors du dépôt (un fichier que
# ton compte peut modifier ne doit jamais être lancé en root). Rien d'autre : ni profil, ni connexion, ni NetworkManager.
# Idempotent. --root DIR installe dans une arborescence de préparation, sans sudo.
set -euo pipefail
repo="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
dry=false
root=""
usage() { echo 'Usage : openconnect-setup.sh [--dry-run] [--root DIR] {install|uninstall}' >&2; exit 2; }
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) dry=true; shift ;;
        --root) [[ $# -ge 2 && -n $2 && $2 != / ]] || usage; root=$(realpath -m "$2"); [[ $root != / ]] || usage; shift 2 ;;
        *) break ;;
    esac
done
[[ $# -eq 1 && ( $1 == install || $1 == uninstall ) ]] || usage
helper="$root/usr/local/lib/qs-desktop/openconnect-tunnel"
policy="$root/usr/share/polkit-1/actions/org.qs-desktop.openconnect.policy"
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
        ;;
    uninstall)
        # Tunnel encore ouvert : fermé proprement (routes et DNS remis) avant le retrait de l'outil.
        if [[ -z $root && -x $helper && -e /run/qs-openconnect/pid ]]; then run "$helper" disconnect; fi
        if [[ -e $helper || -e $policy ]]; then run rm -f "$helper" "$policy"; else echo '= rien à retirer'; fi
        ;;
esac
