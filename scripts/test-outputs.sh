#!/usr/bin/env bash
# Teste la répartition dynamique des espaces de travail (services/Outputs.qml) dans une session de test isolée : ta session
# n'est jamais touchée.
#   Sway     : backend headless, aucune fenêtre, lançable depuis n'importe quelle session.
#   Hyprland : imbriqué dans ta session Hyprland (en headless, il n'alloue aucune image sur Nvidia) : une fenêtre s'ouvre le temps
#              du test sur ton espace focalisé. Son écran WAYLAND-1 est désactivé, le test se joue sur des écrans virtuels.
#
# La session de test reproduit un bureau à trois écrans (gauche 4K × 1.5, centre 3440x1440, droite 4K × 1.5),
# lance sa propre instance Quickshell sur ce dépôt et des fenêtres zenity sur les espaces 1, 2, 4–9,
# puis enchaîne les scénarios (ajout, retrait, désactivation d'écrans, création d'espace) et vérifie après chacun :
#   - la répartition calculée par Quickshell (`qs ipc call outputs blocks`) = la règle recalculée ici, indépendamment ;
#   - chaque espace existant est sur l'écran de son bloc ;
#   - l'espace focalisé n'a pas changé ;
#   - chaque écran qui reste affiche toujours l'espace qu'il affichait, s'il y est chez lui ;
#   - à la fin, aucune fenêtre perdue et chacune dans son espace d'origine.
# Tout est arrêté à la fin, même en cas d'échec.
#
# Usage : scripts/test-outputs.sh [sway|hyprland] [-v]     (sans argument : le compositeur de la session, sinon Sway ;
#                                                           -v : garde les journaux de la session de test)
# Dépendances : sway ou hyprland, jq, zenity, quickshell, dbus (`dbus-run-session`), procps-ng (`pgrep`), util-linux (`setsid`).
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
compositor=""
verbose=""
failures=0
work=""
runtime_dir=""
session_pid=""
qs_pid=""
bus_pid=""
instance=""
wayland=""

for arg in "$@"; do
    case "$arg" in
        sway|hyprland) compositor="$arg" ;;
        -v) verbose="-v" ;;
        *) echo "Usage : $0 [sway|hyprland] [-v]" >&2; exit 2 ;;
    esac
done

# Adresses de la session parente conservées séparément avant d'isoler XDG_RUNTIME_DIR et les variables de session.
parent_runtime="${XDG_RUNTIME_DIR:-}"
parent_runtime="${parent_runtime%/}"
parent_hypr_sig="${HYPRLAND_INSTANCE_SIGNATURE:-}"
parent_wayland_raw="${WAYLAND_DISPLAY:-}"
parent_wayland=""
if [[ -n "$parent_wayland_raw" ]]; then
    if [[ "$parent_wayland_raw" == /* ]]; then
        parent_wayland="$parent_wayland_raw"
    elif [[ -n "$parent_runtime" ]]; then
        parent_wayland="$parent_runtime/$parent_wayland_raw"
    fi
fi

[[ -n "$compositor" ]] || { [[ -n "$parent_hypr_sig" ]] && compositor=hyprland || compositor=sway; }
if [[ "$compositor" == hyprland ]]; then
    if [[ -z "$parent_hypr_sig" ]]; then
        echo "Hyprland : à lancer depuis une session Hyprland (Hyprland imbriqué)." >&2
        exit 2
    fi
    if [[ -z "$parent_wayland" || ! -S "$parent_wayland" ]]; then
        echo "Hyprland : socket Wayland parente introuvable (${parent_wayland:-WAYLAND_DISPLAY absent})." >&2
        exit 2
    fi
fi

pid_alive() {
    local pid="$1" st
    [[ -n "$pid" && "$pid" =~ ^[0-9]+$ ]] || return 1
    st="$(ps -o stat= -p "$pid" 2>/dev/null | tr -d ' ')"
    [[ -n "$st" && "$st" != Z* ]]
}

kill_group() {
    local pid="$1"
    [[ -n "$pid" && "$pid" =~ ^[0-9]+$ ]] || return 0
    kill -TERM -- -"$pid" 2>/dev/null
    kill -TERM "$pid" 2>/dev/null
    for _ in $(seq 1 30); do
        if ! pid_alive "$pid"; then
            wait "$pid" 2>/dev/null
            kill -0 -- -"$pid" 2>/dev/null || return 0
        fi
        sleep 0.05
    done
    kill -KILL -- -"$pid" 2>/dev/null
    kill -KILL "$pid" 2>/dev/null
    wait "$pid" 2>/dev/null
}

cleanup() {
    local status=$?
    set +e
    trap '' INT TERM
    trap - EXIT
    # Ne tue et ne supprime que les processus et répertoires privés créés par ce banc.
    kill_group "$bus_pid"
    kill_group "$session_pid"
    [[ -n "$runtime_dir" && -d "$runtime_dir" ]] && rm -rf -- "$runtime_dir"
    if [[ -n "$work" && -d "$work" ]]; then
        if [[ "$verbose" == "-v" ]]; then
            echo "Journaux : $work"
        else
            rm -rf -- "$work"
        fi
    fi
    # Arrêt avant la fin (session ou instance qui ne démarre pas) : pas de faux « 0 échec ».
    [[ $status -eq 0 ]] || { echo "--- test interrompu (code $status)"; exit "$status"; }
    echo "--- $failures échec(s)"
    [[ $failures -eq 0 ]] || exit 1
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

work="$(mktemp -d)"
# Chemin court obligatoire : Hyprland refuse un chemin de socket AF_UNIX de plus de 108 octets.
if [[ -n "$parent_runtime" && "$parent_runtime" != "/" && -d "$parent_runtime" && -w "$parent_runtime" && ${#parent_runtime} -le 15 ]]; then
    runtime_dir="$(mktemp -d "$parent_runtime/qXXXXXX")"
else
    runtime_dir="$(mktemp -d "/tmp/qXXXXXX")"
fi
chmod 700 "$runtime_dir"
export XDG_RUNTIME_DIR="$runtime_dir"
unset SWAYSOCK I3SOCK HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY WAYLAND_SOCKET DISPLAY \
    DBUS_SESSION_BUS_ADDRESS DBUS_SESSION_BUS_PID DBUS_SESSION_BUS_WINDOWID DBUS_SYSTEM_BUS_ADDRESS \
    QS_LOCK_STATE QS_IDLE_SOCKET QS_DESKTOP_HOME QS_GREETER_DIR \
    QS_HANDOFF_TEST QS_SNAPCAST_URL QS_REMINDERS_SOCKET QS_AGENT_USAGE_SCRIPT \
    QS_SLEEP_ROOT QS_SYSFS_ROOT

# --- Actions et lectures du compositeur -----------------------------------------------------------------
# Même forme pour les deux. c_ws : [{ num, output, focused, visible }] ; c_outs : [{ name, active, x, y, width, height }] (px
# logiques) ; c_windows : [{ name, ws }].
if [[ "$compositor" == sway ]]; then
    c_ws() { swaymsg -t get_workspaces | jq -c '[.[] | {num, output, focused, visible}]'; }
    c_outs() { swaymsg -t get_outputs | jq -c '[.[] | {name, active, x: .rect.x, y: .rect.y, width: .rect.width, height: .rect.height}]'; }
    c_windows() {
        swaymsg -t get_tree | jq -cS '[.. | objects | select(.type == "workspace") | .num as $n
            | .. | objects | select(.pid? != null) | {name, ws: $n}] | sort_by(.name)'
    }
    c_goto() { swaymsg workspace number "$1" >/dev/null; }
    c_focus_window() { swaymsg "[title=\"^qs-test-$1\$\"] focus" >/dev/null; }
    c_focus_output() { swaymsg "focus output $1" >/dev/null; }
    c_open_window() { swaymsg "workspace number $1; exec env GDK_BACKEND=wayland zenity --info --title=qs-test-$1 --text=$1" >/dev/null; }
    c_move_window() { swaymsg "[title=\"^qs-test-$1\$\"] move container to workspace number $2" >/dev/null; }   # le focus ne suit pas
    c_move_focused_window_following() { swaymsg "move container to workspace number $1; workspace number $1" >/dev/null; }
    c_move_focused_ws() { swaymsg "move workspace to output $1" >/dev/null; }
    c_move_ws() { swaymsg "[workspace=\"^$1\$\"] move workspace to output $2" >/dev/null; }
    c_disable() { swaymsg output "$1" disable >/dev/null; }
    c_enable() { swaymsg output "$1" enable >/dev/null; }
    c_unplug() { swaymsg output "$1" unplug >/dev/null; }
    c_create_output() { swaymsg create_output >/dev/null; }
    c_set_output() { swaymsg output "$1" mode "$2" scale "$3" pos "${4%x*}" "${4#*x}" >/dev/null; }
else
    declare -A output_rules
    parent_hyprctl() {
        [[ -n "$parent_hypr_sig" && "$parent_hypr_sig" != */* && "$parent_hypr_sig" != "." && "$parent_hypr_sig" != ".." \
            && -n "$parent_runtime" && -S "$parent_runtime/hypr/$parent_hypr_sig/.socket.sock" ]] || return 1
        XDG_RUNTIME_DIR="$parent_runtime" HYPRLAND_INSTANCE_SIGNATURE="$parent_hypr_sig" hyprctl "$@"
    }
    h() {
        [[ -n "$instance" && "$instance" != */* && "$instance" != "." && "$instance" != ".." \
            && -S "$runtime_dir/hypr/$instance/.socket.sock" ]] || {
            echo "Instance Hyprland de test invalide ou socket absente." >&2
            return 1
        }
        XDG_RUNTIME_DIR="$runtime_dir" HYPRLAND_INSTANCE_SIGNATURE="$instance" hyprctl "$@"
    }
    dsp() { [[ "$(h dispatch "$1")" == ok ]] || { echo "Action refusée : $1" >&2; failures=$((failures + 1)); }; }
    c_ws() {
        jq -cn --argjson w "$(h workspaces -j)" --argjson m "$(h monitors -j)" --argjson a "$(h activeworkspace -j)" \
            '[$w[] | .id as $id | {num: $id, output: .monitor, focused: ($id == $a.id),
                visible: ([$m[].activeWorkspace.id] | index($id) != null)}]'
    }
    c_outs() {
        h monitors all -j | jq -c '[.[] | select(.name != "WAYLAND-1" and .name != "FALLBACK") | {name, active: (.disabled | not), x, y,
            width: (.width / .scale | round), height: (.height / .scale | round)}]'
    }
    c_windows() { h clients -j | jq -cS '[.[] | {name: .title, ws: .workspace.id}] | sort_by(.name)'; }
    c_goto() { dsp "hl.dsp.focus({ workspace = $1 })"; }
    # Afficher un espace ne focalise pas forcément sa fenêtre (pointeur ailleurs) : la fenêtre active resterait celle d'avant.
    c_focus_window() { dsp "hl.dsp.focus({ window = \"title:^qs-test-$1\$\" })"; }
    # Comme un vrai geste : le pointeur va sur l'écran (follow_mouse donne le focus ; `no_warps`, comme ta config, ne le déplace jamais).
    c_focus_output() {
        local x y
        read -r x y < <(c_outs | jq -r --arg n "$1" '.[] | select(.name == $n) | "\(.x + (.width / 2 | floor)) \(.y + (.height / 2 | floor))"')
        dsp "hl.dsp.cursor.move({ x = $x, y = $y })"
        dsp "hl.dsp.focus({ monitor = \"$1\" })"
    }
    # L'espace visé par une règle : sans pointeur réel, une fenêtre s'ouvrirait sur l'écran sous le curseur virtuel (no_warps).
    c_open_window() {
        c_goto "$1"
        dsp "hl.dsp.exec_cmd(\"env GDK_BACKEND=wayland zenity --info --title=qs-test-$1 --text=$1\", { workspace = \"$1\" })"
    }
    c_move_window() { dsp "hl.dsp.window.move({ window = \"title:^qs-test-$1\$\", workspace = $2, follow = false })"; }
    c_move_focused_window_following() { dsp "hl.dsp.window.move({ workspace = $1 })"; }   # ton `$mod+Ctrl+N`
    c_move_focused_ws() { dsp "hl.dsp.workspace.move({ monitor = \"$1\" })"; }
    c_move_ws() { dsp "hl.dsp.workspace.move({ workspace = $1, monitor = \"$2\" })"; }
    # Hyprland applique ces changements après avoir répondu (Sway avant) : la règle attendue serait calculée sur l'ancien état.
    wait_output() {
        for _ in $(seq 1 50); do
            [[ "$(c_outs | jq -r --arg n "$1" '.[] | select(.name == $n) | .active')" == "$2" ]] && return 0
            sleep 0.1
        done
        echo "ÉCHEC écran $1 : état « $2 » jamais atteint"
        failures=$((failures + 1))
    }
    c_disable() { h eval "hl.monitor({ output = \"$1\", disabled = true })" >/dev/null; wait_output "$1" false; }
    # hl.monitor fusionne avec la règle existante de cet écran : `disabled` reste posé tant qu'on ne le remet pas à faux.
    c_enable() { h eval "hl.monitor({ output = \"$1\", disabled = false, ${output_rules[$1]:-mode = \"preferred\", position = \"auto\", scale = 1} })" >/dev/null; wait_output "$1" true; }
    c_unplug() { h output remove "$1" >/dev/null; wait_output "$1" ""; }
    c_create_output() {
        local count; count="$(c_outs | jq length)"
        h output create headless >/dev/null
        for _ in $(seq 1 50); do [[ "$(c_outs | jq length)" -gt "$count" ]] && break; sleep 0.1; done
    }
    c_set_output() {
        output_rules[$1]="mode = \"$2\", position = \"$4\", scale = $3"
        h eval "hl.monitor({ output = \"$1\", ${output_rules[$1]} })" >/dev/null
    }
fi

output_names() { c_outs | jq -r '.[].name' | sort; }

find_hypr_instance() {
    local pid="$1" lock dir cand lock_pid lock_wl
    for lock in "$runtime_dir"/hypr/*/hyprland.lock; do
        [[ -f "$lock" && ! -L "$lock" ]] || continue
        dir="${lock%/hyprland.lock}"
        [[ -d "$dir" && ! -L "$dir" ]] || continue
        cand="${dir##*/}"
        [[ -n "$cand" && "$cand" != "." && "$cand" != ".." && "$cand" != "$parent_hypr_sig" ]] || continue
        lock_pid=""
        lock_wl=""
        { read -r lock_pid || true; read -r lock_wl || true; } < "$lock"
        [[ "$lock_pid" == "$pid" ]] || continue
        [[ -n "$lock_wl" && "$lock_wl" != */* && "$lock_wl" != "." && "$lock_wl" != ".." ]] || continue
        [[ -S "$dir/.socket.sock" && -S "$dir/.socket2.sock" && -S "$runtime_dir/$lock_wl" ]] || continue
        instance="$cand"
        wayland="$lock_wl"
        return 0
    done
    return 1
}

verify_child_session() {
    pid_alive "$session_pid" || {
        echo "Processus compositeur de test arrêté avant validation." >&2
        exit 2
    }
    [[ -n "$wayland" && "$wayland" != */* && "$wayland" != "." && "$wayland" != ".." && -S "$runtime_dir/$wayland" ]] || {
        echo "Socket Wayland de la session de test introuvable dans $runtime_dir : arrêt." >&2
        exit 2
    }
    if [[ "$compositor" == sway ]]; then
        [[ "$SWAYSOCK" == "$runtime_dir/sway-ipc.$UID.$session_pid.sock" && -S "$SWAYSOCK" ]] || {
            echo "Socket IPC Sway de test invalide : arrêt." >&2
            exit 2
        }
        local init_outs
        init_outs="$(c_outs)" || { echo "Lecture des sorties Sway impossible : arrêt." >&2; exit 2; }
        jq -e 'length >= 3 and all(.[]; .name | startswith("HEADLESS-"))' <<<"$init_outs" >/dev/null || {
            echo "Sorties Sway inattendues (session non isolée ?) : $init_outs" >&2
            exit 2
        }
    else
        [[ -n "$instance" && "$instance" != */* && "$instance" != "." && "$instance" != ".." && "$instance" != "$parent_hypr_sig" ]] || {
            echo "Identifiant d'instance Hyprland invalide : arrêt." >&2
            exit 2
        }
        [[ -S "$runtime_dir/hypr/$instance/.socket.sock" && -S "$runtime_dir/hypr/$instance/.socket2.sock" ]] || {
            echo "Sockets IPC Hyprland absentes pour $instance : arrêt." >&2
            exit 2
        }
        h instances -j | jq -e --arg i "$instance" --arg w "$wayland" --argjson p "$session_pid" \
            'any(.instance == $i and .pid == $p and .wl_socket == $w)' >/dev/null || {
            echo "Identité Hyprland non confirmée pour PID $session_pid ($instance / $wayland) : arrêt." >&2
            exit 2
        }
        local init_mons
        init_mons="$(h monitors all -j)" || { echo "Lecture des écrans Hyprland impossible : arrêt." >&2; exit 2; }
        jq -e 'all(.[]; .name | test("^(WAYLAND|HEADLESS|FALLBACK)"))' <<<"$init_mons" >/dev/null || {
            echo "Écrans Hyprland physiques détectés (session non isolée ?) : $init_mons" >&2
            exit 2
        }
    fi
}

create_service_stubs() {
    local bin="$work/bin" cmd
    mkdir -p "$bin" "$work/empty-sys"
    for cmd in nordvpn systemctl brightnessctl rfkill nmcli bluetoothctl udisksctl wpctl pw-dump \
        pkexec tailscale zerotier-cli openconnect secret-tool busctl nvidia-smi intel_gpu_top; do
        printf '#!/bin/sh\nexit 1\n' > "$bin/$cmd"
        chmod 755 "$bin/$cmd"
    done
    printf '#!/bin/sh\nexit 2\n' > "$bin/checkupdates"
    chmod 755 "$bin/checkupdates"
    for cmd in notify-send xdg-open wl-copy; do
        printf '#!/bin/sh\nexit 0\n' > "$bin/$cmd"
        chmod 755 "$bin/$cmd"
    done
    for cmd in systemd-inhibit gammastep hyprsunset; do
        printf '#!/bin/sh\nexec sleep 3600\n' > "$bin/$cmd"
        chmod 755 "$bin/$cmd"
    done
    printf '#!/bin/sh\n[ "${1:-}" = monitor ] && exec sleep 3600\nexit 1\n' > "$bin/gdbus"
    chmod 755 "$bin/gdbus"
}

# --- Session isolée -------------------------------------------------------------------------------------
if [[ "$compositor" == sway ]]; then
    printf 'xwayland disable\nswaybg_command -\n' >"$work/sway.conf"
    (exec setsid env -u SWAYSOCK -u I3SOCK -u WAYLAND_DISPLAY -u WAYLAND_SOCKET -u DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE \
        -u DBUS_SESSION_BUS_ADDRESS -u DBUS_SESSION_BUS_PID -u DBUS_SESSION_BUS_WINDOWID -u DBUS_SYSTEM_BUS_ADDRESS \
        -u QS_LOCK_STATE -u QS_IDLE_SOCKET -u QS_DESKTOP_HOME -u QS_GREETER_DIR \
        XDG_RUNTIME_DIR="$runtime_dir" \
        WLR_BACKENDS=headless WLR_HEADLESS_OUTPUTS=3 WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
        sway -c "$work/sway.conf" >"$work/session.log" 2>&1) &
    session_pid=$!
    # Les deux variables : swaymsg et Quickshell.I3 lisent I3SOCK en priorité ; sans elle, ils parleraient à ta session.
    export SWAYSOCK="$runtime_dir/sway-ipc.$UID.$session_pid.sock"
    export I3SOCK="$SWAYSOCK"
    for _ in $(seq 1 50); do
        [[ -S "$SWAYSOCK" ]] && break
        pid_alive "$session_pid" || break
        sleep 0.1
    done
    if ! pid_alive "$session_pid" || [[ ! -S "$SWAYSOCK" ]]; then
        echo "La session Sway de test n'a pas démarré :" >&2
        cat "$work/session.log" >&2
        exit 2
    fi
    # Socket Wayland de la session de test (Sway le donne aux programmes qu'il lance).
    swaymsg "exec echo \$WAYLAND_DISPLAY > $(printf '%q' "$work/wayland")" >/dev/null
    for _ in $(seq 1 50); do
        [[ -s "$work/wayland" ]] && break
        pid_alive "$session_pid" || break
        sleep 0.1
    done
    wayland="$(tr -d '\r\n' < "$work/wayland" 2>/dev/null || true)"
    verify_child_session
    session_env=(-u QS_LOCK_STATE -u QS_IDLE_SOCKET -u QS_DESKTOP_HOME -u QS_GREETER_DIR
        -u HYPRLAND_INSTANCE_SIGNATURE SWAYSOCK="$SWAYSOCK" I3SOCK="$SWAYSOCK")
else
    # no_warps : comme ta config. Sinon, chaque focus d'écran du placement déplace le pointeur, et `follow_mouse` rend ensuite le
    # focus à l'écran sous lui : le focus finit sur le dernier écran visé.
    printf '%s\n' 'hl.config({ misc = { disable_hyprland_logo = true, disable_splash_rendering = true, disable_autoreload = true },' \
        '  ecosystem = { no_update_news = true, no_donation_nag = true }, animations = { enabled = false },' \
        '  cursor = { no_warps = true } })' \
        'hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1 })' >"$work/hyprland.lua"
    (exec setsid env -u HYPRLAND_INSTANCE_SIGNATURE -u SWAYSOCK -u I3SOCK -u WAYLAND_SOCKET -u DISPLAY \
        -u DBUS_SESSION_BUS_ADDRESS -u DBUS_SESSION_BUS_PID -u DBUS_SESSION_BUS_WINDOWID -u DBUS_SYSTEM_BUS_ADDRESS \
        -u QS_LOCK_STATE -u QS_IDLE_SOCKET -u QS_DESKTOP_HOME -u QS_GREETER_DIR \
        XDG_RUNTIME_DIR="$runtime_dir" AQ_BACKEND=wayland WAYLAND_DISPLAY="$parent_wayland" \
        Hyprland -c "$work/hyprland.lua" >"$work/session.log" 2>&1) &
    session_pid=$!
    instance=""
    wayland=""
    for _ in $(seq 1 50); do
        find_hypr_instance "$session_pid" && break
        pid_alive "$session_pid" || break
        sleep 0.2
    done
    if [[ -z "$instance" ]]; then
        echo "La session Hyprland de test n'a pas démarré :" >&2
        cat "$work/session.log" >&2
        exit 2
    fi
    verify_child_session
    # Fenêtre du Hyprland imbriqué rangée dans un espace spécial caché de ta session, sans changer ton focus : un mouvement de
    # souris au-dessus lui envoyait des événements de pointeur, et `follow_mouse` changeait le focus en plein test (échecs
    # aléatoires pendant que tu travaillais). Elle disparaît avec la session de test.
    window=""
    for _ in $(seq 1 10); do
        window="$(parent_hyprctl clients -j 2>/dev/null | jq -r --argjson p "$session_pid" '.[] | select(.pid == $p) | .address' | head -1 || true)"
        [[ -n "$window" ]] && break
        sleep 0.1
    done
    [[ "$window" =~ ^0x[0-9a-fA-F]+$ ]] && { parent_hyprctl dispatch "hl.dsp.window.move({ window = \"address:$window\", workspace = \"special:qs-test\", follow = false })" >/dev/null || true; }
    for _ in 1 2 3; do c_create_output; done
    sleep 0.5
    h eval 'hl.monitor({ output = "WAYLAND-1", disabled = true })' >/dev/null
    sleep 0.5
    session_env=(-u QS_LOCK_STATE -u QS_IDLE_SOCKET -u QS_DESKTOP_HOME -u QS_GREETER_DIR
        -u SWAYSOCK -u I3SOCK HYPRLAND_INSTANCE_SIGNATURE="$instance")
fi

# Disposition du bureau de référence : garde-fou avant toute modification de sortie.
mapfile -t outputs < <(output_names)
if [[ ${#outputs[@]} -ne 3 ]]; then
    echo "Nombre de sorties de test inattendu (${#outputs[@]}) : ${outputs[*]}" >&2
    exit 2
fi
for out_name in "${outputs[@]}"; do
    if [[ "$out_name" != HEADLESS-* ]]; then
        echo "Sortie non isolée détectée ($out_name) : arrêt avant toute modification." >&2
        exit 2
    fi
done
c_set_output "${outputs[0]}" 3840x2160 1.5 0x0
c_set_output "${outputs[1]}" 3440x1440 1 2560x0
c_set_output "${outputs[2]}" 3840x2160 1.5 6000x0
sleep 0.5

# Quickshell sur cette session, avec son propre bus de session (notifications, tray, lecteurs : rien n'atteint les tiens)
# et commandes matérielles/services simulées (ni NordVPN, ni logind, ni rétroéclairage, ni gamma réel).
# État à part (XDG_STATE_HOME) : les fichiers d'état de ton instance ne sont ni lus ni écrits.
# Sans gvfs : un second gvfsd lancé sur ce bus casserait le montage /run/user/$UID/gvfs de ta session (vu le 2026-10-26).
# Groupe de processus à lui (setsid, sans fork : son PID est $bus_pid), arrêté en entier à la fin.
# Cache : celui de cette config Quickshell seul est à part (copies de fonds, vignettes : by-shell) ; les autres (polices, shaders de
# Qt et du pilote) sont les tiens, en lien, pour ne pas tout reconstruire.
create_service_stubs
cache="${XDG_CACHE_HOME:-$HOME/.cache}"
mkdir -p "$work/cache/quickshell"
for d in "$cache"/* "$cache"/quickshell/*; do
    [[ -e "$d" && "${d##*/}" != quickshell && "${d##*/}" != by-shell && "${d##*/}" != crashes ]] || continue   # glob vide : ignoré
    if [[ "$d" == "$cache"/quickshell/* ]]; then ln -s "$d" "$work/cache/quickshell/"; else ln -s "$d" "$work/cache/"; fi
done
(cd "$repo" && exec setsid env "${session_env[@]}" \
    XDG_RUNTIME_DIR="$runtime_dir" WAYLAND_DISPLAY="$wayland" QT_QPA_PLATFORM=wayland GDK_BACKEND=wayland \
    QS_TEST=1 QS_SYSFS_ROOT="$work/empty-sys" \
    XDG_STATE_HOME="$work/state" XDG_CACHE_HOME="$work/cache" \
    GIO_USE_VFS=local GVFS_DISABLE_FUSE=1 PATH="$work/bin:$PATH" \
    dbus-run-session -- qs -p "$repo" >"$work/qs.log" 2>&1) &
bus_pid=$!
# Quickshell est l'enfant de dbus-run-session : c'est son PID que `qs ipc --pid` attend.
for _ in $(seq 1 50); do
    qs_pid="$(pgrep -P "$bus_pid" -x qs || true)"
    [[ -n "$qs_pid" ]] && break
    pid_alive "$bus_pid" || break
    sleep 0.1
done
[[ -n "$qs_pid" ]] || { echo "Quickshell n'a pas démarré :" >&2; cat "$work/qs.log" >&2; exit 2; }
for _ in $(seq 1 50); do
    qs ipc --pid "$qs_pid" call outputs blocks >/dev/null 2>&1 && break
    pid_alive "$qs_pid" || break
    sleep 0.2
done
qs ipc --pid "$qs_pid" call outputs blocks >/dev/null 2>&1 || { echo "Quickshell n'a pas démarré :" >&2; cat "$work/qs.log" >&2; exit 2; }
# Garde-fou : l'instance de test doit voir les écrans de la session de test, pas ceux de ta session.
for _ in $(seq 1 25); do
    seen="$(qs ipc --pid "$qs_pid" call outputs blocks | jq -r 'keys | sort | join(" ")')"
    [[ "$seen" == "$(printf '%s\n' "${outputs[@]}" | sort | xargs)" ]] && break
    sleep 0.2
done
[[ "$seen" == "$(printf '%s\n' "${outputs[@]}" | sort | xargs)" ]] || { echo "L'instance de test ne voit pas la session de test (écrans : $seen) : arrêt." >&2; exit 2; }
sleep 1   # première répartition (500 ms après le dernier changement d'écrans)

# Une fenêtre par espace occupé (comme le bureau de référence : 3 vide).
for n in 1 2 4 5 6 7 8 9; do
    c_open_window "$n"
    for _ in $(seq 1 50); do
        c_windows | jq -e --arg t "qs-test-$n" 'any(.name == $t)' >/dev/null && break
        sleep 0.1
    done
    sleep 0.2
done
# Une fenêtre qui vient d'apparaître peut encore prendre le focus (Hyprland, zenity : aucune commande de Quickshell en cause) :
# le test ne part que d'un focus stable.
for _ in $(seq 1 20); do
    c_goto 2
    sleep 0.5
    [[ "$(c_ws | jq -r '.[] | select(.focused) | .num')" == 2 ]] && break
done
sleep 1

# --- Outils -------------------------------------------------------------------------------------------
# Répartition attendue selon la règle générale (ARCHITECTURE § 3.3), calculée indépendamment du QML :
# écran principal d'abord (plus grande surface, égalité → plus à gauche ; la config de cette machine
# désigne un écran réel, absent ici), puis gauche → droite ; blocs de floor(9/n), le reste aux premiers.
expected_rule() {
    c_outs | jq -cS '
        [.[] | select(.active) | {name, x, y, area: (.width * .height)}] as $o
        | ($o | sort_by(-.area, .x) | .[0]) as $p
        | ([$p] + ($o | map(select(.name != $p.name)) | sort_by(.x, .y))) as $ord
        | ($ord | length) as $n
        | reduce range(0; $n) as $i ({next: 1, map: {}};
            ((9 / $n | floor) + (if $i < (9 % $n) then 1 else 0 end)) as $size
            | reduce range(0; $size) as $k (.; .map[(.next + $k | tostring)] = $ord[$i].name)
            | .next += $size)
        | .map'
}

actual_blocks() {
    qs ipc --pid "$qs_pid" call outputs blocks | jq -cS 'to_entries | map(.key as $o | .value[] | {(tostring): $o}) | add // {}'
}

actual_workspaces() {
    c_ws | jq -cS 'map(select(.num >= 1 and .num <= 9) | {(.num | tostring): .output}) | add // {}'
}

focused_num() { c_ws | jq -r '.[] | select(.focused) | .num'; }
visible_map() { c_ws | jq -cS 'map(select(.visible) | {(.output): .num}) | add // {}'; }
windows() { c_windows; }
# Commandes de placement envoyées depuis le démarrage (journal de l'instance de test).
placement_count() { qs log --pid "$qs_pid" | grep -c "placement des espaces" || true; }
# Commandes envoyées au compositeur : sous Hyprland toutes (focus, veille, règles HDR/VRR aussi) ; sous Sway, seul le placement est
# journalisé.
command_count() { qs log --pid "$qs_pid" | grep -cE "Compositor: (placement des espaces|actions Hyprland)" || true; }

# Vue attendue d'une configuration déjà vue : celle qu'elle avait (même règle que Outputs.qml, sans choix de l'utilisateur).
declare -A seen_views
layout_key() {
    c_outs | jq -r '[.[] | select(.active) | "\(.name)|\(.x),\(.y)|\(.width)x\(.height)"] | sort | join(";")'
}

initial_focus="$(focused_num)"
initial_windows="$(windows)"

# Mise en place : chaque fenêtre qs-test-N doit être dans l'espace N (ce qui teste déjà la correction à la création).
misplaced="$(jq -r '[.[] | select(.name != "qs-test-\(.ws)") | "\(.name)→\(.ws)"] | join(" ")' <<<"$initial_windows")"
if [[ -z "$misplaced" && "$(jq length <<<"$initial_windows")" == "8" ]]; then
    echo "OK    mise en place : 8 fenêtres, chacune dans son espace"
else
    echo "ÉCHEC mise en place : ${misplaced:-nombre de fenêtres $(jq length <<<"$initial_windows")}"
    failures=$((failures + 1))
fi
prev_visible="$(visible_map)"

# Écrans dont l'espace visible attendu n'est pas affiché : vue de cette configuration si elle a déjà existé,
# sinon vue d'avant le changement ; seulement pour les écrans présents dont cet espace est chez lui.
lost_visible() {
    local key seen
    key="$(layout_key)"
    seen="${seen_views[$key]-}"
    [[ -n "$seen" ]] || seen='{}'
    jq -rn --argjson p "$(jq -c --argjson s "$seen" '. + $s' <<<"$prev_visible")" --argjson now "$(visible_map)" --argjson e "$1" \
        --argjson outs "$(c_outs | jq -c '[.[] | select(.active) | .name]')" \
        '[$p | to_entries[] | select((.key | IN($outs[]))
            and (if (.value >= 1 and .value <= 9) then $e[(.value | tostring)] == .key else true end)
            and $now[.key] != .value) | "\(.key):\(.value)"] | join(" ")'
}

# check <libellé> <attendu> [focus attendu] [skip : ne pas contrôler les espaces visibles]
check() {
    local label="$1" expected="$2" want_focus="${3:-$initial_focus}" skip_visible="${4:-}"
    local blocks="" placed="" lost="" ok=""
    for _ in $(seq 1 30); do
        blocks="$(actual_blocks)"
        placed="$(jq -n --argjson e "$expected" --argjson a "$(actual_workspaces)" \
            '[$a | to_entries[] | select($e[.key] != .value)] | length')"
        lost=""; [[ -z "$skip_visible" ]] && lost="$(lost_visible "$expected")"
        ok=""; [[ "$blocks" == "$expected" && "$placed" == "0" && "$(focused_num)" == "$want_focus" && -z "$lost" ]] && ok=1
        [[ -n "$ok" ]] && break
        sleep 0.2
    done
    if [[ -n "$ok" ]]; then
        echo "OK    $label : $(jq -r 'to_entries | group_by(.value) | map("\(.[0].value)=\(map(.key) | join(","))") | join("  ")' <<<"$expected")  (focus $want_focus)"
    else
        echo "ÉCHEC $label"
        echo "      attendu  : $expected"
        echo "      calculé  : $blocks"
        echo "      espaces  : $(actual_workspaces)"
        echo "      focus    : $(focused_num) (attendu $want_focus)"
        echo "      visibles perdus : ${lost:-aucun}"
        failures=$((failures + 1))
    fi
    prev_visible="$(visible_map)"
    seen_views[$(layout_key)]="$prev_visible"
}

add_output() {
    local before after name
    before="$(output_names)"
    c_create_output
    after="$(output_names)"
    name="$(comm -13 <(echo "$before") <(echo "$after"))"
    echo "$name"
}

# Écrans demandés actifs : sans ce contrôle, un écran resté éteint passerait (la règle est recalculée sur l'état réel).
expect_active() {
    local want="$1" got=""
    for _ in $(seq 1 20); do
        got="$(c_outs | jq -c '[.[] | select(.active) | .name] | sort | join(" ")' | tr -d '"')"
        [[ "$got" == "$want" ]] && return 0
        sleep 0.1
    done
    echo "ÉCHEC écrans actifs : « $got » au lieu de « $want »"
    failures=$((failures + 1))
}

# --- Scénarios ------------------------------------------------------------------------------------------
left="${outputs[0]}"; center="${outputs[1]}"; right="${outputs[2]}"
echo "--- Session de test : $left (gauche), $center (centre), $right (droite)"

initial_expected="$(expected_rule)"
check "trois écrans (référence : centre 1-3, gauche 4-6, droite 7-9)" "$initial_expected"

h1="$(add_output)"
check "+ $h1 (4 écrans)" "$(expected_rule)"

h2="$(add_output)"
check "+ $h2 (5 écrans)" "$(expected_rule)"

# Espace créé depuis un autre écran que le sien : il doit rejoindre son écran, focalisé.
layout="$(expected_rule)"
focused_output="$(c_ws | jq -r '.[] | select(.focused) | .output')"
target="$(jq -r --argjson a "$(actual_workspaces)" --arg f "$focused_output" \
    '[to_entries[] | select((.key | in($a) | not) and .value != $f) | .key] | first // empty' <<<"$layout")"
if [[ -n "$target" ]]; then
    c_goto "$target"
    check "création de l'espace $target depuis $focused_output" "$layout" "$target" skip
    c_goto "$initial_focus"
    sleep 0.5
    prev_visible="$(visible_map)"
else
    echo "SAUTÉ création (aucun espace libre hors de l'écran focalisé)"
fi

c_disable "$h1"
check "$h1 désactivé" "$(expected_rule)"

c_enable "$h1"
expect_active "$(printf '%s\n' "${outputs[@]}" "$h1" "$h2" | sort | xargs)"
check "$h1 réactivé" "$(expected_rule)"

c_unplug "$h2"
check "$h2 débranché" "$(expected_rule)"

c_unplug "$h1"
check "$h1 débranché (retour à trois écrans)" "$initial_expected"

c_disable "$right"
check "écran de droite éteint (2 écrans)" "$(expected_rule)"

c_disable "$left"
check "écran de gauche éteint aussi (1 écran)" "$(expected_rule)"

c_enable "$left"
c_enable "$right"
expect_active "$(printf '%s\n' "${outputs[@]}" | sort | xargs)"
check "écrans rallumés (retour à la référence)" "$initial_expected"

# Seule fenêtre d'un espace envoyée vers un espace inexistant d'un autre écran (cas le plus courant) : l'espace naît en
# arrière-plan sur l'écran focalisé et doit rejoindre le sien sans détruire l'espace de départ, devenu vide, ni changer la vue
# de l'écran d'arrivée, ni créer d'espace parasite (revue de code du 2026-10-16, reproduit avant correction).
c_focus_output "$left"
sleep 0.5
from_ws="$(focused_num)"
count_before="$(c_ws | jq length)"
placed_before="$(placement_count)"
prev_visible="$(visible_map)"
c_move_window "$from_ws" 3
check "fenêtre seule de l'espace $from_ws envoyée vers 3 (centre)" "$initial_expected" "$from_ws"
sleep 0.5
count_after="$(c_ws | jq length)"
placed_after="$(placement_count)"
if [[ "$count_after" == "$((count_before + 1))" && "$placed_after" == "$((placed_before + 1))" ]]; then
    echo "OK    une seule correction, aucun espace parasite ($count_after espaces : les $count_before d'avant + 3)"
else
    echo "ÉCHEC $((placed_after - placed_before)) correction(s) au lieu d'une, $count_after espaces au lieu de $((count_before + 1))"
    failures=$((failures + 1))
fi
c_move_window "$from_ws" "$from_ws"
c_goto "$initial_focus"
sleep 0.5
prev_visible="$(visible_map)"

# Espace créé depuis un écran qui affichait un espace vide (Sway le détruit en le quittant) : l'écran de départ doit le
# retrouver (revue de code du 2026-10-26 : il affichait un autre de ses espaces).
left_block=($(jq -r --arg o "$left" 'to_entries | map(select(.value == $o) | .key | tonumber) | sort | .[]' <<<"$initial_expected"))
empty_ws="${left_block[2]}"
c_move_window "$empty_ws" "${left_block[0]}"
c_focus_output "$left"; c_goto "$empty_ws"
sleep 0.5
c_goto 3
check "espace 3 créé depuis $left, qui affichait $empty_ws (vide)" "$initial_expected" 3 skip
if [[ "$(visible_map | jq -r --arg o "$left" '.[$o]')" == "$empty_ws" ]]; then
    echo "OK    $left affiche toujours $empty_ws"
else
    echo "ÉCHEC $left affiche $(visible_map | jq -r --arg o "$left" '.[$o]') au lieu de $empty_ws"
    failures=$((failures + 1))
fi

# Espace seul d'un écran déplacé à la main : Sway crée sur l'écran vidé un espace bouche-trou au premier numéro libre (ici 3,
# chez lui au centre). Avant correction, le déplacer en faisait naître un autre, sans fin (revue de code du 2026-10-26).
for n in "${left_block[@]}"; do c_move_window "$n" "$empty_ws"; done
c_focus_output "$left"; c_goto "$empty_ws"
c_goto "$initial_focus"
sleep 1
placed_before="$(placement_count)"
c_focus_output "$left"; c_move_focused_ws "$right"
sleep 2
placed_after="$(placement_count)"
shown_left="$(visible_map | jq -r --arg o "$left" '.[$o]')"
if [[ "$((placed_after - placed_before))" -le 2 && " ${left_block[*]} " == *" $shown_left "* ]]; then
    echo "OK    écran vidé : $left affiche $shown_left (son bloc), $((placed_after - placed_before)) correction(s)"
else
    echo "ÉCHEC écran vidé : $left affiche $shown_left, $((placed_after - placed_before)) corrections (boucle ?)"
    failures=$((failures + 1))
fi
# Remise en état : l'espace déplacé à la main revient, chaque fenêtre dans son espace.
c_move_ws "$empty_ws" "$left"; c_focus_output "$left"
for n in "${left_block[@]}"; do c_move_window "$n" "$n"; done
c_focus_output "$left"; c_goto "$empty_ws"; c_goto "$initial_focus"
sleep 1
prev_visible="$(visible_map)"
seen_views[$(layout_key)]="$prev_visible"   # même configuration : la vue choisie ici remplace celle relevée plus haut
check "remise en état" "$initial_expected"

# L'écran focalisé (et principal) s'éteint : le compositeur déplace le focus avant Quickshell ;
# l'espace focalisé doit le rester, et la vue de chaque écran revenir au rallumage.
reference_visible="$(visible_map)"
c_disable "$center"
check "écran du centre (principal, focalisé) éteint" "$(expected_rule)"
c_enable "$center"
check "écran du centre rallumé" "$initial_expected"
if [[ "$(visible_map)" == "$reference_visible" ]]; then
    echo "OK    vue retrouvée : $(jq -r 'to_entries | map("\(.key)=\(.value)") | join(" ")' <<<"$reference_visible")"
else
    echo "ÉCHEC vue après rallumage : $(visible_map) au lieu de $reference_visible"
    failures=$((failures + 1))
fi

# Espace focalisé vide qui change d'écran (droite éteinte : le premier espace du bloc de gauche passe au centre) : il doit
# arriver au centre, focalisé, en une seule correction. Avant correction, le centre affichait d'abord son espace mémorisé :
# Sway détruisait l'espace vide, le focus final le recréait à gauche, puis une seconde correction (revue du 2026-10-27).
moving_ws="${left_block[0]}"
c_move_window "$moving_ws" "${left_block[1]}"
c_focus_output "$left"; c_goto "$moving_ws"
sleep 1
placed_before="$(placement_count)"
c_disable "$right"
check "droite éteinte, espace $moving_ws focalisé et vide" "$(expected_rule)" "$moving_ws" skip
sleep 0.5
placed_after="$(placement_count)"
moving_output="$(c_ws | jq -r --argjson n "$moving_ws" '.[] | select(.num == $n) | .output')"
if [[ "$moving_output" == "$center" && "$((placed_after - placed_before))" == "1" ]]; then
    echo "OK    espace $moving_ws au centre, une seule correction"
else
    echo "ÉCHEC espace $moving_ws sur $moving_output, $((placed_after - placed_before)) correction(s)"
    failures=$((failures + 1))
fi
c_enable "$right"
check "droite rallumée (l'espace $moving_ws focalisé retourne à gauche)" "$initial_expected" "$moving_ws" skip
c_move_window "$moving_ws" "$moving_ws"
c_goto "$initial_focus"
sleep 1
prev_visible="$(visible_map)"
seen_views[$(layout_key)]="$prev_visible"
check "remise en état" "$initial_expected"

# Fenêtre envoyée vers un espace inexistant d'un autre écran, le focus la suit (`$mod+Ctrl+N` sous Hyprland) : l'espace rejoint son
# écran, focalisé avec la fenêtre ; l'écran de départ retrouve un espace de son bloc.
c_focus_output "$left"; c_goto "${left_block[2]}"
sleep 0.5
c_move_focused_window_following 3
check "fenêtre ${left_block[2]} envoyée vers 3 (le focus suit)" "$initial_expected" 3 skip
c_goto "${left_block[2]}"
c_move_window "${left_block[2]}" "${left_block[2]}"
c_goto "$initial_focus"
sleep 1
prev_visible="$(visible_map)"
seen_views[$(layout_key)]="$prev_visible"
check "remise en état" "$initial_expected"

# Aucun écran actif (capot fermé sans écran externe) : Quickshell ne fait rien et l'instance survit ; tout revient au rallumage.
reference_visible="$(visible_map)"
placed_before="$(command_count)"
c_disable "$left"; c_disable "$right"; c_disable "$center"
sleep 1.5
blocks_none="$(qs ipc --pid "$qs_pid" call outputs blocks)"
placed_after="$(command_count)"
if [[ "$blocks_none" == "{}" && "$placed_after" == "$placed_before" ]]; then
    echo "OK    aucun écran actif : répartition vide, aucune commande"
else
    echo "ÉCHEC aucun écran actif : $blocks_none, $((placed_after - placed_before)) commande(s)"
    failures=$((failures + 1))
fi
c_enable "$center"; c_enable "$left"; c_enable "$right"
expect_active "$(printf '%s\n' "${outputs[@]}" | sort | xargs)"
check "écrans rallumés après extinction totale" "$initial_expected"
if [[ "$(visible_map)" == "$reference_visible" ]]; then
    echo "OK    vue retrouvée après extinction totale"
else
    echo "ÉCHEC vue après extinction totale : $(visible_map) au lieu de $reference_visible"
    failures=$((failures + 1))
fi

# Écran focalisé débranché avec une fenêtre (plantage de Quickshell sous Sway, 2026-11-02 : pointeur vers l'écran disparu relu).
h3="$(add_output)"
sleep 1
check "+ $h3 (écran à débrancher)" "$(expected_rule)"
h3_ws="$(jq -r --arg o "$h3" '[to_entries[] | select(.value == $o) | .key | tonumber] | min' <<<"$(expected_rule)")"
c_focus_output "$h3"; c_goto "$h3_ws"
c_move_window "$h3_ws" "$h3_ws"
sleep 1
c_unplug "$h3"
check "$h3 focalisé débranché, espace $h3_ws conservé" "$initial_expected" "$h3_ws" skip
if pid_alive "$qs_pid"; then
    echo "OK    Quickshell toujours là"
else
    echo "ÉCHEC Quickshell a planté"
    failures=$((failures + 1))
fi
c_goto "$initial_focus"
sleep 1
prev_visible="$(visible_map)"
seen_views[$(layout_key)]="$prev_visible"
check "remise en état" "$initial_expected"

# Raccourcis des configs compositeur (dotfiles/) : `$mod+N` et `$mod+Ctrl+N` passent par `qs ipc call outputs focus|moveWindow`.
# Un espace inexistant naît directement sur son écran : focalisé, à sa place, sans aucune correction après coup.
ipc() { qs ipc --pid "$qs_pid" call "$@" >/dev/null; }
c_focus_output "$left"; c_goto "${left_block[2]}"
sleep 0.5
placed_before="$(placement_count)"
ipc outputs focus 3
check "\$mod+3 depuis $left (espace 3 inexistant)" "$initial_expected" 3 skip
placed_after="$(placement_count)"
if [[ "$placed_after" == "$placed_before" ]]; then
    echo "OK    espace 3 créé au centre directement, aucune correction"
else
    echo "ÉCHEC $((placed_after - placed_before)) correction(s) après \$mod+3 : détour par $left"
    failures=$((failures + 1))
fi
# L'espace 3, vide, disparaît une fois masqué : sinon `moveWindow` prendrait la branche « espace existant ».
c_goto "$initial_focus"
c_focus_output "$left"; c_goto "${left_block[2]}"; c_focus_window "${left_block[2]}"
sleep 0.5
if c_ws | jq -e 'any(.num == 3)' >/dev/null; then
    echo "ÉCHEC l'espace 3 existe encore : le scénario suivant ne testerait pas un espace inexistant"
    failures=$((failures + 1))
fi
placed_before="$(placement_count)"
ipc outputs moveWindow 3
check "\$mod+Ctrl+3 depuis $left : fenêtre ${left_block[2]} envoyée, espace 3 inexistant" "$initial_expected" 3 skip
placed_after="$(placement_count)"
moved_ws="$(windows | jq -r --arg t "qs-test-${left_block[2]}" '.[] | select(.name == $t) | .ws')"
if [[ "$placed_after" == "$placed_before" && "$moved_ws" == 3 ]]; then
    echo "OK    fenêtre dans l'espace 3, créé au centre directement, aucune correction"
else
    echo "ÉCHEC fenêtre dans l'espace $moved_ws, $((placed_after - placed_before)) correction(s)"
    failures=$((failures + 1))
fi
# Espace existant : comme la commande native (la fenêtre y va, le focus suit).
ipc outputs moveWindow "${left_block[2]}"
check "\$mod+Ctrl+${left_block[2]} : retour vers un espace existant" "$initial_expected" "${left_block[2]}" skip
moved_ws="$(windows | jq -r --arg t "qs-test-${left_block[2]}" '.[] | select(.name == $t) | .ws')"
if [[ "$moved_ws" == "${left_block[2]}" ]]; then
    echo "OK    fenêtre revenue dans l'espace ${left_block[2]}"
else
    echo "ÉCHEC fenêtre dans l'espace $moved_ws au lieu de ${left_block[2]}"
    failures=$((failures + 1))
fi
c_goto "$initial_focus"
sleep 1
prev_visible="$(visible_map)"
seen_views[$(layout_key)]="$prev_visible"
check "remise en état" "$initial_expected"

# Début de session (scripts/desktop.sh) : chaque écran affiche le premier espace de son bloc, focus sur le principal.
c_focus_output "$left"; c_goto "${left_block[1]}"
sleep 0.5
ipc outputs home
want_home="$(jq -cS 'to_entries | group_by(.value) | map({(.[0].value): (map(.key | tonumber) | min)}) | add' <<<"$initial_expected")"
home_focus="$(jq -r --arg o "$center" '.[$o]' <<<"$want_home")"
for _ in $(seq 1 20); do [[ "$(visible_map)" == "$want_home" && "$(focused_num)" == "$home_focus" ]] && break; sleep 0.2; done
if [[ "$(visible_map)" == "$want_home" && "$(focused_num)" == "$home_focus" ]]; then
    echo "OK    début de session : $(jq -r 'to_entries | map("\(.key)=\(.value)") | join(" ")' <<<"$want_home"), focus $home_focus"
else
    echo "ÉCHEC début de session : $(visible_map), focus $(focused_num) (attendu $want_home, focus $home_focus)"
    failures=$((failures + 1))
fi
c_goto "$initial_focus"
sleep 1
prev_visible="$(visible_map)"
seen_views[$(layout_key)]="$prev_visible"
check "remise en état" "$initial_expected"

if [[ "$(windows)" == "$initial_windows" ]]; then
    echo "OK    fenêtres : $(jq length <<<"$initial_windows"), toutes dans leur espace d'origine"
else
    echo "ÉCHEC fenêtres"
    echo "      avant : $initial_windows"
    echo "      après : $(windows)"
    failures=$((failures + 1))
fi

# Pas de boucle : une répartition par changement d'écrans, plus une correction par espace créé ailleurs.
placements="$(placement_count)"
if [[ "$placements" -le 40 ]]; then
    echo "OK    commandes de placement envoyées : $placements"
else
    echo "ÉCHEC commandes de placement : $placements (boucle ?)"
    failures=$((failures + 1))
fi
