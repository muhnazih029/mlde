#!/usr/bin/env bash
# actions.sh — play, performance and system actions.

[[ -n ${_MLDE_ACTIONS_SH:-} ]] && return 0
_MLDE_ACTIONS_SH=1

# --- helpers ---------------------------------------------------------------

adb_run() {
    [[ -n ${MLDE_ADB:-} && -n ${ADB_DEV:-} ]] || return 1
    if [[ $ADB_DEV != 192.168.240.*:* && ( -z ${WD_IP:-} || $ADB_DEV != "${WD_IP}:5555" ) ]]; then
        ui_err "refusing adb_run on non-Waydroid device: $ADB_DEV"
        return 1
    fi
    timeout 15 "$MLDE_ADB" -s "$ADB_DEV" "$@"
}

adb_ensure() {
    status_refresh
    if [[ -z $ADB_DEV && -n $WD_IP && $WD_IP != "-" ]]; then
        ui_note "connecting adb to ${WD_IP}:5555 ..."
        local i
        for i in $(seq 1 10); do
            timeout 5 "$MLDE_ADB" connect "${WD_IP}:5555" >/dev/null 2>&1 || true
            status_refresh
            [[ -n $ADB_DEV ]] && break
            sleep 1.5
        done
    fi
    [[ -n $ADB_DEV ]]
}

waydroid_ensure() {
    status_refresh
    if [[ $WD_SESSION != "RUNNING" ]]; then
        ui_note "starting waydroid session ..."
        nohup waydroid session start >/tmp/mlde-waydroid.log 2>&1 &
        local i
        for i in $(seq 1 40); do
            sleep 0.5
            status_refresh
            [[ $WD_SESSION == "RUNNING" ]] && break
        done
    fi
    [[ $WD_SESSION == "RUNNING" ]]
}

niri_window_id() {
    local match=$1
    command -v niri >/dev/null 2>&1 || return 1
    niri msg windows 2>/dev/null | awk -v m="$match" '
        /^Window ID / { id=$3; sub(":", "", id) }
        /App ID: / { if (index($0, m) > 0) last=id }
        END { if (last) print last }
    '
}

niri_float_mlbb() {
    local w=${1:-1366} h=${2:-614} id
    id=$(niri_window_id "waydroid.com.mobile.legends") || {
        ui_warn "MLBB window not found in niri"
        return 1
    }
    timeout 10 niri msg action move-window-to-floating --id "$id" >/dev/null 2>&1 || true
    timeout 10 niri msg action set-window-width --id "$id" "$w" >/dev/null 2>&1 || true
    timeout 10 niri msg action set-window-height --id "$id" "$h" >/dev/null 2>&1 || true
    ui_ok "MLBB window floated at ${w}x${h} (id $id)"
}

open_terminal() {
    local title=$1
    shift
    if command -v kitty >/dev/null 2>&1; then
        kitty --title "$title" "$@" >/dev/null 2>&1 &
    elif command -v foot >/dev/null 2>&1; then
        foot -T "$title" "$@" >/dev/null 2>&1 &
    elif command -v alacritty >/dev/null 2>&1; then
        alacritty -t "$title" -e "$@" >/dev/null 2>&1 &
    else
        ui_warn "no terminal emulator found; running inline"
        "$@"
    fi
}

# --- play ------------------------------------------------------------------

play_menu() {
    local sel
    while true; do
        status_refresh
        MLDE_HEADER="$(ui_dot "$([[ $WD_SESSION == RUNNING ]] && echo ok || echo off)") Waydroid ${WD_SESSION}   ${C_MUTED}profile $(prof_active_label) · adb ${ADB_DEV:-—}${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            prof_rows
            ui_row float "Float window" "re-float the active profile size"
            ui_row reset "Reset size" "wm size reset"
            ui_row stop "Stop MLBB" "am force-stop"
            ui_row back "Back" ""
        } | ui_menu "mlde › play" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            float)
                niri_float_mlbb "$(prof_width "$(prof_active_id)")" "$(prof_height "$(prof_active_id)")" || true
                ui_pause
                ;;
            reset) play_reset ;;
            stop) perf_kill ;;
            back | "") return 0 ;;
            *) prof_play "${sel%%$'\t'*}" ;;
        esac
    done
}

play_reset() {
    ui_confirm "Reset the Android surface to the device default?" || return 0
    if adb_ensure; then
        adb_run shell wm size reset >/dev/null 2>&1
        ui_ok "android surface reset"
    else
        ui_err "adb not connected"
    fi
    ui_pause
}

# --- performance -----------------------------------------------------------

act_perf() {
    local sel
    while true; do
        status_refresh
        MLDE_HEADER="load $(cut -d' ' -f1-3 /proc/loadavg)   mem $(free -h 2>/dev/null | awk '/^Mem:/{print $3"/"$2}')"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row load "System load" "uptime + top CPU processes"
            ui_row anim "Toggle Android animations" "window/transition/animator scale"
            ui_row touches "Toggle show touches" "draws touch points on screen"
            ui_row kill "Force stop MLBB" "adb am force-stop"
            ui_row battery "Android battery" "dumpsys battery"
            ui_row back "Back" ""
        } | ui_menu "mlde › performance" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            load) perf_load ;;
            anim) perf_anim ;;
            touches) perf_touches ;;
            kill) perf_kill ;;
            battery) perf_battery ;;
            back | "") return 0 ;;
        esac
    done
}

perf_load() {
    ui_clear
    ui_title "System load"
    uptime >&2
    printf '\n' >&2
    ps -eo pcpu,pmem,comm --sort=-pcpu | head -8 >&2
    printf '\n' >&2
    if pgrep -f "ds:UnityKillsMe" >/dev/null 2>&1; then
        ui_note "MLBB native thread is running (expected during gameplay)"
    fi
    ui_pause
}

perf_anim() {
    adb_ensure || {
        ui_err "adb not connected"
        ui_pause
        return 1
    }
    local cur target=0
    cur=$(adb_run shell settings get global window_animation_scale 2>/dev/null | tr -d '\r')
    [[ $cur == "0" || $cur == "0.0" ]] && target=1
    adb_run shell settings put global window_animation_scale "$target" >/dev/null 2>&1
    adb_run shell settings put global transition_animation_scale "$target" >/dev/null 2>&1
    adb_run shell settings put global animator_duration_scale "$target" >/dev/null 2>&1
    ui_ok "animations scale set to $target"
    ui_pause
}

perf_touches() {
    adb_ensure || {
        ui_err "adb not connected"
        ui_pause
        return 1
    }
    local cur target=1
    cur=$(adb_run shell settings get system show_touches 2>/dev/null | tr -d '\r')
    [[ $cur == "1" ]] && target=0
    adb_run shell settings put system show_touches "$target" >/dev/null 2>&1
    ui_ok "show_touches = $target"
    ui_pause
}

perf_kill() {
    ui_confirm "Force stop MLBB?" || return 0
    adb_ensure || {
        ui_err "adb not connected"
        ui_pause
        return 1
    }
    adb_run shell am force-stop "$MLDE_MLBB_PKG" >/dev/null 2>&1
    ui_ok "MLBB stopped"
    ui_pause
}

act_stop_all() {
    ui_confirm "Stop mapper, MLBB, dan Waydroid session?" || return 0
    mapper_stop
    status_refresh
    if [[ -n ${ADB_DEV:-} ]]; then
        adb_run shell am force-stop "$MLDE_MLBB_PKG" >/dev/null 2>&1 || true
    fi
    waydroid session stop >/dev/null 2>&1 || true
    ui_ok "mapper, MLBB, dan Waydroid dihentikan"
    ui_pause
}

perf_battery() {
    adb_ensure || {
        ui_err "adb not connected"
        ui_pause
        return 1
    }
    ui_clear
    ui_title "Android battery"
    adb_run shell dumpsys battery 2>/dev/null | sed -n '1,14p' >&2
    ui_pause
}

# --- system ----------------------------------------------------------------

act_system() {
    local sel
    while true; do
        status_refresh
        MLDE_HEADER="$(ui_dot "$([[ $WD_SESSION == RUNNING ]] && echo ok || echo off)") waydroid $WD_SESSION   adb ${ADB_DEV:-—}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row float "Float MLBB window" "active profile size"
            ui_row reset "Reset Waydroid size" "wm size reset (Waydroid only)"
            ui_row adb "ADB connect" "connect to ${WD_IP}:5555"
            ui_row adbdisc "ADB disconnect" "drop the current adb link"
            ui_row restart "Restart Waydroid" "session stop + start"
            ui_row stopall "Stop all" "stop mapper + MLBB + Waydroid"
            ui_row logcat "MLBB logcat" "tail android logs"
            ui_row logs "Waydroid logs" "journal for the container service"
            ui_row open "Open data folder" "layouts, exports, cache"
            ui_row back "Back" ""
        } | ui_menu "mlde › system" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            float) niri_float_mlbb "$(prof_width "$(prof_active_id)")" "$(prof_height "$(prof_active_id)")" || true; ui_pause ;;
            reset) play_reset ;;
            adb) sys_adb ;;
            adbdisc) sys_adb_disconnect ;;
            restart) sys_restart ;;
            stopall) act_stop_all ;;
            logcat) sys_logcat ;;
            logs) sys_logs ;;
            open) open_terminal "mlde · data" bash -lc "ls -R '$MLDE_ROOT/data'; exec bash" ;;
            back | "") return 0 ;;
        esac
    done
}

sys_adb() {
    status_refresh
    ui_note "connecting to ${WD_IP}:5555 ..."
    "$MLDE_ADB" connect "${WD_IP}:5555" >&2 2>&1
    ui_pause
}

sys_adb_disconnect() {
    status_refresh
    "$MLDE_ADB" disconnect "${WD_IP}:5555" >&2 2>&1
    ui_pause
}

sys_restart() {
    ui_confirm "Restart the waydroid session? MLBB will close." || return 0
    ui_note "stopping session ..."
    waydroid session stop >/dev/null 2>&1 || true
    sleep 2
    ui_note "starting session ..."
    waydroid_ensure && ui_ok "session running (${WD_IP})" || ui_err "session failed to start"
    ui_pause
}

sys_logcat() {
    adb_ensure || {
        ui_err "adb not connected"
        ui_pause
        return 1
    }
    open_terminal "mlde · logcat" bash -lc "\"$MLDE_ADB\" -s '$ADB_DEV' logcat | grep -i --line-buffered 'legends\\|unity'"
    ui_ok "logcat opened in a new window"
    ui_pause
}

sys_logs() {
    ui_clear
    ui_title "Waydroid logs"
    journalctl -u waydroid-container --no-pager -n 30 2>/dev/null >&2 || ui_note "no journal access"
    ui_pause
}
