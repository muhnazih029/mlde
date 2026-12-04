#!/usr/bin/env python3
"""Entry point for Waydroid Mobile Legends Gamepad + Keyboard/Mouse Mapper."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from pathlib import Path

from config import DEFAULT_CONFIG_PATH, load_profile
from input_devices import EvdevInputLoop
from keyboard_wizard import run_keyboard_calibration
from moba_mapper import MobaMapper
from phone_touch_server import PhoneTouchServer, get_local_ipv4s, setup_phone_adb_reverse
from scrcpy_client import ACTION_DOWN, ACTION_MOVE, ACTION_UP, ScrcpyTouchClient, TouchMux
from stick_wizard import find_first_gamepad, run_stick_calibration
from tui import run_tui


def _run_raw_stick_debug() -> int:
    from evdev import ecodes
    from input_devices import GAMEPAD_AXIS_CODES, GAMEPAD_BUTTON_CODES, normalize_abs_value

    found = find_first_gamepad()
    if found is None:
        print("Gamepad tidak terdeteksi.", file=sys.stderr)
        return 1
    dev, abs_map = found
    print(f"Membaca raw stick: {dev.name} ({dev.path}) — tekan Ctrl+C untuk berhenti.")
    axes = {"ABS_X": 0.0, "ABS_Y": 0.0, "ABS_RX": 0.0, "ABS_RY": 0.0, "ABS_Z": 0.0, "ABS_RZ": 0.0}
    try:
        for ev in dev.read_loop():
            if ev.type == ecodes.EV_KEY and ev.value in (0, 1):
                name = GAMEPAD_BUTTON_CODES.get(ev.code, f"KEY_{ev.code}")
                print(f"\n[BTN] {name:12s} ({ev.code}) -> {'DOWN' if ev.value else 'UP'}")
            elif ev.type == ecodes.EV_ABS and ev.code in GAMEPAD_AXIS_CODES:
                name = GAMEPAD_AXIS_CODES[ev.code]
                info = abs_map.get(ev.code)
                if info is not None:
                    axes[name] = normalize_abs_value(ev.code, ev.value, info)
            elif ev.type == ecodes.EV_SYN and ev.code == ecodes.SYN_REPORT:
                print(
                    f"[AXIS] L=({axes['ABS_X']:+.2f}, {axes['ABS_Y']:+.2f}) "
                    f"R=({axes['ABS_RX']:+.2f}, {axes['ABS_RY']:+.2f}) "
                    f"LT={axes['ABS_Z']:.2f} RT={axes['ABS_RZ']:.2f}   ",
                    end="\r",
                    flush=True,
                )
    except KeyboardInterrupt:
        print()
    finally:
        dev.close()
    return 0


async def _watch_phone_adb_reverse(
    port: int,
    waydroid_serial: str,
    stop_event: asyncio.Event,
    interval_s: float = 3.0,
    initial_phones: list[str] | tuple[str, ...] = (),
) -> None:
    """Periodically attach `adb reverse` so USB phones plugged in later work automatically."""
    known = set(initial_phones)
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_s)
            return
        except asyncio.TimeoutError:
            pass
        try:
            phones = await asyncio.to_thread(setup_phone_adb_reverse, port, waydroid_serial)
        except Exception as exc:
            logging.debug("adb reverse poll failed: %s", exc)
            continue
        new_phones = [p for p in phones if p not in known]
        if new_phones:
            print(
                f"- HP USB terdeteksi ({', '.join(new_phones)}) -> adb reverse aktif! "
                f"Buka di browser HP: http://127.0.0.1:{port}",
                flush=True,
            )
        known = set(phones)


def _run_phone_mode(
    touch: TouchMux,
    profile: dict,
    waydroid_serial: str,
    port: int,
    client: ScrcpyTouchClient | StdoutSink,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> int:
    phones = setup_phone_adb_reverse(port, waydroid_serial) if not isinstance(client, StdoutSink) else []
    ips = get_local_ipv4s()
    print(f"Phone Multi-Touch Controller aktif ({touch.width}x{touch.height})!")
    if phones:
        print(f"- HP USB terdeteksi ({', '.join(phones)}) -> adb reverse aktif!")
        print(f"  Buka di browser HP:  http://127.0.0.1:{port}")
    else:
        print(f"- Untuk kabel USB via adb reverse: aktifkan USB Debugging di HP (bisa dicolok kapan saja).")
    if ips:
        print("- Atau via USB Tethering / LAN, buka di browser HP:")
        for item in ips:
            iface_ip = item.split(": ")[1]
            print(f"  http://{iface_ip}:{port}  ({item})")
    print("Tekan tombol 'Fullscreen' di HP agar layar hitam penuh & landscape. Ctrl+C untuk berhenti.")

    server = PhoneTouchServer(touch, profile, port=port, config_path=config_path)

    async def _runner() -> None:
        loop = asyncio.get_running_loop()
        stop_event = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass
        adb_watcher = (
            asyncio.create_task(
                _watch_phone_adb_reverse(port, waydroid_serial, stop_event, initial_phones=phones)
            )
            if not isinstance(client, StdoutSink)
            else None
        )
        try:
            await server.serve(stop_event=stop_event)
        finally:
            if adb_watcher is not None:
                adb_watcher.cancel()
                await asyncio.gather(adb_watcher, return_exceptions=True)

    try:
        asyncio.run(_runner())
    except KeyboardInterrupt:
        pass
    finally:
        touch.release_all()
        client.close()
    return 0


class StdoutSink:
    """Prints simulated touch events without connecting to ADB (for --test-input)."""

    _NAMES = {ACTION_DOWN: "DOWN", ACTION_UP: "UP", ACTION_MOVE: "MOVE"}

    def __init__(self, width: int = 1366, height: int = 614) -> None:
        self.width = width
        self.height = height

    def send_touch(self, action: int, pointer_id: int, x: int, y: int) -> None:
        print(f"[TOUCH] {self._NAMES.get(action, str(action)):4s} ptr={pointer_id} ({x}, {y})")

    def close(self) -> None:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Waydroid MLBB Twin-Stick Gamepad & Keyboard/Mouse Touch Mapper"
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--serial", default=None, help="ADB serial (default from profile)")
    parser.add_argument("--no-gamepad", action="store_true", help="Disable gamepad input")
    parser.add_argument("--no-keyboard", action="store_true", help="Disable keyboard/mouse input")
    parser.add_argument(
        "--test-input",
        action="store_true",
        help="Dry-run: print touch events to terminal without connecting to Waydroid",
    )
    parser.add_argument(
        "--calibrate-stick",
        action="store_true",
        help="Interactive wizard to bind gamepad buttons (USB/Bluetooth)",
    )
    parser.add_argument(
        "--calibrate-keyboard",
        action="store_true",
        help="Interactive wizard to bind keyboard keys",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="Launch interactive TUI dashboard (Stick + Keyboard + Phone + Remapper)",
    )
    parser.add_argument(
        "--only",
        nargs="+",
        help="Optional action names for --calibrate-stick / --calibrate-keyboard",
    )
    parser.add_argument(
        "--raw-stick",
        action="store_true",
        help="Print raw normalized gamepad buttons and analog X/Y values for debugging",
    )
    parser.add_argument(
        "--phone",
        action="store_true",
        help="Start black multi-touch phone web controller over USB (adb reverse / USB tethering)",
    )
    parser.add_argument(
        "--with-phone",
        action="store_true",
        help="Start phone web controller in background alongside gamepad + keyboard mapper",
    )
    parser.add_argument(
        "--phone-port",
        type=int,
        default=8765,
        help="Port for --phone touch controller (default: 8765)",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="[%(levelname)s] %(message)s",
    )

    profile = load_profile(args.config)
    if args.tui:
        return run_tui(config_path=args.config, serial=args.serial)
    if args.calibrate_stick:
        return run_stick_calibration(profile, args.config, only=args.only)
    if args.calibrate_keyboard:
        return run_keyboard_calibration(profile, args.config, only=args.only)
    if args.raw_stick:
        return _run_raw_stick_debug()

    serial = args.serial or profile.get("adb_serial", "192.168.240.112:5555")
    port = int(profile.get("forward_port", 27183))

    if args.test_input:
        client: ScrcpyTouchClient | StdoutSink = StdoutSink()
        w, h = client.width, client.height
    else:
        client = ScrcpyTouchClient(serial=serial, forward_port=port)
        try:
            w, h = client.connect()
        except Exception as exc:
            print(f"Error connecting to Waydroid ADB/scrcpy-server: {exc}", file=sys.stderr)
            return 1

    touch = TouchMux(client)
    if args.phone:
        return _run_phone_mode(touch, profile, serial, args.phone_port, client, args.config)

    phone_stop = None
    if args.with_phone:
        import threading

        phones = setup_phone_adb_reverse(args.phone_port, serial) if not isinstance(client, StdoutSink) else []
        ips = get_local_ipv4s()
        phone_server = PhoneTouchServer(touch, profile, port=args.phone_port, config_path=args.config)
        phone_stop = threading.Event()

        def _phone_bg() -> None:
            async def _bg_serve() -> None:
                stop_ev = asyncio.Event()

                async def _watch() -> None:
                    while not phone_stop.is_set():
                        await asyncio.sleep(0.2)
                    stop_ev.set()

                watcher = asyncio.create_task(_watch())
                adb_watcher = (
                    asyncio.create_task(
                        _watch_phone_adb_reverse(
                            args.phone_port,
                            serial,
                            stop_ev,
                            initial_phones=phones,
                        )
                    )
                    if not isinstance(client, StdoutSink)
                    else None
                )
                try:
                    await phone_server.serve(stop_event=stop_ev)
                finally:
                    watcher.cancel()
                    if adb_watcher is not None:
                        adb_watcher.cancel()
                        await asyncio.gather(adb_watcher, return_exceptions=True)

            asyncio.run(_bg_serve())

        threading.Thread(target=_phone_bg, daemon=True).start()
        print(f"- Phone Web Controller aktif di port {args.phone_port}:")
        if phones:
            print(f"  USB adb reverse ({', '.join(phones)}): http://127.0.0.1:{args.phone_port}")
        for item in ips:
            print(f"  LAN/Tethering ({item}): http://{item.split(': ')[1]}:{args.phone_port}")

    mapper = MobaMapper(touch, profile)
    loop = EvdevInputLoop(
        mapper,
        enable_gamepad=not args.no_gamepad,
        enable_keyboard=not args.no_keyboard,
        status_cb=print,
    )

    def _shutdown(_signum: int, _frame: object) -> None:
        loop.stop()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    print(
        f"Waydroid MLBB Mapper aktif ({w}x{h})!\n"
        f"- Config: {args.config}\n"
        "- Stick (USB/BT): Left Stick jalan | X/Y/B/RB tahan + Right Stick arahin skill | LB/R3 cancel | A basic attack\n"
        "- Keyboard+Mouse: WASD jalan | Q/E/R/F tahan + gerakkan mouse / panah untuk arahin skill | C cancel | Space attack\n"
        f"- Tekan {profile['keyboard'].get('toggle_key', 'KEY_F1')} untuk toggle Keyboard ON/OFF (saat mau chat).\n"
        "Tekan Ctrl+C untuk berhenti."
    )

    try:
        loop.run()
    finally:
        if phone_stop is not None:
            phone_stop.set()
        mapper.release_all()
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
