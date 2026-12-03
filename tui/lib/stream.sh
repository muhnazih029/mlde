#!/usr/bin/env bash
# stream.sh — self-contained Sunshine host control (no external launcher script).

[[ -n ${_MLDE_STREAM_SH:-} ]] && return 0
_MLDE_STREAM_SH=1

MLDE_SUN_TCP="47984 47989 47990 48010"
MLDE_SUN_UDP="47998 47999 48000 48002 48010"

stream_menu() {
    local sel
    while true; do
        status_refresh
        MLDE_HEADER="$(ui_dot "$([[ $SUN_STATE == listening ]] && echo ok || echo off)") Sunshine ${SUN_STATE}   host $(local_ip)   ${C_MUTED}:$SUN_PORT${C_RESET}"
        MLDE_FOOTER=$(ui_footer "esc back   q quit")
        MLDE_QQUIT=1
        sel=$({
            ui_row start "Start Sunshine" "open firewall ports + run host"
            ui_row stop "Stop Sunshine" "kill the host process"
            ui_row ports "Close firewall ports" "delete the Sunshine ufw rules"
            ui_row info "Connection info" "host IP, ports, Artemis profile"
            ui_row conf "Open config" "sunshine.conf"
            ui_row back "Back" ""
        } | ui_menu "mlde › stream" "") || {
            MLDE_QQUIT=0
            return 0
        }
        MLDE_QQUIT=0
        case ${sel%%$'\t'*} in
            start) stream_start ;;
            stop) stream_stop ;;
            ports) stream_ports_close ;;
            info) stream_info ;;
            conf) "${EDITOR:-nano}" "$MLDE_SUNSHINE_CONF" ;;
            back | "") return 0 ;;
        esac
    done
}

stream_start() {
    if pgrep -x sunshine >/dev/null 2>&1; then
        ui_warn "sunshine already running (pid $(pgrep -x sunshine | head -1))"
        ui_pause
        return 0
    fi
    if ! command -v sunshine >/dev/null 2>&1; then
        ui_err "sunshine is not installed"
        ui_pause
        return 1
    fi
    open_terminal "mlde · sunshine" bash -lc "
        set -u
        sudo -v || exit 1
        for p in $MLDE_SUN_TCP; do sudo ufw allow \"\$p/tcp\" >/dev/null 2>&1 || true; done
        for p in $MLDE_SUN_UDP; do sudo ufw allow \"\$p/udp\" >/dev/null 2>&1 || true; done
        printf '\n  ports open · host ip: %s\n' \"\$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if(\$i==\"src\"){print \$(i+1); exit}}')\"
        printf '  Ctrl+C stops the host (ports stay open)\n\n'
        exec sunshine '$MLDE_SUNSHINE_CONF'
    "
    ui_ok "sunshine launcher opened in a new window"
    ui_note "enter your sudo password there; this TUI stays usable"
    ui_pause
}

stream_stop() {
    if ! pgrep -x sunshine >/dev/null 2>&1; then
        ui_warn "sunshine is not running"
        ui_pause
        return 0
    fi
    ui_confirm "Stop the sunshine host?" || return 0
    pkill -x sunshine >/dev/null 2>&1
    sleep 0.5
    if pgrep -x sunshine >/dev/null 2>&1; then
        ui_err "sunshine is still running"
    else
        ui_ok "sunshine stopped"
        ui_note "firewall ports are still open — use 'Close firewall ports' to remove them"
    fi
    ui_pause
}

stream_ports_close() {
    ui_confirm "Delete the Sunshine ufw rules? (needs sudo)" || return 0
    open_terminal "mlde · firewall" bash -lc "
        sudo -v || exit 1
        for p in $MLDE_SUN_TCP; do sudo ufw delete allow \"\$p/tcp\" >/dev/null 2>&1 || true; done
        for p in $MLDE_SUN_UDP; do sudo ufw delete allow \"\$p/udp\" >/dev/null 2>&1 || true; done
        echo '  sunshine ports closed'; sleep 2
    "
    ui_ok "firewall cleanup opened in a new window"
    ui_pause
}

stream_info() {
    ui_clear
    ui_title "Connection info"
    printf '  %-12s %s\n' "host ip" "$(local_ip)" >&2
    printf '  %-12s %s\n' "port" "$SUN_PORT" >&2
    printf '  %-12s %s\n' "state" "$SUN_STATE" >&2
    printf '  %-12s %s\n' "client" "Artemis / Moonlight" >&2
    printf '\n' >&2
    ui_note "Artemis profile for a 2.4 GHz network:"
    printf '    %-12s %s\n' resolution "1080p" >&2
    printf '    %-12s %s\n' fps "60" >&2
    printf '    %-12s %s\n' bitrate "10-12 Mbps" >&2
    printf '    %-12s %s\n' codec "H.264 8-bit" >&2
    printf '    %-12s %s\n' pacing "balanced with fps limit" >&2
    printf '    %-12s %s\n' touch "direct touch" >&2
    printf '\n' >&2
    ui_note "port range opened: tcp 47984 47989 47990 48010 · udp 47998 47999 48000 48002 48010"
    ui_pause
}
