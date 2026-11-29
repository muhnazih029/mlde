"""MOBA twin-stick & keyboard+mouse state machine translating inputs to multi-touch."""

from __future__ import annotations

import math
import threading
import time
from typing import Any

from scrcpy_client import TouchMux

POINTER_JOYSTICK = 0
POINTER_SKILL_AIM = 1
POINTER_BASIC_ATTACK = 2
POINTER_INSTANT_TAP = 3


def apply_radial_deadzone(x: float, y: float, deadzone: float) -> tuple[float, float]:
    """Apply circular radial deadzone and rescale magnitude smoothly to [0.0, 1.0]."""
    mag = math.hypot(x, y)
    if mag <= deadzone or mag == 0.0:
        return 0.0, 0.0
    clamped = min(1.0, mag)
    scaled = (clamped - deadzone) / (1.0 - deadzone)
    factor = scaled / mag
    return x * factor, y * factor


class MobaMapper:
    """Manages simultaneous gamepad and keyboard+mouse multi-touch mapping for MLBB."""

    def __init__(self, touch: TouchMux, profile: dict[str, Any]) -> None:
        self.touch = touch
        self.profile = profile
        self._lock = threading.Lock()

        self._gp_cfg = profile["gamepad"]
        self._kb_cfg = profile["keyboard"]
        self._hud = profile["hud"]

        self.kb_enabled: bool = bool(self._kb_cfg.get("enabled_by_default", True))

        # Gamepad analog states
        self._lx = 0.0
        self._ly = 0.0
        self._rx = 0.0
        self._ry = 0.0
        self._lt_pressed = False
        self._rt_pressed = False
        self._dpad_x = 0
        self._dpad_y = 0
        self._lb_held = False

        # Keyboard directional states
        self._move_keys_held: set[str] = set()
        self._aim_keys_held: set[str] = set()
        self._mouse_aim_x = 0.0
        self._mouse_aim_y = 0.0

        # Active touch tracking
        self._joystick_active = False
        self._active_skill_action: str | None = None
        self._active_skill_source: str | None = None  # "gamepad" or "keyboard"
        self._active_skill_trigger: str | None = None
        self._skill_canceled = False
        self._skill_down_time = 0.0
        self._basic_attack_held = False
        self._held_buttons: dict[str, tuple[int, int, int]] = {}  # trigger -> (pointer_id, x, y)
        self._next_tap_pointer = 4

    def _hud_px(self, name: str) -> tuple[int, int]:
        nx, ny = self._hud[name]
        return int(round(nx * self.touch.width)), int(round(ny * self.touch.height))

    def _joystick_radius_px(self) -> float:
        return float(self._gp_cfg["joystick_radius_norm"]) * self.touch.height

    def _skill_aim_radius_px(self) -> float:
        return float(self._gp_cfg["skill_aim_radius_norm"]) * self.touch.height

    # --- Public control & safety hooks ---

    def on_gamepad_disconnect(self) -> None:
        """Release all gamepad-owned touches safely when USB/BT stick disconnects."""
        with self._lock:
            self._lx = 0.0
            self._ly = 0.0
            self._rx = 0.0
            self._ry = 0.0
            self._lt_pressed = False
            self._rt_pressed = False
            self._dpad_x = 0
            self._dpad_y = 0
            self._lb_held = False
            self._update_joystick_locked()
            if self._active_skill_source == "gamepad":
                self._cancel_or_release_skill_locked(force_cancel=True)
            if self._basic_attack_held:
                self._basic_attack_held = False
                self.touch.up(POINTER_BASIC_ATTACK)
            for key in list(self._held_buttons):
                if key.startswith("gp:"):
                    pid, x, y = self._held_buttons.pop(key)
                    self.touch.up(pid, x, y)

    def release_all(self) -> None:
        with self._lock:
            self._joystick_active = False
            self._active_skill_action = None
            self._active_skill_source = None
            self._active_skill_trigger = None
            self._skill_canceled = False
            self._basic_attack_held = False
            self._held_buttons.clear()
            self._move_keys_held.clear()
            self._aim_keys_held.clear()
        self.touch.release_all()

    # --- Gamepad events ---

    def handle_gamepad_axes_pair(
        self, stick: str, x: float | None, y: float | None
    ) -> None:
        """Update X and Y together on SYN_REPORT to prevent half-axis angle jitter."""
        with self._lock:
            if stick == "left":
                if x is not None:
                    self._lx = x
                if y is not None:
                    self._ly = y
                self._update_joystick_locked()
            elif stick == "right":
                if x is not None:
                    self._rx = x
                if y is not None:
                    self._ry = y
                self._update_gamepad_skill_aim_locked()

    def handle_gamepad_axis(self, axis: str, value: float) -> None:
        """Handle normalized gamepad axis (-1..1 for sticks, 0..1 for triggers, -1/0/1 for dpad)."""
        with self._lock:
            if axis == "ABS_X":
                self._lx = value
                self._update_joystick_locked()
            elif axis == "ABS_Y":
                self._ly = value
                self._update_joystick_locked()
            elif axis == "ABS_RX":
                self._rx = value
                self._update_gamepad_skill_aim_locked()
            elif axis == "ABS_RY":
                self._ry = value
                self._update_gamepad_skill_aim_locked()
            elif axis == "ABS_Z":
                pressed = value >= float(self._gp_cfg.get("trigger_threshold", 0.35))
                if pressed != self._lt_pressed:
                    self._lt_pressed = pressed
                    self._handle_gamepad_action_locked(
                        "gp:LT", self._gp_cfg["bindings"].get("LT"), pressed
                    )
            elif axis == "ABS_RZ":
                pressed = value >= float(self._gp_cfg.get("trigger_threshold", 0.35))
                if pressed != self._rt_pressed:
                    self._rt_pressed = pressed
                    self._handle_gamepad_action_locked(
                        "gp:RT", self._gp_cfg["bindings"].get("RT"), pressed
                    )
            elif axis == "ABS_HAT0X":
                hat = int(round(value))
                if hat != self._dpad_x:
                    if self._dpad_x == -1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_LEFT", self._gp_cfg["bindings"].get("DPAD_LEFT"), False
                        )
                    elif self._dpad_x == 1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_RIGHT", self._gp_cfg["bindings"].get("DPAD_RIGHT"), False
                        )
                    self._dpad_x = hat
                    if hat == -1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_LEFT", self._gp_cfg["bindings"].get("DPAD_LEFT"), True
                        )
                    elif hat == 1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_RIGHT", self._gp_cfg["bindings"].get("DPAD_RIGHT"), True
                        )
            elif axis == "ABS_HAT0Y":
                hat = int(round(value))
                if hat != self._dpad_y:
                    if self._dpad_y == -1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_UP", self._gp_cfg["bindings"].get("DPAD_UP"), False
                        )
                    elif self._dpad_y == 1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_DOWN", self._gp_cfg["bindings"].get("DPAD_DOWN"), False
                        )
                    self._dpad_y = hat
                    if hat == -1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_UP", self._gp_cfg["bindings"].get("DPAD_UP"), True
                        )
                    elif hat == 1:
                        self._handle_gamepad_action_locked(
                            "gp:DPAD_DOWN", self._gp_cfg["bindings"].get("DPAD_DOWN"), True
                        )

    def handle_gamepad_button(self, code: str, pressed: bool) -> None:
        with self._lock:
            action = self._gp_cfg["bindings"].get(code)
            if action == "cancel_or_mod":
                self._lb_held = pressed
                if pressed and self._active_skill_action is not None:
                    self._cancel_or_release_skill_locked(force_cancel=True)
                return

            if self._lb_held and code in self._gp_cfg.get("mod_bindings", {}):
                action = self._gp_cfg["mod_bindings"][code]

            self._handle_gamepad_action_locked(f"gp:{code}", action, pressed)

    def _handle_gamepad_action_locked(
        self, trigger_id: str, action: str | None, pressed: bool
    ) -> None:
        if not action:
            return
        raw_code = trigger_id.removeprefix("gp:")
        if self._lb_held and raw_code in self._gp_cfg.get("mod_bindings", {}):
            action = self._gp_cfg["mod_bindings"][raw_code]
        self._dispatch_action_locked(trigger_id, action, pressed, source="gamepad")

    # --- Keyboard & Mouse events ---

    def handle_keyboard_key(self, key_name: str, pressed: bool) -> None:
        with self._lock:
            if key_name == self._kb_cfg.get("toggle_key", "KEY_F1"):
                if pressed:
                    self.kb_enabled = not self.kb_enabled
                    if not self.kb_enabled:
                        self._clear_keyboard_state_locked()
                return

            if not self.kb_enabled:
                return

            move_keys = self._kb_cfg["move_keys"]
            for direction, bound in move_keys.items():
                if key_name == bound:
                    if pressed:
                        self._move_keys_held.add(direction)
                    else:
                        self._move_keys_held.discard(direction)
                    self._update_joystick_locked()
                    return

            aim_keys = self._kb_cfg.get("aim_keys", {})
            for direction, bound in aim_keys.items():
                if key_name == bound:
                    if pressed:
                        self._aim_keys_held.add(direction)
                    else:
                        self._aim_keys_held.discard(direction)
                    self._update_keyboard_skill_aim_locked()
                    return

            action = self._kb_cfg["bindings"].get(key_name)
            if action:
                self._dispatch_action_locked(f"kb:{key_name}", action, pressed, source="keyboard")

    def handle_mouse_rel(self, dx: float, dy: float) -> None:
        with self._lock:
            if not self.kb_enabled:
                return
            sens = float(self._kb_cfg.get("mouse_sensitivity", 0.0045))
            vx = self._mouse_aim_x + dx * sens
            vy = self._mouse_aim_y + dy * sens
            mag = math.hypot(vx, vy)
            if mag > 1.0:
                vx /= mag
                vy /= mag
            self._mouse_aim_x = vx
            self._mouse_aim_y = vy
            if self._active_skill_source == "keyboard":
                self._update_keyboard_skill_aim_locked()

    def _clear_keyboard_state_locked(self) -> None:
        self._move_keys_held.clear()
        self._aim_keys_held.clear()
        self._update_joystick_locked()
        if self._active_skill_source == "keyboard":
            self._cancel_or_release_skill_locked(force_cancel=True)
        for key in list(self._held_buttons):
            if key.startswith("kb:"):
                pid, x, y = self._held_buttons.pop(key)
                self.touch.up(pid, x, y)

    # --- Shared action & aiming logic ---

    def _dispatch_action_locked(
        self, trigger_id: str, action: str, pressed: bool, source: str
    ) -> None:
        if action in ("skill1", "skill2", "skill3", "spell"):
            if pressed:
                self._start_skill_aim_locked(trigger_id, action, source)
            elif self._active_skill_trigger == trigger_id:
                self._cancel_or_release_skill_locked(force_cancel=False)
            return

        if action == "cancel_cast":
            if pressed and self._active_skill_action is not None:
                self._cancel_or_release_skill_locked(force_cancel=True)
            return

        if action == "basic_attack":
            if pressed:
                if not self._basic_attack_held:
                    self._basic_attack_held = True
                    bx, by = self._hud_px("basic_attack")
                    self.touch.down(POINTER_BASIC_ATTACK, bx, by)
            else:
                if self._basic_attack_held:
                    self._basic_attack_held = False
                    bx, by = self._hud_px("basic_attack")
                    self.touch.up(POINTER_BASIC_ATTACK, bx, by)
            return

        if action not in self._hud:
            return

        if pressed:
            if trigger_id not in self._held_buttons:
                pid = self._alloc_tap_pointer_locked()
                hx, hy = self._hud_px(action)
                self._held_buttons[trigger_id] = (pid, hx, hy)
                self.touch.down(pid, hx, hy)
        else:
            if trigger_id in self._held_buttons:
                pid, hx, hy = self._held_buttons.pop(trigger_id)
                self.touch.up(pid, hx, hy)

    def _alloc_tap_pointer_locked(self) -> int:
        used = {pid for pid, _, _ in self._held_buttons.values()}
        for candidate in range(POINTER_INSTANT_TAP, 10):
            if candidate not in used:
                return candidate
        pid = self._next_tap_pointer
        self._next_tap_pointer = 3 + ((self._next_tap_pointer - 2) % 6)
        return pid

    def _update_joystick_locked(self) -> None:
        gx, gy = apply_radial_deadzone(
            self._lx, self._ly, float(self._gp_cfg.get("left_deadzone", 0.14))
        )
        kx = (1.0 if "right" in self._move_keys_held else 0.0) - (
            1.0 if "left" in self._move_keys_held else 0.0
        )
        ky = (1.0 if "down" in self._move_keys_held else 0.0) - (
            1.0 if "up" in self._move_keys_held else 0.0
        )
        if kx != 0.0 or ky != 0.0:
            kmag = math.hypot(kx, ky)
            kx /= kmag
            ky /= kmag
            vx, vy = kx, ky
        else:
            vx, vy = gx, gy

        cx, cy = self._hud_px("joystick_center")
        if vx == 0.0 and vy == 0.0:
            if self._joystick_active:
                self._joystick_active = False
                self.touch.up(POINTER_JOYSTICK, cx, cy)
            return

        radius = self._joystick_radius_px()
        tx = cx + vx * radius
        ty = cy + vy * radius
        if not self._joystick_active:
            self._joystick_active = True
            self.touch.down(POINTER_JOYSTICK, cx, cy)
            self.touch.move(POINTER_JOYSTICK, (cx + tx) / 2.0, (cy + ty) / 2.0)
        self.touch.move(POINTER_JOYSTICK, tx, ty)

    def _start_skill_aim_locked(self, trigger_id: str, action: str, source: str) -> None:
        if self._active_skill_action is not None:
            self._cancel_or_release_skill_locked(force_cancel=True)

        sx, sy = self._hud_px(action)
        self._active_skill_action = action
        self._active_skill_source = source
        self._active_skill_trigger = trigger_id
        self._skill_canceled = False
        self._skill_down_time = time.monotonic()

        if source == "keyboard":
            self._mouse_aim_x = 0.0
            self._mouse_aim_y = 0.0

        self.touch.down(POINTER_SKILL_AIM, sx, sy)
        if source == "gamepad":
            self._update_gamepad_skill_aim_locked(smooth_initial=True)
        else:
            self._update_keyboard_skill_aim_locked(smooth_initial=True)

    def _slide_skill_pointer_locked(
        self, start_x: float, start_y: float, end_x: float, end_y: float, steps: int = 3
    ) -> None:
        for idx in range(1, steps + 1):
            frac = idx / steps
            self.touch.move(
                POINTER_SKILL_AIM,
                start_x + (end_x - start_x) * frac,
                start_y + (end_y - start_y) * frac,
            )

    def _update_gamepad_skill_aim_locked(self, smooth_initial: bool = False) -> None:
        if self._active_skill_action is None or self._active_skill_source != "gamepad" or self._skill_canceled:
            return
        ax, ay = apply_radial_deadzone(
            self._rx, self._ry, float(self._gp_cfg.get("right_deadzone", 0.18))
        )
        sx, sy = self._hud_px(self._active_skill_action)
        if ax == 0.0 and ay == 0.0:
            self.touch.move(POINTER_SKILL_AIM, sx, sy)
            return
        radius = self._skill_aim_radius_px()
        tx, ty = sx + ax * radius, sy + ay * radius
        if smooth_initial:
            self._slide_skill_pointer_locked(sx, sy, tx, ty)
        else:
            self.touch.move(POINTER_SKILL_AIM, tx, ty)

    def _update_keyboard_skill_aim_locked(self, smooth_initial: bool = False) -> None:
        if self._active_skill_action is None or self._active_skill_source != "keyboard" or self._skill_canceled:
            return
        ax = (1.0 if "right" in self._aim_keys_held else 0.0) - (
            1.0 if "left" in self._aim_keys_held else 0.0
        )
        ay = (1.0 if "down" in self._aim_keys_held else 0.0) - (
            1.0 if "up" in self._aim_keys_held else 0.0
        )
        if ax != 0.0 or ay != 0.0:
            mag = math.hypot(ax, ay)
            vx, vy = ax / mag, ay / mag
        else:
            vx, vy = self._mouse_aim_x, self._mouse_aim_y

        sx, sy = self._hud_px(self._active_skill_action)
        if math.hypot(vx, vy) < 0.08:
            self.touch.move(POINTER_SKILL_AIM, sx, sy)
            return
        radius = self._skill_aim_radius_px()
        tx, ty = sx + vx * radius, sy + vy * radius
        if smooth_initial:
            self._slide_skill_pointer_locked(sx, sy, tx, ty)
        else:
            self.touch.move(POINTER_SKILL_AIM, tx, ty)

    def _cancel_or_release_skill_locked(self, force_cancel: bool) -> None:
        if self._active_skill_action is None:
            return
        if force_cancel and not self._skill_canceled:
            sx, sy = self._hud_px(self._active_skill_action)
            cx, cy = self._hud_px("cancel_cast")
            self._slide_skill_pointer_locked(sx, sy, cx, cy, steps=3)
            self.touch.up(POINTER_SKILL_AIM, cx, cy)
            self._skill_canceled = True
        elif not self._skill_canceled:
            self.touch.up(POINTER_SKILL_AIM)

        self._active_skill_action = None
        self._active_skill_source = None
        self._active_skill_trigger = None
        self._skill_canceled = False
