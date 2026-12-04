"""Configuration schema, defaults, and profile persistence for Waydroid MLBB Mapper."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_DIR = Path.home() / ".config" / "waydroid-mlbb-mapper"
DEFAULT_CONFIG_PATH = DEFAULT_CONFIG_DIR / "profile.json"

# Normalized [0.0, 1.0] coordinates tuned for standard 16:9 / ultrawide-ish MLBB HUD
# (e.g. 1366x614 or 1920x1080). Users can fine-tune in seconds with `calibrate.py`.
DEFAULT_PROFILE: dict[str, Any] = {
    "adb_serial": "192.168.240.112:5555",
    "forward_port": 27183,
    "gamepad": {
        "left_deadzone": 0.14,
        "right_deadzone": 0.18,
        "trigger_threshold": 0.35,
        "skill_aim_radius_norm": 0.105, # fraction of screen height
        "joystick_radius_norm": 0.12,   # fraction of screen height
        "invert_y": True,               # evdev ABS_Y/RY up is negative, screen up is negative -> handled cleanly
        "bindings": {
            "BTN_SOUTH": "basic_attack",  # A / Silang
            "BTN_WEST": "skill1",         # X / Kotak (USB)
            "BTN_C": "skill1",            # Kotak (Bluetooth HID)
            "BTN_NORTH": "skill2",        # Y / Segitiga
            "BTN_EAST": "skill3",         # B / Bulat
            "BTN_TR": "spell",            # RB / R1
            "BTN_Z": "spell",             # R1 (Bluetooth HID)
            "BTN_TL": "cancel_or_mod",    # LB / L1 (hold skill + LB = cancel; LB + skill = upgrade)
            "BTN_THUMBR": "cancel_cast",  # R3 (also cancels active skill)
            "BTN_START": "scoreboard",
            "BTN_SELECT": "shop",
            "KEY_MENU": "shop",
            "LT": "minion_attack",
            "RT": "turret_attack",
            "BTN_TL2": "minion_attack",
            "BTN_TR2": "turret_attack",
            "DPAD_DOWN": "recall",
            "DPAD_LEFT": "regen",
            "DPAD_UP": "ping_attack",
            "DPAD_RIGHT": "ping_retreat",
        },
        "mod_bindings": {
            "BTN_WEST": "upgrade1",
            "BTN_C": "upgrade1",
            "BTN_NORTH": "upgrade2",
            "BTN_EAST": "upgrade3",
        },
    },
    "keyboard": {
        "enabled_by_default": True,
        "toggle_key": "KEY_F1",
        "mouse_sensitivity": 0.0045,
        "aim_keys": {
            "up": "KEY_UP",
            "down": "KEY_DOWN",
            "left": "KEY_LEFT",
            "right": "KEY_RIGHT",
        },
        "move_keys": {
            "up": "KEY_W",
            "down": "KEY_S",
            "left": "KEY_A",
            "right": "KEY_D",
        },
        "bindings": {
            "KEY_SPACE": "basic_attack",
            "KEY_Q": "skill1",
            "KEY_E": "skill2",
            "KEY_R": "skill3",
            "KEY_F": "spell",
            "KEY_C": "cancel_cast",
            "KEY_B": "recall",
            "KEY_G": "regen",
            "KEY_1": "upgrade1",
            "KEY_2": "upgrade2",
            "KEY_3": "upgrade3",
            "KEY_J": "minion_attack",
            "KEY_K": "turret_attack",
            "KEY_P": "shop",
            "KEY_TAB": "scoreboard",
        },
    },
    "hud": {
        "joystick_center": [0.145, 0.775],
        "basic_attack": [0.895, 0.835],
        "minion_attack": [0.815, 0.905],
        "turret_attack": [0.935, 0.675],
        "skill1": [0.755, 0.855],
        "skill2": [0.795, 0.675],
        "skill3": [0.885, 0.565],
        "skill4": [0.697, 0.892],
        "spell": [0.625, 0.875],
        "active_item": [0.448, 0.875],
        "regen": [0.563, 0.875],
        "recall": [0.506, 0.875],
        "cancel_cast": [0.752, 0.235],
        "upgrade1": [0.715, 0.755],
        "upgrade2": [0.755, 0.580],
        "upgrade3": [0.840, 0.470],
        "upgrade4": [0.665, 0.785],
        "shop": [0.910, 0.065],
        "quick_buy1": [0.910, 0.135],
        "shop_buy": [0.815, 0.875],
        "shop_item": [0.260, 0.230],
        "shop_prio": [0.835, 0.205],
        "shop_sell": [0.595, 0.875],
        "shop_sell_slot": [0.240, 0.880],
        "shop_close": [0.860, 0.108],
        "scoreboard": [0.815, 0.055],
        "settings": [0.205, 0.078],
        "speaker": [0.205, 0.145],
        "mic": [0.205, 0.215],
        "minimap": [0.115, 0.170],
        "ping_attack": [0.922, 0.155],
        "ping_retreat": [0.922, 0.235],
        "ping_gather": [0.922, 0.315],
        "chat": [0.922, 0.398],
        "quick_chat": [0.922, 0.478],
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override values onto a copy of base."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_profile(path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Load profile JSON merged over DEFAULT_PROFILE, creating it if absent."""
    if not path.exists():
        save_profile(DEFAULT_PROFILE, path)
        return copy.deepcopy(DEFAULT_PROFILE)
    with path.open("r", encoding="utf-8") as f:
        user_data = json.load(f)
    return deep_merge(DEFAULT_PROFILE, user_data)


def save_profile(profile: dict[str, Any], path: Path = DEFAULT_CONFIG_PATH) -> None:
    """Persist profile JSON cleanly to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2)
        f.write("\n")
