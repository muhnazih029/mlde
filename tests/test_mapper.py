"""Unit and integration tests for Waydroid MLBB Mapper."""

from __future__ import annotations

import socket
import struct
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evdev import AbsInfo, ecodes  # noqa: E402

from config import DEFAULT_PROFILE, deep_merge  # noqa: E402
from input_devices import normalize_abs_value  # noqa: E402
from moba_mapper import (  # noqa: E402
    POINTER_BASIC_ATTACK,
    POINTER_JOYSTICK,
    POINTER_SKILL_AIM,
    MobaMapper,
    apply_radial_deadzone,
)
from scrcpy_client import (  # noqa: E402
    ACTION_DOWN,
    ACTION_MOVE,
    ACTION_UP,
    ScrcpyTouchClient,
    TouchMux,
    pack_touch_event,
)
from stick_wizard import build_updated_bindings, parse_step_selection  # noqa: E402
from calibrate import filter_calibration_steps  # noqa: E402
from phone_touch_server import (  # noqa: E402
    PhoneTouchServer,
    compute_ws_accept,
    parse_reset_hud_command,
    parse_reset_skill_hud_command,
    parse_save_hud_command,
    parse_save_skill_hud_command,
    parse_touch_command,
)
from keyboard_wizard import apply_keyboard_binding, parse_kb_selection  # noqa: E402
from tui import build_preset_commands, format_binding_rows, format_hud_rows  # noqa: E402


class RecordingSink:
    def __init__(self, width: int = 1366, height: int = 614) -> None:
        self.width = width
        self.height = height
        self.events: list[tuple[int, int, int, int]] = []

    def send_touch(self, action: int, pointer_id: int, x: int, y: int) -> None:
        self.events.append((action, pointer_id, x, y))


class TestScrcpyPacketAndMux(unittest.TestCase):
    def test_pack_touch_event_binary_layout(self) -> None:
        pkt = pack_touch_event(ACTION_DOWN, 1, 500, 300, 1366, 614)
        self.assertEqual(len(pkt), 32)
        unpacked = struct.unpack(">BBQIIHHHII", pkt)
        self.assertEqual(unpacked, (2, ACTION_DOWN, 1, 500, 300, 1366, 614, 0xFFFF, 1, 1))

        up_pkt = pack_touch_event(ACTION_UP, 1, 9999, -50, 1366, 614)
        unpacked_up = struct.unpack(">BBQIIHHHII", up_pkt)
        self.assertEqual(unpacked_up[3], 1365)
        self.assertEqual(unpacked_up[4], 0)
        self.assertEqual(unpacked_up[7], 0)
        self.assertEqual(unpacked_up[9], 0)

    def test_touch_mux_dedupes_and_releases(self) -> None:
        sink = RecordingSink()
        mux = TouchMux(sink)
        mux.down(0, 100, 200)
        mux.move(0, 100, 200)  # deduped
        mux.move(0, 110, 205)
        mux.release_all()
        self.assertEqual(
            sink.events,
            [
                (ACTION_DOWN, 0, 100, 200),
                (ACTION_MOVE, 0, 110, 205),
                (ACTION_UP, 0, 110, 205),
            ],
        )

    def test_scrcpy_client_tcp_socket_handshake_and_send(self) -> None:
        received: list[bytes] = []
        ready = threading.Event()

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def _accept() -> None:
            ready.set()
            conn, _ = srv.accept()
            conn.sendall(b"\x00")  # dummy byte from scrcpy tunnel_forward=true
            received.append(conn.recv(32))
            conn.close()
            srv.close()

        t = threading.Thread(target=_accept, daemon=True)
        t.start()
        ready.wait(timeout=2)

        client = ScrcpyTouchClient(forward_port=port, adb_path="/bin/true")
        client.width = 1366
        client.height = 614
        client._sock = client._connect_control_socket(timeout_s=2.0)
        client.send_touch(ACTION_DOWN, 1, 700, 400)
        t.join(timeout=2)
        if client._sock:
            client._sock.close()

        self.assertEqual(len(received), 1)
        self.assertEqual(received[0], pack_touch_event(ACTION_DOWN, 1, 700, 400, 1366, 614))


class TestNormalization(unittest.TestCase):
    def test_signed_and_unsigned_stick_axes(self) -> None:
        signed = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
        self.assertAlmostEqual(normalize_abs_value(ecodes.ABS_X, 0, signed), 0.0, places=3)
        self.assertAlmostEqual(normalize_abs_value(ecodes.ABS_X, 32767, signed), 1.0, places=3)
        self.assertAlmostEqual(normalize_abs_value(ecodes.ABS_X, -32768, signed), -1.0, places=3)

        unsigned_bt = AbsInfo(value=128, min=0, max=255, fuzz=0, flat=0, resolution=0)
        self.assertAlmostEqual(normalize_abs_value(ecodes.ABS_X, 255, unsigned_bt), 1.0, places=3)
        self.assertAlmostEqual(normalize_abs_value(ecodes.ABS_X, 0, unsigned_bt), -1.0, places=3)

        trigger = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
        self.assertAlmostEqual(normalize_abs_value(ecodes.ABS_RZ, 255, trigger), 1.0, places=3)
        self.assertAlmostEqual(normalize_abs_value(ecodes.ABS_RZ, 0, trigger), 0.0, places=3)

    def test_radial_deadzone(self) -> None:
        self.assertEqual(apply_radial_deadzone(0.05, 0.05, 0.14), (0.0, 0.0))
        x, y = apply_radial_deadzone(1.0, 0.0, 0.14)
        self.assertAlmostEqual(x, 1.0, places=4)
        self.assertAlmostEqual(y, 0.0, places=4)


class TestMobaMapper(unittest.TestCase):
    def setUp(self) -> None:
        self.sink = RecordingSink(1366, 614)
        self.mux = TouchMux(self.sink)
        self.profile = deep_merge(DEFAULT_PROFILE, {})
        self.mapper = MobaMapper(self.mux, self.profile)

    def test_twin_stick_move_aim_and_attack_simultaneously(self) -> None:
        # Left stick right
        self.mapper.handle_gamepad_axis("ABS_X", 1.0)
        self.mapper.handle_gamepad_axis("ABS_Y", 0.0)
        # Hold Skill 1 (X / BTN_WEST)
        self.mapper.handle_gamepad_button("BTN_WEST", True)
        # Aim Right Stick straight UP (ABS_RY = -1.0)
        self.mapper.handle_gamepad_axis("ABS_RX", 0.0)
        self.mapper.handle_gamepad_axis("ABS_RY", -1.0)
        # Hold Basic Attack simultaneously
        self.mapper.handle_gamepad_button("BTN_SOUTH", True)
        # Release Skill 1 to cast upward
        self.mapper.handle_gamepad_button("BTN_WEST", False)
        self.mapper.handle_gamepad_button("BTN_SOUTH", False)

        skill_events = [e for e in self.sink.events if e[1] == POINTER_SKILL_AIM]
        joy_events = [e for e in self.sink.events if e[1] == POINTER_JOYSTICK]
        atk_events = [e for e in self.sink.events if e[1] == POINTER_BASIC_ATTACK]

        self.assertEqual(joy_events[0][0], ACTION_DOWN)
        self.assertEqual(joy_events[-1][0], ACTION_MOVE)
        self.assertGreater(joy_events[-1][2], joy_events[0][2])

        self.assertEqual(skill_events[0][0], ACTION_DOWN)
        self.assertEqual(skill_events[-1][0], ACTION_UP)
        # Cast Y must be higher on screen (smaller Y coordinate) than skill button center
        self.assertLess(skill_events[-1][3], skill_events[0][3])

        self.assertEqual([e[0] for e in atk_events], [ACTION_DOWN, ACTION_UP])

    def test_skill_cancel_via_lb_and_cable_disconnect_recovery(self) -> None:
        self.mapper.handle_gamepad_button("BTN_NORTH", True)  # Skill 2
        self.mapper.handle_gamepad_axis("ABS_RX", 0.8)
        self.mapper.handle_gamepad_button("BTN_TL", True)     # LB cancels
        self.mapper.handle_gamepad_button("BTN_NORTH", False)
        self.mapper.handle_gamepad_button("BTN_TL", False)

        skill_events = [e for e in self.sink.events if e[1] == POINTER_SKILL_AIM]
        self.assertEqual(skill_events[-1][0], ACTION_UP)
        cancel_x = round(self.profile["hud"]["cancel_cast"][0] * 1366)
        cancel_y = round(self.profile["hud"]["cancel_cast"][1] * 614)
        self.assertEqual((skill_events[-1][2], skill_events[-1][3]), (cancel_x, cancel_y))

        # Simulate mid-walk cable disconnect
        self.sink.events.clear()
        self.mapper.handle_gamepad_axis("ABS_X", -1.0)
        self.mapper.handle_gamepad_button("BTN_EAST", True)
        self.mapper.on_gamepad_disconnect()
        actions_by_ptr = {ptr: act for act, ptr, _, _ in self.sink.events}
        self.assertEqual(actions_by_ptr[POINTER_JOYSTICK], ACTION_UP)
        self.assertEqual(actions_by_ptr[POINTER_SKILL_AIM], ACTION_UP)

    def test_keyboard_and_mouse_aim_and_f1_toggle(self) -> None:
        self.mapper.handle_keyboard_key("KEY_W", True)
        self.mapper.handle_keyboard_key("KEY_Q", True)
        self.mapper.handle_mouse_rel(200.0, 0.0)
        self.mapper.handle_keyboard_key("KEY_Q", False)

        skill_events = [e for e in self.sink.events if e[1] == POINTER_SKILL_AIM]
        self.assertEqual(skill_events[0][0], ACTION_DOWN)
        self.assertEqual(skill_events[-1][0], ACTION_UP)
        self.assertGreater(skill_events[-1][2], skill_events[0][2])

        # Pressing F1 disables keyboard mapping and releases held movement
        self.sink.events.clear()
        self.mapper.handle_keyboard_key("KEY_F1", True)
        self.mapper.handle_keyboard_key("KEY_F1", False)
        self.assertFalse(self.mapper.kb_enabled)
        self.assertIn(ACTION_UP, [e[0] for e in self.sink.events if e[1] == POINTER_JOYSTICK])

        # Typing Q while disabled emits nothing
        self.sink.events.clear()
        self.mapper.handle_keyboard_key("KEY_Q", True)
        self.assertEqual(self.sink.events, [])

    def test_ps_digital_triggers_btn_tl2_tr2(self) -> None:
        self.mapper.handle_gamepad_button("BTN_TL2", True)
        self.mapper.handle_gamepad_button("BTN_TL2", False)
        self.mapper.handle_gamepad_button("BTN_TR2", True)
        self.mapper.handle_gamepad_button("BTN_TR2", False)
        self.assertEqual(len(self.sink.events), 4)
        self.assertEqual([e[0] for e in self.sink.events], [ACTION_DOWN, ACTION_UP, ACTION_DOWN, ACTION_UP])

    def test_bt_hid_btn_c_skill1_and_stick_wizard_sync(self) -> None:
        # BTN_C (Kotak on Bluetooth HID) triggers Skill 1 and aims with Right Stick
        self.mapper.handle_gamepad_button("BTN_C", True)
        self.mapper.handle_gamepad_axis("ABS_RX", 1.0)
        self.mapper.handle_gamepad_axis("ABS_RY", 0.0)
        self.mapper.handle_gamepad_button("BTN_C", False)

        skill_events = [e for e in self.sink.events if e[1] == POINTER_SKILL_AIM]
        self.assertEqual(skill_events[0][0], ACTION_DOWN)
        self.assertEqual(skill_events[-1][0], ACTION_UP)
        self.assertGreater(skill_events[-1][2], skill_events[0][2])

        bindings, mods = build_updated_bindings(
            self.profile["gamepad"]["bindings"],
            {"BTN_C": "skill1", "BTN_TL": "shop"},
        )
        self.assertEqual(bindings["BTN_C"], "skill1")
        self.assertEqual(bindings["BTN_TL"], "shop")
        self.assertEqual(mods["BTN_C"], "upgrade1")

    def test_lb_modifier_works_with_rt_trigger_upgrade(self) -> None:
        self.profile["gamepad"]["bindings"]["RT"] = "skill3"
        self.profile["gamepad"]["mod_bindings"]["RT"] = "upgrade3"
        self.mapper.handle_gamepad_button("BTN_TL", True)
        self.mapper.handle_gamepad_axis("ABS_RZ", 0.9)
        self.mapper.handle_gamepad_axis("ABS_RZ", 0.0)
        self.mapper.handle_gamepad_button("BTN_TL", False)
        up3_x = round(self.profile["hud"]["upgrade3"][0] * 1366)
        up3_y = round(self.profile["hud"]["upgrade3"][1] * 614)
        self.assertEqual([(e[0], e[2], e[3]) for e in self.sink.events], [
            (ACTION_DOWN, up3_x, up3_y),
            (ACTION_UP, up3_x, up3_y),
        ])

    def test_handle_gamepad_axes_pair_batches_diagonal_move(self) -> None:
        self.mapper.handle_gamepad_axes_pair("left", 1.0, -1.0)
        joy_events = [e for e in self.sink.events if e[1] == POINTER_JOYSTICK]
        self.assertEqual(joy_events[0][0], ACTION_DOWN)
        self.assertEqual(joy_events[-1][0], ACTION_MOVE)
        # Top-right: x > center_x and y < center_y
        self.assertGreater(joy_events[-1][2], joy_events[0][2])
        self.assertLess(joy_events[-1][3], joy_events[0][3])

    def test_selective_calibration_step_filtering(self) -> None:
        selected = parse_step_selection("4, 6 skill1")
        self.assertEqual([a for a, _ in selected], ["skill1", "skill3"])
        self.assertEqual(len(parse_step_selection("")), 13)

        hud_steps = filter_calibration_steps(["joystick_center", "turret_attack"])
        self.assertEqual([k for k, _ in hud_steps], ["joystick_center", "turret_attack"])

    def test_phone_touch_websocket_multitouch(self) -> None:
        import asyncio
        import os

        self.assertEqual(parse_touch_command("d,0,200,450"), ("d", 0, 200, 450))
        self.assertIsNone(parse_touch_command("bad,0,1,2"))

        async def _run_ws_test() -> None:
            server = PhoneTouchServer(self.mux, self.profile, host="127.0.0.1", port=0)
            srv = await asyncio.start_server(server.handle_client, "127.0.0.1", 0)
            port = srv.sockets[0].getsockname()[1]

            async with srv:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                key = "dGhlIHNhbXBsZSBub25jZQ=="
                req = (
                    f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                    f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
                ).encode("ascii")
                writer.write(req)
                await writer.drain()
                resp = await reader.readuntil(b"\r\n\r\n")
                self.assertIn(compute_ws_accept(key).encode("ascii"), resp)

                def _masked_frame(text: str, opcode: int = 0x1) -> bytes:
                    data = text.encode("utf-8")
                    mask = os.urandom(4)
                    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
                    return bytes([0x80 | opcode, 0x80 | len(data)]) + mask + masked

                for cmd in ("d,0,200,450", "m,0,260,420", "d,1,900,500", "u,0,260,420", "u,1,900,500"):
                    writer.write(_masked_frame(cmd))
                writer.write(_masked_frame("", opcode=0x8))  # close frame
                await writer.drain()
                await asyncio.sleep(0.05)
                writer.close()

        asyncio.run(_run_ws_test())
        self.assertEqual(
            self.sink.events,
            [
                (ACTION_DOWN, 0, 200, 450),
                (ACTION_MOVE, 0, 260, 420),
                (ACTION_DOWN, 1, 900, 500),
                (ACTION_UP, 0, 260, 420),
                (ACTION_UP, 1, 900, 500),
            ],
        )

    def test_phone_html_has_batal_map_settings_and_tui_helpers(self) -> None:
        server = PhoneTouchServer(self.mux, self.profile, host="127.0.0.1", port=0)
        html = server.render_html().decode("utf-8")
        self.assertIn("BATAL", html)
        self.assertIn("MAP", html)
        self.assertIn("SET", html)
        self.assertIn("btn-shop-slot", html)
        self.assertIn("CLOSE [X]", html)
        self.assertIn("Geser", html)
        self.assertIn("Reset", html)
        self.assertIn("Refresh", html)
        self.assertIn("PRIO", html)
        self.assertIn("shop_sell", html)
        self.assertIn("shop_outside_close", html)
        self.assertNotIn("Tutup Shop", html)
        self.assertIn("anchorTargetFromTouch", html)
        self.assertIn("minimap", html)
        self.assertIn("settings", html)
        self.assertIn("QB1", html)
        self.assertIn("camera_pan", html)
        self.assertIn("shop_area", html)
        self.assertIn("bgInput", html)
        self.assertIn("sk2Btn", html)
        self.assertIn("sk4Btn", html)
        self.assertIn("syncBtn", html)
        self.assertIn("active_item", html)
        self.assertIn("quick_chat", html)
        self.assertIn("menuModal", html)
        self.assertIn("menuBtn", html)
        self.assertEqual(parse_save_hud_command("save,basic_attack,0.85,0.82"), ("hud", "basic_attack", 0.85, 0.82))
        self.assertEqual(parse_save_hud_command("save_phone,skill1,0.71,0.82"), ("phone_hud", "skill1", 0.71, 0.82))
        self.assertIsNone(parse_save_hud_command("save,,0.5,0.5"))
        self.assertEqual(parse_reset_hud_command('reset_hud,{"shop":[0.1,0.2]}'), ("hud", {"shop": [0.1, 0.2]}))
        self.assertEqual(parse_reset_hud_command('reset_phone_hud,{"shop":[0.9,0.1]}'), ("phone_hud", {"shop": [0.9, 0.1]}))
        self.assertEqual(parse_save_skill_hud_command("save_skill,2,skill1,0.72,0.83"), ("2", "skill1", 0.72, 0.83))
        self.assertIsNone(parse_save_skill_hud_command("save_skill,3,skill1,0.72,0.83"))
        self.assertEqual(parse_reset_skill_hud_command('reset_skill,4,{"skill4":[0.7,0.89]}'), ("4", {"skill4": [0.7, 0.89]}))

        kb_steps = parse_kb_selection("6 7 skill3")
        self.assertEqual([t for _, t, _ in kb_steps], ["skill1", "skill2", "skill3"])
        kb_cfg = apply_keyboard_binding(dict(self.profile["keyboard"]), "bind", "skill1", "KEY_Z")
        self.assertEqual(kb_cfg["bindings"]["KEY_Z"], "skill1")
        self.assertNotIn("KEY_Q", kb_cfg["bindings"])

        kb_rows, gp_rows = format_binding_rows(self.profile)
        self.assertTrue(any("Toggle Keyboard" in act for _, act in kb_rows))
        self.assertTrue(any("Analog Kiri" in k for k, _ in gp_rows))
        hud_rows = format_hud_rows(self.profile)
        self.assertTrue(any(k == "joystick_center" for k, _ in hud_rows))
        self.assertTrue(any(k == "left_deadzone" for k, _ in hud_rows))

        cfg_p, cmds_p = build_preset_commands("phone")
        cfg_t, cmds_t = build_preset_commands("tablet")
        self.assertEqual(cfg_p.name, "profile.json")
        self.assertEqual(cfg_t.name, "tablet.json")
        self.assertIn("864", cmds_t[1])
        self.assertIn("720", cmds_t[2])
        self.assertIn("", cmds_p[1])


if __name__ == "__main__":
    unittest.main()
