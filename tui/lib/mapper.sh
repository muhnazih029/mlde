#!/usr/bin/env bash
# mapper.sh — bridge between the TUI and the mlbb-mapper tool.
#
# It never reimplements input mapping: it builds the right command line for the
# selected profile and opens it in a terminal window.

[[ -n ${_MLDE_MAPPER_SH:-} ]] && return 0
_MLDE_MAPPER_SH=1

mapper_bin() {
    if [[ -n ${MLDE_MAPPER_BIN:-} ]]; then
        printf '%s' "$MLDE_MAPPER_BIN"
    elif [[ -n ${MLDE_REPO:-} && -f $MLDE_REPO/main.py ]]; then
        printf 'python3 %q' "$MLDE_REPO/main.py"
    else
        return 1
    fi
}

# mapper_cmd <profile-id> <tui|mapper|phone> — print a shell command line
mapper_cmd() {
    local id=$1 mode=${2:-tui} cfg bin
    cfg=$(prof_config_path "$id") || return 1
    bin=$(mapper_bin) || return 1
    case $mode in
        all) printf '%s --with-phone --config %q' "$bin" "$cfg" ;;
        tui) printf '%s --tui --config %q' "$bin" "$cfg" ;;
        mapper) printf '%s --config %q' "$bin" "$cfg" ;;
        phone) printf '%s --phone --config %q' "$bin" "$cfg" ;;
        *)
            printf '%s --with-phone --config %q' "$bin" "$cfg"
            ;;
    esac
}

# mapper_cmd_short <profile-id> [mode] — compact label for previews
mapper_cmd_short() {
    local id=$1 mode=${2:-$(prof_mode "$1")} cfg
    cfg=$(basename "$(prof_config_path "$id")" 2>/dev/null) || return 1
    case $mode in
        all) printf 'mlbb-mapper --with-phone --config %s' "$cfg" ;;
        tui) printf 'mlbb-mapper --tui --config %s' "$cfg" ;;
        mapper) printf 'mlbb-mapper --config %s' "$cfg" ;;
        phone) printf 'mlbb-mapper --phone --config %s' "$cfg" ;;
        *) printf 'mlbb-mapper --with-phone --config %s' "$cfg" ;;
    esac
}

mapper_pids() {
    pgrep -f "waydroid-mlbb-mapper/(main|tui)\.py" 2>/dev/null
}

mapper_stop() {
    local pids i
    pids=$(mapper_pids)
    if [[ -n $pids ]]; then
        # shellcheck disable=SC2086
        kill $pids >/dev/null 2>&1 || true
        for i in 1 2 3 4 5; do
            sleep 0.4
            [[ -z $(mapper_pids) ]] && break
        done
        pids=$(mapper_pids)
        # shellcheck disable=SC2086
        [[ -n $pids ]] && kill -9 $pids >/dev/null 2>&1 || true
    fi
    if [[ -n ${MLDE_ADB:-} && ${ADB_DEV:-} == 192.168.240.*:* ]]; then
        timeout 3 "$MLDE_ADB" -s "$ADB_DEV" forward --remove tcp:27183 >/dev/null 2>&1 || true
    fi
    return 0
}

mapper_open() {
    local id=${1:-$(prof_active_id)} mode=${2:-$(prof_mode "$id")}
    local cfg cmd
    if [[ -n $(mapper_pids) ]]; then
        ui_warn "a mapper is already running (pid $(mapper_pids | head -1))"
        ui_confirm "Stop it and start a new one with this profile?" || {
            ui_note "keeping the running mapper"
            return 0
        }
        mapper_stop
    fi
    cfg=$(prof_config_path "$id") || {
        ui_err "profile $id has no config file"
        ui_pause
        return 1
    }
    if [[ ! -f $cfg ]]; then
        ui_err "config not found: $cfg"
        ui_note "pick another profile in Profiles, or create $cfg"
        ui_pause
        return 1
    fi
    cmd=$(mapper_cmd "$id" "$mode") || {
        ui_err "mlbb-mapper not found"
        ui_pause
        return 1
    }
    open_terminal "mlde · $(prof_get "$id" label)" \
        bash -lc "$cmd; printf '\n[exited] press enter to close\n'; read -r _"
    ui_ok "mapper started · profile ${id} · mode ${mode}"
}

mapper_calibrate() {
    local kind=$1 id=${2:-$(prof_active_id)} cfg cmd
    if [[ -n $(mapper_pids) ]]; then
        ui_note "stopping the running mapper before calibration ..."
        mapper_stop
    fi
    cfg=$(prof_config_path "$id") || {
        ui_err "profile $id has no config file"
        ui_pause
        return 1
    }
    case $kind in
        hud)
            [[ -n ${MLDE_CAL_BIN:-} ]] || {
                ui_err "mlbb-calibrate not found"
                ui_pause
                return 1
            }
            cmd="$MLDE_CAL_BIN --config $(printf '%q' "$cfg")"
            ;;
        stick)
            cmd="$(mapper_bin) --calibrate-stick --config $(printf '%q' "$cfg")"
            ;;
        keyboard)
            cmd="$(mapper_bin) --calibrate-keyboard --config $(printf '%q' "$cfg")"
            ;;
        *) return 1 ;;
    esac
    open_terminal "mlde · calibrate $kind" \
        bash -lc "$cmd; printf '\n[exited] press enter to close\n'; read -r _"
    ui_ok "$kind calibration window opened"
}

mapper_test() {
    local id=${1:-$(prof_active_id)} cfg
    cfg=$(prof_config_path "$id") || return 1
    open_terminal "mlde · test input" \
        bash -lc "$(mapper_bin) --test-input --config $(printf '%q' "$cfg"); printf '\n[exited] press enter to close\n'; read -r _"
    ui_ok "dry-run opened — it prints touch events without touching the game"
}

mapper_raw() {
    open_terminal "mlde · raw stick" \
        bash -lc "$(mapper_bin) --raw-stick; printf '\n[exited] press enter to close\n'; read -r _"
    ui_ok "raw input window opened"
}

# mapper_bindings <keyboard|gamepad> [profile-id] — paged table from the config
mapper_bindings() {
    local kind=$1 id=${2:-$(prof_active_id)} cfg out
    cfg=$(prof_config_path "$id") || return 1
    [[ -f $cfg ]] || {
        ui_err "config not found: $cfg"
        ui_pause
        return 1
    }
    case $kind in
        keyboard)
            out=$(
                jq -r '
                    .keyboard as $k |
                    (($k.move_keys // {}) | to_entries[] | "move \(.key)  →  \(.value)"),
                    (($k.aim_keys // {}) | to_entries[] | "aim  \(.key)  →  \(.value)"),
                    (($k.bindings // {}) | to_entries[] | "bind \(.key)  →  \(.value)"),
                    "toggle \($k.toggle_key // "KEY_F1")  →  enable/disable"
                ' "$cfg"
            )
            ;;
        gamepad)
            out=$(
                jq -r '
                    .gamepad as $g |
                    (($g.bindings // {}) | to_entries[] | "btn  \(.key)  →  \(.value)"),
                    (($g.mod_bindings // {}) | to_entries[] | "mod  \(.key)  →  \(.value)"),
                    "stick  left \($g.left_deadzone // "?")  right \($g.right_deadzone // "?")  aim \($g.skill_aim_radius_norm // "?")"
                ' "$cfg"
            )
            ;;
        *) return 1 ;;
    esac
    MLDE_HEADER="$kind   ${C_MUTED}$(basename "$cfg")${C_RESET}"
    MLDE_FOOTER=$(ui_footer "esc back   ↑↓ scroll   q quit")
    MLDE_QQUIT=1
    printf '%s\n' "$out" | ui_pager "bindings · $kind"
    MLDE_QQUIT=0
}

mapper_stop_and_report() {
    if [[ -z $(mapper_pids) ]]; then
        ui_warn "mapper is not running"
        ui_pause
        return 0
    fi
    ui_confirm "Stop the mapper?" || return 0
    mapper_stop
    ui_ok "mapper stopped"
    ui_pause
}

# --- calibration ------------------------------------------------------------

MLDE_STICK_ACTIONS=(
    basic_attack minion_attack turret_attack skill1 skill2 skill3 spell
    cancel_or_mod cancel_cast recall regen shop scoreboard
)
MLDE_KB_ACTIONS=(
    up down left right basic_attack skill1 skill2 skill3 spell cancel_cast
    minion_attack turret_attack recall regen upgrade1 upgrade2 upgrade3
    shop scoreboard settings toggle_key
)

mapper_hud_keys() {
    local cfg
    cfg=$(prof_config_path "${1:-$(prof_active_id)}") || return 1
    jq -r '.hud | keys[]' "$cfg" 2>/dev/null ||
        printf '%s\n' basic_attack skill1 skill2 skill3 spell recall regen \
            joystick_center minion_attack turret_attack upgrade1 upgrade2 upgrade3
}

# mapper_calibrate_select <hud|stick|keyboard> [profile-id]
mapper_calibrate_select() {
    local kind=$1 id=${2:-$(prof_active_id)} cfg chosen cmd
    cfg=$(prof_config_path "$id") || {
        ui_err "profile $id has no config file"
        ui_pause
        return 1
    }
    [[ -f $cfg ]] || {
        ui_err "config not found: $cfg"
        ui_pause
        return 1
    }
    if [[ -n $(mapper_pids) ]]; then
        ui_note "stopping the running mapper before calibration ..."
        mapper_stop
    fi

    case $kind in
        hud)
            [[ -n ${MLDE_CAL_BIN:-} ]] || {
                ui_err "mlbb-calibrate not found"
                ui_pause
                return 1
            }
            local rows
            rows=$(jq -r '.hud | to_entries[] | "\(.key)\t\(.key)  \(.value[0]),\(.value[1])"' "$cfg")
            chosen=$(printf '%s\n' "$rows" | ui_menu "calibrate HUD · pick points" "" --multi |
                cut -f1 | tr '\n' ' ')
            [[ -n ${chosen// /} ]] || return 0
            cmd="$MLDE_CAL_BIN --config $(printf '%q' "$cfg") --only $chosen"
            ;;
        stick)
            local rows="" a
            for a in "${MLDE_STICK_ACTIONS[@]}"; do
                rows+="$a"$'\t'"$a"$'\n'
            done
            chosen=$(printf '%s' "$rows" | ui_menu "calibrate gamepad · pick actions" "" --multi |
                cut -f1 | tr '\n' ' ')
            [[ -n ${chosen// /} ]] || return 0
            cmd="$(mapper_bin) --calibrate-stick --config $(printf '%q' "$cfg") --only $chosen"
            ;;
        keyboard)
            local rows="" a
            for a in "${MLDE_KB_ACTIONS[@]}"; do
                rows+="$a"$'\t'"$a"$'\n'
            done
            chosen=$(printf '%s' "$rows" | ui_menu "calibrate keyboard · pick keys" "" --multi |
                cut -f1 | tr '\n' ' ')
            [[ -n ${chosen// /} ]] || return 0
            cmd="$(mapper_bin) --calibrate-keyboard --config $(printf '%q' "$cfg") --only $chosen"
            ;;
        *) return 1 ;;
    esac

    open_terminal "mlde · calibrate $kind" \
        bash -lc "$cmd; printf '\n[exited] press enter to close\n'; read -r _"
    ui_ok "$kind calibration opened"
}

mapper_hud_show() {
    local cfg out
    cfg=$(prof_config_path "${1:-$(prof_active_id)}") || return 1
    out=$(jq -r '.hud | to_entries[] | "\(.key)\t\(.value[0])\t\(.value[1])"' "$cfg" |
        awk -F'\t' '{ printf "%-18s %.4f  %.4f\n", $1, $2, $3 }')
    MLDE_HEADER="HUD points   ${C_MUTED}$(basename "$cfg")${C_RESET}"
    MLDE_FOOTER=$(ui_footer "esc back   ↑↓ scroll   q quit")
    MLDE_QQUIT=1
    printf '%s\n' "$out" | ui_pager "HUD coordinates"
    MLDE_QQUIT=0
}

calibration_menu() {
    local cal_id=${1:-$(prof_active_id)} sel id
    while true; do
        id=$cal_id
        MLDE_HEADER="calibrate   ${C_MUTED}profile: $(prof_get "$id" label) · $(basename "$(prof_config_path "$id")")${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row hud "HUD · all points" "mlbb-calibrate, click every button"
            ui_row hudpick "HUD · choose points" "mlbb-calibrate --only ..."
            ui_row stick "Gamepad · all buttons" "mlbb-mapper --calibrate-stick"
            ui_row stickpick "Gamepad · choose actions" "select only the buttons you need"
            ui_row kb "Keyboard · all keys" "mlbb-mapper --calibrate-keyboard"
            ui_row kbpick "Keyboard · choose keys" "select only the keys you need"
            ui_row show "Show HUD points" "current normalized coordinates"
            ui_row back "Back" ""
        } | ui_menu "mlde › calibrate" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            hud) mapper_calibrate hud "$id"; ui_pause ;;
            hudpick) mapper_calibrate_select hud "$id" ;;
            stick) mapper_calibrate stick "$id"; ui_pause ;;
            stickpick) mapper_calibrate_select stick "$id" ;;
            kb) mapper_calibrate keyboard "$id"; ui_pause ;;
            kbpick) mapper_calibrate_select keyboard "$id" ;;
            show) mapper_hud_show "$id" ;;
            back | "") return 0 ;;
        esac
    done
}

mapper_menu() {
    local sel id
    while true; do
        status_refresh
        id=$(prof_active_id)
        MLDE_HEADER="$(ui_dot "$([[ $MAPPER_STATE == running ]] && echo ok || echo off)") mapper $MAPPER_STATE   ${C_MUTED}profile: $(prof_get "$id" label) · $(prof_mode "$id")${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit   / search")
        MLDE_QQUIT=1
        sel=$({
            ui_row tui "Open mapper TUI" "edit buttons, sticks, phone mode"
            ui_row stop "Stop mapper" "release the touch client"
            ui_row test "Test input" "dry-run touch events, game untouched"
            ui_row raw "Raw stick debug" "print evdev buttons and analog values"
            ui_row kb "Keyboard bindings" "table from the active config"
            ui_row pad "Gamepad bindings" "table from the active config"
            ui_row map "ASCII map" "keybind layout plotted on 1366x614"
            ui_row data "Keybind data" "JSON layouts · export antimicrox / sheet"
            ui_row back "Back" ""
        } | ui_menu "mlde › mapper" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            tui) mapper_open "$id" tui ;;
            stop) mapper_stop_and_report ;;
            test) mapper_test "$id" ;;
            raw) mapper_raw ;;
            kb) mapper_bindings keyboard "$id" ;;
            pad) mapper_bindings gamepad "$id" ;;
            map) kb_view_mapper all ;;
            data) kb_menu ;;
            back | "") return 0 ;;
        esac
    done
}
