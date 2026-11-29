"""Interactive terminal wizard to bind keyboard keys for MLBB."""

from __future__ import annotations

import select
import sys
import termios
import time
import tty
from pathlib import Path
from typing import Any

import evdev
from evdev import ecodes

from config import save_profile
from input_devices import classify_device

KB_STEPS: list[tuple[str, str, str]] = [
    ("move", "up", "Gerak Atas (default KEY_W)"),
    ("move", "down", "Gerak Bawah (default KEY_S)"),
    ("move", "left", "Gerak Kiri (default KEY_A)"),
    ("move", "right", "Gerak Kanan (default KEY_D)"),
    ("bind", "basic_attack", "Basic Attack (default KEY_SPACE)"),
    ("bind", "skill1", "Skill 1 (default KEY_Q)"),
    ("bind", "skill2", "Skill 2 (default KEY_E)"),
    ("bind", "skill3", "Skill 3 / Ulti (default KEY_R)"),
    ("bind", "spell", "Battle Spell (default KEY_F)"),
    ("bind", "cancel_cast", "Cancel Cast (default KEY_C)"),
    ("bind", "minion_attack", "Attack Minion (default KEY_J)"),
    ("bind", "turret_attack", "Attack Turret (default KEY_K)"),
    ("bind", "recall", "Recall (default KEY_B)"),
    ("bind", "regen", "Regen (default KEY_G)"),
    ("bind", "upgrade1", "Upgrade Skill 1 (default KEY_1)"),
    ("bind", "upgrade2", "Upgrade Skill 2 (default KEY_2)"),
    ("bind", "upgrade3", "Upgrade Skill 3 (default KEY_3)"),
    ("bind", "shop", "Shop (default KEY_P)"),
    ("bind", "scoreboard", "Scoreboard (default KEY_TAB)"),
    ("bind", "settings", "Pengaturan (opsional, mis. KEY_O)"),
    ("toggle", "toggle_key", "Toggle Keyboard ON/OFF (default KEY_F1)"),
]


def find_keyboards() -> list[evdev.InputDevice]:
    devs: list[evdev.InputDevice] = []
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
            if classify_device(dev) == "desktop":
                caps = dev.capabilities(verbose=False)
                if ecodes.KEY_W in caps.get(ecodes.EV_KEY, []):
                    devs.append(dev)
                    continue
            dev.close()
        except OSError:
            continue
    return devs


def parse_kb_selection(
    selection: str, steps: list[tuple[str, str, str]] = KB_STEPS
) -> list[tuple[str, str, str]]:
    raw = selection.strip().lower()
    if not raw or raw == "all":
        return list(steps)

    tokens = [t.strip() for t in raw.replace(",", " ").split() if t.strip()]
    chosen: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    by_name = {target: item for item in steps for target in (item[1],)}

    for tok in tokens:
        if tok.isdigit():
            idx = int(tok) - 1
            if 0 <= idx < len(steps):
                item = steps[idx]
                sig = (item[0], item[1])
                if sig not in seen:
                    seen.add(sig)
                    chosen.append(item)
        elif tok in by_name:
            item = by_name[tok]
            sig = (item[0], item[1])
            if sig not in seen:
                seen.add(sig)
                chosen.append(item)
    return chosen


def apply_keyboard_binding(
    kb_cfg: dict[str, Any], kind: str, target: str, key_name: str
) -> dict[str, Any]:
    """Update a single keyboard binding cleanly without leaving duplicate key collisions."""
    if kind == "toggle":
        kb_cfg["toggle_key"] = key_name
        return kb_cfg

    for d, k in list(kb_cfg.get("move_keys", {}).items()):
        if k == key_name:
            del kb_cfg["move_keys"][d]
    for k in [key for key, act in kb_cfg.get("bindings", {}).items() if act == target or key == key_name]:
        del kb_cfg["bindings"][k]

    if kind == "move":
        kb_cfg.setdefault("move_keys", {})[target] = key_name
    else:
        kb_cfg.setdefault("bindings", {})[key_name] = target
    return kb_cfg


def _current_key_for(kb_cfg: dict[str, Any], kind: str, target: str) -> str:
    if kind == "toggle":
        return str(kb_cfg.get("toggle_key", "KEY_F1"))
    if kind == "move":
        return str(kb_cfg.get("move_keys", {}).get(target, "-"))
    keys = [k for k, act in kb_cfg.get("bindings", {}).items() if act == target]
    return ", ".join(keys) if keys else "-"


def _drain_all(devs: list[evdev.InputDevice]) -> None:
    for dev in devs:
        try:
            while dev.read_one() is not None:
                pass
        except BlockingIOError:
            pass


def _wait_for_key(devs: list[evdev.InputDevice]) -> str | None:
    """Wait for one physical keyboard key press via evdev (Enter skips, Esc cancels)."""
    _drain_all(devs)
    fds = [d.fd for d in devs]
    time.sleep(0.15)
    _drain_all(devs)
    while True:
        readable, _, _ = select.select(fds, [], [], 0.2)
        for fd in readable:
            dev = next((d for d in devs if d.fd == fd), None)
            if dev is None:
                continue
            try:
                events = list(dev.read())
            except BlockingIOError:
                continue
            for ev in events:
                if ev.type == ecodes.EV_KEY and ev.value == 1:
                    name = ecodes.KEY.get(ev.code)
                    if isinstance(name, list):
                        name = name[0]
                    if not isinstance(name, str):
                        continue
                    if name in ("KEY_ENTER", "KEY_KPENTER"):
                        time.sleep(0.15)
                        _drain_all(devs)
                        return None
                    if name == "KEY_ESC":
                        raise KeyboardInterrupt
                    time.sleep(0.15)
                    _drain_all(devs)
                    return name


def run_keyboard_calibration(
    profile: dict[str, Any], config_path: Path, only: list[str] | None = None
) -> int:
    devs = find_keyboards()
    if not devs:
        print("Keyboard evdev tidak terdeteksi.", file=sys.stderr)
        return 1

    kb_cfg = profile["keyboard"]
    if only:
        steps = parse_kb_selection(" ".join(only))
    else:
        print("Daftar mapping keyboard saat ini:")
        for idx, (kind, target, label) in enumerate(KB_STEPS, start=1):
            cur = _current_key_for(kb_cfg, kind, target)
            print(f"  {idx:2d}. {label:<42s} [{cur}]")
        choice = input("\nPilih nomor yang ingin diubah (misal: 5 6 7 8, atau Enter/'all' untuk semua): ")
        steps = parse_kb_selection(choice)

    if not steps:
        print("Tidak ada pilihan yang valid.")
        for d in devs:
            d.close()
        return 1

    print("\nTekan tombol keyboard baru (Enter = skip, Esc = batal tanpa simpan):\n")
    stdin_fd = sys.stdin.fileno()
    old_term = termios.tcgetattr(stdin_fd) if sys.stdin.isatty() else None
    changed = False
    try:
        if old_term is not None:
            tty.setcbreak(stdin_fd)
        for kind, target, label in steps:
            cur = _current_key_for(kb_cfg, kind, target)
            print(f"-> {label} [saat ini: {cur}] ... ", end="", flush=True)
            key_name = _wait_for_key(devs)
            if key_name is None:
                print("(skip)")
            else:
                apply_keyboard_binding(kb_cfg, kind, target, key_name)
                changed = True
                print(f"[{key_name}]")
    except KeyboardInterrupt:
        print("\nKalibrasi keyboard dibatalkan (tidak disimpan).")
        return 1
    finally:
        if old_term is not None:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_term)
        for d in devs:
            d.close()

    if changed:
        save_profile(profile, config_path)
        print(f"\nMapping keyboard tersimpan ke {config_path}!")
    else:
        print("\nTidak ada tombol yang diubah.")
    return 0
