"""Interactive terminal wizard to bind any USB/Bluetooth gamepad buttons for MLBB."""

from __future__ import annotations

import select
import sys
import time
from pathlib import Path
from typing import Any

import evdev
from evdev import ecodes

from config import save_profile
from input_devices import GAMEPAD_BUTTON_CODES, classify_device, normalize_abs_value

STICK_STEPS: list[tuple[str, str]] = [
    ("basic_attack", "Basic Attack (mis. Kotak / X)"),
    ("minion_attack", "Attack Minion (mis. Silang / A)"),
    ("turret_attack", "Attack Turret (mis. Bulat / O)"),
    ("skill1", "Skill 1 (mis. R1)"),
    ("skill2", "Skill 2 (mis. Segitiga / L1)"),
    ("skill3", "Skill 3 / Ulti (mis. R2)"),
    ("spell", "Battle Spell (mis. L2)"),
    ("cancel_or_mod", "Cancel / Modifier (tahan skill -> cancel; tahan + skill -> upgrade)"),
    ("cancel_cast", "Cancel Cepat (tombol khusus cancel saja, mis. R3)"),
    ("recall", "Recall (D-Pad Bawah)"),
    ("regen", "Regen (D-Pad Kiri)"),
    ("shop", "Shop (Select / Menu)"),
    ("scoreboard", "Scoreboard (Start)"),
]


def find_first_gamepad() -> tuple[evdev.InputDevice, dict[int, evdev.AbsInfo]] | None:
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
            if classify_device(dev) == "gamepad":
                caps = dev.capabilities(verbose=False)
                abs_map = {
                    item[0]: item[1]
                    for item in caps.get(ecodes.EV_ABS, [])
                    if isinstance(item, tuple)
                }
                return dev, abs_map
            dev.close()
        except OSError:
            continue
    return None


def parse_step_selection(
    selection: str, steps: list[tuple[str, str]] = STICK_STEPS
) -> list[tuple[str, str]]:
    """Parse 'all', space/comma-separated 1-based numbers, or action names into steps."""
    raw = selection.strip().lower()
    if not raw or raw == "all":
        return list(steps)

    tokens = [t.strip() for t in raw.replace(",", " ").split() if t.strip()]
    chosen: list[tuple[str, str]] = []
    seen: set[str] = set()
    by_name = {action: (action, label) for action, label in steps}

    for tok in tokens:
        if tok.isdigit():
            idx = int(tok) - 1
            if 0 <= idx < len(steps):
                act, lbl = steps[idx]
                if act not in seen:
                    seen.add(act)
                    chosen.append((act, lbl))
        elif tok in by_name and tok not in seen:
            seen.add(tok)
            chosen.append(by_name[tok])
    return chosen


def _drain_events(dev: evdev.InputDevice) -> None:
    try:
        while dev.read_one() is not None:
            pass
    except BlockingIOError:
        pass


def _wait_release(dev: evdev.InputDevice, abs_map: dict[int, evdev.AbsInfo], token: str) -> None:
    """Wait briefly until the pressed button/trigger is released so it doesn't bleed into next step."""
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        readable, _, _ = select.select([dev.fd], [], [], 0.05)
        if not readable:
            continue
        try:
            events = list(dev.read())
        except BlockingIOError:
            continue
        for ev in events:
            if ev.type == ecodes.EV_KEY and ev.value == 0:
                if GAMEPAD_BUTTON_CODES.get(ev.code) == token:
                    return
            elif ev.type == ecodes.EV_ABS:
                info = abs_map.get(ev.code)
                if info is None:
                    continue
                val = normalize_abs_value(ev.code, ev.value, info)
                if token == "LT" and ev.code == ecodes.ABS_Z and val < 0.25:
                    return
                if token == "RT" and ev.code == ecodes.ABS_RZ and val < 0.25:
                    return
                if token.startswith("DPAD_") and ev.code in (ecodes.ABS_HAT0X, ecodes.ABS_HAT0Y) and int(round(val)) == 0:
                    return


def _wait_for_token(dev: evdev.InputDevice, abs_map: dict[int, evdev.AbsInfo]) -> str | None:
    """Wait for one gamepad button/trigger/dpad press, or Enter on stdin to skip."""
    _drain_events(dev)
    stdin_fd = sys.stdin.fileno()
    while True:
        readable, _, _ = select.select([dev.fd, stdin_fd], [], [], 0.2)
        if stdin_fd in readable:
            sys.stdin.readline()
            return None
        if dev.fd not in readable:
            continue
        try:
            events = list(dev.read())
        except BlockingIOError:
            continue
        for ev in events:
            if ev.type == ecodes.EV_KEY and ev.value == 1:
                if ev.code in GAMEPAD_BUTTON_CODES:
                    tok = GAMEPAD_BUTTON_CODES[ev.code]
                    _wait_release(dev, abs_map, tok)
                    _drain_events(dev)
                    return tok
            elif ev.type == ecodes.EV_ABS:
                info = abs_map.get(ev.code)
                if info is None:
                    continue
                val = normalize_abs_value(ev.code, ev.value, info)
                tok: str | None = None
                if ev.code == ecodes.ABS_Z and val >= 0.65:
                    tok = "LT"
                elif ev.code == ecodes.ABS_RZ and val >= 0.65:
                    tok = "RT"
                elif ev.code == ecodes.ABS_HAT0X and int(round(val)) != 0:
                    tok = "DPAD_LEFT" if val < 0 else "DPAD_RIGHT"
                elif ev.code == ecodes.ABS_HAT0Y and int(round(val)) != 0:
                    tok = "DPAD_UP" if val < 0 else "DPAD_DOWN"
                if tok:
                    _wait_release(dev, abs_map, tok)
                    _drain_events(dev)
                    return tok


def build_updated_bindings(
    existing_bindings: dict[str, str], captured: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Apply captured token->action pairs cleanly and keep LB+Skill upgrade mod_bindings synced."""
    bindings = dict(existing_bindings)
    for action in captured.values():
        for tok in [k for k, v in bindings.items() if v == action]:
            del bindings[tok]
    for token, action in captured.items():
        bindings[token] = action

    mod_bindings: dict[str, str] = {}
    upgrade_map = {"skill1": "upgrade1", "skill2": "upgrade2", "skill3": "upgrade3"}
    for token, action in bindings.items():
        if action in upgrade_map:
            mod_bindings[token] = upgrade_map[action]
    return bindings, mod_bindings


def _format_current_tokens(bindings: dict[str, str]) -> dict[str, list[str]]:
    rev: dict[str, list[str]] = {}
    for tok, act in bindings.items():
        rev.setdefault(act, []).append(tok)
    return rev


def run_stick_calibration(
    profile: dict[str, Any], config_path: Path, only: list[str] | None = None
) -> int:
    found = find_first_gamepad()
    if found is None:
        print("Gamepad tidak terdeteksi. Pastikan stick USB/Bluetooth sudah tersambung.", file=sys.stderr)
        return 1

    dev, abs_map = found
    print(f"Stick terdeteksi: {dev.name} ({dev.path})")
    rev = _format_current_tokens(profile["gamepad"]["bindings"])

    if only:
        steps = parse_step_selection(" ".join(only))
    else:
        print("\nDaftar tombol saat ini:")
        for idx, (act, label) in enumerate(STICK_STEPS, start=1):
            cur = ", ".join(rev.get(act, ["-"]))
            print(f"  {idx:2d}. {label:<62s} [{cur}]")
        choice = input("\nPilih nomor yang ingin diatur (misal: 4 5 6 7, atau Enter/'all' untuk semua): ")
        steps = parse_step_selection(choice)

    if not steps:
        print("Tidak ada pilihan yang valid.")
        dev.close()
        return 1

    print("\nTekan tombol di stick sesuai instruksi (atau Enter di keyboard untuk skip):\n")
    captured: dict[str, str] = {}
    try:
        for action, prompt in steps:
            cur = ", ".join(rev.get(action, ["-"]))
            print(f"-> Tekan {prompt} [saat ini: {cur}] ... ", end="", flush=True)
            token = _wait_for_token(dev, abs_map)
            if token is None:
                print("(skip)")
            else:
                captured[token] = action
                print(f"[{token}]")
    except KeyboardInterrupt:
        print("\nKalibrasi stick dibatalkan (tidak disimpan).")
        return 1
    finally:
        dev.close()

    if not captured:
        print("Tidak ada tombol yang diubah.")
        return 0

    bindings, mod_bindings = build_updated_bindings(profile["gamepad"]["bindings"], captured)
    profile["gamepad"]["bindings"] = bindings
    profile["gamepad"]["mod_bindings"] = mod_bindings
    save_profile(profile, config_path)
    print(f"\nMapping stick berhasil disimpan ke {config_path}!")
    return 0
