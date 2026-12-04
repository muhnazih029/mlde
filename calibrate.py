#!/usr/bin/env python3
"""Visual GTK4 screenshot calibrator for Mobile Legends HUD coordinates."""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import tempfile
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gtk  # noqa: E402

from config import DEFAULT_CONFIG_PATH, load_profile, save_profile  # noqa: E402
from scrcpy_client import find_adb  # noqa: E402

CALIBRATION_STEPS = [
    ("joystick_center", "Joystick Jalan (tengah)"),
    ("basic_attack", "Basic Attack"),
    ("minion_attack", "Attack Minion"),
    ("turret_attack", "Attack Turret"),
    ("skill1", "Skill 1"),
    ("skill2", "Skill 2"),
    ("skill3", "Skill 3 (Ulti / Skill 3)"),
    ("skill4", "Skill 4 (khusus hero 4 skill)"),
    ("spell", "Battle Spell"),
    ("active_item", "Active Item / Emblem (kiri Recall)"),
    ("cancel_cast", "Cancel Cast (X merah)"),
    ("recall", "Recall"),
    ("regen", "Regen"),
    ("upgrade1", "Upgrade Skill 1 (+)"),
    ("upgrade2", "Upgrade Skill 2 (+)"),
    ("upgrade3", "Upgrade Skill 3 (+)"),
    ("upgrade4", "Upgrade Skill 4 (+)"),
    ("shop", "Shop"),
    ("quick_buy1", "Quick Buy (beli item cepat di luar Shop)"),
    ("scoreboard", "Scoreboard (kanan atas)"),
    ("settings", "Tombol Pengaturan (ikon gear kiri atas)"),
    ("speaker", "Speaker / Audio (kiri atas)"),
    ("mic", "Microphone (kiri atas)"),
    ("minimap", "Tengah Kotak Minimap (kiri atas)"),
    ("ping_attack", "Ping Attack (kanan)"),
    ("ping_retreat", "Ping Retreat (kanan)"),
    ("ping_gather", "Ping Gather / Kumpul (kanan)"),
    ("chat", "Chat / Emote (kanan)"),
    ("quick_chat", "Quick Chat < (kanan)"),
    ("shop_item", "Shop: Pilih Item"),
    ("shop_buy", "Shop: Beli Item (Purchase)"),
    ("shop_prio", "Shop: Prioritize Item"),
    ("shop_sell_slot", "Shop: Pilih Item untuk Dijual (Slot Bawah)"),
    ("shop_sell", "Shop: Jual Item (Sell)"),
    ("shop_close", "Shop: Tutup Shop (X)"),
]


def filter_calibration_steps(only: list[str] | None) -> list[tuple[str, str]]:
    """Filter calibration steps by key names, preserving order."""
    if not only:
        return list(CALIBRATION_STEPS)
    wanted = set(only)
    filtered = [item for item in CALIBRATION_STEPS if item[0] in wanted]
    return filtered or list(CALIBRATION_STEPS)


def capture_waydroid_screenshot(serial: str, dest: Path) -> None:
    adb = find_adb()
    subprocess.run([adb, "connect", serial], capture_output=True, check=False)
    data = subprocess.check_output([adb, "-s", serial, "exec-out", "screencap", "-p"])
    dest.write_bytes(data)


class CalibratorWindow(Gtk.ApplicationWindow):
    def __init__(
        self,
        app: Gtk.Application,
        image_path: Path,
        profile_path: Path,
        steps: list[tuple[str, str]],
    ) -> None:
        super().__init__(application=app, title="Waydroid MLBB HUD Calibrator")
        self.profile_path = profile_path
        self.profile = load_profile(profile_path)
        self.steps = steps
        self.step_idx = 0
        self._syncing_dropdown = False

        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(image_path))
        self.img_w = pixbuf.get_width()
        self.img_h = pixbuf.get_height()

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.set_child(box)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        toolbar.set_margin_top(6)
        toolbar.set_margin_start(8)
        toolbar.set_margin_end(8)

        labels = [f"{i + 1}. {label} ({key})" for i, (key, label) in enumerate(self.steps)]
        self.dropdown = Gtk.DropDown(model=Gtk.StringList.new(labels))
        self.dropdown.connect("notify::selected", self._on_dropdown_changed)
        toolbar.append(self.dropdown)

        self.prompt_label = Gtk.Label()
        self.prompt_label.set_hexpand(True)
        self.prompt_label.set_xalign(0.0)
        toolbar.append(self.prompt_label)

        prev_btn = Gtk.Button(label="Prev")
        prev_btn.connect("clicked", self._on_prev)
        toolbar.append(prev_btn)

        next_btn = Gtk.Button(label="Next / Skip")
        next_btn.connect("clicked", self._on_next)
        toolbar.append(next_btn)

        save_btn = Gtk.Button(label="Save & Quit")
        save_btn.connect("clicked", self._on_save_quit)
        toolbar.append(save_btn)

        box.append(toolbar)

        overlay = Gtk.Overlay()
        overlay.set_hexpand(True)
        overlay.set_vexpand(True)

        self.picture = Gtk.Picture.new_for_filename(str(image_path))
        self.picture.set_can_shrink(True)
        self.picture.set_hexpand(True)
        self.picture.set_vexpand(True)
        overlay.set_child(self.picture)

        self.marker_area = Gtk.DrawingArea()
        self.marker_area.set_can_target(False)
        self.marker_area.set_hexpand(True)
        self.marker_area.set_vexpand(True)
        self.marker_area.set_draw_func(self._draw_markers, None)
        overlay.add_overlay(self.marker_area)

        click = Gtk.GestureClick.new()
        click.connect("pressed", self._on_image_click)
        self.picture.add_controller(click)

        box.append(overlay)
        self.set_default_size(min(1280, self.img_w), min(740, self.img_h + 52))
        self._refresh_prompt()

    def _image_rect(self) -> tuple[float, float, float, float]:
        w = max(1, self.picture.get_width())
        h = max(1, self.picture.get_height())
        scale = min(w / self.img_w, h / self.img_h)
        disp_w = self.img_w * scale
        disp_h = self.img_h * scale
        off_x = (w - disp_w) / 2.0
        off_y = (h - disp_h) / 2.0
        return off_x, off_y, disp_w, disp_h

    def _draw_markers(self, _area: Gtk.DrawingArea, cr, _w: int, _h: int, _data) -> None:
        off_x, off_y, disp_w, disp_h = self._image_rect()
        active_key = self.steps[self.step_idx][0] if self.step_idx < len(self.steps) else None
        for key, _label in self.steps:
            coords = self.profile["hud"].get(key)
            if not coords:
                continue
            px = off_x + coords[0] * disp_w
            py = off_y + coords[1] * disp_h
            is_active = key == active_key
            if is_active:
                cr.set_source_rgba(0.15, 0.95, 0.35, 0.95)
                cr.arc(px, py, 9, 0, 2 * math.pi)
                cr.fill()
                if key == "joystick_center":
                    r = float(self.profile["gamepad"]["joystick_radius_norm"]) * disp_h
                    cr.set_line_width(2)
                    cr.arc(px, py, r, 0, 2 * math.pi)
                    cr.stroke()
                elif key in ("skill1", "skill2", "skill3", "spell"):
                    r = float(self.profile["gamepad"]["skill_aim_radius_norm"]) * disp_h
                    cr.set_line_width(2)
                    cr.arc(px, py, r, 0, 2 * math.pi)
                    cr.stroke()
                elif key == "minimap":
                    mw, mh = disp_w * 0.17, disp_h * 0.28
                    cr.set_line_width(2)
                    cr.rectangle(px - mw / 2.0, py - mh / 2.0, mw, mh)
                    cr.stroke()
            else:
                cr.set_source_rgba(1.0, 0.35, 0.25, 0.85)
                cr.arc(px, py, 5, 0, 2 * math.pi)
                cr.fill()

            cr.set_source_rgba(0.0, 0.0, 0.0, 0.7)
            cr.rectangle(px + 8, py - 10, len(key) * 6.5 + 6, 15)
            cr.fill()
            cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
            cr.set_font_size(11)
            cr.move_to(px + 11, py + 1)
            cr.show_text(key)

    def _refresh_prompt(self) -> None:
        self._syncing_dropdown = True
        if 0 <= self.step_idx < len(self.steps):
            self.dropdown.set_selected(self.step_idx)
            key, text = self.steps[self.step_idx]
            cur = self.profile["hud"].get(key)
            self.prompt_label.set_text(f"Klik posisi: {text}  ({cur})")
        else:
            self.prompt_label.set_text("Selesai! Pilih item dari dropdown jika ada yang mau diubah, atau klik Save & Quit.")
        self._syncing_dropdown = False
        self.marker_area.queue_draw()

    def _on_dropdown_changed(self, dropdown: Gtk.DropDown, _param) -> None:
        if self._syncing_dropdown:
            return
        idx = int(dropdown.get_selected())
        if 0 <= idx < len(self.steps):
            self.step_idx = idx
            self._refresh_prompt()

    def _on_image_click(self, _gesture: Gtk.GestureClick, _n: int, x: float, y: float) -> None:
        if self.step_idx >= len(self.steps):
            return
        off_x, off_y, disp_w, disp_h = self._image_rect()
        nx = max(0.0, min(1.0, (x - off_x) / disp_w))
        ny = max(0.0, min(1.0, (y - off_y) / disp_h))

        key, _ = self.steps[self.step_idx]
        self.profile["hud"][key] = [round(nx, 4), round(ny, 4)]
        if self.step_idx + 1 < len(self.steps):
            self.step_idx += 1
        else:
            self.step_idx = len(self.steps)
        self._refresh_prompt()

    def _on_prev(self, _btn: Gtk.Button) -> None:
        if self.step_idx > 0:
            self.step_idx = min(self.step_idx - 1, len(self.steps) - 1)
            self._refresh_prompt()

    def _on_next(self, _btn: Gtk.Button) -> None:
        if self.step_idx + 1 < len(self.steps):
            self.step_idx += 1
        else:
            self.step_idx = len(self.steps)
        self._refresh_prompt()

    def _on_save_quit(self, _btn: Gtk.Button) -> None:
        save_profile(self.profile, self.profile_path)
        self.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate MLBB HUD coordinates from Waydroid screenshot.")
    parser.add_argument("--image", type=Path, help="Optional existing PNG screenshot path.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--serial", default=None)
    parser.add_argument(
        "--only",
        nargs="+",
        help="Calibrate only specific HUD keys (e.g. --only joystick_center minion_attack turret_attack)",
    )
    args = parser.parse_args()

    profile = load_profile(args.config)
    serial = args.serial or profile.get("adb_serial", "192.168.240.112:5555")
    steps = filter_calibration_steps(args.only)

    tmp_file = None
    image_path = args.image
    if image_path is None:
        fd, raw = tempfile.mkstemp(prefix="mlbb-hud-", suffix=".png")
        os.close(fd)
        tmp_file = Path(raw)
        capture_waydroid_screenshot(serial, tmp_file)
        image_path = tmp_file

    app = Gtk.Application(application_id="id.waydroid.mlbb.calibrator")
    app.connect("activate", lambda a: CalibratorWindow(a, image_path, args.config, steps).present())
    try:
        app.run(None)
    finally:
        if tmp_file and tmp_file.exists():
            tmp_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
