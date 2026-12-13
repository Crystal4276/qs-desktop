#!/usr/bin/env bash
# Préparation système de l'hibernation (suspend-then-hibernate) et du pilotage depuis la carte batterie :
#   - swapfile sur / ext4 chiffré (priorité 10, sous zram0 à 100), inscrit dans /etc/fstab ;
#   - hook `resume` dans /etc/mkinitcpio.conf (après `filesystems`) et drop-in UKI /etc/cmdline.d/60-qs-desktop-resume.conf ;
#   - reconstruction des UKI (mkinitcpio -P) ;
#   - helper root (/usr/local/lib/qs-desktop/sleep-mode), policy polkit et drop-ins initiaux (suspend-then-hibernate, 2h).
# Idempotent, réversible (uninstall). --root DIR installe dans une arborescence jetable sans sudo.
#
# Usage : hibernate-setup.sh [--dry-run] [--root DIR] [--swap-size 32G] {install|uninstall}
set -euo pipefail

repo="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
dry=false
root=""
swap_size="32G"

usage() { echo 'Usage : hibernate-setup.sh [--dry-run] [--root DIR] [--swap-size 32G] {install|uninstall}' >&2; exit 2; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) dry=true; shift ;;
        --root) [[ $# -ge 2 && -n $2 && $2 != / ]] || usage; root=$(realpath -m "$2"); [[ $root != / ]] || usage; shift 2 ;;
        --swap-size) [[ $# -ge 2 && $2 =~ ^[1-9][0-9]*[GM]$ ]] || usage; swap_size=$2; shift 2 ;;
        *) break ;;
    esac
done
[[ $# -eq 1 && ( $1 == install || $1 == uninstall ) ]] || usage
action=$1

swapfile="$root/swapfile"
fstab="$root/etc/fstab"
mkinitcpio_conf="$root/etc/mkinitcpio.conf"
resume_dropin="$root/etc/cmdline.d/60-qs-desktop-resume.conf"
helper="$root/usr/local/lib/qs-desktop/sleep-mode"
policy="$root/usr/share/polkit-1/actions/org.qs-desktop.sleep-mode.policy"
logind_dropin="$root/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf"
sleep_dropin="$root/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf"
state_dir="$root/var/lib/qs-desktop/hibernate"
state_file="$state_dir/state"

run() {
    printf '+'; printf ' %q' "$@"; printf '\n'
    if ! "$dry"; then
        if [[ -n $root || $EUID -eq 0 ]]; then "$@"; else sudo -- "$@"; fi
    fi
}

state_has() { [[ -f $state_file ]] && grep -qxF "$1" "$state_file"; }
state_add() {
    state_has "$1" && return 0
    run install -d -m 755 "$state_dir"
    if "$dry"; then
        printf '+ echo %q >> %q\n' "$1" "$state_file"
    else
        printf '%s\n' "$1" >> "$state_file"
    fi
}

place() {    # source cible mode
    [[ ! -L $2 ]] || { echo "Lien symbolique refusé : $2" >&2; exit 1; }
    if [[ -f $2 ]] && cmp -s "$1" "$2"; then echo "= ${2#"$root"} à jour"; return 1; fi
    if [[ -n $root ]]; then run install -D -m "$3" "$1" "$2"; else run install -D -o root -g root -m "$3" "$1" "$2"; fi
    return 0
}

has_resume_hook() {
    awk '/^HOOKS=\(/{f=1} f{print} f&&/\)/{exit}' "$1" | grep -qw resume
}

add_resume_hook() {
    local tmp
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' RETURN
    awk '
        /^HOOKS=\(/ { in_hooks = 1 }
        in_hooks && !done && /(^|[[:space:]\(])filesystems([[:space:]\)]|$)/ {
            sub(/filesystems/, "filesystems resume")
            done = 1
        }
        { print }
        in_hooks && /\)/ { in_hooks = 0 }
        END { if (!done) exit 1 }
    ' "$mkinitcpio_conf" > "$tmp" || { echo "Hook filesystems introuvable dans $mkinitcpio_conf" >&2; exit 1; }
    if [[ -n $root ]]; then run install -m 644 "$tmp" "$mkinitcpio_conf"; else run install -o root -g root -m 644 "$tmp" "$mkinitcpio_conf"; fi
    state_add "resume-hook"
}

remove_resume_hook() {
    local tmp
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' RETURN
    sed -E '/^HOOKS=\(/,/\)/ {
        s/[[:space:]]+resume([[:space:]\)]|$)/\1/g
        s/(^|\()resume[[:space:]]+/\1/g
    }' "$mkinitcpio_conf" > "$tmp"
    if [[ -n $root ]]; then run install -m 644 "$tmp" "$mkinitcpio_conf"; else run install -o root -g root -m 644 "$tmp" "$mkinitcpio_conf"; fi
}

read_offset() {
    filefrag -v "$1" | awk -F: '$1 ~ /^[[:space:]]*0$/ { gsub(/^[[:space:]]+/, "", $3); sub(/\.\..*/, "", $3); print $3; exit }'
}

do_install() {
    local root_source root_fstype offset uki_needed=0 logind_needed=0
    root_source=$(findmnt -no SOURCE "${root:-/}" 2>/dev/null || findmnt -no SOURCE /)
    root_fstype=$(findmnt -no FSTYPE "${root:-/}" 2>/dev/null || findmnt -no FSTYPE /)
    [[ $root_fstype == ext4 ]] || { echo "Système de fichiers racine non pris en charge ($root_fstype ; ext4 requis)." >&2; exit 1; }
    [[ -f $mkinitcpio_conf ]] || { echo "$mkinitcpio_conf introuvable." >&2; exit 1; }

    # 1. Swapfile (créé uniquement s'il n'existe pas déjà ; priorité 10 sous zram0 à 100).
    if [[ -e $swapfile ]]; then
        echo "= ${swapfile#"$root"} déjà présent"
    else
        run mkswap -U clear --size "$swap_size" --file "$swapfile"
        state_add "swapfile"
    fi

    # 2. Entrée /etc/fstab.
    if [[ -f $fstab ]] && grep -qE '^[[:space:]]*/swapfile[[:space:]]+' "$fstab"; then
        echo "= /swapfile déjà dans /etc/fstab"
    else
        if "$dry"; then
            printf '+ append "/swapfile none swap defaults,pri=10 0 0" >> %q\n' "$fstab"
        else
            [[ -f $fstab ]] || touch "$fstab"
            [[ ! -s $fstab || -z "$(tail -c 1 "$fstab")" ]] || printf '\n' >> "$fstab"
            printf '/swapfile\tnone\tswap\tdefaults,pri=10\t0 0\n' >> "$fstab"
        fi
        state_add "fstab"
    fi

    # 3. Activation swapon (seulement si pas déjà actif).
    if swapon --show=NAME --noheadings 2>/dev/null | grep -qxF "$swapfile"; then
        echo "= ${swapfile#"$root"} déjà actif"
    else
        run swapon -p 10 "$swapfile"
    fi

    # 4. Hook resume dans /etc/mkinitcpio.conf.
    if has_resume_hook "$mkinitcpio_conf"; then
        echo "= hook resume déjà présent dans /etc/mkinitcpio.conf"
    else
        add_resume_hook
        uki_needed=1
    fi

    # 5. Drop-in UKI /etc/cmdline.d/60-qs-desktop-resume.conf.
    if "$dry" && [[ ! -e $swapfile ]]; then
        offset="<offset>"
    else
        offset=$(read_offset "$swapfile")
        [[ $offset =~ ^[0-9]+$ && $offset -gt 0 ]] || { echo "Impossible de lire l'offset physique de $swapfile." >&2; exit 1; }
    fi
    local tmp_cmd
    tmp_cmd=$(mktemp)
    trap 'rm -f "$tmp_cmd"' RETURN
    printf 'resume=%s resume_offset=%s\n' "$root_source" "$offset" > "$tmp_cmd"
    if place "$tmp_cmd" "$resume_dropin" 644; then
        state_add "resume-dropin"
        uki_needed=1
    fi

    # 6. Reconstruction UKI uniquement si le hook ou le drop-in cmdline a changé.
    if (( uki_needed )); then
        run mkinitcpio -P
    fi

    # 7. Helper root et règle polkit.
    place "$repo/scripts/sleep-mode.sh" "$helper" 755 || true
    place "$repo/dotfiles/polkit/org.qs-desktop.sleep-mode.policy" "$policy" 644 || true

    # 8. Configuration initiale (suspend-then-hibernate, 2 h) seulement si les drop-ins n'existent pas encore.
    if [[ ! -f $logind_dropin || ! -f $sleep_dropin ]]; then
        if "$dry"; then
            printf '+ %q set suspend-then-hibernate 2h\n' "$helper"
        else
            if [[ -n $root ]]; then
                "$helper" --root "$root" set suspend-then-hibernate 2h
            else
                "$helper" set suspend-then-hibernate 2h
            fi
        fi
        logind_needed=0   # déjà rechargé par le helper
    else
        echo "= configuration veille/hibernation déjà présente"
    fi
    (( ! logind_needed )) || run systemctl kill -s HUP systemd-logind.service
}

do_uninstall() {
    local uki_needed=0 logind_needed=0

    # 1. Retrait helper, policy et drop-ins veille/hibernation.
    for f in "$helper" "$policy" "$sleep_dropin"; do
        [[ -e $f ]] && run rm -f "$f"
    done
    if [[ -e $logind_dropin ]]; then
        run rm -f "$logind_dropin"
        logind_needed=1
    fi
    [[ ! -d ${helper%/*} ]] || run rmdir --ignore-fail-on-non-empty "${helper%/*}"

    # 2. Retrait drop-in cmdline et hook resume (uniquement s'ils ont été ajoutés par ce script).
    if state_has "resume-dropin" && [[ -e $resume_dropin ]]; then
        run rm -f "$resume_dropin"
        uki_needed=1
    fi
    if state_has "resume-hook" && [[ -f $mkinitcpio_conf ]] && has_resume_hook "$mkinitcpio_conf"; then
        remove_resume_hook
        uki_needed=1
    fi
    if (( uki_needed )); then
        run mkinitcpio -P
    fi

    # 3. Désactivation et suppression du swapfile + ligne fstab (uniquement si créés par ce script).
    if state_has "swapfile" && [[ -e $swapfile ]]; then
        if swapon --show=NAME --noheadings 2>/dev/null | grep -qxF "$swapfile"; then
            run swapoff "$swapfile"
        fi
        run rm -f "$swapfile"
    fi
    if state_has "fstab" && [[ -f $fstab ]] && grep -qE '^[[:space:]]*/swapfile[[:space:]]+' "$fstab"; then
        if "$dry"; then
            printf '+ remove /swapfile line from %q\n' "$fstab"
        else
            local tmp_fstab
            tmp_fstab=$(mktemp)
            trap 'rm -f "$tmp_fstab"' RETURN
            grep -vE '^[[:space:]]*/swapfile[[:space:]]+' "$fstab" > "$tmp_fstab" || true
            if [[ -n $root ]]; then install -m 644 "$tmp_fstab" "$fstab"; else install -o root -g root -m 644 "$tmp_fstab" "$fstab"; fi
        fi
    fi

    if (( logind_needed )); then
        run systemctl kill -s HUP systemd-logind.service
    fi

    if [[ -e $state_file ]]; then
        run rm -f "$state_file"
        run rmdir --ignore-fail-on-non-empty "$state_dir"
    fi
}

case "$action" in
    install) do_install ;;
    uninstall) do_uninstall ;;
esac
