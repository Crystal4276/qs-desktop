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
        --root) [[ $# -ge 2 && -n $2 && $2 != / ]] || usage; root=$(realpath -m -- "$2"); [[ $root != / ]] || usage; shift 2 ;;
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
rebuild_flag="$state_dir/rebuild"

tmp_dir=$(mktemp -d)
staged_file=""
cleanup() {
    rm -rf "$tmp_dir"
    if [[ -n $staged_file ]]; then
        priv rm -f "$staged_file" || true
    fi
}
trap cleanup EXIT

make_tmp() {
    mktemp "$tmp_dir/tmp.XXXXXX"
}

priv() {
    if [[ -n $root ]]; then
        if [[ -n ${QS_TEST_SUDO:-} && $EUID -ne 0 && -z ${PKEXEC_UID:-} ]]; then
            "$QS_TEST_SUDO" -- "$@"
        else
            "$@"
        fi
    elif (( EUID == 0 )); then
        "$@"
    else
        sudo -- "$@"
    fi
}

run() {
    printf '+'; printf ' %q' "$@"; printf '\n'
    if ! "$dry"; then
        priv "$@"
    fi
}

install_file() {    # source cible mode (remplacement atomique sur le même système de fichiers)
    local src=$1 dst=$2 mode=$3 dir=${2%/*}
    local staged="$dir/.qs-hibernate.$$.tmp"
    if ! "$dry"; then
        staged_file="$staged"
    fi
    if [[ -n $root ]]; then
        run install -D -m "$mode" "$src" "$staged"
    else
        run install -D -o root -g root -m "$mode" "$src" "$staged"
    fi
    run mv -f "$staged" "$dst"
    staged_file=""
}

state_has() { [[ -f $state_file ]] && grep -qxF "$1" "$state_file"; }
state_add() {
    state_has "$1" && return 0
    if "$dry"; then
        printf '+ record state %q -> %q\n' "$1" "$state_file"
        return 0
    fi
    local tmp
    tmp=$(make_tmp)
    [[ ! -f $state_file ]] || cat "$state_file" > "$tmp"
    printf '%s\n' "$1" >> "$tmp"
    install_file "$tmp" "$state_file" 644
}

mark_rebuild() {
    [[ -e $rebuild_flag ]] && return 0
    local tmp
    tmp=$(make_tmp)
    install_file "$tmp" "$rebuild_flag" 644
}

placed=0
place() {    # source cible mode -> positionne placed à 1 si installé/mis à jour, 0 si déjà à jour
    placed=0
    [[ ! -L $2 ]] || { echo "Lien symbolique refusé : $2" >&2; exit 1; }
    if [[ -f $2 ]] && cmp -s "$1" "$2"; then echo "= ${2#"$root"} à jour"; return 0; fi
    install_file "$1" "$2" "$3"
    placed=1
}

has_uki_preset() {
    local presets=("$root/etc/mkinitcpio.d/"*.preset)
    [[ -f ${presets[0]} ]] && grep -qE '^[[:space:]]*default_uki=' "${presets[@]}"
}

has_hook() {    # fichier hook (un seul awk, sans pipe/SIGPIPE, égalité exacte de jeton)
    awk -v h="$2" '
        { sub(/#.*/, "") }
        /^HOOKS=\(/ { in_hooks = 1 }
        in_hooks {
            n = split($0, a, /[[:space:]()]+/)
            for (i = 1; i <= n; i++) if (a[i] == h) found = 1
            if ($0 ~ /\)/) in_hooks = 0
        }
        END { exit(found ? 0 : 1) }
    ' "$1"
}

add_resume_hook() {
    [[ ! -L $mkinitcpio_conf ]] || { echo "Lien symbolique refusé : $mkinitcpio_conf" >&2; exit 1; }
    local tmp
    tmp=$(make_tmp)
    awk '
        /^HOOKS=\(/ { in_hooks = 1 }
        in_hooks && !done {
            code = $0; comment = ""
            idx = index(code, "#")
            if (idx > 0) { comment = substr(code, idx); code = substr(code, 1, idx - 1) }
            if (match(code, /(^|[[:space:]\(])filesystems([[:space:]\)]|$)/)) {
                seg = substr(code, RSTART, RLENGTH)
                sub(/filesystems/, "filesystems resume", seg)
                code = substr(code, 1, RSTART - 1) seg substr(code, RSTART + RLENGTH)
                $0 = code comment
                done = 1
            }
        }
        { print }
        in_hooks {
            c = $0; sub(/#.*/, "", c)
            if (c ~ /\)/) in_hooks = 0
        }
        END { if (!done) exit 1 }
    ' "$mkinitcpio_conf" > "$tmp" || { echo "Hook filesystems introuvable dans $mkinitcpio_conf" >&2; exit 1; }
    install_file "$tmp" "$mkinitcpio_conf" 644
    state_add "resume-hook"
    mark_rebuild
}

remove_resume_hook() {
    [[ ! -L $mkinitcpio_conf ]] || { echo "Lien symbolique refusé : $mkinitcpio_conf" >&2; exit 1; }
    local tmp
    tmp=$(make_tmp)
    awk '
        /^HOOKS=\(/ { in_hooks = 1 }
        in_hooks {
            code = $0; comment = ""
            idx = index(code, "#")
            if (idx > 0) { comment = substr(code, idx); code = substr(code, 1, idx - 1) }
            while (match(code, /[[:space:]]+resume([[:space:]\)]|$)/)) {
                tail = substr(code, RSTART + RLENGTH - 1, 1)
                if (tail == ")" || tail ~ /[[:space:]]/)
                    code = substr(code, 1, RSTART - 1) substr(code, RSTART + RLENGTH - 1)
                else
                    code = substr(code, 1, RSTART - 1)
            }
            while (match(code, /(^|\()resume([[:space:]\)]|$)/)) {
                head = substr(code, RSTART, 1)
                prefix = (head == "(") ? "(" : ""
                tail = substr(code, RSTART + RLENGTH - 1, 1)
                if (tail == ")")
                    code = substr(code, 1, RSTART - 1) prefix ")" substr(code, RSTART + RLENGTH)
                else
                    code = substr(code, 1, RSTART - 1) prefix substr(code, RSTART + RLENGTH)
            }
            $0 = code comment
            if (code ~ /\)/) in_hooks = 0
        }
        { print }
    ' "$mkinitcpio_conf" > "$tmp"
    install_file "$tmp" "$mkinitcpio_conf" 644
}

read_offset() {
    priv filefrag -v "$1" | awk -F: '!done && $1 ~ /^[[:space:]]*0$/ { gsub(/^[[:space:]]+|[[:space:]]+$/, "", $3); sub(/\.\..*/, "", $3); print $3; done = 1 }'
}

do_install() {
    local root_source root_fstype offset uki_needed=0
    root_source=$(findmnt -no SOURCE -T "${root:-/}")
    root_fstype=$(findmnt -no FSTYPE -T "${root:-/}")
    [[ $root_fstype == ext4 ]] || { echo "Système de fichiers racine non pris en charge ($root_fstype ; ext4 requis)." >&2; exit 1; }
    [[ -f $mkinitcpio_conf ]] || { echo "$mkinitcpio_conf introuvable." >&2; exit 1; }
    has_uki_preset || { echo "Aucun preset UKI (default_uki=) trouvé dans $root/etc/mkinitcpio.d/." >&2; exit 1; }
    ! has_hook "$mkinitcpio_conf" systemd && has_hook "$mkinitcpio_conf" udev || { echo "Initramfs non pris en charge dans $mkinitcpio_conf (hooks udev + resume requis)." >&2; exit 1; }
    has_hook "$mkinitcpio_conf" filesystems || { echo "Hook filesystems introuvable dans $mkinitcpio_conf." >&2; exit 1; }
    [[ ! -L $fstab ]] || { echo "Lien symbolique refusé : $fstab" >&2; exit 1; }

    # 1. Swapfile (créé uniquement s'il n'existe pas déjà ; priorité 10 sous zram0 à 100).
    if [[ -e $swapfile ]]; then
        echo "= ${swapfile#"$root"} déjà présent"
    else
        run mkswap -U clear --size "$swap_size" --file "$swapfile"
        state_add "swapfile"
    fi

    # 2. Entrée /etc/fstab (écriture atomique via fichier temporaire).
    if [[ -f $fstab ]] && grep -qE '^[[:space:]]*/swapfile[[:space:]]+' "$fstab"; then
        echo "= /swapfile déjà dans /etc/fstab"
    else
        if "$dry"; then
            printf '+ append "/swapfile none swap defaults,pri=10 0 0" >> %q\n' "$fstab"
        else
            local tmp_fstab
            tmp_fstab=$(make_tmp)
            if [[ -f $fstab ]]; then
                cat "$fstab" > "$tmp_fstab"
                [[ ! -s $tmp_fstab || -z "$(tail -c 1 "$tmp_fstab")" ]] || printf '\n' >> "$tmp_fstab"
            fi
            printf '/swapfile\tnone\tswap\tdefaults,pri=10\t0 0\n' >> "$tmp_fstab"
            install_file "$tmp_fstab" "$fstab" 644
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
    if has_hook "$mkinitcpio_conf" resume; then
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
    tmp_cmd=$(make_tmp)
    printf 'resume=%s resume_offset=%s\n' "$root_source" "$offset" > "$tmp_cmd"
    place "$tmp_cmd" "$resume_dropin" 644
    if (( placed )); then
        state_add "resume-dropin"
        mark_rebuild
        uki_needed=1
    fi

    # 6. Reconstruction UKI si le hook, le drop-in cmdline a changé ou si une reconstruction précédente a été interrompue.
    if (( uki_needed )) || [[ -e $rebuild_flag ]]; then
        run mkinitcpio -P
        [[ ! -e $rebuild_flag ]] || run rm -f "$rebuild_flag"
    fi

    # 7. Helper root et règle polkit.
    place "$repo/scripts/sleep-mode.sh" "$helper" 755
    place "$repo/dotfiles/polkit/org.qs-desktop.sleep-mode.policy" "$policy" 644

    # 8. Configuration initiale (suspend-then-hibernate, 2 h) si un drop-in manque, en préservant l'autre s'il existe.
    if [[ ! -f $logind_dropin || ! -f $sleep_dropin ]]; then
        local init_mode="suspend-then-hibernate" init_delay="2h" cur_mode="" cur_delay=""
        if [[ -f $logind_dropin ]]; then
            cur_mode=$(sed -n 's/^HandleLidSwitch=//p' "$logind_dropin" | tail -n1)
            [[ $cur_mode == suspend || $cur_mode == suspend-then-hibernate ]] && init_mode=$cur_mode
        fi
        if [[ -f $sleep_dropin ]]; then
            cur_delay=$(sed -n 's/^HibernateDelaySec=//p' "$sleep_dropin" | tail -n1)
            case "$cur_delay" in 30min|1h|2h|4h|8h) init_delay=$cur_delay ;; esac
        fi
        if [[ -n $root ]]; then
            run "$helper" --root "$root" set "$init_mode" "$init_delay"
        else
            run "$helper" set "$init_mode" "$init_delay"
        fi
    else
        echo "= configuration veille/hibernation déjà présente"
    fi
}

do_uninstall() {
    local uki_needed=0

    # 1. Retrait helper, policy et drop-ins veille/hibernation (SIGHUP à logind aussitôt).
    for f in "$helper" "$policy" "$sleep_dropin"; do
        [[ -e $f ]] && run rm -f "$f"
    done
    if [[ -e $logind_dropin ]]; then
        run rm -f "$logind_dropin"
        run systemctl kill -s HUP systemd-logind.service
    fi
    [[ ! -d ${helper%/*} ]] || run rmdir --ignore-fail-on-non-empty "${helper%/*}"

    # 2. Retrait drop-in cmdline et hook resume (uniquement s'ils ont été ajoutés par ce script).
    if state_has "resume-dropin" && [[ -e $resume_dropin ]]; then
        run rm -f "$resume_dropin"
        mark_rebuild
        uki_needed=1
    fi
    if state_has "resume-hook" && [[ -f $mkinitcpio_conf ]] && has_hook "$mkinitcpio_conf" resume; then
        remove_resume_hook
        mark_rebuild
        uki_needed=1
    fi
    if (( uki_needed )) || [[ -e $rebuild_flag ]]; then
        run mkinitcpio -P
        [[ ! -e $rebuild_flag ]] || run rm -f "$rebuild_flag"
    fi

    # 3. Désactivation et suppression du swapfile + ligne fstab (uniquement si créés par ce script).
    if state_has "swapfile" && [[ -e $swapfile ]]; then
        if swapon --show=NAME --noheadings 2>/dev/null | grep -qxF "$swapfile"; then
            run swapoff "$swapfile"
        fi
        run rm -f "$swapfile"
    fi
    if state_has "fstab" && [[ -f $fstab ]] && grep -qE '^[[:space:]]*/swapfile[[:space:]]+' "$fstab"; then
        [[ ! -L $fstab ]] || { echo "Lien symbolique refusé : $fstab" >&2; exit 1; }
        if "$dry"; then
            printf '+ remove /swapfile line from %q\n' "$fstab"
        else
            local tmp_fstab rc=0
            tmp_fstab=$(make_tmp)
            grep -vE '^[[:space:]]*/swapfile[[:space:]]+' "$fstab" > "$tmp_fstab" || rc=$?
            (( rc <= 1 )) || { echo "Erreur de lecture de $fstab (grep=$rc)." >&2; exit 1; }
            install_file "$tmp_fstab" "$fstab" 644
        fi
    fi

    if [[ -e $state_file ]]; then
        run rm -f "$state_file"
    fi
    if [[ -d $state_dir ]]; then
        run rmdir --ignore-fail-on-non-empty "$state_dir"
    fi
}

case "$action" in
    install) do_install ;;
    uninstall) do_uninstall ;;
esac
