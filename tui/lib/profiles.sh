#!/usr/bin/env bash
# profiles.sh — display profiles (phone/tablet/custom) bound to mlbb-mapper configs.
#
# A profile stores: label, mlbb-mapper config file, Waydroid wm size, and run mode.
# The registry lives in ~/.config/waydroid-mlbb-mapper/mlde-profiles.json so the
# repo stays clean; it is seeded from tui/data/profiles.json on first run.

[[ -n ${_MLDE_PROFILES_SH:-} ]] && return 0
_MLDE_PROFILES_SH=1

prof_registry() { printf '%s/mlde-profiles.json' "$MLDE_MAPPER_DIR"; }

prof_ensure() {
    mkdir -p "$MLDE_MAPPER_DIR"
    local reg
    reg=$(prof_registry)
    if [[ ! -s $reg ]]; then
        if [[ -f $MLDE_ROOT/data/profiles.json ]]; then
            cp "$MLDE_ROOT/data/profiles.json" "$reg"
        else
            printf '{"active":"phone","profiles":[]}\n' >"$reg"
        fi
    fi
    jq -e '.profiles | type == "array"' "$reg" >/dev/null 2>&1 ||
        printf '{"active":"phone","profiles":[]}\n' >"$reg"
}

prof_ids() {
    prof_ensure
    jq -r '.profiles[].id' "$(prof_registry)"
}

prof_exists() {
    prof_ensure
    jq -e --arg id "$1" '.profiles[] | select(.id == $id)' "$(prof_registry)" >/dev/null 2>&1
}

prof_get() {
    prof_ensure
    jq -r --arg id "$1" --arg f "$2" '.profiles[] | select(.id == $id) | .[$f] // empty' "$(prof_registry)"
}

prof_set() {
    prof_ensure
    local id=$1 field=$2 value=$3 reg
    reg=$(prof_registry)
    local tmp="$reg.tmp.$$"
    jq --arg id "$id" --arg f "$field" --arg v "$value" \
        '(.profiles[] | select(.id == $id)) |= (.[$f] = (if ($v | test("^[0-9]+$")) then ($v | tonumber) else $v end))' \
        "$reg" >"$tmp" && mv "$tmp" "$reg"
}

prof_active_id() {
    prof_ensure
    local a first
    a=$(jq -r '.active // empty' "$(prof_registry)")
    if [[ -n $a ]] && prof_exists "$a"; then
        printf '%s' "$a"
        return 0
    fi
    first=$(jq -r '.profiles[0].id // empty' "$(prof_registry)")
    printf '%s' "${first:-phone}"
}

prof_set_active() {
    prof_ensure
    local reg tmp
    reg=$(prof_registry)
    tmp="$reg.tmp.$$"
    jq --arg id "$1" '.active = $id' "$reg" >"$tmp" && mv "$tmp" "$reg"
}

prof_active_label() {
    local id
    id=$(prof_active_id)
    prof_get "$id" label | grep -q . || return 0
    prof_get "$id" label
}

prof_active_config() {
    local id
    id=$(prof_active_id)
    prof_config_path "$id"
}

prof_config_path() {
    local cfg
    cfg=$(prof_get "$1" config)
    [[ -n $cfg ]] || return 1
    case $cfg in
        /*) printf '%s' "$cfg" ;;
        *) printf '%s/%s' "$MLDE_MAPPER_DIR" "$cfg" ;;
    esac
}

prof_mode() {
    local m
    m=$(prof_get "$1" mode)
    printf '%s' "${m:-tui}"
}

prof_width() { prof_get "$1" width; }
prof_height() { prof_get "$1" height; }

# prof_rows — feed a menu with every profile
prof_rows() {
    local id label w h mode active mark
    active=$(prof_active_id)
    while IFS= read -r id; do
        [[ -n $id ]] || continue
        label=$(prof_get "$id" label)
        w=$(prof_width "$id")
        h=$(prof_height "$id")
        mode=$(prof_mode "$id")
        mark=""
        [[ $id == "$active" ]] && mark="active"
        ui_row "$id" "${label:-$id}" "${w}x${h} · ${mode}${mark:+ · $mark}"
    done < <(prof_ids)
}

prof_pick() {
    local rows sel
    rows=$(prof_rows)
    [[ -n $rows ]] || return 1
    sel=$(printf '%s\n' "$rows" | ui_menu "${1:-profiles}" "") || return 1
    printf '%s\n' "${sel%%$'\t'*}"
}

prof_edit() {
    local id=$1 label w h mode cfg
    label=$(prof_get "$id" label)
    w=$(prof_width "$id")
    h=$(prof_height "$id")
    mode=$(prof_mode "$id")
    cfg=$(prof_get "$id" config)

    label=$(ui_ask "profile · label" "name:" "$label")
    [[ -n $label ]] || return 0
    w=$(ui_ask "profile · display" "wm width:" "$w")
    h=$(ui_ask "profile · display" "wm height:" "$h")
    [[ $w =~ ^[0-9]+$ && $h =~ ^[0-9]+$ ]] || {
        ui_err "width and height must be numbers"
        ui_pause
        return 1
    }
    mode=$(ui_pick "run mode" \
        "all"$'\t'"Auto: Gamepad + Keyboard + Phone Web" \
        "phone"$'\t'"Phone touch controller only" \
        "mapper"$'\t'"Keyboard + gamepad only" \
        "tui"$'\t'"Legacy Python TUI dashboard") || mode=${mode:-all}
    cfg=$(ui_ask "profile · config" "mlbb-mapper config file:" "$cfg")
    [[ -n $cfg ]] || return 0

    prof_set "$id" label "$label"
    prof_set "$id" width "$w"
    prof_set "$id" height "$h"
    prof_set "$id" mode "$mode"
    prof_set "$id" config "$cfg"
    ui_ok "profile $id updated"
    sleep 0.5
}

prof_add() {
    prof_ensure
    local reg cfg name label w h mode id existing
    reg=$(prof_registry)
    existing=$(jq -r '.profiles[].config' "$reg")

    local -a rows=()
    while IFS= read -r cfg; do
        [[ -n $cfg ]] || continue
        [[ $cfg == *backup* ]] && continue
        [[ $cfg == mlde-profiles.json ]] && continue
        grep -qxF "$cfg" <<<"$existing" && continue
        rows+=("$cfg"$'\t'"$cfg")
    done < <(cd "$MLDE_MAPPER_DIR" && ls -1 *.json 2>/dev/null)

    if ((${#rows[@]})); then
        cfg=$(printf '%s\n' "${rows[@]}" | ui_menu "add profile · pick config" "") || return 0
        cfg=${cfg%%$'\t'*}
    else
        cfg=$(ui_ask "add profile" "config filename (e.g. tablet.json):" "")
        [[ -n $cfg ]] || return 0
    fi

    id=$(basename "$cfg" .json)
    id=${id//[^a-zA-Z0-9_-]/-}
    label=$(ui_ask "add profile" "label:" "${id^}")
    w=$(ui_ask "add profile" "wm width:" "1366")
    h=$(ui_ask "add profile" "wm height:" "614")
    [[ $w =~ ^[0-9]+$ && $h =~ ^[0-9]+$ ]] || {
        ui_err "width and height must be numbers"
        ui_pause
        return 1
    }
    mode=$(ui_pick "run mode" \
        "all"$'\t'"Auto: Gamepad + Keyboard + Phone Web" \
        "phone"$'\t'"Phone touch controller only" \
        "mapper"$'\t'"Keyboard + gamepad only" \
        "tui"$'\t'"Legacy Python TUI dashboard") || mode=all

    local tmp="$reg.tmp.$$"
    jq --arg id "$id" --arg l "$label" --arg c "$cfg" --argjson w "$w" --argjson h "$h" --arg m "$mode" \
        '.profiles += [{id:$id,label:$l,config:$c,width:$w,height:$h,mode:$m}]' "$reg" >"$tmp" &&
        mv "$tmp" "$reg"
    prof_set_active "$id"
    ui_ok "added profile $id (active)"
    sleep 0.5
}

prof_duplicate() {
    local src new label cfg newcfg reg tmp
    src=$(prof_pick "duplicate profile") || return 0
    label=$(prof_get "$src" label)
    new=$(ui_ask "duplicate profile" "new id:" "${src}-copy")
    [[ -n $new ]] || return 0
    new=${new//[^a-zA-Z0-9_-]/-}
    if prof_exists "$new"; then
        ui_err "profile $new already exists"
        ui_pause
        return 1
    fi
    cfg=$(prof_get "$src" config)
    newcfg="${new}.json"
    if [[ -f "$MLDE_MAPPER_DIR/$cfg" ]]; then
        cp "$MLDE_MAPPER_DIR/$cfg" "$MLDE_MAPPER_DIR/$newcfg"
    else
        newcfg=$cfg
    fi
    reg=$(prof_registry)
    tmp="$reg.tmp.$$"
    jq --arg src "$src" --arg id "$new" --arg l "$label copy" --arg c "$newcfg" \
        '.profiles += [(.profiles[] | select(.id == $src) | .id = $id | .label = $l | .config = $c)]' \
        "$reg" >"$tmp" && mv "$tmp" "$reg"
    prof_set_active "$new"
    ui_ok "duplicated $src → $new (config $newcfg)"
    sleep 0.5
}

prof_delete() {
    local id reg tmp
    id=$(prof_pick "delete profile") || return 0
    ui_confirm "Remove profile '$id' from the registry?" || return 0
    reg=$(prof_registry)
    tmp="$reg.tmp.$$"
    jq --arg id "$id" '.profiles |= map(select(.id != $id))' "$reg" >"$tmp" && mv "$tmp" "$reg"
    if [[ $(prof_active_id) == "$id" ]]; then
        local first
        first=$(jq -r '.profiles[0].id // empty' "$reg")
        [[ -n $first ]] && prof_set_active "$first"
    fi
    ui_ok "profile $id removed (config file kept)"
    ui_note "delete the JSON manually if you no longer need it"
    ui_pause
}

# --- run --------------------------------------------------------------------

prof_play() {
    local id=${1:-$(prof_active_id)}
    local w h label cfg mode
    w=$(prof_width "$id")
    h=$(prof_height "$id")
    label=$(prof_get "$id" label)
    cfg=$(prof_config_path "$id")
    mode=$(prof_mode "$id")

    ui_clear
    ui_title "Play · ${label:-$id} (${w}x${h})"
    if ! waydroid_ensure; then
        ui_err "waydroid session is not running"
        ui_pause
        return 1
    fi
    ui_ok "waydroid session running (${WD_IP})"

    ui_note "launching MLBB via waydroid ..."
    nohup waydroid app launch "$MLDE_MLBB_PKG" >/tmp/mlde-waydroid-app.log 2>&1 &

    if adb_ensure; then
        ui_ok "adb connected (${ADB_DEV})"
        adb_run shell wm size "${w}x${h}" >/dev/null 2>&1
        ui_ok "android surface set to ${w}x${h}"
        if adb_run shell pidof "$MLDE_MLBB_PKG" >/dev/null 2>&1; then
            ui_ok "MLBB launched"
        else
            ui_warn "MLBB did not report a pid yet (it may still be loading)"
        fi
    else
        ui_warn "adb not reachable (${WD_IP}:5555); wm size not applied yet"
        ui_note "play aborted before starting mapper"
        ui_pause
        return 1
    fi

    prof_set_active "$id"
    sleep 1
    niri_float_mlbb "$w" "$h" || true

    mapper_open "$id" "$mode"
    ui_note "mapper started in its own window · mode $mode · config $(basename "$cfg")"
    ui_pause
}

prof_menu() {
    local sel id
    while true; do
        prof_ensure
        MLDE_HEADER="active ${C_BOLD}$(prof_active_label)${C_RESET}   ${C_MUTED}$(prof_active_config)${C_RESET}   ${C_MUTED}dir $MLDE_MAPPER_DIR${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit   / search")
        MLDE_QQUIT=1
        sel=$({
            prof_rows
            ui_row add "Add profile" "register another mlbb-mapper config"
        } | ui_menu "mlde › profiles" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        id=${sel%%$'\t'*}
        case $id in
            add) prof_add ;;
            "") return 0 ;;
            *) prof_detail "$id" ;;
        esac
    done
}

prof_detail() {
    local id=$1 sel label cfg w h mode
    while true; do
        label=$(prof_get "$id" label)
        cfg=$(prof_config_path "$id")
        w=$(prof_width "$id")
        h=$(prof_height "$id")
        mode=$(prof_mode "$id")
        MLDE_HEADER="${C_BOLD}${label}${C_RESET}   ${w}x${h} · ${mode}   ${C_MUTED}$(basename "$cfg")${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row play "Play" "launch MLBB with this profile + start mapper"
            ui_row activate "Set active" "use this profile by default"
            ui_row tui "Open mapper TUI" "edit buttons, sticks, phone mode"
            ui_row cal "Calibrate" "HUD · gamepad · keyboard — full or selective"
            ui_row edit "Edit settings" "label, wm size, mode, config"
            ui_row dup "Duplicate" "copy profile + config file"
            ui_row del "Delete" "remove from the registry"
            ui_row back "Back" ""
        } | ui_menu "mlde › profiles › $id" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            play) prof_play "$id" ;;
            activate)
                prof_set_active "$id"
                ui_ok "active profile: $id"
                sleep 0.5
                ;;
            tui) mapper_open "$id" tui ;;
            cal) calibration_menu "$id" ;;
            edit) prof_edit "$id" ;;
            dup) prof_duplicate "$id" ;;
            del) prof_delete ;;
            back | "") return 0 ;;
        esac
    done
}
