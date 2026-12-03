#!/usr/bin/env bash
# keybinds.sh — layout storage, table view, editor and antimicrox export.

[[ -n ${_MLDE_KEYBINDS_SH:-} ]] && return 0
_MLDE_KEYBINDS_SH=1

MLDE_LAYOUT_DIR="$MLDE_ROOT/data/layouts"
MLDE_EXPORT_DIR="$MLDE_ROOT/data/exports"
MLDE_ACTIVE_FILE="$MLDE_ROOT/data/.active"

declare -A PAD_BTN=(
    [btn_a]=1 [btn_b]=2 [btn_x]=3 [btn_y]=4
    [btn_lb]=5 [btn_rb]=6 [btn_back]=7 [btn_start]=8 [btn_guide]=9
    [btn_ls]=10 [btn_rs]=11
    [btn_dpad_up]=12 [btn_dpad_down]=13 [btn_dpad_left]=14 [btn_dpad_right]=15
)
declare -A PAD_STICK=([stick_up]=1 [stick_right]=2 [stick_down]=4 [stick_left]=8)

kb_layout_file() {
    mkdir -p "$MLDE_LAYOUT_DIR"
    local name=""
    [[ -f $MLDE_ACTIVE_FILE ]] && name=$(<"$MLDE_ACTIVE_FILE")
    local file="$MLDE_LAYOUT_DIR/${name:-default}.json"
    if [[ ! -f $file ]]; then
        file=$(compgen -G "$MLDE_LAYOUT_DIR/*.json" 2>/dev/null | sort | head -1)
    fi
    [[ -n $file && -f $file ]] || return 1
    printf '%s\n' "$file"
}

kb_layout_name() {
    local file
    file=$(kb_layout_file) || {
        printf 'none\n'
        return
    }
    jq -r '.name // "unnamed"' "$file" 2>/dev/null
}

# kb_menu — the dedicated keybind screen
kb_menu() {
    local sel
    while true; do
        status_refresh
        local file name
        file=$(kb_layout_file)
        name=$(kb_layout_name)
        MLDE_HEADER="layout ${C_BOLD}${name}${C_RESET}   ${C_MUTED}${file:-no layout}${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit   / search")
        MLDE_QQUIT=1
        sel=$({
            ui_row view "View bindings" "table: action, key, pad, widget, position"
            ui_row edit "Edit binding" "change key, pad button, widget or position"
            ui_row switch "Switch layout" "load another layout file"
            ui_row new "New layout" "start from the default binding set"
            ui_row dup "Duplicate layout" "copy the current layout"
            ui_row export "Export antimicrox profile" ".amgp for controller input"
            ui_row sheet "Export cheat sheet" "markdown table you can print"
            ui_row back "Back" ""
        } | ui_menu "mlde › keybinds" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            view) kb_view ;;
            edit) kb_edit ;;
            switch) kb_switch ;;
            new) kb_new ;;
            dup) kb_duplicate ;;
            export) kb_export_amgp ;;
            sheet) kb_export_sheet ;;
            back | "") return 0 ;;
        esac
    done
}

kb_rows() {
    local file=$1
    jq -r '.bindings[] | [.label, .key, .pad, .widget, .mode, ((.x // "-") | tostring) + "," + ((.y // "-") | tostring)] | @tsv' "$file"
}

kb_table() {
    local file=$1
    {
        printf 'ACTION\tKEY\tPAD\tWIDGET\tMODE\tX,Y\n'
        kb_rows "$file"
    } | column -t -s $'\t'
}

kb_view() {
    local file
    file=$(kb_layout_file) || {
        ui_err "no layout file found"
        ui_pause
        return 1
    }
    local header table
    table=$(kb_table "$file")
    header=$(head -1 <<<"$table")
    MLDE_FOOTER=$(ui_footer "esc back   / search   ↑↓ move")
    printf '%s\n' "$table" | tail -n +2 |
        fzf --ansi --height=100% --layout=reverse \
            --border=rounded --border-label=" $(basename "$file") " \
            --prompt='  filter ▸ ' --pointer='·' \
            --header "$header" --header-first \
            --footer "$MLDE_FOOTER" \
            --color="$MLDE_FZF_COLORS" --info=inline-right --no-scrollbar \
            --bind='esc:abort' >/dev/null || true
}

kb_pick_binding() {
    local file=$1
    local sel
    sel=$(
        jq -r '.bindings[] | [.id, .label, .key, .pad, .widget, .mode, ((.x // "-") | tostring) + "," + ((.y // "-") | tostring)] | @tsv' "$file" |
            awk -F'\t' '{ printf "%s\t%-16s %-6s %-12s %-14s %-5s %s\n", $1, $2, $3, $4, $5, $6, $7 }' |
            ui_menu "select binding" ""
    ) || return 1
    printf '%s\n' "${sel%%$'\t'*}"
}

kb_edit() {
    local file id
    file=$(kb_layout_file) || {
        ui_err "no layout file found"
        ui_pause
        return 1
    }
    id=$(kb_pick_binding "$file") || return 0
    [[ -n $id ]] || return 0

    while true; do
        local cur
        cur=$(jq -r --arg id "$id" '.bindings[] | select(.id==$id) | "\(.label)  key=\(.key)  pad=\(.pad)  widget=\(.widget)  mode=\(.mode)  pos=\(.x // "-"),\(.y // "-")"' "$file")
        MLDE_HEADER="$cur"
        local field
        field=$({
            ui_row key "Change key" "keyboard key for this action"
            ui_row pad "Change pad button" "controller button / stick direction"
            ui_row widget "Change widget" "waydroid-helper widget type"
            ui_row mode "Change mode" "tap or hold (hold = aim/drag)"
            ui_row pos "Change position" "x,y inside the 1366x614 game area"
            ui_row label "Rename action" "display label"
            ui_row del "Delete binding" "remove from this layout"
            ui_row back "Back" ""
        } | ui_menu "edit binding" "") || return 0

        case ${field%%$'\t'*} in
            key)
                local key
                key=$(ui_ask "key" "new key (single character, space, esc, enter):" "$(jq -r --arg id "$id" '.bindings[]|select(.id==$id)|.key' "$file")")
                [[ -n $key ]] && kb_set "$file" "$id" key "$key"
                ;;
            pad)
                local pad
                pad=$(ui_pick "pad button" \
                    "$(printf 'none\t%s' "no controller button")" \
                    "$(printf 'stick_up\t%s' "left stick up")" \
                    "$(printf 'stick_down\t%s' "left stick down")" \
                    "$(printf 'stick_left\t%s' "left stick left")" \
                    "$(printf 'stick_right\t%s' "left stick right")" \
                    "$(printf 'btn_a\t%s' "A")" \
                    "$(printf 'btn_b\t%s' "B")" \
                    "$(printf 'btn_x\t%s' "X")" \
                    "$(printf 'btn_y\t%s' "Y")" \
                    "$(printf 'btn_lb\t%s' "LB")" \
                    "$(printf 'btn_rb\t%s' "RB")" \
                    "$(printf 'btn_lt\t%s' "LT (trigger)")" \
                    "$(printf 'btn_rt\t%s' "RT (trigger)")" \
                    "$(printf 'btn_dpad_up\t%s' "D-pad up")" \
                    "$(printf 'btn_dpad_down\t%s' "D-pad down")" \
                    "$(printf 'btn_dpad_left\t%s' "D-pad left")" \
                    "$(printf 'btn_dpad_right\t%s' "D-pad right")" \
                    "$(printf 'btn_start\t%s' "Start")" \
                    "$(printf 'btn_back\t%s' "Back")")" || continue
                kb_set "$file" "$id" pad "$pad"
                ;;
            widget)
                local w
                w=$(ui_pick "widget" \
                    "$(printf 'single_click\t%s' "single click")" \
                    "$(printf 'aim\t%s' "aim (hold + direction)")" \
                    "$(printf 'dpad\t%s' "directional pad / joystick")" \
                    "$(printf 'repeated_click\t%s' "repeated click (auto attack)")" \
                    "$(printf 'fire\t%s' "fire")")" || continue
                kb_set "$file" "$id" widget "$w"
                ;;
            mode)
                local m
                m=$(ui_pick "mode" "$(printf 'tap\t%s' "tap once")" "$(printf 'hold\t%s' "hold while pressed")") || continue
                kb_set "$file" "$id" mode "$m"
                ;;
            pos)
                local xy x y
                xy=$(jq -r --arg id "$id" '.bindings[]|select(.id==$id)|"\(.x // ""),\(.y // "")"' "$file")
                x=$(ui_ask "position" "x (0-1366):" "${xy%%,*}")
                y=$(ui_ask "position" "y (0-614):" "${xy##*,}")
                if [[ $x =~ ^[0-9]+$ && $y =~ ^[0-9]+$ ]]; then
                    kb_set_num "$file" "$id" x "$x"
                    kb_set_num "$file" "$id" y "$y"
                else
                    ui_err "x and y must be numbers"
                    ui_pause
                fi
                ;;
            label)
                local label
                label=$(ui_ask "label" "new label:" "$(jq -r --arg id "$id" '.bindings[]|select(.id==$id)|.label' "$file")")
                [[ -n $label ]] && kb_set "$file" "$id" label "$label"
                ;;
            del)
                ui_confirm "Delete this binding?" || continue
                kb_write "$file" --arg id "$id" 'del(.bindings[] | select(.id==$id))'
                ui_ok "binding deleted"
                return 0
                ;;
            back | "") return 0 ;;
        esac
    done
}

kb_write() {
    local file=$1
    shift
    local tmp
    tmp=$(mktemp "${TMPDIR:-/tmp}/mlde.XXXXXX") || return 1
    if jq "$@" "$file" >"$tmp" 2>/dev/null; then
        mv "$tmp" "$file"
    else
        rm -f "$tmp"
        ui_err "could not update layout"
        return 1
    fi
}

kb_set() {
    local file=$1 id=$2 field=$3 value=$4
    kb_write "$file" --arg id "$id" --arg v "$value" "(.bindings[] | select(.id==\$id) | .$field) = \$v" || return 1
}

kb_set_num() {
    local file=$1 id=$2 field=$3 value=$4
    kb_write "$file" --arg id "$id" --argjson v "$value" "(.bindings[] | select(.id==\$id) | .$field) = \$v" || return 1
}

kb_switch() {
    local choice
    choice=$(
        for f in "$MLDE_LAYOUT_DIR"/*.json; do
            [[ -f $f ]] || continue
            printf '%s\t%s\n' "$(basename "$f" .json)" "$(jq -r '.name // "unnamed"' "$f") — $(jq -r '.bindings | length' "$f") bindings"
        done | ui_menu "layouts" ""
    ) || return 0
    [[ -n $choice ]] || return 0
    printf '%s\n' "${choice%%$'\t'*}" >"$MLDE_ACTIVE_FILE"
    ui_ok "active layout: ${choice%%$'\t'*}"
    sleep 0.6
}

kb_new() {
    local name
    name=$(ui_ask "new layout" "name (e.g. fanny, generic):" "")
    [[ -n $name ]] || return 0
    name=${name// /-}
    local file="$MLDE_LAYOUT_DIR/$name.json"
    [[ -e $file ]] && {
        ui_err "layout already exists"
        ui_pause
        return 1
    }
    if [[ -f $MLDE_LAYOUT_DIR/default.json ]]; then
        jq --arg n "$name" '.name = $n' "$MLDE_LAYOUT_DIR/default.json" >"$file"
    else
        printf '{"version":1,"name":"%s","screen":{"width":1366,"height":614},"bindings":[]}\n' "$name" >"$file"
    fi
    printf '%s\n' "$name" >"$MLDE_ACTIVE_FILE"
    ui_ok "created $name (starts from the default binding set)"
    ui_pause
}

kb_duplicate() {
    local src name
    src=$(kb_layout_file) || {
        ui_err "no layout to duplicate"
        ui_pause
        return 1
    }
    name=$(ui_ask "duplicate" "new name:" "")
    [[ -n $name ]] || return 0
    name=${name// /-}
    local file="$MLDE_LAYOUT_DIR/$name.json"
    [[ -e $file ]] && {
        ui_err "layout already exists"
        ui_pause
        return 1
    }
    jq --arg n "$name" '.name = $n' "$src" >"$file"
    printf '%s\n' "$name" >"$MLDE_ACTIVE_FILE"
    ui_ok "duplicated to $name"
    sleep 0.6
}

# --- exports ---------------------------------------------------------------

kb_qtcode() {
    local k=${1,,}
    case $k in
        space) printf '0x20' ;;
        esc | escape) printf '0x1000000' ;;
        enter | return) printf '0x1000004' ;;
        tab) printf '0x1000001' ;;
        backspace) printf '0x1000003' ;;
        up) printf '0x1000013' ;;
        down) printf '0x1000015' ;;
        left) printf '0x1000012' ;;
        right) printf '0x1000014' ;;
        f1[0-2]) printf '0x%x' $((0x1000030 + ${k#f} - 1)) ;;
        f[1-9]) printf '0x%x' $((0x1000030 + ${k#f} - 1)) ;;
        [a-z0-9]) printf '0x%x' "$(printf '%d' "'${k^^}")" ;;
        *) printf '0x0' ;;
    esac
}

kb_slot_xml() {
    local key=$1 indent=$2
    local code
    code=$(kb_qtcode "$key")
    printf '%s<slots>\n' "$indent"
    printf '%s    <slot>\n' "$indent"
    printf '%s        <code>%s</code>\n' "$indent" "$code"
    printf '%s        <mode>keyboard</mode>\n' "$indent"
    printf '%s    </slot>\n' "$indent"
    printf '%s</slots>\n' "$indent"
}

kb_write_amgp() {
    local file=$1 out=$2 name
    name=$(jq -r '.name // "unnamed"' "$file" 2>/dev/null)
    mkdir -p "$(dirname "$out")"

    {
        printf '<?xml version="1.0" encoding="UTF-8"?>\n'
        printf '<joystick configversion="19" appversion="3.6.2">\n'
        printf '    <sdlname>Xbox Wireless Controller</sdlname>\n'
        printf '    <uniqueID>mlde-%s</uniqueID>\n' "$name"
        printf '    <profilename>%s</profilename>\n' "$name"
        printf '    <stickAxisAssociation index="1" xAxis="1" yAxis="2"/>\n'
        printf '    <sets>\n'
        printf '        <set index="1">\n'

        local stick_rows
        stick_rows=$(jq -r '.bindings[] | select(.pad | startswith("stick_")) | "\(.pad)\t\(.key)"' "$file")
        if [[ -n $stick_rows ]]; then
            printf '            <stick index="1">\n'
            while IFS=$'\t' read -r pad key; do
                [[ -n $pad ]] || continue
                printf '                <stickbutton index="%s">\n' "${PAD_STICK[$pad]}"
                kb_slot_xml "$key" "                    "
                printf '                </stickbutton>\n'
            done <<<"$stick_rows"
            printf '            </stick>\n'
        fi

        local btn_rows
        btn_rows=$(jq -r '.bindings[] | select(.pad | startswith("btn_")) | select(.pad != "btn_lt" and .pad != "btn_rt") | "\(.pad)\t\(.key)"' "$file")
        while IFS=$'\t' read -r pad key; do
            [[ -n $pad ]] || continue
            printf '            <button index="%s">\n' "${PAD_BTN[$pad]}"
            kb_slot_xml "$key" "                "
            printf '            </button>\n'
        done <<<"$btn_rows"

        printf '        </set>\n'
        printf '    </sets>\n'
        printf '</joystick>\n'
    } >"$out"
}

kb_export_amgp() {
    local file out skipped
    file=$(kb_layout_file) || {
        ui_err "no layout file found"
        ui_pause
        return 1
    }
    out="$MLDE_EXPORT_DIR/$(kb_layout_name).amgp"
    kb_write_amgp "$file" "$out" || {
        ui_err "could not write $out"
        ui_pause
        return 1
    }

    ui_ok "wrote $out"
    ui_note "load it with: antimicrox --profile \"$out\""
    skipped=$(jq '[.bindings[] | select(.pad == "btn_lt" or .pad == "btn_rt")] | length' "$file")
    if [[ ${skipped:-0} -gt 0 ]]; then
        ui_warn "$skipped trigger binding(s) skipped — antimicrox stores triggers as axes; assign LT/RT once in its GUI"
    fi
    ui_pause
}

kb_export_sheet() {
    local file name out
    file=$(kb_layout_file) || {
        ui_err "no layout file found"
        ui_pause
        return 1
    }
    name=$(kb_layout_name)
    mkdir -p "$MLDE_EXPORT_DIR"
    out="$MLDE_EXPORT_DIR/${name}.md"
    {
        printf '# MLBB keybinds — %s\n\n' "$name"
        printf 'Game area: 1366x614 (Waydroid phone surface)\n\n'
        printf '| Action | Key | Pad | Widget | Mode | X,Y |\n'
        printf '|---|---|---|---|---|---|\n'
        jq -r '.bindings[] | "| \(.label) | `\(.key)` | \(.pad) | \(.widget) | \(.mode) | \(.x // "-"),\(.y // "-") |"' "$file"
    } >"$out"
    ui_ok "wrote $out"
    ui_pause
}

# kb_view_mapper [all|keyboard|gamepad] — ASCII map of the game area with every binding plotted
kb_view_mapper() {
    local filter=${1:-all}
    local file name out
    file=$(kb_layout_file) || {
        ui_err "no layout file found"
        ui_pause
        return 1
    }
    name=$(kb_layout_name)

    local jq_filter='.bindings[]'
    case $filter in
        gamepad) jq_filter='.bindings[] | select(.pad != "none" and .pad != "")' ;;
        keyboard) jq_filter='.bindings[] | select(.key != "none" and .key != "")' ;;
    esac

    out=$(
        jq -r "$jq_filter"' | [.label, .key, .pad, ((.x // 0) | tostring), ((.y // 0) | tostring), .mode] | @tsv' "$file" |
            awk -F'\t' '
            BEGIN { W = 64; H = 16; for (r = 0; r < H; r++) for (c = 0; c < W; c++) g[r, c] = " " }
            {
                n = NR
                ch = substr("123456789abcdefghijklmnopqrstuvwxyz", n, 1)
                c = int($4 / 1366 * (W - 1)); r = int($5 / 614 * (H - 1))
                if (c < 0) c = 0; if (c > W - 1) c = W - 1
                if (r < 0) r = 0; if (r > H - 1) r = H - 1
                g[r, c] = ch
                lbl[n] = $1; key[n] = $2; pad[n] = $3; mode[n] = $6
            }
            END {
                sep = ""
                for (c = 0; c < W; c++) sep = sep "-"
                print "  +" sep "+"
                for (r = 0; r < H; r++) {
                    line = ""
                    for (c = 0; c < W; c++) line = line g[r, c]
                    printf "  |%s|\n", line
                }
                print "  +" sep "+"
                printf "\n  %-3s %-18s %-7s %-12s %s\n", "#", "ACTION", "KEY", "PAD", "MODE"
                for (i = 1; i <= n; i++)
                    printf "  %-3s %-18s %-7s %-12s %s\n", substr("123456789abcdefghijklmnopqrstuvwxyz", i, 1), lbl[i], key[i], pad[i], mode[i]
            }'
    )

    MLDE_HEADER="mapper ${C_MUTED}· ${name} · 1366x614 · marker = binding index${C_RESET}"
    MLDE_FOOTER=$(ui_footer "esc back   ↑↓ scroll   q quit")
    MLDE_QQUIT=1
    printf '%s\n' "$out" | ui_pager "mapper ($filter)"
    MLDE_QQUIT=0
}
