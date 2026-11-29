"""Lightweight curses TUI dashboard, live status monitor, and launcher."""

from __future__ import annotations

import asyncio
import curses
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from config import DEFAULT_CONFIG_PATH, load_profile
from input_devices import EvdevInputLoop
from keyboard_wizard import run_keyboard_calibration
from moba_mapper import MobaMapper
from phone_touch_server import PhoneTouchServer, get_local_ipv4s, setup_phone_adb_reverse
from scrcpy_client import ACTION_DOWN, ACTION_MOVE, ACTION_UP, ScrcpyTouchClient, TouchMux
from stick_wizard import run_stick_calibration


def format_binding_rows(profile: dict[str, Any]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return formatted (key, action) pairs for Keyboard and Gamepad panels."""
    kb = profile["keyboard"]
    mv = kb.get("move_keys", {})
    kb_rows: list[tuple[str, str]] = [
        (kb.get("toggle_key", "KEY_F1"), "Toggle Keyboard ON/OFF"),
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
        ("Analog Kiri", "Jalan 360°"),
        ("Analog Kanan", "Arahkan Skill saat ditahan"),
    ]
    for btn, action in gp.get("bindings", {}).items():
        gp_rows.append((btn, action))
    return kb_rows, gp_rows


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
        self.logs: deque[str] = deque(maxlen=7)
        self.mode: str = "IDLE"  # IDLE | LIVE | TEST | PHONE
        self.adb_status: str = "Standby"
        self.gamepad_status: str = "Menunggu Start..."
        self.phone_urls: list[str] = []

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

    def _safe_add(self, stdscr, y: int, x: int, text: str, attr: int = 0) -> None:
        h, w = stdscr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        try:
            stdscr.addnstr(y, x, text, max(0, w - x - 1), attr)
        except curses.error:
            pass

    def _run_curses(self, stdscr) -> str:
        curses.curs_set(0)
        stdscr.nodelay(True)
        stdscr.timeout(100)
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_GREEN, -1)
            curses.init_pair(3, curses.COLOR_YELLOW, -1)
            curses.init_pair(4, curses.COLOR_RED, -1)

        while True:
            stdscr.erase()
            h, w = stdscr.getmaxyx()
            c_title = curses.color_pair(1) | curses.A_BOLD
            c_ok = curses.color_pair(2) | curses.A_BOLD
            c_warn = curses.color_pair(3) | curses.A_BOLD
            c_err = curses.color_pair(4) | curses.A_BOLD

            self._safe_add(stdscr, 0, 1, "WAYDROID MLBB MAPPER — TUI DASHBOARD", c_title)
            self._safe_add(stdscr, 1, 1, f"Config: {self.config_path}")

            mode_attr = c_ok if self.mode in ("LIVE", "PHONE") else (c_warn if self.mode == "TEST" else 0)
            self._safe_add(stdscr, 2, 1, f"Mode: {self.mode:<6s} | Waydroid ADB: {self.adb_status}", mode_attr)

            kb_state = "ON" if (self._mapper and self._mapper.kb_enabled) else ("OFF (Chat)" if self._mapper else "Standby")
            kb_attr = c_ok if kb_state == "ON" else (c_warn if "OFF" in kb_state else 0)
            self._safe_add(stdscr, 3, 1, f"Stick: {self.gamepad_status}", c_ok if "ERR" not in self.gamepad_status else c_err)
            self._safe_add(stdscr, 4, 1, f"Keyboard ({self.profile['keyboard'].get('toggle_key','KEY_F1')}): {kb_state}", kb_attr)

            row = 6
            if self.mode == "PHONE" and self.phone_urls:
                self._safe_add(stdscr, row, 1, "Buka URL di HP (USB / Tethering):", c_title)
                row += 1
                for u in self.phone_urls[:3]:
                    self._safe_add(stdscr, row, 3, u, c_ok)
                    row += 1
                row += 1

            kb_rows, gp_rows = format_binding_rows(self.profile)
            mid = max(36, w // 2)
            self._safe_add(stdscr, row, 1, "[ KEYBOARD + MOUSE ]", c_title)
            self._safe_add(stdscr, row, mid, "[ STICK (USB / BT) ]", c_title)
            row += 1

            max_table_rows = max(4, h - row - 10)
            for i in range(min(max_table_rows, max(len(kb_rows), len(gp_rows)))):
                if i < len(kb_rows):
                    k, act = kb_rows[i]
                    self._safe_add(stdscr, row + i, 2, f"{k:<16s} -> {act}")
                if i < len(gp_rows):
                    b, act = gp_rows[i]
                    self._safe_add(stdscr, row + i, mid + 1, f"{b:<14s} -> {act}")

            log_y = max(row + min(max_table_rows, max(len(kb_rows), len(gp_rows))) + 1, h - 8)
            if log_y < h - 3:
                self._safe_add(stdscr, log_y, 1, "[ LOG ]", c_title)
                for idx, line in enumerate(list(self.logs)[-4:]):
                    if log_y + 1 + idx < h - 2:
                        self._safe_add(stdscr, log_y + 1 + idx, 2, line)

            menu = "[S] Start/Stop Live  [T] Test Input  [P] Mode HP USB  [K] Remap Keyboard  [G] Remap Stick  [C] Kalibrasi HUD  [Q] Keluar"
            self._safe_add(stdscr, h - 1, 1, menu, c_title)
            stdscr.refresh()

            ch = stdscr.getch()
            if ch == -1:
                continue
            key = chr(ch).lower() if 0 <= ch <= 255 else ""
            if key == "q":
                self.stop_active_session()
                return "quit"
            if key == "s":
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
