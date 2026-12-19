#!/bin/sh
# Filtre d'appui court sur Super_L pour Sway (Hyprland utilise un hl.timer natif dans dotfiles/hypr/lua/binds.lua).
# Usage : super-tap.sh down
#         super-tap.sh up <seuil_ms> <commande> [arguments…]
# Aucun processus externe lancé sur `down` ni sur un `up` ignoré (horloge monotone /proc/uptime en ms).

[ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ] || exit 1
read -r up _ < /proc/uptime || exit 1
sec="${up%.*}"
cs="${up#*.}"
case "$sec$cs" in ''|*[!0-9]*) exit 1 ;; esac
cs="${cs#0}"
now=$(( sec * 1000 + ${cs:-0} * 10 ))

session="${SWAYSOCK##*/}"
session="${session%.sock}"
state="$XDG_RUNTIME_DIR/qs-desktop.${session:-sway}.super"

case "${1:-}" in
    down)
        printf '%s\n' "$now" > "$state"
        ;;
    up)
        ms="${2:-}"
        case "$ms" in ''|*[!0-9]*) exit 1 ;; esac
        shift 2
        [ $# -gt 0 ] || exit 1
        [ -r "$state" ] && read -r prev < "$state" || exit 0
        : > "$state"
        case "$prev" in ''|*[!0-9]*) exit 0 ;; esac
        diff=$(( now - prev ))
        if [ "$diff" -ge 0 ] && [ "$diff" -le "$ms" ]; then
            exec "$@"
        fi
        ;;
    *)
        exit 1
        ;;
esac
