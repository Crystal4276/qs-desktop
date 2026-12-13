#!/usr/bin/env bash
# Helper root du mode veille/hibernation (installé hors dépôt en /usr/local/lib/qs-desktop/sleep-mode par scripts/hibernate-setup.sh).
# Autorisé via polkit (dotfiles/polkit/org.qs-desktop.sleep-mode.policy) pour la seule action `set <mode> <délai>`.
# Écrit les deux drop-ins natifs systemd (logind + sleep) et recharge logind par SIGHUP si HandleLidSwitch change.
set -euo pipefail

usage() { echo 'Usage : sleep-mode set <suspend|suspend-then-hibernate> <30min|1h|2h|4h|8h>' >&2; exit 2; }

root=""
if [[ ${1:-} == --root ]]; then
    # --root réservé aux tests isolés sans privilège : refusé en root ou via pkexec.
    if (( EUID == 0 )) || [[ -n ${PKEXEC_UID:-} ]]; then
        echo '--root est interdit en root ou via pkexec.' >&2
        exit 1
    fi
    [[ $# -ge 2 && -n $2 && $2 != / ]] || usage
    root=$(realpath -m "$2")
    [[ $root != / ]] || usage
    shift 2
fi

[[ $# -eq 3 && $1 == set ]] || usage
mode=$2
delay=$3

case "$mode" in
    suspend|suspend-then-hibernate) ;;
    *) echo "Mode invalide : $mode" >&2; exit 2 ;;
esac

case "$delay" in
    30min|1h|2h|4h|8h) ;;
    *) echo "Délai invalide : $delay" >&2; exit 2 ;;
esac

write_dropin() {    # cible contenu -> retourne 0 si changé, 1 si déjà identique
    local target=$1 content=$2 dir tmp
    [[ ! -L $target ]] || { echo "Lien symbolique refusé : $target" >&2; exit 1; }
    dir=${target%/*}
    mkdir -p "$dir"
    tmp=$(mktemp "$dir/.qs-sleep-mode.XXXXXX")
    trap 'rm -f "$tmp"' RETURN
    printf '%s\n' "$content" > "$tmp"
    chmod 644 "$tmp"
    if [[ -f $target ]] && cmp -s "$tmp" "$target"; then
        return 1
    fi
    mv -f "$tmp" "$target"
    trap - RETURN
    return 0
}

logind_dropin="$root/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf"
sleep_dropin="$root/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf"

logind_content="# Mode de veille au capot sur batterie (piloté par la carte batterie via /usr/local/lib/qs-desktop/sleep-mode).
[Login]
HandleLidSwitch=$mode"

sleep_content="# Délai avant hibernation pour suspend-then-hibernate (piloté par la carte batterie).
[Sleep]
HibernateDelaySec=$delay
HibernateOnACPower=no"

logind_changed=0
if write_dropin "$logind_dropin" "$logind_content"; then
    logind_changed=1
fi
write_dropin "$sleep_dropin" "$sleep_content" || true

if (( logind_changed )); then
    systemctl kill -s HUP systemd-logind.service
fi
