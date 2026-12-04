#!/usr/bin/env bash
# controller.sh — the three input sources: keyboard, gamepad, phone.

[[ -n ${_MLDE_CONTROLLER_SH:-} ]] && return 0
_MLDE_CONTROLLER_SH=1

ctl_menu() {
    local sel id kbd
    while true; do
        status_refresh
        id=$(prof_active_id)
        kbd=$(ctl_keyboard_enabled "$id")
        MLDE_HEADER="$(ui_dot "$([[ $kbd == true ]] && echo ok || echo off)") keyboard ${kbd}   $(ui_dot "$([[ -n $PAD_NAME ]] && echo ok || echo off)") ${PAD_NAME:-no gamepad}   $(ui_dot "$([[ $PHONE_STATE == listening ]] && echo ok || echo off)") phone ${PHONE_STATE}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row keyboard "Keyboard" "always mapped while the mapper runs · $kbd"
            ui_row gamepad "Gamepad" "stick + buttons · calibrate · test"
            ui_row phone "Phone" "touch controller in the phone browser"
            ui_row restart "Restart controller" "restart mapper only (keep Waydroid/MLBB running)"
            ui_row cal "Calibrate" "HUD · gamepad · keyboard — full or selective"
            ui_row back "Back" ""
        } | ui_menu "mlde › controller" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            keyboard) ctl_keyboard ;;
            gamepad) ctl_gamepad ;;
            phone) ctl_phone ;;
            restart) ctl_restart "$id" ;;
            cal) calibration_menu "$id" ;;
            back | "") return 0 ;;
        esac
    done
}

# --- keyboard ---------------------------------------------------------------

ctl_keyboard_enabled() {
    local cfg
    cfg=$(prof_config_path "$1") || {
        printf 'unknown'
        return 0
    }
    [[ -f $cfg ]] || {
        printf 'unknown'
        return 0
    }
    jq -r '.keyboard.enabled_by_default // true' "$cfg" 2>/dev/null || printf 'true'
}

ctl_keyboard() {
    local sel id kbd
    while true; do
        id=$(prof_active_id)
        kbd=$(ctl_keyboard_enabled "$id")
        MLDE_HEADER="keyboard ${C_BOLD}${kbd}${C_RESET}   ${C_MUTED}profile $(prof_get "$id" label) · toggle key $(ctl_toggle_key "$id")${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row bindings "Show bindings" "keys → MLBB actions"
            ui_row cal "Calibrate keys" "bind keys with the wizard"
            ui_row back "Back" ""
        } | ui_menu "mlde › controller › keyboard" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            bindings) mapper_bindings keyboard "$id" ;;
            cal) mapper_calibrate keyboard "$id"; ui_pause ;;
            back | "") return 0 ;;
        esac
    done
}

ctl_toggle_key() {
    local cfg
    cfg=$(prof_config_path "$1") || {
        printf 'KEY_F1'
        return 0
    }
    jq -r '.keyboard.toggle_key // "KEY_F1"' "$cfg" 2>/dev/null || printf 'KEY_F1'
}

# NOTE: start-time keyboard enable/disable now lives in the profile config only;
# the runtime on/off switch is the F1 key inside `mlbb-tui` (see README).

# --- gamepad ----------------------------------------------------------------

ctl_gamepad() {
    local sel id
    while true; do
        status_refresh
        id=$(prof_active_id)
        MLDE_HEADER="gamepad ${C_BOLD}${PAD_NAME:-not connected}${C_RESET}   ${C_MUTED}mapper $MAPPER_STATE · profile $(prof_get "$id" label)${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row bindings "Show bindings" "buttons and stick → MLBB actions"
            ui_row cal "Calibrate buttons" "bind stick buttons with the wizard"
            ui_row test "Test input" "dry-run, game untouched"
            ui_row raw "Raw stick debug" "evdev buttons and analog values"
            ui_row info "Controller info" "input devices in /proc/bus/input/devices"
            ui_row back "Back" ""
        } | ui_menu "mlde › controller › gamepad" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            bindings) mapper_bindings gamepad "$id" ;;
            cal) mapper_calibrate stick "$id"; ui_pause ;;
            test) mapper_test "$id"; ui_pause ;;
            raw) mapper_raw; ui_pause ;;
            info) ctl_pad_info ;;
            back | "") return 0 ;;
        esac
    done
}

ctl_pad_info() {
    ui_clear
    ui_title "Controller"
    if [[ -n $PAD_NAME ]]; then
        ui_ok "connected: $PAD_NAME"
    else
        ui_err "no controller connected"
    fi
    printf '\n  %sinput devices%s\n' "$C_ACCENT" "$C_RESET" >&2
    grep -hE '^N: Name=' /proc/bus/input/devices 2>/dev/null |
        sed 's/^N: Name=//; s/"//g' |
        grep -iE 'xbox|controller|gamepad|joystick|pad' | sed 's/^/    /' >&2 || true
    printf '\n  %smapper%s\n' "$C_ACCENT" "$C_RESET" >&2
    pgrep -af "waydroid-mlbb-mapper/(main|tui)\.py" 2>/dev/null | sed 's/^/    /' >&2 ||
        ui_note "    mapper is not running"
    ui_pause
}

# --- phone ------------------------------------------------------------------

ctl_phone() {
    local sel id
    while true; do
        status_refresh
        id=$(prof_active_id)
        MLDE_HEADER="phone ${C_BOLD}${PHONE_STATE}${C_RESET}   ${C_MUTED}http://$(local_ip):$MLDE_PHONE_PORT · profile $(prof_get "$id" label)${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row start "Start phone controller" "mlbb-mapper --phone with the active profile"
            ui_row restart "Restart phone controller" "restart mapper only (keep Waydroid/MLBB running)"
            ui_row sync "Sync USB Phone" "re-attach adb reverse on new/swapped USB phone"
            ui_row url "Show URL" "USB reverse and LAN addresses"
            ui_row stop "Stop phone controller" "stop only the phone server"
            ui_row guide "Setup steps" "USB debugging / tethering + browser"
            ui_row back "Back" ""
        } | ui_menu "mlde › controller › phone" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            start) ctl_phone_start "$id" ;;
            restart) ctl_restart "$id" ;;
            sync) ctl_phone_sync ;;
            url) ctl_phone_url ;;
            stop) ctl_phone_stop ;;
            guide) ctl_phone_guide ;;
            back | "") return 0 ;;
        esac
    done
}

ctl_restart() {
    local id=${1:-$(prof_active_id)}
    mapper_stop
    mapper_open "$id" "$(prof_mode "$id")"
    ui_pause
}

ctl_phone_start() {
    local id=${1:-$(prof_active_id)}
    mapper_open "$id" phone
    ui_note "open the URL below in the phone browser, then tap Fullscreen"
    ui_note "phone: http://$(local_ip):$MLDE_PHONE_PORT   usb: http://127.0.0.1:$MLDE_PHONE_PORT"
    ui_pause
}

ctl_phone_sync() {
    ui_clear
    ui_title "Sync USB Phone"
    if [[ -z ${MLDE_ADB:-} ]]; then
        ui_err "adb binary not found"
        ui_pause
        return 1
    fi
    local phones serial count=0
    phones=$("$MLDE_ADB" devices 2>/dev/null | awk 'NR>1 && $2=="device" && $1 !~ /^192\.168\.240\./ {print $1}')
    if [[ -z $phones ]]; then
        ui_warn "tidak ada HP USB dengan USB Debugging aktif"
        ui_pause
        return 1
    fi
    while IFS= read -r serial; do
        [[ -n $serial ]] || continue
        if timeout 5 "$MLDE_ADB" -s "$serial" reverse "tcp:$MLDE_PHONE_PORT" "tcp:$MLDE_PHONE_PORT" >/dev/null 2>&1; then
            ui_ok "adb reverse aktif untuk $serial -> http://127.0.0.1:$MLDE_PHONE_PORT"
            count=$((count + 1))
        else
            ui_warn "gagal adb reverse untuk $serial"
        fi
    done <<<"$phones"
    ((count > 0)) && ui_note "buka/refresh http://127.0.0.1:$MLDE_PHONE_PORT di browser HP"
    ui_pause
}

ctl_phone_url() {
    ui_clear
    ui_title "Phone controller URL"
    printf '  %-12s %s\n' "USB reverse" "http://127.0.0.1:$MLDE_PHONE_PORT" >&2
    printf '  %-12s %s\n' "LAN" "http://$(local_ip):$MLDE_PHONE_PORT" >&2
    printf '\n' >&2
    ui_note "USB reverse needs USB debugging on the phone; otherwise use USB tethering / LAN."
    ui_note "the phone shows a black screen with MLBB button guides while the game renders here."
    ui_pause
}

ctl_phone_stop() {
    local pids
    pids=$(pgrep -f "main\.py.*--phone" 2>/dev/null || true)
    if [[ -z $pids ]]; then
        ui_warn "phone controller is not running"
        ui_pause
        return 0
    fi
    ui_confirm "Stop the phone controller? (the game stays open)" || return 0
    # shellcheck disable=SC2086
    kill $pids >/dev/null 2>&1 || true
    sleep 0.5
    ui_ok "phone controller stopped"
    ui_pause
}

ctl_phone_guide() {
    ui_clear
    ui_title "Phone as touch controller"
    printf '  1. connect the phone by USB and enable USB debugging (or USB tethering)\n' >&2
    printf '  2. start: Controller → Phone → Start phone controller\n' >&2
    printf '  3. open %shttp://127.0.0.1:%s%s on the phone\n' "$C_ACCENT" "$MLDE_PHONE_PORT" "$C_RESET" >&2
    printf '  4. tap %sFullscreen%s — the phone turns black with MLBB button guides\n' "$C_ACCENT" "$C_RESET" >&2
    printf '  5. the game keeps rendering on this laptop; the phone only sends touches\n' >&2
    printf '\n' >&2
    ui_note "keyboard and gamepad keep working at the same time."
    printf '\n' >&2
    ui_note "if the page does not load, try the LAN address from 'Show URL'."
    ui_pause
}
