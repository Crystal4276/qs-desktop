#!/usr/bin/bash
# Helper root du mode veille/hibernation (installé hors dépôt en /usr/local/lib/qs-desktop/sleep-mode par scripts/hibernate-setup.sh).
# Autorisé via polkit (dotfiles/polkit/org.qs-desktop.sleep-mode.policy) pour la seule action `set <mode> <délai>`.
# Écrit les deux drop-ins natifs systemd (sleep puis logind) et recharge logind par SIGHUP si HandleLidSwitch change.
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
    root=$(realpath -m -- "$2")
    [[ $root != / ]] || usage
    shift 2
else
    PATH=/usr/local/sbin:/usr/local/bin:/usr/bin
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

tmp_file=""
cleanup() { [[ -z $tmp_file ]] || rm -f "$tmp_file"; }
trap cleanup EXIT

write_changed=0
write_dropin() {    # cible contenu -> positionne write_changed à 1 si changé, 0 si déjà identique
    local target=$1 content=$2 dir
    write_changed=0
    [[ ! -L $target ]] || { echo "Lien symbolique refusé : $target" >&2; exit 1; }
    dir=${target%/*}
    [[ -d $dir ]] || install -d -m 755 "$dir"
    tmp_file=$(mktemp "$dir/.qs-sleep-mode.XXXXXX")
    printf '%s\n' "$content" > "$tmp_file"
    chmod 644 "$tmp_file"
    if [[ -f $target ]] && cmp -s "$tmp_file" "$target"; then
        rm -f "$tmp_file"
        tmp_file=""
        return 0
    fi
    mv -f "$tmp_file" "$target"
    tmp_file=""
    write_changed=1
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

write_dropin "$sleep_dropin" "$sleep_content"
write_dropin "$logind_dropin" "$logind_content"
logind_changed=$write_changed

if (( logind_changed )); then
    systemctl kill -s HUP systemd-logind.service
fi
