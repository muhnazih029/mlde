#!/usr/bin/env bash
# ui.sh — styling primitives and fzf wrappers for mlde.

[[ -n ${_MLDE_UI_SH:-} ]] && return 0
_MLDE_UI_SH=1

if [[ -t 1 && -z ${NO_COLOR:-} ]]; then
    C_RESET=$'\033[0m'
    C_BOLD=$'\033[1m'
    C_DIM=$'\033[2m'
    C_ACCENT=$'\033[38;2;122;200;255m'
    C_OK=$'\033[38;2;126;214;140m'
    C_WARN=$'\033[38;2;230;190;110m'
    C_ERR=$'\033[38;2;235;120;120m'
    C_MUTED=$'\033[38;2;132;142;158m'
    C_KEY=$'\033[38;2;200;170;255m'
else
    C_RESET='' C_BOLD='' C_DIM='' C_ACCENT='' C_OK='' C_WARN='' C_ERR='' C_MUTED='' C_KEY=''
fi

MLDE_FZF_COLORS='fg:#c9d1d9,bg:-1,hl:#7ac8ff,fg+:#e8eef6,bg+:#1b2431,hl+:#7ac8ff,info:#7d8a9c,prompt:#7ac8ff,pointer:#7ac8ff,marker:#7ee08c,spinner:#7ac8ff,header:#7d8a9c,border:#2b3646,label:#7d8a9c,query:#e8eef6'

# ui_dot <ok|warn|off> — colored status dot
ui_dot() {
    case $1 in
        ok) printf '%s●%s' "$C_OK" "$C_RESET" ;;
        warn) printf '%s●%s' "$C_WARN" "$C_RESET" ;;
        *) printf '%s●%s' "$C_ERR" "$C_RESET" ;;
    esac
}

# ui_row <id> <label> <hint> — one fzf row: "<id>\t<label>  <hint>"
ui_row() {
    printf '%s\t%s%-13s%s %s%s%s\n' "$1" "$C_BOLD" "$2" "$C_RESET" "$C_MUTED" "$3" "$C_RESET"
}

# ui_menu <label> <preview-cmd> [extra fzf args...] — reads rows from stdin
ui_menu() {
    local label=$1 preview=${2:-}
    shift 2 || true
    local -a args=(
        --ansi
        --height="${MLDE_HEIGHT:-100%}"
        --layout=reverse
        --border=rounded
        --border-label=" ${label} "
        --prompt='  ▸ '
        --pointer='▸'
        --marker='✓'
        --delimiter=$'\t'
        --with-nth=2
        --color="$MLDE_FZF_COLORS"
        --info=inline-right
        --no-scrollbar
        --cycle
        --bind='esc:abort'
    )
    if [[ -n $preview ]]; then
        args+=(--preview "$preview" --preview-window 'right,50%,border-left,wrap')
    fi
    if [[ -n ${MLDE_HEADER:-} ]]; then
        args+=(--header "$MLDE_HEADER" --header-first)
    fi
    if [[ -n ${MLDE_FOOTER:-} ]]; then
        args+=(--footer "$MLDE_FOOTER")
    fi
    if [[ ${MLDE_QQUIT:-0} == 1 ]]; then
        args+=(--bind 'q:abort')
    fi
    fzf "${args[@]}" "$@"
}

# ui_pager <label> — read-only viewer (no search, no selection)
ui_pager() {
    local label=$1
    shift
    local -a args=(
        --ansi
        --height="${MLDE_HEIGHT:-100%}"
        --layout=reverse
        --border=rounded
        --border-label=" ${label} "
        --prompt='  '
        --pointer='·'
        --marker='·'
        --color="$MLDE_FZF_COLORS"
        --info=hidden
        --no-scrollbar
        --disabled
        --no-sort
    )
    if [[ -n ${MLDE_HEADER:-} ]]; then
        args+=(--header "$MLDE_HEADER" --header-first)
    fi
    if [[ -n ${MLDE_FOOTER:-} ]]; then
        args+=(--footer "$MLDE_FOOTER")
    fi
    if [[ ${MLDE_QQUIT:-0} == 1 ]]; then
        args+=(--bind 'q:abort')
    fi
    fzf "${args[@]}" "$@"
}

# ui_footer [left-text] — bottom bar: shortcuts on the left, colored legend on the right
ui_footer() {
    local left=${1:-"esc back   q quit   / search   ↑↓ move"}
    if [[ ${MLDE_FOOTER_NARROW:-0} == 1 ]]; then
        printf '%s' "$left"
        return 0
    fi
    local cols
    cols=$(tput cols 2>/dev/null) || cols=${COLUMNS:-100}
    local right_plain="● running  ● partial  ● stopped"
    local right_color
    right_color="$(ui_dot ok) running  $(ui_dot warn) partial  $(ui_dot off) stopped"
    local pad=$((cols - ${#left} - ${#right_plain} - 8))
    ((pad < 2)) && pad=2
    printf '%s%*s%s' "$left" "$pad" '' "$right_color"
}

# ui_pick <label> <row...> — single-select without preview; echoes the id
ui_pick() {
    local label=$1
    shift
    local sel
    sel=$(printf '%s\n' "$@" | ui_menu "$label" "") || return 1
    printf '%s\n' "${sel%%$'\t'*}"
}

# ui_ask <label> <prompt> <default> — reads one line from the user
ui_ask() {
    local label=$1 prompt=$2 default=${3:-} answer
    printf '%s%s%s\n' "$C_ACCENT" "$label" "$C_RESET" >&2
    printf '  %s%s%s%s ' "$C_MUTED" "$prompt" "${default:+ [$default]}" "$C_RESET" >&2
    read -r answer
    printf '%s\n' "${answer:-$default}"
}

# ui_confirm <question> — returns 0 for yes
ui_confirm() {
    local q=$1
    printf '%s?%s %s %s[y/N]%s ' "$C_WARN" "$C_RESET" "$q" "$C_MUTED" "$C_RESET" >&2
    local answer
    read -r answer
    [[ $answer == [yY]* ]]
}

# ui_pause [text] — wait for a key
ui_pause() {
    printf '\n  %s%s%s' "$C_MUTED" "${1:-Press any key to continue}" "$C_RESET" >&2
    read -rsn1
    printf '\n' >&2
}

ui_title() {
    printf '\n  %s%s%s\n' "$C_BOLD$C_ACCENT" "$1" "$C_RESET" >&2
}

ui_note() {
    printf '  %s%s%s\n' "$C_MUTED" "$1" "$C_RESET" >&2
}

ui_ok() {
    printf '  %s✓%s %s\n' "$C_OK" "$C_RESET" "$1" >&2
}

ui_err() {
    printf '  %s✗%s %s\n' "$C_ERR" "$C_RESET" "$1" >&2
}

ui_warn() {
    printf '  %s!%s %s\n' "$C_WARN" "$C_RESET" "$1" >&2
}

ui_clear() {
    printf '\033[2J\033[H' >&2
}
