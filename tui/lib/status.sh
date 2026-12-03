#!/usr/bin/env bash
# status.sh — read-only probes for Waydroid, Sunshine, controller, ADB and mlbb-mapper.

[[ -n ${_MLDE_STATUS_SH:-} ]] && return 0
_MLDE_STATUS_SH=1

MLDE_ADB="${MLDE_ADB:-$HOME/android-sdk/platform-tools/adb}"
[[ -x $MLDE_ADB ]] || MLDE_ADB=$(command -v adb 2>/dev/null || true)
MLDE_SUNSHINE_CONF="${MLDE_SUNSHINE_CONF:-$HOME/.config/sunshine/sunshine.conf}"
MLDE_MLBB_PKG="com.mobile.legends"
MLDE_MAPPER_DIR="${MLDE_MAPPER_DIR:-$HOME/.config/waydroid-mlbb-mapper}"
MLDE_MAPPER_BIN=$(command -v mlbb-mapper 2>/dev/null || true)
MLDE_CAL_BIN=$(command -v mlbb-calibrate 2>/dev/null || true)
MLDE_TUI_BIN=$(command -v mlbb-tui 2>/dev/null || true)
MLDE_PHONE_PORT="${MLDE_PHONE_PORT:-8765}"

# local_ip — first non-loopback IPv4 of the default route
local_ip() {
    local ip
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null |
        awk '{for (i = 1; i <= NF; i++) if ($i == "src") {print $(i + 1); exit}}')
    [[ -n $ip ]] || ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    printf '%s' "${ip:-unknown}"
}

status_refresh() {
    status_waydroid
    status_sunshine
    status_pad
    status_adb
    status_mapper
}

status_waydroid() {
    local out
    out=$(timeout 3 waydroid status 2>/dev/null || true)
    WD_SESSION=$(sed -n 's/^Session:[[:space:]]*//p' <<<"$out" | head -1)
    WD_CONTAINER=$(sed -n 's/^Container:[[:space:]]*//p' <<<"$out" | head -1)
    WD_IP=$(sed -n 's/^IP address:[[:space:]]*//p' <<<"$out" | head -1)
    [[ -n $WD_SESSION ]] || WD_SESSION="unknown"
    [[ -n $WD_CONTAINER ]] || WD_CONTAINER="unknown"
    [[ -n $WD_IP ]] || WD_IP="-"
}

status_sunshine() {
    SUN_PID=$(pgrep -x sunshine 2>/dev/null | head -1)
    SUN_PORT=$(sed -n 's/^[[:space:]]*port[[:space:]]*=[[:space:]]*//p' "$MLDE_SUNSHINE_CONF" 2>/dev/null | head -1)
    SUN_PORT=${SUN_PORT:-47989}
    if [[ -n $SUN_PID ]]; then
        if ss -ltnH "sport = :$SUN_PORT" 2>/dev/null | grep -q .; then
            SUN_STATE="listening"
        else
            SUN_STATE="no-port"
        fi
    else
        SUN_STATE="stopped"
    fi
}

status_pad() {
    PAD_NAME=""
    if command -v bluetoothctl >/dev/null 2>&1; then
        PAD_NAME=$(timeout 2 bluetoothctl devices Connected 2>/dev/null |
            sed -n 's/^Device [0-9A-F:]* \(.*\)$/\1/p' |
            grep -iE 'controller|gamepad|pad|joystick' | head -1)
    fi
    if [[ -z $PAD_NAME ]]; then
        local js
        js=$(compgen -G '/dev/input/by-id/*joystick*' 2>/dev/null | head -1)
        [[ -n $js ]] && PAD_NAME="usb/bt joystick"
    fi
}

status_mapper() {
    MAPPER_PID=$(pgrep -f "waydroid-mlbb-mapper/(main|tui)\.py" 2>/dev/null | head -1)
    if [[ -n $MAPPER_PID ]]; then
        MAPPER_STATE="running"
    else
        MAPPER_STATE="stopped"
    fi
    if ss -ltnH "sport = :$MLDE_PHONE_PORT" 2>/dev/null | grep -q .; then
        PHONE_STATE="listening"
    else
        PHONE_STATE="off"
    fi
}

status_adb() {
    ADB_DEV=""
    ADB_PHONE=""
    [[ -n $MLDE_ADB ]] || return 0
    local out
    out=$(timeout 3 "$MLDE_ADB" devices 2>/dev/null || true)
    if [[ -n $WD_IP && $WD_IP != "-" ]]; then
        ADB_DEV=$(awk -v ip="$WD_IP:5555" '$1==ip && $2=="device"{print $1}' <<<"$out")
    fi
    if [[ -z $ADB_DEV ]]; then
        ADB_DEV=$(awk 'NR>1 && $2=="device" && $1 ~ /^192\.168\.240\.[0-9]+:5555$/{print $1}' <<<"$out" | head -1)
    fi
    ADB_PHONE=$(awk 'NR>1 && $2=="device" && $1 !~ /^192\.168\.240\./{print $1}' <<<"$out" | head -1)
}

# status_header — three-line header for the main menu
status_header() {
    local line1 line2 line3 active
    active=$(prof_active_label 2>/dev/null || printf 'phone')
    if [[ $WD_SESSION == "RUNNING" ]]; then
        line1="$(ui_dot ok) ${C_BOLD}Waydroid${C_RESET}  running   ${C_MUTED}$WD_IP${C_RESET}"
    else
        line1="$(ui_dot off) ${C_BOLD}Waydroid${C_RESET}  ${C_ERR}${WD_SESSION}${C_RESET}"
    fi
    line2="$(ui_dot "$([[ $MAPPER_STATE == running ]] && echo ok || echo off)") ${C_BOLD}Mapper${C_RESET}  $MAPPER_STATE   ${C_MUTED}profile: ${active}${C_RESET}"
    if [[ -n $PAD_NAME ]]; then
        line3="$(ui_dot ok) ${C_BOLD}Controller${C_RESET}  ${PAD_NAME}   ${C_MUTED}phone: $PHONE_STATE${C_RESET}"
    else
        line3="$(ui_dot off) ${C_BOLD}Controller${C_RESET}  not connected   ${C_MUTED}phone: $PHONE_STATE${C_RESET}"
    fi
    printf '%s\n%s\n%s' "$line1" "$line2" "$line3"
}

status_detail() {
    printf '%sWaydroid%s\n' "$C_ACCENT" "$C_RESET"
    printf '  session    %s\n' "$WD_SESSION"
    printf '  container  %s\n' "$WD_CONTAINER"
    printf '  ip         %s\n\n' "$WD_IP"
    printf '%sMapper%s\n' "$C_ACCENT" "$C_RESET"
    printf '  state      %s\n' "$MAPPER_STATE"
    printf '  profile    %s\n' "$(prof_active_label 2>/dev/null || printf 'phone')"
    printf '  config     %s\n' "$(prof_active_config 2>/dev/null || printf '—')"
    printf '  phone      %s :%s\n\n' "$PHONE_STATE" "$MLDE_PHONE_PORT"
    printf '%sController%s\n' "$C_ACCENT" "$C_RESET"
    printf '  device     %s\n\n' "${PAD_NAME:-—}"
    printf '%sADB%s\n' "$C_ACCENT" "$C_RESET"
    printf '  target     %s\n' "${ADB_DEV:-—}"
}

# status_cache_write — persist probe results so the fzf preview pane stays instant
status_cache_write() {
    local f="${MLDE_ROOT:-.}/data/.status"
    mkdir -p "$(dirname "$f")"
    {
        printf 'WD_SESSION=%q\n' "${WD_SESSION:-}"
        printf 'WD_CONTAINER=%q\n' "${WD_CONTAINER:-}"
        printf 'WD_IP=%q\n' "${WD_IP:-}"
        printf 'SUN_PID=%q\n' "${SUN_PID:-}"
        printf 'SUN_PORT=%q\n' "${SUN_PORT:-}"
        printf 'SUN_STATE=%q\n' "${SUN_STATE:-}"
        printf 'PAD_NAME=%q\n' "${PAD_NAME:-}"
        printf 'MAPPER_PID=%q\n' "${MAPPER_PID:-}"
        printf 'MAPPER_STATE=%q\n' "${MAPPER_STATE:-}"
        printf 'PHONE_STATE=%q\n' "${PHONE_STATE:-}"
        printf 'ADB_DEV=%q\n' "${ADB_DEV:-}"
    } >"$f"
}

status_cache_load() {
    local f="${MLDE_ROOT:-.}/data/.status"
    [[ -f $f ]] || return 1
    # shellcheck disable=SC1090
    source "$f"
    return 0
}
