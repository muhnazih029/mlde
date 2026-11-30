"""Polished curses TUI dashboard, live status monitor, and launcher."""

from __future__ import annotations

import asyncio
import curses
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from config import DEFAULT_CONFIG_DIR, DEFAULT_CONFIG_PATH, load_profile
from input_devices import EvdevInputLoop
from keyboard_wizard import run_keyboard_calibration
from moba_mapper import MobaMapper
from phone_touch_server import PhoneTouchServer, get_local_ipv4s, setup_phone_adb_reverse
from scrcpy_client import ACTION_DOWN, ACTION_MOVE, ACTION_UP, ScrcpyTouchClient, TouchMux, find_adb
from stick_wizard import run_stick_calibration


def build_preset_commands(preset: str, adb_path: str = "adb", serial: str = "192.168.240.112:5555") -> tuple[Path, list[list[str]]]:
    """Return (config_path, shell_commands) for launching MLBB in 'phone' or 'tablet' mode."""
    if preset == "tablet":
        cfg = DEFAULT_CONFIG_DIR / "tablet.json"
        w_val, h_val = "864", "720"
    else:
        cfg = DEFAULT_CONFIG_DIR / "profile.json"
        w_val, h_val = "", ""

    cmds = [
        [adb_path, "-s", serial, "shell", "wm", "size", "reset"],
        ["waydroid", "prop", "set", "persist.waydroid.width", w_val],
        ["waydroid", "prop", "set", "persist.waydroid.height", h_val],
        ["waydroid", "session", "stop"],
        ["waydroid", "app", "launch", "com.mobile.legends"],
    ]
    return cfg, cmds


def format_binding_rows(profile: dict[str, Any]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return formatted (key, action) pairs for Keyboard and Gamepad panels."""
    kb = profile["keyboard"]
    mv = kb.get("move_keys", {})
    kb_rows: list[tuple[str, str]] = [
        (kb.get("toggle_key", "KEY_F1").replace("KEY_", ""), "Toggle Keyboard ON/OFF"),
        (
            f"{mv.get('up','W')}/{mv.get('left','A')}/{mv.get('down','S')}/{mv.get('right','D')}".replace("KEY_", ""),
            "Jalan (Joystick)",
        ),
        ("Mouse / Panah", "Arahkan Skill saat ditahan"),
    ]
    for key, action in kb.get("bindings", {}).items():
        kb_rows.append((key.replace("KEY_", ""), action))

    gp = profile["gamepad"]
    gp_rows: list[tuple[str, str]] = [
        ("Analog Kiri", "Jalan 360"),
        ("Analog Kanan", "Arahkan Skill saat ditahan"),
    ]
    for btn, action in gp.get("bindings", {}).items():
        gp_rows.append((btn, action))
    return kb_rows, gp_rows


def format_hud_rows(profile: dict[str, Any]) -> list[tuple[str, str]]:
    """Return formatted (hud_key, coords_str) pairs for the HUD inspection tab."""
    rows: list[tuple[str, str]] = []
    for k, coords in profile.get("hud", {}).items():
        if isinstance(coords, list) and len(coords) == 2:
            rows.append((k, f"({coords[0]:.4f}, {coords[1]:.4f})"))
    gp = profile.get("gamepad", {})
    rows.append(("left_deadzone", str(gp.get("left_deadzone", 0.14))))
    rows.append(("right_deadzone", str(gp.get("right_deadzone", 0.18))))
    rows.append(("skill_aim_radius", str(gp.get("skill_aim_radius_norm", 0.14))))
    rows.append(("joystick_radius", str(gp.get("joystick_radius_norm", 0.12))))
    return rows


class _LogSink:
    _NAMES = {ACTION_DOWN: "DOWN", ACTION_UP: "UP", ACTION_MOVE: "MOVE"}

    def __init__(self, width: int, height: int, log_fn) -> None:
        self.width = width
        self.height = height
        self._log_fn = log_fn

    def send_touch(self, action: int, pointer_id: int, x: int, y: int) -> None:
        if action != ACTION_MOVE:
            self._log_fn(f"[TEST] {self._NAMES.get(action, str(action))} ptr={pointer_id} ({x},{y})")

    def close(self) -> None:
        pass


class MapperTUI:
    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH, serial: str | None = None) -> None:
        self.config_path = config_path
        self.serial_override = serial
        self.profile = load_profile(config_path)
        self.logs: deque[str] = deque(maxlen=12)
        self.mode: str = "IDLE"  # IDLE | LIVE | TEST | PHONE
        self.adb_status: str = "Standby"
        self.gamepad_status: str = "Menunggu Start..."
        self.phone_urls: list[str] = []
        self.active_tab: int = 0  # 0 = Keymaps, 1 = HUD & Tuning
        self.scroll_offset: int = 0

        self._mapper: MobaMapper | None = None
        self._loop: EvdevInputLoop | None = None
        self._client: Any = None
        self._worker: threading.Thread | None = None
        self._phone_stop: asyncio.Event | None = None
        self._phone_aio_loop: asyncio.AbstractEventLoop | None = None

    def add_log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.logs.append(f"{ts} {msg}")
        if "Connected gamepad:" in msg:
            self.gamepad_status = msg.split("Connected gamepad:", 1)[1].strip()
        elif "Disconnected gamepad:" in msg:
            self.gamepad_status = "Terputus (auto-reconnect...)"

    def stop_active_session(self) -> None:
        if self._loop is not None:
            self._loop.stop()
        if self._phone_aio_loop is not None and self._phone_stop is not None:
            self._phone_aio_loop.call_soon_threadsafe(self._phone_stop.set)
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=2.5)
        if self._mapper is not None:
            self._mapper.release_all()
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
        self._mapper = None
        self._loop = None
        self._client = None
        self._worker = None
        self._phone_stop = None
        self._phone_aio_loop = None
        self.mode = "IDLE"
        self.adb_status = "Standby"
        self.phone_urls = []

    def start_mapper(self, test_only: bool = False) -> None:
        self.stop_active_session()
        self.profile = load_profile(self.config_path)
        serial = self.serial_override or self.profile.get("adb_serial", "192.168.240.112:5555")
        port = int(self.profile.get("forward_port", 27183))

        if test_only:
            client: Any = _LogSink(1366, 614, self.add_log)
            self.adb_status = "TEST MODE (no ADB)"
            self.mode = "TEST"
        else:
            client = ScrcpyTouchClient(serial=serial, forward_port=port)
            try:
                w, h = client.connect()
                self.adb_status = f"CONNECTED ({w}x{h})"
                self.mode = "LIVE"
            except Exception as exc:
                self.adb_status = f"ERR: {exc}"
                self.add_log(f"Gagal connect ADB: {exc}")
                return

        touch = TouchMux(client)
        mapper = MobaMapper(touch, self.profile)
        loop = EvdevInputLoop(mapper, status_cb=self.add_log)
        self._client = client
        self._mapper = mapper
        self._loop = loop
        self.gamepad_status = "Scanning USB/BT..."

        def _run() -> None:
            try:
                loop.run()
            finally:
                mapper.release_all()
                client.close()

        self._worker = threading.Thread(target=_run, daemon=True)
        self._worker.start()
        self.add_log("Mapper Stick + Keyboard aktif!")

    def start_phone(self) -> None:
        self.stop_active_session()
        self.profile = load_profile(self.config_path)
        serial = self.serial_override or self.profile.get("adb_serial", "192.168.240.112:5555")
        port = int(self.profile.get("forward_port", 27183))
        phone_port = 8765

        client = ScrcpyTouchClient(serial=serial, forward_port=port)
        try:
            w, h = client.connect()
            self.adb_status = f"CONNECTED ({w}x{h})"
        except Exception as exc:
            self.adb_status = f"ERR: {exc}"
            self.add_log(f"Gagal connect ADB: {exc}")
            return

        touch = TouchMux(client)
        phones = setup_phone_adb_reverse(phone_port, serial)
        urls: list[str] = []
        if phones:
            urls.append(f"USB adb reverse ({', '.join(phones)}): http://127.0.0.1:{phone_port}")
        for item in get_local_ipv4s():
            urls.append(f"{item} -> http://{item.split(': ')[1]}:{phone_port}")

        self._client = client
        self.phone_urls = urls
        self.mode = "PHONE"
        server = PhoneTouchServer(touch, self.profile, port=phone_port, config_path=self.config_path)

        def _run_phone() -> None:
            async def _runner() -> None:
                self._phone_aio_loop = asyncio.get_running_loop()
                self._phone_stop = asyncio.Event()
                await server.serve(stop_event=self._phone_stop)

            try:
                asyncio.run(_runner())
            finally:
                touch.release_all()
                client.close()

        self._worker = threading.Thread(target=_run_phone, daemon=True)
        self._worker.start()
        self.add_log("Mode HP USB aktif!")

    def launch_mlbb_preset(self, preset: str) -> None:
        self.stop_active_session()
        serial = self.serial_override or self.profile.get("adb_serial", "192.168.240.112:5555")
        try:
            adb_path = find_adb()
        except FileNotFoundError:
            adb_path = "adb"
        cfg_path, cmds = build_preset_commands(preset, adb_path=adb_path, serial=serial)
        self.config_path = cfg_path
        self.profile = load_profile(cfg_path)
        label = "Tablet (864x720)" if preset == "tablet" else "HP Biasa (1366x614)"
        self.add_log(f"Membuka MLBB {label}...")

        def _worker() -> None:
            for cmd in cmds:
                subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.add_log(f"MLBB {label} siap! Tekan [P] (HP) atau [S] (Stick).")

        threading.Thread(target=_worker, daemon=True).start()

    def _safe_add(self, stdscr, y: int, x: int, text: str, attr: int = 0) -> None:
        h, w = stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        try:
            stdscr.addnstr(y, x, text, max(0, w - x - 1), attr)
        except curses.error:
            pass

    def _draw_box(self, stdscr, y: int, x: int, height: int, width: int, title: str = "", attr: int = 0) -> None:
        h, w = stdscr.getmaxyx()
        if height < 3 or width < 6 or y >= h or x >= w:
            return
        bw = min(width, w - x - 1)
        bh = min(height, h - y)
        if bw < 6 or bh < 3:
            return
        self._safe_add(stdscr, y, x, "+" + "-" * (bw - 2) + "+", attr)
        for row in range(1, bh - 1):
            self._safe_add(stdscr, y + row, x, "|", attr)
            self._safe_add(stdscr, y + row, x + bw - 1, "|", attr)
        self._safe_add(stdscr, y + bh - 1, x, "+" + "-" * (bw - 2) + "+", attr)
        if title and bw > len(title) + 6:
            self._safe_add(stdscr, y, x + 2, f" {title} ", attr | curses.A_BOLD)

    def _run_curses(self, stdscr) -> str:
        curses.curs_set(0)
        stdscr.nodelay(True)
        stdscr.timeout(100)
        stdscr.keypad(True)
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_GREEN, -1)
            curses.init_pair(3, curses.COLOR_YELLOW, -1)
            curses.init_pair(4, curses.COLOR_RED, -1)
            curses.init_pair(5, curses.COLOR_BLACK, curses.COLOR_CYAN)

        while True:
            stdscr.erase()
            h, w = stdscr.getmaxyx()
            c_cyan = curses.color_pair(1) | curses.A_BOLD
            c_ok = curses.color_pair(2) | curses.A_BOLD
            c_warn = curses.color_pair(3) | curses.A_BOLD
            c_err = curses.color_pair(4) | curses.A_BOLD
            c_badge = curses.color_pair(5) | curses.A_BOLD

            # Header bar
            self._safe_add(stdscr, 0, 1, " WAYDROID MLBB MAPPER ", c_badge)
            self._safe_add(stdscr, 0, 24, f"Profil: {self.config_path.name}", c_cyan)
            tab1 = "[1] Keymaps" if self.active_tab != 0 else "*[1] Keymaps*"
            tab2 = "[2] HUD & Tuning" if self.active_tab != 1 else "*[2] HUD & Tuning*"
            tabs_str = f"{tab1}  {tab2}"
            if w > len(tabs_str) + 42:
                self._safe_add(stdscr, 0, w - len(tabs_str) - 2, tabs_str, c_cyan)

            # Status box
            self._draw_box(stdscr, 1, 1, 5, w - 2, "STATUS", c_cyan)
            mode_attr = c_ok if self.mode in ("LIVE", "PHONE") else (c_warn if self.mode == "TEST" else 0)
            self._safe_add(stdscr, 2, 3, f"Mode     : [{self.mode}]", mode_attr)
            self._safe_add(stdscr, 2, max(28, w // 2), f"Waydroid ADB : {self.adb_status}", c_ok if "CONNECTED" in self.adb_status else (c_err if "ERR" in self.adb_status else 0))

            kb_state = "ON" if (self._mapper and self._mapper.kb_enabled) else ("OFF (Chat)" if self._mapper else "Standby")
            kb_attr = c_ok if kb_state == "ON" else (c_warn if "OFF" in kb_state else 0)
            toggle_lbl = self.profile["keyboard"].get("toggle_key", "KEY_F1").replace("KEY_", "")
            self._safe_add(stdscr, 3, 3, f"Stick    : {self.gamepad_status}", c_ok if "ERR" not in self.gamepad_status else c_err)
            self._safe_add(stdscr, 3, max(28, w // 2), f"Keyboard ({toggle_lbl}): {kb_state}", kb_attr)

            row = 6
            if self.mode == "PHONE" and self.phone_urls:
                box_h = min(5, 2 + len(self.phone_urls))
                self._draw_box(stdscr, row, 1, box_h, w - 2, "URL HP (USB / TETHERING)", c_ok)
                for idx, u in enumerate(self.phone_urls[: box_h - 2]):
                    self._safe_add(stdscr, row + 1 + idx, 3, u, c_ok)
                row += box_h

            log_box_h = 5 if h >= 20 else 3
            body_h = max(5, h - row - log_box_h - 2)

            if self.active_tab == 0:
                kb_rows, gp_rows = format_binding_rows(self.profile)
                total_rows = max(len(kb_rows), len(gp_rows))
                inner_h = max(1, body_h - 2)
                max_off = max(0, total_rows - inner_h)
                self.scroll_offset = max(0, min(self.scroll_offset, max_off))

                left_w = max(24, (w - 3) // 2)
                right_x = 1 + left_w + 1
                right_w = max(24, w - right_x - 1)
                self._draw_box(stdscr, row, 1, body_h, left_w, "KEYBOARD + MOUSE", c_cyan)
                self._draw_box(stdscr, row, right_x, body_h, right_w, "STICK (USB / BT)", c_cyan)

                for i in range(inner_h):
                    idx = self.scroll_offset + i
                    if idx < len(kb_rows):
                        k, act = kb_rows[idx]
                        self._safe_add(stdscr, row + 1 + i, 3, f"[{k}]", c_warn)
                        self._safe_add(stdscr, row + 1 + i, 20, f"-> {act}")
                    if idx < len(gp_rows):
                        b, act = gp_rows[idx]
                        self._safe_add(stdscr, row + 1 + i, right_x + 2, f"[{b}]", c_warn)
                        self._safe_add(stdscr, row + 1 + i, right_x + 17, f"-> {act}")
            else:
                hud_rows = format_hud_rows(self.profile)
                inner_h = max(1, body_h - 2)
                cols = 2 if w >= 72 else 1
                rows_per_col = (len(hud_rows) + cols - 1) // cols
                max_off = max(0, rows_per_col - inner_h)
                self.scroll_offset = max(0, min(self.scroll_offset, max_off))
                self._draw_box(stdscr, row, 1, body_h, w - 2, "KOORDINAT HUD & TUNING", c_cyan)
                col_w = (w - 6) // cols
                for i in range(inner_h):
                    idx = self.scroll_offset + i
                    for c_idx in range(cols):
                        item_idx = idx + c_idx * rows_per_col
                        if item_idx < len(hud_rows):
                            hk, hv = hud_rows[item_idx]
                            cx = 3 + c_idx * col_w
                            self._safe_add(stdscr, row + 1 + i, cx, f"{hk:<17s}", c_warn)
                            self._safe_add(stdscr, row + 1 + i, cx + 18, hv)

            log_y = row + body_h
            self._draw_box(stdscr, log_y, 1, log_box_h, w - 2, "LOG AKTIVITAS", c_cyan)
            for idx, line in enumerate(list(self.logs)[-(log_box_h - 2) :]):
                self._safe_add(stdscr, log_y + 1 + idx, 3, line)

            menu = "[S] Live  [P] HP USB  [H] MLBB HP  [B] MLBB Tablet  [K] Keymap  [G] Stick  [C] HUD  [1/2] Tab  [Q] Keluar"
            self._safe_add(stdscr, h - 1, 1, menu, c_cyan)
            stdscr.noutrefresh()
            curses.doupdate()

            ch = stdscr.getch()
            if ch == -1:
                continue
            if ch == curses.KEY_UP:
                self.scroll_offset = max(0, self.scroll_offset - 1)
                continue
            if ch == curses.KEY_DOWN:
                self.scroll_offset += 1
                continue
            key = chr(ch).lower() if 0 <= ch <= 255 else ""
            if key == "q":
                self.stop_active_session()
                return "quit"
            if key == "1":
                self.active_tab = 0
                self.scroll_offset = 0
            elif key == "2":
                self.active_tab = 1
                self.scroll_offset = 0
            elif key == "s":
                if self.mode == "LIVE":
                    self.stop_active_session()
                else:
                    self.start_mapper(test_only=False)
            elif key == "t":
                if self.mode == "TEST":
                    self.stop_active_session()
                else:
                    self.start_mapper(test_only=True)
            elif key == "p":
                if self.mode == "PHONE":
                    self.stop_active_session()
                else:
                    self.start_phone()
            elif key == "h":
                self.launch_mlbb_preset("phone")
            elif key == "b":
                self.launch_mlbb_preset("tablet")
            elif key in ("k", "g", "c"):
                self.stop_active_session()
                return f"action:{key}"


def run_tui(config_path: Path = DEFAULT_CONFIG_PATH, serial: str | None = None) -> int:
    app = MapperTUI(config_path=config_path, serial=serial)
    try:
        while True:
            res = curses.wrapper(app._run_curses)
            if res == "quit":
                break
            profile = load_profile(config_path)
            if res == "action:k":
                run_keyboard_calibration(profile, config_path)
                input("\nTekan Enter untuk kembali ke TUI...")
            elif res == "action:g":
                run_stick_calibration(profile, config_path)
                input("\nTekan Enter untuk kembali ke TUI...")
            elif res == "action:c":
                cal_script = Path(__file__).resolve().with_name("calibrate.py")
                subprocess.run([sys.executable, str(cal_script), "--config", str(config_path)], check=False)
            app.profile = load_profile(config_path)
    except KeyboardInterrupt:
        app.stop_active_session()
    return 0
