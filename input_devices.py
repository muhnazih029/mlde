"""Hotplug Linux evdev reader for USB/Bluetooth gamepads, keyboards, and mice."""

from __future__ import annotations

import logging
import select
import threading
import time
from typing import Callable

import evdev
from evdev import ecodes

from moba_mapper import MobaMapper

logger = logging.getLogger(__name__)

GAMEPAD_BUTTON_CODES = {
    ecodes.BTN_SOUTH: "BTN_SOUTH",
    ecodes.BTN_EAST: "BTN_EAST",
    ecodes.BTN_C: "BTN_C",
    ecodes.BTN_NORTH: "BTN_NORTH",
    ecodes.BTN_WEST: "BTN_WEST",
    ecodes.BTN_Z: "BTN_Z",
    ecodes.BTN_TL: "BTN_TL",
    ecodes.BTN_TR: "BTN_TR",
    ecodes.BTN_TL2: "BTN_TL2",
    ecodes.BTN_TR2: "BTN_TR2",
    ecodes.BTN_SELECT: "BTN_SELECT",
    ecodes.BTN_START: "BTN_START",
    ecodes.BTN_MODE: "BTN_MODE",
    ecodes.BTN_THUMBL: "BTN_THUMBL",
    ecodes.BTN_THUMBR: "BTN_THUMBR",
    ecodes.KEY_MENU: "KEY_MENU",
    ecodes.BTN_DPAD_UP: "DPAD_UP",
    ecodes.BTN_DPAD_DOWN: "DPAD_DOWN",
    ecodes.BTN_DPAD_LEFT: "DPAD_LEFT",
    ecodes.BTN_DPAD_RIGHT: "DPAD_RIGHT",
}

GAMEPAD_AXIS_CODES = {
    ecodes.ABS_X: "ABS_X",
    ecodes.ABS_Y: "ABS_Y",
    ecodes.ABS_RX: "ABS_RX",
    ecodes.ABS_RY: "ABS_RY",
    ecodes.ABS_Z: "ABS_Z",
    ecodes.ABS_RZ: "ABS_RZ",
    ecodes.ABS_HAT0X: "ABS_HAT0X",
    ecodes.ABS_HAT0Y: "ABS_HAT0Y",
}


def classify_device(dev: evdev.InputDevice) -> str | None:
    """Return 'gamepad', 'desktop' (keyboard/mouse/combo), or None for an evdev device."""
    caps = dev.capabilities(verbose=False)
    keys = set(caps.get(ecodes.EV_KEY, []))
    abs_codes = {
        item[0] if isinstance(item, tuple) else item
        for item in caps.get(ecodes.EV_ABS, [])
    }
    rel_codes = set(caps.get(ecodes.EV_REL, []))

    has_gamepad_btn = bool(keys & {ecodes.BTN_SOUTH, ecodes.BTN_GAMEPAD, ecodes.BTN_TRIGGER})
    has_stick_axes = ecodes.ABS_X in abs_codes and ecodes.ABS_Y in abs_codes
    if has_gamepad_btn and has_stick_axes:
        return "gamepad"

    has_kbd = ecodes.KEY_W in keys and ecodes.KEY_SPACE in keys and ecodes.KEY_Q in keys
    has_mouse = ecodes.REL_X in rel_codes and ecodes.REL_Y in rel_codes and ecodes.BTN_LEFT in keys
    if has_kbd or has_mouse:
        return "desktop"

    return None


def normalize_abs_value(code: int, raw: int, absinfo: evdev.AbsInfo) -> float:
    """Normalize evdev ABS axis value to [-1.0, 1.0] (sticks/hats) or [0.0, 1.0] (triggers)."""
    if code in (ecodes.ABS_HAT0X, ecodes.ABS_HAT0Y):
        return float(max(-1, min(1, raw)))

    span = absinfo.max - absinfo.min
    if span <= 0:
        return 0.0

    if code in (ecodes.ABS_Z, ecodes.ABS_RZ) and absinfo.min >= 0:
        return max(0.0, min(1.0, (raw - absinfo.min) / span))

    # Signed sticks (-32768..32767) or unsigned sticks (0..255 on some BT pads)
    center = (absinfo.max + absinfo.min) / 2.0
    half_span = span / 2.0
    if half_span <= 0:
        return 0.0
    return max(-1.0, min(1.0, (raw - center) / half_span))


class EvdevInputLoop:
    """Watches /dev/input/event* with hotplug recovery and feeds MobaMapper."""

    def __init__(
        self,
        mapper: MobaMapper,
        enable_gamepad: bool = True,
        enable_keyboard: bool = True,
        rescan_interval: float = 1.0,
        status_cb: Callable[[str], None] | None = None,
    ) -> None:
        self.mapper = mapper
        self.enable_gamepad = enable_gamepad
        self.enable_keyboard = enable_keyboard
        self.rescan_interval = rescan_interval
        self.status_cb = status_cb

        self._stop_event = threading.Event()
        self._devices: dict[str, tuple[str, evdev.InputDevice, dict[int, evdev.AbsInfo]]] = {}
        self._pending_axes: dict[str, dict[str, float]] = {}
        self._last_scan = 0.0

    def stop(self) -> None:
        self._stop_event.set()

    def _emit_status(self, msg: str) -> None:
        logger.info(msg)
        if self.status_cb:
            self.status_cb(msg)

    def _scan_devices(self) -> None:
        now = time.monotonic()
        if now - self._last_scan < self.rescan_interval:
            return
        self._last_scan = now

        try:
            paths = evdev.list_devices()
        except OSError:
            return

        for path in paths:
            if path in self._devices:
                continue
            try:
                dev = evdev.InputDevice(path)
                kind = classify_device(dev)
                if kind is None:
                    dev.close()
                    continue
                if kind == "gamepad" and not self.enable_gamepad:
                    dev.close()
                    continue
                if kind == "desktop" and not self.enable_keyboard:
                    dev.close()
                    continue

                abs_map: dict[int, evdev.AbsInfo] = {}
                if kind == "gamepad":
                    caps = dev.capabilities(verbose=False)
                    for item in caps.get(ecodes.EV_ABS, []):
                        if isinstance(item, tuple):
                            abs_map[item[0]] = item[1]
                self._devices[path] = (kind, dev, abs_map)
                self._emit_status(f"[+] Connected {kind}: {dev.name} ({path})")
            except (PermissionError, OSError) as exc:
                logger.debug("Skipping %s: %s", path, exc)

    def _drop_device(self, path: str) -> None:
        entry = self._devices.pop(path, None)
        self._pending_axes.pop(path, None)
        if not entry:
            return
        kind, dev, _ = entry
        try:
            dev.close()
        except OSError:
            pass
        self._emit_status(f"[-] Disconnected {kind}: {dev.name} ({path})")
        if kind == "gamepad":
            self.mapper.on_gamepad_disconnect()

    def _flush_pending_axes(self, path: str) -> None:
        pending = self._pending_axes.pop(path, None)
        if not pending:
            return
        if "ABS_X" in pending or "ABS_Y" in pending:
            self.mapper.handle_gamepad_axes_pair(
                "left", pending.pop("ABS_X", None), pending.pop("ABS_Y", None)
            )
        if "ABS_RX" in pending or "ABS_RY" in pending:
            self.mapper.handle_gamepad_axes_pair(
                "right", pending.pop("ABS_RX", None), pending.pop("ABS_RY", None)
            )
        for axis_name, norm in pending.items():
            self.mapper.handle_gamepad_axis(axis_name, norm)

    def _handle_event(
        self, path: str, kind: str, abs_map: dict[int, evdev.AbsInfo], event: evdev.InputEvent
    ) -> None:
        if kind == "gamepad":
            if event.type == ecodes.EV_ABS and event.code in GAMEPAD_AXIS_CODES:
                axis_name = GAMEPAD_AXIS_CODES[event.code]
                info = abs_map.get(event.code)
                if info is None:
                    return
                norm = normalize_abs_value(event.code, event.value, info)
                self._pending_axes.setdefault(path, {})[axis_name] = norm
            elif event.type == ecodes.EV_SYN and event.code == ecodes.SYN_REPORT:
                self._flush_pending_axes(path)
            elif event.type == ecodes.EV_KEY and event.code in GAMEPAD_BUTTON_CODES:
                self._flush_pending_axes(path)
                btn_name = GAMEPAD_BUTTON_CODES[event.code]
                if btn_name.startswith("DPAD_"):
                    self._handle_dpad_button(btn_name, event.value != 0)
                else:
                    self.mapper.handle_gamepad_button(btn_name, event.value != 0)
        elif kind == "desktop":
            if event.type == ecodes.EV_KEY and event.value in (0, 1):
                key_name = ecodes.KEY.get(event.code)
                if isinstance(key_name, list):
                    key_name = key_name[0]
                if isinstance(key_name, str):
                    self.mapper.handle_keyboard_key(key_name, event.value == 1)
            elif event.type == ecodes.EV_REL:
                if event.code == ecodes.REL_X:
                    self.mapper.handle_mouse_rel(float(event.value), 0.0)
                elif event.code == ecodes.REL_Y:
                    self.mapper.handle_mouse_rel(0.0, float(event.value))

    def _handle_dpad_button(self, btn_name: str, pressed: bool) -> None:
        mapping = {
            "DPAD_LEFT": ("ABS_HAT0X", -1.0 if pressed else 0.0),
            "DPAD_RIGHT": ("ABS_HAT0X", 1.0 if pressed else 0.0),
            "DPAD_UP": ("ABS_HAT0Y", -1.0 if pressed else 0.0),
            "DPAD_DOWN": ("ABS_HAT0Y", 1.0 if pressed else 0.0),
        }
        axis_name, val = mapping[btn_name]
        self.mapper.handle_gamepad_axis(axis_name, val)

    def run(self) -> None:
        """Blocking event loop until stop() is called."""
        try:
            while not self._stop_event.is_set():
                self._scan_devices()
                if not self._devices:
                    time.sleep(0.25)
                    continue

                fd_to_path = {dev.fd: path for path, (_, dev, _) in self._devices.items()}
                try:
                    readable, _, _ = select.select(list(fd_to_path.keys()), [], [], 0.25)
                except (ValueError, OSError):
                    for path in list(self._devices):
                        self._drop_device(path)
                    continue

                for fd in readable:
                    path = fd_to_path.get(fd)
                    if path not in self._devices:
                        continue
                    kind, dev, abs_map = self._devices[path]
                    try:
                        for event in dev.read():
                            self._handle_event(path, kind, abs_map, event)
                        self._flush_pending_axes(path)
                    except BlockingIOError:
                        continue
                    except OSError:
                        self._drop_device(path)
        finally:
            for path in list(self._devices):
                self._drop_device(path)
            self.mapper.release_all()
