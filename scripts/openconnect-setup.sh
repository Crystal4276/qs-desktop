#!/usr/bin/env bash
# Tunnel OpenConnect du panneau VPN (ARCHITECTURE § 7.9) : outil root et actions polkit, copiés hors du dépôt (un fichier que
# ton compte peut modifier ne doit jamais être lancé en root), et liste root des serveurs autorisés sans mot de passe : hôtes
# et passerelles des profils valides (~/.config/qs-desktop.local/openconnect.json de ton compte, même lancé par sudo ou
# pkexec, ou --profiles FICHIER), à relancer après l'ajout d'un profil. Ni connexion, ni NetworkManager.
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
        command -v jq >/dev/null || { echo 'jq est requis (deps/arch-pacman.txt).' >&2; exit 1; }
        if [[ -z $profiles ]]; then
            # Profils de ton compte : celui qui a lancé sudo ou pkexec, sinon le compte courant ($HOME : dossier de test
            # respecté). Root sans sudo ni pkexec (su, console) : aucun compte à lire, la liste serait vidée.
            uid=${PKEXEC_UID:-${SUDO_UID:-}}
            if [[ -n $uid ]]; then
                home=$(getent passwd "$uid" | cut -d: -f6) || true
                [[ -n $home ]] || { echo "Compte $uid introuvable : préciser --profiles FICHIER." >&2; exit 1; }
            elif (( EUID == 0 )); then
                echo 'Lancé en root sans sudo ni pkexec : préciser --profiles FICHIER.' >&2; exit 1
            else
                home=$HOME
            fi
            profiles="$home/.config/qs-desktop.local/openconnect.json"
        fi
        place "$repo/scripts/openconnect-tunnel.sh" "$helper" 755
        place "$repo/dotfiles/polkit/org.qs-desktop.openconnect.policy" "$policy" 644
        # Hôtes (et passerelles) des seuls profils que le panneau accepte (OpenConnect.parseProfiles, hostOf).
        list=$(mktemp)
        trap 'rm -f "$list"' EXIT
        # Champ absent ou null : valeur par défaut, comme `??` en QML ; nom en double : le premier profil seulement.
        valid='if type != "array" then empty else
            [.[] | select(type == "object" and (.name | type) == "string" and .name != ""
                and (.server | type) == "string" and (.server | test("^(https://)?[A-Za-z0-9.-]+(:[0-9]+)?(/\\S*)?$"))
                and (.protocol | . == null or IN("anyconnect", "nc", "gp", "pulse", "f5", "fortinet", "array"))
                and (.user | . == null or type == "string") and (.group | . == null or type == "string")
                and (.formEntries | . == null or (type == "array"
                    and all(type == "string" and test("^[^:=\\s]+:[^:=\\s]+(=.*)?$"))))
                and (.gateways | . == null or (type == "array" and all(type == "string" and test("^[A-Za-z0-9.-]+$")))))]
            | reduce .[] as $p ([]; if any(.[]; .name == $p.name) then . else . + [$p] end)
            | .[] | .server, (.gateways // [])[] end'
        { [[ ! -f $profiles ]] || jq -r "$valid" "$profiles" 2>/dev/null \
              || echo "Profils illisibles ($profiles) : aucun serveur autorisé." >&2; } \
            | sed -E 's#^https://##; s#[/:].*##' | tr 'A-Z' 'a-z' | { grep -xE '[a-z0-9.-]+' || true; } | sort -u >"$list"
        echo "Serveurs autorisés sans mot de passe : $(paste -sd' ' "$list" | sed 's/^$/aucun/')"
        place "$list" "$servers" 644
        ;;
    uninstall)
        # Tunnel encore ouvert : fermé proprement (routes et DNS remis) avant le retrait de l'outil.
        if [[ -z $root && -x $helper && -e /run/qs-openconnect/pid ]]; then
            run "$helper" disconnect || echo 'Tunnel non fermé (voir ci-dessus) : outil retiré quand même.' >&2
        fi
        if [[ -e $helper || -e $policy || -e $servers ]]; then
            run rm -f "$helper" "$policy" "$servers"
            [[ ! -d ${servers%/*} ]] || run rmdir --ignore-fail-on-non-empty "${servers%/*}"
        else
            echo '= rien à retirer'
        fi
        ;;
esac
